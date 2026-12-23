// Skyhand background worker.
//
// - Keeps one WebSocket to the local brain. It finds and pairs with it by
//   itself through the "ai.skyhand.brain" native host (installed by
//   `skyhand setup` or the Skyhand app), which also starts the brain when it
//   is not running. A pairing code pasted in Settings still works.
// - Relays the brain's DevTools calls to the task's tab with chrome.debugger.
//   Target.* calls are answered here from chrome.tabs, so the brain can follow
//   new tabs the page opens.
// - Owns the task state that the command bar, progress card, cursor, popup
//   and side panel all render.

import { describeStep } from "./ui/format.js";
import { readPage } from "./page_read.js";
import { controlMedia } from "./page_media.js";
import { actAt } from "./page_act.js";

const DEFAULTS = {
  brainUrl: "ws://127.0.0.1:8765/v1/extension",
  token: "",
  mode: "live", // live | preview
  hudCorner: "br", // tl | tr | bl | br
  cursor: true,
  theme: "auto", // auto | light | dark
};
// Only the events the brain listens to; the rest would be noise on the wire.
const FORWARD_EVENTS = new Set([
  "Page.domContentEventFired",
  "Page.navigatedWithinDocument",
  "Page.frameNavigated",
  "Runtime.executionContextsCleared",
]);
const MAX_HISTORY = 60;

let settings = { ...DEFAULTS };
let history = [];
let threadStart = 0; // the side panel's conversation: finished tasks since this time
let ws = null;
let conn = "offline"; // offline | connecting | connected | unpaired
let connError = "";
let provider = "";
let model = null; // { name, model, ready, ... } from the brain
let auto = "unknown"; // native host: unknown | yes | no
let desktop = false; // the brain is the Windows app's: its voice widget is the one listening pill
let pill = false; // the listening pill is up (on every tab, until it is closed)
let pillAt = 0;
const NATIVE_HOST = "ai.skyhand.brain";
let task = null;
let voice = null; // { listening, level, text, final, error } while the mic is on
let log = [];
let discover = false;
let backoff = 1000;
let reconnectTimer = null;
const attached = new Set();
const ports = new Set();
const ready = init();

async function init() {
  const stored = await chrome.storage.local.get(["settings", "history", "threadStart"]);
  settings = { ...DEFAULTS, ...(stored.settings || {}) };
  history = stored.history || [];
  threadStart = stored.threadStart || 0;
  connect();
}

// ------------------------------------------------------------------ brain link
// Ask the native host for the brain's address and code, starting the brain if needed.
async function discoverBrain() {
  try {
    const r = await chrome.runtime.sendNativeMessage(NATIVE_HOST, { type: "connect" });
    if (r && r.type === "connect.ok" && r.url && r.token) {
      auto = "yes";
      if (r.url !== settings.brainUrl || r.token !== settings.token) {
        settings = { ...settings, brainUrl: r.url, token: r.token };
        await chrome.storage.local.set({ settings });
      }
      return true;
    }
    auto = "no";
    if (r && r.error) connError = r.error;
  } catch {
    auto = "no"; // host not installed: the manual pairing code path
  }
  return false;
}

// Loaded from a folder ("Load unpacked"), the browser keeps running the code it read when it started, even after an
// app update wrote new files there. So what the files hold now is compared with what they held when this ran first:
// changed, the extension reloads itself and runs the new code.
const OWN_FILES = ["manifest.json", "background.js", "page_read.js", "page_media.js", "page_act.js", "content/page_dirty.js", "ui/format.js"];
async function filesStamp() {
  try {
    const parts = await Promise.all(OWN_FILES.map((f) => fetch(chrome.runtime.getURL(f), { cache: "no-store" }).then((r) => (r.ok ? r.text() : ""))));
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(parts.join("\u0000")));
    return Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, "0")).join("");
  } catch {
    return null;
  }
}
// (The stamp is kept when the browser reads the code, on install and on each reload, not when this worker wakes up:
// a worker that wakes later still runs the code read then, while the files may be newer.)
chrome.runtime.onInstalled.addListener(async () => {
  const stamp = await filesStamp();
  if (stamp) await chrome.storage.local.set({ loadedStamp: stamp });
});
async function reloadIfUpdated() {
  const now = await filesStamp();
  if (!now) return;
  const { loadedStamp } = await chrome.storage.local.get("loadedStamp");
  if (!loadedStamp) await chrome.storage.local.set({ loadedStamp: now });
  else if (loadedStamp !== now) {
    await chrome.storage.local.set({ loadedStamp: now });  // (once: never a reload loop)
    chrome.runtime.reload();
  }
}

