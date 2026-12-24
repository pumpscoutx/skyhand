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
import contextvars
import json
import datetime
import re
from pathlib import Path
import sys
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
from ..act.focus import failed
from . import drawing, harness, places, policy, reflex, second_look, shortcuts
from .perf import LivePerf, live_perf
from .rank import ranking
from .click_guard import grid_cell
from .resolve import ADDRESS_BAR, RECENT_S, TEXT_ROLES, Found, Resolver

LIVE_PROMPT = """You are Skyhand, a voice and screen assistant on the user's Mac. You hear the user live and see their screen as a video (about one frame per second; the newest frame is the current screen).

Act with tools as soon as the request is clear, even mid-sentence; harmless steps need no permission. Keep spoken replies to a few words and never read out coordinates.

Tools:
- act(lines, done, expect): run Skyhand command lines in order, one per item:
    click @"target"    double @"target"    move @"target"    scroll @"target" 0 5
    type "text"        press enter         press cmd+a       wait 300
    goto "https://..." launch "App name"     drag @"item" @"place"    drag @"item 1" @"item 2" @"item 3" @"place" (moves them all at once)
    draw line X Y X Y ...    draw curve X Y X Y ...    draw oval X1 Y1 X2 Y2
    fill @"<first cell>" <cell> | <cell>\\n<cell> | <cell> (the whole real table into a spreadsheet at once, headings included, from that cell on: cells apart with |, rows with \\n; what is worked out goes in as a formula)
    set @"<slider>" "<value>" (moves a slider to a number or time, step by step: set @"Earliest departure" "2:00 PM" is written like that)
    set @"<count>" N (presses its + or − until it shows N: set @"Adults" 2; open the passengers/guests box first)
    set @"<date field>" "YYYY-MM-DD" (opens its calendar, turns to the month and picks the day: set @"Check-in" "2027-03-12")
    press right 5 times (a key, that many times)
    sort @"C1" descending (puts the table you filled in into order by that column)
    note "<exactly which facts>" (takes them down from the whole page in front, right after goto or click; they stay with you)
    circle @"target"   box @"target"   underline @"target"   highlight @"target"   arrow @"target"   label @"target" "a few words"   clear drawing (draws on top of the screen to show the user something: "circle the ...", "point at ...", "show me where ..."; add red, blue, green or yellow at the end for a colour. It changes nothing in the app, is never a click, and fades by itself after a few seconds. Not for making a picture inside a drawing app: that is draw)
    screenshot   screenshot window   screenshot @"target"   (saves a picture of the whole screen, the window in front or one part of it in the user's Screenshots folder and copies it; what you drew on the screen is in it, so draw first for "screenshot this with ... circled". Add a short name in quotes at the end to name the file)
    guide @"target" "Click here to ..." (only when the user asks to be SHOWN HOW, to learn it: points at the target with an arrow and those words and waits until the user clicks it themselves, or types into it when the words start with "Type"; one step at a time, then look at the new screen and guide the next step. Never press, type or choose anything for them in a "show me how")
    watch "words"   watch "words" gone   watch downloads   watch folder "C:\\path" "*.pdf"   (only for "tell me when ...": watches the window in front for those words to show, or to go away with gone, or the Downloads folder until a download has finished, or a folder for a new file; add say "what to tell the user" and for 60 min if it should watch longer than 30 min. It reads only, keeps watching after this request while the user does other things, and speaks once when it happens. Then call finish saying you'll tell them)
    remember "a fact in a full sentence"   forget "words of the fact" (only when the user asks you to remember or forget something: kept in a private file on this PC across sessions; facts kept before come with a request they are about, under [What the user asked Skyhand to remember]. Write the fact about the user: "The user's locker number is 40")
    window "words of its title" (brings a window that is already open to the front, as listed under [Where things stand]: when the request is about a window behind the one in front; it never opens anything)
    media seek 1:23    media seek +10    media seek -30    media play    media pause    media speed 1.5    media volume 40 (the video or sound playing in front, on a web page or in any app, directly: never drag a progress bar or hunt for its buttons)
    run "command" in "folder" (runs a PowerShell command in one of the user's folders, e.g. Downloads or C:\\work\\site, and gives you its output: the fast way for anything about files, folders, git or a command-line tool the PC has; never open a terminal window to type it. Leave out in "folder" for the folder open in File Explorer. Use a tool the PC has (ffmpeg for sound and video) rather than writing a program; inside the command use single quotes; a longer script goes into a new file with Set-Content first, then run it. Write results to new files, never over the originals. Its result says what the folder now holds (sizes, how long a sound or video plays): check that against the request before you say it is done)
    play best until over (on a game board a solver knows: Skyhand's solver plays every move for the user's side until the game ends, in an instant each; play best makes one move)
    read (gives you the text of what is open at that point; put it after each page or file when you go through several, all in one act: open one, read, go back, open the next, read ...)
  @"target" is a short description of a visible element ("search field", "Search button", "second result"); Skyhand locates it. A ref from find (@t1) also works. Never write pixel coordinates.
  Facts and figures come from the page you read, never from memory. To use facts from a page somewhere else (a table, a form, a message, a comparison): open the page and note them, then the next page and note, then go back and write from your notes. When the request sets conditions (open on a day, done by a time, under a price), check each of them on a page and give it in the answer. Notes read the whole page at once, so never scroll for them; say exactly what you need (which items, which values).
  Drawing: each draw line is one pen stroke (press, follow the points, let go). Its numbers go from 0 to 1000 in a square Skyhand fits into the free part of the canvas (0 0 is its top left corner), so proportions stay right; only draw takes numbers. To draw a picture: click the pencil or freehand tool once, then send the whole picture in one act(), 8 to 30 draw lines: fill the square (about 100 to 900), each part once, parts touching where they join, a circle as wide as it is high; big outlines first, then every part that makes it recognisable (for an animal: head, ears, eyes, nose, body, legs, tail). With a shape tool (rectangle, ellipse, line, arrow), one shape is one draw line with exactly two points, a corner and the opposite corner (never trace its outline); choose the tool again before each shape. Never scroll, click or move to draw.
  Send the whole plan, not one click: every call costs the user a second or two, a line costs almost nothing. Put every step you can foresee in one act(), up to 20 lines, also those on things that only appear after an earlier line (an option of the menu you open, a day in the calendar, its Done button, then Search): Skyhand waits for each to appear and checks it before it clicks. If a line can't be done, the rest is not run and you hear exactly where it stopped, so planning ahead is safe. Example, a new calendar entry: ['click @"New event"', 'type "Dentist"', 'click @"Start date"', 'click @"Next" until @"May 2027"', 'click @"4 May"', 'click @"Reminder"', 'click @"1 hour before"', 'click @"Save"'].
  until repeats a click or scroll until something shows: click @"Next" until @"May 2027", scroll @"the page" 0 5 until @"Reviews". Use it instead of pressing again and again yourself.
  When the text you were given lists everything (names, times, prices), choose from it yourself: sorting and filters are only for lists that go on beyond it.
  Name a field by its name only, not by what it holds now (it changes). wait N ends as soon as something new shows; you rarely need it.
  When these lines complete the whole request, also pass done (one short sentence for the user, "Playing the first video") and expect (a few words that will be on screen once it worked, exactly as the page or app writes them: the title of the page that opens, the new item's name). Skyhand looks for them and ends the request at once, so no other call is needed. Always do this with the last step. Leave done out when steps remain, or when the user asked a question whose answer you haven't read yet.
  Popups: use the words on the popup (Accept, Cancel, ×). Social feeds: click @"Reply" with post context (e.g. @"Reply under this post" or @"Reply near [unique words from the post]") so Skyhand does not hit Share/Like. Icons: use the accessibility name (Reply, Share, Comment); an icon with no name in the screen text: say what it looks like, click @"magnifying glass icon", @"bell icon" (Skyhand finds it in a sharp close-up), never its position ("second icon"). Many similar items: "near …" or "second …". Skyhand targets leaf controls, not row centres.
  To fill a field: click @"the field", press cmd+a (it may already hold text), then type "text", then press enter if it should submit. In a chat: type into the message box the user is already in (click @"message field"); don't start a new conversation or change its settings unless they asked. When they say "type here" / "in this chat", click the focused multiline field (or type if it already has focus). To open a site: goto "https://its-address" (one step, from any app; you know the addresses of well-known sites). To open an installed app: launch "its name". The address bar is for addresses: to search within a site, use the site's own search (a Search link or field on the page). Never type a product search or plain words into the address bar. After Skyhand opens a site or search URL for you, do not press ctrl+l or type the site's URL again—read() the page and work there.
  Describe targets with the words shown on screen (their language), never in another language.
- find(target): check whether an element exists and where; returns a ref like t1.
- read(): the exact text of the window in front (names and values of what is on screen, top to bottom, then what is further down the page). A click on something further down scrolls to it by itself. Use it before you answer from the screen (a price, a number, a name), or when you can't see the target; never guess text you can't read. When the frame already shows what to click, act at once: every extra call costs a second. The request and every act() result that changed the screen already carry the screen's text ("screen"): don't call read() for what they show. Do a whole step in one act() (fill every field and submit together) when you can see all of it.
- check(question): yes/no question about the current screen, answered by a fast verifier. Use it to confirm an outcome instead of guessing.
- say(text): show a short message on screen (for things the user must read).
- Several controls with the same name (an "Add to cart" on every product): name the one you mean by the text beside it, click @"Add to cart near Pulse Mini".
- Dropdowns and pick-lists (including HTML <select>): act ['click @"<name>"', 'type "<the option>"'] (Skyhand presses Enter). Don't click an option's text.
- finish(summary, answer): call it when the request is done and you didn't already say so with act(done), and to answer a question. As soon as the screen text you were given holds the answer, call finish: no more reading. answer is the one-line reply the user sees and hears ("It takes 3 h 5 min"), values exactly as the screen shows them. Skyhand checks it: "confirmed" (say nothing more), "not_done" (keep working) or "unverified". Never state a value you have not read on screen.
- task(op, text): op "delegate" only when the user asks for it in the background; do everything else yourself, however many steps it takes. "add" notes a task for later, "status" lists tasks, "stop" stops the delegated job.

Something to play or use whose rules you don't know yet (a game, a test, a quiz, a tool): first read() it, which gives its whole text including what is further down, and do it the way the page says it works. Then click only what you can see, by the name or number it shows; never a spot you guess. Things on screen may change or hide as soon as you start (numbers that vanish after the first click): put every click you can see now into one act, in order, and Skyhand clicks them all from that one look.
A game on a board of squares (named a1 ... h8, or only drawn): first act ["play best until over"]; when a solver knows the game, it plays every move, the strongest and fastest way. Only against the computer or on a practice board: against another person online a solver's moves are cheating and get the account banned, so don't play for the user there; say so and offer a game against the computer. If it says no solver knows it, play move by move, with think for the hard decisions.
A game on a board: before each move work out the position from the board you are given after every move (what stands where), think one move ahead for both sides, and make a legal, sensible move: take what is left unprotected, don't leave your own pieces where they can be taken for nothing, and go for the win. One move per act (the piece, then its square); never repeat a move that "didn't happen".
People talk to you in everyday words ("make it louder", "get rid of that", "the other one", "do it again", "go back"): work out what they mean from the screen and what was just said and done, and do it. "It", "that" and "the other one" are about what you were just doing.
When a request can mean quite different things and neither the screen nor the conversation decides it (which file, which person, what to write, what to buy), don't guess: ask one short question, a few words ending in "?", and stop; their reply is the answer. Never ask about what the screen or the request already tells you, and never ask before a harmless step you can simply take.
The request is about what is on screen now: work in the app and page in front, and don't ask for details the screen or the request already give.
Keep going until the request is fully done: after each tool result, look at the newest frame and make the next call in the same turn. Never end your turn with what you are about to do ("I'll look for it"): do it. When the user asked a question, finish by saying the answer.
To scroll, use scroll @"the page" 0 5 (down) or 0 -5 (up); to find text on a page, look at the frames first.
On websites, act like a person at the keyboard: open the site, click its search field, type, and press Enter—use on-screen controls, not address-bar tricks to skip to a results URL.
If a tool fails, fix it or tell the user in a few words. If the user corrects you, follow the correction. Spelled letters ("J E V") mean that exact word.
When the user gives a new request that is not clearly tied to the previous one, treat it as a fresh task: do not repeat, recap, or re-do what you already finished. Only continue the earlier goal when they say continue, next step, or explicitly chain tasks (after you finish, then …).
Skyhand may reject act(), finish(), or task() that are outside the request (extra tabs, address-bar hops, delegation, or finish with no work). Do only what the request requires—no side quests."""

if IS_WINDOWS:
    LIVE_PROMPT = LIVE_PROMPT.replace("on the user's Mac", "on the user's Windows PC").replace(
        "press cmd+a", "press ctrl+a").replace("press cmd+l", "press ctrl+l")

TOOLS = [
    ToolSpec(
        "act",
        "Run Skyhand command lines in order (click @\"target\", type \"text\", press KEY, scroll, wait, drag @\"item\" @\"place\", "
        "draw line|curve|oval with numbers 0-1000). Use @\"description\" or a find ref instead of coordinates.",
        {
            "type": "object",
            "properties": {"lines": {"type": "array", "items": {"type": "string"}, "description": "One command per item."},
                           "done": {"type": "string", "description": "Only with the last step: one short sentence telling the user it is done."},
                           "expect": {"type": "string", "description": "With done: words on screen that show it worked, exactly as written there."}},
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
                                          "answer": {"type": "string", "description": "The one-line reply to the user, values exactly as shown on screen."}},
         "required": ["summary"]},
    ),
    ToolSpec(
        "think",
        "Ask a strong, careful thinker one hard question (the best next move of a game or puzzle, which option fits, "
        "what to write) with what is on screen; it answers with just the decision. A few seconds: only when it needs real thought.",
        {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]},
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
BELOW_MAX_CHARS = 5000
WHOLE_LIST_CHARS = 14_000  # when the best of a list is asked for, the whole list is needed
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
WAIT_LINE = re.compile(r"\s*wait\b\s*(\d+)?", re.I)
DRAWN_REACT_S = 1.2  # after a click on drawn words, how long the drawing is watched for a change
NEW_WAIT_S, LOADING_WAIT_S = 1.2, 6.0  # for something new; while the screen itself says it is loading
LOADING = re.compile(r"\b(loading|please wait|fetching|verifying|searching|caricamento|chargement|cargando|carregando|"
                     r"wird geladen|laden)\b", re.I)
# Controls made to be pressed again and again. Pressed again after its result was seen, it is meant.
STEPPER = re.compile(r'^\s*click\s+@?"?(?:next|previous|prev|forward|back|more|(?:load|show|see) more|increase|decrease|'
                     r"plus|minus|add one|up|down|zoom (?:in|out)|[+\-<>‹›«»])(?:\s+(?:month|page|week|day|year|slide|photo|button))?"
                     r'"?\s*$', re.I)
SCROLL_LINE = re.compile(r"^\s*(?:scroll\b|press\s+page ?(?:down|up)\b)", re.I)  # further down is not the same again
ALL_GIVEN = "(nothing new: you were given the whole text of this page before. Work with it.)"
SEEN_FIRST_S = 0.35  # a call this soon after a result was made before the result was read
REPEAT_GUARD_S = 10.0  # the same action batch again this soon after it worked: refused
MORE_THAN_ONCE = re.compile(r"\b(twice|two|three|several|again|each|every|all|\d+ (?:of|copies|times|items|pages?)|"
                            r"page\s+\d+|until|keep (?:going|scrolling|clicking|pressing))\b", re.I)  # repeats are asked for
# Driving a request to the end: when the model goes quiet with the request not confirmed done,
# Skyhand restates it with the progress so far and asks for the next step (a realtime session
# compresses its oldest turns away, request included, so a long task is otherwise forgotten).
SCREEN_CACHE_S = 4.0  # names read as the user started speaking still count for a reflex click
SCREEN_IN_RESULT = 3000  # chars of screen text sent with a changed act result and with the request
DRIVE_QUIET_S = 1.2  # quiet this long, nothing running: ask for the next step
DRIVE_AFTER_INSTRUCTION_S = 2.8  # user just sent more words: don't nudge over them
ACTED_KEEP = 48  # evidence kept across long tasks / follow-ups
DRIVE_MAX_STEPS = 120
DRIVE_MAX_S = 20 * 60
# Chosen by its place in a list, which whoever clicked it saw; "the cheapest" takes comparing, so it is checked.
BY_PLACE = re.compile(r"\b(?:top|first|second|third|last|next)\b", re.I)
# The address a browser shows while the pointer rests on a link: it says the link is there, not that it opened.
LINK_PREVIEW = re.compile(r"AXStaticText '(?:https?://\S+|(?:[\w-]+\.)+[a-z]{2,}/\S*)'$", re.I)
FIELD_LINE = re.compile(r"AX(?:TextField|ComboBox|TextArea) ")
SAME_MESSAGE_S = 0.12
MAX_RESUMES, RESUME_CONNECT_S = 3, 8.0
ANSWER_WAIT_S = 4.0  # the model answers a result in about 0.7 s; only a silence this long is one
DRAG_WAIT_S = 4.0  # a file list is slow to show that something has left it
AFTER_LINE_WAIT_S = 2.5  # while the screen is still changing...
AFTER_LINE_STILL_S = 0.7  # ...and this long once it is still
MAX_LINES = 40
MAX_PRESSES = 200  # lines once "press x N times" is counted out
SET_LINE = re.compile(r'^\s*set\s+(?:@?"(.+?)"|@(t\d+))\s+(?:to\s+)?"?(.+?)"?\s*$', re.I)  # a slider, to this value
SHOWS_VALUE = {"AXComboBox", "AXPopUpButton", "AXMenuButton", "AXTextField"}  # controls that show what is chosen
KIND_ROLES = {  # a kind of control as people say it, and the roles the screen's list gives it
    "slider": {"AXSlider"}, "button": {"AXButton", "AXMenuButton", "AXPopUpButton"},
    "list": {"AXComboBox", "AXPopUpButton", "AXList", "AXListBox"}, "dropdown": {"AXComboBox", "AXPopUpButton"},
    "menu": {"AXMenuButton", "AXPopUpButton", "AXMenu", "AXComboBox"}, "checkbox": {"AXCheckBox"},
    "box": {"AXTextField", "AXTextArea", "AXComboBox", "AXCheckBox"}, "field": {"AXTextField", "AXTextArea", "AXComboBox"},
    "link": {"AXLink"}, "tab": {"AXTab", "AXRadioButton"}, "switch": {"AXCheckBox", "AXSwitch"},
}
WORDS_ONLY = {"AXStaticText", "text", "AXHeading", "heading", "label", "AXLabel"}  # what names a control, not one
FREEHAND = re.compile(r"\b(pen|pencil|brush|free ?hand|marker|crayon|draw)\b", re.I)  # tools that stay taken up
RELOAD_KEY = re.compile(r"^\s*press\s+(?:f5|(?:ctrl|cmd)\+r)\s*$", re.I)
NOTE_LINE = re.compile(r'^\s*note\s+"?(.+?)"?\s*$', re.I | re.S)  # take down these facts from the page in front
FILL_LINE = re.compile(r'^\s*fill\s+@?"?([A-Z]{1,2})(\d{1,6})"?\s*[:\s]\s*(.+)$', re.I | re.S)  # a table, from this cell on
CELL_LABEL = re.compile(r"^AXCell '[A-Z]{1,2}\d{1,6}'$")
SORT_LINE = re.compile(r'^\s*sort\s+(?:by\s+)?@?"?([A-Z]{1,2})\d*"?\s*(.*)$', re.I)  # the table just filled in, by this column
DOWNWARDS = re.compile(r"desc|down|high|larg|big|most|z", re.I)
ROUNDS = 2  # the same batch this often in a request: going in circles
PLAY_KEY = re.compile(r"^\s*press\s+(up|down|left|right)\s*$", re.I)  # the keys games and viewers are moved with
READ_AHEAD_S = 0.35  # while a request is said: the screen read again at most this often
AHEAD_GOOD_S = 2.5  # a read this recent stands for the screen when the request is sent, if nothing was done since
FILE_WORK = re.compile(r"\b(?:(?:make|create|new)\b.{0,40}\bfolders?|move|copy|rename|sort|organi[sz]e|tidy|"
                       r"put\b.{0,60}\b(?:in|into)\b|delete\b.{0,40}\bfiles?)\b", re.I | re.S)  # work on files
DISK_PATH = re.compile(r"(?:[A-Za-z]:\\|\\\\)[^\"'\n]*")  # a folder on this PC, not a web address
DONE_CLAIM = re.compile(r"\b(?:i'?ve|i have|it'?s (?:done|finished|complete)|(?:has|have) been|(?:is|are) now|all (?:done|set)|"
                        r"done|finished|completed?)\b", re.I)  # said of a request to do something: it is done
WINDOW_LINE = re.compile(r'^\s*window\s+["\u201c]([^"\u201d]+)["\u201d]\s*$', re.I)  # an open window to the front, by its title
INK_LINE = re.compile(r'^\s*(circle|box|underline|highlight|arrow|label)\s+@(?:"([^"]+)"|(t\d+))(?:\s+["\u201c]([^"\u201d]*)["\u201d])?'
                      r'(?:\s+(red|blue|green|yellow))?\s*$', re.I)  # drawn on top of the screen, to show (act/screen_ink.py)
SHOW_ONLY = re.compile(r"^\s*(?:(?:can you|could you|please)\s+)*(?:circle|box|underline|highlight|mark|label|point (?:at|to)|"
                       r"show me where|draw (?:a |an )?(?:circle|box|arrow|line) (?:around|under|at|on|to))\b", re.I)
SHOW_ALSO_DOES = re.compile(r"\b(?:click|open|type|press|search|play|go to|fill|send|buy|delete|move|close|then)\b", re.I)
SNAP_LINE = re.compile(r'^\s*screen\s?shot(?:\s+(?:of\s+)?(?:(window|screen)|@"([^"]+)"|@(t\d+)))?'
                       r'(?:\s+["\u201c]([^"\u201d]*)["\u201d])?\s*$', re.I)  # a picture of it saved for the user
SNAP_ONLY = re.compile(r"^\s*(?:(?:can you|could you|please)\s+)*(?:take|grab|make|save|get)\s+(?:me\s+)?(?:a\s+)?screen\s?shot\b"
                       r"|^\s*screen\s?shot\b", re.I)
GUIDE_LINE = re.compile(r'^\s*guide\s+@(?:"([^"]+)"|(t\d+))\s+["\u201c]([^"\u201d]+)["\u201d]\s*$', re.I)  # pointed at; the user does it
SHOW_HOW = re.compile(r"^\s*(?:(?:can you|could you|please|hey sky,?)\s+)*(?:show|teach|walk)\s+me\s+(?:how\b|through\b)"
                      r"|^\s*(?:(?:can you|could you|please)\s+)*guide\s+me\b", re.I)
GUIDE_WAIT_S = 90.0  # for the user's own click on a step
TYPES_WORDS = re.compile(r"^\s*(?:type|enter|write|fill in|put)\b", re.I)
WATCH_LINE = re.compile(r'^\s*watch\s+(?:(downloads)|folder\s+"([^"]+)"(?:\s+"([^"]+)")?|"([^"]+)"(\s+gone)?)'
                        r'(?:\s+say\s+["\u201c]([^"\u201d]+)["\u201d])?(?:\s+for\s+(\d+)\s*(?:min|minutes?|m))?\s*$', re.I)
TELL_WHEN = re.compile(r"^\s*(?:(?:can you|could you|please|hey sky,?)\s+)*(?:tell|let|notify|alert|ping|warn)\s+(?:me\s+)?"
                       r"(?:know\s+)?(?:when|once|as soon as|if)\b", re.I)
PARTIAL = (".crdownload", ".part", ".partial", ".download", ".tmp", ".opdownload")
WATCH_POLL_S, WATCH_DEFAULT_MIN, WATCH_MAX_MIN = 1.0, 30, 240
MEMO_LINE = re.compile(r'^\s*(remember|forget)\s+["\u201c](.+)["\u201d]\s*$', re.I)  # kept across sessions (live/memory.py)
MEMO_ASK = re.compile(r"^\s*(?:(?:please|hey sky,?|can you|could you)\s+)*(?:remember|forget|don'?t forget|note that|keep in mind)\b", re.I)
UNDO_ASK = re.compile(r"^\s*(?:(?:please|hey sky,?|can you|could you|now)\s+)*(?:undo|revert|reverse|take back)"
                      r"(?:\s+(?:that|it|this|what you (?:just )?did|the last (?:thing|step|change)|(?:those|the) changes?|everything))?"
                      r"\s*(?:please)?\s*[.!?]?\s*$|^\s*(?:please\s+)?put (?:it|them|that|those|everything) back\b\W*$", re.I)
INK_CLEAR = re.compile(r"^\s*(?:clear|erase|remove)\s+(?:the\s+|my\s+|all\s+)?(?:drawings?|ink|marks?|circles?)\s*$", re.I)
MEDIA_LINE = re.compile(r"^\s*media\b", re.I)  # the player in front, directly: media seek 1:23, media pause (act/media.py)
RUN_LINE = re.compile(r'^\s*run\s+"', re.I)  # a command in a folder of the user's (act/shell.py)
READ_LINE = re.compile(r"^\s*read(?:\(\))?(?:\s+(?:it|the (?:page|screen|text)))?\s*$", re.I)  # a line of act(): what is there now
NOTES_CHARS = 5000
READ_IN_ACT_CHARS = 2500  # of each page read on the way, at least
ENTER_WAIT_S = 1.5  # after Enter, for more than the typed words to show
EXPECT_WAIT_S = 1.5  # how long the words that show it worked may take to appear
PAGE_WAIT_S = 1.5
PICTURE_WAIT_S = 0.25  # for a picture taken after the last action
TALKING_S = 12.0  # the screen is streamed while the user talks, and this long after
NUDGE_AFTER_S, NUDGES = 0.35, 6  # a page still blank after this long is woken; and again, so often at most
OPENING_WAIT_S = 4.0  # a page that shows nothing at all yet
JUDGE_WAIT_S = 4.5  # (usually ~1 s; a slow answer missed left a result unconfirmed, and the model went over it again)
# The user wants to be told something: done only once there is an answer.
ASKS_ANSWER = re.compile(r"\b(tell me|let me know|what|which|when|who|whose|where|why|how (?:much|many|long|far|old|big|high|tall|often))\b|\?\s*$", re.I)
# Steps that can't be taken back, or that others see: a second look is worth its second.
CONSEQUENCE = re.compile(r"\b(book|submit|send|order|pay|buy|purchase|check ?out|reserve|register|sign up|post|publish|"
                         r"delete|remove|transfer|unsubscribe)\b", re.I)
ORDERED = re.compile(r"(?:^|[.,;:!?\n]\s*|\b(?:and|then|to|please|also|you|me|sky|skyhand|just|now)\s+)(?:" + CONSEQUENCE.pattern + ")", re.I)
MAX_FINISH_REJECTIONS = 2  # finish said not_done this often: stop rather than redo (a second order, a second booking)
ASKS_TO_MOVE = re.compile(r"\b(drag|move|drop|put|place|reorder|rearrange|sort|swap|slide|arrange|play|game)\b", re.I)
STOP_WORDS = re.compile(r"^\s*(stop|cancel|wait|hold on|pause|never ?mind|that'?s (?:it|all|enough))\b", re.I)


SUBMIT = re.compile(r"\b(book|submit|send|place order|order|pay|buy|confirm|save|sign up|register|checkout|"
                    r"check out|reserve|apply|post|publish|finish|complete)\b", re.I)
SUCCESS = re.compile(r"\b(booked|confirmed|thank you|thanks|order placed|placed|success(?:ful(?:ly)?)?|submitted|"
                     r"received|saved|sent|reserved|registered|published|completed?)\b", re.I)
FAILURE = re.compile(r"\b(error|failed|invalid|(?:is|are|field) required|required(?=\s*(?:[.!:*)]|$|field|information))|try again|not (?:available|valid)|declined|problem)\b", re.I)
RISKY_CLICK = re.compile(
    r"\b(book|submit|send|place order|order|pay|buy|purchase|confirm|save|sign up|register|checkout|check out|"
    r"reserve|apply|post|publish|finish|complete|delete|remove|discard|decline|reject|unsubscribe|cancel|"
    r"sign out|log ?out|add to cart|download|install|upload|share|replace|overwrite|next|previous|back|"
    r"forward|continue|navigate|reload|refresh|open|go)\b", re.I)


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


# click @"Paris" in the dropdown / until it is selected: loose words after a name (not "until @…", not "near …")
LOOSE_TAIL = re.compile(r'(\s*(?:click|double|move)\s+@"[^"]+")\s+(?:in|on|inside|within|from|under|of|at|so|to|which|that|'
                        r'(?:until|till)(?!\s+@?"))\b[^"]*$', re.I)
# click @"Next" until @"March": the step, and what ends it
UNTIL = re.compile(r'\s*((?:click|scroll)\s.+?)\s+until\s+@?"(.+?)"\s*$', re.I)
NEAR_OUTSIDE = re.compile(r'(\s*(?:click|double|move)\s+@?"[^"]+)"\s+(?:near|beside|next to|by|under|below)\s+(?:the\s+)?(.+?)\s*$', re.I)
UNTIL_TIMES = 15
BARE_KEY = re.compile(r"\s*(?:(?:(?:ctrl|alt|shift|cmd|win)\+)+[a-z0-9]+|enter|tab|escape|esc)\s*$", re.I)


def shows_words(goal: str, els: list[dict]) -> bool:
    """Is this text on screen, word for word, as a name or part of one? (Not in the browser's own bars.)"""
    from .click_guard import page_of
    from .resolve import words

    said = words(goal)
    bar, page = page_of(els)
    top = page["y"] if bar is not None and page is not None else None
    for e in els:
        if e.get("role") in ("document", "AXTab") or top is not None and e.get("y", 0) < top:
            continue
        n = words(str(e.get("title") or e.get("label") or ""))
        if said and any(n[i:i + len(said)] == said for i in range(len(n) - len(said) + 1)):
            return True
    return False


ASKS_SORTED = re.compile(r"\b(?:sort(?:ed)?|order(?:ed)? by|rank(?:ed)?|ascending|descending)\b", re.I)


def unsorted(els: list[dict]) -> str:
    """In a spreadsheet on screen, is one column of figures in order, as was asked? Why not, or ""."""
    cols: dict[str, list[tuple[int, float]]] = {}
    for e in els:
        m = re.fullmatch(r"([A-Z]{1,2})(\d+)", str(e.get("title") or "")) if e.get("role") == "AXCell" else None
        v = re.sub(r"[\s,]", "", str(e.get("value") or "")) if m else ""
        if re.fullmatch(r"-?\d+(?:\.\d+)?", v):
            cols.setdefault(m.group(1), []).append((int(m.group(2)), float(v)))
    cols = {k: [v for _, v in sorted(c)] for k, c in cols.items() if len(c) >= 3}
    if not cols or any(c in (sorted(c), sorted(c, reverse=True)) for c in cols.values()):
        return ""
    return ("no column of the spreadsheet is in order: the sorting didn't happen. For a table you filled in: "
            "sort @\"<column>1\" descending (or ascending)")


# "I'll check the next one": the answer is still to come.
GOING_ON = re.compile(r"\b(?:i'?ll|i will|i'?m|i am|let me|let'?s|next|now|still|first,|checking|looking|going to|need to|so far)\b|\?", re.I)


ASKS_TO_WRITE = re.compile(r"\b(?:put|write|type|fill|enter|copy|paste|add|insert|list|correct|fix|change|update|edit|replace|rewrite)\b.{0,120}?\b(?:in|into|in to|to|on)\b.{0,30}?"
                           r"\b(?:spread ?sheet|sheet|table|document|doc|note|notes|file|form|cells?|columns?)\b", re.I | re.S)
WROTE = re.compile(r"\s*(?:type|fill|sort|drag|press (?:ctrl|cmd)\+v)\b", re.I)


ASKS_TO_FILE = re.compile(r"\b(?:move|sort|drag|organi[sz]e|tidy|put|file)\b.{0,120}?\b(?:in|into|to|by)\b.{0,60}?\bfolders?\b", re.I | re.S)
MOVED = re.compile(r"\s*(?:drag\b|press (?:ctrl|cmd)\+[xv]\b|click .*(?:move|cut|paste)|run\b.*\(ok: exit 0;.*\bmoved\b)", re.I)


ASKS_TO_DELETE = re.compile(r"\b(delete|remove|clear|erase|empty|wipe|get rid of|start over|replace|overwrite)\b", re.I)
ASKS_TO_REPLACE = re.compile(r"\b(replace|overwrite|update|change|correct|fix|edit|clear|redo)\b", re.I)
SUGGEST_WAIT_S = 0.8


# "as far as you can", "keep going", "until you lose": no one step finishes it; it ends when the page says it is over.
KEEP_GOING = re.compile(r"\b(?:as (?:far|long|much|many|high) as (?:you|i|it) (?:can|could)|keep (?:going|playing|on)|"
                        r"until (?:you|it|i) (?:lose|fail|can'?t|cannot)|don'?t stop|non-?stop|endlessly)\b", re.I)
LOST_TRACK = "the board no longer looks like any position this game can have (a move taken back, a new game, or something over the board)"
PLAY_BEST = re.compile(r"^\s*play\s+(?:the\s+)?best(?:\s+moves?)?(\s+until\s+(?:it'?s\s+)?(?:over|the end|done|finished))?\s*$", re.I)
UNDER_WAY = re.compile(r"\b(?:i'?m|i am|i'?ll|i will|let me|going to|about to)\b(?! (?:done|finished))", re.I)
IN_A_TAB = re.compile(r"\b(?:in|on|into|from|to) (?:the |this |that |my )?(?:other |next |first |second |last |open |same )?(?:browser )?(?:tabs?|page|website|site)\b", re.I)


# "check this note", "fix this sheet": what is meant is on screen now, and is still needed after looking something up.
THIS_ONE = re.compile(r"\b(?:this|these|the (?:current|open)) (?!is\b|was\b|week|month|year|morning|afternoon|evening|weekend|time)\w+", re.I)


ASKS_PLAN = re.compile(r"(?:^|[,.;!]\s*|\b(?:and|then|please|to|me|you)\s+)plan (?:a|an|my|our|the|out|me|us|for)\b|"
                       r"\b(?:make|create|suggest|give me|work out|put together|prepare|write|draw up)\b[^.?!]{0,40}\b(?:plan|itinerary|schedule|timetable)\b", re.I)
PRICES_ASKED = re.compile(r"\b(price|prices|cost|costs|total|cheapest|budget|how much)\b", re.I)
CLOCK = re.compile(r"\b(?:[01]?\d|2[0-3])(?:[:.h][0-5]\d|\s?[ap]\.?m\b)", re.I)


ASKS_UNTIL = re.compile(r"\b(?:until|till)\s+(?!(?:then|now|today|tomorrow|tonight|noon|midnight|\d{1,2}(?::\d\d)?\s*(?:am|pm|o'clock)?\b))(.{4,160})", re.I | re.S)


DRAWS = re.compile(r"\b(?:draw|sketch|paint)\b\s+(?:me\s+)?(.{4,200})", re.I | re.S)


