"""Browser lane. Pure parts run everywhere; the real-browser test runs when
Chrome, Edge, Brave or Chromium is installed (headless, throwaway profile,
local test page; it never touches your own browser or the network)."""
from __future__ import annotations

import asyncio
import http.server
import socket
import subprocess
import threading
import time

import pytest

from skyhand.act.executor import Executor
from skyhand.act.quartz import DryRunBackend
from skyhand.brain.prompt import BROWSER_SWAPS, SYSTEM_PROMPT, system_prompt
from skyhand.browser.chrome import find_browser
from skyhand.browser.lane import table_payload
from skyhand.browser.session import key_event, normalize_url
from skyhand.clock import SessionClock
from skyhand.commands import Command, Rejected, parse_line
from skyhand.elements import parse_table
from skyhand.types import Frame


# ---------------------------------------------------------------- pure parts
def test_goto_parses_and_refuses_script_urls():
    assert parse_line('goto "example.com"').args == {"text": "example.com"}
    assert parse_line("navigate https://x.org/a?b=1").verb == "goto"
    for bad in ("goto javascript:alert(1)", 'goto "file:///etc/passwd"', "goto chrome://settings", "goto"):
        assert isinstance(parse_line(bad), Rejected), bad
    assert parse_line("Goto the next page") is None  # prose


def test_urls_open_sites_and_search_everything_else():
    assert normalize_url("example.com") == "https://example.com"
    assert normalize_url("localhost:3000/x") == "http://localhost:3000/x"
    assert normalize_url("http://a.b/c") == "http://a.b/c"
    assert normalize_url("cheap flights to rome").endswith("q=cheap+flights+to+rome")
    with pytest.raises(ValueError):
        normalize_url("javascript:alert(1)")


def test_key_events_type_text_or_run_shortcuts():
    enter = key_event("return", True, 0, mac=False)
    assert (enter["type"], enter["key"], enter["text"]) == ("keyDown", "Enter", "\r")
    ctrl_a = key_event("a", True, 2, mac=False)
    assert ctrl_a["type"] == "rawKeyDown" and "text" not in ctrl_a and ctrl_a["code"] == "KeyA"
    assert key_event("a", True, 8, mac=False)["text"] == "A"  # shift
    assert key_event("a", True, 4, mac=True)["commands"] == ["selectAll"]  # cmd+a on a Mac
    assert key_event("v", True, 4, mac=False).get("commands") is None  # never paste twice
    assert key_event("a", False, 0, mac=False)["type"] == "keyUp"


def test_element_rects_scale_from_css_to_frame_pixels():
    raw = {"els": [{"n": 1, "role": "button", "label": "Go", "x": 100, "y": 50, "w": 40, "h": 20}], "truncated": False}
    frame = Frame(jpeg=b"", width=640, height=400, t=0.0)
    frame.seq = 7
    data = table_payload("b1", raw, 1280, 800, frame)
    assert data["elements"][0] | {} == {"n": 1, "role": "button", "label": "Go", "x": 50, "y": 25, "w": 20, "h": 10}
    table = parse_table(data)
    assert table.frame_seq == 7 and table.lines()[0] == '#1 button "Go" @60,30'


def test_browser_prompt_teaches_goto_and_drops_desktop_shortcuts():
    assert all(desktop in SYSTEM_PROMPT for desktop, _ in BROWSER_SWAPS)
    for windows in (False, True):
        p = system_prompt(browser=True, windows=windows)
        assert 'goto "url"' in p and "Spotlight" not in p and "cmd+l" not in p and "ctrl+l" not in p


def test_desktop_executor_refuses_goto():
    ex = Executor(DryRunBackend(), SessionClock())
    res = asyncio.run(ex.execute(parse_line('goto "example.com"'), None))
    assert "browser mode" in res.error


# ------------------------------------------------------------ real browser
PAGE = b"""<!doctype html><title>t</title>
<input id=name placeholder=Name value=old>
<button id=greet onclick="document.getElementById('out').textContent='Hello '+document.getElementById('name').value">Greet</button>
<a id=pop href="/second" target=_blank>Open second</a>
<div id=out></div>
<button style="display:none">Hidden</button>
<div style="position:fixed;inset:auto 0 0 auto;width:60px;height:60px">
  <button id=under style="width:60px;height:60px">Covered</button>
  <div style="position:absolute;inset:0;background:red"></div>
</div>
"""
SECOND = b"<!doctype html><title>second</title><h1>Second page</h1>"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def site():
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = SECOND if self.path == "/second" else PAGE
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture(scope="module")
def tab(tmp_path_factory):
    if not find_browser():
        pytest.skip("no Chromium-based browser installed")
    from skyhand.browser.chrome import launch
    from skyhand.browser.session import BrowserTab

    ws, proc = launch(_free_port(), headless=True, profile=tmp_path_factory.mktemp("profile"))
    t = BrowserTab(ws)
    yield t
    t.close()
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(10)


def _table(tab, table_id):
    raw = tab.elements(table_id)
    w, h, _ = tab.viewport
    frame = Frame(jpeg=b"", width=round(w), height=round(h), t=0.0)
    return parse_table(table_payload(table_id, raw, w, h, frame))


def _find(table, label):
    return next(n for n, el in table.elements.items() if el.get("label") == label or el.get("placeholder") == label)


def test_real_browser_reads_types_clicks_and_follows_tabs(tab, site):
    from skyhand.browser.lane import BrowserExecutor, CDPInput

    assert tab.navigate(site + "/").startswith(site)
    img = tab.screenshot(1280)
    assert img.width > 100 and tab.viewport[0] > 100

    table = _table(tab, "t1")
    labels = {el.get("label") or el.get("placeholder") for el in table.elements.values()}
    assert {"Name", "Greet", "Open second"} <= labels
    assert "Hidden" not in labels and "Covered" not in labels  # invisible and covered are left out
    name_el = table.get(_find(table, "Name"))
    assert name_el["role"] == "textbox" and name_el["value"] == "old"

    ex = BrowserExecutor(tab, CDPInput(tab), SessionClock(), live=True)

    def run(line):
        cmd = parse_line(line, elements=table)
        assert isinstance(cmd, Command), cmd
        res = asyncio.run(ex.execute(cmd, None))
        assert res.error is None, res.error

    run(f'type #{_find(table, "Name")} "Ada"')  # replaces the old value
    run(f"press #{_find(table, 'Greet')}")
    assert tab.evaluate("document.getElementById('out').textContent") == "Hello Ada"

    # Keyboard path (OSEvents -> DevTools keys): select all, type, Enter-free.
    run(f"focus #{_find(table, 'Name')}")
    run("press ctrl+a" if __import__("sys").platform != "darwin" else "press cmd+a")
    run('type "Bo"')
    assert tab.evaluate("document.getElementById('name').value") == "Bo"

    # A link that opens a new tab: the tab is followed.
    run(f"press #{_find(table, 'Open second')}")
    end = time.monotonic() + 5
    while tab.url().endswith("/") and time.monotonic() < end:
        tab.follow_new_tabs()
        time.sleep(0.1)
    assert tab.url().endswith("/second") and tab.notes

    # Stale ids are refused, not clicked somewhere else.
    stale = parse_line(f"press #{_find(table, 'Greet')}", elements=table)
    assert "stale_target" in asyncio.run(ex.execute(stale, None)).error

    run(f'goto "{site}/"')
    assert tab.url() == site + "/"
    run("goto back")
    assert tab.url().endswith("/second")
