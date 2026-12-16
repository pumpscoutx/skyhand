// Runs first on every page (document_start), before the page's own scripts, so
// typing in Skyhand's pill or command bar reaches Skyhand and not the page:
// sites with keyboard shortcuts (or typing tests) can't swallow those keys.
// Only events aimed at Skyhand's own element are held back; the page's typing
// is untouched. overlay.js handles the held keys through __skyhandOnKey.
(() => {
  if (window.top !== window || window.__skyhandKeyguard) return;
  window.__skyhandKeyguard = true;
  const guard = (e) => {
    if (!e.target || e.target.localName !== "skyhand-overlay") return;
    // A copy left from before the extension was reloaded must not hold keys back
    // from the new one.
    try { if (!chrome.runtime.id) return; } catch { return; }
    e.stopImmediatePropagation();
    const on = window.__skyhandOnKey;
    if (typeof on === "function") on(e);
  };
  for (const type of ["keydown", "keyup", "keypress", "beforeinput", "input", "textInput", "compositionstart", "compositionupdate", "compositionend", "paste", "copy", "cut"]) {
    window.addEventListener(type, guard, true);
  }
})();
