"""Diagnostics must retain neighbouring stations and their membership evidence."""

import asyncio
from types import SimpleNamespace

from custom_components.powerline.diagnostics import (
    async_get_config_entry_diagnostics,
)

NEIGHBOUR_MAC = "AA:BB:CC:DD:EE:04"


def test_diagnostics_exports_same_network_and_membership_for_neighbour():
    device = {
        "mac": NEIGHBOUR_MAC,
        "same_network": False,
        "tx_rate": 0,
        "rx_rate": 0,
        "_online": True,
    }
    topology_node = {
        "mac": NEIGHBOUR_MAC,
        "name": NEIGHBOUR_MAC,
        "same_network": False,
        "membership": "neighbour",
        "role": "unknown",
        "online": True,
    }
    coordinator = SimpleNamespace(
        devices={NEIGHBOUR_MAC: device},
        data={
            "topology": {
                "nodes": [topology_node],
                "edges": [],
                "analysis": {},
            }
        },
        hp=SimpleNamespace(_chipset="broadcom", plc_links={}, rate_samples=[]),
        poll_history=[
            {
                "timestamp": "2026-12-09T00:00:00+00:00",
                "status": "success",
                "discovered_count": 1,
                "devices": [
                    {
                        "mac": NEIGHBOUR_MAC,
                        "same_network": False,
                        "tx_rate": 0,
                        "rx_rate": 0,
                        "status": "ok",
                    }
                ],
            }
        ],
    )
    entry = SimpleNamespace(
        entry_id="entry-test",
        version=1,
        minor_version=0,
        data={},
        options={},
    )
    hass = SimpleNamespace(
        data={
            "integrations": {"powerline": SimpleNamespace(version="test")},
            "powerline": {"entry-test": coordinator},
        }
    )

    diagnostics = asyncio.run(async_get_config_entry_diagnostics(hass, entry))

    adapter = diagnostics["adapters"][0]
    node = diagnostics["topology"]["nodes"][0]
    poll_device = diagnostics["poll_history"][0]["devices"][0]
    for exported in (adapter, node, poll_device):
        assert exported["same_network"] is False
        assert exported["membership"] == "neighbour"
