from skyhand.live import board


def sq(name, x):
    return {"title": name, "role": "AXButton", "x": x, "y": 0, "w": 56, "h": 56}


def chess_els():
    els = [sq(f"{f}2 white pawn", i * 56) for i, f in enumerate("abcdefgh")]
    els += [sq(f"{f}7 black pawn", i * 56) for i, f in enumerate("abcdefgh")]
    els += [sq(f"{f}4 empty", i * 56) for i, f in enumerate("abcdefgh")]
    return els


def test_a_board_is_read_from_its_square_names():
    b = board.read_board(chess_els())
    assert b["e2"] == "white pawn" and b["e4"] == "empty"
    assert "white pawn: a2 b2 c2 d2 e2 f2 g2 h2" in board.render(b)


def test_a_move_that_did_not_happen_is_seen():
    before = board.read_board(chess_els())
    assert not board.changed(before, dict(before), board.cells_of(['click @"e2 white pawn"', 'click @"e4 empty"']))
    after = {**before, "e2": "empty", "e4": "white pawn"}
    assert board.changed(before, after, ["e2", "e4"])


def test_a_sheet_of_plain_cells_is_not_a_board():
    assert board.read_board([sq(f"A{i}", 0) for i in range(1, 30)]) is None
