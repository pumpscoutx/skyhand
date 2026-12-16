#!/bin/sh
# Builds the brain for Skyhand.app (build/macos/dist/brain) with Python 3.13 and PyInstaller,
# in its own virtual environment under build/macos/venv. app/scripts/bundle.sh runs this.
set -eu
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$ROOT/build/macos"
PY="${SKYHAND_PYTHON:-python3.13}"
mkdir -p "$WORK"
[ -x "$WORK/venv/bin/python" ] || "$PY" -m venv "$WORK/venv"
"$WORK/venv/bin/python" -m pip install --quiet --upgrade pip
"$WORK/venv/bin/python" -m pip install --quiet "$ROOT[voice]" pyinstaller
"$WORK/venv/bin/python" -m PyInstaller --noconfirm --clean --distpath "$WORK/dist" --workpath "$WORK/tmp" \
  "$ROOT/packaging/macos/skyhand-brain.spec"
echo "brain: $WORK/dist/brain/skyhand-brain"
