"""Common requests done directly, with no model turn (skyhand/live/shortcuts.py)."""
from skyhand.live.shortcuts import plan


def test_open_youtube_and_search_uses_homepage_then_on_page_search():
    p = plan("Hey Sky, open YouTube and search for lofi hip hop")
    assert p.url == "https://www.youtube.com"
    assert p.then == ["press /", 'type "lofi hip hop"', "press enter"]
    assert p.complete


def test_opening_and_searching_well_known_sites():
    assert plan("open youtube").url == "https://www.youtube.com"
    assert plan("Hey Skyhand, can you go to wikipedia please").url == "https://en.wikipedia.org"
    assert plan("open example.org").url == "https://example.org"
    yt = plan("search youtube for lo-fi music")
    assert yt.url == "https://www.youtube.com"
    assert yt.then == ["press /", 'type "lo-fi music"', "press enter"] and yt.complete
    g = plan("look up cheap flights on google")
    assert g.url == "https://www.google.com" and 'type "cheap flights"' in g.then[1]
    p = plan("play lofi beats on youtube")
    assert p.url == "https://www.youtube.com" and 'type "lofi beats"' in p.then[1] and not p.complete


def test_emails_open_filled_in_and_send_is_still_a_checked_click():
    assert plan("send an email to finflex24@gmail.com 'this is sky'") is None  # which mail page? the model sees
    p = plan("send an email to finflex24@gmail.com 'this is sky'", "https://mail.google.com/mail/u/0/#inbox")
    assert p.url.startswith("https://mail.google.com/mail/?view=cm&fs=1&to=finflex24%40gmail.com&body=this%20is%20sky")
    assert p.then == ['click @"Send"']
    assert "su=Lunch" in plan("email grace@example.com with subject Lunch and saying see you at noon on gmail").url


def test_anything_more_is_left_to_the_model():
    p = plan("open youtube and play the newest video from my subscriptions")
    assert p.url == "https://www.youtube.com" and not p.complete
    assert plan("book a table for four on friday") is None
    np = plan("open notepad")
    assert np.app == "notepad" and np.complete and not np.url
    chrome = plan("open chrome while here")
    assert chrome.app == "chrome" and chrome.complete
    fs = plan("open chrome in full screen")
    assert fs.app == "chrome" and fs.then == ["wait 550", "press f11"] and fs.complete
    assert plan("reply to the email from grace saying yes") is None
    assert plan("search my files for the tax form") is None


def test_docs_installation_configuration_chain():
    p = plan(
        "Open the Docs, go to Installation, then to the next page, Configuration, and tell me the default port.",
        "http://127.0.0.1:8080/index.html",
    )
    assert p.then == ['click @"Docs"', 'click @"Installation"', 'click @"Configuration"'] and not p.complete


def test_search_this_site_uses_the_page_search_box():
    p = plan("search this site for blue widget", "http://127.0.0.1:8080/index.html")
    assert p.then == ['click @"Search"', 'type "blue widget"', "press enter"] and p.complete
    p2 = plan("search this site for blue widget and tell me its price", "http://127.0.0.1:8080/index.html")
    assert p2.then[1] == 'type "blue widget"' and not p2.complete


def test_naming_gmail_counts_but_a_gmail_address_does_not():
    assert plan("send an email to ada@gmail.com saying hi on gmail") is not None
    assert plan("send an email to ada@gmail.com saying hi") is None


def test_normalize_fixes_common_stt_merges():
    from skyhand.live.shortcuts import normalize_spoken

    assert "youtube" in normalize_spoken("open you tube").lower()
    assert "amazon.com" in normalize_spoken("go to amazonlcom").lower()


def test_spoken_domains_and_multi_sentence_requests():
    t = "Hey Sky, open chess dot com. Play against the computer. No sign up."
    p = plan(t)
    assert p is not None and "play/computer" in p.url and p.complete
    shop = "Hey Sky, open Amazon and search for wireless headphones under one hundred dollars"
    p2 = plan(shop)
    assert p2.url == "https://www.amazon.com" and "wireless headphones" in p2.then[1] and not p2.complete
    assert plan("open chess dot com. Play against the computer.").complete
    p3 = plan("Openchest.com and play against the computer. No sign up.")
    assert p3 is not None and "play/computer" in p3.url and p3.complete
