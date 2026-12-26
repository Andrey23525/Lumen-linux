//! Primary user locale via GetUserDefaultLocaleName.

#[cfg(windows)]
use windows::Win32::Globalization::GetUserDefaultLocaleName;

#[cfg(windows)]
pub fn system_language() -> String {
    let mut buf = [0u16; 85];
    let len = unsafe { GetUserDefaultLocaleName(&mut buf) };
    if len <= 1 {
        return String::new();
    }
    String::from_utf16_lossy(&buf[..(len - 1) as usize]).to_lowercase()
}

/// On POSIX take the locale from the environment, matching the desktop's
/// primary language selection.
#[cfg(not(windows))]
pub fn system_language() -> String {
    for name in ["LC_ALL", "LC_MESSAGES", "LANG"] {
        if let Ok(value) = std::env::var(name) {
            let value = value.trim();
            if !value.is_empty() {
                let value = value.split('.').next().unwrap_or(value);
                return value.replace('_', "-").to_lowercase();
            }
        }
    }
    String::new()
}
