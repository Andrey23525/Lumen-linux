#!/usr/bin/env bash
# Build a .deb package from the Rust/egui desktop client.
#
# Requires: cargo and dpkg-deb.
# Output: dist/lumen_<version>_<arch>.deb
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
# shellcheck source=linux/packaging/common.sh
. linux/packaging/common.sh

if ! command -v dpkg-deb >/dev/null 2>&1; then
    for tool in ar tar gzip; do
        command -v "$tool" >/dev/null 2>&1 || {
            echo "[deb] need dpkg-deb or ar/tar/gzip" >&2
            exit 1
        }
    done
fi

ARCH="$(lumen_arch)"
VERSION="$(lumen_version)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
DIST_DIR="$ROOT/dist"
PKG_DIR="$WORK/lumen_${VERSION}_${ARCH}"

echo "[deb] building Lumen $VERSION for $ARCH"
build_lumen_binary
stage_lumen_root "$PKG_DIR"
mkdir -p "$PKG_DIR/DEBIAN"
INSTALLED_SIZE="$(du -sk "$PKG_DIR/usr" | awk '{print $1}')"
cat > "$PKG_DIR/DEBIAN/control" <<EOF
Package: lumen
Version: $VERSION
Section: net
Priority: optional
Architecture: $ARCH
Installed-Size: $INSTALLED_SIZE
Maintainer: Lumen contributors
Depends: libc6, libgcc-s1, libglib2.0-0 | libglib2.0-0t64, libgobject-2.0-0 | libgobject-2.0-0t64, libffi8, libpcre2-8-0
Description: VPN, proxy and anti-censorship client
 Lumen is a cross-platform VPN and proxy client built on sing-box and Xray.
EOF

mkdir -p "$DIST_DIR"
OUTPUT="$DIST_DIR/lumen_${VERSION}_${ARCH}.deb"
echo "[deb] writing $OUTPUT"
if command -v dpkg-deb >/dev/null 2>&1; then
    dpkg-deb --build --root-owner-group "$PKG_DIR" "$OUTPUT"
else
    # Minimal Debian package writer for systems without dpkg-deb.
    mkdir -p "$WORK/deb"
    printf '2.0\n' > "$WORK/deb/debian-binary"
    tar -C "$PKG_DIR/DEBIAN" -czf "$WORK/deb/control.tar.gz" ./control
    tar -C "$PKG_DIR" --exclude=./DEBIAN -czf "$WORK/deb/data.tar.gz" .
    rm -f "$OUTPUT"
    (cd "$WORK/deb" && ar r "$OUTPUT" debian-binary control.tar.gz data.tar.gz >/dev/null)
fi
echo "[deb] done: $OUTPUT"
