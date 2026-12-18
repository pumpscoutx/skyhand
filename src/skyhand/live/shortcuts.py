"""Common requests done directly, with no model turn: open a site, search a site, write an email.

A request the model would carry out in 3-8 turns (open the browser, click the address bar, type,
find the search box, type, press Enter...) is one address here: Skyhand opens it at once, in well
under a second, and the model is told afterwards so it can confirm or carry on. A request that
asks for anything more ("... and then ...") is left to the model, except that a search or a site
it starts with may still be opened first to save it those turns.

Only well-known sites with stable addresses are covered, and nothing is submitted by an address
alone: an email opens filled in, and Send is still a click Skyhand checks.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import quote, quote_plus

SITES = {
    "youtube": "https://www.youtube.com", "gmail": "https://mail.google.com", "google": "https://www.google.com",
    "google maps": "https://www.google.com/maps", "maps": "https://www.google.com/maps",
    "google drive": "https://drive.google.com", "drive": "https://drive.google.com",
    "google docs": "https://docs.google.com", "google calendar": "https://calendar.google.com",
    "calendar": "https://calendar.google.com", "chess.com": "https://www.chess.com", "chess": "https://www.chess.com",
    "amazon": "https://www.amazon.com", "netflix": "https://www.netflix.com", "github": "https://github.com",
    "wikipedia": "https://en.wikipedia.org", "reddit": "https://www.reddit.com", "twitter": "https://x.com",
    "x": "https://x.com", "facebook": "https://www.facebook.com", "instagram": "https://www.instagram.com",
    "linkedin": "https://www.linkedin.com", "spotify": "https://open.spotify.com", "outlook": "https://outlook.live.com",
    "whatsapp": "https://web.whatsapp.com", "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai",
    "news": "https://news.google.com", "translate": "https://translate.google.com", "ebay": "https://www.ebay.com",
    "images": "https://www.google.com",
}
# Used only when a direct results URL is still needed (tests, fallbacks).
SEARCH = {
    "youtube": "https://www.youtube.com/results?search_query={q}", "google": "https://www.google.com/search?q={q}",
    "amazon": "https://www.amazon.com/s?k={q}", "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}",
    "github": "https://github.com/search?q={q}", "reddit": "https://www.reddit.com/search/?q={q}",
    "maps": "https://www.google.com/maps/search/{q}", "google maps": "https://www.google.com/maps/search/{q}",
    "ebay": "https://www.ebay.com/sch/i.html?_nkw={q}", "spotify": "https://open.spotify.com/search/{q}",
    "netflix": "https://www.netflix.com/search?q={q}", "news": "https://news.google.com/search?q={q}",
    "images": "https://www.google.com/search?tbm=isch&q={q}", "x": "https://x.com/search?q={q}",
    "twitter": "https://x.com/search?q={q}",
}
# Named search fields on each site's home page (UI Automation); Sky acts on screen like a person.
SITE_SEARCH_CLICK: dict[str, str] = {
    "youtube": "press /",  # YouTube focuses its search box on /
    "google": 'click @"Search"',
    "amazon": 'click @"Search Amazon"',
    "wikipedia": 'click @"Search Wikipedia"',
    "github": 'click @"Search GitHub"',
    "reddit": 'click @"Search Reddit"',
    "ebay": 'click @"Search for anything"',
    "spotify": 'click @"Search"',
    "netflix": 'click @"Search"',
    "maps": 'click @"Search Google Maps"',
    "google maps": 'click @"Search Google Maps"',
    "x": 'click @"Search"',
    "twitter": 'click @"Search"',
    "news": 'click @"Search"',
    "images": 'click @"Search"',
}
SITE_NAMES = "|".join(sorted((re.escape(k) for k in set(SITES) | set(SEARCH)), key=len, reverse=True))
POLITE = r"^(?:(?:hey|ok|okay)\s+)?(?:sky(?:hand)?[,\s]+)?(?:please\s+|can you\s+|could you\s+|would you\s+|i want to\s+|i'?d like to\s+)*"
END = r"\s*(?:for me|please|now)?[.!?\s]*$"
MORE = re.compile(r"\b(and then|then|after that|and (?:click|play|open|tell|buy|add|reply|download|watch|read|send|book|search|find))\b", re.I)
SPOKEN_TLD = re.compile(
    r"\b([a-z0-9][a-z0-9-]*)\s+dot\s+(com|org|net|io|ai|dev|app|co|uk|de|fr|edu|gov)\b",
    re.I,
)
ANOTHER_SENTENCE = re.compile(r"[.!?]\s+\S")
OPEN_THEN_DO = re.compile(
    r"\bopen\s+(?:the\s+)?\S+\s+(?:and\s+)?(?:search|play|click|find|buy|add|go)\b",
    re.I,
)
DOMAIN = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|ai|dev|app|co|edu|gov|me|tv|us|uk|de|fr)$", re.I)
EMAIL = r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"

OPEN = re.compile(POLITE + r"(?:open|go to|goto|launch|visit|take me to|bring up|pull up|show me)\s+(?:up\s+)?(?:the\s+)?"
                  r"(?P<site>" + SITE_NAMES + r"|[a-z0-9.-]+\.[a-z]{2,})(?:\s+(?:website|site|page|app|web))?" + END, re.I)
OPEN_APP = re.compile(
    POLITE + r"(?:open|launch|start)\s+(?:up\s+)?(?:the\s+|my\s+)?(?P<name>[\w][\w .+'&-]{0,48}?)"
    r"(?:\s+app)?(?:\s+(?:on my (?:pc|computer)|from (?:the )?taskbar|here))?" + END,
    re.I,
)
_FULLSCREEN = re.compile(r"\s+(?:in\s+)?(?:full[- ]?screen|maximized?)\b", re.I)
SEARCH_ON = re.compile(POLITE + r"(?:search|look up|look for|find|search for)\s+(?:for\s+)?(?P<q>.+?)\s+(?:on|in|using)\s+"
                       r"(?P<site>" + SITE_NAMES + r")" + END, re.I)
SEARCH_SITE = re.compile(POLITE + r"(?:search|look up on)\s+(?P<site>" + SITE_NAMES + r")\s+for\s+(?P<q>.+?)" + END, re.I)
GOOGLE_IT = re.compile(POLITE + r"(?:google|search for|search the web for|look up)\s+(?P<q>.+?)" + END, re.I)
SEARCH_THIS = re.compile(POLITE + r"search (?:this )?(?:site|page|catalog(?:ue)?)(?: for)? (?P<q>.+?)" + END, re.I)
DOCS_CHAIN = re.compile(
    POLITE + r"open (?:the )?docs,?\s+go to (?P<p1>[^,]+?),?\s+then (?:to )?(?:the )?next page,?\s*(?P<p2>[^,]+?)"
    r"(?:,?\s+and .+)?" + END,
    re.I,
)
PLAY = re.compile(POLITE + r"(?:play|put on|watch)\s+(?P<q>.+?)\s+on\s+(?P<site>youtube|spotify|netflix)" + END, re.I)
OPEN_AND_SEARCH = re.compile(
    POLITE + r"open\s+(?P<site>" + SITE_NAMES + r")\s+and\s+search\s+for\s+(?P<q>.+?)" + END,
    re.I,
)
OPEN_FIRST = re.compile(POLITE + r"(?:open|go to|goto|visit)\s+(?:the\s+)?(?P<site>" + SITE_NAMES +
                        r"|[a-z0-9.-]+\.[a-z]{2,})(?:\s+(?:website|site|page))?\s*(?:,|\band\b|\bthen\b)", re.I)
MAIL = re.compile(POLITE + r"(?:send|write|compose|email)\s+(?:an?\s+)?(?:e-?mail|message|mail|gmail)?\s*(?:to\s+)?(?P<to>" + EMAIL + r")"
                  r"(?:\s+(?:with\s+(?:the\s+)?)?subject\s+['\"]?(?P<su>[^'\"]+?)['\"]?(?:\s+and)?(?=\s*(?:,|:|\bsaying\b|\bthat says\b|"
                  r"\bwith (?:the )?(?:message|text)\b|\bmessage\b)))?"
                  r"\s*(?:,|:|saying|that says|which says|with the message|with message|with the text|with text|telling (?:them|him|her)|message)?\s*"
                  r"['\"“]?(?P<body>.+?)['\"”]?(?:\s+(?:on|using|via|with)\s+gmail)?" + END, re.I)


@dataclass
class Shortcut:
    url: str
    did: str  # what Skyhand did, told to the model and the user ("Opened YouTube's results for lo-fi")
    then: list[str] = field(default_factory=list)  # act lines once the page is there
    complete: bool = True  # False: the model carries on from the opened page
    app: str | None = None  # Windows/macOS app name: launch/focus, not a browser URL


def _site_url(site: str) -> str | None:
    s = site.lower().strip()
    if s in SITES:
        return SITES[s]
    if DOMAIN.match(s):
        return "https://" + s
    return None


def _open_installed_app(t: str, *, more: bool) -> Shortcut | None:
    """Open or focus an app by name (Chrome, Notepad, …), not a website."""
    from ..act.apps import ALIASES

    if more:
        return None
    m = OPEN_APP.match(t)
    if not m:
        return None
    raw = re.sub(r"\s+", " ", m.group("name").strip())
    want_fs = bool(_FULLSCREEN.search(raw)) or bool(
        re.search(r"\b(?:full[- ]?screen|maximized?)\b", t, re.I)
    )
    name = _FULLSCREEN.sub("", raw).strip()
    name = re.sub(r"\s+(?:while|when|here|there|now)\b.*$", "", name, flags=re.I).strip()
    if not name or len(name) > 60:
        return None
    norm = " ".join(re.sub(r"[^\w\s+#+]", " ", name.lower()).split())
    known = norm in ALIASES or any(
        norm == " ".join(re.sub(r"[^\w\s+#+]", " ", v.lower()).split()) for v in ALIASES.values()
    )
    if not known and len(norm.split()) < 2:
        return None
    low = name.lower()
    if low in SITES or _site_url(low):
        return None
    if DOMAIN.match(low):
        return None
    if low.replace(" ", "") in ("youtube",):
        return None
    then = ["wait 550", "press f11"] if want_fs else []
    did = f"Opened {name}" + (" in full screen" if want_fs else "")
    return Shortcut("", did, app=name, then=then, complete=True)


def _browse_then_search(site: str, q: str, *, answer: bool = False, play: bool = False) -> Shortcut | None:
    """Open the site in the browser, then use its search box (visible clicks and typing)."""
    url = _site_url(site)
    if not url or site not in SEARCH or not q:
        return None
    q = q.strip().strip("'\"")
    if not q or len(q) > 120:
        return None
    click = SITE_SEARCH_CLICK.get(site, 'click @"Search"')
    label = site.title()
    did = f"Opening {label}, searching for {q!r}"
    if play:
        did = f"Opening {label}, finding {q!r} to play"
    return Shortcut(url, did, then=[click, f'type "{q}"', "press enter"], complete=not answer and not play)


def normalize_spoken(text: str) -> str:
    """STT often says 'chess dot com' instead of chess.com, or merges words ('openchest', 'amazonlcom')."""
    t = re.sub(r"\s+", " ", text or "").strip()
    fixes = (
        (r"\bopenchest\.com\b", "chess.com"),
        (r"\bopen\s+chest\.com\b", "chess.com"),
        (r"\byou\s+tube\b", "youtube"),
        (r"\bamazonlcom\b", "amazon.com"),
        (r"\bopenamazon\.com\b", "amazon.com"),
        (r"\bopen\s+amazon\s+dot\s+com\b", "amazon.com"),
        (r"\bchess\s+dot\s+com\b", "chess.com"),
    )
    for rx, rep in fixes:
        t = re.sub(rx, rep, t, flags=re.I)
    return SPOKEN_TLD.sub(lambda m: f"{m.group(1)}.{m.group(2).lower()}", t)


def request_has_more_work(text: str) -> bool:
    """True when the utterance asks for more than a single open/search shortcut."""
    t = normalize_spoken(text)
    if MORE.search(t):
        return True
    if ANOTHER_SENTENCE.search(t):
        return True
    if OPEN_THEN_DO.search(t):
        return True
    return False


def plan(text: str, address: str = "") -> Shortcut | None:
    """The direct way to do this request, or None when the model should work it out. `address`
    is the page in front, if known: an email goes through Gmail only when the request names it
    or Gmail is already open (someone using another mail page gets it written there)."""
    t = normalize_spoken(text)
    if not t or len(t) > 300:
        return None
    more = request_has_more_work(t)
    if re.search(r"\bchess(?:\.com)?\b", t, re.I) and re.search(
            r"\b(computer|bot|engine|stockfish)\b", t, re.I):
        extra = bool(re.search(r"\b(and then|then|after that|book|buy|email|download)\b", t, re.I))
        return Shortcut("https://www.chess.com/play/computer", "Opened Chess.com play vs the computer",
                        complete=not extra)
    m = MAIL.match(t)
    if m and (re.search(r"(?<![@.\w])g-?mail\b(?!\.)", t, re.I) or "mail.google.com" in (address or "")) and not re.search(r"\b(outlook|yahoo|hotmail|attach|reply|forward|cc|bcc)\b", t, re.I) and not MORE.search(t):
        body = m.group("body").strip().strip("'\"“”").rstrip(".")
        if body and len(body) < 2000:
            q = f"to={quote(m.group('to'))}&body={quote(body)}"
            if m.group("su"):
                q += f"&su={quote(m.group('su').strip())}"
            return Shortcut(f"https://mail.google.com/mail/?view=cm&fs=1&{q}",
                            f"Opened a Gmail message to {m.group('to')}, filled in", ['click @"Send"'])
    m = DOCS_CHAIN.match(t)
    if m and address:
        p1, p2 = m.group("p1").strip(), m.group("p2").strip()
        if p1 and p2:
            answer = bool(re.search(r"\b(tell|what|port|default)\b", t, re.I))
            return Shortcut(address, f"Opened Docs, {p1}, and {p2}",
                            then=[f'click @"Docs"', f'click @"{p1}"', f'click @"{p2}"'], complete=not answer)
    m = SEARCH_THIS.match(t)
    if m and address:
        q = re.sub(r"\s+and (?:tell|give|let).+$", "", m.group("q").strip(), flags=re.I).strip().strip("'\"")
        if q and len(q) < 120:
            answer = bool(re.search(r"\b(and tell|and give|price|how much|what is|what's)\b", t, re.I))
            return Shortcut(address, f"Searching this site for {q!r}",
                            then=['click @"Search"', f'type "{q}"', "press enter"], complete=not answer)
    m = OPEN_AND_SEARCH.match(t)
    if m:
        site = m.group("site").lower()
        q = m.group("q").strip().strip("'\"")
        if site in SEARCH and q:
            answer = bool(re.search(r"\b(under|below|less than|cheapest|price|tell me|what)\b", t, re.I))
            sc = _browse_then_search(site, q, answer=answer)
            if sc:
                return sc
    for rx in (PLAY, SEARCH_ON, SEARCH_SITE):
        m = rx.match(t) if not more else None
        if m:
            site = m.group("site").lower()
            q = m.group("q").strip().strip("'\"")
            if site in SEARCH and q:
                play = rx is PLAY
                sc = _browse_then_search(site, q, play=play)
                if sc:
                    return sc
    app_sc = _open_installed_app(t, more=more)
    if app_sc is not None:
        return app_sc
    m = OPEN.match(t)
    if m:
        url = _site_url(m.group("site"))
        if url:
            return Shortcut(url, f"Opened {m.group('site')}", complete=not more)
    m = OPEN_FIRST.match(t)
    if m:  # "open youtube and ...": the site now, the rest by the model
        url = _site_url(m.group("site"))
        if url:
            return Shortcut(url, f"Opened {m.group('site')}", complete=False)
    m = GOOGLE_IT.match(t) if not more else None
    if m and not re.search(r"\b(on|in) (my|the) (computer|files?|folder|desktop|screen|app)\b", t, re.I):
        sc = _browse_then_search("google", m.group("q").strip())
        if sc:
            return sc
    return None
