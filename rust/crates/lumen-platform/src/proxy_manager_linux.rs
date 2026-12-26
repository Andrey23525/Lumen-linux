//! Linux system-proxy control for GNOME (gsettings) and KDE (kioslaverc).
//!
//! Port of `windows/xray_fluent/linux_system_proxy.py`. The manager keeps a
//! recovery receipt next to the runtime files and restores the user's original
//! desktop settings after a session or a crash.

use std::collections::BTreeMap;
use std::env;
use std::fs::{self, File, OpenOptions};
use std::path::PathBuf;
use std::process::{Command, Output};
use std::sync::Mutex;

use anyhow::{Result, bail, ensure};
use serde::{Deserialize, Serialize};

const PROXY_HOST: &str = "127.0.0.1";
const GNOME_KEYS: &[(&str, &str)] = &[
    ("org.gnome.system.proxy", "mode"),
    ("org.gnome.system.proxy.http", "host"),
    ("org.gnome.system.proxy.http", "port"),
    ("org.gnome.system.proxy.https", "host"),
    ("org.gnome.system.proxy.https", "port"),
    ("org.gnome.system.proxy.socks", "host"),
    ("org.gnome.system.proxy.socks", "port"),
    ("org.gnome.system.proxy", "ignore-hosts"),
];
const KDE_GROUP: &str = "Proxy Settings";
const KDE_FILE: &str = "kioslaverc";
const KDE_PROXY_KEYS: &[(&str, &str)] = &[
    ("httpProxy", "http"),
    ("httpsProxy", "http"),
    ("ftpProxy", "ftp"),
    ("socksProxy", "socks"),
];
const KDE_MANAGED_DEFAULTS: &[(&str, &str)] = &[
    ("ProxyType", "0"),
    ("ReversedException", "0"),
    ("httpProxy", ""),
    ("httpsProxy", ""),
    ("ftpProxy", ""),
    ("socksProxy", ""),
    ("NoProxyFor", ""),
    ("Proxy Config Script", ""),
];
const KIO_REPARSE_SIGNAL: &[&str] = &[
    "--type=signal",
    "/KIO/Scheduler",
    "org.kde.KIO.Scheduler.reparseSlaveConfiguration",
    "string:",
];
const LOCAL_IGNORE_HOSTS: &[&str] = &["localhost", "127.0.0.0/8", "::1"];
const LAN_BYPASS_IGNORE_HOSTS: &[&str] = &[
    "localhost",
    "127.0.0.0/8",
    "::1",
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "*.local",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Backend {
    Gnome,
    Kde,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
#[serde(transparent)]
struct Snapshot(BTreeMap<String, String>);

fn run(args: &[&str]) -> Option<Output> {
    Command::new(args[0]).args(&args[1..]).output().ok()
}

fn which(name: &str) -> Option<String> {
    let path = env::var_os("PATH")?;
    for dir in env::split_paths(&path) {
        let candidate = dir.join(name);
        if candidate.is_file() {
            return Some(candidate.to_string_lossy().into_owned());
        }
    }
    None
}

fn detect_backend() -> Option<Backend> {
    let desktop = format!(
        "{} {}",
        env::var("XDG_CURRENT_DESKTOP").unwrap_or_default(),
        env::var("DESKTOP_SESSION").unwrap_or_default()
    )
    .to_lowercase();
    if desktop.contains("kde") || desktop.contains("plasma") {
        return Some(Backend::Kde);
    }
    if which("gsettings").is_some() {
        return Some(Backend::Gnome);
    }
    if which("kwriteconfig6").is_some() || which("kwriteconfig5").is_some() {
        return Some(Backend::Kde);
    }
    None
}

fn gsettings_get(schema: &str, key: &str) -> String {
    run(&["gsettings", "get", schema, key])
        .filter(|output| output.status.success())
        .map(|output| String::from_utf8_lossy(&output.stdout).trim().to_string())
        .unwrap_or_default()
}

fn gsettings_set(schema: &str, key: &str, value: &str) -> bool {
    run(&["gsettings", "set", schema, key, value])
        .is_some_and(|output| output.status.success())
}

fn kde_config_path() -> PathBuf {
    let base = env::var_os("XDG_CONFIG_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            env::var_os("HOME")
                .map(PathBuf::from)
                .unwrap_or_else(|| PathBuf::from("."))
                .join(".config")
        });
    base.join(KDE_FILE)
}

fn kde_lines() -> Vec<String> {
    fs::read_to_string(kde_config_path())
        .map(|text| text.lines().map(str::to_owned).collect())
        .unwrap_or_default()
}

fn kde_unquote(raw: &str) -> String {
    if raw.len() >= 2 && raw.starts_with('"') && raw.ends_with('"') {
        raw[1..raw.len() - 1]
            .replace("\\\"", "\"")
            .replace("\\\\", "\\")
    } else {
        raw.to_string()
    }
}

fn kde_section_span(lines: &[String]) -> (Option<usize>, usize) {
    let mut start = None;
    for (index, line) in lines.iter().enumerate() {
        let stripped = line.trim();
        if !(stripped.starts_with('[') && stripped.ends_with(']')) {
            continue;
        }
        if start.is_some() {
            return (start, index);
        }
        if stripped[1..stripped.len() - 1].trim() == KDE_GROUP {
            start = Some(index);
        }
    }
    (start, lines.len())
}

fn kde_read() -> BTreeMap<String, String> {
    let lines = kde_lines();
    let (start, end) = kde_section_span(&lines);
    let mut values = BTreeMap::new();
    let Some(start) = start else {
        return values;
    };
    for line in &lines[start + 1..end] {
        let stripped = line.trim();
        if stripped.is_empty() || stripped.starts_with('#') || stripped.starts_with(';') {
            continue;
        }
        let Some((key, raw)) = stripped.split_once('=') else {
            continue;
        };
        let key = key.trim();
        if !key.is_empty() {
            values.insert(key.to_string(), kde_unquote(raw.trim()));
        }
    }
    values
}

fn kde_write_direct(key: &str, value: &str) {
    let mut lines = kde_lines();
    let new_line = format!("{key}={value}");
    let (start, end) = kde_section_span(&lines);
    match start {
        None => {
            while lines.last().is_some_and(|line| line.trim().is_empty()) {
                lines.pop();
            }
            lines.push(String::new());
            lines.push(format!("[{KDE_GROUP}]"));
            lines.push(new_line);
        }
        Some(start) => {
            let mut replaced = false;
            for index in start + 1..end {
                let stripped = lines[index].trim();
                if stripped.is_empty() || stripped.starts_with('#') || stripped.starts_with(';') {
                    continue;
                }
                if let Some((name, _)) = stripped.split_once('=')
                    && name.trim() == key
                {
                    lines[index] = new_line.clone();
                    replaced = true;
                    break;
                }
            }
            if !replaced {
                let mut insert_at = end;
                while insert_at > start + 1 && lines[insert_at - 1].trim().is_empty() {
                    insert_at -= 1;
                }
                lines.insert(insert_at, new_line);
            }
        }
    }
    let path = kde_config_path();
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let mut content = lines.join("\n");
    content.push('\n');
    let _ = fs::write(path, content);
}

fn kde_write(key: &str, value: &str) {
    for binary in ["kwriteconfig6", "kwriteconfig5"] {
        if which(binary).is_some() {
            let result = Command::new(binary)
                .args([
                    "--file",
                    KDE_FILE,
                    "--group",
                    KDE_GROUP,
                    "--key",
                    key,
                    value,
                ])
                .output();
            if result.is_ok_and(|output| output.status.success()) {
                return;
            }
        }
    }
    kde_write_direct(key, value);
}

fn notify_kio() {
    let Some(binary) = which("dbus-send") else {
        return;
    };
    let _ = Command::new(binary)
        .args(["--session"])
        .args(KIO_REPARSE_SIGNAL)
        .output();
}

fn normalize_kde_snapshot(values: &BTreeMap<String, String>) -> Snapshot {
    let mut snapshot = BTreeMap::new();
    for (key, default) in KDE_MANAGED_DEFAULTS {
        snapshot.insert(
            (*key).to_string(),
            values.get(*key).cloned().unwrap_or_else(|| (*default).to_string()),
        );
    }
    Snapshot(snapshot)
}

fn endpoint_host(value: &str) -> String {
    let mut text = value.trim().trim_matches(['\'', '"']).to_string();
    if let Some((_, tail)) = text.rsplit_once('=') {
        text = tail.trim().to_string();
    }
    let token = text
        .replace(',', " ")
        .split_whitespace()
        .next()
        .unwrap_or_default()
        .to_string();
    let token = token.rsplit_once("://").map_or(token.as_str(), |(_, rest)| rest);
    let token = token.split('/').next().unwrap_or(token);
    let token = token.rsplit_once('@').map_or(token, |(_, rest)| rest);
    let host = if token.starts_with('[') {
        token[1..].split(']').next().unwrap_or(token)
    } else if let Some((host, _)) = token.rsplit_once(':') {
        host
    } else {
        token
    };
    host.trim_matches(['[', ']', '\'', '"', ' ']).to_lowercase()
}

impl Snapshot {
    fn is_lumen_proxy(&self, backend: Backend) -> bool {
        match backend {
            Backend::Gnome => {
                let mode = self
                    .0
                    .get("org.gnome.system.proxy mode")
                    .map(|value| value.trim_matches(['\'', '"']))
                    .unwrap_or_default();
                if mode != "manual" {
                    return false;
                }
                [
                    "org.gnome.system.proxy.http host",
                    "org.gnome.system.proxy.https host",
                    "org.gnome.system.proxy.socks host",
                ]
                .iter()
                .any(|key| {
                    self.0
                        .get(*key)
                        .is_some_and(|value| endpoint_host(value) == PROXY_HOST)
                })
            }
            Backend::Kde => {
                let enabled = self
                    .0
                    .get("ProxyType")
                    .map(|value| value.trim_matches(['\'', '"']))
                    .unwrap_or("0")
                    == "1";
                enabled
                    && KDE_PROXY_KEYS.iter().any(|(key, _)| {
                        self.0
                            .get(*key)
                            .is_some_and(|value| endpoint_host(value) == PROXY_HOST)
                    })
            }
        }
    }
}

/// Owns the Linux desktop proxy through GNOME or KDE.
pub struct ProxyManager {
    backup_path: PathBuf,
    lock_path: PathBuf,
    backend: Option<Backend>,
    guard: Mutex<()>,
}

impl ProxyManager {
    pub fn new(runtime_dir: PathBuf) -> Self {
        Self {
            backup_path: runtime_dir.join("linux_system_proxy_backup.json"),
            lock_path: runtime_dir.join("system_proxy.lock"),
            backend: detect_backend(),
            guard: Mutex::new(()),
        }
    }

    fn lock(&self) -> Result<File> {
        if let Some(parent) = self.lock_path.parent() {
            fs::create_dir_all(parent)?;
        }
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(&self.lock_path)?;
        file.lock()?;
        Ok(file)
    }

    fn snapshot(&self, backend: Backend) -> Snapshot {
        match backend {
            Backend::Gnome => {
                let mut values = BTreeMap::new();
                for (schema, key) in GNOME_KEYS {
                    let value = gsettings_get(schema, key);
                    if !value.is_empty() {
                        values.insert(format!("{schema} {key}"), value);
                    }
                }
                Snapshot(values)
            }
            Backend::Kde => normalize_kde_snapshot(&kde_read()),
        }
    }

    fn direct_snapshot(backend: Backend) -> Snapshot {
        match backend {
            Backend::Gnome => {
                let mut values = BTreeMap::new();
                values.insert(
                    "org.gnome.system.proxy mode".to_string(),
                    "\'none\'".to_string(),
                );
                for schema in [
                    "org.gnome.system.proxy.http",
                    "org.gnome.system.proxy.https",
                    "org.gnome.system.proxy.socks",
                ] {
                    values.insert(format!("{schema} host"), "\'\'".to_string());
                }
                Snapshot(values)
            }
            Backend::Kde => normalize_kde_snapshot(&BTreeMap::new()),
        }
    }

    fn load_backup(&self) -> Option<Snapshot> {
        let text = fs::read_to_string(&self.backup_path).ok()?;
        let values: BTreeMap<String, String> = serde_json::from_str(&text).ok()?;
        Some(Snapshot(values))
    }

    fn persist_backup(&self, value: Option<&Snapshot>) -> Result<()> {
        match value {
            None => {
                let _ = fs::remove_file(&self.backup_path);
            }
            Some(snapshot) => {
                if let Some(parent) = self.backup_path.parent() {
                    fs::create_dir_all(parent)?;
                }
                fs::write(&self.backup_path, serde_json::to_vec(snapshot)?)?;
            }
        }
        Ok(())
    }

    fn restore(&self, backend: Backend, snapshot: &Snapshot) {
        match backend {
            Backend::Gnome => {
                for (composite, value) in &snapshot.0 {
                    if let Some((schema, key)) = composite.rsplit_once(' ') {
                        gsettings_set(schema, key, value);
                    }
                }
            }
            Backend::Kde => {
                let values = normalize_kde_snapshot(&snapshot.0);
                for (key, value) in &values.0 {
                    kde_write(key, value);
                }
                notify_kio();
            }
        }
    }

    fn matches_snapshot(&self, backend: Backend, snapshot: &Snapshot) -> bool {
        let current = self.snapshot(backend);
        snapshot
            .0
            .iter()
            .all(|(key, value)| current.0.get(key).is_some_and(|current| current == value))
    }

    fn enable_gnome(&self, socks_port: u16, bypass_lan: bool) {
        let host = format!("'{PROXY_HOST}'");
        let port = format!("int32 {socks_port}");
        let ignore = if bypass_lan {
            LAN_BYPASS_IGNORE_HOSTS
        } else {
            LOCAL_IGNORE_HOSTS
        };
        let ignore_value = format!(
            "[{}]",
            ignore
                .iter()
                .map(|item| format!("'{item}'"))
                .collect::<Vec<_>>()
                .join(", ")
        );
        gsettings_set("org.gnome.system.proxy", "mode", "'manual'");
        for prefix in [
            "org.gnome.system.proxy.http",
            "org.gnome.system.proxy.https",
            "org.gnome.system.proxy.socks",
        ] {
            gsettings_set(prefix, "host", &host);
            gsettings_set(prefix, "port", &port);
        }
        gsettings_set("org.gnome.system.proxy", "ignore-hosts", &ignore_value);
    }

    fn enable_kde(&self, socks_port: u16, bypass_lan: bool) {
        kde_write("ProxyType", "1");
        kde_write("ReversedException", "0");
        for (key, scheme) in KDE_PROXY_KEYS {
            kde_write(key, &format!("{scheme}://{PROXY_HOST}:{socks_port}"));
        }
        let ignore = if bypass_lan {
            LAN_BYPASS_IGNORE_HOSTS
        } else {
            LOCAL_IGNORE_HOSTS
        };
        kde_write("NoProxyFor", &ignore.join(","));
        kde_write("Proxy Config Script", "");
        notify_kio();
    }

    fn force_direct(&self, backend: Backend) {
        match backend {
            Backend::Gnome => {
                gsettings_set("org.gnome.system.proxy", "mode", "'none'");
            }
            Backend::Kde => {
                kde_write("ProxyType", "0");
                notify_kio();
            }
        }
    }

    pub fn is_enabled(&self) -> Result<bool> {
        let Some(backend) = self.backend else {
            return Ok(false);
        };
        Ok(match backend {
            Backend::Gnome => gsettings_get("org.gnome.system.proxy", "mode") == "'manual'",
            Backend::Kde => kde_read().get("ProxyType").map(String::as_str) == Some("1"),
        })
    }

    pub fn enable(&self, socks_port: u16, bypass_lan: bool, _configure_firefox: bool) -> Result<()> {
        if let Some(warning) = self.enable_with_warning(socks_port, bypass_lan, false)? {
            bail!("{warning}");
        }
        Ok(())
    }

    pub fn enable_with_warning(
        &self,
        socks_port: u16,
        bypass_lan: bool,
        _configure_firefox: bool,
    ) -> Result<Option<String>> {
        let Some(backend) = self.backend else {
            return Ok(None);
        };
        ensure!(socks_port != 0, "Локальный порт прокси не настроен");
        let _guard = self.guard.lock().unwrap_or_else(|e| e.into_inner());
        let _lock = self.lock()?;
        let backup = self.load_backup();
        if backup
            .as_ref()
            .is_none_or(|snapshot| snapshot.is_lumen_proxy(backend))
        {
            let mut snapshot = self.snapshot(backend);
            if snapshot.is_lumen_proxy(backend) {
                snapshot = Self::direct_snapshot(backend);
            }
            self.persist_backup(Some(&snapshot))?;
        }
        match backend {
            Backend::Gnome => self.enable_gnome(socks_port, bypass_lan),
            Backend::Kde => self.enable_kde(socks_port, bypass_lan),
        }
        Ok(None)
    }

    pub fn disable(&self, _restore_previous: bool) -> Result<bool> {
        let Some(backend) = self.backend else {
            return Ok(false);
        };
        let _guard = self.guard.lock().unwrap_or_else(|e| e.into_inner());
        let _lock = self.lock()?;
        let backup = self.load_backup();
        let Some(mut backup) = backup else {
            if self.snapshot(backend).is_lumen_proxy(backend) {
                self.restore(backend, &Self::direct_snapshot(backend));
                self.persist_backup(None)?;
                return Ok(!self.is_enabled()?);
            }
            return Ok(false);
        };
        if backup.is_lumen_proxy(backend) {
            backup = Self::direct_snapshot(backend);
        }
        self.restore(backend, &backup);
        let mut restored = self.matches_snapshot(backend, &backup);
        if !restored || self.snapshot(backend).is_lumen_proxy(backend) {
            let direct = Self::direct_snapshot(backend);
            self.restore(backend, &direct);
            if self.is_enabled()? && !self.matches_snapshot(backend, &direct) {
                self.force_direct(backend);
            }
            restored = false;
        }
        self.persist_backup(None)?;
        Ok(restored)
    }

    pub fn reconcile_stale_state(&self) -> Result<bool> {
        let Some(backend) = self.backend else {
            return Ok(false);
        };
        if self.load_backup().is_none() {
            if self.snapshot(backend).is_lumen_proxy(backend) {
                let _guard = self.guard.lock().unwrap_or_else(|e| e.into_inner());
                let _lock = self.lock()?;
                self.restore(backend, &Self::direct_snapshot(backend));
                self.persist_backup(None)?;
                return Ok(!self.is_enabled()?);
            }
            return Ok(false);
        }
        self.disable(true)
    }

    /// Explicit user reset. Clears the desktop proxy and any recovery receipt.
    pub fn reset_conflicted_state(&self) -> Result<()> {
        let Some(backend) = self.backend else {
            return Ok(());
        };
        let _guard = self.guard.lock().unwrap_or_else(|e| e.into_inner());
        let _lock = self.lock()?;
        self.force_direct(backend);
        self.persist_backup(None)
    }

    pub fn disable_necko_overrides(&self) -> Result<()> {
        Ok(())
    }
}
