"""Tests for privacy-safe Powerline diagnostics."""

from __future__ import annotations

import asyncio
import json
import sys
import types
from types import SimpleNamespace



def _fake_async_redact_data(data, to_redact):
    """Small test stand-in for Home Assistant's recursive redaction helper."""
    if isinstance(data, dict):
        return {
            key: (
                "**REDACTED**"
                if key in to_redact and value is not None and value != ""
                else _fake_async_redact_data(value, to_redact)
            )
            for key, value in data.items()
        }
    if isinstance(data, list):
        return [_fake_async_redact_data(value, to_redact) for value in data]
    if isinstance(data, tuple):
        return tuple(_fake_async_redact_data(value, to_redact) for value in data)
    return data


# tests/ uses lightweight Home Assistant stubs from conftest.py. Provide the
# one diagnostics utility this module imports, with the documented semantics.
if "homeassistant.components.diagnostics" not in sys.modules:
    diagnostics_module = types.ModuleType("homeassistant.components.diagnostics")
    diagnostics_module.async_redact_data = _fake_async_redact_data
    sys.modules["homeassistant.components.diagnostics"] = diagnostics_module
    components_module = sys.modules.get("homeassistant.components")
    if components_module is not None:
        components_module.diagnostics = diagnostics_module


# Diagnostics resolves the integration version through the loaded integration
# object instead of reading manifest.json on the event loop (#12). Stub the
# loader with Home Assistant's lookup semantics: KeyError when not loaded.
if "homeassistant.loader" not in sys.modules:
    loader_module = types.ModuleType("homeassistant.loader")

    def _fake_async_get_loaded_integration(hass, domain):
        integration = hass.data.get("integrations", {}).get(domain)
        if integration is None:
            raise KeyError(domain)
        return integration

    loader_module.async_get_loaded_integration = _fake_async_get_loaded_integration
    sys.modules["homeassistant.loader"] = loader_module

from custom_components.powerline.diagnostics import (  # noqa: E402
    async_get_config_entry_diagnostics,
)


MAC_ONE = "AA:BB:CC:DD:EE:01"
MAC_TWO = "AA:BB:CC:DD:EE:02"


def _poll(index: int) -> dict:
    timed_out = index == 21
    return {
        "timestamp": str(index),
        "status": "success" if not timed_out else "partial",
        "discovered_count": 1,
        "error_type": None,
        "timed_out": False,
        "state_query_error_type": None,
        "devices": [
            {
                "mac": MAC_ONE,
                "status": "ok" if not timed_out else "not_seen",
                "error": None if not timed_out else "no_response_during_discovery",
                "timed_out": timed_out,
                "online": not timed_out,
                "missed_polls": 0 if not timed_out else 1,
                "model": "PLA5456",
                "firmware": "1.0",
                "chipset": "qualcomm",
                "tx_rate": 480,
                "rx_rate": 460,
            }
        ],
    }


