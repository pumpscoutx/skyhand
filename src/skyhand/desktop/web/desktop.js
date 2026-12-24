// Skyhand desktop app window. Talks to the app over /v1/app on this computer.
// Same look and step words as the extension (app.css, format.js, models.js are shared copies).
import { duration } from "./format.js";
import { mountModels } from "./models.js";
import { icon } from "./icons.js";

const $ = (s, r = document) => r.querySelector(s);
const h = (tag, cls, text) => {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text != null) el.textContent = text;
  return el;
};
const ICON = { redo: icon("rotate-ccw") };
const EXAMPLES = [
  "Open Notepad and write a short thank-you note",
  "Turn on dark mode in Windows settings",
  "Open the Downloads folder and sort it by date",
  "Find tomorrow's weather in the browser",
];

// Paint in the system theme before the first state arrives, so there is no flash.
document.documentElement.dataset.theme = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";

// The token comes in the URL fragment (never sent to a server); drop it from the address bar.
const params = new URLSearchParams(location.hash.slice(1));
const token = params.get("token") || sessionStorage.getItem("skyhand.token") || "";
sessionStorage.setItem("skyhand.token", token);
history.replaceState(null, "", location.pathname);

let state = null;
let items = [];
let logLines = [];
let mode = "live";
let openItem = null;
let timer = null;
let ws = null;
let conn = "connecting";
let models = null;
let rid = 0;
const waiting = new Map();
const modelListeners = [];

function connect() {
  conn = "connecting";
  renderChip();
  ws = new WebSocket(`ws://${location.host}/v1/app`);
  ws.onopen = () => ws.send(JSON.stringify({ type: "hello", token }));
  ws.onmessage = (ev) => onMessage(JSON.parse(ev.data));
  ws.onclose = (ev) => {
    conn = ev.code === 1008 ? "unpaired" : "offline";
    if (state) render();
    else renderChip();
    if (ev.code !== 1008) setTimeout(connect, 1200);
  };
}
const post = (m) => ws && ws.readyState === 1 && ws.send(JSON.stringify(m));

function onMessage(m) {
  if (m.rid && waiting.has(m.rid)) {
    waiting.get(m.rid)(m);
    waiting.delete(m.rid);
  }
  if (String(m.type).startsWith("models.")) {
    modelListeners.forEach((fn) => fn(m));
    return;
  }
  switch (m.type) {
    case "hello.ok":
      conn = "connected";
      break;
    case "state": {
      const first = !state;
      state = m;
      if (first) {
        mode = m.prefs.mode || "live";
        if (!m.model.ready) setView("settings");
        if (!models) models = mountModels($(".models-root"), modelsApi);
      }
      render();
      break;
    }
    case "history":
      items = m.items;
      renderHistory();
      break;
    case "log":
      logLines.push(m.text);
      if (logLines.length > 400) logLines.shift();
      break;
    case "view":
      setView(m.view);
      break;
    case "error":
      toast(m.message);
      break;
  }
}

const modelsApi = {
  request(msg) {
    const id = `d${++rid}`;
    return new Promise((resolve, reject) => {
      waiting.set(id, resolve);
      post({ ...msg, rid: id });
      setTimeout(() => waiting.delete(id) && reject(new Error("Skyhand did not answer.")), 25000);
    });
  },
  on: (fn) => modelListeners.push(fn),
  openUrl: (url) => post({ type: "open.url", url }),
};

