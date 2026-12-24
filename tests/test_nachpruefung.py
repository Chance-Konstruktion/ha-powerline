"""Nachprüfung durch DeepSeek: jeder Test war vor der Korrektur rot."""

import struct
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from custom_components.powerline import homeplug as _MODULE
from custom_components.powerline.homeplug.parsers import parse_mx_nw_info_cnf


def _mx_frame(mmtype: int, payload: bytes) -> bytes:
    return (
        bytes(6)
        + bytes.fromhex("020000000001")
        + struct.pack("!H", 0x8912)
        + bytes((2,))
        + struct.pack("<H", mmtype)
        + bytes(2)
        + bytes.fromhex("001f84")
        + bytes((1,))
        + payload
    )


def test_parse_mx_nw_info_cnf_multiple_13_byte_stations():
    network = (
        bytes.fromhex("83789fb4d88b0f")
        + bytes((0x0F, 2, 4))
        + bytes.fromhex("ec086b54fee3")
        + bytes((0,))
    )
    station_1 = bytes.fromhex("b01921f5dba7") + bytes((5,)) + bytes.fromhex("d85888000002")
    station_2 = bytes.fromhex("aabbccddeeff") + bytes((6,)) + bytes.fromhex("d85888000003")
    payload = bytes((1,)) + network + bytes((2,)) + station_1 + station_2

    parsed = parse_mx_nw_info_cnf(_mx_frame(0xA029, payload))

    stations = parsed["stations"]
    assert [station["mac"] for station in stations] == [
        "B0:19:21:F5:DB:A7",
        "AA:BB:CC:DD:EE:FF",
    ]
    assert [station["tei"] for station in stations] == [5, 6]
    assert [(station["tx_rate"], station["rx_rate"]) for station in stations] == [(0, 0), (0, 0)]


def _param_reply(value: bytes) -> bytes:
    return _mx_frame(0xA05D, bytes((1, len(value), 0)) + value)


def test_device_info_is_cached_across_fresh_poll_dicts():
    mac = "B0:19:21:F5:DB:A7"
    hp = _MODULE.HomeplugAV("eth0")
    hp._sock_mx = object()
    hp._sock_hpav = object()
    hp._mark_chipset(mac, "broadcom")
    replies = [
        [(0xA05D, mac, _param_reply(b"TL-PA9020"))],
        [(0xA05D, mac, _param_reply(b"1.2.3"))],
    ]
    calls = {"n": 0}

    def send_recv(*args, **kwargs):
        index = calls["n"]
        calls["n"] += 1
        return replies[index] if index < len(replies) else []

    hp._send_recv = send_recv
    first = {mac: hp._new_dev(mac)}
    hp._fetch_device_info(first)
    assert first[mac]["model"] == "TL-PA9020"
    assert first[mac]["firmware_ver"] == "1.2.3"

    calls_before = calls["n"]
    second = {mac: hp._new_dev(mac)}
    hp._fetch_device_info(second)
    assert second[mac]["model"] == "TL-PA9020"
    assert second[mac]["firmware_ver"] == "1.2.3"
    assert calls["n"] == calls_before


def _open_spy(opened):
    def fake_open_socket(self, ethertype, retries=2):
        sock = MagicMock()
        opened.append(sock)
        return sock
    return fake_open_socket


def test_discover_closes_sockets_when_send_fails():
    hp = _MODULE.HomeplugAV("eth0")
    opened = []
    with patch.object(_MODULE.HomeplugAV, "_open_socket", _open_spy(opened)), \
         patch.object(hp, "_send_recv", side_effect=OSError("send: network is down")), \
         pytest.raises(OSError):
        hp.discover(0.1)

    assert len(opened) == 2
    for sock in opened:
        sock.close.assert_called_once()


def test_discover_closes_first_socket_when_second_open_fails():
    hp = _MODULE.HomeplugAV("eth0")
    sock = MagicMock()

    def fake_open(self, ethertype, retries=2):
        if ethertype == _MODULE.ETHERTYPE_HPAV:
            return sock
        raise OSError("no interface")

    with patch.object(_MODULE.HomeplugAV, "_open_socket", fake_open):
        assert hp.discover(0.1) == []

    sock.close.assert_called_once()
    assert hp._sock_hpav is None


def test_pib_size_probe_is_retried_after_a_transient_failure():
    from custom_components.powerline.homeplug.av1300 import AV1300_PIB_SIZE

    mac = "3C:52:A1:A9:1C:4F"
    hp = _MODULE.HomeplugAV("eth0")
    with patch.object(hp, "_qca_read_chunk", side_effect=OSError("timeout")):
        assert hp._pib_size(mac) == _MODULE.QCA_PIB_SIZE

    def fake_chunk(dst, mac, offset, clen):
        return b"\x00" * clen if offset + clen <= AV1300_PIB_SIZE else None

    with patch.object(hp, "_qca_read_chunk", side_effect=fake_chunk):
        assert hp._pib_size(mac) == AV1300_PIB_SIZE


