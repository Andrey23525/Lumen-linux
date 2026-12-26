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

command -v dpkg-deb >/dev/null 2>&1 || {
    echo "[deb] dpkg-deb not found" >&2
    exit 1
}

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
Depends: libc6, libgcc-s1, libstdc++6
Description: VPN, proxy and anti-censorship client
 Lumen is a cross-platform VPN and proxy client built on sing-box and Xray.
EOF

mkdir -p "$DIST_DIR"
OUTPUT="$DIST_DIR/lumen_${VERSION}_${ARCH}.deb"
echo "[deb] writing $OUTPUT"
dpkg-deb --build --root-owner-group "$PKG_DIR" "$OUTPUT"
echo "[deb] done: $OUTPUT"
