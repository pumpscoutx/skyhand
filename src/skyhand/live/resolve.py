"""Resolve a spoken target ("the search field", "the second result") to a point.

Order, cheapest first:
1. the accessibility tree from the client (zero model cost, a few ms);
2. a grounding model on the newest frame (configurable: Gemini computer use,
   any vision model through a provider spec, or a local MLX/LM Studio server
   through `openai-compatible:` / `lmstudio:`).

The live model never sends raw coordinates it is unsure of: it names the
target and this module finds it.
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from ..commands import POINTER, Command, parse_line
from ..providers.base import Message
from ..types import Frame

TEXT_ROLES = {"AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"}
BUTTON_ROLES = {"AXButton", "AXMenuButton", "AXPopUpButton", "AXLink", "AXCheckBox", "AXRadioButton", "AXTab", "AXMenuItem"}
ROLE_WORDS: dict[str, set[str]] = {
    "field": TEXT_ROLES,
    "box": TEXT_ROLES,
    "input": TEXT_ROLES,
    "textbox": TEXT_ROLES,
    "searchbox": TEXT_ROLES,
    "bar": TEXT_ROLES,
    "button": BUTTON_ROLES,
    "link": {"AXLink"},
    "checkbox": {"AXCheckBox"},
    "tab": {"AXTab", "AXRadioButton"},
    "menu": {"AXMenuItem", "AXMenuButton", "AXPopUpButton", "AXMenuBarItem"},
}
ORDINALS = {
    "first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4,
    "fifth": 5, "5th": 5, "sixth": 6, "6th": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
    "last": -1,
}
STOP = {"the", "a", "an", "on", "in", "of", "to", "at", "for", "please", "that", "this", "it", "one", "item", "element", "named", "called", "labeled", "with", "list", "page", "screen", "window", "click", "open", "press", "tap"}
INTERACTIVE = TEXT_ROLES | BUTTON_ROLES | {"AXCell", "AXRow", "AXMenuBarItem", "AXDisclosureTriangle", "AXImage", "AXStaticText"}


RECENT_S = 0.3  # a list read this long ago, with no input since, still shows the screen
CHOOSE_S = 1.5  # a model picking from the list takes a second, or too long
LIKE_IT_STILL_S = 0.25
# A thing named by how it looks, not by words on screen: found in the picture (an icon has no words to read).
PICTURE = re.compile(r"\b(?:icon|symbol|logo|glyph|picture of|shaped|bell|padlock|lock|magnifying glass|magnifier|"
                     r"microphone|mic|camera|eye|cross|check ?mark|tick|cog|gear|trash(?: ?can)?|bin|star|heart|bookmark|"
                     r"flag|cloud|globe|house|bulb|paper ?clip|envelope|speaker|three (?:dots|lines))\b|[^\x00-\u024f]", re.I)
UNSEEN_UNDER = {"document", "AXGroup", "AXWebArea", "AXScrollArea", "element", "AXStaticText", "AXImage"}
READABLE_ITEMS = 8  # fewer names than this: the app says little about its screen, so its picture is searched


def words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[^\W_]+", text.lower()):  # in any alphabet
        out.append(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w)
    return out


@dataclass
class Found:
    x: int
    y: int
    label: str
    via: str  # "ax" | "grounder:<name>"
    ms: float
    score: float = 1.0
    role: str = ""
    options: list[str] | None = None  # pick-list choices (an HTML <select> in the browser)
    box: tuple[int, int, int, int] | None = None  # the control (x, y, w, h): where a click may land

    def as_dict(self) -> dict[str, Any]:
        return {"x": self.x, "y": self.y, "label": self.label, "via": self.via, "ms": round(self.ms, 1)}


def candidate_text(c: dict) -> str:
    return " ".join(str(c.get(k) or "") for k in ("title", "label", "placeholder", "id", "value"))


def describe(c: dict) -> str:
    name = next((c[k] for k in ("title", "label", "placeholder", "id") if c.get(k)), "")
    return f"{c.get('role', '')} '{name}'".strip()


def plain(text: Any) -> str:
    """A name as it is compared: case, punctuation and spacing don't matter ("Don't save" = "dont save")."""
    return " ".join(re.findall(r"\w+", str(text or "").casefold().replace("'", "").replace("\u2019", "")))


LEAD_WORDS = re.compile(r"^(?:(?:click|tap|press|open|select|on|the|a|an)\s+)+")
NOUNS: dict[str, set[str]] = {
    **ROLE_WORDS, "icon": BUTTON_ROLES | {"AXImage", "AXCell"}, "option": {"AXMenuItem", "AXCell", "AXRadioButton"},
    "folder": {"AXCell", "AXRow"}, "file": {"AXCell", "AXRow"}, "shortcut": {"AXCell"}, "app": {"AXCell", "AXButton"},
    "row": {"AXRow", "AXCell"}, "item": {"AXCell", "AXRow", "AXMenuItem"},
}


def exact_matches(target: str, candidates: list[dict]) -> list[dict]:
    """The controls whose whole name is what was asked for ("Save" is never "Save as"), with the kind of
    thing allowed after it ("Reports folder", "Save button"). A control's own label inside it counts once."""
    full = plain(target)
    short = LEAD_WORDS.sub("", full)
    wants: list[tuple[str, set[str] | None]] = [(full, None), (short, None)]
    head, _, noun = short.rpartition(" ")
    if head and noun in NOUNS:
        wants.append((head, NOUNS[noun]))
    live = [c for c in candidates if c.get("w", 0) > 0 and c.get("h", 0) > 0 and c.get("enabled", True) is not False]
    for want, roles in wants:
        if not want:
            continue
        hits = [c for c in live if want in {plain(c.get(k)) for k in ("title", "label", "placeholder")}
                and (roles is None or c.get("role") in roles)]
        controls = [c for c in hits if c.get("role") in INTERACTIVE and c.get("role") != "AXStaticText"]
        out = once(controls or hits)  # (a link inside a row of the same name)
        if out:
            return out
    return []


