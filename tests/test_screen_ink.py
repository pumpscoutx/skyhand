"""Drawing on the screen to show the user something: never a click, nothing in the app changes."""
import asyncio

from skyhand.act import screen_ink
from skyhand.live.agent import INK_CLEAR, INK_LINE, SHOW_ALSO_DOES, SHOW_ONLY


def test_the_lines():
    assert INK_LINE.match('circle @"Volume slider"').groups() == ("circle", "Volume slider", None, None, None)
    assert INK_LINE.match('label @"Country" "choose here" blue').groups() == ("label", "Country", None, "choose here", "blue")
    assert INK_LINE.match("arrow @t4").group(3) == "t4"
    assert INK_CLEAR.match("clear drawing") and INK_CLEAR.match("erase the marks")
    assert not INK_LINE.match('click @"Volume"')


def test_only_a_request_to_show_ends_on_the_drawing():
    for r in ("circle the volume slider", "please point at the country list", "highlight the total"):
        assert SHOW_ONLY.search(r) and not SHOW_ALSO_DOES.search(r)
    for r in ("circle the save button and then click it", "open settings"):
        assert not (SHOW_ONLY.search(r) and not SHOW_ALSO_DOES.search(r))


def test_shapes_render_on_a_transparent_picture():
    shapes = [screen_ink.Shape("circle", [(100, 100), (140, 100)]), screen_ink.Shape("label", [(10, 10)], text="here"),
              screen_ink.Shape("arrow", [(0, 0), (80, 80)]), screen_ink.Shape("marker", [(10, 150), (190, 150)])]
    img = screen_ink.render(shapes, (200, 200), (0, 0))
    assert img.getpixel((140, 100))[3] > 0  # the circle's edge
    assert img.getpixel((100, 100))[3] == 0  # its middle stays see-through
    assert img.getpixel((199, 5))[3] == 0


class _Clock:
    def now(self):
        return 0.0


def test_a_drawing_names_what_it_was_drawn_around_and_presses_nothing(monkeypatch):
    from skyhand.live.agent import LiveAgent
    from skyhand.live.resolve import Found

    drawn, pressed = [], []
    monkeypatch.setattr(screen_ink, "draw", lambda shapes: drawn.extend(shapes) or True)
    a = LiveAgent.__new__(LiveAgent)
    frame = type("F", (), {"width": 1000, "height": 800, "display": None})()
    a.s = type("S", (), {"clock": _Clock(), "ring": type("R", (), {"newest": lambda self: frame})(),
                         "live_act": lambda self, lines: pressed.append(lines)})()

    async def none(desc):
        return None

    class Res:
        async def find(self, desc, **k):
            return Found(300, 200, "Volume", "ax", 1.0, role="AXSlider", box=(200, 190, 200, 20))

    a._one_control, a._of_its_kind, a.resolver = none, none, Res()
    status, err = asyncio.run(a._ink('circle @"volume slider"'))
    assert not err and "'Volume'" in status and drawn and drawn[0].kind == "ellipse" and not pressed


def test_screenshot_lines():
    from skyhand.live.agent import SNAP_LINE, SNAP_ONLY

    assert SNAP_LINE.match("screenshot").groups() == (None, None, None, None)
    assert SNAP_LINE.match("screenshot window").group(1) == "window"
    assert SNAP_LINE.match('screenshot @"error message" "login error"').groups()[1:] == ("error message", None, "login error")
    assert SNAP_ONLY.search("take a screenshot of this window") and SNAP_ONLY.search("screenshot this")


def test_a_request_only_to_show_never_presses_or_drags():
    from skyhand.live.agent import LiveAgent

    a = LiveAgent.__new__(LiveAgent)
    a.request, a.user_text = "take a screenshot of the volume slider with it circled", ""
    res = asyncio.run(a._do_act(['draw oval 30 250 320 315', 'screenshot']))
    assert not res["ok"] and "would change the app" in res["error"]


