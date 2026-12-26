//! Compatibility with Xray-core 26.12+ flat outbound settings.
//!
//! Older profiles store the server inside `settings.vnext[]` (VLESS/VMess) or
//! `settings.servers[]` (Trojan, Shadowsocks, SOCKS, HTTP). Newer Xray cores
//! reject those nested arrays. Profiles keep the legacy shape for editor and
//! parity compatibility; conversion happens only when a runtime config is
//! validated or written for the core.

use serde_json::{Map, Value};

/// Flatten legacy outbound server arrays in place. Returns the number of
/// converted outbounds.
pub fn flatten_legacy_xray_outbounds(payload: &mut Value) -> usize {
    let Some(outbounds) = payload.get_mut("outbounds").and_then(Value::as_array_mut) else {
        return 0;
    };
    let mut changed = 0;
    for outbound in outbounds {
        if flatten_outbound(outbound) {
            changed += 1;
        }
    }
    changed
}

fn flatten_outbound(outbound: &mut Value) -> bool {
    let Some(object) = outbound.as_object_mut() else {
        return false;
    };
    let protocol = object
        .get("protocol")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .trim()
        .to_ascii_lowercase();
    let legacy_key = match protocol.as_str() {
        "vless" | "vmess" => "vnext",
        "trojan" | "shadowsocks" | "socks" | "http" => "servers",
        _ => return false,
    };
    let Some(settings) = object.get_mut("settings").and_then(Value::as_object_mut) else {
        return false;
    };
    let Some(entry) = settings
        .get(legacy_key)
        .and_then(Value::as_array)
        .and_then(|entries| entries.first())
        .and_then(Value::as_object)
        .cloned()
    else {
        return false;
    };
    let mut flat = Map::new();
    for (key, value) in settings.iter() {
        if key != legacy_key {
            flat.insert(key.clone(), value.clone());
        }
    }
    match protocol.as_str() {
        "vless" | "vmess" => {
            copy(&mut flat, &entry, "address");
            copy(&mut flat, &entry, "port");
            if let Some(user) = entry
                .get("users")
                .and_then(Value::as_array)
                .and_then(|users| users.first())
                .and_then(Value::as_object)
            {
                for (key, value) in user {
                    flat.insert(key.clone(), value.clone());
                }
            }
        }
        "trojan" | "shadowsocks" => {
            for (key, value) in &entry {
                flat.insert(key.clone(), value.clone());
            }
        }
        "socks" | "http" => {
            copy(&mut flat, &entry, "address");
            copy(&mut flat, &entry, "port");
            if let Some(user) = entry
                .get("users")
                .and_then(Value::as_array)
                .and_then(|users| users.first())
                .and_then(Value::as_object)
            {
                for (key, value) in user {
                    if matches!(key.as_str(), "user" | "pass") {
                        flat.insert(key.clone(), value.clone());
                    }
                }
            }
        }
        _ => return false,
    }
    *settings = flat;
    true
}

fn copy(target: &mut Map<String, Value>, source: &Map<String, Value>, key: &str) {
    if let Some(value) = source.get(key) {
        target.insert(key.to_string(), value.clone());
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn flattens_vless_and_vmess_vnext() {
        let mut payload = json!({
            "outbounds": [
                {
                    "protocol": "vless",
                    "settings": {
                        "vnext": [{
                            "address": "a.example",
                            "port": 443,
                            "users": [{"id": "uuid-a", "encryption": "none", "flow": "xtls-rprx-vision"}],
                        }],
                    },
                },
                {
                    "protocol": "vmess",
                    "settings": {
                        "vnext": [{
                            "address": "b.example",
                            "port": 8443,
                            "users": [{"id": "uuid-b", "security": "auto", "alterId": 0}],
                        }],
                    },
                },
            ],
        });
        assert_eq!(flatten_legacy_xray_outbounds(&mut payload), 2);
        let vless = &payload["outbounds"][0]["settings"];
        assert_eq!(vless["address"], "a.example");
        assert_eq!(vless["port"], 443);
        assert_eq!(vless["id"], "uuid-a");
        assert_eq!(vless["flow"], "xtls-rprx-vision");
        assert!(vless.get("vnext").is_none());
        let vmess = &payload["outbounds"][1]["settings"];
        assert_eq!(vmess["address"], "b.example");
        assert_eq!(vmess["id"], "uuid-b");
        assert_eq!(vmess["security"], "auto");
        assert!(vmess.get("vnext").is_none());
    }

    #[test]
    fn flattens_trojan_shadowsocks_socks_and_http_servers() {
        let mut payload = json!({
            "outbounds": [
                {
                    "protocol": "trojan",
                    "settings": {"servers": [{"address": "t.example", "port": 443, "password": "p"}]},
                },
                {
                    "protocol": "shadowsocks",
                    "settings": {"servers": [{"address": "s.example", "port": 8388, "method": "aes-128-gcm", "password": "p"}]},
                },
                {
                    "protocol": "socks",
                    "settings": {"servers": [{"address": "sock.example", "port": 1080, "users": [{"user": "u", "pass": "p"}]}]},
                },
                {
                    "protocol": "http",
                    "settings": {"servers": [{"address": "h.example", "port": 8080, "users": [{"user": "u", "pass": "p"}]}]},
                },
            ],
        });
        assert_eq!(flatten_legacy_xray_outbounds(&mut payload), 4);
        assert_eq!(payload["outbounds"][0]["settings"]["address"], "t.example");
        assert_eq!(payload["outbounds"][1]["settings"]["method"], "aes-128-gcm");
        assert_eq!(payload["outbounds"][2]["settings"]["user"], "u");
        assert_eq!(payload["outbounds"][3]["settings"]["pass"], "p");
        for outbound in payload["outbounds"].as_array().unwrap() {
            assert!(outbound["settings"].get("servers").is_none());
        }
    }

    #[test]
    fn leaves_flat_and_unknown_outbounds_unchanged() {
        let original = json!({
            "outbounds": [
                {"protocol": "vless", "settings": {"address": "a.example", "port": 443, "id": "uuid"}},
                {"protocol": "freedom", "settings": {}},
            ],
        });
        let mut payload = original.clone();
        assert_eq!(flatten_legacy_xray_outbounds(&mut payload), 0);
        assert_eq!(payload, original);
    }
}
