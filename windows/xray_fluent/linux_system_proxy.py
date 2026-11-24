"""Linux system-proxy control for GNOME (gsettings) and KDE (kioslaverc).

Lumen's Linux support is a local SOCKS/HTTP proxy plus system proxy. Desktop
environments keep their proxy settings in different stores, so this module
implements the two most common ones and returns ``is_supported=False`` when
neither backend is available (headless systems, bare WMs).
"""
from __future__ import annotations

import configparser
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
# kioslaverc keys that hold a "host port" string; snapshotted and restored.
_KDE_PROXY_KEYS = ("httpProxy", "httpsProxy", "ftpProxy", "socksProxy")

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

    @staticmethod
    def _new_parser() -> configparser.ConfigParser:
        # Preserve camelCase keys (ProxyType, httpProxy, ...) — KDE's kioslaverc
        # uses them and configparser lowercases option names by default.
        parser = configparser.ConfigParser()
        parser.optionxform = str
        return parser

    def _kde_read(self) -> dict[str, str]:
        parser = self._new_parser()
        try:
            parser.read(self._kde_config_path(), encoding="utf-8")
        except Exception:
            return {}
        if not parser.has_section(_KDE_GROUP):
            return {}
        return {key: parser.get(_KDE_GROUP, key, fallback="") for key in parser.options(_KDE_GROUP)}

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
        path = self._kde_config_path()
        parser = self._new_parser()
        try:
            parser.read(path, encoding="utf-8")
        except Exception:
            parser = self._new_parser()
        if not parser.has_section(_KDE_GROUP):
            parser.add_section(_KDE_GROUP)
        parser.set(_KDE_GROUP, key, value)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                parser.write(handle)
        except OSError:
            # Proxy control must never break the app or its shutdown path.
            _logger.warning("[proxy] could not write %s", path, exc_info=True)

    def _kde_enable(self, socks_port: int, bypass_lan: bool) -> None:
        endpoint = f"{PROXY_HOST} {int(socks_port)}"
        self._kde_write("ProxyType", "1")
        for key in _KDE_PROXY_KEYS:
            self._kde_write(key, endpoint)
        no_proxy = ",".join(_LAN_BYPASS_IGNORE_HOSTS if bypass_lan else _LOCAL_IGNORE_HOSTS)
        self._kde_write("NoProxyFor", no_proxy)

    def _kde_restore(self, snapshot: dict[str, str]) -> None:
        for key, value in snapshot.items():
            self._kde_write(key, value)

    def _kde_is_enabled(self) -> bool:
        return self._kde_read().get("ProxyType", "0") == "1"

    # -- shared ------------------------------------------------------------

    def _snapshot(self) -> dict[str, str]:
        if self._backend == "gnome":
            return self._gnome_snapshot()
        return self._kde_read()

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
            return value if isinstance(value, dict) else None
        except (OSError, ValueError):
            return None

    def _is_lumen_proxy_value(self, value: str) -> bool:
        """True when a stored endpoint points at Lumen's own loopback proxy."""
        text = str(value or "").strip().strip("'\"")
        if not text:
            return False
        address = text.rsplit("=", 1)[-1].strip()
        host = address.replace(",", " ").split(" ")[0].strip("'\"[]")
        if ":" in host:
            host = host.rsplit(":", 1)[0]
        return host == PROXY_HOST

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
        values: dict[str, str] = {"ProxyType": "0", "NoProxyFor": ""}
        for key in _KDE_PROXY_KEYS:
            values[key] = ""
        return values

    def _restore(self, values: dict[str, str]) -> None:
        if self._backend == "gnome":
            self._gnome_restore(values)
        else:
            self._kde_restore(values)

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
        # A dead manual proxy breaks all networking; never leave it behind even
        # when the desktop rejected part of the restore.
        if self.is_enabled():
            _logger.warning("[proxy] Linux system proxy still enabled after restore; forcing direct mode")
            self._restore(self._direct_snapshot())
            if self.is_enabled():
                if self._backend == "gnome":
                    self._gsettings_set("org.gnome.system.proxy", "mode", "'none'")
                else:
                    self._kde_write("ProxyType", "0")
        self._persist_backup(None)
        self._backup = None
        self._applied = None
        return not self.is_enabled()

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
        self._persist_backup(None)
        self._applied = None