def once(cs: list[dict]) -> list[dict]:
    """A control and the parts inside it that repeat its name count once (the smallest is kept)."""
    out: list[dict] = []
    for c in sorted(cs, key=lambda c: c["w"] * c["h"]):
        cx, cy = _centre(c)
        if not any(o["x"] <= cx <= o["x"] + o["w"] and o["y"] <= cy <= o["y"] + o["h"]
                   or c["x"] <= _centre(o)[0] <= c["x"] + c["w"] and c["y"] <= _centre(o)[1] <= c["y"] + c["h"]
                   for o in out):
            out.append(c)
    return out


def name_part(c: dict, candidates: list[dict]) -> dict | None:
    """A row in a list is as wide as all its columns: the part of it that holds its name, when it has
    one. (The middle of the row may be a date, or another row action.)"""
    if c.get("role") not in ("AXCell", "AXRow") or not plain(c.get("title")):
        return None
    inside = [p for p in candidates or () if p is not c and p.get("w", 0) > 0 and p.get("h", 0) > 0
              and p["w"] * p["h"] < 0.8 * c["w"] * c["h"]
              and c["x"] - 2 <= p["x"] and p["x"] + p["w"] <= c["x"] + c["w"] + 2
              and c["y"] - 2 <= p["y"] and p["y"] + p["h"] <= c["y"] + c["h"] + 2
              and plain(c.get("title")) in (plain(p.get("value")), plain(p.get("title")))]
    return min(inside, key=lambda p: p["x"]) if inside else None


ADDRESS_BAR = re.compile(r"address (?:and search )?bar|location bar|omnibox|page address", re.I)
NEGATIONS = {"dont", "not", "never", "no", "without"}


def score_candidate(target_words: list[str], roles: set[str] | None, c: dict) -> float:
    name = set(words(" ".join(str(c.get(k) or "") for k in ("title", "label", "placeholder", "id"))))
    value = set(words(str(c.get("value") or "")))
    if not target_words:
        s = 0.6 if roles else 0.0
    else:
        # A whole word beats a prefix ("Book" is the Book button before the "Table booking" tab), and
        # an element's name beats its value (not the address bar holding ".../book.html").
        def hit(w: str) -> float:
            for pool, whole, part in ((name, 1.0, 0.8), (value, 0.7, 0.5)):
                if w in pool:
                    return whole
                if any(x.startswith(w) or w.startswith(x) for x in pool if len(x) > 2):
                    return part
            return 0.0

        hit = sum(hit(w) for w in target_words)
        s = hit / len(target_words)
        lone = target_words[0] if len(target_words) == 1 else ""
        if lone and (lone.isdigit() or len(lone) == 1) and name and name != {lone}:
            s *= 0.3  # a number or one letter names the control that shows just that: "4" is not "4 recent Esc"
    said = " ".join(target_words)
    shown = plain(c.get("title") or c.get("label") or "").split()
    if target_words and shown and ("don t" in said or bool(NEGATIONS & set(target_words))) != bool(NEGATIONS & set(shown)):
        s *= 0.6  # "Save" and "Don't save" are opposites, however alike they read
    if ADDRESS_BAR.search(str(c.get("title") or c.get("label") or "")) \
            and not {"address", "addres", "location", "url"} & set(target_words):
        s *= 0.5  # a browser's own bar also says "search"; the search field meant is the page's
    role = c.get("role", "")
    if roles:
        s = s + 0.3 if role in roles else s * 0.5
    if role == "AXStaticText":
        s *= 0.8
    elif role not in INTERACTIVE:
        s *= 0.6
    if c.get("w", 1) <= 0 or c.get("h", 1) <= 0:
        s = 0.0
    return s  # uncapped: a better match must still win when both are good


STILL_GIVE_UP_S = 0.32  # default; Resolver overrides from LivePerf.still_give_up_s
STRICT_AX_WAIT_S = 0.30  # overridden per Resolver(ax_strict_wait_s=…)
GROUNDER_TIMEOUT_S = 5.0
GROUNDER_CROP_TIMEOUT_S = 2.0  # overridden per Resolver(grounder_crop_timeout_s=…)
NEAR = re.compile(r"\s+(?:near|next to|beside|by|for|under|below|of)\s+", re.I)


def _centre(c: dict) -> tuple[float, float]:
    return c.get("x", 0) + c.get("w", 0) / 2, c.get("y", 0) + c.get("h", 0) / 2


