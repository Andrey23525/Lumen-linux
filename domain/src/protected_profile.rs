//! Password and public `.lumen` profile envelopes shared with the Android client.

use aes_gcm::aead::{Aead, Payload};
use aes_gcm::{Aes256Gcm, KeyInit, Nonce};
use base64::Engine as _;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use pbkdf2::pbkdf2_hmac;
use serde_json::{Map, Value};
use sha2::Sha256;

use crate::link_parser::{MAX_IMPORT_BYTES, MAX_IMPORT_NODES, Node};

const FORMAT: &str = "lumen-locked";
const PASSWORD_ITERATIONS: u32 = 600_000;
const LEGACY_PASSWORD_ITERATIONS: u32 = 210_000;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProfileDelivery {
    Recipients,
    Password,
    Anyone,
}

#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct ProfilePolicy {
    pub created_at_ms: i64,
    pub expires_at_ms: i64,
    pub wifi_only: bool,
    pub unmetered_only: bool,
}

impl ProfilePolicy {
    fn restricted(&self) -> bool {
        self.expires_at_ms > 0 || self.wifi_only || self.unmetered_only
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProtectedProfile {
    pub name: String,
    pub config: String,
    pub locked: bool,
    pub policy: ProfilePolicy,
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum ProtectedProfileError {
    #[error("Profile is too large")]
    TooLarge,
    #[error("Invalid protected Lumen profile")]
    Invalid,
    #[error("Unsupported protected profile version")]
    UnsupportedVersion,
    #[error("This protected profile requires a recipient private key and cannot be imported with a password")]
    RecipientKeyRequired,
    #[error("This protected profile requires a password")]
    PasswordRequired,
    #[error("Wrong password or the protected profile is damaged")]
    WrongPasswordOrDamaged,
    #[error("Unsupported profile payload")]
    UnsupportedPayload,
}

pub fn inspect_lumen_profile(text: &str) -> Option<Result<(i64, ProfileDelivery), ProtectedProfileError>> {
    let root = parse_root(text)?;
    if root.get("format").and_then(Value::as_str) != Some(FORMAT) {
        return None;
    }
    Some(root_delivery(&root))
}

pub fn requires_password(text: &str) -> bool {
    matches!(
        inspect_lumen_profile(text),
        Some(Ok((2..=3, ProfileDelivery::Password)))
    )
}

pub fn decode_lumen_profile(
    envelope: &str,
    password: Option<&str>,
) -> Result<ProtectedProfile, ProtectedProfileError> {
    if envelope.len() > MAX_IMPORT_BYTES {
        return Err(ProtectedProfileError::TooLarge);
    }
    let root = parse_root(envelope).ok_or(ProtectedProfileError::Invalid)?;
    if root.get("format").and_then(Value::as_str) != Some(FORMAT) {
        return Err(ProtectedProfileError::Invalid);
    }
    let (version, delivery) = root_delivery(&root)?;
    if version == 1 {
        return Err(ProtectedProfileError::RecipientKeyRequired);
    }
    match delivery {
        ProfileDelivery::Recipients => Err(ProtectedProfileError::RecipientKeyRequired),
        ProfileDelivery::Anyone => parse_profile(
            root.get("profile").ok_or(ProtectedProfileError::Invalid)?,
            version,
        ),
        ProfileDelivery::Password => {
            let password = password.ok_or(ProtectedProfileError::PasswordRequired)?;
            let password_len = password.encode_utf16().count();
            if !(1..=1024).contains(&password_len) {
                return Err(ProtectedProfileError::PasswordRequired);
            }
            let key = derive_key(&root, password)?;
            let iv = decode_fixed(root.get("iv").and_then(Value::as_str), 12)
                .ok_or(ProtectedProfileError::Invalid)?;
            let ciphertext = URL_SAFE_NO_PAD
                .decode(root.get("payload").and_then(Value::as_str).ok_or(ProtectedProfileError::Invalid)?)
                .map_err(|_| ProtectedProfileError::Invalid)?;
            let aad = format!("Lumen profile v{version}:PASSWORD");
            let cipher = Aes256Gcm::new_from_slice(&key).map_err(|_| ProtectedProfileError::Invalid)?;
            let plaintext = cipher
                .decrypt(
                    Nonce::from_slice(&iv),
                    Payload { msg: &ciphertext, aad: aad.as_bytes() },
                )
                .map_err(|_| ProtectedProfileError::WrongPasswordOrDamaged)?;
            let value: Value =
                serde_json::from_slice(&plaintext).map_err(|_| ProtectedProfileError::WrongPasswordOrDamaged)?;
            parse_profile(&value, version)
        }
    }
}

pub fn try_parse_lumen_bundle(text: &str) -> Option<Result<Vec<Node>, String>> {
    let root: Value = serde_json::from_str(text).ok()?;
    if root.get("format").and_then(Value::as_str) != Some("lumen-node-bundle") {
        return None;
    }
    Some(parse_bundle(&root))
}

fn parse_root(text: &str) -> Option<Map<String, Value>> {
    let root: Value = serde_json::from_str(text.trim_start_matches('\u{feff}')).ok()?;
    root.as_object().cloned()
}

fn root_delivery(root: &Map<String, Value>) -> Result<(i64, ProfileDelivery), ProtectedProfileError> {
    let version = root
        .get("version")
        .and_then(Value::as_i64)
        .ok_or(ProtectedProfileError::Invalid)?;
    if version == 1 {
        return Ok((version, ProfileDelivery::Recipients));
    }
    if !(2..=3).contains(&version) {
        return Err(ProtectedProfileError::UnsupportedVersion);
    }
    let delivery = match root.get("delivery").and_then(Value::as_str) {
        Some("RECIPIENTS") => ProfileDelivery::Recipients,
        Some("PASSWORD") => ProfileDelivery::Password,
        Some("ANYONE") => ProfileDelivery::Anyone,
        _ => return Err(ProtectedProfileError::Invalid),
    };
    Ok((version, delivery))
}

fn derive_key(root: &Map<String, Value>, password: &str) -> Result<[u8; 32], ProtectedProfileError> {
    let iterations = root
        .get("iterations")
        .and_then(Value::as_u64)
        .and_then(|value| u32::try_from(value).ok())
        .ok_or(ProtectedProfileError::Invalid)?;
    if iterations != PASSWORD_ITERATIONS && iterations != LEGACY_PASSWORD_ITERATIONS {
        return Err(ProtectedProfileError::Invalid);
    }
    let salt = decode_fixed(root.get("salt").and_then(Value::as_str), 16)
        .ok_or(ProtectedProfileError::Invalid)?;
    let mut key = [0_u8; 32];
    pbkdf2_hmac::<Sha256>(
        password.as_bytes(),
        &salt,
        iterations,
        &mut key,
    );
    Ok(key)
}

fn decode_fixed(value: Option<&str>, length: usize) -> Option<Vec<u8>> {
    let decoded = URL_SAFE_NO_PAD.decode(value?).ok()?;
    (decoded.len() == length).then_some(decoded)
}

fn parse_profile(value: &Value, version: i64) -> Result<ProtectedProfile, ProtectedProfileError> {
    let object = value.as_object().ok_or(ProtectedProfileError::Invalid)?;
    let name = object
        .get("name")
        .and_then(Value::as_str)
        .ok_or(ProtectedProfileError::Invalid)?
        .to_string();
    let config = object
        .get("config")
        .and_then(Value::as_str)
        .ok_or(ProtectedProfileError::Invalid)?
        .to_string();
    let locked = object
        .get("locked")
        .and_then(Value::as_bool)
        .ok_or(ProtectedProfileError::Invalid)?;
    if name.encode_utf16().count() > 120
        || config.is_empty()
        || config.len() > MAX_IMPORT_BYTES
    {
        return Err(ProtectedProfileError::Invalid);
    }
    let policy = if version >= 3 {
        parse_policy(object.get("policy").ok_or(ProtectedProfileError::Invalid)?)?
    } else {
        ProfilePolicy::default()
    };
    if policy.created_at_ms < 0
        || policy.expires_at_ms < 0
        || (policy.expires_at_ms > 0
            && (policy.created_at_ms == 0 || policy.expires_at_ms <= policy.created_at_ms))
        || (!locked && policy.restricted())
    {
        return Err(ProtectedProfileError::Invalid);
    }
    Ok(ProtectedProfile { name, config, locked, policy })
}

fn parse_policy(value: &Value) -> Result<ProfilePolicy, ProtectedProfileError> {
    let object = value.as_object().ok_or(ProtectedProfileError::Invalid)?;
    Ok(ProfilePolicy {
        created_at_ms: object
            .get("createdAtMs")
            .and_then(Value::as_i64)
            .ok_or(ProtectedProfileError::Invalid)?,
        expires_at_ms: object
            .get("expiresAtMs")
            .and_then(Value::as_i64)
            .ok_or(ProtectedProfileError::Invalid)?,
        wifi_only: object
            .get("wifiOnly")
            .and_then(Value::as_bool)
            .ok_or(ProtectedProfileError::Invalid)?,
        unmetered_only: object
            .get("unmeteredOnly")
            .and_then(Value::as_bool)
            .ok_or(ProtectedProfileError::Invalid)?,
    })
}

fn parse_bundle(root: &Value) -> Result<Vec<Node>, String> {
    if root.get("version").and_then(Value::as_i64) != Some(1) {
        return Err("Unsupported profile payload version".into());
    }
    let entries = root
        .get("nodes")
        .and_then(Value::as_array)
        .ok_or_else(|| "Protected profile payload has no nodes".to_string())?;
    if entries.is_empty() || entries.len() > MAX_IMPORT_NODES {
        return Err("Protected profile contains an unsupported number of nodes".into());
    }
    entries
        .iter()
        .enumerate()
        .map(|(index, entry)| parse_bundle_node(entry).map_err(|error| format!("Node {}: {error}", index + 1)))
        .collect()
}

fn parse_bundle_node(value: &Value) -> Result<Node, String> {
    let object = value.as_object().ok_or("invalid node")?;
    let text = |key: &str| {
        object
            .get(key)
            .and_then(Value::as_str)
            .ok_or_else(|| format!("missing {key}"))
    };
    let name = text("name")?.to_string();
    let scheme = text("scheme")?.to_string();
    let server = text("server")?.to_string();
    let link = text("link")?.to_string();
    let port = object.get("port").and_then(Value::as_i64).ok_or("missing port")?;
    let outbound = object.get("outbound").cloned().ok_or("missing outbound")?;
    if !outbound.is_object() {
        return Err("outbound must be an object".into());
    }
    if name.encode_utf16().count() > 512
        || server.encode_utf16().count() > 512
        || scheme.is_empty()
        || scheme.len() > 32
        || link.is_empty()
        || link.len() > MAX_IMPORT_BYTES
        || link.starts_with("lumen-locked://")
    {
        return Err("invalid node fields".into());
    }
    let whole_profile = matches!(scheme.as_str(), "auto" | "singbox_config" | "xray_config");
    if !whole_profile && (server.trim().is_empty() || !(1..=65535).contains(&port)) {
        return Err("invalid server address or port".into());
    }
    let description = object
        .get("description")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_string();
    let mut node = Node::new();
    node.name = name;
    node.scheme = scheme;
    node.server = server;
    node.port = port;
    node.link = link;
    node.outbound = outbound;
    node.description = description;
    Ok(node)
}

#[cfg(test)]
mod tests {
    use super::*;
    use rand::RngCore;
    use serde_json::json;

    fn seal(config: &str, version: i64, delivery: ProfileDelivery, password: &str, iterations: u32) -> String {
        let mut salt = [0_u8; 16];
        rand::thread_rng().fill_bytes(&mut salt);
        let mut iv = [0_u8; 12];
        rand::thread_rng().fill_bytes(&mut iv);
        let delivery_name = match delivery {
            ProfileDelivery::Recipients => "RECIPIENTS",
            ProfileDelivery::Password => "PASSWORD",
            ProfileDelivery::Anyone => "ANYONE",
        };
        let profile = json!({
            "name": "Protected",
            "config": config,
            "locked": true,
            "policy": {
                "createdAtMs": 1,
                "expiresAtMs": 0,
                "wifiOnly": false,
                "unmeteredOnly": false
            }
        });
        if delivery == ProfileDelivery::Anyone {
            return json!({
                "format": FORMAT,
                "version": version,
                "delivery": delivery_name,
                "profile": profile
            })
            .to_string();
        }
        let mut key = [0_u8; 32];
        pbkdf2_hmac::<Sha256>(password.as_bytes(), &salt, iterations, &mut key);
        let aad = format!("Lumen profile v{version}:PASSWORD");
        let ciphertext = Aes256Gcm::new_from_slice(&key)
            .unwrap()
            .encrypt(
                Nonce::from_slice(&iv),
                Payload { msg: profile.to_string().as_bytes(), aad: aad.as_bytes() },
            )
            .unwrap();
        json!({
            "format": FORMAT,
            "version": version,
            "delivery": delivery_name,
            "salt": URL_SAFE_NO_PAD.encode(salt),
            "iterations": iterations,
            "iv": URL_SAFE_NO_PAD.encode(iv),
            "payload": URL_SAFE_NO_PAD.encode(ciphertext)
        })
        .to_string()
    }

    #[test]
    fn password_envelope_round_trips_current_and_legacy_iterations() {
        for iterations in [PASSWORD_ITERATIONS, LEGACY_PASSWORD_ITERATIONS] {
            let bundle = json!({
                "format": "lumen-node-bundle",
                "version": 1,
                "nodes": [{
                    "name": "One",
                    "scheme": "socks",
                    "server": "vpn.example",
                    "port": 1080,
                    "link": "socks://vpn.example:1080#One",
                    "outbound": {"type": "socks", "server": "vpn.example", "server_port": 1080},
                    "description": ""
                }]
            })
            .to_string();
            let envelope = seal(&bundle, 3, ProfileDelivery::Password, "correct horse", iterations);
            assert!(requires_password(&envelope));
            let profile = decode_lumen_profile(&envelope, Some("correct horse")).unwrap();
            assert_eq!(profile.name, "Protected");
            assert_eq!(profile.config, bundle);
            assert!(profile.locked);
            assert_eq!(try_parse_lumen_bundle(&profile.config).unwrap().unwrap()[0].server, "vpn.example");
        }
    }

    #[test]
    fn wrong_password_and_tampering_are_rejected() {
        let envelope = seal("socks://vpn.example:1080#One", 3, ProfileDelivery::Password, "secret", LEGACY_PASSWORD_ITERATIONS);
        assert_eq!(
            decode_lumen_profile(&envelope, Some("wrong")),
            Err(ProtectedProfileError::WrongPasswordOrDamaged)
        );
        let mut root: Value = serde_json::from_str(&envelope).unwrap();
        let payload = root["payload"].as_str().unwrap();
        root["payload"] = json!(format!("{payload}A"));
        assert_eq!(
            decode_lumen_profile(&root.to_string(), Some("secret")),
            Err(ProtectedProfileError::WrongPasswordOrDamaged)
        );
    }

    #[test]
    fn anyone_is_plaintext_and_recipient_files_need_a_private_key() {
        let anyone = seal("socks://vpn.example:1080#One", 2, ProfileDelivery::Anyone, "", 0);
        assert!(!requires_password(&anyone));
        assert_eq!(decode_lumen_profile(&anyone, None).unwrap().config, "socks://vpn.example:1080#One");

        let v1 = json!({"format": FORMAT, "version": 1, "key": "x", "iv": "y", "payload": "z"}).to_string();
        assert_eq!(
            decode_lumen_profile(&v1, None),
            Err(ProtectedProfileError::RecipientKeyRequired)
        );
        let recipients = seal("x", 3, ProfileDelivery::Recipients, "secret", LEGACY_PASSWORD_ITERATIONS);
        assert_eq!(
            decode_lumen_profile(&recipients, None),
            Err(ProtectedProfileError::RecipientKeyRequired)
        );
    }

    #[test]
    fn bundle_validation_rejects_locked_references_and_bad_versions() {
        let invalid = json!({
            "format": "lumen-node-bundle",
            "version": 1,
            "nodes": [{
                "name": "Bad",
                "scheme": "socks",
                "server": "vpn.example",
                "port": 1080,
                "link": "lumen-locked://store/abc/0",
                "outbound": {}
            }]
        })
        .to_string();
        assert!(try_parse_lumen_bundle(&invalid).unwrap().is_err());
        let version = json!({"format": "lumen-node-bundle", "version": 2, "nodes": []}).to_string();
        assert!(try_parse_lumen_bundle(&version).unwrap().is_err());
        assert!(try_parse_lumen_bundle(r#"{"nodes":[]}"#).is_none());
    }
}
