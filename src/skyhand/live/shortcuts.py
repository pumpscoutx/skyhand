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
}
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
SITE_NAMES = "|".join(sorted((re.escape(k) for k in set(SITES) | set(SEARCH)), key=len, reverse=True))
POLITE = r"^(?:(?:hey|ok|okay)\s+)?(?:skyhand[,\s]+)?(?:please\s+|can you\s+|could you\s+|would you\s+|i want to\s+|i'?d like to\s+)*"
END = r"\s*(?:for me|please|now)?[.!?\s]*$"
MORE = re.compile(r"\b(and then|then|after that|and (?:click|play|open|tell|buy|add|reply|download|watch|read|send|book))\b", re.I)
DOMAIN = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|ai|dev|app|co|edu|gov|me|tv|us|uk|de|fr)$", re.I)
EMAIL = r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"

OPEN = re.compile(POLITE + r"(?:open|go to|goto|launch|visit|take me to|bring up|pull up|show me)\s+(?:up\s+)?(?:the\s+)?"
                  r"(?P<site>" + SITE_NAMES + r"|[a-z0-9.-]+\.[a-z]{2,})(?:\s+(?:website|site|page|app|web))?" + END, re.I)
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


def _site_url(site: str) -> str | None:
    s = site.lower().strip()
    if s in SITES:
        return SITES[s]
    if DOMAIN.match(s):
        return "https://" + s
    return None


def plan(text: str, address: str = "") -> Shortcut | None:
    """The direct way to do this request, or None when the model should work it out. `address`
    is the page in front, if known: an email goes through Gmail only when the request names it
    or Gmail is already open (someone using another mail page gets it written there)."""
    t = re.sub(r"\s+", " ", text or "").strip()
    if not t or len(t) > 300:
        return None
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
    more = bool(MORE.search(t))
    for rx in (PLAY, SEARCH_ON, SEARCH_SITE):
        m = rx.match(t) if not more else None
        if m:
            site = m.group("site").lower()
            q = m.group("q").strip().strip("'\"")
            if site in SEARCH and q:
                play = rx is PLAY
                return Shortcut(SEARCH[site].format(q=quote_plus(q)), f"Opened {site.title()}'s results for {q!r}",
                                complete=not play)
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
        return Shortcut(SEARCH["google"].format(q=quote_plus(m.group("q").strip())),
                        f"Searched Google for {m.group('q').strip()!r}")
    return None
