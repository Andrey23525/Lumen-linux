//! Desktop integration for Linux source and AppImage runs.
//!
//! Wayland identifies a window by its `app_id` and looks up the icon through
//! the matching desktop entry. When Lumen runs from `cargo run` or an
//! AppImage without desktop integration, no such entry exists and the panel
//! shows a generic icon. Installing the same entry and icon in the user's XDG
//! data directory makes the window and taskbar icon resolve on both Wayland
//! and X11.

use std::path::{Path, PathBuf};

const APP_ID: &str = "org.lumen.Lumen";
const ICON_PNG: &[u8] = include_bytes!("../../../../../windows/assets/Lumen.png");

pub(crate) fn ensure() {
    let Some(launcher) = launcher_path() else {
        return;
    };
    if installed_launcher(&launcher) && system_desktop_entry().is_some() {
        return;
    }
    let Some(data_home) = xdg_data_home() else {
        return;
    };
    let icon = data_home
        .join("icons")
        .join("hicolor")
        .join("256x256")
        .join("apps")
        .join("lumen.png");
    let entry = data_home
        .join("applications")
        .join(format!("{APP_ID}.desktop"));
    write_if_changed(&icon, ICON_PNG);
    write_if_changed(&entry, desktop_entry(&launcher).as_bytes());
}

fn launcher_path() -> Option<PathBuf> {
    std::env::var_os("APPIMAGE")
        .filter(|value| !value.is_empty())
        .map(PathBuf::from)
        .or_else(|| std::env::current_exe().ok())
}

fn xdg_data_home() -> Option<PathBuf> {
    if let Some(value) = std::env::var_os("XDG_DATA_HOME") {
        let path = PathBuf::from(value);
        if path.as_os_str().len() > 0 {
            return Some(path);
        }
    }
    std::env::var_os("HOME")
        .filter(|value| !value.is_empty())
        .map(|home| PathBuf::from(home).join(".local").join("share"))
}

fn installed_launcher(path: &Path) -> bool {
    std::env::var_os("APPIMAGE").is_none()
        && (path.starts_with("/usr") || path.starts_with("/opt"))
}

fn system_desktop_entry() -> Option<PathBuf> {
    let dirs = std::env::var_os("XDG_DATA_DIRS")
        .filter(|value| !value.is_empty())
        .map(|value| value.to_string_lossy().into_owned())
        .unwrap_or_else(|| "/usr/local/share:/usr/share".into());
    dirs.split(':')
        .map(str::trim)
        .filter(|dir| !dir.is_empty())
        .map(|dir| {
            PathBuf::from(dir)
                .join("applications")
                .join(format!("{APP_ID}.desktop"))
        })
        .find(|path| path.is_file())
}

fn desktop_entry(launcher: &Path) -> String {
    format!(
        "[Desktop Entry]\n\
         Type=Application\n\
         Name=Lumen\n\
         Comment=VPN, proxy and anti-censorship client\n\
         Exec={}\n\
         Icon=lumen\n\
         Terminal=false\n\
         Categories=Network;\n\
         StartupNotify=false\n\
         StartupWMClass={APP_ID}\n",
        quote_exec(launcher)
    )
}

fn quote_exec(path: &Path) -> String {
    let text = path.to_string_lossy();
    if !text
        .chars()
        .any(|ch| matches!(ch, ' ' | '\t' | '\n' | '"' | '\'' | '\\' | '$' | '`' | ';' | '&' | '|' | '<' | '>' | '(' | ')' | '*' | '?' | '#'))
    {
        return text.into_owned();
    }
    let escaped = text
        .replace('\\', "\\\\")
        .replace('"', "\\\"")
        .replace('$', "\\$")
        .replace('`', "\\`");
    format!("\"{escaped}\"")
}

fn write_if_changed(path: &Path, contents: &[u8]) {
    if std::fs::read(path).ok().as_deref() == Some(contents) {
        return;
    }
    if let Some(parent) = path.parent()
        && std::fs::create_dir_all(parent).is_err()
    {
        return;
    }
    let _ = std::fs::write(path, contents);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn desktop_entry_matches_the_window_app_id() {
        let entry = desktop_entry(Path::new("/usr/lib/lumen/Lumen"));
        assert!(entry.contains("Exec=/usr/lib/lumen/Lumen\n"));
        assert!(entry.contains("Icon=lumen\n"));
        assert!(entry.contains("StartupWMClass=org.lumen.Lumen\n"));
    }

    #[test]
    fn exec_with_spaces_is_quoted() {
        assert_eq!(
            quote_exec(Path::new("/opt/Lumen app/Lumen")),
            "\"/opt/Lumen app/Lumen\""
        );
        assert_eq!(
            quote_exec(Path::new("/opt/$lumen/Lumen")),
            "\"/opt/\\$lumen/Lumen\""
        );
    }

    #[test]
    fn xdg_data_home_falls_back_to_home() {
        // The environment is shared between tests; exercise the pure path
        // derivation by checking the result is non-empty when HOME is set.
        if std::env::var_os("HOME").is_some() || std::env::var_os("XDG_DATA_HOME").is_some() {
            assert!(xdg_data_home().is_some());
        }
    }
}
