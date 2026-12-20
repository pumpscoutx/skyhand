"""The days a request speaks of, worked out instead of guessed: a model asked for "March 12" in December
looks for the one that has passed."""
from __future__ import annotations

import datetime
import re

MONTHS = {m.lower(): i for i, m in enumerate(("January", "February", "March", "April", "May", "June", "July", "August",
                                              "September", "October", "November", "December"), 1)}
MONTHS.update({m[:3]: i for m, i in list(MONTHS.items())} | {"sept": 9})
DAYS = {d: i for i, d in enumerate(("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"))}
_M = "|".join(sorted(MONTHS, key=len, reverse=True))
NAMED = re.compile(rf"\b(?:(?P<m1>{_M})\.?\s+(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?|(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m2>{_M}))\b"
                   r"(?:,?\s+(?P<y>\d{4}))?", re.I)
WEEKDAY = re.compile(rf"\b(?:(?P<next>next)\s+|this\s+|on\s+|coming\s+)(?P<day>{'|'.join(DAYS)})\b", re.I)
SOON = {"today": 0, "tonight": 0, "tomorrow": 1}


def _say(d: datetime.date) -> str:
    return f"{d:%A}, {d:%B} {d.day}, {d.year}"


def named_days(request: str, today: datetime.date | None = None) -> str:
    """"March 12 = Friday, March 12, 2027; tomorrow = ..." for every day the request names without its year."""
    now, out = today or datetime.date.today(), {}
    for m in NAMED.finditer(request or ""):
        if m["y"]:
            continue
        if (m["m1"] or m["m2"]) in ("may", "march") and re.match(r"\s+[a-z]", request[m.end():]) and not m["m1"]:
            continue  # "version 12 may fail"
        month, day = MONTHS[(m["m1"] or m["m2"]).lower()], int(m["d1"] or m["d2"])
        for year in range(now.year, now.year + 5):  # (a February 29 may be years away)
            try:
                d = datetime.date(year, month, day)
            except ValueError:
                continue
            if d >= now:
                out[m.group(0)] = d
                break
    for m in WEEKDAY.finditer(request or ""):
        ahead = (DAYS[m["day"].lower()] - now.weekday()) % 7 or 7
        out[m.group(0)] = now + datetime.timedelta(days=ahead)
    for word, n in SOON.items():
        if re.search(rf"\b{word}\b", request or "", re.I):
            out[word] = now + datetime.timedelta(days=n)
    return "; ".join(f"{said} = {_say(d)}" for said, d in out.items())
