from __future__ import annotations

from pathlib import Path

import pytest

from xray_fluent.linux_system_proxy import LinuxSystemProxy


@pytest.fixture(autouse=True)
def _silence_kio_signal(monkeypatch) -> None:
    # Never touch the session bus from unit tests.
    monkeypatch.setattr("xray_fluent.linux_system_proxy.shutil.which", lambda name: None)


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
    assert config["ReversedException"] == "0"
    # Full proxy URLs: libproxy's config-kde drops scheme-less "host port"
    # values, so anything else leaves KDE clients on a direct connection.
    assert config["httpProxy"] == "http://127.0.0.1:10808"
    assert config["httpsProxy"] == "http://127.0.0.1:10808"
    assert config["ftpProxy"] == "ftp://127.0.0.1:10808"
    assert config["socksProxy"] == "socks://127.0.0.1:10808"
    assert config["Proxy Config Script"] == ""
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


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("http://127.0.0.1:10808", "127.0.0.1"),
        ("socks://127.0.0.1:10808", "127.0.0.1"),
        ("127.0.0.1 10808", "127.0.0.1"),
        ("127.0.0.1:10808", "127.0.0.1"),
        ("'127.0.0.1'", "127.0.0.1"),
        ("http=127.0.0.1:10808", "127.0.0.1"),
        ("http://127.0.0.1:10808,localhost", "127.0.0.1"),
    ],
)
def test_endpoint_host_parses_stored_proxy_spellings(value: str, expected: str) -> None:
    assert LinuxSystemProxy._endpoint_host(value) == expected


def test_lumen_proxy_value_detects_url_form() -> None:
    proxy = LinuxSystemProxy()
    assert proxy._is_lumen_proxy_value("http://127.0.0.1:10808")
    assert proxy._is_lumen_proxy_value("socks://127.0.0.1:10808")
    assert not proxy._is_lumen_proxy_value("http://10.0.0.9:3128")
    assert not proxy._is_lumen_proxy_value("")


def test_kde_notify_kio_sends_reparse_signal(monkeypatch) -> None:
    import subprocess

    calls: list[list[str]] = []
    monkeypatch.setattr("xray_fluent.linux_system_proxy.shutil.which", lambda name: "/usr/bin/dbus-send")
    monkeypatch.setattr(
        "xray_fluent.linux_system_proxy._run",
        lambda args, **kwargs: calls.append(args) or subprocess.CompletedProcess(args, 0),
    )

    LinuxSystemProxy()._notify_kio()

    assert calls
    assert calls[0][0] == "/usr/bin/dbus-send"
    assert "org.kde.KIO.Scheduler.reparseSlaveConfiguration" in calls[0]


def test_kde_enable_notifies_kio(tmp_path: Path, monkeypatch) -> None:
    proxy = _kde_proxy(tmp_path, monkeypatch)
    notified: list[str] = []
    monkeypatch.setattr(proxy, "_notify_kio", lambda: notified.append("enable"))

    proxy.enable(10809, 10808, bypass_lan=False)

    assert notified == ["enable"]


def test_kde_disable_detects_url_form_lumen_backup(tmp_path: Path, monkeypatch) -> None:
    proxy = _kde_proxy(tmp_path, monkeypatch)
    poisoned = {
        "ProxyType": "1",
        "httpProxy": "http://127.0.0.1:10808",
        "httpsProxy": "http://127.0.0.1:10808",
        "ftpProxy": "ftp://127.0.0.1:10808",
        "socksProxy": "socks://127.0.0.1:10808",
        "NoProxyFor": "localhost",
    }
    proxy._persist_backup(poisoned)
    proxy._kde_enable(10808, False)

    assert proxy.disable() is True
    assert proxy._kde_read()["ProxyType"] == "0"
    assert proxy._kde_read()["httpProxy"] == ""
    assert not proxy._backup_file.exists()


def test_kde_disable_keeps_original_enabled_proxy(tmp_path: Path, monkeypatch) -> None:
    proxy = _kde_proxy(tmp_path, monkeypatch)
    proxy._kde_write("ProxyType", "1")
    proxy._kde_write("httpProxy", "http://10.0.0.9:3128")

    proxy.enable(10809, 10808, bypass_lan=True)
    assert proxy.disable() is True

    config = proxy._kde_read()
    # The user's active proxy is restored, not replaced with a direct mode...
    assert config["ProxyType"] == "1"
    assert config["httpProxy"] == "http://10.0.0.9:3128"
    # ...and no Lumen loopback keys survive the restore.
    assert config["httpsProxy"] == ""
    assert config["socksProxy"] == ""
    assert config["ftpProxy"] == ""


def test_kde_read_accepts_root_level_keys(tmp_path: Path, monkeypatch) -> None:
    proxy = _kde_proxy(tmp_path, monkeypatch)
    (tmp_path / "kioslaverc").write_text(
        "ProxyUrlDisplayFlags=15\n"
        "\n"
        "[Proxy Settings]\n"
        "ProxyType=1\n"
        "httpProxy=http://127.0.0.1:10808\n",
        encoding="utf-8",
    )

    assert proxy.is_enabled()
    assert proxy._kde_read()["httpProxy"] == "http://127.0.0.1:10808"


def test_kde_direct_write_preserves_unrelated_config(tmp_path: Path, monkeypatch) -> None:
    proxy = _kde_proxy(tmp_path, monkeypatch)
    config = tmp_path / "kioslaverc"
    config.write_text(
        "GlobalKey=1\n"
        "\n"
        "[Proxy Settings]\n"
        "ProxyType=0\n"
        "\n"
        "[Other]\n"
        "Key=Value\n",
        encoding="utf-8",
    )

    proxy._kde_write_direct("httpProxy", "http://127.0.0.1:10808")

    text = config.read_text(encoding="utf-8")
    assert "GlobalKey=1" in text
    assert "Key=Value" in text
    assert proxy._kde_read()["httpProxy"] == "http://127.0.0.1:10808"
    assert proxy._kde_read()["ProxyType"] == "0"


def test_kde_disable_reports_failure_when_restore_is_rejected(tmp_path: Path, monkeypatch) -> None:
    proxy = _kde_proxy(tmp_path, monkeypatch)
    proxy.enable(10809, 10808, bypass_lan=True)
    monkeypatch.setattr(proxy, "_kde_write", lambda key, value: None)

    assert proxy.disable() is False


def test_kde_roundtrip_keeps_real_kconfig_layout(tmp_path: Path, monkeypatch) -> None:
    proxy = _kde_proxy(tmp_path, monkeypatch)
    config = tmp_path / "kioslaverc"
    config.write_text(
        "ProxyUrlDisplayFlags=15\n"
        "\n"
        "[Proxy Settings]\n"
        "Authmode=0\n"
        "ProxyType=1\n"
        "httpProxy=http://10.0.0.9:3128\n",
        encoding="utf-8",
    )

    proxy.enable(10809, 10808, bypass_lan=True)
    assert proxy.is_enabled()

    assert proxy.disable() is True
    restored = proxy._kde_read()
    assert restored["ProxyType"] == "1"
    assert restored["httpProxy"] == "http://10.0.0.9:3128"
    assert restored["socksProxy"] == ""
    assert "ProxyUrlDisplayFlags=15" in config.read_text(encoding="utf-8")
