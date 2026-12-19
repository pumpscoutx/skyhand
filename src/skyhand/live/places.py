"""What "open X" means on this computer, looked up rather than listed.

In order: an address said as such ("example.com"); an app installed here, by its own name; a place
this user has asked for before. The first time a site is asked for by name the model works out its
address and opens it. Once that is confirmed, the address is remembered here, so the next time is
instant. It holds for whatever each person uses, with no list of sites in the code.

The memory is a small file in Skyhand's data folder on this computer: a name and an address without
its query. It is never sent anywhere, and deleting it only makes the next "open X" take longer.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

DOMAIN = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,24}$", re.I)
FILE_LIKE = re.compile(r"\.(?:txt|pdf|docx?|xlsx?|pptx?|csv|zip|png|jpe?g|gif|mp[34]|exe|lnk|py|js|json|html?|md)$", re.I)
# "the Reports folder", "the second tab": something on screen, not an app or a site.
ON_SCREEN = re.compile(r"\b(?:folder|file|document|tab|link|button|menu|page|item|result|message|email|photo|picture|"
                       r"video|image|window|icon|this|that|it|first|second|third|last|next|previous|new)\b", re.I)
MAX_PLACES = 500


@dataclass(frozen=True)
class Place:
    name: str
    url: str = ""
    app: str | None = None


def key(name: str) -> str:
    """How names are compared: speech splits and joins words freely."""
    return re.sub(r"[\W_]+", "", (name or "").casefold())


def _file() -> Path:
    return Path(os.environ.get("SKYHAND_PLACES") or Path.home() / ".skyhand" / "places.json")


_cache: tuple[str, float, dict[str, str]] | None = None


def _read() -> dict[str, str]:
    global _cache
    p = _file()
    try:
        stamp = p.stat().st_mtime
        if _cache and _cache[:2] == (str(p), stamp):
            return _cache[2]
        data = json.loads(p.read_text(encoding="utf-8"))
        known = {k: v for k, v in data.items() if isinstance(v, str) and v.startswith(("https://", "http://"))}
    except (OSError, ValueError, AttributeError):
        return {}
    _cache = (str(p), stamp, known)
    return known


def resolve(name: str) -> Place | None:
    """The address or app `name` stands for, or None when only the model can tell."""
    from ..act import apps

    said = re.sub(r"\s+", " ", name or "").strip(" .")
    if not said:
        return None
    if DOMAIN.match(said) and not FILE_LIKE.search(said):
        return Place(said, url="https://" + said.lower())
    if ON_SCREEN.search(said):
        return None
    app = apps.named(said)
    if app:
        return Place(app, app=app)
    url = _read().get(key(said))
    return Place(said, url=url) if url else None


def learn(name: str, address: str, title: str) -> bool:
    """Remember that `name` is at `address`, after a confirmed "open <name>". Only when the page itself
    says so (the name is in its host or its window's title), and never a page of search results."""
    k = key(name)
    if len(k) < 2 or DOMAIN.match(name.strip()) or ON_SCREEN.search(name):
        return False
    u = urlsplit(address if "://" in address else "https://" + address)
    if u.scheme not in ("http", "https") or not u.hostname or u.username or not DOMAIN.match(u.hostname):
        return False
    if k in key(u.query) or not (k in key(u.hostname) or k in key(title)):
        return False
    first = [s for s in u.path.split("/") if s][:1]
    path = "/" + first[0] if first and re.fullmatch(r"[a-z-]{2,20}", first[0]) else ""  # a section, never a document
    known = dict(_read())
    known.pop(k, None)
    known[k] = f"{u.scheme}://{u.netloc}{path}"
    p = _file()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=p.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(dict(list(known.items())[-MAX_PLACES:]), f, indent=1)
        os.replace(tmp, p)
    except OSError:
        return False
    return True