def test_diagnostics_contains_expected_data_and_redacts_sensitive_values():
    coordinator = SimpleNamespace(
        devices={
            MAC_ONE: {
                "mac": MAC_ONE,
                "model": "PLA5456",
                "firmware_ver": "1.0",
                "chipset": "qualcomm",
                "tx_rate": 480,
                "rx_rate": 460,
                "_online": True,
                "name": "private-adapter-name",
            },
            MAC_TWO: {
                "mac": MAC_TWO,
                "model": "PLA5456",
                "firmware_ver": "1.0",
                "chipset": "qualcomm",
                "tx_rate": 420,
                "rx_rate": 400,
                "_online": False,
            },
        },
        data={
            "topology": {
                "nodes": [
                    {
                        "mac": MAC_ONE,
                        "name": MAC_ONE,
                        "model": "PLA5456",
                        "manufacturer": "Zyxel",
                        "firmware": "1.0",
                        "chipset": "qualcomm",
                        "role": "CCo",
                        "online": True,
                        "last_update": "2026-01-01T00:00:00+00:00",
                    },
                    {
                        "mac": MAC_TWO,
                        "name": MAC_TWO,
                        "model": "PLA5456",
                        "manufacturer": "Zyxel",
                        "firmware": "1.0",
                        "chipset": "qualcomm",
                        "role": "Station",
                        "online": False,
                        "last_update": "2026-01-01T00:00:00+00:00",
                    },
                ],
                "edges": [
                    {
                        "source": MAC_ONE,
                        "destination": MAC_TWO,
                        "tx_phy_rate": 480,
                        "rx_phy_rate": 460,
                        "average_rate": 470,
                        "link_quality": "yellow",
                        "estimated": False,
                        "timestamp": "2026-01-01T00:00:00+00:00",
                    }
                ],
                "analysis": {
                    "worst_link": {
                        "source": MAC_ONE,
                        "destination": MAC_TWO,
                        "tx_phy_rate": 480,
                        "rx_phy_rate": 460,
                        "average_rate": 470,
                        "link_quality": "yellow",
                        "estimated": False,
                        "timestamp": "2026-01-01T00:00:00+00:00",
                    },
                    "best_adapter": MAC_ONE,
                    "offline_adapters": [MAC_TWO],
                    "new_adapters": [MAC_ONE],
                },
            }
        },
        hp=SimpleNamespace(
            _chipset="qualcomm",
            plc_links={(MAC_ONE, MAC_TWO): {"tx_rate": 480, "rx_rate": 460}},
            rate_samples=[
                {
                    "responder": MAC_ONE,
                    "peer": MAC_TWO,
                    "direction": "tx",
                    "raw": "0x01D0",
                    "flag_nibble": "0x0",
                    "capability_bit": False,
                    "rate": 480,
                }
            ],
        ),
        poll_history=[_poll(index) for index in range(22)],
    )
    entry = SimpleNamespace(
        entry_id="entry-test",
        version=1,
        minor_version=2,
        data={
            "interface": "enp2s0",
            "probe_url": "http://powerline-host.local:8765",
            "probe_token": "top-secret-probe-token",
            "devices": [
                {
                    "mac": MAC_ONE,
                    "plcmac": MAC_ONE,
                    "hostname": "homeplug-host.local",
                    "ip_address": "192.0.2.15",
                    "serial_number": "SERIAL-991",
                    "name": "private-adapter-name",
                    "model": "PLA5456",
                }
            ],
        },
        options={"scan_interval": 120, "password": "secret-option-password"},
    )
    hass = SimpleNamespace(
        data={
            "integrations": {"powerline": SimpleNamespace(version="261031")},
            "powerline": {"entry-test": coordinator},
        }
    )

    diagnostics = asyncio.run(async_get_config_entry_diagnostics(hass, entry))
    exported = json.dumps(diagnostics)

    assert diagnostics["integration"]["domain"] == "powerline"
    assert diagnostics["integration"]["version"]
    assert diagnostics["entry"]["options"]["scan_interval"] == 120
    assert len(diagnostics["adapters"]) == 2
    assert diagnostics["adapters"][0]["model"] == "PLA5456"
    assert diagnostics["adapters"][0]["firmware"] == "1.0"
    assert diagnostics["adapters"][0]["chipset"] == "qualcomm"
    assert len(diagnostics["topology"]["nodes"]) == 2
    assert diagnostics["topology"]["edges"][0]["source"] == "adapter_01"
    assert diagnostics["plc_links"][0]["responder"] == "adapter_01"
    assert len(diagnostics["poll_history"]) == 20
    assert diagnostics["poll_history"][0]["timestamp"] == "2"
    assert diagnostics["poll_history"][-1]["timestamp"] == "21"
    assert diagnostics["poll_history"][-1]["devices"][0]["timed_out"] is True
    assert (
        diagnostics["poll_history"][-1]["devices"][0]["error"]
        == "no_response_during_discovery"
    )
    assert diagnostics["rate_samples"][0]["responder"] == "**REDACTED**"
    assert diagnostics["rate_sample_summary"]["total"] == 1

    for sensitive_value in (
        MAC_ONE,
        MAC_TWO,
        "192.0.2.15",
        "powerline-host.local",
        "homeplug-host.local",
        "top-secret-probe-token",
        "secret-option-password",
        "SERIAL-991",
        "enp2s0",
        "private-adapter-name",
    ):
        assert sensitive_value not in exported
    assert "**REDACTED**" in exported


