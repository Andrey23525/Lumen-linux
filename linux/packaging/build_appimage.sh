#!/usr/bin/env bash
# Build a Linux AppImage from the shared desktop client.
#
# Requires: python3, the Linux requirements, and appimagetool on PATH
# (https://github.com/AppImage/appimagetool).
#
# The AppImage wraps the shared client code in ../windows; nothing is copied
# into linux/ permanently.
set -euo pipefail

cd "$(dirname "$0")/.."   # repo root
LINUX_DIR="linux"
SHARED_DIR="windows"

APP_NAME="Lumen"
APP_ID="org.lumen.Lumen"
VERSION="${LUMEN_VERSION:-2.1.4}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

APP_DIR="$WORK/$APP_NAME.AppDir"
mkdir -p "$APP_DIR/usr/bin" "$APP_DIR/usr/lib"

echo "[appimage] installing Python dependencies"
python3 -m pip install --target "$APP_DIR/usr/lib" -r "$LINUX_DIR/requirements.txt"

echo "[appimage] copying shared client"
cp -r "$SHARED_DIR/xray_fluent" "$APP_DIR/usr/lib/"
cp "$LINUX_DIR/run_qml.py" "$APP_DIR/usr/lib/run_qml.py"

cat > "$APP_DIR/usr/bin/lumen" <<'PY'
#!/usr/bin/env python3
import sys
sys.path.insert(0, "/usr/lib")
from run_qml import main
raise SystemExit(int(main()))
PY
chmod +x "$APP_DIR/usr/bin/lumen"

cat > "$APP_DIR/AppRun" <<'SH'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
export PYTHONPATH="$HERE/usr/lib${PYTHONPATH:+:$PYTHONPATH}"
exec python3 "$HERE/usr/bin/lumen" "$@"
SH
chmod +x "$APP_DIR/AppRun"

cp "$LINUX_DIR/lumen.desktop" "$APP_DIR/$APP_ID.desktop"
cp "$SHARED_DIR/assets/Lumen.png" "$APP_DIR/lumen.png"

echo "[appimage] building $APP_NAME-$VERSION-x86_64.AppImage"
appimagetool "$APP_DIR" "$APP_NAME-$VERSION-x86_64.AppImage"
echo "[appimage] done: $APP_NAME-$VERSION-x86_64.AppImage"
