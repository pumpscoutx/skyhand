"""Routines: the steps that did a request, kept for the next request of the same kind on the same site.

After a request is confirmed done, the lines that worked (by the names of what they clicked, never screen
positions) are kept with the request and the site. When a new request on that site reads like an earlier one
("cheapest nonstop flight Lisbon to London on March 12" and then "... Lisbon to Porto on March 14"), the model
gets those steps with the request: it can send the whole proven way in one act with the new values, instead of
finding it again turn by turn. The model adapts them and every line is still checked as usual, so a page that
changed costs nothing more than not having a routine.

Learned from this user's own confirmed runs, for whatever sites they use: no site is named in the code.
Requests that send, buy, book or delete are never kept. The memory is a small file in Skyhand's data folder on
this computer; it is never sent anywhere, and deleting it only makes the next similar request take longer.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

MAX_ROUTINES = 200
MAX_LINES = 25
ALIKE = 0.5  # share of the request's own words two requests must have in common
COORDS = re.compile(r"^\s*(?:click|double|move|right|drag|scroll)\s+-?\d", re.I)  # a position, not a name
OK = re.compile(r"^\s*ok\b|\(ok\b", re.I)  # Skyhand writes "click 390 100 (ok)" after each line that worked
SKIP = re.compile(r"^\s*(?:wait\b|read\s*$)", re.I)
MONTH = re.compile(r"^(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*$")
COMMON = set("the a an and or to of on in at for from by with this that these those it its is are be me my"
             " i you your tell what which who how much many then also please can could would".split())


@dataclass(frozen=True)
class Routine:
    site: str
    request: str
    lines: tuple[str, ...]
    reports: tuple = ()  # per line, what a command reported it changed (None for other lines)


def shape(request: str) -> set[str]:
    """The words that say what kind of request it is, not its values (names, numbers, dates)."""
    out = set()
    for raw in re.findall(r"[A-Za-z][\w'-]*", request or ""):
        w = raw.casefold()
        if len(w) < 3 or w in COMMON or MONTH.match(w) or raw[:1].isupper() and raw[1:].islower() and len(out) > 0:
            continue  # (a capitalised word after the first is most likely a name: a value)
        out.add(w)
    return out


def alike(a: str, b: str) -> float:
    sa, sb = shape(a), shape(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


TYPED = re.compile(r'^(\s*type\s+)"(.*)"\s*$', re.I | re.S)


def _from_request(text: str, request: str) -> bool:
    """Typed text that the request itself says (a name, a place); anything else was read off a page."""
    want = {w.casefold() for w in re.findall(r"\w+", request or "")}
    have = [w.casefold() for w in re.findall(r"\w+", text or "")]
    return bool(have) and all(w in want for w in have)


def worked(acted: list[str], request: str = "") -> list[str]:
    """The lines that worked, as the model wrote them, in order, once each. What was typed from a page (prices,
    titles, an answer) is left as a gap: next time it comes from the page again, never from this memory."""
    out: list[str] = []
    for a in acted:
        line, _, status = a.rpartition(" -> ")
        line = line.strip()
        if not line or not OK.search(status) or COORDS.match(line) or SKIP.match(line):
            continue
        line = re.sub(r"\s+until\s+'(.*)'$", r' until @"\1"', line)
        typed = TYPED.match(line)
        if typed and not _from_request(typed.group(2), request):
            line = typed.group(1) + '"<from the page>"'
            if out and out[-1] == line:
                continue
        if not out or out[-1] != line:
            out.append(line)
    return out[-MAX_LINES:]


def _file() -> Path:
    return Path(os.environ.get("SKYHAND_ROUTINES") or Path.home() / ".skyhand" / "routines.json")


MOVE = re.compile(r"\s*move [a-z]\d{1,2}-[a-z]\d{1,2}\s*$", re.I)  # a solver's move in a game: true for that game only


def _as_played(acted: list[str]) -> list[str] | None:
    """A game a solver played is kept as the one line that plays it, never as its moves: the next game differs.
    None when moves stand among other steps (what was done can't be told as steps to repeat)."""
    moves = [bool(MOVE.match(a.rpartition(" -> ")[0])) for a in acted]
    if not any(moves):
        return acted
    return [f"play best{' until over' if len(moves) > 1 else ''} -> ok"] if all(moves) else None


def _read() -> list[dict]:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return [r for r in data if isinstance(r, dict) and r.get("site") and r.get("lines")
                and not any(MOVE.match(str(l)) for l in r["lines"])] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def learn(site: str, request: str, acted: list[str], secs: float | None = None) -> bool:
    """Keep the way a confirmed request was done. For the same kind of request the quicker way is kept (by the time
    it took when known, else by its number of lines): a run that wandered doesn't replace one that went straight,
    and many quick clicks don't beat one command."""
    from .agent import has_consequence

    played = _as_played(acted)
    if played is None:
        return False
    game = played is not acted
    acted, lines = played, [played[0].rpartition(" -> ")[0]] if game else worked(acted, request)
    if not site or not lines or (len(lines) < 2 and not game and not lines[0].lstrip().lower().startswith("run ")) \
            or has_consequence(request) or not shape(request):
        return False
    same = [r for r in _read() if r["site"] == site and shape(r["request"]) == shape(request)]
    for r in same:
        old = r.get("secs")
        if secs is not None and old is not None:
            if old <= secs:
                return False  # a quicker way already did it: keep that one
        elif len(r["lines"]) < len(lines):
            return False  # (times unknown) a shorter way already did it
    known = [r for r in _read() if r not in same]
    said = {}
    for a in acted:  # what each command reported it changed on the disk: a replay that reports the same is proven
        line, _, status = a.rpartition(" -> ")
        if line.strip().lower().startswith("run "):
            said[line.strip()] = status.strip()
    reports = [said.get(l) for l in lines]
    known.append({"site": site, "request": request.strip()[:300], "lines": lines, "t": round(time.time()),
                  **({"reports": reports} if any(reports) else {}),
                  **({"secs": round(secs, 1)} if secs is not None else {})})
    p = _file()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=p.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(known[-MAX_ROUTINES:], f, indent=1, ensure_ascii=False)
        os.replace(tmp, p)
    except OSError:
        return False
    return True


def recall(site: str, request: str) -> Routine | None:
    """The kept way of the most alike earlier request on this site, when it is alike enough."""
    if not site:
        return None
    best, score = None, ALIKE
    for r in _read():
        if r["site"] != site:
            continue
        s = alike(r["request"], request)
        if s >= score:
            best, score = r, s
    if best is None:
        return None
    return Routine(best["site"], best["request"], tuple(str(x) for x in best["lines"]),
                   tuple(best.get("reports") or ()))


def as_note(r: Routine) -> str:
    steps = "; ".join(r.lines)
    return (f"Done here before: \"{r.request}\" worked with these steps: {steps}. If this request is the "
            "same kind, send those steps in one act with this request's values (names, dates, counts), leave out "
            "any that don't apply, then check the result. Where it says <from the page>, read it from the page now.")


TOKEN = re.compile(r"[\w][\w.'-]*[\w]|[\w]")
MAX_SWAPS = 3


def _value(tok: str) -> bool:
    """A word that is a value (a name, a number, a file), not what the request does."""
    return bool(re.search(r"\d|\.\w", tok)) or (tok[:1].isupper() and not tok.isupper() or len(tok) > 1 and tok.isupper())


def adapt(r: Routine, request: str) -> list[str] | None:
    """The kept lines, ready to run again for this request without asking the model, or None when that isn't
    certain: only for the same request, or the same words with a few values swapped one for one ("notes.txt" for
    "budget.txt", "Lisbon" for "Porto"), each swapped value written in the lines. Never when a line was read from
    a page (that changes), or when the words that say what to do differ."""
    sw = _swaps(r, request)
    return None if sw is None else [_swapped(line, sw) for line in r.lines]


def _swaps(r: Routine, request: str) -> list[tuple[str, str]] | None:
    if any("<from the page>" in line for line in r.lines):
        return None
    old, new = TOKEN.findall(r.request), TOKEN.findall(request)
    if [t.casefold() for t in old] == [t.casefold() for t in new]:
        return []
    if len(old) != len(new):
        return None
    swaps = [(a, b) for a, b in zip(old, new) if a.casefold() != b.casefold()]
    if not swaps or len(swaps) > MAX_SWAPS or not all(_value(a) and _value(b) for a, b in swaps):
        return None
    if len({a.casefold() for a, _ in swaps}) != len(swaps):
        return None
    joined = "\n".join(r.lines)
    if not all(re.search(rf"(?<![\w.]){re.escape(a)}(?![\w])", joined, re.I) for a, _ in swaps):
        return None  # a value the lines don't name: how it was used there isn't known
    return swaps


def _swapped(text: str, swaps: list[tuple[str, str]]) -> str:
    for a, b in swaps:
        text = re.sub(rf"(?<![\w.]){re.escape(a)}(?![\w])", lambda _m, b=b: b, text, flags=re.I)
    return text


def _items(report: str) -> set[str]:
    body = re.sub(r"^\(?\s*ok:\s*exit 0[;,]?\s*", "", (report or "").strip()).rstrip(")").strip()
    return {x.strip().casefold() for x in re.split(r"[;,]\s*", body) if x.strip()}


def proven(r: Routine, request: str, statuses: list[str]) -> bool:
    """A replay of commands only, each reporting the same change on the disk as when the request was done and
    confirmed, with this request's values: the same work, so done (no check by a model is needed)."""
    sw = _swaps(r, request)
    if sw is None or not r.reports or len(r.reports) != len(r.lines) or len(statuses) != len(r.lines):
        return False
    for line, want, got in zip(r.lines, r.reports, statuses):
        if not line.lower().startswith("run ") or not want or "no file made or changed" in want:
            return False
        if _items(_swapped(want, sw)) != _items(got) or not _items(got):
            return False
    return True