def test_diagnostics_version_comes_from_the_loaded_integration():
    """(#12) Diagnostics runs on the event loop, so the version must come
    from the loaded integration object — not from reading manifest.json."""
    hass = SimpleNamespace(
        data={
            "integrations": {"powerline": SimpleNamespace(version="42.0-test")},
            "powerline": {},
        }
    )
    entry = SimpleNamespace(
        entry_id="entry-test", version=1, minor_version=2, data={}, options={}
    )

    diagnostics = asyncio.run(async_get_config_entry_diagnostics(hass, entry))

    assert diagnostics["integration"]["domain"] == "powerline"
    assert diagnostics["integration"]["version"] == "42.0-test"


def test_raw_frame_types_mask_foreign_addresses_and_network_ids():
    """Each documented response layout masks foreign addresses, not just known devices."""
    from custom_components.powerline.diagnostics import _safe_raw_frames

    source = bytes.fromhex("02504c420001")
    foreign_mac = bytes.fromhex("deadc0ffee01")
    foreign_nid = bytes.fromhex("11223344556677")
    destination = foreign_mac

    def hpav(mmtype: int, payload: bytes, oui: bytes = b"") -> bytes:
        return (
            destination + source + bytes.fromhex("88e1")
            + bytes((1,)) + mmtype.to_bytes(2, "little") + bytes(2)
            + oui + payload
        )

    def mx(mmtype: int, payload: bytes) -> bytes:
        return (
            destination + source + bytes.fromhex("8912")
            + bytes((2,)) + mmtype.to_bytes(2, "little") + bytes(2)
            + bytes.fromhex("001f84") + bytes((1,)) + payload
        )

    # CC_DISCOVER_LIST.CNF: one 12-byte station record.
    discover = hpav(
        0x0015,
        bytes((1,)) + foreign_mac + foreign_nid[:6] + foreign_nid[6:],
    )
    # Status indication: preserve eight state/rate bytes; redact unknown extension.
    status = mx(0x6046, bytes(8) + foreign_nid)
    # Broadcom station-stat rows plus an unknown firmware extension.
    nw_stats = mx(0xA02D, bytes((1,)) + foreign_mac + bytes(4) + foreign_nid)
    link_stats = mx(0xA033, bytes((1,)) + foreign_mac + bytes(4) + foreign_nid)
    # Station Info: three-byte prefix, MAC, rate pair, then opaque tail.
    station_info = mx(0xA04D, bytes(3) + foreign_mac + bytes(4) + foreign_nid)
    # QCA NW_STATS: OUI, count, MAC/rates, then opaque firmware extension.
    qca_stats = hpav(0xA049, bytes((1,)) + foreign_mac + bytes(4) + foreign_nid, bytes.fromhex("00b052"))
    # A029 first network record: NID, SNID, TEI, role, CCo MAC, flag.
    nw_info = mx(
        0xA029,
        bytes((1,)) + foreign_nid + bytes((7, 1, 0)) + foreign_mac + bytes((0,))
        + bytes((0,)),
    )
    # A075 is deliberately opaque: mask all payload bytes as layout may move.
    qca_extended = hpav(
        0xA075, foreign_mac + foreign_nid + bytes.fromhex("aabbccddeeff"),
        bytes.fromhex("00b052"),
    )

    samples = [
        ("0x0015", discover, True),
        ("0x6046", status, True),
        ("0xA02D", nw_stats, True),
        ("0xA033", link_stats, True),
        ("0xA04D", station_info, True),
        ("0xA049", qca_stats, True),
        ("0xA029", nw_info, True),
        ("0xA075", qca_extended, True),
    ]
    ids = {":".join(f"{part:02X}" for part in source): "adapter_01"}

    for frame_type, frame, carries_nid in samples:
        hp = SimpleNamespace(
            raw_frame_snapshot=lambda frame=frame: (
                {"timestamp": 1.0, "frame": frame},
            )
        )
        exported = _safe_raw_frames(hp, ids, [])
        frame_hex = exported["frames_by_adapter"]["adapter_01"][0]["frame_hex"]
        assert foreign_mac.hex() not in frame_hex, frame_type
        if carries_nid:
            assert foreign_nid.hex() not in frame_hex, frame_type


