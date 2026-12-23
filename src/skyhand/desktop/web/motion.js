// Skyhand window: motion. Only adds movement; desktop.js does the work and the page reads without this file.
(() => {
  const G = window.gsap;
  if (!G || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const fine = matchMedia("(hover: hover) and (pointer: fine)").matches;

  // A view that comes into sight: its blocks arrive one after another.
  const parts = { run: ".hello, .composer, .eyebrow, .example", history: ".history-search, .history-list > li, .history-empty",
    settings: ".models-root > *, [data-view=settings] > .card" };
  const enter = (view) => {
    const sel = parts[view.dataset.view];
    if (!sel) return;
    const els = [...view.querySelectorAll(sel)].filter((el) => el.offsetParent !== null).slice(0, 14);
    G.fromTo(els, { opacity: 0, y: 12 }, { opacity: 1, y: 0, duration: 0.6, ease: "expo.out", stagger: 0.035, clearProps: "transform,opacity" });
  };
  const views = document.querySelectorAll("main > section[data-view]");
  new MutationObserver((ms) => ms.forEach((m) => { if (!m.target.hidden) enter(m.target); }))
    .observe(document.querySelector("main"), { attributes: true, attributeFilter: ["hidden"], subtree: true });
  // first paint: the run view, once its suggestions are there
  const firstRun = document.querySelector("[data-view=run]");
  const ex = document.querySelector(".examples");
  const once = new MutationObserver(() => { if (ex.children.length) { once.disconnect(); enter(firstRun); } });
  once.observe(ex, { childList: true });
  G.from(".top, .tabs", { opacity: 0, y: -8, duration: 0.6, ease: "expo.out", stagger: 0.06 });

  // The send and mic buttons lean toward the pointer.
  if (fine) document.querySelectorAll(".send, .mic, .btn.primary").forEach((b) => {
    const x = G.quickTo(b, "x", { duration: 0.45, ease: "power3.out" }), y = G.quickTo(b, "y", { duration: 0.45, ease: "power3.out" });
    b.addEventListener("pointermove", (e) => { const r = b.getBoundingClientRect(); x((e.clientX - r.left - r.width / 2) * 0.22); y((e.clientY - r.top - r.height / 2) * 0.22); });
    b.addEventListener("pointerleave", () => { x(0); y(0); });
  });

  // A task card that appears drops in softly.
  const task = document.querySelector(".task");
  if (task) new MutationObserver(() => {
    if (!task.hidden && !task.dataset.shown) { task.dataset.shown = "1"; G.fromTo(task, { opacity: 0, y: 14, scale: 0.985 }, { opacity: 1, y: 0, scale: 1, duration: 0.7, ease: "expo.out", clearProps: "transform,opacity" }); }
    if (task.hidden) delete task.dataset.shown;
  }).observe(task, { attributes: true, attributeFilter: ["hidden"] });
})();
