#!/bin/sh
# Convenience wrapper: create a local venv (once) and launch Lumen on Linux.
#
# Keep this file POSIX sh: it is frequently started as `sh run.sh` (dash on
# Debian/Ubuntu), where bash-only syntax such as `set -o pipefail` or `[[ ]]`
# aborts the script before the UI ever appears.
set -eu

cd "$(dirname "$0")"

PYTHON="${PYTHON:-python3}"
VENV=".venv"

if ! command -v "$PYTHON" >/dev/null 2>&1; then
    echo "[lumen] python interpreter not found: $PYTHON" >&2
    exit 1
fi

if [ ! -x "$VENV/bin/python" ]; then
    echo "[lumen] creating virtual environment at $VENV"
    "$PYTHON" -m venv "$VENV"
    # Run pip through the interpreter: the pip shim's shebang breaks as soon as
    # the project directory is moved or the venv was created elsewhere.
    "$VENV/bin/python" -m pip install --upgrade pip
    "$VENV/bin/python" -m pip install -r requirements.txt
fi

# TUN/root features are not part of the Linux baseline; run as the normal user.
exec "$VENV/bin/python" run_qml.py "$@"