def test_offline_cco_uses_the_dark_icon():
    from custom_components.powerline.spatial import PowerlineSpatialAdapter

    coordinator = SimpleNamespace(
        data={
            "topology": {
                "nodes": [
                    {"mac": "AA:BB", "name": "Router", "online": False, "role": "CCo"}
                ],
                "edges": [],
            }
        },
        adapter_name=lambda mac: mac,
    )
    with patch("custom_components.powerline.spatial.device_for_mac", return_value=None):
        nodes = PowerlineSpatialAdapter(SimpleNamespace(data={}), coordinator).async_data()["nodes"]

    assert nodes[0]["state"] == "offline"
    assert nodes[0]["icon"] == "mdi:lan-disconnect"


def test_raw_frames_mask_get_param_values_and_qca_link_stats():
    import sys
    import types

    if "homeassistant.components.diagnostics" not in sys.modules:
        module = types.ModuleType("homeassistant.components.diagnostics")
        module.async_redact_data = lambda data, to_redact: data
        sys.modules["homeassistant.components.diagnostics"] = module
    from custom_components.powerline.diagnostics import _safe_raw_frames

    source = bytes.fromhex("02504c420001")
    foreign_mac = bytes.fromhex("deadc0ffee01")
    foreign_nid = bytes.fromhex("11223344556677")

    mx_get_param = (
        foreign_mac + source + bytes.fromhex("8912")
        + bytes((2,)) + (0xA05D).to_bytes(2, "little") + bytes(2)
        + bytes.fromhex("001f84") + bytes((1,))
        + bytes((1, 7, 0)) + foreign_nid + foreign_mac
    )
    qca_link_stats = (
        foreign_mac + source + bytes.fromhex("88e1")
        + bytes((1,)) + (0xA031).to_bytes(2, "little") + bytes(2)
        + bytes.fromhex("00b052") + bytes((1,)) + foreign_mac + foreign_nid
    )
    ids = {":".join(f"{part:02X}" for part in source): "adapter_01"}

    for label, frame in (
        ("0xA05D", mx_get_param),
        ("0xA031", qca_link_stats),
    ):
        hp = SimpleNamespace(
            raw_frame_snapshot=lambda frame=frame: (
                {"timestamp": 1.0, "frame": frame},
            )
        )
        exported = _safe_raw_frames(hp, ids, [])
        frame_hex = exported["frames_by_adapter"]["adapter_01"][0]["frame_hex"]
        assert foreign_mac.hex() not in frame_hex, label
        assert foreign_nid.hex() not in frame_hex, label


def test_mixed_led_table_reports_unknown_state():
    from custom_components.powerline.homeplug.av1300 import AV1300_PIB_SIZE
    from custom_components.powerline.homeplug.const import QCA_LED_OFFSETS
    from custom_components.powerline.homeplug.fritz import (
        AVM_PIB_SIZE,
        FRITZ_LED_OFF,
        FRITZ_LED_OFFSETS,
        FRITZ_LED_ON,
    )

    cases = [
        ("5C:49:79:11:22:33", AVM_PIB_SIZE, FRITZ_LED_OFFSETS[0],
         FRITZ_LED_ON, FRITZ_LED_OFF, FRITZ_LED_OFFSETS),
        ("EC:08:6B:54:FE:E3", _MODULE.QCA_PIB_SIZE, QCA_LED_OFFSETS[0],
         0x00, 0x01, QCA_LED_OFFSETS),
    ]
    assert cases[1][1] != AV1300_PIB_SIZE
    for mac, size, first_off, on_val, off_val, offsets in cases:
        pib = bytearray(size)
        pib[first_off] = on_val
        for offset in offsets[1:]:
            pib[offset] = off_val
        hp = _MODULE.HomeplugAV("eth0")
        hp._chipset_by_mac = {mac: "qualcomm"}
        with patch.object(hp, "_open_hpav"), patch.object(hp, "_close"), \
             patch.object(hp, "_pib_size", return_value=size), \
             patch.object(hp, "_qca_read_pib", return_value=bytes(pib)):
            states = hp.query_device_states([mac])
        assert states[mac]["led"] is None, mac


def test_parse_mx_get_param_cnf_rejects_invalid_or_truncated_value():
    from custom_components.powerline.homeplug.parsers import parse_mx_get_param_cnf

    invalid_octets = _mx_frame(0xA05D, bytes((0, 1, 0)) + bytes.fromhex("02a00112"))
    truncated = _mx_frame(0xA05D, bytes((4, 2, 0)) + bytes.fromhex("02a00112"))
    assert parse_mx_get_param_cnf(invalid_octets) == b""
    assert parse_mx_get_param_cnf(truncated) == b""


