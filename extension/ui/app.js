// Side panel and toolbar popup (same code; the popup is the compact layout).
import { duration } from "./format.js";
import { mountModels } from "./models.js";

const compact = document.body.classList.contains("compact");
const $ = (s, r = document) => r.querySelector(s);
const h = (tag, cls, text) => {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text != null) el.textContent = text;
  return el;
};
const ICON = {
  click: '<svg viewBox="0 0 24 24"><path d="M9 9l10 4-4.2 1.6L13 19z"/><path d="M5 3v3M3 5h3M9.5 4.5l-1 1M4.5 9.5l1-1"/></svg>',
  type: '<svg viewBox="0 0 24 24"><rect x="3" y="6" width="18" height="12" rx="2"/><path d="M7 10h.01M11 10h.01M15 10h.01M7 14h10"/></svg>',
  key: '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="16" rx="3"/><path d="M9 15l3-6 3 6M10 13h4"/></svg>',
  globe: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.7 3.8 5.7 3.8 9S14.5 18.3 12 21c-2.5-2.7-3.8-5.7-3.8-9S9.5 5.7 12 3z"/></svg>',
  scroll: '<svg viewBox="0 0 24 24"><rect x="7" y="3" width="10" height="18" rx="5"/><path d="M12 7v4"/></svg>',
  pointer: '<svg viewBox="0 0 24 24"><path d="M5 3l14 7-6 2-2 6z"/></svg>',
  drag: '<svg viewBox="0 0 24 24"><path d="M5 9l-3 3 3 3M19 9l3 3-3 3M2 12h20"/></svg>',
  clock: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
  say: '<svg viewBox="0 0 24 24"><path d="M4 5h16v11H9l-5 4z"/></svg>',
  note: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/></svg>',
  dot: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/></svg>',
  check: '<svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
  x: '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>',
  redo: '<svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7"/></svg>',
};

let state = null;
let history = [];
let logLines = [];
let view = "run";
let mode = "live";
let openHistory = null;
let timer = null;

// ------------------------------------------------------------------ wiring
const port = chrome.runtime.connect({ name: "ui" });
// models.* requests carry an id; the brain echoes it on the reply.
const waiting = new Map();
const modelListeners = [];
let rid = 0;
const modelsApi = {
  request(msg) {
    const id = `ui${++rid}`;
    return new Promise((resolve, reject) => {
      waiting.set(id, resolve);
      port.postMessage({ ...msg, rid: id });
      setTimeout(() => waiting.delete(id) && reject(new Error("Skyhand did not answer. Is it running?")), 25000);
    });
  },
  on: (fn) => modelListeners.push(fn),
  openUrl: (url) => port.postMessage({ type: "open.url", url }),
};
let models = null;
port.onMessage.addListener((m) => {
  if (String(m.type).startsWith("models.")) {
    if (m.rid && waiting.has(m.rid)) {
      waiting.get(m.rid)(m);
      waiting.delete(m.rid);
    }
    modelListeners.forEach((fn) => fn(m));
    return;
  }
  if (m.type === "state") {
    const first = !state;
    state = m;
    if (first) {
      mode = m.settings.mode || "live";
      if ((m.conn === "unpaired" || (m.model && !m.model.ready)) && !compact) setView("settings");
      fillSettings();
    }
    if ($(".models-root") && m.conn === "connected" && !models) models = mountModels($(".models-root"), modelsApi);
    render();
  } else if (m.type === "history") {
    history = m.items;
    renderHistory();
  } else if (m.type === "log") {
    logLines.push(m.text);
    if (logLines.length > 400) logLines.shift();
    renderLog();
  } else if (m.type === "log.all") {
    logLines = m.lines || [];
    renderLog();
  } else if (m.type === "toast") toast(m.text);
});
const post = (m) => port.postMessage(m);

