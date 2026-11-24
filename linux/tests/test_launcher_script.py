"""Guards for the Linux launcher script.

``linux/run.sh`` is frequently started as ``sh run.sh`` (dash on Debian and
Ubuntu), so bash-only syntax would abort it before the UI ever appears.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "run.sh"

BASHISMS = ("pipefail", "[[", "]]", "function ", "$RANDOM", "source ", "local ")


def _code_lines() -> list[str]:
    lines = []
    for raw in SCRIPT.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if stripped.startswith("#"):
            continue
        lines.append(raw.split("#", 1)[0])
    return lines


def test_launcher_declares_posix_shell():
    assert SCRIPT.read_text(encoding="utf-8").startswith("#!/bin/sh\n")


def test_launcher_has_no_bash_only_syntax():
    code = "\n".join(_code_lines())
    found = [token for token in BASHISMS if token in code]
    assert not found, f"bash-only syntax in run.sh: {found}"


def test_launcher_is_executable():
    assert os.access(SCRIPT, os.X_OK)


def test_launcher_passes_posix_syntax_check():
    result = subprocess.run(
        ["sh", "-n", str(SCRIPT)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