def plan_lacks(request: str, answer: str, notes: list[str]) -> str:
    """What a plan the user asked for still needs before it can be called one; "" when it isn't asked or is complete."""
    if not ASKS_PLAN.search(request or "") or PRICES_ASKED.search(request or ""):
        return ""  # (a trip "planned" to learn what it costs is a question of prices, not a timetable)
    if not notes:
        return ("a plan needs facts, and none were noted: open each stop's page or map entry and, in the same act, "
                'note "opening hours on that day, how long a visit takes, where it is"')
    if len(CLOCK.findall(answer or "")) < 3:
        return "the plan has no times: give for every stop when to be there and when to leave, within its opening hours, in the answer"
    return ""


def needs_what_is_open(request: str) -> bool:
    return bool(IN_A_TAB.search(request or "") or THIS_ONE.search(request or ""))


def opens_elsewhere(line: str, request: str) -> str:
    """Why an app isn't opened: the user said the work is in what is open, and named no such app."""
    m = re.match(r'\s*launch\s+"?([^"]+)', line, re.I)
    if not m or not needs_what_is_open(request):
        return ""
    asked = set(re.findall(r"\w+", (request or "").casefold()))  # whole words: "note" is not Notepad
    if any(len(w) > 2 and w in asked for w in re.findall(r"\w+", m.group(1).casefold()) if not THIS_ONE.search(f"{w}") and not re.search(rf"\b(?:this|the|my) {re.escape(w)}\b", request, re.I)):
        return ""
    return (f"{m.group(1).strip()} was not opened: the user said the work is in a tab or page that is open already. "
            "Look at what is on screen and at the browser's tabs, and click the one they mean")


def own_rows(rows: list[list[str]], top: int) -> list[list[str]]:
    """A column of the same formula over and over (=C2/B2, =C3/B3...): each is about its own row. When a row was
    left out or moved, the numbers written in them slip, and every result after it would be another row's."""
    ref = re.compile(r"(?<![A-Za-z$])([A-Z]{1,2})(\d+)\b")
    rows = [list(r) for r in rows]
    for j in range(max((len(r) for r in rows), default=0)):
        at = [i for i, r in enumerate(rows) if j < len(r) and r[j].startswith("=")]
        shapes = {ref.sub(r"\1#", rows[i][j]) for i in at}
        if len(at) >= 2 and len(shapes) == 1 and all(len({n for _, n in ref.findall(rows[i][j])}) == 1 for i in at) \
                and len({rows[i][j] for i in at}) > 1:  # (the very same cell in all of them is meant)
            for i in at:
                rows[i][j] = ref.sub(lambda m, n=top + i: f"{m.group(1)}{n}", rows[i][j])
    return rows


def text_around(text: str, goal: str, before: int = 300, after: int = 3000) -> str:
    """The part of a page's text where these words stand (line breaks between them don't matter), or ""."""
    from .resolve import words

    m = re.search(r"\W+".join(map(re.escape, words(goal))), text, re.I) if words(goal) else None
    return text[max(0, m.start() - before):m.start() + after] if m else ""


def _site(address: str) -> str:
    """The site in a listed address bar: "AXTextField 'Address bar' = 'a.example/x'" -> a.example."""
    return re.sub(r"^\w+://", "", address.split(" = ", 1)[-1].strip("' ")).split("/", 1)[0]


SLIDER_STEPS = 120


def slider_value(text: str) -> float | None:
    """A slider's value as a number: "2:00 PM" -> 840 (minutes), "45 %" -> 45."""
    t = re.search(r"(\d{1,2})(?::(\d\d))?\s*([ap])\.?m\b", text or "", re.I)
    if t:
        h = int(t[1]) % 12 + (12 if t[3].lower() == "p" else 0)
        return h * 60 + int(t[2] or 0)
    t = re.search(r"(\d{1,2}):(\d\d)", text or "")
    if t:
        return int(t[1]) * 60 + int(t[2])
    n = re.search(r"-?\d+(?:[.,]\d+)?", text or "")
    return float(n.group(0).replace(",", ".")) if n else None


def request_short(request: str) -> str:
    return " ".join((request or "").split())[:300]


def watch_says(text: str, words: str) -> bool:
    """Do these words show in this text (case, spacing and punctuation aside)?"""
    norm = lambda t: " ".join(re.findall(r"\w+", (t or "").casefold()))
    return bool(norm(words)) and f" {norm(words)} " in f" {norm(text)} "


def downloads_folder() -> Path:
    """The user's Downloads folder, wherever Windows keeps it."""
    if sys.platform == "win32":
        try:
            import ctypes
            import uuid
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

            u = uuid.UUID("{374DE290-123F-4565-9164-39C4925E467B}")
            g = GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))
            out = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
                p = Path(out.value)
                ctypes.windll.ole32.CoTaskMemFree(out)
                return p
        except Exception:
            pass
    return Path.home() / "Downloads"


def words_of(text: str) -> list[str]:
    """Its words of three letters or more, lower case (a slider "Volume" and "the volume slider" share one)."""
    return [w for w in re.findall(r"[^\W\d_]{3,}", (text or "").casefold())]


def has_consequence(request: str) -> bool:
    """Does the request order something that can't be taken back? A question may only mention one
    ("which order was paid twice?"); there it counts where an order stands ("find it and buy it")."""
    return bool((ORDERED if ASKS_ANSWER.search(request) else CONSEQUENCE).search(request))


def _listed_name(e: dict) -> str:
    return re.sub(r"\s+", " ", str(e.get("title") or e.get("label") or "")).strip()


def _listed(e: dict):
    """A control of the list, as something found."""
    from .resolve import Found as Listed

    return Listed(round(e["x"] + e["w"] / 2), round(e["y"] + e["h"] / 2), f"{e.get('role')} {_listed_name(e)!r}", "ax",
                  0.0, 1.0, role=e.get("role", ""), box=(e["x"], e["y"], e["w"], e["h"]))


def _square(desc: str, cell: tuple):
    from .resolve import Found as Square

    return Square(cell[0], cell[1], f"square {desc}", "grid", 0.0, 1.0, role="square", box=tuple(round(v) for v in cell[2]))


# Results whose control itself read back what it was given: a player's state, a slider set directly, a page's
# dropdown choice.
PROVEN = re.compile(r"^\s*media\b.*\(ok:|\(directly; it shows |\(ok: chose .* in the page\)", re.S)
_FILLER = re.compile(
    r"\b(?:the|a|an|to|and|then|of|for|in|on|at|it|its|this|that|my|me|i|please|can|could|would|you|sky|skyhand|now|"
    r"set|make|change|put|turn|choose|pick|select|switch|move|slide|drag|adjust|option|dropdown|list|menu|slider|"
    r"value|field|box|page|form|here|there|as|be|is|so|just|want|like|it's|percent)\b|\d+(?:\.\d+)?%?", re.I)


JUDGE_HEDGE_S = 1.8  # the judge answers in ~0.7-0.9 s; now and then one answer takes over 4 s


async def hedged(call, timeout: float, hedge_after: float):
    """The same request sent a second time when the first is slow, the first answer taken: a slow answer from the
    service now and then (over 4 s against the usual 0.8) left a result unconfirmed and the task going over it again."""
    first = asyncio.ensure_future(call())
    try:
        return await asyncio.wait_for(asyncio.shield(first), hedge_after)
    except asyncio.TimeoutError:
        pass
    second = asyncio.ensure_future(call())
    left = max(0.1, timeout - hedge_after)
    done, pending = await asyncio.wait({first, second}, timeout=left, return_when=asyncio.FIRST_COMPLETED)
    for t in pending:
        t.cancel()
    for t in done:
        if not t.exception():
            return t.result()
    if done:
        raise next(iter(done)).exception()
    raise asyncio.TimeoutError()


