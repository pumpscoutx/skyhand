"""A board that is only drawn is found in the picture, its pieces learned from the first position, and a game followed."""
import asyncio
import types

import pytest
from PIL import Image, ImageChops, ImageDraw

from skyhand.live import seen_board as sb
from skyhand.live.agent import LiveAgent
from skyhand.solvers import chess
from skyhand.types import Frame

SHAPE = {"king": "cross", "queen": "star", "rook": "box", "bishop": "tall", "knight": "wedge", "pawn": "dot"}


def draw(cells, side=60, at=(210, 75), flipped=False, light=(236, 220, 190), dark=(120, 150, 90), marked=()):
    img = Image.new("RGB", (960, 640), (30, 32, 36))
    d = ImageDraw.Draw(img)
    for i in range(12):
        d.text((740, 60 + 30 * i), f"{i}. a line of words beside it", fill=(200, 200, 200))
    for sq, what in cells.items():
        c, r = ord(sq[0]) - 97, 8 - int(sq[1])
        ground = light if (c + r) % 2 == 0 else dark
        if sq in marked:
            ground = tuple((g + h) // 2 for g, h in zip(ground, (240, 220, 40)))
        if flipped:
            c, r = 7 - c, 7 - r
        x, y, s = at[0] + c * side, at[1] + r * side, side
        d.rectangle((x, y, x + s - 1, y + s - 1), fill=ground)
        if what == "empty":
            continue
        colour, kind = what.split()
        kw = {"fill": (250, 250, 250) if colour == "white" else (40, 40, 40), "outline": (0, 0, 0), "width": 2}
        at_ = lambda *p: [(x + a * s, y + b * s) for a, b in p]
        match SHAPE[kind]:
            case "cross":
                d.rectangle(at_((.4, .1), (.6, .9)), **kw), d.rectangle(at_((.2, .3), (.8, .5)), **kw)
            case "star":
                d.polygon(at_((.1, .2), (.35, .5), (.5, .1), (.65, .5), (.9, .2), (.8, .9), (.2, .9)), **kw)
            case "box":
                d.rectangle(at_((.22, .2), (.78, .88)), **kw)
            case "tall":
                d.ellipse(at_((.33, .1), (.67, .9)), **kw)
            case "wedge":
                d.polygon(at_((.2, .9), (.3, .15), (.85, .5), (.7, .9)), **kw)
            case _:
                d.ellipse(at_((.33, .4), (.67, .85)), **kw)
    return img


@pytest.mark.parametrize("flipped", [False, True])
@pytest.mark.parametrize("side,at", [(60, (210, 75)), (37, (400, 200)), (76, (8, 20))])
def test_the_board_is_found_and_the_side_known(flipped, side, at):
    img = draw(chess.FIRST, side, at, flipped)
    box = sb.find_board(img)
    assert box and all(abs(a - b) <= 1.5 for a, b in zip(box, (*at, side)))
    seen, opening = sb.begin(img, box, chess.FIRST, [chess.after(chess.FIRST, "e2e4")])
    assert seen.flipped is flipped and opening == -1


def test_no_board_no_guess():
    img = Image.new("RGB", (960, 640), (240, 240, 240))
    d = ImageDraw.Draw(img)
    for i in range(20):  # a table of even rows
        d.rectangle((100, 30 * i, 800, 30 * i + 15), fill=(200, 210, 230))
    assert sb.find_board(img) is None


def test_a_game_under_way_is_not_taken_for_a_new_one():
    cells = chess.FIRST
    for m in ("e2e4", "e7e5", "g1f3"):
        cells = chess.after(cells, m)
    img = draw(cells)
    assert sb.begin(img, sb.find_board(img), chess.FIRST, []) is None


def test_a_move_is_told_apart_from_the_others_on_marked_squares():
    img = draw(chess.FIRST)
    seen, _ = sb.begin(img, sb.find_board(img), chess.FIRST, [])
    options = [chess.after(chess.FIRST, m) for m in ("e2e4", "e2e3", "d2d4", "g1f3", "b1c3")]
    for i, o in enumerate(options):
        got, _worst, ahead = seen.which(seen.cells(draw(o, marked=("e2", "e4", "g1", "f3"))), [dict(chess.FIRST), *options])
        assert got == i + 1 and ahead > 3


def test_special_moves_change_every_square_they_should():
    c = {**{s: "empty" for s in chess.FIRST}, "e1": "white king", "h1": "white rook", "d5": "white pawn", "e5": "black pawn", "a7": "white pawn"}
    assert chess.after(c, "e1g1")["f1"] == "white rook" and chess.after(c, "e1g1")["h1"] == "empty"
    assert chess.after(c, "d5e6")["e5"] == "empty"
    assert chess.after(c, "a7a8q")["a8"] == "white queen"


def test_the_drawn_game_is_played_to_its_end(monkeypatch):
    """The other side answers one look later; its king is caught on the fourth move."""
    line = ["e2e4", "e7e5", "d1h5", "b8c6", "f1c4", "g8f6", "h5f7"]
    state, clicked = [dict(chess.FIRST)], []

    async def allowed(played, data_dir=None):
        return [] if played == line else ([line[len(played)]] if played == line[:len(played)] and len(played) % 2 else ["e2e4", "d2d4", "g1f3"])

    async def best(played, data_dir=None):
        return line[len(played)]

    monkeypatch.setattr(chess, "allowed", allowed)
    monkeypatch.setattr(chess, "best", best)
    due = []

    def grab(part=None):
        if due and (due.append(1) or len(due) > 4):
            due.clear()
            state[0] = chess.after(state[0], line[2 * (len(clicked) // 2) - 1])
        img = draw(state[0])
        return (img, 0, 0) if part is None else (img.crop((part[0], part[1], part[0] + part[2], part[1] + part[3])), part[0], part[1])

    async def act(lines):
        for l in lines:
            clicked.append(tuple(map(int, l.split()[1:])))
        n = len(clicked) // 2
        state[0] = chess.after(state[0], line[2 * n - 2])
        if 2 * n - 1 < len(line):
            due.append(1)
        return [f"{l} (ok)" for l in lines]

    a = LiveAgent.__new__(LiveAgent)
    a.may_act = a.driving = True
    a.acted = []
    a.s = types.SimpleNamespace(live_act=act, screen_part=grab, clock=types.SimpleNamespace(now=lambda: 0.0),
                                ring=types.SimpleNamespace(newest=lambda: Frame(b"", 960, 640, 0.0)))
    got = asyncio.run(a._play_seen(True))
    assert got["ok"] and got["stopped"].startswith("the game is over") and len(a.acted) == 4
    assert all(abs(a - b) <= 2 for got, want in zip(clicked, ((480, 465), (480, 345))) for a, b in zip(got, want))


def test_a_game_against_a_person_is_not_played():
    async def decide(_q, images=None):
        return [types.SimpleNamespace(probability=0.95)]

    a = LiveAgent.__new__(LiveAgent)
    a.may_act = a.driving = True
    a.decider = types.SimpleNamespace(decide=decide)
    a.s = types.SimpleNamespace(ring=types.SimpleNamespace(newest=lambda: Frame(b"", 960, 640, 0.0)))
    got = asyncio.run(a._play_best(True))
    assert not got["ok"] and "cheating" in got["error"]


def test_what_lies_under_the_pill_is_no_evidence():
    """A dark bar over three squares of the far row: the move seen elsewhere is still told, one under it is not guessed."""
    img = draw(chess.FIRST)
    seen, _ = sb.begin(img, sb.find_board(img), chess.FIRST, [])
    bar = (520, 70, 700, 130)
    seen.hidden = seen.under([bar])
    assert seen.hidden == {"f8", "g8", "h8"}
    options = [dict(chess.FIRST), *(chess.after(chess.FIRST, m) for m in ("e7e5", "g8f6", "d7d5"))]
    for want in (0, 1, 2, 3):
        now = draw(options[want])
        ImageDraw.Draw(now).rectangle(bar, fill=(15, 15, 15))
        got, _worst, ahead = seen.which(seen.cells(now), options)
        assert got == want and ahead > 3


def test_a_position_the_board_speaks_against_is_noticed():
    """The other side castles, but castling isn't among the options: the nearest option is not believed."""
    cells = chess.FIRST
    for m in ("e2e4", "e7e5", "g1f3", "g8f6", "f1c4", "f8c5"):
        cells = chess.after(cells, m)
    img = draw(chess.FIRST)
    seen, _ = sb.begin(img, sb.find_board(img), chess.FIRST, [])
    castled = chess.after(cells, "e8g8")
    others = [cells, *(chess.after(cells, m) for m in ("d7d6", "b8c6", "h8f8", "e8e7"))]
    assert seen.which(seen.cells(draw(castled)), others)[1] > sb.AGAINST
    got, against, ahead = seen.which(seen.cells(draw(castled)), [*others, castled])
    assert got == len(others) and against < sb.AGAINST and ahead > 3


def test_a_piece_on_its_way_is_not_taken_to_be_under_the_pill(monkeypatch):
    """The knight has left b8 and is still sliding to a6, while the pill lies over c6: it is not believed to be there."""
    line, looks, clicked = ["e2e4", "b8a6", "d2d4"], [0], []

    async def allowed(played, data_dir=None):
        return {0: ["e2e4", "d2d4"], 1: ["b8c6", "b8a6", "e7e5"], 2: ["d2d4"], 3: []}[len(played)]

    async def best(played, data_dir=None):
        assert played == line[:len(played)], f"the game was misread: {played}"
        return line[len(played)]

    monkeypatch.setattr(chess, "allowed", allowed)
    monkeypatch.setattr(chess, "best", best)
    pill = (330, 195, 390, 255)  # over c6

    def grab(part=None, clear=False):
        n = len(clicked) // 2
        cells = dict(chess.FIRST)
        if n:
            cells = chess.after(cells, "e2e4")
            looks[0] += 1
            if looks[0] > 3:
                cells = chess.after(cells, "b8a6") if looks[0] > 14 or n > 1 else {**cells, "b8": "empty"}
        if n > 1:
            cells = chess.after(cells, "d2d4")
        img = draw(cells)
        if not clear:
            ImageDraw.Draw(img).rectangle(pill, fill=(15, 15, 15))
        return (img, 0, 0) if part is None else (img.crop((part[0], part[1], part[0] + part[2], part[1] + part[3])), part[0], part[1])

    async def act(lines):
        clicked.extend(lines)
        return [f"{l} (ok)" for l in lines]

    a = LiveAgent.__new__(LiveAgent)
    a.may_act = a.driving = True
    a.acted = []
    a.s = types.SimpleNamespace(live_act=act, screen_part=grab, own_cover=lambda: [pill], clock=types.SimpleNamespace(now=lambda: 0.0),
                                ring=types.SimpleNamespace(newest=lambda: Frame(b"", 960, 640, 0.0)))
    got = asyncio.run(a._play_seen(True))
    assert got["ok"] and len(a.acted) == 2


def test_a_board_of_bevelled_stone_is_read_like_a_plain_one():
    """Its empty squares are drawn with a rim, a lighter middle and cracks: they are still empty."""
    def carve(cells, marked=()):
        img = draw({sq: "empty" for sq in cells}, marked=marked)
        d = ImageDraw.Draw(img)
        for n, sq in enumerate(cells):
            c, r = ord(sq[0]) - 97, 8 - int(sq[1])
            x, y = 210 + 60 * c, 75 + 60 * r
            a = img.getpixel((x + 30, y + 30))
            d.rectangle((x + 8, y + 8, x + 51, y + 51), fill=tuple(max(0, v - 26) for v in a))
            if n % 5 == 0:
                d.line((x + 12, y + 14, x + 44, y + 40), fill=tuple(max(0, v - 50) for v in a))
        plain, pieces = draw({sq: "empty" for sq in cells}, marked=marked), draw(cells, marked=marked)
        over = Image.eval(ImageChops.difference(plain, pieces).convert("L"), lambda v: 255 if v else 0)
        img.paste(pieces, (0, 0), over)
        return img

    img = carve(chess.FIRST)
    seen, opening = sb.begin(img, sb.find_board(img), chess.FIRST, [])
    assert opening == -1 and not seen.flipped
    options = [dict(chess.FIRST), *(chess.after(chess.FIRST, m) for m in ("e2e4", "e2e3", "g1f3"))]
    for want, o in enumerate(options):
        got, against, ahead = seen.which(seen.cells(carve(o, marked=("e2", "e4"))), options)
        assert got == want and ahead > 3 and against < sb.AGAINST


def test_a_game_that_was_interrupted_is_taken_up_again(monkeypatch):
    """Two moves were made on the board since; a board showing another game is not mistaken for it."""
    follow = {(): ["e2e4", "d2d4"], ("e2e4",): ["e7e5", "c7c5"], ("e2e4", "e7e5"): ["g1f3", "f1c4"],
              ("e2e4", "e7e5", "g1f3"): ["b8c6", "g8f6"], ("e2e4", "e7e5", "f1c4"): ["g8f6"]}

    async def allowed(played, data_dir=None):
        return follow.get(tuple(played), [])

    monkeypatch.setattr(chess, "allowed", allowed)

    def after(*moves):
        cells = chess.FIRST
        for m in moves:
            cells = chess.after(cells, m)
        return cells

    img = draw(chess.FIRST)
    box = sb.find_board(img)
    seen, _ = sb.begin(img, box, chess.FIRST, [])
    a = LiveAgent.__new__(LiveAgent)
    a._seen_game = {"board": seen, "at": box, "played": ["e2e4", "e7e5"], "cells": after("e2e4", "e7e5")}
    again = lambda cells: asyncio.run(a._game_again(draw(cells), 0, 0, box, chess, None))
    assert again(after("e2e4", "e7e5"))[1] == ["e2e4", "e7e5"]
    assert again(after("e2e4", "e7e5", "g1f3", "g8f6"))[1] == ["e2e4", "e7e5", "g1f3", "g8f6"]
    assert again(after("d2d4", "d7d5", "c2c4")) is None


@pytest.mark.parametrize("last", [True, False])
def test_what_comes_up_over_the_board_is_never_clicked(monkeypatch, last):
    """A result slides over the board before the winning move was seen on it: the game is won, and nothing more is
    clicked. In the middle of a game Skyhand stops and says so."""
    clicked = []

    async def allowed(played, data_dir=None):
        return ["e2e4", "d2d4"] if not played else [] if last else ["e7e5", "c7c5"]

    async def best(played, data_dir=None):
        return "e2e4"

    monkeypatch.setattr(chess, "allowed", allowed)
    monkeypatch.setattr(chess, "best", best)

    def grab(part=None):
        img = draw(chess.FIRST)
        if clicked:
            ImageDraw.Draw(img).rectangle((290, 200, 610, 440), fill=(35, 34, 32))
            ImageDraw.Draw(img).rectangle((320, 330, 580, 380), fill=(110, 170, 70))
        return (img, 0, 0) if part is None else (img.crop((part[0], part[1], part[0] + part[2], part[1] + part[3])), part[0], part[1])

    async def act(lines):
        clicked.extend(lines)
        return [f"{l} (ok)" for l in lines]

    a = LiveAgent.__new__(LiveAgent)
    a.may_act = a.driving = True
    a.acted = []
    a.s = types.SimpleNamespace(live_act=act, screen_part=grab, clock=types.SimpleNamespace(now=lambda: 0.0),
                                ring=types.SimpleNamespace(newest=lambda: Frame(b"", 960, 640, 0.0)))
    got = asyncio.run(a._play_seen(True))
    assert len(clicked) == 2 and got["ok"] is last
    assert got["stopped"].startswith("the game is over" if last else "something came up over the board")
