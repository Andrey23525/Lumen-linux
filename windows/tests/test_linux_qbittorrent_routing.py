from __future__ import annotations

import pytest

from xray_fluent.app_controller import apply_qbittorrent_direct_update_once
from xray_fluent.models import AppState, RoutingSettings
from xray_fluent.routing_runtime import apply_singbox_gui_routing, build_singbox_gui_route_rules


@pytest.fixture()
def linux(monkeypatch):
    monkeypatch.setattr("xray_fluent.app_controller.IS_LINUX", True)


def _qbittorrent_rules(state: AppState) -> list[dict[str, str]]:
    return [
        rule
        for rule in state.routing.process_rules
        if str(rule.get("process") or "") in {"qbittorrent", "qbittorrent-nox"}
    ]


def test_migration_routes_qbittorrent_direct_once(linux) -> None:
    state = AppState(routing=RoutingSettings())

    assert apply_qbittorrent_direct_update_once(state) is True
    assert _qbittorrent_rules(state) == [
        {"process": "qbittorrent", "action": "direct"},
        {"process": "qbittorrent-nox", "action": "direct"},
    ]
    assert apply_qbittorrent_direct_update_once(state) is False
    assert len(_qbittorrent_rules(state)) == 2


def test_migration_keeps_explicit_user_choice(linux) -> None:
    state = AppState(
        routing=RoutingSettings(
            process_rules=[{"process": "qbittorrent", "action": "proxy"}],
        )
    )

    assert apply_qbittorrent_direct_update_once(state) is True

    assert _qbittorrent_rules(state) == [
        {"process": "qbittorrent", "action": "proxy"},
        {"process": "qbittorrent-nox", "action": "direct"},
    ]


def test_migration_is_linux_only(monkeypatch) -> None:
    monkeypatch.setattr("xray_fluent.app_controller.IS_LINUX", False)
    state = AppState(routing=RoutingSettings())

    assert apply_qbittorrent_direct_update_once(state) is False
    assert state.routing.process_rules == []


def test_qbittorrent_direct_rule_precedes_domain_routes() -> None:
    routing = RoutingSettings(
        mode="global",
        preset_id="blocked",
        tun_default_outbound="proxy",
        process_rules=[{"process": "qbittorrent", "action": "direct"}],
    )

    rules, _ = build_singbox_gui_route_rules(routing)

    process_index = next(
        index
        for index, rule in enumerate(rules)
        if rule.get("process_name") == ["qbittorrent"]
    )
    assert rules[process_index]["action"] == "route"
    assert rules[process_index]["outbound"] == "direct"
    assert all(
        "process_name" in rule
        for rule in rules[: process_index + 1]
    )
    proxy_index = next(
        index
        for index, rule in enumerate(rules)
        if rule.get("outbound") == "proxy"
    )
    assert process_index < proxy_index


def test_tun_payload_keeps_qbittorrent_direct() -> None:
    payload = {"route": {"rules": []}, "outbounds": [{"type": "direct", "tag": "proxy"}]}
    routing = RoutingSettings(
        mode="global",
        tun_default_outbound="proxy",
        process_rules=[{"process": "qbittorrent", "action": "direct"}],
    )

    apply_singbox_gui_routing(payload, routing)

    rules = payload["route"]["rules"]
    assert any(
        rule.get("process_name") == ["qbittorrent"]
        and rule.get("outbound") == "direct"
        for rule in rules
    )
