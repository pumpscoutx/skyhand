"""One controlled browser tab over the DevTools protocol.

Why this is fast: the model gets the page itself (no browser chrome, no other
windows), plus a numbered table of the page's interactive elements, so most
steps are `press #12` / `type #7 "..."` instead of pixel guesses. Input goes
straight into the page with Input.dispatch*, so the real mouse and keyboard
stay yours and the browser window can sit behind other windows.

Page text (element names, values) is untrusted: it reaches the model as data,
and every action still passes the safety gate. Password fields never send
their value.
"""
from __future__ import annotations

import base64
import io
import json
import re
import sys
import threading
from urllib.parse import quote_plus, urlsplit

from PIL import Image

from .cdp import CDP, CDPError

WORLD = "skyhand"
MAX_ELEMENTS = 300
KEEP_TABLES = 16
MAX_PAGE_TEXT = 2000  # characters of on-screen text sent with each element table

# Collects the visible, unobstructed, interactive elements of the page
# (including open shadow roots). Runs in Skyhand's isolated world: page
# scripts cannot see or change what it stores.
ELEMENTS_JS = r"""
((tableId, maxN, keep, maxText) => {
  const SEL = 'a[href],button,input:not([type=hidden]),select,textarea,summary,[role=button],[role=link],' +
    '[role=checkbox],[role=radio],[role=switch],[role=tab],[role=menuitem],[role=menuitemcheckbox],' +
    '[role=menuitemradio],[role=option],[role=combobox],[role=textbox],[role=searchbox],[role=slider],' +
    '[role=treeitem],[contenteditable=""],[contenteditable=true],[onclick],[tabindex]:not([tabindex="-1"])';
  const W = innerWidth, H = innerHeight, els = [], out = [], seen = new Set();
  const txt = s => (s || '').replace(/\s+/g, ' ').trim().slice(0, 120);
  const roleOf = el => {
    const r = el.getAttribute('role'); if (r) return r;
    const t = el.tagName.toLowerCase();
    if (t === 'a') return 'link';
    if (t === 'button' || t === 'summary') return 'button';
    if (t === 'select') return 'combobox';
    if (t === 'textarea' || el.isContentEditable) return 'textbox';
    if (t === 'input') {
      const ty = (el.type || 'text').toLowerCase();
      if (['checkbox', 'radio'].includes(ty)) return ty;
      if (['submit', 'button', 'reset', 'image'].includes(ty)) return 'button';
      if (ty === 'range') return 'slider';
      return ty === 'search' ? 'searchbox' : 'textbox';
    }
    return 'clickable';
  };
  // A <label> wrapping its control: its text minus the control's own (a select's options).
  const labelText = (el, lab) => {
    let t = lab.innerText || '';
    for (const o of (el.options ? [...el.options].map(o => o.text) : [el.innerText || ''])) if (o) t = t.replace(o, ' ');
    return t;
  };
  const nameOf = el => {
    const by = el.getAttribute('aria-labelledby');
    const lab = el.getAttribute('aria-label') ||
      (by && by.split(/\s+/).map(i => document.getElementById(i)?.innerText || '').join(' ')) ||
      (el.labels && el.labels[0] && labelText(el, el.labels[0])) || '';
    if (txt(lab)) return txt(lab);
    const t = el.tagName.toLowerCase();
    if (t !== 'input' && t !== 'textarea' && t !== 'select') {
      const inner = txt(el.innerText);
      if (inner) return inner;
    } else if (['submit', 'button', 'reset'].includes((el.type || '').toLowerCase())) return txt(el.value);
    return txt(el.title || el.querySelector?.('img[alt]')?.alt || el.getAttribute('alt') || '');
  };
  const valueOf = el => {
    const t = el.tagName.toLowerCase();
    if (t === 'select') return txt(el.selectedOptions?.[0]?.text);
    if (t === 'input') {
      const ty = (el.type || '').toLowerCase();
      if (ty === 'password') return el.value ? '(filled)' : '';
      if (ty === 'checkbox' || ty === 'radio') return el.checked ? 'checked' : 'unchecked';
      if (['submit', 'button', 'reset', 'image'].includes(ty)) return '';
      return txt(el.value);
    }
    if (t === 'textarea') return txt(el.value);
    const c = el.getAttribute('aria-checked') ?? el.getAttribute('aria-selected');
    return c === 'true' ? 'checked' : c === 'false' ? 'unchecked' : '';
  };
  const consider = el => {
    if (seen.has(el) || els.length >= maxN) return;
    seen.add(el);
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return;
    const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
    if (cx < 0 || cy < 0 || cx >= W || cy >= H) return;
    const st = getComputedStyle(el);
    if (st.visibility === 'hidden' || st.display === 'none' || st.opacity === '0') return;
    const root = el.getRootNode();
    const hit = root.elementFromPoint ? root.elementFromPoint(cx, cy) : null;
    if (hit && hit.tagName === 'SKYHAND-OVERLAY') return;  // under Skyhand's own controls
    if (hit && !(hit === el || el.contains(hit) || hit.contains(el) ||
                 (el.labels && [...el.labels].some(l => l.contains(hit))))) return;  // covered
    els.push(el);
    const o = {n: els.length, role: roleOf(el), x: r.left, y: r.top, w: r.width, h: r.height};
    const name = nameOf(el); if (name) o.label = name;
    const v = valueOf(el); if (v && v !== name) o.value = v;
    if (el.placeholder) o.placeholder = txt(el.placeholder);
    if (el.options && el.tagName === 'SELECT') o.options = [...el.options].slice(0, 30).map(x => txt(x.text));
    if (el.disabled || el.getAttribute('aria-disabled') === 'true') o.enabled = false;
    out.push(o);
  };
  const visit = root => {
    for (const el of root.querySelectorAll(SEL)) consider(el);
    for (const host of root.querySelectorAll('*')) if (host.shadowRoot) visit(host.shadowRoot);
  };
  visit(document);
  // The words on screen, as text: reading them off a scaled-down screenshot is
  // slow and error-prone (a typing test's words, a code, a price). Only what is in
  // the viewport, in page order. Pieces are joined the way they look: text that
  // touches the previous piece on the same line is the same word (typing tests draw
  // one element per letter); a visible gap, a new line or a new block is a space.
  let text = '', prev = null;
  const range = document.createRange();
  const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
  while (text.length < maxText && walker.nextNode()) {
    const node = walker.currentNode, raw = node.nodeValue || '', s = raw.replace(/\s+/g, ' ').trim();
    const p = node.parentElement;
    if (!s || !p || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|TEXTAREA|OPTION)$/.test(p.tagName) || p.closest('skyhand-overlay')) continue;
    range.selectNodeContents(node);
    const rs = range.getClientRects();
    if (!rs.length) continue;
    const first = rs[0], last = rs[rs.length - 1];
    if (last.bottom <= 0 || first.top >= H || first.width < 1 && rs.length === 1) continue;
    if (first.right <= 0 || first.left >= W) continue;
    const cs = getComputedStyle(p);
    if (cs.visibility === 'hidden' || +cs.opacity === 0) continue;
    const size = parseFloat(cs.fontSize) || 16;
    const touching = prev && !/\s$/.test(prev.raw) && !/^\s/.test(raw) &&
      Math.abs(first.top - prev.rect.top) < size * 0.5 && first.left - prev.rect.right < size * 0.18 &&
      first.left - prev.rect.right > -size * 0.5;
    text += (text && !touching ? ' ' : '') + s;
    prev = {raw, rect: last};
  }
  const store = window.__skyhand || (window.__skyhand = {order: [], tables: {}});
  if (!(tableId in store.tables)) store.order.push(tableId);
  store.tables[tableId] = els;
  while (store.order.length > keep) delete store.tables[store.order.shift()];
  return JSON.stringify({w: W, h: H, dpr: devicePixelRatio, els: out, truncated: els.length >= maxN,
                         text: text.slice(0, maxText)});
})
"""