async function connect() {
  clearTimeout(reconnectTimer);
  reloadIfUpdated();
  if (ws) return;
  if (!settings.token || auto !== "no") {
    setConn("connecting", "");
    await discoverBrain();
    if (ws) return;
  }
  if (!settings.token) {
    setConn("unpaired", auto === "no" ? "Install the Skyhand app (or run `skyhand setup`) to connect automatically, or paste the pairing code from `skyhand serve`." : connError);
    return;
  }
  setConn("connecting", "");
  let sock;
  try {
    sock = new WebSocket(settings.brainUrl);
  } catch (e) {
    setConn("offline", String(e.message || e));
    return;
  }
  ws = sock;
  sock.onopen = () => sock.send(JSON.stringify({ type: "hello", token: settings.token, version: chrome.runtime.getManifest().version }));
  sock.onmessage = (ev) => onBrainMessage(JSON.parse(ev.data));
  sock.onclose = (ev) => {
    if (ws !== sock) return;
    ws = null;
    if (task && !task.endedAt) finishTask({ status: "error", error: "lost the connection to the brain" });
    if (ev.code === 1008 && /pairing/i.test(ev.reason)) {
      if (auto === "yes") {
        // The code changed (new install): ask the host again.
        settings = { ...settings, token: "" };
        reconnectTimer = setTimeout(connect, 500);
        return;
      }
      setConn("unpaired", ev.reason);
      return;
    }
    setConn("offline", conn === "connected" ? "Skyhand stopped." : auto === "yes" ? "Starting Skyhand…" : "Start Skyhand (the app, or `skyhand serve`).");
    reconnectTimer = setTimeout(connect, backoff);
    backoff = Math.min(backoff * 2, 15000);
  };
}

function send(msg) {
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
}

// An open socket with traffic keeps a Manifest V3 worker alive.
setInterval(() => send({ type: "ping" }), 20000);

function setConn(state, error) {
  conn = state;
  if (state !== "connected") voice = null;
  connError = error || "";
  broadcast();
}

