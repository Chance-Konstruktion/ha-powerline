"""FRITZ!Powerline 1220E LED transactions verified against AVM app captures.

The prefix routes requests here, but the adapter's own current configuration
must identify the captured layout before we can interpret or change it.
"""
import secrets
import struct

from .avm_info import MODEL_1220E
from .const import QCA_PIB_CHUNK, VS_MOD_OP_CNF, _LOGGER
from .frames import build_qca_mod_frame, mac_to_bytes
from .parsers import qca_pib_checksum, qca_pib_set_byte

PIB_SIZE = 0x5748
LED_OFFSETS = (0x2567, 0x2597, 0x259F, 0x25A7, 0x25AF, 0x25B7, 0x25BF)
_MODULE = b"\x02\x70\x00\x00"
_READ, _OPEN, _DATA, _CLOSE = 0, 0x10, 0x11, 0x12


def _valid_section(pib: bytes, start: int, end: int) -> bool:
    """Check the 96-byte header and the full declared image independently."""
    data = start + 96
    header = pib[start:data]
    return (
        header[:4] == b"\x01\x00\x01\x00"
        and struct.unpack_from("<I", header, 8)[0] == data
        and struct.unpack_from("<I", header, 16)[0] == end - data
        and struct.unpack_from("<I", header, 28)[0] == (end if end < PIB_SIZE else 0xFFFFFFFF)
        and qca_pib_checksum(header[:92]) == header[92:]
        and qca_pib_checksum(pib[data:end]) == header[20:24]
    )


def led_state(pib: bytes, mac: str) -> bool | None:
    """Reject other models, revisions, incomplete images and mixed LED tables."""
    if not (
        len(pib) == PIB_SIZE
        and pib[0x3CC:0x3D2] == mac_to_bytes(mac)
        and pib.startswith(b"PIB-QCA7500-3.1.0.0000-", 0x200)
        and pib.startswith(b"AVM Powerline 1220E\0", 0x3E4)
        and pib.startswith(MODEL_1220E.encode("ascii") + b"\0", 0x434)
        and _valid_section(pib, 0, 0x360)
        and _valid_section(pib, 0x360, PIB_SIZE)
    ):
        return None
    values = {pib[i] for i in LED_OFFSETS}
    if values == {0}:
        return True
    if values == {1}:
        return False
    return None


def _exchange(hp, mac, op, body, timeout=1.0, echo=b""):
    """Match the unicast MMV 0 reply. Only silence permits a close retry.

    echo is what the reply body must start with to answer this request. A
    well-formed reply to an earlier one is skipped (#35).
    """
    dst = mac_to_bytes(mac)
    request = bytes(4) + struct.pack("<BHH", 1, op, len(body) + 4) + body
    frame = build_qca_mod_frame(dst, hp._src_mac, request)

    def answers(data):
        header = hp._src_mac + dst + b"\x88\xe1\x00\xb1\xa0\x00\xb0\x52"
        if not data.startswith(header) or len(data) < 33:
            return True  # malformed (the reject status): let the loop report it
        p = data[20:]
        if p[:4] != bytes(4) or p[8] != 1 or p[10] != 0:
            return True  # an error status is the answer, not an old reply
        if p[9] != op:
            return False
        size = struct.unpack_from("<H", p, 11)[0]
        if size < 4 or len(p) < size + 9:
            return True  # malformed length: let the loop report it
        return p[13:9 + size].startswith(echo)

    for kind, src, data in hp._send_recv(
        hp._sock_hpav, frame, timeout, expected_src=mac,
        stop_on=frozenset((VS_MOD_OP_CNF,)), record=False,
        match=answers, strict=True,
    ):
        if kind != VS_MOD_OP_CNF or src.upper() != mac.upper():
            continue
        header = hp._src_mac + dst + b"\x88\xe1\x00\xb1\xa0\x00\xb0\x52"
        if not data.startswith(header) or len(data) < 33:
            raise ValueError("invalid module confirmation header")
        p = data[20:]
        if p[:4] != bytes(4) or p[8:11] != bytes((1, op, 0)):
            raise ValueError("rejected or mismatched module operation")
        size = struct.unpack_from("<H", p, 11)[0]
        if size < 4 or len(p) < size + 9:
            raise ValueError("invalid module confirmation length")
        return p[13:9 + size]
    return None


def _read(hp, mac):
    """Request 1400 bytes even for the final short chunk, as in the capture."""
    image = bytearray()
    for offset in range(0, PIB_SIZE, QCA_PIB_CHUNK):
        length = min(QCA_PIB_CHUNK, PIB_SIZE - offset)
        body = bytes(4) + _MODULE + struct.pack("<HI", QCA_PIB_CHUNK, offset)
        expected = bytes(4) + _MODULE + struct.pack("<HI", length, offset)
        reply = _exchange(hp, mac, _READ, body, echo=expected)
        if not reply or reply[:14] != expected or len(reply) != 14 + length:
            raise ValueError("incomplete or mismatched PIB read")
        image.extend(reply[14:])
        if offset == 0 and not image.startswith(b"AVM Powerline 1220E\0", 0x3E4):
            raise ValueError("unrecognized adapter")
    return bytes(image)


def read_led(hp, mac):
    return led_state(_read(hp, mac), mac)


def _write(hp, mac, pib):
    session = secrets.token_bytes(4)
    prefix = bytes(4) + session
    body = prefix + b"\x01" + _MODULE + struct.pack("<I", len(pib)) + qca_pib_checksum(pib)
    if _exchange(hp, mac, _OPEN, body, echo=prefix) != prefix + b"\x01" + bytes(4):
        return False
    for offset in range(0, len(pib), QCA_PIB_CHUNK):
        chunk = pib[offset:offset + QCA_PIB_CHUNK]
        header = prefix + b"\0" + _MODULE + struct.pack("<HI", len(chunk), offset)
        if _exchange(hp, mac, _DATA, header + chunk, echo=header) != header:
            return False
    # The app repeats only the same close while the device applies the image.
    for _ in range(8):
        reply = _exchange(hp, mac, _CLOSE, prefix + bytes(24), timeout=0.3,
                          echo=prefix)
        if reply is not None:
            return reply == prefix + bytes(4) + b"\x01" + bytes(4)
    return False


def set_led(hp, mac, on):
    """Never use a cached configuration or fall back to another writer."""
    try:
        before = _read(hp, mac)
        current = led_state(before, mac)
        if current is None:
            raise ValueError("unverified 1220E configuration")
        if current == on:
            return True
        buf = bytearray(before)
        for offset in LED_OFFSETS:
            qca_pib_set_byte(buf, offset, int(not on))
        image = bytes(buf)
        if led_state(image, mac) != on or not _write(hp, mac, image):
            raise ValueError("unconfirmed 1220E write")
        return True
    except ValueError as exc:
        _LOGGER.warning("FRITZ!Powerline LED change stopped: %s", exc)
        return False
