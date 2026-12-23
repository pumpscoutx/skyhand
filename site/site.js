// Skyhand site: motion. Everything is readable without this file; it only adds movement.
(() => {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const fine = matchMedia("(hover: hover) and (pointer: fine)").matches;
  const wide = () => innerWidth > 1080;
  const G = window.gsap, ST = window.ScrollTrigger, Split = window.SplitText;
  const motion = !reduce && G && ST;
  if (motion) G.registerPlugin(ST, ...(Split ? [Split] : []));

  // ------------------------------------------------------------------ smooth scroll
  let lenis = null;
  if (motion && window.Lenis) {
    lenis = new window.Lenis({ lerp: 0.11, wheelMultiplier: 0.95 });
    lenis.on("scroll", ST.update);
    G.ticker.add((t) => lenis.raf(t * 1000));
    G.ticker.lagSmoothing(0);
    document.querySelectorAll('a[href^="#"]').forEach((a) => a.addEventListener("click", (e) => {
      const id = a.getAttribute("href");
      const el = id.length > 1 ? document.querySelector(id) : document.body;
      if (!el) return;
      e.preventDefault();
      lenis.scrollTo(el, { offset: id === "#top" ? 0 : -70, duration: 1.3 });
    }));
  }

  // ------------------------------------------------------------------ nav: solid on scroll, hides going down
  const nav = document.getElementById("nav");
  let lastY = scrollY;
  const onScroll = () => {
    const y = scrollY;
    nav.classList.toggle("solid", y > 10);
    nav.classList.toggle("hide", y > 500 && y > lastY + 2);
    if (y < lastY - 2 || y < 500) nav.classList.remove("hide");
    lastY = y;
  };
  addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  // ------------------------------------------------------------------ count-up numbers
  const countUp = (el) => {
    const to = +el.dataset.to;
    if (!motion || !to) { el.textContent = to; return; }
    const o = { v: 0 };
    G.to(o, { v: to, duration: 1.1, ease: "power3.out", onUpdate: () => (el.textContent = Math.round(o.v)) });
  };

  if (motion) {
    // Hero headline: each word rises out of its own line mask.
    const h1 = document.querySelector("[data-split=hero]");
    if (Split && h1) {
      const s = new Split(h1, { type: "words,lines", linesClass: "split-line", mask: "lines" });
      G.from(s.words, { yPercent: 115, rotate: 4, duration: 1.15, ease: "expo.out", stagger: 0.07, delay: 0.1 });
    }
    G.from(".hero-top", { opacity: 0, y: -10, duration: 0.8, ease: "power2.out" });
    G.from(".hero [data-fade]", { opacity: 0, y: 34, duration: 1.1, ease: "expo.out", stagger: 0.12, delay: 0.45 });

    // Section titles: lines rise as they enter.
    document.querySelectorAll("h2[data-split]").forEach((h) => {
      if (!Split) return;
      const s = new Split(h, { type: "lines", linesClass: "split-line", mask: "lines" });
      G.from(s.lines, { yPercent: 105, duration: 1.1, ease: "expo.out", stagger: 0.09,
        scrollTrigger: { trigger: h, start: "top 86%" } });
    });
    G.utils.toArray("[data-fade]:not(.hero [data-fade])").forEach((el) =>
      G.from(el, { opacity: 0, y: 28, duration: 1, ease: "power3.out", scrollTrigger: { trigger: el, start: "top 88%" } }));
    G.utils.toArray("[data-rise]").forEach((el) =>
      G.from(el.children, { opacity: 0, y: 40, duration: 1, ease: "expo.out", stagger: 0.08,
        scrollTrigger: { trigger: el, start: "top 88%", onEnter: () => el.querySelectorAll("[data-to]").forEach(countUp) } }));
    G.utils.toArray("[data-list]").forEach((el) =>
      G.from(el.children, { opacity: 0, y: 30, duration: 0.9, ease: "power3.out", stagger: 0.07, scrollTrigger: { trigger: el, start: "top 85%" } }));

    // Demo: the window grows to full size as it scrolls in.
    const grow = document.querySelector("[data-grow]");
    if (grow) G.fromTo(grow, { scale: 0.86, borderRadius: 40 }, { scale: 1, borderRadius: 26, ease: "none",
      scrollTrigger: { trigger: grow, start: "top 95%", end: "top 25%", scrub: 0.6 } });

    // Speed: each bar draws as it is reached.
    G.utils.toArray("#speed .fill").forEach((f) => G.fromTo(f, { scaleX: 0 }, { scaleX: 1, ease: "power2.out",
      scrollTrigger: { trigger: f, start: "top 92%", end: "top 55%", scrub: 0.8 } }));

    // Closing words slide in from opposite sides, tied to scroll.
    const close = document.querySelector("[data-close]");
    if (close) {
      const [a, b] = close.children;
      G.fromTo(a, { xPercent: -18 }, { xPercent: 0, ease: "none", scrollTrigger: { trigger: close, start: "top bottom", end: "center 55%", scrub: 0.6 } });
      G.fromTo(b, { xPercent: 18 }, { xPercent: 0, ease: "none", scrollTrigger: { trigger: close, start: "top bottom", end: "center 55%", scrub: 0.6 } });
    }
  } else {
    document.querySelectorAll("[data-to]").forEach((el) => (el.textContent = el.dataset.to));
  }

  // ------------------------------------------------------------------ magnetic buttons
  if (motion && fine) {
    document.querySelectorAll(".mag").forEach((b) => {
      const xTo = G.quickTo(b, "x", { duration: 0.5, ease: "power3.out" });
      const yTo = G.quickTo(b, "y", { duration: 0.5, ease: "power3.out" });
      b.addEventListener("pointermove", (e) => {
        const r = b.getBoundingClientRect();
        xTo((e.clientX - r.left - r.width / 2) * 0.25);
        yTo((e.clientY - r.top - r.height / 2) * 0.35);
      });
      b.addEventListener("pointerleave", () => { xTo(0); yTo(0); });
    });
  }

  // ------------------------------------------------------------------ FAQ: answers open smoothly
  document.querySelectorAll(".faq details").forEach((d) => {
    const s = d.querySelector("summary"), ans = d.querySelector(".ans");
    s.addEventListener("click", (e) => {
      if (!motion) return;
      e.preventDefault();
      if (d.open) {
        G.to(ans, { height: 0, duration: 0.45, ease: "power3.inOut", onComplete: () => { d.open = false; G.set(ans, { clearProps: "height" }); ST.refresh(); } });
      } else {
        d.open = true;
        G.from(ans, { height: 0, duration: 0.55, ease: "power3.out", onComplete: () => ST.refresh() });
      }
    });
  });

  // ------------------------------------------------------------------ the console (hero)
  const RUNS = [
    { heard: "Hey Sky, how many folders are on my desktop?", done: "Checked against the element list", lines: [
      ["n", "# desktop: 49 items, read by name", 0.31],
      ["el", ["#3", "File folder", "Projects"], 0.31], ["el", ["#4", "File folder", "Taxes 2026"], 0.31],
      ["el", ["#7", "Shortcut", "Spotify"], 0.31], ["el", ["#8", "File folder", "Photos"], 0.31],
      ["n", "# … 45 more", 0.32],
      ["cmd", ["say", "\"You have 12 folders on your desktop.\""], 1.08],
      ["cmd", ["done", "\"Counted 12 folders\""], 1.12] ] },
    { heard: "Hey Sky, work out 15% of 2,340", done: "Checked against a fresh screenshot", lines: [
      ["cmd", ["press", "win"], 0.84], ["cmd", ["type", "\"calculator\""], 0.97], ["cmd", ["press", "enter"], 1.05],
      ["n", "# Calculator is open", 2.6],
      ["cmd", ["type", "\"2340*15%\""], 3.41], ["cmd", ["press", "enter"], 3.52],
      ["cmd", ["done", "\"15% of 2,340 is 351\""], 3.6] ] },
    { heard: "Book a table for 4 on Friday at 7:30, window seat", done: "Checked against a fresh screenshot", lines: [
      ["cmd", ["press", "#6   (Party size)"], 0.92], ["cmd", ["type", "\"4\""], 0.98], ["cmd", ["press", "tab"], 1.01],
      ["cmd", ["type", "\"Fri\""], 1.06], ["cmd", ["press", "tab"], 1.09], ["cmd", ["type", "\"19:3\""], 1.14],
      ["cmd", ["press", "#12  (Window seat)"], 1.2], ["cmd", ["press", "#15  (Book table)"], 1.27],
      ["cmd", ["done", "\"Table for 4, Fri 7:30 pm, window\""], 1.31] ] },
  ];
  const body = document.querySelector(".console-body");
  const heard = document.querySelector(".heard-text");
  const caret = document.querySelector(".heard .caret");
  const check = document.querySelector(".check");
  const checkText = document.querySelector(".check-text");
  const bars = [...document.querySelectorAll(".wave i")];
  const dots = document.querySelector(".dots");
  let run = 0, timers = [], waveTimer = 0, paused = false, idle = false;

  const esc = (s) => s.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
  function rowHTML([kind, text, t]) {
    let c;
    if (kind === "n") c = `<span class="n">${esc(text)}</span>`;
    else if (kind === "el") c = `<span class="tag">${esc(text[0])}</span>${esc(text[1].padEnd(12))}<span class="s">"${esc(text[2])}"</span>`;
    else {
      const [k, rest] = text;
      c = `<span class="k">${k}</span> ` + esc(rest).replace(/"(.*?)"/, '<span class="s">"$1"</span>');
    }
    return `<div class="row${kind === "el" ? " el" : ""}"><span class="t">${t.toFixed(2)}s</span><span class="c">${c}</span></div>`;
  }
  function wave(on) {
    clearInterval(waveTimer);
    if (!on || reduce) { bars.forEach((b, i) => (b.style.height = [30, 55, 80, 55, 30][i] + "%")); return; }
    waveTimer = setInterval(() => bars.forEach((b) => (b.style.height = 20 + Math.random() * 80 + "%")), 110);
  }
  const later = (fn, ms) => timers.push(setTimeout(fn, ms));
  const clear = () => { timers.forEach(clearTimeout); timers = []; };

  function play(i) {
    clear();
    idle = false;
    run = i;
    const r = RUNS[i];
    const total = 400 + r.heard.length * 50 + 380 + r.lines.length * 230 + 3600;
    [...dots.children].forEach((d, j) => { d.setAttribute("aria-current", String(j === i)); d.style.setProperty("--d", total + "ms"); });
    body.innerHTML = r.lines.map(rowHTML).join("");
    const rows = [...body.children];
    check.classList.remove("ok");
    checkText.textContent = "Working…";
    if (reduce) {
      heard.textContent = r.heard; caret.style.display = "none";
      rows.forEach((row) => row.classList.add("in"));
      check.classList.add("ok"); checkText.textContent = r.done; wave(false);
      return;
    }
    caret.style.display = "";
    heard.textContent = "";
    wave(true);
    let n = 0;
    const typeNext = () => {
      heard.textContent = r.heard.slice(0, ++n);
      if (n < r.heard.length) later(typeNext, 34 + Math.random() * 30);
      else later(stream, 380);
    };
    const stream = () => {
      wave(false);
      caret.style.display = "none";
      rows.forEach((row, j) => later(() => row.classList.add("in"), j * 230));
      later(() => { check.classList.add("ok"); checkText.textContent = r.done; }, rows.length * 230 + 350);
      later(() => (paused ? (idle = true) : play((run + 1) % RUNS.length)), rows.length * 230 + 3600);
    };
    later(typeNext, 400);
  }
  RUNS.forEach((r, i) => {
    const b = document.createElement("button");
    b.type = "button";
    b.setAttribute("aria-label", `Example ${i + 1}: ${r.heard}`);
    b.addEventListener("click", () => play(i));
    dots.appendChild(b);
  });
  new IntersectionObserver(([e]) => {
    paused = !e.isIntersecting;
    if (!paused && idle) play((run + 1) % RUNS.length);
  }).observe(document.querySelector(".console"));
  document.addEventListener("visibilitychange", () => { if (document.hidden) { clear(); wave(false); } else play(run); });
  play(0);

  // ------------------------------------------------------------------ the loop: one page, driven by scroll
  const mock = document.getElementById("mock");
  if (!mock) return;
  const q = (s) => mock.querySelector(s);
  const page = q(".mock-page"), cursor = q("[data-cursor]"), clock = q("[data-clock]");
  const search = q("[data-search]"), stag = search.querySelector(".tag");
  const day = q("[data-day]"), dep = q("[data-dep]");
  const steps = [...document.querySelectorAll(".steps li")];
  const cmds = [...document.querySelectorAll(".cmds [data-at]")];
  // states: 0 nothing · 1 read · 2 commands written · 3 cursor on Reject all · 4 banner gone
  //         5 cursor on the 12th · 6 picked · 7 confirmed in the field
  const GROUP = [0, 0, 1, 2, 2, 2, 2, 3];
  let state = -1, clockTween = null;
  const pointAt = (el) => {
    const a = page.getBoundingClientRect(), b = el.getBoundingClientRect();
    cursor.style.left = (b.left - a.left + Math.min(b.width * 0.5, 60)) + "px";
    cursor.style.top = (b.top - a.top + b.height * 0.6) + "px";
  };
  function setState(n) {
    if (n === state) return;
    const was = state;
    state = n;
    for (let i = 1; i <= 7; i++) mock.classList.toggle("s" + i, i <= n);
    steps.forEach((li, i) => li.classList.toggle("on", i === GROUP[n] && n > 0 || (n === 0 && i === 0)));
    cmds.forEach((c) => c.classList.toggle("on", +c.dataset.at <= n));
    const uncovered = n >= 4;
    search.dataset.ring = uncovered ? "" : "off";
    stag.classList.toggle("off", !uncovered);
    stag.textContent = uncovered ? "button · Search" : "button · Search (covered)";
    const picked = n >= 6;
    dep.textContent = picked ? "Fri, Mar 12" : "Add date";
    dep.classList.toggle("empty", !picked);
    if (n >= 1 && was < 1) {
      if (motion) { const o = { v: 0 }; clockTween?.kill(); clockTween = G.to(o, { v: 24, duration: 0.6, ease: "power2.out", onUpdate: () => (clock.textContent = Math.round(o.v)) }); }
      else clock.textContent = "24";
    }
    if (n < 1) clock.textContent = "0";
    if (n === 3 || n === 4) pointAt(q("[data-reject]"));
    else if (n === 5 || n === 6) pointAt(day);
    else if (n >= 7) pointAt(q("[data-depf]"));
    else { cursor.style.left = "70%"; cursor.style.top = "85%"; }
  }

  if (motion && wide()) {
    ST.create({
      trigger: "#pin", start: "top top", end: "+=260%", pin: true, anticipatePin: 1,
      onUpdate: (self) => setState(Math.min(7, Math.floor(self.progress * 8.4))),
    });
    setState(0);
  } else if (motion) {
    // Narrow screens: no pinning; the page plays once when it is in view.
    setState(0);
    ST.create({ trigger: mock, start: "top 70%", once: true, onEnter: () => {
      [1, 2, 3, 4, 5, 6, 7].forEach((n, i) => setTimeout(() => setState(n), 300 + i * 750));
    } });
  } else {
    setState(7);
    steps.forEach((li) => li.classList.add("on"));
  }
})();
