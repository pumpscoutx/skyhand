"""Request-scope harness: every model tool call is checked against what the user asked.

The live model only sees prompts; this module enforces the same rules in code so extra
navigation, delegation, or repeats cannot slip through act().
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .click_guard import FORBIDDEN_UNLESS_ASKED, NEW_TAB_KEYS, forbid_click, forbid_press
from .delegate import asks_to_delegate
from .policy import ASKS_TO_LEAVE, LEAVE_KEYS, leaves_task

_AT = re.compile(r'@"([^"]*)"|@(\S+)', re.I)
_NAV_VERB = re.compile(r"\b(press|goto|launch)\b", re.I)
_NEEDS_UI = re.compile(
    r"\b(click|tap|type|fill|download|save|open|press|scroll|select|submit|search|move|drag|play|buy|add to cart)\b",
    re.I,
)
_ASKS_NAV = re.compile(
    r"\b(open|go to|goto|visit|navigate|browse to|launch|switch to|head to|load)\b",
    re.I,
)
_ASKS_NEW_TAB = re.compile(r"\bnew tabs?\b", re.I)
_MULTI_STEP = re.compile(r"\b(then|after that|afterwards|finally)\b", re.I)
_SEARCH_INTENT = re.compile(r"\b(search|find|look up|look for|google)\b", re.I)
_ADDRESS_KEYS = {"ctrl+l", "cmd+l", "alt+d", "f6"}

MAX_READ_WITHOUT_ACT = 3
MAX_UNASKED_OPENS = 3


@dataclass
class RequestScope:
    """What this request allows; updated when the user continues or finish confirms."""

    request: str
    follow_up: bool = False
    allows_nav: bool = False
    allows_new_tab: bool = False
    allows_delegate: bool = False
    confirmed: bool = False
    reads_since_act: int = 0
    extras: dict = field(default_factory=dict)


def build_scope(request: str, *, follow_up: bool = False) -> RequestScope:
    r = (request or "").strip()
    low = r.lower()
    return RequestScope(
        request=r,
        follow_up=follow_up,
        allows_nav=bool(_ASKS_NAV.search(low) or re.search(r"https?://|www\.", low)
                        or (_MULTI_STEP.search(low) and len(low) >= 60)),
        allows_new_tab=bool(_ASKS_NEW_TAB.search(low)),
        allows_delegate=asks_to_delegate(low),
    )


def _desc(line: str) -> str:
    m = _AT.search(line)
    if not m:
        return ""
    return (m.group(1) or m.group(2) or m.group(3) or "").strip()


_HOST_WORDS = {"www", "com", "org", "net", "app", "web", "http", "https", "en", "m", "home"}


def named_in_request(line: str, request: str) -> bool:
    """The page or app a line opens is one the user named, however they asked for it ("search Plumdeck
    for lamps", "message Ada on Quill"), or it is a web search they asked for."""
    m = re.search(r'"([^"]+)"', line)
    if not m:
        return False
    what = m.group(1).lower()
    said = re.sub(r"[\W_]+", "", (request or "").lower())
    if line.lstrip().lower().startswith("goto"):
        host = re.sub(r"^https?://", "", what).split("/")[0].split(":")[0]
        names = [w for w in host.split(".")[:-1] if w not in _HOST_WORDS]
        if re.search(r"\b(?:google|the (?:web|internet)|online)\b", (request or ""), re.I) and re.search(r"[?&]\w+=", what):
            return True
    else:
        names = re.findall(r"\w+", what)
    return any(len(n) >= 3 and re.sub(r"[\W_]+", "", n) in said for n in names)


def needs_screen_work(request: str) -> bool:
    return bool(_NEEDS_UI.search(request or ""))


def check_act_line(
    raw_line: str,
    resolved_line: str,
    *,
    scope: RequestScope | None,
    request: str,
    target_label: str = "",
    unsaved: bool = False,
) -> str:
    """Return a reason to block this line, or "" if it is in scope."""
    if scope is None:
        return ""
    req = scope.request or request
    low = resolved_line.strip().lower()
    verb = low.split(" ", 1)[0] if low else ""
    desc = _desc(raw_line) or target_label

    if scope.confirmed and not scope.follow_up:
        return "this request is already confirmed done; only act on a new or follow-up instruction from the user"

    why = forbid_press(resolved_line, req)
    if why:
        return why
    if desc:
        why = forbid_click(desc, req)
        if why:
            return why

    leave = leaves_task(resolved_line, target_label or desc, unsaved, req)
    if leave:
        return f"not allowed: {leave}"

    if not scope.allows_nav:
        if verb in ("goto", "launch") and not named_in_request(resolved_line, req):
            # Often simply the way to do it ("directions to Plum Street" from a blank page). Text waiting
            # to be sent is protected above (leaves_task); here only wandering off is stopped.
            opened = scope.extras.setdefault("opened", [])
            if low not in opened:
                if len(opened) >= MAX_UNASKED_OPENS:
                    return "too many pages or apps opened that the user did not ask for"
                opened.append(low)
        if verb == "press":
            key = low.split()[-1]
            if key in NEW_TAB_KEYS:
                return "the user did not ask for a new tab"
            if key in FORBIDDEN_UNLESS_ASKED - NEW_TAB_KEYS:
                return "the user did not ask for a new window or document"
            # Focusing the address bar is harmless (a click on it is allowed too): what gets
            # typed there is validated separately, so a site search URL can still be opened
            # while a bare query becomes a web search and is refused. Other leave keys (reload,
            # close tab, back) still need the user to have asked for navigation, and the address
            # bar is only in scope for a search or an explicitly asked-for navigation.
            if key in LEAVE_KEYS and not ASKS_TO_LEAVE.search(req) and not (
                    key in _ADDRESS_KEYS and _SEARCH_INTENT.search(req)):
                return "the user did not ask to leave, reload, or use the address bar"
    return ""


def check_act_batch(
    lines: list[str],
    *,
    scope: RequestScope | None,
    request: str,
    unsaved: bool = False,
) -> str:
    for line in lines:
        why = check_act_line(line, line, scope=scope, request=request, unsaved=unsaved)
        if why:
            return why
    return ""


def check_tool(
    name: str,
    args: dict,
    *,
    scope: RequestScope | None,
    request: str,
    acted: list[str] | None = None,
) -> str:
    """Gate read / finish / task before they run."""
    if scope is None:
        return ""
    req = scope.request or request
    acted = acted or []

    if name == "read":
        if needs_screen_work(req) and scope.reads_since_act >= MAX_READ_WITHOUT_ACT and len(acted) < 1:
            return (
                f"read() called {scope.reads_since_act + 1} times without act(): the screen text is already in "
                "context — act toward the request now"
            )
        scope.reads_since_act += 1
        return ""

    if name == "finish":
        if scope.confirmed and not scope.follow_up:
            return "already confirmed; tell the user briefly, do not call finish again"
        if needs_screen_work(req) and not acted and not scope.follow_up:
            return "cannot finish with no actions yet for a request that needs screen work — act first"
        return ""

    if name == "task":
        op = (args.get("op") or "status").strip().lower()
        if op == "delegate" and not scope.allows_delegate:
            return (
                "the user did not ask for a long delegated planner task — use act() on the current screen "
                "unless they explicitly asked for research or many steps"
            )
        if op in ("add", "stop") and not re.search(r"\b(task|todo|queue|later)\b", req, re.I):
            return f"task {op!r} was not part of the user's request"
        return ""

    return ""


def note_act(scope: RequestScope | None) -> None:
    if scope is not None:
        scope.reads_since_act = 0


def note_confirmed(scope: RequestScope | None) -> None:
    if scope is not None:
        scope.confirmed = True