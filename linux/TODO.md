# Linux support — open tasks

The Rust/egui client is now the primary Linux implementation. Remaining work
is tracked in `docs/RUST_REWRITE_PLAN.md` at the repository root.

Status: the baseline (launch + local SOCKS/HTTP proxy + GNOME/KDE system proxy)
and **TUN (VPN) mode** are implemented. TUN works by relaunching the whole
application under root (see below); this document lists what remains.

## TUN

Done:

- TUN mode is selectable and connects through **sing-box** (Xray-native TUN is
  disabled on Linux and always routed through sing-box with an Xray sidecar).
- Elevation is detected correctly (root or effective `CAP_NET_ADMIN`).
- `relaunch_as_admin()` relaunches via `pkexec` (GUI prompt) or `sudo`.
- `strict_route` is Windows-only and is no longer emitted in Linux configs.
- Endpoint/LAN exclusion, fake-ip DNS and the `auto_route` contract are produced
  by the existing runtime planner and are Linux-compatible.

Open:

1. **Privilege separation.** The current model relaunches the entire GUI as
   root. The production-grade approach is to keep the GUI unprivileged and run
   only the sing-box/Xray core (or a small helper) as root via `pkexec`, so the
   network engine holds `CAP_NET_ADMIN` while the UI does not.
2. **polkit policy.** `pkexec` without a dedicated action falls back to the
   deprecated `org.freedesktop.policykit.exec`. Ship an
   `org.lumen.Lumen.policy` action file (and register it in packaging) so the
   elevation prompt works reliably across distros.
3. **Wayland as root.** A GUI running as root cannot connect to most Wayland
   compositors. Document/test an X11 fallback (`xhost +SI:localuser:root`) or
   rely on task (1) to avoid running the GUI as root at all.
4. **End-to-end verification.** TUN has not been exercised on a real desktop
   (needs root, `/dev/net/tun`, and a graphical session). Test on glibc distros
   (Ubuntu/Debian/Arch) and with `systemd-resolved`.
5. **Xray-native TUN** (optional). `engines/xray/tun.py` is Windows-only
   (wintun). Porting it to Linux netlink would allow Xray-only TUN; sing-box
   TUN currently covers this, so it is low priority.
6. **MTU / IPv6 tuning.** The default TUN MTU (9000) and IPv6 behavior are
   inherited from the Windows defaults; validate them on real Linux links.

## Other Linux gaps (outside TUN)

7. **Autostart** via XDG `~/.config/autostart` (the Windows registry/task
   scheduler path is a no-op on Linux).
8. **Per-process traffic accounting** — implement a `/proc`-based (or eBPF)
   equivalent of `win_proc_monitor.py`.
9. **zapret / Discord proxy** — these are Windows-only; a Linux zapret preset
   (nfqueue/nftables) would be a separate feature.
10. **Packaging polish** — sign the AppImage, add a `.deb` control tree, and a
    distro-neutral core-binary download cache.