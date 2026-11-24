from __future__ import annotations

from pathlib import Path

import pytest

from xray_fluent import platform_support


def test_core_executable_name_windows() -> None:
    assert platform_support.core_executable_name("xray") == (
        "xray.exe" if platform_support.IS_WINDOWS else "xray"
    )
    assert platform_support.core_executable_name("sing-box") == (
        "sing-box.exe" if platform_support.IS_WINDOWS else "sing-box"
    )


def test_xray_and_singbox_names_match_platform() -> None:
    assert platform_support.xray_executable_name().endswith(
        platform_support.EXECUTABLE_SUFFIX
    )
    assert platform_support.singbox_executable_name().endswith(
        platform_support.EXECUTABLE_SUFFIX
    )


def test_machine_arch_maps_known_tokens() -> None:
    # The mapping is pure; test it without depending on the host arch.
    original = platform_support._platform.machine
    try:
        platform_support._platform.machine = lambda: "x86_64"
        assert platform_support.machine_arch() == "amd64"
        platform_support._platform.machine = lambda: "aarch64"
        assert platform_support.machine_arch() == "arm64"
        platform_support._platform.machine = lambda: "armv7l"
        assert platform_support.machine_arch() == "armv7"
    finally:
        platform_support._platform.machine = original


def test_ensure_executable_sets_exec_bit_on_posix(tmp_path: Path) -> None:
    if platform_support.IS_WINDOWS:
        pytest.skip("executable bit is a POSIX concept")
    target = tmp_path / "sing-box"
    target.write_bytes(b"fake-binary")
    target.chmod(0o644)
    platform_support.ensure_executable(target)
    assert target.stat().st_mode & 0o111
