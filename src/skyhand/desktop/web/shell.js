// Skyhand window: the rail, the menu and Sky's panel. Every control here hands off to the one desktop.js
// already runs (the tabs, the settings switches, the model pill, update), so there is one source of truth.
(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const G = window.gsap;
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const tab = (v) => $(`.tabs [data-tab="${v}"]`).click();
  const NAMES = { run: "Ask", history: "History", settings: "Settings" };

  // ------------------------------------------------ the rail's active mark and the header title
  const thumb = $(".rail-thumb");
  const syncTab = () => {
    const on = $('.tabs [aria-selected="true"]') || $(".tabs [data-tab]");
    thumb.style.transform = `translateY(${on.offsetTop}px)`;
    $(".view-title").textContent = NAMES[on.dataset.tab] || "";
  };
  new MutationObserver(syncTab).observe($(".tabs"), { attributes: true, subtree: true, attributeFilter: ["aria-selected"] });
  requestAnimationFrame(syncTab);
  // the rail is vertical: up and down move between views as well
  $(".tabs").addEventListener("keydown", (e) => {
    const k = { ArrowDown: "ArrowRight", ArrowUp: "ArrowLeft" }[e.key];
    if (k) { e.preventDefault(); e.target.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true })); }
  });
  $(".rail-logo").addEventListener("click", () => tab("run"));
  $(".rail-new").addEventListener("click", () => {
    tab("run");
    const p = $(".prompt");
    p.value = "";
    p.dispatchEvent(new Event("input", { bubbles: true }));
    p.focus();
  });

  // ------------------------------------------------------------------ the menu
  const menu = $("#sky-menu"), opener = $(".rail-menu");
  const items = () => $$('[role="menuitem"]', menu).filter((b) => b.offsetParent !== null);
  const open = (yes) => {
    menu.hidden = !yes;
    opener.setAttribute("aria-expanded", String(yes));
    if (yes) { syncMenu(); items()[0]?.focus(); }
  };
  opener.addEventListener("click", (e) => { e.stopPropagation(); open(menu.hidden); });
  document.addEventListener("pointerdown", (e) => { if (!menu.hidden && !menu.contains(e.target) && !opener.contains(e.target)) open(false); });
  menu.addEventListener("keydown", (e) => {
    const list = items(), i = list.indexOf(document.activeElement);
    if (e.key === "Escape") { e.preventDefault(); open(false); opener.focus(); }
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      list[(i + (e.key === "ArrowDown" ? 1 : -1) + list.length) % list.length]?.focus();
    }
  });
  const THEMES = ["auto", "light", "dark"];
  const theme = () => ($('.set-theme [aria-checked="true"]') || {}).dataset?.theme || "auto";
  const act = {
    model: () => { $(".chip").click(); return true; },
    theme: () => { $(`.set-theme [data-theme="${THEMES[(THEMES.indexOf(theme()) + 1) % 3]}"]`).click(); setTimeout(syncMenu, 60); return false; },
    history: () => { tab("history"); return true; },
    settings: () => { tab("settings"); return true; },
    ext: () => {
      tab("settings");
      requestAnimationFrame(() => { const g = $(".ext-group"); g?.scrollIntoView({ behavior: still ? "auto" : "smooth", block: "center" }); g?.classList.add("flash"); setTimeout(() => g?.classList.remove("flash"), 1400); });
      return true;
    },
    updates: () => { $(".update-check").click(); return true; },
  };
  $$('[data-act]', menu).forEach((b) => b.addEventListener("click", () => { if (act[b.dataset.act]()) open(false); }));
  $(".menu-install").addEventListener("click", () => { $(".update-now").click(); open(false); });
  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1);
  function syncMenu() {
    $(".model-val").textContent = $(".chip-text").textContent;
    $(".theme-val").textContent = cap(theme());
    $(".menu-ver").textContent = $(".version").textContent;
  }

  // ------------------------------------------------------------- Sky's panel
  const side = $(".side");
  $$("[data-proxy-mode]", side).forEach((b) => b.addEventListener("click", () => $(`.set-mode [data-mode="${b.dataset.proxyMode}"]`).click()));
  $$("[data-proxy]", side).forEach((box) => box.addEventListener("change", () => {
    const real = $(box.dataset.proxy);
    if (real && real.checked !== box.checked) real.click();
  }));
  // Only what differs is written: the panel watches the page, and a write it didn't need would wake it again.
  const attr = (el, k, v) => { if (el.getAttribute(k) !== v) el.setAttribute(k, v); };
  const hide = (el, v) => { if (el.hidden !== v) el.hidden = v; };
  const text = (el, v) => { if (el.textContent !== v) el.textContent = v; };
  const statusWords = { listening: "Listening", working: "Working", ready: "Ready", offline: "Connecting", nomodel: "Choose a model" };
  function syncSide() {
    const mode = ($('.set-mode [aria-checked="true"]') || {}).dataset?.mode || "live";
    attr(side, "data-mode", mode);
    $$("[data-proxy-mode]", side).forEach((b) => attr(b, "aria-checked", String(b.dataset.proxyMode === mode)));
    $$("[data-proxy]", side).forEach((box) => { const real = $(box.dataset.proxy); if (real) box.checked = real.checked; });
    const chip = $(".chip").dataset.state;
    const st = $(".mic").getAttribute("aria-pressed") === "true" ? "listening"
      : document.body.dataset.task === "running" ? "working"
      : chip === "connected" ? "ready" : chip === "unpaired" ? "offline" : $(".chip-text").textContent === "Choose a model" ? "nomodel" : "offline";
    attr(side, "data-status", st);
    text($(".sky-status-text"), st === "ready" ? `Ready · ${$(".chip-text").textContent}` : statusWords[st]);
    hide($(".rail-dot"), $(".update-now").hidden);
    hide($(".menu-update"), $(".update-now").hidden);
  }
  // desktop.js sets switches by property (no event), so the panel looks again a few times a second; cheap
  setInterval(syncSide, 400);
  new MutationObserver(syncSide).observe(document.body, { attributes: true, subtree: true, attributeFilter: ["aria-pressed", "aria-checked", "data-task", "data-state", "hidden"] });
  syncSide();

  // -------------------------------------------------------------------- motion
  if (G && !still) {
    G.from(".rail-logo, .tabs button, .rail-foot > *", { opacity: 0, x: -10, duration: 0.6, ease: "expo.out", stagger: 0.05, clearProps: "transform,opacity" });
    G.from(".side > *", { opacity: 0, y: 10, duration: 0.7, ease: "expo.out", stagger: 0.04, delay: 0.1, clearProps: "transform,opacity" });
  }
})();
