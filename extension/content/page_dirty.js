// Tell the brain the page changed (debounced): drop stale element lists without waiting for a full re-read poll.
(function () {
  let last = 0;
  const ping = () => {
    const now = Date.now();
    if (now - last < 120) return;
    last = now;
    try {
      chrome.runtime.sendMessage({ type: "page.dirty" });
    } catch (_) {}
  };
  const watch = () => {
    if (!document.body) return;
    new MutationObserver(ping).observe(document.body, {
      childList: true,
      subtree: true,
      characterData: true,
    });
  };
  if (document.body) watch();
  else document.addEventListener("DOMContentLoaded", watch, { once: true });
})();