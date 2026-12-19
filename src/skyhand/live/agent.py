"""The always-on live session: one realtime model hears the user and watches
the screen; its function calls become Skyhand line commands.

    mic PCM ──────────────┐
    screen frames (≤fps) ─┼─> LiveBackend (Gemini Live / OpenAI Realtime / Qwen)
                          │         │ tool calls          │ transcripts, audio
                          │         v                     v
                          │   act / find / check / say / task   -> client bubble, speaker
                          │     │      │      │            └─ delegate -> planner loop
                          │     │      │      └─ Decider (Decisions API)
                          │     │      └─ Resolver: AX tree -> grounding model
                          │     └─ Session.live_act -> safety gate -> computer.commands
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any

from PIL import Image, ImageChops

from ..commands import POINTER, Command, Rejected, parse_line
from ..decide.base import Question
from ..osinfo import IS_WINDOWS
from ..types import Frame, ToolSpec
from .base import LiveBackend, LiveEvent, Usage
from . import harness, policy, reflex, shortcuts
from .perf import LivePerf, live_perf
from .resolve import TEXT_ROLES, Found, Resolver

LIVE_PROMPT = """You are Skyhand, a voice and screen assistant on the user's Mac. You hear the user live and see their screen as a video (about one frame per second; the newest frame is the current screen).

Act with tools as soon as the request is clear, even mid-sentence; harmless steps need no permission. Keep spoken replies to a few words and never read out coordinates.

Tools:
- act(lines): run Skyhand command lines in order, one per item:
    click @"target"    double @"target"    move @"target"    scroll @"target" 0 5
    type "text"        press enter         press cmd+a       wait 300
  @"target" is a short description of a visible element ("search field", "Search button", "second result"); Skyhand locates it. A ref from find (@t1) also works. Never write pixel coordinates.
  Popups: use the words on the popup (Accept, Cancel, ×). Social feeds: click @"Reply" with post context (e.g. @"Reply under this post" or @"Reply near [unique words from the post]") so Skyhand does not hit Share/Like. Icons: use the accessibility name (Reply, Share, Comment). Many similar items: "near …" or "second …". Skyhand targets leaf controls, not row centres.
  To fill a field: click @"the field", press cmd+a (it may already hold text), then type "text", then press enter if it should submit. In a chat app (Cursor, Slack, Teams): type into the message box the user is already in—click @"chat input" or @"message field", never @"New Chat" or a model picker unless they asked. When they say "type here" / "in this chat", click the focused multiline field (or type if it already has focus). To go to an address in a browser: press cmd+l, type the address, press enter. The address bar is for addresses: to search within a site, use the site's own search (a Search link or field on the page). Never type a product search or plain words into the address bar. After Skyhand opens a site or search URL for you, do not press ctrl+l or type the site's URL again—read() the page and work there.
  Describe targets with the words shown on screen (their language), never in another language.
- find(target): check whether an element exists and where; returns a ref like t1.
- read(): the exact text of the window in front (names and values of what is on screen, top to bottom). Use it before you answer from the screen (a price, a number, a name), or when you can't see the target; never guess text you can't read. When the frame already shows what to click, act at once: every extra call costs a second. The request and every act() result that changed the screen already carry the screen's text ("screen"): don't call read() for what they show. Do a whole step in one act() (fill every field and submit together) when you can see all of it.
- check(question): yes/no question about the current screen, answered by a fast verifier. Use it to confirm an outcome instead of guessing.
- say(text): show a short message on screen (for things the user must read).
- Several controls with the same name (an "Add to cart" on every product): name the one you mean by the text beside it, click @"Add to cart near Pulse Mini".
- Dropdowns and pick-lists (including HTML <select>): act ['click @"<name>"', 'type "<the option>"'] (Skyhand presses Enter). Don't click an option's text.
- finish(summary, answer): call it when you believe the request is done. Skyhand checks it independently: "confirmed", "not_done" (keep working) or "unverified" (it could not confirm). Put any value the user asked for in answer, exactly as the screen shows it ("$42.50", "8123"). Only tell the user it is done after finish says confirmed; otherwise say what is still unknown or unconfirmed. Never state a value you have not read on screen.
- task(op, text): op "delegate" hands long or multi-app jobs to the planner (it works while you keep talking; you get a note when it ends), "add" notes a task for later, "status" lists tasks, "stop" stops the delegated job.

