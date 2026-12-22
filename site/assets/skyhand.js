// Skyhand local site — interactions and scroll-driven animation layer
(() => {
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const finePointer = window.matchMedia("(pointer: fine)").matches;
  const root = document.documentElement;
  const clamp = (v, min = 0, max = 1) => Math.min(max, Math.max(min, v));
  const lerp = (a, b, t) => a + (b - a) * t;
  const smoothstep = (a, b, v) => {
    const t = clamp((v - a) / (b - a));
    return t * t * (3 - 2 * t);
  };
  const easeOut = (t) => 1 - Math.pow(1 - t, 3);

  /* ------------------------------------------------------------------ *
   *  Header state
   * ------------------------------------------------------------------ */
  const header = document.querySelector(".sh-header");
  const onHeaderScroll = () => header && header.classList.toggle("scrolled", window.scrollY > 8);
  window.addEventListener("scroll", onHeaderScroll, { passive: true });
  onHeaderScroll();

  /* ------------------------------------------------------------------ *
   *  Mobile menu
   * ------------------------------------------------------------------ */
  const burger = document.querySelector(".sh-burger");
  if (burger && header) {
    const setOpen = (open) => {
      header.dataset.menu = open ? "open" : "closed";
      burger.setAttribute("aria-expanded", String(open));
      burger.setAttribute("aria-label", open ? "Close menu" : "Open menu");
    };
    setOpen(false);
    burger.addEventListener("click", () => setOpen(header.dataset.menu !== "open"));
    document.querySelectorAll(".sh-mobile a").forEach((a) => a.addEventListener("click", () => setOpen(false)));
  }

  /* ------------------------------------------------------------------ *
   *  Reveal on scroll + number count-ups
   * ------------------------------------------------------------------ */
  const revealEls = document.querySelectorAll("[data-reveal]");
  const bars = document.querySelector(".sh-bars");
  const countEls = document.querySelectorAll("[data-count]");

  const animateCount = (el) => {
    if (el.dataset.counted) return;
    el.dataset.counted = "1";
    if (reduceMotion) return;
    const target = Number(el.dataset.count);
    if (!Number.isFinite(target)) return;
    const dur = 1100;
    const start = performance.now();
    const step = (now) => {
      const p = clamp((now - start) / dur);
      el.textContent = String(Math.round(easeOut(p) * target));
      if (p < 1) requestAnimationFrame(step);
    };
    el.textContent = "0";
    requestAnimationFrame(step);
  };

  const activate = (el) => {
    el.classList.add("in");
    if (el === bars) bars.classList.add("in");
    if (el.hasAttribute && el.hasAttribute("data-count")) animateCount(el);
    if (el.querySelectorAll) el.querySelectorAll("[data-count]").forEach(animateCount);
  };

  if (reduceMotion || !("IntersectionObserver" in window)) {
    revealEls.forEach(activate);
    bars && bars.classList.add("in");
    countEls.forEach((el) => { el.dataset.counted = "1"; });
  } else {
    const io = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          activate(entry.target);
          io.unobserve(entry.target);
        }
      },
      { rootMargin: "0px 0px -8% 0px", threshold: 0.08 }
    );
    revealEls.forEach((el) => io.observe(el));
    bars && io.observe(bars);
  }

  /* ------------------------------------------------------------------ *
   *  Word-split heading reveals
   * ------------------------------------------------------------------ */
  const splitEls = [...document.querySelectorAll("[data-split]")];
  if (!reduceMotion && splitEls.length) {
    splitEls.forEach((el) => {
      const text = el.textContent.trim().replace(/\s+/g, " ");
      el.setAttribute("aria-label", text);
      const frag = document.createDocumentFragment();
      const words = text.split(" ");
      words.forEach((word, i) => {
        const span = document.createElement("span");
        span.className = "sh-w";
        span.setAttribute("aria-hidden", "true");
        span.textContent = word;
        span.style.setProperty("--wd", Math.min(i * 28, 700) + "ms");
        frag.append(span);
        if (i < words.length - 1) frag.append(document.createTextNode(" "));
      });
      el.textContent = "";
      el.append(frag);
    });
    if ("IntersectionObserver" in window) {
      const sio = new IntersectionObserver(
        (entries) => {
          for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            entry.target.classList.add("split-in");
            sio.unobserve(entry.target);
          }
        },
        { rootMargin: "0px 0px -10% 0px", threshold: 0.15 }
      );
      splitEls.forEach((el) => sio.observe(el));
    } else {
      splitEls.forEach((el) => el.classList.add("split-in"));
    }
  }

  /* ------------------------------------------------------------------ *
   *  Hero intro (logo flies in from viewport centre) + scroll scrub
   * ------------------------------------------------------------------ */
  const hero = document.querySelector(".sh-hero");
  const heroInner = document.querySelector(".sh-hero-inner");
  const heroStage = document.querySelector(".sh-stage");
  const heroIcon = document.querySelector(".sh-hero-icon");

  const runIntro = () => {
    const pending = root.classList.contains("intro-pending");
    if (!pending || reduceMotion || !heroIcon || window.scrollY > 80) {
      root.classList.remove("intro-pending");
      root.classList.add("intro-done");
      return;
    }
    const rect = heroIcon.getBoundingClientRect();
    const dx = window.innerWidth / 2 - (rect.left + rect.width / 2);
    const dy = window.innerHeight / 2 - (rect.top + rect.height / 2);
    const anim = heroIcon.animate(
      [
        { transform: "translate(" + dx + "px, " + dy + "px) scale(3.1)", opacity: 0, filter: "blur(8px)" },
        { opacity: 1, filter: "blur(0px)", offset: 0.22 },
        { transform: "translate(0px, 0px) scale(1)", opacity: 1, filter: "blur(0px)" },
      ],
      { duration: 1350, delay: 60, easing: "cubic-bezier(.16,1,.3,1)", fill: "both" }
    );
    if (anim && anim.finished) {
      anim.finished
        .then(() => {
          heroIcon.style.transform = "none";
          heroIcon.style.opacity = "1";
          root.classList.add("intro-done");
        })
        .catch(() => root.classList.add("intro-done"));
    } else {
      root.classList.add("intro-done");
    }
    // Swap classes on the next frame so CSS transitions start from the hidden state.
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        root.classList.remove("intro-pending");
        root.classList.add("intro-play");
      });
    });
    window.setTimeout(() => root.classList.add("intro-done"), 1700);
  };
  runIntro();

  const updateHero = (y) => {
    if (!heroInner || reduceMotion) return;
    const vh = window.innerHeight;
    if (y > vh * 1.7) return;
    const p = clamp(y / (vh * 0.8));
    heroInner.style.transform = y > 1 ? "translate3d(0, " + (-y * 0.12).toFixed(1) + "px, 0)" : "";
    heroInner.style.opacity = p > 0 ? String(1 - smoothstep(0.02, 0.92, p)) : "";
    if (heroStage) {
      const sp = clamp((y - 60) / (vh * 0.9));
      heroStage.style.transform = sp > 0
        ? "translate3d(0, " + (sp * 36).toFixed(1) + "px, 0) scale(" + (1 - sp * 0.015).toFixed(4) + ")"
        : "";
    }
  };

  /* ------------------------------------------------------------------ *
   *  About — pinned, scroll-scrubbed scene
   * ------------------------------------------------------------------ */
  const aboutSection = document.querySelector("#about");
  const aboutCardsWrap = aboutSection && aboutSection.querySelector(".sh-about-cards");
  const aboutLogo = aboutSection && aboutSection.querySelector(".sh-about-logo");
  const aboutHalo = aboutSection && aboutSection.querySelector(".sh-about-halo");
  const aboutStatement = aboutSection && aboutSection.querySelector(".sh-about-statement");
  const aboutCue = aboutSection && aboutSection.querySelector(".sh-about-cue");
  const aboutWords = aboutSection ? [...aboutSection.querySelectorAll(".sh-word")] : [];

  // x / y = final position as a % of the viewport from the centre (desktop).
  // mx / my = the same for narrow screens, where only a subset of cards is shown.
  const CARD_CFG = [
    { id: "prompt",  x: 0,   y: -31, mx: 0,   my: -30, rot: -1.5, z: 9, start: 0.12, end: 0.50, turns: 0.30, swirl: 30, phase: 0.4, s0: 0.60 },
    { id: "release", x: -31, y: -24, mx: -24, my: -15, rot: -5,   z: 6, start: 0.20, end: 0.62, turns: 0.42, swirl: 60, phase: 1.1, s0: 0.55 },
    { id: "update",  x: 31,  y: -24, mx: 0,   my: 0,   rot: 4,    z: 6, start: 0.22, end: 0.64, turns: 0.38, swirl: 55, phase: 2.4, s0: 0.55 },
    { id: "plan",    x: -37, y: -4,  mx: 0,   my: 0,   rot: -4,   z: 7, start: 0.24, end: 0.68, turns: 0.34, swirl: 55, phase: 3.1, s0: 0.55 },
    { id: "privacy", x: 37,  y: -4,  mx: 24,  my: -15, rot: 5,    z: 8, start: 0.22, end: 0.66, turns: 0.36, swirl: 55, phase: 4.2, s0: 0.55 },
    { id: "call",    x: -36, y: 17,  mx: 0,   my: 0,   rot: -3,   z: 5, start: 0.28, end: 0.72, turns: 0.32, swirl: 50, phase: 5.1, s0: 0.55 },
    { id: "check",   x: 38,  y: 15,  mx: 0,   my: 0,   rot: 3,    z: 6, start: 0.28, end: 0.72, turns: 0.34, swirl: 50, phase: 0.8, s0: 0.55 },
    { id: "calc",    x: -19, y: 31,  mx: -24, my: 16,  rot: 2,    z: 6, start: 0.26, end: 0.68, turns: 0.30, swirl: 45, phase: 1.9, s0: 0.55 },
    { id: "flight",  x: 21,  y: 29,  mx: 24,  my: 16,  rot: 3,    z: 7, start: 0.28, end: 0.70, turns: 0.32, swirl: 45, phase: 3.6, s0: 0.55 },
    { id: "speed",   x: 0,   y: 43,  mx: 0,   my: 31,  rot: -2,   z: 5, start: 0.30, end: 0.74, turns: 0.28, swirl: 40, phase: 5.8, s0: 0.55 },
  ];

  const aboutCards = [];
  if (aboutCardsWrap) {
    CARD_CFG.forEach((cfg) => {
      const el = aboutCardsWrap.querySelector('[data-card="' + cfg.id + '"]');
      if (el) aboutCards.push({ el, cfg, w: 220, h: 120 });
    });
  }

  let aboutHeight = 0;
  const measureAbout = () => {
    if (!aboutSection) return;
    aboutHeight = aboutSection.offsetHeight;
    for (const c of aboutCards) {
      c.w = c.el.offsetWidth || 220;
      c.h = c.el.offsetHeight || 120;
    }
  };
  const aboutProgress = () => {
    if (!aboutSection) return 0;
    const rect = aboutSection.getBoundingClientRect();
    const total = Math.max(1, aboutHeight - window.innerHeight);
    return clamp(-rect.top / total);
  };

  const updateAbout = (sp, time) => {
    if (!aboutSection || reduceMotion) return;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const mobile = vw < 720;

    // Statement: words light up first, then the copy floats away.
    if (aboutStatement) {
      const fade = smoothstep(0.085, 0.23, sp);
      aboutStatement.style.opacity = String(1 - fade);
      aboutStatement.style.transform = "translate3d(-50%, calc(-50% + " + (-28 * fade).toFixed(1) + "px), 0)";
    }
    const n = aboutWords.length;
    if (n) {
      const wp = clamp(sp / 0.11);
      for (let i = 0; i < n; i++) {
        aboutWords[i].style.opacity = lerp(0.16, 1, clamp((wp * (n + 3) - i) / 3)).toFixed(3);
      }
    }

    // Logo: a tiny mark that blooms to full size.
    const bloom = smoothstep(0.04, 0.46, sp);
    if (aboutLogo) {
      const scale = lerp(0.09, 1, easeOut(bloom));
      const bob = Math.sin(time * 1.1) * 2.5 * bloom;
      const lift = -18 * smoothstep(0.72, 1, sp);
      aboutLogo.style.opacity = smoothstep(0.012, 0.055, sp).toFixed(3);
      aboutLogo.style.transform =
        "translate3d(-50%, calc(-50% + " + (bob + lift).toFixed(1) + "px), 0) scale(" + scale.toFixed(4) + ")";
    }
    if (aboutHalo) {
      aboutHalo.style.opacity = (bloom * 0.95).toFixed(3);
      aboutHalo.style.transform = "translate3d(-50%, -50%, 0) scale(" + lerp(0.55, 1, bloom).toFixed(3) + ")";
    }
    if (aboutCue) {
      const cueFade = 1 - smoothstep(0.01, 0.06, sp);
      aboutCue.style.opacity = cueFade.toFixed(3);
      aboutCue.style.transform = "translate3d(-50%, " + (16 * (1 - cueFade)).toFixed(1) + "px, 0)";
    }

    // Cards: fly out from the logo on an arc, settle, then drift gently.
    const rise = smoothstep(0.72, 1, sp);
    for (const c of aboutCards) {
      const el = c.el;
      const cfg = c.cfg;
      if (el.offsetParent === null) continue; // hidden at this breakpoint
      const p = smoothstep(cfg.start, cfg.end, sp);
      if (p <= 0) {
        if (el.style.opacity !== "0") {
          el.style.opacity = "0";
          el.style.transform = "translate3d(-50%, -50%, 0) scale(.5)";
          el.style.zIndex = String(cfg.z);
        }
        continue;
      }
      const e = easeOut(p);
      const maxX = Math.max(0, vw / 2 - c.w / 2 - 14);
      const maxY = Math.max(0, vh / 2 - Math.min(c.h, 160) / 2 - 66);
      const finalX = clamp((mobile ? cfg.mx : cfg.x) * vw / 100, -maxX, maxX);
      const finalY = clamp((mobile ? cfg.my : cfg.y) * vh / 100, -maxY, maxY);
      const ang = cfg.phase + e * cfg.turns * Math.PI * 2;
      const swirl = Math.sin(Math.PI * p) * cfg.swirl * (mobile ? 0.55 : 1);
      const x = finalX * e + Math.cos(ang) * swirl;
      const y = finalY * e + Math.sin(ang) * swirl * 0.6;
      const rot = cfg.rot * (e * 2 - 1);
      const scale = lerp(cfg.s0 || 0.55, 1, e) * (mobile ? 0.96 : 1);
      const op = smoothstep(cfg.start, cfg.start + 0.07, sp);
      const driftX = Math.sin(time * 0.55 + cfg.phase) * 3 * e;
      const driftY = Math.cos(time * 0.45 + cfg.phase * 1.3) * 4 * e;
      el.style.opacity = op.toFixed(3);
      el.style.transform =
        "translate3d(calc(-50% + " + (x + driftX).toFixed(1) + "px), calc(-50% + " + (y - rise * 24 + driftY).toFixed(1) + "px), 0) rotate(" +
        rot.toFixed(2) + "deg) scale(" + scale.toFixed(3) + ")";
      el.style.zIndex = String(cfg.z);
    }
  };

  /* ------------------------------------------------------------------ *
   *  Closing CTA — interactive dot field
   * ------------------------------------------------------------------ */
  const dotPanel = document.querySelector(".sh-closing-panel");
  const dotCanvas = dotPanel && dotPanel.querySelector(".sh-dotfield");
  const dots = {
    ready: false,
    ctx: null,
    list: [],
    w: 0,
    h: 0,
    dpr: 1,
    pointer: { x: -9999, y: -9999, active: false },
  };

  const setupDots = () => {
    if (!dotPanel || !dotCanvas) return;
    const w = dotPanel.clientWidth;
    const h = dotPanel.clientHeight;
    if (!w || !h) return;
    dots.w = w;
    dots.h = h;
    dots.dpr = Math.min(window.devicePixelRatio || 1, 2);
    dotCanvas.width = Math.round(w * dots.dpr);
    dotCanvas.height = Math.round(h * dots.dpr);
    dots.ctx = dotCanvas.getContext("2d");
    if (!dots.ctx) return;
    dots.ctx.setTransform(dots.dpr, 0, 0, dots.dpr, 0, 0);
    const gap = 18;
    const list = [];
    for (let y = gap * 0.6; y < h; y += gap) {
      for (let x = gap * 0.6; x < w; x += gap) {
        const nx = x / w;
        const ny = y / h;
        const d1 = Math.hypot((nx - 0.12) * 1.05, (ny - 0.7) * 0.92);
        const d2 = Math.hypot((nx - 0.9) * 1.0, (ny - 0.62) * 0.86);
        const field = Math.max(0, 1 - d1 / 0.36) + Math.max(0, 1 - d2 / 0.32);
        const checker = ((Math.round(x / gap) + Math.round(y / gap)) & 1) === 0;
        const dark = field > 0.2 && (checker || field > 0.62);
        list.push({
          x,
          y,
          ox: 0,
          oy: 0,
          phase: (x * 0.13 + y * 0.07) % 6.28,
          alpha: dark ? 0.52 : 0.15,
          size: dark ? 1.7 : 1.1,
        });
      }
    }
    dots.list = list;
    dots.ready = true;
    drawDots(0);
  };

  const drawDots = (time) => {
    if (!dots.ready) return;
    const { ctx, list, w, h, pointer } = dots;
    ctx.clearRect(0, 0, w, h);
    const animate = !reduceMotion;
    for (const d of list) {
      let tx = 0;
      let ty = 0;
      let boost = 0;
      if (animate && pointer.active) {
        const dx = d.x - pointer.x;
        const dy = d.y - pointer.y;
        const dist = Math.hypot(dx, dy);
        if (dist < 130 && dist > 0.01) {
          const f = 1 - dist / 130;
          tx = (dx / dist) * 11 * f;
          ty = (dy / dist) * 11 * f;
          boost = f;
        }
      }
      if (animate) {
        d.ox += (tx - d.ox) * 0.16;
        d.oy += (ty - d.oy) * 0.16;
      }
      const wobX = animate ? Math.sin(time * 0.9 + d.phase) * 0.6 : 0;
      const wobY = animate ? Math.cos(time * 0.75 + d.phase) * 0.6 : 0;
      const s = d.size + boost * 0.9;
      ctx.fillStyle = "rgba(26,26,26," + (d.alpha + boost * 0.4).toFixed(3) + ")";
      ctx.fillRect(d.x + d.ox + wobX - s / 2, d.y + d.oy + wobY - s / 2, s, s);
    }
  };

  if (dotPanel && dotCanvas && finePointer) {
    dotPanel.addEventListener("pointermove", (e) => {
      const r = dotCanvas.getBoundingClientRect();
      dots.pointer.x = e.clientX - r.left;
      dots.pointer.y = e.clientY - r.top;
      dots.pointer.active = true;
      requestTick();
    });
    dotPanel.addEventListener("pointerleave", () => {
      dots.pointer.active = false;
      requestTick();
    });
  }

  /* ------------------------------------------------------------------ *
   *  Scroll-driven frame loop (hero scrub, about scene, dot field)
   * ------------------------------------------------------------------ */
  let aboutVisible = false;
  let closingVisible = false;
  let rafId = 0;

  const tick = (now) => {
    rafId = 0;
    const time = now / 1000;
    updateHero(window.scrollY);
    if (aboutVisible && aboutSection) updateAbout(aboutProgress(), time);
    if (closingVisible && dots.ready) drawDots(time);
    if (aboutVisible || closingVisible) rafId = requestAnimationFrame(tick);
  };
  const requestTick = () => {
    if (!rafId) rafId = requestAnimationFrame(tick);
  };

  window.addEventListener("scroll", requestTick, { passive: true });

  if ("IntersectionObserver" in window) {
    if (aboutSection && !reduceMotion) {
      const aio = new IntersectionObserver(
        (entries) => {
          for (const entry of entries) {
            aboutVisible = entry.isIntersecting;
            if (aboutVisible) {
              measureAbout();
              requestTick();
            }
          }
        },
        { rootMargin: "180px 0px 180px 0px" }
      );
      aio.observe(aboutSection);
    }
    if (dotPanel && !reduceMotion) {
      const dio = new IntersectionObserver(
        (entries) => {
          for (const entry of entries) {
            closingVisible = entry.isIntersecting;
            if (closingVisible) requestTick();
          }
        },
        { rootMargin: "140px 0px 140px 0px" }
      );
      dio.observe(dotPanel);
    }
  }

  /* ------------------------------------------------------------------ *
   *  Feature rail — auto-advance, dots, pause/play, drag
   * ------------------------------------------------------------------ */
  const rail = document.querySelector("[data-rail]");
  let railMeasure = null;

  if (rail) {
    const viewport = rail.querySelector("[data-rail-viewport]");
    const track = rail.querySelector("[data-rail-track]");
    const railSection = rail.closest("section") || document;
    const dotsWrap = railSection.querySelector(".sh-rail-dots");
    const toggle = railSection.querySelector(".sh-rail-toggle");
    const cards = track ? [...track.children] : [];

    if (viewport && track && dotsWrap && toggle && cards.length) {
      let page = 0;
      let pages = 1;
      let perView = 1;
      let step = 0;
      let gap = 14;
      let currentOffset = 0;
      let playing = !reduceMotion;
      let hoverPaused = false;
      let dragging = false;
      let pointerId = null;
      let startX = 0;
      let dx = 0;

      const offsetFor = (p) => Math.min(p * perView, Math.max(0, cards.length - perView)) * step;

      const syncDots = () => {
        [...dotsWrap.children].forEach((b, i) => b.setAttribute("aria-current", i === page ? "true" : "false"));
      };

      const place = (offset, animate) => {
        currentOffset = offset;
        track.style.transition = animate ? "" : "none";
        track.style.transform = "translate3d(" + (-offset).toFixed(1) + "px,0,0)";
      };

      const applyPage = (animate = true) => {
        page = clamp(page, 0, pages - 1);
        place(offsetFor(page), animate);
        syncDots();
      };

      const buildDots = () => {
        dotsWrap.textContent = "";
        toggle.hidden = pages <= 1;
        for (let i = 0; i < pages; i++) {
          const b = document.createElement("button");
          b.type = "button";
          b.className = "sh-rail-dot";
          b.setAttribute("aria-label", "Go to feature page " + (i + 1) + " of " + pages);
          b.addEventListener("click", () => {
            page = i;
            applyPage(true);
          });
          dotsWrap.append(b);
        }
        syncDots();
      };

      const measure = () => {
        const cs = getComputedStyle(track);
        gap = parseFloat(cs.columnGap || cs.gap) || 14;
        const cardW = cards[0].offsetWidth || 1;
        step = cardW + gap;
        perView = Math.max(1, Math.round((viewport.clientWidth + gap) / step));
        pages = perView >= cards.length ? 1 : Math.max(1, Math.ceil(cards.length / perView));
        page = clamp(page, 0, pages - 1);
        buildDots();
        applyPage(false);
      };

      const setPlaying = (v) => {
        playing = v;
        toggle.classList.toggle("paused", !v);
        toggle.setAttribute("aria-pressed", String(!v));
        toggle.setAttribute("aria-label", v ? "Pause automatic scrolling" : "Play automatic scrolling");
      };

      toggle.addEventListener("click", () => setPlaying(!playing));

      rail.addEventListener("pointerenter", (e) => {
        if (e.pointerType === "mouse") hoverPaused = true;
      });
      rail.addEventListener("pointerleave", () => { hoverPaused = false; });
      rail.addEventListener("focusin", () => { hoverPaused = true; });
      rail.addEventListener("focusout", () => { hoverPaused = false; });

      // Drag / swipe
      viewport.addEventListener("pointerdown", (e) => {
        if (e.pointerType === "mouse" && e.button !== 0) return;
        if (pages <= 1) return;
        dragging = true;
        pointerId = e.pointerId;
        startX = e.clientX;
        dx = 0;
        track.style.transition = "none";
        try { viewport.setPointerCapture(pointerId); } catch (err) {}
      });
      viewport.addEventListener("pointermove", (e) => {
        if (!dragging || e.pointerId !== pointerId) return;
        dx = e.clientX - startX;
        const max = offsetFor(pages - 1);
        let next = currentOffset - (e.clientX - startX);
        if (next < 0) next *= 0.35;
        if (next > max) next = max + (next - max) * 0.35;
        track.style.transform = "translate3d(" + (-next).toFixed(1) + "px,0,0)";
      });
      const endDrag = (e) => {
        if (!dragging) return;
        if (e && e.pointerId !== undefined && e.pointerId !== pointerId) return;
        dragging = false;
        if (pointerId !== null) {
          try { viewport.releasePointerCapture(pointerId); } catch (err) {}
        }
        pointerId = null;
        const threshold = Math.max(36, step * perView * 0.18);
        if (dx < -threshold && page < pages - 1) page += 1;
        else if (dx > threshold && page > 0) page -= 1;
        dx = 0;
        applyPage(true);
      };
      viewport.addEventListener("pointerup", endDrag);
      viewport.addEventListener("pointercancel", endDrag);

      // Auto-advance while the rail is on screen and the visitor is not interacting.
      window.setInterval(() => {
        if (!playing || dragging || hoverPaused || pages <= 1 || document.hidden) return;
        const r = rail.getBoundingClientRect();
        if (r.bottom < -80 || r.top > window.innerHeight + 80) return;
        page = (page + 1) % pages;
        applyPage(true);
      }, 4200);

      setPlaying(playing);
      measure();
      railMeasure = measure;

      if ("ResizeObserver" in window) {
        let rt = 0;
        const ro = new ResizeObserver(() => {
          window.clearTimeout(rt);
          rt = window.setTimeout(measure, 80);
        });
        ro.observe(viewport);
      }
    }
  }

  /* ------------------------------------------------------------------ *
   *  Browser mock — subtle pointer tilt
   * ------------------------------------------------------------------ */
  const browser = document.querySelector("[data-tilt]");
  if (browser && !reduceMotion && finePointer) {
    const host = browser.parentElement;
    let tx = 0;
    let ty = 0;
    let cx = 0;
    let cy = 0;
    let tiltRaf = 0;
    const loop = () => {
      tiltRaf = 0;
      cx += (tx - cx) * 0.12;
      cy += (ty - cy) * 0.12;
      browser.style.transform = "perspective(1100px) rotateX(" + cy.toFixed(3) + "deg) rotateY(" + cx.toFixed(3) + "deg)";
      if (Math.abs(cx - tx) > 0.01 || Math.abs(cy - ty) > 0.01) tiltRaf = requestAnimationFrame(loop);
    };
    const kick = () => {
      if (!tiltRaf) tiltRaf = requestAnimationFrame(loop);
    };
    host.addEventListener("pointermove", (e) => {
      const r = browser.getBoundingClientRect();
      const px = clamp((e.clientX - r.left) / r.width, -0.5, 1.5) - 0.5;
      const py = clamp((e.clientY - r.top) / r.height, -0.5, 1.5) - 0.5;
      tx = px * -5;
      ty = py * 5;
      kick();
    });
    host.addEventListener("pointerleave", () => {
      tx = 0;
      ty = 0;
      kick();
    });
  }

  /* ------------------------------------------------------------------ *
   *  FAQ accordion
   * ------------------------------------------------------------------ */
  document.querySelectorAll(".sh-faq-item").forEach((item, index) => {
    const btn = item.querySelector(".sh-faq-q");
    const panel = item.querySelector(".sh-faq-a");
    if (!btn || !panel) return;
    const setOpen = (open) => {
      item.classList.toggle("open", open);
      btn.setAttribute("aria-expanded", String(open));
      if (open) panel.removeAttribute("inert");
      else panel.setAttribute("inert", "");
    };
    // The first question starts open, like the original product page.
    setOpen(index === 0);
    btn.addEventListener("click", () => setOpen(btn.getAttribute("aria-expanded") !== "true"));
  });

  /* ------------------------------------------------------------------ *
   *  Replay the demo GIF
   * ------------------------------------------------------------------ */
  const replay = document.querySelector("[data-replay]");
  const gif = document.querySelector("[data-demo-gif]");
  if (replay && gif) {
    const src = gif.getAttribute("src");
    replay.addEventListener("click", () => {
      gif.setAttribute("src", src.split("?")[0] + "?r=" + Date.now());
    });
  }

  /* ------------------------------------------------------------------ *
   *  Resize + boot
   * ------------------------------------------------------------------ */
  let resizeTimer = 0;
  window.addEventListener(
    "resize",
    () => {
      window.clearTimeout(resizeTimer);
      resizeTimer = window.setTimeout(() => {
        measureAbout();
        setupDots();
        if (railMeasure) railMeasure();
        updateHero(window.scrollY);
        if (aboutVisible) updateAbout(aboutProgress(), performance.now() / 1000);
        requestTick();
      }, 120);
    },
    { passive: true }
  );

  measureAbout();
  setupDots();
  updateHero(window.scrollY);
  if (aboutVisible || closingVisible) requestTick();

  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(() => {
      measureAbout();
      if (railMeasure) railMeasure();
      setupDots();
    }).catch(() => {});
  }
})();
