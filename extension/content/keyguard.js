// Runs first on every page (document_start), before the page's own scripts, so
// typing in Skyhand's pill or command bar reaches Skyhand and not the page:
// sites with keyboard shortcuts (or typing tests) can't swallow those keys.
// Only events aimed at Skyhand's own element are held back; the page's typing
// is untouched. overlay.js handles the held keys through __skyhandOnKey.
// The one exception: while the pill's text box is open, a page that pulled the
// cursor back to itself (typing tests, editors) doesn't get the keys either:
// __skyhandSteal types them into the pill instead.
(() => {
  if (window.top !== window || window.__skyhandKeyguard) return;
  window.__skyhandKeyguard = true;
  const guard = (e) => {
    if (!e.target) return;
    if (e.target.localName !== "skyhand-overlay") {
      const steal = window.__skyhandSteal;
      try { if (!chrome.runtime.id) return; } catch { return; }
      if (typeof steal === "function" && steal(e)) { e.preventDefault(); e.stopImmediatePropagation(); }
      return;
    }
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
