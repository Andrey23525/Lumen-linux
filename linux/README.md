# Lumen for Linux

Linux support for [Lumen](https://github.com/krambovic/Lumen) — the VPN, proxy
and anti-censorship client.

## Status — baseline

The Linux client runs the **shared** desktop codebase (Python + PyQt6/QML and
the sing-box extended / Xray engines) and currently supports:

- **Launch** the full desktop UI.
- **Connect** through the **local SOCKS/HTTP proxy** (mixed inbound).
- **TUN (VPN) mode** via sing-box, requiring root or `CAP_NET_ADMIN`; the app
  offers a `pkexec`/`sudo` relaunch when TUN is enabled without privileges.
  While TUN runs, Lumen also opens temporary `iptables`/`ip6tables` exceptions
  for the TUN interface, so UFW/firewalld default-deny policies do not drop the
  replies sing-box injects back into the interface.
- **System proxy** for **GNOME** (`gsettings`) and **KDE/Plasma**
  (`kioslaverc`, read directly by Qt/KIO through libproxy), with automatic
  restore on disconnect. KDE needs no manual proxy entry: Lumen writes full
  proxy URLs (`http://127.0.0.1:<port>`, `socks://…`) and signals running KIO
  clients to reload.
- **P2P clients direct**: on first start Lumen adds editable Routing rules that
  keep qBittorrent (`qbittorrent`, `qbittorrent-nox`) on the physical link, so
  torrent traffic never enters the VPN or Lumen's proxy.
- **Core updates**: downloads the native `linux-amd64` sing-box / Xray builds.
- **XDG data dirs** and a Linux machine-id based subscription HWID.

Not yet available on Linux: per-process traffic accounting, zapret, Discord
proxy, and autostart/elevation. See [`TODO.md`](TODO.md) for the open tasks.

## Run from source

```bash
cd linux
./run.sh            # creates a venv and launches Lumen
# or, with your own interpreter:
python3 -m pip install -r requirements.txt
python3 run_qml.py
```

## Architecture

There is **one** desktop client, not two. The shared Python package lives in
[`windows/xray_fluent`](../windows/xray_fluent) (the `windows/` folder name is
historical and means "desktop"). Platform-specific code is isolated in small,
clearly-named modules rather than duplicated:

- `xray_fluent/platform_support.py` — OS detection, core binary naming, the
  executable-bit helper.
- `xray_fluent/linux_system_proxy.py` — GNOME/KDE system proxy.
- `xray_fluent/linux_tun_firewall.py` — temporary firewall exceptions for the
  TUN interface (removed on disconnect and reconciled after a crash).
- Windows-only modules (`win_proc_monitor.py`, `windows_network.py`, …) are
  guarded so they are import-safe and no-op on Linux.

This follows the pattern used by Chromium/Firefox/Vorta: **share as much code as
possible**, isolate only the OS-integration points.

## Packaging

- **AppImage** (distro-agnostic): [`packaging/build_appimage.sh`](packaging/build_appimage.sh).
- **`.deb`**: PyInstaller one-file binary plus a `debian/` control tree.

Both reuse the shared client — they only add a Linux launcher and metadata.