def test_a_marked_screenshot_needs_the_drawing_before_the_picture():
    from skyhand.live.agent import LiveAgent

    a = LiveAgent.__new__(LiveAgent)
    req = "take a screenshot of the volume slider with it circled"
    a.acted = ['circle @"Volume" -> (ok: drew a circle around x)', 'screenshot -> (ok: saved C:\\x.png (1x1))']
    assert a._marked_before_shot(req)
    a.acted = ['circle @"Volume" -> (ok: drew a circle around x)', 'clear drawing -> (cleared the drawing)',
               'screenshot -> (ok: saved C:\\x.png (1x1))']
    assert not a._marked_before_shot(req)
    a.acted = ['screenshot -> (ok: saved C:\\x.png (1x1))']
    assert not a._marked_before_shot(req) and a._marked_before_shot("take a screenshot of this window")


def test_a_name_with_its_kind_is_that_control_and_a_ring_fits_it():
    from skyhand.live.agent import LiveAgent

    a = LiveAgent.__new__(LiveAgent)
    a.resolver = type("R", (), {"_found": lambda self, c, *x: c["role"]})()
    a.s = type("S", (), {"clock": _Clock()})()
    els = [{"role": "AXStaticText", "title": "Volume", "x": 30, "y": 198, "w": 50, "h": 18},
           {"role": "AXSlider", "title": "Volume", "x": 89, "y": 198, "w": 300, "h": 18},
           {"role": "AXGroup", "title": "Volume", "x": 0, "y": 100, "w": 600, "h": 300}]

    async def read(**k):
        return els

    a._read_elements = read
    assert asyncio.run(a._of_its_kind("the volume slider")) == "AXSlider"
    assert asyncio.run(a._of_its_kind("Volume")) is None
    img = screen_ink.render([screen_ink.Shape("ellipse", [(200, 100), (360, 130)])], (400, 200), (0, 0))
    assert img.getpixel((200, 70))[3] > 0 and img.getpixel((200, 40))[3] == 0  # fits the height, not the width


def _guide_agent(monkeypatch):
    from skyhand.live.agent import LiveAgent
    from skyhand.live.resolve import Found

    monkeypatch.setattr(screen_ink, "draw", lambda shapes: True)
    monkeypatch.setattr(screen_ink, "clear", lambda: True)
    a = LiveAgent.__new__(LiveAgent)
    frame = type("F", (), {"width": 1000, "height": 800, "display": None})()

    async def emit(*x, **k):
        return None

    a.s = type("S", (), {"clock": _Clock(), "emit": staticmethod(emit),
                         "ring": type("R", (), {"newest": lambda self: frame})()})()

    async def none(desc):
        return None

    class Res:
        async def find(self, desc, **k):
            return Found(300, 200, "Settings", "ax", 1.0, role="AXButton", box=(250, 190, 100, 20))

    a._one_control, a._of_its_kind, a.resolver = none, none, Res()
    return a


def test_show_me_how_waits_for_the_users_own_click_on_the_step(monkeypatch):
    import threading

    a = _guide_agent(monkeypatch)

    async def go():
        task = asyncio.create_task(a._guide('guide @"Settings" "Click Settings"'))
        await asyncio.sleep(0.05)
        assert a.guiding
        threading.Thread(target=a.user_did, args=("left_down", (900, 700))).start()  # elsewhere: not the step
        await asyncio.sleep(0.05)
        assert not task.done()
        threading.Thread(target=a.user_did, args=("left_down", (300, 200))).start()
        return await task

    status, err = asyncio.run(go())
    assert not err and "clicked 'Settings' themselves" in status and not a.guiding


def test_show_me_how_gives_up_and_asks(monkeypatch):
    import skyhand.live.agent as agent

    monkeypatch.setattr(agent, "GUIDE_WAIT_S", 0.2)
    a = _guide_agent(monkeypatch)
    status, err = asyncio.run(a._guide('guide @"Settings" "Click Settings"'))
    assert not status and "ask whether" in err and not a.guiding


