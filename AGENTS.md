# Repository Guidelines

## Before Work

Read the current documents in `docs/` before starting work. At minimum read
`docs/ARCHITECTURE.md` for the current Rust workspace layout, data flow and
platform boundaries. Keep the architecture document updated when structure,
module ownership or platform behavior changes. `docs/` is ignored by git and
contains local working documents.

## Project Structure & Module Organization

Lumen is a multi-platform application supporting Windows, Linux and Android:
- **`domain/`**: Shared Rust domain crate `lumen-domain` (models, link parsing, routing, subscriptions, storage, diagnostics, updates).
- **`rust/`**: Rust/egui desktop workspace crates (`lumen-platform`, `lumen-engines`, `lumen-app`, `lumen-ui`) used by Windows and Linux.
- **`windows/`**: Windows packaging scripts, installer, resources and bundled-engine assets for the Rust client.
- **`linux/`**: Linux packaging (`.desktop`, AppImage/deb scripts) for the Rust client.
- **`android/`**: Android Jetpack Compose native client (`:app`, `:ui`, `:core:config`, `:core:database`, `:core:engine`, `:core:vpn`).

### Desktop Client (Rust workspace)
The Rust entry point is `cargo run --release -p lumen-ui --bin Lumen` from the repository root. The shared domain crate lives in `domain/`; platform-specific code is behind `cfg` in `rust/crates/lumen-platform`, proxy/TUN orchestration in `rust/crates/lumen-engines`, application services in `rust/crates/lumen-app`, and the egui interface in `rust/crates/lumen-ui`. The legacy Python/PyQt/QML client has been removed after parity; Rust is the only desktop client.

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
python build.py
cargo test --locked --workspace --lib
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

- **Rust (desktop)**: Workspace crates in `domain/` and `rust/crates/`; `snake_case`, `PascalCase` for types, preserve the crate/module split.
- **Python (packaging)**: Packaging scripts under `windows/` only; 4-space indentation and type hints.
- **Kotlin (Android)**: Standard Android Kotlin conventions, Jetpack Compose idiomatic state handling, `@Immutable` UI models, coroutine `StateFlow` streams.

## Commit Guidelines

Use Conventional Commit style subjects, for example `feat(android): add native domain routing screen`, `feat(repo): organize client modules into android and windows`, `chore: release version 1.8.1`.

## Version Releases & "What's New" Guidelines

When bumping the application version (`APP_VERSION`):
1. **Version constant**: Update `version` in `[workspace.package]` in `Cargo.toml` and the fallback `APP_VERSION` in `domain/src/constants.rs`.
2. **Release notes ("What's new")**: Add curated notes for the new version in `domain/src/release_notes.rs`:
   - An entry in `RELEASE_NOTES` with 3–4 concise bullet points (`glyph`, `title`, `text`).
   - Keep titles and descriptions brief and minimal.
   - Use Segoe Fluent Icons glyph codes (e.g. `\uEC05`, `\uE80F`).
3. **Localizations**: Add translations for all new note titles and descriptions into `domain/locales/{en,fa,zh}.json`.
4. **Changelog**: Add a release section to `CHANGELOG.md` with the compare link ending in `...v{APP_VERSION}`.
5. **Tests**: Update `domain/src/release_notes.rs` tests to match the new version and verify with `cargo test --locked --workspace --lib`.
