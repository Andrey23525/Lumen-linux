"""Helpers shared by the Rust Windows packaging scripts.

Extracted from the retired Python/QML PyInstaller build; only the pieces used
by `build_rust.py` remain.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent

REPO_ROOT = ROOT.parent

APP_NAME = "Lumen"

DIST_DIR = ROOT / "dist"

APP_DIR = DIST_DIR / "Lumen"

PORTABLE_ZIP_PATH = DIST_DIR / f"{APP_NAME}-portable-windows-x64.zip"

INSTALLER_PATH = DIST_DIR / f"{APP_NAME}-Setup-windows-x64.exe"

CORE_DIR = ROOT / "core"

ZAPRET_DIR = ROOT / "zapret"

DATA_TEMPLATES_DIR = ROOT / "data" / "templates"

DROUTE_BUNDLE_DIR = ROOT / "data" / "external" / "droute"

INNO_SCRIPT = ROOT / "installer" / "Lumen.iss"

ASSETS_DIR = ROOT / "assets"

NOTICE_FILES = (REPO_ROOT / "LICENSE", REPO_ROOT / "NOTICE.md", REPO_ROOT / "README-RU.md", REPO_ROOT / "README.md")

LEGACY_CORE_FILES = ("tun2socks.exe",)

DROUTE_REQUIRED_FILES = (
    "droute.exe",
    "droute.exe.config",
    "LICENSE.txt",
    "SHA256SUMS.txt",
    "version.txt",
)

def _print(msg: str) -> None:
    print(f"[build-qml] {msg}", flush=True)

def _validate_droute_bundle(directory: Path = DROUTE_BUNDLE_DIR) -> str:
    missing = [name for name in DROUTE_REQUIRED_FILES if not (directory / name).is_file()]
    if missing:
        raise RuntimeError(f"Bundled droute is incomplete: {', '.join(missing)}")
    if (directory / "droute.exe").stat().st_size < 1024:
        raise RuntimeError("Bundled droute.exe is empty or damaged")
    version = (directory / "version.txt").read_text(encoding="utf-8").strip().lstrip("v")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise RuntimeError(f"Bundled droute version is invalid: {version or 'empty'}")
    checksum_lines = (directory / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
    for line in checksum_lines:
        expected, separator, relative_name = line.strip().partition("  ")
        if not separator or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise RuntimeError("Bundled droute checksum manifest is invalid")
        source = (directory / relative_name).resolve()
        try:
            source.relative_to(directory.resolve())
        except ValueError as exc:
            raise RuntimeError("Bundled droute checksum path escapes its directory") from exc
        if not source.is_file():
            raise RuntimeError(f"Bundled droute checksum target is missing: {relative_name}")
        actual = hashlib.sha256(source.read_bytes()).hexdigest()
        if actual != expected:
            raise RuntimeError(f"Bundled droute checksum mismatch: {relative_name}")
    return version

def _windows_path(path: Path) -> str:
    """Convert a repo path to a Windows path when running via WSL interop."""
    resolved = path.resolve()
    if os.name == "nt":
        return str(resolved)
    result = subprocess.run(
        ["wslpath", "-w", str(resolved)],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()

def _run(cmd: list[str], **kwargs) -> None:
    _print(f"> {' '.join(cmd)}")
    subprocess.run(cmd, check=True, **kwargs)

def _numeric_version(version: str) -> str:
    core, _, suffix = version.partition("-")
    parts = [p for p in core.split(".") if p.isdigit()][:3]
    while len(parts) < 3:
        parts.append("0")
    build = "".join(ch for ch in suffix if ch.isdigit()) or "0"
    return ".".join(parts) + "." + build

def _find_iscc() -> Path | None:
    candidates = [
        Path(os.environ.get("ISCC_PATH", "")),
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("ProgramFiles", "")) / "Inno Setup 6" / "ISCC.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    found = shutil.which("ISCC.exe") or shutil.which("iscc")
    return Path(found) if found else None

def _copy_tree_merge(src: Path, dst: Path) -> None:
    """Copy src tree into dst, overwriting files where possible and skipping locked ones."""
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        if "Zone.Identifier" in item.name or item.name.lower().endswith(".bak"):
            continue
        target = dst / item.name
        if item.is_dir():
            _copy_tree_merge(item, target)
        else:
            try:
                shutil.copy2(str(item), str(target))
            except PermissionError:
                _print(f"ERROR: Cannot replace locked build file: {target.name}")
                raise

def _remove_legacy_files(root: Path, names: tuple[str, ...]) -> None:
    for name in names:
        target = root / name
        if target.exists():
            try:
                target.unlink()
                _print(f"  removed legacy file: {target}")
            except PermissionError:
                _print(f"ERROR: Cannot remove legacy file {target} — is Lumen.exe still running?")
                raise SystemExit(1)

def _install_legacy_update_bridge(app_dir: Path = APP_DIR) -> Path:
    """Keep the portable package compatible with the updater shipped under the old name."""
    source = app_dir / f"{APP_NAME}.exe"
    if not source.is_file():
        raise RuntimeError(f"Main executable is missing: {source}")
    target = app_dir / "LumenKVN.exe"
    shutil.copy2(source, target)
    return target

def _validate_release_data_tree(app_dir: Path) -> None:
    # A previous portable run can leave private profiles in dist/data. Refuse
    # packaging; never delete user data to make a release succeed.
    data = app_dir / "data"
    if not data.exists():
        return
    if data.is_symlink() or data.is_junction():
        raise RuntimeError("Linked application data cannot be packaged")
    for item in data.rglob("*"):
        if item.is_symlink() or item.is_junction():
            raise RuntimeError("Linked application data cannot be packaged")
        if not item.is_file():
            continue
        relative = item.relative_to(data)
        if relative.parts[0] == "templates":
            source = DATA_TEMPLATES_DIR.joinpath(*relative.parts[1:])
        elif relative.parts[:2] == ("external", "droute"):
            source = DROUTE_BUNDLE_DIR.joinpath(*relative.parts[2:])
        else:
            raise RuntimeError("Personal or stale data found in build output; use a clean output directory. No user data was deleted.")
        if not source.is_file() or hashlib.sha256(item.read_bytes()).digest() != hashlib.sha256(source.read_bytes()).digest():
            raise RuntimeError("Unrecognized or modified data found in build output; packaging refused")

def _pack_zip(path: Path, app_dir: Path | None = None) -> None:
    app_dir = APP_DIR if app_dir is None else app_dir
    _validate_release_data_tree(app_dir)
    if path.exists():
        path.unlink()
    _print(f"Creating {path} ...")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
        for item in app_dir.rglob("*"):
            zf.write(item, item.relative_to(app_dir))

def pack_portable_zip(app_dir: Path | None = None, *, dist_dir: Path = DIST_DIR) -> None:
    app_dir = APP_DIR if app_dir is None else app_dir
    zip_path = dist_dir / PORTABLE_ZIP_PATH.name
    marker = app_dir / "portable"
    created_marker = not marker.exists()
    if created_marker:
        marker.write_text("", encoding="utf-8")
    try:
        _pack_zip(zip_path, app_dir)
    finally:
        if created_marker and marker.exists():
            marker.unlink()
    _print(f"Portable archive ready: {zip_path}")

def build_installer(
    app_dir: Path | None = None, version: str | None = None, *, dist_dir: Path = DIST_DIR
) -> None:
    app_dir = APP_DIR if app_dir is None else app_dir
    installer_path = dist_dir / INSTALLER_PATH.name
    _validate_release_data_tree(app_dir)
    iscc = _find_iscc()
    if iscc is None:
        raise SystemExit(
            "Inno Setup compiler not found. Install Inno Setup 6 or pass --no-installer."
        )
    if installer_path.exists():
        installer_path.unlink()
    version = _read_app_version() if version is None else version
    version_info = _numeric_version(version)
    source_dir = _windows_path(app_dir)
    output_dir = _windows_path(dist_dir)
    _run(
        [
            str(iscc),
            f"/DAppVersion={version}",
            f"/DVersionInfo={version_info}",
            f"/DSourceDir={source_dir}",
            f"/DOutputDir={output_dir}",
            "/DAppId={{9B0BE72A-7D80-4D43-9871-3A5F0DA0D9C6}",
            "/DAppNameValue=Lumen",
            "/DOutputBaseName=Lumen-Setup-windows-x64",
            _windows_path(INNO_SCRIPT),
        ],
        cwd=str(ROOT),
    )
    _print(f"Installer ready: {installer_path}")

def _read_app_version() -> str:
    import tomllib

    manifest = tomllib.loads((REPO_ROOT / "Cargo.toml").read_text(encoding="utf-8"))
    version = manifest.get("workspace", {}).get("package", {}).get("version")
    if not version:
        raise RuntimeError("workspace.package.version not found in Cargo.toml")
    return str(version)