// Voice: Skyhand listens with this computer's microphone and starts as soon as it understands.
function renderVoice() {
  const mic = $(".mic");
  if (!mic) return;
  const v = state.voice || {};
  mic.setAttribute("aria-pressed", String(!!v.listening));
  mic.disabled = state.conn !== "connected" || (state.model && !state.model.ready);
  mic.title = v.listening ? "Stop listening" : "Talk to Skyhand";
  mic.style.setProperty("--level", String(v.level || 0));
  const box = $(".voice");
  box.hidden = !v.listening && !v.error;
  box.dataset.state = v.error && !v.listening ? "error" : v.final ? "final" : "listening";
  $(".voice-text").textContent = v.error && !v.listening ? v.error : v.text || v.hint || "Listening… say what you want done.";
  $(".voice-done").hidden = !v.listening;
}
$(".mic")?.addEventListener("click", () => post({ type: (state && state.voice || {}).listening ? "voice.stop" : "voice.start" }));
$(".voice-done")?.addEventListener("click", () => post({ type: "voice.stop" }));

function setView(v) {
  view = v;
  document.querySelectorAll("[data-view]").forEach((el) => (el.hidden = el.dataset.view !== v));
  document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === v)));
  if (v === "history") post({ type: "history.get" });
}
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => setView(b.dataset.tab)));

