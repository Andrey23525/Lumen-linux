from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from xray_fluent.linux_tun_firewall import LinuxTunFirewall


class FakeIptables:
    """Minimal iptables model keyed on (binary, chain, interface)."""

    def __init__(self) -> None:
        self.rules: set[tuple[str, str, str]] = set()
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
        self.calls.append(list(args))
        binary, operation, chain = args[0], args[1], args[2]
        interface = args[args.index("-i") + 1]
        key = (binary, chain, interface)
        if operation == "-I":
            self.rules.add(key)
            return subprocess.CompletedProcess(args, 0, "", "")
        if operation == "-D":
            if key not in self.rules:
                return subprocess.CompletedProcess(args, 1, "", "")
            self.rules.discard(key)
            return subprocess.CompletedProcess(args, 0, "", "")
        if operation == "-C":
            return subprocess.CompletedProcess(args, 0 if key in self.rules else 1, "", "")
        raise AssertionError(f"unexpected iptables operation {args}")


@pytest.fixture()
def fake_firewall(monkeypatch, tmp_path: Path) -> tuple[LinuxTunFirewall, FakeIptables]:
    fake = FakeIptables()
    monkeypatch.setattr("xray_fluent.linux_tun_firewall.IS_LINUX", True)
    monkeypatch.setattr("xray_fluent.linux_tun_firewall._is_privileged", lambda: True)
    monkeypatch.setattr(
        "xray_fluent.linux_tun_firewall.shutil.which",
        lambda name: f"/usr/sbin/{name}" if name in {"iptables", "ip6tables"} else None,
    )
    monkeypatch.setattr("xray_fluent.linux_tun_firewall._run", fake)
    return LinuxTunFirewall(state_file=tmp_path / "firewall.json"), fake


def test_enable_allows_tun_interface(fake_firewall) -> None:
    firewall, fake = fake_firewall

    assert firewall.enable("singbox_tun") is True
    assert fake.rules == {
        (binary, chain, "singbox_tun")
        for binary in ("iptables", "ip6tables")
        for chain in ("INPUT", "FORWARD")
    }
    assert firewall.interface == "singbox_tun"


def test_enable_is_idempotent(fake_firewall) -> None:
    firewall, fake = fake_firewall
    firewall.enable("singbox_tun")
    adds_before = len([call for call in fake.calls if call[1] == "-I"])

    assert firewall.enable("singbox_tun") is True
    adds_after = len([call for call in fake.calls if call[1] == "-I"])

    assert adds_after == adds_before
    assert len(fake.rules) == 4


def test_disable_removes_rules_and_state(fake_firewall) -> None:
    firewall, fake = fake_firewall
    firewall.enable("singbox_tun")

    firewall.disable()

    assert fake.rules == set()
    assert firewall.interface == ""
    assert not (fake_firewall[0]._state_file).exists()


def test_cleanup_stale_removes_rules_after_crash(fake_firewall) -> None:
    firewall, fake = fake_firewall
    firewall.enable("singbox_tun")

    recovered = LinuxTunFirewall(state_file=firewall._state_file)
    recovered.cleanup_stale()

    assert fake.rules == set()
    assert not firewall._state_file.exists()


def test_enable_switches_interface(fake_firewall) -> None:
    firewall, fake = fake_firewall
    firewall.enable("singbox_tun")

    firewall.enable("singbox_tun2")

    assert fake.rules == {
        (binary, chain, "singbox_tun2")
        for binary in ("iptables", "ip6tables")
        for chain in ("INPUT", "FORWARD")
    }


def test_enable_rejects_unsafe_interface(fake_firewall) -> None:
    firewall, fake = fake_firewall

    assert firewall.enable("tun0; rm -rf /") is False
    assert fake.calls == []


def test_missing_iptables_is_reported_not_raised(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("xray_fluent.linux_tun_firewall.IS_LINUX", True)
    monkeypatch.setattr("xray_fluent.linux_tun_firewall._is_privileged", lambda: True)
    monkeypatch.setattr("xray_fluent.linux_tun_firewall.shutil.which", lambda name: None)
    firewall = LinuxTunFirewall(state_file=tmp_path / "firewall.json")

    assert firewall.enable("singbox_tun") is False
    firewall.disable()


def test_non_root_is_noop(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("xray_fluent.linux_tun_firewall.IS_LINUX", True)
    monkeypatch.setattr("xray_fluent.linux_tun_firewall._is_privileged", lambda: False)
    monkeypatch.setattr(
        "xray_fluent.linux_tun_firewall._run",
        lambda *a, **k: pytest.fail("no firewall command may run without root"),
    )
    firewall = LinuxTunFirewall(state_file=tmp_path / "firewall.json")

    assert firewall.enable("singbox_tun") is False
    firewall.disable()


def test_non_linux_is_noop(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("xray_fluent.linux_tun_firewall.IS_LINUX", False)
    firewall = LinuxTunFirewall(state_file=tmp_path / "firewall.json")

    assert firewall.enable("singbox_tun") is False
    firewall.disable()
    firewall.cleanup_stale()


class FakeTunFirewall:
    is_supported = True

    def __init__(self) -> None:
        self.enabled: list[str] = []
        self.disabled = 0
        self.cleaned = 0

    def enable(self, interface: str) -> bool:
        self.enabled.append(interface)
        return True

    def disable(self) -> None:
        self.disabled += 1

    def cleanup_stale(self) -> None:
        self.cleaned += 1


def _manager():
    from xray_fluent.engines.singbox.manager import SingBoxManager

    return SingBoxManager()


def test_manager_allows_and_releases_tun_firewall(monkeypatch) -> None:
    manager = _manager()
    fake = FakeTunFirewall()
    monkeypatch.setattr(manager, "_linux_tun_firewall", fake)

    manager._allow_linux_tun_firewall("singbox_tun")
    manager._release_linux_tun_firewall()
    manager.cleanup_stale_tun_firewall()

    assert fake.enabled == ["singbox_tun"]
    assert fake.disabled == 1
    assert fake.cleaned == 1


def test_stop_releases_tun_firewall(monkeypatch) -> None:
    manager = _manager()
    fake = FakeTunFirewall()
    monkeypatch.setattr(manager, "_linux_tun_firewall", fake)

    assert manager.stop() is True
    assert fake.disabled == 1


def test_manager_firewall_failure_is_reported_not_raised(monkeypatch) -> None:
    manager = _manager()

    class BrokenFirewall(FakeTunFirewall):
        def enable(self, interface: str) -> bool:
            raise RuntimeError("no root")

        def disable(self) -> None:
            raise RuntimeError("no root")

    monkeypatch.setattr(manager, "_linux_tun_firewall", BrokenFirewall())

    manager._allow_linux_tun_firewall("singbox_tun")
    manager._release_linux_tun_firewall()
