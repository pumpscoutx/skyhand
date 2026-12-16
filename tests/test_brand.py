"""The Skyhand logo ships with every surface."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_extension_icons_exist():
    m = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
    paths = set(m["icons"].values()) | set(m["action"]["default_icon"].values())
    for p in paths:
        assert (ROOT / "extension" / p).is_file(), p


def test_desktop_and_mac_icons_exist():
    assert (ROOT / "src" / "skyhand" / "desktop" / "web" / "skyhand.ico").is_file()
    assert (ROOT / "src" / "skyhand" / "desktop" / "web" / "mark.png").is_file()
    assert (ROOT / "app" / "Resources" / "AppIcon.icns").is_file()
