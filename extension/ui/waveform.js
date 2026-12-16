// Skyhand's voice waveform: three soft lines in the brand orange and amber.
// States: idle (barely breathing), listening (follows your voice), processing
// (a slow travelling swell), speaking (syllable-like pulses), error (flat, red).
// Calm by design: no flashing, and a still line when the system asks for less motion.

const COLORS = {
  idle: ["#ff8a35", "#ffb25c"],
  listening: ["#ff6a20", "#ffb25c"],
  processing: ["#ffb25c", "#ff8a35"],
  speaking: ["#ff8a35", "#ffd08a"],
  error: ["#ff5d5d", "#ff8a80"],
};

export class Waveform {
  constructor(canvas, { lines = 3, idleAmp = 0.08 } = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.lines = lines;
    this.idleAmp = idleAmp;
    this.state = "idle";
    this.level = 0; // 0..1 from the microphone
    this.amp = idleAmp; // smoothed amplitude actually drawn
    this.t = 0;
    this.last = 0;
    this.raf = 0;
    this.reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
    this.size();
    new ResizeObserver(() => this.size()).observe(canvas);
    document.addEventListener("visibilitychange", () => (document.hidden ? this.stop() : this.start()));
  }

  size() {
    const r = this.canvas.getBoundingClientRect();
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    this.w = Math.max(1, r.width);
    this.h = Math.max(1, r.height);
    this.canvas.width = Math.round(this.w * dpr);
    this.canvas.height = Math.round(this.h * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.draw();
  }

  set(state, level) {
    if (state) this.state = state;
    if (level != null) this.level = Math.max(0, Math.min(1, level));
    this.start();
  }

  start() {
    if (this.raf || document.hidden || !this.canvas.isConnected) return;
    if (this.reduce) return this.draw();
    const loop = (now) => {
      const dt = this.last ? Math.min(0.05, (now - this.last) / 1000) : 0.016;
      this.last = now;
      this.t += dt;
      this.draw(dt);
      this.raf = this.canvas.offsetParent === null ? 0 : requestAnimationFrame(loop); // stops when hidden
      if (!this.raf) this.last = 0;
    };
    this.raf = requestAnimationFrame(loop);
  }

  stop() {
    cancelAnimationFrame(this.raf);
    this.raf = 0;
    this.last = 0;
  }

  target() {
    const t = this.t;
    switch (this.state) {
      case "listening":
        return 0.12 + 0.88 * Math.pow(this.level, 0.8);
      case "processing":
        return 0.32 + 0.1 * Math.sin(t * 2.2);
      case "speaking": {
        // syllables: a few overlapping bumps, never a steady drone
        const s = Math.abs(Math.sin(t * 7.1)) * 0.5 + Math.abs(Math.sin(t * 3.3 + 1)) * 0.35;
        return 0.22 + 0.6 * s;
      }
      case "error":
        return 0.03;
      default:
        return this.idleAmp;
    }
  }

  draw(dt = 0.016) {
    const { ctx, w, h } = this;
    if (!ctx) return;
    const goal = this.reduce ? Math.min(0.25, this.target()) : this.target();
    // rise fast, fall slower: reads as a voice, not a meter
    const k = goal > this.amp ? 1 - Math.pow(0.001, dt) : 1 - Math.pow(0.05, dt);
    this.amp += (goal - this.amp) * (this.reduce ? 1 : k);
    ctx.clearRect(0, 0, w, h);
    const [c1, c2] = COLORS[this.state] || COLORS.idle;
    const grad = ctx.createLinearGradient(0, 0, w, 0);
    grad.addColorStop(0, c1 + "00");
    grad.addColorStop(0.2, c1);
    grad.addColorStop(0.5, c2);
    grad.addColorStop(0.8, c1);
    grad.addColorStop(1, c1 + "00");
    const mid = h / 2;
    const speed = this.state === "processing" ? 1.4 : this.state === "listening" ? 3.2 : 1.8;
    for (let i = 0; i < this.lines; i++) {
      const f = 1.6 + i * 0.7; // waves across the width
      const ph = this.t * speed * (1 + i * 0.35) + i * 1.9;
      const a = this.amp * (h / 2 - 2) * (1 - i * 0.28);
      ctx.beginPath();
      for (let x = 0; x <= w; x += 2) {
        const u = x / w;
        const env = Math.pow(Math.sin(Math.PI * u), 2.2); // quiet at the ends, full in the middle
        const travel = this.state === "processing" ? 0.55 + 0.45 * Math.sin(u * 6 - this.t * 3) : 1;
        const y = mid + Math.sin(u * Math.PI * 2 * f + ph) * a * env * travel;
        x === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
      }
      ctx.strokeStyle = grad;
      ctx.globalAlpha = i === 0 ? 1 : 0.45 - i * 0.1;
      ctx.lineWidth = i === 0 ? 2 : 1.4;
      ctx.lineCap = "round";
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
  }
}
