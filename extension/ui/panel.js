// Skyhand side panel: a conversation with the agent that works on your tab.
// Each message you send is a task on the current tab; its reply is what the
// agent said and did. The popup keeps its compact layout in app.js.
import { duration } from "./format.js";
import { renderMarkdown, plainText } from "./markdown.js";
import { mountModels } from "./models.js";
import { Waveform } from "./waveform.js";

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const h = (tag, cls, text) => {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (text != null) el.textContent = text;
  return el;
};
const svg = (paths) => `<svg viewBox="0 0 24 24">${paths}</svg>`;
const ICON = {
  click: svg('<path d="M9 9l10 4-4.2 1.6L13 19z"/><path d="M5 3v3M3 5h3M9.5 4.5l-1 1M4.5 9.5l1-1"/>'),
  type: svg('<rect x="3" y="6" width="18" height="12" rx="2"/><path d="M7 10h.01M11 10h.01M15 10h.01M7 14h10"/>'),
  key: svg('<rect x="4" y="4" width="16" height="16" rx="3"/><path d="M9 15l3-6 3 6M10 13h4"/>'),
  globe: svg('<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.7 3.8 5.7 3.8 9S14.5 18.3 12 21c-2.5-2.7-3.8-5.7-3.8-9S9.5 5.7 12 3z"/>'),
  scroll: svg('<rect x="7" y="3" width="10" height="18" rx="5"/><path d="M12 7v4"/>'),
  pointer: svg('<path d="M5 3l14 7-6 2-2 6z"/>'),
  drag: svg('<path d="M5 9l-3 3 3 3M19 9l3 3-3 3M2 12h20"/>'),
  clock: svg('<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'),
  say: svg('<path d="M4 5h16v11H9l-5 4z"/>'),
  note: svg('<circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/>'),
  dot: svg('<circle cx="12" cy="12" r="3"/>'),
  check: svg('<path d="M5 12.5l4.5 4.5L19 7.5"/>'),
  x: svg('<path d="M6 6l12 12M18 6L6 18"/>'),
  copy: svg('<rect x="8" y="8" width="12" height="12" rx="2.5"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>'),
  redo: svg('<path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7"/>'),
  file: svg('<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>'),
  shield: svg('<path d="M12 3l8 3v6c0 4.5-3.4 8.2-8 9-4.6-.8-8-4.5-8-9V6z"/><path d="M12 8v5M12 16h.01"/>'),
  chevron: svg('<path d="M9 6l6 6-6 6"/>'),
  mic: svg('<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>'),
};
const RUNNING = new Set(["starting", "running", "thinking", "acting"]);

let state = null;
let history = [];
let view = "chat";
let openHistory = null;
let files = []; // attachments waiting to be sent
let speaking = false;
let voiceDismissed = "";
let models = null;
let timer = null;
const turnCache = new Map(); // finished turn id -> element (they never change)
let knownIds = null; // finished turns that existed when the panel opened (never read those aloud)

// ------------------------------------------------------------------ wiring
const port = chrome.runtime.connect({ name: "ui" });
const waiting = new Map();
const modelListeners = [];
let rid = 0;
const modelsApi = {
  request(msg) {
    const id = `sp${++rid}`;
    return new Promise((resolve, reject) => {
      waiting.set(id, resolve);
      port.postMessage({ ...msg, rid: id });
      setTimeout(() => waiting.delete(id) && reject(new Error("Skyhand did not answer. Is it running?")), 25000);
    });
  },
  on: (fn) => modelListeners.push(fn),
  openUrl: (url) => port.postMessage({ type: "open.url", url }),
};
const post = (m) => port.postMessage(m);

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
      knownIds = new Set((m.thread || []).map((t) => t.id));
      fillSettings();
    }
    if (m.conn === "connected" && !models) models = mountModels($(".models-root"), modelsApi);
    render();
  } else if (m.type === "history") {
    history = m.items;
    renderHistory();
  } else if (m.type === "toast") toast(m.text);
});

// ------------------------------------------------------------------- views
function setView(v) {
  view = v;
  $$("[data-view]").forEach((el) => (el.hidden = el.dataset.view !== v));
  if (v === "history") post({ type: "history.get" });
  if (v === "chat") requestAnimationFrame(() => scrollToEnd(true));
  closeMenu();
}