# Re-finds element n of a table, scrolls it into view, and reports where it is
# now and what it is called, so a changed page is caught before we act.
LOCATE_JS = r"""
((tableId, n, focusOnly) => {
  const el = window.__skyhand?.tables?.[tableId]?.[n - 1];
  if (!el || !el.isConnected) return JSON.stringify({stale: 'element is gone'});
  el.scrollIntoView({block: 'nearest', inline: 'nearest', behavior: 'instant'});
  const r = el.getBoundingClientRect();
  if (r.width < 1 || r.height < 1) return JSON.stringify({stale: 'element is hidden'});
  if (focusOnly) el.focus();
  return JSON.stringify({x: r.left + r.width / 2, y: r.top + r.height / 2,
                         rect: {x: r.left, y: r.top, w: r.width, h: r.height},
                         editable: el.isContentEditable || ['INPUT', 'TEXTAREA'].includes(el.tagName),
                         name: (el.getAttribute('aria-label') || el.innerText || el.value || '').replace(/\s+/g, ' ').trim().slice(0, 120)});
})
"""

SELECT_ALL_JS = r"""
(() => {
  const el = document.activeElement;
  if (!el) return false;
  if (el.select && ['INPUT', 'TEXTAREA'].includes(el.tagName)) { el.select(); return true; }
  if (el.isContentEditable) { document.execCommand('selectAll'); return true; }
  return false;
})()
"""

