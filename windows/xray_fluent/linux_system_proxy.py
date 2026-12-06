"""Linux system-proxy control for GNOME (gsettings) and KDE (kioslaverc).

Lumen's Linux support is a local SOCKS/HTTP proxy plus system proxy. Desktop
environments keep their proxy settings in different stores, so this module
implements the two most common ones and returns ``is_supported=False`` when
neither backend is available (headless systems, bare WMs).

KDE/Plasma does not store a flag in the environment: KIO and Qt read
``~/.config/kioslaverc`` directly (Qt through libproxy, whose ``config-kde``
module parses that file in the KDE session). Values must therefore be full
proxy URLs such as ``http://127.0.0.1:10808``; bare ``host port`` strings are
discarded by libproxy and leave every client on a direct connection.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from pathlib import Path

from .constants import PROXY_HOST, RUNTIME_DIR
from .platform_support import IS_LINUX

_logger = logging.getLogger(__name__)

# (schema, key) pairs snapshotted and restored as raw gsettings text.
_GNOME_KEYS = (
    ("org.gnome.system.proxy", "mode"),
    ("org.gnome.system.proxy.http", "host"),
    ("org.gnome.system.proxy.http", "port"),
    ("org.gnome.system.proxy.https", "host"),
    ("org.gnome.system.proxy.https", "port"),
    ("org.gnome.system.proxy.socks", "host"),
    ("org.gnome.system.proxy.socks", "port"),
    ("org.gnome.system.proxy", "ignore-hosts"),
)

_KDE_GROUP = "Proxy Settings"
_KDE_FILE = "kioslaverc"
# kioslaverc keys that hold a proxy URL; snapshotted and restored.
_KDE_PROXY_KEYS = ("httpProxy", "httpsProxy", "ftpProxy", "socksProxy")
# Scheme used for each protocol slot. KDE's own proxy module writes http:// for
# HTTP/HTTPS (CONNECT) and socks:// for SOCKS; libproxy maps those schemes.
_KDE_PROXY_SCHEMES = {
    "httpProxy": "http",
    "httpsProxy": "http",
    "ftpProxy": "ftp",
    "socksProxy": "socks",
}
# Every kioslaverc key Lumen writes. Snapshot and restore cover the whole set so
# a partial original config cannot leave Lumen's loopback URLs behind.
_KDE_MANAGED_DEFAULTS = {
    "ProxyType": "0",
    "ReversedException": "0",
    "httpProxy": "",
    "httpsProxy": "",
    "ftpProxy": "",
    "socksProxy": "",
    "NoProxyFor": "",
    "Proxy Config Script": "",
}
# Broadcast KIO clients (Plasma 5/older Frameworks) to re-read kioslaverc.
_KIO_REPARSE_SIGNAL = (
    "--type=signal",
    "/KIO/Scheduler",
    "org.kde.KIO.Scheduler.reparseSlaveConfiguration",
    "string:",
)

_LOCAL_IGNORE_HOSTS = ("localhost", "127.0.0.0/8", "::1")
_LAN_BYPASS_IGNORE_HOSTS = (
    "localhost", "127.0.0.0/8", "::1",
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "*.local",
)


def _run(args: list[str], *, timeout: float = 5.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


class LinuxSystemProxy:
    """Owns the system proxy on Linux via GNOME or KDE."""

    def __init__(self) -> None:
        self._backup_file = RUNTIME_DIR / "linux_system_proxy_backup.json"
        self._backup: dict[str, str] | None = None
        self._applied: dict[str, str] | None = None
        self._backend, self._backend_bin = self._detect_backend()

    @staticmethod
    def _detect_backend() -> tuple[str | None, str | None]:
        if not IS_LINUX:
            return None, None
        desktop = (
            f"{os.environ.get('XDG_CURRENT_DESKTOP', '')} {os.environ.get('DESKTOP_SESSION', '')}"
        ).lower()
        if "kde" in desktop or "plasma" in desktop:
            for exe in ("kwriteconfig6", "kwriteconfig5"):
                if shutil.which(exe):
                    return "kde", exe
            return "kde", None
        if shutil.which("gsettings"):
            return "gnome", "gsettings"
        for exe in ("kwriteconfig6", "kwriteconfig5"):
            if shutil.which(exe):
                return "kde", exe
        return None, None

    @property
    def is_supported(self) -> bool:
        return self._backend is not None

    # -- GNOME -------------------------------------------------------------

    def _gsettings_get(self, schema: str, key: str) -> str:
        result = _run(["gsettings", "get", schema, key])
        return result.stdout.strip() if result.returncode == 0 else ""

    def _gsettings_set(self, schema: str, key: str, value: str) -> bool:
        result = _run(["gsettings", "set", schema, key, value])
        return result.returncode == 0

    def _gnome_snapshot(self) -> dict[str, str]:
        snapshot: dict[str, str] = {}
        for schema, key in _GNOME_KEYS:
            value = self._gsettings_get(schema, key)
            if value:
                snapshot[f"{schema} {key}"] = value
        return snapshot

    def _gnome_restore(self, snapshot: dict[str, str]) -> None:
        for composite, value in snapshot.items():
            schema, _, key = composite.rpartition(" ")
            if schema and key:
                self._gsettings_set(schema, key, value)

    def _gnome_enable(self, socks_port: int, bypass_lan: bool) -> None:
        host_value = f"'{PROXY_HOST}'"
        port_value = f"int32 {int(socks_port)}"
        ignore = _LAN_BYPASS_IGNORE_HOSTS if bypass_lan else _LOCAL_IGNORE_HOSTS
        ignore_value = "[" + ", ".join(f"'{item}'" for item in ignore) + "]"
        self._gsettings_set("org.gnome.system.proxy", "mode", "'manual'")
        self._gsettings_set("org.gnome.system.proxy.http", "host", host_value)
        self._gsettings_set("org.gnome.system.proxy.http", "port", port_value)
        self._gsettings_set("org.gnome.system.proxy.https", "host", host_value)
        self._gsettings_set("org.gnome.system.proxy.https", "port", port_value)
        self._gsettings_set("org.gnome.system.proxy.socks", "host", host_value)
        self._gsettings_set("org.gnome.system.proxy.socks", "port", port_value)
        self._gsettings_set("org.gnome.system.proxy", "ignore-hosts", ignore_value)

    def _gnome_is_enabled(self) -> bool:
        return self._gsettings_get("org.gnome.system.proxy", "mode") == "'manual'"

    # -- KDE ---------------------------------------------------------------

    @staticmethod
    def _kde_config_path() -> Path:
        base = os.environ.get("XDG_CONFIG_HOME")
        return Path(base if base else Path.home() / ".config") / _KDE_FILE

    def _kde_lines(self) -> list[str]:
        try:
            return self._kde_config_path().read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return []

    @staticmethod
    def _kde_unquote(raw: str) -> str:
        # KConfig quotes string values only when they need it; proxy URLs are
        # usually stored bare. Validate the common escaped form anyway.
        if len(raw) >= 2 and raw.startswith('"') and raw.endswith('"'):
            return raw[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        return raw

    @staticmethod
    def _kde_section_span(lines: list[str]) -> tuple[int | None, int]:
        """Return (section start index, section end index) for Proxy Settings."""
        start: int | None = None
        for index, line in enumerate(lines):
            stripped = line.strip()
            if not (stripped.startswith("[") and stripped.endswith("]")):
                continue
            if start is not None:
                return start, index
            if stripped[1:-1].strip() == _KDE_GROUP:
                start = index
        return start, len(lines)

    def _kde_read(self) -> dict[str, str]:
        # KConfig files may start with root-level keys before the first group
        # header, which configparser rejects. Parse tolerantly instead: a real
        # kioslaverc written by KDE must be readable, not silently ignored.
        lines = self._kde_lines()
        start, end = self._kde_section_span(lines)
        if start is None:
            return {}
        values: dict[str, str] = {}
        for line in lines[start + 1:end]:
            stripped = line.strip()
            if not stripped or stripped.startswith(("#", ";")):
                continue
            key, separator, raw = stripped.partition("=")
            key = key.strip()
            if not separator or not key:
                continue
            values[key] = self._kde_unquote(raw.strip())
        return values

    def _kde_write_direct(self, key: str, value: str) -> None:
        """Fallback writer that preserves the rest of kioslaverc verbatim."""
        lines = self._kde_lines()
        new_line = f"{key}={value}"
        start, end = self._kde_section_span(lines)
        if start is None:
            while lines and not lines[-1].strip():
                lines.pop()
            lines.extend(["", f"[{_KDE_GROUP}]", new_line])
        else:
            replaced = False
            for index in range(start + 1, end):
                stripped = lines[index].strip()
                if not stripped or stripped.startswith(("#", ";")):
                    continue
                name, separator, _raw = stripped.partition("=")
                if separator and name.strip() == key:
                    lines[index] = new_line
                    replaced = True
                    break
            if not replaced:
                insert_at = end
                while insert_at > start + 1 and not lines[insert_at - 1].strip():
                    insert_at -= 1
                lines.insert(insert_at, new_line)
        path = self._kde_config_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            # Proxy control must never break the app or its shutdown path.
            _logger.warning("[proxy] could not write %s", path, exc_info=True)

    def _kde_write(self, key: str, value: str) -> None:
        if self._backend_bin:
            try:
                result = _run(
                    [self._backend_bin, "--file", _KDE_FILE, "--group", _KDE_GROUP, "--key", key, value]
                )
                if result.returncode == 0:
                    return
                _logger.warning(
                    "[proxy] %s failed for %s (rc=%s); writing kioslaverc directly",
                    self._backend_bin,
                    key,
                    result.returncode,
                )
            except (OSError, subprocess.SubprocessError):
                _logger.warning("[proxy] %s could not run; writing kioslaverc directly", self._backend_bin)
        self._kde_write_direct(key, value)

    def _kde_enable(self, socks_port: int, bypass_lan: bool) -> None:
        port = int(socks_port)
        self._kde_write("ProxyType", "1")
        # A stale reversed-exception flag would invert NoProxyFor, so pin it.
        self._kde_write("ReversedException", "0")
        for key, scheme in _KDE_PROXY_SCHEMES.items():
            self._kde_write(key, f"{scheme}://{PROXY_HOST}:{port}")
        no_proxy = ",".join(_LAN_BYPASS_IGNORE_HOSTS if bypass_lan else _LOCAL_IGNORE_HOSTS)
        self._kde_write("NoProxyFor", no_proxy)
        # Manual mode ignores PAC, but do not leave a stale script behind.
        self._kde_write("Proxy Config Script", "")
        self._notify_kio()

    def _notify_kio(self) -> None:
        """Ask running KIO clients to reload kioslaverc (best effort).

        Plasma/KIO read the proxy from kioslaverc, but a long-running client
        may keep the old value cached. KDE's proxy module emits this broadcast
        signal after it saves the config; do the same. KF6 clients that read
        the file through libproxy reload on their own file monitor, so a
        missing ``dbus-send`` is not an error.
        """
        binary = shutil.which("dbus-send")
        if not binary:
            return
        try:
            _run([binary, "--session", *_KIO_REPARSE_SIGNAL])
        except (OSError, subprocess.SubprocessError):
            _logger.debug("[proxy] could not signal KIO to reload kioslaverc", exc_info=True)

    def _kde_restore(self, snapshot: dict[str, str]) -> None:
        for key, value in snapshot.items():
            self._kde_write(key, value)
        self._notify_kio()

    def _kde_is_enabled(self) -> bool:
        return self._kde_read().get("ProxyType", "0") == "1"

    # -- shared ------------------------------------------------------------

    @staticmethod
    def _normalize_kde_snapshot(values: dict[str, str]) -> dict[str, str]:
        """Fill every managed kioslaverc key, so restores clear stale values."""
        normalized = {key: str(values.get(key, default)) for key, default in _KDE_MANAGED_DEFAULTS.items()}
        return normalized

    def _snapshot(self) -> dict[str, str]:
        if self._backend == "gnome":
            return self._gnome_snapshot()
        return self._normalize_kde_snapshot(self._kde_read())

    def _persist_backup(self, values: dict[str, str] | None) -> None:
        try:
            if values is None:
                self._backup_file.unlink(missing_ok=True)
                return
            self._backup_file.parent.mkdir(parents=True, exist_ok=True)
            self._backup_file.write_text(json.dumps(values, ensure_ascii=True), encoding="utf-8")
        except OSError:
            _logger.warning("[proxy] could not persist Linux system-proxy backup", exc_info=True)

    def _load_persisted_backup(self) -> dict[str, str] | None:
        try:
            if not self._backup_file.exists():
                return None
            value = json.loads(self._backup_file.read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                return None
            # Backups written by older builds may hold only a subset of keys.
            return self._normalize_kde_snapshot(value) if self._backend == "kde" else value
        except (OSError, ValueError):
            return None

    @staticmethod
    def _endpoint_host(value: str) -> str:
        """Extract the host from any stored proxy spelling.

        Accepts KDE/libproxy URLs (``http://127.0.0.1:10808``), the legacy
        Lumen/KDE ``127.0.0.1 10808`` form and GNOME's quoted host value.
        """
        text = str(value or "").strip().strip("'\"")
        if not text:
            return ""
        # Windows-style "proto=host:port" may appear in mixed snapshots.
        if "=" in text:
            text = text.rsplit("=", 1)[-1].strip()
        parts = text.replace(",", " ").split()
        if not parts:
            return ""
        token = parts[0]
        if "://" in token:
            token = token.split("://", 1)[1]
        token = token.split("/", 1)[0]
        token = token.rsplit("@", 1)[-1]
        if token.startswith("["):
            host = token[1:].split("]", 1)[0]
        elif ":" in token:
            host = token.rsplit(":", 1)[0]
        else:
            host = token
        return host.strip("[]'\" ").lower()

    def _is_lumen_proxy_value(self, value: str) -> bool:
        """True when a stored endpoint points at Lumen's own loopback proxy."""
        return self._endpoint_host(value) == PROXY_HOST

    def _snapshot_is_lumen_proxy(self, values: dict[str, str] | None) -> bool:
        """Detect a snapshot that already contains Lumen's own settings.

        Restoring such a snapshot re-enables a dead loopback proxy, so it must
        never be treated as the user's original configuration.
        """
        if not values:
            return False
        if self._backend == "gnome":
            mode = str(values.get("org.gnome.system.proxy mode", "")).strip("'\"")
            if mode != "manual":
                return False
            return any(
                self._is_lumen_proxy_value(values.get(f"{schema} host", ""))
                for schema in (
                    "org.gnome.system.proxy.http",
                    "org.gnome.system.proxy.https",
                    "org.gnome.system.proxy.socks",
                )
            )
        return values.get("ProxyType", "0").strip("'\"") == "1" and any(
            self._is_lumen_proxy_value(values.get(key, "")) for key in _KDE_PROXY_KEYS
        )

    def _direct_snapshot(self) -> dict[str, str]:
        """Settings equivalent to "no proxy", used when the backup is unusable."""
        if self._backend == "gnome":
            values = {"org.gnome.system.proxy mode": "'none'"}
            for schema in (
                "org.gnome.system.proxy.http",
                "org.gnome.system.proxy.https",
                "org.gnome.system.proxy.socks",
            ):
                values[f"{schema} host"] = "''"
            return values
        return self._normalize_kde_snapshot({})

    def _restore(self, values: dict[str, str]) -> None:
        if self._backend == "gnome":
            self._gnome_restore(values)
        else:
            self._kde_restore(values)

    def _matches_snapshot(self, values: dict[str, str]) -> bool:
        """True when the desktop store currently holds exactly ``values``."""
        current = self._snapshot()
        return all(str(current.get(key, "")) == str(value) for key, value in values.items())

    def enable(
        self,
        http_port: int,
        socks_port: int,
        bypass_lan: bool = True,
        configure_firefox: bool = False,
    ) -> None:
        del http_port, configure_firefox  # mixed inbound carries HTTP on the SOCKS port
        if not self.is_supported:
            return
        # Never overwrite a genuine backup: enable() runs again on every
        # reconnect and hot swap, while the proxy stays applied. Snapshotting
        # then would save Lumen's own loopback values and ruin the restore.
        backup = self._backup if self._backup is not None else self._load_persisted_backup()
        if backup is None or self._snapshot_is_lumen_proxy(backup):
            backup = self._snapshot()
            if self._snapshot_is_lumen_proxy(backup):
                backup = self._direct_snapshot()
            self._backup = backup
            self._persist_backup(backup)
        if self._backend == "gnome":
            self._gnome_enable(int(socks_port), bypass_lan)
        else:
            self._kde_enable(int(socks_port), bypass_lan)
        self._applied = self._snapshot()

    def disable(self, restore_previous: bool = True) -> bool:
        del restore_previous
        if not self.is_supported:
            return False
        backup = self._backup if self._backup is not None else self._load_persisted_backup()
        if backup is None:
            # No receipt, but a loopback endpoint in the desktop store can only
            # be ours: a dead manual proxy would break all networking.
            if self._applied is not None and self._snapshot_is_lumen_proxy(self._snapshot()):
                _logger.warning("[proxy] Linux system proxy pointed at a dead loopback proxy; resetting to direct")
                self._restore(self._direct_snapshot())
                self._persist_backup(None)
                self._backup = None
                self._applied = None
                return not self.is_enabled()
            return False
        if self._snapshot_is_lumen_proxy(backup):
            _logger.warning("[proxy] Linux system-proxy backup held a dead loopback proxy; resetting to direct")
            backup = self._direct_snapshot()
        self._restore(backup)
        # A dead manual proxy breaks all networking; never leave it behind.
        # An enabled foreign proxy in the backup is the user's original state,
        # so only a restore failure or a leftover loopback endpoint is fixed.
        restored = self._matches_snapshot(backup)
        if not restored or self._snapshot_is_lumen_proxy(self._snapshot()):
            _logger.warning("[proxy] Linux system proxy was not fully restored; forcing direct mode")
            self._restore(self._direct_snapshot())
            if self.is_enabled() and not self._matches_snapshot(self._direct_snapshot()):
                if self._backend == "gnome":
                    self._gsettings_set("org.gnome.system.proxy", "mode", "'none'")
                else:
                    self._kde_write("ProxyType", "0")
                    self._notify_kio()
            restored = False
        self._persist_backup(None)
        self._backup = None
        self._applied = None
        # The previous state is restored; it may legitimately be an active
        # foreign proxy, so success does not mean "proxy is now disabled".
        return restored

    def is_enabled(self) -> bool:
        if not self.is_supported:
            return False
        if self._backend == "gnome":
            return self._gnome_is_enabled()
        return self._kde_is_enabled()

    def reconcile_stale_state(self) -> bool:
        """Restore the system proxy after an interrupted session."""
        if not self.is_supported:
            return False
        if self._load_persisted_backup() is None:
            # Lumen only ever writes its own loopback endpoint. A manual proxy
            # still pointing there after a crash keeps every app offline until
            # it is cleared, so repair it even when the receipt was lost.
            if self._snapshot_is_lumen_proxy(self._snapshot()):
                _logger.warning("[proxy] clearing leftover Linux loopback proxy without a backup")
                self._restore(self._direct_snapshot())
                self._persist_backup(None)
                self._backup = None
                self._applied = None
                return not self.is_enabled()
            return False
        return self.disable(restore_previous=True)

    def reset_conflicted_state(self) -> None:
        """Explicitly clear the desktop proxy (user action)."""
        if not self.is_supported:
            return
        if self._backend == "gnome":
            self._gsettings_set("org.gnome.system.proxy", "mode", "'none'")
        else:
            self._kde_write("ProxyType", "0")
            self._notify_kio()
        self._persist_backup(None)
        self._applied = None
