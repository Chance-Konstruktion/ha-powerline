"""Qualcomm QCA7420 / AV500 profile (HomePlug AV 0x88E1 + QCA OUI).

The synthetic PIB is a full 9072-byte image. Its editable fields and wire
offsets mirror PROTOCOL.md §9. The emulator verifies the actual whole-PIB
open checksum and returns the documented close status on rejection.
"""

from __future__ import annotations

import struct

from custom_components.powerline.homeplug.const import (
    CC_DISCOVER_LIST_CNF,
    CC_DISCOVER_LIST_REQ,
    ETHERTYPE_HPAV,
    QCA_CKSUM_OFFSETS,
    QCA_LED_OFFSETS,
    QCA_PIB_SIZE,
    QCA_QOS_OFFSET,
    VS_MOD_OP_CNF,
    VS_MOD_OP_REQ,
    VS_NW_INFO_CNF,
    VS_NW_INFO_REQ,
    VS_SET_LED_BEHAVIOR_CNF,
    VS_SET_LED_BEHAVIOR,
    VS_SW_VER_CNF,
    VS_SW_VER_REQ,
)
from custom_components.powerline.homeplug.frames import (
    build_hpav_frame,
    build_qca_frame,
    build_qca_vs0_frame,
)
from custom_components.powerline.homeplug.parsers import qca_pib_checksum
from .base import AdapterProfile


