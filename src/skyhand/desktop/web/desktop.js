// Skyhand desktop app window. Talks to the app over /v1/app on this computer.
// Same look and step words as the extension (app.css, format.js, models.js are shared copies).
import { duration } from "./format.js";
import { mountModels } from "./models.js";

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
const EXAMPLES = [
  "Open Notepad and write a short thank-you note",
  "Turn on dark mode in Windows settings",
  "Open the Downloads folder and sort it by date",
  "Find tomorrow's weather in the browser",
];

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
  document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === v)));
  if (v === "history") post({ type: "history.get" });
  if (v === "settings" && models) models.refresh();
  if (v === "run") $(".prompt").focus();
}
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => setView(b.dataset.tab)));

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

function renderChip() {
  const chip = $(".chip");
  const noModel = state && !state.model.ready;
  chip.dataset.state = conn === "connected" ? (noModel ? "connecting" : "connected") : conn === "unpaired" ? "unpaired" : "connecting";
  $(".chip-text").textContent =
    conn === "unpaired" ? "Reopen from the tray" : conn !== "connected" ? "Connecting" : noModel ? "Choose a model" : state.model.model.split("/").pop();
  chip.title = state ? `${state.model.name} · ${state.model.model}` : "";
}

function renderComposer() {
  document.querySelectorAll(".composer .seg button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.mode === mode)));
  const busy = state.task && !state.task.endedAt;
  const noModel = !state.model.ready;
  $(".run").disabled = busy || conn !== "connected" || noModel;
  $(".run-label").textContent = busy ? "Working…" : mode === "live" ? "Run" : "Preview";
  const notice = $(".notice");
  notice.hidden = !noModel && conn === "connected";
  notice.textContent = conn === "unpaired" ? "This window has expired. Open Skyhand from its tray icon." : noModel ? "Connect a model to start: Settings → Model." : "Connecting…";
  const chips = $(".examples");
  if (!chips.childElementCount) {
    const recent = (state.recent || []).slice(0, 2);
    for (const ex of [...recent, ...EXAMPLES].slice(0, 3)) {
      const b = h("button", "example", ex);
      b.addEventListener("click", () => {
        $(".prompt").value = ex;
        autosize();
        $(".prompt").focus();
      });
      chips.append(b);
    }
  }
  $(".open-key").textContent = (state.prefs.hotkey || "ctrl+shift+space").split("+").map(pretty).join(" ");
}

const pretty = (k) => ({ ctrl: "Ctrl", shift: "Shift", alt: "Alt", win: "Win", space: "Space", enter: "Enter" })[k] || k.toUpperCase();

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
  list.replaceChildren(...t.steps.slice(-80).map(stepRow));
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

function ago(ts) {
  const s = (Date.now() - ts) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(ts).toLocaleDateString();
}

function renderHistory() {
  const list = $(".history-list");
  $(".history-empty").hidden = items.length > 0;
  $(".clear").hidden = items.length === 0;
  list.replaceChildren(
    ...items.map((item) => {
      const li = h("li", `hist ${item.status}`);
      const head = h("button", "hist-head");
      const body = h("span", "hist-body");
      body.append(h("span", "hist-text", item.text));
      const acts = item.steps.filter((s) => s.kind === "action").length;
      body.append(h("span", "hist-meta", `${item.live ? "" : "Preview · "}${acts} steps · ${duration(item.ms)} · ${ago(item.at)}`));
      head.append(h("span", "hist-dot"), body);
      head.addEventListener("click", () => {
        openItem = openItem === item.id ? null : item.id;
        renderHistory();
      });
      li.append(head);
      if (openItem === item.id) {
        const more = h("div", "hist-more");
        if (item.summary || item.error) more.append(h("p", "hist-summary", item.summary || item.error));
        const ol = h("ol", "timeline");
        ol.append(...item.steps.map(stepRow));
        const again = h("button", "btn ghost");
        again.innerHTML = ICON.redo;
        again.append(h("span", "", "Run again"));
        again.addEventListener("click", () => start(item.text, item.live));
        more.append(ol, again);
        li.append(more);
      }
      return li;
    })
  );
}

// --------------------------------------------------------------- settings
function renderSettings() {
  const p = state.prefs;
  document.querySelectorAll(".set-mode button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.mode === p.mode)));
  document.querySelectorAll(".set-theme button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.theme === p.theme)));
  $(".set-hud").checked = !!p.hud;
  $(".set-cursor").checked = p.cursor !== false;
  $(".set-listen").checked = p.listen_on_open !== false;
  $(".set-wake").checked = p.wake_word !== false;
  $(".set-ask").checked = !!p.ask_first;
  $(".set-speak").checked = p.speak_replies !== false;
  $(".set-login").checked = !!p.start_at_login;
  $(".set-login").closest(".setting").hidden = state.platform !== "win32";
  document.querySelectorAll(".hotkey-field").forEach((hk) => {
    if (hk.dataset.recording !== "true") hk.textContent = (p[hk.dataset.pref] || "").split("+").map(pretty).join(" + ");
  });
  $(".version").textContent = `Skyhand ${state.version}`;
}
const setPrefs = (values) => post({ type: "prefs.set", values });
document.querySelectorAll(".set-mode button").forEach((b) => b.addEventListener("click", () => { mode = b.dataset.mode; setPrefs({ mode: b.dataset.mode }); }));
document.querySelectorAll(".set-theme button").forEach((b) => b.addEventListener("click", () => setPrefs({ theme: b.dataset.theme })));
$(".set-hud").addEventListener("change", (e) => setPrefs({ hud: e.target.checked }));
$(".set-cursor").addEventListener("change", (e) => setPrefs({ cursor: e.target.checked }));
$(".set-listen").addEventListener("change", (e) => setPrefs({ listen_on_open: e.target.checked }));
$(".set-wake").addEventListener("change", (e) => setPrefs({ wake_word: e.target.checked }));
$(".set-ask").addEventListener("change", (e) => setPrefs({ ask_first: e.target.checked }));
$(".set-speak").addEventListener("change", (e) => setPrefs({ speak_replies: e.target.checked }));
$(".set-login").addEventListener("change", (e) => setPrefs({ start_at_login: e.target.checked }));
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
  const vk = $(".voice-key");
  if (vk) vk.textContent = (state.prefs.voice_hotkey || "ctrl+alt+space").split("+").map(pretty).join(" ");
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