// ------------------------------------------------------------------ views
let view = "run";
function setView(v) {
  view = v;
  document.querySelectorAll("[data-view]").forEach((el) => (el.hidden = el.dataset.view !== v));
  document.querySelectorAll(".tabs button").forEach((b) => {
    b.setAttribute("aria-selected", String(b.dataset.tab === v));
    b.tabIndex = b.dataset.tab === v ? 0 : -1;
  });
  if (v === "history") post({ type: "history.get" });
  if (v === "settings" && models) models.refresh();
  if (v === "run") $(".prompt").focus();
}
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => setView(b.dataset.tab)));
// Arrow keys move between tabs (WAI-ARIA tabs pattern); Home and End jump to the ends.
$(".tabs").addEventListener("keydown", (e) => {
  const tabs = [...document.querySelectorAll(".tabs button")];
  const i = tabs.indexOf(document.activeElement);
  if (i < 0) return;
  const j = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
  if (j == null) return;
  e.preventDefault();
  const next = tabs[(j + tabs.length) % tabs.length];
  next.click();
  next.focus();
});

function render() {
  const p = state.prefs;
  const dark = p.theme === "dark" || (p.theme !== "light" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  renderChip();
  renderComposer();
  renderTask();
  renderSettings();
  renderVoice();
}

// "google/gemini-3.5-flash" -> "Gemini 3.5 Flash"; "anthropic/claude-haiku-5-5" -> "Claude Haiku 5.5".
// View only: the id itself is untouched and stays in the tooltip.
const UPPER = new Set(["gpt", "glm", "vl", "llm", "ai", "lm", "oss"]);
function friendlyModel(m) {
  const id = String(m.model || "");
  if (!id || id === "default") return m.name || "Default model";
  const words = id.split("/").pop().split(":")[0].split(/[-_\s]+/).filter(Boolean);
  const out = [];
  for (const w of words) {
    if (/^\d+$/.test(w) && out.length && /^\d+(\.\d+)?$/.test(out[out.length - 1]) && !out[out.length - 1].includes(".")) {
      out[out.length - 1] += "." + w;
    } else out.push(UPPER.has(w.toLowerCase()) ? w.toUpperCase() : /^\d/.test(w) ? w : w[0].toUpperCase() + w.slice(1));
  }
  return out.join(" ");
}

function renderChip() {
  const chip = $(".chip");
  const noModel = state && !state.model.ready;
  chip.dataset.state = conn === "connected" ? (noModel ? "connecting" : "connected") : conn === "unpaired" ? "unpaired" : "connecting";
  const label = conn === "unpaired" ? "Reopen from the tray" : conn !== "connected" ? "Connecting" : noModel ? "Choose a model" : friendlyModel(state.model);
  $(".chip-text").textContent = label;
  chip.title = state ? `${state.model.name} · ${state.model.model}` : "";
  chip.setAttribute("aria-label", `Model: ${label}. Change model`);
}
// The chip opens the same place "Change" does: Settings, with the model list open.
$(".chip").addEventListener("click", () => {
  setView("settings");
  const change = $(".models-change");
  if (change && !change.hidden) change.click();
});

function renderComposer() {
  document.querySelectorAll(".composer .seg button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.mode === mode)));
  const busy = state.task && !state.task.endedAt;
  const noModel = !state.model.ready;
  $(".run").disabled = busy || conn !== "connected" || noModel;
  $(".run").dataset.busy = String(!!busy);
  $(".run").setAttribute("aria-label", busy ? "Working" : mode === "live" ? "Run" : "Preview");
  $(".composer").dataset.mode = mode;
  $(".run-label").textContent = busy ? "Working…" : mode === "live" ? "Run" : "Preview";
  const notice = $(".notice");
  notice.hidden = !noModel && conn === "connected";
  notice.textContent = conn === "unpaired" ? "This window has expired. Open Skyhand from its tray icon." : noModel ? "" : "Connecting…";
  if (noModel && conn === "connected") {
    const go = h("button", "link");
    go.type = "button";
    go.textContent = "Connect a model to start";
    go.addEventListener("click", () => setView("settings"));
    notice.append(go);
  }
  const chips = $(".examples");
  if (!chips.childElementCount) {
    const recent = (state.recent || []).slice(0, 2);
    for (const ex of [...recent, ...EXAMPLES].slice(0, 3)) {
      const b = h("button", "example");
      b.type = "button";
      b.title = ex;
      const arrow = h("span", "ex-arrow");
      arrow.innerHTML = icon("arrow-right");
      b.append(h("span", "ex-title", ex), arrow);
      b.addEventListener("click", () => {
        $(".prompt").value = ex;
        autosize();
        $(".prompt").focus();
      });
      chips.append(b);
    }
  }
  keycaps($(".open-key"), state.prefs.hotkey || "ctrl+shift+space");
}

// One keycap per key: <kbd><kbd>Ctrl</kbd><kbd>Shift</kbd>…</kbd>
function keycaps(el, combo) {
  if (!el) return;
  const keys = combo.split("+").map(pretty);
  if (el.dataset.keys === keys.join("+")) return;
  el.dataset.keys = keys.join("+");
  el.setAttribute("aria-label", keys.join(" + "));
  el.replaceChildren(...keys.map((k) => h("kbd", "", k)));
}

const pretty = (k) => ({ ctrl: "Ctrl", shift: "Shift", alt: "Alt", win: "Win", space: "Space", enter: "Enter" })[k] || k.toUpperCase();

// One row per step: a status dot (done, working, error), the words, how long it took.
// `count` > 1: that many identical steps in a row, shown once (the data is untouched).
function stepRow(s, count = 1) {
  const action = (s.kind || "action") === "action";
  const status = action ? s.status || "" : "done";
  const li = h("li", `step ${s.kind || "action"} ${status}`);
  const dot = h("span", "step-dot");
  dot.setAttribute("aria-label", status === "running" ? "Working" : status === "error" ? "Failed" : "Done");
  dot.setAttribute("role", "img");
  li.append(dot, h("span", "step-label", s.label));
  if (count > 1) li.append(h("span", "step-count", `×${count}`));
  // how long the step took, like a flight log: speed is the product
  li.append(h("span", "step-ms", action && s.ms != null && s.status !== "running" ? (s.ms < 1000 ? `${s.ms} ms` : `${(s.ms / 1000).toFixed(1)} s`) : ""));
  if (action && s.error) li.append(h("div", "step-err", s.error));
  return li;
}

// Consecutive identical steps ("Paused while you use the computer" x6) as one row each.
function stepRows(steps) {
  const rows = [];
  for (let i = 0; i < steps.length; ) {
    const s = steps[i];
    let j = i + 1;
    const same = (o) => o.label === s.label && (o.kind || "action") === (s.kind || "action") && o.status === s.status && !o.error && !s.error;
    while (j < steps.length && same(steps[j])) j++;
    rows.push(stepRow(steps[j - 1], j - i));
    i = j;
  }
  return rows;
}

let stepsOpen = false;
let stepsFor = null; // the task the disclosure belongs to: a new task starts collapsed

function renderTask() {
  const t = state.task;
  const card = $(".task");
  document.body.dataset.task = !t ? "none" : t.endedAt ? "ended" : "running";
  card.hidden = !t;
  $(".empty").hidden = !!t;
  if (!t) return;
  card.dataset.status = t.status;
  card.dataset.ended = String(!!t.endedAt);
  card.dataset.preview = String(!t.live);
  $(".task-phase").textContent = t.phase || "Working";
  $(".task-text").textContent = t.text;
  $(".task-text").title = t.text;
  const list = $(".task .timeline");
  list.replaceChildren(...stepRows(t.steps.slice(-80)));
  // Finished: the answer first, the steps behind "Steps (N)". Working: only the current step.
  const sum = $(".task-summary");
  sum.textContent = t.endedAt ? t.summary || t.error || (t.status === "stopped" ? "Stopped." : "") : "";
  sum.hidden = !sum.textContent;
  if (stepsFor !== t.startedAt) {
    stepsFor = t.startedAt;
    stepsOpen = false;
  }
  const toggle = $(".steps-toggle");
  toggle.hidden = !t.endedAt || !t.steps.length;
  toggle.setAttribute("aria-expanded", String(stepsOpen && !toggle.hidden));
  $(".steps-count").textContent = `Steps (${t.steps.length})`;
  const now = [...t.steps].reverse().find((s) => s.status === "running") || t.steps[t.steps.length - 1];
  $(".task-now").hidden = !!t.endedAt || !now;
  $(".task-now-text").textContent = now ? now.label : "";
  const c = t.confirm;
  const box = $(".task .confirm");
  box.hidden = !c;
  if (c) {
    $(".confirm-text", box).textContent = c.text;
    $(".confirm-reason", box).textContent = c.reason || "";
    // the countdown bar: how long until an unanswered question counts as "Skip"
    const total = (c.timeoutS || 30) * 1000;
    const left = Math.max(0, Math.min(1, 1 - (Date.now() - (c.at || Date.now())) / total));
    const bar = $(".confirm-timer", box);
    if (bar.dataset.id !== String(c.id)) {
      bar.dataset.id = String(c.id);
      bar.style.setProperty("--confirm-left", String(left));
      bar.style.setProperty("--confirm-s", `${(left * total) / 1000}s`);
    }
  }
  tick();
  clearInterval(timer);
  if (!t.endedAt) timer = setInterval(tick, 100);
}

function tick() {
  const t = state && state.task;
  if (t) $(".task-time").textContent = duration((t.endedAt || Date.now()) - t.startedAt);
}

const clock = (ts) => new Date(ts).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
function dayLabel(ts) {
  const d = new Date(ts);
  const today = new Date();
  const start = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diff = Math.round((start(today) - start(d)) / 86400000);
  if (diff === 0) return "Today";
  if (diff === 1) return "Yesterday";
  return d.toLocaleDateString([], { weekday: diff < 7 ? "long" : undefined, month: "short", day: "numeric", year: d.getFullYear() === today.getFullYear() ? undefined : "numeric" });
}
const STATUS = { done: ["circle-check", "Done"], error: ["circle-x", "Failed"], stopped: ["circle-slash", "Stopped"] };
let historyQuery = "";

function renderHistory() {
  const list = $(".history-list");
  const q = historyQuery.trim().toLowerCase();
  const shown = q ? items.filter((i) => i.text.toLowerCase().includes(q)) : items;
  $(".history-empty").hidden = items.length > 0;
  $(".history-search").hidden = items.length === 0;
  $(".history-nomatch").hidden = !(items.length && !shown.length);
  $(".clear").hidden = items.length === 0;
  const rows = [];
  let day = "";
  for (const item of shown) {
    const label = dayLabel(item.at);
    if (label !== day) {
      day = label;
      rows.push(h("li", "hist-day", label));
    }
    const li = h("li", `hist ${item.status}`);
    li.dataset.open = String(openItem === item.id);
    const head = h("button", "hist-head");
    head.setAttribute("aria-expanded", String(openItem === item.id));
    const [ic, word] = STATUS[item.status] || STATUS.done;
    const icBox = h("span", "hist-ic");
    icBox.innerHTML = icon(ic);
    const body = h("span", "hist-body");
    body.append(h("span", "hist-text", item.text));
    const acts = item.steps.filter((s) => s.kind === "action").length;
    body.append(h("span", "hist-meta", `${clock(item.at)} · ${duration(item.ms)} · ${acts} step${acts === 1 ? "" : "s"}`));
    const chip = h("span", "hist-chip", item.live ? word : `Preview · ${word}`);
    const chev = h("span", "hist-chev");
    chev.innerHTML = icon("chevron-right");
    head.append(icBox, body, chip, chev);
    head.addEventListener("click", () => {
      openItem = openItem === item.id ? null : item.id;
      renderHistory();
    });
    li.append(head);
    if (openItem === item.id) {
      const more = h("div", "hist-more");
      if (item.summary || item.error) more.append(h("p", "hist-summary", item.summary || item.error));
      const ol = h("ol", "timeline");
      ol.append(...stepRows(item.steps));
      const again = h("button", "btn secondary");
      again.innerHTML = ICON.redo;
      again.append(h("span", "", "Run again"));
      again.addEventListener("click", () => start(item.text, item.live));
      more.append(ol, again);
      li.append(more);
    }
    rows.push(li);
  }
  list.replaceChildren(...rows);
}
$(".history-q").addEventListener("input", (e) => {
  historyQuery = e.target.value;
  renderHistory();
});

// --------------------------------------------------------------- settings
function renderSettings() {
  const p = state.prefs;
  document.querySelectorAll(".set-mode button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.mode === p.mode)));
  document.querySelectorAll(".set-theme button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.theme === p.theme)));
  $(".set-hud").checked = !!p.hud;
  $(".set-hud-pin").checked = !!p.hud_pin;
  $(".hud-pin-row").hidden = !p.hud;
  $(".set-cursor").checked = p.cursor !== false;
  $(".set-listen").checked = p.listen_on_open !== false;
  $(".set-listen-stop").checked = p.listen_until_stop !== false;
  $(".set-wake").checked = p.wake_word !== false;
  $(".set-ask").checked = !!p.ask_first;
  $(".set-speak").checked = p.speak_replies !== false;
  document.querySelectorAll(".set-voice button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.voice === (p.voice || "female"))));
  $(".set-engine").checked = p.engine === "live";
  $(".set-turbo").checked = p.live_turbo !== false;
  $(".set-login").checked = !!p.start_at_login;
  $(".set-rec").checked = !!p.show_in_recordings;
  $(".set-rec").closest(".setting").hidden = state.platform !== "win32";
  $(".set-update").checked = p.auto_update !== false;
  renderUpdate();
  const ext = state.extension || {};
  $(".ext-group").hidden = !ext.bundled && !ext.ready;
  $(".ext-setup").textContent = ext.ready ? "Show folder" : "Set up";
  $(".ext-path").textContent = ext.path || "";
  if (ext.ready) $(".ext-steps").hidden = false;
  $(".set-login").closest(".setting").hidden = state.platform !== "win32";
  document.querySelectorAll(".hotkey-field").forEach((hk) => {
    if (hk.dataset.recording !== "true") hk.textContent = (p[hk.dataset.pref] || "").split("+").map(pretty).join(" + ");
  });
  $(".version").textContent = `Skyhand ${state.version}`;
  renderModelSummary();
}

// The settled model, as a card: who, which model, ready, and Change. The key's
// location moves into "Details". Built from state.model; "Change" clicks models.js's own button.
function renderModelSummary() {
  const card = $(".models-root .models");
  if (!card) return;
  let sum = $(".model-summary", card);
  if (!sum) {
    const head = $(".models-head h3", card);
    sum = h("div", "model-summary");
    sum.innerHTML = `<span class="model-meta"><span class="model-friendly"><span></span><span class="pill-ok"><i></i>Ready</span></span><span class="model-provider"></span></span>
      <button class="btn secondary small model-change" type="button">Change</button>`;
    const det = h("details", "model-details");
    det.innerHTML = `<summary>Details${icon("chevron-down")}</summary><dl></dl>`;
    $(".models-head", card).after(sum, det);
    $(".model-change", sum).addEventListener("click", () => $(".models-change", card).click());
  }
  const m = state.model;
  const plan = String(m.vendor || "").endsWith("-plan");
  $(".model-friendly > span", sum).textContent = friendlyModel(m);
  $(".model-provider", sum).textContent = plan ? `Your ${m.name}` : m.name;
  const rows = [["Model id", m.model && m.model !== "default" ? m.model : "Default"]];
  if (m.key_source) rows.push(["Key", `in ${m.key_source}`]);
  const dl = $(".model-details dl", card);
  dl.replaceChildren(...rows.flatMap(([k, v]) => {
    const dd = h("dd");
    dd.append(h("code", "", v));
    return [h("dt", "", k), dd];
  }));
}
const setPrefs = (values) => post({ type: "prefs.set", values });
document.querySelectorAll(".set-mode button").forEach((b) => b.addEventListener("click", () => { mode = b.dataset.mode; setPrefs({ mode: b.dataset.mode }); }));
document.querySelectorAll(".set-theme button").forEach((b) => b.addEventListener("click", () => setPrefs({ theme: b.dataset.theme })));
$(".set-hud").addEventListener("change", (e) => {
  const on = e.target.checked;
  $(".hud-pin-row").hidden = !on;
  if (!on) setPrefs({ hud: false, hud_pin: false });
  else setPrefs({ hud: true });
});
$(".set-hud-pin").addEventListener("change", (e) => setPrefs({ hud_pin: e.target.checked }));
$(".set-cursor").addEventListener("change", (e) => setPrefs({ cursor: e.target.checked }));
$(".set-listen").addEventListener("change", (e) => setPrefs({ listen_on_open: e.target.checked }));
$(".set-listen-stop").addEventListener("change", (e) => setPrefs({ listen_until_stop: e.target.checked }));
$(".set-wake").addEventListener("change", (e) => setPrefs({ wake_word: e.target.checked }));
$(".set-ask").addEventListener("change", (e) => setPrefs({ ask_first: e.target.checked }));
$(".set-speak").addEventListener("change", (e) => setPrefs({ speak_replies: e.target.checked }));
document.querySelectorAll(".set-voice button").forEach((b) => b.addEventListener("click", () => setPrefs({ voice: b.dataset.voice })));
$(".set-engine").addEventListener("change", (e) => setPrefs({ engine: e.target.checked ? "live" : "loop" }));
$(".set-turbo").addEventListener("change", (e) => setPrefs({ live_turbo: e.target.checked }));
$(".set-login").addEventListener("change", (e) => setPrefs({ start_at_login: e.target.checked }));
$(".set-rec").addEventListener("change", (e) => setPrefs({ show_in_recordings: e.target.checked }));
$(".set-update").addEventListener("change", (e) => setPrefs({ auto_update: e.target.checked }));
$(".update-check").addEventListener("click", () => post({ type: "update.check" }));
$(".update-now").addEventListener("click", () => post({ type: "update.apply" }));
$(".ext-setup").addEventListener("click", () => {
  post({ type: "extension.setup" });
  $(".ext-steps").hidden = false;
});
$(".ext-copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText("chrome://extensions");
    toast("Copied. Paste it in your browser's address bar.");
  } catch {
    toast("Type chrome://extensions in your browser's address bar.");
  }
});

// Updates: what the updater is doing, in one line, and "Update now" once one is ready.
function renderUpdate() {
  const u = state.update || {};
  const line = {
    checking: "Checking for a new version…",
    downloading: `Downloading Skyhand ${u.version}…`,
    ready: `Skyhand ${u.version} is ready. It installs when Skyhand next starts, or now.`,
    installing: `Installing Skyhand ${u.version}. Skyhand restarts by itself.`,
    current: `You have the latest version (${state.version}).`,
    error: `Couldn't update: ${u.error || "unknown error"}`,
  }[u.status] || "New versions download in the background and install when Skyhand next starts.";
  $(".update-line").textContent = u.error && u.status !== "error" ? `${line} ${u.error}` : line;
  $(".update-now").hidden = u.status !== "ready";
  $(".update-now").disabled = !!state.busy;
  $(".update-check").hidden = ["checking", "downloading", "installing", "ready"].includes(u.status);
}
$(".clear").addEventListener("click", () => post({ type: "history.clear" }));

// Shortcut recorder: click, press the keys, done.
document.querySelectorAll(".hotkey-field").forEach((hk) => {
hk.addEventListener("click", () => {
  hk.dataset.recording = "true";
  hk.textContent = "Press the new shortcut…";
});
hk.addEventListener("blur", () => {
  hk.dataset.recording = "false";
  if (state) renderSettings();
});
hk.addEventListener("keydown", (e) => {
  if (hk.dataset.recording !== "true") return;
  e.preventDefault();
  if (e.key === "Escape") return hk.blur();
  const mods = [e.ctrlKey && "ctrl", e.altKey && "alt", e.shiftKey && "shift", e.metaKey && "win"].filter(Boolean);
  const key = e.code === "Space" ? "space" : /^Key[A-Z]$/.test(e.code) ? e.code.slice(3).toLowerCase() : /^Digit\d$/.test(e.code) ? e.code.slice(5) : "";
  if (!key || !mods.length) {
    hk.textContent = mods.length ? mods.map(pretty).join(" + ") + " + …" : "Press the new shortcut…";
    return;
  }
  setPrefs({ [hk.dataset.pref]: [...mods, key].join("+") });
  hk.dataset.recording = "false";
  hk.blur();
});
});

// ---------------------------------------------------------------- voice
function renderVoice() {
  const v = state.voice || {};
  const mic = $(".mic");
  mic.setAttribute("aria-pressed", String(!!v.listening));
  mic.disabled = conn !== "connected" || !state.model.ready;
  mic.title = v.listening ? "Stop listening" : `Talk to Skyhand (${(state.prefs.voice_hotkey || "").split("+").map(pretty).join(" + ")})`;
  mic.style.setProperty("--level", String(v.level || 0));
  const box = $(".voice");
  box.hidden = !v.listening && !v.error;
  box.dataset.state = v.error && !v.listening ? "error" : v.final ? "final" : "listening";
  $(".voice-text").textContent = v.error && !v.listening ? v.error : v.text || v.hint || "Listening… say what you want done.";
  $(".voice-done").hidden = !v.listening;
  keycaps($(".voice-key"), state.prefs.voice_hotkey || "ctrl+alt+space");
  mic.setAttribute("aria-label", mic.title);
}
$(".mic").addEventListener("click", () => post({ type: (state.voice || {}).listening ? "voice.stop" : "voice.start" }));
$(".voice-done").addEventListener("click", () => post({ type: "voice.stop" }));

// ---------------------------------------------------------------- actions
function start(text, live) {
  text = (text ?? $(".prompt").value).trim();
  if (!text) return $(".prompt").focus();
  post({ type: "task.start", text, live: live ?? mode === "live" });
  $(".prompt").value = "";
  autosize();
  setView("run");
}

function autosize() {
  const ta = $(".prompt");
  ta.style.height = "auto";
  ta.style.height = Math.min(ta.scrollHeight, 220) + "px";
}

$(".prompt").addEventListener("input", autosize);
$(".prompt").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    start();
  }
});
$(".run").addEventListener("click", () => start());
$(".task .stop").addEventListener("click", () => post({ type: "task.stop" }));
$(".steps-toggle").addEventListener("click", (e) => {
  stepsOpen = !stepsOpen;
  e.currentTarget.setAttribute("aria-expanded", String(stepsOpen));
});
// A hairline under the header once the page scrolls under it.
$("main").addEventListener("scroll", (e) => ($(".bar").dataset.scrolled = String(e.currentTarget.scrollTop > 2)), { passive: true });
$(".task .again").addEventListener("click", () => state.task && start(state.task.text, state.task.live));
$(".task .allow").addEventListener("click", () => state.task.confirm && post({ type: "confirm.reply", id: state.task.confirm.id, ok: true }));
$(".task .deny").addEventListener("click", () => state.task.confirm && post({ type: "confirm.reply", id: state.task.confirm.id, ok: false }));
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && view === "run" && !(state && state.task && !state.task.endedAt)) post({ type: "window.hide" });
});

let toastTimer;
function toast(text) {
  const el = $(".toast");
  el.textContent = text;
  el.dataset.show = "true";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.dataset.show = "false"), 3500);
}

setView(params.get("view") || [...params.keys()].find((k) => ["run", "history", "settings"].includes(k)) || "run");
connect();
