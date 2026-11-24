from __future__ import annotations

from pathlib import Path

import pytest

from xray_fluent.linux_system_proxy import LinuxSystemProxy


def _kde_proxy(tmp_path: Path, monkeypatch) -> LinuxSystemProxy:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    proxy = LinuxSystemProxy()
    proxy._backend = "kde"
    proxy._backend_bin = None  # force direct INI writes, no kwriteconfig binary
    proxy._backup_file = tmp_path / "linux_system_proxy_backup.json"
    return proxy


def test_kde_enable_writes_kioslaverc(tmp_path: Path, monkeypatch) -> None:
    proxy = _kde_proxy(tmp_path, monkeypatch)
    proxy.enable(10809, 10808, bypass_lan=False)

    assert proxy.is_enabled()
    config = proxy._kde_read()
    assert config["ProxyType"] == "1"
    assert config["httpProxy"] == "127.0.0.1 10808"
    assert config["socksProxy"] == "127.0.0.1 10808"
    assert "localhost" in config["NoProxyFor"]


def test_kde_disable_restores_previous(tmp_path: Path, monkeypatch) -> None:
    proxy = _kde_proxy(tmp_path, monkeypatch)
    proxy._kde_write("ProxyType", "0")
    proxy._kde_write("httpProxy", "10.0.0.9 3128")

    proxy.enable(10809, 10808)
    assert proxy.is_enabled()

    assert proxy.disable() is True
    assert proxy._kde_read()["ProxyType"] == "0"
    assert proxy._kde_read()["httpProxy"] == "10.0.0.9 3128"


def test_kde_repeated_enable_keeps_original_backup(tmp_path: Path, monkeypatch) -> None:
    proxy = _kde_proxy(tmp_path, monkeypatch)
    proxy._kde_write("ProxyType", "0")
    proxy._kde_write("httpProxy", "10.0.0.9 3128")

    proxy.enable(10809, 10808)
    # Reconnect keeps the proxy applied, then enable() runs again.
    proxy.enable(10809, 10808)

    assert proxy.disable() is True
    assert proxy._kde_read()["ProxyType"] == "0"
    assert proxy._kde_read()["httpProxy"] == "10.0.0.9 3128"


def test_kde_disable_replaces_loopback_backup_with_direct(tmp_path: Path, monkeypatch) -> None:
    proxy = _kde_proxy(tmp_path, monkeypatch)
    poisoned = {
        "ProxyType": "1",
        "httpProxy": "127.0.0.1 10808",
        "httpsProxy": "127.0.0.1 10808",
        "socksProxy": "127.0.0.1 10808",
        "NoProxyFor": "localhost",
    }
    proxy._persist_backup(poisoned)
    proxy._kde_enable(10808, False)

    assert proxy.disable() is True
    assert proxy._kde_read()["ProxyType"] == "0"
    assert proxy._kde_read()["httpProxy"] == ""
    assert not proxy._backup_file.exists()


def test_gnome_disable_never_leaves_dead_manual_proxy(tmp_path: Path, monkeypatch) -> None:
    proxy = LinuxSystemProxy()
    proxy._backend = "gnome"
    proxy._backend_bin = "gsettings"
    proxy._backup_file = tmp_path / "linux_system_proxy_backup.json"
    state = {
        "org.gnome.system.proxy mode": "'manual'",
        "org.gnome.system.proxy.socks host": "'127.0.0.1'",
    }
    set_calls: list[tuple[str, str, str]] = []
    monkeypatch.setattr(proxy, "_gsettings_get", lambda schema, key: state.get(f"{schema} {key}", ""))

    def _set(schema: str, key: str, value: str) -> bool:
        set_calls.append((schema, key, value))
        state[f"{schema} {key}"] = value
        return True

    monkeypatch.setattr(proxy, "_gsettings_set", _set)
    proxy._persist_backup(dict(state))

    assert proxy.disable() is True
    assert state["org.gnome.system.proxy mode"] == "'none'"
    assert proxy.is_enabled() is False


def test_kde_reconcile_clears_leftover_loopback_without_backup(tmp_path: Path, monkeypatch) -> None:
    proxy = _kde_proxy(tmp_path, monkeypatch)
    proxy._kde_enable(10808, False)
    assert proxy.is_enabled()

    assert proxy.reconcile_stale_state() is True
    assert proxy._kde_read()["ProxyType"] == "0"
    assert proxy._kde_read()["httpProxy"] == ""


def test_kde_reconcile_leaves_foreign_proxy_alone(tmp_path: Path, monkeypatch) -> None:
    proxy = _kde_proxy(tmp_path, monkeypatch)
    proxy._kde_write("ProxyType", "1")
    proxy._kde_write("httpProxy", "10.0.0.9 3128")

    assert proxy.reconcile_stale_state() is False
    assert proxy._kde_read()["ProxyType"] == "1"
    assert proxy._kde_read()["httpProxy"] == "10.0.0.9 3128"


def test_kde_disable_without_backup_clears_own_applied_proxy(tmp_path: Path, monkeypatch) -> None:
    proxy = _kde_proxy(tmp_path, monkeypatch)
    proxy.enable(10809, 10808)
    proxy._backup_file.unlink()

    assert proxy.disable() is True
    assert proxy._kde_read()["ProxyType"] == "0"


def test_kde_write_falls_back_to_ini_when_kwriteconfig_fails(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    proxy = LinuxSystemProxy()
    proxy._backend = "kde"
    proxy._backend_bin = "false"  # returns non-zero, like a broken kwriteconfig
    proxy._backup_file = tmp_path / "linux_system_proxy_backup.json"

    proxy._kde_write("ProxyType", "0")

    assert proxy._kde_read()["ProxyType"] == "0"


def test_unsupported_on_non_linux(monkeypatch) -> None:
    monkeypatch.setattr("xray_fluent.linux_system_proxy.IS_LINUX", False)
    proxy = LinuxSystemProxy()
    assert not proxy.is_supported
    assert proxy.is_enabled() is False
    assert proxy.disable() is False


def test_gnome_snapshot_round_trips(monkeypatch) -> None:
    proxy = LinuxSystemProxy()
    proxy._backend = "gnome"
    proxy._backend_bin = "gsettings"
    calls: dict[str, str] = {}
    monkeypatch.setattr(
        proxy,
        "_gsettings_get",
        lambda schema, key: calls.get(f"{schema} {key}", ""),
    )
    written: list[tuple[str, str]] = []
    monkeypatch.setattr(
        proxy,
        "_gsettings_set",
        lambda schema, key, value: written.append((key, value)) or True,
    )

    calls["org.gnome.system.proxy mode"] = "'manual'"
    calls["org.gnome.system.proxy.http host"] = "'127.0.0.1'"

    snapshot = proxy._gnome_snapshot()
    proxy._gnome_restore(snapshot)

    assert any(key == "mode" and value == "'manual'" for key, value in written)
    assert any(key == "host" and value == "'127.0.0.1'" for key, value in written)
