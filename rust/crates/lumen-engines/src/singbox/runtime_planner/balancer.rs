//! Sing-box frontend support for connection balancers.
//!
//! Xray-native members stay in the Xray balancer. Sing-box-only members get a
//! local loopback mixed inbound in the sing-box frontend and a matching route
//! to their outbound; the Xray sidecar is then pointed at that inbound through
//! a SOCKS outbound. This lets Hysteria2, TUIC, WireGuard/AWG and other
//! sing-box-only protocols take part in the same balancer.

use anyhow::{Context, Result};
use serde_json::{Value, json};

use super::{
    ensure_dict, ensure_list, ensure_map_list, find_free_port, is_singbox_endpoint,
    replace_or_append_tagged,
};
use crate::singbox::config_builder::build_singbox_outbound;
use lumen_domain::config::balancer::{BALANCER_SELECTOR, StoredBalancerMember};
use lumen_domain::constants::PROXY_HOST;

const BACKEND_PORT_START: i64 = 30000;
const BACKEND_PORT_END: i64 = 40000;

#[derive(Clone, Debug)]
pub struct BalancerBackend {
    pub index: usize,
    pub outbound_tag: String,
    pub inbound_tag: String,
    pub port: i64,
}

/// Add local sing-box backends for balancer members that Xray cannot dial.
pub fn inject_balancer_backends(
    runtime_config: &mut Value,
    members: &[StoredBalancerMember],
    multiplex_enabled: bool,
    multiplex_concurrency: i64,
) -> Result<Vec<BalancerBackend>> {
    let mut used_ports: Vec<i64> = runtime_config
        .get("inbounds")
        .and_then(Value::as_array)
        .map(|inbounds| {
            inbounds
                .iter()
                .filter_map(|inbound| {
                    inbound
                        .get("listen_port")
                        .or_else(|| inbound.get("port"))
                        .and_then(Value::as_i64)
                })
                .filter(|port| *port > 0)
                .collect()
        })
        .unwrap_or_default();
    let mut backends = Vec::new();
    for (index, member) in members.iter().enumerate() {
        if !member.via_singbox {
            continue;
        }
        let outbound_tag = format!("balance-backend-{index}");
        let outbound = build_singbox_outbound(
            &member.node,
            &outbound_tag,
            multiplex_enabled,
            multiplex_concurrency,
        )
        .with_context(|| {
            format!(
                "Сервер «{}» не может работать через sing-box",
                member.node.name
            )
        })?;
        if is_singbox_endpoint(&outbound) {
            let endpoints = ensure_list(runtime_config, "endpoints");
            replace_or_append_tagged(endpoints, &outbound_tag, &outbound);
        } else {
            let outbounds = ensure_list(runtime_config, "outbounds");
            replace_or_append_tagged(outbounds, &outbound_tag, &outbound);
        }
        let port = find_free_port(
            BACKEND_PORT_START + index as i64,
            Some(BACKEND_PORT_START..BACKEND_PORT_END),
            &used_ports,
        )?;
        used_ports.push(port);
        let inbound_tag = format!("balance-in-{index}");
        let inbounds = ensure_list(runtime_config, "inbounds");
        replace_or_append_tagged(
            inbounds,
            &inbound_tag,
            &json!({
                "type": "mixed",
                "tag": inbound_tag,
                "listen": PROXY_HOST,
                "listen_port": port,
            }),
        );
        backends.push(BalancerBackend {
            index,
            outbound_tag,
            inbound_tag,
            port,
        });
    }
    Ok(backends)
}

/// Route each local backend inbound to its matching member outbound before
/// normal GUI/TUN rules can catch the traffic.
pub fn inject_balancer_rules(runtime_config: &mut Value, backends: &[BalancerBackend]) {
    if backends.is_empty() {
        return;
    }
    let route = ensure_dict(runtime_config, "route");
    let rules = ensure_map_list(route, "rules");
    for backend in backends.iter().rev() {
        rules.insert(
            0,
            json!({
                "inbound": [backend.inbound_tag],
                "action": "route",
                "outbound": backend.outbound_tag,
            }),
        );
    }
}

/// Point the Xray sidecar's placeholder SOCKS outbounds at the local
/// sing-box backends.
pub fn patch_sidecar_balancer_outbounds(
    sidecar_config: &mut Value,
    backends: &[BalancerBackend],
) {
    let Some(outbounds) = sidecar_config
        .get_mut("outbounds")
        .and_then(Value::as_array_mut)
    else {
        return;
    };
    for backend in backends {
        let tag = format!("{BALANCER_SELECTOR}{}", backend.index);
        let Some(outbound) = outbounds
            .iter_mut()
            .find(|outbound| outbound["tag"] == tag)
        else {
            continue;
        };
        *outbound = json!({
            "tag": tag,
            "protocol": "socks",
            "settings": {
                "address": PROXY_HOST,
                "port": backend.port,
            },
        });
    }
}
