// What is on the page, read by the page itself: every control and piece of text in view, its name, what it is,
// whether it reacts to clicks, whether it is on top where it would be clicked, its state, and its box in CSS
// pixels. Runs inside the tab (chrome.scripting.executeScript), so it needs no debugger and sees the page the
// moment it is drawn. Self-contained: it is also sent as text.
export function readPage() {
  const MAX = 1600, MAX_TEXT = 500;  // controls first: a pop-up or calendar is often last in the page
  let texts = 0;
  const vw = innerWidth, vh = innerHeight;
  const items = [];
  const ROLE_OF_TAG = { A: "link", BUTTON: "button", SELECT: "dropdown", TEXTAREA: "textfield", SUMMARY: "button",
    OPTION: "menuitem", IMG: "image", H1: "heading", H2: "heading", H3: "heading", H4: "heading", H5: "heading", H6: "heading" };
  const ROLE_OF_ARIA = { button: "button", link: "link", checkbox: "checkbox", switch: "checkbox", radio: "radiobutton",
    textbox: "textfield", searchbox: "textfield", combobox: "combobox", listbox: "list", option: "listitem",
    menuitem: "menuitem", menuitemcheckbox: "menuitem", menuitemradio: "menuitem", tab: "tabitem", gridcell: "dataitem",
    cell: "dataitem", slider: "slider", spinbutton: "spinner", treeitem: "treeitem", img: "image",
    heading: "heading", dialog: "dialog", alertdialog: "dialog" };
  const INPUT_ROLE = { checkbox: "checkbox", radio: "radiobutton", button: "button", submit: "button", reset: "button",
    image: "button", range: "slider", number: "spinner", file: "button", color: "button" };
  // Up one step in the page as drawn: through a web component's shadow root to the element holding it.
  const up = (n) => n.parentElement || (n.parentNode && n.parentNode.host) || null;
  const within = (a, b) => { for (let n = b; n; n = up(n)) if (n === a) return true; return false; };
  const clean = (s) => String(s || "").replace(/\s+/g, " ").trim();
  const byId = (ids) => clean(ids.split(/\s+/).map((i) => (document.getElementById(i) || {}).textContent || "").join(" "));

  function roleOf(el) {
    const aria = (el.getAttribute("role") || "").split(" ")[0];
    if (ROLE_OF_ARIA[aria]) return ROLE_OF_ARIA[aria];
    if (el.tagName === "INPUT") {
      const t = (el.type || "text").toLowerCase();
      if (t === "hidden") return "";
      return INPUT_ROLE[t] || "textfield";
    }
    if (el.isContentEditable && (!el.parentElement || !el.parentElement.isContentEditable)) return "textfield";
    if (el.tagName === "A" && !el.hasAttribute("href") && !el.onclick && !el.hasAttribute("tabindex")) return "";
    return ROLE_OF_TAG[el.tagName] || "";
  }

  // Name from its contents, as the browser computes it: a part's own label stands for that part's words.
  function fromContents(el, depth) {
    let out = "";
    for (const n of el.childNodes) {
      if (n.nodeType === 3) { out += " " + n.textContent; continue; }
      if (n.nodeType !== 1 || depth > 12) continue;
      if (n.getAttribute("aria-hidden") === "true" || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(n.tagName)) continue;
      const own = n.getAttribute("aria-label") || (n.tagName === "IMG" ? n.alt : "");
      out += " " + (own || fromContents(n, depth + 1));
      if (out.length > 400) break;
    }
    return out;
  }

  function nameOf(el, role) {
    let n = el.getAttribute("aria-label");
    if (!n && el.hasAttribute("aria-labelledby")) n = byId(el.getAttribute("aria-labelledby"));
    if (!n && el.labels && el.labels.length) n = clean([...el.labels].map((l) => l.innerText).join(" "));
    if (!n && el.tagName === "IMG") n = el.alt;
    if (!n && /textfield|combobox|spinner|slider|dropdown/.test(role)) n = el.placeholder || el.title || el.getAttribute("aria-placeholder");
    if (!n && el.tagName === "INPUT" && /button|submit|reset/.test(el.type)) n = el.value;
    if (!n && !/textfield|combobox|dropdown/.test(role)) n = fromContents(el, 0);
    if (!n) n = el.title;
    return clean(n).slice(0, 200);
  }

  function valueOf(el, role) {
    if (el.tagName === "INPUT" && el.type === "password") return el.value ? "(filled)" : "";
    if (el.tagName === "SELECT") return clean(el.selectedOptions && el.selectedOptions[0] ? el.selectedOptions[0].text : "");
    if ("value" in el && /textfield|combobox|spinner|slider/.test(role)) return clean(el.value).slice(0, 200);
    if (el.isContentEditable) return clean(el.innerText).slice(0, 200);
    if (el.tagName === "A" && el.href) return el.href.slice(0, 200);
    return "";
  }

  // Reacts to clicks though it is no control: a handler on it, or the hand pointer where its parent has none.
  const CONTROLS = "a[href],button,input,select,textarea,[role=button],[role=link],[role=checkbox],[role=radio],[role=tab],"
    + "[role=menuitem],[role=option],[role=combobox],[role=textbox],[role=switch],[role=gridcell],[contenteditable=true]";
  function pressable(el, cs) {
    // (a wrapper around real controls is not one: they are the targets)
    if (el.querySelector(CONTROLS)) return false;
    if (el.onclick || el.hasAttribute("onclick") || el.hasAttribute("ng-click")
        || el.hasAttribute("@click") || el.hasAttribute("v-on:click")) return true;
    if (el.tabIndex >= 0 && el.hasAttribute("tabindex")) return true;
    if (cs.cursor === "pointer") {
      const p = up(el);
      return !p || getComputedStyle(p).cursor !== "pointer";
    }
    return false;
  }

  // The part of it its scrolling or clipping boxes let show (a calendar keeps next month's days beside the one
  // shown, cut off): null when less than half shows.
  const clipCache = new Map();
  function clipOf(el) {
    if (!el || el === document.body || el === document.documentElement) return [0, 0, vw, vh];
    if (clipCache.has(el)) return clipCache.get(el);
    let c = clipOf(up(el));
    const cs = getComputedStyle(el);
    if (cs.overflowX !== "visible" || cs.overflowY !== "visible" || cs.clipPath !== "none" || cs.contain.includes("paint")) {
      const r = el.getBoundingClientRect();
      c = [Math.max(c[0], r.left), Math.max(c[1], r.top), Math.min(c[2], r.right), Math.min(c[3], r.bottom)];
    }
    clipCache.set(el, c);
    return c;
  }
  function shownPart(el, r) {
    const c = clipOf(up(el));
    const x0 = Math.max(r.left, c[0]), y0 = Math.max(r.top, c[1]), x1 = Math.min(r.right, c[2]), y1 = Math.min(r.bottom, c[3]);
    if (x1 - x0 < 1 || y1 - y0 < 1 || (x1 - x0) * (y1 - y0) < 0.5 * r.width * r.height) return null;
    return { left: x0, top: y0, right: x1, bottom: y1, width: x1 - x0, height: y1 - y0 };
  }

  // On top at its middle, or else at another of a few points inside it (partly under a bar is still clickable).
  function onTop(el, r) {
    for (const [fx, fy] of [[0.5, 0.5], [0.25, 0.5], [0.75, 0.5], [0.5, 0.25], [0.5, 0.75]])
      if (onTopAt(el, r.left + r.width * fx, r.top + r.height * fy)) return true;
    return false;
  }

  function onTopAt(el, px, py) {
    const x = Math.min(Math.max(px, 0), vw - 1), y = Math.min(Math.max(py, 0), vh - 1);
    let hit = document.elementFromPoint(x, y);
    while (hit && hit.shadowRoot) {  // into web components, to what is really there
      const inner = hit.shadowRoot.elementFromPoint(x, y);
      if (!inner || inner === hit) break;
      hit = inner;
    }
    if (!hit) return false;
    if (hit === el || within(el, hit) || within(hit, el)) return true;
    // A label or decoration drawn over its own control (a field's floating label): the same small group, and
    // nothing that is itself a control.
    if (!hit.matches(CONTROLS)) {
      const own = el.getBoundingClientRect(), size = Math.max(own.width * own.height, 1);
      let a = up(el);
      for (let i = 0; a && i < 3; i++, a = up(a)) {
        if (a === document.body || a === document.documentElement) break;
        const ar = a.getBoundingClientRect();
        // (a field's own small wrapper around it, not the page around it)
        if (ar.width * ar.height > 4 * size || ar.left > own.left + 1 || ar.top > own.top + 1 || ar.right < own.right - 1
            || ar.bottom < own.bottom - 1) break;
        if (within(a, hit)) return true;
      }
    }
    const lab = hit.closest && hit.closest("label");
    return !!(lab && el.labels && [...el.labels].includes(lab));
  }

  function ownText(el) {
    let t = "";
    for (const n of el.childNodes) if (n.nodeType === 3) t += n.textContent;
    return clean(t);
  }

  let active = document.activeElement;
  while (active && active.shadowRoot && active.shadowRoot.activeElement) active = active.shadowRoot.activeElement;
  const SKIP = /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|META|LINK|HEAD)$/;
  const taken = new Map();  // control listed -> its item: words inside it are its name

  function add(el, role, name, r, extra) {
    let outer = null;
    for (let p = up(el); p; p = up(p)) if (taken.has(p)) { outer = taken.get(p); break; }
    const item = Object.assign({ role, name, value: valueOf(el, role), x: r.left, y: r.top, w: r.width, h: r.height,
      enabled: !(el.disabled || el.getAttribute("aria-disabled") === "true"), top: true, clickable: true }, extra);
    if (active === el) item.focused = true;
    // The same control twice (a cell and the button in it): the inner one, which takes the click, stands.
    if (outer && outer.name === name) outer.drop = true;
    items.push(item);
    if (!/textfield|combobox|list/.test(role)) taken.set(el, item);
  }

  // A checkbox drawn by its label, the real box hidden: the label is the control.
  function hiddenToggle(label) {
    const c = label.control;
    if (!c || !/^(checkbox|radio)$/.test(c.type)) return null;
    const cr = c.getBoundingClientRect(), ccs = getComputedStyle(c);
    return (Number(ccs.opacity) === 0 || cr.width < 4 || cr.height < 4 || ccs.visibility === "hidden" || ccs.display === "none") ? c : null;
  }

  // One element; false when nothing inside it can show.
  function visit(el) {
    if (SKIP.test(el.tagName)) return false;
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.contentVisibility === "hidden") return false;
    const box = el.getBoundingClientRect();
    if (box.width < 2 || box.height < 2 || box.bottom <= 0 || box.right <= 0 || box.top >= vh || box.left >= vw) return true;
    const r = shownPart(el, box);
    if (!r || r.width < 2 || r.height < 2) return true;
    if (el.tagName === "IFRAME" || el.tagName === "FRAME" || el.tagName === "EMBED" || el.tagName === "OBJECT") {
      // Another page inside this one (often a consent banner): Windows' list stands for its area.
      if (onTop(el, r)) items.push({ role: "frame", name: "", value: "", x: r.left, y: r.top, w: r.width, h: r.height, top: true });
      return false;
    }
    let inside = false;
    for (let p = up(el); p; p = up(p)) if (taken.has(p)) { inside = true; break; }
    if (cs.visibility === "hidden" || Number(cs.opacity) === 0) return true;
    if (el.tagName === "LABEL" && !inside) {
      const c = hiddenToggle(el);
      if (c) {
        if (onTop(el, r)) {
          add(c, c.type === "radio" ? "radiobutton" : "checkbox", nameOf(el, "button"), r, { checked: String(c.checked),
            enabled: !c.disabled });
          taken.set(el, items[items.length - 1]);
        } else taken.set(el, {});  // (covered: nor its words)
        return true;
      }
    }
    let role = roleOf(el);
    if (!role && !inside && pressable(el, cs)) role = "button";
    if (role && role !== "heading" && role !== "dialog" && role !== "image") {
      if (inside && !/textfield|combobox|dropdown|slider|spinner|checkbox|radiobutton|link|button|menuitem|listitem|dataitem|tabitem/.test(role)) return true;
      if (!onTop(el, r)) return true;  // covered where it would be clicked (behind a pop-up): not there for the user
      const extra = {};
      const checked = el.getAttribute("aria-checked") || el.getAttribute("aria-pressed") || el.getAttribute("aria-selected")
        || (el.type === "checkbox" || el.type === "radio" ? String(el.checked) : null);
      if (checked) extra.checked = checked;
      if (el.hasAttribute("aria-expanded")) extra.expanded = el.getAttribute("aria-expanded");
      add(el, role, nameOf(el, role), r, extra);
      return true;
    }
    if (inside) return true;
    const text = role === "dialog" ? "" : role === "image" ? nameOf(el, role) : ownText(el);
    if (text && texts++ < MAX_TEXT) items.push({ role: role === "heading" ? "text" : role || "text", name: text.slice(0, 300), value: "",
      x: r.left, y: r.top, w: r.width, h: r.height, enabled: true, top: true, clickable: false });
    if (role === "dialog") items.push({ role: "dialog", name: clean("dialog " + (el.getAttribute("aria-label") || "")).slice(0, 120), value: "", x: r.left, y: r.top,
      w: r.width, h: r.height, enabled: true, top: true, clickable: false });
    return true;
  }

  function walk(root) {
    for (const el of root.children) {
      if (items.length >= MAX) return;
      if (!visit(el)) continue;
      if (el.shadowRoot) walk(el.shadowRoot);  // a web component's own parts
      walk(el);
    }
  }
  walk(document.body || document.documentElement);
  for (let i = items.length - 1; i >= 0; i--) if (items[i].drop) items.splice(i, 1);
  return { title: document.title, url: location.href, vw, vh, dpr: devicePixelRatio, items, full: items.length < MAX };
}