const menu = $(".sp-menu");
const menuBtn = $(".sp-menu-btn");
function closeMenu() {
  menu.hidden = true;
  menuBtn.setAttribute("aria-expanded", "false");
}
menuBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  const open = menu.hidden;
  menu.hidden = !open;
  menuBtn.setAttribute("aria-expanded", String(open));
  if (open) $("button", menu).focus();
});
document.addEventListener("click", (e) => !menu.contains(e.target) && closeMenu());
menu.addEventListener("keydown", (e) => {
  const items = $$("button", menu);
  const i = items.indexOf(document.activeElement);
  if (e.key === "ArrowDown") items[(i + 1) % items.length].focus();
  else if (e.key === "ArrowUp") items[(i - 1 + items.length) % items.length].focus();
  else if (e.key === "Escape") {
    closeMenu();
    menuBtn.focus();
  } else return;
  e.preventDefault();
});
$$("[data-go]", menu).forEach((b) => b.addEventListener("click", () => setView(b.dataset.go)));
$(".sp-palette").addEventListener("click", () => {
  closeMenu();
  post({ type: "palette.open" });
});
$$(".sp-back").forEach((b) => b.addEventListener("click", () => setView("chat")));
$(".sp-new").addEventListener("click", () => {
  if (busy()) return toast("Skyhand is still working. Stop it first, or wait until it's done.");
  post({ type: "thread.new" });
  files = [];
  renderFiles();
  setView("chat");
  input.focus();
});

// ----------------------------------------------------------------- render
const busy = () => !!(state && state.task && !state.task.endedAt);
const noModel = () => state.conn === "connected" && state.model && !state.model.ready;