def test_a029_station_list_variants_leave_no_plaintext_mac():
    """(#23) A029 appends station lists whose entry size varies by firmware.

    The station-list parsing guessed a 13-byte entry but advanced by up to
    17, leaving plaintext MAC bytes in the export, and never masked bytes
    after the parsed entries. The fix masks the entire remainder after the
    counted network records, so no real MAC may appear for either entry size.
    """
    from custom_components.powerline.diagnostics import _safe_raw_frames

    source = bytes.fromhex("02504c420001")
    cco_mac = bytes.fromhex("d85888000001")
    sta_13_a = bytes.fromhex("d85888000002")
    bridge_13_a = bytes.fromhex("d85888000003")
    sta_13_b = bytes.fromhex("d85888000004")
    bridge_13_b = bytes.fromhex("d85888000005")
    sta_17 = bytes.fromhex("d85888000006")
    bridge_17 = bytes.fromhex("d85888000007")
    trailing_mac = bytes.fromhex("d85888000008")
    nid = bytes.fromhex("11223344556677")

    def mx(mmtype: int, payload: bytes) -> bytes:
        return (
            cco_mac + source + bytes.fromhex("8912")
            + bytes((2,)) + mmtype.to_bytes(2, "little") + bytes(2)
            + bytes.fromhex("001f84") + bytes((1,)) + payload
        )

    network_record = nid + bytes((7, 1, 0)) + cco_mac + bytes((0,))
    # Two 13-byte station entries (MAC, TEI, bridge MAC) and nothing after
    # them: the old parser advanced by 17 per entry and ran out of bytes.
    frame_13 = mx(
        0xA029,
        bytes((1,)) + network_record + bytes((2,))
        + sta_13_a + bytes((1,)) + bridge_13_a
        + sta_13_b + bytes((2,)) + bridge_13_b,
    )
    # One 17-byte entry with rate fields, followed by firmware bytes that
    # contain another station MAC: the old code left this tail unmasked.
    frame_17 = mx(
        0xA029,
        bytes((1,)) + network_record + bytes((1,))
        + sta_17 + bytes((3,)) + bridge_17 + bytes((0x40, 0x1F))
        + trailing_mac + bytes((9,)),
    )

    ids = {":".join(f"{part:02X}" for part in source): "adapter_01"}
    for label, frame, macs in (
        ("13-byte entries", frame_13, (sta_13_a, bridge_13_a, sta_13_b, bridge_13_b)),
        ("17-byte entries", frame_17, (sta_17, bridge_17, trailing_mac)),
    ):
        hp = SimpleNamespace(
            raw_frame_snapshot=lambda frame=frame: (
                {"timestamp": 1.0, "frame": frame},
            )
        )
        exported = _safe_raw_frames(hp, ids, [])
        frame_hex = exported["frames_by_adapter"]["adapter_01"][0]["frame_hex"]
        for mac in macs:
            assert mac.hex() not in frame_hex, label
        assert "MEDIAXTREAM A029 opaque station-list tail" in exported["redactions"], label


def test_a029_second_network_record_is_masked_whole():
    """The documented 19-byte records: no byte of a neighbour's NID survives."""
    from custom_components.powerline.diagnostics import _safe_raw_frames

    source = bytes.fromhex("02504c420001")
    own_nid, other_nid = bytes.fromhex("a1b2c3d4e5f603"), bytes.fromhex("d1d2d3d4d5d6d7")
    own_cco, other_cco = bytes.fromhex("02504c420003"), bytes.fromhex("e1e2e3e4e5e6")
    frame = (
        source + source + bytes.fromhex("8912" "0229a00000" "001f8401") + bytes((2,))
        + own_nid + bytes((7, 14, 4)) + own_cco + bytes((0, 0, 0))
        + other_nid + bytes(3) + other_cco + bytes((0, 0, 1)) + bytes(12)
    )
    hp = SimpleNamespace(
        raw_frame_snapshot=lambda: ({"timestamp": 1.0, "frame": frame},)
    )
    exported = _safe_raw_frames(hp, {"02:50:4C:42:00:01": "adapter_01"}, [])
    safe = bytes.fromhex(exported["frames_by_adapter"]["adapter_01"][0]["frame_hex"])
    # Second record: NID at 43, SNID/TEI/role at 50, CCo at 53, then the flags.
    # With 17-byte records the end of the NID (48, 49) and of the CCo (57) stayed.
    assert safe[48:50] + safe[57:58] != frame[48:50] + frame[57:58]
    assert safe[50:53] == frame[50:53] and safe[59:62] == frame[59:62]
