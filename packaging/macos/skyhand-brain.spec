# PyInstaller recipe for the brain inside Skyhand.app: one folder with skyhand-brain (the
# brain the Swift app starts) and skyhand-native-host (the browser helper). bundle.sh
# copies it to Skyhand.app/Contents/Resources/brain and signs every binary in it.
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).parents[1]
SRC = ROOT / "src"
HOST = ROOT / "packaging" / "windows" / "native_host.py"  # same entry point on both systems

datas = collect_data_files("sounddevice") + collect_data_files("_sounddevice_data")
binaries = collect_dynamic_libs("sherpa_onnx")
hidden = (collect_submodules("skyhand") + ["sherpa_onnx", "sounddevice", "PIL.Image"]
          + [m for p in ("Quartz", "AppKit", "ApplicationServices", "ScreenCaptureKit", "AVFoundation", "CoreMedia",
                         "CoreAudio", "CoreText", "Foundation", "objc") for m in collect_submodules(p)])
target = "arm64" if __import__("platform").machine() == "arm64" else None

common = dict(pathex=[str(SRC)], binaries=binaries, datas=datas, hiddenimports=hidden,
              excludes=["tkinter", "pytest", "IPython", "matplotlib"])
brain = Analysis([str(Path(SPECPATH) / "brain.py")], **common)
host = Analysis([str(HOST)], **common)

brain_exe = EXE(PYZ(brain.pure), brain.scripts, [], exclude_binaries=True, name="skyhand-brain", console=True,
                upx=False, target_arch=target, codesign_identity=None)
host_exe = EXE(PYZ(host.pure), host.scripts, [], exclude_binaries=True, name="skyhand-native-host", console=True,
               upx=False, target_arch=target, codesign_identity=None)
COLLECT(brain_exe, brain.binaries, brain.datas, host_exe, host.binaries, host.datas, name="brain", upx=False)
