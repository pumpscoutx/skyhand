"""Requests with one obvious way to do them, done with no model turn: open something, search something.

Only the shape of the sentence is known here ("open X", "search X for Y"), never the apps or sites
themselves. What X is gets looked up when it is said (places.resolve): an address, an app installed
on this computer, or a place Skyhand has already opened for this user. Anything else, and any request
that asks for more, goes to the model, which can see the screen and knows the world.

Nothing is ever sent, bought or submitted from here, apart from a search.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from urllib.parse import quote_plus

from . import places

# "Search the web for ..." when no site is named. A setting, not a rule: any engine's address works.
WEB_SEARCH_URL = os.environ.get("SKYHAND_SEARCH_URL", "https://www.google.com/search?q={q}")
PAGE_ADDRESS = re.compile(r"^\s*Page address:\s*", re.I)  # (how the address is written in a page's text; not part of it)
SEARCH_FIELD = 'click @"search field"'  # whatever the page or app calls it: matched by kind, not by name

POLITE = r"^(?:(?:hey|ok|okay)\s+)?(?:sky(?:hand)?[,\s]+)?(?:please\s+|can you\s+|could you\s+|would you\s+|i want to\s+|i'?d like to\s+)*"
END = r"\s*(?:for me|please|now)?[.!?\s]*$"
MORE = re.compile(r"\b(and then|then|after that|and (?:click|play|open|tell|buy|add|reply|download|watch|read|send|book|search|find))\b", re.I)
SPOKEN_TLD = re.compile(r"\b([a-z0-9][a-z0-9-]*)\s+dot\s+(com|org|net|io|ai|dev|app|co|uk|de|fr|edu|gov)\b", re.I)
ANOTHER_SENTENCE = re.compile(r"[.!?]\s+\S")
OPEN_THEN_DO = re.compile(r"\bopen\s+(?:the\s+)?\S+\s+(?:and\s+)?(?:search|play|click|find|buy|add|go)\b", re.I)
ASKS_ANSWER = re.compile(r"\b(tell me|and tell|and give|what|which|how much|how many|price|cheapest|under|below|less than)\b", re.I)

NAME = r"[\w][\w .+'&-]{0,48}?"
VERB = r"(?:open|go to|goto|launch|start|visit|take me to|bring up|pull up|show me)"
OPEN = re.compile(POLITE + VERB + r"\s+(?:up\s+)?(?:the\s+|my\s+)?(?P<name>" + NAME + r")"
                  r"(?P<full>\s+(?:in\s+)?(?:full[- ]?screen|maximized?))?(?:\s+(?:website|site|web ?page|app))?"
                  r"(?:\s+(?:on my (?:pc|computer)|from (?:the )?taskbar|(?:while |when )?here))?" + END, re.I)
OPEN_FIRST = re.compile(POLITE + VERB + r"\s+(?:the\s+|my\s+)?(?P<name>" + NAME + r")(?:\s+(?:website|site|app))?"
                        r"\s*(?:,|[.!?]\s|\band\b|\bthen\b)", re.I)
OPEN_AND_SEARCH = re.compile(POLITE + VERB + r"\s+(?P<name>" + NAME + r")\s+and\s+(?:search|look)\s+for\s+(?P<q>.+?)" + END, re.I)
SEARCH_IN = re.compile(POLITE + r"search\s+(?:on\s+|in\s+)?(?P<name>" + NAME + r")\s+for\s+(?P<q>.+?)" + END, re.I)
SEARCH_ON = re.compile(POLITE + r"(?P<verb>search for|search|look up|look for|find|play|put on|watch)\s+(?P<q>.+?)\s+(?:on|in|using)\s+"
                       r"(?P<name>" + NAME + r")" + END, re.I)
SEARCH_WEB = re.compile(POLITE + r"(?:google|search (?:the )?(?:web|internet|online) for)\s+(?P<q>.+?)" + END, re.I)
SEARCH_HERE = re.compile(POLITE + r"search (?:this |the )(?:site|page|app|catalog(?:ue)?)(?: for)? (?P<q>.+?)" + END, re.I)
THE_WEB = {"web", "internet", "online", "google"}  # ("google it" is what people call a web search)


@dataclass
class Shortcut:
    url: str
    did: str  # what Skyhand did, told to the model and the user
    then: list[str] = field(default_factory=list)  # act lines once it is open
    complete: bool = True  # False: the model carries on from there
    app: str | None = None  # an installed app to open or bring forward, not an address
    here: bool = False  # on the page in front: nothing to open


def normalize_spoken(text: str) -> str:
    """Speech arrives as words: "example dot com" is an address."""
    t = re.sub(r"\s+", " ", text or "").strip()
    return SPOKEN_TLD.sub(lambda m: f"{m.group(1)}.{m.group(2).lower()}", t)


def request_has_more_work(text: str) -> bool:
    """True when the utterance asks for more than a single open/search."""
    t = normalize_spoken(text)
    return bool(MORE.search(t) or ANOTHER_SENTENCE.search(t) or OPEN_THEN_DO.search(t))


def _search_lines(q: str) -> list[str]:
    return [SEARCH_FIELD, f'type "{q}"', "press enter"]


def _query(m: re.Match) -> str:
    q = m.group("q").strip().strip("'\"“”").replace('"', "")
    return q if 0 < len(q) <= 120 else ""


def _web(q: str) -> Shortcut:
    return Shortcut(WEB_SEARCH_URL.format(q=quote_plus(q)), f"Searched the web for {q!r}", complete=not ASKS_ANSWER.search(q))


def plan(text: str, address: str = "") -> Shortcut | None:
    """The direct way to do this request, or None when the model should work it out. `address` is
    the page in front, if known."""
    t = normalize_spoken(text)
    if not t or len(t) > 300:
        return None
    address = PAGE_ADDRESS.sub("", address or "").strip()
    more = request_has_more_work(t)
    m = SEARCH_HERE.match(t)
    if m and address:
        q = re.sub(r"\s+and (?:tell|give|let).+$", "", _query(m), flags=re.I).strip()
        if q:
            return Shortcut(address, f"Searched here for {q!r}", then=_search_lines(q), complete=not ASKS_ANSWER.search(t), here=True)
    m = SEARCH_WEB.match(t)
    if m and not more and _query(m):
        return _web(_query(m))
    for rx in (OPEN_AND_SEARCH, SEARCH_IN, SEARCH_ON):
        m = rx.match(t)
        if not m or not _query(m) or (more and rx is not OPEN_AND_SEARCH):
            continue
        q, name = _query(m), m.group("name")
        if places.key(name).removeprefix("the") in THE_WEB:
            return _web(q)
        at = places.resolve(name)
        if at is None:
            continue
        plays = rx is SEARCH_ON and m.group("verb").lower() in ("play", "put on", "watch")
        return Shortcut(at.url, f"Searched {at.name} for {q!r}", then=_search_lines(q), app=at.app,
                        complete=not (plays or ASKS_ANSWER.search(q)))
    m = OPEN.match(t) if not more else None
    if m:
        at = places.resolve(m.group("name"))
        if at is not None:
            full = bool(m.group("full"))
            return Shortcut(at.url, f"Opened {at.name}" + (" in full screen" if full else ""), app=at.app,
                            then=["wait 550", "press f11"] if full else [])
    m = OPEN_FIRST.match(t)
    if m:  # "open X and ...": X now, the rest by the model
        at = places.resolve(m.group("name"))
        if at is not None:
            return Shortcut(at.url, f"Opened {at.name}", app=at.app, complete=False)
    return None


def names_a_place(text: str) -> str | None:
    """X when the whole request is "open X", so that where it led can be remembered (places.learn)."""
    t = normalize_spoken(text)
    m = OPEN.match(t) if t and len(t) < 120 and not request_has_more_work(t) else None
    return m.group("name").strip() if m else None
