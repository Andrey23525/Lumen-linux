"""Let sing-box's Linux TUN interface through the host firewall.

A firewall with a DROP default input policy (UFW defaults, firewalld, plain
iptables) sees every packet that sing-box injects back into its TUN device as
incoming traffic on ``singbox_tun`` and drops it. The VPN connects, DNS replies
and TCP responses never reach applications, so the whole desktop looks offline.

Lumen therefore adds temporary ACCEPT rules for the TUN interface while TUN is
running and removes them when it stops. The active interface name is persisted
so an interrupted session can be cleaned up by the next start.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path

from .constants import RUNTIME_DIR
from .platform_support import IS_LINUX

_logger = logging.getLogger(__name__)

_FIREWALL_COMMENT = "lumen-tun"
_SAFE_INTERFACE = re.compile(r"[A-Za-z0-9_.\-]{1,32}")
# (binary, chains) pairs. INPUT carries the packets sing-box writes back into
# the TUN device; FORWARD covers routed/forwarded setups. OUTPUT already has an
# ACCEPT policy on every desktop firewall Lumen supports.
_FAMILIES = (
    ("iptables", ("INPUT", "FORWARD")),
    ("ip6tables", ("INPUT", "FORWARD")),
)
_MAX_DUPLICATE_RULES = 4


def _is_privileged() -> bool:
    """Firewall rules need root; TUN mode runs through an elevation relaunch."""
    geteuid = getattr(os, "geteuid", None)
    return bool(geteuid) and geteuid() == 0


def _rule(interface: str) -> list[str]:
    return [
        "-i",
        interface,
        "-m",
        "comment",
        "--comment",
        _FIREWALL_COMMENT,
        "-j",
        "ACCEPT",
    ]


def _run(args: list[str], *, timeout: float = 5.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)


class LinuxTunFirewall:
    """Owns the firewall acceptance for Lumen's TUN interface."""

    def __init__(self, state_file: Path | None = None) -> None:
        self._state_file = state_file if state_file is not None else RUNTIME_DIR / "linux_tun_firewall.json"
        self._interface = ""

    @property
    def is_supported(self) -> bool:
        return IS_LINUX

    @property
    def interface(self) -> str:
        return self._interface

    # -- persistence -------------------------------------------------------

    def _load_persisted_interface(self) -> str:
        try:
            payload = json.loads(self._state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""
        interface = str(payload.get("interface") or "").strip() if isinstance(payload, dict) else ""
        return interface if _SAFE_INTERFACE.fullmatch(interface) else ""

    def _persist_interface(self, interface: str) -> None:
        try:
            if not interface:
                self._state_file.unlink(missing_ok=True)
                return
            self._state_file.parent.mkdir(parents=True, exist_ok=True)
            self._state_file.write_text(json.dumps({"interface": interface}), encoding="utf-8")
        except OSError:
            _logger.warning("[tun] could not persist firewall state", exc_info=True)

    # -- rules -------------------------------------------------------------

    @staticmethod
    def _binaries() -> list[str]:
        return [name for name, _chains in _FAMILIES if shutil.which(name)]

    def _has_rule(self, binary: str, chain: str, interface: str) -> bool:
        try:
            result = _run([binary, "-C", chain, *_rule(interface)])
        except (OSError, subprocess.SubprocessError):
            return False
        return result.returncode == 0

    def _add_rule(self, binary: str, chain: str, interface: str) -> bool:
        if self._has_rule(binary, chain, interface):
            return True
        try:
            result = _run([binary, "-I", chain, "1", *_rule(interface)])
        except (OSError, subprocess.SubprocessError):
            _logger.debug("[tun] %s could not add %s rule", binary, chain, exc_info=True)
            return False
        if result.returncode != 0:
            _logger.warning(
                "[tun] %s rejected the %s rule for %s: %s",
                binary,
                chain,
                interface,
                (result.stderr or result.stdout or "").strip()[:200],
            )
            return False
        return True

    def _remove_rule(self, binary: str, chain: str, interface: str) -> None:
        for _attempt in range(_MAX_DUPLICATE_RULES):
            try:
                result = _run([binary, "-D", chain, *_rule(interface)])
            except (OSError, subprocess.SubprocessError):
                return
            if result.returncode != 0:
                return

    def _apply(self, interface: str) -> bool:
        binaries = self._binaries()
        if not binaries:
            _logger.warning("[tun] no iptables/ip6tables found; firewall exceptions were not added")
            return False
        applied = True
        for binary in binaries:
            for chain in dict(_FAMILIES)[binary]:
                applied = self._add_rule(binary, chain, interface) and applied
        return applied

    def _remove(self, interface: str) -> None:
        if not interface:
            return
        for binary in self._binaries():
            for chain in dict(_FAMILIES)[binary]:
                self._remove_rule(binary, chain, interface)

    # -- public API --------------------------------------------------------

    def enable(self, interface: str) -> bool:
        """Allow ``interface`` through the host firewall while TUN is active."""
        if not self.is_supported:
            return False
        if not _is_privileged():
            _logger.info("[tun] not running as root; firewall exceptions are skipped")
            return False
        interface = str(interface or "").strip()
        if not _SAFE_INTERFACE.fullmatch(interface):
            _logger.warning("[tun] refusing unsafe firewall interface name %r", interface)
            return False
        persisted = self._load_persisted_interface()
        if persisted and persisted != interface:
            # A crash or a rotated alias can leave rules for the previous name.
            self._remove(persisted)
        if self._interface and self._interface != interface:
            self._remove(self._interface)
        self._interface = interface
        self._persist_interface(interface)
        return self._apply(interface)

    def disable(self) -> None:
        """Remove Lumen's firewall rules after TUN stops."""
        if not self.is_supported or not _is_privileged():
            return
        for interface in {self._interface, self._load_persisted_interface()}:
            self._remove(interface)
        self._interface = ""
        self._persist_interface("")

    def cleanup_stale(self) -> None:
        """Remove rules left behind by an interrupted previous session."""
        if not self.is_supported or not _is_privileged():
            return
        persisted = self._load_persisted_interface()
        if not persisted:
            return
        self._remove(persisted)
        self._interface = ""
        self._persist_interface("")