async function onBrainMessage(msg) {
  switch (msg.type) {
    case "hello.ok":
      backoff = 1000;
      provider = msg.provider || "";
      model = msg.model || null;
      desktop = !!msg.desktop;
      setConn("connected", "");
      break;
    case "models.state":
    case "models.tested":
    case "models.saved":
    case "models.signin":
    case "models.error":
    case "models.signed_in":
      if (msg.current) {
        model = msg.current;
        provider = msg.current.spec;
      }
      if (msg.type === "models.signed_in" || msg.type === "models.saved") send({ type: "models.state", rid: "bg" });
      for (const p of ports) if (p.kind === "ui") p.port.postMessage(msg);
      if (msg.type === "models.saved" || msg.type === "models.state") broadcast();
      break;
    case "cdp.call":
      handleCdp(msg);
      break;
    case "page.read":
      answerPageRead(msg.id);
      break;
    case "page.media":
      answerPageMedia(msg.id, msg.cmd);
      break;
    case "page.act":
      answerPageAct(msg.id, msg.cmd);
      break;
    case "task.event":
      if (task) applyEvent(msg);
      break;
    case "confirm.request":
      if (task) {
        task.confirm = { id: msg.id, text: describeStep(msg.text).label, raw: msg.text, reason: friendlyReason(msg.reason), timeoutS: msg.timeout_s, at: Date.now() };
        task.phase = "Waiting for your OK";
        broadcast();
      }
      break;
    case "confirm.closed":
      if (task && task.confirm && task.confirm.id === msg.id) {
        task.confirm = null;
        task.phase = "Continuing";
        broadcast();
      }
      break;
    case "task.done":
      finishTask(msg);
      break;
    case "voice.state": {
      const { type, ...v } = msg;
      voice = v.listening || v.error ? v : null;
      // The Windows app's widget is the pill: it closing ends the pill here too.
      if (desktop && pill && !(voice && voice.listening)) pill = false;
      broadcast();
      break;
    }
    case "followup.late":
      // The task ended just before the follow-up arrived: it becomes a new request.
      if (!task || task.endedAt) startTask({ text: msg.text, tabId: await activeTabId() });
      break;
    case "voice.intent":
      // The words so far are a complete request: start now, on the tab you are looking at.
      if (!task || task.endedAt) startTask({ text: msg.text, tabId: await activeTabId(), voice: true });
      break;
    case "error":
      toast(msg.message);
      if (task && task.status === "starting") finishTask({ status: "error", error: msg.message });
      break;
  }
}

// The safety gate's reasons are terse ("risk 1.00 >= 0.6"); say why in words.
function friendlyReason(reason) {
  const r = String(reason || "");
  if (/^risk /.test(r)) return "This step could have effects you may not want, so Skyhand asks first.";
  if (/irreversible key combo/.test(r)) return "This shortcut can't easily be undone.";
  if (/clipboard/.test(r)) return "This pastes whatever is on your clipboard.";
  if (/held input|hold mouse|persistent input|drag/.test(r)) return "This holds a key or button down.";
  return r;
}

// ------------------------------------------------------------- page reading
// The front tab of the focused window, listed by the page itself (page_read.js): the app reads web pages this way
// at once, instead of waiting for Chrome to hand them to Windows. Read-only; no debugger.
// The front tab, kept from Chrome's own events: asking Chrome for it on every read could stall for seconds.
let front = { tabId: null, focused: true };

async function findFront() {
  try {
    // The quick way first: asking for the whole last-focused window can stall for seconds while a page loads
    const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
    if (tab) { front = { ...front, tabId: tab.id }; return; }
  } catch {
    // (fall through)
  }
  try {
    const win = await chrome.windows.getLastFocused({ populate: true, windowTypes: ["normal"] });
    const tab = win && win.tabs && win.tabs.find((t) => t.active);
    if (tab) front = { tabId: tab.id, focused: !!win.focused };
  } catch {
    // (no normal window yet)
  }
}

chrome.tabs.onActivated.addListener(({ tabId }) => { front = { ...front, tabId }; });
chrome.windows.onFocusChanged.addListener((windowId) => {
  if (windowId === chrome.windows.WINDOW_ID_NONE) { front = { ...front, focused: false }; return; }
  front = { ...front, focused: true };
  chrome.tabs.query({ active: true, windowId }).then(([t]) => { if (t) front = { ...front, tabId: t.id }; }).catch(() => {});
});
// (A tab that was already open when this started gets no activation event: its first change tells us.)
chrome.tabs.onUpdated.addListener((tabId, info, tab) => { if (front.tabId == null && tab && tab.active) front = { ...front, tabId }; });
chrome.tabs.onRemoved.addListener((tabId) => { if (front.tabId === tabId) front = { ...front, tabId: null }; });
findFront();

async function answerPageRead(id) {
  try {
    if (front.tabId == null) await findFront();
    if (front.tabId == null) throw new Error("no page in front");
    // At once, not when the page has finished loading: reading a page early is the point
    const [res] = await chrome.scripting.executeScript({ target: { tabId: front.tabId }, func: readPage, injectImmediately: true });
    const got = res && res.result;
    if (!got) throw new Error("the page gave nothing");
    send({ type: "page.result", id, result: { ...got, tabTitle: got.title || "", focused: front.focused } });
  } catch (e) {
    send({ type: "page.result", id, error: String((e && e.message) || e) });
  }
}

