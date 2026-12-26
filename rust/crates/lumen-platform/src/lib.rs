//! Windows platform integration primitives shared by all Lumen crates.

pub mod dpapi;
pub mod icmp;
pub mod idle;
pub mod linux_tun_firewall;
pub mod inet_settings;
pub mod network_monitor;
pub mod network_route_context;
pub mod os_info;
pub mod power_reconnect;
pub mod process_conflicts;
pub mod process_traffic_collector;
#[cfg(windows)]
pub mod proxy_manager;
#[cfg(not(windows))]
#[path = "proxy_manager_linux.rs"]
pub mod proxy_manager;
pub mod route_leases;
pub mod runtime_priority;
#[cfg(windows)]
pub mod single_instance;
#[cfg(not(windows))]
#[path = "single_instance_linux.rs"]
pub mod single_instance;
pub mod startup;
pub mod subprocess;
pub mod system_language;
pub mod win_proc_monitor;
pub mod win_process_list;
pub mod windows_network;

/// Lowercased primary user locale ("ru", "fa", "zh", ...).
pub use system_language::system_language;
pub use idle::idle_seconds;
pub use subprocess::{CREATE_NO_WINDOW, decode_output, hidden_command, run_text, run_text_owned};

/// Mark a downloaded core binary runnable on POSIX systems.
pub fn ensure_executable(path: &std::path::Path) {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        if let Ok(metadata) = std::fs::metadata(path) {
            let mut permissions = metadata.permissions();
            let mode = permissions.mode();
            if mode & 0o111 != 0o111 {
                permissions.set_mode(mode | 0o111);
                let _ = std::fs::set_permissions(path, permissions);
            }
        }
    }
    #[cfg(not(unix))]
    let _ = path;
}
