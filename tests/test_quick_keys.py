from skyhand.desktop.quick import QuickKeys, quick_keys


def test_key_words():
    assert quick_keys("left") == ["left"]
    assert quick_keys("Left.") == ["left"]
    assert quick_keys("Hey Sky, left, right, up, down") == ["left", "right", "up", "down"]
    assert quick_keys("press enter") == ["return"]
    assert quick_keys("up twice") == ["up", "up"]
    assert quick_keys("down three times") == ["down"] * 3


def test_anything_else_is_a_request():
    assert quick_keys("click try again") is None
    assert quick_keys("scroll down") is None
    assert quick_keys("open the left menu") is None
    assert quick_keys("hey sky") is None
    assert quick_keys("") is None
    assert quick_keys("left " * 20) is None


def test_not_into_a_terminal_or_skyhand():
    import os

    q = QuickKeys(front=lambda: (1, "Windows PowerShell", 42), refusal=lambda v, now, t: "terminal")
    assert q.why_not() == "terminal"
    q = QuickKeys(front=lambda: (1, "Skyhand", os.getpid()), refusal=lambda v, now, t: None)
    assert q.why_not()
    q = QuickKeys(front=lambda: (1, "2048 - Google Chrome", 42), refusal=lambda v, now, t: None)
    assert q.why_not() is None


def test_presses_each_key_down_then_up():
    posted = []

    class B:
        def post(self, e):
            posted.append((e.kind, e.key))

    QuickKeys(backend_factory=B).press(["left", "up"])
    assert posted == [("key_down", "left"), ("key_up", "left"), ("key_down", "up"), ("key_up", "up")]


def test_stop_words():
    from skyhand.desktop.quick import is_stop

    assert is_stop("stop") and is_stop("Hey Sky, stop it.") and is_stop("that's enough")
    assert not is_stop("stop the music in spotify") and not is_stop("left") and not is_stop("")


def test_click_target():
    from skyhand.desktop.quick import click_target

    assert click_target("Hey Sky, click try again.") == "try again"
    assert click_target("click on the Sign in button") == "sign in"
    assert click_target("tap next") == "next"
    assert click_target("press enter") is None  # a key
    assert click_target("open settings") is None
    assert click_target("click") is None


def test_find_target_only_when_sure():
    from skyhand.act.ax import SeenElement as Element
    from skyhand.desktop.quick import find_target

    def el(name, x=0, actionable=True):
        return Element("button", name, "", x, 0, 50, 20, True, actionable)

    els = [el("Try again", 10), el("New Game", 100), el("Sign in to GitHub", 200), el("Score", 300, False)]
    assert find_target("try again", els).x == 10
    assert find_target("newgame", els).x == 100  # heard as one word
    assert find_target("sign in", els).x == 200
    assert find_target("score", els).x == 300  # not a button, but the only thing with that name
    assert find_target("blue square", els) is None
    assert find_target("next", [el("Next", 1), el("Next", 2)]) is None  # two of them: the model decides
    assert find_target("next", [el("Next", 1), el("Next", 1)]).x == 1  # the same one reported twice


def test_screen_is_read_ahead_and_reused():
    import asyncio

    from skyhand.desktop.quick import ScreenEyes

    reads = []
    eyes = ScreenEyes(read=lambda: reads.append(1) or ["x"], front=lambda: (7, "w", 1))
    eyes.prefetch()

    async def go():
        return await eyes.elements()

    assert asyncio.run(go()) == ["x"]
    assert len(reads) == 1  # read while talking, used when done


def test_page_keys():
    assert quick_keys("page down") == ["pagedown"]
    assert quick_keys("Hey Sky, page up twice") == ["pageup", "pageup"]


def test_mac_guard(monkeypatch):
    import os

    from skyhand.act import ax
    from skyhand.desktop import quick

    monkeypatch.setattr(quick.sys, "platform", "darwin")
    monkeypatch.setattr(ax, "front_app", lambda: (42, "com.apple.Terminal"))
    assert QuickKeys().why_not()
    monkeypatch.setattr(ax, "front_app", lambda: (os.getpid(), "app.skyhand"))
    assert QuickKeys().why_not()
    monkeypatch.setattr(ax, "front_app", lambda: (42, "com.google.Chrome"))
    assert QuickKeys().why_not() is None