class Qca7420Av500(AdapterProfile):
    """QCA7420 profile with a checksum-checked, stateful module-op endpoint."""

    def __init__(
        self,
        mac: str = "02:00:00:00:01:02",
        peer_mac: str = "02:00:00:00:01:01",
    ) -> None:
        super().__init__(mac, peer_mac)
        self.pib = bytearray(QCA_PIB_SIZE)
        for offset in QCA_LED_OFFSETS:
            self.pib[offset] = 0x01  # captured table value for LEDs off
        struct.pack_into("<H", self.pib, QCA_QOS_OFFSET, 0x0000)
        for offset in QCA_CKSUM_OFFSETS:
            self.pib[offset:offset + 4] = b"\x00\x00\x00\x00"
        self.staged: bytearray | None = None
        self.staged_written: set[int] = set()
        self.write_token: bytes | None = None
        self.write_checksum: bytes | None = None
        self.reject_next_write = False
        # Erst ab diesem Offset gar nicht mehr antworten (Lesestörung für #35).
        self.fail_pib_read_from: int | None = None

    def handle(self, ethertype: int, frame: bytes) -> list[bytes]:
        if not self.accepts(frame) or ethertype != ETHERTYPE_HPAV:
            return []
        mmtype = self.request_type(frame)
        dst = self.requester(frame)
        request = frame[20:]  # after Ethernet + MMV/MMTYPE/OUI

        if mmtype == CC_DISCOVER_LIST_REQ:
            return [build_hpav_frame(dst, self.mac_bytes, CC_DISCOVER_LIST_CNF, b"\x00")]

        if mmtype == VS_NW_INFO_REQ:
            # Documented CCo offset (30 in Ethernet payload) and 24-byte
            # station record with average TX/RX fields at +16 and +20.
            station = bytearray(24)
            station[:6] = self.peer_bytes
            struct.pack_into("<H", station, 16, 124)
            struct.pack_into("<H", station, 20, 140)
            payload = (
                b"\x00" * 22 + self.mac_bytes + b"\x01"
                + bytes(station) + struct.pack("<II", 124, 140)
            )
            return [build_qca_frame(dst, self.mac_bytes, VS_NW_INFO_CNF, payload)]

        if mmtype == VS_SW_VER_REQ:
            version = b"QCA7420/1.1.0.844"
            payload = b"\x00\x00" + bytes((len(version),)) + version
            return [build_qca_frame(dst, self.mac_bytes, VS_SW_VER_CNF, payload)]

        if mmtype == VS_SET_LED_BEHAVIOR:
            # Alte INT6x00-MMEs beantwortet auch die QCA7420-Firmware mit
            # Status 0 (#35), ohne die LED-Tabelle zu veraendern.
            return [build_qca_vs0_frame(dst, self.mac_bytes,
                                        VS_SET_LED_BEHAVIOR_CNF, b"\x00")]

        if mmtype == VS_MOD_OP_REQ:
            return self._module_operation(dst, request)

        return []

    def _confirm(self, dst: bytes, op: int, body: bytes,
                 status: bytes = b"\x00") -> bytes:
        """Bestaetigung in der aufgezeichneten Form: Status, Kopf, Echo."""
        payload = status.ljust(8, b"\x00") + struct.pack(
            "<BBBH", 1, op, 0, len(body) + 4) + body
        return build_qca_vs0_frame(dst, self.mac_bytes, VS_MOD_OP_CNF, payload)

    def _module_operation(self, dst: bytes, request: bytes) -> list[bytes]:
        if len(request) < 6:
            return []
        operation = request[4:6]  # literal wire bytes: 01 00 / 01 10 / 01 11 / 01 12

        if operation == b"\x01\x00":  # capture-backed PIB read
            if len(request) < 21:
                return []
            size = struct.unpack_from("<H", request, 17)[0]
            offset = struct.unpack_from("<H", request, 19)[0]
            if size <= 0 or offset + size > len(self.pib):
                return []
            if self.fail_pib_read_from is not None and offset >= self.fail_pib_read_from:
                return []
            payload = bytearray(27 + size)
            struct.pack_into("<I", payload, 23, offset)
            payload[27:] = self.pib[offset:offset + size]
            return [build_qca_vs0_frame(dst, self.mac_bytes, VS_MOD_OP_CNF, bytes(payload))]

        if operation == b"\x01\x10":  # write open
            if len(request) < 30:
                return []
            size = struct.unpack_from("<I", request, 22)[0]
            if not 0 < size <= 0x10000:
                return []
            self.write_token = request[13:15]
            self.write_checksum = request[26:30]
            self.staged = bytearray(size)
            self.staged_written = set()
            # Echo wie in den Mitschnitten: 8-Byte-Marke plus Kennungs-Byte.
            return [self._confirm(dst, 0x10, request[9:17] + b"\x01")]

        if operation == b"\x01\x11":  # write data
            if self.staged is None or len(request) < 28:
                return []
            if request[13:15] != self.write_token:
                return []
            size = struct.unpack_from("<H", request, 22)[0]
            offset = struct.unpack_from("<I", request, 24)[0]
            chunk = request[28:28 + size]
            if size == 0 or len(chunk) != size or offset + size > len(self.staged):
                return []
            self.staged[offset:offset + size] = chunk
            self.staged_written.update(range(offset, offset + size))
            # Echo: Antragskopf ab Byte 9 samt Laenge und Offset (19 Byte).
            return [self._confirm(dst, 0x11, request[9:28])]

        if operation == b"\x01\x12":  # write close/apply
            if self.staged is None or request[13:15] != self.write_token:
                return []
            complete = len(self.staged_written) == len(self.staged)
            checksum_ok = (
                self.write_checksum is not None
                and qca_pib_checksum(bytes(self.staged)) == self.write_checksum
            )
            marke = request[9:17]
            fertig = marke + b"\x00\x00\x00\x00\x01"
            if self.reject_next_write or not complete or not checksum_ok:
                self.reject_next_write = False
                grund = b"\x5d" if checksum_ok else b"\x30"
                body = fertig + grund + (b"\x00\x5d\x00" if checksum_ok
                                         else b"\x00\x44\x00")
                return [self._confirm(dst, 0x12, body, b"\x31\x00" + grund)]
            self.pib = self.staged
            self.staged = None
            self.write_token = None
            self.write_checksum = None
            self.staged_written.clear()
            return [self._confirm(dst, 0x12, fertig + bytes(4))]

        return []
