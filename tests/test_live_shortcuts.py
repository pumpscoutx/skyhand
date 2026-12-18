"""Common requests done directly, with no model turn (skyhand/live/shortcuts.py)."""
from skyhand.live.shortcuts import plan


def test_opening_and_searching_well_known_sites():
    assert plan("open youtube").url == "https://www.youtube.com"
    assert plan("Hey Skyhand, can you go to wikipedia please").url == "https://en.wikipedia.org"
    assert plan("open example.org").url == "https://example.org"
    assert plan("search youtube for lo-fi music").url == "https://www.youtube.com/results?search_query=lo-fi+music"
    assert plan("look up cheap flights on google").url.endswith("search?q=cheap+flights")
    p = plan("play lofi beats on youtube")
    assert "lofi+beats" in p.url and not p.complete  # the model clicks the video


def test_emails_open_filled_in_and_send_is_still_a_checked_click():
    p = plan("send an email to finflex24@gmail.com 'this is sky'")
    assert p.url.startswith("https://mail.google.com/mail/?view=cm&fs=1&to=finflex24%40gmail.com&body=this%20is%20sky")
    assert p.then == ['click @"Send"']
    assert "su=Lunch" in plan("email grace@example.com with subject Lunch and saying see you at noon").url


def test_anything_more_is_left_to_the_model():
    p = plan("open youtube and play the newest video from my subscriptions")
    assert p.url == "https://www.youtube.com" and not p.complete
    assert plan("book a table for four on friday") is None
    assert plan("open notepad") is None  # an app, not a site
    assert plan("reply to the email from grace saying yes") is None
    assert plan("search my files for the tax form") is None
