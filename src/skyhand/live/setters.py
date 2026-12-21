"""`set` for the values a page takes in many small clicks: a count behind +/− buttons, a day in a calendar.

The model says what ("set @"Adults" 2", set @"Check-in" "2027-03-12"); this code does how, reading the screen after
each press. Plain code over the controls already read.
"""
from __future__ import annotations

import datetime
import re

MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december")
MON = {m[:3]: i + 1 for i, m in enumerate(MONTHS)}
DAY_TEXT = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})\b(?:,?\s+(\d{4}))?"
                      r"|\b(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?(?:,?\s+(\d{4}))?", re.I)
HEADER = re.compile(r"^\s*(january|february|march|april|may|june|july|august|september|october|november|december)"
                    r"\s+(\d{4})\s*$", re.I)
FIELD_WORDS = re.compile(r"\b(depart|return|check[\s-]?in|check[\s-]?out|arriv|date)\w*\b", re.I)
DAY_ROLES = {"AXButton", "AXCell", "AXGridCell", "AXLink", "AXStaticText", "AXRadioButton", "AXMenuItem"}


def wanted_date(text: str, today: datetime.date | None = None) -> datetime.date | None:
    """ "2027-03-12", "12/03/2027" (day first only when it can't be a month), "March 12", "12 March 2027"."""
    t = (text or "").strip()
    today = today or datetime.date.today()
    if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t):
        return _date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if m := re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})", t):
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return _date(y, b, a) if a > 12 else _date(y, a, b)  # (US order unless the first can't be a month)
    if m := DAY_TEXT.search(t):
        mon = MON[(m.group(1) or m.group(5)).lower()[:3]]
        day = int(m.group(2) or m.group(4))
        year = m.group(3) or m.group(6)
        if year:
            return _date(int(year), mon, day)
        d = _date(today.year, mon, day)
        return d if d is None or d >= today else _date(today.year + 1, mon, day)
    return None


def _date(y: int, m: int, d: int) -> datetime.date | None:
    try:
        return datetime.date(y, m, d)
    except ValueError:
        return None


def _text(e: dict) -> str:
    return re.sub(r"\s+", " ", f"{e.get('title') or ''} {e.get('value') or ''}").strip()


def day_control(elements: list[dict], day: datetime.date) -> dict | None:
    """The calendar's control for that day, named in full ("Friday, March 12, 2027", "12 March 2027"); not a date
    field that happens to show it."""
    best = None
    for e in elements:
        if e.get("role") not in DAY_ROLES or not e.get("w") or not e.get("h"):
            continue
        text = _text(e)
        if not text or len(text) > 80 or FIELD_WORDS.search(text):
            continue
        for m in DAY_TEXT.finditer(text):
            mon = MON[(m.group(1) or m.group(5)).lower()[:3]]
            dd = int(m.group(2) or m.group(4))
            year = m.group(3) or m.group(6)
            if mon == day.month and dd == day.day and (year is None or int(year) == day.year):
                rank = (e.get("role") == "AXStaticText", year is None)  # a button named with its year first
                if best is None or rank < best[0]:
                    best = (rank, e)
    return best[1] if best else None


FULL_DAY = re.compile(r"^(?:[A-Za-z]+,\s*)?(january|february|march|april|may|june|july|august|september|october|november|"
                      r"december)\s+(\d{1,2}),?\s+(\d{4})\b", re.I)


def months_shown(elements: list[dict]) -> list[tuple[datetime.date, dict]]:
    """The months a calendar shows, earliest first: from headings ("March 2027"), or else from its days when each
    is named in full ("Friday, March 12, 2027") and the headings carry no year."""
    out = []
    for e in elements:
        m = HEADER.match(_text(e))
        if m and e.get("w") and e.get("h"):
            out.append((datetime.date(int(m.group(2)), MONTHS.index(m.group(1).lower()) + 1, 1), e))
    if not out:
        first: dict[datetime.date, tuple[int, dict]] = {}
        for e in elements:
            m = FULL_DAY.match(_text(e))
            if m and e.get("role") in DAY_ROLES and e.get("w") and e.get("h") and e["w"] <= 120:
                month = datetime.date(int(m.group(3)), MONTHS.index(m.group(1).lower()) + 1, 1)
                d = int(m.group(2))
                if month not in first or d < first[month][0]:
                    first[month] = (d, e)
        out = [(month, e) for month, (_, e) in first.items()]
    return sorted(out, key=lambda t: t[0])