def match_near(target: str, candidates: list[dict], threshold: float = 0.5) -> tuple[dict, float] | None:
    """One of several same-named controls, told apart by text beside it:
    "Add to cart near Pulse Mini", or "Pulse Mini Add to cart"."""
    controls = [c for c in candidates if c.get("role") != "AXStaticText"]
    pairs: list[tuple[str, str]] = []
    parts = NEAR.split(target, maxsplit=1)
    if len(parts) == 2:
        pairs.append((parts[0], parts[1]))
    toks = set(words(target))
    for c in controls:  # a control whose whole name is in the description; the rest is context
        name = [w for w in words(" ".join(str(c.get(k) or "") for k in ("title", "label"))) if w not in STOP]
        if name and set(name) <= toks:
            rest = " ".join(w for w in words(target)
                            if w not in name and w not in STOP and w not in ROLE_WORDS and w not in ORDINALS)
            if rest.strip():
                pairs.append((" ".join(name), rest))
    for control, context in pairs:
        m = match_ax(control, controls, threshold, near=False)
        if not m:
            continue
        best = m[1]
        same = [c for c in controls if score_candidate([w for w in words(control) if w not in STOP], None, c) >= best - 0.05]
        anchor = match_ax(context, [c for c in candidates if c not in same], threshold, near=False)
        if anchor is None:
            continue
        ax, ay = _centre(anchor[0])
        # The control in the same card: close, and preferably beside or below its text.
        pick = min(same, key=lambda c: abs(_centre(c)[0] - ax) + 2 * abs(_centre(c)[1] - ay) + (40 if _centre(c)[1] < ay - 4 else 0))
        return pick, best
    return None


def _page_box(candidates: list[dict]) -> dict | None:
    """The web page's area in a browser window (its largest document), or None outside a browser."""
    docs = [c for c in candidates if c.get("role") in ("document", "AXWebArea") and c.get("w", 0) > 200]
    return max(docs, key=lambda c: c["w"] * c["h"]) if docs else None


def _inside(c: dict, box: dict) -> bool:
    cx, cy = _centre(c)
    return box["x"] <= cx <= box["x"] + box["w"] and box["y"] <= cy <= box["y"] + box["h"]


def match_ax(target: str, candidates: list[dict], threshold: float = 0.5, near: bool = True) -> tuple[dict, float] | None:
    """Best AX candidate for a description, with ordinals ("second result")."""
    from .click_target import _inside_element, detect_foreground_modal

    modal = detect_foreground_modal(candidates)  # a dialog in front: its own Done, not one behind it
    if modal is not None:
        name = re.split(r"\s+(?:near|beside|next to|by|under|above|below|in|on)\s+", target, maxsplit=1)[0]
        inside = [c for c in candidates if c is not modal and _inside_element(c, modal)]
        if any(score_candidate(words(name), None, c) >= 0.99 for c in inside):
            candidates, target = inside, name  # (what it was "near" is behind the dialog)
    if near:
        m = match_near(target, candidates, threshold)
        if m:
            return m
    toks = words(target)
    ordinal = next((ORDINALS[t] for t in toks if t in ORDINALS), None)
    roles: set[str] | None = None
    for t in toks:
        if t in ROLE_WORDS:
            roles = (roles or set()) | ROLE_WORDS[t]
    content = [t for t in toks if t not in STOP and t not in ORDINALS and t not in ROLE_WORDS]
    scored = [(score_candidate(content, roles, c), c) for c in candidates]
    scored = [(s, c) for s, c in scored if s > 0]
    if not scored:
        return None
    best = max(s for s, _ in scored)
    if best < threshold:
        return None
    if ordinal is None:
        s, c = max(scored, key=lambda sc: (sc[0], -sc[1].get("y", 0)))
        page = _page_box(candidates)
        if page is not None and not _inside(c, page):  # a near-name on the browser's own bar ("Tab search")
            ins = [(s2, c2) for s2, c2 in scored if s2 >= max(threshold, s - 0.25) and _inside(c2, page)]
            if ins:
                s, c = max(ins, key=lambda sc: (sc[0], -sc[1].get("y", 0)))
        return c, s
    # Ordinals: among good matches, keep the most common role (rows of
    # results rather than the heading that also says "results"), then count
    # in reading order.
    group = [(s, c) for s, c in scored if s >= best - 0.15]
    counts: dict[str, int] = {}
    for _, c in group:
        counts[c.get("role", "")] = counts.get(c.get("role", ""), 0) + 1
    role = max(counts, key=lambda r: (counts[r], r in INTERACTIVE and r != "AXStaticText"))
    group = sorted((c for _, c in group if c.get("role", "") == role), key=lambda c: (round(c.get("y", 0) / 8), c.get("x", 0)))
    if not group:
        return None
    i = len(group) - 1 if ordinal == -1 else ordinal - 1
    if i >= len(group):
        return None
    return group[i], best


