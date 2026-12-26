//! User idle seconds via GetLastInputInfo (auto-lock).

#[cfg(windows)]
use windows::Win32::System::SystemInformation::GetTickCount;
#[cfg(windows)]
use windows::Win32::UI::Input::KeyboardAndMouse::{GetLastInputInfo, LASTINPUTINFO};

#[cfg(windows)]
pub fn idle_seconds() -> u32 {
    let mut info = LASTINPUTINFO {
        cbSize: std::mem::size_of::<LASTINPUTINFO>() as u32,
        dwTime: 0,
    };
    unsafe {
        if !GetLastInputInfo(&mut info).as_bool() {
            return 0;
        }
        let tick = GetTickCount();
        let elapsed = tick.saturating_sub(info.dwTime);
        elapsed / 1000
    }
}

#[cfg(not(windows))]
pub fn idle_seconds() -> u32 {
    0
}
