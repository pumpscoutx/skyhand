from skyhand.live import routines


def test_only_the_named_lines_that_worked_are_kept(tmp_path, monkeypatch):
    monkeypatch.setenv("SKYHAND_ROUTINES", str(tmp_path / "r.json"))
    acted = ['click @"From" -> click 390 100 (ok)', 'type "Lisbon" -> type "Lisbon" (ok)', 'click 412 300 -> ok',
             'wait 300 -> wait 300 (ok, 0.3 s)', 'click @"To" -> error: not found', 'click @"To" -> click 500 100 (ok)',
             'type "London" -> ok', 'press enter -> ok']
    assert routines.worked(acted, "a flight from Lisbon to London") == ['click @"From"', 'type "Lisbon"', 'click @"To"', 'type "London"', "press enter"]
    assert routines.learn("flights.example", "find the cheapest nonstop flight from Lisbon to London on March 12", acted)


def test_a_request_of_the_same_kind_on_the_same_site_gets_the_way_back(tmp_path, monkeypatch):
    monkeypatch.setenv("SKYHAND_ROUTINES", str(tmp_path / "r.json"))
    acted = ['click @"From" -> ok', 'type "Lisbon" -> ok', 'click @"To" -> ok', 'type "London" -> ok']
    routines.learn("flights.example", "find the cheapest nonstop flight from Lisbon to London on March 12", acted)
    r = routines.recall("flights.example", "find the cheapest nonstop flight from Lisbon to Porto on May 3")
    assert r is not None and r.lines[1] == 'type "Lisbon"' and "values" in routines.as_note(r)
    assert routines.recall("other.example", "find the cheapest nonstop flight from Lisbon to Porto") is None
    assert routines.recall("flights.example", "what is the weather tomorrow in Porto") is None


def test_requests_with_consequences_are_never_kept(tmp_path, monkeypatch):
    monkeypatch.setenv("SKYHAND_ROUTINES", str(tmp_path / "r.json"))
    acted = ['click @"Compose" -> ok', 'type "hi" -> ok', 'click @"Send" -> ok']
    assert not routines.learn("mail.example", "send an email to Sam saying hi", acted)
    assert routines.recall("mail.example", "send an email to Sam saying hi") is None


def test_the_shorter_way_is_kept(tmp_path, monkeypatch):
    monkeypatch.setenv("SKYHAND_ROUTINES", str(tmp_path / "r.json"))
    ask = "open the top story and tell me its headline"
    routines.learn("news.example", ask, ['click @"Top story" -> ok', 'read -> ok', 'note "headline" -> ok'])
    routines.learn("news.example", ask, ['click @"Lead article" -> ok', 'note "headline" -> ok'])
    assert routines.recall("news.example", ask).lines == ('click @"Lead article"', 'note "headline"')
    routines.learn("news.example", ask, ['click @"Menu" -> ok', 'click @"Lead article" -> ok', 'note "headline" -> ok'])
    assert routines.recall("news.example", ask).lines == ('click @"Lead article"', 'note "headline"')


def test_what_was_typed_from_a_page_is_left_as_a_gap():
    acted = ['click @"Notes" -> ok', 'type "Set Me Free £17.46" -> ok', 'press enter -> ok',
             'type "Total: £49.38" -> ok', 'click @"Search" -> ok', 'type "Grace Hopper" -> ok']
    got = routines.worked(acted, "make an invoice of the cheapest books, then search for Grace Hopper")
    assert got == ['click @"Notes"', 'type "<from the page>"', "press enter", 'type "<from the page>"',
                   'click @"Search"', 'type "Grace Hopper"']


def test_a_played_game_is_kept_as_how_to_play_not_as_its_moves(tmp_path, monkeypatch):
    f = tmp_path / "r.json"
    monkeypatch.setenv("SKYHAND_ROUTINES", str(f))
    ask = "Play this board game as White until it is over"
    old = '[{"site": "games.example", "request": "%s", "lines": ["move e2-e4", "move g1-f3"], "secs": 1}]' % ask
    f.write_text(old, encoding="utf-8")
    assert routines.recall("games.example", ask) is None  # kept by an earlier version: those moves were that game's
    assert routines.learn("games.example", ask, ["move e2-e4 -> (ok)", "move g1-f3 -> (ok)"], 20)
    r = routines.recall("games.example", ask)
    assert r.lines == ("play best until over",) and routines.adapt(r, ask) == ["play best until over"]
    assert not routines.learn("games.example", "Set up and play the puzzle on this page", ['click @"New" -> ok', "move e2-e4 -> (ok)"])