// The front tab's player, controlled directly (page_media.js), in whichever frame has it: an embedded player counts.
async function mediaInTab(tabId, cmd) {
  // First where the players are (every frame, nothing changed), then the change in that one frame only.
  const looked = await chrome.scripting.executeScript({ target: { tabId, allFrames: true }, func: controlMedia, args: [{ op: "state" }], injectImmediately: true });
  const seen = looked.filter((r) => r && r.result);
  const pick = seen.find((r) => r.result.ok && r.result.playingNow) || seen.find((r) => r.result.ok && r.result.current > 0) || seen.find((r) => r.result.ok) || seen[0];
  if (!pick) throw new Error("the page gave nothing");
  let got = pick.result;
  if (got.ok && cmd && cmd.op !== "state") {
    const [res] = await chrome.scripting.executeScript({ target: { tabId, frameIds: [pick.frameId] }, func: controlMedia, args: [cmd], injectImmediately: true });
    got = (res && res.result) || { ok: false, error: "the player gave nothing" };
  }
  return got;
}

async function answerPageMedia(id, cmd) {
  try {
    if (front.tabId == null) await findFront();
    if (front.tabId == null) throw new Error("no page in front");
    // The player of the page in front: the one being looked at.
    let got = await mediaInTab(front.tabId, cmd);
    if (!got.ok && cmd && cmd.elsewhere) {
      // No player in front: another tab only when it is the one tab making sound (never a guess between several).
      const others = (await chrome.tabs.query({ audible: true })).filter((t) => t.id !== front.tabId);
      if (others.length === 1) {
        const there = await mediaInTab(others[0].id, cmd);
        if (there.ok) got = { ...there, where: `the tab "${(others[0].title || "").slice(0, 60)}"`, elsewhere: true };
      } else if (others.length > 1) {
        got = { ...got, error: `${got.error}; tabs playing sound: ${others.map((t) => `"${(t.title || "").slice(0, 40)}"`).join(", ")}` };
      }
    }
    send({ type: "page.result", id, result: { ...got, focused: front.focused } });
  } catch (e) {
    send({ type: "page.result", id, error: String((e && e.message) || e) });
  }
}

// A control in the front tab used directly (page_act.js): pressed or chosen at the point a click would reach.
async function answerPageAct(id, cmd) {
  try {
    if (front.tabId == null) await findFront();
    if (front.tabId == null) throw new Error("no page in front");
    const [res] = await chrome.scripting.executeScript({ target: { tabId: front.tabId }, func: actAt, args: [cmd || {}], injectImmediately: true });
    const got = res && res.result;
    if (!got) throw new Error("the page gave nothing");
    send({ type: "page.result", id, result: { ...got, focused: front.focused } });
  } catch (e) {
    send({ type: "page.result", id, error: String((e && e.message) || e) });
  }
}

// ------------------------------------------------------------- DevTools relay
function targetInfo(tab) {
  return { targetId: String(tab.id), type: "page", title: tab.title || "", url: tab.url || "", attached: attached.has(tab.id), openerId: tab.openerTabId != null ? String(tab.openerTabId) : undefined };
}

async function attach(tabId) {
  if (attached.has(tabId)) return;
  await chrome.debugger.attach({ tabId }, "1.3");
  attached.add(tabId);
}

