from __future__ import annotations

import json
from pathlib import Path

from xray_fluent.link_parser import normalize_node_outbound, parse_single
from xray_fluent.models import RoutingSettings
from xray_fluent.routing_runtime import _singbox_runtime_rule_insert_index
from xray_fluent.engines.singbox.runtime_planner import (
    ParsedSingboxDocument,
    plan_singbox_runtime,
)

_NOISY_REJECTS = (
    {
        "network": "udp",
        "port": [135, 137, 138, 139, 5353, 5355],
        "action": "reject",
    },
    {
        "ip_cidr": ["224.0.0.0/3", "ff00::/8"],
        "action": "reject",
    },
)


def _node(link: str):
    node = parse_single(link)
    normalize_node_outbound(node)
    return node


def _document() -> ParsedSingboxDocument:
    payload = {
        "inbounds": [{"type": "tun", "tag": "tun-in"}],
        "outbounds": [
            {"type": "proxy", "tag": "proxy"},
            {"type": "direct", "tag": "direct"},
            {"type": "block", "tag": "block"},
        ],
        "route": {
            "rules": [
                {"action": "sniff"},
                {"action": "hijack-dns"},
                {"domain_suffix": ["imported.example"], "action": "reject"},
                {"action": "route", "outbound": "direct"},
            ]
        },
    }
    return ParsedSingboxDocument(
        source_path=Path("/tmp/template.json"),
        text=json.dumps(payload),
        text_hash="hash",
        payload=payload,
        has_proxy_outbound=True,
    )


def _planned_rules(preset_id: str = "blocked") -> list[dict]:
    selected = _node("hysteria2://secret@127.0.0.1:443?sni=example.com#one")
    other = _node("hysteria2://secret@127.0.0.2:443?sni=example.com#two")
    routing = RoutingSettings(
        mode="rule",
        preset_id=preset_id,
        tun_default_outbound="direct",
        process_rules=[{"process": "qbittorrent", "action": "direct"}],
    )
    plan = plan_singbox_runtime(
        _document(),
        selected,
        routing=routing,
        tun_mode=True,
        enable_hot_switch=True,
        hot_switch_nodes=[selected, other],
        tun_strict_route=False,
        tun_stack="mixed",
        tun_mtu=9000,
    )
    return plan.singbox_config["route"]["rules"]


def test_rule_insert_index_skips_base_rules_before_gui_block() -> None:
    rules = [
        {"action": "sniff"},
        {"action": "route-options", "protocol": ["tls"]},
        {"inbound": ["tun-in"], "protocol": "quic", "action": "reject"},
        {"action": "hijack-dns"},
        *_NOISY_REJECTS,
        {"domain_suffix": ["gui.example"], "action": "route", "outbound": "proxy"},
    ]

    assert _singbox_runtime_rule_insert_index(rules) == 6


def test_tun_base_rules_stay_ahead_of_gui_block() -> None:
    rules = _planned_rules()

    def index_of(predicate) -> int:
        return next(index for index, rule in enumerate(rules) if predicate(rule))

    hijack = index_of(lambda rule: rule.get("action") == "hijack-dns")
    quic_reject = index_of(
        lambda rule: rule.get("inbound") == ["tun-in"] and rule.get("protocol") == "quic"
    )
    local_proxy = index_of(
        lambda rule: rule.get("inbound") == ["socks-in", "http-in"]
    )
    gui_process = index_of(lambda rule: "qbittorrent" in (rule.get("process_name") or []))

    assert quic_reject < hijack < gui_process
    assert local_proxy < gui_process


def test_imported_catch_all_rule_stays_after_gui_block() -> None:
    rules = _planned_rules()

    gui_process = next(
        index
        for index, rule in enumerate(rules)
        if "qbittorrent" in (rule.get("process_name") or [])
    )
    catch_all = next(
        index
        for index, rule in enumerate(rules)
        if rule.get("action") == "route"
        and rule.get("outbound") == "direct"
        and set(rule) <= {"action", "outbound"}
    )

    assert gui_process < catch_all
