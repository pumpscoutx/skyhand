"""Opening an address: typed only where an address goes (a browser window with tabs, never a pop-up or dialog in
front), checked in the address bar before Enter, and done only once the address bar shows the site."""
import asyncio
import sys

import pytest

from skyhand.act import focus, uia_win
from skyhand.act.uia_win import Element
from skyhand.desktop import live as host_mod
from skyhand.desktop.live import WindowsLiveHost

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows host")


class Ring:
    async def wait_for(self, pred, timeout):
        return None

    def newest(self):
        return type("F", (), {"width": 1920, "height": 1080, "display": None})()


class Clock:
    def now(self):
        return 0.0


def field(value="", focused=False):
    return Element("textfield", "Address and search bar", value, 0, 0, 400, 30, True, True, focused)


def make_host(script):
    """A host whose screen is a script: browser_bar answers from `script["bars"]` (window -> (tabs, field)),
    keys sent are recorded and change the address field as a browser would."""
    h = WindowsLiveHost.__new__(WindowsLiveHost)
    h.killswitch = type("K", (), {"stopped": False})()
    h._open_url_lock = asyncio.Lock()
    h._last_open_url, h._last_open_t = "", 0.0
    h.ring, h.clock = Ring(), Clock()
    sent = script.setdefault("sent", [])

    async def live_act(lines):
        for line in lines:
            sent.append(line)
            front = script["front"]
            tabs, f = script["bars"][front]
            if (line.startswith("click ") or line == "press ctrl+l") and script.get("keys_reach", True):
                script["bars"][front] = (tabs, field(f.value, True))
            elif line.startswith("type ") and script["bars"][front][1].focused:
                script["bars"][front] = (tabs, field(line[6:-1], True))
            elif line == "press enter" and script["bars"][front][1].focused and script.get("loads", True):
                url = script["bars"][front][1].value
                script["bars"][front] = (tabs, field(url.split("://")[-1], False))
        return [f"{x} (ok)" for x in lines]

    h.live_act = live_act
    return h


@pytest.fixture
def screen(monkeypatch):
    script = {"bars": {}, "front": 1, "pids": {}, "brought": []}
    monkeypatch.setattr(focus, "front_window", lambda: (script["front"], "w", script["pids"].get(script["front"], 7)))
    monkeypatch.setattr(focus, "process_name", lambda pid: "chrome.exe")
    monkeypatch.setattr(uia_win, "browser_bar", lambda h=None: script["bars"].get(h or script["front"]))
    monkeypatch.setattr(focus, "browser_windows", lambda: [w for w in script["bars"] if w != script["front"]])
    monkeypatch.setattr(host_mod, "_pid_of", lambda h: script["pids"].get(h, 7))
    monkeypatch.setattr(host_mod, "_root_at", lambda x, y: script["covered"] if x < script.get("cover_to", 0) else script["front"])

    def bring(h):
        script["brought"].append(h)
        script["front"] = h
        return True

    monkeypatch.setattr(focus, "bring_forward", bring)
    return script


def test_opens_in_the_window_in_front_and_waits_for_the_address(screen):
    screen["bars"] = {1: (True, field("example.org/start"))}
    asyncio.run(make_host(screen).open_url("https://example.com"))
    assert screen["sent"][0].startswith("click ") and 'type "https://example.com"' in screen["sent"]
    assert screen["bars"][1][1].value == "example.com"


def test_a_popup_in_front_sends_the_address_to_the_browser_window_behind_it(screen):
    screen["bars"] = {1: (False, field("example.org/popup")), 2: (True, field("example.org/main"))}
    asyncio.run(make_host(screen).open_url("https://example.com"))
    assert screen["brought"] == [2]
    assert screen["bars"][1][1].value == "example.org/popup"  # the pop-up is left as it was
    assert screen["bars"][2][1].value == "example.com"


def test_a_popup_over_part_of_the_address_bar_is_clicked_around(screen):
    screen["bars"] = {1: (True, field("example.org/start"))}
    screen["covered"], screen["cover_to"] = 5, 200
    asyncio.run(make_host(screen).open_url("https://example.com"))
    x = int(screen["sent"][0].split()[1])
    assert x >= 200 and screen["bars"][1][1].value == "example.com"