function render() {
  const s = state.settings;
  const dark = s.theme === "dark" || (s.theme !== "light" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  renderStatus();
  renderNotice();
  renderThread();
  renderComposer();
  renderVoice();
  renderSettingsStatus();
}

function renderStatus() {
  const el = $(".sp-status");
  let st = state.conn;
  let text =
    st === "connected" ? (state.provider ? state.provider.split(":").pop().split("/").pop() : "Ready")
    : st === "unpaired" ? "Not connected" : st === "connecting" ? "Connecting" : "Offline";
  if (st === "connected" && noModel()) [st, text] = ["connecting", "Choose a model"];
  el.dataset.state = st;
  $(".sp-status-text").textContent = text;
  el.title = state.connError || (state.conn === "connected" ? `Connected · ${state.provider}` : "");
}

function renderNotice() {
  const box = $(".sp-notice");
  const act = $(".sp-notice-act");
  let text = "";
  let action = null;
  if (state.conn === "connected" && noModel()) [text, action] = ["Connect a model to start.", "Choose a model"];
  else if (state.conn === "unpaired") [text, action] = ["Skyhand isn't connected to this browser yet.", "Connect"];
  else if (state.conn === "connecting") text = "Connecting to Skyhand…";
  else if (state.conn !== "connected") [text, action] = ["Start Skyhand on this computer: the Skyhand app, or skyhand serve.", "Settings"];
  box.hidden = !text;
  $(".sp-notice-text").textContent = text;
  act.hidden = !action;
  if (action) act.textContent = action;
}
$(".sp-notice-act").addEventListener("click", () => setView("settings"));

// ----------------------------------------------------------------- thread
const scroller = $(".sp-scroll");
const thread = $(".sp-thread");
let stick = true;
scroller.addEventListener("scroll", () => {
  stick = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80;
  $(".sp-jump").hidden = stick;
});
function scrollToEnd(force) {
  if (force || stick) scroller.scrollTop = scroller.scrollHeight;
}
$(".sp-jump").addEventListener("click", () => {
  scroller.scrollTo({ top: scroller.scrollHeight, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
});

function replyText(t) {
  const says = (t.says || []).filter(Boolean);
  const parts = [...says];
  const summary = (t.summary || "").trim();
  const ended = !!(t.endedAt || t.at);
  if (ended && t.status === "done" && summary && !says.some((s) => s.includes(summary)) && summary.toLowerCase() !== "done") parts.push(summary);
  return parts.join("\n\n");
}

function friendlyEnd(t) {
  if (t.status === "done" || RUNNING.has(t.status)) return "";
  if (t.status === "stopped") return "Stopped.";
  const head = t.phase && !/^(Done|Stopped|Starting)$/.test(t.phase) ? t.phase : "Something went wrong";
  return t.error ? `${head}. ${t.error}` : `${head}.`;
}

function stepRow(s) {
  const li = h("li", `step ${s.kind || "action"} ${s.status || ""}`);
  const ic = h("span", "step-ic");
  ic.innerHTML = ICON[s.kind === "say" ? "say" : s.kind === "note" ? "note" : s.icon] || ICON.dot;
  li.append(ic, h("span", "step-label", s.label));
  if ((s.kind || "action") === "action") {
    li.append(h("span", "step-ms", s.ms != null && s.status !== "running" ? (s.ms < 1000 ? `${s.ms} ms` : `${(s.ms / 1000).toFixed(1)} s`) : ""));
    const st = h("span", "step-st");
    st.innerHTML = s.status === "done" ? ICON.check : s.status === "error" ? ICON.x : '<i class="spin"></i>';
    li.append(st);
    if (s.error) li.append(h("div", "step-err", s.error));
  }
  return li;
}

function fileChips(list, removable) {
  const wrap = h("div", "sp-chips");
  for (const f of list) {
    const chip = h("span", `sp-chip ${f.kind}`);
    if (f.kind === "image" && f.thumb) {
      const img = h("img");
      img.src = f.thumb;
      img.alt = "";
      chip.append(img);
    } else {
      const ic = h("span", "sp-chip-ic");
      ic.innerHTML = ICON.file;
      chip.append(ic);
    }
    chip.append(h("span", "sp-chip-name", f.name));
    if (removable) {
      const x = h("button", "sp-chip-x");
      x.type = "button";
      x.innerHTML = ICON.x;
      x.setAttribute("aria-label", `Remove ${f.name}`);
      x.addEventListener("click", () => {
        files = files.filter((g) => g !== f);
        renderFiles();
        input.focus();
      });
      chip.append(x);
    }
    wrap.append(chip);
  }
  return wrap;
}

function turnEl(t, live) {
  const el = h("article", "turn");
  el.dataset.id = t.id;
  // you
  const you = h("div", "msg-you");
  if (t.files && t.files.length) you.append(fileChips(t.files, false));
  const bubble = h("div", "msg-you-text", t.text);
  you.append(bubble);
  if (t.voice) {
    const v = h("span", "msg-voice");
    v.innerHTML = ICON.mic;
    v.title = "Asked by voice";
    you.append(v);
  }
  el.append(you);

  // Skyhand
  const running = live && RUNNING.has(t.status) && !t.endedAt;
  const ai = h("div", "msg-ai");
  ai.dataset.state = running ? "running" : t.status;
  if (running) {
    const head = h("div", "ai-head");
    head.append(h("span", "ai-beacon"), h("span", "ai-phase", t.phase || "Working"), h("span", "ai-time"));
    ai.append(head);
  }
  if (running && t.confirm) {
    const c = h("div", "ai-confirm");
    const ch = h("div", "ai-confirm-head");
    ch.innerHTML = ICON.shield;
    ch.append(h("span", "", "Allow this step?"));
    c.append(ch, h("div", "ai-confirm-text", t.confirm.text));
    if (t.confirm.reason) c.append(h("div", "ai-confirm-reason", t.confirm.reason));
    const row = h("div", "ai-confirm-actions");
    const skip = h("button", "btn ghost", "Skip");
    const allow = h("button", "btn primary", "Allow");
    skip.addEventListener("click", () => post({ type: "confirm.reply", id: t.confirm.id, ok: false }));
    allow.addEventListener("click", () => post({ type: "confirm.reply", id: t.confirm.id, ok: true }));
    row.append(skip, allow);
    c.append(row);
    ai.append(c);
  }
  const reply = replyText(t);
  if (reply) {
    const body = h("div", "ai-text md");
    body.innerHTML = renderMarkdown(reply);
    ai.append(body);
  }
  const end = friendlyEnd(t);
  if (end && !running) ai.append(h("p", "ai-end", end));

  const actions = (t.steps || []).filter((s) => (s.kind || "action") === "action");
  if (t.steps && t.steps.length) {
    const det = h("details", "ai-steps");
    det.open = running;
    const sum = h("summary");
    const chev = h("span", "ai-steps-chev");
    chev.innerHTML = ICON.chevron;
    const n = actions.length;
    sum.append(chev, h("span", "", n ? `${n} step${n === 1 ? "" : "s"}` : "Details"));
    if (!running && t.ms) sum.append(h("span", "ai-steps-time", duration(t.ms)));
    if (t.live === false) sum.append(h("span", "ai-preview", "Preview"));
    const ol = h("ol", "timeline");
    ol.append(...t.steps.slice(-80).map(stepRow));
    det.append(sum, ol);
    ai.append(det);
  } else if (running) {
    ai.append(h("div", "ai-thinking", ""));
  }

  if (!running) {
    const bar = h("div", "ai-actions");
    if (reply || end) {
      const copy = h("button", "ai-act");
      copy.type = "button";
      copy.innerHTML = ICON.copy;
      copy.title = "Copy reply";
      copy.setAttribute("aria-label", "Copy reply");
      copy.addEventListener("click", async () => {
        await navigator.clipboard.writeText(plainText(reply || end));
        copy.dataset.done = "true";
        setTimeout(() => delete copy.dataset.done, 1200);
      });
      bar.append(copy);
    }
    const again = h("button", "ai-act");
    again.type = "button";
    again.innerHTML = ICON.redo;
    again.title = "Run again on this tab";
    again.setAttribute("aria-label", "Run again on this tab");
    again.addEventListener("click", () => send(t.text, t.live));
    bar.append(again);
    ai.append(bar);
  }
  el.append(ai);
  return el;
}

let liveSig = "";
// Empty conversation: a greeting and a few things to try (your recent ones first).
const SUGGEST = ["Summarize this page", "Find the contact email on this site", "Fill in this form from my notes"];
let helloSig = "";
function renderHello(show) {
  $(".sp-hello").hidden = !show;
  if (!show) return;
  const list = [...new Set([...(state.recent || []), ...SUGGEST])].slice(0, 4);
  if (list.join("\n") === helloSig) return;
  helloSig = list.join("\n");
  $(".sp-sugg").replaceChildren(...list.map((text) => {
    const b = h("button", "sp-sugg-item");
    b.type = "button";
    b.setAttribute("role", "listitem");
    b.append(h("span", "sp-sugg-text", text));
    const arrow = h("span", "sp-sugg-arrow");
    arrow.innerHTML = '<svg viewBox="0 0 24 24"><path d="M5 12h14M13 6l6 6-6 6"/></svg>';
    b.append(arrow);
    b.addEventListener("click", () => {
      input.value = text;
      autosize();
      renderComposer();
      input.focus();
    });
    return b;
  }));
}

function renderThread() {
  const items = state.thread || [];
  const t = state.task;
  const showLive = !!(t && !t.endedAt);
  thread.hidden = !items.length && !showLive;
  renderHello(thread.hidden);

  // finished turns: build once, keep
  const want = items.map((i) => i.id);
  const have = $$(":scope > .turn[data-final]", thread).map((e) => +e.dataset.id);
  if (want.join() !== have.join()) {
    const nodes = items.map((i) => {
      if (!turnCache.has(i.id)) {
        const el = turnEl(i, false);
        el.dataset.final = "1";
        turnCache.set(i.id, el);
      }
      return turnCache.get(i.id);
    });
    $(".turn[data-live]", thread)?.remove();
    thread.replaceChildren(...nodes);
    liveSig = "";
    maybeSpeak(items);
    scrollToEnd();
  }
  // the running turn: rebuild only when something visible changed
  const cur = $(".turn[data-live]", thread);
  if (!showLive) {
    if (cur) cur.remove();
    clearInterval(timer);
    return;
  }
  const last = t.steps[t.steps.length - 1];
  const sig = JSON.stringify([t.id, t.status, t.phase, t.steps.length, last && last.status, t.confirm && t.confirm.id, (t.says || []).length]);
  if (sig !== liveSig || !cur) {
    liveSig = sig;
    const el = turnEl(t, true);
    el.dataset.live = "1";
    if (cur) cur.replaceWith(el);
    else thread.append(el);
    scrollToEnd(!cur);
  }
  tick();
  clearInterval(timer);
  timer = setInterval(tick, 100);
}

function tick() {
  const t = state && state.task;
  const el = $(".turn[data-live] .ai-time", thread);
  if (t && el) el.textContent = duration((t.endedAt || Date.now()) - t.startedAt);
}

// Copy buttons on code blocks
thread.addEventListener("click", async (e) => {
  const b = e.target.closest(".code-copy");
  if (!b) return;
  await navigator.clipboard.writeText(b.parentElement.querySelector("code").textContent);
  b.textContent = "Copied";
  setTimeout(() => (b.textContent = "Copy"), 1200);
});

// --------------------------------------------------------------- composer
const input = $(".sp-input");
const sendBtn = $(".sp-send");

function renderComposer() {
  if (!state) return;
  const working = busy();
  const ready = state.conn === "connected" && !noModel();
  const hasContent = !!input.value.trim();
  // While it works, words in the box are added to the task; an empty box offers Stop.
  const stop = working && !hasContent;
  sendBtn.dataset.mode = stop ? "stop" : "send";
  sendBtn.setAttribute("aria-label", stop ? "Stop" : working ? "Add to the task" : "Send");
  sendBtn.title = stop ? "Stop Skyhand" : working ? "Add to what Skyhand is doing (Enter)" : "Send (Enter)";
  sendBtn.disabled = stop ? false : !(ready && hasContent);
  input.placeholder = working ? "Add to the task, or change it..." : "Message Skyhand...";
  $(".sp-mode").hidden = state.settings.mode !== "preview";
  $(".sp-composer").dataset.busy = String(working);
}

function autosize() {
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 180) + "px";
  input.style.overflowY = input.scrollHeight > 180 ? "auto" : "hidden";
}

function send(text, live) {
  text = (text ?? input.value).trim();
  if (!text) return input.focus();
  if (busy() && files.length) return toast("Attach files with your next request, once Skyhand is done.");
  post({
    type: "task.start",
    text,
    live: live ?? state.settings.mode !== "preview",
    attachments: files.map(({ name, kind, data, text: body, thumb }) => ({ name, kind, data, text: body, thumb })),
  });
  if (text === input.value.trim()) {
    input.value = "";
    files = [];
    renderFiles();
    autosize();
  }
  stick = true;
  setView("chat");
}

$(".sp-composer").addEventListener("submit", (e) => {
  e.preventDefault();
  if (busy() && !input.value.trim()) post({ type: "task.stop" });
  else send();
});
input.addEventListener("input", () => {
  autosize();
  renderComposer();
});
input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    if (input.value.trim() && !sendBtn.disabled) send(); // while it works, this adds to the task
  }
});

