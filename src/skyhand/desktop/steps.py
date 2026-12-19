"""Readable step labels and the task state every desktop view shows.

Python twin of extension/ui/format.js (describeStep) and the task part of
extension/background.js, so the native progress card and the app window say
the same words. Keep them in step.
"""
from __future__ import annotations

import re
import time

KEY_NAMES = {
    "cmd": "⌘", "control": "Ctrl", "ctrl": "Ctrl", "option": "Alt", "alt": "Alt", "shift": "Shift",
    "return": "Enter", "escape": "Esc", "delete": "Backspace", "forwarddelete": "Delete", "pageup": "Page Up",
    "pagedown": "Page Down", "left": "←", "right": "→", "up": "↑", "down": "↓", "space": "Space", "tab": "Tab",
    "win": "Win",
}


def _q(s: str) -> str:
    return f"“{s}”"


def _clip(s: str, n: int = 60) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def _quoted(s: str) -> str:
    m = re.search(r'"((?:[^"\\]|\\.)*)"', s)
    if not m:
        return ""
    # Line breaks and tabs read as a space in a one-line label; other escapes drop the backslash.
    return re.sub(r"\\(.)", lambda e: " " if e.group(1) in "nrt" else e.group(1), m.group(1))


def _keys(combo: str) -> str:
    out = []
    for k in combo.split("+"):
        if not k:
            continue
        out.append(KEY_NAMES.get(k.lower()) or (k.upper() if len(k) == 1 else k[0].upper() + k[1:]))
    return " + ".join(out)


def describe_step(text: str, verb: str = "") -> dict:
    s = str(text or "").strip()
    word = (re.match(r"\w+", s) or [""])[0].lower()
    verb = verb or word
    parts = s.split()
    aimed = re.match(r"""(click|double|move|point)\s+@"(?:AX\w+\s+)?(.+)"\s*$""", s)
    if aimed:
        name = aimed.group(2).strip().strip("'").strip()
        return {"icon": "click", "label": f"Click {_q(_clip(name, 40))}", "detail": name}
    if verb == "click":
        right = re.search(r" right\b", s)
        label = "Right-click" if right else "Click several times" if re.search(r" x[23]\b", s) else "Click"
        return {"icon": "click", "label": label, "detail": ""}
    if verb == "double":
        return {"icon": "click", "label": "Double-click", "detail": ""}
    if verb == "move":
        return {"icon": "pointer", "label": "Point", "detail": ""}
    if verb == "drag":
        return {"icon": "drag", "label": "Drag", "detail": ""}
    if verb == "stroke":
        return {"icon": "drag", "label": "Draw", "detail": ""}
    if verb == "scroll":
        nums = []
        for p in parts[1:5]:
            try:
                nums.append(float(p))
            except ValueError:
                nums.append(0.0)
        nums += [0.0] * (4 - len(nums))
        dx, dy = nums[2], nums[3]
        d = ("down" if dy > 0 else "up") if abs(dy) >= abs(dx) else ("right" if dx > 0 else "left")
        return {"icon": "scroll", "label": f"Scroll {d}", "detail": ""}
    if verb == "type":
        t = _quoted(s)
        return {"icon": "type", "label": f"Type {_q(_clip(t, 40))}", "detail": t}
    if verb in {"press", "hold", "release"}:
        return {"icon": "key", "label": f"{verb.capitalize()} {_keys(parts[1] if len(parts) > 1 else '')}", "detail": ""}
    if verb == "launch":
        t = _quoted(s) or s[6:].strip()
        return {"icon": "pointer", "label": f"Open {_q(_clip(t, 40))}", "detail": ""}
    if verb == "wait":
        try:
            ms = int(float(parts[1]))
        except (IndexError, ValueError):
            ms = 0
        return {"icon": "clock", "label": f"Wait {ms / 1000:.1f} s" if ms >= 1000 else f"Wait {ms} ms", "detail": ""}
    return {"icon": "dot", "label": _clip(s, 70), "detail": ""}


def friendly_reason(reason: str) -> str:
    r = str(reason or "")
    if r.startswith("risk "):
        return "This step could have effects you may not want, so Skyhand asks first."
    if "irreversible key combo" in r:
        return "This shortcut can't easily be undone."
    if "clipboard" in r:
        return "This pastes whatever is on your clipboard."
    if re.search(r"held input|hold mouse|persistent input|drag", r):
        return "This holds a key or button down."
    return r


