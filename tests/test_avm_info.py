"""Synthetic frames with display values from an AVM report and fictional MACs."""

from unittest.mock import Mock

import pytest

from custom_components.powerline.homeplug import HomeplugAV
from custom_components.powerline.homeplug.avm_info import (
    parse_confirmation, product_name, version_text,
)

HOST = bytes.fromhex("020000000001")
A = "F0:B0:14:00:00:01"
B = "F0:B0:14:00:00:02"
SRC = bytes.fromhex(A.replace(":", ""))
RELEASE = b"3.1.0.0-39"
VER = bytes([0x31, len(RELEASE)]) + RELEASE
MODEL = b"FRITZ!Powerline 1220E"


def reply(mac=A, kind=0xA001, mmv=0, body=VER):
    return (HOST + bytes.fromhex(mac.replace(":", "")) + b"\x88\xe1"
            + bytes([mmv]) + kind.to_bytes(2, "little")
            + (b"\x00\x42" if mmv else b"") + b"\x00\xb0\x52\x00" + body)


@pytest.mark.parametrize("mmv", [0, 1])
def test_version_frame(mmv):
    wire = reply(mmv=mmv)
    assert parse_confirmation(wire, HOST, SRC, 0xA001, mmv) == VER
    for offset in (0, 6, 12, 14, 15, 17, 19 + 2 * mmv, 20 + 2 * mmv):
        broken = bytearray(wire)
        broken[offset] ^= 1
        assert parse_confirmation(bytes(broken), HOST, SRC, 0xA001, mmv) is None
    for end in range(len(wire)):
        body = parse_confirmation(wire[:end], HOST, SRC, 0xA001, mmv)
        assert not version_text(body or b"")
    assert version_text(VER) == "3.1.0.0-39"
    assert not version_text(b"\x01\x03a\x00b")


def test_no_guess_from_oui_or_chipset():
    for value in ("1220E", "QCA7500", "AVM", "AVM Powerline 1220E extra"):
        assert not product_name(value)
    assert product_name("AVM Powerline 1220E v2") == "FRITZ!Powerline 1220E v2"
    assert product_name("FRITZ!Powerline 1220") == "FRITZ!Powerline 1220"


def adapter():
    hp = HomeplugAV("eth0")
    hp._src_mac = HOST
    hp._send_recv = Mock(return_value=[])
    for mac in (A, B):
        hp._mark_chipset(mac, "qualcomm")
    return hp


def test_two_members_cache_results_across_fresh_poll():
    hp = adapter()
    devices = {A: {"_local_responder": True}, B: {"tx_rate": 84}}
    mfg = bytes([len(MODEL)]) + MODEL
    hp._send_recv.side_effect = [
        [], [(0xA001, A, reply())], [(0xA055, A, reply(kind=0xA055, body=mfg))],
        [(0xA001, B, reply(B, mmv=1, body=b"\x31\x05" + b"2.3.4"))], [],
    ]
    hp._fetch_device_info(devices)
    assert devices[A]["firmware_ver"] == "3.1.0.0-39"
    assert devices[A]["model"] == "FRITZ!Powerline 1220E"
    assert devices[B]["firmware_ver"] == "2.3.4"
    assert not devices[B].get("model")
    assert devices[B]["tx_rate"] == 84
    expected = [(A, "0100a0"), (A, "0000a0"), (A, "0054a0"),
                (B, "0100a0"), (B, "0054a0")]
    for call, (target, header) in zip(hp._send_recv.call_args_list, expected, strict=True):
        frame = call.args[1]
        assert frame[:6] == bytes.fromhex(target.replace(":", ""))
        assert frame[14:17].hex() == header
        assert call.kwargs["expected_src"] == target
    fresh = {A: {"same_network": True}, B: {"tx_rate": 10}}
    hp._fetch_device_info(fresh)
    assert fresh[A]["model"] == devices[A]["model"]
    assert fresh[B]["firmware_ver"] == "2.3.4"
    assert hp._send_recv.call_count == 5


def test_timeout_budget_and_unrelated_frames():
    hp = adapter()
    devices = {A: {"tx_rate": 31}}
    hp._fetch_device_info(devices, deadline=0)
    hp._send_recv.assert_not_called()
    hp._send_recv.side_effect = [
        [], [(0xA001, B, reply(B)), (0xA001, A, reply(B))], [],
    ]
    hp._fetch_device_info(devices)
    assert not devices[A].get("firmware_ver")
    assert not devices[A].get("model")
    hp._fetch_device_info(devices)
    assert hp._send_recv.call_count == 3


def test_chipset_build_is_not_an_avm_release():
    hp = adapter()
    devices = {A: {"tx_rate": 31}}
    raw = b"QCA7500-1.2.3-CS"
    body = bytes([1, len(raw)]) + raw
    hp._send_recv.side_effect = [[], [(0xA001, A, reply(body=body))], []]
    hp._fetch_device_info(devices)
    assert hp._avm_info[A]["software"] == raw.decode()
    assert not devices[A].get("firmware_ver")