// ------------------------------------------------------------- attachments
const MAX_FILES = 6;
const MAX_TEXT_BYTES = 200_000;
const TEXT_EXT = /\.(txt|md|markdown|csv|tsv|json|xml|html?|log|ya?ml|ini|toml|jsx?|tsx?|py|css|sql|sh)$/i;

async function imageToJpeg(file, max, quality) {
  const bmp = await createImageBitmap(file);
  const k = Math.min(1, max / Math.max(bmp.width, bmp.height));
  const c = new OffscreenCanvas(Math.max(1, Math.round(bmp.width * k)), Math.max(1, Math.round(bmp.height * k)));
  const g = c.getContext("2d");
  g.fillStyle = "#fff"; // transparent PNGs read better on white than on black
  g.fillRect(0, 0, c.width, c.height);
  g.drawImage(bmp, 0, 0, c.width, c.height);
  bmp.close();
  const blob = await c.convertToBlob({ type: "image/jpeg", quality });
  return new Promise((res) => {
    const r = new FileReader();
    r.onload = () => res(r.result);
    r.readAsDataURL(blob);
  });
}

async function addFiles(list) {
  const skipped = [];
  for (const f of list) {
    if (files.length >= MAX_FILES) {
      skipped.push(`${f.name} (${MAX_FILES} files at most)`);
      continue;
    }
    try {
      if (f.type.startsWith("image/")) {
        if (files.filter((x) => x.kind === "image").length >= 4) {
          skipped.push(`${f.name} (4 images at most)`);
          continue;
        }
        const url = await imageToJpeg(f, 1600, 0.85);
        const thumb = await imageToJpeg(f, 120, 0.7);
        files.push({ name: f.name || "image.jpg", kind: "image", data: url.split(",")[1], thumb });
      } else if (f.type.startsWith("text/") || TEXT_EXT.test(f.name) || f.type === "application/json") {
        if (f.size > MAX_TEXT_BYTES) {
          skipped.push(`${f.name} (larger than 200 KB)`);
          continue;
        }
        files.push({ name: f.name, kind: "text", text: await f.text() });
      } else {
        skipped.push(`${f.name} (Skyhand reads images and text files)`);
      }
    } catch {
      skipped.push(`${f.name} (couldn't be read)`);
    }
  }
  renderFiles();
  renderComposer();
  if (skipped.length) toast(`Not attached: ${skipped.join(", ")}`);
}