class TaskState:
    """The running task, in the same shape as the extension's `task` object."""

    def __init__(self, text: str, live: bool):
        now = int(time.time() * 1000)
        self.d: dict = {"id": now, "text": text, "live": live, "status": "starting", "phase": "Starting",
                        "steps": [], "says": [], "startedAt": now, "endedAt": None, "summary": "", "error": "",
                        "confirm": None, "ms": None, "provider": ""}
        self.log: list[str] = []
        self._named_at = 0

    def apply(self, ev: dict) -> bool:
        """Fold one runner event in. False for events no view needs to redraw for."""
        t, kind = self.d, ev.get("kind")
        now = int(time.time() * 1000)
        if kind == "started":
            t.update(status="running", provider=ev.get("provider", ""), live=ev.get("live", t["live"]),
                     phase="Working")
        elif kind == "thinking":
            t.update(status="thinking")  # the last thing done stays shown: waiting is not a step
        elif kind == "action":
            d = describe_step(ev.get("text", ""), ev.get("verb", ""))
            step = {"id": ev.get("id"), "kind": "action", "verb": ev.get("verb"), **d, "status": "running", "at": now,
                    "gx": ev.get("gx"), "gy": ev.get("gy"), "aimed": bool(ev.get("aimed"))}
            for i, s in enumerate(t["steps"]):
                if s.get("kind") == "action" and s.get("id") == step["id"]:
                    t["steps"][i] = {**s, **step}
                    break
            else:
                t["steps"].append(step)
            named = t["phase"].startswith("Click \u201c") and now - self._named_at < 2500
            if d["label"].startswith("Click \u201c"):
                self._named_at = now
            # (the press that follows "Click “Save”" knows only where, not what)
            t.update(status="acting", phase=t["phase"] if d["label"] == "Click" and named else d["label"])
        elif kind == "action.done":
            for s in t["steps"]:
                if s.get("kind") == "action" and s.get("id") == ev.get("id"):
                    s.update(status="error" if ev.get("error") else "done", error=ev.get("error") or None,
                             ms=now - s.get("at", now))
        elif kind == "say":
            t["says"].append(ev.get("text", ""))
            t["steps"].append({"kind": "say", "label": ev.get("text", ""), "at": now})
        elif kind == "note":
            label = ev.get("text", "")
            last = t["steps"][-1] if t["steps"] else None
            if last and last.get("kind") == "note" and last.get("label") == label:
                # The same note again (every mouse move while you use the computer says
                # "Paused..."): one row, not dozens.
                last["at"] = now
                return False
            t["steps"].append({"kind": "note", "label": label, "at": now})
        elif kind == "log":
            self.log.append(str(ev.get("text", "")))
            del self.log[:-400]
            return False
        else:
            return False
        return True

    def ask(self, cid: int, text: str, reason: str, timeout_s: float) -> None:
        self.d["confirm"] = {"id": cid, "text": describe_step(text)["label"] if not text.startswith(("press #", "type #")) else text,
                             "raw": text, "reason": friendly_reason(reason), "timeoutS": timeout_s,
                             "at": int(time.time() * 1000)}
        self.d["phase"] = "Waiting for your OK"

    def answered(self) -> None:
        self.d["confirm"] = None
        self.d["phase"] = "Continuing"

    def finish(self, msg: dict) -> dict:
        t = self.d
        status = msg.get("status")
        t["endedAt"] = int(time.time() * 1000)
        if msg.get("continuing"):
            t["status"] = "done"
            t["summary"] = msg.get("summary") or "Say what's next on screen."
            t["error"] = ""
            t["ms"] = msg.get("ms") or t["endedAt"] - t["startedAt"]
            t["phase"] = "Ready for your next step"
            t["confirm"] = None
            return {"id": t["id"], "text": t["text"], "status": t["status"], "summary": t["summary"], "error": t["error"],
                    "ms": t["ms"], "live": t["live"], "at": t["startedAt"],
                    "steps": [{k: s.get(k) for k in ("kind", "icon", "label", "status", "error")} for s in t["steps"][:80]]}
        # "unverified": the model said done but the screen doesn't show it. Never shown as Done.
        t["status"] = "done" if status == "done" else "stopped" if status == "stopped" else "error"
        t["summary"] = msg.get("summary") or ""
        t["error"] = msg.get("error") or ""
        t["ms"] = msg.get("ms") or t["endedAt"] - t["startedAt"]
        t["phase"] = {"done": "Done", "stopped": "Stopped"}.get(t["status"]) or {
            "blocked": "Not done: steps weren't approved", "max_turns": "Not finished: ran out of steps",
            "unverified": "Not confirmed: the screen doesn't show it worked",
            "timeout": "Not finished: took too long"}.get(status, "Something went wrong")
        t["confirm"] = None
        for s in t["steps"]:
            if s.get("status") == "running":
                s["status"] = "done" if t["status"] == "done" else "error"
        return {"id": t["id"], "text": t["text"], "status": t["status"], "summary": t["summary"], "error": t["error"],
                "ms": t["ms"], "live": t["live"], "at": t["startedAt"],
                "steps": [{k: s.get(k) for k in ("kind", "icon", "label", "status", "error")} for s in t["steps"][:80]]}
