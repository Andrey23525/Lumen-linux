"""Linux launcher for the Lumen desktop client.

Lumen's desktop client is a single shared Python/PyQt6 codebase (it lives in
``windows/xray_fluent`` — the folder name is historical and means "desktop").
This thin launcher just adds that shared package to ``sys.path`` and starts the
QML application, so Linux needs no copy of the client code.

Run it directly from source:

    python run_qml.py
"""
from __future__ import annotations

import sys
from pathlib import Path

# The shared desktop client package lives one level up, under ``windows/``.
_DESKTOP_ROOT = Path(__file__).resolve().parent.parent / "windows"
if str(_DESKTOP_ROOT) not in sys.path:
    sys.path.insert(0, str(_DESKTOP_ROOT))

from xray_fluent.qml_app.main_qml import main  # noqa: E402


if __name__ == "__main__":
    raise SystemExit(int(main()))
