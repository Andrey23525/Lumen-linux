//! Let sing-box's Linux TUN interface through the host firewall.
//!
//! Port of `windows/xray_fluent/linux_tun_firewall.py`: temporary ACCEPT
//! rules for the TUN interface, persisted so an interrupted session can be
//! cleaned up on the next start.

use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde_json::{Value, json};

const FIREWALL_COMMENT: &str = "lumen-tun";
const MAX_DUPLICATE_RULES: usize = 4;
const FAMILIES: &[(&str, &[&str])] = &[
    ("iptables", &["INPUT", "FORWARD"]),
    ("ip6tables", &["INPUT", "FORWARD"]),
];

pub struct LinuxTunFirewall {
    state_file: PathBuf,
    interface: Mutex<String>,
}

fn supported() -> bool {
    cfg!(target_os = "linux")
}

fn is_privileged() -> bool {
    supported() && crate::startup::is_process_elevated()
}

fn safe_interface(interface: &str) -> bool {
    let interface = interface.trim();
    !interface.is_empty()
        && interface.len() <= 32
        && interface
            .chars()
            .all(|ch| ch.is_ascii_alphanumeric() || matches!(ch, '_' | '.' | '-'))
}

fn which(name: &str) -> bool {
    std::env::var_os("PATH")
        .map(|path| {
            std::env::split_paths(&path)
                .map(|dir| dir.join(name))
                .any(|candidate| candidate.is_file())
        })
        .unwrap_or(false)
}

fn run(args: &[String]) -> Option<crate::subprocess::CompletedProcess> {
    crate::subprocess::run_text_owned(args, 5.0, false).ok()
}

fn rule_args(interface: &str) -> Vec<String> {
    vec![
        "-i".into(),
        interface.into(),
        "-m".into(),
        "comment".into(),
        "--comment".into(),
        FIREWALL_COMMENT.into(),
        "-j".into(),
        "ACCEPT".into(),
    ]
}

fn has_rule(binary: &str, chain: &str, interface: &str) -> bool {
    let mut args = vec![binary.to_string(), "-C".into(), chain.to_string()];
    args.extend(rule_args(interface));
    run(&args).is_some_and(|result| result.returncode == 0)
}

fn add_rule(binary: &str, chain: &str, interface: &str) -> bool {
    if has_rule(binary, chain, interface) {
        return true;
    }
    let mut args = vec![binary.to_string(), "-I".into(), chain.to_string(), "1".into()];
    args.extend(rule_args(interface));
    run(&args).is_some_and(|result| result.returncode == 0)
}

fn remove_rule(binary: &str, chain: &str, interface: &str) {
    for _ in 0..MAX_DUPLICATE_RULES {
        let mut args = vec![binary.to_string(), "-D".into(), chain.to_string()];
        args.extend(rule_args(interface));
        if !run(&args).is_some_and(|result| result.returncode == 0) {
            return;
        }
    }
}

fn binaries() -> Vec<&'static str> {
    FAMILIES
        .iter()
        .map(|(binary, _)| *binary)
        .filter(|binary| which(binary))
        .collect()
}

fn apply(interface: &str) -> bool {
    let binaries = binaries();
    if binaries.is_empty() {
        return false;
    }
    let mut applied = true;
    for binary in binaries {
        let chains = FAMILIES
            .iter()
            .find(|(name, _)| *name == binary)
            .map(|(_, chains)| *chains)
            .unwrap_or(&[]);
        for chain in chains {
            applied = add_rule(binary, chain, interface) && applied;
        }
    }
    applied
}

fn remove(interface: &str) {
    if interface.is_empty() {
        return;
    }
    for binary in binaries() {
        let chains = FAMILIES
            .iter()
            .find(|(name, _)| *name == binary)
            .map(|(_, chains)| *chains)
            .unwrap_or(&[]);
        for chain in chains {
            remove_rule(binary, chain, interface);
        }
    }
}

impl LinuxTunFirewall {
    pub fn new(runtime_dir: &Path) -> Self {
        Self {
            state_file: runtime_dir.join("linux_tun_firewall.json"),
            interface: Mutex::new(String::new()),
        }
    }

    pub fn is_supported(&self) -> bool {
        supported()
    }

    fn load_persisted_interface(&self) -> String {
        let Ok(text) = fs::read_to_string(&self.state_file) else {
            return String::new();
        };
        let Ok(value) = serde_json::from_str::<Value>(&text) else {
            return String::new();
        };
        let interface = value
            .get("interface")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .trim()
            .to_string();
        safe_interface(&interface).then_some(interface).unwrap_or_default()
    }

    fn persist_interface(&self, interface: &str) {
        if interface.is_empty() {
            let _ = fs::remove_file(&self.state_file);
            return;
        }
        if let Some(parent) = self.state_file.parent() {
            let _ = fs::create_dir_all(parent);
        }
        let _ = fs::write(
            &self.state_file,
            json!({"interface": interface}).to_string(),
        );
    }

    /// Allow `interface` through the host firewall while TUN is active.
    pub fn enable(&self, interface: &str) -> bool {
        if !self.is_supported() || !is_privileged() {
            return false;
        }
        let interface = interface.trim();
        if !safe_interface(interface) {
            return false;
        }
        let mut state = self.interface.lock().unwrap_or_else(|e| e.into_inner());
        let persisted = self.load_persisted_interface();
        if !persisted.is_empty() && persisted != interface {
            remove(&persisted);
        }
        if !state.is_empty() && state.as_str() != interface {
            remove(&state);
        }
        *state = interface.to_string();
        self.persist_interface(interface);
        apply(interface)
    }

    /// Remove Lumen's firewall rules after TUN stops.
    pub fn disable(&self) {
        if !self.is_supported() || !is_privileged() {
            return;
        }
        let mut state = self.interface.lock().unwrap_or_else(|e| e.into_inner());
        let persisted = self.load_persisted_interface();
        let current = state.clone();
        remove(&current);
        if persisted != current {
            remove(&persisted);
        }
        state.clear();
        self.persist_interface("");
    }

    /// Remove rules left behind by an interrupted previous session.
    pub fn cleanup_stale(&self) {
        if !self.is_supported() || !is_privileged() {
            return;
        }
        let mut state = self.interface.lock().unwrap_or_else(|e| e.into_inner());
        let persisted = self.load_persisted_interface();
        if persisted.is_empty() {
            return;
        }
        remove(&persisted);
        state.clear();
        self.persist_interface("");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn interface_names_are_restricted() {
        assert!(safe_interface("singbox_tun"));
        assert!(safe_interface("lumen-tun.1"));
        assert!(!safe_interface(""));
        assert!(!safe_interface("tun;rm -rf /"));
        assert!(!safe_interface("a".repeat(33).as_str()));
    }

    #[test]
    fn rule_targets_input_and_forward_with_lumen_comment() {
        let args = rule_args("singbox_tun");
        assert_eq!(args[0], "-i");
        assert_eq!(args[1], "singbox_tun");
        assert!(args.windows(2).any(|pair| pair == ["--comment", "lumen-tun"]));
        assert_eq!(args.last().map(String::as_str), Some("ACCEPT"));
        assert_eq!(FAMILIES.len(), 2);
    }
}
