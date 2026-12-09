"""Classify discovered HomePlug stations by network membership."""

from __future__ import annotations

from typing import Any

MEMBER = "member"
NEIGHBOUR = "neighbour"
UNKNOWN = "unknown"


def member_devices(devices: Any) -> list[dict[str, Any]]:
    """Return only devices with positive evidence of local network membership."""
    if not isinstance(devices, (list, tuple)):
        return []
    return [
        device
        for device in devices
        if isinstance(device, dict) and device_membership(device) == MEMBER
    ]


def device_membership(device: Any) -> str:
    """Return whether a discovered station belongs to this PLC network.

    Positive evidence wins over a negative CC_DISCOVER_LIST flag: Broadcom
    MEDIAXTREAM discovery and a station's own non-zero PHY rates identify a
    local member even when an older/partial discovery response disagrees.
    Missing membership data is deliberately unknown, never an implicit member.
    """
    if not isinstance(device, dict):
        return UNKNOWN

    if device.get("_broadcom_discovered"):
        return MEMBER

    for key in ("tx_rate", "rx_rate"):
        try:
            if float(device.get(key) or 0) > 0:
                return MEMBER
        except (TypeError, ValueError):
            continue

    stored_membership = device.get("membership")
    if device.get("same_network") is True:
        return MEMBER
    if device.get("same_network") is False:
        # A persisted member classification may reflect positive evidence
        # (Broadcom discovery / local PHY rates) from the previous session.
        return MEMBER if stored_membership == MEMBER else NEIGHBOUR
    if stored_membership in (MEMBER, NEIGHBOUR, UNKNOWN):
        return stored_membership
    return UNKNOWN
