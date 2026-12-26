//! Load balancer profiles built from selected servers.
//!
//! Xray balances Xray-native members directly. Sing-box-only protocols
//! (Hysteria2, TUIC, WireGuard/AWG, OpenVPN, ...) are dialled by local
//! sing-box backends and exposed to Xray as loopback SOCKS outbounds. The
//! generated profile is a regular `xray_config` node with member metadata,
//! so the existing hybrid runtime can start both engines.

use serde_json::{Value, json};

use crate::constants::PROXY_HOST;
use crate::models::Node;

pub const BALANCER_TAG: &str = "balance";
pub const BALANCER_SELECTOR: &str = "balance-";
pub const BALANCER_PROBE_URL: &str = "https://www.google.com/generate_204";
pub const BALANCER_PROBE_INTERVAL: &str = "10s";
pub const BALANCER_MEMBERS_KEY: &str = "balancer_members";

/// One server selected for a balancer. `via_singbox` members are dialled by
/// the sing-box frontend; the rest stay native Xray outbounds.
#[derive(Clone, Debug)]
pub struct BalancerMember {
    pub node: Node,
    pub via_singbox: bool,
}

/// Member metadata stored in the node's outbound JSON.
#[derive(Clone, Debug)]
pub struct StoredBalancerMember {
    pub node: Node,
    pub via_singbox: bool,
}

/// Canonical strategy name for Xray's `routing.balancers[].strategy.type`.
/// Unknown values fall back to `leastPing`, matching v2rayN's default.
pub fn normalize_balancer_strategy(value: &str) -> &'static str {
    match value.trim().to_ascii_lowercase().replace(['_', '-'], "").as_str() {
        "roundrobin" => "roundRobin",
        "random" => "random",
        _ => "leastPing",
    }
}

/// Build a complete Xray config and the matching member metadata. Every
/// member gets a unique tag under [`BALANCER_SELECTOR`].
pub fn build_xray_balancer_profile(
    members: &[BalancerMember],
    strategy: &str,
) -> Result<(Value, Value), String> {
    if members.len() < 2 {
        return Err("Для балансировщика выберите минимум два сервера.".into());
    }
    let mut outbounds = Vec::with_capacity(members.len() + 2);
    let mut metadata = Vec::with_capacity(members.len());
    for (index, member) in members.iter().enumerate() {
        let outbound = &member.node.outbound;
        if !outbound.is_object() {
            return Err(format!(
                "Сервер «{}» не содержит JSON-объект outbound.",
                member.node.name.trim()
            ));
        }
        let tag = format!("{BALANCER_SELECTOR}{index}");
        if member.via_singbox {
            // The planner replaces this placeholder with the resolved local
            // sing-box backend port before Xray starts.
            outbounds.push(json!({
                "tag": tag,
                "protocol": "socks",
                "settings": {"address": PROXY_HOST, "port": 1},
            }));
        } else {
            let mut outbound = outbound.clone();
            outbound["tag"] = json!(tag);
            outbounds.push(outbound);
        }
        metadata.push(json!({
            "via": if member.via_singbox { "singbox" } else { "xray" },
            "node": {
                "name": member.node.name,
                "scheme": member.node.scheme,
                "server": member.node.server,
                "port": member.node.port,
                "outbound": member.node.outbound,
            },
        }));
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
    Ok((config, Value::Array(metadata)))
}

/// Whether a node is a generated connection balancer.
pub fn is_balancer_node(node: &Node) -> bool {
    node.outbound
        .get("protocol")
        .and_then(Value::as_str)
        .is_some_and(|protocol| protocol.eq_ignore_ascii_case("xray_config"))
        && node
            .outbound
            .get(BALANCER_MEMBERS_KEY)
            .and_then(Value::as_array)
            .is_some_and(|members| !members.is_empty())
}

/// Parse member metadata stored in an outbound. Malformed entries are skipped
/// so a damaged profile cannot inject non-node values into the planner.
pub fn stored_balancer_members(outbound: &Value) -> Vec<StoredBalancerMember> {
    outbound
        .get(BALANCER_MEMBERS_KEY)
        .and_then(Value::as_array)
        .map(|members| {
            members
                .iter()
                .filter_map(|member| {
                    let node_value = member.get("node")?;
                    let node = Node::from_dict(node_value);
                    node.outbound.is_object().then(|| StoredBalancerMember {
                        node,
                        via_singbox: member
                            .get("via")
                            .and_then(Value::as_str)
                            .is_some_and(|via| via.eq_ignore_ascii_case("singbox")),
                    })
                })
                .collect()
        })
        .unwrap_or_default()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn member(name: &str, protocol: &str) -> BalancerMember {
        BalancerMember {
            via_singbox: false,
            node: Node {
                name: name.into(),
                scheme: protocol.into(),
                server: format!("{protocol}.example.test"),
                port: 443,
                outbound: json!({
                "protocol": protocol,
                "settings": {"servers": [{"address": format!("{protocol}.example.test")}]},
                }),
                ..Node::default()
            },
        }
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
        let (config, metadata) = build_xray_balancer_profile(&members, "leastPing").unwrap();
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
        assert_eq!(metadata[0]["via"], "xray");
        assert_eq!(metadata[1]["node"]["name"], "B");
    }

    #[test]
    fn round_robin_does_not_need_observatory() {
        let members = [member("A", "vless"), member("B", "vmess")];
        let (config, _) = build_xray_balancer_profile(&members, "roundRobin").unwrap();
        assert_eq!(config["routing"]["balancers"][0]["strategy"]["type"], "roundRobin");
        assert!(config.get("observatory").is_none());
    }

    #[test]
    fn fewer_than_two_members_is_rejected() {
        assert!(build_xray_balancer_profile(&[], "leastPing").is_err());
        assert!(build_xray_balancer_profile(&[member("A", "vless")], "leastPing").is_err());
    }

    #[test]
    fn non_object_outbound_is_rejected() {
        let mut bad = member("B", "vless");
        bad.node.outbound = Value::String("bad".into());
        let members = [member("A", "vless"), bad];
        let error = build_xray_balancer_profile(&members, "leastPing").unwrap_err();
        assert!(error.contains("B"), "{error}");
    }

    #[test]
    fn singbox_members_become_loopback_socks_placeholders() {
        let mut hy2 = member("H", "hysteria2");
        hy2.via_singbox = true;
        let members = [member("A", "vless"), hy2];
        let (config, metadata) = build_xray_balancer_profile(&members, "leastPing").unwrap();
        assert_eq!(config["outbounds"][0]["protocol"], "vless");
        assert_eq!(config["outbounds"][1]["protocol"], "socks");
        assert_eq!(config["outbounds"][1]["tag"], "balance-1");
        assert_eq!(config["outbounds"][1]["settings"]["address"], PROXY_HOST);
        assert_eq!(metadata[1]["via"], "singbox");
        assert_eq!(metadata[1]["node"]["scheme"], "hysteria2");
        let stored = stored_balancer_members(&json!({
            "protocol": "xray_config",
            (BALANCER_MEMBERS_KEY): metadata,
        }));
        assert_eq!(stored.len(), 2);
        assert!(!stored[0].via_singbox);
        assert!(stored[1].via_singbox);
        assert_eq!(stored[1].node.name, "H");
    }
}
