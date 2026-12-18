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


def words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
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

    def as_dict(self) -> dict[str, Any]:
        return {"x": self.x, "y": self.y, "label": self.label, "via": self.via, "ms": round(self.ms, 1)}


def candidate_text(c: dict) -> str:
    return " ".join(str(c.get(k) or "") for k in ("title", "label", "placeholder", "id", "value"))


def describe(c: dict) -> str:
    name = next((c[k] for k in ("title", "label", "placeholder", "id") if c.get(k)), "")
    return f"{c.get('role', '')} '{name}'".strip()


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


STILL_GIVE_UP_S = 0.3  # a target not on a screen that hasn't changed for this long: stop waiting for it
GROUNDER_TIMEOUT_S = 6.0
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


def match_ax(target: str, candidates: list[dict], threshold: float = 0.5, near: bool = True) -> tuple[dict, float] | None:
    """Best AX candidate for a description, with ordinals ("second result")."""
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

    async def locate(self, target: str, frame: Frame) -> tuple[int, int] | None:
        from ..commands import GRID, NORM1000, coordinate_space, grid_to_frame

        grid = coordinate_space(self.provider) == NORM1000  # e.g. Gemini models point on a 0-1000 grid
        units = (f"on a 0-{GRID} grid (0 0 top-left, {GRID} {GRID} bottom-right)" if grid
                 else f"in screenshot pixels (the screenshot is {frame.width}x{frame.height})")
        prompt = (
            f"Click the center of: {target}.\n"
            f"Reply with exactly one line `click X Y` {units}, or `say \"not found\"` if it is not visible."
        )
        msgs = [Message("system", "You are a GUI grounding model. Output one command line only."), Message("user", prompt)]
        text = ""
        self.calls += 1
        async for chunk in self.provider.stream(msgs, images=[frame], max_tokens=60):
            text += chunk
        t = getattr(self.provider, "timing", None)
        self.input_tokens += getattr(t, "input_tokens", 0) or 0
        self.output_tokens += getattr(t, "output_tokens", 0) or 0
        for line in text.splitlines():
            if grid:
                p = parse_line(line, width=GRID + 1, height=GRID + 1)
                p = grid_to_frame(p, frame.width, frame.height) if isinstance(p, Command) else p
            else:
                p = parse_line(line, width=frame.width, height=frame.height)
            if isinstance(p, Command) and p.verb in POINTER and "x" in p.args:
                return int(p.args["x"]), int(p.args["y"])
        return None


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
    ):
        self.ax_query = ax_query
        self.grounder = grounder
        self.frame = frame
        self.chooser = chooser  # a Decider; None disables the choice tier
        self.max_choices = max_choices
        self.stats = {"ax": 0, "ax_choice": 0, "grounder": 0, "miss": 0}

    def _found(self, c: dict, via: str, t0: float, score: float) -> Found:
        return Found(
            int(c["x"] + c["w"] / 2), int(c["y"] + c["h"] / 2), describe(c), via,
            (time.perf_counter() - t0) * 1000, score, c.get("role", ""),
            options=c.get("options") or None,
        )

    async def _choose(self, target: str, cands: list[dict]) -> dict | None:
        from ..decide.base import Question

        usable = [c for c in cands if c.get("w", 0) > 0 and c.get("h", 0) > 0][: self.max_choices]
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
        try:
            answers = await asyncio.wait_for(self.chooser.decide([q]), 6)
        except Exception:
            return None
        a = answers[0] if answers else None
        if a is None or not a.choice or a.choice == "none of these":
            return None
        p = (a.probabilities or {}).get(a.choice, a.confidence if a.confidence is not None else 1.0)
        if p is not None and p < 0.4:
            return None
        return usable[options.index(a.choice)] if a.choice in options else None

    async def find(self, target: str, *, wait_s: float = 1.5) -> Found | None:
        """AX first (retrying briefly: the element may be about to appear),
        then the grounder."""
        t0 = time.perf_counter()
        deadline = t0 + wait_s
        cands: list[dict] | None = None
        still_since, last_sig = t0, None
        while self.ax_query is not None:
            cands = await self.ax_query()
            if cands is None:  # client cannot answer AX queries
                break
            m = match_ax(target, cands)
            if m:
                c, s = m
                self.stats["ax"] += 1
                return self._found(c, "ax", t0, s)
            now = time.perf_counter()
            sig = len(cands), tuple(sorted(str(c.get("title") or "") for c in cands))
            if sig != last_sig:
                still_since, last_sig = now, sig
            # Wait for an element that may be about to appear only while the screen is changing:
            # on a still screen it isn't coming, and waiting cost up to 1.5 s per miss.
            if now >= deadline or now - still_since >= STILL_GIVE_UP_S:
                break
            await asyncio.sleep(0.1)
        # Not by name: the model choosing from the list and the vision grounder run at once, and
        # the first good answer wins (one after the other they cost two model calls in a row).
        frame = self.frame()
        jobs: dict[asyncio.Task, str] = {}
        if cands and self.chooser is not None:
            jobs[asyncio.create_task(self._choose(target, cands))] = "choice"
        if self.grounder is not None and frame is not None:
            jobs[asyncio.create_task(asyncio.wait_for(self.grounder.locate(target, frame), GROUNDER_TIMEOUT_S))] = "grounder"
        pending = set(jobs)
        try:
            while pending:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    try:
                        r = t.result()
                    except Exception:
                        continue
                    if not r:
                        continue
                    if jobs[t] == "choice":
                        self.stats["ax_choice"] += 1
                        return self._found(r, "ax+choice", t0, 0.8)
                    self.stats["grounder"] += 1
                    return Found(r[0], r[1], target, f"grounder:{self.grounder.name}", (time.perf_counter() - t0) * 1000, 0.7)
        finally:
            for t in pending:
                t.cancel()
        self.stats["miss"] += 1
        return None