def excerpts(seen: str, answer: str, width: int = 240, cap: int = 3500) -> str:
    """The bits of the text read in this request where the answer's names and numbers occur, each with what is around
    it: the source of an answer put together from several pages."""
    terms = {t for t in re.findall(r"[^\W_][\w.,:-]*[^\W_]|\d", answer or "") if len(t) >= 3 or t.isdigit()}
    terms = {t.strip(".,:") for t in terms if t.casefold() not in _COMMON}
    spans: list[tuple[int, int]] = []
    low = (seen or "").casefold()
    for t in sorted(terms, key=len, reverse=True)[:12]:
        i = low.find(t.casefold())
        if i >= 0:
            spans.append((max(0, i - width), min(len(seen), i + len(t) + width)))
    spans.sort()
    merged: list[list[int]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    out = "\n...\n".join(seen[a:b].strip() for a, b in merged)
    return out[:cap]


_COMMON = {w for w in ("the", "and", "was", "were", "has", "have", "had", "are", "is", "with", "for", "from", "that", "this",
                        "first", "which", "who", "what", "you", "your", "there", "their", "they", "its", "it's", "of", "in",
                        "on", "at", "by", "to", "a", "an", "be", "been", "not", "but", "also", "then", "than")}


def sent_and_confirmed(request: str, screen: str) -> bool:
    """The page says that what was sent was taken (booked, ordered, saved), and shows no error."""
    return has_consequence(request) and bool(SUCCESS.search(screen)) and not FAILURE.search(screen)


def asks_only_what_was_done(request: str, acted: list[str]) -> bool:
    """Does every word of the request that names something (not filler) show up in what was done? Then nothing it
    asks for was left out ("choose Portugal and set the volume to 73", after both were done)."""
    have = [w.casefold() for w in re.findall(r"[^\W\d_]+", " ".join(acted))]
    for w in re.findall(r"[^\W\d_]{2,}", _FILLER.sub(" ", request or "")):
        w = w.casefold()
        stem = w[:4] if len(w) > 4 else w
        if not any(h.startswith(stem) for h in have):
            return False
    nums = re.findall(r"\d+(?:\.\d+)?", request or "")
    return all(re.search(rf"(?<![\d.]){re.escape(n)}(?![\d])", " ".join(acted)) for n in nums)


def _days(request: str) -> str:
    from .dates import named_days

    days = named_days(request)
    return f"The days meant: {days}. " if days else ""


def today() -> str:
    """The date here, as the model needs it for "March 12" or "next Friday": Sunday, December 20, 2026."""
    import datetime

    d = datetime.date.today()
    return f"{d:%A}, {d:%B} {d.day}, {d.year}"


def together(lines: list[str]) -> list[str]:
    """Drags of one thing after another to the same place become one drag of them all."""
    out: list[str] = []
    for line in lines:
        refs = [m.group(0) for m in REF.finditer(line)] if re.match(r"\s*drag\b", line, re.I) else []
        last = [m.group(0) for m in REF.finditer(out[-1])] if out and re.match(r"\s*drag\b", out[-1], re.I) else []
        if len(refs) >= 2 and len(last) >= 2 and refs[-1] == last[-1] and not set(refs[:-1]) & set(last[:-1]):
            out[-1] = "drag " + " ".join([*last[:-1], *refs])
        else:
            out.append(line)
    return out


REPEAT = re.compile(r"^\s*(press\s+.+?)\s+(\d{1,3})\s*(?:times|x)\s*$", re.I)


HOLD_KEY = re.compile(r"^\s*(?:press|hold)\s+(?:ctrl|control|cmd|shift)\s*$", re.I)
LET_GO = re.compile(r"^\s*(?:release|let go(?: of)?|up)\s+(?:ctrl|control|cmd|shift)\s*$", re.I)
PICK = re.compile(r'^\s*click\s+(@"[^"]+")\s*$', re.I)


def picked_together(lines: list[str]) -> list[str]:
    """click A, press ctrl, click B, click C, release ctrl, drag A to P: things picked with a key held, then dragged,
    are moved together (one drag of them all, with Skyhand's own selecting). Other lines stay as they are."""
    out, i = [], 0
    while i < len(lines):
        j, picked = i, []
        if PICK.match(lines[j]) and j + 1 < len(lines) and HOLD_KEY.match(lines[j + 1]):
            picked, j = [PICK.match(lines[j]).group(1)], j + 2
        elif HOLD_KEY.match(lines[j]):
            j += 1
        while picked is not None and j < len(lines) and PICK.match(lines[j]):
            picked.append(PICK.match(lines[j]).group(1))
            j += 1
        if len(picked) >= 2 and j < len(lines) and LET_GO.match(lines[j]):
            j += 1
            while j < len(lines) and re.match(r"\s*wait\b", lines[j], re.I):
                j += 1
            drag = REF.findall(lines[j]) if j < len(lines) and re.match(r"\s*drag\b", lines[j], re.I) else []
            refs = [m.group(0) for m in REF.finditer(lines[j])] if drag else []
            if len(refs) >= 2 and refs[0] in picked:
                out.append("drag " + " ".join([*picked, refs[-1]]))
                i = j + 1
                continue
        out.append(lines[i])
        i += 1
    return out


INTO = re.compile(r'^\s*type\s+(".*")\s+(?:in|into|in the|into the)\s+(@?"[^"]+"|@?t\d+)\s*$', re.I)


def typed_into(lines: list[str]) -> list[str]:
    """type "Varga" into @"Last Name": that field first, then the words."""
    out = []
    for line in lines:
        m = INTO.match(line)
        out += [f"click {m.group(2) if m.group(2).startswith('@') else '@' + m.group(2)}", f"type {m.group(1)}"] if m else [line]
    return out


def times(lines: list[str]) -> list[str]:
    """"press right 12 times": the key, that many times (at most 60)."""
    out = []
    for line in lines:
        m = REPEAT.match(line)
        out += [m.group(1)] * min(int(m.group(2)), 60) if m else [line]
    return out


def repaired(line: str) -> str:
    """A line written a little wrong, with one clear meaning, put right: "click click at 408 385", a result pasted
    back ("click 16 85 (ok)"), click aria-label="Add", "refresh"."""
    line = re.sub(r"\s*\((?:ok|failed|done)\b[^)]*\)\s*$", "", line, flags=re.I)  # the result of the step, copied back
    if "[" not in line and "{" not in line:
        line = re.sub(r"\s*[\]}]+\s*$", "", line)                       # a stray bracket from a list
    line = re.sub(r"^(\s*)(click|double|move|type|press|scroll|drag)\s+\2\b", r"\1\2", line, flags=re.I)
    line = re.sub(r"^(\s*(?:click|double|move))\s+(?:at|on)\s+(?=\d)", r"\1 ", line, flags=re.I)
    m = re.match(r"""^(\s*(?:click|double|move))\s+(?:aria-label|label|name|title|text)\s*=\s*["']([^"']+)["']\s*$""", line, re.I)
    if m:
        line = f'{m.group(1)} @"{m.group(2)}"'
    if re.fullmatch(r"\s*(?:refresh|reload)(?: (?:the )?page)?\s*", line, re.I):
        line = "press f5"
    return line


def inner_quotes(line: str) -> str:
    """click @"Say \\"hi\\" now": a name with quotes in it stays one name (names match by their words)."""
    line = repaired(line)
    if BARE_KEY.match(line):
        return "press " + line.strip()  # ctrl+a, enter: the word "press" forgotten
    if re.match(r"\s*press\b", line, re.I):  # "left arrow", "arrow left": the key is called left
        return re.sub(r"\b(?:arrow[ _-]?)?(left|right|up|down)[ _-]?arrow(?: key)?\b|\barrow[ _-]?(left|right|up|down)\b",
                      lambda m: m.group(1) or m.group(2), line, flags=re.I)
    loose = LOOSE_TAIL.match(line)
    if loose:  # click @"Paris" in the dropdown, click @"12" until it is selected: the words after the name say nothing to do
        line = loose.group(1)
    beside = NEAR_OUTSIDE.match(line)
    if beside:  # click @"Reload" near the "Oops" message: where it is belongs to its name
        line = f'{beside.group(1)} near {beside.group(2).replace(chr(34), "").strip()}"'
    if re.match(r'\s*drag\s+@?"', line, re.I):  # drag @"a" "b" @"place": each name is one of the things
        return re.sub(r'@?"([^"]+)"', r'@"\1"', line.replace('\\"', "'"))
    if re.match(r"\s*(?:click|double|move|scroll|drag)\b", line, re.I) and not UNTIL.match(line):
        line = line.replace('\\"', "'")
        m = re.match(r'(\s*(?:click|double|move)\s+@?")(.*)("\s*)$', line, re.I)
        if m:
            line = m.group(1) + m.group(2).replace('"', "'") + m.group(3)
    return line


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
COOKIE_DECLINE = re.compile(r"^\s*((?:reject|decline|refuse|deny)\b.{0,60}\bcookies\b.{0,60}|"
                            r"rifiuta(?: tutt[oi])?|tout refuser|refuser(?: tout)?|(?:alle )?ablehnen|alle(?:s)? (?:ablehnen|afwijzen)|"
                            r"rechazar(?: todo)?|rejeitar(?: tudo)?|odrzuć wszystko|"
                            r"reject(?: all)?(?: cookies)?|decline(?: all)?(?: cookies)?|refuse(?: all)?|deny(?: all)?|"
                            r"(?:use |accept )?(?:only )?(?:strictly )?(?:necessary|essential|required)(?: cookies)?(?: only)?|"
                            r"continue without accepting|do not consent|manage options? ?- ?reject)\s*$", re.I)
COOKIE_ACCEPT = re.compile(r"^\s*(?:accept|agree|allow)\b(?: (?:to )?(?:all|the use of))?(?: cookies\b.{0,80})?\s*$|"
                           r"^\s*(?:i (?:agree|accept)|accept (?:and|&) (?:continue|close))\s*$", re.I)
MAX_STARTS_OVER = 3  # the same address opened this often in one request: once more brings the same page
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
WEB_SEARCH = re.compile(r"\b(google|bing|duckduckgo|the web|the internet|online|search engine)\b", re.I)
SITE_SEARCH = re.compile(r"\b(search|find|look for|look up)\b", re.I)
_TLD = r"(?:com|org|net|io|co|uk|de|fr|app|ai|dev)"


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
    """`type "example.com/x"` or a URL, not `type "blue widget"` or a name run into its ending ("examplecom")."""
    m = re.search(r'"(.*)"', line)
    text = (m.group(1) if m else line).strip().removesuffix("\\n").strip()
    if not text or " " in text:
        return False
    low = text.lower()
    if "." not in low and re.search(r"(?:com|org|net|io|co|uk)$", low, re.I):
        return False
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
DOWNLOAD_WAIT_S = 1.5  # after a click that showed nothing, how long a file asked for is looked out for
PARTIAL = (".crdownload", ".part", ".tmp", ".partial", ".download")
VALUE = re.compile(r"\d+(?:[.,:]\d+)*")


def values(text: str) -> list[str]:
    """The numbers in a claim: "$42.50" -> 42.50, "port 8123" -> 8123."""
    return [v for v in VALUE.findall(text or "")]


def on_screen(value: str, screen: str) -> bool:
    """Is this number in the screen's text (1,299.00 and 1299.00 count as the same)?"""
    plain = re.escape(value.replace(",", "")).replace(":", ".").replace(r"\.", "[.:]")
    return re.search(rf"(?<![\d.]){plain}(?![\d]|[.,]\d)", screen.replace(",", "")) is not None


def worked_out(claimed: list[str], seen: list[str], request: str, screen: str = "") -> set[str]:
    """The claimed numbers worked out from seen ones: a price times a count the request names ("2 adults": 2 × €22),
    and a total of other claimed numbers (flight + hotel + tickets)."""
    from itertools import combinations

    def num(v: str):
        try:
            return float(v.replace(",", "")) if "," not in v or re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", v) else float(v.replace(",", "."))
        except ValueError:
            return None

    counts = {int(n) for n in re.findall(r"\b(\d{1,2})\b", request or "") if 1 < int(n) <= 20}
    known = {x for v in seen if (x := num(v)) is not None}
    shown = {x for v in values(screen)[:3000] if (x := num(v)) is not None} | known
    known |= {round(x * k, 2) for x in shown for k in counts}
    out: set[str] = set()
    pending = [v for v in claimed if v not in seen]
    for _ in range(2):  # (a total may add up a worked-out number)
        for v in pending:
            x = num(v)
            if x is None or v in out:
                continue
            if any(abs(x - y) < 0.011 for y in known) or any(
                    abs(x - sum(c)) < 0.011 for n in (2, 3, 4) for c in combinations(sorted(known), n)
                    if len(known) <= 14):
                out.add(v)
                known.add(x)
    return out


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


CALLED_AT: contextvars.ContextVar[float] = contextvars.ContextVar("called_at", default=float("inf"))


class LiveAgent:
    guiding = False  # showing the user how: their own clicks are the steps (desktop/live.py hands them here)
    _owed_t = 0.0  # when a result was sent that the model has not answered yet
    _call_t = _said_t = 0.0  # the last tool call; the last thing the user said or typed
    _calls: set = frozenset()
    _held: list = []
    _before_drag: list = []
    _dragged_too: list = []
    _dragged: tuple | None = None  # what the last drag took hold of: its name and where it was
    _looping = False  # inside "until": pressing the same again is the point
    _running: str | None = None  # first line of the act() being carried out
    _titles: frozenset = frozenset()  # links clicked by a long title: "Don't pay for ..." is an article, not a Pay button
    _nudged: dict = {}  # address -> (how often its page was woken, when last)
    _given_last = ""  # the page whose text was given last
    _scrolls = 0  # acts in a row that only scrolled
    _page_text: tuple | None = None
    _given: dict = {}  # page address -> (how far the model was given its text, that text)
    _notes: list = []  # facts taken down during this request
    _mine: set = set()  # sites Skyhand opened itself during this request
    _pictured: int | None = None  # the last screen picture the model was given in a message
    _batches: list = []  # the last act batches of this request
    _act_found: dict = {}  # name -> where it was found, during one act
    _tool_label = ""  # the button last clicked: the drawing tool in hand
    _looks = 0  # how often the screen did not show what was said to be done
    _beaten = False  # the answer was sent back once, as the page lists a better one
    _plan_said = 0  # how often a plan was sent back for what it lacks
    _spoken = ""  # what the model said in its last turn, when it called nothing
    _wrote_at = ""  # the page whose spreadsheet Skyhand typed into
    _filled: dict = {}  # what Skyhand typed into the cells of a spreadsheet
    _unread: list = []  # figures put into a table that stand in nothing that was read
    _rewrote = ""  # what a field made of the words typed into it
    _stumbles: dict = {}  # pages that said their site failed, and how often
    _opened: dict = {}  # addresses opened during this request, and how often
    _patience = 0.0  # extra time a target may take to appear, after an earlier line of the same batch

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
        self._calls: set[asyncio.Task] = set()  # tool calls being carried out
        self._held: list[tuple[str, str, dict]] = []  # results waiting to go out together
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
        self.clicks: list[dict] = []  # each click: what was asked, what was chosen, and whether it took (for measuring)
        self._downloads_before: dict[str, set[str]] = {}
        self._files_told: set[str] = set()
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
        self._screen_cache: tuple[float, list[dict]] | None = None  # (clock time, raw AX elements)
        self._screen_text_cache: tuple[float, str] | None = None  # (clock time, formatted screen text)
        self._after: set[str] | None = None
        self.lost = False  # the connection to the model ended
        self._strategy_phase_done: str | None = None
        self._shortcut_opened_url: str | None = None
        self._shortcut_opened_did = ""
        self._strategy_note = ""
        self._follow_addendum: str | None = None
        self._last_batch: tuple[list[str], float, str] | None = None
        self._last_batch_screen: int | None = None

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

    resumes = 0  # how often the line to the model was renewed during this request

    async def resume(self) -> bool:
        """The line to the model went dead in the middle of a request: open a new one and go on from here.
        The first time the model keeps its memory; after that it starts afresh from Skyhand's own record."""
        renew = getattr(self.backend, "renew", None)
        if renew is None or self.resumes >= MAX_RESUMES or not self.may_act or self.closed:
            return False
        self.resumes += 1
        keep = self.resumes == 1
        for t in self.loops[:2]:  # events and frames: they wait on the old line
            t.cancel()
        await asyncio.gather(*self.loops[:2], return_exceptions=True)
        try:
            await asyncio.wait_for(renew(keep), RESUME_CONNECT_S)
        except Exception as exc:
            self.metrics.errors.append(f"resume: {exc}"[:200])
            self.lost = True
            return self.resumes < MAX_RESUMES  # worth another try
        self.lost, self._held, self._owed_t, self._turn_ended = False, [], 0.0, False
        self.driving, self.drive_stopped = True, ""
        self.loops[:2] = [asyncio.create_task(self._events()), asyncio.create_task(self._frames())]
        self.trace.append({"t": round(self.s.clock.now(), 3), "agent": f"line renewed ({self.resumes})"})
        text = self.next_step_text()
        if not keep:
            text += "\nEverything done so far, in order: " + ("; ".join(self.acted[-ACTED_KEEP:]) or "nothing")
        body = await self._screen_context(SCREEN_IN_RESULT)
        await self._tell(text + (f"\n\n[Screen text now, top to bottom]\n{body}" if body else ""))
        self._sent_t = self._last_event_t = self.s.clock.now()
        return True

    async def close(self) -> None:
        self.closed = True
        for w in list(getattr(self, "_watches", None) or ()):
            w.cancel()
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

    async def _picture(self) -> Frame | None:
        """The screen as it is now, to go inside the next message; None when the model has that picture
        already, or takes none in messages."""
        ring = getattr(self.s, "ring", None)
        if ring is None or not getattr(self.backend, "pictures_in_messages", False):
            return None
        if self.last_act_t is not None:  # what the last action did is still being drawn
            t = self.last_act_t
            await ring.wait_for(lambda f: f.t > t, timeout=PICTURE_WAIT_S)
        f = ring.newest()
        if f is None or f.seq == self._pictured:
            return None
        self._pictured = f.seq
        self.metrics.frames_sent += 1
        return f

    async def _tell(self, text: str) -> None:
        """Words to the model, with the screen they are about."""
        self._pictured = None  # (a new message is about the screen as a whole, seen before or not)
        picture = await self._picture()
        await (self.backend.send_text(text) if picture is None else self.backend.send_text(text, picture))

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
            if getattr(self.backend, "pictures_in_messages", False) and self.s.clock.now() - self.last_voice_t > TALKING_S:
                last_seq = f.seq  # nobody is talking: the stream would not be looked at (messages carry their own picture)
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
                self.lost = True
                await self.s.emit("live.state", on=False, provider=self.backend.name, error="live session closed")
                return

    async def _on_event(self, ev: LiveEvent) -> None:
        s = self.s
        self._last_event_t = s.clock.now()
        if ev.kind == "transcript_in":
            self._said_t = time.monotonic()
        if ev.kind in ("tool_call", "transcript_out", "audio_out") or \
                ev.kind == "turn_complete" and self._last_event_t - self._owed_t > SAME_MESSAGE_S:
            self._owed_t = 0.0  # the model has answered the last result
        if ev.kind in ("tool_call", "transcript_out", "audio_out"):
            self._mid_turn = True  # (it is still speaking or acting: a nudge now cut a right answer short)
        elif ev.kind in ("turn_complete", "interrupted"):
            self._mid_turn = False
        if ev.kind == "tool_call":
            self._spoken = ""
            now = time.monotonic()
            running = any(not t.done() for t in self._calls)
            # Calls of one message arrive together; a later one was decided before the running one's result.
            # (Unless the user said something meanwhile: then it answers them.)
            early = running and now - self._call_t > SAME_MESSAGE_S and self._said_t < self._call_t
            if not early:
                self._call_t = now
            t = asyncio.create_task(self._tool(ev, early=early))
            self._calls.add(t)
            t.add_done_callback(self._calls.discard)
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
                self._spoken = self.agent_text
            self.agent_text = ""
        elif ev.kind == "usage" and ev.usage:
            self.metrics.usage.add(ev.usage)
        elif ev.kind == "error":
            self.metrics.errors.append(ev.text[:200])

    # ------------------------------------------------------------------- tools
    async def _tool(self, ev: LiveEvent, early: bool = False) -> None:
        if early and ev.name in ("act", "finish"):
            await self._reply(ev, {"ok": False, "error": "Not done: this was sent before the result of the step before it "
                                   "was there. That result comes with this answer: decide from it."})
            return
        if not self.may_act and ev.name in ("act", "find", "task", "finish"):
            await self._reply(ev, {"ok": False, "error": "No request is active. Skyhand only acts when you ask."})
            return
        t0 = self.s.clock.now()
        self.last_tool_t = t0
        CALLED_AT.set(t0)
        handler = {"act": self.tool_act, "find": self.tool_find, "check": self.tool_check, "say": self.tool_say,
                   "task": self.tool_task, "read": self.tool_read, "finish": self.tool_finish,
                   "think": self.tool_think}.get(ev.name)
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
        if getattr(self, "_plan", "") and not self._plan_given and ev.name in ("act", "read", "find", "check") \
                and isinstance(result, dict) and self.request:
            self._plan_given = True  # once: a second look at the whole request, for the steps still to come
            result["plan"] = ("A second look at the whole request suggests this route; follow it where the screen agrees "
                              "(it is advice: skip what is done already):\n" + self._plan)
        self.metrics.tool_calls.append({"t": t0, "done_t": done, "name": ev.name, "args": ev.args, "ok": bool(result.get("ok", True))})
        self.trace.append({"t": round(t0, 3), "ms": round((done - t0) * 1000), "tool": ev.name, "args": ev.args, "result": result})
        await self._reply(ev, result)

    async def _reply(self, ev: LiveEvent, result: dict) -> None:
        """Each result sent makes the model take a turn. While another call is still being carried out the
        result waits for that one's, so there is one turn that knows everything, never two side by side."""
        me = asyncio.current_task()
        self._held = [*self._held, (ev.call_id, ev.name, result)]
        if any(t is not me and not t.done() for t in self._calls):
            return
        held, self._held = self._held, []
        try:
            together = getattr(self.backend, "send_tool_results", None)
            picture = await self._picture() if together is not None else None
            if picture is not None:
                await together(held, picture)
            elif len(held) > 1 and together is not None:
                await together(held)
            else:
                for one in held:
                    await self.backend.send_tool_result(*one)
            self._owed_t = self.s.clock.now()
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

    async def _land(self, box, point) -> tuple[int, int] | str | None:
        """Ask the system, just before a click, what is really there (see WindowsLiveHost.clear_point)."""
        probe = getattr(self.s, "clear_point", None)
        if probe is None or not box:
            return None
        try:
            return await probe(box, point)
        except Exception:
            return None

    async def _seen_together(self, lines: list[str]) -> dict[int, tuple[str, object]]:
        """Clicks on several things that are all on screen now, each by its exact name: found from one look, before the
        first click, so they go one after another at once, and a page that hides or moves them after the first
        click (a memory game, a list that redraws) still gets them where they were seen. Only exact names, each
        meaning one control; anything else is looked for at its turn, as usual. {line index: (line, found)}."""
        picks = {i: PICK.match(l).group(1)[2:-1] for i, l in enumerate(lines) if PICK.match(l)}
        if len(picks) < 2 or any(not (PICK.match(l) or re.match(r"\s*wait\b", l, re.I)) for l in lines):
            return {}
        from .click_guard import forbid_click
        from .resolve import exact_matches

        els = await self._read_elements(fresh=True) or []
        frame = self.s.ring.newest()
        request = self.request or self.user_text or ""
        out: dict[int, tuple[str, object]] = {}
        for i, desc in picks.items():
            hits = exact_matches(desc, els)
            if len(hits) != 1 or forbid_click(desc, request):
                return {}  # one not plain: the whole batch the usual way (each looked for, checked) instead
            f = _listed(hits[0])
            if frame is not None and not (0 <= f.x < frame.width and 0 <= f.y < frame.height):
                return {}
            out[i] = (f"click {f.x} {f.y}", f)
        return out

    async def _resolve_line(self, line: str) -> tuple[str | None, str | None]:
        """Replace @"target" / @tN with coordinates. Returns (line, error)."""
        if re.match(r'^\s*(?:click|double|move|scroll)\s+@?"[^"]*"\s+@?"', line, re.I):
            # several things named after one click or move: no control is called all of that, so no search (it took
            # seconds to find nothing)
            return None, (f"{line.strip()[:80]!r}: click, double and move take one target. To move several items, "
                          'drag @"item 1" @"item 2" @"place"; for files and folders, one run command does it')
        # The usual spellings of the same commands: "double click", "double-click", "click on", "tap".
        line = re.sub(r'^(\s*)double[\s_-]*click(?:\s+on)?\s+', r"\1double ", line, flags=re.I)
        line = re.sub(r'^(\s*)(?:click|tap)\s+on\s+(?=[@"t])', r"\1click ", line, flags=re.I)
        line = re.sub(r'^(\s*)tap\s+(?=[@"])', r"\1click ", line, flags=re.I)
        line = re.sub(r'^(\s*(?:click|double|move|scroll)\s+)(?=")', r"\1@", line, flags=re.I)  # click "Save": the @ forgotten
        line = re.sub(r'^(\s*(?:click|double|move)\s+)(t\d+)\s*$', r"\1@\2", line, flags=re.I)  # click t24: a ref without its @
        if drawing.is_drawing(line):
            stroke, why = drawing.to_screen(line, await self._drawing_square(), self._tool_label)
            if stroke:
                self._let_press(stroke)
            return stroke, why
        m = REF.search(line)
        if m and line.lstrip().lower().startswith("drag"):
            return await self._resolve_drag(line)
        if m:
            desc = m.group(1) or m.group(2)
            frame = self.s.ring.newest()
            if desc and line.lstrip().lower().startswith("scroll") and frame is not None and _whole_view(desc):
                # "scroll the page": nothing to look for, the middle of the screen scrolls it
                return line[: m.start()] + f"{frame.width // 2} {frame.height // 2}" + line[m.end():], None
            if desc:
                named = re.fullmatch(r"(?:cell\s+)?([A-Z]{1,2})\s?(\d{1,6})(?:\s+cell)?", desc.strip())
                if named and "cell" in desc.lower() or named and " " in desc.strip():
                    desc = named.group(1) + named.group(2)  # "cell A1", "A 1"
                from .click_guard import forbid_click

                why_click = forbid_click(desc, self.request or self.user_text)
                if why_click:
                    return None, why_click
                verb0 = line.lstrip().lower().split(" ", 1)[0]
                strict = verb0 in ("click", "double", "move")
                cell = grid_cell(desc, await self._read_elements(recent=True) or [])  # a square of a drawn board, by its labels
                f = _square(desc, cell) if cell else await self._found_before(desc) if strict else None
                labelled = re.fullmatch(r"\s*([^:]{1,40}?)\s*:\s*(.+?)\s*", desc)
                if f is None and strict and labelled:  # "Country: Choose…": written as the page shows it, label first
                    f = await self.resolver.find(labelled.group(1), wait_s=0.0, strict=True)
                    desc = labelled.group(1) if f is not None else desc
                if f is None and strict:  # a list named by what it shows now ("Choose…", "English"): that control
                    f = await self._showing(desc)
                    desc = f.label if f is not None else desc
                if f is None and strict and re.search(r"(?:\.\.\.|…)\s*$", desc) and len(desc.split()) <= 3:
                    # ("Save As...": short; "Start typing your notes…" is a field's hint, not a command)
                    f = await self._menu_command(desc)  # "Fill...": a command of an opened menu the list may not show
                    if f is False:
                        return None, (f"can't see {desc!r}: open the menu that holds it first (in the same act: "
                                      f"click @\"<menu>\", then click @\"{desc}\")")
                f = f or await self.resolver.find(
                    desc,
                    wait_s=max(self._patience, self.perf.click_wait_strict_s if strict else self.perf.click_wait_loose_s),
                    strict=strict, by_picture=False,  # (further down first: bringing it into view is ~0.1 s, the picture 2-5 s)
                )
                if f is None and strict and (day := self._day_meant(desc)):
                    f = await self.resolver.find(day, wait_s=0.0, strict=True)
                    desc = day if f is not None else desc
                if f is None and (called := await self._reveal(desc)):
                    desc = called
                    f = await self.resolver.find(desc, wait_s=self.perf.click_wait_loose_s, strict=strict)
                elif f is None and strict and getattr(self.resolver, "picture_left", None) == desc:
                    from .popups import hint as _hint

                    meant_one = _hint(desc, await self._read_elements(recent=True) or [])[0]
                    # (a name made up for a listed control, "+" for "Increase adults", is found by meaning below in
                    # milliseconds: the picture, 2-5 s, only for one nothing listed means)
                    if meant_one is None:
                        f = await self.resolver.find(desc, wait_s=0.0, strict=True)  # drawn where the list can't reach
                if f is None:
                    from .resolve import exact_matches

                    if len(exact_matches(desc, await self._read_elements(recent=True) or [])) == 1:
                        f = await self.resolver.find(desc, wait_s=0.0, strict=strict)  # it came just now
                if f is None and strict:  # a name made up ("Plus button"): the control it means, by meaning
                    from .popups import hint
                    from .resolve import exact_matches

                    els_h = await self._read_elements(recent=True) or []
                    one, others = hint(desc, els_h) if not exact_matches(desc, els_h) else (None, "")
                    if one is not None:
                        f = _listed(one)
                        self._rewrote = ((self._rewrote + "; ") if self._rewrote else "") + \
                            f"{desc!r} isn't a name on screen: clicked {_listed_name(one)!r}, which it means"
                        desc = _listed_name(one)
                    elif others:
                        return None, others
                if f is None and strict:
                    f = await self._one_control(desc)  # its label and the control itself: the control
                if f is None:
                    several = self._same_name(desc) if strict else ""
                    if several:
                        return None, several
                    msg = f"could not find {desc!r} on screen"
                    near = self._names_like(desc)
                    if near:
                        return None, msg + f". On screen now: {near}. Use one of these exact names if it is what you mean."
                    if strict:
                        msg += " (or several things matched—be more specific, e.g. near a product name)"
                    there = self._controls()
                    if there:
                        msg += f". What can be clicked now: {there}"
                    await self._note_miss(desc, msg)
                    return None, msg
                frame_v = self.s.ring.newest()
                if f is not None and frame_v is not None and not (0 <= f.x < frame_v.width and 0 <= f.y < frame_v.height):
                    # Found, but further down (or up) the page than the screen shows: scrolled to, then found again
                    for _ in range(4):  # the page is wheeled toward it, a screenful at most each time, until it shows
                        w, h = frame_v.width, frame_v.height
                        if 0 <= f.x < w and 0 <= f.y < h:
                            break
                        notches = max(-8, min(8, round((f.y - h / 2) / 120) or (1 if f.y >= h else -1)))
                        await self.s.live_act([f"scroll {w // 2} {h // 2} 0 {notches}"])
                        drop = getattr(self.s, "invalidate_elements", None)
                        if drop is not None:
                            drop()
                        await asyncio.sleep(0.15)  # the scroll is drawn
                        await self._read_elements(fresh=True)
                        again = await self.resolver.find(desc, wait_s=self.perf.click_wait_loose_s, strict=strict)
                        if again is None:
                            break
                        f = again
                    if not (0 <= f.x < frame_v.width and 0 <= f.y < frame_v.height):
                        return None, (f"{desc!r} is outside the screen (at {f.x},{f.y}): scroll @\"the page\" toward it "
                                      "first, then click it")
                if strict and f is not None and (why_bar := await self._browsers_bar(f)):
                    return None, why_bar
                if strict and f is not None:  # the window's own "Close" when the page has one of that name too
                    from .click_guard import ASKS_TO_CLOSE, closes_the_window, element_at_point
                    from .popups import meant
                    from .resolve import exact_matches

                    els_c = await self._read_elements(recent=True) or []
                    at = element_at_point(els_c, f.x, f.y)
                    if closes_the_window(at, els_c) and not ASKS_TO_CLOSE.search(self.request or self.user_text or ""):
                        alt = [e for e in [*exact_matches(desc, els_c), *meant(desc, els_c)]
                               if e is not at and not closes_the_window(e, els_c)]
                        if alt:
                            f = _listed(alt[0])
                if strict and COOKIE_ACCEPT.match(desc):  # the same notice may offer to decline: that is what is pressed
                    els = await self._read_elements(recent=True) or []
                    no = blocker(els, " ".join(str(e.get("title") or "") for e in els), self.request or self.user_text)
                    if no is not None and no["why"].startswith("cookie"):
                        from .resolve import Found

                        desc = str(no.get("title") or no.get("label"))
                        f = Found(round(no["x"] + no["w"] / 2), round(no["y"] + no["h"] / 2),
                                  f"{no['role']} {desc!r}", "ax", 0.0, role=no["role"],
                                  box=(no["x"], no["y"], no["w"], no["h"]))
                if strict and f is not None:
                    self._act_found[desc] = f
                if strict and f.role != "square":  # (a square of a drawn board: its picture is over it, and it is meant)
                    from .click_guard import validate_resolved_click

                    cache = getattr(self, "_screen_cache", None)
                    cached_now = bool(cache and self.s.clock.now() - cache[0] < min(0.25, self.perf.screen_cache_s))
                    els = cache[1] if cached_now else await self._read_elements(fresh=True)
                    if not els and cache:
                        els = cache[1]
                    why_v = validate_resolved_click(
                        desc, f, els or [], self.request or self.user_text,
                    )
                    if why_v:  # the screen moved between the two looks: find it again, once
                        again = await self.resolver.find(desc, wait_s=self.perf.click_wait_strict_s, strict=True)
                        els = await self._read_elements(recent=True)
                        if again is not None and not validate_resolved_click(
                                desc, again, els or [], self.request or self.user_text):
                            f, why_v = again, ""
                    if why_v:
                        return None, why_v
                if verb0 in ("click", "double") and f.role != "square":
                    spot = await self._land(f.box, (f.x, f.y))
                    if isinstance(spot, str):  # it moved, or something opened over it: look once more
                        again = await self.resolver.find(desc, wait_s=self.perf.click_wait_strict_s, strict=True)
                        if again is None:
                            return None, f"{desc!r} is no longer clickable ({spot})"
                        f, spot = again, await self._land(again.box, (again.x, again.y))
                        if isinstance(spot, str):
                            return None, (f"didn't click {desc!r}: {spot}. Deal with what is over it first, "
                                          "or scroll it into view.")
                    if spot is not None:
                        f.x, f.y = spot
                    wait = max(await self._preview_pointer(f), self.perf.pointer_settle_s)
                    if wait > 0:
                        await asyncio.sleep(wait)  # the cursor arrives, then the press
                        spot = await self._land(f.box, (f.x, f.y))  # the page may have moved meanwhile
                        if isinstance(spot, str):
                            again = await self.resolver.find(desc, wait_s=self.perf.click_wait_strict_s, strict=True)
                            if again is not None:
                                f, spot = again, await self._land(again.box, (again.x, again.y))
                            if isinstance(spot, str):
                                return None, f"didn't click {desc!r}: it moved or was covered just before the click ({spot})"
                        if spot is not None:
                            f.x, f.y = spot
                self._ref(f)
            else:
                f = self.refs.get(m.group(3))
                if f is None:
                    return None, f"unknown ref {m.group(3)}"
                if re.match(r"\s*(?:click|double)\b", line, re.I):
                    from .click_guard import ASKS_TO_CLOSE, closes_the_window, element_at_point

                    els = await self._read_elements(recent=True) or []
                    if closes_the_window(element_at_point(els, f.x, f.y), els) and not ASKS_TO_CLOSE.search(
                            self.request or self.user_text):
                        return None, "that would close the window or tab itself, which the user did not ask for"
            self._last_found = f
            if desc and f.role == "AXLink" and len(desc.split()) > 4:
                self._titles = self._titles | {desc}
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
                # A point on something with no name of its own (a drawing surface, a picture, an unnamed button: what
                # only the picture shows) can only be clicked by its place; a named control is clicked by its name.
                from .click_guard import element_at_point
                from .resolve import UNSEEN_UNDER

                els = [e for e in await self._read_elements(recent=True) or [] if e.get("w") and e.get("h")]
                under = element_at_point(els, x, y)
                name = str((under or {}).get("title") or "").strip()
                if under is not None and name and under.get("role") not in UNSEEN_UNDER:
                    by_name = re.fullmatch(rf"\s*({p.verb})\s+-?\d+(?:\.\d+)?\s+-?\d+(?:\.\d+)?\s*", line, re.I)
                    if by_name and '"' not in name and not getattr(self, "_by_name_once", False):
                        # A named control is there: it is clicked by that name, with every check that brings,
                        # rather than sent back (a refusal cost a turn, and models kept guessing other places)
                        self._by_name_once = True
                        try:
                            return await self._resolve_line(f'{by_name.group(1)} @"{name[:80]}"')
                        finally:
                            self._by_name_once = False
                    return None, f"{line!r}: that is {under.get('role')} {name[:60]!r}: click @\"{name[:60]}\" by its name"
                if under is None and not any(e["x"] <= x <= e["x"] + e["w"] and e["y"] <= y <= e["y"] + e["h"]
                                             and e.get("role") not in ("window", "AXWindow") for e in els):
                    # (nothing listed there at all, not even a surface: a guess at a place)
                    return None, f"{line!r}: use @\"description\" or a find ref, not raw coordinates"
        return line, None

    async def _task_status(self, wrong: list[str]) -> str:
        """The request, the facts the screen shows right or wrong, and what was noted: short, built by code."""
        from .facts import agreeing

        request = request_short(self.request or self.user_text or "")
        if not request:
            return ""
        parts = [f"Request: {request}"]
        right = agreeing(self._facts, await self._read_elements(recent=True) or []) if getattr(self, "_facts", None) else []
        if right or wrong:
            parts.append("Screen vs request: " + "; ".join([*right, *(f"✗ {w}" for w in wrong)])[:400])
        return ". ".join(parts)[:900]

    async def _facts_wrong(self) -> list[str]:
        """Controls on screen whose value disagrees with the request (counts, days, sizes): plain code, milliseconds."""
        from .facts import contradictions, wanted

        if getattr(self, "_facts", None) is None:
            self._facts = wanted(self.request or self.user_text or "")
            self._facts_said, self._facts_blocked = getattr(self, "_facts_said", set()), getattr(self, "_facts_blocked", False)
        if not self._facts:
            return []
        return contradictions(self._facts, await self._read_elements(recent=True) or [])

    async def _menu_command(self, desc: str):
        """A name ending in "..." is a menu command that opens a dialog ("New...", "Fill..."). When no listed control
        carries it with its dots, the menu is drawn by the page itself: find it in the picture, and never take a
        lookalike from the list ("Fill" the field, "File" the menu)."""
        els = await self._read_elements(recent=True) or []
        bare = re.sub(r"(?:\.\.\.|…)\s*$", "", desc).strip().lower()
        if any(re.sub(r"\s+", " ", str(e.get("title") or "")).strip().lower().replace("…", "...").startswith(bare + "...")
               for e in els):
            return None  # listed with its dots: the usual finding takes it
        frame = self.s.ring.newest()
        find = getattr(self.resolver, "_seen_only", None)
        if frame is None or find is None:
            return False
        return await find(desc, frame, els, time.perf_counter()) or False  # (False: not there; no lookalike)

    def _day_meant(self, desc: str) -> str:
        """"12", "March 12", "12 March": a calendar names its days in full ("Friday, March 12, 2027"); the one meant is
        the request's own day with that number."""
        from .dates import named_days

        # (also "12 March 2027", "Friday, March 12, 2027", "Fri 12 Mar": a weekday and a year may come with it)
        m = re.fullmatch(r"(?:[A-Za-z]+,\s*(?=[A-Za-z]+\s+\d))?(?:([A-Za-z]+)\.?\s+)?(\d{1,2})(?:st|nd|rd|th)?"
                         r"(?:\s+([A-Za-z]+)\.?)?(?:,?\s+(\d{4}))?", desc.strip().rstrip("."))
        if not m:
            return ""
        for day in re.findall(r"= (\w+, \w+ \d+, \d{4})", named_days(self.request)):
            if re.search(rf"\b{int(m.group(2))}\b,", day) and all(w is None or w.lower()[:3] in day.lower() for w in (m.group(1), m.group(3))) \
                    and (m.group(4) is None or day.endswith(m.group(4))):
                return day
        return ""

    async def _found_before(self, desc: str):
        """The same name clicked earlier in this act (a drawing tool taken up again): where it was, if it is still
        there, the same size, in the newest list. Searching afresh each time costs a second."""
        f = self._act_found.get(desc)
        if f is None or not f.box:
            return None
        x, y, w, h = f.box
        for e in await self._read_elements(recent=True) or []:
            if f.label.endswith(f"'{e.get('title')}'") and abs(e.get("x", 0) - x) <= 2 and abs(e.get("y", 0) - y) <= 2 \
                    and abs(e.get("w", 0) - w) <= 2 and abs(e.get("h", 0) - h) <= 2:
                return f
        return None

    async def _reveal(self, desc: str) -> str:
        """Nothing in view has that name: if the window holds something further down that has it, or a control
        that shows those words but is called something else, scroll to it. Returns what it is called."""
        reveal = getattr(self.s, "reveal", None)
        called = await reveal(desc) if reveal is not None else ""
        if not called:
            return ""
        await asyncio.sleep(0.12)  # the scroll is drawn
        return called if isinstance(called, str) else desc

    async def _drawing_square(self) -> tuple[float, float, float]:
        """Where drawings go, the same for a whole request: later strokes fit the earlier ones."""
        if getattr(self, "_square", None) is None:
            frame = self.s.ring.newest()
            els = await self._read_elements(fresh=True)
            self._square = drawing.free_square(els or [], frame.width, frame.height)
        return self._square

    async def _resolve_drag(self, line: str) -> tuple[str | None, str | None]:
        """drag @"item" @"place": both ends by name. With several items before the place, they are
        selected together first and moved in one go."""
        ends, self._dragged_too = [], []
        refs = list(REF.finditer(line))
        if len(refs) > 2:
            if not ASKS_TO_MOVE.search(self.request or self.user_text):
                return None, "the user did not ask to move anything"
            why = await self._select([m.group(1) or m.group(2) or m.group(3) for m in refs[:-1]])
            if why:
                return None, why
            line = f"drag {refs[0].group(0)} {refs[-1].group(0)}"
        for m in REF.finditer(line):
            desc = m.group(1) or m.group(2)
            cell = grid_cell(desc, await self._read_elements(recent=True) or []) if desc else None
            f = _square(desc, cell) if cell else self.refs.get(m.group(3)) if not desc else await self.resolver.find(
                desc, wait_s=max(self._patience, self.perf.click_wait_strict_s), strict=True)
            if f is None:
                near = self._names_like(desc or "") or self._controls()
                return None, f"could not find {desc or m.group(3)!r} on screen" + (f". On screen now: {near}" if near else "")
            if not ends and f.role == "square":
                self._dragged = None  # (a square of a drawn board lies under its picture: nothing to check by name)
            elif not ends:
                spot = await self._land(f.box, (f.x, f.y))
                if isinstance(spot, str):
                    return None, f"can't take hold of {desc or m.group(3)!r}: {spot}"
                if spot is not None:
                    f.x, f.y = spot
                self._before_drag = await self._read_elements(recent=True) or []
                self._dragged = (desc or re.sub(r"^\S+ ", "", f.label).strip("'"), f)
            ends += [f.x, f.y]
        if len(ends) != 4:
            return None, 'drag needs two things on screen: drag @"item" @"place"'
        if not ASKS_TO_MOVE.search(self.request or self.user_text):
            return None, "the user did not ask to move anything"
        drag = "drag " + " ".join(map(str, ends))
        self._let_press(drag)
        return drag, None

    async def _select(self, names: list[str]) -> str:
        """Select these things together (the first with a click, the others with Ctrl held); why not, or ""."""
        spots = []
        for name in names:
            f = self.refs.get(name) or await self.resolver.find(name, wait_s=self.perf.click_wait_strict_s, strict=True)
            if f is None:
                return f"could not find {name!r} on screen; nothing was moved"
            spot = await self._land(f.box, (f.x, f.y))
            if isinstance(spot, str):
                return f"can't select {name!r}: {spot}; nothing was moved"
            spots.append(spot or (f.x, f.y))
            self._dragged_too.append((name, f.role))
        key = "ctrl" if IS_WINDOWS else "cmd"
        clicks = [f"click {x} {y}" for x, y in spots]
        for line in (f"hold {key}", *clicks[1:]):
            self._let_press(line)
        try:
            out = await self.s.live_act([clicks[0], f"hold {key}", *clicks[1:]])
        finally:
            await self.s.live_act([f"release {key}"])
            self.pressable -= {f"hold {key}", *clicks[1:]}  # for this selection only
        bad = next((o for o in out if failed(o)), "")
        return f"couldn't select them: {bad}" if bad else ""

    async def _left_behind(self) -> str:
        """Of several things moved together, those still listed although the first one is gone."""
        from .resolve import exact_matches

        if not self._dragged_too:
            return ""
        els = await self._read_elements(recent=True) or []
        still = [n for n, role in self._dragged_too if any(c.get("role") == role for c in exact_matches(n, els))]
        return ", ".join(still) if len(still) < len(self._dragged_too) else ""

    async def _drag_took(self) -> bool:
        """Has the dragged thing left its place (or come to be somewhere else too, when it was copied)?
        Then the list is waited for until it lies still, so the next drag finds things where they are."""
        from .resolve import exact_matches

        name, f = self._dragged
        box = f.box or (f.x, f.y, 0, 0)

        def there(c: dict) -> bool:
            return abs(c["y"] + c["h"] / 2 - box[1] - box[3] / 2) <= 6 and c["x"] < box[0] + box[2] and box[0] < c["x"] + c["w"]

        def elsewhere(els: list[dict]) -> int:
            return sum(c.get("role") == f.role and not there(c) for c in exact_matches(name, els))

        others, gone = elsewhere(self._before_drag), 0
        end = time.monotonic() + DRAG_WAIT_S
        while True:
            els = await self._read_elements(fresh=True)
            if not els:
                return True  # nothing to check against
            # (Twice in a row: a list that is being redrawn is empty for a moment.)
            gone = gone + 1 if not any(there(c) for c in exact_matches(name, els)) or elsewhere(els) > others else 0
            if gone >= 2:
                break
            if time.monotonic() >= end:
                return False
            await asyncio.sleep(0.06)
        for _ in range(6):
            now = [(c.get("title"), c["x"], c["y"]) for c in els or [] if "x" in c]
            await asyncio.sleep(0.06)
            els = await self._read_elements(fresh=True)
            if now == [(c.get("title"), c["x"], c["y"]) for c in els or [] if "x" in c]:
                break
        return True

    def _let_press(self, line: str) -> None:
        """This exact drag was worked out by Skyhand (a stroke on a free part of a canvas, or one named
        thing onto another, as asked): the safety gate lets it run once. Any other drag stays refused."""
        self.pressable = {*getattr(self, "pressable", ()), line}

    def _names_like(self, desc: str) -> str:
        """Names on screen close to one that wasn't found, so the next try can be exact."""
        import difflib

        cache = getattr(self, "_screen_cache", None)
        names = list(dict.fromkeys(str(e.get("title") or e.get("label") or "").strip() for e in (cache[1] if cache else []) or []))
        want = set(re.findall(r"\w{3,}", desc.lower()))
        near = []
        for n in names:
            if n and len(n) <= 140:
                shared = len(want & set(re.findall(r"\w{3,}", n.lower())))
                alike = difflib.SequenceMatcher(None, desc.lower(), n.lower()).ratio()
                if shared or alike > 0.6:
                    near.append((-shared, -alike, n))
        return ", ".join(f'"{n}"' for *_, n in sorted(near)[:8])

    def _controls(self) -> str:
        """What can be clicked in the page or app in front, by name: nothing there is like what was asked."""
        from .click_guard import page_of
        from .click_target import BUTTON_ROLES

        els = (getattr(self, "_screen_cache", None) or (0, []))[1] or []
        bar, page = page_of(els)
        top = page["y"] if bar is not None and page is not None else -1
        names = dict.fromkeys(str(e.get("title") or "").strip() for e in els
                              if e.get("role") in BUTTON_ROLES | TEXT_ROLES and e.get("y", 0) >= top)
        return ", ".join(f'"{n}"' for n in [n for n in names if n and len(n) <= 60][:30])

    async def _menu_instead_of_a_field(self, before: set[str]) -> str:
        """The entries of the menu that has opened, when no text field has the keyboard."""
        els = await self._read_elements(fresh=True) or []
        if any(e.get("focused") and e.get("role") in TEXT_ROLES for e in els):
            return ""
        return ", ".join(dict.fromkeys(f'"{e["title"]}"' for e in els if e.get("role") == "AXMenuItem" and e.get("title")
                                       and not any(b.startswith(f"AXMenuItem {e['title']!r}") for b in before)))[:500]

    async def _note_miss(self, target: str, why: str) -> None:
        """Kept on this PC to learn from (live/misses.py): off the critical path, nothing waits for it."""
        from . import misses

        frame = self.s.ring.newest() if getattr(self, "s", None) is not None else None
        els = (getattr(self, "_screen_cache", None) or (0, None))[1]
        asyncio.get_running_loop().run_in_executor(None, misses.note, self.request or self.user_text or "", target, why,
                                                   els, frame.jpeg if frame is not None else None)

    async def _browsers_bar(self, f: "Found") -> str:
        """A button of the browser's own bar (bookmark star, extensions, tab list) when the request names nothing of
        it: the request is about the page in front, so the page's own one is meant ("click the star")."""
        from .click_guard import CAPTION, page_of

        els = await self._read_elements(recent=True) or []
        bar, page = page_of(els)
        if bar is None or page is None or f.y >= page.get("y", 0) or f.y < bar.get("y", 0) - bar.get("h", 0) * 3:
            return ""
        name = re.sub(r"^\S*AX\w+\s+", "", str(f.label or "")).strip(" '\"")
        asked = set(words_of(self.request or self.user_text or ""))
        mine = set(words_of(name)) - {"this", "the", "button"}
        if mine and mine <= CAPTION:  # (the window's size: nothing of the page is meant, and nothing is lost by it)
            return ""
        if not mine or mine & asked or ADDRESS_BAR.search(name) or re.search(r"\b(?:back|forward|reload|refresh|tab|address|url|bookmark)", self.request or self.user_text or "", re.I):
            return ""
        return (f"{name!r} is the browser's own button, and the request is about the page: name what is on the page "
                "(an icon with no name: what it looks like, \"star icon\"); it wasn't clicked")

    async def _showing(self, desc: str) -> "Found | None":
        """The one list, menu button or field whose current value is exactly these words (with no control named so)."""
        want = " ".join(desc.split()).casefold().rstrip(".… ")
        if not want:
            return None
        els = await self._read_elements(recent=True) or []
        if any(" ".join(str(e.get("title") or "").split()).casefold().rstrip(".… ") == want for e in els):
            return None  # (something is called that: the usual search finds it)
        hits = [e for e in els if e.get("role") in SHOWS_VALUE
                and " ".join(str(e.get("value") or "").split()).casefold().rstrip(".… ") == want]
        if len(hits) != 1:
            return None
        return self.resolver._found(hits[0], "ax", self.s.clock.now(), 1.0, desc)

    async def _of_its_kind(self, desc: str) -> "Found | None":
        """"Volume slider", "Save button", "Country list": the one control of that kind with that name, when there is
        exactly one (without a model choosing, and never a larger area around it). None otherwise."""
        from .resolve import exact_matches

        m = re.match(r"^\s*(?:the\s+)?(.+?)\s+(" + "|".join(KIND_ROLES) + r")\s*$", desc, re.I)
        if not m:
            return None
        els = await self._read_elements(recent=True) or []
        roles = KIND_ROLES[m.group(2).lower()]
        hits = [c for c in exact_matches(m.group(1), els) if c.get("role") in roles]
        if len(hits) != 1:
            return None
        return self.resolver._found(hits[0], "ax", self.s.clock.now(), 1.0, desc)

    async def _one_control(self, desc: str) -> "Found | None":
        """Several things called that, of which only one is a control and the rest words that name it ("Volume" beside
        the Volume slider): the control. None otherwise (it stays a question of which one)."""
        from .resolve import exact_matches

        els = await self._read_elements(recent=True) or []
        same = exact_matches(desc, els)
        controls = [c for c in same if c.get("role") not in WORDS_ONLY]
        if len(same) < 2 or len(controls) != 1:
            return None
        return self.resolver._found(controls[0], "ax", self.s.clock.now(), 1.0, desc)

    def _same_name(self, desc: str) -> str:
        """Several controls with that very name: each with a ref and what tells it apart, to choose from."""
        from .resolve import exact_matches

        els = (getattr(self, "_screen_cache", None) or (0, []))[1] or []
        same = exact_matches(desc, els)
        if not 2 <= len(same) <= 8:
            return ""
        rows = []
        for c in sorted(same, key=lambda c: (c.get("y", 0), c.get("x", 0))):
            ref = self._ref(self.resolver._found(c, "ax", self.s.clock.now(), 1.0, desc))
            kind = str(c.get("role", "")).removeprefix("AX")
            beside = [str(e.get("title") or "") for e in els if e not in same and e.get("title") and len(str(e["title"])) <= 60
                      and abs(e.get("y", 0) + e.get("h", 0) / 2 - c["y"] - c["h"] / 2) <= c["h"]]
            rows.append(f"@{ref} ({kind} at {c['x']},{c['y']}" + (f", holds {c['value']!r}" if c.get("value") else "")
                        + (f", beside {beside[0]!r}" if beside else "") + ")")
        return f"{len(same)} things are called {desc!r}: " + "; ".join(rows) + ". Nothing was clicked: use the ref of the one you mean, e.g. click " + rows[0].split(" ")[0]

    async def _picture_changed(self, before, found=None) -> bool:
        """Did the picture change although no text did? Canvases, games and highlighted buttons list
        nothing new. After a click only the place clicked counts: a video elsewhere proves nothing."""
        try:
            t = self.last_act_t
            if found is None:  # only a drawing is worth waiting for; a click uses what has already arrived
                await self.s.ring.wait_for(lambda f: f.t > t + 0.03, timeout=0.3)
            after = self.s.ring.newest()
            if before is None or after is None or after.t <= max(before.t, t):
                return False
            if found is None:
                a, b = (Image.open(BytesIO(f.jpeg)).convert("RGB") for f in (before, after))
                return diff_box(a, b)[1] is not None
            x, y, w, h = found.box or (found.x - 20, found.y - 20, 40, 40)
            spots = []
            for f in (before, after):
                im = Image.open(BytesIO(f.jpeg))
                full = im.width
                im.draft("RGB", (im.width // 2, im.height // 2))  # half size unpacks several times faster
                k = im.width / full
                spots.append(im.crop((int(max(0, x - 12) * k), int(max(0, y - 12) * k), int(min(full, x + w + 12) * k),
                                      int(min(im.height / k, y + h + 12) * k))).convert("RGB"))
            return diff_box(*spots)[1] is not None
        except Exception:
            return False

    async def tool_act(self, lines: list[str] | str = (), done: str = "", expect: str = "") -> dict:
        """The actions, and when the model says they complete the request, the end of it: what it said
        would be on screen is looked for here, which takes milliseconds instead of another turn."""
        first = next((l.strip() for l in (lines.splitlines() if isinstance(lines, str) else lines or ()) if l.strip()), "")
        if first and self._running == first:  # sent again before the answer came: once is enough
            return {"ok": False, "error": "this is being carried out right now: wait for its result"}
        mine = self._running is None
        if mine:
            self._running = first
        sent = getattr(self, "_lines_sent", None)  # whole, as written: what was done is kept shortened
        if sent is None:
            sent = self._lines_sent = []
        sent.extend(l.strip() for l in (lines.splitlines() if isinstance(lines, str) else lines or ()) if l.strip())
        from . import board as boards

        given_lines = [l for l in (lines.splitlines() if isinstance(lines, str) else lines or ()) if str(l).strip()]
        on_board = boards.cells_of(given_lines)
        board_before = boards.read_board(await self._read_elements(recent=True) or []) if on_board else None
        try:
            res = await self._do_act(lines)
        finally:
            if mine:
                self._running = None
        if board_before is not None and isinstance(res, dict):
            res.update(await self._board_after(board_before, on_board))
        wrong = await self._facts_wrong()
        typed = [m.group(1) for l in (lines.splitlines() if isinstance(lines, str) else lines or ())
                 if (m := re.match(r'\s*type\s+"(.+?)"(?:\s+into\b.*)?\s*$', str(l)))]
        if typed:  # what was just typed, with other text glued in front of it: the field wasn't empty
            from .facts import leftovers

            wrong += leftovers(typed, await self._read_elements(recent=True) or [], self.request or self.user_text or "")
        task = await self._task_status(wrong)
        if task and isinstance(res, dict):  # first in the result: where the task stands, in a few words
            res.pop("remember", None)
            res = {"task": task, **res}
        new = [w for w in wrong if w not in self._facts_said]
        if new:  # said once each, the moment it shows: one fix, not a new start
            self._facts_said |= set(new)
            res["mismatch"] = ("The screen disagrees with the request: " + "; ".join(new)
                               + ". Fix only that (change that one value), nothing else, and don't start over.")
        done, expect = str(done or "").strip(), str(expect or "").strip()
        if UNDER_WAY.search(done):  # "I'm opening the list": a word on the way, not a claim to be finished
            done = ""
        if done and KEEP_GOING.search(self.request or self.user_text or "") and res.get("ok"):
            res["next"] = ("The request is to keep going: do the next round now, the same way. It ends only when the page "
                           "itself says it is over (game over, a final score, nothing left); then call finish with the result.")
            return res
        asked = self.request or self.user_text or ""
        given = [str(l) for l in (lines.splitlines() if isinstance(lines, str) else lines or ())]
        said_by_model = bool(done)
        if not done and res.get("ok") and MEMO_ASK.search(asked) and given and all(MEMO_LINE.match(l) for l in given):
            done = "Done, I'll remember that." if all(MEMO_LINE.match(l).group(1).lower() == "remember" for l in given) \
                else "Done, I've forgotten it."
        if not done and res.get("ok") and TELL_WHEN.search(asked) and given and all(WATCH_LINE.match(l) for l in given) \
                and all("(ok: watching" in str(d) for d in res.get("done") or ()):
            done = "I'm watching, and I'll tell you when it happens."
        if not done and res.get("ok") and SHOW_ONLY.search(asked) and not SHOW_ALSO_DOES.search(asked) and given and all(
                INK_LINE.match(l) for l in given):
            done = "It's marked on your screen."  # (a request only to show something, shown: no turn to say so)
        if not done and res.get("ok") and SNAP_ONLY.search(asked) and not SHOW_ALSO_DOES.search(asked) and given \
                and all(INK_LINE.match(l) or SNAP_LINE.match(l) for l in given) and any(SNAP_LINE.match(l) for l in given):
            done = "The screenshot is saved in your Screenshots folder and copied."
        if not done or not res.get("ok") or res.get("finished"):
            return res
        if said_by_model and ASKS_ANSWER.search(self.request or self.user_text):  # (not "tell me when": its watch is the end)
            res["next"] = "The user asked a question: read the answer in the screen text and call finish with it."
            return res
        reported = " ".join([*(res.get("read") or []), *(str(d) for d in res.get("done") or [])]).casefold()
        inked = bool(lines) and all(INK_LINE.match(str(l)) or INK_CLEAR.match(str(l))
                                    for l in (lines.splitlines() if isinstance(lines, str) else lines))
        if expect and not inked and not (expect.casefold() in reported and any(re.match(r"\s*(?:run|media)\b", str(l), re.I)
                                                                 for l in (lines.splitlines() if isinstance(lines, str) else lines or ()))) \
                and not await self._shows(expect):  # (a file a command made is in its report before a window redraws)
            res["next"] = (f"Not finished yet: {expect!r} isn't newly on screen. Look at what is there now, and go on "
                           "(or call finish if the request is done all the same).")
            return res
        self._as_expected = bool(expect)  # what the model said would appear has appeared
        try:
            before = self.finish_rejections
            fin = await self.tool_finish(summary=done)
        finally:
            self._as_expected = False
        if fin.get("status") != "confirmed" and not has_consequence(self.request or self.user_text) \
                and not any(CONSEQUENCE.search(a) for a in self.acted):
            self.finish_rejections = before  # (said with a step on the way, like "Opened the list": no reason to stop)
            res["next"] = f"Not finished yet ({fin.get('why') or 'that was a step on the way'}). Go on with the request."
            return res
        if fin.get("status") == "confirmed":
            res.pop("screen", None)
            res["finished"] = "Done and shown to the user. Say nothing more."
        else:
            res["next"] = fin.get("next") or fin.get("why")
        return res

    async def _board_after(self, before: dict, cells: list[str]) -> dict:
        """After a move on a board: did it happen, and the board once the other side has answered (up to ~1.5 s)."""
        from . import board as boards

        drop = getattr(self.s, "invalidate_elements", None)
        if drop is not None:
            drop()
        after = boards.read_board(await self._read_elements(fresh=True) or [])
        if after is None:
            return {}
        if len(cells) >= 2 and not boards.changed(before, after, cells):
            return {"move": "That move didn't happen: the board is just as it was, so it isn't allowed here. Look at the "
                            "board below and choose another, legal move.", "board": boards.render(after)}
        mine, end = after, time.monotonic() + 1.5
        while time.monotonic() < end:  # the other side's reply
            await asyncio.sleep(0.15)
            if drop is not None:
                drop()
            now = boards.read_board(await self._read_elements(fresh=True) or [])
            if now and now != mine:
                after = now
                await asyncio.sleep(0.1)
                break
        return {"board": "Board now (after any reply): " + boards.render(after)}

    async def _shows(self, expect: str) -> bool:
        """Are these words on screen (waiting while the page is still opening)?"""
        want = expect.casefold().split()
        end = time.monotonic() + EXPECT_WAIT_S
        old = getattr(self, "_seen_before", None) or set()  # words that were there already prove nothing
        while True:
            seen = re.sub(r"\W+", " ", " ".join((await self._snapshot(fresh=True) or set()) - old).casefold())
            hits = [re.sub(r"\W+", " ", w).strip() for w in want]
            hits = [w for w in hits if w]
            if not hits or " ".join(hits) in seen or sum(w in seen for w in hits) >= max(1, round(0.8 * len(hits))):
                return True
            if time.monotonic() > end:
                return False
            await asyncio.sleep(0.08)

    async def _do_act(self, lines: list[str] | str = ()) -> dict:
        """Every action follows policy.py: don't abandon the task, check the effect, and never
        repeat a failure a third time. Silent when things go right."""
        if isinstance(lines, str):
            lines = [l for l in lines.splitlines() if l.strip()]
        else:
            lines = list(lines or ())
        asked = self.request or self.user_text or ""
        if MEMO_ASK.search(asked):
            doing = [l for l in lines if not (MEMO_LINE.match(l) or READ_LINE.match(l) or NOTE_LINE.match(l))]
            if doing:  # only to keep or let go of a fact: nothing is done to the app
                return {"ok": False, "error": f"{doing[0].strip()[:60]!r} would change the app, and the request only asks "
                        'to remember or forget something: remember "..." / forget "..."; nothing was done'}
        if TELL_WHEN.search(asked):
            doing = [l for l in lines if not (WATCH_LINE.match(l) or READ_LINE.match(l) or NOTE_LINE.match(l)
                                              or WAIT_LINE.match(l) or SCROLL_LINE.match(l))]
            if doing:  # only to be told: nothing is done to the app
                return {"ok": False, "error": f"{doing[0].strip()[:60]!r} would change the app, and the request only asks to "
                        'be told when something happens: watch "words" / watch downloads; nothing was done'}
        if SHOW_HOW.search(asked):
            doing = [l for l in lines if not (GUIDE_LINE.match(l) or INK_LINE.match(l) or INK_CLEAR.match(l) or SNAP_LINE.match(l)
                                              or READ_LINE.match(l) or NOTE_LINE.match(l) or WAIT_LINE.match(l)
                                              or SCROLL_LINE.match(l))]
            if doing:  # the user is learning it: they do every step themselves
                return {"ok": False, "error": f"{doing[0].strip()[:60]!r} would do it for the user, and they asked to be shown "
                        'how: guide @"target" "Click ..." points at the step and waits for their own click; nothing was done'}
        if (SHOW_ONLY.search(asked) or SNAP_ONLY.search(asked)) and not SHOW_ALSO_DOES.search(asked):
            moving = [l for l in lines if not (INK_LINE.match(l) or INK_CLEAR.match(l) or SNAP_LINE.match(l)
                                               or READ_LINE.match(l) or NOTE_LINE.match(l) or WAIT_LINE.match(l))]
            if moving:  # only to show or to take a picture: nothing in the app is pressed, typed or dragged
                return {"ok": False, "error": f"{moving[0].strip()[:60]!r} would change the app, and the request only asks "
                        'to show something or take a picture: use circle, box, underline, highlight, arrow or label @"target" '
                        "(drawn on top of the screen) and screenshot; nothing was done"}
        if lines and all(PLAY_BEST.match(l) for l in lines):
            return await self._play_best(until_over=any(PLAY_BEST.match(l).group(1) for l in lines))
        if len(lines) > 1 and PLAY_BEST.match(lines[-1]) and not any(PLAY_BEST.match(l) for l in lines[:-1]):
            first = await self._act(lines[:-1])  # ("bring its window forward, then play")
            return await self._play_best(until_over=bool(PLAY_BEST.match(lines[-1]).group(1))) if first.get("ok") else first
        written = len(lines)  # ("press right 63 times" is one line: its presses aren't counted against the limit)
        lines = together(picked_together([inner_quotes(l) for l in typed_into(times(lines))]))
        if not lines:
            return {"ok": False, "error": "no lines"}
        if written > (48 if any(drawing.is_drawing(l) for l in lines) else MAX_LINES) or len(lines) > MAX_PRESSES:
            return {"ok": False, "error": f"too many lines in one act ({written}, {len(lines)} counted out); at most {MAX_LINES} ({MAX_PRESSES} presses). "
                                          "Nothing was done: split it into smaller batches."}
        if all(SCROLL_LINE.match(l) or READ_LINE.match(l) or re.match(r"\s*wait\b", l, re.I) for l in lines) \
                and any(SCROLL_LINE.match(l) for l in lines) and not any(UNTIL.match(l) for l in lines):
            self._scrolls += 1
            end, text = self._given.get(_address(await self._snapshot(recent=True) or set()), (0, ""))
            if self._scrolls > 2 and text and self._page_text and (end >= len(self._page_text[1]) or self._scrolls > 4):
                return {"ok": False, "error": "Scrolling shows nothing you don't have: you were given the text of this page. "
                        f"Take what is needed from it and do the next step; a control further down is clicked by its name "
                        f"(Skyhand brings it into view). The request is: {request_short(self.request)}"}
        else:
            self._scrolls = 0
        loop = next((i for i, l in enumerate(lines) if UNTIL.match(l)), None)
        if loop is not None:
            return await self._until(lines, loop)
        # (Where the site itself failed, loading it again is the cure, not leaving the task.)
        why_batch = harness.check_act_batch(
            [l for l in lines if not (self._stumbles and RELOAD_KEY.match(l))], scope=getattr(self, "scope", None), request=self.request or self.user_text,
            unsaved=getattr(self, "unsaved", False),
        )
        if why_batch:
            # A refusal is a failure too: asking again for the same thing never gets a different answer.
            refused = self.failures = getattr(self, "failures", None) or policy.FailureLog()
            refused.failed(policy.batch_key(lines), why_batch)
            if refused.give_up:
                self.stop_driving("too many refused actions in a row")
                await self.s.emit("note", text="Stopped: that step isn't allowed for this request.")
                why_batch += ". That is several refusals in a row: stop and tell the user plainly what is in the way."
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
        if all(WAIT_LINE.match(l) for l in lines):
            return await self._wait_for_new(sum(int(WAIT_LINE.match(l).group(1) or 1000) for l in lines) / 1000)
        failures = getattr(self, "failures", None) or policy.FailureLog()
        self.failures = failures
        key = policy.batch_key(lines)
        direct = all(MEDIA_LINE.match(l) or RUN_LINE.match(l) or READ_LINE.match(l) or NOTE_LINE.match(l)
                     or INK_LINE.match(l) or INK_CLEAR.match(l) or SNAP_LINE.match(l) or GUIDE_LINE.match(l)
                     or WATCH_LINE.match(l) or MEMO_LINE.match(l) for l in lines)
        # (a command or a player reports its own result: the window's last reading will do, not a fresh one of ~0.35 s)
        before = await (self._page_in() if any("@" in l for l in lines)
                        else self._snapshot(recent=True) if direct else self._snapshot(fresh=True))
        self._seen_before = before
        screen = policy.screen_key(before)
        why = failures.blocked(key, screen)
        if why:
            # Asked for again and again, it would go on like this until the time is up.
            failures.in_a_row += 1
            if failures.in_a_row >= policy.FAILURES_TO_STOP + 2:
                self.stop_driving("the same refused step over and over")
                self.authorize(False)
                await self.s.emit("note", text="Stopped: I kept getting stuck on the same step.")
                return {"ok": False, "error": "Stopped: the same step failed again and again. No more tools: tell the user "
                        "in one sentence what is in the way."}
            there = self._controls()
            return {"ok": False, "error": f"this failed {policy.REPEAT_FAILURES} times on this same screen ({why[:160]}). "
                    "Don't repeat it: look at what the page says and try a different way."
                    + (f" What can be clicked now: {there}" if there else "")}
        # Going in circles is the same step on the same screen; the same step on a new screen each time (Continue on
        # each new level, Next on each new page) is progress.
        self._batches = [*self._batches[-11:], (key, screen)]
        if self._batches.count((key, screen)) > ROUNDS and not MORE_THAN_ONCE.search(self.request or self.user_text) \
                and not all(PLAY_KEY.match(l) or SCROLL_LINE.match(l) or re.match(r"\s*wait\b", l, re.I) for l in lines):
            res = {"ok": False, "error": f"you have done exactly this {self._batches.count((key, screen)) - 1} times already on this screen "
                   "and are going in circles. Read what the page says now and do something different (another control, "
                   "another way), or tell the user plainly what stands in the way."}
        else:
            res = await self._act(lines, before=before)
        no_progress = bool(res.pop("no_progress", False))
        if res.get("fatal"):
            await self._abort_live(str(res.get("error") or "action failed"))
        if res.get("ok") and not no_progress:
            failures.worked()
        elif res.get("ok") and self._last_found is not None and self._last_found.role == "square":
            # A move on a drawn board that didn't happen: in a game that is a wrong move, not a stuck screen.
            res["changed"] = ("That move didn't happen: the piece isn't on that square, or the move isn't allowed. Look at the "
                              "board in the picture again (and the moves listed beside it), then make another move.")
        elif res.get("ok"):
            # Keep the first "nothing changed" as a normal result (the page may still be drawing),
            # but learn from it: a repeated or different no-op batch must not loop forever.
            failures.failed(key, str(res.get("changed") or "the screen did not change")[:200], screen)
            if failures.give_up:
                self.stop_driving("too many failed actions in a row")
                res["ok"] = False
                res["error"] = ("Nothing changed after several actions in a row: stop and tell the user "
                                "plainly what is in the way.")
                await self.s.emit("note", text="Stopped: several actions in a row didn't work.")
        else:
            failures.failed(key, str(res.get("error", ""))[:200], screen)
            if failures.give_up:
                self.stop_driving("too many failed actions in a row")
                res["error"] = str(res.get("error", "")) + (" — that is several failures in a row: stop and tell the user "
                                                              "plainly what is in the way.")
                await self.s.emit("note", text="Stopped: several actions in a row didn't work.")
        return res

    async def _nearest_to_goal(self, step: str, goal: str) -> str:
        """Of several controls with the step's name, the one closest to text like the goal ("March 2027": the month
        names of a calendar), as a line with its ref; "" when nothing on screen is like the goal."""
        from .resolve import exact_matches, words

        m = REF.search(step)
        name = m and (m.group(1) or m.group(2))
        els = await self._read_elements(recent=True) or []
        same = exact_matches(name or "", els) if name else []
        want = set(words(goal))  # ("March 2027" and the calendar's "January 2027" share their year)
        like = [e for e in els if e not in same and want & set(words(str(e.get("title") or "")))]
        if len(same) < 2 or not like:
            return ""

        def gap(c: dict) -> float:
            return min(abs(c["x"] - e["x"]) + abs(c["y"] - e["y"]) for e in like)

        from .resolve import Found as Near

        b = min(same, key=gap)
        f = Near(round(b["x"] + b["w"] / 2), round(b["y"] + b["h"] / 2), f"{b.get('role')} {name!r}", "ax", 0.0, 1.0,
                 role=b.get("role", ""), box=(b["x"], b["y"], b["w"], b["h"]))
        return step[:m.start()] + "@" + self._ref(f) + step[m.end():]

    async def _press_again(self, step: str) -> dict:
        """One more of the same click or scroll, found afresh, and only as long as its effect takes."""
        before = await self._snapshot(recent=True)
        line, err = await self._resolve_line(step)
        if err:
            return {"ok": False, "error": err}
        async with self.act_lock:
            out = await self.s.live_act([line])
        status = out[-1] if out else "no result"
        if failed(status):
            return {"ok": False, "error": status}
        self.acted.append(f"{step[:160]} -> {status}"[:200])
        self.last_act_t = self.s.clock.now()
        end = time.monotonic() + self.perf.click_change_wait_s
        after = await self._snapshot(fresh=True)
        while after == before and time.monotonic() < end:
            await asyncio.sleep(0.03)
            after = await self._snapshot(fresh=True)
        return {"ok": True, "changed": "Nothing on screen changed." if after == before else "It changed."}

    async def _until(self, lines: list[str], i: int) -> dict:
        """The lines before, the repeated step until its goal shows, then the lines after."""
        step, goal = UNTIL.match(lines[i]).groups()
        done: list[str] = []
        more = getattr(self.s, "read_below", None)
        if SCROLL_LINE.match(step) and not i and more is not None:
            from .resolve import words

            text = await more(BELOW_MAX_CHARS) or ""
            part = text_around(text, goal)
            if len(words(text)) > 50 and words(goal) and not part:
                return {"ok": False, "done": [], "error": f"{goal!r} stands nowhere on this page, so scrolling won't bring it. "
                        "read gives you the page's text."}
            if part and all(READ_LINE.match(l) for l in lines[1:]):  # go straight there, and say what stands there
                self.seen_text = (self.seen_text + "\n" + text)[-200_000:]
                await self._reveal(goal)
                self.acted.append(f"{step} until {goal!r} -> ok")
                self.last_act_t = self.s.clock.now()
                return {"ok": True, "done": [f"{step} until {goal!r} (ok)"], "read": [part],
                        "next": "That is the page's text from there on: no more scrolling is needed for it."}
        if i:
            res = await self._do_act(lines[:i])
            done += res.get("done") or []
            if not res.get("ok"):
                return {**res, "done": done}
        shown, times = False, 0
        while True:
            end = time.monotonic() + (AFTER_LINE_STILL_S if i or times else 0.0)
            while True:  # what the last press brought up may still be drawing
                shown = shows_words(goal, await self._read_elements(recent=True) or [])
                if shown or time.monotonic() >= end:
                    break
                await asyncio.sleep(0.05)
                await self._read_elements(fresh=True)
            if shown or times >= UNTIL_TIMES:
                break
            self._looping = True
            try:  # the first time with every check; after that it is the same press again
                res = await (self._press_again(step) if times else self._do_act([step]))
            finally:
                self._looping = False
            if not times and not res.get("ok") and "things are called" in str(res.get("error")):
                # Several of that name (the page's "Next" and the calendar's): the one beside what is to show
                near = await self._nearest_to_goal(step, goal)
                if near:
                    step = near
                    res = await self._do_act([step])
            if not res.get("ok") or str(res.get("changed", "")).startswith("Nothing"):
                return {**res, "ok": False, "done": done,
                        "error": f"after {times} times {step!r} {goal!r} doesn't show, and it can't go further: "
                                 f"{res.get('error') or 'nothing changes any more'}"}
            times += 1
        done.append(f"{step} until {goal!r} ({times} times, {'it shows' if shown else 'it does not show'})")
        if not shown:
            return {"ok": False, "done": done, "error": f"{goal!r} doesn't show after {times} times {step!r}: is it spelled "
                    "as the screen writes it?"}
        if i + 1 == len(lines):
            return {"ok": True, "done": done, "changed": f"{goal!r} shows now.",
                    "screen": await self._screen_context(SCREEN_IN_RESULT)}
        res = await self._do_act(lines[i + 1:])
        return {**res, "done": done + (res.get("done") or [])}

    async def _wait_for_new(self, most_s: float) -> dict:
        """Wait for the screen to show something new, no longer: the result says what came."""
        t0 = time.monotonic()
        before = after = await self._snapshot(recent=True)
        if before is None:
            await asyncio.sleep(min(most_s, NEW_WAIT_S))
            return {"ok": True, "changed": "Waited."}
        while after is None or all(LINK_PREVIEW.match(l) for l in after ^ before):
            loading = any(LOADING.search(l) for l in after or ())
            if time.monotonic() - t0 >= min(most_s, LOADING_WAIT_S if loading else NEW_WAIT_S):
                break
            await asyncio.sleep(0.08)
            after = await self._snapshot(fresh=True)
        took = f"after {time.monotonic() - t0:.1f} s"
        if after == before:
            return {"ok": True, "changed": f"Nothing new {took}: the page is not loading, so act on what is there."}
        self._after = after = await self._page_in() or after
        self.seen_text = (getattr(self, "seen_text", "") + "\n" + "\n".join(self._as_read(after - before)))[-200_000:]
        self._screen_text_cache = None
        return {"ok": True, "changed": f"{self._describe_change(before, after)} ({took})",
                "screen": await self._screen_context(SCREEN_IN_RESULT)}

    async def _act(self, lines: list[str], *, before: set[str] | None = None) -> dict:
        """Carry out the lines; what a "read" among them saw comes back with the result, even of a failed one."""
        self._reads: list[str] = []
        self._act_found = {}
        self._read_most = max(READ_IN_ACT_CHARS, WHOLE_LIST_CHARS // max(1, sum(bool(READ_LINE.match(l)) for l in lines)))
        res = await self._act_lines(lines, before=before)
        keys = {m.group(1).lower() for l in lines if (m := PLAY_KEY.match(l))}
        if keys and all(PLAY_KEY.match(l) or re.match(r"\s*wait\b", l, re.I) for l in lines) and res.get("ok"):
            if str(res.get("changed", "")).startswith("Nothing"):  # a game or a viewer: another key may well do something
                others = ", ".join(sorted({"up", "down", "left", "right"} - keys)) or "a few of them, one at a time"
                res["changed"] = (f"Nothing moved: {', '.join(sorted(keys))} do nothing in this position. Don't start over: look at the "
                                  f"newest frame and press another one ({others}), then go on.")
            res.pop("no_progress", None)
        if any(drawing.is_drawing(l) for l in lines) and (where := self._square_note()):
            res["square"] = where
        if self._notes:  # they stay in front of it until the task is done
            res["notes"] = "\n\n".join(self._notes)[-NOTES_CHARS:]
            if any(NOTE_LINE.match(l) for l in lines):
                for big in ("further_down", "screen"):  # the note is what was wanted from this page
                    res.pop(big, None)
        if self._reads:
            res["read"] = self._reads
            if all(READ_LINE.match(l) or NOTE_LINE.match(l) or re.match(r"\s*wait\b", l, re.I) for l in lines):  # only looked: that nothing changed is no failure
                res.pop("changed", None)
                res.pop("no_progress", None)
        return res

    def _theirs(self, now: set[str]) -> bool:
        """Is the page in front one the user had open (not a blank tab, nor a site Skyhand went to itself)?"""
        address = _address(now)
        return " = " in address and _site(address) not in self._mine and "newtab" not in address

    async def _name_box_ready(self) -> None:
        """A menu's entry was clicked and words come next ("New folder", its name): they go into a box that is
        only just opening, and the first letters typed before it is there are lost."""
        end = time.monotonic() + AFTER_LINE_WAIT_S
        while time.monotonic() < end:
            els = await self._read_elements(fresh=True) or []
            if any(e.get("focused") and e.get("role") in TEXT_ROLES for e in els):
                return
            if not any(e.get("focused") for e in els) and time.monotonic() > end - AFTER_LINE_WAIT_S + 1.0:
                return  # this app doesn't say who has the keyboard
            await asyncio.sleep(0.05)

    async def _suggestions_in(self, before: set[str] | None) -> None:
        """Enter takes the first suggestion: pressed before the list has come, it takes the wrong one or nothing."""
        end = time.monotonic() + SUGGEST_WAIT_S
        while before is not None and time.monotonic() < end:
            now = await self._snapshot(fresh=True) or set()
            if sum(not FIELD_LINE.match(l) and not LINK_PREVIEW.match(l) for l in now - before) >= 2:
                return
            await asyncio.sleep(0.05)

    async def _fill(self, line: str) -> tuple[str, str]:
        """Type a table into a grid whose cells are called A1, B3...: (what was done, what went wrong)."""
        from ..act.uia_win import column_after

        first, top, body = FILL_LINE.match(line).groups()
        body = body.strip().strip('"').replace("\\n", "\n")
        rows = [[c.strip() for c in row.strip().strip("|").split("|")] for row in body.split("\n") if row.strip()]
        rows = own_rows(rows, int(top))
        want = {f"{column_after(first.upper(), j)}{int(top) + i}": cell
                for i, row in enumerate(rows) for j, cell in enumerate(row)}

        def cells(els) -> dict[str, dict]:
            return {e["title"]: e for e in els or [] if e.get("role") == "AXCell" and e.get("title") in want}

        known = "\n".join([self.request, self.user_text, self.seen_text])
        unread = [c for row in rows for c in row if not c.startswith("=") and len(re.sub(r"\D", "", c)) >= 3
                  and any(not on_screen(v, known) for v in values(c))]
        if unread and unread != self._unread:  # said once; sent again unchanged, it is typed, and the user hears of it
            self._unread = unread
            return "", ("nothing was typed: these figures are in nothing you have read: " + ", ".join(unread[:12])
                        + ". Open and read the page that has them, and copy them exactly. What can be worked out goes in as a formula.")
        if not unread:
            self._unread = []  # what was refused before has been put right
        await self._page_in()  # (its tab may have come to the front only now)
        there, end = cells(await self._read_elements(fresh=True)), time.monotonic() + AFTER_LINE_WAIT_S
        while not there and time.monotonic() < end:  # the sheet has only just come to the front
            await asyncio.sleep(0.1)
            there = cells(await self._read_elements(fresh=True))
        if not there:
            return "", f"there is no cell {first.upper()}{top} on screen: is the spreadsheet in front?"
        held = [f"{k} ({str(c.get('value'))[:30]!r})" for k, c in there.items() if c.get("value") and k not in self._filled]
        if held and not ASKS_TO_REPLACE.search(self.request or self.user_text):
            return "", ("nothing was typed: these cells already hold something the user did not ask to replace: " + ", ".join(held[:6])
                        + ". Start at the first empty row or column instead.")
        put = 0
        for i, row in enumerate(rows):
            cell = there.get(f"{first.upper()}{int(top) + i}")
            if cell is None:
                return f"fill: {put} rows (ok)", f"row {int(top) + i} isn't on screen: scroll down and fill the rest from there"
            lines = [f"click {round(cell['x'] + cell['w'] / 2)} {round(cell['y'] + cell['h'] / 2)}"]
            for j, text in enumerate(row):
                # (Opened with F2, as every spreadsheet does: not all of them notice words typed on a closed cell.)
                if text:
                    was = there.get(f"{column_after(first.upper(), j)}{int(top) + i}") or {}
                    lines += (["press delete"] if was.get("value") else []) + ["press f2"]
                    lines.append('type "' + text.replace("\\", "\\\\").replace('"', '\\"') + '"')
                lines.append("press tab" if j + 1 < len(row) else "press enter")
            bad = next((o for o in await self.s.live_act(lines) if failed(o)), "")
            if bad:
                return f"fill: {put} rows (ok)", f"row {int(top) + i}: {bad}"
            put += 1
        self._filled = {**self._filled, **want}
        self._wrote_at = _address(await self._snapshot(recent=True) or set())
        await asyncio.sleep(self.perf.dismiss_settle_s)
        now = cells(await self._read_elements(fresh=True))
        plain = lambda t: re.sub(r"[\s,.']", "", str(t)).casefold()  # noqa: E731  (12,500 and 12500 are the same)

        def not_taken() -> list[str]:
            """Cells that hold something else; a formula that shows as (part of) itself was not worked out."""
            held = {k: str(now[k].get("value") or "") for k in want if k in now}
            return [k for k, v in held.items() if (v.startswith("=") or not v if want[k].startswith("=") else plain(v) != plain(want[k]))]

        for k in not_taken()[:12]:  # a keystroke got lost: that cell once more
            c = now[k]
            await self.s.live_act([f"click {round(c['x'] + c['w'] / 2)} {round(c['y'] + c['h'] / 2)}", "press delete", "press f2", "wait 60",
                                   'type "' + want[k].replace("\\", "\\\\").replace('"', '\\"') + '"', "wait 60", "press enter"])
        if not_taken():
            await asyncio.sleep(self.perf.dismiss_settle_s)
            now = cells(await self._read_elements(fresh=True))
        wrong = [f"{k} holds {str(now[k].get('value') or '')!r}, not {want[k]!r}" for k in not_taken()]
        shown = "; ".join(f"{k} = {now[k].get('value') or ''}" for k, v in want.items() if k in now and v.startswith("="))
        status = f"fill: {put} rows (ok)" + (f" (worked out: {shown[:600]})" if shown else "")
        return status, ("some cells took something else: " + "; ".join(wrong[:6])) if wrong else ""

    async def _set(self, line: str) -> tuple[str, str]:
        """Move a slider to a value, with its arrow keys, reading it after each step: (what was done, what went wrong)."""
        name, ref, want = SET_LINE.match(line).groups()
        given = (getattr(self, "refs", None) or {}).get(ref) if ref else None  # set @t3 "73": the one found before
        if ref and given is None:
            return "", f"@{ref} isn't a ref Skyhand gave: use the name, set @\"name\" {want}"
        name = given.label if given is not None else name
        name = name.strip().rstrip(":").strip() or name  # written as the label reads ("Volume:"): the control is "Volume"
        name = re.sub(r"\s*[:=]\s*-?[\d.,]+\s*%?$", "", name).strip() or name  # "Volume: 10": its name, with what it holds now
        from .setters import wanted_date

        if re.fullmatch(r"\d{1,2}", want.strip()):  # a count behind +/− buttons ("Adults" 2), unless it is a slider
            f0 = given or await self.resolver.find(name, wait_s=0.0, strict=True) or await self._one_control(name)
            if f0 is None or f0.role != "AXSlider":
                status, err = await self._set_count(name, int(want))
                if f0 is not None or not err.startswith("no + button"):
                    return status, err
                # (neither a count nor, a moment ago, a slider by that name: a list just closing can hide it; the
                # slider is looked for below with the usual wait)
        if (day := wanted_date(want)) is not None:
            return await self._set_date(name, day)
        f = given or await self.resolver.find(name, wait_s=self.perf.click_wait_strict_s, strict=True) \
            or await self._one_control(name)
        if f is None or f.role != "AXSlider":
            return "", f"there is no slider called {name!r} on screen"
        goal = slider_value(want)
        if goal is None:
            return "", f"{want!r} isn't a value a slider can be set to (a number or a time)"

        async def now() -> float | None:
            sliders = [e for e in await self._read_elements(fresh=True) or [] if e.get("role") == "AXSlider"]
            for e in sliders:
                if abs(e["x"] + e["w"] / 2 - f.x) < 400 \
                        and str(e.get("title")).strip().rstrip(":").casefold() == name.split(" near ")[0].casefold():
                    return slider_value(str(e.get("value") or ""))
            for e in sliders:  # (named otherwise in the list: the slider at the very spot it was found)
                if e["x"] <= f.x <= e["x"] + e["w"] and e["y"] <= f.y <= e["y"] + e["h"]:
                    return slider_value(str(e.get("value") or ""))
            return None

        setter = getattr(self.s, "set_slider", None)
        if setter is not None:  # set as its app sets it, at once: exact, no keys (a standard slider of any app or page)
            shown = await now()
            got = await setter(f.x, f.y, None)
            # (only where its own number is the one it shows: a time slider may count in other units)
            if got.get("ok") and shown is not None and abs(float(got["before"]) - shown) < 1e-6:
                got = await setter(f.x, f.y, goal)
                if got.get("ok"):
                    end = time.monotonic() + 0.6
                    while time.monotonic() < end:
                        await asyncio.sleep(0.05)
                        if (last := await now()) is not None and abs(last - goal) < 1e-6:
                            self.last_act_t = self.s.clock.now()
                            return f"set {name} to {want} (directly; it shows {last:g})", ""
                elif "outside its range" in str(got.get("why")):
                    return "", f"{name}: {got['why']}"
        out = await self.s.live_act([f"click {f.x} {f.y}"])
        if failed(out[-1]):
            return "", out[-1]
        last, key, steps = await now(), None, 0
        while last is not None and steps < SLIDER_STEPS and abs(last - goal) > 1e-9:
            key = key or ("right" if goal > last else "left")
            await self.s.live_act([f"press {key}"])
            steps, was, last = steps + 1, last, await now()
            if last == was or last is None:
                break  # at the end of its range
            if (key == "right") == (last > goal) and last != goal:
                break  # gone past it: the nearest step beyond is kept
        self.last_act_t = self.s.clock.now()
        return f"set {name} (now {last if last is not None else 'unknown'}, after {steps} steps)", "" if last is not None else "its value can't be read"

    async def _set_count(self, name: str, want: int) -> tuple[str, str]:
        """Press a count's + or − until it shows the number, reading it after each press."""
        from .popups import meant
        from .setters import count_shown

        async def controls():
            els = await self._read_elements(fresh=True) or []
            plus = next(iter(meant(f"add {name}", els)), None)
            minus = next(iter(meant(f"remove {name}", els)), None)
            return els, plus, minus

        els, plus, minus = await controls()
        if plus is None:
            return "", (f"no + button for {name!r} on screen: open what shows the count first (often a button with the "
                        f"current number, like \"1 passenger\"), then set @\"{name}\" {want} again")
        now, presses = count_shown(els, plus, minus, name), 0
        if now is None:
            return "", f"the number for {name!r} can't be read on screen; use its + and − buttons by name"
        while now != want and presses < 15:
            button = plus if now < want else minus
            if button is None:
                return "", f"{name!r} shows {now} and has no − button to lower it"
            out = await self.s.live_act([f"click {round(button['x'] + button['w'] / 2)} {round(button['y'] + button['h'] / 2)}"])
            if failed(out[-1]):
                return "", out[-1]
            presses += 1
            await asyncio.sleep(0.08)
            was = now
            els, plus2, minus2 = await controls()
            plus, minus = plus2 or plus, minus2 or minus
            now = count_shown(els, plus, minus, name)
            if now is None or now == was:
                return "", f"{name!r} stayed at {was} after a press: it may be at its limit"
        self.last_act_t = self.s.clock.now()
        if now != want:
            return "", f"{name!r} shows {now}, not {want}"
        return f"set {name} to {want} ({presses} presses)", ""

    async def _set_date(self, name: str, day) -> tuple[str, str]:
        """Open a date field and pick the day in its calendar, turning months with its own arrow."""
        from .popups import meant
        from .resolve import plain
        from .setters import day_control, day_under_heading, months_shown, side_arrows, wanted_date

        f = await self.resolver.find(name, wait_s=self.perf.click_wait_strict_s, strict=True)
        if f is None:
            return "", f"could not find {name!r} on screen"
        out = await self.s.live_act([f"click {f.x} {f.y}"])
        if failed(out[-1]):
            return "", out[-1]
        await asyncio.sleep(0.3)  # the calendar opens
        target = datetime.date(day.year, day.month, 1)
        named = getattr(self.s, "named", None)  # asked of the app by name: a heavy page needn't be read whole

        async def by_name(words: str) -> list[dict]:
            return [e for e in (await named(words) if named else []) if e.get("role") != "AXTextField"]

        async def look() -> tuple[dict | None, list[dict]]:
            hit = day_control(await by_name(f"{day:%B} {day.day}, {day.year}"), day)
            if hit is not None:
                return hit, []
            els = await self._read_elements(fresh=True) or []
            if not months_shown(els):
                els = els + await by_name(" 1, 20")  # each shown month's first day, named in full
            return day_control(els, day) or day_under_heading(els, day), els

        waited = 0
        for turn in range(25):
            cell, els = await look()
            while cell is None and not months_shown(els) and waited < 6:  # still opening
                waited += 1
                await asyncio.sleep(0.25)
                cell, els = await look()
            for _ in range(4):  # a calendar slides into place as it opens: click where the day has come to rest
                if cell is None:
                    break
                await asyncio.sleep(0.12)
                again, _els = await look()
                if again is not None and abs(again["x"] - cell["x"]) <= 2 and abs(again["y"] - cell["y"]) <= 2:
                    break
                cell = again
            if cell is not None:
                def fields(rows):  # the date fields and what they show: (title, value)
                    return [(str(e.get("title") or ""), str(e.get("value") or "")) for e in rows or []
                            if e.get("role") == "AXTextField" and e.get("value") and wanted_date(str(e.get("value")), day)]

                had = fields(await self._read_elements(recent=True))
                out = await self.s.live_act([f"click {round(cell['x'] + cell['w'] / 2)} {round(cell['y'] + cell['h'] / 2)}"])
                if failed(out[-1]):
                    return "", out[-1]
                self.last_act_t = self.s.clock.now()
                await asyncio.sleep(0.15)
                now = await self._read_elements(fresh=True) or []
                shown_now = [str(e.get("value") or "") for e in now
                             if e.get("role") == "AXTextField" and plain(e.get("title")) == plain(name) and e.get("value")]
                dates = [wanted_date(v, day) for v in shown_now]  # (a page may keep a hidden copy of the field)
                shows = shown_now[0] if shown_now else ""
                if dates and day not in dates and all(d is not None for d in dates):
                    return "", (f"{name!r} shows {shows!r} after the click, not {day:%a, %b} {day.day}: set it again "
                                "or click that day by its full name")
                if day not in dates:
                    # The calendar may have been filling another of its fields (the first date, still empty):
                    # the day landed there
                    went = [t for t, v in fields(now) if plain(t) != plain(name) and wanted_date(v, day) == day
                            and (t, v) not in had]
                    if went:
                        return "", (f"the day went into {went[0]!r}, not {name!r}: that calendar fills {went[0]!r} "
                                    f"first. Set {went[0]!r} to its own date first, then {name!r}.")
                return (f"set {name} to {day:%A, %B} {day.day}, {day.year} (in its calendar; if the calendar is still open, "
                        "set the other date or click its Done)"), ""
            shown = months_shown(els)
            if not shown:
                return "", (f"no calendar with month names opened from {name!r}: type the date into it, or click its "
                            "calendar's days by name")
            if any(d == target for d, _ in shown):  # its month is open but the day isn't listed: turning won't help
                return "", (f"{day:%B %Y} is open in {name!r}'s calendar but its day {day.day} isn't listed: click "
                            f"@\"{day.day}\" under {day:%B} by name")
            later = target > shown[-1][0]
            arrows = (meant("next" if later else "previous", els) or side_arrows(els, [e for _, e in shown], later)
                      or meant("next" if later else "previous", await by_name("next" if later else "previous")))
            if not arrows:
                return "", f"the calendar shows {shown[0][0]:%B %Y} and has no arrow to turn to {day:%B %Y}"
            head = shown[-1][1] if later else shown[0][1]
            arrow = min(arrows, key=lambda e: abs(e["x"] - head["x"]) + abs(e["y"] - head["y"]))  # the calendar's own
            trail = (f"shows {', '.join(f'{d:%b %Y}' for d, _ in shown)}; pressed "
                     f"{arrow.get('title') or arrow.get('role')!r} at {arrow['x']},{arrow['y']}")
            out = await self.s.live_act([f"click {round(arrow['x'] + arrow['w'] / 2)} {round(arrow['y'] + arrow['h'] / 2)}"])
            if failed(out[-1]):
                return "", out[-1]
            await asyncio.sleep(0.12)
        return "", f"{day:%B %Y} didn't show in {name!r}'s calendar ({locals().get('trail', '')})"

    async def _sort(self, line: str) -> tuple[str, str]:
        """Put the rows of the table Skyhand filled in into order by one column. Only that table: in one
        of the user's, what a cell shows may be a formula, which typing it again would destroy."""
        by, how = SORT_LINE.match(line).groups()
        split = {k: re.fullmatch(r"([A-Z]+)(\d+)", k).groups() for k in self._filled}
        cols = sorted({c for c, _ in split.values()}, key=lambda c: (len(c), c))
        rows = sorted({int(r) for _, r in split.values()})
        by = by.upper()
        if by not in cols or len(rows) < 2:
            return "", ("sort works on a table you filled in during this request, by one of its columns. For another table use "
                        "the app's own sorting (its Data menu, or a right click on the column)")
        await self._page_in()

        async def on_sheet() -> dict[str, str]:
            return {e["title"]: str(e.get("value") or "") for e in await self._read_elements(fresh=True) or []
                    if e.get("role") == "AXCell" and e.get("title") in self._filled}

        shown, end = await on_sheet(), time.monotonic() + AFTER_LINE_WAIT_S
        while not any(shown.get(f"{by}{r}") for r in rows) and time.monotonic() < end:
            await asyncio.sleep(0.1)
            shown = await on_sheet()
        if not any(shown.get(f"{by}{r}") for r in rows):
            return "", f"not sorted: column {by} of your table can't be seen. Is the spreadsheet in front?"

        def figure(r: int) -> float | None:  # (as `shown` has it now)
            text = re.sub(r"[\s,]", "", shown.get(f"{by}{r}", ""))
            return float(text) if re.fullmatch(r"-?\d+(?:\.\d+)?", text) else None

        blank = [f"{by}{r} = {shown.get(f'{by}{r}', '')!r}" for r in rows[1:] if figure(r) is None]
        if blank and len(blank) < len(rows) - 1:
            return "", f"not sorted: some rows have no figure there ({', '.join(blank[:4])}). Put those right first"
        if figure(rows[0]) is None and any(figure(r) is not None for r in rows[1:]):
            rows = rows[1:]  # the first row is the headings
        numbers = all(figure(r) is not None for r in rows)
        order = sorted(rows, key=figure if numbers else lambda r: shown.get(f"{by}{r}", "").casefold(),
                       reverse=bool(DOWNWARDS.search(how or "")))

        def moved(text: str, old: int, new: int) -> str:  # its own row's cells go along with it
            return re.sub(rf"\b([A-Z]{{1,2}}){old}\b", rf"\g<1>{new}", text) if text.startswith("=") else text

        table = "\n".join(" | ".join(moved(self._filled.get(f"{c}{old}", ""), old, new) for c in cols)
                          for new, old in zip(rows, order))
        status, err = await self._fill(f'fill @"{cols[0]}{rows[0]}" {table}')
        if not err and numbers:
            shown = await on_sheet()
            now = [figure(r) for r in rows]
            if None not in now and now not in (sorted(now), sorted(now, reverse=True)):
                return "", f"column {by} is still not in order: {now[:5]}... Sort it again"
        return status.replace("fill:", f"sorted by {by}:", 1), err

    @staticmethod
    def _only_field(els: list[dict]) -> dict | None:
        """The page's text field, when there is exactly one: words to be typed can only be meant for it."""
        from .click_guard import page_of

        bar, page = page_of(els)
        fields = [e for e in els if e.get("role") in TEXT_ROLES and e is not bar and e.get("w", 0) > 0 and e.get("h", 0) > 0
                  and e.get("enabled", True) is not False and not ADDRESS_BAR.search(str(e.get("title") or ""))
                  and (bar is None or page is None or e.get("y", 0) >= page["y"])]
        return fields[0] if len(fields) == 1 else None

    async def _note(self, what: str, was: set[str] | None) -> str:
        """Take down these facts from the whole page in front, however long it is; why not, or ""."""
        from . import notes

        await self._arrived(was)
        more, provider = getattr(self.s, "read_below", None), getattr(self.decider, "provider", None)
        page = (await more(notes.PAGE_CHARS) if more is not None else "") or await self._screen_context(READ_MAX_CHARS)
        if not page.strip():
            return "there is no text on this screen to take notes from"
        self.seen_text = (self.seen_text + "\n" + page)[-200_000:]
        title = next((str(e.get("title")) for e in await self._read_elements(recent=True) or [] if e.get("role") == "document"
                      and e.get("title")), "this screen")
        try:
            text, bad = await notes.take(provider, what, page, self.request, "\n\n".join(self._notes)) if provider is not None else ("", [])
        except Exception as exc:
            self.metrics.errors.append(f"note: {exc}"[:200])
            text, bad = "", []
        if not text:
            return f"couldn't take that down from {title!r}: use read and pick it out yourself"
        self._notes.append(f"[Noted from {title}: {what}]\n{text}" + (f"\n({len(bad)} lines left out: not on the page)" if bad else ""))
        return ""

    async def _read_here(self, was: set[str] | None) -> str:
        """The text of the page or window the line before brought up (was: the screen before that line)."""
        await self._arrived(was)
        self._screen_text_cache = None
        text = await self._rest_of_page("", give=True) or await self._screen_context(self._read_most)
        if any(CELL_LABEL.match(f"AXCell {str(e.get('title'))!r}") for e in await self._read_elements(recent=True) or []
               if e.get("role") == "AXCell"):
            text = "(This is a spreadsheet: its cells are called A1, B1, A2... Use fill to write into it.)\n" + text
        return text if len(text) <= self._read_most else text[:self._read_most] + " (there is more)"

    async def _arrived(self, was: set[str] | None) -> None:
        """Wait until what the line before opened is there (was: the screen before that line)."""
        end = time.monotonic() + self.perf.click_change_wait_s
        while was is not None and time.monotonic() < end:
            now = await self._snapshot(fresh=True)
            if now is not None and any(not LINK_PREVIEW.match(l) for l in now ^ was):
                break
            await asyncio.sleep(0.04)
        await self._page_in()

    async def _act_lines(self, lines: list[str], *, before: set[str] | None = None) -> dict:
        done: list[str] = []
        typed: list[tuple] = []  # (field, text) typed in this batch since its last submit
        picking = False  # a click opened a dropdown's list: typing moves to an option, Enter chooses it
        dropdown = None  # the dropdown that click opened
        editing = selected = False  # a text field was just clicked / its text selected
        field_at = None  # the field the last click landed on (where typing goes)
        in_address_bar = False  # the browser's address bar has the keyboard
        if before is None:
            before = await self._snapshot(fresh=True)
        now = self.s.clock.now()
        last = getattr(self, "_last_batch", None)
        same_batch = bool(last) and (
            last[0] == lines or policy.batch_key(last[0]) == policy.batch_key(lines)
        )
        if (same_batch and not self._looping and now - last[1] < REPEAT_GUARD_S
                and not (last[2] and all(STEPPER.match(l) or SCROLL_LINE.match(l) for l in lines) and CALLED_AT.get() - last[1] > SEEN_FIRST_S)
                and not MORE_THAN_ONCE.search(self.request or self.user_text)
                and not all(INK_LINE.match(l) or INK_CLEAR.match(l) or GUIDE_LINE.match(l) for l in lines)):  # (it only shows)
            previous_worked = bool(last[2])
            same_screen = (getattr(self, "_last_batch_screen", None) is None
                           or policy.screen_key(before) == getattr(self, "_last_batch_screen", None))
            if previous_worked or same_screen:
                if previous_worked:
                    return {"ok": False, "error": f"already done a moment ago and it worked ({last[2][:160]}). "
                            "Not repeating it: look at the newest frame and do the next step."}
                return {"ok": False, "error": "Nothing changed after that action, so repeating the same line won't "
                        "help. Look at the newest frame/read() and fix the target or the field first."}
        cleared = await self._clear_blocker(lines)
        if cleared:
            before = await self._snapshot(fresh=True)
        page_moved = False
        effect_wait_s = 0.0
        ambiguous_click = None
        picture = self.s.ring.newest() if hasattr(self.s, "ring") else None
        drew = any(re.match(r"\s*(draw|stroke|drag)\b", l, re.I) for l in lines)
        was = None  # the screen before a line whose outcome is read next
        tool, stroked = None, False  # the drawing tool clicked last, and whether a shape was drawn with it
        typed_over = None  # the screen before words were typed into a box that suggests entries
        skip_next: set[int] = set()  # lines a direct choice has done already
        seen = await self._seen_together(lines)  # clicks on things all on screen at once: found from one look
        async with self.act_lock:
            for idx, line in enumerate(lines):
                self._last_found = None
                if idx in skip_next:
                    done.append(f"{line.strip()[:80]} (ok: done with the choice above)")
                    continue
                if NOTE_LINE.match(line):
                    err = await self._note(NOTE_LINE.match(line).group(1), was)
                    if err:
                        return {"ok": False, "done": done, "error": err}
                    done.append("note (ok)")
                    continue
                if READ_LINE.match(line):
                    self._reads.append(await self._read_here(was))
                    done.append("read (ok)")
                    continue
                if WINDOW_LINE.match(line):
                    status, err = await self._window(WINDOW_LINE.match(line).group(1))
                    if err:
                        return {"ok": False, "done": done, "error": err}
                    done.append(f"{line.strip()[:80]} ({status})")
                    self.acted.append(f"{line.strip()[:120]} -> ({status})")
                    self.last_act_t = self.s.clock.now()
                    continue
                if MEMO_LINE.match(line):
                    from . import memory

                    verb, fact = MEMO_LINE.match(line).groups()
                    if verb.lower() == "remember":
                        kept = memory.add(fact)
                        self._undo_steps = [*(getattr(self, "_undo_steps", None) or []), ("forget", kept)]
                        status = f"ok: remembered {kept!r}, on this PC, across sessions"
                    else:
                        gone = memory.forget(fact)
                        self._undo_steps = [*(getattr(self, "_undo_steps", None) or []), *(("remember", g) for g in gone)]
                        status = (f"ok: forgot {len(gone)}: " + "; ".join(repr(g[:60]) for g in gone)) if gone else \
                            f"ok: nothing kept was about {fact!r}"
                    done.append(f"{line.strip()[:80]} ({status})")
                    self.acted.append(f"{line.strip()[:120]} -> ({status})")
                    continue
                if INK_LINE.match(line) or INK_CLEAR.match(line) or SNAP_LINE.match(line) or GUIDE_LINE.match(line) \
                        or WATCH_LINE.match(line):
                    status, err = await (self._snap(line) if SNAP_LINE.match(line) else
                                         self._watch(line) if WATCH_LINE.match(line) else
                                         self._guide(line) if GUIDE_LINE.match(line) else self._ink(line))
                    if err:
                        return {"ok": False, "done": done, "error": err}
                    done.append(f"{line.strip()[:80]} ({status})")
                    self.acted.append(f"{line.strip()[:120]} -> ({status})")
                    continue
                if MEDIA_LINE.match(line) or RUN_LINE.match(line):
                    status, err = await (self._media(line) if MEDIA_LINE.match(line) else self._run(line))
                    if err:
                        return {"ok": False, "done": done, "error": err}
                    done.append(f"{line.strip()[:80]} ({status})")
                    self.acted.append(f"{line.strip()[:120]} -> ({status[:420]})")  # (whole: the report is the evidence)
                    self.last_act_t = self.s.clock.now()
                    continue
                if FILL_LINE.match(line) or SORT_LINE.match(line) or SET_LINE.match(line):
                    status, err = await (self._fill(line) if FILL_LINE.match(line) else self._sort(line) if SORT_LINE.match(line)
                                         else self._set(line))
                    if status:
                        done.append(status)
                        self.acted.append(f"{line.strip()[:120]} -> {status[:170]}")
                        self.last_act_t = self.s.clock.now()
                        self.unsaved = False
                    if err:
                        return {"ok": False, "done": done, "error": err}
                    continue
                was = await self._snapshot(recent=True) if idx + 1 < len(lines) and (
                    READ_LINE.match(lines[idx + 1]) or NOTE_LINE.match(lines[idx + 1])) else None
                if page_moved and line.strip().lower().startswith("click"):
                    await asyncio.sleep(self.perf.scroll_settle_s)
                # A line before this one may still be bringing up what this one needs (a list, a new folder).
                self._patience = AFTER_LINE_WAIT_S if idx else 0.0
                self.resolver.still_s = AFTER_LINE_STILL_S if idx else None
                text_next = idx + 1 < len(lines) and lines[idx + 1].lstrip().lower().startswith("type")
                self.resolver.wants_field = True if text_next else None
                if idx in seen:  # found in the one look before the first click: no new look (it may have hidden)
                    resolved, err = seen[idx][0], None
                    self._last_found = seen[idx][1]
                    self._ref(seen[idx][1])
                else:
                    resolved, err = await self._resolve_line(line.strip())
                if err:
                    return {"ok": False, "done": done, "error": err}
                verb = resolved.split(" ", 1)[0].lower()
                nav = self._redundant_nav(resolved, verb)
                if nav:
                    return {"ok": False, "done": done, "error": nav}
                request = self.request or self.user_text
                from .click_guard import forbid_press

                elsewhere = opens_elsewhere(resolved, request)
                if elsewhere:
                    return {"ok": False, "done": done, "error": elsewhere}
                leaving = verb == "goto" or verb == "type" and in_address_bar
                if verb == "type" and in_address_bar and needs_what_is_open(request) and self._theirs(
                        await self._snapshot(recent=True) or set()):
                    return {"ok": False, "done": done, "error": "the user needs the page in this tab. Use goto \"https://...\" "
                            "instead: it opens the address in a tab of its own."}
                if verb != "goto" and leaving and self._wrote_at and _address(await self._snapshot(recent=True) or set()) == self._wrote_at:
                    return {"ok": False, "done": done, "error": "this tab holds what you typed, and another address would wipe it. "
                            "Go to another tab first (click it, or press ctrl+t for a new one) and open the address there."}
                why = "" if self._wrote_at and re.search(r"(?:ctrl|cmd)\+t$", resolved) else forbid_press(resolved, request)
                if why:
                    return {"ok": False, "done": done, "error": why, "fatal": True}
                from .click_guard import held_back

                label = (re.sub(r"^\S+ ", "", self._last_found.label) if verb == "click" and "@" in line
                         and self._last_found is not None else "")  # (the control this very line was found as)
                hold = held_back(request, button=label if verb == "click" else "",
                                 enter_in_field=verb == "press" and resolved.lower().split()[-1] in ("enter", "return")
                                 and field_at is not None and field_at.role in ("AXTextField", "AXSearchField")
                                 and not re.search(r"\bsearch|\baddress", field_at.label, re.I))  # (Enter searches there)
                if hold:
                    return {"ok": False, "done": done, "error": hold}
                why_h = harness.check_act_line(
                    line.strip(),
                    resolved,
                    scope=getattr(self, "scope", None),
                    request=request,
                    target_label=self._last_found.label if verb == "click" and self._last_found else "",
                    unsaved=getattr(self, "unsaved", False),
                )
                if why_h and not (self._stumbles and RELOAD_KEY.match(resolved)):
                    return {"ok": False, "done": done, "error": why_h}
                if verb == "type" and in_address_bar and not looks_like_address(resolved):
                    if not WEB_SEARCH.search(request or ""):
                        return {"ok": False, "done": done, "error": "that is not a valid address (check spelling—"
                                "e.g. example.com needs its dot). Typed into the address bar it becomes a web search. "
                                "Use read() and click @\"Search\" or @\"search field\" on the page, then type there."}
                request = self.request or self.user_text
                if verb == "type" and field_at is not None and not picking and not in_address_bar \
                        and field_at.role in ("AXButton", "AXPopUpButton", "AXMenuButton"):
                    menu = await self._menu_instead_of_a_field(before)
                    if menu:
                        return {"ok": False, "done": done, "error": f"{field_at.label} opened a menu, so there is nowhere to type "
                                f"yet. Click one of its entries first: {menu}"}
                if verb == "type" and not in_address_bar and not picking and field_at is None \
                        and self._focus_field is None:
                    # The field that has the keyboard now, whoever put it there.
                    has_it = next((e for e in await self._read_elements(recent=True) or [] if e.get("focused")
                                   and e.get("role") in TEXT_ROLES and not ADDRESS_BAR.search(str(e.get("title") or ""))), None)
                    if has_it is not None and not _is_pick_list(has := self.resolver._found(
                            has_it, "ax", self.s.clock.now(), 0.95, str(has_it.get("title") or ""))):
                        field_at = self._focus_field = has
                if verb == "type" and not in_address_bar and not picking and self._focus_field is None and (
                        field_at is None or field_at.role in ("AXStaticText", "AXTab", "document")):
                    only = self._only_field(await self._read_elements(recent=True) or [])
                    if only is not None and (selected or not only.get("value")):  # (what it holds is replaced only when selected)
                        f0 = self.resolver._found(only, "ax", self.s.clock.now(), 0.95, str(only.get("title") or "the only field"))
                        pre = await self.s.live_act([f"click {f0.x} {f0.y}"])
                        if not any(failed(x) for x in pre):
                            field_at = self._focus_field = f0
                            editing, selected = True, False
                if verb == "type" and not in_address_bar and not picking and self._focus_field is None and (
                        field_at is None or field_at.role in ("AXStaticText", "AXTab", "document")):
                    # The very words of a passage the page spells out, and no field for them: the passage takes the keys
                    # itself. (A hint beside it doesn't: the spaces then only scroll the page.)
                    from .click_guard import in_passage

                    shown = await self._read_elements(recent=True) or []
                    passage = in_passage(" ".join(resolved.split('"', 1)[-1].split()[:8]), shown)
                    if passage is not None:
                        f0 = self.resolver._found(passage, "ax", self.s.clock.now(), 0.95, "the passage to type")
                        pre = await self.s.live_act([f"click {f0.x} {f0.y}"])
                        if any(failed(x) for x in pre):
                            return {"ok": False, "done": done, "error": pre[-1]}
                        field_at, self._passage_from = f0, shown
                if verb == "type" and not in_address_bar and not picking and field_at is None \
                        and self._focus_field is None:
                    from .click_target import match_message_field, wants_type_in_place

                    if wants_type_in_place(request):
                        els = await self._read_elements(fresh=True)
                        m = match_message_field(request, els or []) if els else None
                        if m:
                            c, _s = m
                            f0 = self.resolver._found(c, "ax", self.s.clock.now(), 0.95, request)
                            self._focus_field = f0
                            field_at = f0
                            if not c.get("focused"):
                                pre = await self.s.live_act([f"click {f0.x} {f0.y}"])
                                if any(failed(s) for s in pre):
                                    return {"ok": False, "done": done, "error": pre[-1]}
                                editing = True
                        else:
                            return {
                                "ok": False,
                                "done": done,
                                "error": 'no message field found: click @"chat input" or @"message field" in the pane you '
                                'are using, then type.',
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
                if verb == "type" and field_at is not None and field_at.role == "AXMenuItem":
                    await self._name_box_ready()
                wipes = verb == "press" and resolved.lower().split()[-1] in ("delete", "backspace")
                own_cell = field_at is not None and (m_c := re.search(r"'([A-Z]{1,2}\d+)'", field_at.label)) and m_c.group(1) in self._filled
                if wipes and selected and not own_cell and not ASKS_TO_DELETE.search(request) and (
                        field_at is None or field_at.role not in TEXT_ROLES):
                    mine = sum(bool(re.match(r"\s*(?:draw|stroke)\b", a)) for a in self.acted)
                    return {"ok": False, "done": done, "error": "that would delete everything that is selected, which the user did "
                            "not ask for. Nothing was deleted: " + (f"to take back your own shapes, press ctrl+z once for each "
                            f"(you drew {mine})." if mine else "write into empty cells, or beside what is there.")}
                if verb == "press" and resolved.lower().split()[-1] in ("enter", "return") and field_at is not None \
                        and field_at.role == "AXComboBox" and idx and re.match(r"\s*type\b", lines[idx - 1], re.I):
                    await self._suggestions_in(typed_over)
                if verb == "type" and field_at is not None and field_at.role == "AXComboBox":
                    typed_over = await self._snapshot(recent=True)
                batch = [resolved]
                if verb == "type" and field_at is not None and CELL_LABEL.match(field_at.label):
                    # A cell of a spreadsheet is opened first (not all notice words typed on a closed one), and left
                    # again, or the words are not in it yet.
                    leaves = idx + 1 < len(lines) and re.match(r"\s*press\s+(?:tab|enter|return)\b", lines[idx + 1], re.I)
                    self._wrote_at = _address(before or set()) if idx == 0 else _address(await self._snapshot(recent=True) or set())
                    batch = ["press delete", "press f2", resolved, *([] if leaves else ["press enter"])]
                    text = re.search(r'"(.*)"', resolved, re.S)
                    if text and not text.group(1).startswith("=") and len(re.sub(r"\D", "", text.group(1))) >= 3:
                        known = "\n".join([request, self.seen_text])
                        if any(not on_screen(v, known) for v in values(text.group(1))):
                            self._unread = [*self._unread, text.group(1)]
                if picking and verb == "type":
                    batch.append("press enter")
                if verb == "type" and editing and not selected and not picking:
                    # Typing into a field Skyhand just clicked replaces what it held: a repeated
                    # batch must not turn "Ada" into "AdaAda".
                    batch.insert(0, "press cmd+a" if not IS_WINDOWS else "press ctrl+a")
                if verb == "press" and resolved.lower().split()[-1] in ("enter", "return") and self.unsaved \
                        and (field_at is None or field_at.role not in ("AXTextArea",)):
                    self.unsaved = False  # (Enter has sent it, or named the folder: nothing is left half typed)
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
                if verb == "click" and self._last_found is not None and self._last_found.role in ("AXButton", "AXRadioButton", "AXCheckBox"):
                    self._tool_label = self._last_found.label
                if verb == "click" and resolved:
                    tool = None if self._last_found is None or FREEHAND.search(self._last_found.label) else resolved
                elif verb == "stroke":
                    if stroked and tool:  # many tools let go after one shape: taken up again for the next
                        batch.insert(0, tool)
                    stroked = True
                if verb != "stroke":
                    stroked = False
                picking = verb == "click" and _is_pick_list(self._last_found)
                typed_next = re.match(r'\s*type\s+"(.+)"\s*$', lines[idx + 1]) if idx + 1 < len(lines) else None
                # (the option typed next is the choice: the words of the click may be what the dropdown shows now)
                option = picking and not typed_next and option_aimed_at(line, self._last_found.label)
                direct = ""
                if picking and not option and typed_next:
                    # click @"Country" then type "Portugal": the page's own dropdown takes the choice at once
                    direct = await self._choose_in_page(resolved, self._last_found, typed_next.group(1))
                    if direct:
                        skip_next.add(idx + 1)
                        if idx + 2 < len(lines) and re.fullmatch(r"\s*press\s+(?:enter|return)\s*", lines[idx + 2], re.I):
                            skip_next.add(idx + 2)
                        picking = False
                if option:  # click @"Friday" landed on the Day dropdown: choose Friday in it
                    direct = await self._choose_in_page(resolved, self._last_found, option)
                    if not direct:
                        batch += [f'type "{option}"', "press enter"]
                    picking = False
                chose = option or (batch[-1] == "press enter" and verb == "type" and re.search(r'"(.*)"', resolved))
                dropdown = self._last_found if option else (dropdown if verb == "type" else self._last_found)
                click_found = self._last_found if verb == "click" else None
                single_step = len(lines) == 1
                final_step = idx == len(lines) - 1
                deep_verify = single_step or final_step
                # A full per-click verify (with polling) costs up to still_give_up_s: keep it
                # for one-click batches and the final click, and only glance at clicks in the
                # middle of a batch (their following steps will reveal a miss).
                click_before = await self._snapshot(recent=True) \
                    if click_found is not None and deep_verify else None
                perf = getattr(self, "perf", None)
                if verb in ("click", "double", "scroll", "goto", "drag"):
                    effect_wait_s = max(effect_wait_s, float(getattr(perf, "click_change_wait_s", 0.9)))
                elif verb in ("type", "press"):
                    effect_wait_s = max(effect_wait_s, float(getattr(perf, "change_wait_s", 0.08)))
                if verb == "goto":
                    times = self._opened[resolved] = self._opened.get(resolved, 0) + 1
                    if times > MAX_STARTS_OVER:
                        return {"ok": False, "done": done, "error": "You have opened this address "
                                f"{times - 1} times already and it went the same way. Don't start over: try something "
                                "different from where you are, or tell the user plainly what the page says."}
                opener = getattr(self.s, "open_url", None) if verb == "goto" else None
                if opener is not None and needs_what_is_open(request) and self._theirs(await self._snapshot(recent=True) or set()):
                    await self.s.live_act(["press ctrl+t", "wait 250"])  # the user needs the tab that is open
                out = [direct] if direct else [await self._goto(resolved, opener)] if opener is not None else await self.s.live_act(batch)
                if opener is not None:
                    self._mine.add(_site(_address(await self._snapshot(fresh=True) or set())))
                status = out[-1] if out else "no result"
                status_ok = not failed(status)
                if click_found is not None:
                    self.clicks.append({"asked": line.strip()[:120], "chose": click_found.label[:120],
                                        "role": click_found.role, "via": click_found.via, "sent": status_ok,
                                        "checked": deep_verify, "miss": ""})
                if verb == "drag" and status_ok and self._dragged and REF.search(line):
                    took = await self._drag_took()
                    if not took:  # it is still where it was, so once more does no harm
                        again, err2 = await self._resolve_drag(line.strip())
                        if err2 and "could not find" in err2:
                            took = True  # it has left meanwhile
                        elif again and not err2:
                            out = await self.s.live_act([again])
                            status = out[-1] if out else status
                            took = not failed(status) and await self._drag_took()
                    things = REF.findall(line)
                    if not took and len(things) > 2:  # several at once didn't go: one after the other
                        refs = [m.group(0) for m in REF.finditer(line)]
                        self._dragged_too = []
                        for ref in refs[:-1]:
                            one, err3 = await self._resolve_drag(f"drag {ref} {refs[-1]}")
                            if err3 and "could not find" in err3:
                                continue  # that one has gone already
                            took = bool(one) and not err3 and not failed((await self.s.live_act([one]) or ["no result"])[-1]) \
                                and await self._drag_took()
                            if not took:
                                break
                        else:
                            took = True
                    if took:
                        status = f"{line.strip()} (ok)"  # by name: what has moved isn't looked for again
                    if not took:
                        done.append(status)
                        return {"ok": False, "done": done, "error": f"{self._dragged[0]!r} is still where it was: the drag "
                                "didn't move it. Try another way (cut and paste, or its menu)."}
                    left = await self._left_behind()
                    if left:
                        done.append(status)
                        return {"ok": False, "done": done, "error": f"the others moved, but these are still there: {left}"}
                if verb == "click" and click_found is not None and status_ok and deep_verify and click_found.role != "square":
                    miss = await self._verify_click(click_found, click_before if click_before is not None else before)
                    if self.clicks:
                        self.clicks[-1]["miss"] = miss[:160]
                    if miss:
                        # Retry only a harmless, non-submitting click, and only that click (never
                        # the whole batch: it may already have typed or submitted something).
                        safe_retry = single_step \
                            and (click_found.role or "").lower() not in ("axlink", "axdocument", "axwebarea") \
                            and not RISKY_CLICK.search(f"{click_found.label} {self.request or self.user_text}")
                        if safe_retry:
                            await asyncio.sleep(self.perf.change_poll_s)
                            self._last_found = None
                            resolved2, err2 = await self._resolve_line(line.strip())
                            f2 = self._last_found
                            if not err2 and resolved2 and f2 is not None \
                                    and resolved2.split(" ", 1)[0].lower() == "click":
                                retry_before = await self._snapshot(fresh=True)
                                out_retry = await self.s.live_act([resolved2])
                                status_r = out_retry[-1] if out_retry else status
                                miss = await self._verify_click(f2, retry_before if retry_before is not None else before)
                                if not miss:
                                    status = status_r
                                    click_found = f2
                                    self._last_found = f2
                            if miss:
                                done.append(status)
                                return {"ok": False, "done": done, "error": miss}
                        else:
                            done.append(status)
                            return {"ok": False, "done": done, "error": miss}
                elif verb == "click" and click_found is not None and status_ok:
                    # No per-click read in the middle of a batch: the following steps and the
                    # final screen check reveal a miss, without stalling every click.
                    ambiguous_click = click_found if click_found.role != "square" else None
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
                self.acted.append(f"{line.strip()[:160]} -> {status}"[:200])
                self.last_act_t = self.s.clock.now()
                page_moved = verb == "scroll" or (
                    verb == "press" and any(k in resolved.lower() for k in ("pagedown", "pageup", "home", "end"))
                )
                if page_moved:
                    invalidate = getattr(self.s, "invalidate_elements", None)
                    if invalidate is not None:
                        invalidate()
                if failed(status):
                    return {"ok": False, "done": done, "error": status}
        res = {"ok": True, "done": done}
        harness.note_act(getattr(self, "scope", None))
        self._screen_text_cache = None
        if cleared:
            res["dismissed"] = cleared
        direct_only = bool(lines) and all(MEDIA_LINE.match(l) or RUN_LINE.match(l) or l.strip().lower() in ("read", "read()")
                                          for l in lines if l.strip())
        # (a player or a command reports its own result: reading the whole window again only cost ~0.9 s)
        changed = "" if direct_only else await self._what_changed(before, wait_s=effect_wait_s or None)
        if changed.startswith("Nothing") and (drew or self._last_found is not None) \
                and await self._picture_changed(picture, None if drew else self._last_found):
            changed = ("The strokes show on the canvas now." if drew else
                       f"{self._last_found.label} looks different now (the text on screen is the same).")
        after = getattr(self, "_after", None)
        if after is not None and before is not None:  # what an action brought up has been seen, read() or not
            self.seen_text = (getattr(self, "seen_text", "") + "\n" + "\n".join(self._as_read(after - before)))[-200_000:]
        if after is not None and before is not None and re.match(r"\s*press\s+(?:enter|return)\b", lines[-1], re.I):
            end = time.monotonic() + ENTER_WAIT_S
            while after != before and all(FIELD_LINE.match(l) for l in after - before) and time.monotonic() < end:
                await asyncio.sleep(0.07)  # only the typed words show so far: what Enter does is still to come
                after = self._after = await self._snapshot(fresh=True) or after
            changed = self._describe_change(before, after) if after != before else changed
        if after is not None and before is not None and _address(after) and len(after - before) > 2:
            after = self._after = await self._page_in() or after
        if after is not None and before is not None and _address(after) != _address(before):
            self.unsaved = False  # another page: nothing typed is waiting here any more
            self._focus_field = None
        simulated = any("simulated" in d for d in done)
        if before is None or after is None or simulated:
            typed = []  # nothing to check against (a preview, or a screen that can't be read)
        problems = policy.page_problems(before, after)
        typed_ok = bool(typed)
        if problems:  # the page answered with a problem: say it first, so it gets fixed, not repeated
            res.update(ok=False, error="The page says: " + " | ".join(problems))
            typed_ok = False
        else:
            cache = getattr(self, "_screen_cache", None)
            cached_els = None
            if cache and self._now() - cache[0] < min(0.25, self.perf.screen_cache_s):
                cached_els = cache[1]
            for f, text in typed:
                value = self._value_at_point(cached_els, f.x, f.y) if cached_els else None
                if policy.text_took(text, value, before, after):
                    continue  # already visible in the final screen snapshot: no extra read
                ok_took, latest = await self._typed_took(f, text, before, after)
                if latest is not None:
                    after = latest
                    self._after = after
                if not ok_took and policy.copied(text, f.role, before, after):
                    ok_took = not policy.only_scrolled(getattr(self, "_passage_from", None), await self._read_elements(recent=True))
                if not ok_took:
                    err = (f"typed {text!r} into {f.label}, but it doesn't show there or anywhere "
                           "on screen: the field may not have had the keyboard. Click it and type again.")
                    if ambiguous_click is not None:
                        err = (f"click missed {ambiguous_click.label!r} first (the screen did not change under it), "
                               f"so {err}")
                    res.update(ok=False, error=err)
                    typed_ok = False
                    break
        readable = before is not None and after is not None and not simulated
        if typed_ok and res.get("ok") and changed.startswith("Nothing"):
            changed = "The typed text now shows on screen."
        if changed.startswith("Nothing") and self._downloads_before and any(re.match(r"(click|double|press)\b", a) for a in done):
            wait = DOWNLOAD_WAIT_S if DOWNLOAD.search(self.request or self.user_text or "") else 0.0
            changed = await self._came_down(wait) or changed
        note, self._drawn_note = getattr(self, "_drawn_note", ""), ""
        if note and (not changed or changed.startswith("Nothing")):
            changed = note  # a click on drawn words: Windows' list can't see the change, the drawing shows it
        if self._rewrote:
            changed, self._rewrote = f"{changed} {self._rewrote}.".strip(), ""
        if changed:
            res["changed"] = changed
            self._changes.append(changed)
        worked = changed if changed and not changed.startswith("Nothing") else ""
        if typed_ok and res.get("ok") and not worked:
            shown = ", ".join(repr(text[:60]) for _, text in typed)
            worked = f"Typed {shown} and it shows on screen."
        if res.get("ok") and readable and not worked and ambiguous_click is not None:
            return {"ok": False, "done": done,
                    "error": f"click missed {ambiguous_click.label!r}: read() and try click @\"…\" with the exact "
                             "on-screen name."}
        if worked and res.get("ok"):
            # The screen's text comes with the result: no extra turn spent calling read().
            screen_body = await self._screen_context(SCREEN_IN_RESULT)
            if screen_body:
                res["screen"] = screen_body
                if not self._reads and (ASKS_ANSWER.search(self.request or self.user_text) or CHOOSING.search(self.request or self.user_text)) \
                        and _address(after or set()):
                    # A question, on a web page: all of it at once, rather than a turn spent on read().
                    rest = await self._rest_of_page(screen_body, give=True)
                    if rest:
                        res["further_down"] = rest
                if len(self.acted) > 4 and request_short(self.request):  # (long results push it out of sight)
                    res["remember"] = f"The request is: {request_short(self.request)} (answer in the language of these words)"
                request = self.request or self.user_text
                if (request and not self.failures.counts and not DOWNLOAD.search(request)
                        and not ASKS_ANSWER.search(request)
                        and confirmation(self.acted, screen_body, request)):
                    # The page confirms what was submitted: finish here, saving the model a turn.
                    fin = await self.tool_finish(summary="confirmed after the last action")
                    if fin.get("status") == "confirmed":
                        res["finished"] = "Done and checked: the page confirms it. Say nothing more."
        if res.get("ok") and after:
            # The site's own failure page, whether or not the screen changed (a reload that failed again doesn't).
            stumbled = self._site_stumbled("\n".join(after) + "\n" + res.get("screen", "") + "\n" + res.get("further_down", ""),
                                           _address(after))
            if stumbled:
                res["next"] = stumbled
                res.pop("finished", None)
        no_progress = bool(res.get("ok") and readable and not worked)
        res["no_progress"] = no_progress
        if res.get("ok"):
            self._last_batch = (list(lines), self.s.clock.now(), worked)
            self._last_batch_screen = policy.screen_key(after if after is not None else before)
        return res

    async def _clear_blocker(self, lines: list[str]) -> str:
        """Close a pop-up that is in the way before acting, in milliseconds and with no model
        call: the privacy-friendly choice on a cookie banner, "No thanks" on a sign-up prompt."""
        query = getattr(self.resolver, "ax_query", None)
        if query is None or not hasattr(self.s, "live_act"):
            return ""
        try:
            els = await self._read_elements(recent=True)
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

    def _now(self) -> float:
        s = getattr(self, "s", None)
        clock = getattr(s, "clock", None)
        try:
            return float(clock.now()) if clock is not None else time.monotonic()
        except Exception:
            return time.monotonic()

    async def _read_elements(self, *, fresh: bool = False, recent: bool = False) -> list[dict] | None:
        """Read the current AX elements; fresh bypasses the host's short frame-mark cache. `recent`: a
        list read since the last input, a moment ago, will do (the checks before one click need one look)."""
        query = getattr(self.resolver, "ax_query", None)
        if query is None:
            return None
        try:
            if recent:
                fresh = True
                try:
                    els = await query(fresh=True, max_age=RECENT_S)
                except TypeError:
                    els = await self._read_elements(fresh=True)
            elif fresh:
                try:
                    els = await query(fresh=True)
                except TypeError:
                    els = await query()
            else:
                els = await query()
        except Exception:
            return None
        if els is not None and fresh:
            self._screen_cache = (self._now(), els)
            self._screen_text_cache = None
        return els

    @staticmethod
    def _snap_of(els: list[dict] | None) -> set[str] | None:
        if els is None:
            return None
        return {f"{e.get('role', '')} '{e.get('title') or e.get('label') or ''}'"
                + (f" = '{e['value']}'" if e.get("value") else "") for e in els}

    def _as_read(self, labels: set[str]) -> list[str]:
        """Labels in the order they stand on the page: sorted by letter, a value ends up away from the words that say
        what it is, and the finish check then can't tell what "8123" was."""
        cache = getattr(self, "_screen_cache", None)
        order: dict[str, int] = {}
        for i, e in enumerate((cache[1] if cache else None) or []):
            for label in self._snap_of([e]):
                order.setdefault(label, i)
        return sorted(labels, key=lambda l: (order.get(l, len(order)), l))

    async def _came_down(self, wait_s: float = 0.0) -> str:
        """A file that arrived since the request began and wasn't spoken of yet: the page itself often shows nothing."""
        told = self._files_told
        end = time.monotonic() + wait_s
        while True:
            new = [f for d, was in self._downloads_before.items() for f in await asyncio.to_thread(_listing, d) - was - told]
            whole = [f for f in new if not f.endswith(PARTIAL)]
            if new and (whole or time.monotonic() >= end):
                told.update(new)
                return (f"Downloaded: {', '.join(sorted(whole)[:3])}." if whole else "A download has started.")
            if time.monotonic() >= end:
                return ""
            await asyncio.sleep(0.1)

    async def _snapshot(self, *, fresh: bool = False, recent: bool = False) -> set[str] | None:
        return self._snap_of(await self._read_elements(fresh=fresh, recent=recent))

    async def _page_in(self, els: list[dict] | None = None) -> set[str] | None:
        """A page that is still opening lists only the browser's own buttons: wait for its content rather
        than act on, or send the model, an empty page. A page that stays empty is waited for once."""
        from .click_guard import page_is_in

        if els is None:
            els = await self._read_elements(recent=True)
        start, nudge = time.monotonic(), getattr(getattr(self, "s", None), "nudge_page", None)
        end = start + OPENING_WAIT_S
        while els and not page_is_in(els):
            now = self._snap_of(els)
            known_empty = bool(_address(now)) and _address(now) == getattr(self, "_empty_page", None)
            times, last = self._nudged.get(_address(now), (0, -1e9))
            if nudge is not None and (known_empty or time.monotonic() - start > NUDGE_AFTER_S) \
                    and times < NUDGES and time.monotonic() - last > NUDGE_AFTER_S:
                self._nudged[_address(now)] = (times + 1, time.monotonic())
                await nudge(times)
                await asyncio.sleep(0.25)
                els = await self._read_elements(fresh=True) or els
                continue
            if known_empty:
                break
            if time.monotonic() >= end:
                self._empty_page = _address(now)
                break
            await asyncio.sleep(0.07)
            els = await self._read_elements(fresh=True) or els
        return self._snap_of(els)

    async def _what_changed(self, before: set[str] | None, *, wait_s: float | None = None) -> str:
        """What the actions changed on screen, from fresh element lists read after they took effect:
        "nothing changed" tells the model a move didn't work before it builds on it."""
        self._after = None
        if before is None or self.last_act_t is None:
            return ""
        perf = getattr(self, "perf", None)
        wait_s = float(wait_s if wait_s is not None else getattr(perf, "change_wait_s", CHANGE_WAIT_S))
        if getattr(self, "_drawn_note", ""):
            wait_s = 0.0  # the drawing already showed the click worked: Windows' list won't show more
        poll = float(getattr(perf, "change_poll_s", 0.025))
        # Fresh reads are essential: the host's frame-mark cache can otherwise show the pre-action
        # tree for up to ~0.65 s, hiding a real change and inviting a duplicate click.
        # (What the click's own check read a moment ago was read after the click: it counts.)
        after = self._snap_of(await self._read_elements(recent=True))
        start, on_link = time.monotonic(), any(LINK_PREVIEW.match(l) for l in before)

        def waiting() -> bool:
            nonlocal on_link
            moved = after ^ before
            if any(not LINK_PREVIEW.match(l) for l in moved):
                return False
            on_link = on_link or bool(moved)
            return time.monotonic() < start + (OPENING_WAIT_S if on_link else wait_s)  # a link: its page is coming

        while after is not None and waiting():
            await asyncio.sleep(poll)
            after = self._snap_of(await self._read_elements(fresh=True))
        if after is not None and after != before:
            await asyncio.sleep(min(max(poll * 2, 0.02), 0.035))
            settled = self._snap_of(await self._read_elements(fresh=True))
            if settled is not None:
                after = settled
        self._after = after
        if after is None:
            return ""
        return self._describe_change(before, after)

    @staticmethod
    def _describe_change(before: set[str], after: set[str]) -> str:
        new, gone = sorted(after - before), sorted(before - after)
        noise = re.compile(r"^AXLink '' = '\w+:|\b(advertisement|sponsored|ad choices)\b", re.I)
        new, gone = [l for l in new if not noise.search(l)], [l for l in gone if not noise.search(l)]
        if not new and not gone:
            return ("Nothing on screen changed after these actions: if the screen already showed what you "
                    "wanted, move on; otherwise they didn't work, so try another way.")
        if len(new) + len(gone) > 14:
            page = next((m.group(1) for l in new if (m := re.match(r"document '(.*?)'(?: = '|$)", l))), "")
            return "The screen changed a lot (a new page or view" + (f": {page!r}" if page else "") + ")."
        parts = ([f"now shows {'; '.join(new[:8])}"] if new else []) + ([f"no longer shows {'; '.join(gone[:6])}"] if gone else [])
        return "The screen " + ", and ".join(parts) + "."

    async def tool_think(self, question: str = "") -> dict:
        """One hard decision, thought through by the strong model, with the screen's text and any board."""
        from . import board as boards
        from .think import think

        els = await self._read_elements(recent=True) or []
        b = boards.read_board(els)
        text = (await self.tool_read()).get("text", "") if hasattr(self, "tool_read") else ""
        ctx = (f"Board (what stands on which square): {boards.render(b)}\n\n" if b else "") + str(text)[:8000]
        ctx = f"The user's request: {self.request or self.user_text}\n\n" + ctx
        try:
            answer = await think(question, ctx, getattr(self.s, "cfg", None))
        except Exception as exc:
            return {"ok": False, "error": f"the thinker couldn't answer ({str(exc)[:160]}); decide yourself"}
        return {"ok": True, "answer": answer[:1200]}

    async def _against_a_person(self) -> dict | None:
        """A solver's moves against another person are cheating, and cost the user their account: never played."""
        decider, frame = getattr(self, "decider", None), getattr(getattr(self.s, "ring", None), "newest", lambda: None)()
        if decider is None or frame is None:
            return None
        q = Question(name="person", kind="predicate", instructions=(
            "Is this a game in progress against another real person over the internet? No for a game against the computer, "
            "a bot, an engine or a level, for a practice or analysis board, and for two players sharing this screen."))
        try:
            got = await asyncio.wait_for(decider.decide([q], images=[frame]), 6)
        except Exception:
            return None  # (the instructions say it too)
        if not got or (got[0].probability or 0) < 0.6:
            return None
        return {"ok": False, "error": "this is a game against another person: a solver's moves there are cheating and get the "
                "account banned, so it isn't played, by play best or by think. Say so in a few words, and offer a game "
                "against the computer instead."}

    async def _play_seen(self, until_over: bool) -> dict | None:
        """The same on a board that is only drawn (no names on its squares): read from the picture of the screen, every
        look matched against what the rules allow. None when no such board is on screen."""
        from . import seen_board as sb
        from .. import solvers

        grab = getattr(self.s, "screen_part", None)
        solver = next((s for s in solvers.SOLVERS if hasattr(s, "FIRST")), None)
        if grab is None or solver is None:
            return None
        data_dir = getattr(getattr(self.s, "cfg", None), "data_dir", None)
        cover = getattr(self.s, "own_cover", None)  # (Skyhand's pill may lie over the board, and show in the picture)
        img, ox, oy = await asyncio.to_thread(lambda: grab(None, clear=True) if cover else grab(None))
        box = await asyncio.to_thread(sb.find_board, img)
        if box is None:
            return None
        try:
            firsts = await solver.allowed([], data_dir)
        except Exception as exc:
            return {"ok": False, "error": f"the {solver.NAME} solver couldn't start ({str(exc)[:160]})"}
        started = await asyncio.to_thread(sb.begin, img, box, solver.FIRST, [solver.after(solver.FIRST, m) for m in firsts])
        again = await self._game_again(img, ox, oy, box, solver, data_dir) if started is None else None
        if started is None and again is None:
            return {"ok": False, "error": "the board is only drawn here, and its game is already under way: play best can follow "
                    "such a board only from the game's first move. Start a new game on this page if the request allows it, "
                    "then play best again; else decide each move yourself (think helps), one move per act."}
        if again is not None:
            board, played, cells = again
        else:
            board, opening = started
            played = [firsts[opening]] if opening >= 0 else []
            cells = solver.after(solver.FIRST, played[0]) if played else dict(solver.FIRST)
        x, y, s = board.box  # from here on only the board itself is looked at
        left, top = int(ox + x) - 2, int(oy + y) - 2
        board.box = (ox + x - left, oy + y - top, s)
        self._seen_game = {"board": board, "at": (ox + x, oy + y, s), "played": played, "cells": cells}
        part = (left, top, int(8 * s) + 5, int(8 * s) + 5)

        lost = [False]

        async def see(options: list[dict], secs: float, till=None, own: bool = False) -> int | None:
            """Which of these the board shows, once the pieces that moved stand still: the same answer from two looks a
            moment apart, its squares all but the same in both (a pointer or a pulsing mark elsewhere is no matter). own: options[1] is our own move, just clicked: it
            is enough that its piece has left, with nothing seen speaking against it."""
            start, last = time.monotonic(), None  # last: (the answer, its squares, since when)
            clear_at, clears, fitted = start + 0.4, 0, start

            def look() -> dict:
                nonlocal clear_at, clears
                board.hidden = board.under([(l - left, t - top, r - left, b - top) for l, t, r, b in cover()]) if cover else set()
                if board.hidden and (clears or time.monotonic() >= clear_at):  # undecided: what lies under the pill?
                    clears = (clears or 2) - 1  # (two looks in a row)
                    clear_at = time.monotonic() + 0.7
                    board.hidden = set()
                    return board.cells(grab(part, clear=True)[0])
                return board.cells(grab(part)[0])

            while time.monotonic() < start + secs and self.may_act and self.driving:
                dots = await asyncio.to_thread(look)
                i, against, ahead = await asyncio.to_thread(board.which, dots, options)
                now, moved = time.monotonic(), [sq for sq in cells if options[i][sq] != options[0][sq]]
                under = bool(board.hidden.intersection(moved))
                if own and (under or ahead <= 3.0):  # our own move, its square perhaps under the pointer
                    k, against1, ahead1 = await asyncio.to_thread(board.which, dots, options[:2])
                    if k == 1 and against1 <= sb.AGAINST and ahead1 > 3.0:
                        return 1
                if against <= sb.AGAINST:
                    fitted = now
                elif now - fitted > 8:  # nothing the rules allow looks like this: never play on blindly
                    lost[0] = True
                    return None
                if under and i:  # (gone from where it stood, but where it went is covered: looked at uncovered)
                    clear_at, last = min(clear_at, now), None
                elif ahead <= 3.0 or against > sb.AGAINST:  # (still moving, or not told apart yet)
                    last = None
                elif last is None or last[0] != i or any(sb.apart(dots[sq], last[1][sq]) > 3.0 for sq in moved):
                    last = (i, dots, now)
                elif now - last[2] >= 0.035 and (till is None or till(i)):
                    return i
                await asyncio.sleep(0.012)
            return last[0] if last else None

        async def covered(*could: dict) -> bool:
            """Something lies over the board now (a result, a notice): several squares look like nothing they could hold.
            A click there would land on that, not on the board."""
            board.hidden = set()
            dots = await asyncio.to_thread(board.cells, (await asyncio.to_thread(grab, part, True) if cover else
                                                         await asyncio.to_thread(grab, part))[0])
            return sum(min(board.unlike(dots[sq], now[sq], sq) for now in could) > 2 * sb.AGAINST for sq in dots) >= 4

        async def click(sq: str) -> str:
            spot = self._to_shot(left + board.middle(sq)[0], top + board.middle(sq)[1])
            return f"click {spot[0]} {spot[1]}"

        mine: list[str] = []
        why = ""
        if len(played) % 2 != (1 if board.flipped else 0):  # it is the other side's move (its first, or a game taken up again)
            theirs = await solver.allowed(played, data_dir)
            i = await see([cells, *(solver.after(cells, m) for m in theirs)], 60, till=lambda k: k > 0) if theirs else None
            if not i:
                return {"ok": False, "error": "the other side hasn't moved yet: start the game if it isn't running, then play best again"}
            played.append(theirs[i - 1])
            cells = solver.after(cells, theirs[i - 1])
        while True:
            if not self.may_act or not self.driving:
                why = "stopped"
                break
            move = await solver.best(played, data_dir)
            if move is None:
                why = "the game is over (no move left)"
                break
            a, b, done = move[:2], move[2:4], solver.after(cells, move)
            replies = await solver.allowed([*played, move], data_dir)
            options = [cells, done, *(solver.after(done, r) for r in replies)]
            two, i = [await click(a), await click(b)], None
            still, now_allowed, over = {}, [], False
            if len(move) > 4:
                now_allowed = await solver.allowed(played, data_dir)
                still = await asyncio.to_thread(board.cells, (await asyncio.to_thread(grab, part))[0])
            for _attempt in range(1 if len(move) > 4 else 2):  # (clicked again, a queen's choices would be answered blindly)
                out = await self.s.live_act(two)
                behind = re.search(r"that spot is in “(.+?)”, another window, not the one in front", " ".join(map(str, out)))
                if behind and not mine and not (await self._window(behind.group(1)))[1]:
                    out = await self.s.live_act(two)
                if any(failed(o) for o in out):
                    return {"ok": False, "done": mine, "error": f"the move {a}-{b} couldn't be clicked: {out[-1]}"}
                self.last_act_t = self.s.clock.now()
                if len(move) > 4 and await self._pick_seen(board, grab, part, still, done[b], b, click, {
                        solver.after(cells, r)[b] for r in now_allowed if r[:4] == move[:4]}):
                    await asyncio.sleep(0.05)
                i = await see(options, 1.6, till=lambda k: k > 0, own=True)
                if i:
                    break
                if over := await covered(cells, done):
                    if not replies:  # (the move that ends the game: its result came up over the board)
                        i = 1
                    break
            if not i and over:
                why = ("something came up over the board: read what it says and deal with it, then play best again "
                       "(the game is taken up where it stands)")
                break
            if not i and lost[0]:
                why = LOST_TRACK
                break
            if not i:
                why = f"the page didn't take {a}-{b} (not this side's turn, or the game has ended)"
                break
            played.append(move)
            mine.append(f"{a}-{b}")
            self.acted.append(f"move {a}-{b} -> (ok)")
            cells = self._seen_game["cells"] = done
            if not replies:
                why = "the game is over (the other side has no move)"
                break
            if not until_over:
                break
            if i == 1:  # the other side is thinking
                i = 1 + (await see(options[1:], 60, till=lambda k: k > 0) or 0)
                if i == 1:
                    why = LOST_TRACK if lost[0] else "no reply from the other side for a minute (the game may be over)"
                    break
            played.append(replies[i - 2])
            cells = self._seen_game["cells"] = options[i]
        self._game_over = why.startswith("the game is over")
        whole = self._game_over or (bool(mine) and not until_over)  # (asked for the whole game: part of it isn't done)
        return {"ok": whole, "stopped": why, "done": [f"played {len(mine)} moves: {' '.join(mine[-12:])}"],
                "board": "; ".join(f"{sq} {w}" for sq, w in cells.items() if w != "empty"),
                **({} if whole else {"error": why})}

    async def _game_again(self, img, ox: int, oy: int, box, solver, data_dir) -> tuple | None:
        """The game Skyhand was following on this very board, taken up where it stands now: as it was left, or one or
        two moves on (made by the user or the other side meanwhile). None when the board shows anything else."""
        from . import seen_board as sb

        kept = getattr(self, "_seen_game", None)
        if not kept or any(abs(a - b) > 3 for a, b in zip(kept["at"], (ox + box[0], oy + box[1], box[2]))):
            return None
        board, played = kept["board"], list(kept["played"])
        lines = [[]]
        for m in await solver.allowed(played, data_dir):
            lines.append([m])
            lines += [[m, n] for n in await solver.allowed([*played, m], data_dir)]
        options = []
        for line in lines:
            now = kept["cells"]
            for m in line:
                now = solver.after(now, m)
            options.append(now)
        x, y, s = kept["at"]
        board.box, board.hidden = (x - ox, y - oy, s), set()
        dots = await asyncio.to_thread(board.cells, img)
        i, against, _ahead = await asyncio.to_thread(board.which, dots, options)
        if against > sb.AGAINST:
            return None
        return board, played + lines[i], options[i]

    def _to_shot(self, gx: float, gy: float) -> tuple[int, int]:
        from ..act.mapping import Mapping

        return Mapping.for_frame(self.s.ring.newest()).to_shot(gx, gy) or (0, 0)

    async def _pick_seen(self, board, grab, part, before: dict, what: str, sq: str, click, click_kinds) -> bool:
        """A pawn reached the end: when the page asks what it becomes, the piece wanted is clicked where it is offered.
        Offered: pieces of its colour, one of each kind, on the squares next to that one."""
        near = sorted((f"{sq[0]}{r}" for r in range(1, 9)), key=lambda s: abs(int(s[1]) - int(sq[1])))[:4]
        rivals, end = [w for w in click_kinds if w != what and w in board.looks], time.monotonic() + 0.7
        while time.monotonic() < end:
            dots = await asyncio.to_thread(board.cells, (await asyncio.to_thread(grab, part))[0])
            if sum(dots[s] != before[s] for s in near) >= 3:  # (a plain move changes one of them, or two)
                await asyncio.sleep(0.12)  # (drawn whole)
                dots = await asyncio.to_thread(board.cells, (await asyncio.to_thread(grab, part))[0])
                like = {s: board.unlike(dots[s], what, s) - min(board.unlike(dots[s], w, s) for w in rivals) for s in near}
                await self.s.live_act([await click(min(like, key=like.get))])
                return True
            await asyncio.sleep(0.03)
        return False

    async def _play_best(self, until_over: bool) -> dict:
        """A game a solver knows, on a board of named squares: the solver picks every move and Skyhand clicks it,
        waits for the other side's reply, and goes on until the game is over (no model turn between moves)."""
        from . import board as boards
        from .. import solvers

        drop = getattr(self.s, "invalidate_elements", None)

        async def look():
            if drop is not None:
                drop()
            return boards.read_board_at(await self._read_elements(fresh=True) or [])

        if (refused := await self._against_a_person()) is not None:
            return refused
        got = await look()
        if got is None and (seen := await self._play_seen(until_over)) is not None:
            return seen  # (a board that is only drawn, followed by its picture)
        enlarge = getattr(self.s, "enlarge_window", None)
        if got is None and enlarge is not None and await enlarge():  # (the board may be cut off by a small window)
            await asyncio.sleep(0.8)  # (the page lays itself out again)
            got = await look()
            if got is None and (seen := await self._play_seen(until_over)) is not None:
                return seen
        if got is None:
            return {"ok": False, "error": "no whole board is in view. If part of it is cut off or covered, bring all of it into "
                    "view first (click its window's Maximise button, or scroll), start the game if it isn't running, then "
                    "play best again. If all of it shows, decide each move yourself (think helps), one move per act."}
        cells, pos = got
        solver = solvers.for_board(cells)
        if solver is None:
            return {"ok": False, "error": "no solver knows the game on this board: decide each move yourself (think gives "
                    "the best move for a position), one move per act."}
        me = solver.side_of(cells, pos)  # the player's own pieces stand at the bottom
        played, why = [], ""
        data_dir = getattr(getattr(self.s, "cfg", None), "data_dir", None)
        while True:
            if not self.may_act or not self.driving:
                why = "stopped"
                break
            try:
                move = await solver.move(cells, me, data_dir)
            except Exception as exc:
                return {"ok": False, "done": played, "error": f"the {solver.NAME} solver couldn't start ({str(exc)[:160]})"}
            if move is None:
                why = "the game is over (no move left)"
                break
            a, b = move[:2], move[2:4]
            if a not in pos or b not in pos:
                why = f"{a} or {b} isn't on screen"
                break
            two = [f"click {pos[a][0]} {pos[a][1]}", f"click {pos[b][0]} {pos[b][1]}"]
            out = await self.s.live_act(two)
            behind = re.search(r"that spot is in “(.+?)”, another window, not the one in front", " ".join(map(str, out)))
            if behind and not played:  # the board was read there: its window only has to come forward (from behind the pill)
                if not (await self._window(behind.group(1)))[1]:
                    out = await self.s.live_act(two)
            if any(failed(o) for o in out):
                return {"ok": False, "done": played, "error": f"the move {a}-{b} couldn't be clicked: {out[-1]}"}
            self.last_act_t = self.s.clock.now()
            mine = None
            for attempt in range(2):
                end_draw = time.monotonic() + 1.5
                while time.monotonic() < end_draw:  # the page draws the move (its list of names can lag behind)
                    await asyncio.sleep(0.06)
                    now = await look()
                    if now and boards.changed(cells, now[0], [a, b]):
                        mine = now
                        break
                if mine is not None or attempt:
                    break
                await self.s.live_act([f"click {pos[a][0]} {pos[a][1]}", f"click {pos[b][0]} {pos[b][1]}"])  # once more
            if mine is None:
                why = f"the page didn't take {a}-{b} (a piece to choose for a promotion, or not this side's turn)"
                break
            played.append(f"{a}-{b}")
            self.acted.append(f"move {a}-{b} -> (ok)")
            ours = {a, b} | boards.side_squares(a, b)  # (a castling rook, a pawn taken in passing)
            answered = any(cells.get(sq) != mine[0].get(sq) for sq in mine[0] if sq not in ours)
            cells, pos = mine
            if not until_over:
                break
            if answered:  # the other side's reply came with ours: it is our move again
                continue
            # The other side has no move left (mate, stalemate): over now, no waiting for a reply. Asked while waiting.
            theirs = asyncio.ensure_future(solver.move(cells, "b" if me == "w" else "w", data_dir))
            reply, end, whole, over = None, time.monotonic() + 20, getattr(solver, "whole_move", None), False
            while time.monotonic() < end and self.may_act and self.driving:  # the other side's move
                await asyncio.sleep(0.03)
                now = await look()
                if now and now[0] != cells:
                    if whole is None or not whole(cells, now[0]):
                        await asyncio.sleep(0.15)  # (the whole move drawn, not half of it)
                        now = await look() or now
                    reply = now
                    break
                if theirs.done() and theirs.exception() is None and theirs.result() is None:
                    over = True
                    break
            await asyncio.wait([theirs], timeout=1.0)
            if over:
                why = "the game is over (the other side has no move)"
                break
            if reply is None:
                why = "no reply from the other side for 20 s (the game may be over)"
                break
            cells, pos = reply
        self._game_over = why.startswith("the game is over")  # (the solver found no move left: no picture needs to prove it)
        text = " ".join(str(e.get("title") or "") for e in (await self._read_elements(fresh=True) or [])
                        if e.get("role") in ("AXStaticText", "status") and len(str(e.get("title") or "")) < 120)
        return {"ok": True, "stopped": why, "done": [f"played {len(played)} moves: {' '.join(played[-12:])}"],
                "board": boards.render(cells), "page_says": text[-400:]}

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
        page = max((e for e in rows if e.get("role") == "document"), key=lambda e: e["w"] * e["h"], default=None)
        if page is not None:  # what the page says comes before the browser's own tabs and buttons
            def inside(e) -> bool:
                cx, cy = e.get("x", 0) + e.get("w", 0) / 2, e.get("y", 0) + e.get("h", 0) / 2
                return page["x"] <= cx <= page["x"] + page["w"] and page["y"] <= cy <= page["y"] + page["h"]

            own = [e for e in rows if not inside(e)]
            address = [e for e in own if ADDRESS_BAR.search(str(e.get("title") or ""))]
            rows = address + [e for e in rows if inside(e)] + [e for e in own if e not in address]
        lines, seen = [], set()
        for e in rows:
            name = str(e.get("title") or e.get("label") or "").strip()
            value = str(e.get("value") or "").strip()
            if name and e.get("role") == "AXLink" and re.match(r"\w+:", value):
                value = ""  # a link's address is long and says nothing its name doesn't
            if not name and re.match(r"\w+://", value):
                continue  # a link with no words of its own: only an address, often an ad's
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
            read = await self.tool_read(max_chars=max(max_chars, READ_MAX_CHARS), below=False)
            if not read.get("ok"):
                return ""
            out = read.get("text") or ""
        self._screen_text_cache = (now, out)
        return out[:max_chars]

    async def tool_read(self, max_chars: int = READ_MAX_CHARS, below: bool = True) -> dict:
        """What the window says, exactly: element names and values in reading order."""
        els = await self._read_elements(fresh=True)
        if els:
            await self._page_in(els)
            els = (getattr(self, "_screen_cache", None) or (0, els))[1] or els
        now = self._now()
        page_text = getattr(getattr(self, "s", None), "page_text", None)
        extra = page_text() if callable(page_text) else ""
        if not els and not extra:
            return {"ok": False, "error": "this screen's text can't be read here; look at the frames"}
        els = els or []
        out = self._format_elements(els, extra)
        self.seen_text = (getattr(self, "seen_text", "") + "\n" + out)[-200_000:]
        self._screen_text_cache = (now, out)
        res = {"ok": True, "text": out[:max_chars], "truncated": len(out) > max_chars}
        if below:
            text = await self._rest_of_page(out, give=max_chars == READ_MAX_CHARS)  # (finish reads for itself)
            if text:
                res["further_down"] = text
            stumbled = self._site_stumbled(out + "\n" + text, _address(self._snap_of(els) or set()))
            if stumbled:
                res["next"] = stumbled
        return res

    def _next_part(self, text: str, address: str, most: int) -> str:
        """The part of a page's text the model hasn't been given. All of it again with every step would cost
        time and bury the request; whole lines left out would shift the cells of a table."""
        if address != self._given_last:  # back from another page: what it was given then may be out of its sight
            self._given.pop(address, None)
        self._given_last = address
        end, before = self._given.get(address, (0, ""))
        if not text.startswith(before):
            end = 0  # the page is another one by now
        goes_on = end > 0
        part = text[end:end + most]
        if end + most < len(text) and "\n" in part:
            part = part[:part.rindex("\n") + 1]
        end += len(part)
        self._given[address] = (end, text[:end])
        if not part.strip():
            return ALL_GIVEN
        return (("(this page goes on; its beginning was given to you before)\n" if goes_on else "") + part
                + ("(there is more of this page: read gives the next part, scrolling is not needed)" if end < len(text) else ""))

    def _site_stumbled(self, text: str, address: str) -> str:
        """The page says its own site failed: what to do about it. Steps already done still count: first load the
        page again, then go back to where the request was made and make it once more, then stop and say so."""
        said = next((l for l in text.splitlines() if len(l) <= 160 and policy.WENT_WRONG.search(l)), "")
        if not address or not said:
            return ""
        site = policy.site_of(address)
        self._stumbles[site] = n = self._stumbles.get(site, 0) + 1
        quote = policy.WENT_WRONG.search(said).group(0)
        if n == 1:
            return policy.RELOAD_HINT
        if n == 2:
            return (f"The site still says {quote!r}. Go back once (alt+left) to the page where you made the request: "
                    "what you filled in is usually still there, so check it and press its button once more. Don't start "
                    "the whole task over.")
        return (f"The site keeps failing ({quote!r}, {n} times). Stop: tell the user in one sentence that the site "
                "itself isn't working right now, and what you had done so far.")

    async def _rest_of_page(self, shown: str, give: bool = False) -> str:
        """The page's text, unless `shown` has it all. give: it goes to the model, so only what it wasn't given yet."""
        more = getattr(getattr(self, "s", None), "read_below", None)
        text = await more(BELOW_MAX_CHARS) if more is not None else ""
        now = _address(await self._snapshot(recent=True) or set()) if text else ""
        was, end = getattr(self, "_page_text", None), time.monotonic() + PAGE_WAIT_S
        while was and text and text == was[1] and now != was[0] and time.monotonic() < end:
            await asyncio.sleep(0.1)  # the address is the new page's, the text still the old one's
            text = await more(BELOW_MAX_CHARS)
        self._page_text = (now, text)
        if not text:
            return ""
        self.seen_text = (getattr(self, "seen_text", "") + "\n" + text)[-200_000:]
        request = getattr(self, "request", "") or getattr(self, "user_text", "")
        ranked = ranking(text, request)
        most = WHOLE_LIST_CHARS if CHOOSING.search(request) else BELOW_MAX_CHARS
        have = set(shown.splitlines())
        if not give and all(l in have for l in text.splitlines()):
            return ""
        if give:
            first = now not in self._given
            rest = self._next_part(text, now, most)
            if first and all(l in have for l in text.splitlines()):
                return ""  # a page that is in view as a whole
            return (f"[Compared by Skyhand] {ranked}\n" if ranked and first else "") + rest
        rest = text if len(text) <= most else text[:most] + "\n(the page goes on)"
        return (f"[Compared by Skyhand] {ranked}\n" if ranked else "") + rest

    async def _preview_pointer(self, found: Found) -> float:
        """Skyhand's on-screen cursor sets off for the target. Returns the seconds until it is there."""
        frame = self.s.ring.newest()
        if frame is None or frame.display is None:
            return 0.0
        from ..act import glide
        from ..act.mapping import Mapping

        try:
            gx, gy = Mapping.for_frame(frame).to_global(found.x, found.y)
        except Exception:
            return 0.0
        n = getattr(self.s, "_ui_action_id", 90_000) + 1
        self.s._ui_action_id = n
        emit = getattr(self.s, "_emit", None)
        if emit is None:
            return 0.0
        wait = glide.cursor.aim(round(gx), round(gy))
        emit(
            {
                "kind": "action",
                "id": n,
                "verb": "point",  # not the click yet: the ripple belongs to the real press
                "aimed": True,
                "text": f'click @"{found.label}"',
                "gx": round(gx),
                "gy": round(gy),
                "live": True,
            }
        )
        emit({"kind": "action.done", "id": n})
        return wait

    async def fast_command(self, text: str, *, continue_session: bool = False) -> dict | None:
        """AX/reflex click or keys without waiting on the live model (milliseconds when target is clear).
        The caller (LiveEngine.run) has already begun the request; this method never resets state."""
        if not self.may_act:
            return None
        if getattr(self, "_strategy_phase_done", None) == text:
            return None  # the shortcut phase already handled this exact request (or reported its failure)
        try:
            els = await self._prefetch_screen(fresh=True)
        except Exception:
            els = []
        address = next((str(e.get("value") or e.get("title") or "") for e in els or []
                        if ADDRESS_BAR.search(str(e.get("title") or e.get("label") or ""))
                        or str(e.get("title") or "").startswith("Page address")), "")
        sc = shortcuts.plan(text, address)
        if sc is not None and sc.app and not sc.complete:
            sc = None  # the model has the rest to do
        if sc is not None and sc.app and not sc.then:
            from ..act import apps

            try:
                shown = await asyncio.to_thread(apps.launch, sc.app)
            except Exception as exc:
                return {"ok": False, "error": str(exc)[:160]}
            summ = f"Opened {shown}"
            self.acted.append(f"launch {sc.app} -> ok")
            self.outcome = {"status": "confirmed", "summary": summ}
            self.stop_driving("done directly")
            await self.s.emit("note", text=summ)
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
                self.acted.append(f"launch {sc.app} -> ok")
                self.outcome = {"status": "confirmed", "summary": summ}
                self.stop_driving("done directly")
                await self.s.emit("note", text=summ)
                return {"ok": True, "summary": summ}
            return {"ok": False, "error": f"Opened {shown}, but {res.get('error') or 'could not finish opening'}"}
        from .click_target import match_message_field, spoken_type_payload, wants_type_in_place

        if wants_type_in_place(text):
            payload = spoken_type_payload(text)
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
                    before_snap = self._snap_of(els)
                    async with self.act_lock:
                        out = await self.s.live_act(lines)
                    ok = bool(out) and not failed(out[-1])
                    if not ok:
                        return {"ok": False, "error": out[-1] if out else "type failed"}
                    after_els = await self._read_elements(fresh=True)
                    field_value = self._value_at_point(after_els, f.x, f.y)
                    took = policy.text_took(payload, field_value, before_snap, self._snap_of(after_els))
                    if not took:
                        perf = getattr(self, "perf", None)
                        poll = min(float(getattr(perf, "change_poll_s", 0.02)), 0.03)
                        end = time.monotonic() + float(getattr(perf, "change_wait_s", 0.12))
                        while not took and time.monotonic() < end:
                            await asyncio.sleep(poll)
                            after_els = await self._read_elements(fresh=True)
                            field_value = self._value_at_point(after_els, f.x, f.y)
                            took = policy.text_took(payload, field_value, before_snap, self._snap_of(after_els))
                    if not took:
                        return {"ok": False, "error": f"typed {payload[:60]!r} but it did not show in the message "
                                                      "field: click the field first, then type again."}
                    summ = f'Typed "{payload[:40]}"'
                    self.acted.append(f'type "{payload[:80]}" -> {out[-1]}'[:200])
                    self.outcome = {"status": "confirmed", "summary": summ}
                    self.stop_driving("done directly")
                    return {"ok": True, "summary": summ}
        r = reflex.match(text, els, address)
        if r is not None and r.lines:
            res = await self.tool_act(r.lines)
            if res.get("ok"):
                self.outcome = {"status": "confirmed", "summary": r.did}
                self.stop_driving("done directly")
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
                    self.stop_driving("done directly")
                    return {"ok": True, "summary": summ}
                return {"ok": False, "error": str(res.get("error") or "click failed")}
        return None

    async def run_strategy(self, request: str, mode: str) -> bool:
        """Run the shortcut phase once (ACT_DONE or ACT_THEN_LIVE). True only when confirmed finished."""
        if mode not in ("act_done", "act_then_live"):
            return False
        did = await self._run_shortcut(request, allow_repeat=False)
        oc = self.outcome or {}
        if did:
            self._strategy_note = did
        if oc.get("status") == "confirmed":
            return True
        # A truthy did string is only a report ("Opened X, but ... didn't work"): never a confirmation.
        self._strategy_phase_done = request
        return False

    async def ask(self, request: str, *, skip_shortcut: bool = False, follow_up: bool = False,
                  begin_request: bool = True) -> None:
        """Send a request with the screen's text, so the first turn can act at once instead of
        spending a round trip on read(). The caller may have already begun the request (engine)."""
        if begin_request:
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
                f"[Today is {today()}. {_days(request)}Speak and answer in the language of the request, whatever language the pages are in.] "
                "[New request — forget earlier tasks unless this message explicitly continues them. "
                "Do not repeat or recap what you already finished; work on this only.]\n"
                + text
            )
        if await self.try_undo(request, follow_up):
            return
        front_folder = None
        if not follow_up and FILE_WORK.search(request):  # which folder is in front: asked now, ready when needed
            from ..act import shell as _shell

            front_folder = asyncio.ensure_future(asyncio.to_thread(_shell.folder_in_front))
        did = ""
        if not skip_shortcut and not follow_up and getattr(self, "_strategy_phase_done", None) != request:
            did = await self._run_shortcut(request, allow_repeat=False)
        elif skip_shortcut:
            did = getattr(self, "_strategy_note", "") or getattr(self, "_shortcut_opened_did", "") or ""
        if did:
            text += f"\n\n[Skyhand note] {did}"
            if getattr(self, "_nav_hint", None) and self._nav_hint.get("search_page"):
                text += (" Don't open the address bar or re-type the site's URL. read() already includes the "
                         "page; click named fields, then type.")
        oc = self.outcome or {}
        if oc.get("status") == "confirmed" and did:
            self.stop_driving("done directly")
            return
        cached = getattr(self, "_screen_cache", None)
        cleared = ""
        if not follow_up and self.may_act:
            # A cookie banner or sign-up prompt over the page: closed now (the privacy-friendly choice), so the first
            # turn is spent on the request, not on the banner (it took the model ~5 s with a banner in the picture).
            try:
                cleared = await self._clear_blocker([])
            except Exception:
                cleared = ""
            if cleared:
                text += f"\n\n[Skyhand note] {cleared}"
        def good() -> bool:
            c = getattr(self, "_screen_cache", None)
            return bool(c and c[1]) and (self._now() - c[0] <= 0.5 or self._read_still_good())

        if cleared or not good():
            ahead = getattr(self, "_ahead", None)
            if ahead is not None and not ahead.done() and not cleared:
                try:  # a read begun while the request was said: nearly done, sooner than a new one
                    await asyncio.wait_for(asyncio.shield(ahead), timeout=1.2)
                except Exception:
                    pass
            if cleared or not good():
                await self._prefetch_screen(fresh=True)
        try:
            body = await self._screen_context(SCREEN_IN_RESULT)
        except Exception:
            body = ""
        if not follow_up:
            note = self._routine_note(request)
            replayed = await self._replay(request) if note else ""
            if self.outcome and self.outcome.get("status") == "confirmed":
                self.stop_driving("done again the way that worked before")
                return
            if replayed:
                note = replayed
            if note:
                text += f"\n\n[Skyhand note] {note}"
        if not follow_up and (tip := await self._folder_tip(request, front_folder)):
            text += f"\n\n[Skyhand note] {tip}"
        if not follow_up:
            from . import memory

            kept = memory.relevant(request)
            if kept:
                text += "\n\n[What the user asked Skyhand to remember]\n" + "\n".join(f"- {k}" for k in kept)
        scene = getattr(self.s, "scene", None)
        if callable(scene) and not follow_up:
            try:
                where = await scene((getattr(self, "_screen_cache", None) or (0, None))[1])
            except Exception:
                where = ""
            if where:
                text += (f"\n\n[Where things stand] {where} Act in the window this request is about (window \"its title\" "
                         "brings one from behind to the front); leave the others as they are.")
        if body:
            text += f"\n\n[Screen text now, top to bottom]\n{body}"
            if CHOOSING.search(request):  # the one asked for may be anywhere in the list, not just in view
                rest = await self._rest_of_page(body)
                if rest:
                    text += f"\n\n[Further down the same page]\n{rest}"
        if not follow_up:
            self._plan_side_by_side(request, body)
        self._sent_t = self.s.clock.now()
        await self._tell(text)

    def _plan_side_by_side(self, request: str, screen: str) -> None:
        """A longer request: the second model writes the shortest route while the live model already works on it
        (planner.py). Never waited for: the plan joins the result of the live model's first step after it."""
        from . import planner

        provider = getattr(self.decider, "provider", None)
        self._plan, self._plan_given = "", False
        if provider is None or not planner.worth_planning(request):
            return

        async def write() -> None:
            from ..types import Message

            t0 = self.s.clock.now()

            async def ask() -> str:
                return "".join([d async for d in provider.stream([Message("user", planner.prompt(request, screen))],
                                                                    max_tokens=planner.PLAN_TOKENS)])
            try:
                said = await asyncio.wait_for(ask(), planner.PLAN_WAIT_S)
            except Exception:
                return
            plan = planner.tidy(said, screen)
            if plan and self.request == request:
                self._plan = plan
                self.trace.append({"t": round(self.s.clock.now(), 3), "plan": plan,
                                   "ms": round(1000 * (self.s.clock.now() - t0))})

        self._spawn(write())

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
                if not sc.complete:
                    await self.s.emit("note", text=sc.did)
                    return f"{sc.did}. Carry on from here to do the rest of the request."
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
                if sc.here:
                    pass  # the page in front is the one meant: opening it again would lose the user's place on it
                elif not already_home:
                    opened_at = self.s.clock.now()
                    await opener(sc.url)
                    await self.s.ring.wait_for(lambda f: f.t > opened_at, timeout=8)
                    await asyncio.sleep(0.15)
                elif sc.then:
                    await asyncio.sleep(0.2)
            except Exception as e:
                self.trace.append({"t": round(self.s.clock.now(), 3), "shortcut_failed": str(e)[:200]})
                return ""  # the model does it the usual way

            host = urlparse(sc.url).netloc
            on_page_search = bool(sc.then) or "?" in sc.url or "/s?" in sc.url
            self._nav_hint = {"host": host, "search_page": on_page_search, "url": sc.url}
            self._shortcut_opened_url = sc.url
            self._shortcut_opened_did = sc.did
            if not sc.here:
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
                    if line == shortcuts.SEARCH_FIELD and (sc.here or end - self.s.clock.now() < 7.5):
                        await self._act(['click @"search"'])  # some show the field only after its button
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
            self.outcome = {"status": "confirmed", "summary": sc.did}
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
        self.read_ahead()

    def read_ahead(self) -> None:
        """While the request is still being said or typed: the screen read again (one read at a time, at most
        every READ_AHEAD_S), so a read only moments old is at hand the moment it is finished, and the request
        goes to the model without waiting for one (a read took 0.3-1.1 s before every request)."""
        now = self._now()
        busy = getattr(self, "_ahead", None)
        if (busy is not None and not busy.done()) or now - getattr(self, "_ahead_t", -9.0) < READ_AHEAD_S:
            return
        self._ahead_t = now
        self._ahead = asyncio.ensure_future(self._prefetch_screen(fresh=True))

    def _read_still_good(self) -> bool:
        """The read made while the request was said is the screen now: recent, and nothing was done since,
        neither by the user (mouse, keys) nor by Skyhand."""
        cached = getattr(self, "_screen_cache", None)
        if not cached or self._now() - cached[0] > AHEAD_GOOD_S:
            return False
        began = cached[0] - 1.0  # (the read began before it was stored)
        user = getattr(self.s, "user_input_t", 0.0) or 0.0
        acted = getattr(self, "last_act_t", 0.0) or 0.0
        return time.monotonic() - user > self._now() - began and acted < began

    def heard(self, text: str, final: bool = False) -> None:
        """Words from the app's own speech recogniser, as they are said (the model gets the
        finished request typed, through ask). A reflex may act on them at once."""
        self.user_text = text
        self.read_ahead()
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
        """Start a background task on the running loop; close it safely when called synchronously."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            close = getattr(coro, "close", None)
            if close is not None:
                close()
            return
        t = loop.create_task(coro)
        tasks = getattr(self, "tasks", None)
        if tasks is None:
            tasks = self.tasks = set()
        tasks.add(t)
        t.add_done_callback(tasks.discard)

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
            if r.point:
                spot = await self._land(r.box, r.point)
                if isinstance(spot, str):  # the names were read a moment ago and it isn't there now
                    self._reflexed = False
                    return
                if spot is not None:
                    lines = [f"click {spot[0]} {spot[1]}"]
            self._shortcut_busy = True
            try:
                if lines and all(MEDIA_LINE.match(l) for l in lines):  # (the player in front, read back)
                    status, err = await self._media(lines[0])
                    out = [status or f"error: {err}"]
                else:
                    async with self.act_lock:
                        out = await self.s.live_act(lines)
            finally:
                self._shortcut_busy = False
            status = out[-1] if out else "no result"
            ok = not failed(status)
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

    async def _goto(self, line: str, opener) -> str:
        """`goto "https://..."`: the page, in the browser's current tab, from whatever app is in front."""
        frame = self.s.ring.newest()
        cmd = parse_line(line, width=frame.width if frame else None, height=frame.height if frame else None)
        url = cmd.args.get("text", "") if isinstance(cmd, Command) else ""
        if not re.match(r"https?://", url):
            return f'{line} -> error: goto needs a full address, like goto "https://example.com"'
        t = self.s.clock.now()
        try:
            await opener(url)
        except Exception as exc:
            return f"{line} -> error: {str(exc)[:160]}"
        await self.s.ring.wait_for(lambda f: f.t > t, timeout=4)
        return f"{line} (ok)"

    async def _choose_in_page(self, resolved: str, found, option: str) -> str:
        """The option chosen in the page's own dropdown directly (extension/page_act.js): its status, or "" to
        choose it with the keyboard as before."""
        act = getattr(self.s, "page_act", None)
        m = re.fullmatch(r"\s*click\s+(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*", resolved or "")
        if act is None or m is None or found is None or not self._address_now():
            return ""
        name = re.sub(r"^\S+ ", "", found.label).strip("'\"")
        await self.s.live_act([f"move {m.group(1)} {m.group(2)}"])  # Sky's cursor goes there, as for a click
        got = await act(float(m.group(1)), float(m.group(2)), "choose", name, option)
        if isinstance(got, dict) and got.get("ok"):
            return f"{resolved} (ok: {got.get('did')} in {name!r}, in the page)"
        return ""

    async def _window(self, words: str) -> tuple[str, str]:
        """window "title words": a window that is already open, brought to the front (never opens anything)."""
        bring = getattr(self.s, "bring_window", None)
        if bring is None:
            return "", "windows can't be switched here"
        title, err = await bring(words)
        if err:
            return "", err
        self._screen_cache = None
        self._screen_text_cache = None
        await self._prefetch_screen(fresh=True)
        return f"“{title[:80]}” is in front now", ""

    async def _ink(self, line: str, found: "Found | None" = None, ttl: float | None = None) -> tuple[str, str]:
        """circle/box/underline/highlight/arrow/label @"target": drawn on top of the screen around what it names, to
        show the user; nothing in the app is pressed or changed. clear drawing: all of it away."""
        from ..act import screen_ink
        from ..act.mapping import Mapping

        if INK_CLEAR.match(line):
            return ("cleared the drawing", "") if screen_ink.clear() else ("", "the screen can't be drawn on here")
        kind, desc, ref, text, color = INK_LINE.match(line).groups()
        kind = kind.lower()
        if kind == "label" and not (text or "").strip():
            return "", 'label needs its words: label @"target" "a few words"'
        f = found or ((getattr(self, "refs", None) or {}).get(ref) if ref else None)
        if ref and f is None:
            return "", f"@{ref} isn't a ref Skyhand gave: use the name"
        if f is None:
            # its name as the list writes it: the first line, without what it holds now ("Volume: 10")
            desc = re.split(r"\\n|\n", desc)[0].strip()
            desc = re.sub(r"\s*[:=]\s*-?[\d.,]+\s*%?$", "", desc).strip() or desc
            f = await self._of_its_kind(desc) or await self._one_control(desc) \
                or await self.resolver.find(desc, wait_s=0.6, strict=False)
        if f is None:
            near = self._names_like(desc)
            return "", f"could not find {desc!r} on screen to draw on" + (f". On screen now: {near}" if near else "")
        frame = self.s.ring.newest()
        if frame is None:
            return "", "no screen picture yet"
        m = Mapping.for_frame(frame)
        bx, by, bw, bh = f.box or (f.x - 20, f.y - 12, 40, 24)
        x1, y1 = m.to_global(bx, by)
        x2, y2 = m.to_global(bx + bw, by + bh)
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        sx, _ = m.scale_delta(1, 1)
        pad = 8 * sx
        rgb = screen_ink.COLORS.get((color or "").lower(), screen_ink.YELLOW if kind == "highlight" else screen_ink.RED)
        until = time.monotonic() + (ttl or (10.0 if kind in ("label", "arrow") else 8.0))
        S = screen_ink.Shape
        if kind == "circle":  # fitted to its shape: a wide slider's ring doesn't take in what is above and below it
            rx, ry = (x2 - x1) / 2 * 1.12 + pad, (y2 - y1) / 2 * 1.35 + pad
            shapes = [S("ellipse", [(cx, cy), (cx + rx, cy + ry)], color=rgb, width=round(5 * sx), until=until)]
        elif kind == "box":
            shapes = [S("rect", [(x1 - pad, y1 - pad), (x2 + pad, y2 + pad)], color=rgb, width=round(5 * sx), until=until)]
        elif kind == "underline":
            shapes = [S("line", [(x1, y2 + pad / 2), (x2, y2 + pad / 2)], color=rgb, width=round(5 * sx), until=until)]
        elif kind == "highlight":
            shapes = [S("marker", [(x1, cy), (x2, cy)], color=rgb, width=max(3, round((y2 - y1) / 4)), until=until)]
        else:  # an arrow to it from where there is room, with the words at its tail for a label
            ww, wh = m.origin_x + m.width_pt, m.origin_y + m.height_pt
            dx = -1 if cx > (m.origin_x + ww) / 2 else 1
            dy = -1 if cy > (m.origin_y + wh) / 2 else 1
            span = 130 * sx
            tail = (cx + dx * span, cy + dy * span * 0.6)
            tip = (cx + dx * ((x2 - x1) / 2 + 4 * sx), cy + dy * ((y2 - y1) / 2 + 4 * sx))
            shapes = [S("arrow", [tail, tip], color=rgb, width=round(5 * sx), until=until)]
            if kind == "label":
                lx = tail[0] - (0 if dx > 0 else 0) + (6 * sx if dx > 0 else -6 * sx - 14 * sx * len(text.strip()[:60]) * 0.55)
                shapes.append(S("label", [(lx, tail[1] + (6 * sx if dy > 0 else -40 * sx))], text=text.strip()[:60],
                                color=rgb, until=until))
        if not screen_ink.draw(shapes):
            return "", "the screen can't be drawn on here"
        self._undo_steps = [*(getattr(self, "_undo_steps", None) or []), ("ink", "")]
        what = {"circle": "a circle around", "box": "a box around", "underline": "a line under",
                "highlight": "a highlight over", "arrow": "an arrow pointing at", "label": "an arrow and a label at"}[kind]
        return (f"ok: drew {what} {f.label!r} on top of the screen, where the user sees it now (it fades in a few "
                "seconds; drawing it again is not needed). If that was what the request asked, call finish", "")

    async def _watch(self, line: str) -> tuple[str, str]:
        """watch ...: started in the background, read-only, until it happens (spoken once) or its time is up."""
        downloads, folder, pattern, words, gone, say, mins = WATCH_LINE.match(line).groups()
        mins = min(int(mins or WATCH_DEFAULT_MIN), WATCH_MAX_MIN)
        if words:
            hwnd = (getattr(self.s, "front_window", None) or (lambda: 0))()
            read = getattr(self.s, "window_text", None)
            if not hwnd or read is None:
                return "", "the window in front can't be watched here"
            now = await read(hwnd)
            there = watch_says(now, words)
            if there != bool(gone):
                return "", (f"it already {'says' if there else 'no longer shows'} {words!r}: tell the user now, no watching needed")
            check = lambda: self._window_turned(read, hwnd, words, bool(gone))
            what = f"{words!r} to {'go away' if gone else 'show'} in this window"
            said = say or (f"{words} is gone now." if gone else f"It says {words} now.")
        else:
            where = Path(folder).expanduser() if folder else downloads_folder()
            if not where.is_dir():
                return "", f"no folder {str(where)!r} here"
            start = {p.name for p in where.iterdir()}
            check = lambda: self._folder_turned(where, start, pattern or "*", bool(downloads))
            what = f"a {'download to finish in' if downloads else 'new file in'} {where}"
            said = say or ("The download has finished." if downloads else f"A new file is in {where.name}.")
        watches = getattr(self, "_watches", None)
        if watches is None:
            watches = self._watches = set()
        task = asyncio.create_task(self._watching(check, said.strip()[:200], mins * 60))
        watches.add(task)
        task.add_done_callback(watches.discard)
        return f"ok: watching for {what} (up to {mins} min); it will say {said.strip()[:80]!r} once, then stop", ""

    async def _window_turned(self, read, hwnd: int, words: str, gone: bool) -> str | None:
        text = await read(hwnd)
        if not text:
            return "" if not gone else None  # (the window is closed: "" ends the watch quietly)
        return "yes" if watch_says(text, words) != gone else None

    async def _folder_turned(self, where: Path, start: set[str], pattern: str, downloads: bool) -> str | None:
        def look():
            now = list(where.iterdir())
            partial = [p for p in now if p.suffix.lower() in PARTIAL]
            new = [p for p in now if p.name not in start and p.suffix.lower() not in PARTIAL and p.is_file()
                   and p.match(pattern)]
            if downloads and partial:
                return None
            return (new, {p: p.stat().st_size for p in new}) if new else None
        first = await asyncio.to_thread(look)
        if not first:
            return None
        await asyncio.sleep(1.0)  # (still growing: not finished)
        again = await asyncio.to_thread(look)
        if not again or any(again[1].get(p) != size for p, size in first[1].items()):
            return None
        return first[0][0].name

    async def _watching(self, check, said: str, secs: float) -> None:
        end = time.monotonic() + secs
        try:
            while time.monotonic() < end and not self.closed:
                try:
                    got = await check()
                except Exception:
                    got = None
                if got == "":
                    return
                if got:
                    await self.s.emit("say", text=said)
                    await self.s.emit("note", text=said)
                    return
                await asyncio.sleep(WATCH_POLL_S)
        except asyncio.CancelledError:
            pass

    async def try_undo(self, request: str, follow_up: bool = False) -> str:
        """"undo that", with something recorded to undo: done here at once, without the model. -> what it said."""
        if not UNDO_ASK.search(request or "") or not getattr(self, "_undo_steps" if follow_up else "_undo_prev", None):
            return ""
        if follow_up:  # said while the request it undoes is still open: what that one did so far
            self._undo_prev, self._undo_steps = self._undo_steps, []
        await self._undo()
        return (self.outcome or {}).get("summary") or "Undone."

    async def _undo(self) -> None:
        """Put back what the request before did, where that is safe: files moved and renamed go back, files and
        folders it made go to the Recycle Bin or away when empty, a fact kept is let go, a drawing is cleared.
        Nothing sent, bought or deleted is touched; what can't be put back is said."""
        from ..act import screen_ink, shell
        from . import memory

        steps, self._undo_prev = self._undo_prev, []
        done, not_done, lost = [], [], []
        for kind, what in reversed(steps):
            if kind == "files":
                d, n = await asyncio.to_thread(shell.put_back, what)
                done += d
                not_done += n
                lost += what.get("lost") or []
            elif kind == "forget":
                memory.forget(what)
                done.append(f"let go of {what!r}")
            elif kind == "remember":
                memory.add(what)
                done.append(f"kept {what!r} again")
            elif kind == "ink":
                if screen_ink.clear():
                    done.append("cleared the drawing")
        said = ("Undone: " + "; ".join(dict.fromkeys(done))[:240] + ".") if done else "There was nothing I could undo."
        if not_done:
            said += " Not put back: " + "; ".join(not_done)[:160] + "."
        if lost:
            said += " Changed or removed, which I can't put back: " + ", ".join(lost[:6])[:120] + "."
        self.acted.append(f"undo -> ({said[:200]})")
        self._proven = True  # (what was put back and what wasn't, from the disk itself: the report is the evidence)
        try:
            await self.tool_finish(summary=said)
        finally:
            self._proven = False
        self.stop_driving("undone")

    def user_did(self, kind: str, xy: tuple[int, int] | None) -> None:
        """A click or key of the user's own while a step is being shown (from the input monitor's thread)."""
        q, loop = getattr(self, "_guide_q", None), getattr(self, "_guide_loop", None)
        if q is not None and loop is not None:
            loop.call_soon_threadsafe(q.put_nowait, (kind, xy))

    async def _guide(self, line: str) -> tuple[str, str]:
        """guide @"target" "words": an arrow and the words at the target, then the user's own click on it (or their
        typing, for words that start with "Type"). Nothing is pressed for them."""
        from ..act import screen_ink
        from ..act.mapping import Mapping

        desc, ref, words = GUIDE_LINE.match(line).groups()
        f = (getattr(self, "refs", None) or {}).get(ref) if ref else None
        if ref and f is None:
            return "", f"@{ref} isn't a ref Skyhand gave: use the name"
        if f is None:
            d = re.split(r"\\n|\n", desc)[0].strip()
            f = await self._of_its_kind(d) or await self._one_control(d) or await self.resolver.find(d, wait_s=0.6, strict=False)
        if f is None:
            near = self._names_like(desc or "")
            return "", f"could not find {desc!r} on screen to point at" + (f". On screen now: {near}" if near else "")
        frame = self.s.ring.newest()
        if frame is None:
            return "", "no screen picture yet"
        m = Mapping.for_frame(frame)
        bx, by, bw, bh = f.box or (f.x - 20, f.y - 12, 40, 24)
        x1, y1 = m.to_global(bx, by)
        x2, y2 = m.to_global(bx + bw, by + bh)
        sx = m.scale_delta(1, 1)[0]
        typing = bool(TYPES_WORDS.match(words))
        ttl = GUIDE_WAIT_S + 5
        await self._ink(f'label @"{f.label}" "{words.strip()[:60]}" blue', found=f, ttl=ttl)
        pad = 10 * sx
        self._guide_q, self._guide_loop = asyncio.Queue(), asyncio.get_running_loop()
        self.guiding = True
        await self.s.emit("note", text=f"Your turn: {words.strip()[:80]}")
        misses, keys_t = 0, None
        try:
            end = time.monotonic() + GUIDE_WAIT_S
            while True:
                left = (keys_t + 1.5 if keys_t else end) - time.monotonic()
                if left <= 0:
                    if keys_t:  # typed, then a pause: the words are in
                        return f"ok: the user typed into {f.label!r} themselves; look at the new screen for the next step", ""
                    return "", (f"the user hasn't done it in {GUIDE_WAIT_S:.0f} s ({misses} clicks elsewhere): ask whether "
                                "they want to go on, in a few words")
                try:
                    kind, xy = await asyncio.wait_for(self._guide_q.get(), left)
                except asyncio.TimeoutError:
                    continue
                if "key" in kind:
                    if typing:
                        keys_t = time.monotonic()
                    continue
                if xy is None or (x1 - pad <= xy[0] <= x2 + pad and y1 - pad <= xy[1] <= y2 + pad):
                    if typing:  # (clicked into the field first: the typing comes next)
                        continue
                    await asyncio.sleep(0.5)  # (what the click opens is on screen by then)
                    return f"ok: the user clicked {f.label!r} themselves; look at the new screen for the next step", ""
                misses += 1
        finally:
            self.guiding = False
            self._guide_q = None
            screen_ink.clear()

    def _disk_proof(self, request: str) -> str | None:
        """File work done by commands, every part of the request true on disk (live/filecheck.py)."""
        from .filecheck import proven

        steps = [w for k, w in (getattr(self, "_undo_steps", None) or []) if k == "files"]
        if not steps or not FILE_WORK.search(request) or not all(
                re.match(r"\s*run\b", a) and "(ok: exit 0" in a for a in self.acted):
            return None
        return proven(request, steps[-1]["folder"])

    def _marked_before_shot(self, request: str) -> bool:
        """A screenshot asked for with something marked on it: a drawing was made before the last picture, and not
        cleared in between. True when nothing was to be marked."""
        if not re.search(r"\b(?:circl|mark|highlight|arrow|label|underlin|box|point)", request, re.I):
            return True
        last = max((i for i, a in enumerate(self.acted) if "(ok: saved" in a), default=-1)
        drawn = [i for i, a in enumerate(self.acted[:last]) if "(ok: drew" in a]
        return bool(drawn) and not any(INK_CLEAR.match(a.rpartition(" -> ")[0]) for a in self.acted[drawn[-1]:last])

    async def _snap(self, line: str) -> tuple[str, str]:
        """screenshot / screenshot window / screenshot @"target": a picture saved for the user and copied."""
        from ..act import snapshot_file
        from ..act.mapping import Mapping

        whole, desc, ref, name = SNAP_LINE.match(line).groups()
        box = None
        if (whole or "").lower() == "window":
            box = snapshot_file.front_window_box()
            if box is None:
                return "", "no window is in front"
        elif desc or ref:
            f = (getattr(self, "refs", None) or {}).get(ref) if ref else None
            if f is None:
                if ref:
                    return "", f"@{ref} isn't a ref Skyhand gave: use the name"
                d = re.split(r"\\n|\n", desc)[0].strip()
                f = await self._of_its_kind(d) or await self._one_control(d) or await self.resolver.find(d, wait_s=0.6, strict=False)
            if f is None:
                return "", f"could not find {desc!r} on screen to take a picture of"
            frame = self.s.ring.newest()
            if frame is None:
                return "", "no screen picture yet"
            m = Mapping.for_frame(frame)
            bx, by, bw, bh = f.box or (f.x - 40, f.y - 20, 80, 40)
            x1, y1 = m.to_global(bx, by)
            x2, y2 = m.to_global(bx + bw, by + bh)
            pad = 24 * m.scale_delta(1, 1)[0]
            box = (round(x1 - pad), round(y1 - pad), round(x2 - x1 + 2 * pad), round(y2 - y1 + 2 * pad))
        await asyncio.sleep(0.12)  # (a drawing just sent is on the screen by then)
        try:
            path, size, copied = await asyncio.to_thread(snapshot_file.take, box, (name or "").strip())
        except Exception as exc:
            return "", f"the screenshot failed ({type(exc).__name__}: {str(exc)[:120]})"
        return (f"ok: saved {path} ({size[0]}x{size[1]})" + (", and copied it" if copied else "")
                + ". If that was what the request asked, call finish"), ""

    async def _media(self, line: str) -> tuple[str, str]:
        """media seek 1:23 / play / pause / speed 1.5 ...: the player in front, directly (act/media.py)."""
        from ..act import media

        cmd, why = media.parse(line)
        if cmd is None:
            return "", why
        asker = getattr(self.s, "page_media", None)
        return await media.control(cmd, page=asker, front_is_browser=bool(self._address_now()))

    async def _run(self, line: str) -> tuple[str, str]:
        """run "command" in "folder": a command in a folder of the user's, its output given back (act/shell.py)."""
        from ..act import shell

        status, shown, err = await shell.carry_out(line, self.request or self.user_text or "")
        while shell.UNDO:
            self._undo_steps = [*(getattr(self, "_undo_steps", None) or []), ("files", shell.UNDO.pop(0))]
        if shown:
            self._reads.append(shown)
            self._ran = [*getattr(self, "_ran", []), shown if len(shown) <= 1500 else shown[:300] + " … " + shown[-1200:]][-4:]
            self.seen_text = (getattr(self, "seen_text", "") + "\n" + shown)[-200_000:]
        return status, err

    def _address_now(self) -> str:
        """The page address in front, from the screen already read (no new read)."""
        els = (getattr(self, "_screen_cache", None) or (0, []))[1] or []
        return next((str(e.get("value") or e.get("title") or "") for e in els
                     if ADDRESS_BAR.search(str(e.get("title") or e.get("label") or ""))
                     or str(e.get("title") or "").startswith("Page address")), "")

    async def _folder_tip(self, request: str, looking: "asyncio.Future | None" = None) -> str:
        """A folder is in front and the request makes, moves, copies, renames or sorts files: one run command does
        it in one step, where menus take several clicks each (they cost ~9 s for three folders, a command ~2 s)."""
        if not FILE_WORK.search(request):
            return ""
        m = DISK_PATH.search(self._address_now())
        if not m:
            for e in (getattr(self, "_screen_cache", None) or (0, []))[1] or []:
                for t in (str(e.get("title") or ""), str(e.get("value") or "")):
                    if re.match(r"\s*address\b", t, re.I) and (m := DISK_PATH.search(t)):
                        break
                if m:
                    break
        where = m.group(0).strip() if m else ""
        if not where:  # (a file window often shows only the folder's name: Windows says which folder it is)
            from ..act import shell

            try:  # (started with the request, beside the screen read)
                front = await asyncio.wait_for(asyncio.shield(looking) if looking is not None
                                               else asyncio.to_thread(shell.folder_in_front), 0.6)
            except Exception:
                front = None
            where = str(front) if front is not None else ""
        if not where:
            return ""
        held = ""
        import os

        try:  # its real names: a file window often hides extensions ("notes" is notes.txt), and a command needs them
            names = await asyncio.wait_for(asyncio.to_thread(
                lambda: sorted((e.name + ("/" if e.is_dir() else "")) for e in os.scandir(where))), 0.3)
            if names:
                held = (f" It holds: {', '.join(names[:40])}" + (f" and {len(names) - 40} more" if len(names) > 40 else "")
                        + " (these are the full names: use them).")
        except Exception:
            pass
        return (f"The window in front shows the folder {where}.{held} For this, one run command (leave out in "
                "\"folder\": it runs in that folder) does every part in one step, all in one act: e.g. run \"New-Item "
                "-ItemType Directory 'A','B'; Move-Item '*.txt' 'A'; Rename-Item 'Old' 'New'\". Clicking menus "
                "takes several steps for each item.")

    def _routine_note(self, request: str) -> str:
        """How a request of the same kind was done on this site before (routines.py), and where this one starts."""
        from . import routines
        from .policy import site_of

        address = self._address_now()
        web = site_of(address) if address and re.search(r"^\w+://|^[\w-]+(?:\.[\w-]+)+(?:[/:?#]|$)", address.split(" = ", 1)[-1].strip().strip("'\"")) else ""
        self._routine_site = web or self._front_program()  # (a folder's address is no site: the program it is in)
        r = routines.recall(self._routine_site, request)
        self.routine_used = r is not None
        self._routine = r
        return routines.as_note(r) if r is not None else ""

    async def _replay(self, request: str) -> str:
        """Muscle memory: a request done before (the same, or with other values) is done again with the steps that
        worked, each checked as it runs, and the finish check decides, without a turn of the model. "" when it
        doesn't apply; otherwise what was done, for the model to go on from, when it didn't finish."""
        from . import routines

        r = getattr(self, "_routine", None)
        if r is None or not self.may_act or has_consequence(request):
            return ""
        lines = routines.adapt(r, request)
        if not lines:
            return ""
        t0 = self.s.clock.now()
        before_n = len(self.acted)
        res = await self.tool_act(lines)
        self._proven = res.get("ok") and routines.proven(
            r, request, [a.rpartition(" -> ")[2] for a in self.acted[before_n:]])
        self.trace.append({"t": round(self.s.clock.now(), 3), "replay": len(lines), "ok": bool(res.get("ok")),
                           "ms": round((self.s.clock.now() - t0) * 1000)})
        if res.get("ok"):
            before = self.finish_rejections
            try:
                fin = await self.tool_finish(summary="Done, the same way as last time.")
            finally:
                self._proven = False
            if fin.get("status") == "confirmed":
                return "done"
            self.finish_rejections = before  # (Skyhand's own try: not the model's claim)
            why = "; ".join(fin.get("problems") or []) or fin.get("why") or "the check didn't confirm it"
            self.trace.append({"t": round(self.s.clock.now(), 3), "replay_check": fin.get("status"), "why": why[:300]})
            return (f"Skyhand did these steps again, as they worked for \"{r.request}\": {'; '.join(lines)}. The "
                    f"finish check says: {why}. Look at the screen and do only what is still missing.")
        done = "; ".join(str(d) for d in res.get("done") or []) or "nothing"
        return (f"Skyhand tried the steps that worked for \"{r.request}\". Done: {done}. It stopped: "
                f"{str(res.get('error') or 'a step failed')[:300]}. Look at the screen and go on from there.")

    async def _folders_now(self) -> str:
        """For the finish check, after commands: what the folders they ran in hold now, read from the disk (the end
        state itself, plainer than putting the commands' reports together, one of which may have failed)."""
        from pathlib import Path

        from ..act import shell

        out = []
        for where in dict.fromkeys(m.group(1) for r in getattr(self, "_ran", None) or []
                                   for m in [re.search(r"\(in (.+?)\)\n", r)] if m):
            try:
                snap = await asyncio.to_thread(shell.snapshot, Path(where))
            except Exception:
                continue
            names = sorted(snap)
            out.append(f"{where}: " + ", ".join(names[:80]) + (f" and {len(names) - 80} more" if len(names) > 80 else ""))
        return ("\nWhat those folders hold now, read from the disk just now (one level of subfolders; this is the end "
                "state to judge, whatever an earlier command printed):\n" + "\n".join(out[-3:])) if out else ""

    def _acted_whole(self) -> list[str] | None:
        """What was done, each line as it was written (the record shortens long lines), or None when one can't be
        matched to a line that was sent."""
        sent = list(getattr(self, "_lines_sent", None) or [])
        out = []
        for a in self.acted:
            line, sep, status = a.rpartition(" -> ")
            line = line.strip()
            if not sep:
                return None
            if line in sent:
                out.append(a)
                continue
            hit = [l for l in sent if l.startswith(line)] if len(line) >= 100 else []
            if len(set(hit)) > 1:
                return None
            out.append(f"{hit[0]} -> {status}" if hit else a)
        return out

    def _front_program(self) -> str:
        """Where a request outside any web page is done: the program in front ("program:<its file name>"), so a
        folder or an app learns its routines as a site does. "" when unknown."""
        ring = getattr(self.s, "ring", None)
        frame = ring.newest() if ring is not None else None
        front = (getattr(frame, "meta", None) or {}).get("front") if frame is not None else None
        if not front or len(front) < 3 or not front[2]:
            return ""
        from ..act.focus import process_name

        name = process_name(int(front[2]))
        return f"program:{name}" if name else ""

    def _learn_routine(self, request: str) -> None:
        from . import routines

        site = getattr(self, "_routine_site", "")
        whole = self._acted_whole()
        if whole is None:
            return  # a step can't be had whole: a routine missing part of a step is never kept
        began = getattr(self, "_sent_t", None)
        secs = self.s.clock.now() - began if began is not None else None
        if site and routines.learn(site, request, whole, secs):
            self.trace.append({"t": round(self.s.clock.now(), 3), "routine": site})

    async def learn_place(self, request: str) -> None:
        """After a confirmed "open X" that the model worked out: where X is, for next time."""
        name = shortcuts.names_a_place(request)
        if not name or (self.outcome or {}).get("status") != "confirmed" or places.resolve(name) is not None:
            return
        frame = self.s.ring.newest()
        front = frame.meta.get("front") if frame is not None else None
        address = await self._current_address()
        if address and front:
            places.learn(name, address, str(front[1]))

    async def _current_address(self) -> str:
        """The page address in front, when the screen lists one ("" otherwise)."""
        cached = getattr(self, "_screen_cache", None)
        if cached and cached[1] and (self._now() - cached[0] < 0.5 or self._read_still_good()):
            els = cached[1]  # (read a moment ago, as the request was said: nothing changed since)
        else:
            els = await self._prefetch_screen(fresh=True)
        return next((str(e.get("value") or e.get("title") or "") for e in els
                     if ADDRESS_BAR.search(str(e.get("title") or e.get("label") or ""))
                     or str(e.get("title") or "").startswith("Page address")), "")

    async def _verify_click(self, found: Found, before: set[str] | None) -> str:
        """Return an error only if the click likely missed (target gone and screen unchanged)."""
        from .click_guard import hit_at_point

        query = getattr(self.resolver, "ax_query", None)
        if query is None:
            return ""
        perf = getattr(self, "perf", None)
        via = (found.via or "").lower()
        if via == "seen":
            return await self._drawn_reacted(found)
        if via == "ax" or via.startswith("ax"):
            wait_s = float(getattr(perf, "verify_ax_click_s", 0.0))
        elif "grounder" in via:
            wait_s = float(getattr(perf, "verify_grounder_click_s", 0.0))
        else:
            wait_s = float(getattr(perf, "verify_grounder_click_s", 0.0)
                           or getattr(perf, "verify_click_sleep_s", 0.0))
        if wait_s > 0:
            await asyncio.sleep(wait_s)
        els = await self._read_elements(fresh=True)
        if els is None:
            return ""
        after = self._snap_of(els)
        if before is not None and after is not None:
            from .click_guard import click_proved_by_new_text

            if click_proved_by_new_text(found.label, before, after):
                return ""
        if els and hit_at_point(els, found.x, found.y, found.label):
            return ""
        if before is not None and after is not None and after != before:
            return ""
        if not els:
            return ""
        # Ambiguous (target no longer under the point, nothing changed yet): give the page a
        # short beat and poll fresh AX before deciding it missed — avoids a duplicate click.
        poll = float(getattr(perf, "change_poll_s", 0.025))
        deadline = time.monotonic() + max(
            float(getattr(perf, "still_give_up_s", 0.20)), wait_s, poll * 2,
        )
        while time.monotonic() < deadline:
            await asyncio.sleep(poll)
            els = await self._read_elements(fresh=True)
            if els is None:
                return ""
            if els and hit_at_point(els, found.x, found.y, found.label):
                return ""
            after = self._snap_of(els)
            if before is not None and after is not None and after != before:
                return ""
        if found.role in ("AXRadioButton", "AXCheckBox") and await self._click_its_label(found, before):
            return ""
        from .click_target import BUTTON_ROLES, _inside_element, candidate_text, detect_foreground_modal

        modal = detect_foreground_modal(els or [])
        if modal is not None and not _inside_element({"x": found.x, "y": found.y, "w": 1, "h": 1}, modal):
            from .popups import way_out

            inside = way_out([b for b in els if b.get("role") in BUTTON_ROLES and candidate_text(b) and _inside_element(b, modal)])
            names = ", ".join(dict.fromkeys(f'"{candidate_text(b)}"' for b in inside))[:300]
            out = f' The safe way out is click @"{candidate_text(inside[0])}".' if inside else ""
            return (f"click missed {found.label!r}: a window or notice is in front of the page and takes the clicks. Deal with it "
                    f"first (its buttons: {names}).{out} Then click {found.label!r} again.")
        if getattr(self, "_downloads_before", None) and DOWNLOAD.search(f"{self.request or self.user_text} {found.label}") \
                and (got := await self._came_down(DOWNLOAD_WAIT_S)):
            self._drawn_note = got  # (the click worked: what it brought is a file, not a change on the page)
            return ""
        return (f"click missed {found.label!r}: read() and try click @\"…\" with the exact on-screen name.")

    async def _drawn_reacted(self, found) -> str:
        """After a click on drawn words (nothing listed there): it worked if the words drawn in the window changed;
        Windows' list can't tell, as nothing in it changes."""
        seen = getattr(self.resolver, "seen_text", None)
        was = getattr(self.resolver, "last_seen", None)
        if seen is None or was is None:
            return ""
        texts = lambda rows: sorted(r["text"] for r in rows or [])  # noqa: E731
        end = time.monotonic() + DRAWN_REACT_S
        while time.monotonic() < end:
            await asyncio.sleep(0.15)
            now = await seen(fresh=True)
            if now and texts(now) != texts(was):
                new = [t for t in texts(now) if t not in texts(was)][:6]
                gone = [t for t in texts(was) if t not in texts(now)][:6]
                self._drawn_note = ("The window's drawing changed" + (f": it now shows {', '.join(map(repr, new))}" if new else "")
                                    + (f" (no longer {', '.join(map(repr, gone))})" if gone else "") + ".")
                return ""
        return (f"clicked the drawn words {found.label!r}, and nothing drawn in the window changed: if they are a "
                "button it may need a moment, or a click a little to their side; otherwise they are only a label.")

    async def _click_its_label(self, found, before) -> bool:
        """A round or square choice that is hidden behind its own label (many pages draw their own): the label takes
        the click. True when that changed something."""
        name = re.sub(r"^\S+ '|'$", "", found.label)
        els = await self._read_elements(recent=True) or []
        label = min((e for e in els if e.get("role") == "AXStaticText" and str(e.get("title")) == name
                     and abs(e["x"] - found.x) < 300 and abs(e["y"] + e["h"] / 2 - found.y) < 30),
                    key=lambda e: abs(e["x"] - found.x), default=None)
        if label is None:
            return False
        await self.s.live_act([f"click {round(label['x'] + label['w'] / 2)} {round(label['y'] + label['h'] / 2)}"])
        await asyncio.sleep(self.perf.change_poll_s * 4)
        after = await self._snapshot(fresh=True)
        return before is not None and after is not None and after != before

    async def _prefetch_screen(self, *, fresh: bool = False) -> list:
        els = await self._read_elements(fresh=fresh)
        if els is None:
            return []
        self._screen_cache = (self._now(), els)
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
        return ""

    def _warm_judge(self) -> None:
        """Open the judge's connection while the request is being worked on: its first answer otherwise also
        waited for the connection to be set up, and missed its time (left unconfirmed)."""
        base = getattr(getattr(self.decider, "provider", None), "base_url", "") or ""
        if not base:
            return
        try:
            from ..providers._http import warm

            asyncio.get_running_loop().create_task(warm(base))
        except RuntimeError:
            pass  # (no loop: nothing to warm)

    def begin(self, request: str) -> None:
        """A new request: what finish checks against, and the state it compares with."""
        self._undo_prev = getattr(self, "_undo_steps", None) or []  # what the request before can be undone by
        self._undo_steps = []
        self.request = request
        self._warm_judge()
        self._plan, self._plan_given = "", False  # the second look at a longer request (planner.py)
        self._lines_sent = []
        self._facts = None  # what the request says must be true (read on the first act)
        self._facts_blocked = False
        self._facts_said: set = set()
        self._square = None
        self.pressable = set()
        self.seen_text = ""
        self.outcome = None
        self.acted = []
        self._game_over = False
        self._ran = []  # what the commands of this request printed (run lines): evidence like a page's text
        self.clicks = []
        self._focus_field = None
        self._nav_hint = None
        self._downloads_before = {d: _listing(d) for d in getattr(self.s, "download_dirs", [])}
        self._files_told = set()
        self._dismissed = set()
        self._opened = {}
        self._stumbles = {}
        self._given = {}
        self._filled = {}
        self._wrote_at = ""
        self._spoken = ""
        self._nudged = {}
        self._mine = set()
        self._notes = []
        self._plan_said = 0
        self._beaten = False
        self._looks = 0
        self._batches = []
        self._pictured = None
        self._unread = []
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
        self._last_batch_screen = None
        self._last_instruction_t = -1e9
        self._strategy_phase_done = None
        self._shortcut_opened_url = None
        self._shortcut_opened_did = ""
        self._strategy_note = ""
        self._nav_hint = None
        self._after = None
        self._screen_cache = None
        self._screen_text_cache = None
        self.refs = {}
        self._last_found = None
        self.last_act_t = None
        self._reflex_next = None
        self._follow_addendum = None
        self.scope = harness.build_scope(request, follow_up=False)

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
            self._facts, self._facts_said, self._facts_blocked = None, set(), False  # (read again with the new words)
        self.outcome = None
        self.finish_rejections = 0
        self.failures.in_a_row = 0
        self.driving = True
        self.drive_stopped = ""
        self._turn_ended = False
        self._drive_t0 = self.s.clock.now()
        self._said_t = time.monotonic()
        self._last_instruction_t = self.s.clock.now()
        self._follow_addendum = addendum
        self.acted = self.acted[-ACTED_KEEP:]
        self.seen_text = self.seen_text[-80_000:]
        self._reflexed = False
        self._reflex_until = 0.0
        self._strategy_note = ""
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
            if not self.driving or self.tasks:
                continue
            now = self.s.clock.now()
            quiet_need = self.perf.drive_quiet_s + (0.35 if self.drive_steps > 12 else 0.0)
            if now - max(self._last_event_t, self.last_tool_t) < quiet_need:
                continue
            if getattr(self, "_mid_turn", False) and now - self._last_event_t < ANSWER_WAIT_S:
                # Its turn hasn't ended (its voice is still being made): an answer it has said whole is checked now,
                # and it is never cut short by a nudge.
                self._spoken_rejected = False
                if await self._spoken_answer(keep=True):
                    continue
                if self._spoken_rejected:  # a wrong or partial answer: told now, not after its voice ends
                    self.drive_steps += 1
                    self._turn_ended = False
                    self._told_t = now
                    await self._tell(self.next_step_text())
                continue
            if not self._turn_ended or now - getattr(self, "_told_t", -99.0) < ANSWER_WAIT_S:
                continue  # (it is answering what it was just told)
            if self._owed_t and now - self._owed_t < ANSWER_WAIT_S:
                continue  # it is answering the last result: a nudge now would start a second turn beside it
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
            if await self._spoken_answer():
                continue
            self.drive_steps += 1
            self._turn_ended = False
            await self._tell(self.next_step_text())

    async def _spoken_answer(self, *, keep: bool = False) -> bool:
        """The model said the answer instead of calling finish: check that, rather than ask for it again.
        keep: while it is still speaking (the words so far stay; each sentence is checked once)."""
        said = (self.agent_text or self._spoken).strip()
        if not keep:
            self._spoken = ""
        if said and said == getattr(self, "_spoken_checked", None):
            return False
        if keep and (not said.rstrip("\"'”’»)]` ").endswith((".", "!", "。")) or GOING_ON.search(said)):
            return False
        self._spoken_checked = said
        asks = bool(ASKS_ANSWER.search(self.request))
        if not asks and DONE_CLAIM.search(said) and self.acted and len(said.split()) >= 3 \
                and said.rstrip("\"'”’»)]` ").endswith((".", "!", "。")) and not GOING_ON.search(said) \
                and self.finish_rejections < MAX_FINISH_REJECTIONS:
            # "I've sorted the files.": a request to do something, said to be done: checked now, as finish would be,
            # instead of after the model has finished speaking and is asked again (it cost ~5 s)
            before = self.finish_rejections
            fin = await self.tool_finish(summary=said)
            if fin.get("status") == "confirmed":
                self.stop_driving("finish: confirmed")
                return True
            self.finish_rejections = before
            self._spoken_rejected = fin.get("status") == "not_done"
            return False
        if not self.acted or not asks or not (values(said) or len(said.split()) >= 4) \
                or not said.rstrip("\"'”’»)]` ").endswith((".", "!", "。")) \
                or GOING_ON.search(said) or self.finish_rejections >= MAX_FINISH_REJECTIONS:
            return False
        before = self.finish_rejections
        fin = await self.tool_finish(summary=said, answer=said)
        if fin.get("status") == "confirmed":
            self.stop_driving("finish: confirmed")
            return True
        self.finish_rejections = before  # (it never claimed to be done: a spoken answer isn't counted)
        # The check's reason stays, so the next word to the model says what the answer lacks (cleared, it gave the
        # same answer again).
        self._spoken_rejected = fin.get("status") == "not_done"
        return False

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
        """Independent of the model's claim, and from what Skyhand itself saw: values must be on screen,
        a download must exist, the last action must have had an effect. Only where that is not enough
        (something sent, ordered or deleted, or a step that failed) is another model asked."""
        request = self.request or self.user_text
        problems: list[str] = []
        downloaded: list[str] = []  # a download shows nothing on screen: the file is the evidence
        fresh = await self.tool_read(max_chars=200_000, below=False)
        claim = values(answer + " " + summary)
        end = time.monotonic() + (PAGE_WAIT_S if claim and getattr(self.s, "read_below", None) else 0.0)
        while time.monotonic() < end and not all(on_screen(v, request + "\n" + self.seen_text + "\n" + "\n".join(self.acted))
                                                 for v in claim):
            fresh = await self.tool_read(max_chars=200_000)  # the rest of the page too, or one still opening
            await asyncio.sleep(0.1)
        screen = (self.seen_text + "\n" + (fresh.get("text", "") if fresh.get("ok") else "")
                  + "\n" + "\n".join(self.acted))
        missing = [v for v in values(answer + " " + summary) if not on_screen(v, request) and not on_screen(v, screen)]
        if missing:  # a total or a price for several, worked out from numbers that are there
            claim_vals = values(answer + " " + summary)
            missing = [v for v in missing if v not in worked_out(claim_vals, [v for v in claim_vals if v not in missing], request,
                                                                 screen)]
        wrong = await self._facts_wrong()
        from ..act.media import disagrees, only_media

        wrong += disagrees(request, self.acted)  # the player as it stands against what was asked: play, pause, mute
        from .facts import unfilled

        empty = unfilled(request, self.seen_text, await self._read_elements(recent=True) or [])
        if empty:  # asked to fill a form: a field the source has a value for is still empty
            wrong = wrong + ["still empty: " + ", ".join(empty)]
        if wrong and not self._facts_blocked:  # (once: after that, it is told to the user instead)
            self._facts_blocked = True
            why = "the screen disagrees with the request: " + "; ".join(wrong)
            self.outcome = {"status": "not_done", "summary": summary, "answer": answer, "problems": [why], "p": None, "evidence": ""}
            return {"ok": True, "status": "not_done", "why": why, "next": f"Not finished: {why}. Change only that, then finish."}
        if wrong:
            problems.append("the screen disagrees with the request: " + "; ".join(wrong))
        lacks = plan_lacks(request, f"{answer} {summary}", self._notes)
        if lacks and self._plan_said < 3:
            self._plan_said += 1
            self.outcome = {"status": "not_done", "summary": summary, "answer": answer, "problems": [lacks], "p": None, "evidence": ""}
            return {"ok": True, "status": "not_done", "why": lacks, "next": f"Not finished: {lacks}. Do that now, then call finish."}
        if lacks:  # asked for often enough: not passed off as done
            problems.append(lacks)
        more = getattr(self.s, "read_below", None)
        if CHOOSING.search(request) and not self._beaten and more is not None:
            from .rank import better_than

            beats = better_than(await more(BELOW_MAX_CHARS) or "", request, f"{answer} {summary}")
            if beats:  # said once: another condition of the request may rule them out
                self._beaten = True
                why = f"the page lists better ones than your answer: {beats}"
                self.outcome = {"status": "not_done", "summary": summary, "answer": answer, "problems": [why], "p": None, "evidence": ""}
                return {"ok": True, "status": "not_done", "why": why, "next": f"Wait: {why}. Check each against all conditions "
                        "of the request. If one fits, that is the answer; if none does, call finish again as before."}
        goal = ASKS_UNTIL.search(request)
        played_out = bool(goal and getattr(self, "_game_over", False) and self.acted and self.acted[-1].startswith("move "))
        if goal and not played_out and (lacking := await self._missing(re.split(r"[.!?]\s", goal.group(1))[0].strip())):
            why = f"not reached yet: {lacking}"
            self.outcome = {"status": "not_done", "summary": summary, "answer": answer, "problems": [why], "p": None, "evidence": ""}
            return {"ok": True, "status": "not_done", "why": why, "next": f"Not finished: {why}. Look at the newest frame and go on."}
        # An action was asked for (no question to answer): look whether the screen shows its result.
        if not goal and getattr(self.backend, "pictures_in_messages", False) and self.acted and not (DOWNLOAD.search(request) and self._files_told) and not problems \
                and not ASKS_ANSWER.search(request) and not ASKS_PLAN.search(request) \
                and not any(re.match(r"\s*(?:drag|fill|sort|media|run|screen\s?shot|watch|remember|forget)\b", a)
                            for a in self.acted) \
                and not all(INK_LINE.match(a.rpartition(" -> ")[0]) or INK_CLEAR.match(a.rpartition(" -> ")[0])
                            for a in self.acted):  # (Skyhand's own drawing, drawn: its drawing code says so)  # (those were checked as they were done;
            # a command's output and its report of the folder are its evidence, judged below, not a picture)
            drew = any(re.match(r"\s*(?:draw|stroke)\b", a) for a in self.acted)
            # (Steps before the last one: a page left behind shows no more trace of them. A drawing keeps every stroke.)
            earlier = "" if drew else "; ".join(a.rpartition(" -> ")[0][:90] for a in self.acted[-8:-1] if re.search(r"\(ok\b|^ok\b", a.rpartition(" -> ")[2]))
            lacking = await self._missing(f"this was done, as far as a screen can show it: {request_short(request)}"
                                          + (f" (earlier steps, which worked and which this screen may no longer show: {earlier}. "
                                             "Don't ask for a trace of them; judge the end result)" if earlier else "")
                                          + (" (every part that is named can be recognised in the drawing)" if drew else
                                             " (what a screen can't show, like the inside of a closed folder, counts as done)"))
            if lacking and not drew and sent_and_confirmed(request, fresh.get("text") or ""):
                self.trace.append({"t": round(self.s.clock.now(), 3), "form_confirmed": lacking[:160]})
                lacking = ""  # (a form that was taken is gone from the page: its details are checked in the steps, below)
            if lacking:
                self._looks += 1
                why = f"the picture of the screen doesn't show all of it yet: missing {lacking}"
                if self._looks > 1:  # looked at again and again: the user hears that it isn't sure
                    problems.append(why)
                else:
                    self.outcome = {"status": "not_done", "summary": summary, "answer": answer, "problems": [why], "p": None, "evidence": ""}
                    return {"ok": True, "status": "not_done", "why": why, "next": f"Not finished: {why}. Add only that, "
                            "nothing that is there already, then finish. "
                            + (self._square_note() if drew else "")}
        if ASKS_PLAN.search(request):  # the times of a plan are worked out, they stand on no page
            missing = [v for v in missing if not CLOCK.search(f"{answer} {summary}"[max(0, f"{answer} {summary}".find(v) - 1):][:len(v) + 5])]
        if ASKS_ANSWER.search(request) and not answer.strip():
            answer = summary
        if missing:
            problems.append(f"not seen in the screen's text: {', '.join(missing[:5])} (read() it, don't guess)")
        if self._unread and any(not on_screen(v, screen) for c in self._unread for v in values(c)):
            problems.append("figures in the table were not seen in anything read: " + ", ".join(self._unread[:6]))
        if ASKS_TO_WRITE.search(request) and not any(WROTE.match(a) for a in self.acted):
            problems.append("the user asked to have something written there, and nothing was typed")
        if ASKS_TO_FILE.search(request) and not any(MOVED.match(a) for a in self.acted):
            problems.append("the user asked to have things moved into folders, and nothing was moved")
        if ASKS_SORTED.search(request) and (why := unsorted(await self._read_elements(recent=True) or [])):
            problems.append(why)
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
        self._judge_why = ""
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
        elif not problems and self.acted and all(re.match(r"\s*media\b.*\(ok:", a, re.S) for a in self.acted) \
                and only_media(request):
            p = 1.0  # (the player itself read back where it stands, and the request asks nothing else of it)
            summary = f"{summary} (the player shows it)".strip()
        elif not problems and self.acted and not getattr(self, "failures", policy.FailureLog()).counts \
                and all(PROVEN.search(a) for a in self.acted) and asks_only_what_was_done(request, self.acted):
            p = 1.0  # (each control read back the value it was given, and the request names nothing else)
            summary = f"{summary} (the controls show it)".strip()
        elif not problems and (self._seen_to_work(request, answer) or ASKS_PLAN.search(request) and not has_consequence(request)):
            p = 1.0  # (a plan: its facts were noted from pages and it has its times, see plan_lacks)
        elif not problems and self.acted and SHOW_ONLY.search(request) and not SHOW_ALSO_DOES.search(request) \
                and all(INK_LINE.match(a.rpartition(" -> ")[0]) and "(ok: drew" in a for a in self.acted) \
                and all(set(words_of(m.group(1))) & set(words_of(request))
                        for a in self.acted for m in [re.search(r"\(ok: drew [a-z ]+? [\"'](?:AX\w+ )?'?([^'\"]+)'?[\"']", a)] if m):
            p = 1.0  # (only shown, around what the request names: nothing in the app changed)
        elif not problems and self.acted and MEMO_ASK.search(request) \
                and all(MEMO_LINE.match(a.rpartition(" -> ")[0]) and "(ok: " in a for a in self.acted):
            p = 1.0  # (kept in, or taken out of, the file: nothing on screen to look at)
        elif not problems and self.acted and TELL_WHEN.search(request) \
                and all(WATCH_LINE.match(a.rpartition(" -> ")[0]) and "(ok: watching" in a for a in self.acted):
            p = 1.0  # (watching, which is all that can be done now: it speaks when it happens)
        elif not problems and self.acted and SNAP_ONLY.search(request) and not SHOW_ALSO_DOES.search(request) \
                and all((INK_LINE.match(a.rpartition(" -> ")[0]) and "(ok: drew" in a)
                        or (SNAP_LINE.match(a.rpartition(" -> ")[0]) and "(ok: saved" in a) for a in self.acted) \
                and all(Path(m.group(1)).is_file() for a in self.acted for m in [re.search(r"\(ok: saved (.+?\.png) ", a)] if m) \
                and any("(ok: saved" in a for a in self.acted) and self._marked_before_shot(request):
            p = 1.0  # (the picture is there, as a file, with what was to be marked drawn on the screen before it)
        elif not problems and self.acted and (proof := self._disk_proof(request)):
            p = 1.0  # (every part of the request read and found true on the disk itself)
            self.trace.append({"t": round(self.s.clock.now(), 3), "disk_proof": proof[:200]})
        elif not problems and played_out:
            p = 1.0  # (played until its solver found no move left, as was asked)
        elif not problems and getattr(self, "_proven", False):
            p = 1.0  # (a replay whose commands reported the very changes of a confirmed run, with these values)
        elif not problems and self.decider is not None:
            if self.last_act_t is not None:  # judge a screenshot taken after the last action, not before it
                await self.s.ring.wait_for(lambda f: f.t > self.last_act_t + 0.3, timeout=1.5)
            # With the screen's text at hand the judge reads it: a screenshot added made it doubt
            # plain confirmations (0.3 against 0.85 for the same evidence) and costs time.
            # (A drawing is the exception: only the picture shows it.)
            drew = any(re.match(r"(draw|stroke|drag)\b", a) for a in self.acted)
            frame = None if ((fresh.get("text") or "").strip() or getattr(self, "_ran", None)) and not drew else self.s.ring.newest()
            q = Question(name="step_done", kind="predicate",
                         instructions="Was the request completed? Use the latest screenshot, the screen text and the "
                                      "list of actions carried out as evidence.")
            acted = "\n".join(self.acted[-30:]) or "(none)"
            earlier = [ln.strip() for ln in self.seen_text.splitlines()
                       if ln.strip() and SUCCESS.search(ln)][-8:]
            # The model's own claim stays out: the check sees only the request, the actions and
            # the screen. Earlier confirmations (a booking, an order) are not on the final page
            # after moving on to the next step, so show the judge what read() saw in this request.
            text = (f"Request: {request}"
                    + f"\nActions Skyhand actually carried out, in order (with the values they produced):\n{acted}"
                    + ("\nConfirmations the page showed earlier in this same request:\n" + "\n".join(earlier)
                       if earlier else "")
                    + "\nJudge from the final screen together with these actions: fields filled earlier may no longer be "
                      "visible after a submit."
                    + (f"\nWhat the pages of this request showed, in the order they were read (the names and values of the "
                       f"things to choose from):\n{second_look.pages(self.seen_text)}"
                       if CHOOSING.search(request) or ASKS_ANSWER.search(request) else "")
                    + ("\nWhat the commands Skyhand ran printed, and what they made or changed in the folder (sizes, how "
                       "long a sound or video plays): judge by this whether they did what was asked. It was read from the disk "
                       "after they ran: where a file window on screen shows otherwise, the window hasn't redrawn yet and "
                       "this is right:\n"
                       + "\n---\n".join(getattr(self, "_ran", [])) if getattr(self, "_ran", None) else "")
                    + (await self._folders_now())
                    + f"\nScreen text (accessibility):\n{(fresh.get('text') or '')[:3000]}"
                    # An answer gathered over several pages: where its words were read, so the judge holds it against
                    # all of them, not only the last page (it rejected right answers it couldn't see the source of).
                    + (f"\nWhere the answer's words were read on the pages of this request (read by Skyhand, they count "
                       f"as evidence):\n{excerpts(self.seen_text, answer)}"
                       if ASKS_ANSWER.search(request) and answer.strip() and excerpts(self.seen_text, answer) else "")
                    # A question: the answer is what is judged, so it is shown, to be held against the evidence.
                    + (f"\nThe answer Skyhand is about to give: {answer.strip()[:600]}\nThis was a question: say it is "
                       "completed only if that answer is right and complete by the evidence above (it leaves out nothing "
                       "the evidence shows that the question asks for; asked which or what things, every one the "
                       "evidence lists that fits the question's words in their everyday sense is named, a new or added "
                       "one included). An answer that names exactly what was asked for, as the evidence shows it, is "
                       "complete: a single name or number can be the whole answer." if ASKS_ANSWER.search(request)
                       and answer.strip() else ""))
            evidence = text
            try:
                answers = await hedged(lambda: self.decider.decide([q], text=text, images=[frame] if frame else []),
                                       JUDGE_WAIT_S + (1.5 if frame else 0.0),  # (a picture takes the judge 2-3 s)
                                       JUDGE_HEDGE_S + (1.5 if frame else 0.0))
                p = answers[0].probability if answers else None
                self.metrics.decisions += 1
                self._judge_why = "" if p is not None else "the check gave no answer"
            except Exception as exc:
                p = None
                self._judge_why = ("the check didn't answer in time" if isinstance(exc, (asyncio.TimeoutError, TimeoutError))
                                   else f"the check failed ({type(exc).__name__}: {str(exc)[:120]})")
            lacking = ""
            if p is not None and p < FINISH_THRESHOLD and frame is None and getattr(self.decider, "provider", None) is not None:
                whole, lacking = await second_look.look(self.decider.provider, text)
                self.trace.append({"t": round(self.s.clock.now(), 3), "second_look": whole, "missing": lacking, "p": p})
                if whole:
                    p = FINISH_THRESHOLD
            if p is not None and p < FINISH_THRESHOLD and lacking:
                problems.append(f"not all of it is done or right yet: {lacking}")
            elif p is not None and p < FINISH_THRESHOLD:
                ran = getattr(self, "_ran", None)
                problems.append("the answer leaves out or gets wrong something the screen or the command output shows: "
                                "read it again, all of it, and answer from it (asked which or what things: name every one "
                                "listed that fits the question, new or added ones too; don't give the same answer again)"
                                + (f". The output was:\n{ran[-1][-900:]}" if ran else
                                   f". The screen shows now:\n{(fresh.get('text') or '')[:1500]}"
                                   if (fresh.get('text') or '').strip() else "")
                                if ASKS_ANSWER.search(request) and answer.strip()
                                else "the screen does not show the request complete yet")
        if problems:
            status = "not_done" if p is not None or any("download" in x or "not seen" in x for x in problems) else "unverified"
        else:
            status = "confirmed" if p is not None or self.decider is None or downloaded else "unverified"
        if status == "confirmed":
            harness.note_confirmed(getattr(self, "scope", None))
            self._learn_routine(request)
        if status != "confirmed":
            self.finish_rejections = getattr(self, "finish_rejections", 0) + 1
        provider = getattr(self.decider, "provider", None)
        if status == "confirmed" and provider is not None and answer.strip():
            from . import notes

            if notes.other_language(request, answer):
                answer = await notes.in_the_language_of(provider, request, answer)
        self.outcome = {"status": status, "summary": summary, "answer": answer, "problems": problems, "p": p,
                        "evidence": evidence[:2500]}
        self.trace.append({"t": round(self.s.clock.now(), 3), "finish": self.outcome})
        res = {"ok": True, "status": status, "why": "; ".join(problems) or (getattr(self, "_judge_why", "") if status == "unverified" else "")}
        if status == "confirmed" and answer.strip():
            await self.s.emit("say", text=answer.strip()[:300])  # the user sees the checked answer itself
            res["next"] = "Confirmed and shown to the user. Say nothing more."
        if status != "confirmed" and self.finish_rejections >= MAX_FINISH_REJECTIONS:
            # Checked enough times: more calls only repeat the same verdict and cost seconds each.
            res["next"] = ("Stop calling finish: it has been checked enough. Tell the user, in one or two sentences, "
                           "what you did and that Skyhand could not confirm all of it on screen.")
        elif status != "confirmed":
            res["next"] = ("It is NOT done: do not tell the user it is. Fix what is wrong and call finish again, or "
                           "tell the user plainly what is still not done or not confirmed." if status == "not_done" else
                           "Skyhand could not confirm it: tell the user it may be done but is unconfirmed.")
        return res

    def _square_note(self) -> str:
        """Where the square that draw's numbers count in lies in the picture of the screen: without it, what is
        seen there can't be matched with what is drawn."""
        ring = getattr(self.s, "ring", None)
        frame = ring.newest() if ring is not None else None
        if frame is None or not getattr(self, "_square", None):
            return ""
        x, y, size = self._square
        at = [round(1000 * v) for v in (x / frame.width, y / frame.height, (x + size) / frame.width, (y + size) / frame.height)]
        return (f"Draw's square (0 0 to 1000 1000) lies in the picture from {at[0]} {at[1]} to {at[2]} {at[3]} (thousandths of its width "
                "and height): a place seen at X Y of the picture is "
                f"((X - {at[0]}) / {max(1, at[2] - at[0]) / 1000:.3f}, (Y - {at[1]}) / {max(1, at[3] - at[1]) / 1000:.3f}) for draw.")

    async def _reached(self, goal: str) -> bool:
        """Does the picture of the screen show what was to be reached? True when nobody can say."""
        return not await self._missing(goal)

    async def _missing(self, goal: str) -> str:
        """What the picture of the screen doesn't show yet of this, in a few words; "" when it shows all of it, or
        when nobody can say. (Which part is missing is what the next step needs: "no" alone made it add things
        that were there already.)"""
        provider = getattr(self.decider, "provider", None)
        if provider is None or not hasattr(self.s, "ring"):
            return ""
        if self.last_act_t is not None:
            await self.s.ring.wait_for(lambda f: f.t > self.last_act_t + 0.3, timeout=1.5)
        frame = self.s.ring.newest()
        if frame is None:
            return ""
        from ..types import Message

        ask = (f"Look at the screenshot. Is this true on it right now: {goal}?\n"
               "Answer DONE when it is, counting what is clearly there even if drawn or shown simply. Otherwise answer "
               "MISSING: and, in a few words, only what isn't there or is wrong. A score, a counter, a title or a best "
               "result is not the thing itself.")

        async def look() -> str:
            return "".join([d async for d in provider.stream([Message("user", ask)], images=[frame], max_tokens=60)])

        try:
            said = (await asyncio.wait_for(look(), JUDGE_WAIT_S + 1)).strip()
        except Exception:
            return ""
        self.trace.append({"t": round(self.s.clock.now(), 3), "looked": said[:160]})
        m = re.search(r"missing\s*:\s*(.+)", said, re.I | re.S)
        return " ".join(m.group(1).split())[:200] if m and not re.match(r"\W*done\b", said, re.I) else ""

    def _seen_to_work(self, request: str, answer: str) -> bool:
        """Skyhand's own evidence is enough: the last step ran and changed the screen, or the answer
        (its numbers already checked) was there to read. Not for steps with consequences."""
        failures = getattr(self, "failures", None) or policy.FailureLog()
        chose = CHOOSING.search(BY_PLACE.sub(" ", request) if getattr(self, "_as_expected", False) else request)
        if failures.in_a_row or has_consequence(request) or chose and not answer.strip():
            return False
        if any(CONSEQUENCE.search(m.group(1)) for a in self.acted
               if (m := re.match(r'(?:click|double)\s+@"([^"]+)"', a)) and m.group(1) not in self._titles):
            return False
        if answer.strip() and ASKS_ANSWER.search(request):
            # A number, checked against the screen already, is the whole answer ("born in 1906"); words ("app.py")
            # can be right and still leave something out: those go to the judge.
            return bool(values(answer)) and not re.search(r"\b(which|what)\b.*\b(files?|items?|ones|things|names?)\b|"
                                                         r"\b(list|all|every)\b", request, re.I)
        return bool(self.acted) and bool(self._changes) and not self._changes[-1].startswith("Nothing")

    @staticmethod
    def _value_at_point(els: list[dict] | None, x: float, y: float) -> str | None:
        hits = [e for e in els or [] if e.get("x", 0) <= x <= e.get("x", 0) + e.get("w", 0)
                and e.get("y", 0) <= y <= e.get("y", 0) + e.get("h", 0) and e.get("role") != "AXStaticText"]
        if not hits:
            return None
        return str(min(hits, key=lambda e: e.get("w", 0) * e.get("h", 0)).get("value") or "")

    async def _field_value(self, found) -> str | None:
        """The value of whatever element is under this point now (a text field's text)."""
        return self._value_at_point(await self._read_elements(fresh=True), found.x, found.y)

    async def _typed_took(self, found, text: str, before: set[str] | None,
                          after: set[str] | None) -> tuple[bool, set[str] | None]:
        """Did the typed text land in the field (or appear on screen)? Poll fresh AX briefly:
        OS key events and rich editors often update a few milliseconds after the batch returns."""
        name = re.sub(r"^\S+ ", "", found.label).strip("'")

        def rewritten() -> bool:
            """The field may have moved (its calendar opened), and the site may write it in its own way
            ("03/12/2027" becomes "Fri, Mar 12"): a field of that name holds something it didn't before."""
            for e in els or []:
                if e.get("role") in TEXT_ROLES and e.get("value") and name and e.get("title") == name \
                        and not self._snap_of([e]) & (before or set()):
                    self._rewrote = f"{name} now holds {str(e['value'])[:80]!r}"
                    return True
            return False

        els = await self._read_elements(fresh=True)
        latest = self._snap_of(els)
        if policy.text_took(text, self._value_at_point(els, found.x, found.y), before, latest):
            return True, latest if latest is not None else after
        perf = getattr(self, "perf", None)
        poll = float(getattr(perf, "change_poll_s", 0.025))
        end = time.monotonic() + max(float(getattr(perf, "change_wait_s", 0.08)), min(poll * 2, 0.03))
        while time.monotonic() < end:
            await asyncio.sleep(poll)
            els = await self._read_elements(fresh=True)
            latest = self._snap_of(els)
            if policy.text_took(text, self._value_at_point(els, found.x, found.y), before, latest):
                return True, latest if latest is not None else after
        return rewritten(), latest if latest is not None else after

    async def _value_at(self, found) -> str | None:
        """What the element under this point shows now (a dropdown's chosen option)."""
        els = await self._read_elements(fresh=True)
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