async function handleCdp({ id, method, params, sessionId }) {
  try {
    let result = {};
    switch (method) {
      case "Target.setDiscoverTargets":
        discover = !!(params && params.discover);
        break;
      case "Target.getTargets": {
        const tabs = await chrome.tabs.query({});
        result = { targetInfos: tabs.filter((t) => /^(https?:|about:blank)/.test(t.url || "about:blank")).map(targetInfo) };
        break;
      }
      case "Target.attachToTarget": {
        const tabId = Number(params.targetId);
        await attach(tabId);
        if (task && !task.endedAt) task.tabId = tabId; // the cursor and card follow the agent
        broadcast();
        result = { sessionId: `tab:${tabId}` };
        break;
      }
      case "Target.activateTarget":
        await chrome.tabs.update(Number(params.targetId), { active: true });
        break;
      case "Target.createTarget": {
        const tab = await chrome.tabs.create({ url: params.url || "about:blank", active: true });
        result = { targetId: String(tab.id) };
        break;
      }
      default:
        if (!sessionId || !sessionId.startsWith("tab:")) throw new Error(`${method} is not available from the extension`);
        result = (await chrome.debugger.sendCommand({ tabId: Number(sessionId.slice(4)) }, method, params || {})) || {};
    }
    send({ type: "cdp.result", id, result });
  } catch (e) {
    let error = String((e && e.message) || e);
    if (/another debugger/i.test(error)) error = "DevTools is open on this tab; close it so Skyhand can act";
    send({ type: "cdp.result", id, error });
  }
}

chrome.debugger.onEvent.addListener((source, method, params) => {
  if (source.tabId != null && FORWARD_EVENTS.has(method)) send({ type: "cdp.event", method, params, sessionId: `tab:${source.tabId}` });
});

chrome.debugger.onDetach.addListener((source, reason) => {
  attached.delete(source.tabId);
  // The user clicked "Cancel" on Chrome's "is debugging this browser" bar.
  if (reason === "canceled_by_user" && task && !task.endedAt) stopTask("You cancelled debugging");
});

chrome.tabs.onCreated.addListener((tab) => {
  if (discover) send({ type: "cdp.event", method: "Target.targetCreated", params: { targetInfo: targetInfo(tab) } });
});

chrome.tabs.onRemoved.addListener((tabId) => {
  attached.delete(tabId);
  if (discover) send({ type: "cdp.event", method: "Target.targetDestroyed", params: { targetId: String(tabId) } });
});

async function detachAll() {
  for (const tabId of [...attached]) {
    attached.delete(tabId);
    try {
      await chrome.debugger.detach({ tabId });
    } catch {}
  }
}

// ----------------------------------------------------------------------- tasks
// What the model should know about earlier turns of this conversation.
function threadContext() {
  return thread().slice(-4).map((h) => ({ text: h.text, reply: (h.says && h.says.length ? h.says.join(" ") : "") || h.summary || h.error || "" }));
}

function thread() {
  return history.filter((h) => h.at >= threadStart).slice(0, 30).reverse();
}

async function startTask({ text, tabId, live, attachments = [], voice: byVoice = false }) {
  await ready;
  text = (text || "").trim();
  if (!text) return toast("Say what you want done.");
  if (conn !== "connected") return toast(conn === "unpaired" ? "Connect Skyhand first: open Settings." : "Skyhand isn't running. Start the Skyhand app (or `skyhand serve`).");
  if (model && !model.ready) return toast(`Connect a model first: Settings → Model (${model.name} needs a key).`);
  if (task && !task.endedAt) {
    // Already working: what you add joins the running task (like saying more), and
    // the agent re-plans with it at once. No need to stop first.
    task.steps.push({ kind: "note", label: `You added: “${text}”`, at: Date.now() });
    task.phase = "Adding that";
    broadcast();
    send({ type: "task.followup", text });
    return;
  }
  const tab = await chrome.tabs.get(tabId).catch(() => null);
  if (!tab || !/^https?:/.test(tab.url || "")) return toast("Skyhand works on web pages (http or https). Open a site first.");
  const files = attachments.map(({ name, kind, thumb }) => ({ name, kind, thumb: thumb || "" }));
  task = { id: Date.now(), text, tabId, live: live ?? settings.mode === "live", status: "starting", phase: "Starting", steps: [], says: [], startedAt: Date.now(), turn: 0, confirm: null, files, voice: byVoice };
  log = [];
  broadcast();
  send({ type: "task.start", text, tabId, live: task.live, context: threadContext(),
         attachments: attachments.map(({ name, kind, data, text: body }) => ({ name, kind, data, text: body })) });
}