# DevTools key fields for canonical key names: (key, code, windowsVirtualKeyCode, text).
NAMED_KEYS = {
    "return": ("Enter", "Enter", 13, "\r"), "tab": ("Tab", "Tab", 9, ""), "space": (" ", "Space", 32, " "),
    "delete": ("Backspace", "Backspace", 8, ""), "escape": ("Escape", "Escape", 27, ""),
    "forwarddelete": ("Delete", "Delete", 46, ""), "home": ("Home", "Home", 36, ""), "end": ("End", "End", 35, ""),
    "pageup": ("PageUp", "PageUp", 33, ""), "pagedown": ("PageDown", "PageDown", 34, ""),
    "left": ("ArrowLeft", "ArrowLeft", 37, ""), "up": ("ArrowUp", "ArrowUp", 38, ""),
    "right": ("ArrowRight", "ArrowRight", 39, ""), "down": ("ArrowDown", "ArrowDown", 40, ""),
    "help": ("Insert", "Insert", 45, ""), "capslock": ("CapsLock", "CapsLock", 20, ""),
    **{f"f{i}": (f"F{i}", f"F{i}", 111 + i, "") for i in range(1, 13)},
    "shift": ("Shift", "ShiftLeft", 16, ""), "rightshift": ("Shift", "ShiftRight", 16, ""),
    "control": ("Control", "ControlLeft", 17, ""), "rightcontrol": ("Control", "ControlRight", 17, ""),
    "option": ("Alt", "AltLeft", 18, ""), "rightoption": ("Alt", "AltRight", 18, ""),
    "cmd": ("Meta", "MetaLeft", 91, ""), "rightcmd": ("Meta", "MetaRight", 92, ""),
}
PUNCT_CODES = {
    "-": ("Minus", 189), "=": ("Equal", 187), "+": ("Equal", 187), "[": ("BracketLeft", 219),
    "]": ("BracketRight", 221), "\\": ("Backslash", 220), ";": ("Semicolon", 186), "'": ("Quote", 222),
    ",": ("Comma", 188), ".": ("Period", 190), "/": ("Slash", 191), "`": ("Backquote", 192),
}
MODIFIER_BITS = {"option": 1, "rightoption": 1, "control": 2, "rightcontrol": 2, "cmd": 4, "rightcmd": 4,
                 "shift": 8, "rightshift": 8}