The request is about what is on screen now: work in the app and page in front, and don't ask for details the screen or the request already give.
Keep going until the request is fully done: after each tool result, look at the newest frame and make the next call in the same turn. Never end your turn with what you are about to do ("I'll look for it"): do it. When the user asked a question, finish by saying the answer.
To scroll, use scroll @"the page" 0 5 (down) or 0 -5 (up); to find text on a page, look at the frames first.
On websites, act like a person at the keyboard: open the site, click its search field, type, and press Enter—use on-screen controls, not address-bar tricks to skip to a results URL.
If a tool fails, fix it or tell the user in a few words. If the user corrects you, follow the correction. Spelled letters ("J E V") mean that exact word.
When the user gives a new request that is not clearly tied to the previous one, treat it as a fresh task: do not repeat, recap, or re-do what you already finished. Only continue the earlier goal when they say continue, next step, or explicitly chain tasks (after you finish, then …).
Skyhand may reject act(), finish(), or task() that are outside the request (extra tabs, new chats, address-bar hops, delegation, or finish with no work). Do only what the request requires—no side quests."""

if IS_WINDOWS:
    LIVE_PROMPT = LIVE_PROMPT.replace("on the user's Mac", "on the user's Windows PC").replace(
        "press cmd+a", "press ctrl+a").replace("press cmd+l", "press ctrl+l")

TOOLS = [
    ToolSpec(
        "act",
        "Run Skyhand command lines in order (click @\"target\", type \"text\", press KEY, scroll, wait). Use @\"description\" or a find ref instead of coordinates.",
        {
            "type": "object",
            "properties": {"lines": {"type": "array", "items": {"type": "string"}, "description": "One command per item."}},
            "required": ["lines"],
        },
    ),
    ToolSpec(
        "find",
        "Locate a visible UI element by description. Returns a ref (t1, t2...) for act, or found=false.",
        {"type": "object", "properties": {"target": {"type": "string"}}, "required": ["target"]},
    ),
    ToolSpec(
        "check",
        "Ask a fast verifier a yes/no question about the current screen, e.g. 'Does the result list show Jev?'.",
        {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]},
    ),
    ToolSpec(
        "read",
        "The exact text of the window in front: its elements' names and values, top to bottom, from accessibility.",
        {"type": "object", "properties": {}},
    ),
    ToolSpec(
        "finish",
        "Report the request as done. Skyhand verifies it on its own and answers confirmed, not_done or unverified.",
        {"type": "object", "properties": {"summary": {"type": "string", "description": "What was done."},
                                          "answer": {"type": "string", "description": "Any value asked for, exactly as shown on screen."}},
         "required": ["summary"]},
    ),
    ToolSpec(
        "say",
        "Show a short message to the user on screen.",
        {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
    ),
    ToolSpec(
        "task",
        "Task list and delegation. op: delegate (planner runs a long job in the background), add, status, stop.",
        {
            "type": "object",
            "properties": {
                "op": {"type": "string", "enum": ["delegate", "add", "status", "stop"]},
                "text": {"type": "string"},
            },
            "required": ["op"],
        },
    ),
]

REF = re.compile(r'@(?:"([^"]+)"|\'([^\']+)\'|(t\d+)\b)')
RAW_TOLERANCE_PX = 16
READ_MAX_CHARS = 4000
DROPDOWN_ROLES = {"AXPopUpButton"}  # native pick-list; browser <select> is AXComboBox with options


def _is_pick_list(found) -> bool:
    """A control chosen by typing an option and Enter (not free text)."""
    if found is None:
        return False
    if found.role in DROPDOWN_ROLES:
        return True
    opts = getattr(found, "options", None)
    return found.role == "AXComboBox" and bool(opts)


@dataclass
class LiveMetrics:
    started_t: float = 0.0
    frames_sent: int = 0
    frames_skipped: int = 0
    crops_sent: int = 0
    audio_s: float = 0.0
    tool_calls: list[dict] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    decisions: int = 0
    decision_tokens: int = 0
    interrupts: int = 0
    errors: list[str] = field(default_factory=list)
    speech_events: list[tuple[float, bool]] = field(default_factory=list)


FINISH_THRESHOLD = 0.7
CHANGE_WAIT_S = 0.12
REPEAT_GUARD_S = 10.0  # the same action batch again this soon after it worked: refused
MORE_THAN_ONCE = re.compile(r"\b(twice|two|three|several|again|each|every|all|\d+ (?:of|copies|times|items))\b", re.I)  # after acting, how long to wait for the screen to show any change
# Driving a request to the end: when the model goes quiet with the request not confirmed done,
# Skyhand restates it with the progress so far and asks for the next step (a realtime session
# compresses its oldest turns away, request included, so a long task is otherwise forgotten).
SCREEN_CACHE_S = 4.0  # names read as the user started speaking still count for a reflex click
SCREEN_IN_RESULT = 2000  # chars of screen text sent with a changed act result and with the request
DRIVE_QUIET_S = 1.2  # quiet this long, nothing running: ask for the next step
DRIVE_AFTER_INSTRUCTION_S = 2.8  # user just sent more words: don't nudge over them
ACTED_KEEP = 48  # evidence kept across long tasks / follow-ups
DRIVE_MAX_STEPS = 120
DRIVE_MAX_S = 20 * 60
MAX_FINISH_REJECTIONS = 2  # finish said not_done this often: stop rather than redo (a second order, a second booking)
STOP_WORDS = re.compile(r"^\s*(stop|cancel|wait|hold on|pause|never ?mind|that'?s (?:it|all|enough))\b", re.I)


SUBMIT = re.compile(r"\b(book|submit|send|place order|order|pay|buy|confirm|save|sign up|register|checkout|"
                    r"check out|reserve|apply|post|publish|finish|complete)\b", re.I)
SUCCESS = re.compile(r"\b(booked|confirmed|thank you|thanks|order placed|placed|success(?:ful(?:ly)?)?|submitted|"
                     r"received|saved|sent|reserved|registered|published|completed?)\b", re.I)
FAILURE = re.compile(r"\b(error|failed|invalid|required|try again|not (?:available|valid)|declined|problem)\b", re.I)


CHOOSING = re.compile(r"\b(cheapest|least expensive|lowest|highest|most|least|best|top|newest|latest|oldest|"
                      r"biggest|smallest|largest|fastest|closest|nearest|first|last|only)\b", re.I)
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
GUESTS_REQ = re.compile(r"\bfor\s+(\d+)\s+(?:people|guests|persons?)\b", re.I)
GUESTS_SHOWN = re.compile(r"\b(\d+)\s+guests?\b", re.I)


def submit_matches_request(request: str, success: str) -> bool:
    """Booking-style confirmations must match guests and day asked for, not page defaults."""
    m = GUESTS_REQ.search(request)
    if m:
        g = GUESTS_SHOWN.search(success)
        if g and g.group(1) != m.group(1):
            return False
    want_days = [d for d in WEEKDAYS if re.search(rf"\b{d}\b", request, re.I)]
    if want_days and not any(re.search(rf"\b{d}\b", success, re.I) for d in want_days):
        return False
    if want_days:
        for d in WEEKDAYS:
            if d not in want_days and re.search(rf"\bbooked\b.*\b{d}\b|\b{d}\b.*\bbooked\b", success, re.I):
                return False
    return True


def confirmation(acted: list[str], screen: str, request: str) -> bool:
    """The last action was a submit, the screen now confirms success, nothing says it failed, and
    every number in the confirmation is one the user asked for or the actions entered."""
    if not acted or not screen or CHOOSING.search(request):
        return False  # "the cheapest", "the newest": a confirmation can't show the right item was chosen
    last = acted[-1].split(" -> ", 1)[0]
    m = re.search(r'@"([^"]+)"', last)
    if not (last.startswith("click") and m and SUBMIT.search(m.group(1))):
        return False
    lines = [l for l in screen.splitlines() if SUCCESS.search(l) and not l.lower().startswith("page address")]
    if not lines or FAILURE.search(screen):
        return False
    clicks = [a.split(" -> ", 1)[0] for a in acted if a.startswith("click")]
    if sum(c == last for c in clicks) > 1 or len(set(clicks)) < len(clicks) - 6:
        return False  # the same submit twice, or many repeated clicks: let the judge look
    known = request + " " + " ".join(acted)
    if not all(on_screen(v, known) for l in lines for v in values(l)):
        return False
    return submit_matches_request(request, "\n".join(lines))


COOKIE_CONTEXT = re.compile(r"\b(cookies?|consent|privacy|tracking|gdpr)\b", re.I)
COOKIE_DECLINE = re.compile(r"^\s*(reject(?: all)?(?: cookies)?|decline(?: all)?(?: cookies)?|refuse(?: all)?|deny(?: all)?|"
                            r"(?:use |accept )?(?:only )?(?:strictly )?(?:necessary|essential|required)(?: cookies)?(?: only)?|"
                            r"continue without accepting|do not consent|manage options? ?- ?reject)\s*$", re.I)
PROMPT_CONTEXT = re.compile(r"\b(newsletter|subscribe|sign ?up|notifications?|install|download (?:the|our) app|"
                            r"get the app|join|offer|discount)\b", re.I)
PROMPT_DISMISS = re.compile(r"^\s*(no,? thanks?(?: you)?|not now|maybe later|skip(?: for now)?|no thank you|later)\s*$", re.I)


def _address(snapshot: set[str]) -> str:
    """The page address in an element snapshot, if one is listed (a browser's address bar)."""
    for line in snapshot:
        if ADDRESS_BAR.search(line.split(" = ", 1)[0]):
            return line
    return ""


def blocker(els: list[dict], screen: str, request: str) -> dict | None:
    """A pop-up in the way that has a safe way out: a cookie banner's privacy-friendly choice, or
    a sign-up/app/notification prompt's "No thanks". None when the request is about it."""
    for e in els:
        if e.get("role") not in ("AXButton", "AXLink") or e.get("w", 0) <= 0:
            continue
        name = str(e.get("title") or e.get("label") or "")
        if COOKIE_DECLINE.match(name) and COOKIE_CONTEXT.search(screen) and not COOKIE_CONTEXT.search(request):
            return {**e, "why": f"cookie banner ({name})"}
        if PROMPT_DISMISS.match(name) and PROMPT_CONTEXT.search(screen) and not PROMPT_CONTEXT.search(request):
            return {**e, "why": f"pop-up ({name})"}
    return None


def _same_choice(want: str, shown: str) -> bool:
    """Did the dropdown take the option? ("friday" ~ "Friday", "4" ~ "4 people", 7:30 pm ~ 19:30)."""
    w, sh = want.strip().lower(), shown.strip().lower()
    if not sh:
        return False
    if sh.startswith(w) or w.startswith(sh) or w in sh:
        return True
    tw = re.match(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", w)
    ts = re.match(r"(\d{1,2}):(\d{2})", sh)
    if tw and ts:
        h, mi = int(tw.group(1)), int(tw.group(2) or 0)
        ap = (tw.group(3) or "").lower()
        if ap == "pm" and h < 12:
            h += 12
        if ap == "am" and h == 12:
            h = 0
        return h == int(ts.group(1)) and mi == int(ts.group(2))
    return False


def option_aimed_at(line: str, found_label: str) -> str:
    """`click @"Friday"` that resolved to the dropdown "Day": the option the model meant, else ""."""
    m = re.search(r'@"([^"]+)"', line)
    if not m:
        return ""
    target = m.group(1).strip()
    name = re.sub(r"^\S+ ", "", found_label).strip("'").lower()
    tw = set(re.findall(r"\w+", target.lower()))
    if not tw or tw & set(re.findall(r"\w+", name)) or re.search(r"dropdown|menu|list|select|picker", target, re.I):
        return ""
    return target
ADDRESS_BAR = re.compile(r"address (?:and search )?bar|location bar|omnibox|page address", re.I)
WEB_SEARCH = re.compile(r"\b(google|bing|duckduckgo|the web|the internet|online|search engine)\b", re.I)
SITE_SEARCH = re.compile(r"\b(search|find|look for|look up)\b", re.I)
_TLD = r"(?:com|org|net|io|co|uk|de|fr|app|ai|dev)"
_STT_HOST_TYPO = frozenset({"openchest.com", "amazonlcom", "openamazon.com", "amazonl.com", "you tube.com"})


def _search_query(url: str) -> str:
    from urllib.parse import parse_qs, urlparse

    q = parse_qs(urlparse(url).query)
    for key in ("q", "search_query", "k", "_nkw", "query"):
        if key in q and q[key]:
            return q[key][0].lower()
    return ""


def _same_search_url(a: str, b: str) -> bool:
    from urllib.parse import urlparse

    pa, pb = urlparse(a), urlparse(b)
    return pa.netloc == pb.netloc and pa.path.rstrip("/") == pb.path.rstrip("/")


def looks_like_address(line: str) -> bool:
    """`type "example.com/x"` or a URL, not `type "blue widget"` or `type "amazonlcom"`."""
    m = re.search(r'"(.*)"', line)
    text = (m.group(1) if m else line).strip().removesuffix("\\n").strip()
    if not text or " " in text:
        return False
    low = text.lower()
    host = low.split("/")[0].split("?")[0]
    if host in _STT_HOST_TYPO or low.replace(".", "") in {"amazonlcom", "openchestcom", "openamazoncom"}:
        return False
    if "." not in low and re.search(r"(?:com|org|net|io|co|uk)$", low, re.I):
        return False  # e.g. amazonlcom, openchest.com as one token
    if re.match(r"^[\w-]+$", low) and "." not in low:
        return False  # bare words are not addresses
    if re.match(rf"^https?://", low, re.I):
        return True
    if re.match(r"^(about:|file:|localhost\b)", low, re.I):
        return True
    if re.match(r"^\d{1,3}(\.\d{1,3}){3}(:\d+)?(/\S*)?$", low):
        return True
    return bool(re.match(rf"^[\w-]+(\.[\w-]+)+\.[{_TLD}](/\S*)?$", low, re.I)
                or re.match(rf"^[\w-]+\.{_TLD}(/\S*)?$", low, re.I))
DOWNLOAD = re.compile(r"\bdownload", re.I)
PARTIAL = (".crdownload", ".part", ".tmp", ".partial", ".download")
VALUE = re.compile(r"\d+(?:[.,:]\d+)*")


def values(text: str) -> list[str]:
    """The numbers in a claim: "$42.50" -> 42.50, "port 8123" -> 8123."""
    return [v for v in VALUE.findall(text or "")]


def on_screen(value: str, screen: str) -> bool:
    """Is this number in the screen's text (1,299.00 and 1299.00 count as the same)?"""
    plain = re.escape(value.replace(",", "")).replace(":", ".").replace(r"\.", "[.:]")
    return re.search(rf"(?<![\d.]){plain}(?![\d]|[.,]\d)", screen.replace(",", "")) is not None


def _listing(folder: str) -> set[str]:
    import os

    try:
        return {f for f in os.listdir(folder)}
    except OSError:
        return set()


VIEW_WORDS = {"page", "webpage", "web", "screen", "window", "document", "content", "site", "view", "body", "main"}


def _whole_view(desc: str) -> bool:
    """"the page", "webpage", "main content": the view itself, not an element on it."""
    toks = re.findall(r"[a-z]+", desc.lower())
    return bool(toks) and all(t in VIEW_WORDS or t in {"the", "a", "this", "current", "whole", "area"} for t in toks)


def voiced(pcm: bytes, threshold: float = 0.01) -> bool:
    """Cheap energy check on PCM16LE (RMS over full scale)."""
    import array
    import math

    a = array.array("h")
    a.frombytes(pcm[: len(pcm) // 2 * 2][:4800])  # first 100 ms is plenty
    if not a:
        return False
    return math.sqrt(sum(x * x for x in a[::4]) / len(a[::4])) / 32768 > threshold


def diff_box(prev: Image.Image | None, cur: Image.Image, threshold: int = 24) -> tuple[float, tuple[int, int, int, int] | None]:
    """(changed fraction 0..1, bounding box in `cur` pixels) between frames."""
    if prev is None or prev.size != cur.size:
        return 1.0, (0, 0, cur.width, cur.height)
    w = 160
    h = max(1, round(cur.height * w / cur.width))
    a = prev.convert("L").resize((w, h))
    b = cur.convert("L").resize((w, h))
    d = ImageChops.difference(a, b).point(lambda v: 255 if v > threshold else 0)
    box = d.getbbox()
    if box is None:
        return 0.0, None
    sx, sy = cur.width / w, cur.height / h
    full = (int(box[0] * sx), int(box[1] * sy), int(box[2] * sx) + 1, int(box[3] * sy) + 1)
    frac = (box[2] - box[0]) * (box[3] - box[1]) / (w * h)
    return frac, full


class LiveAgent:
    def __init__(
        self,
        session,
        backend: LiveBackend,
        resolver: Resolver,
        decider,
        *,
        crop_below: float = 0.3,
        keepalive_s: float = 60.0,
        idle_gap_s: float = 3.0,
        busy_hold_s: float = 4.0,
        perf: LivePerf | None = None,
    ):
        self.s = session
        self.backend = backend
        self.resolver = resolver
        self.decider = decider
        self.perf = perf or live_perf(getattr(session, "cfg", None))
        self.crop_below = crop_below
        self.keepalive_s = keepalive_s
        # Frame pacing (LiveKit-style): the backend's max fps while the user
        # speaks or the agent acts, one frame per `idle_gap_s` otherwise.
        self.idle_gap_s = self.perf.idle_gap_s
        self.busy_hold_s = self.perf.busy_hold_s
        self.last_voice_t = -1e9
        self.last_tool_t = -1e9
        self.trace: list[dict[str, Any]] = []
        self.metrics = LiveMetrics()
        self.refs: dict[str, Found] = {}
        self.tasks: set[asyncio.Task] = set()
        self.loops: list[asyncio.Task] = []
        self.audio_q: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=500)
        self.act_lock = asyncio.Lock()
        self.last_act_t: float | None = None
        self.agent_text = ""
        self.user_text = ""
        self._reflexed = self._reflex_checking = False
        self._reflex_until = 0.0
        self.closed = False
        self.may_act = False  # True only while the app is running a user-started request
        self._last_found: Found | None = None
        self.request = ""  # what the user asked for (begin()), checked by finish
        self.seen_text = ""  # every text read() returned since begin()
        self.outcome: dict | None = None  # the last finish verdict
        self.acted: list[str] = []  # what act carried out since begin(), with results: evidence for finish
        self._downloads_before: dict[str, set[str]] = {}
        self.driving = False  # Skyhand keeps the request going until finish confirms it (see _drive)
        self.drive_steps = 0
        self.finish_rejections = 0
        self.drive_stopped = ""  # why driving stopped, for the trace and the user
        self._drive_t0 = 0.0
        self._last_event_t = -1e9
        self._turn_ended = False  # the model finished a turn since the last nudge
        self._changes: list[str] = []  # what the latest actions changed on screen
        self.failures = policy.FailureLog()
        self.unsaved = False
        self._focus_field: Found | None = None  # last text field clicked (typing must target this)
        self._nav_hint: dict | None = None  # shortcut already opened this URL; block address-bar loops
        self._last_instruction_t = -1e9  # follow-up chat: pause auto-nudges briefly
        self._screen_text_cache: tuple[float, str] | None = None  # (clock time, formatted screen text)

    # ---------------------------------------------------------------- lifecycle
    async def start(self) -> None:
        prompt, tools = LIVE_PROMPT, TOOLS
        if getattr(self.s, "prompt_note", ""):  # what is different about this host (a tab with no address bar)
            prompt = prompt + "\n" + self.s.prompt_note
        if not getattr(self.s, "can_delegate", True):
            # A host with no planner to hand off to: no tool that would only fail.
            tools = [t for t in TOOLS if t.name != "task"]
            prompt = re.sub(r"\n- task\(op, text\):[^\n]*", "", prompt)
        await self.backend.connect(prompt, tools)
        self.metrics.started_t = self.s.clock.now()
        self.loops = [
            asyncio.create_task(self._events()),
            asyncio.create_task(self._frames()),
            asyncio.create_task(self._audio()),
            asyncio.create_task(self._drive()),
        ]

    async def close(self) -> None:
        self.closed = True
        self.stop_driving("the session closed")
        self.cancel_tools()
        for t in self.loops:
            t.cancel()
        await asyncio.gather(*self.loops, return_exceptions=True)
        await self.backend.close()

    def authorize(self, allowed: bool) -> None:
        """Allow or forbid input actions (mouse, keys, tools). Listening-only stays watch-only."""
        self.may_act = allowed
        if not allowed:
            self.stop_driving("no active request")
            self.cancel_tools()

    async def _abort_live(self, reason: str) -> None:
        """A serious targeting or policy mistake: stop immediately, no more input."""
        self.authorize(False)
        self.stop_driving("aborted after a mistake")
        self.cancel_tools()
        await self.s.emit("note", text=f"Stopped: {reason}")

    def cancel_tools(self) -> None:
        """The user took over (mouse, keyboard) or the session closes: stop acting and driving."""
        self.stop_driving("the user took over")
        for t in list(self.tasks):
            t.cancel()

    async def abort_turn(self) -> None:
        """User Stop: revoke input permission, cancel tools, and cut off the model reply."""
        self.authorize(False)
        self.stop_driving("you stopped it")
        for t in list(self.tasks):
            t.cancel()
        cancel = getattr(self.backend, "cancel_turn", None)
        if cancel is not None:
            try:
                await cancel()
            except Exception:
                pass

    def feed_audio(self, pcm: bytes) -> None:
        """Client mic PCM16 24 kHz. Never blocks the receive loop."""
        try:
            self.audio_q.put_nowait(pcm)
        except asyncio.QueueFull:
            pass

    # ------------------------------------------------------------------- pumps
    async def _audio(self) -> None:
        while True:
            pcm = await self.audio_q.get()
            if pcm is None:
                return
            self.metrics.audio_s += len(pcm) / 2 / 24000
            if voiced(pcm):
                self.last_voice_t = self.s.clock.now()
            await self.backend.send_audio(pcm, 24000)

    def frame_gap(self) -> float:
        """Seconds between frames right now (see __init__)."""
        now = self.s.clock.now()
        busy = now - self.last_voice_t < 1.0 or now - self.last_tool_t < self.busy_hold_s or bool(self.tasks)
        fast = 1.0 / max(0.05, self.backend.max_fps)
        if busy:
            fast = min(fast, self.perf.frame_busy_s)
        return fast if busy else max(fast, self.idle_gap_s)

    async def _frames(self) -> None:
        """Change-gated frames at <= the backend's fps (paced by activity);
        crops of small changes for backends that bill each image separately."""
        ring = self.s.ring
        last_seq, last_sent, prev = 0, -1e9, None
        while True:
            f = await ring.wait_for(lambda f: f.seq > last_seq, timeout=5)
            if f is None:
                f = ring.newest()
                idle = getattr(self.backend, "idle_s", 0.0)
                if f is not None and prev is not None and idle > self.keepalive_s:
                    await self.backend.send_frame(f)  # keeps the 120 s idle timer away
                continue
            # Wait out the gap, but wake early when the user starts talking.
            while (wait := self.frame_gap() - (time.monotonic() - last_sent)) > 0:
                await asyncio.sleep(min(wait, 0.04))
            f = ring.newest()
            last_seq = f.seq
            try:
                with Image.open(BytesIO(f.jpeg)) as im:
                    img = im.convert("RGB")
            except Exception:
                continue
            frac, box = diff_box(prev, img)
            if box is None:
                self.metrics.frames_skipped += 1
                continue
            send, note = f, ""
            if self.backend.prefers_crops and prev is not None and frac < self.crop_below:
                send, note = self._crop(f, img, box)
                self.metrics.crops_sent += 1
            if await self.backend.send_frame(send, note):
                self.metrics.frames_sent += 1
                last_sent = time.monotonic()
                prev = img

    def _crop(self, f: Frame, img: Image.Image, box) -> tuple[Frame, str]:
        x0, y0, x1, y1 = box
        pad = 24
        x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
        x1, y1 = min(img.width, x1 + pad), min(img.height, y1 + pad)
        buf = BytesIO()
        img.crop((x0, y0, x1, y1)).save(buf, "JPEG", quality=75)
        note = f"Screen update: only the region x={x0} y={y0} w={x1 - x0} h={y1 - y0} of the {img.width}x{img.height} screen changed; this image is that region."
        return Frame(buf.getvalue(), x1 - x0, y1 - y0, f.t, seq=f.seq, meta=dict(f.meta, crop=[x0, y0, x1 - x0, y1 - y0])), note

    async def _events(self) -> None:
        async for ev in self.backend.events():
            try:
                await self._on_event(ev)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.metrics.errors.append(f"{type(exc).__name__}: {exc}"[:200])
            if ev.kind == "closed":
                await self.s.emit("live.state", on=False, provider=self.backend.name, error="live session closed")
                return

    async def _on_event(self, ev: LiveEvent) -> None:
        s = self.s
        self._last_event_t = s.clock.now()
        if ev.kind == "tool_call":
            t = asyncio.create_task(self._tool(ev))
            self.tasks.add(t)
            t.add_done_callback(self.tasks.discard)
        elif ev.kind == "transcript_in":
            if not self.may_act:
                if ev.final:
                    self.user_text = ev.text
                return
            self.user_text = (self.user_text + ev.text) if not ev.final else ev.text
            if ev.final and STOP_WORDS.search(self.user_text):
                self.stop_driving("the user said stop")
            elif ev.final and len(self.user_text.split()) >= 2:
                self.begin(self.user_text)  # a spoken request: drive it to the end
                sc = shortcuts.plan(self.user_text)
                if sc is not None and sc.then and not self._reflexed:  # an email: opened now, Send checked
                    self._spawn(self._voice_shortcut(self.user_text))
            self._maybe_reflex(self.user_text, ev.final)
            self.trace.append({"t": round(s.clock.now(), 3), "user": self.user_text[-200:]})
            await s.emit("live.transcript", role="user", text=self.user_text[-400:], final=ev.final)
        elif ev.kind == "transcript_out":
            self.agent_text += ev.text
            await s.emit("live.transcript", role="agent", text=self.agent_text[-400:], final=False)
        elif ev.kind == "audio_out":
            await s.emit_media(3, ev.audio)
        elif ev.kind == "activity":
            self.metrics.speech_events.append((s.clock.now(), ev.active))
            self.trace.append({"t": round(s.clock.now(), 3), "vad": "start" if ev.active else "end"})
            if ev.active and self.may_act:
                self.user_text = ""
                self._reflexed = False  # a new utterance may have its own reflex
                self._spawn(self._prefetch_screen())  # read while they speak: ready when they finish
            await s.emit("live.activity", who="user", active=ev.active)
        elif ev.kind == "interrupted":
            self.metrics.interrupts += 1
            await s.emit("live.activity", who="agent", active=False, interrupted=True)
        elif ev.kind == "turn_complete":
            self._turn_ended = True
            if self.agent_text.strip().endswith("?"):
                self.stop_driving("waiting for the user's answer")
            if self.agent_text.strip():
                self.trace.append({"t": round(s.clock.now(), 3), "agent": self.agent_text[-200:]})
                await s.emit("live.transcript", role="agent", text=self.agent_text[-400:], final=True)
            self.agent_text = ""
        elif ev.kind == "usage" and ev.usage:
            self.metrics.usage.add(ev.usage)
        elif ev.kind == "error":
            self.metrics.errors.append(ev.text[:200])

    # ------------------------------------------------------------------- tools
    async def _tool(self, ev: LiveEvent) -> None:
        if not self.may_act and ev.name in ("act", "find", "task", "finish"):
            await self._reply(ev, {"ok": False, "error": "No request is active. Skyhand only acts when you ask."})
            return
        t0 = self.s.clock.now()
        self.last_tool_t = t0
        handler = {"act": self.tool_act, "find": self.tool_find, "check": self.tool_check, "say": self.tool_say,
                   "task": self.tool_task, "read": self.tool_read, "finish": self.tool_finish}.get(ev.name)
        scope = getattr(self, "scope", None)
        why_tool = harness.check_tool(
            ev.name, ev.args or {}, scope=scope, request=self.request or self.user_text, acted=self.acted,
        )
        if why_tool:
            await self._reply(ev, {"ok": False, "error": why_tool})
            return
        try:
            result = await handler(**ev.args) if handler else {"ok": False, "error": f"unknown tool {ev.name}"}
        except asyncio.CancelledError:
            result = {"ok": False, "error": "stopped by the user"}
            await self._reply(ev, result)
            raise
        except TypeError as exc:
            result = {"ok": False, "error": f"bad arguments: {exc}"[:200]}
        except Exception as exc:
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
        done = self.s.clock.now()
        self.last_tool_t = done
        self.metrics.tool_calls.append({"t": t0, "done_t": done, "name": ev.name, "args": ev.args, "ok": bool(result.get("ok", True))})
        self.trace.append({"t": round(t0, 3), "ms": round((done - t0) * 1000), "tool": ev.name, "args": ev.args, "result": result})
        await self._reply(ev, result)

    async def _reply(self, ev: LiveEvent, result: dict) -> None:
        try:
            await self.backend.send_tool_result(ev.call_id, ev.name, result)
        except Exception as exc:
            self.metrics.errors.append(f"tool reply: {exc}"[:200])

    def _ref(self, found: Found) -> str:
        key = f"t{len(self.refs) + 1}"
        self.refs[key] = found
        return key

    async def tool_find(self, target: str = "") -> dict:
        f = await self.resolver.find(target, wait_s=self.perf.tool_find_wait_s)
        if f is None:
            return {"ok": True, "found": False, "target": target}
        await self.s.emit("ink.draw", shape="circle", params={"x": f.x - 14, "y": f.y - 14, "w": 28, "h": 28}, color="#4285ff", ttl_ms=900)
        return {"ok": True, "found": True, "ref": self._ref(f), "label": f.label, "via": f.via}

    async def _resolve_line(self, line: str) -> tuple[str | None, str | None]:
        """Replace @"target" / @tN with coordinates. Returns (line, error)."""
        m = REF.search(line)
        if m:
            desc = m.group(1) or m.group(2)
            frame = self.s.ring.newest()
            if desc and line.lstrip().lower().startswith("scroll") and frame is not None and _whole_view(desc):
                # "scroll the page": nothing to look for, the middle of the screen scrolls it
                return line[: m.start()] + f"{frame.width // 2} {frame.height // 2}" + line[m.end():], None
            if desc:
                from .click_guard import forbid_click

                why_click = forbid_click(desc, self.request or self.user_text)
                if why_click:
                    return None, why_click
                strict = line.lstrip().lower().split(" ", 1)[0] in ("click", "double", "move")
                f = await self.resolver.find(
                    desc,
                    wait_s=self.perf.click_wait_strict_s if strict else self.perf.click_wait_loose_s,
                    strict=strict,
                )
                if f is None:
                    msg = f"could not find {desc!r} on screen"
                    if strict:
                        msg += " (or several things matched—be more specific, e.g. near a product name)"
                    return None, msg
                if strict:
                    from .click_guard import validate_resolved_click

                    cache = getattr(self, "_screen_cache", None)
                    fresh_ax = not (
                        cache and self.s.clock.now() - cache[0] < min(0.25, self.perf.screen_cache_s)
                    )
                    els = await self.resolver._ax(fresh=fresh_ax) if self.resolver.ax_query else None
                    if not els and cache:
                        els = cache[1]
                    why_v = validate_resolved_click(
                        desc, f, els or [], self.request or self.user_text,
                    )
                    if why_v:
                        return None, why_v
                self._ref(f)
                if strict and line.lstrip().lower().startswith("click"):
                    await self._preview_pointer(f)
                    await asyncio.sleep(self.perf.pointer_settle_s)
            else:
                f = self.refs.get(m.group(3))
                if f is None:
                    return None, f"unknown ref {m.group(3)}"
            self._last_found = f
            return line[: m.start()] + f"{f.x} {f.y}" + line[m.end():], None
        frame = self.s.ring.newest()
        p = parse_line(line, width=frame.width if frame else None, height=frame.height if frame else None)
        if isinstance(p, Rejected):
            return None, f"bad line {line!r}: {p.reason}"
        if p is None:
            return None, f"not a command: {line!r}"
        if p.verb in POINTER:
            x, y = p.args.get("x", p.args.get("x1")), p.args.get("y", p.args.get("y1"))
            near = any(abs(f.x - x) <= RAW_TOLERANCE_PX and abs(f.y - y) <= RAW_TOLERANCE_PX for f in self.refs.values())
            if not near:
                return None, f"{line!r}: use @\"description\" or a find ref, not raw coordinates"
        return line, None

    async def tool_act(self, lines: list[str] | str = ()) -> dict:
        """Every action follows policy.py: don't abandon the task, check the effect, and never
        repeat a failure a third time. Silent when things go right."""
        if isinstance(lines, str):
            lines = [l for l in lines.splitlines() if l.strip()]
        if not lines:
            return {"ok": False, "error": "no lines"}
        why_batch = harness.check_act_batch(
            lines, scope=getattr(self, "scope", None), request=self.request or self.user_text,
            unsaved=getattr(self, "unsaved", False),
        )
        if why_batch:
            return {"ok": False, "error": why_batch}
        if self.s.clock.now() < getattr(self, "_reflex_until", 0.0) and \
                reflex._norm(self.user_text) == reflex._norm(getattr(self, "_reflex_text", "")):
            # (only when the user said nothing beyond the reflex: "click Sign in and ..." needs the model)
            self._reflex_until = 0.0  # refuse once: the model chose this before it heard what was done
            return {"ok": False, "error": f"Skyhand already did this a moment ago ({self._reflex_did}). Don't repeat it: "
                    "look at the newest frame, and only do what the request asks beyond that."}
        if getattr(self, "_shortcut_busy", False):
            return {"ok": False, "error": "Skyhand is doing this request directly right now (it takes about a second): "
                    "wait for its note, then carry on from what it says."}
        failures = getattr(self, "failures", None) or policy.FailureLog()
        self.failures = failures
        key = policy.batch_key(lines)
        screen = policy.screen_key(await self._snapshot())
        why = failures.blocked(key, screen)
        if why:
            return {"ok": False, "error": f"this failed {policy.REPEAT_FAILURES} times on this same screen ({why[:160]}). "
                    "Don't repeat it: look at what the page says and try a different way."}
        res = await self._act(lines)
        if res.get("fatal"):
            await self._abort_live(str(res.get("error") or "action failed"))
        if res.get("ok"):
            failures.worked()
        else:
            failures.failed(key, str(res.get("error", ""))[:200], screen)
            if failures.give_up:
                self.stop_driving("too many failed actions in a row")
                res["error"] = str(res.get("error", "")) + (" — that is several failures in a row: stop and tell the user "
                                                              "plainly what is in the way.")
                await self.s.emit("note", text="Stopped: several actions in a row didn't work.")
        return res

    async def _act(self, lines: list[str]) -> dict:
        done: list[str] = []
        typed: list[tuple] = []  # (field, text) typed in this batch since its last submit
        picking = False  # a click opened a dropdown's list: typing moves to an option, Enter chooses it
        dropdown = None  # the dropdown that click opened
        editing = selected = False  # a text field was just clicked / its text selected
        field_at = None  # the field the last click landed on (where typing goes)
        in_address_bar = False  # the browser's address bar has the keyboard
        now = self.s.clock.now()
        last = getattr(self, "_last_batch", None)
        if (last and last[0] == lines and now - last[1] < REPEAT_GUARD_S and last[2]
                and not MORE_THAN_ONCE.search(self.request or self.user_text)):
            # The model acted on a frame from before its last action showed: the same batch again,
            # seconds after it visibly worked, would buy a second item or submit twice.
            return {"ok": False, "error": f"already done a moment ago and it worked ({last[2][:160]}). "
                    "Not repeating it: look at the newest frame and do the next step."}
        cleared = await self._clear_blocker(lines)
        before = await self._snapshot()
        page_moved = False
        async with self.act_lock:
            for line in lines[:12]:
                self._last_found = None
                if page_moved and line.strip().lower().startswith("click"):
                    await asyncio.sleep(self.perf.scroll_settle_s)
                resolved, err = await self._resolve_line(line.strip())
                if err:
                    return {"ok": False, "done": done, "error": err}
                verb = resolved.split(" ", 1)[0].lower()
                nav = self._redundant_nav(resolved, verb)
                if nav:
                    return {"ok": False, "done": done, "error": nav}
                request = self.request or self.user_text
                from .click_guard import forbid_press

                why = forbid_press(resolved, request)
                if why:
                    return {"ok": False, "done": done, "error": why, "fatal": True}
                why_h = harness.check_act_line(
                    line.strip(),
                    resolved,
                    scope=getattr(self, "scope", None),
                    request=request,
                    target_label=self._last_found.label if verb == "click" and self._last_found else "",
                    unsaved=getattr(self, "unsaved", False),
                )
                if why_h:
                    return {"ok": False, "done": done, "error": why_h}
                if verb == "type" and in_address_bar and not looks_like_address(resolved):
                    if not WEB_SEARCH.search(request or ""):
                        return {"ok": False, "done": done, "error": "that is not a valid address (check spelling—"
                                "e.g. amazon.com needs a dot). Typed into the address bar it becomes a web search. "
                                "Use read() and click @\"Search\" or @\"search field\" on the page, then type there."}
                request = self.request or self.user_text
                if verb == "type" and not in_address_bar and not picking and field_at is None \
                        and self._focus_field is None:
                    from .click_target import match_message_field, wants_type_in_place

                    if wants_type_in_place(request):
                        els = await self.resolver._ax(fresh=True) if self.resolver.ax_query else None
                        m = match_message_field(request, els or []) if els else None
                        if m:
                            c, _s = m
                            f0 = self.resolver._found(c, "ax", self.s.clock.now(), 0.95, request)
                            self._focus_field = f0
                            field_at = f0
                            if not c.get("focused"):
                                pre = await self.s.live_act([f"click {f0.x} {f0.y}"])
                                if any("denied" in s or "error" in s for s in pre):
                                    return {"ok": False, "done": done, "error": pre[-1]}
                                editing = True
                        else:
                            return {
                                "ok": False,
                                "done": done,
                                "error": 'no message field found: click @"chat input" or @"message field" in the pane you '
                                'are using—not New Chat or the model menu—then type.',
                            }
                    else:
                        return {"ok": False, "done": done, "error": "no input focused: click @\"Search\" or the field "
                                "you mean first, then type. read() lists visible fields."}
                label = self._last_found.label if (verb == "click" and self._last_found) else ""
                why = policy.leaves_task(resolved, label, getattr(self, "unsaved", False), self.request or self.user_text)
                if why:
                    return {"ok": False, "done": done, "error": f"not done: {why}, and what you typed hasn't been "
                            "submitted yet. Finish and submit it first (or fix what the page says)."}
                if (verb == "click" and self._last_found is not None and self._last_found.role in ("AXButton", "AXLink")) or \
                        (verb == "press" and resolved.lower().split()[-1] in ("enter", "ctrl+enter", "cmd+enter")):
                    # A button or Enter after typing is how input gets submitted (whatever the button is
                    # called): what was typed is no longer at risk, and its field may be gone (a
                    # confirmation page), so it is no longer checked. The leave check above ran first.
                    self.unsaved, typed = False, []
                if verb == "click":
                    in_address_bar = self._last_found is not None and ADDRESS_BAR.search(self._last_found.label)
                elif verb == "press" and resolved.lower().split()[-1] in ("ctrl+l", "cmd+l", "alt+d", "f6"):
                    in_address_bar = True
                elif verb not in ("press", "type", "wait"):
                    in_address_bar = False
                if picking and verb == "press" and resolved.lower().split()[-1] in ("ctrl+a", "cmd+a"):
                    continue  # "select all" means nothing in an open list
                batch = [resolved]
                if picking and verb == "type":
                    batch.append("press enter")
                if verb == "type" and editing and not selected and not picking:
                    # Typing into a field Skyhand just clicked replaces what it held: a repeated
                    # batch must not turn "Ada" into "AdaAda".
                    batch.insert(0, "press cmd+a" if not IS_WINDOWS else "press ctrl+a")
                if verb == "type" and not in_address_bar:
                    self.unsaved = True
                    m_t = re.search(r'"(.*)"', resolved)
                    if m_t and field_at is not None:
                        typed.append((field_at, m_t.group(1).replace("\\n", "").strip()))
                if verb == "click":
                    editing = self._last_found is not None and self._last_found.role in TEXT_ROLES and not _is_pick_list(
                        self._last_found)
                    field_at = self._last_found
                    if field_at is not None and field_at.role in TEXT_ROLES:
                        self._focus_field = field_at
                    selected = False
                elif verb == "press" and resolved.lower().split()[-1] in ("ctrl+a", "cmd+a"):
                    selected = True
                elif verb == "type":
                    editing = False
                picking = verb == "click" and _is_pick_list(self._last_found)
                option = picking and option_aimed_at(line, self._last_found.label)
                if option:  # click @"Friday" landed on the Day dropdown: choose Friday in it
                    batch += [f'type "{option}"', "press enter"]
                    picking = False
                chose = option or (batch[-1] == "press enter" and verb == "type" and re.search(r'"(.*)"', resolved))
                dropdown = self._last_found if option else (dropdown if verb == "type" else self._last_found)
                out = await self.s.live_act(batch)
                status = out[-1] if out else "no result"
                if verb == "click" and self._last_found is not None:
                    miss = await self._verify_click(self._last_found, before)
                    if miss:
                        await asyncio.sleep(0.05)
                        self._last_found = None
                        resolved2, err2 = await self._resolve_line(line.strip())
                        out_retry = await self.s.live_act([resolved2] if not err2 and resolved2 else batch)
                        status_r = out_retry[-1] if out_retry else status
                        miss = await self._verify_click(self._last_found, before) if self._last_found else miss
                        if miss:
                            done.append(status_r)
                            return {"ok": False, "done": done, "error": miss}
                        status = status_r
                if chose and dropdown is not None:
                    want = option or re.search(r'"(.*)"', resolved).group(1)
                    shown = await self._value_at(dropdown)
                    if shown is not None and not _same_choice(want, shown) and \
                            policy.text_took(want, None, before, await self._snapshot()):
                        shown = None  # an autocomplete box: the entry became a chip or a row, not a value
                    if shown is not None and not _same_choice(want, shown):
                        done.append(status)
                        return {"ok": False, "done": done, "error": f"{dropdown.label} now shows {shown!r}, not {want!r}: "
                                "type the option exactly as the list writes it (read() lists the options where it can)."}
                    if shown is not None:
                        status += f" (now shows {shown!r})"
                done.append(status)
                self.acted.append(f"{line.strip()} -> {status}"[:200])
                self.last_act_t = self.s.clock.now()
                page_moved = verb == "scroll" or (
                    verb == "press" and any(k in resolved.lower() for k in ("pagedown", "pageup", "home", "end"))
                )
                if page_moved:
                    invalidate = getattr(self.s, "invalidate_elements", None)
                    if invalidate is not None:
                        invalidate()
                if "denied" in status or "error" in status or "skipped" in status or "busy" in status:
                    return {"ok": False, "done": done, "error": status}
        res = {"ok": True, "done": done}
        if res.get("ok"):
            harness.note_act(getattr(self, "scope", None))
            self._screen_text_cache = None
            self._spawn(self._prefetch_screen())
        if cleared:
            res["dismissed"] = cleared
        changed = await self._what_changed(before)
        if changed:
            res["changed"] = changed
            self._changes.append(changed)
        after = getattr(self, "_after", None)
        if after is not None and before is not None and _address(after) != _address(before):
            self.unsaved = False  # another page: nothing typed is waiting here any more
            self._focus_field = None
        if before is None or after is None or any("simulated" in d for d in done):
            typed = []  # nothing to check against (a preview, or a screen that can't be read)
        problems = policy.page_problems(before, after)
        if problems:  # the page answered with a problem: say it first, so it gets fixed, not repeated
            res.update(ok=False, error="The page says: " + " | ".join(problems))
        else:
            for f, text in typed:
                if not policy.text_took(text, await self._field_value(f), before, after):
                    res.update(ok=False, error=f"typed {text!r} into {f.label}, but it doesn't show there or anywhere "
                                               "on screen: the field may not have had the keyboard. Click it and type again.")
                    break
        worked = changed if changed and not changed.startswith("Nothing") else ""
        if worked and res.get("ok"):
            # The screen's text comes with the result: no extra turn spent calling read().
            screen_body = await self._screen_context(SCREEN_IN_RESULT)
            if screen_body:
                res["screen"] = screen_body
                request = self.request or self.user_text
                if (request and not self.failures.counts and not DOWNLOAD.search(request)
                        and confirmation(self.acted, screen_body, request)):
                    # The page confirms what was submitted: finish here, saving the model a turn.
                    fin = await self.tool_finish(summary="confirmed after the last action")
                    if fin.get("status") == "confirmed":
                        res["finished"] = ("Done and checked: the page confirms it. Tell the user in one short "
                                           "sentence; don't call finish.")
        self._last_batch = (list(lines), self.s.clock.now(), worked)
        return res

    async def _clear_blocker(self, lines: list[str]) -> str:
        """Close a pop-up that is in the way before acting, in milliseconds and with no model
        call: the privacy-friendly choice on a cookie banner, "No thanks" on a sign-up prompt."""
        query = getattr(self.resolver, "ax_query", None)
        if query is None or not hasattr(self.s, "live_act"):
            return ""
        try:
            els = await query()
        except Exception:
            return ""
        if not els:
            return ""
        screen = " ".join(str(e.get("title") or "") for e in els)
        b = blocker(els, screen, self.request or self.user_text)
        done = getattr(self, "_dismissed", set())
        if b is None or b["why"] in done or any(str(b.get("title")) in l for l in lines):
            return ""
        done.add(b["why"])
        self._dismissed = done
        x, y = int(b["x"] + b["w"] / 2), int(b["y"] + b["h"] / 2)
        async with self.act_lock:
            await self.s.live_act([f"click {x} {y}"])
        self.trace.append({"t": round(self.s.clock.now(), 3), "dismissed": b["why"]})
        await asyncio.sleep(self.perf.dismiss_settle_s)
        return f"Skyhand closed a {b['why']} first."

    async def _snapshot(self) -> set[str] | None:
        query = getattr(self.resolver, "ax_query", None)
        try:
            els = await query() if query is not None else None
        except Exception:
            return None
        if els is None:
            return None
        return {f"{e.get('role', '')} '{e.get('title') or e.get('label') or ''}'"
                + (f" = '{e['value']}'" if e.get("value") else "") for e in els}

    async def _what_changed(self, before: set[str] | None) -> str:
        """What the actions changed on screen, from an element list read after they took effect:
        "nothing changed" tells the model a move didn't work before it builds on it."""
        self._after = None
        if before is None or self.last_act_t is None:
            return ""
        # Element reads are cheap (milliseconds): poll them, answer as soon as something differs
        # (plus a beat for it to finish drawing), and give up after CHANGE_WAIT_S if nothing does.
        # Waiting for a new screenshot instead cost 0.3-0.8 s on every action.
        end = time.monotonic() + self.perf.change_wait_s
        after = await self._snapshot()
        poll = self.perf.change_poll_s
        while after is not None and after == before and time.monotonic() < end:
            await asyncio.sleep(poll)
            after = await self._snapshot()
        if after is not None and after != before:
            await asyncio.sleep(self.perf.change_wait_s)
            after = await self._snapshot() or after
        self._after = after
        if after is None:
            return ""
        new, gone = sorted(after - before), sorted(before - after)
        if not new and not gone:
            return ("Nothing on screen changed after these actions: if the screen already showed what you "
                    "wanted, move on; otherwise they didn't work, so try another way.")
        if len(new) + len(gone) > 14:
            return "The screen changed a lot (a new page or view)."
        parts = ([f"now shows {'; '.join(new[:8])}"] if new else []) + ([f"no longer shows {'; '.join(gone[:6])}"] if gone else [])
        return "The screen " + ", and ".join(parts) + "."

    async def tool_check(self, question: str = "") -> dict:
        if self.last_act_t is not None:
            # look at a frame taken after the last action
            await self.s.ring.wait_for(lambda f: f.t > self.last_act_t + 0.15, timeout=1.2)
        frame = self.s.ring.newest()
        if frame is None:
            return {"ok": False, "error": "no screen frame"}
        q = Question(name="check", kind="predicate", instructions=question or "Is the task done?")
        answers = await asyncio.wait_for(self.decider.decide([q], images=[frame]), 8)
        self.metrics.decisions += 1
        p = answers[0].probability if answers else None
        if p is None:
            return {"ok": False, "error": "no answer"}
        return {"ok": True, "answer": "yes" if p >= 0.5 else "no", "probability": round(p, 2)}

    def _format_elements(self, els: list[dict], extra: str = "") -> str:
        rows = sorted((e for e in els if e.get("w", 1) > 0 and e.get("h", 1) > 0),
                      key=lambda e: (round(e.get("y", 0) / 12), e.get("x", 0)))
        lines, seen = [], set()
        for e in rows:
            name = str(e.get("title") or e.get("label") or "").strip()
            value = str(e.get("value") or "").strip()
            text = f"{name}: {value}" if name and value and value != name else (name or value)
            if e.get("options"):
                text += f" (options: {', '.join(map(str, e['options']))})"
            if text and (text not in seen or e.get("role") != "AXStaticText"):
                seen.add(text)
                lines.append(text)
        for t in (extra or "").splitlines():
            t = t.strip()
            if t and t not in seen:
                seen.add(t)
                lines.append(t)
        return "\n".join(lines)

    async def _screen_context(self, max_chars: int) -> str:
        """Cached screen text for ask() / act results (avoids redundant UIA walks)."""
        now = self.s.clock.now()
        hit = getattr(self, "_screen_text_cache", None)
        if hit and now - hit[0] < self.perf.screen_cache_s:
            return hit[1][:max_chars]
        cached = getattr(self, "_screen_cache", None)
        if cached and now - cached[0] < self.perf.screen_cache_s:
            page_text = getattr(self.s, "page_text", None)
            extra = page_text() if callable(page_text) else ""
            out = self._format_elements(cached[1], extra)
        else:
            read = await self.tool_read(max_chars=max(max_chars, READ_MAX_CHARS))
            if not read.get("ok"):
                return ""
            out = read.get("text") or ""
        self._screen_text_cache = (now, out)
        return out[:max_chars]

    async def tool_read(self, max_chars: int = READ_MAX_CHARS) -> dict:
        """What the window says, exactly: element names and values in reading order."""
        query = self.resolver.ax_query
        cached = getattr(self, "_screen_cache", None)
        now = self.s.clock.now()
        if cached and now - cached[0] < self.perf.screen_cache_s:
            els = cached[1]
        else:
            els = await query() if query is not None else None
        page_text = getattr(getattr(self, "s", None), "page_text", None)
        extra = page_text() if callable(page_text) else ""
        if not els and not extra:
            return {"ok": False, "error": "this screen's text can't be read here; look at the frames"}
        els = els or []
        out = self._format_elements(els, extra)
        self.seen_text = (getattr(self, "seen_text", "") + "\n" + out)[-200_000:]
        self._screen_text_cache = (now, out)
        return {"ok": True, "text": out[:max_chars], "truncated": len(out) > max_chars}

    async def _preview_pointer(self, found: Found) -> None:
        """Skyhand's on-screen cursor glides to the target before the OS click lands."""
        frame = self.s.ring.newest()
        if frame is None or frame.display is None:
            return
        from ..act.mapping import Mapping

        try:
            gx, gy = Mapping.for_frame(frame).to_global(found.x, found.y)
        except Exception:
            return
        n = getattr(self.s, "_ui_action_id", 90_000) + 1
        self.s._ui_action_id = n
        emit = getattr(self.s, "_emit", None)
        if emit is None:
            return
        emit(
            {
                "kind": "action",
                "id": n,
                "verb": "click",
                "text": f'click @"{found.label}"',
                "gx": round(gx),
                "gy": round(gy),
                "live": True,
            }
        )
        emit({"kind": "action.done", "id": n})

    async def fast_command(self, text: str, *, continue_session: bool = False) -> dict | None:
        """AX/reflex click or keys without waiting on the live model (milliseconds when target is clear)."""
        if not self.may_act:
            return None
        if continue_session and self.request:
            self.begin_follow_up(text)
        else:
            self.begin(text)
        sc = shortcuts.plan(text, await self._current_address())
        if sc is not None and sc.app and not sc.then:
            from ..act import apps

            try:
                shown = await asyncio.to_thread(apps.launch, sc.app)
            except Exception as exc:
                return {"ok": False, "error": str(exc)[:160]}
            summ = f"Opened {shown}"
            self.outcome = {"status": "confirmed", "summary": summ}
            return {"ok": True, "summary": summ}
        if sc is not None and sc.app and sc.then:
            from ..act import apps

            try:
                shown = await asyncio.to_thread(apps.launch, sc.app)
            except Exception as exc:
                return {"ok": False, "error": str(exc)[:160]}
            res = await self.tool_act(sc.then)
            summ = sc.did or f"Opened {shown}"
            if res.get("ok"):
                self.outcome = {"status": "confirmed", "summary": summ}
                return {"ok": True, "summary": summ}
            return {"ok": False, "error": str(res.get("error") or "could not finish opening")}
        from .click_target import match_message_field, spoken_type_payload, wants_type_in_place

        if wants_type_in_place(text):
            payload = spoken_type_payload(text)
            els = await self._prefetch_screen()
            if payload and els:
                mf = match_message_field(text, els)
                if mf:
                    c, _ = mf
                    f = self.resolver._found(c, "ax", self.s.clock.now(), 0.95, text)
                    lines = []
                    if not c.get("focused"):
                        await self._preview_pointer(f)
                        lines.append(f"click {f.x} {f.y}")
                    lines.append(f'type "{payload.replace(chr(10), "\\n")}"')
                    async with self.act_lock:
                        out = await self.s.live_act(lines)
                    ok = out and not any(w in out[-1].lower() for w in ("denied", "error", "skipped", "busy"))
                    if ok:
                        summ = f'Typed "{payload[:40]}"'
                        self.outcome = {"status": "confirmed", "summary": summ}
                        return {"ok": True, "summary": summ}
                    return {"ok": False, "error": out[-1] if out else "type failed"}

        els = await self._prefetch_screen()
        address = next((str(e.get("value") or e.get("title") or "") for e in els or []
                        if ADDRESS_BAR.search(str(e.get("title") or e.get("label") or ""))
                        or str(e.get("title") or "").startswith("Page address")), "")
        r = reflex.match(text, els, address)
        if r is not None and r.lines:
            res = await self.tool_act(r.lines)
            if res.get("ok"):
                self.outcome = {"status": "confirmed", "summary": r.did}
                return {"ok": True, "summary": r.did}
            return {"ok": False, "error": str(res.get("error") or "could not act")}
        try:
            from ..desktop.quick import click_target
        except ImportError:
            click_target = None  # type: ignore
        if click_target is not None:
            name = click_target(text)
            if name:
                res = await self.tool_act([f'click @"{name}"'])
                if res.get("ok"):
                    summ = f"Clicked {name}"
                    self.outcome = {"status": "confirmed", "summary": summ}
                    return {"ok": True, "summary": summ}
                return {"ok": False, "error": str(res.get("error") or "click failed")}
        return None

    async def run_strategy(self, request: str, mode: str) -> bool:
        """Run the shortcut phase once (ACT_DONE or ACT_THEN_LIVE). True if the request is finished."""
        if mode not in ("act_done", "act_then_live"):
            return False
        did = await self._run_shortcut(request, allow_repeat=False)
        oc = self.outcome or {}
        if mode == "act_done" and oc.get("status") == "confirmed":
            return True
        if mode == "act_done" and did and "didn't work" not in did.lower():
            self.outcome = {"status": "confirmed", "summary": (did.split(".")[0] if did else "")}
            self.stop_driving("done directly")
            return True
        self._strategy_phase_done = request
        return False

    async def ask(self, request: str, *, skip_shortcut: bool = False, follow_up: bool = False) -> None:
        """Begin a typed request and send it with the screen's text, so the first turn can act
        at once instead of spending a round trip on read()."""
        if follow_up and self.request:
            self.begin_follow_up(request)
        else:
            self.begin(request)
        text = request
        if follow_up:
            text = ("[Follow-up on the same screen — read() what is visible, then act on this] "
                    + text)
        else:
            text = (
                "[New request — forget earlier tasks unless this message explicitly continues them. "
                "Do not repeat or recap what you already finished; work on this only.]\n"
                + text
            )
        did = ""
        if not skip_shortcut and not follow_up and getattr(self, "_strategy_phase_done", None) != request:
            did = await self._run_shortcut(request, allow_repeat=False)
        elif skip_shortcut:
            did = getattr(self, "_shortcut_opened_did", "") or ""
        if did:
            text += f"\n\n[Skyhand note] {did}"
            if getattr(self, "_nav_hint", None) and self._nav_hint.get("search_page"):
                text += (" Don't open the address bar or re-type the site's URL. read() already includes the "
                         "page; click named fields, then type.")
        oc = self.outcome or {}
        if oc.get("status") == "confirmed" and did:
            self.stop_driving("done directly")
            return
        self._spawn(self._prefetch_screen())
        try:
            body = await self._screen_context(SCREEN_IN_RESULT)
        except Exception:
            body = ""
        if body:
            text += f"\n\n[Screen text now, top to bottom]\n{body}"
        await self.backend.send_text(text)

    async def _run_shortcut(self, request: str, *, allow_repeat: bool = True) -> str:
        """Do a common request directly (shortcuts.py): open the address, then the one action it
        needs, with the usual checks. Returns what was done for the model, or "" to leave it all
        to the model."""
        sc = shortcuts.plan(request, await self._current_address())
        if sc is None:
            return ""
        if sc.app:
            from ..act import apps

            self._shortcut_busy = True
            try:
                try:
                    shown = await asyncio.to_thread(apps.launch, sc.app)
                except Exception:
                    return ""
                if sc.then:
                    res = await self.tool_act(sc.then)
                    if not res.get("ok"):
                        return f"Opened {shown}, but {res.get('error', 'the next step failed')}"
            finally:
                self._shortcut_busy = False
            summary = sc.did or f"Opened {shown}"
            self.outcome = {"status": "confirmed", "summary": summary}
            await self.s.emit("note", text=summary)
            self.stop_driving("done directly")
            return f"{summary}. That was the whole request: don't act, just tell the user in a few words."
        opener = getattr(self.s, "open_url", None)
        if opener is None:
            return ""
        prev = getattr(self, "_shortcut_opened_url", None)
        if not allow_repeat and prev and _same_search_url(prev, sc.url):
            return getattr(self, "_shortcut_opened_did", "") or sc.did
        if prev == sc.url or (prev and sc.url.split("?")[0] == prev.split("?")[0]):
            return getattr(self, "_shortcut_opened_did", "") or sc.did
        if prev and _search_query(prev) and _search_query(sc.url).startswith(_search_query(prev)):
            if not allow_repeat and len(_search_query(sc.url)) <= len(_search_query(prev)) + 2:
                return getattr(self, "_shortcut_opened_did", "") or sc.did
        from urllib.parse import urlparse

        base = sc.url.split("?")[0]
        prev_base = (prev or "").split("?")[0]
        already_home = prev and prev_base == base and urlparse(prev or sc.url).netloc == urlparse(sc.url).netloc
        t0 = self.s.clock.now()
        self._shortcut_busy = True
        try:
            try:
                if not already_home:
                    opened_at = self.s.clock.now()
                    await opener(sc.url)
                    await self.s.ring.wait_for(lambda f: f.t > opened_at, timeout=8)
                    await asyncio.sleep(0.15)
                elif sc.then:
                    await asyncio.sleep(0.2)
            except Exception:
                return ""  # the model does it the usual way

            host = urlparse(sc.url).netloc
            on_page_search = bool(sc.then) or "?" in sc.url or "/s?" in sc.url
            self._nav_hint = {"host": host, "search_page": on_page_search, "url": sc.url}
            self._shortcut_opened_url = sc.url
            self._shortcut_opened_did = sc.did
            self.acted.append(f"open {base} -> ok")
            if not already_home or sc.then:
                await self.s.emit("note", text=sc.did)
            pref = await self.tool_read(SCREEN_IN_RESULT)
            if pref.get("ok") and pref.get("text"):
                self.seen_text = (self.seen_text + "\n" + pref["text"])[:200_000]
            for line in sc.then:  # the page is still loading: its button appears within a few seconds
                end = self.s.clock.now() + 10.0
                while True:
                    res = await self._act([line])
                    err = str(res.get("error", ""))
                    if res.get("ok") or "could not find" not in err or self.s.clock.now() > end:
                        break
                    await asyncio.sleep(0.25)
                if not res.get("ok"):
                    return f"{sc.did}, but {line} didn't work ({err[:160]}). Carry on from the screen."
            self.trace.append({"t": round(self.s.clock.now(), 3), "shortcut": sc.url.split("?")[0],
                               "ms": round(1000 * (self.s.clock.now() - t0))})
            if not sc.complete:
                extra = ""
                if self._nav_hint and self._nav_hint.get("search_page"):
                    extra = " Do NOT press ctrl+l or type the site URL again; use controls on this page."
                return f"{sc.did}. Carry on from here to do the rest of the request.{extra}"
            if sc.then:
                # On-page search (click field, type, enter): results are visible; no model turn.
                if sc.complete and sc.then[-1] == "press enter" and (
                        'click @"' in sc.then[0] or sc.then[0].startswith("press ")):
                    self.outcome = {"status": "confirmed", "summary": sc.did}
                    self.stop_driving("done directly")
                    return f"{sc.did}. That was the whole request: don't act, just tell the user in a few words."
                fin = await self.tool_finish(summary=sc.did)
                if fin.get("status") != "confirmed":
                    return f"{sc.did} and clicked {sc.then[-1].split('@', 1)[-1]}, but it isn't confirmed on screen yet: check it."
                return f"{sc.did} and sent it; the page confirms it. Don't act: tell the user it's done in a few words."
            self.stop_driving("done directly")
            return f"{sc.did}. That was the whole request: don't act, just tell the user in a few words."
        finally:
            self._shortcut_busy = False

    def _maybe_reflex(self, text: str, final: bool) -> None:
        if not self.may_act or STOP_WORDS.search(text) or self._reflexed:
            return
        # Mid-task voice partials caused duplicate clicks; the model handles chained instructions.
        if self.driving and self.acted and not final:
            return
        if self.driving and len(self.acted) > 2:
            return
        if self._reflex_checking:  # one check at a time; the newest words are checked next
            self._reflex_next = (text, final or bool((getattr(self, "_reflex_next", None) or ("", False))[1]))
        else:
            self._reflex_checking = True  # now, not when the task starts: two quick calls must not both fire
            self._spawn(self._try_reflex(text, final))

    def new_utterance(self) -> None:
        """The user started saying something new: it may have its own reflex; read the screen now."""
        self.user_text = ""
        self._reflexed = False
        self._spawn(self._prefetch_screen())

    def heard(self, text: str, final: bool = False) -> None:
        """Words from the app's own speech recogniser, as they are said (the model gets the
        finished request typed, through ask). A reflex may act on them at once."""
        self.user_text = text
        self._maybe_reflex(text, final)

    def reflexed(self, text: str) -> str:
        """What a reflex already did for exactly these words ("" if none, or if more was said)."""
        rt = getattr(self, "_reflex_text", "") or ""
        na, nb = reflex._norm(text), reflex._norm(rt)
        same = na == nb or (na.startswith(nb) or nb.startswith(na)) if rt else False
        if self._reflexed and same:
            from . import shortcuts

            sc = shortcuts.plan(text)
            if sc is not None and (not sc.complete or sc.then):
                return ""  # opened or clicked once; the model must finish the request
            if sc is not None and sc.complete and na != nb:
                return ""  # stable words opened early; run() should open once on the full text
            return getattr(self, "_reflex_did", "")
        return ""

    def _spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    async def _try_reflex(self, text: str, final: bool) -> None:
        """Act the instant the words make a clear, harmless command (reflex.py): before the
        end-of-speech silence and before the model's answer."""
        self._reflex_checking = True
        try:
            els = []
            if reflex.needs_screen(text):  # only a click needs the names on screen
                cached = getattr(self, "_screen_cache", None)
                if cached and self.s.clock.now() - cached[0] < SCREEN_CACHE_S:
                    els = cached[1]  # read while the user was speaking
                else:
                    els = await self._prefetch_screen()
            address = next((str(e.get("value") or e.get("title") or "") for e in els or []
                            if ADDRESS_BAR.search(str(e.get("title") or e.get("label") or ""))
                            or str(e.get("title") or "").startswith("Page address")), "")
            r = reflex.match(text, els, address)
            if r is None or (not final and not r.early) or self._reflexed:
                return
            self._reflexed = True
        finally:
            self._reflex_checking = False
            nxt, self._reflex_next = getattr(self, "_reflex_next", None), None
            if nxt and not self._reflexed:  # words that arrived during this check
                self._spawn(self._try_reflex(*nxt))
        t0 = self.s.clock.now()
        if r.kind == "open":
            did = await self._run_shortcut(text)
            ok = bool(did)
        else:
            # Straight to the input: the words and (for a click) the element's place are known, so
            # no second read of the screen. Typed work in progress is never left by a reflex.
            lines = [f"click {r.point[0]} {r.point[1]}"] if r.point else r.lines
            if self.unsaved and any(policy.leaves_task(l, "", True, "") for l in r.lines):
                self._reflexed = False
                return
            self._shortcut_busy = True
            try:
                async with self.act_lock:
                    out = await self.s.live_act(lines)
            finally:
                self._shortcut_busy = False
            status = out[-1] if out else "no result"
            ok = not any(w in status for w in ("denied", "error", "skipped", "busy"))
            if ok:
                self.acted.append(f"{r.lines[0]} -> {status}"[:200])
                self.last_act_t = self.s.clock.now()
            did = r.did if ok else f"tried to {r.did} but it didn't work ({status[:120]})"
            await self.s.emit("note", text=did)
        self.trace.append({"t": round(t0, 3), "reflex": r.did, "ok": ok, "words": text[-80:],
                           "ms": round(1000 * (self.s.clock.now() - t0))})
        if ok:
            sc = r.shortcut
            finishes = r.kind != "open" or (sc is not None and sc.complete and not sc.then)
            if finishes:
                self._reflex_did, self._reflex_until, self._reflex_text = r.did, self.s.clock.now() + 2.0, text
            self._last_batch = (list(r.lines or []), self.s.clock.now(), r.did)
            if finishes:
                self.stop_driving("done by a reflex")
        try:
            await self.backend.send_text(
                f"[Skyhand note] Already did while speaking: {did}. Do not do or say it again for this same request. "
                "If the user adds a new unrelated task, switch to that only."
            )
        except Exception:
            pass

    async def _current_address(self) -> str:
        """The page address in front, when the screen lists one ("" otherwise)."""
        els = await self._prefetch_screen()
        return next((str(e.get("value") or e.get("title") or "") for e in els
                     if ADDRESS_BAR.search(str(e.get("title") or e.get("label") or ""))
                     or str(e.get("title") or "").startswith("Page address")), "")

    async def _verify_click(self, found: Found, before: set[str] | None) -> str:
        """Return an error if the click likely missed (screen unchanged and no target under point)."""
        import asyncio

        from .click_guard import hit_at_point

        query = getattr(self.resolver, "ax_query", None)
        if query is None:
            return ""
        via = (found.via or "").lower()
        if via == "ax" or via.startswith("ax"):
            wait_s = self.perf.verify_ax_click_s
        elif "grounder" in via:
            wait_s = self.perf.verify_grounder_click_s
        else:
            wait_s = self.perf.verify_grounder_click_s or self.perf.verify_click_sleep_s
        if wait_s > 0:
            await asyncio.sleep(wait_s)
        try:
            try:
                els = await query(fresh=True) or []
            except TypeError:
                els = await query() or []
        except Exception:
            return ""
        if els and hit_at_point(els, found.x, found.y, found.label):
            return ""
        after = await self._snapshot()
        if before is not None and after is not None and after != before:
            return ""
        if not els:
            return ""
        return (f"click missed {found.label!r}: read() and try click @\"…\" with the exact on-screen name.")

    async def _prefetch_screen(self) -> list:
        query = getattr(self.resolver, "ax_query", None)
        if query is None:
            return []
        t = self.s.clock.now()
        try:
            els = await query() or []
        except Exception:
            return []
        self._screen_cache = (t, els)
        self._screen_text_cache = None
        return els

    async def _voice_shortcut(self, request: str) -> None:
        did = await self._run_shortcut(request)
        if did:
            await self.backend.send_text(f"[Skyhand note] {did}")

    def _redundant_nav(self, resolved: str, verb: str) -> str:
        """Block ctrl+l and re-typing a site Skyhand already opened via shortcut."""
        hint = getattr(self, "_nav_hint", None)
        if not hint:
            return ""
        low = resolved.lower()
        if verb == "press" and any(k in low for k in ("ctrl+l", "cmd+l", "alt+d", "f6")):
            return ("Skyhand already opened the browser to the right page; don't use the address bar. "
                    "read() the screen and click elements on the page.")
        if verb == "type":
            m = re.search(r'"([^"]+)"', resolved)
            if not m:
                return ""
            t = m.group(1).lower().strip()
            if hint.get("search_page") and not looks_like_address(resolved):
                return ""
            host = hint.get("host", "")
            if host and host.split(":")[0] in t and looks_like_address(resolved):
                return f"already on {host}; don't type that URL again—use what's on screen."
            if host and "amazon" in host and "amazon" in t.replace(" ", "") and "." in t:
                return "already on Amazon; use the page search box or filters, not the address bar."
        return ""

    def begin(self, request: str) -> None:
        """A new request: what finish checks against, and the state it compares with."""
        self.request = request
        self.seen_text = ""
        self.outcome = None
        self.acted = []
        self._focus_field = None
        self._nav_hint = None
        self._downloads_before = {d: _listing(d) for d in getattr(self.s, "download_dirs", [])}
        self._dismissed = set()
        self.failures = policy.FailureLog()
        self.unsaved = False  # text typed and not yet submitted: don't leave or discard it
        self.driving, self.drive_steps, self.drive_stopped = bool(request.strip()), 0, ""
        self.finish_rejections = 0
        self._drive_t0 = self.s.clock.now()
        self._turn_ended = False
        self._changes = []
        self._reflexed = self._reflex_checking = False
        self._reflex_until = 0.0
        self._reflex_did = ""
        self._reflex_text = ""
        self._last_batch = None
        self._strategy_phase_done = None
        self._follow_addendum = None
        self.scope = harness.build_scope(request, follow_up=False)
        self._screen_text_cache = None
        self._spawn(self._prefetch_screen())

    def begin_follow_up(self, addendum: str, *, raw: str = "") -> None:
        """More instructions for the same on-screen task: keep actions and the original goal."""
        if not self.request:
            self.begin(addendum)
            return
        piece = (raw or addendum).strip()
        if piece.startswith("["):
            m = re.search(r"User now:\s*(.+?)(?:\n|$)", piece, re.I)
            if m:
                piece = m.group(1).strip()
            else:
                piece = piece[:240]
        if piece and len(piece) < 900:
            self.request = (self.request + "\nAlso: " + piece)[:2000]
        self.outcome = None
        self.finish_rejections = 0
        self.failures.in_a_row = 0
        self.driving = True
        self.drive_stopped = ""
        self._turn_ended = False
        self._drive_t0 = self.s.clock.now()
        self._last_instruction_t = self.s.clock.now()
        self._follow_addendum = addendum
        self.acted = self.acted[-ACTED_KEEP:]
        self.seen_text = self.seen_text[-80_000:]
        self._reflexed = False
        self._reflex_until = 0.0
        self.scope = harness.build_scope(self.request, follow_up=True)

    def stop_driving(self, why: str) -> None:
        if self.driving:
            self.driving = False
            self.drive_stopped = why
            self.trace.append({"t": round(self.s.clock.now(), 3), "drive_stopped": why})

    async def _drive(self) -> None:
        """Keep a request going until it is confirmed done, the model asks the user something, the
        user takes over, or the step/time budget runs out. Each nudge restates the request and
        the progress, so a long task survives the session forgetting its first turns."""
        while not self.closed:
            await asyncio.sleep(self.perf.drive_poll_s)
            if not self.driving or self.tasks or not self._turn_ended:
                continue
            now = self.s.clock.now()
            quiet_need = self.perf.drive_quiet_s + (0.35 if self.drive_steps > 12 else 0.0)
            if now - max(self._last_event_t, self.last_tool_t) < quiet_need:
                continue
            if now - self._last_instruction_t < self.perf.drive_after_instruction_s:
                continue
            if self.outcome and self.outcome["status"] == "confirmed":
                self.stop_driving(f"finish: {self.outcome['status']}")
                continue
            if self.finish_rejections >= MAX_FINISH_REJECTIONS:
                # Pushing on could redo something done once already (an order, a booking).
                self.stop_driving("the finish check disagreed twice")
                await self.s.emit("note", text="I may have finished, but I couldn't confirm it. Please check the screen.")
                continue
            if self.drive_steps >= DRIVE_MAX_STEPS or now - self._drive_t0 > DRIVE_MAX_S:
                self.stop_driving("step or time budget used up")
                await self.s.emit("note", text="Stopped: this request took too many steps. Tell me if I should go on.")
                continue
            self.drive_steps += 1
            self._turn_ended = False
            await self.backend.send_text(self.next_step_text())

    def next_step_text(self) -> str:
        done = "; ".join(self.acted[-5:]) or "nothing yet"
        changed = " ".join(self._changes[-2:])
        problem = ""
        if self.outcome and self.outcome["status"] == "not_done":
            problem = f" The last finish check said not done: {'; '.join(self.outcome.get('problems') or [])}."
        extra = ""
        if getattr(self, "_follow_addendum", None):
            extra = f" Latest user instruction: {str(self._follow_addendum)[-400:]}"
        return (
            f"[Skyhand] Keep going with the request: \"{self.request[-700:]}\". Last actions: {done}."
            + (f" {changed}" if changed else "")
            + problem
            + extra
            + " Do not repeat finished steps or recap old work. Look at the newest frame and make the next move now. "
            "When the request is fully done call finish; if you truly need the user, ask them a question."
        )

    async def tool_finish(self, summary: str = "", answer: str = "") -> dict:
        """Independent of the model's claim: values must be on screen, a download must exist,
        and a separate check must see the request done on the screen and in its text."""
        request = self.request or self.user_text
        problems: list[str] = []
        downloaded: list[str] = []  # a download shows nothing on screen: the file is the evidence
        fresh = await self.tool_read(max_chars=200_000)
        screen = self.seen_text + "\n" + (fresh.get("text", "") if fresh.get("ok") else "")
        missing = [v for v in values(answer + " " + summary) if not on_screen(v, request) and not on_screen(v, screen)]
        if missing:
            problems.append(f"not seen in the screen's text: {', '.join(missing[:5])} (read() it, don't guess)")
        if DOWNLOAD.search(request) and getattr(self.s, "download_dirs", None):
            def arrived() -> tuple[list[str], list[str]]:
                fresh_files = [f for d, before in self._downloads_before.items() for f in _listing(d) - before]
                return [f for f in fresh_files if not f.endswith(PARTIAL)], [f for f in fresh_files if f.endswith(PARTIAL)]

            # A download that was just clicked takes a moment to start, and a big one to finish.
            end = time.monotonic() + 3.0
            new, partial = arrived()
            while not new and (time.monotonic() < end or (partial and time.monotonic() < end + 12.0)):
                await asyncio.sleep(0.25)
                new, partial = arrived()
            if not new:
                problems.append("no new downloaded file has appeared")
            else:
                downloaded = new
        p = None
        evidence = ""
        if downloaded and not problems:
            summary = f"{summary} (downloaded: {', '.join(sorted(downloaded)[:3])})".strip()
        elif not problems and not getattr(self, "failures", policy.FailureLog()).counts and \
                confirmation(self.acted, fresh.get("text") or "", request):
            # (Only on a clean run: after a failed step, something may have been left out that a
            # confirmation doesn't show, like a note. Then the judge reviews the whole record.)
            # A submit, then a success message whose numbers all match what was entered: confirmed
            # without a model call (~1 s saved, and no false "not done" on a plain confirmation).
            p = 1.0
            summary = f"{summary} (confirmed by the page's own confirmation)".strip()
        elif not problems and self.decider is not None:
            if self.last_act_t is not None:  # judge a screenshot taken after the last action, not before it
                await self.s.ring.wait_for(lambda f: f.t > self.last_act_t + 0.3, timeout=1.5)
            # With the screen's text at hand the judge reads it: a screenshot added made it doubt
            # plain confirmations (0.3 against 0.85 for the same evidence) and costs time.
            frame = None if (fresh.get("text") or "").strip() else self.s.ring.newest()
            q = Question(name="step_done", kind="predicate",
                         instructions="Was the request completed? Use the latest screenshot, the screen text and the "
                                      "list of actions carried out as evidence.")
            acted = "\n".join(self.acted[-30:]) or "(none)"
            # The model's own claim stays out: the check sees only the request, the actions and the screen.
            text = (f"Request: {request}"
                    + f"\nActions Skyhand actually carried out, in order (with the values they produced):\n{acted}"
                    + "\nJudge from the final screen together with these actions: fields filled earlier may no longer be "
                      "visible after a submit."
                    + (f"\nWhat the screen showed earlier (to check the choice the request asks for):\n"
                       f"{chr(10).join(l for l in self.seen_text.splitlines() if VALUE.search(l))[-1500:]}"
                       if CHOOSING.search(request) else "")
                    + f"\nScreen text (accessibility):\n{(fresh.get('text') or '')[:3000]}")
            evidence = text
            try:
                answers = await asyncio.wait_for(self.decider.decide([q], text=text, images=[frame] if frame else []), 10)
                p = answers[0].probability if answers else None
                self.metrics.decisions += 1
            except Exception:
                p = None
            if p is not None and p < FINISH_THRESHOLD:
                problems.append("the screen does not show the request complete yet")
        if problems:
            status = "not_done" if p is not None or any("download" in x or "not seen" in x for x in problems) else "unverified"
        else:
            status = "confirmed" if p is not None or self.decider is None or downloaded else "unverified"
        if status == "confirmed":
            harness.note_confirmed(getattr(self, "scope", None))
        if status == "not_done":
            self.finish_rejections = getattr(self, "finish_rejections", 0) + 1
        self.outcome = {"status": status, "summary": summary, "answer": answer, "problems": problems, "p": p,
                        "evidence": evidence[:2500]}
        self.trace.append({"t": round(self.s.clock.now(), 3), "finish": self.outcome})
        res = {"ok": True, "status": status, "why": "; ".join(problems)}
        if status == "confirmed" and answer.strip():
            await self.s.emit("say", text=answer.strip()[:300])  # the user sees the checked answer itself
            res["next"] = "Confirmed. Tell the user the answer in a few words."
        if status == "not_done" and self.finish_rejections > MAX_FINISH_REJECTIONS:
            # Checked enough times: more calls only repeat the same verdict and cost seconds each.
            res["next"] = ("Stop calling finish: it has been checked enough. Tell the user, in one or two sentences, "
                           "what you did and that Skyhand could not confirm all of it on screen.")
        elif status != "confirmed":
            res["next"] = ("It is NOT done: do not tell the user it is. Fix what is wrong and call finish again, or "
                           "tell the user plainly what is still not done or not confirmed." if status == "not_done" else
                           "Skyhand could not confirm it: tell the user it may be done but is unconfirmed.")
        return res

    async def _field_value(self, found) -> str | None:
        """The value of whatever element is under this point now (a text field's text)."""
        query = getattr(self.resolver, "ax_query", None)
        try:
            els = await query() if query is not None else None
        except Exception:
            return None
        hits = [e for e in els or [] if e.get("x", 0) <= found.x <= e.get("x", 0) + e.get("w", 0)
                and e.get("y", 0) <= found.y <= e.get("y", 0) + e.get("h", 0) and e.get("role") != "AXStaticText"]
        if not hits:
            return None
        return str(min(hits, key=lambda e: e.get("w", 0) * e.get("h", 0)).get("value") or "")

    async def _value_at(self, found) -> str | None:
        """What the element under this point shows now (a dropdown's chosen option)."""
        query = getattr(self.resolver, "ax_query", None)
        try:
            els = await query() if query is not None else None
        except Exception:
            return None
        for e in els or []:
            if e.get("x", 0) <= found.x <= e.get("x", 0) + e.get("w", 0) and \
                    e.get("y", 0) <= found.y <= e.get("y", 0) + e.get("h", 0) and (
                        e.get("role") in DROPDOWN_ROLES or (e.get("role") == "AXComboBox" and e.get("options"))):
                return str(e.get("value") or "")
        return None

    async def tool_say(self, text: str = "") -> dict:
        await self.s.emit("say", text=text[:300])
        return {"ok": True}

    async def tool_task(self, op: str = "status", text: str = "") -> dict:
        s = self.s
        if op == "delegate":
            if not text.strip():
                return {"ok": False, "error": "delegate needs text"}
            try:
                t = await s.start(text)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            watcher = asyncio.create_task(self._watch_delegate(t["task_id"]))
            self.tasks.add(watcher)
            watcher.add_done_callback(self.tasks.discard)
            return {"ok": True, "task_id": t["task_id"], "state": t["state"], "note": "the planner is working; you will get a note when it ends"}
        if op == "add":
            t = s.tasks.add(text)
            await s.publish_tasks()
            return {"ok": True, "task_id": t.id}
        if op == "stop":
            await s.stop()
            return {"ok": True}
        return {"ok": True, "tasks": [s.describe(t) for t in s.tasks.list()][-8:]}

    async def _watch_delegate(self, task_id: int) -> None:
        job = self.s.job
        if job is not None:
            await asyncio.gather(job, return_exceptions=True)
        d = self.s.describe(self.s.tasks.get(task_id))
        note = (d.get("notes") or [""])[-1]
        await self.backend.send_text(f"[Skyhand note] Delegated task #{task_id} ended ({d['state']}): {note}"[:500])

    # ----------------------------------------------------------------- report
    def summary(self) -> dict[str, Any]:
        m = self.metrics
        mins = max(1e-6, (self.s.clock.now() - m.started_t) / 60)
        return {
            "provider": self.backend.name,
            "frames_sent": m.frames_sent,
            "frames_per_min": round(m.frames_sent / mins, 1),
            "crops_sent": m.crops_sent,
            "audio_s": round(m.audio_s, 1),
            "tool_calls": len(m.tool_calls),
            "usage": json.loads(json.dumps(m.usage.__dict__)),
            "cost_usd": round(m.usage.cost(self.backend.model), 5),
            "resolver": dict(self.resolver.stats),
            "decisions": m.decisions,
            "interrupts": m.interrupts,
            "errors": m.errors[-5:],
        }
