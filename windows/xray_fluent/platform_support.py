"""Small, dependency-free platform abstraction shared across the client.

Windows remains the reference platform; this module lets the rest of the
codebase branch on the current OS without scattering ``sys.platform`` checks.
Linux support currently covers running the app and connecting through the
local SOCKS/HTTP proxy plus system proxy; TUN and other Windows-only
features stay off.
"""
from __future__ import annotations

import os
import platform as _platform
import sys
from pathlib import Path

IS_WINDOWS: bool = sys.platform == "win32"
IS_LINUX: bool = sys.platform.startswith("linux")
IS_MACOS: bool = sys.platform == "darwin"

EXECUTABLE_SUFFIX: str = ".exe" if IS_WINDOWS else ""


def core_executable_name(base: str) -> str:
    """Return the on-disk core binary name for the current platform."""
    return f"{base}{EXECUTABLE_SUFFIX}"


def xray_executable_name() -> str:
    return core_executable_name("xray")


def singbox_executable_name() -> str:
    return core_executable_name("sing-box")


def ensure_executable(path: str | Path) -> None:
    """Mark a downloaded core binary runnable.

    Windows resolves executables by extension, so this is a no-op there. On
    POSIX systems the archive extracts binaries without the executable bit.
    """
    if IS_WINDOWS:
        return
    try:
        mode = os.stat(path).st_mode
        os.chmod(path, mode | 0o111)
    except OSError:
        # Best-effort: the launcher will surface a clearer error if the binary
        # is still not runnable.
        pass


def machine_arch() -> str:
    """Map ``platform.machine()`` to the token used in release asset names."""
    machine = _platform.machine().lower()
    return {
        "x86_64": "amd64",
        "amd64": "amd64",
        "aarch64": "arm64",
        "arm64": "arm64",
        "armv7l": "armv7",
        "armv6l": "armv6",
        "i386": "386",
        "i686": "386",
    }.get(machine, machine)


def is_supported_desktop() -> bool:
    """True when a Linux desktop environment we can set system proxy for is present."""
    if not IS_LINUX:
        return False
    if os.environ.get("XDG_CURRENT_DESKTOP", "").strip():
        return True
    if os.environ.get("DESKTOP_SESSION", "").strip():
        return True
    return False


_CAP_NET_ADMIN = 1 << 12  # capability bit 12


def _linux_has_cap_net_admin() -> bool:
    """Return True when the process holds CAP_NET_ADMIN in its effective set.

    A non-root process granted CAP_NET_ADMIN (e.g. via ``setcap`` or a
    container) can create a tun device and change routes without full root.
    """
    try:
        with open("/proc/self/status", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("CapEff:"):
                    effective = int(line.split(":", 1)[1].strip(), 16)
                    return bool(effective & _CAP_NET_ADMIN)
    except (OSError, ValueError):
        return False
    return False


def is_elevated() -> bool:
    """Return True when the process can create a tun device and modify routes.

    Windows maps this to UAC elevation; Linux maps it to root or an effective
    CAP_NET_ADMIN. Other POSIX platforms have no per-user elevation model and
    are treated as elevated.
    """
    if IS_WINDOWS:
        try:
            import ctypes

            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    if IS_LINUX:
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            return True
        return _linux_has_cap_net_admin()
    return True