class ProviderGrounder:
    """Ask a vision model for one `click X Y` line on the newest frame.

    Works with `gemini-computer-use:<model>` (native computer-use actions on
    a 0-999 grid, mapped back to frame pixels by the adapter), any provider
    that takes images, and local servers (MLX via `mlx_vlm.server` or LM
    Studio) through `openai-compatible:` / `lmstudio:` specs.
    """

    def __init__(self, spec: str, config):
        from ..providers import get_provider

        self.spec = spec
        self.provider = get_provider(spec, config)
        self.name = spec
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0

    @staticmethod
    def _crop_frame(frame: Frame, bbox: tuple[int, int, int, int]) -> tuple[Frame, tuple[int, int]]:
        from io import BytesIO

        from PIL import Image

        x0, y0, w, h = bbox
        with Image.open(BytesIO(frame.jpeg)) as im:
            x0 = max(0, min(x0, im.width - 1))
            y0 = max(0, min(y0, im.height - 1))
            x1 = min(im.width, x0 + w)
            y1 = min(im.height, y0 + h)
            buf = BytesIO()
            im.crop((x0, y0, x1, y1)).save(buf, "JPEG", quality=78)
        sub = Frame(buf.getvalue(), x1 - x0, y1 - y0, frame.t, seq=frame.seq, meta=dict(frame.meta, crop_origin=(x0, y0)))
        return sub, (x0, y0)

    async def locate(
        self, target: str, frame: Frame, *, crop_bbox: tuple[int, int, int, int] | None = None,
    ) -> tuple[int, int] | None:
        from ..commands import GRID, NORM1000, coordinate_space, grid_to_frame

        origin = (0, 0)
        if crop_bbox is not None:
            frame, origin = self._crop_frame(frame, crop_bbox)
        grid = coordinate_space(self.provider) == NORM1000  # e.g. Gemini models point on a 0-1000 grid
        units = (f"on a 0-{GRID} grid (0 0 top-left, {GRID} {GRID} bottom-right)" if grid
                 else f"in screenshot pixels (the screenshot is {frame.width}x{frame.height})")
        crop_note = " (cropped to one post or toolbar)" if origin != (0, 0) else ""
        prompt = (
            f"Click the center of: {target}{crop_note}.\n"
            "If several similar toolbar icons are in a row (reply, repost, like, share), click only the one "
            "that matches the description, not its neighbors.\n"
            f"Reply with exactly one line `click X Y` {units}, or `say \"not found\"` if it is not visible."
        )
        msgs = [
            Message("system", "You are a GUI grounding model. Output one command line only. Never click the wrong icon in a row."),
            Message("user", prompt),
        ]
        text = ""
        self.calls += 1
        async for chunk in self.provider.stream(msgs, images=[frame], max_tokens=60):
            text += chunk
        t = getattr(self.provider, "timing", None)
        self.input_tokens += getattr(t, "input_tokens", 0) or 0
        self.output_tokens += getattr(t, "output_tokens", 0) or 0
        ox, oy = origin
        for line in text.splitlines():
            if grid:
                p = parse_line(line, width=GRID + 1, height=GRID + 1)
                p = grid_to_frame(p, frame.width, frame.height) if isinstance(p, Command) else p
            else:
                p = parse_line(line, width=frame.width, height=frame.height)
            if isinstance(p, Command) and p.verb in POINTER and "x" in p.args:
                return int(p.args["x"]) + ox, int(p.args["y"]) + oy
        return None


CLOSER_W, CLOSER_H = 360, 220  # frame pixels around a spot looked at again close up
CLOSER_EDGE = 1000  # the close-up shown this big (its long edge, in pixels)


def _in_words(query):
    """The list of what is on screen, with text a page lists letter by letter put back into words."""
    if query is None:
        return None
    from .letters import join_letters

    async def read(*a, **k):
        return join_letters(await query(*a, **k))

    return read


def area_of(cands: list[dict], fw: int, fh: int) -> tuple[int, int, int, int] | None:
    """The page in front (a browser's page, not its tabs and buttons), else what the window in front spans: where
    something the request names is looked for in the picture. (x, y, w, h) in frame pixels."""
    from .click_guard import page_of

    try:
        _, page = page_of(cands)
    except Exception:
        page = None
    if page is not None and page.get("w", 0) > 40 and page.get("h", 0) > 40:
        box = (page["x"], page["y"], page["w"], page["h"])
    else:
        sized = [c for c in cands if c.get("w", 0) > 0 and c.get("h", 0) > 0]
        if not sized:
            return None
        x0, y0 = min(c["x"] for c in sized), min(c["y"] for c in sized)
        box = (x0, y0, max(c["x"] + c["w"] for c in sized) - x0, max(c["y"] + c["h"] for c in sized) - y0)
    x, y = max(0, int(box[0])), max(0, int(box[1]))
    w, h = min(fw - x, int(box[2])), min(fh - y, int(box[3]))
    return (x, y, w, h) if w > 40 and h > 40 else None


ROW_W = 640  # frame pixels of a row looked along, from its name on
ANCHORED_TO = re.compile(r"^(?P<thing>.+?)\s+(?:near|next to|beside|by|for|of|on|in the row of|in the row with)\s+(?P<anchor>.+)$", re.I)


def anchored(target: str, cands: list[dict], region, fw: int, fh: int):
    """"heart icon next to Pulse Mini": (the thing, the row of the screen that text is on), when exactly one listed
    text is called that; None otherwise."""
    m = ANCHORED_TO.match(target.strip())
    if not m:
        return None
    anchor = m.group("anchor").strip().strip("'\"")
    hits = exact_matches(anchor, cands)
    if len(hits) != 1:
        return None
    a = hits[0]
    rx, ry, rw, rh = region or (0, 0, fw, fh)
    h = max(int(a.get("h", 20)), 14)
    top = max(ry, int(a["y"] + a.get("h", 0) / 2 - h * 0.9))
    left = max(rx, int(a["x"]) - 40)  # (what belongs to a row's name is beside it, not across the whole page)
    return m.group("thing").strip(), (left, top, min(ROW_W, rx + rw - left), min(int(h * 1.8), ry + rh - top))


