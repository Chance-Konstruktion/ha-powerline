"""Nachprüfung durch DeepSeek: jeder Test war vor der Korrektur rot."""

import struct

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
