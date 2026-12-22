"""The extension shipped inside the app: set up once, refreshed with each app update."""
from __future__ import annotations

import json

from skyhand.desktop import extension_setup as ext


def make(folder, version):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "manifest.json").write_text(json.dumps({"version": version}))
    (folder / "STORE.md").write_text("store notes")
    return folder


def test_set_up_copies_the_extension_and_an_app_update_refreshes_it(tmp_path):
    src, dst = make(tmp_path / "app" / "extension", "0.3.0"), tmp_path / "home" / "extension"
    assert ext.sync(src=src, dst=dst) is None  # never set up: nothing is created behind your back
    assert ext.sync(create=True, src=src, dst=dst) == dst and ext.version(dst) == "0.3.0"
    assert not (dst / "STORE.md").exists()
    make(src, "0.3.1")  # the app was updated
    ext.sync(src=src, dst=dst)
    assert ext.version(dst) == "0.3.1"


def test_the_bundled_extension_is_found_in_a_source_checkout():
    assert ext.bundled() is not None and ext.version(ext.bundled())


def test_a_new_build_with_the_same_version_still_updates_the_folder(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir()
    (src / "manifest.json").write_text('{"version": "1.0"}')
    (src / "background.js").write_text("old")
    ext.sync(create=True, src=src, dst=dst)
    (src / "background.js").write_text("new")
    ext.sync(src=src, dst=dst)
    assert (dst / "background.js").read_text() == "new"
