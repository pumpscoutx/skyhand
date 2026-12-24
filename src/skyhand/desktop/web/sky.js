// Skyhand window: the sidebar, the menu, the composer's own controls and the conversation. Each control hands off to
// the one desktop.js already runs (tabs, settings switches, model chip, updates), so there is one source of truth;
// this file only arranges and animates.
(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const G = window.gsap;
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const motion = G && !still;
  if (motion && window.Flip) G.registerPlugin(window.Flip);
  const tab = (v) => $(`.tabs [data-tab="${v}"]`).click();
  const body = document.body;
  const run = $('[data-view="run"]');
  const prompt = $(".prompt");

  // --------------------------------------------------------------- the sidebar
  const narrow = matchMedia("(max-width: 900px)");
  const setNav = (open, keep = true) => {
    body.dataset.nav = open ? "open" : "closed";
    if (keep && !narrow.matches) localStorage.setItem("sky.nav", open ? "open" : "closed");
  };
  setNav(narrow.matches ? false : localStorage.getItem("sky.nav") !== "closed", false);
  narrow.addEventListener("change", () => setNav(!narrow.matches && localStorage.getItem("sky.nav") !== "closed", false));
  $(".nav-close").addEventListener("click", () => setNav(false));
  $(".nav-open").addEventListener("click", () => setNav(true));
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "\\") { e.preventDefault(); setNav(body.dataset.nav !== "open"); }
  });
  // on a narrow window the sidebar lies over the page: choosing anything folds it again
  $(".nav").addEventListener("click", (e) => { if (narrow.matches && e.target.closest("button:not(.nav-close)")) setNav(false, false); });

  // -------------------------------------------------- a new task, the back links
  let fresh = true;  // the welcome shows until something is asked; an old finished task waits in History
  const newTask = () => {
    tab("run");
    fresh = true;
    past.replaceChildren();
    last = null;
    prompt.value = "";
    prompt.dispatchEvent(new Event("input", { bubbles: true }));
    sync();
    prompt.focus();
  };
  $$(".brand, .nav-new").forEach((b) => b.addEventListener("click", newTask));
  $$(".page-back").forEach((b) => b.addEventListener("click", () => tab("run")));
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "o") { e.preventDefault(); newTask(); }
  });

  // --------------------------------------------------------- composer controls
  $$(".cp-mode button").forEach((b) => b.addEventListener("click", () => $(`.set-mode [data-mode="${b.dataset.mode}"]`)?.click()));
  const plus = $(".cp-plus"), ideas = $(".ideas");
  const showIdeas = (yes) => {
    ideas.hidden = !yes;
    plus.setAttribute("aria-expanded", String(yes));
    if (yes && motion) G.from(".ideas .example", { opacity: 0, y: 4, duration: 0.22, stagger: 0.03, ease: "power2.out", clearProps: "all" });
  };
  plus.addEventListener("click", (e) => { e.stopPropagation(); showIdeas(ideas.hidden); });
  ideas.addEventListener("click", (e) => { if (e.target.closest(".example")) showIdeas(false); });

  // ------------------------------------------------------------------ the menu
  const menu = $("#sky-menu"), opener = $(".menu-btn");
  const items = () => $$('[role="menuitem"]', menu).filter((b) => b.offsetParent !== null);
  const open = (yes) => {
    menu.hidden = !yes;
    opener.setAttribute("aria-expanded", String(yes));
    if (yes) { syncMenu(); items()[0]?.focus(); }
  };
  opener.addEventListener("click", (e) => { e.stopPropagation(); open(menu.hidden); });
  document.addEventListener("pointerdown", (e) => {
    if (!menu.hidden && !menu.contains(e.target) && !opener.contains(e.target)) open(false);
    if (!ideas.hidden && !ideas.contains(e.target) && !plus.contains(e.target)) showIdeas(false);
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (!menu.hidden) { e.preventDefault(); e.stopImmediatePropagation(); open(false); opener.focus(); }
    else if (!ideas.hidden) { e.preventDefault(); e.stopImmediatePropagation(); showIdeas(false); prompt.focus(); }
  }, true);
  menu.addEventListener("keydown", (e) => {
    const list = items(), i = list.indexOf(document.activeElement);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      list[(i + (e.key === "ArrowDown" ? 1 : -1) + list.length) % list.length]?.focus();
    }
  });
  const THEMES = ["auto", "light", "dark"];
  const theme = () => ($('.set-theme [aria-checked="true"]') || {}).dataset?.theme || "auto";
  const act = {
    model: () => { $(".chip").click(); return true; },
    theme: () => { $(`.set-theme [data-theme="${THEMES[(THEMES.indexOf(theme()) + 1) % 3]}"]`)?.click(); setTimeout(syncMenu, 60); return false; },
    settings: () => { tab("settings"); return true; },
    ext: () => {
      tab("settings");
      requestAnimationFrame(() => { const g = $(".ext-group"); g?.scrollIntoView({ behavior: still ? "auto" : "smooth", block: "center" }); g?.classList.add("flash"); setTimeout(() => g?.classList.remove("flash"), 1400); });
      return true;
    },
    updates: () => { $(".update-check")?.click(); return true; },
  };
  $$("[data-act]", menu).forEach((b) => b.addEventListener("click", () => { if (act[b.dataset.act]()) open(false); }));
  $(".menu-install").addEventListener("click", () => { $(".update-now")?.click(); open(false); });
  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
  function syncMenu() {
    $(".model-val").textContent = $(".chip-text").textContent;
    $(".theme-val").textContent = cap(theme());
    $(".menu-ver").textContent = $(".version")?.textContent || "";
  }

  // ---------------------------------------------------------- the conversation
  // desktop.js draws one task at a time. Each finished one is kept above as a quiet turn (this session only), so a
  // conversation reads top to bottom; History keeps them all.
  const thread = $(".thread"), turn = $(".turn");
  const past = document.createElement("div");
  past.className = "past";
  past.style.display = "contents";
  thread.prepend(past);
  let last = null;
  const snap = () => ({
    user: $(".task-text").textContent,
    meta: `${$(".task-phase").textContent} · ${$(".task-time").textContent}`,
    reply: $(".task-summary").hidden ? "" : $(".task-summary").textContent,
  });
  function keepPast(t) {
    const el = document.createElement("div");
    el.className = "past-turn";
    const u = document.createElement("div"); u.className = "pt-user"; u.textContent = t.user;
    const m = document.createElement("div"); m.className = "pt-meta"; m.textContent = t.meta;
    el.append(u, m);
    if (t.reply) { const r = document.createElement("div"); r.className = "pt-reply"; r.textContent = t.reply; el.append(r); }
    past.append(el);
  }
  const scrollDown = () => { const m = $("main"); m.scrollTo({ top: m.scrollHeight, behavior: still ? "auto" : "smooth" }); };

  let prev = "none";
  function sync() {
    const state = body.dataset.task || "none";
    if (state === "running" && prev !== "running") {  // a new task began: the one before joins the turns above
      if (!fresh && last) keepPast(last);
      last = null;
      fresh = false;
    }
    if (state === "ended" && !fresh) last = snap();
    prev = state;
    const convo = !fresh && state !== "none";
    turn.style.display = fresh ? "none" : "";
    if (run.classList.contains("convo") !== convo) morph(() => run.classList.toggle("convo", convo));
  }
  // the composer glides from the middle of the welcome to the foot of the conversation (and back)
  function morph(change) {
    if (!motion || !window.Flip || run.hidden) { change(); return; }
    const st = window.Flip.getState(".composer");
    change();
    window.Flip.from(st, { duration: 0.42, ease: "expo.out" });
    if (run.classList.contains("convo")) G.from(".turn .task-head", { opacity: 0, y: 10, duration: 0.3, ease: "power2.out", clearProps: "all" });
    else intro();
  }
  new MutationObserver(() => { sync(); if (body.dataset.task === "running") scrollDown(); })
    .observe(turn, { attributes: true, attributeFilter: ["data-ended", "data-status", "hidden"], subtree: false });
  new MutationObserver(sync).observe(body, { attributes: true, attributeFilter: ["data-task"] });
  new MutationObserver(() => { sync(); if (!fresh) scrollDown(); }).observe($(".task-summary"), { childList: true, characterData: true, subtree: true });

  // Copy Sky's answer, as in any chat
  const copyBtn = $(".copy-answer"), summary = $(".task-summary");
  const syncCopy = () => { const v = summary.hidden || !summary.textContent.trim(); if (copyBtn.hidden !== v) copyBtn.hidden = v; };
  new MutationObserver(syncCopy).observe(summary, { attributes: true, childList: true, characterData: true, subtree: true });
  syncCopy();
  copyBtn.addEventListener("click", async () => {
    const label = copyBtn.querySelector("span");
    try {
      await navigator.clipboard.writeText(summary.textContent.trim());
      label.textContent = "Copied";
    } catch {
      const r = document.createRange(); r.selectNodeContents(summary);
      const sel = getSelection(); sel.removeAllRanges(); sel.addRange(r);
      document.execCommand("copy"); sel.removeAllRanges();
      label.textContent = "Copied";
    }
    setTimeout(() => (label.textContent = "Copy"), 1400);
  });

  // ----------------------------------------------------------------- the rest
  const hide = (el, v) => { if (el && el.hidden !== v) el.hidden = v; };
  setInterval(() => {
    const ready = $(".update-now") && !$(".update-now").hidden;
    hide($(".dot-new"), !ready);
    hide($(".menu-update"), !ready);
  }, 600);

  function intro() {
    if (!motion) return;
    const h = $(".hello");
    if (window.SplitText && !h.dataset.split) {
      h.dataset.split = "1";
      G.registerPlugin(window.SplitText);
      const parts = new window.SplitText(h, { type: "words" });
      G.from(parts.words, { opacity: 0, y: 12, filter: "blur(6px)", duration: 0.7, stagger: 0.06, ease: "expo.out" });
    } else {
      G.from(h, { opacity: 0, y: 8, duration: 0.4, ease: "power2.out", clearProps: "all" });
    }
  }
  if (motion) {
    G.from(".composer", { opacity: 0, y: 16, scale: 0.985, duration: 0.7, ease: "expo.out", delay: 0.12, clearProps: "transform,opacity" });
    G.from(".nav > *", { opacity: 0, x: -8, duration: 0.5, ease: "expo.out", stagger: 0.04, clearProps: "transform,opacity" });
  }
  sync();
  intro();
  requestAnimationFrame(() => { if (!run.hidden) prompt.focus(); });
})();
