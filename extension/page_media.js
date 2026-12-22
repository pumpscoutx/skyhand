// The page's own player, controlled directly: every <video> and <audio> has the same controls, whatever the site.
// Runs inside the page (chrome.scripting, every frame); must not use anything from outside this function.
export function controlMedia(cmd) {
  const all = [];
  const visit = (root, depth) => {
    for (const el of root.querySelectorAll("video, audio")) all.push(el);
    if (depth < 3) for (const host of root.querySelectorAll("*")) if (host.shadowRoot) visit(host.shadowRoot, depth + 1);
  };
  try { visit(document, 0); } catch { /* (a page that won't be walked) */ }
  const usable = all.filter((el) => el.readyState > 0 || el.currentSrc || el.src);
  if (!usable.length) return { ok: false, error: "no video or audio on this page" };
  // How much of it is in view: a feed has many players, and the one being watched is the one on screen.
  const seen = (el) => {
    const r = el.getBoundingClientRect();
    const w = Math.max(0, Math.min(r.right, innerWidth) - Math.max(r.left, 0));
    const h = Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(r.top, 0));
    return w * h;
  };
  // The one in use: playing and in view, else playing, else in view and started, else the most in view, else any.
  const score = (el) => (!el.paused && seen(el) > 0 ? 8e9 : 0) + (!el.paused ? 4e9 : 0) + (el.currentTime > 0 ? 2e9 : 0)
    + (el.tagName === "VIDEO" ? seen(el) : 1);
  const el = usable.sort((a, b) => score(b) - score(a))[0];
  const state = () => ({
    ok: true,
    current: el.currentTime,
    duration: Number.isFinite(el.duration) ? el.duration : null,
    paused: el.paused,
    rate: el.playbackRate,
    volume: el.volume,
    muted: el.muted,
    kind: el.tagName.toLowerCase(),
    playingNow: !el.paused,
  });
  const before = state();
  const v = cmd && cmd.value;
  try {
    switch (cmd && cmd.op) {
      case "seek": {
        let t = cmd.relative ? el.currentTime + v : v;
        if (Number.isFinite(el.duration)) t = Math.min(t, Math.max(0, el.duration - 0.25));
        el.currentTime = Math.max(0, t);
        break;
      }
      case "play": { const p = el.play(); if (p && p.catch) p.catch(() => {}); break; }
      case "pause": el.pause(); break;
      case "toggle": if (el.paused) { const p = el.play(); if (p && p.catch) p.catch(() => {}); } else el.pause(); break;
      case "speed": el.playbackRate = v; break;
      case "volume": el.volume = Math.max(0, Math.min(1, v / 100)); if (v > 0) el.muted = false; break;
      case "mute": el.muted = true; break;
      case "unmute": el.muted = false; break;
      default: break;
    }
  } catch (e) {
    return { ok: false, error: String((e && e.message) || e) };
  }
  return { ...state(), before };
}
