# PyInstaller recipe for the Windows app: one folder with Skyhand.exe (the tray app,
# no console) and skyhand-native-host.exe (the browser helper, stdio). Build with build.ps1.
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).parents[1]
SRC = ROOT / "src"
ICON = str(ROOT / "brand" / "skyhand-clear.ico")  # the hand on transparency (no dark tile)

datas = [(str(SRC / "skyhand" / "desktop" / "web"), "skyhand/desktop/web"),
         (str(ROOT / "extension"), "extension")]  # Settings -> Browser extension sets it up from here
datas += collect_data_files("sounddevice") + collect_data_files("_sounddevice_data")
binaries = collect_dynamic_libs("sherpa_onnx")
hidden = collect_submodules("skyhand") + ["sherpa_onnx", "sounddevice", "PIL.Image", "PIL.BmpImagePlugin", "mss.windows"]

common = dict(pathex=[str(SRC)], binaries=binaries, datas=datas, hiddenimports=hidden,
              excludes=["tkinter", "pytest", "IPython", "matplotlib"])

app = Analysis([str(Path(SPECPATH) / "skyhand_app.py")], **common)
host = Analysis([str(Path(SPECPATH) / "native_host.py")], **common)

app_exe = EXE(PYZ(app.pure), app.scripts, [], exclude_binaries=True, name="Skyhand", icon=ICON,
              console=False, version=str(Path(SPECPATH) / "version.txt"), upx=False)
host_exe = EXE(PYZ(host.pure), host.scripts, [], exclude_binaries=True, name="skyhand-native-host", icon=ICON,
               console=True, upx=False)

COLLECT(app_exe, app.binaries, app.datas, host_exe, host.binaries, host.datas, name="Skyhand", upx=False)
