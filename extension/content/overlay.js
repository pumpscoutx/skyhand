// Skyhand on the page: command palette (Alt+K), floating progress card and
// the cursor that shows where the agent acts. Lives in a closed shadow root,
// so pages cannot style or read it. Page-derived text is only ever set with
// textContent.
(() => {
  if (window.top !== window) return;
  // A copy left from before the extension was reloaded can no longer reach it: replace it.
  const prev = window.__skyhandOverlay;
  if (prev && typeof prev.alive === "function" && prev.alive()) return;
  if (prev && typeof prev.remove === "function") prev.remove();
  window.__skyhandOverlay = { alive: () => { try { return !!chrome.runtime.id; } catch { return false; } }, remove: () => host.remove() };

  const ICON = {
    spark: '<svg viewBox="0 0 24 24"><path d="M5.5 3.2l13 7.4-5.6 1.5 3.3 6.2-2.6 1.4-3.3-6.3-4.6 4.1z"/><path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/></svg>',
    click: '<svg viewBox="0 0 24 24"><path d="M9 9l10 4-4.2 1.6L13 19z"/><path d="M5 3v3M3 5h3M9.5 4.5l-1 1M4.5 9.5l1-1"/></svg>',
    type: '<svg viewBox="0 0 24 24"><rect x="3" y="6" width="18" height="12" rx="2"/><path d="M7 10h.01M11 10h.01M15 10h.01M7 14h10"/></svg>',
    key: '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="16" rx="3"/><path d="M9 15l3-6 3 6M10 13h4"/></svg>',
    globe: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.7 3.8 5.7 3.8 9S14.5 18.3 12 21c-2.5-2.7-3.8-5.7-3.8-9S9.5 5.7 12 3z"/></svg>',
    scroll: '<svg viewBox="0 0 24 24"><rect x="7" y="3" width="10" height="18" rx="5"/><path d="M12 7v4"/></svg>',
    pointer: '<svg viewBox="0 0 24 24"><path d="M5 3l14 7-6 2-2 6z"/></svg>',
    drag: '<svg viewBox="0 0 24 24"><path d="M5 9l-3 3 3 3M19 9l3 3-3 3M2 12h20M9 5l3-3 3 3M9 19l3 3 3-3M12 2v20"/></svg>',
    clock: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>',
    say: '<svg viewBox="0 0 24 24"><path d="M4 5h16v11H9l-5 4z"/></svg>',
    note: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/></svg>',
    dot: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3"/></svg>',
    check: '<svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
    x: '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>',
    chevron: '<svg viewBox="0 0 24 24"><path d="M6 15l6-6 6 6"/></svg>',
    stop: '<svg viewBox="0 0 24 24"><rect x="7" y="7" width="10" height="10" rx="2"/></svg>',
    redo: '<svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7"/></svg>',
    shield: '<svg viewBox="0 0 24 24"><path d="M12 3l8 3v6c0 4.5-3.4 8.2-8 9-4.6-.8-8-4.5-8-9V6z"/><path d="M12 8v5M12 16h.01"/></svg>',
    arrow: '<svg viewBox="0 0 28 28"><path class="arrow-body" d="M5 3.5l17 9.2-7.6 2.1-3.4 7.4z"/></svg>',
  };

  const host = document.createElement("skyhand-overlay");
  host.style.cssText = "all:initial;position:fixed;inset:0;z-index:2147483647;pointer-events:none;display:block;visibility:hidden;";
  const root = host.attachShadow({ mode: "closed" });
  root.innerHTML = `
<link rel="stylesheet" href="${chrome.runtime.getURL("content/overlay.css")}">
<div class="sk">
  <div class="ring"></div>
  <div class="cursor"><div class="ripple"></div>${ICON.arrow}<div class="bubble"></div></div>
  <div class="scrim"></div>
  <div class="palette" role="dialog" aria-label="Skyhand command bar">
    <div class="pal-row">
      <img class="pal-mark" src="${chrome.runtime.getURL("icons/icon-64.png")}" alt="">
      <input class="pal-input" spellcheck="false" autocomplete="off" placeholder="What should Skyhand do here?">
      <kbd class="pal-enter">↵</kbd>
    </div>
    <div class="pal-alert"></div>
    <div class="pal-section"><div class="pal-label">Recent</div><ul class="pal-list"></ul></div>
    <div class="pal-foot">
      <div class="seg" role="radiogroup" aria-label="Mode">
        <button data-mode="live" role="radio">Act</button>
        <button data-mode="preview" role="radio">Preview</button>
      </div>
      <span class="pal-hint"><kbd>↑</kbd><kbd>↓</kbd> recent <kbd>Esc</kbd> close</span>
    </div>
  </div>
  <div class="hud" data-corner="br">
    <div class="hud-bar">
      <span class="orb"><i></i></span>
      <div class="hud-text"><div class="hud-phase"></div><div class="hud-sub"></div></div>
      <span class="hud-time"></span>
      <button class="ib expand" title="Show steps">${ICON.chevron}</button>
      <button class="pill stop" title="Stop (Esc Esc)">${ICON.stop}<span>Stop</span></button>
      <button class="ib close" title="Close">${ICON.x}</button>
    </div>
    <div class="confirm">
      <div class="confirm-head">${ICON.shield}<span>Allow this step?</span></div>
      <div class="confirm-text"></div>
      <div class="confirm-reason"></div>
      <div class="confirm-actions"><button class="btn ghost deny">Skip</button><button class="btn primary allow">Allow</button></div>
      <div class="countdown"><i></i></div>
    </div>
    <div class="hud-body">
      <div class="hud-task"></div>
      <ol class="timeline"></ol>
      <div class="hud-summary"></div>
      <div class="hud-actions"><button class="btn ghost again">${ICON.redo}<span>Run again</span></button></div>
    </div>
    <div class="bar"><i></i></div>
  </div>
  <div class="vp" data-show="false" data-mode="listening" data-open="false">
    <div class="vp-orb" aria-hidden="true"><i class="vp-glow"></i><i class="vp-ring"></i><i class="vp-ring"></i><i class="vp-ring"></i><i class="vp-arc"></i><img class="vp-logo" src="${chrome.runtime.getURL("icons/orb-clear.png")}" alt=""></div>
    <div class="vp-pill">
      <div class="vp-now">
        <button class="vp-body" type="button" aria-label="Listening. Click to type instead"><span class="vp-text">Listening</span></button>
        <button class="vp-stop" type="button" aria-label="Stop"><i></i></button>
      </div>
      <form class="vp-type" inert>
        <input class="vp-input" type="text" spellcheck="false" autocomplete="off" placeholder="Ask Skyhand to do something…" aria-label="Tell Skyhand what to do">
        <button class="vp-send" type="submit" aria-label="Send"><svg viewBox="0 0 24 24"><path d="m5 12 7-7 7 7"/><path d="M12 19V5"/></svg></button>
      </form>
    </div>
  </div>
  <div class="toast"></div>
</div>`;
  // A page whose Content-Security-Policy blocks extension images gets no logo, not a broken one.
  root.querySelector(".pal-mark")?.addEventListener("error", (e) => { e.target.hidden = true; });
  const $ = (s) => root.querySelector(s);
  const sk = $(".sk"), cursor = $(".cursor"), ring = $(".ring"), bubble = $(".bubble");
  const palette = $(".palette"), scrim = $(".scrim"), input = $(".pal-input"), list = $(".pal-list");
  const hud = $(".hud"), timeline = $(".timeline");
  root.querySelector("link").addEventListener("load", () => (host.style.visibility = "visible"));

  // Keys typed into Skyhand's own boxes: keyguard.js holds them back from the page
  // (which could swallow them) and hands them here.
  const keyHandlers = new Map();
  const onKey = (el, type, fn) => keyHandlers.set(el, { ...(keyHandlers.get(el) || {}), [type]: fn });
  window.__skyhandOnKey = (e) => {
    const el = root.activeElement;
    const fn = el && (keyHandlers.get(el) || {})[e.type];
    if (fn) fn(e);
  };
  if (!window.__skyhandKeyguard) {
    window.__skyhandKeyguard = true; // injected without keyguard.js: guard from here
    const guard = (e) => {
      if (!e.target) return;
      if (e.target.localName !== "skyhand-overlay") {
        if (typeof window.__skyhandSteal === "function" && window.__skyhandSteal(e)) { e.preventDefault(); e.stopImmediatePropagation(); }
        return;
      }
      try { if (!chrome.runtime.id) return; } catch { return; }
      e.stopImmediatePropagation();
      window.__skyhandOnKey(e);
    };
    for (const t of ["keydown", "keyup", "keypress", "beforeinput", "input", "textInput", "compositionstart", "compositionupdate", "compositionend", "paste", "copy", "cut"]) window.addEventListener(t, guard, true);
  }
  (document.documentElement || document).appendChild(host);

  let state = null, myTab = null, port = null, mode = "live", pick = -1, lastSeq = null;
  let expanded = false, dismissed = null, lastEsc = 0, timer = null, cursorHide = null;

  // ------------------------------------------------------------ background
  function connect() {
    try {
      port = chrome.runtime.connect({ name: "overlay" });
    } catch {
      return; // the extension was reloaded: this copy is orphaned
    }
    port.onMessage.addListener((m) => {
      if (m.type === "state") {
        if (m.tabId != null) myTab = m.tabId;
        state = m;
        render();
      } else if (m.type === "palette.toggle") togglePalette();
      else if (m.type === "toast" && document.hasFocus()) toast(m.text);
    });
    port.onDisconnect.addListener(() => {
      port = null;
      if (window.__skyhandOverlay.alive()) setTimeout(connect, 800);
    });
  }
  const post = (m) => port && port.postMessage(m);

  // --------------------------------------------------------------- render
  const mine = () => state && state.task && state.task.tabId === myTab;
  const running = () => mine() && !state.task.endedAt;

  function render() {
    const s = state.settings || {};
    const dark = s.theme === "dark" || (s.theme !== "light" && matchMedia("(prefers-color-scheme: dark)").matches);
    sk.dataset.theme = dark ? "dark" : "light";
    if (!palette.classList.contains("open")) mode = s.mode || "live";
    renderPalette();
    renderHud();
    renderCursor();
    renderPill();
  }

  function renderPalette() {
    root.querySelectorAll(".seg button").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.mode === mode)));
    const alert = $(".pal-alert");
    const c = state && state.conn;
    alert.textContent = c === "connected" ? "" : c === "unpaired" ? "Not paired yet. Open Skyhand from the toolbar and add the pairing code." : c === "connecting" ? "Connecting to the brain…" : "The brain is offline. Run `skyhand serve` on this computer.";
    alert.dataset.show = String(!!alert.textContent);
    const recent = (state && state.recent) || [];
    $(".pal-section").dataset.show = String(recent.length > 0);
    list.replaceChildren(
      ...recent.map((t, i) => {
        const li = document.createElement("li");
        li.textContent = t;
        li.dataset.active = String(i === pick);
        li.addEventListener("mousedown", (e) => {
          e.preventDefault();
          run(t);
        });
        return li;
      })
    );
  }

  function renderHud() {
    const t = state.task;
    // Like the Windows app: while the listening pill is up it carries the progress,
    // and the card only comes back to ask for an OK.
    // Once the task is over the card goes: the result is in the pill and the side
    // panel, and a list of finished steps left on the page is only clutter.
    const show = mine() && !t.endedAt && dismissed !== t.id && !(pillView && !t.confirm);
    hud.dataset.show = String(!!show);
    if (!show) return stopTimer();
    hud.dataset.corner = hud.dataset.dodge || state.settings.hudCorner || "br";
    hud.dataset.status = t.status;
    hud.dataset.ended = String(!!t.endedAt);
    hud.dataset.expanded = String(expanded || !!t.endedAt);
    hud.dataset.preview = String(!t.live);
    $(".hud-phase").textContent = t.phase || "Working";
    const acts = t.steps.filter((s) => s.kind === "action").length;
    const count = `${acts} step${acts === 1 ? "" : "s"}`;
    $(".hud-sub").textContent = t.endedAt ? `${t.live ? "" : "Preview · "}${count}` : `${t.live ? "" : "Preview · "}${acts ? count : t.text}`;
    $(".hud-task").textContent = t.text;
    timeline.replaceChildren(...t.steps.slice(-40).map(stepItem));
    timeline.scrollTop = timeline.scrollHeight;
    $(".hud-summary").textContent = t.endedAt ? t.summary || t.error || "" : "";
    $(".hud-summary").dataset.show = String(!!(t.endedAt && (t.summary || t.error)));
    // confirmation
    const c = t.confirm;
    hud.dataset.confirm = String(!!c);
    if (c) {
      $(".confirm-text").textContent = c.text;
      $(".confirm-reason").textContent = c.reason || "";
      const bar = $(".countdown i");
      const left = Math.max(0, c.timeoutS * 1000 - (Date.now() - c.at));
      bar.style.transition = "none";
      bar.style.transform = `scaleX(${left / (c.timeoutS * 1000)})`;
      requestAnimationFrame(() => {
        bar.style.transition = `transform ${left}ms linear`;
        bar.style.transform = "scaleX(0)";
      });
    }
    t.endedAt ? stopTimer() : startTimer();
    tick();
  }

  function stepItem(s) {
    const li = document.createElement("li");
    li.className = `step ${s.kind} ${s.status || ""}`;
    const ic = document.createElement("span");
    ic.className = "step-ic";
    ic.innerHTML = ICON[s.kind === "say" ? "say" : s.kind === "note" ? "note" : s.icon] || ICON.dot;
    const label = document.createElement("span");
    label.className = "step-label";
    label.textContent = s.label;
    li.append(ic, label);
    if (s.kind === "action") {
      const st = document.createElement("span");
      st.className = "step-st";
      st.innerHTML = s.status === "done" ? ICON.check : s.status === "error" ? ICON.x : '<i class="spin"></i>';
      li.append(st);
      if (s.error) {
        const e = document.createElement("div");
        e.className = "step-err";
        e.textContent = s.error;
        li.append(e);
      }
    }
    return li;
  }

  function tick() {
    const t = state && state.task;
    if (!t) return;
    const ms = (t.endedAt || Date.now()) - t.startedAt;
    $(".hud-time").textContent = ms < 60000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.floor(ms / 60000)}:${String(Math.floor((ms % 60000) / 1000)).padStart(2, "0")}`;
  }
  function startTimer() {
    if (!timer) timer = setInterval(tick, 100);
  }
  function stopTimer() {
    clearInterval(timer);
    timer = null;
  }

  function renderCursor() {
    const t = state.task;
    const on = mine() && state.settings.cursor !== false && t.cursor;
    if (!on) {
      cursor.dataset.show = "false";
      return;
    }
    clearTimeout(cursorHide);
    if (t.endedAt) cursorHide = setTimeout(() => (cursor.dataset.show = "false"), 1400);
    if (t.cursor.seq === lastSeq) return;
    lastSeq = t.cursor.seq;
    const { x, y, rect, verb, detail } = t.cursor;
    cursor.dataset.show = "true";
    cursor.style.transform = `translate3d(${x}px, ${y}px, 0)`;
    dodge(x, y);
    const clicky = ["click", "double", "el_press", "el_focus", "el_type"].includes(verb);
    if (clicky) {
      const rp = $(".ripple");
      setTimeout(() => {
        rp.classList.remove("go");
        void rp.offsetWidth;
        rp.classList.add("go");
      }, 170);
    }
    if (rect) {
      Object.assign(ring.style, { left: `${rect.x - 4}px`, top: `${rect.y - 4}px`, width: `${rect.w + 8}px`, height: `${rect.h + 8}px` });
      ring.classList.remove("go");
      void ring.offsetWidth;
      ring.classList.add("go");
    }
    bubble.textContent = detail ? `Typing “${detail.length > 28 ? detail.slice(0, 27) + "…" : detail}”` : "";
    bubble.dataset.show = String(!!detail);
  }

  // Keep the card out from under the agent's pointer.
  function dodge(x, y) {
    const r = hud.getBoundingClientRect();
    if (hud.dataset.show !== "true" || !r.width) return;
    const pad = 28;
    if (x > r.left - pad && x < r.right + pad && y > r.top - pad && y < r.bottom + pad) {
      const c = hud.dataset.corner;
      hud.dataset.dodge = (c[0] === "t" ? "b" : "t") + c[1];
      hud.dataset.corner = hud.dataset.dodge;
    }
  }

  // -------------------------------------------------------------- palette
  function togglePalette(force) {
    const open = force ?? !palette.classList.contains("open");
    palette.classList.toggle("open", open);
    scrim.classList.toggle("open", open);
    if (open) {
      pick = -1;
      mode = (state && state.settings && state.settings.mode) || mode;
      state && renderPalette();
      input.value = "";
      setTimeout(() => input.focus(), 20);
    } else input.blur();
  }

  function run(text) {
    text = (text || "").trim();
    if (!text) return;
    togglePalette(false);
    dismissed = null;
    expanded = false;
    post({ type: "task.start", text, live: mode === "live" });
  }

  onKey(input, "keydown", (e) => {
    const recent = (state && state.recent) || [];
    if (e.key === "Enter") {
      e.preventDefault();
      run(input.value || recent[pick] || "");
    } else if (e.key === "Escape") {
      e.preventDefault();
      togglePalette(false);
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!recent.length) return;
      pick = (pick + (e.key === "ArrowDown" ? 1 : -1) + recent.length + 1) % (recent.length + 1);
      if (pick === recent.length) pick = -1;
      input.value = pick >= 0 ? recent[pick] : "";
      renderPalette();
    } else if (e.key === "Tab") {
      e.preventDefault();
      mode = mode === "live" ? "preview" : "live";
      renderPalette();
    }
  });
  scrim.addEventListener("mousedown", () => togglePalette(false));
  root.querySelectorAll(".seg button").forEach((b) =>
    b.addEventListener("click", () => {
      mode = b.dataset.mode;
      post({ type: "settings.set", values: { mode } });
      renderPalette();
      input.focus();
    })
  );

  // ------------------------------------------------------------------ hud
  $(".stop").addEventListener("click", () => post({ type: "task.stop" }));
  $(".close").addEventListener("click", () => {
    dismissed = state.task && state.task.id;
    expanded = false;
    render();
  });
  $(".expand").addEventListener("click", () => {
    expanded = !expanded;
    render();
  });
  $(".allow").addEventListener("click", () => state.task.confirm && post({ type: "confirm.reply", id: state.task.confirm.id, ok: true }));
  $(".deny").addEventListener("click", () => state.task.confirm && post({ type: "confirm.reply", id: state.task.confirm.id, ok: false }));
  $(".again").addEventListener("click", () => state.task && run(state.task.text));

  // Drag the card anywhere; it settles into the nearest corner.
  const bar = $(".hud-bar");
  bar.addEventListener("pointerdown", (e) => {
    if (e.target.closest("button")) return;
    const r = hud.getBoundingClientRect();
    const dx = e.clientX - r.left, dy = e.clientY - r.top;
    bar.setPointerCapture(e.pointerId);
    hud.classList.add("dragging");
    const move = (ev) => Object.assign(hud.style, { left: `${ev.clientX - dx}px`, top: `${ev.clientY - dy}px`, right: "auto", bottom: "auto" });
    const up = (ev) => {
      bar.removeEventListener("pointermove", move);
      bar.removeEventListener("pointerup", up);
      hud.classList.remove("dragging");
      const corner = (ev.clientY < innerHeight / 2 ? "t" : "b") + (ev.clientX < innerWidth / 2 ? "l" : "r");
      hud.style.cssText = "";
      delete hud.dataset.dodge;
      hud.dataset.corner = corner;
      post({ type: "settings.set", values: { hudCorner: corner } });
    };
    bar.addEventListener("pointermove", move);
    bar.addEventListener("pointerup", up);
  });

  // Esc twice stops the agent working in this tab.
  window.addEventListener(
    "keydown",
    (e) => {
      if (e.key !== "Escape") return;
      if (palette.classList.contains("open")) return togglePalette(false);
      if (!running()) return;
      const last = state.task.steps[state.task.steps.length - 1];
      if (last && last.status === "running" && last.icon === "key") return; // the agent's own Esc
      const now = Date.now();
      if (now - lastEsc < 700) {
        post({ type: "task.stop" });
        lastEsc = 0;
      } else {
        lastEsc = now;
        toast("Press Esc again to stop Skyhand");
      }
    },
    true
  );

  let toastTimer = null;
  function toast(text) {
    const el = $(".toast");
    el.textContent = text;
    el.dataset.show = "true";
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (el.dataset.show = "false"), 2600);
  }

  // ------------------------------------------------------- listening pill
  // Opened by the toolbar icon; one pill for every tab, until it is closed (the
  // background keeps state.pill). With the Windows app, the app's own widget is
  // the pill and nothing is drawn here. What it says follows the app's widget
  // (desktop/orb.py): listening, the words so far, the task's progress, its result.
  const vp = $(".vp"), vpText = $(".vp-text"), vpInput = $(".vp-input"), vpSend = $(".vp-send");
  const DONE_MS = 4000;
  let typing = false, endedSeen = undefined, endedAt = 0, pillView = null, pillTimer = null, pausedForTyping = false, resumeTimer = null;

  const pillUp = () => !!(state && state.pill && !state.desktop);

  function pillState() {
    if (!pillUp()) return null;
    const v = state.voice || {};
    const t = state.task;
    const listening = !!v.listening && !v.waiting;
    if (state.conn !== "connected") {
      return { mode: "error", stop: "close", text: state.conn === "connecting" ? "Connecting to Skyhand…" : state.conn === "unpaired" ? "Not paired yet: right-click the icon, Open panel" : "Skyhand isn't running. Start the app" };
    }
    if (state.model && !state.model.ready) return { mode: "error", stop: "close", text: "Connect a model first: right-click the icon, Open panel" };
    if (t && !t.endedAt) {
      const text = t.confirm ? "Needs your OK" : ["Starting", "Thinking"].includes(t.phase) && t.text ? t.text : t.phase || "Working";
      return { mode: "working", text, stop: "task" };
    }
    if (t && t.endedAt) {
      if (endedSeen === undefined) endedSeen = t.id; // a result from before the pill opened isn't news
      if (endedSeen !== t.id) { endedSeen = t.id; endedAt = Date.now(); }
      if (Date.now() - endedAt < DONE_MS) {
        const ok = t.status === "done";
        return { mode: ok ? "done" : "failed", stop: "close", text: ok ? t.summary || "Done" : t.status === "stopped" ? "Stopped" : t.error ? `Couldn't finish: ${t.error}` : "Couldn't finish" };
      }
    }
    if (v.error && !listening) return { mode: "error", stop: "close", text: v.error };
    if (listening && !resumeTimer) pausedForTyping = false; // back on after a pause for typing
    if (listening) return { mode: "listening", stop: "voice", text: v.text ? tail(v.text) : v.preparing ? v.hint || "Getting voice ready…" : "Listening" };
    if (pausedForTyping) return { mode: "listening", stop: "voice", text: "Paused while you type" };
    if (typing) return { mode: "listening", stop: "voice", text: "Listening" };
    if (Date.now() - state.pillAt < 30000 && !v.final) return { mode: "listening", stop: "voice", text: v.hint || "Getting ready…" };
    return "close"; // listening ended by itself: the pill goes, as before
  }
  const tail = (s, n = 46) => {
    s = String(s).split(/\s+/).join(" ");
    return s.length <= n ? s : "…" + s.slice(-(n - 1)).replace(/^\S*\s/, "");
  };

  function renderPill() {
    let view = pillState();
    if (view === "close") {
      post({ type: "pill.close" });
      view = null;
    }
    const was = !!pillView;
    pillView = view;
    clearTimeout(pillTimer);
    if (!view) {
      if (was) {
        setTyping(false);
        vp.dataset.show = "false";
        endedSeen = undefined;
        renderHud(); // the card comes back
      }
      return;
    }
    vp.dataset.show = "true";
    vp.dataset.mode = view.mode;
    vpText.textContent = view.text;
    vpText.dataset.strong = String(["Listening", "Needs your OK", "Done", "Stopped"].includes(view.text));
    $(".vp-stop").setAttribute("aria-label", view.stop === "task" ? "Stop Skyhand" : view.stop === "voice" ? "Stop listening" : "Close");
    $(".vp-body").setAttribute("aria-label", `${view.text}. Click to type instead`);
    // The pill's resting width follows its words, like the app's (150px at least).
    if (!typing) vp.style.setProperty("--vp-w", `${Math.max(150, Math.min(vpText.scrollWidth + 70, innerWidth - 32))}px`);
    pillTimer = setTimeout(() => state && renderPill(), 500); // results and "Getting ready" time out
    if (!was) renderHud();
  }

  function setTyping(on) {
    typing = on;
    vp.dataset.open = String(on);
    $(".vp-type").inert = !on;
    $(".vp-now").inert = on;
    if (on) setTimeout(() => typing && vpInput.focus({ preventScroll: true }), 180);
    else vpInput.blur();
  }

  $(".vp-body").addEventListener("click", () => {
    // Typing instead of talking: the microphone stops so the two can't both start a task.
    if (state && state.voice && state.voice.listening) post({ type: "voice.stop" });
    setTyping(true);
  });
  $(".vp-stop").addEventListener("click", () => {
    if ((pillView || {}).stop === "task") return post({ type: "task.stop" });
    post({ type: "pill.close" });
  });
  // The arrow only looks off while empty: a disabled submit button would also block
  // Enter (implicit submission), and sending must never depend on a key event arriving.
  const syncSend = () => (vpSend.dataset.empty = String(!vpInput.value.trim()));
  syncSend();
  onKey(vpInput, "input", syncSend);
  onKey(vpInput, "keydown", (e) => {
    setTimeout(syncSend); // after the key has changed the text
    if (e.key === "Enter" && !e.isComposing) {
      e.preventDefault();
      sendTyped();
    } else if (e.key === "Escape") {
      e.preventDefault();
      setTyping(false);
    }
  });
  $(".vp-type").addEventListener("submit", (e) => {
    e.preventDefault();
    sendTyped();
  });
  function sendTyped() {
    const text = vpInput.value.trim();
    if (!text) return vpInput.focus();
    post({ type: "task.start", text, live: ((state && state.settings) || {}).mode !== "preview" });
    vpInput.value = "";
    syncSend();
    dismissed = null;
    expanded = false;
    setTyping(false);
  }
  // A click anywhere else folds the text box back into the pill (the draft stays).
  document.addEventListener("pointerdown", (e) => { if (typing && !e.composedPath().includes(host)) setTyping(false); }, true);
  // Pages that keep focus on their own box (typing tests, editors, games) pull the
  // cursor back the moment the pill's box gets it. While the box is open, keys the
  // page would get are typed into the pill instead (keyguard.js calls this first,
  // before the page's own handlers). It stops when you click elsewhere, press
  // Escape, send, or switch tabs. Browser shortcuts (Ctrl+T, F5...) still work.
  let refocused = [];
  vpInput.addEventListener("blur", () => setTimeout(() => {
    const now = Date.now();
    refocused = refocused.filter((t) => now - t < 1000);
    if (!typing || document.hidden || root.activeElement === vpInput || refocused.length >= 3) return;
    refocused.push(now); // one try: a page that keeps taking it back is handled below
    vpInput.focus({ preventScroll: true });
  }, 0));
  const edit = (start, end, text) => {
    vpInput.setRangeText(text, start, end, "end");
    syncSend();
  };
  window.__skyhandSteal = (e) => {
    if (!typing || document.hidden || !vp.isConnected) return false;
    if (e.type === "paste") {
      const text = (e.clipboardData && e.clipboardData.getData("text")) || "";
      edit(vpInput.selectionStart, vpInput.selectionEnd, text.replace(/\s+/g, " "));
      return true;
    }
    if (e.type !== "keydown") return ["keypress", "keyup", "beforeinput", "textInput"].includes(e.type);
    const k = e.key, ctrl = e.ctrlKey || e.metaKey;
    const a = vpInput.selectionStart, b = vpInput.selectionEnd, v = vpInput.value;
    if (k.length === 1 && (!ctrl || e.altKey)) edit(a, b, k); // (Ctrl+Alt is AltGr)
    else if (k === "Backspace") a !== b ? edit(a, b, "") : a && edit(ctrl ? v.slice(0, a).replace(/\S*\s*$/, "").length : a - 1, a, "");
    else if (k === "Delete") a !== b ? edit(a, b, "") : edit(a, Math.min(v.length, a + 1), "");
    else if (k === "ArrowLeft" || k === "ArrowRight") {
      const p = k === "ArrowLeft" ? (a !== b ? a : Math.max(0, a - 1)) : (a !== b ? b : Math.min(v.length, b + 1));
      vpInput.setSelectionRange(p, p);
    } else if (k === "Home" || k === "End") { const p = k === "Home" ? 0 : v.length; vpInput.setSelectionRange(p, p); }
    else if (ctrl && k.toLowerCase() === "a") vpInput.setSelectionRange(0, v.length);
    else if (k === "Enter" && !e.isComposing) sendTyped();
    else if (k === "Escape") setTyping(false);
    else return false; // Ctrl+V (the paste above), Tab, shortcuts, F-keys: the browser's
    return true;
  };
  // Typing on the page while the microphone is on: the keyboard's clatter can be
  // heard as words and start something you didn't ask for. Listening pauses, and
  // comes back a moment after the typing stops.
  window.addEventListener("keydown", (e) => {
    if (e.target === host || !pillUp() || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key.length !== 1 && e.key !== "Backspace" && e.key !== "Enter") return;
    const v = state.voice || {};
    // (not while a task runs: then the keys may be Skyhand's own typing)
    if (v.listening && !v.waiting && !(state.task && !state.task.endedAt)) {
      pausedForTyping = true;
      post({ type: "voice.stop" });
    }
    if (!pausedForTyping) return;
    clearTimeout(resumeTimer);
    resumeTimer = setTimeout(() => {
      resumeTimer = null; // "Paused" stays until listening is back on
      if (pillUp() && !typing) post({ type: "voice.start" });
      else pausedForTyping = false;
    }, 1500);
  }, true);

  connect();
})();