def test_remote_probe_rejects_invalid_address_and_answers_as_probe_error():
    from custom_components.powerline.remote import ProbeError, RemoteHomeplug

    with pytest.raises(ProbeError):
        RemoteHomeplug("").ping()

    hp = RemoteHomeplug("http://127.0.0.1:9")
    hp._get = lambda path: []
    with pytest.raises(ProbeError):
        hp.ping()
    with pytest.raises(ProbeError):
        hp.discover(1.0)
    with pytest.raises(ProbeError):
        hp.query_device_states(["AA:BB:CC:DD:EE:FF"])


def test_truncated_station_lists_do_not_create_zero_mac_stations():
    from custom_components.powerline.homeplug.parsers import (
        parse_discover_cnf,
        parse_mx_nw_info_cnf,
    )

    discover_frame = (
        bytes(6) + bytes.fromhex("020000000001") + bytes.fromhex("88e1")
        + bytes((1,)) + (0x0015).to_bytes(2, "little") + bytes(2)
        + bytes((2,))
        + bytes.fromhex("021122334455") + bytes((1, 1)) + bytes(4)
        + bytes(12)
    )
    assert [s["mac"] for s in parse_discover_cnf(discover_frame)] == [
        "02:11:22:33:44:55"
    ]

    network = (
        bytes.fromhex("83789fb4d88b0f")
        + bytes((0x0F, 2, 4))
        + bytes.fromhex("ec086b54fee3")
        + bytes((0,))
    )
    station = bytes.fromhex("b01921f5dba7") + bytes((5,)) + bytes.fromhex("d85888000002")
    payload = bytes((1,)) + network + bytes((2,)) + station + bytes(13)
    parsed = parse_mx_nw_info_cnf(_mx_frame(0xA029, payload))
    assert [s["mac"] for s in parsed["stations"]] == ["B0:19:21:F5:DB:A7"]


def test_consumer_correlation_does_not_round_a_drop_up_over_the_threshold():
    from custom_components.powerline.consumer_analysis import correlate_power_and_rate

    power = []
    rates = []
    for day in range(3):
        start = float(day * 86400)
        power.extend([(start + 3600, 0.0), (start + 7200, 600.0)])
        rates.extend((start + 3600 + i * 120, 1000.0) for i in range(6))
        rates.extend((start + 7200 + i * 120, 705.0) for i in range(6))

    assert correlate_power_and_rate(power, rates) is None


def _info_poll(hp, mac, replies):
    """One poll on a fresh dict; returns the device and the number of requests."""
    queue = list(replies)
    calls = []

    def send_recv(*args, **kwargs):
        calls.append(args)
        return queue.pop(0) if queue else []

    hp._send_recv = send_recv
    devices = {mac: hp._new_dev(mac)}
    hp._fetch_device_info(devices)
    return devices[mac], len(calls)


def _info_hp(mac):
    hp = _MODULE.HomeplugAV("eth0")
    hp._sock_mx = object()
    hp._sock_hpav = object()
    hp._mark_chipset(mac, "broadcom")
    return hp


def test_firmware_update_is_noticed_without_a_restart():
    mac = "B0:19:21:F5:DB:A7"
    hp = _info_hp(mac)
    old = [[(0xA05D, mac, _param_reply(b"TL-PA9020"))], [(0xA05D, mac, _param_reply(b"1.2.3"))]]
    new = [[(0xA05D, mac, _param_reply(b"TL-PA9020"))], [(0xA05D, mac, _param_reply(b"1.2.4"))]]
    assert _info_poll(hp, mac, old)[0]["firmware_ver"] == "1.2.3"
    hp._device_info_cache[mac]["at"] -= 3601
    # Silent when asked again: the last known values stay visible.
    dev, calls = _info_poll(hp, mac, [])
    assert (dev["model"], dev["firmware_ver"]) == ("TL-PA9020", "1.2.3")
    assert calls > 0
    # Still due, so the next poll asks again and gets the new version.
    assert _info_poll(hp, mac, new)[0]["firmware_ver"] == "1.2.4"
    assert _info_poll(hp, mac, [])[1] == 0


def test_lost_model_answer_is_asked_for_again():
    mac = "B0:19:21:F5:DB:A7"
    hp = _info_hp(mac)
    dev, _ = _info_poll(hp, mac, [[], [(0xA05D, mac, _param_reply(b"1.2.3"))]])
    assert (dev["model"], dev["firmware_ver"]) == ("", "1.2.3")
    dev, _ = _info_poll(hp, mac, [[(0xA05D, mac, _param_reply(b"TL-PA9020"))]])
    assert (dev["model"], dev["firmware_ver"]) == ("TL-PA9020", "1.2.3")
