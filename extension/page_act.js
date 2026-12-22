// A control on the page used directly, the way the page itself would: the element at a point (what a click there
// would reach, so nothing hidden under a pop-up), pressed or chosen, and its new state read back.
// Runs inside the page (chrome.scripting); must not use anything from outside this function.
export function actAt(cmd) {
  const clean = (s) => String(s || "").replace(/\s+/g, " ").trim();
  const words = (s) => clean(s).toLowerCase().split(/[^\p{L}\p{N}]+/u).filter((w) => w.length > 1);
  // The point in this page's own pixels: the app measured the page's area on screen (px) and the point in it.
  const x = (cmd.px / cmd.vw_px) * innerWidth, y = (cmd.py / cmd.vh_px) * innerHeight;
  if (!(x >= 0 && y >= 0 && x < innerWidth && y < innerHeight)) return { ok: false, why: "outside the page" };
  let el = document.elementFromPoint(x, y);
  for (let i = 0; el && el.shadowRoot && i < 6; i++) {  // into web components, as a click would go
    const inner = el.shadowRoot.elementFromPoint(x, y);
    if (!inner || inner === el) break;
    el = inner;
  }
  if (!el) return { ok: false, why: "nothing there" };
  if (el.tagName === "IFRAME" || el.tagName === "FRAME") return { ok: false, why: "inside a frame" };
  const ACT = 'a[href],button,input,select,textarea,summary,label,[role=button],[role=link],[role=checkbox],[role=switch],' +
    '[role=radio],[role=tab],[role=menuitem],[role=menuitemcheckbox],[role=menuitemradio],[role=option],[role=treeitem],' +
    '[role=gridcell],[onclick],[tabindex]:not([tabindex="-1"])';
  const up = (n) => n.parentElement || (n.parentNode && n.parentNode.host) || null;
  let target = null;
  for (let n = el, d = 0; n && d < 8; n = up(n), d++) if (n.matches && n.matches(ACT)) { target = n; break; }
  if (!target) return { ok: false, why: "no control at that point" };
  const name = clean(target.getAttribute("aria-label") || target.getAttribute("title") || target.innerText ||
    target.value || target.getAttribute("placeholder") || target.getAttribute("alt") || "");
  // It must be the control that was meant: some word of the name it was found by is in its own.
  const want = words(cmd.name || "");
  const have = new Set(words(name + " " + (target.id || "") + " " + (target.getAttribute("name") || "")));
  if (want.length && !want.some((w) => have.has(w) || [...have].some((h) => h.startsWith(w) || w.startsWith(h))))
    return { ok: false, why: `the control there is ${JSON.stringify(name.slice(0, 60))}` };
  if (target.disabled || target.getAttribute("aria-disabled") === "true") return { ok: false, why: "it is disabled" };
  const state = () => ({
    checked: target.type === "checkbox" || target.type === "radio" ? target.checked
      : target.getAttribute("aria-checked") != null ? target.getAttribute("aria-checked") === "true" : undefined,
    expanded: target.getAttribute("aria-expanded") != null ? target.getAttribute("aria-expanded") === "true" : undefined,
    selected: target.getAttribute("aria-selected") != null ? target.getAttribute("aria-selected") === "true" : undefined,
    value: target.tagName === "SELECT" ? clean((target.selectedOptions[0] || {}).textContent) : undefined,
  });
  const before = state();
  if (cmd.kind === "choose") {  // a dropdown of the page's own (<select>): the option, by its words
    if (target.tagName !== "SELECT") return { ok: false, why: "not a dropdown" };
    const w = clean(cmd.text).toLowerCase();
    const opts = [...target.options];
    const opt = opts.find((o) => clean(o.textContent).toLowerCase() === w) || opts.find((o) => clean(o.textContent).toLowerCase().startsWith(w))
      || opts.find((o) => clean(o.textContent).toLowerCase().includes(w));
    if (!opt) return { ok: false, why: "no such option", options: opts.slice(0, 30).map((o) => clean(o.textContent)) };
    target.focus();
    const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set;
    set.call(target, opt.value);
    target.dispatchEvent(new Event("input", { bubbles: true }));
    target.dispatchEvent(new Event("change", { bubbles: true }));
    return { ok: true, did: `chose ${JSON.stringify(clean(opt.textContent))}`, name, role: "dropdown", before, after: state() };
  }
  if (target.tagName === "SELECT" || (target.tagName === "INPUT" && !/^(checkbox|radio|button|submit|reset|image)$/i.test(target.type))
      || target.tagName === "TEXTAREA" || target.isContentEditable)
    return { ok: false, why: "a field or dropdown: the keyboard and the mouse handle those" };
  // A press as the page sees one: pointer and mouse events at the point, then the click.
  const at = { bubbles: true, cancelable: true, composed: true, clientX: x, clientY: y, view: window, button: 0 };
  try {
    target.dispatchEvent(new PointerEvent("pointerdown", { ...at, pointerId: 1, isPrimary: true }));
    target.dispatchEvent(new MouseEvent("mousedown", at));
    if (target.focus) target.focus({ preventScroll: true });
    target.dispatchEvent(new PointerEvent("pointerup", { ...at, pointerId: 1, isPrimary: true }));
    target.dispatchEvent(new MouseEvent("mouseup", at));
    target.click();
  } catch (e) {
    return { ok: false, why: String((e && e.message) || e) };
  }
  return { ok: true, did: "pressed", name: name.slice(0, 120), role: (target.getAttribute("role") || target.tagName).toLowerCase(),
    href: target.tagName === "A" ? target.href : undefined, before, after: state() };
}
