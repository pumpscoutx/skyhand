"""What the user asked Skyhand to remember, kept across sessions in a private file on this PC
(~/.skyhand/memory.json). A fact goes to the AI model only with a request it is about."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

MAX_FACTS, MAX_CHARS, MAX_SENT = 500, 300, 12
ABOUT_MEMORY = re.compile(r"\b(?:remember|remembered|told you|you know about me|my notes?|memor)", re.I)
_lock = threading.Lock()
_SMALL = {"the", "and", "for", "that", "this", "with", "what", "when", "where", "which", "from", "have", "has", "was",
          "are", "you", "your", "my", "mine", "me", "is", "it", "its", "of", "to", "in", "on", "a", "an", "do", "does",
          "did", "tell", "please", "can", "could", "about", "remember", "forget", "know"}


def _file() -> Path:
    return Path(os.environ.get("SKYHAND_MEMORY") or Path.home() / ".skyhand" / "memory.json")


def _read() -> list[dict]:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return [f for f in data if isinstance(f, dict) and f.get("text")] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write(facts: list[dict]) -> None:
    p = _file()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(facts[-MAX_FACTS:], ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[^\W_]+", (text or "").casefold()) if w not in _SMALL and (len(w) > 2 or w.isdigit())}


def add(fact: str) -> str:
    """Keep this fact. A fact about the same thing as one kept before replaces it ("my locker is 12", later
    "my locker is 40"). -> what was kept."""
    fact = " ".join(str(fact).split())[:MAX_CHARS]
    if not fact:
        return ""
    with _lock:
        facts = _read()
        mine = _words(fact)
        keep = []
        for f in facts:
            theirs = _words(f["text"])
            same_thing = theirs and mine and len(theirs & mine) >= max(1, min(len(theirs), len(mine)) - 1) \
                and _words(re.sub(r"\d+", "", f["text"])) == _words(re.sub(r"\d+", "", fact))
            if f["text"].casefold() != fact.casefold() and not same_thing:
                keep.append(f)
        keep.append({"text": fact, "t": round(time.time())})
        _write(keep)
    return fact


def forget(about: str) -> list[str]:
    """Let go of every fact with all these words in it. -> the facts let go."""
    want = _words(about)
    if not want:
        return []
    with _lock:
        facts = _read()
        gone = [f["text"] for f in facts if want <= _words(f["text"])]
        if gone:
            _write([f for f in facts if f["text"] not in gone])
    return gone


def relevant(request: str) -> list[str]:
    """The facts this request is about (sharing a word with it), newest first; all of them for a request about
    what Skyhand remembers."""
    facts = _read()
    if ABOUT_MEMORY.search(request or ""):
        return [f["text"] for f in reversed(facts)][:MAX_SENT * 2]
    want = _words(request)
    hits = [(len(want & _words(f["text"])), i, f["text"]) for i, f in enumerate(facts)]
    return [t for n, i, t in sorted(hits, key=lambda h: (-h[0], -h[1])) if n][:MAX_SENT]
