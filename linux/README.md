# Lumen for Linux

Linux support for [Lumen](https://github.com/krambovic/Lumen) — the VPN, proxy
and anti-censorship client.

## Status

The Linux client is built from the Rust/egui workspace in the repository root
(`cargo run --release -p lumen-ui --bin Lumen`). It supports:

- **Launch** the desktop UI.
- **Connect** through the **local SOCKS/HTTP proxy** (mixed inbound).
- **TUN (VPN) mode** via sing-box, requiring root or `CAP_NET_ADMIN`; the app
  offers a `pkexec`/`sudo` relaunch. Temporary `iptables`/`ip6tables`
  exceptions keep UFW/firewalld default-deny policies from dropping replies
  injected into the TUN interface.
- **System proxy** for **GNOME** (`gsettings`) and **KDE/Plasma**
  (`kioslaverc`), with automatic restore on disconnect.
- **Core updates** for the native `linux-amd64` sing-box and Xray builds.
- **XDG data dirs**, Linux machine-id based subscription HWID, and XDG autostart.
- **Tray and close-to-tray** — StatusNotifier/KSNI icon with the context menu
  (show, connect, next server, routing presets, restart as administrator, exit).
- **System font fallback** — fontconfig supplies UI, CJK, Persian/Arabic and
  symbol glyphs.
- **Connection balancer** — select any servers in the server list, right-click
  and choose “Create balancer”; least-ping, round-robin and random strategies
  are available. Hysteria2, TUIC, WireGuard/AWG and other sing-box-only
  protocols run through local sing-box backends.
- **Desktop integration** — running from source or an AppImage writes a
  per-user `org.lumen.Lumen.desktop` and icon, so the panel shows the Lumen icon
  on both Wayland and X11.

Not yet available on Linux: per-process traffic accounting, zapret, Discord
proxy, and full parity of the Windows shell chrome. See [`TODO.md`](TODO.md).

## Run from source

```bash
cargo run --release -p lumen-ui --bin Lumen
```

## Architecture

There is **one** desktop client, not two. The shared domain logic is the Rust
crate in [`../domain`](../domain), and the application shell is the Rust/egui
workspace in `rust/crates`. Platform adapters live behind `cfg` in
`rust/crates/lumen-platform`:

- `lumen-platform/src/single_instance_linux.rs` — Unix socket/lock instance
  forwarding.
- `lumen-platform/src/proxy_manager_linux.rs` — GNOME/KDE system proxy.
- `lumen-platform/src/linux_tun_firewall.rs` — temporary firewall exceptions
  for the TUN interface.
- Windows-only modules are `cfg(windows)` so Linux builds stay clean.

## Packaging

- **AppImage** (distro-agnostic): [`packaging/build_appimage.sh`](packaging/build_appimage.sh).
- **`.deb`**: [`packaging/build_deb.sh`](packaging/build_deb.sh).

Both build the Rust binary from the root workspace and write packages into
`dist/`.
