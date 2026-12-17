"""Accessibility (AX) helpers: read the element under a point, press it.

Reading needs the Accessibility permission. All calls fail soft (return None)
so the agent keeps working from pixels when AX is unavailable.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class AXElement:
    role: str = ""
    title: str = ""
    description: str = ""
    value: str = ""
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0
    ref: object = None

    def label(self) -> str:
        name = self.title or self.description or self.value
        name = (name or "").replace("\n", " ")[:60]
        return f"{self.role.removeprefix('AX') or 'element'} {name!r}".strip()


def _attr(AS, elem, name):
    try:
        err, val = AS.AXUIElementCopyAttributeValue(elem, name, None)
    except Exception:
        return None
    return val if err == 0 else None


def _describe(AS, elem) -> AXElement:
    out = AXElement(ref=elem)
    for field, attr in (("role", "AXRole"), ("title", "AXTitle"), ("description", "AXDescription"), ("value", "AXValue")):
        v = _attr(AS, elem, attr)
        if isinstance(v, (str, int, float)):
            setattr(out, field, str(v))
    pos = _attr(AS, elem, "AXPosition")
    size = _attr(AS, elem, "AXSize")
    try:
        if pos is not None:
            ok, p = AS.AXValueGetValue(pos, AS.kAXValueCGPointType, None)
            if ok:
                out.x, out.y = float(p.x), float(p.y)
        if size is not None:
            ok, s = AS.AXValueGetValue(size, AS.kAXValueCGSizeType, None)
            if ok:
                out.w, out.h = float(s.width), float(s.height)
    except Exception:
        pass
    return out


def element_chain(gx: float, gy: float, depth: int = 4) -> list[AXElement]:
    """The element at a global point plus up to `depth` ancestors."""
    try:
        import ApplicationServices as AS
    except Exception:
        return []
    try:
        system = AS.AXUIElementCreateSystemWide()
        err, elem = AS.AXUIElementCopyElementAtPosition(system, gx, gy, None)
    except Exception:
        return []
    if err != 0 or elem is None:
        return []
    chain = [_describe(AS, elem)]
    cur = elem
    for _ in range(depth):
        cur = _attr(AS, cur, "AXParent")
        if cur is None:
            break
        d = _describe(AS, cur)
        if d.role in {"AXApplication"}:
            break
        chain.append(d)
    return chain


def press(element: AXElement) -> bool:
    """AXPress the element (live mode only). True on success."""
    try:
        import ApplicationServices as AS

        return AS.AXUIElementPerformAction(element.ref, "AXPress") == 0
    except Exception:
        return False


def is_trusted() -> bool:
    try:
        import ApplicationServices as AS

        return bool(AS.AXIsProcessTrusted())
    except Exception:
        return False


# ------------------------------------------------------------ the front app, whole
# For instant clicks ("click Save"): every named element of the front window, read
# breadth-first within a budget. Positions are global points, top-left origin.
ACTIONABLE_ROLES = {"AXButton", "AXLink", "AXMenuItem", "AXMenuBarItem", "AXCheckBox", "AXRadioButton",
                    "AXPopUpButton", "AXMenuButton", "AXTab", "AXComboBox", "AXTextField", "AXSearchField",
                    "AXDisclosureTriangle", "AXCell", "AXRow", "AXSwitch", "AXToggle"}
MAX_READ = 600
BUDGET_S = 0.6


@dataclass
class SeenElement:
    """The same shape as uia_win.Element, so one matcher serves both."""
    role: str
    name: str
    value: str
    x: float
    y: float
    w: float
    h: float
    enabled: bool
    actionable: bool
    ref: object = None


def front_app() -> tuple[int, str]:
    """(process id, bundle id) of the app in front; (0, "") where unknown."""
    try:
        from AppKit import NSWorkspace

        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return int(app.processIdentifier()), str(app.bundleIdentifier() or "")
    except Exception:
        return 0, ""


def read_front_app() -> list[SeenElement]:
    """Named elements of the front app's focused window ([] without the permission)."""
    import time

    try:
        import ApplicationServices as AS
    except Exception:
        return []
    pid, _ = front_app()
    if not pid:
        return []
    try:
        app = AS.AXUIElementCreateApplication(pid)
        # Chrome and Electron apps show their web content to accessibility tools only when asked.
        AS.AXUIElementSetAttributeValue(app, "AXManualAccessibility", True)
    except Exception:
        return []
    root = _attr(AS, app, "AXFocusedWindow") or app
    out: list[SeenElement] = []
    queue = [root]
    end = time.monotonic() + BUDGET_S
    while queue and len(out) < MAX_READ and time.monotonic() < end:
        elem = queue.pop(0)
        d = _describe(AS, elem)
        name = " ".join((d.title or d.description or "").split())
        kids = _attr(AS, elem, "AXChildren")
        if not name and d.role in ACTIONABLE_ROLES and kids:
            # a web link or button often keeps its words in a text child
            for k in list(kids)[:3]:
                if _attr(AS, k, "AXRole") == "AXStaticText":
                    name = " ".join(str(_attr(AS, k, "AXValue") or "").split())
                    if name:
                        break
        if name and d.w > 1 and d.h > 1:
            enabled = _attr(AS, elem, "AXEnabled")
            out.append(SeenElement(d.role.removeprefix("AX").lower(), name[:200], " ".join(d.value.split())[:200],
                                   d.x, d.y, d.w, d.h, enabled is not False, d.role in ACTIONABLE_ROLES, elem))
        if kids:
            queue.extend(list(kids))
    return out