def test_neighbour_is_not_queried():
    hp = adapter()
    hp._fetch_device_info({A: {"same_network": False}, B: {}})
    hp._send_recv.assert_not_called()


def test_non_avm_mmv1_response_does_not_trigger_mmv0_fallback():
    hp = adapter()
    mac = "EC:08:6B:00:00:01"
    hp._mark_chipset(mac, "qualcomm")
    body = bytes([0x31, 5]) + b"2.3.4"
    hp._send_recv.return_value = [(0xA001, mac, reply(mac, mmv=1, body=body))]
    devices = {mac: {"tx_rate": 31}}
    hp._fetch_device_info(devices)
    hp._send_recv.assert_called_once()
    assert hp._send_recv.call_args.args[1][14:17] == bytes.fromhex("0100a0")
    assert devices[mac]["firmware_ver"] == "2.3.4"


def test_non_avm_qca_retries_mmv0_only_after_mmv1_silence():
    hp = adapter()
    mac = "EC:08:6B:00:00:01"
    hp._mark_chipset(mac, "qualcomm")
    hp._send_recv.side_effect = [[], [(0xA001, mac, reply(mac, mmv=0))]]
    devices = {mac: {"tx_rate": 31}}
    hp._fetch_device_info(devices)
    assert hp._send_recv.call_count == 2
    sent = [call.args[1][14:17] for call in hp._send_recv.call_args_list]
    assert sent == [bytes.fromhex("0100a0"), bytes.fromhex("0000a0")]
    assert devices[mac]["firmware_ver"] == "3.1.0.0-39"
    assert hp._fw_hint[mac] == "3.1.0.0-39"


def test_manufacturer_rejects_truncation_and_failed_status():
    hp = adapter()
    devices = {A: {"tx_rate": 31}, B: {"tx_rate": 22}}
    broken = reply(A, 0xA055, body=bytes([len(MODEL)+1]) + MODEL)
    failure = bytearray(reply(B, 0xA055, body=bytes([len(MODEL)]) + MODEL))
    failure[20] = 1
    hp._send_recv.side_effect = [
        [], [], [(0xA055, A, broken)], [], [], [(0xA055, B, bytes(failure))],
    ]
    hp._fetch_device_info(devices)
    assert not any(dev.get("model") for dev in devices.values())


@pytest.mark.parametrize("mmv", [0, 1])
def test_reported_release_with_build_suffix(mmv):
    """The report confirms the display strings, not the wire format."""
    hp = adapter()
    devices = {A: {"_local_responder": True}, B: {"tx_rate": 36}}
    replies = []
    for mac in devices:
        if mmv == 0:
            replies.append([])
        replies.append([(0xA001, mac, reply(mac, mmv=mmv))])
        mfg = bytes([len(MODEL)]) + MODEL
        replies.append([(0xA055, mac, reply(mac, 0xA055, body=mfg))])
    hp._send_recv.side_effect = replies
    hp._fetch_device_info(devices)
    for dev in devices.values():
        assert dev["model"] == "FRITZ!Powerline 1220E"
        assert dev["firmware_ver"] == "3.1.0.0-39"


def test_1220e_live_software_string_after_mmv1_timeout():
    """Both real units returned this software string. Envelope is synthetic."""
    hp = adapter()
    devices = {A: {"_local_responder": True}, B: {"tx_rate": 42}}
    raw = b"MAC-QCA7500-3.1.0.0-00-20260916-CS"
    body = bytes([1, len(raw)]) + raw
    mfg = bytes([len(MODEL)]) + MODEL
    replies = []
    for mac in devices:
        replies.extend([[], [(0xA001, mac, reply(mac, body=body))],
                        [(0xA055, mac, reply(mac, 0xA055, body=mfg))]])
    hp._send_recv.side_effect = replies
    hp._fetch_device_info(devices)
    for mac, dev in devices.items():
        assert dev["model"] == "FRITZ!Powerline 1220E"
        assert dev["firmware_ver"] == "3.1.0.0"
        assert hp._avm_info[mac]["software"] == raw.decode()
        assert hp._avm_info[mac]["version_mmv1"] == "silent"
        assert hp._avm_info[mac]["version_mmv0"] == "identified"


@pytest.mark.parametrize("model, software, expected", [
    ("FRITZ!Powerline 1220E", "MAC-QCA7500-3.2.1.4-02-20261001-CS", "3.2.1.4"),
    ("FRITZ!Powerline 1220", "MAC-QCA7500-3.1.0.0-00-20260916-CS", ""),
    ("FRITZ!Powerline 1220E", "MAC-QCA7500-3.1.0.0-00-20260916", ""),
])
def test_cached_build_requires_matching_model_and_format(model, software, expected):
    hp = adapter()
    hp._avm_info[A] = {"software": software, "manufacturer": "identified", "model": model}
    dev = {"tx_rate": 31}
    hp._fetch_device_info({A: dev})
    assert dev.get("firmware_ver", "") == expected
    hp._send_recv.assert_not_called()
