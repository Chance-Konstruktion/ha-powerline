"""Regression tests for stations visible from neighbouring HomePlug networks."""

import json
from pathlib import Path

from custom_components.powerline.membership import (
    MEMBER,
    NEIGHBOUR,
    UNKNOWN,
    device_membership,
    member_devices,
    restore_legacy_membership,
)
from custom_components.powerline.topology import TopologyManager

FIXTURE = Path(__file__).parent / "fixtures" / "neighbour_network.json"


def _issue_devices():
    """Load the four-station capture pattern attached to issue #20."""
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return {device["mac"]: device for device in payload["devices"]}


def test_issue_fixture_classifies_three_members_and_one_neighbour():
    devices = _issue_devices()

    memberships = {mac: device_membership(device) for mac, device in devices.items()}

    assert list(memberships.values()).count(MEMBER) == 3
    assert list(memberships.values()).count(NEIGHBOUR) == 1
    assert memberships["AA:BB:CC:DD:EE:01"] == NEIGHBOUR


def test_false_same_network_without_positive_evidence_is_neighbour():
    assert device_membership(
        {"same_network": False, "tx_rate": 0, "rx_rate": 0}
    ) == NEIGHBOUR


def test_local_discover_responder_is_member_without_phy_rates():
    assert device_membership({
        "_local_responder": True,
        "same_network": None,
        "tx_rate": 0,
        "rx_rate": 0,
    }) == MEMBER


def test_legacy_snapshot_without_membership_is_restored_as_member():
    old_snapshot = {"mac": "AA:BB:CC:DD:EE:20", "model": "Older adapter"}

    restored = restore_legacy_membership([old_snapshot])

    assert old_snapshot == {"mac": "AA:BB:CC:DD:EE:20", "model": "Older adapter"}
    assert restored[0]["membership"] == MEMBER
    assert device_membership(restored[0]) == MEMBER
    # Fresh explicit neighbour evidence must override the legacy fallback.
    assert device_membership({**restored[0], "same_network": False}) == NEIGHBOUR


def test_legacy_snapshot_with_false_same_network_is_restored_as_neighbour():
    """(#21) An explicit neighbour hint wins over the legacy member backfill."""
    old_snapshot = {"mac": "AA:BB:CC:DD:EE:21", "same_network": False}
    unhinted = {"mac": "AA:BB:CC:DD:EE:22", "same_network": None}

    restored = restore_legacy_membership([old_snapshot, unhinted])

    assert restored[0]["membership"] == NEIGHBOUR
    assert restored[1]["membership"] == MEMBER


def test_positive_member_evidence_wins_over_negative_flag():
    assert device_membership(
        {"same_network": False, "tx_rate": 120, "rx_rate": 80}
    ) == MEMBER
    assert device_membership(
        {"same_network": False, "_broadcom_discovered": True}
    ) == MEMBER


def test_missing_membership_evidence_is_unknown_not_member():
    assert device_membership({"tx_rate": 0, "rx_rate": 0}) == UNKNOWN


def test_explicit_neighbour_flag_overrides_stale_persisted_member():
    assert device_membership({
        "same_network": False,
        "membership": MEMBER,
        "tx_rate": 0,
        "rx_rate": 0,
    }) == NEIGHBOUR


def test_topology_keeps_neighbour_visible_without_counting_it_as_adapter():
    devices = _issue_devices()
    topology = TopologyManager().update(devices)

    neighbour_mac = "AA:BB:CC:DD:EE:01"
    assert len(topology["nodes"]) == 4
    neighbour = next(node for node in topology["nodes"] if node["mac"] == neighbour_mac)
    assert neighbour["membership"] == NEIGHBOUR
    assert neighbour["same_network"] is False
    assert topology["analysis"]["new_adapters"] == [
        mac for mac, dev in sorted(devices.items())
        if device_membership(dev) == MEMBER
    ]
    assert topology["analysis"]["offline_adapters"] == []
    assert all(
        neighbour_mac not in (edge["source"], edge["destination"])
        for edge in topology["edges"]
    )


def test_neighbour_seen_event_is_not_new_adapter_event():
    devices = _issue_devices()
    manager = TopologyManager()

    manager.update(devices)
    events = manager.drain_events()

    neighbour_mac = "AA:BB:CC:DD:EE:01"
    assert any(
        event["event"] == "neighbour_seen" and event["mac"] == neighbour_mac
        for event in events
    )
    assert not any(
        event["event"] == "adapter_online" and event["mac"] == neighbour_mac
        for event in events
    )


def test_dynamic_platform_filter_returns_only_members_for_entity_factories():
    devices = list(_issue_devices().values())
    unknown_mac = "AA:BB:CC:DD:EE:99"
    devices.append({
        "mac": unknown_mac,
        "same_network": None,
        "tx_rate": 0,
        "rx_rate": 0,
    })

    selected = member_devices(devices)

    assert {device["mac"] for device in selected} == {
        mac for mac, device in _issue_devices().items()
        if device_membership(device) == MEMBER
    }
    assert len(selected) == 3
