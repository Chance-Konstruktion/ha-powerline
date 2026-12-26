"""Synthetic 1220E fixtures. No adapter-specific configuration or keys."""
import struct
from unittest.mock import Mock

import pytest

from custom_components.powerline.homeplug import HomeplugAV, fritz1220
from custom_components.powerline.homeplug.parsers import qca_pib_checksum

MAC = "F0:B0:14:00:00:01"
DST = bytes.fromhex("f0b014000001")
SRC = bytes.fromhex("020000000001")
TOKEN = bytes.fromhex("11223344")
LED = (0x2567, 0x2597, 0x259F, 0x25A7, 0x25AF, 0x25B7, 0x25BF)


def image(on=True, change=None):
    data = bytearray(22344)
    data[0x200:0x200+23] = b"PIB-QCA7500-3.1.0.0000-"
    data[0x3CC:0x3D2] = DST
    data[0x3E4:0x3E4+19] = b"AVM Powerline 1220E"
    data[0x434:0x434+21] = b"FRITZ!Powerline 1220E"
    data[0x4DC:0x4E0] = b"keep"
    for i in LED:
        data[i] = int(not on)
    if change:
        data[change[0]] = change[1]
    for start, end in [(0, 0x360), (0x360, 22344)]:
        data[start:start+4] = bytes.fromhex("01000100")
        struct.pack_into("<I", data, start+8, start+96)
        struct.pack_into("<I", data, start+16, end-start-96)
        struct.pack_into("<I", data, start+28, 0x360 if start == 0 else 0xffffffff)
        data[start+20:start+24] = qca_pib_checksum(data[start+96:end])
        data[start+92:start+96] = qca_pib_checksum(data[start:start+92])
    return bytes(data)


def adapter(monkeypatch, before, fault=None):
    hp = HomeplugAV("offline")
    hp._src_mac = SRC
    hp._open_hpav = hp._open_mx = Mock()
    hp._open_socket = hp._qca_write_pib = hp._pib_size = Mock(side_effect=AssertionError)
    monkeypatch.setattr(fritz1220.secrets, "token_bytes", lambda n: TOKEN)
    ops, written = [], bytearray()

    def respond(sock, frame, timeout, expected_src, stop_on, record, **_kwargs):
        assert not record and expected_src == MAC
        assert frame[:20] == DST + SRC + bytes.fromhex("88e100b0a000b052")
        request = frame[20:]
        op = request[5]
        ops.append(op)
        if op == 0:
            length, offset = struct.unpack_from("<HI", request, 17)
            assert length == 1400
            chunk = before[offset:offset+length]
            body = bytes(4) + request[13:17] + struct.pack("<HI", len(chunk), offset) + chunk
        else:
            assert request[13:17] == TOKEN
            if op == 16:
                assert request[7:9] == b"\x19\0"
                assert request[22:26] == struct.pack("<I", 22344)
                body = request[9:18] + bytes(4)
            elif op == 17:
                length, offset = struct.unpack_from("<HI", request, 22)
                assert offset == len(written) and length == len(request)-28
                written.extend(request[28:])
                body = request[9:28]
            else:
                assert op == 18 and len(request) == 41 and request[7:9] == b"\x24\0"
                body = request[9:21] + b"\x01" + bytes(4)
        cnf = SRC + DST + bytes.fromhex("88e100b1a000b052")
        cnf += bytes(8) + struct.pack("<BHH", 1, op, len(body)+4) + body
        if fault and fault[0] == op:
            if fault[1] == "timeout":
                return []
            if fault[1] == "short":
                cnf = cnf[:-1]
            else:
                bad = bytearray(cnf)
                bad[fault[1]] ^= 1
                cnf = bytes(bad)
        return [(0xa0b1, MAC, cnf)]

    hp._send_recv = Mock(side_effect=respond)
    return hp, ops, written


@pytest.mark.parametrize("on", [True, False])
def test_read_and_change(monkeypatch, on):
    hp, ops, written = adapter(monkeypatch, image(not on))
    assert hp.query_device_states([MAC])[MAC] == {"led": not on, "qos": None, "power_saving": None}
    ops.clear()
    assert hp.set_led(MAC, on)
    assert ops == [0]*16 + [16] + [17]*16 + [18]
    assert written == image(on)
    hp._qca_write_pib.assert_not_called()


def test_noop(monkeypatch):
    hp, ops, _ = adapter(monkeypatch, image())
    assert hp.set_led(MAC, True)
    assert ops == [0]*16


@pytest.mark.parametrize("change", [
    (0x3CC, 1), (0x3E4, 0), (0x434, 0), (0x447, 2), (0x20C, 0),
    (0x2567, 1), (0x25BF, 2),
])
def test_wrong_target_layout_or_mixed_leds(monkeypatch, change):
    hp, ops, _ = adapter(monkeypatch, image(change=change))
    assert not hp.set_led(MAC, False)
    assert set(ops) == {0}


@pytest.mark.parametrize("offset", [0, 0x14, 0x200, 0x370, 0x374, 0x3BC, 0x500, 22343])
def test_invalid_checksum_or_header(offset):
    data = bytearray(image())
    data[offset] ^= 1
    assert fritz1220.led_state(data, MAC) is None


@pytest.mark.parametrize("fault", [
    (0, 0), (0, 6), (0, 14), (0, 17), (0, 20), (0, 43), (0, "short"),
    (16, "timeout"), (16, 20), (16, 29), (16, 37), (17, 48), (17, 37),
    (17, "short"), (18, 20), (18, 37), (18, "timeout"),
])
def test_abort_on_bad_confirmation(monkeypatch, fault):
    hp, ops, _ = adapter(monkeypatch, image(), fault)
    assert not hp.set_led(MAC, False)
    assert ops[-1] == fault[0]
    assert ops.count(18) == (8 if fault == (18, "timeout") else int(fault[0] == 18))
    hp._qca_write_pib.assert_not_called()