function renderFiles() {
  const box = $(".sp-files");
  box.hidden = !files.length;
  box.replaceChildren(...(files.length ? [fileChips(files, true)] : []));
}

const picker = $(".sp-file-input");
$(".sp-attach").addEventListener("click", () => picker.click());
picker.addEventListener("change", () => {
  addFiles([...picker.files]);
  picker.value = "";
});
input.addEventListener("paste", (e) => {
  const list = [...(e.clipboardData?.files || [])];
  if (list.length) {
    e.preventDefault();
    addFiles(list);
  }
});
const drop = $(".sp-drop");
let dragDepth = 0;
const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
window.addEventListener("dragenter", (e) => {
  if (!hasFiles(e) || view !== "chat") return;
  dragDepth++;
  drop.hidden = false;
});
window.addEventListener("dragleave", () => {
  if (--dragDepth <= 0) {
    dragDepth = 0;
    drop.hidden = true;
  }
});
window.addEventListener("dragover", (e) => hasFiles(e) && e.preventDefault());
window.addEventListener("drop", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  dragDepth = 0;
  drop.hidden = true;
  addFiles([...e.dataTransfer.files]);
});

// -------------------------------------------------------------------- voice
const wave = new Waveform($(".sp-wave"));

function voiceState() {
  const v = state.voice || {};
  if (speaking) return "speaking";
  if (v.error && !v.listening) return voiceDismissed === v.error ? "idle" : "error";
  if (v.listening) return v.final && busy() ? "processing" : "listening";
  return "idle";
}