def test_a_fully_covered_address_bar_is_reached_with_the_browsers_key(screen):
    screen["bars"] = {1: (True, field("example.org/start"))}
    screen["covered"], screen["cover_to"] = 5, 10_000
    asyncio.run(make_host(screen).open_url("https://example.com"))
    assert screen["sent"][0] == "press ctrl+l" and screen["bars"][1][1].value == "example.com"


def test_never_another_browser_or_profile_than_the_popups_own(screen):
    screen["bars"] = {1: (False, field("example.org/popup")), 2: (True, field("example.org/other"))}
    screen["pids"] = {1: 7, 2: 99}
    with pytest.raises(RuntimeError):
        asyncio.run(make_host(screen).open_url("https://example.com"))
    assert screen["brought"] == []


def test_nothing_is_typed_when_the_address_bar_did_not_take_the_keys(screen):
    screen["bars"] = {1: (True, field("example.org/start"))}
    screen["keys_reach"] = False
    with pytest.raises(RuntimeError, match="address bar"):
        asyncio.run(make_host(screen).open_url("https://example.com"))
    assert not any(x.startswith("type") for x in screen["sent"])


def test_not_done_when_the_site_never_shows_in_the_address_bar(screen, monkeypatch):
    screen["bars"] = {1: (True, field("example.org/start"))}
    screen["loads"] = False
    monkeypatch.setattr(asyncio, "sleep", _no_wait)
    with pytest.raises(RuntimeError):
        asyncio.run(make_host(screen).open_url("https://example.com"))


def test_a_failed_open_may_be_tried_again_at_once(screen):
    screen["bars"] = {1: (True, field("example.org/start"))}
    screen["keys_reach"] = False
    h = make_host(screen)
    with pytest.raises(RuntimeError):
        asyncio.run(h.open_url("https://example.com"))
    screen["keys_reach"] = True
    asyncio.run(h.open_url("https://example.com"))
    assert screen["bars"][1][1].value == "example.com"


_real_sleep = asyncio.sleep


async def _no_wait(s, *a, **k):
    await _real_sleep(0)


def test_a_popups_read_only_address_is_listed_as_text_not_a_field():
    els = [field("example.org/popup"), Element("button", "Next", "", 0, 50, 40, 20, True, True)]
    uia_win.fixed_address(els)
    assert els[0].role == "text" and not els[0].actionable and "read-only" in els[0].name
    tabbed = [Element("tabitem", "Main", "", 0, 0, 90, 30, True, True), field("example.org/main")]
    uia_win.fixed_address(tabbed)
    assert tabbed[1].role == "textfield"


def test_window_brings_an_open_window_forward_and_reads_it_again():
    from skyhand.live.agent import LiveAgent

    a = LiveAgent.__new__(LiveAgent)
    asked, read = [], []

    async def bring(words):
        asked.append(words)
        return ("Order settings - Browser", "") if "order" in words.lower() else ("", "no open window has that")

    async def prefetch(fresh=False):
        read.append(fresh)
        return []

    a.s = type("S", (), {"bring_window": staticmethod(bring)})()
    a._prefetch_screen = prefetch
    status, err = asyncio.run(a._window("Order settings"))
    assert not err and "in front now" in status and read == [True]
    status, err = asyncio.run(a._window("Nothing like it"))
    assert err and not status


def test_the_window_line_is_read_as_a_command():
    from skyhand.live.agent import WINDOW_LINE

    assert WINDOW_LINE.match('window "Order settings"').group(1) == "Order settings"
    assert WINDOW_LINE.match("window \u201cMail\u201d").group(1) == "Mail"
    assert not WINDOW_LINE.match('click @"window"')


def test_a_click_never_lands_in_another_programs_window(monkeypatch):
    from skyhand.act import executor as ex_mod
    from skyhand.act.executor import Executor
    from skyhand.commands import parse_line

    class Backend:
        def __init__(self):
            self.posted = []

        def post(self, e):
            self.posted.append(e.kind)

    monkeypatch.setattr(focus, "clear_cover", lambda x, y, pid: "")
    monkeypatch.setattr(focus, "elsewhere", lambda x, y, pid: "Someone's notes - Editor")
    frame = type("F", (), {"width": 1920, "height": 1080, "display": None, "meta": {"front": (1, "w", 7)}})()
    e = Executor(Backend(), Clock(), live=True)
    res = asyncio.run(e.execute(parse_line("click 100 100", width=1920, height=1080), frame))
    assert res.error and "another window" in res.error and "mouse_down" not in e.backend.posted
