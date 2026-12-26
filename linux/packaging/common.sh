# Shared helpers for the Rust desktop client's Linux packages.
# Source from the repository root after `cd "$(dirname "$0")/../.."`.
set -euo pipefail

lumen_version() {
    if [ -n "${LUMEN_VERSION:-}" ]; then
        printf '%s\n' "$LUMEN_VERSION"
        return
    fi
    awk '
        /^\[workspace\.package\]/ { in_package = 1; next }
        in_package && /^version[[:space:]]*=/ {
            value = $3
            gsub(/["'\'' ]/, "", value)
            print value
            exit
        }
    ' Cargo.toml
}

lumen_arch() {
    case "$(uname -m)" in
        x86_64|amd64) printf 'amd64\n' ;;
        aarch64|arm64) printf 'arm64\n' ;;
        armv7l) printf 'armhf\n' ;;
        *) uname -m ;;
    esac
}

build_lumen_binary() {
    cargo build --locked --release -p lumen-ui --bin Lumen
}

# Populate an installed application root (`usr/...`) with the Rust binary and
# the resources Lumen resolves relative to its executable.
stage_lumen_root() {
    local root="$1"
    mkdir -p "$root/usr/lib/lumen" "$root/usr/bin" \
        "$root/usr/share/applications" "$root/usr/share/icons/hicolor/256x256/apps"
    install -Dm755 target/release/Lumen "$root/usr/lib/lumen/Lumen"
    ln -sfn ../lib/lumen/Lumen "$root/usr/bin/lumen"
    if [ -d windows/assets ]; then
        cp -a windows/assets "$root/usr/lib/lumen/assets"
    fi
    if [ -d windows/data ]; then
        cp -a windows/data "$root/usr/lib/lumen/data"
    fi
    if [ -d windows/core ]; then
        cp -a windows/core "$root/usr/lib/lumen/core"
        find "$root/usr/lib/lumen/core" -type f -name '*.bak' -delete
    fi
    install -Dm644 linux/lumen.desktop \
        "$root/usr/share/applications/org.lumen.Lumen.desktop"
    install -Dm644 windows/assets/Lumen.png \
        "$root/usr/share/icons/hicolor/256x256/apps/lumen.png"
}