# Editing shortcuts that DevTools key events do not run by themselves on macOS.
MAC_EDIT_COMMANDS = {"a": "selectAll", "c": "copy", "x": "cut", "v": "paste", "z": "undo"}
BUTTON_BITS = {"left": 1, "right": 2, "middle": 4}


MAX_KEYED_CHARS = 2000  # longer text (a pasted document) goes in at once


def key_event(key: str, down: bool, modifiers: int, mac: bool = sys.platform == "darwin") -> dict:
    """Input.dispatchKeyEvent params for a canonical key name."""
    if key in NAMED_KEYS:
        k, code, vk, text = NAMED_KEYS[key]
    elif len(key) == 1:
        ch = key.upper() if modifiers & 8 and key.isalpha() else key
        if key.isalpha() and key.isascii():
            code, vk = f"Key{key.upper()}", ord(key.upper())
        elif key.isdigit():
            code, vk = f"Digit{key}", ord(key)
        else:
            code, vk = PUNCT_CODES.get(key, ("", 0))
        k, text = ch, ch
    else:
        raise ValueError(f"key {key!r} has no browser equivalent")
    command_mod = modifiers & (2 | 4 | 1)  # ctrl, meta, alt: a shortcut, not text
    params = {"type": ("keyDown" if text and not command_mod else "rawKeyDown") if down else "keyUp",
              "key": k, "code": code, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk,
              "modifiers": modifiers}
    if down and text and not command_mod:
        params["text"] = params["unmodifiedText"] = text
    if down and mac and modifiers & 4 and key in MAC_EDIT_COMMANDS:
        params["commands"] = ["redo" if key == "z" and modifiers & 8 else MAC_EDIT_COMMANDS[key]]
    return params


SEARCH_URL = "https://www.google.com/search?q="


def normalize_url(text: str) -> str:
    """What `goto` opens: http(s) URLs as given, bare domains over https,
    anything else as a web search. Never javascript:, file: or chrome: URLs."""
    s = text.strip()
    scheme = urlsplit(s).scheme.lower() if "://" in s or s.lower().startswith(("javascript:", "data:", "file:")) else ""
    if scheme in {"http", "https"}:
        return s
    if scheme:
        raise ValueError(f"goto only opens http and https pages, not {scheme}:")
    if s.lower() == "about:blank":
        return s
    if " " not in s and re.fullmatch(r"(localhost|[\w-]+(\.[\w-]+)+)(:\d+)?(/.*)?", s):
        return ("http://" if s.startswith("localhost") else "https://") + s
    return SEARCH_URL + quote_plus(s)


