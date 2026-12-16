# Builds the Windows app (build\windows\dist\Skyhand) and, if Inno Setup is installed, the installer
# (dist\SkyhandSetup-<version>.exe). Run from anywhere: powershell -File packaging\windows\build.ps1
# Needs Python 3.13 (py -3.13). Uses its own virtual environment under build\windows\venv.
$ErrorActionPreference = "Stop"
$root = Resolve-Path "$PSScriptRoot\..\.."
$work = Join-Path $root "build\windows"
New-Item -ItemType Directory -Force $work | Out-Null
$venv = Join-Path $work "venv"
if (-not (Test-Path "$venv\Scripts\python.exe")) { py -3.13 -m venv $venv }
$py = "$venv\Scripts\python.exe"
& $py -m pip install --quiet --upgrade pip
& $py -m pip install --quiet "$root[voice]" pyinstaller
& $py -m PyInstaller --noconfirm --clean --distpath "$work\dist" --workpath "$work\tmp" "$PSScriptRoot\skyhand.spec"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
Write-Host "App: $work\dist\Skyhand\Skyhand.exe"
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") |
  Where-Object { Test-Path $_ } | Select-Object -First 1
if ($iscc) {
  & $iscc "$PSScriptRoot\installer.iss"
  if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }
  Write-Host "Installer: $root\dist"
} else {
  Write-Host "Inno Setup not found: skipped the installer (winget install JRSoftware.InnoSetup)."
}