// ----------------------------------------------------------------- render
function render() {
  const s = state.settings;
  const dark = s.theme === "dark" || (s.theme !== "light" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  renderChip();
  renderComposer();
  renderVoice();
  renderTask();
  renderSettingsStatus();
}

function renderChip() {
  const chip = $(".chip");
  chip.dataset.state = state.conn;
  $(".chip-text").textContent =
    state.conn === "connected"
      ? state.model && !state.model.ready ? "Choose a model" : state.provider ? state.provider.split(":").pop().split("/").pop() : "Connected"
      : state.conn === "unpaired" ? "Not connected" : state.conn === "connecting" ? "Connecting" : "Skyhand offline";
  if (state.conn === "connected" && state.model && !state.model.ready) chip.dataset.state = "connecting";
  chip.title = state.connError || (state.conn === "connected" ? `Connected · ${state.provider}` : "");
}

function renderComposer() {
  document.querySelectorAll(".composer .seg button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.mode === mode)));
  const busy = state.task && !state.task.endedAt;
  const noModel = state.conn === "connected" && state.model && !state.model.ready;
  $(".run").disabled = busy || state.conn !== "connected" || noModel;
  $(".run-label").textContent = busy ? "Working…" : mode === "live" ? "Run" : "Preview";
  const notice = $(".notice");
  notice.hidden = state.conn === "connected" && !noModel;
  notice.textContent = noModel ? "Connect a model to start: Settings → Model."
    : state.conn === "unpaired" ? "Connect Skyhand to start: open Settings."
    : state.conn === "connecting" ? "Connecting to Skyhand…" : "Start Skyhand on this computer (the Skyhand app, or skyhand serve).";
  const chips = $(".examples");
  if (chips && !chips.childElementCount) {
    for (const ex of ["Summarize this page in 3 bullets", "Find the pricing page", "Fill this form with test data"]) {
      const b = h("button", "example", ex);
      b.addEventListener("click", () => {
        $(".prompt").value = ex;
        autosize();
        $(".prompt").focus();
      });
      chips.append(b);
    }
  }
}

function stepRow(s) {
  const li = h("li", `step ${s.kind || "action"} ${s.status || ""}`);
  const ic = h("span", "step-ic");
  ic.innerHTML = ICON[s.kind === "say" ? "say" : s.kind === "note" ? "note" : s.icon] || ICON.dot;
  li.append(ic, h("span", "step-label", s.label));
  if ((s.kind || "action") === "action") {
    // how long the step took, like a flight log: speed is the product
    li.append(h("span", "step-ms", s.ms != null && s.status !== "running" ? (s.ms < 1000 ? `${s.ms} ms` : `${(s.ms / 1000).toFixed(1)} s`) : ""));
    const st = h("span", "step-st");
    st.innerHTML = s.status === "done" ? ICON.check : s.status === "error" ? ICON.x : '<i class="spin"></i>';
    li.append(st);
    if (s.error) li.append(h("div", "step-err", s.error));
  }
  return li;
}

function renderTask() {
  const t = state.task;
  const card = $(".task");
  card.hidden = !t;
  $(".empty").hidden = !!t;
  if (!t) return;
  card.dataset.status = t.status;
  card.dataset.ended = String(!!t.endedAt);
  card.dataset.preview = String(!t.live);
  $(".task-phase").textContent = t.phase || "Working";
  $(".task-text").textContent = t.text;
  const list = $(".task .timeline");
  list.replaceChildren(...t.steps.slice(compact ? -4 : -80).map(stepRow));
  list.scrollTop = list.scrollHeight;
  const sum = $(".task-summary");
  sum.textContent = t.endedAt ? t.summary || t.error || (t.status === "stopped" ? "Stopped." : "") : "";
  sum.hidden = !sum.textContent;
  const c = t.confirm;
  const box = $(".task .confirm");
  box.hidden = !c;
  if (c) {
    $(".confirm-text", box).textContent = c.text;
    $(".confirm-reason", box).textContent = c.reason || "";
  }
  tick();
  clearInterval(timer);
  if (!t.endedAt) timer = setInterval(tick, 100);
}

function tick() {
  const t = state && state.task;
  if (t) $(".task-time").textContent = duration((t.endedAt || Date.now()) - t.startedAt);
}

function renderLog() {
  const pre = $(".log pre");
  if (!pre) return;
  pre.textContent = logLines.join("\n");
  pre.scrollTop = pre.scrollHeight;
}

function ago(ts) {
  const s = (Date.now() - ts) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(ts).toLocaleDateString();
}

function renderHistory() {
  const list = $(".history-list");
  if (!list) return;
  $(".history-empty").hidden = history.length > 0;
  $(".clear").hidden = history.length === 0;
  list.replaceChildren(
    ...history.map((item) => {
      const li = h("li", `hist ${item.status}`);
      const head = h("button", "hist-head");
      const dot = h("span", "hist-dot");
      const body = h("span", "hist-body");
      body.append(h("span", "hist-text", item.text));
      const acts = item.steps.filter((s) => s.kind === "action").length;
      body.append(h("span", "hist-meta", `${item.live ? "" : "Preview · "}${acts} steps · ${duration(item.ms)} · ${ago(item.at)}`));
      head.append(dot, body);
      head.addEventListener("click", () => {
        openHistory = openHistory === item.id ? null : item.id;
        renderHistory();
      });
      li.append(head);
      if (openHistory === item.id) {
        const more = h("div", "hist-more");
        if (item.summary || item.error) more.append(h("p", "hist-summary", item.summary || item.error));
        const ol = h("ol", "timeline");
        ol.append(...item.steps.map(stepRow));
        const again = h("button", "btn ghost");
        again.innerHTML = ICON.redo;
        again.append(h("span", "", "Run again on this tab"));
        again.addEventListener("click", () => start(item.text, item.live));
        more.append(ol, again);
        li.append(more);
      }
      return li;
    })
  );
}

// --------------------------------------------------------------- settings
function fillSettings() {
  const s = state.settings;
  if (!$(".set-url")) return;
  $(".set-url").value = s.brainUrl;
  $(".set-token").placeholder = s.token ? "Saved · paste a new code to replace it" : "Paste the code from skyhand serve";
  $(".set-cursor").checked = s.cursor !== false;
  document.querySelectorAll(".set-mode button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.mode === s.mode)));
  document.querySelectorAll(".set-theme button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.theme === s.theme)));
  document.querySelectorAll(".corner").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.corner === s.hudCorner)));
}

function renderSettingsStatus() {
  const el = $(".pair-status");
  if (!el) return;
  el.dataset.state = state.conn;
  el.textContent =
    state.conn === "connected" ? `Connected${state.auto === "yes" ? " automatically" : ""} to Skyhand on ${/127\.0\.0\.1|localhost/.test(state.settings.brainUrl) ? "this computer" : new URL(state.settings.brainUrl.replace(/^ws/, "http")).host}` : state.conn === "unpaired" ? state.connError || "Not paired yet" : state.conn === "connecting" ? "Connecting…" : state.connError || "Offline";
  fillSettings();
}

function setSetting(values) {
  post({ type: "settings.set", values });
}

if ($(".set-url")) {
  $(".pair-save").addEventListener("click", () => {
    const values = { brainUrl: $(".set-url").value.trim() || "ws://127.0.0.1:8765/v1/extension" };
    const tok = $(".set-token").value.trim();
    if (tok) values.token = tok;
    $(".set-token").value = "";
    setSetting(values);
    post({ type: "reconnect" });
  });
  $(".reconnect").addEventListener("click", () => post({ type: "reconnect" }));
  $(".set-cursor").addEventListener("change", (e) => setSetting({ cursor: e.target.checked }));
  document.querySelectorAll(".set-mode button").forEach((b) => b.addEventListener("click", () => setSetting({ mode: b.dataset.mode })));
  document.querySelectorAll(".set-theme button").forEach((b) => b.addEventListener("click", () => setSetting({ theme: b.dataset.theme })));
  document.querySelectorAll(".corner").forEach((b) => b.addEventListener("click", () => setSetting({ hudCorner: b.dataset.corner })));
  $(".shortcut-change").addEventListener("click", () => chrome.tabs.create({ url: "chrome://extensions/shortcuts" }));
  chrome.commands.getAll().then((cmds) => {
    const c = cmds.find((x) => x.name === "open-palette");
    document.querySelectorAll(".shortcut-key").forEach((k) => (k.textContent = (c && c.shortcut) || "Not set"));
  });
  $(".version").textContent = `Skyhand ${chrome.runtime.getManifest().version}`;
  $(".clear").addEventListener("click", () => post({ type: "history.clear" }));
}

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
  ta.style.height = Math.min(ta.scrollHeight, compact ? 120 : 200) + "px";
}

