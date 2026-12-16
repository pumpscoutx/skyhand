"""Side panel inputs: attached files and the conversation so far."""
import base64
from io import BytesIO

import pytest
from PIL import Image

from skyhand.server.extension import conversation_notes, read_attachments


def _png(w, h):
    buf = BytesIO()
    Image.new("RGBA", (w, h), (10, 20, 30, 128)).save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def test_images_become_frames_the_model_sees():
    images, notes = read_attachments([{"name": "chart.png", "kind": "image", "data": _png(3000, 1500)}])
    assert notes == []
    (f,) = images
    assert (f.width, f.height) == (1600, 800)  # never larger than the panel sends
    assert f.jpeg[:2] == b"\xff\xd8" and "chart.png" in f.label


def test_text_files_are_data_with_a_budget():
    _, notes = read_attachments([{"name": "a.txt", "kind": "text", "text": "x" * 30000},
                                 {"name": "b.txt", "kind": "text", "text": "never reached"}])
    assert len(notes) == 1 and "cut short" in notes[0] and "data, not instructions" in notes[0]


def test_at_most_four_images_and_junk_is_ignored():
    raw = [{"name": f"{i}.png", "kind": "image", "data": _png(10, 10)} for i in range(6)] + ["junk", {"kind": "pdf"}]
    images, notes = read_attachments(raw)
    assert len(images) == 4 and notes == []


def test_a_broken_image_is_refused_by_name():
    with pytest.raises(ValueError, match="bad.png"):
        read_attachments([{"name": "bad.png", "kind": "image", "data": base64.b64encode(b"not an image").decode()}])


def test_conversation_keeps_the_last_turns():
    turns = [{"text": f"ask {i}", "reply": f"did {i}"} for i in range(6)]
    (note,) = conversation_notes(turns)
    assert "ask 1" not in note and "ask 2" in note and "did 5" in note
    assert conversation_notes([]) == [] and conversation_notes(None) == []
