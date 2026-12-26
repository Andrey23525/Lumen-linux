#!/usr/bin/env bash
# Build a Linux AppImage from the Rust/egui desktop client.
#
# Requires: cargo, and appimagetool on PATH.
# Output: dist/Lumen-<version>-<arch>.AppImage
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
# shellcheck source=linux/packaging/common.sh
. linux/packaging/common.sh

command -v appimagetool >/dev/null 2>&1 || {
    echo "[appimage] appimagetool not found on PATH" >&2
    exit 1
}

APP_NAME="Lumen"
APP_ID="org.lumen.Lumen"
ARCH="$(lumen_arch)"
VERSION="$(lumen_version)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
DIST_DIR="$ROOT/dist"
APP_DIR="$WORK/$APP_NAME.AppDir"

echo "[appimage] building Lumen $VERSION for $ARCH"
build_lumen_binary
stage_lumen_root "$APP_DIR"

cat > "$APP_DIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/bin/lumen" "$@"
EOF
chmod +x "$APP_DIR/AppRun"

install -Dm644 linux/lumen.desktop "$APP_DIR/$APP_ID.desktop"
install -Dm644 windows/assets/Lumen.png "$APP_DIR/lumen.png"
install -Dm644 windows/assets/Lumen.png "$APP_DIR/.DirIcon"

mkdir -p "$DIST_DIR"
OUTPUT="$DIST_DIR/$APP_NAME-$VERSION-$ARCH.AppImage"
echo "[appimage] writing $OUTPUT"
appimagetool "$APP_DIR" "$OUTPUT"
echo "[appimage] done: $OUTPUT"