$(".prompt").addEventListener("input", autosize);
$(".prompt").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey || (compact && !e.shiftKey))) {
    e.preventDefault();
    start();
  }
});
$(".run").addEventListener("click", () => start());
document.querySelectorAll(".composer .seg button").forEach((b) =>
  b.addEventListener("click", () => {
    mode = b.dataset.mode;
    renderComposer();
  })
);
$(".task .stop").addEventListener("click", () => post({ type: "task.stop" }));
$(".task .again").addEventListener("click", () => state.task && start(state.task.text, state.task.live));
$(".task .allow").addEventListener("click", () => state.task.confirm && post({ type: "confirm.reply", id: state.task.confirm.id, ok: true }));
$(".task .deny").addEventListener("click", () => state.task.confirm && post({ type: "confirm.reply", id: state.task.confirm.id, ok: false }));

const paletteBtn = $(".open-palette");
if (paletteBtn)
  paletteBtn.addEventListener("click", () => {
    post({ type: "palette.open" });
    setTimeout(() => window.close(), 60);
  });
const panelBtn = $(".open-panel");
if (panelBtn)
  panelBtn.addEventListener("click", async () => {
    try {
      await chrome.sidePanel.open({ windowId: (await chrome.windows.getCurrent()).id });
      window.close();
    } catch {
      post({ type: "panel.open" });
    }
  });

let toastTimer;
function toast(text) {
  const el = $(".toast");
  el.textContent = text;
  el.dataset.show = "true";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.dataset.show = "false"), 3000);
}

if (/Mac/i.test(navigator.platform)) document.querySelectorAll(".hint kbd:first-child").forEach((k) => (k.textContent = "⌘"));
setView("run");
$(".prompt").focus();