function stopTask(reason) {
  if (!task || task.endedAt) return;
  task.phase = reason || "Stopping";
  send({ type: "task.stop" });
  if (task.confirm) {
    send({ type: "confirm.reply", id: task.confirm.id, ok: false });
    task.confirm = null;
  }
  broadcast();
}

function applyEvent(ev) {
  switch (ev.kind) {
    case "started":
      task.status = "running";
      task.provider = ev.provider;
      task.live = ev.live;
      task.phase = "Looking at the page";
      break;
    case "thinking":
      task.status = "thinking";
      task.turn = ev.turn;
      task.phase = ev.turn > 1 ? "Checking the result" : "Looking at the page";
      break;
    case "action": {
      const d = describeStep(ev.text, ev.verb);
      const step = { id: ev.id, kind: "action", verb: ev.verb, icon: d.icon, label: d.label, detail: d.detail, x: ev.x, y: ev.y, rect: ev.rect, status: "running", at: Date.now() };
      const i = task.steps.findIndex((s) => s.kind === "action" && s.id === ev.id);
      if (i >= 0) task.steps[i] = { ...task.steps[i], ...step };
      else task.steps.push(step);
      task.status = "acting";
      task.phase = d.label;
      task.cursor = ev.x != null ? { x: ev.x, y: ev.y, rect: ev.rect || null, verb: ev.verb, detail: d.detail, seq: ev.id } : task.cursor;
      break;
    }
    case "action.done": {
      const s = task.steps.find((x) => x.kind === "action" && x.id === ev.id);
      if (s) {
        s.status = ev.error ? "error" : "done";
        s.error = ev.error || undefined;
        s.ms = Date.now() - s.at;
      }
      break;
    }
    case "say":
      task.says.push(ev.text);
      task.steps.push({ kind: "say", label: ev.text, at: Date.now() });
      break;
    case "note":
      task.steps.push({ kind: "note", label: ev.text, at: Date.now() });
      break;
    case "log":
      log.push(ev.text);
      if (log.length > 400) log.shift();
      for (const p of ports) if (p.kind === "ui") p.port.postMessage({ type: "log", text: ev.text });
      return;
  }
  broadcast();
}

async function finishTask(msg) {
  if (!task) return;
  task.endedAt = Date.now();
  task.status = msg.status === "done" || msg.status === "unverified" ? "done" : msg.status === "stopped" ? "stopped" : "error";
  task.summary = msg.summary || "";
  task.error = msg.error || "";
  task.ms = msg.ms || task.endedAt - task.startedAt;
  task.phase = task.status === "done" ? "Done" : task.status === "stopped" ? "Stopped"
    : { blocked: "Not done: steps weren't approved", max_turns: "Not finished: ran out of steps", timeout: "Not finished: took too long" }[msg.status] || "Something went wrong";
  task.confirm = null;
  for (const s of task.steps) if (s.status === "running") s.status = task.status === "done" ? "done" : "error";
  history.unshift({ id: task.id, text: task.text, status: task.status, summary: task.summary, error: task.error, ms: task.ms, live: task.live, at: task.startedAt,
    says: (task.says || []).slice(0, 20), files: task.files || [], voice: !!task.voice, phase: task.phase, steps: task.steps.slice(0, 80).map(({ kind, icon, label, status, error }) => ({ kind, icon, label, status, error })) });
  history = history.slice(0, MAX_HISTORY);
  chrome.storage.local.set({ history });
  broadcast();
  await detachAll();
}

