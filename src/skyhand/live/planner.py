"""A second look at a longer request, side by side with the live model, never in its way.

When a request has several parts, a second model (the one that checks answers) is asked for the shortest route
with Skyhand's direct tools, at the moment the request is sent. The live model starts at once as always; the plan
reaches it with the result of its first step. It is advice the live model may follow, never a script Skyhand runs:
what happens is still decided step by step from the screen.

What makes it pay: the direct ways a model working one screen at a time rarely thinks of (one command for a
folder's files instead of a drag per file, the page that has the facts instead of a search, notes taken on each
page instead of going back and forth).
"""
from __future__ import annotations

import re

PLAN_TOKENS = 260
PLAN_WAIT_S = 6.0  # a plan later than this is of no more use: the live model has gone its own way

TOOLS = """Skyhand's command lines (one action each):
  goto "https://..." (opens an address in the browser: the page that has the facts, not a search, when its address is known)
  click @"what it shows"  type "text"  press enter  scroll @"the page" 0 5
  note "which facts" (takes them down from the page in front; they stay for later)
  read (the text of what is open)
  run "PowerShell command" (anything about files, folders, git or command-line tools, in the folder open in front: one command for many files)
  fill @"first cell" a | b\\n c | d (a whole table into a spreadsheet at once)
  set @"field" value (a slider, a count, a date)
  media play / pause / seek 1:23 (the player in front)
  window "title words" (an open window to the front)"""

ASK = """A user asked their computer assistant, Skyhand: "{request}"
{screen}
{tools}

Write the shortest plan that does all of it with those commands: at most 6 numbered steps, one line each, the
exact command lines where they are clear (real addresses you are sure of, the real PowerShell command; never a
folder path: commands run in the folder open in front, and a path you guess may be someone's real files). Group what
can be done at once. Facts must be read from pages, never from memory. Never buy, send, sign in, delete or accept
anything that wasn't asked. No explanations, only the steps."""

SEVERAL_PARTS = re.compile(r"\b(and|then|after that|each|every|all|compare|both|three|four|five|\d+ (?:of|files|things))\b|,", re.I)


def worth_planning(request: str) -> bool:
    """A request with several parts or steps, where a route matters; not a one-step one (open, pause, click)."""
    words = request.split()
    return len(words) >= 9 and (len(words) >= 18 or len(SEVERAL_PARTS.findall(request)) >= 2)


def prompt(request: str, screen: str) -> str:
    seen = f"On the screen now (start of it):\n{screen[:1200]}\n" if screen.strip() else ""
    return ASK.format(request=request.strip()[:600], screen=seen, tools=TOOLS)


FOLDER = re.compile(r'\s+in\s+["\u201c]([^"\u201d]+)["\u201d]', re.I)
PATH = re.compile(r"(?:[A-Za-z]:\\|\\\\|~[\\/])[^\s\"'\u201d]*")


def tidy(text: str, screen: str = "") -> str:
    """Only the numbered steps, at most 6, each one line. A folder the screen doesn't show is taken out: the
    command then runs in the folder open in front, never in a guessed one (a guess may be someone's real files)."""
    seen = screen.casefold()

    def shown(path: str) -> bool:
        return path.casefold().rstrip("\\/") in seen

    steps = []
    for line in text.splitlines():
        if not re.match(r"\s*\d+[.)]\s+\S", line):
            continue
        line = FOLDER.sub(lambda m: m.group(0) if shown(m.group(1)) else "", line)
        if any(not shown(p) for p in PATH.findall(line)):
            continue  # a step about a place nobody showed: left out
        steps.append(" ".join(line.split()))
    return "\n".join(steps[:6])[:900]
