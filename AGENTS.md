# Repository Guidelines

## Project Structure & Module Organization

Lumen is a multi-platform application supporting Windows, Linux and Android:
- **`domain/`**: Shared Rust domain crate `lumen-domain` (models, link parsing, routing, subscriptions, storage, diagnostics, updates).
- **`rust/`**: Rust/egui desktop workspace crates (`lumen-platform`, `lumen-engines`, `lumen-app`, `lumen-ui`) used by Windows and Linux.
- **`windows/`**: Windows packaging, resources, and the legacy Python/PyQt6 QML reference client (`run_qml.py`, `xray_fluent/`).
- **`linux/`**: Linux packaging (`run_qml.py`, `run.sh`, `.desktop`, AppImage/deb) and legacy Python launcher for the reference client.
- **`android/`**: Android Jetpack Compose native client (`:app`, `:ui`, `:core:config`, `:core:database`, `:core:engine`, `:core:vpn`).

### Desktop Client (Rust workspace)
The Rust entry point is `cargo run --release -p lumen-ui --bin Lumen` from the repository root. The shared domain crate lives in `domain/`; platform-specific code is behind `cfg` in `rust/crates/lumen-platform`, proxy/TUN orchestration in `rust/crates/lumen-engines`, application services in `rust/crates/lumen-app`, and the egui interface in `rust/crates/lumen-ui`. Python sources remain only as the reference/migration client until parity is complete.

### Android Client (`android/`)
Modular Jetpack Compose application built with Kotlin, Room DB, sing-box extended Go core, and Android VpnService.
- `:app`: Android application module, navigation, and viewmodels.
- `:ui`: Jetpack Compose UI components, design tokens, and screens.
- `:core:config`: Link parsing, AmneziaWG metadata normalization, sing-box and Xray config builders.
- `:core:database`: Room DB entities, DAOs, and migrations.
- `:core:engine`: Dual-engine manager and sing-box native driver interface.
- `:core:vpn`: Android `VpnService` implementation, split tunneling, and QS Tile service.

## Build, Test, and Development Commands

### Windows
```powershell
cd windows
pip install -r requirements.txt
python run_qml.py
pytest
python build_qml.py
```

### Linux
```bash
cargo run --release -p lumen-ui --bin Lumen
./linux/packaging/build_appimage.sh
./linux/packaging/build_deb.sh
```

### Android
```powershell
cd android
./gradlew assembleDebug
```

## Coding Style & Naming Conventions

- **Python (Windows)**: 4-space indentation, type hints, `snake_case` for functions/modules, `PascalCase` for classes and QML models.
- **Kotlin (Android)**: Standard Android Kotlin conventions, Jetpack Compose idiomatic state handling, `@Immutable` UI models, coroutine `StateFlow` streams.

## Commit Guidelines

Use Conventional Commit style subjects, for example `feat(android): add native domain routing screen`, `feat(repo): organize client modules into android and windows`, `chore: release version 1.8.1`.

## Version Releases & "What's New" Guidelines

When bumping the application version (`APP_VERSION`):
1. **Version constant**: Update `APP_VERSION` in `windows/xray_fluent/constants.py`.
2. **Release notes ("What's new")**: Add curated notes for the new version in `windows/xray_fluent/release_notes.py`:
   - An entry in `RELEASE_NOTES[APP_VERSION]` with 3–4 concise bullet points (`glyph`, `title`, `text`).
   - Keep titles and descriptions brief and minimal.
   - Use Segoe Fluent Icons glyph codes (e.g. `\uEC05`, `\uE80F`).
3. **Localizations**: Add translations for all new note titles and descriptions into `windows/xray_fluent/locales/{en,fa,zh}.json`.
4. **Changelog**: Add a release section to `CHANGELOG.md` with the compare link ending in `...v{APP_VERSION}`.
5. **Tests**: Update `windows/tests/test_release_notes.py` (`test_current_release_has_curated_notes` and other assertions) to match the new version and verify with `pytest`.
