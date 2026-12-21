"""The request's facts, checked against the screen by plain code after every action.

A request names things that must end up true: how many people, which days, what size. After each action the
controls on screen are read anyway; where one of them shows a value of the same kind that disagrees ("Adults 3"
when the request says 2 adults), that is said at once, in one line, and finishing waits for it.

Cautious by design: only controls are looked at (not prices, descriptions or calendar days), only a clear
contradiction counts, and a fact the screen doesn't show is never a problem.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "ten": 10, "a": 1, "an": 1, "single": 1}
# The kinds of people a request counts, and the words a screen uses for them.
PEOPLE = {
    "adults": r"adults?",
    "children": r"child(?:ren)?|kids?",
    "infants": r"infants?|bab(?:y|ies)",
}
TOTAL = r"guests?|travell?ers?|passengers?|people|persons?"  # all of them together
COUNT_IN_REQUEST = re.compile(
    rf"\b(\d{{1,2}}|{'|'.join(NUMBER_WORDS)})\s+({'|'.join(PEOPLE.values())}|{TOTAL})\b", re.I)
SIZE_IN_REQUEST = re.compile(r"\b(\d{2,5})\s*(?:x|×|by)\s*(\d{2,5})\b(?!\s*(?:cm|mm|in|inch|inches|m|ft|feet)\b)", re.I)
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
DATE_ON_SCREEN = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})\b"
                            r"|\b(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", re.I)
DATE_FIELD = re.compile(r"\b(depart(?:ure|ing)?|return(?:ing)?|check[\s-]?in|check[\s-]?out|arriv(?:al|e)|"
                        r"start date|end date|from date|to date|pick[\s-]?up|drop[\s-]?off)\b", re.I)
# Controls hold what was chosen; text, links, cells and pictures describe things (a room "for 2 adults").
CONTROL_ROLES = {"AXButton", "AXTextField", "AXComboBox", "AXPopUpButton", "AXIncrementor", "AXMenuButton",
                 "AXSpinButton", "AXSlider", "button", "edit", "combobox", "spinner", "text field", "Button", "Edit",
                 "ComboBox", "Spinner", "SplitButton", "MenuButton", "AXSearchField"}


@dataclass(frozen=True)
class Facts:
    people: dict          # {"adults": 2, "children": 1, "total": 3}
    size: tuple | None    # (800, 600)
    days: frozenset       # {(3, 12), (3, 14)}: month, day

    def __bool__(self) -> bool:
        return bool(self.people or self.size or self.days)


def _num(word: str) -> int:
    return int(word) if word.isdigit() else NUMBER_WORDS.get(word.lower(), 0)


def wanted(request: str, today=None) -> Facts:
    """What the request says must be true, read without a model."""
    people: dict = {}
    size = None
    for part in re.split(r"\n\s*Also:\s*", request or ""):  # words added later replace what they name again
        said: dict = {}
        for n, kind in COUNT_IN_REQUEST.findall(part):
            value = _num(n)
            if value:
                key = next((k for k, pat in PEOPLE.items() if re.fullmatch(pat, kind, re.I)), "total")
                said[key] = said.get(key, 0) + value
        people.update(said)
        if said and "total" not in said:
            people.pop("total", None)
        if m := SIZE_IN_REQUEST.search(part):
            size = (int(m.group(1)), int(m.group(2)))
    if people and "total" not in people:
        people["total"] = sum(people.values())
    days: set = set()
    if request:
        from .dates import named_days

        # (only days named with a number: "Friday" alone beside "March 12" would add the coming Friday)
        for month, day in re.findall(r"(?:^|; )[^=;]*\d[^=;]*= \w+, (\w+) (\d+), \d{4}", named_days(request, today)):
            if month[:3].lower() in MONTHS:
                days.add((MONTHS.index(month[:3].lower()) + 1, int(day)))
    return Facts(people, size, frozenset(days))


def _text(e: dict) -> str:
    return re.sub(r"\s+", " ", f"{e.get('title') or ''} {e.get('value') or ''}").strip()


def _shown_people(text: str) -> list[tuple[str, int]]:
    out = []
    for key, pat in [*PEOPLE.items(), ("total", TOTAL)]:
        for m in re.finditer(rf"\b(\d{{1,2}})\s+(?:{pat})\b|\b(?:{pat})\s*:?\s*(\d{{1,2}})\b|"
                             rf"\b(?:{pat})\b[^.\d]{{0,30}}?\bis\s+(\d{{1,2}})\b", text, re.I):
            out.append((key, int(next(g for g in m.groups() if g))))
    return out


def contradictions(facts: Facts, elements: list[dict]) -> list[str]:
    """Each control whose value disagrees with the request, as one short line; [] when none does."""
    if not facts:
        return []
    found: list[str] = []
    for e in elements:
        if e.get("role") not in CONTROL_ROLES or not e.get("w") or not e.get("h"):
            continue
        text = _text(e)
        if not text or len(text) > 200:
            continue
        for key, n in _shown_people(text):
            if key in facts.people and n != facts.people[key]:
                found.append(f"{text[:60]!r} shows {n} {key}, the request says {facts.people[key]}")
                break
        if facts.size:
            for which, want in (("width", facts.size[0]), ("height", facts.size[1])):
                m = re.search(rf"\b{which}\b\D{{0,4}}(\d{{2,5}})\b", text, re.I)
                if m and int(m.group(1)) != want:
                    found.append(f"{which} shows {m.group(1)}, the request says {want}")
        if facts.days and DATE_FIELD.search(text):
            for m in DATE_ON_SCREEN.finditer(text):
                month = (m.group(1) or m.group(4)).lower()[:3]
                day = int(m.group(2) or m.group(3))
                if (MONTHS.index(month) + 1, day) not in facts.days:
                    found.append(f"{text[:60]!r} shows {month.title()} {day}, the request's days are "
                                 + ", ".join(f"{MONTHS[mo - 1].title()} {d}" for mo, d in sorted(facts.days)))
                    break
    return list(dict.fromkeys(found))


TEXT_FIELDS = {"AXTextField", "AXComboBox", "AXSearchField", "AXTextArea", "edit", "Edit", "combobox", "ComboBox",
               "text field"}
ADDING = re.compile(r"\b(append|add (?:it |this )?to the end|after the existing|keep the existing)\b", re.I)


def leftovers(typed: list[str], elements: list[dict], request: str = "") -> list[str]:
    """A field whose value is what was just typed with other text in front of it ("AnconaParis"): the field held
    text and it wasn't cleared. Text after it is left alone (suggestions complete a name: "Paris, France")."""
    if ADDING.search(request or ""):
        return []
    out = []
    for text in typed:
        t = text.strip()
        if len(t) < 3:
            continue
        for e in elements:
            v = re.sub(r"\s+", " ", str(e.get("value") or "")).strip()
            if e.get("role") in TEXT_FIELDS and len(t) < len(v) < 300 and v.endswith(t):
                before = v[: -len(t)]
                if before.strip() and not before.endswith((" ", ",", ";", "\n")):  # glued on: never a separate word
                    out.append(f"the field now reads {v[:80]!r}: it held {before.strip()[:40]!r} before you typed. "
                               f"Select all in it (ctrl+a) and type {t[:60]!r} again")
                    break
    return list(dict.fromkeys(out))


