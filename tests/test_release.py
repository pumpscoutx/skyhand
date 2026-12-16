"""Every download carries the same version number."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_one_version_everywhere():
    import skyhand

    py = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(), re.M).group(1)
    plist = (ROOT / "app/Resources/Skyhand-Info.plist").read_text()
    mac = re.search(r"<key>CFBundleShortVersionString</key>\s*<string>([^<]+)</string>", plist).group(1)
    ext = json.loads((ROOT / "extension/manifest.json").read_text())["version"]
    iss = re.search(r'#define AppVersion "([^"]+)"', (ROOT / "packaging/windows/installer.iss").read_text()).group(1)
    win = re.search(r"StringStruct\('ProductVersion', '([^']+)'\)", (ROOT / "packaging/windows/version.txt").read_text()).group(1)
    assert {py, mac, ext, iss, win, skyhand.__version__} == {py}


def test_mac_bundle_ships_the_brain_and_a_disk_image():
    sh = (ROOT / "app/scripts/bundle.sh").read_text()
    assert "build-brain.sh" in sh and "Contents/Resources/brain" in sh and "hdiutil create" in sh
    assert (ROOT / "app/Resources/Brain.entitlements").exists()
    swift = (ROOT / "app/Sources/SkyhandCore/BrainLaunch.swift").read_text()
    assert "/Contents/Resources/brain/skyhand-brain" in swift and '"claude-plan"' in swift and '"chatgpt-plan"' in swift


def test_the_extension_and_the_app_share_one_settings_screen():
    a = (ROOT / "extension/ui/models.js").read_text(encoding="utf-8")
    b = (ROOT / "src/skyhand/desktop/web/models.js").read_text(encoding="utf-8")
    assert a == b and "models.plan.connect" in a