class BrowserTab:
    """The tab Skyhand drives. Follows new tabs the page opens (target=_blank,
    window.open) so the agent keeps seeing what it just opened."""

    def __init__(self, ws_url, target: str | None = None):
        """ws_url: a DevTools WebSocket URL, or a connected CDP-like object (the
        extension relay). target: the tab to drive (default: the first page)."""
        self.cdp = CDP(ws_url) if isinstance(ws_url, str) else ws_url
        self.session: str | None = None
        self.target: str | None = None
        self._world: int | None = None
        self._lock = threading.RLock()
        self._follow: str | None = None
        self.notes: list[str] = []  # things the agent should hear about (tab switches)
        self.viewport = (0.0, 0.0, 1.0)  # css width, css height, device pixel ratio
        self.cursor = (0.0, 0.0)
        self.buttons = 0
        self._loaded = threading.Event()
        self.cdp.on_event(self._event)
        self.cdp.send("Target.setDiscoverTargets", {"discover": True})
        self.attach(target or self._pick_page())

    # ------------------------------------------------------------- targets
    def _pages(self) -> list[dict]:
        infos = self.cdp.send("Target.getTargets")["targetInfos"]
        return [t for t in infos if t["type"] == "page" and not t["url"].startswith(("devtools://", "chrome-extension://"))]

    def _pick_page(self) -> str:
        pages = self._pages()
        if pages:
            return pages[0]["targetId"]
        return self.cdp.send("Target.createTarget", {"url": "about:blank"})["targetId"]

    def attach(self, target_id: str) -> None:
        with self._lock:
            sid = self.cdp.send("Target.attachToTarget", {"targetId": target_id, "flatten": True})["sessionId"]
            self.session, self.target, self._world = sid, target_id, None
            for method in ("Page.enable", "Runtime.enable"):
                self.cdp.send(method, session=sid)
            try:
                self.cdp.send("Target.activateTarget", {"targetId": target_id})
            except CDPError:
                pass

    def _event(self, method: str, params: dict, session) -> None:
        if session == self.session and method in {"Page.domContentEventFired", "Page.navigatedWithinDocument"}:
            self._loaded.set()
        if method == "Target.targetCreated":
            info = params.get("targetInfo", {})
            if info.get("type") == "page" and info.get("openerId") == self.target:
                self._follow = info["targetId"]
        elif method == "Target.targetDestroyed" and params.get("targetId") == self.target:
            self._follow = "__any__"
        elif session == self.session and (
            method == "Runtime.executionContextsCleared"
            or (method == "Page.frameNavigated" and not params.get("frame", {}).get("parentId"))
        ):
            self._world = None  # main document changed (iframes do not count)

    def follow_new_tabs(self) -> None:
        """Switch to a tab the page just opened, or to any tab if ours closed."""
        target, self._follow = self._follow, None
        if not target:
            return
        try:
            self.attach(self._pick_page() if target == "__any__" else target)
            self.notes.append("switched to the new tab the page opened" if target != "__any__" else "the tab closed; switched to another tab")
        except CDPError:
            pass

    # ---------------------------------------------------------- evaluation
    def _world_id(self) -> int:
        if self._world is None:
            frame = self.cdp.send("Page.getFrameTree", session=self.session)["frameTree"]["frame"]["id"]
            self._world = self.cdp.send("Page.createIsolatedWorld", {"frameId": frame, "worldName": WORLD},
                                        session=self.session)["executionContextId"]
        return self._world

    def evaluate(self, expression: str, timeout: float = 10.0):
        for attempt in (0, 1):
            try:
                res = self.cdp.send("Runtime.evaluate", {"expression": expression, "contextId": self._world_id(),
                                                         "returnByValue": True, "awaitPromise": True},
                                    session=self.session, timeout=timeout)
            except CDPError as exc:
                if attempt == 0 and "context" in str(exc).lower():
                    self._world = None  # the page navigated: make a new world
                    continue
                raise
            if "exceptionDetails" in res:
                raise CDPError(res["exceptionDetails"].get("text", "script error"))
            return res.get("result", {}).get("value")
        return None

    def call(self, fn_source: str, *args, timeout: float = 10.0):
        return self.evaluate(f"({fn_source.strip()})({', '.join(json.dumps(a) for a in args)})", timeout)

    # ------------------------------------------------------------- reading
    def screenshot(self, max_edge: int) -> Image.Image:
        with self._lock:
            m = self.cdp.send("Page.getLayoutMetrics", session=self.session)
            vp = m.get("cssVisualViewport") or m["cssLayoutViewport"]
            w, h = float(vp["clientWidth"]), float(vp["clientHeight"])
            shot = self.cdp.send("Page.captureScreenshot", {"format": "jpeg", "quality": 85, "fromSurface": True,
                                                            "optimizeForSpeed": True}, session=self.session)
        img = Image.open(io.BytesIO(base64.b64decode(shot["data"]))).convert("RGB")
        self.viewport = (w, h, img.width / max(w, 1.0))
        scale = min(1.0, max_edge / max(img.width, img.height))
        if scale < 1.0:
            img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))), Image.BILINEAR)
        return img

    def elements(self, table_id: str) -> dict:
        return json.loads(self.call(ELEMENTS_JS, table_id, MAX_ELEMENTS, KEEP_TABLES, MAX_PAGE_TEXT))

    def url(self) -> str:
        return self.evaluate("location.href") or ""

    # -------------------------------------------------------------- acting
    def mouse(self, kind: str, x: float, y: float, button: str = "left", clicks: int = 1, **extra) -> None:
        self.cursor = (x, y)
        if kind == "mousePressed":
            self.buttons |= BUTTON_BITS[button]
        params = {"type": kind, "x": x, "y": y, "button": button if kind != "mouseMoved" or self.buttons else "none",
                  "buttons": self.buttons, "clickCount": clicks, **extra}
        if kind == "mouseReleased":
            self.buttons &= ~BUTTON_BITS[button]
        self.cdp.send("Input.dispatchMouseEvent", params, session=self.session)

    def click(self, x: float, y: float) -> None:
        self.mouse("mouseMoved", x, y)
        self.mouse("mousePressed", x, y)
        self.mouse("mouseReleased", x, y)

    def key(self, params: dict) -> None:
        self.cdp.send("Input.dispatchKeyEvent", params, session=self.session)

    def insert_text(self, text: str) -> None:
        """Type like a person: a real key press for every character.

        Pages that watch the keyboard (typing tests, editors, search-as-you-type,
        games) only see key presses; text dropped in with Input.insertText skips
        them, so those pages miss it. Characters no key makes (emoji, most accents)
        and very long text still go in directly.
        """
        if len(text) > MAX_KEYED_CHARS:
            return self._insert_plain(text)
        for ch in text:
            name = {"\n": "return", " ": "space"}.get(ch, ch)
            if name != ch or (ch.isascii() and ch.isprintable()):
                self.key(key_event(name, True, 0))
                self.key(key_event(name, False, 0))
            else:
                self.cdp.send("Input.insertText", {"text": ch}, session=self.session)

    def _insert_plain(self, text: str) -> None:
        parts = text.split("\n")
        for i, part in enumerate(parts):
            if part:
                self.cdp.send("Input.insertText", {"text": part}, session=self.session)
            if i < len(parts) - 1:
                self.key(key_event("return", True, 0))
                self.key(key_event("return", False, 0))

    def element(self, table_id: str, n: int, *, focus_only: bool = False) -> dict:
        res = json.loads(self.call(LOCATE_JS, table_id, n, focus_only))
        if "stale" in res:
            raise LookupError(f"stale_target: {res['stale']}; use the new element list")
        return res

    def navigate(self, target: str, wait_s: float = 8.0) -> str:
        """Open a URL (or go back, forward, reload); returns where we ended up."""
        with self._lock:
            self._loaded.clear()
            if target in {"back", "forward"}:
                hist = self.cdp.send("Page.getNavigationHistory", session=self.session)
                i = hist["currentIndex"] + (-1 if target == "back" else 1)
                if not 0 <= i < len(hist["entries"]):
                    raise ValueError(f"nothing to go {target} to")
                self.cdp.send("Page.navigateToHistoryEntry", {"entryId": hist["entries"][i]["id"]}, session=self.session)
            elif target == "reload":
                self.cdp.send("Page.reload", session=self.session)
            else:
                res = self.cdp.send("Page.navigate", {"url": normalize_url(target)}, session=self.session)
                if res.get("errorText"):
                    raise ValueError(f"could not open the page: {res['errorText']}")
            self._world = None
        self._loaded.wait(wait_s)  # usable as soon as the DOM is parsed; slow pages keep loading
        try:
            return self.url()
        except CDPError:
            return ""

    def close(self) -> None:
        self.cdp.close()