function renderVoice() {
  const v = state.voice || {};
  const st = voiceState();
  const mic = $(".sp-mic");
  mic.setAttribute("aria-pressed", String(!!v.listening));
  mic.disabled = state.conn !== "connected" || noModel();
  mic.title = v.listening ? "Stop listening" : "Talk to Skyhand";
  const box = $(".sp-voice");
  // While the listening pill is up on the page (or the app's widget), it shows the
  // listening: the panel doesn't repeat it.
  box.hidden = st === "idle" || (!!state.pill && st !== "speaking");
  box.dataset.state = st;
  $(".sp-voice-label").textContent = { listening: v.preparing ? "Getting ready" : "Listening", processing: "Working on it", speaking: "Speaking", error: "Couldn't listen" }[st] || "";
  $(".sp-voice-text").textContent =
    st === "error" ? v.error
    : st === "speaking" ? "Reading the reply aloud"
    : v.text || v.hint || "Say what you want done";
  $(".sp-voice-done").textContent = st === "error" ? "Dismiss" : st === "speaking" ? "Stop" : "Done";
  if (st !== "idle") wave.set(st, v.level || 0);
  else wave.stop();
}

$(".sp-mic").addEventListener("click", () => {
  if (speaking) speechSynthesis.cancel();
  post({ type: (state.voice || {}).listening ? "voice.stop" : "voice.start" });
});
$(".sp-voice-done").addEventListener("click", () => {
  const st = voiceState();
  if (st === "speaking") speechSynthesis.cancel();
  else if (st === "error") {
    voiceDismissed = (state.voice || {}).error || "";
    renderVoice();
  } else post({ type: "voice.stop" });
});

// Replies to voice requests are read aloud (browser speech, on this computer).
function maybeSpeak(items) {
  if (!knownIds) return;
  for (const it of items) {
    if (knownIds.has(it.id)) continue;
    knownIds.add(it.id);
    if (it.voice && state.settings.speakReplies !== false && "speechSynthesis" in window) {
      const text = plainText(replyText(it) || friendlyEnd(it)).slice(0, 600);
      if (text) speak(text);
    }
  }
}

function speak(text) {
  speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text);
  u.rate = 1.05;
  u.onstart = () => {
    speaking = true;
    renderVoice();
  };
  u.onend = u.onerror = () => {
    speaking = false;
    renderVoice();
  };
  speechSynthesis.speak(u);
}