// ------------------------------------------------------------------- UI wiring
function snapshot() {
  return {
    type: "state",
    conn,
    connError,
    provider,
    model,
    auto,
    desktop,
    pill,
    pillAt,
    settings: { ...settings, token: settings.token ? "set" : "" },
    task,
    voice,
    thread: thread(),
    recent: [...new Set(history.map((h) => h.text))].slice(0, 6),
  };
}

function broadcast() {
  const s = snapshot();
  for (const p of ports) {
    try {
      p.port.postMessage(s);
    } catch {}
  }
}

function toast(text) {
  for (const p of ports) {
    try {
      p.port.postMessage({ type: "toast", text });
    } catch {}
  }
}

chrome.runtime.onConnect.addListener(async (port) => {
  await ready;
  const entry = { port, kind: port.name === "overlay" ? "overlay" : "ui", tabId: port.sender && port.sender.tab ? port.sender.tab.id : null };
  ports.add(entry);
  port.onDisconnect.addListener(() => ports.delete(entry));
  port.onMessage.addListener((m) => onUiMessage(m, entry));
  port.postMessage({ ...snapshot(), tabId: entry.tabId });
  if (entry.kind === "ui") port.postMessage({ type: "log.all", lines: log });
});

async function activeTabId() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  return tab ? tab.id : null;
}

