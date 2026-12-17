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
