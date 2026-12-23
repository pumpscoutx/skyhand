"""File work proven from the disk: a request made only of "make folders A and B", "move x.txt and y.txt into A",
"rename B to C" is checked clause by clause against the folder the command ran in. Any part it can't read leaves
the judgement to the checker; it never says done on a guess."""
from __future__ import annotations

import re
from pathlib import Path

_NAME = r"""(?:"[^"]+"|'[^']+'|[\w.\- ]+?)"""
_LIST = rf"{_NAME}(?:\s*,\s*{_NAME})*(?:\s*,?\s+and\s+{_NAME})?"
MAKE = re.compile(rf"^(?:make|create|add)\s+(?:a\s+|an\s+|two\s+|three\s+|four\s+|\d+\s+)?(?:new\s+)?folders?\s+"
                  rf"(?:called\s+|named\s+)?(?P<names>{_LIST})$", re.I)
MOVE = re.compile(rf"^(?:move|put)\s+(?:the\s+)?(?P<names>{_LIST})\s+(?:files?\s+)?(?:in|into|to)\s+(?:the\s+)?"
                  rf"(?:folder\s+)?(?P<to>{_NAME})(?:\s+folder)?$", re.I)
RENAME = re.compile(rf"^rename\s+(?:the\s+)?(?P<old>{_NAME})(?:\s+(?:folder|file))?\s+(?:to|as)\s+(?P<new>{_NAME})$", re.I)
SPLIT = re.compile(r"\s*,\s*(?:and\s+)?(?:then\s+)?(?=(?:make|create|add|move|put|rename)\b)|\s+(?:and\s+)?then\s+"
                   r"|\s+and\s+(?=(?:make|create|add|move|put|rename)\b)", re.I)


def _names(text: str) -> list[str]:
    parts = re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", text.strip())
    return [p.strip().strip("'\"").strip() for p in parts if p.strip().strip("'\"").strip()]


def _clauses(request: str) -> list[str]:
    text = re.sub(r"^\s*(?:(?:please|can you|could you|hey sky,?)\s+)*", "", request.strip().rstrip(".!"), flags=re.I)
    return [c.strip() for c in SPLIT.split(text) if c and c.strip()]


def _moves(clause: str) -> list[tuple[list[str], str]] | None:
    """"move a and b into X and c into Y" -> [([a, b], X), ([c], Y)]; None when it doesn't read that way."""
    body = re.sub(r"^(?:move|put)\s+(?:the\s+)?", "", clause, flags=re.I)
    parts = re.split(r"\s+(?:into|in|to)\s+(?:the\s+)?(?:folder\s+)?", body, flags=re.I)
    if len(parts) < 2:
        return None
    out, names = [], parts[0]
    for i, part in enumerate(parts[1:], 1):
        last = i == len(parts) - 1
        dest, _, rest = (part, "", "") if last else part.partition(" and ")
        if not last and not rest:
            return None
        dest = re.sub(r"\s+folder$", "", dest.strip(), flags=re.I).strip("'\"")
        got = [re.sub(r"\s+files?$", "", n, flags=re.I) for n in _names(names)]
        if not dest or not got or dest.lower() in ("it", "them", "there"):
            return None
        out.append((got, dest))
        names = rest
    return out


def _there(folder: Path, name: str) -> Path | None:
    """name in folder, as written or without the extension Windows hides."""
    p = folder / name
    if p.exists():
        return p
    hits = [q for q in folder.glob(f"{glob_escape(name)}.*")] if folder.is_dir() else []
    return hits[0] if len(hits) == 1 else None


def glob_escape(s: str) -> str:
    return re.sub(r"([\[\]*?])", r"[\1]", s)


def proven(request: str, folder: Path | None) -> str | None:
    """None unless every part of the request is file work read here and true on disk; then what was checked."""
    if folder is None or not folder.is_dir():
        return None
    clauses = _clauses(request)
    if not clauses:
        return None
    seen = []
    for c in clauses:
        if m := MAKE.match(c):
            for n in _names(m.group("names")):
                if not (folder / n).is_dir():
                    return None
                seen.append(f"folder {n} is there")
        elif re.match(r"(?:move|put)\s", c, re.I):
            pairs = _moves(c)
            if not pairs:
                return None
            for names, dest in pairs:
                to = folder / dest
                if not to.is_dir():
                    return None
                for n in names:
                    if _there(to, n) is None or _there(folder, n) is not None:
                        return None
                    seen.append(f"{n} is in {to.name}")
        elif m := RENAME.match(c):
            old, new = m.group("old").strip().strip("'\""), m.group("new").strip().strip("'\"")
            if _there(folder, old) is not None or _there(folder, new) is None:
                return None
            seen.append(f"{old} is now {new}")
        else:
            return None
    return "; ".join(seen)
