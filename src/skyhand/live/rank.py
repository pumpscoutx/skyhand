"""Which is the most, the cheapest, the longest? Worked out from a page's whole text.

A model reading a long list tends to take the biggest number near its top. The numbers are all in the
text, so they are compared here, exactly, and the model is told which lines they belong to."""
from __future__ import annotations

import re

LOW = re.compile(r"\b(cheapest|least|lowest|smallest|shortest|fewest|fastest|quickest|nearest|closest|under|below)\b", re.I)
HIGH = re.compile(r"\b(most|highest|biggest|largest|longest|greatest|top|maximum|more than|over|above)\b", re.I)
PRICE = re.compile(r"\b(cheap\w*|price\w*|cost\w*|expensive|afford\w*)\b", re.I)
MONEY = re.compile(r"(?:[€$£¥₹]\s?(\d[\d.,]*)|(\d[\d.,]*)\s?(?:€|£|EUR\b|USD\b|GBP\b|euros?\b|dollars?\b|pounds?\b))", re.I)
NUMBER = r"(?<![\w.,])(\d[\d.,]*\s?[kKmM]?)\+?\s+(?:\w+\s+)?"
SMALL_WORDS = {"with", "that", "this", "which", "most", "least", "front", "page", "tell", "find", "open", "first", "from",
               "have", "what", "them", "then", "many", "much", "more", "and", "the", "for", "how", "its", "who", "has"}
SHOWN, FEWEST = 3, 3


def amount(text: str) -> float | None:
    t = text.strip().rstrip(".,").replace(" ", "")
    scale = {"k": 1e3, "m": 1e6}.get(t[-1:].lower(), 1.0)
    t = t.rstrip("kKmM")
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", t) and scale == 1.0:
        t = re.sub(r"[.,]", "", t)
    else:
        whole, sep, part = t.rpartition(max(".,", key=t.rfind)) if re.search(r"[.,]", t) else (t, "", "")
        t = re.sub(r"[.,]", "", whole) + (f".{part}" if sep else "")
    try:
        return float(t) * scale
    except ValueError:
        return None


def ranking(text: str, request: str) -> str:
    """"" unless the request wants the most or least of something this text counts at least three times."""
    low, high = LOW.search(request), HIGH.search(request)
    if not (low or high) or low and high:
        return ""
    lines = [l for l in (text or "").splitlines() if l.strip()]
    kinds = [("price", MONEY)] if PRICE.search(request) else []
    for w in dict.fromkeys(re.findall(r"[a-z]{3,}", request.lower())):
        if w not in SMALL_WORDS:
            kinds.append((w, re.compile(NUMBER + re.escape(w.rstrip("s")) + r"s?\b", re.I)))
    for word, pattern in kinds:
        found = []
        for i, line in enumerate(lines):
            for m in pattern.finditer(line):
                n = amount(next(g for g in m.groups() if g))
                if n is not None:
                    about = " / ".join(l.strip()[:110] for l in lines[max(0, i - 2): i + 1])
                    found.append((n, i, m.group(0).strip(), about))
        if len({(n, i) for n, i, *_ in found}) >= FEWEST:
            found.sort(key=lambda f: (f[0] if low else -f[0], f[1]))
            return (f"{len(found)} numbers with {word!r} on this page, {'lowest' if low else 'highest'} first: "
                    + "; ".join(f"{shown} (in: {about})" for _, _, shown, about in found[:SHOWN])
                    + ". Other conditions in the request still have to be checked.")
    return ""


def better_than(text: str, request: str, answer: str) -> str:
    """The cheapest (or dearest) was asked for: the prices on this page that beat the answer's, with the lines
    they stand in; "" when none does."""
    low, high = LOW.search(request), HIGH.search(request)
    said = [n for m in MONEY.finditer(answer or "") if (n := amount(next(g for g in m.groups() if g))) is not None]
    if not PRICE.search(request) or bool(low) == bool(high) or len(set(said)) != 1:
        return ""  # (several prices in one answer, a flight and a hotel: each is its own question)
    best, found, lines = (min(said) if low else max(said)), {}, [l.strip() for l in (text or "").splitlines() if l.strip()]
    for i, line in enumerate(lines):
        for m in MONEY.finditer(line):
            n = amount(next(g for g in m.groups() if g))
            if n and (n < best if low else n > best):
                about = line if len(line) > 40 else " / ".join(lines[max(0, i - 6): i + 1])
                if len(about) > len(found.get(n, "")):
                    found[n] = about[:260]
    return "; ".join(f"{n:g} (in: {found[n]})" for n in sorted(found, reverse=bool(high))[:3])