def sharp_box(frame: Frame, box):
    """(a frame of the display's own pixels of this frame box (x, y, w, h), shown big; the box); None where the
    display can't be grabbed again."""
    d = frame.display
    if d is None or not d.width_pt or frame.width <= 0:
        return None
    bx, by, bw, bh = (int(v) for v in box)
    if bw < 8 or bh < 8:
        return None
    sx, sy = d.width_pt / frame.width, d.height_pt / frame.height
    try:
        from io import BytesIO

        import mss
        from PIL import Image

        with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as grab:
            shot = grab.grab({"left": int(d.x + bx * sx), "top": int(d.y + by * sy),
                              "width": max(1, int(bw * sx)), "height": max(1, int(bh * sy))})
        im = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        grow = CLOSER_EDGE / max(im.size)
        if grow > 1.05:
            im = im.resize((round(im.width * grow), round(im.height * grow)), Image.LANCZOS)
        pad, shown_h = 0, im.height
        if im.width > 3 * im.height:  # a strip: set on a plain page of an ordinary shape, nothing else on it
            canvas = Image.new("RGB", (im.width, im.width // 2), (255, 255, 255))
            pad = (canvas.height - im.height) // 2
            canvas.paste(im, (0, pad))
            im = canvas
        buf = BytesIO()
        im.save(buf, "JPEG", quality=90)
    except Exception:
        return None
    sub = Frame(buf.getvalue(), im.width, im.height, frame.t, seq=frame.seq)
    sub.meta["pad"] = (pad, shown_h)
    return sub, (bx, by, bw, bh)


def sharp_crop(frame: Frame, x: int, y: int, w: int = CLOSER_W, h: int = CLOSER_H, region=None):
    """(a frame of the display's own pixels around this frame point, (x, y, w, h) of it in frame pixels); None where
    the display can't be grabbed again (no geometry, not a local screen) or it is no sharper than the frame."""
    d = frame.display
    if d is None or not d.width_pt or frame.width <= 0:
        return None
    scale = d.width_pt / frame.width
    if scale < 1.2:
        return None  # (the frame is the screen's own size already)
    rx, ry, rw, rh = region or (0, 0, frame.width, frame.height)
    w, h = min(w, rw), min(h, rh)  # (kept inside the page or window: nothing of the browser's own bar or the taskbar)
    bx, by = max(rx, min(x - w // 2, rx + rw - w)), max(ry, min(y - h // 2, ry + rh - h))
    bw, bh = w, h
    try:
        from io import BytesIO

        import mss
        from PIL import Image

        with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as grab:
            shot = grab.grab({"left": int(d.x + bx * scale), "top": int(d.y + by * d.height_pt / frame.height),
                              "width": max(1, int(bw * scale)), "height": max(1, int(bh * d.height_pt / frame.height))})
        im = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        grow = CLOSER_EDGE / max(im.size)
        if grow > 1.05:  # (small things are pointed at more surely when they are shown big)
            im = im.resize((round(im.width * grow), round(im.height * grow)), Image.LANCZOS)
        buf = BytesIO()
        im.save(buf, "JPEG", quality=90)
    except Exception:
        return None
    return Frame(buf.getvalue(), im.width, im.height, frame.t, seq=frame.seq), (bx, by, bw, bh)


AxQuery = Callable[[], Awaitable[list[dict] | None]]


class Resolver:
    """Tiers: AX fuzzy match (free, ms) -> a choice question over the numbered
    AX table (Decisions API, text only) -> pixel grounder on the frame."""

    def __init__(
        self,
        ax_query: AxQuery | None,
        grounder: ProviderGrounder | None,
        frame: Callable[[], Frame | None],
        chooser=None,
        max_choices: int = 40,
        stopped: Callable[[], bool] | None = None,
        ax_strict_wait_s: float | None = None,
        grounder_crop_timeout_s: float | None = None,
        still_give_up_s: float | None = None,
        ax_find_poll_s: float | None = None,
    ):
        self.ax_query = _in_words(ax_query)
        self.grounder = grounder
        self.frame = frame
        self.chooser = chooser  # a Decider; None disables the choice tier
        self.max_choices = max_choices
        self.stopped = stopped or (lambda: False)
        self.ax_strict_wait_s = STRICT_AX_WAIT_S if ax_strict_wait_s is None else ax_strict_wait_s
        self.grounder_crop_timeout_s = (
            GROUNDER_CROP_TIMEOUT_S if grounder_crop_timeout_s is None else grounder_crop_timeout_s
        )
        self.still_give_up_s = STILL_GIVE_UP_S if still_give_up_s is None else still_give_up_s
        self.ax_find_poll_s = 0.04 if ax_find_poll_s is None else ax_find_poll_s
        self.wants_field: bool | None = None  # text is typed right after this click
        self.seen_text = None  # async (fresh=False) -> phrases drawn on screen (Windows' text recognition), frame px
        self.last_seen = None
        self.stats = {"ax": 0, "ax_choice": 0, "grounder": 0, "miss": 0}

    def _aborting(self) -> bool:
        try:
            return bool(self.stopped())
        except Exception:
            return False

    def _found(self, c: dict, via: str, t0: float, score: float, target: str = "", cands: list[dict] = ()) -> Found:
        from .click_target import click_point, found_label, wants_close_control

        x, y = click_point(target, c)
        part_named = name_part(c, cands)
        if part_named is not None:
            c = {**c, **{k: part_named[k] for k in ("x", "y", "w", "h")}}
            x, y = int(c["x"] + min(c["w"] / 2, 24)), int(c["y"] + c["h"] / 2)  # where its text begins
        # The × of a tab that doesn't list one is a spot on the tab, not the tab: nothing to check it against.
        part = c.get("role") == "AXTab" and wants_close_control(target)
        box = None if part else (c.get("x", 0), c.get("y", 0), c.get("w", 0), c.get("h", 0))
        return Found(
            x, y, found_label(c, target), via, (time.perf_counter() - t0) * 1000, score, c.get("role", ""),
            options=c.get("options") or None, box=box,
        )

    async def _choose(self, target: str, cands: list[dict]) -> dict | None:
        from ..decide.base import Question

        from .click_guard import browsers_own

        usable = [c for c in cands if c.get("w", 0) > 0 and c.get("h", 0) > 0
                  and not browsers_own(target, c, cands)][: self.max_choices]
        if not usable:
            return None
        # Reading order, numbered, so "second" and "below X" are answerable.
        usable.sort(key=lambda c: (round(c.get("y", 0) / 8), c.get("x", 0)))
        options = [f"{i + 1}. {describe(c)}" + (f" = {c['value'][:40]!r}" if c.get("value") else "") for i, c in enumerate(usable)]
        options.append("none of these")
        q = Question(
            name="target",
            kind="choice",
            instructions=f"Elements of the app on screen, in reading order (top to bottom). Which one does the user mean by: {target!r}?",
            options=options,
        )
        decide = asyncio.create_task(self.chooser.decide([q]))
        end = time.perf_counter() + CHOOSE_S
        try:
            while not decide.done():
                if time.perf_counter() > end:
                    decide.cancel()
                    return None
                if self._aborting():
                    decide.cancel()
                    return None
                await asyncio.wait({decide}, timeout=0.05)
            answers = decide.result()
        except (asyncio.CancelledError, Exception):
            return None
        a = answers[0] if answers else None
        if a is None or not a.choice or a.choice == "none of these":
            return None
        p = (a.probabilities or {}).get(a.choice, a.confidence if a.confidence is not None else 1.0)
        if p is not None and p < 0.4:
            return None
        return usable[options.index(a.choice)] if a.choice in options else None

    async def _seen_only(self, target: str, frame, cands: list[dict], t0: float, icon: bool = False) -> Found | None:
        """Something the picture shows and the list of the screen doesn't (a consent notice inside a frame): found in
        the picture, and taken only where the list has no control of its own at that point."""
        from .click_guard import GROUNDER_MIN_SCORE, element_at_point

        if frame is None:
            return None
        # An icon is looked for only in the page or window in front (the taskbar's microphone isn't the page's)
        region = area_of(cands, frame.width, frame.height) if icon else None
        row = None
        if icon and (row := anchored(target, cands, region, frame.width, frame.height)) is not None:
            # "the heart next to Pulse Mini": only that row, close up, is looked at (one look, not two)
            thing, box = row
            got = await self._look_in(thing, frame, box)
            looks = self.stats.setdefault("looks", [])
            looks.append((target[:40], "row", got))
            del looks[:-50]
            if got is None:
                return None
            x, y = got
        else:
            try:
                r = await asyncio.wait_for(self.grounder.locate(target, frame), GROUNDER_TIMEOUT_S)
            except Exception:
                return None
            if not r:
                return None
            x, y = int(r[0]), int(r[1])
        if icon and region is not None:
            rx, ry, rw, rh = region
            x, y = min(max(x, rx), rx + rw - 1), min(max(y, ry), ry + rh - 1)  # (looked for in the page: kept in it)
        if icon and row is None:  # a small thing: looked at again, close up, around that spot
            closer = await self._closer(target, frame, x, y, region)
            looks = self.stats.setdefault("looks", [])
            looks.append((target[:40], (x, y), closer))  # (rough, close up)
            del looks[:-50]
            if closer is not None:
                x, y = closer
        under = element_at_point([c for c in cands if c.get("w", 0) and c.get("h", 0)], x, y)
        if under is not None and under.get("role") not in UNSEEN_UNDER:
            named = str(under.get("title") or under.get("label") or "").strip()
            if not (icon and not named):
                return None  # a listed control is there, and it isn't called that: the picture finder pointed wrongly
            if under.get("w", 99) <= 64 and under.get("h", 99) <= 64:  # the small unnamed control it is: its middle
                x, y = int(under["x"] + under["w"] / 2), int(under["y"] + under["h"] / 2)
        self.stats["grounder"] += 1
        return Found(x, y, target, f"grounder:{self.grounder.name}+unlisted", (time.perf_counter() - t0) * 1000, GROUNDER_MIN_SCORE)

    async def _look_in(self, target: str, frame, box) -> tuple[int, int] | None:
        """This part of the screen, at the display's own pixels and shown big, looked at for the target."""
        crop = await asyncio.to_thread(sharp_box, frame, box)
        if crop is None:
            return None
        sub, (bx, by, bw, bh) = crop
        self.last_closer = sub
        try:
            r = await asyncio.wait_for(self.grounder.locate(target, sub), GROUNDER_TIMEOUT_S)
        except Exception:
            return None
        if not r:
            return None
        pad, shown_h = sub.meta.get("pad") or (0, sub.height)
        if not pad - 4 <= r[1] < pad + shown_h + 4:
            return None  # (pointed at the blank page around the strip)
        return int(bx + (r[0] + 0.5) * bw / sub.width), int(by + (min(max(r[1] - pad, 0), shown_h - 1) + 0.5) * bh / shown_h)

    async def _closer(self, target: str, frame, x: int, y: int, region=None) -> tuple[int, int] | None:
        """The spot found on the whole, shrunk screen, looked at again in a crop around it taken at the display's
        own pixels (an icon of 7 shrunk pixels is 14-20 sharp ones): its point there, in frame pixels."""
        crop = await asyncio.to_thread(sharp_crop, frame, x, y, CLOSER_W, CLOSER_H, region)
        if crop is None:
            return None
        sub, (bx, by, bw, bh) = crop
        self.stats["closer"] = self.stats.get("closer", 0) + 1
        self.last_closer = sub
        try:
            r = await asyncio.wait_for(self.grounder.locate(target, sub), GROUNDER_TIMEOUT_S)
        except Exception:
            return None
        if not r:
            return None
        return int(bx + (r[0] + 0.5) * bw / sub.width), int(by + (r[1] + 0.5) * bh / sub.height)

    async def _drawn(self, target: str, cands: list[dict], t0: float, ready: asyncio.Future | None = None) -> Found | None:
        """Words that are drawn but not listed (a board or game on a page, an app that draws its own screen, a
        picture): found where Windows' text recognition reads exactly them, once, and nothing listed under that spot
        is called otherwise."""
        from ..act.ocr_win import find as find_words
        from .click_guard import element_at_point

        if self.seen_text is None or not words(target):
            return None
        try:
            seen = await (ready if ready is not None else self.seen_text())
        except asyncio.CancelledError:
            if ready is not None and ready.cancelled():
                return None
            raise  # (this search itself was stopped)
        except Exception:
            return None
        self.last_seen = seen  # (to tell afterwards whether the click changed what is drawn)
        hit = find_words(target, seen or [])
        if hit is None:
            return None
        box, score = hit
        x, y = box["x"] + box["w"] // 2, box["y"] + box["h"] // 2
        under = element_at_point([c for c in cands or [] if c.get("w", 0) and c.get("h", 0)], x, y)
        named = str((under or {}).get("title") or (under or {}).get("label") or "").strip()
        if under is not None and under.get("role") not in UNSEEN_UNDER and named:
            return None  # a listed control is there under another name: not this (an unnamed one is the drawing itself)
        self.stats["drawn"] = self.stats.get("drawn", 0) + 1
        # (no box: Windows can't confirm a drawn word under the pointer, so its check before the click is skipped)
        return Found(x, y, box["text"], "seen", (time.perf_counter() - t0) * 1000, score, "AXStaticText")

    def _not_drawn(self, target: str) -> bool:
        """Windows' text recognition read the screen just now and most of the name's words are drawn nowhere on it."""
        seen = getattr(self, "last_seen", None)
        if not seen:
            return False
        drawn = set(words(" ".join(str(w.get("text") or "") for w in seen if isinstance(w, dict))))
        want = [w for w in words(target) if len(w) >= 3]
        return len(want) >= 2 and sum(w in drawn for w in want) / len(want) < 0.6

    still_s: float | None = None  # how long an unchanging screen is watched for the target (None: the usual)

    async def _ax(self, *, fresh: bool = False, max_age: float = 0.0) -> list[dict] | None:
        if self.ax_query is None:
            return None
        if max_age:
            try:
                return await self.ax_query(fresh=fresh, max_age=max_age)  # type: ignore[call-arg]
            except TypeError:
                pass
        try:
            return await self.ax_query(fresh=fresh)  # type: ignore[call-arg]
        except TypeError:
            return await self.ax_query()

    async def find(self, target: str, *, wait_s: float = 1.5, strict: bool = False,
                   by_picture: bool = True) -> Found | None:
        """AX first (retrying briefly: the element may be about to appear),
        then the grounder. by_picture=False leaves out looking for a name the list doesn't have in the picture
        (a model call of 2-5 s): the caller first brings it into view if it is further down."""
        from .ax_enrich import enrich_candidates
        from .click_target import ICON_HINT

        t0 = time.perf_counter()
        self.picture_left = None
        if strict:
            wait_s = max(wait_s, self.ax_strict_wait_s)
        deadline = t0 + wait_s
        cands: list[dict] | None = None
        still_since, last_sig = t0, None
        frame = self.frame()
        ax_pass = 0
        prefetch: asyncio.Future | None = None
        while self.ax_query is not None:
            if self._aborting():
                return None
            # Retry passes must bypass the host's short frame-mark cache, or an element that
            # appears during the wait is invisible and we fall through to the slow grounder.
            q0 = time.perf_counter()
            cands = await self._ax(fresh=strict or ax_pass > 0, max_age=0.0 if ax_pass else RECENT_S)
            ax_pass += 1
            trace = self.stats.setdefault("passes", [])
            trace.append((target[:40], ax_pass, round(time.perf_counter() - q0, 3), len(cands or ()),
                          len(exact_matches(target, cands or []))))
            del trace[:-200]
            if cands is not None:
                cands = enrich_candidates(cands)
            if cands is None:  # client cannot answer AX queries
                break
            if strict:
                from .click_guard import match_ax_strict

                m = match_ax_strict(target, cands, self.wants_field)
                if m and self.still_s and time.perf_counter() < deadline and words(target) != words(
                        str(m[0].get("title") or m[0].get("label") or "")):
                    # Only something like it, while the line before may still be bringing up the very one
                    # (the menu's "Folder", not the file "New folder"): taken once the screen lies still.
                    now, sig = time.perf_counter(), (len(cands), tuple(sorted(str(c.get("title") or "") for c in cands)))
                    if sig != last_sig:
                        still_since, last_sig = now, sig
                    if ax_pass < 2 or now - still_since < LIKE_IT_STILL_S:
                        await asyncio.sleep(self.ax_find_poll_s)
                        continue
            else:
                from .click_guard import browsers_own
                from .click_target import pick_for_click

                m = pick_for_click(target, cands, strict=False)
                if m and browsers_own(target, m[0], cands):
                    m = None
            if m:
                c, s = m
                self.stats["ax"] += 1
                if prefetch is not None:
                    prefetch.cancel()
                return self._found(c, "ax", t0, s, target, cands)
            if PICTURE.search(target) and self.grounder is not None and cands and not any(
                    set(words(target)) & set(words(str(c.get("title") or c.get("label") or ""))) for c in cands):
                break  # (an icon no listed name shares a word with: waiting for the list to name it finds nothing)
            if prefetch is None and strict and self.seen_text is not None and words(target):
                # Not listed at first look: the words drawn on screen are read meanwhile (their own process)
                prefetch = asyncio.ensure_future(self.seen_text())
            now = time.perf_counter()
            sig = len(cands), tuple(sorted(str(c.get("title") or "") for c in cands))
            if sig != last_sig:
                still_since, last_sig = now, sig
            if now >= deadline:
                break
            if not strict and now - still_since >= self.still_give_up_s:
                break
            if strict and ax_pass >= 2 and now - still_since >= (self.still_s or self.still_give_up_s):
                break
            if self._aborting():
                return None
            await asyncio.sleep(self.ax_find_poll_s)
        if strict and cands and len(exact_matches(target, cands)) > 1:
            return None  # several have that very name: the caller says which there are, no model guesses
        drawn = await self._drawn(target, cands or [], t0, prefetch)  # on this PC, a fraction of a second; only its very words
        if drawn is not None:
            return drawn
        unlisted = strict and bool(cands) and self.grounder is not None and not any(
            set(words(target)) <= set(words(str(c.get("title") or c.get("label") or ""))) for c in cands) and len(words(target)) >= 2
        looks = bool(PICTURE.search(target)) and self.grounder is not None and not any(
            set(words(target)) <= set(words(str(c.get("title") or c.get("label") or ""))) for c in cands or [])
        if looks:  # an icon: its words are drawn nowhere, the picture is where it is
            if not by_picture:
                self.picture_left = target  # (the caller first sees whether something listed means it)
                return None
            return await self._seen_only(target, frame or self.frame(), cands or [], t0, icon=True)
        if strict and cands and len(cands) >= READABLE_ITEMS and not ICON_HINT.search(target) and not unlisted:
            return None  # the screen can be read and this isn't on it: the caller hears so at once
        if unlisted and self._not_drawn(target):
            return None  # (most of its words aren't drawn anywhere on screen: the picture, 2-5 s, would find nothing)
        if unlisted and not by_picture:
            self.picture_left = target  # (the caller may still ask for it once nothing further down has it)
            return None
        if unlisted:  # named, and nothing listed has that name: it may be drawn where the list can't reach (a notice in a frame)
            return await self._seen_only(target, frame or self.frame(), cands, t0)
        # Not by name: the model choosing from the list and the vision grounder run at once, and
        # the first good answer wins (one after the other they cost two model calls in a row).
        frame = frame or self.frame()
        jobs: dict[asyncio.Task, str] = {}
        # (For a click on a screen that can be read, no model guesses: it took 2 to 4 s and mostly found
        # nothing. The caller hears at once what is there, and names it.)
        if cands and self.chooser is not None and not (strict and len(cands) >= READABLE_ITEMS):
            jobs[asyncio.create_task(self._choose(target, cands))] = "choice"
        if self.grounder is not None and frame is not None:
            crop = None
            if cands:
                from .click_target import grounding_crop_bbox

                crop = grounding_crop_bbox(target, cands, frame.width, frame.height)
            if crop is not None:
                jobs[
                    asyncio.create_task(
                        asyncio.wait_for(
                            self.grounder.locate(target, frame, crop_bbox=crop), self.grounder_crop_timeout_s
                        )
                    )
                ] = "grounder_crop"
            elif not strict:
                jobs[
                    asyncio.create_task(asyncio.wait_for(self.grounder.locate(target, frame), GROUNDER_TIMEOUT_S))
                ] = "grounder"
        pending = set(jobs)
        try:
            while pending:
                if self._aborting():
                    return None
                done, pending = await asyncio.wait(pending, timeout=0.05, return_when=asyncio.FIRST_COMPLETED)
                if not done:
                    continue
                for t in done:
                    try:
                        r = t.result()
                    except Exception:
                        continue
                    if not r:
                        continue
                    if jobs[t] == "choice":
                        self.stats["ax_choice"] += 1
                        return self._found(r, "ax+choice", t0, 0.8, target)
                    via = f"grounder:{self.grounder.name}"
                    if jobs[t] == "grounder_crop":
                        via += "+crop"
                        self.stats["grounder_crop"] = self.stats.get("grounder_crop", 0) + 1
                    else:
                        self.stats["grounder"] += 1
                    gx, gy = int(r[0]), int(r[1])
                    if cands:
                        from .click_guard import GROUNDER_MIN_SCORE, affirm_grounder_point

                        affirmed = affirm_grounder_point(target, gx, gy, cands)
                        if affirmed is None:
                            continue
                        c, s = affirmed
                        return self._found(c, via, t0, max(s, GROUNDER_MIN_SCORE), target)
                    return Found(gx, gy, target, via, (time.perf_counter() - t0) * 1000, GROUNDER_MIN_SCORE)
        finally:
            for t in pending:
                t.cancel()
        self.stats["miss"] += 1
        return None