// ------------------------------------------------------------------ history
function ago(ts) {
  const s = (Date.now() - ts) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(ts).toLocaleDateString();
}

function renderHistory() {
  const list = $(".history-list");
  $(".history-empty").hidden = history.length > 0;
  $(".clear").hidden = history.length === 0;
  list.replaceChildren(
    ...history.map((item) => {
      const li = h("li", `hist ${item.status}`);
      const head = h("button", "hist-head");
      head.type = "button";
      head.setAttribute("aria-expanded", String(openHistory === item.id));
      const body = h("span", "hist-body");
      body.append(h("span", "hist-text", item.text));
      const acts = item.steps.filter((s) => s.kind === "action").length;
      body.append(h("span", "hist-meta", `${item.live ? "" : "Preview · "}${acts} steps · ${duration(item.ms)} · ${ago(item.at)}`));
      head.append(h("span", "hist-dot"), body);
      head.addEventListener("click", () => {
        openHistory = openHistory === item.id ? null : item.id;
        renderHistory();
      });
      li.append(head);
      if (openHistory === item.id) {
        const more = h("div", "hist-more");
        const reply = replyText(item) || friendlyEnd(item);
        if (reply) {
          const md = h("div", "md hist-summary");
          md.innerHTML = renderMarkdown(reply);
          more.append(md);
        }
        const ol = h("ol", "timeline");
        ol.append(...item.steps.map(stepRow));
        const again = h("button", "btn ghost");
        again.type = "button";
        again.innerHTML = ICON.redo;
        again.append(h("span", "", "Run again on this tab"));
        again.addEventListener("click", () => send(item.text, item.live));
        more.append(ol, again);
        li.append(more);
      }
      return li;
    })
  );
}
$(".clear").addEventListener("click", () => post({ type: "history.clear" }));

// ----------------------------------------------------------------- settings
function fillSettings() {
  const s = state.settings;
  $(".set-url").value = s.brainUrl;
  $(".set-token").placeholder = s.token ? "Saved · paste a new code to replace it" : "Paste the code from skyhand serve";
  $(".set-cursor").checked = s.cursor !== false;
  $(".set-speak").checked = s.speakReplies !== false;
  $$(".set-mode button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.mode === s.mode)));
  $$(".set-theme button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.theme === s.theme)));
  $$(".corner").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.corner === s.hudCorner)));
}

function renderSettingsStatus() {
  const el = $(".pair-status");
  el.dataset.state = state.conn;
  el.textContent =
    state.conn === "connected"
      ? `Connected${state.auto === "yes" ? " automatically" : ""} to Skyhand on ${/127\.0\.0\.1|localhost/.test(state.settings.brainUrl) ? "this computer" : new URL(state.settings.brainUrl.replace(/^ws/, "http")).host}`
      : state.conn === "unpaired" ? state.connError || "Not paired yet" : state.conn === "connecting" ? "Connecting…" : state.connError || "Offline";
  fillSettings();
}

const setSetting = (values) => post({ type: "settings.set", values });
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
$(".set-speak").addEventListener("change", (e) => setSetting({ speakReplies: e.target.checked }));
$$(".set-mode button").forEach((b) => b.addEventListener("click", () => setSetting({ mode: b.dataset.mode })));
$$(".set-theme button").forEach((b) => b.addEventListener("click", () => setSetting({ theme: b.dataset.theme })));
$$(".corner").forEach((b) => b.addEventListener("click", () => setSetting({ hudCorner: b.dataset.corner })));
$(".shortcut-change").addEventListener("click", () => chrome.tabs.create({ url: "chrome://extensions/shortcuts" }));
chrome.commands.getAll().then((cmds) => {
  const c = cmds.find((x) => x.name === "open-palette");
  $$(".shortcut-key").forEach((k) => (k.textContent = (c && c.shortcut) || "Not set"));
});
$(".version").textContent = `Skyhand ${chrome.runtime.getManifest().version}`;

// -------------------------------------------------------------------- toast
let toastTimer;
function toast(text) {
  const el = $(".toast");
  el.textContent = text;
  el.dataset.show = "true";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.dataset.show = "false"), 3200);
}

matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => state && render());
setView("chat");
autosize();
input.focus();