def count_shown(elements: list[dict], plus: dict, minus: dict | None, name: str) -> int | None:
    """The number between a count's − and + (or just left of +), or "2 adults" in a control's name."""
    cy = plus["y"] + plus["h"] / 2
    lo = (minus["x"] + minus["w"]) if minus else plus["x"] - 160
    nums = []
    for e in elements:
        t = _text(e)
        if re.fullmatch(r"\d{1,2}", t) and abs(e["y"] + e["h"] / 2 - cy) <= 20 and lo - 4 <= e["x"] + e["w"] / 2 <= plus["x"] + 4:
            nums.append((abs(plus["x"] - e["x"]), int(t)))
    if nums:
        return min(nums)[1]
    stem = re.escape(name.strip().lower().rstrip("s"))
    for e in elements:
        if e.get("role") in ("AXTextField", "AXSpinButton", "AXIncrementor") and re.fullmatch(r"\d{1,2}", str(e.get("value") or "")) \
                and abs(e["y"] + e["h"] / 2 - cy) <= 20:
            return int(e["value"])
        if m := re.search(rf"\b(\d{{1,2}})\s+{stem}", _text(e).lower()):
            if abs(e["y"] + e["h"] / 2 - cy) <= 40:
                return int(m.group(1))
    return None


def day_under_heading(elements: list[dict], day: datetime.date) -> dict | None:
    """A day named only by its number ("12"), in the column under its month's heading: calendars that show two
    months put each month's days below its own name."""
    shown = months_shown(elements)
    head = next((e for d, e in shown if (d.year, d.month) == (day.year, day.month)), None)
    if head is None:
        return None
    others = [e for d, e in shown if e is not head]
    hx = head["x"] + head["w"] / 2

    def column(e):  # the heading it sits under: the nearest one above it
        ex = e["x"] + e["w"] / 2
        above = [h for h in [head, *others] if h["y"] < e["y"]]
        return min(above, key=lambda h: abs(h["x"] + h["w"] / 2 - ex)) if above else None

    fits = [e for e in elements if e.get("role") in DAY_ROLES - {"AXStaticText"} and _text(e) == str(day.day)
            and e.get("w") and e.get("h") and column(e) is head]
    return min(fits, key=lambda e: (e["y"], abs(e["x"] - hx))) if fits else None


ARROWISH = re.compile(r"^(?:|[<>‹›«»←→]|chevron.*|arrow.*|.*\b(?:next|previous|prev|forward|back)\b.*)$", re.I)


def side_arrows(elements: list[dict], heads: list[dict], later: bool) -> list[dict]:
    """A calendar's arrows when they have no useful name: small buttons on the headings' row, the one past the last
    heading for later months, before the first for earlier ones."""
    if not heads:
        return []
    top = min(h["y"] for h in heads) - 60
    bottom = max(h["y"] + h["h"] for h in heads) + 60
    left, right = min(h["x"] for h in heads), max(h["x"] + h["w"] for h in heads)
    out = [e for e in elements if e.get("role") in ("AXButton", "AXLink", "AXImage") and 0 < e.get("w", 0) <= 80
           and 0 < e.get("h", 0) <= 80 and top <= e["y"] <= bottom and ARROWISH.match(_text(e))
           and (e["x"] >= right - 10 if later else e["x"] + e["w"] <= left + 10)]
    return sorted(out, key=lambda e: e["x"], reverse=later)
