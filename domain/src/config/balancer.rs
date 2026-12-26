//! Xray load balancer profiles built from selected servers.
//!
//! A generated profile is a regular `xray_config` node, so the existing AUTO
//! runtime path (Xray proxy, and the sing-box TUN sidecar) handles it without
//! special cases. The balancer spreads new TCP/UDP connections across the
//! selected outbounds; `leastPing` is backed by Xray's observatory.

use serde_json::{Value, json};

pub const BALANCER_TAG: &str = "balance";
pub const BALANCER_SELECTOR: &str = "balance-";
pub const BALANCER_PROBE_URL: &str = "https://www.google.com/generate_204";
pub const BALANCER_PROBE_INTERVAL: &str = "10s";

/// Canonical strategy name for Xray's `routing.balancers[].strategy.type`.
/// Unknown values fall back to `leastPing`, matching v2rayN's default.
pub fn normalize_balancer_strategy(value: &str) -> &'static str {
    match value.trim().to_ascii_lowercase().replace(['_', '-'], "").as_str() {
        "roundrobin" => "roundRobin",
        "random" => "random",
        _ => "leastPing",
    }
}

/// Build a complete Xray config with one balancer over the supplied member
/// outbounds. Every member gets a unique tag under [`BALANCER_SELECTOR`].
pub fn build_xray_balancer_config(
    members: &[(String, Value)],
    strategy: &str,
) -> Result<Value, String> {
    if members.len() < 2 {
        return Err("Для балансировщика выберите минимум два сервера.".into());
    }
    let mut outbounds = Vec::with_capacity(members.len() + 2);
    for (index, (name, outbound)) in members.iter().enumerate() {
        if !outbound.is_object() {
            return Err(format!(
                "Сервер «{}» не содержит JSON-объект outbound.",
                name.trim()
            ));
        }
        let mut outbound = outbound.clone();
        outbound["tag"] = json!(format!("{BALANCER_SELECTOR}{index}"));
        outbounds.push(outbound);
    }
    outbounds.push(json!({
        "tag": "direct",
        "protocol": "freedom",
        "settings": {},
    }));
    outbounds.push(json!({
        "tag": "block",
        "protocol": "blackhole",
        "settings": {},
    }));

    let strategy = normalize_balancer_strategy(strategy);
    let mut config = json!({
        "log": {"loglevel": "warning"},
        "outbounds": outbounds,
        "routing": {
            "domainStrategy": "AsIs",
            "balancers": [{
                "tag": BALANCER_TAG,
                "selector": [BALANCER_SELECTOR],
                "strategy": {"type": strategy},
            }],
            "rules": [{
                "type": "field",
                "network": "tcp,udp",
                "balancerTag": BALANCER_TAG,
            }],
        },
    });
    if matches!(strategy, "leastPing" | "leastLoad") {
        config["observatory"] = json!({
            "subjectSelector": [BALANCER_SELECTOR],
            "probeURL": BALANCER_PROBE_URL,
            "probeInterval": BALANCER_PROBE_INTERVAL,
            "enableConcurrency": true,
        });
    }
    Ok(config)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn member(name: &str, protocol: &str) -> (String, Value) {
        (
            name.into(),
            json!({
                "protocol": protocol,
                "settings": {"servers": [{"address": format!("{protocol}.example.test")}]},
            }),
        )
    }

    #[test]
    fn strategies_normalize_like_xray_names() {
        assert_eq!(normalize_balancer_strategy("round_robin"), "roundRobin");
        assert_eq!(normalize_balancer_strategy("ROUNDROBIN"), "roundRobin");
        assert_eq!(normalize_balancer_strategy("random"), "random");
        assert_eq!(normalize_balancer_strategy("leastPing"), "leastPing");
        assert_eq!(normalize_balancer_strategy("least_load"), "leastPing");
        assert_eq!(normalize_balancer_strategy(""), "leastPing");
    }

    #[test]
    fn least_ping_adds_observatory_and_routes_every_connection() {
        let members = [member("A", "vless"), member("B", "trojan")];
        let config = build_xray_balancer_config(&members, "leastPing").unwrap();
        let tags: Vec<&str> = config["outbounds"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|outbound| outbound["tag"].as_str())
            .collect();
        assert_eq!(tags, ["balance-0", "balance-1", "direct", "block"]);
        assert_eq!(config["routing"]["balancers"][0]["tag"], "balance");
        assert_eq!(config["routing"]["balancers"][0]["strategy"]["type"], "leastPing");
        assert_eq!(
            config["routing"]["balancers"][0]["selector"][0],
            "balance-"
        );
        assert_eq!(
            config["routing"]["rules"][0],
            json!({"type": "field", "network": "tcp,udp", "balancerTag": "balance"})
        );
        assert_eq!(config["observatory"]["subjectSelector"][0], "balance-");
        assert_eq!(config["observatory"]["probeURL"], BALANCER_PROBE_URL);
        assert_eq!(config["observatory"]["probeInterval"], BALANCER_PROBE_INTERVAL);
    }

    #[test]
    fn round_robin_does_not_need_observatory() {
        let members = [member("A", "vless"), member("B", "vmess")];
        let config = build_xray_balancer_config(&members, "roundRobin").unwrap();
        assert_eq!(config["routing"]["balancers"][0]["strategy"]["type"], "roundRobin");
        assert!(config.get("observatory").is_none());
    }

    #[test]
    fn fewer_than_two_members_is_rejected() {
        assert!(build_xray_balancer_config(&[], "leastPing").is_err());
        assert!(build_xray_balancer_config(&[member("A", "vless")], "leastPing").is_err());
    }

    #[test]
    fn non_object_outbound_is_rejected() {
        let members = [member("A", "vless"), ("B".into(), Value::String("bad".into()))];
        let error = build_xray_balancer_config(&members, "leastPing").unwrap_err();
        assert!(error.contains("B"), "{error}");
    }
}