ASKS_TO_FILL = re.compile(r"\b(fill|complete|enter|put)\b.{0,60}\b(form|fields?|details|info(?:rmation)?)\b", re.I | re.S)
SOURCE_PAIR = re.compile(r"^[ \t]*([A-Za-z][A-Za-z /-]{1,30}?)[ \t]*:[ \t]*(\S[^\n]{0,120})$", re.M)
# Words that name the same thing on a source and on a form.
SAME = [{"phone", "mobile", "telephone", "tel", "cell"}, {"email", "e-mail", "mail"}, {"birth", "dob", "born", "birthday"},
        {"address", "street"}, {"surname", "last", "family"}, {"zip", "postcode", "postal"}]
LABEL_ROLES = {"AXStaticText", "text", "Text", "label", "AXLabel"}
SKIP_WORDS = {"of", "the", "a", "your", "my", "number", "no", "name"}


def _key(label: str) -> set:
    out = set()
    for w in re.findall(r"[a-z]+(?:-[a-z]+)?", label.lower()):
        if w in SKIP_WORDS:
            continue
        out.add(next((min(f) for f in SAME if w in f), w))
    return out


def unfilled(request: str, source: str, elements: list[dict]) -> list[str]:
    """Asked to fill a form from somewhere: each "Label: value" of the source whose field on screen is still empty.
    Only where the label's words name a field clearly; a field the source has nothing for is never asked for."""
    if not ASKS_TO_FILL.search(request or ""):
        return []
    from .click_guard import field_by_label

    fields = [e for e in elements if e.get("role") in TEXT_FIELDS and e.get("w") and e.get("h")]
    labels = [e for e in elements if e.get("role") in LABEL_ROLES and e.get("w") and e.get("h")]
    out = []
    for label, value in dict(SOURCE_PAIR.findall(source or "")).items():
        want = _key(label)
        if not want or value.strip().lower().startswith(("http", "www")):
            continue
        field = next((f for f in fields if want and want <= _key(str(f.get("title") or ""))), None)
        if field is None:
            near = [l for l in labels if want <= _key(str(l.get("title") or "")) and len(str(l.get("title") or "")) < 40]
            shown = min(near, key=lambda l: len(_key(str(l.get("title") or "")))) if near else None  # the closest name
            field = field_by_label(shown, fields) if shown else None
        if field is not None and not str(field.get("value") or "").strip():
            out.append(f"{label} (the source says {value.strip()[:40]!r})")
    return out


def agreeing(facts: Facts, elements: list[dict]) -> list[str]:
    """The request's facts a control on screen already shows right, as short ticks ("adults 2 ✓")."""
    if not facts:
        return []
    ok: list[str] = []
    for e in elements:
        if e.get("role") not in CONTROL_ROLES or not e.get("w") or not e.get("h"):
            continue
        text = _text(e)
        if not text or len(text) > 200:
            continue
        for key, n in _shown_people(text):
            if facts.people.get(key) == n:
                ok.append(f"{key} {n} ✓")
        if facts.size:
            for which, want in (("width", facts.size[0]), ("height", facts.size[1])):
                m = re.search(rf"\b{which}\b\D{{0,4}}(\d{{2,5}})\b", text, re.I)
                if m and int(m.group(1)) == want:
                    ok.append(f"{which} {want} ✓")
        if facts.days and DATE_FIELD.search(text):
            for m in DATE_ON_SCREEN.finditer(text):
                month = (m.group(1) or m.group(4)).lower()[:3]
                day = int(m.group(2) or m.group(3))
                if (MONTHS.index(month) + 1, day) in facts.days:
                    ok.append(f"{month.title()} {day} ✓")
    return list(dict.fromkeys(ok))