async function onUiMessage(m, from) {
  switch (m.type) {
    case "task.start":
      startTask({ text: m.text, live: m.live, attachments: Array.isArray(m.attachments) ? m.attachments.slice(0, 8) : [],
                  tabId: from.tabId ?? (await activeTabId()) });
      break;
    case "pill.close":
      closePill();
      break;
    case "thread.new":
      threadStart = Date.now();
      await chrome.storage.local.set({ threadStart });
      broadcast();
      break;
    case "task.stop":
      stopTask();
      break;
    case "voice.start":
      if (conn !== "connected") toast("Skyhand isn't running. Start the Skyhand app.");
      else send({ type: "voice.start" });
      break;
    case "voice.stop":
      send({ type: "voice.stop" });
      break;
    case "confirm.reply":
      if (task && task.confirm && task.confirm.id === m.id) {
        send({ type: "confirm.reply", id: m.id, ok: !!m.ok });
        task.confirm = null;
        broadcast();
      }
      break;
    case "settings.set": {
      const next = { ...settings, ...m.values };
      const relink = next.token !== settings.token || next.brainUrl !== settings.brainUrl;
      settings = next;
      await chrome.storage.local.set({ settings });
      if (relink) {
        if (ws) {
          const old = ws;
          ws = null;
          old.close();
        }
        backoff = 1000;
        connect();
      }
      broadcast();
      break;
    }
    case "reconnect":
      backoff = 1000;
      auto = "unknown";
      connect();
      break;
    case "open.url":
      if (/^https:\/\//.test(m.url)) chrome.tabs.create({ url: m.url });
      break;
    default:
      if (String(m.type).startsWith("models.")) {
        if (conn !== "connected") {
          from.port.postMessage({ type: "models.error", rid: m.rid, message: "Skyhand isn't running yet. Start it, then try again." });
        } else {
          send(m);
        }
      }
      break;
    case "history.get":
      from.port.postMessage({ type: "history", items: history });
      break;
    case "history.clear":
      history = [];
      await chrome.storage.local.set({ history });
      from.port.postMessage({ type: "history", items: history });
      broadcast();
      break;
    case "palette.open": {
      const tabId = await activeTabId();
      if (!openPalette(tabId)) toast("The command bar works on web pages. Use the box here instead.");
      break;
    }
    case "panel.open":
      try {
        await chrome.sidePanel.open({ windowId: (await chrome.windows.getLastFocused()).id });
      } catch {}
      break;
  }
}

function openPalette(tabId) {
  let ok = false;
  for (const p of ports) {
    if (p.kind === "overlay" && p.tabId === tabId) {
      p.port.postMessage({ type: "palette.toggle" });
      ok = true;
    }
  }
  return ok;
}

chrome.runtime.onMessage.addListener((msg, sender) => {
  if (msg && msg.type === "page.dirty" && ws && ws.readyState === WebSocket.OPEN) {
    send({ type: "page.dirty", tabId: sender.tab && sender.tab.id });
  }
});

chrome.commands.onCommand.addListener(async (command, tab) => {
  await ready;
  if (command !== "open-palette") return;
  const tabId = tab ? tab.id : await activeTabId();
  if (!openPalette(tabId)) {
    try {
      await chrome.sidePanel.open({ tabId });
    } catch {}
  }
});

// ------------------------------------------------------------ toolbar icon
// Clicking Skyhand's icon starts listening, with the listening pill at the top.
// With the Windows app, the app's own widget is that pill (one microphone, one pill,
// over every window): the extension borrows it and the words still act on this tab.
// Without it, the pill is drawn on the page. Pages Skyhand can't draw on, or no
// connection yet: the side panel opens instead.
// Tabs open before the extension was installed or reloaded have no live page
// script: put one there now instead of waiting for the tab to reload.
async function ensureOverlay(tabId) {
  const has = () => [...ports].some((p) => p.kind === "overlay" && p.tabId === tabId);
  if (has()) return true;
  try {
    await chrome.scripting.executeScript({ target: { tabId }, files: ["content/keyguard.js", "content/overlay.js"] });
  } catch {
    return false;
  }
  for (let i = 0; i < 40 && !has(); i++) await new Promise((r) => setTimeout(r, 25));
  return has();
}

function usable() {
  return conn === "connected" && !(model && !model.ready);
}

function closePill() {
  if (!pill) return;
  pill = false;
  if (voice && voice.listening) send({ type: "voice.stop" });
  broadcast();
}

async function openPill(tab) {
  await ready;
  pill = true;
  pillAt = Date.now();
  broadcast();
  if (!desktop) await ensureOverlay(tab.id);
  if (usable()) send({ type: "voice.start" });
  return true;
}

// First click: the listening pill. With the pill up, the icon opens the side panel.
chrome.action.onClicked.addListener((tab) => {
  const panel = () => chrome.sidePanel.open({ tabId: tab.id }).catch(() => {});
  if (pill) return panel(); // (the panel only opens inside the click: decided before any await)
  const web = /^https?:/.test(tab.url || "");
  if (desktop && usable()) return openPill(tab); // the app's widget works over any page
  if (!web) return panel(); // chrome:// pages, the Web Store, PDFs: Skyhand can't draw there
  openPill(tab);
});

// The pill stays at the top while you move between tabs: tabs opened before the
// extension was (re)loaded get their page script when you switch to them.
chrome.tabs.onActivated.addListener(({ tabId }) => {
  if (pill && !desktop) ensureOverlay(tabId);
});

// Right-click on the icon: the panel and the command bar, which the old popup linked to.
chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({ id: "sk-panel", title: "Open Skyhand panel", contexts: ["action"] });
    chrome.contextMenus.create({ id: "sk-palette", title: "Command bar (Alt+K)", contexts: ["action"] });
  });
});
chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId === "sk-panel" && tab) chrome.sidePanel.open({ tabId: tab.id }).catch(() => {});
  if (info.menuItemId === "sk-palette" && tab && !openPalette(tab.id)) chrome.sidePanel.open({ tabId: tab.id }).catch(() => {});
});

// Handle for the extension's DevTools console and automated checks.
globalThis.skyhand = {
  startTask,
  stopTask,
  snapshot,
  openPalette,
  togglePill: async (tabId) => (pill ? closePill() : openPill(await chrome.tabs.get(tabId))),
  configure: (values) => onUiMessage({ type: "settings.set", values }, null),
  answer: (ok) => task && task.confirm && onUiMessage({ type: "confirm.reply", id: task.confirm.id, ok }, null),
  // Tests open the side panel as a tab; this points its tasks at a page tab instead.
  uiTab: (tabId) => ports.forEach((p) => p.kind === "ui" && (p.tabId = tabId)),
};