def test_show_me_how_never_does_a_step_for_the_user():
    from skyhand.live.agent import LiveAgent, SHOW_HOW

    assert SHOW_HOW.search("show me how to turn on dark mode") and SHOW_HOW.search("walk me through adding a printer")
    assert not SHOW_HOW.search("show me where the volume is")
    a = LiveAgent.__new__(LiveAgent)
    a.request, a.user_text = "show me how to open settings", ""
    res = asyncio.run(a._do_act(['click @"Settings"']))
    assert not res["ok"] and "asked to be shown how" in res["error"]


def test_tell_me_when_lines():
    from skyhand.live.agent import TELL_WHEN, WATCH_LINE, watch_says

    assert WATCH_LINE.match('watch "Ready"').group(4) == "Ready"
    g = WATCH_LINE.match('watch "Uploading" gone say "The upload is done" for 60 min').groups()
    assert g[3:] == ("Uploading", " gone", "The upload is done", "60")
    assert WATCH_LINE.match("watch downloads").group(1)
    assert WATCH_LINE.match('watch folder "C:\\out" "*.pdf"').groups()[1:3] == ("C:\\out", "*.pdf")
    assert TELL_WHEN.search("tell me when the download finishes") and TELL_WHEN.search("let me know when it says Ready")
    assert watch_says("Render: READY!", "ready") and not watch_says("Already done", "ready")


def _watch_agent(text):
    from skyhand.live.agent import LiveAgent

    said = []
    a = LiveAgent.__new__(LiveAgent)
    a.closed = False

    async def emit(kind, **k):
        said.append((kind, k.get("text")))

    async def window_text(h):
        return text[0]

    a.s = type("S", (), {"emit": staticmethod(emit), "front_window": staticmethod(lambda: 7),
                         "window_text": staticmethod(window_text)})()
    return a, said


def test_tell_me_when_speaks_once_when_the_words_show(monkeypatch):
    import skyhand.live.agent as agent

    monkeypatch.setattr(agent, "WATCH_POLL_S", 0.01)
    text = ["Rendering 40%"]
    a, said = _watch_agent(text)

    async def go():
        status, err = await a._watch('watch "Done" say "The render is done"')
        assert not err and "ok: watching" in status
        await asyncio.sleep(0.05)
        assert not said
        text[0] = "Render Done"
        await asyncio.sleep(0.05)
        text[0] = "Done again"
        await asyncio.sleep(0.05)

    asyncio.run(go())
    assert said == [("say", "The render is done"), ("note", "The render is done")]


def test_tell_me_when_it_is_already_so_says_it_now():
    a, said = _watch_agent(["Status: Ready"])
    status, err = asyncio.run(a._watch('watch "Ready"'))
    assert not status and "already says" in err


def test_a_download_counts_when_it_has_finished(tmp_path, monkeypatch):
    import skyhand.live.agent as agent

    monkeypatch.setattr(agent, "WATCH_POLL_S", 0.01)
    a, said = _watch_agent([""])
    (tmp_path / "old.txt").write_text("x")

    async def go():
        status, err = await a._watch(f'watch folder "{tmp_path}"')
        assert not err
        part = tmp_path / "big.zip.crdownload"
        part.write_text("half")
        await asyncio.sleep(0.1)
        assert not said
        part.rename(tmp_path / "big.zip")
        await asyncio.sleep(1.4)

    asyncio.run(go())
    assert said and said[0][0] == "say"


def test_only_to_be_told_changes_nothing():
    from skyhand.live.agent import LiveAgent

    a = LiveAgent.__new__(LiveAgent)
    a.request, a.user_text = "tell me when the upload finishes", ""
    res = asyncio.run(a._do_act(['click @"Upload"']))
    assert not res["ok"] and "only asks to be told" in res["error"]
