"""FRITZ!Powerline 1220E profile (QCA7500, AVM "Custom" firmware, 0x88E1).

Module-operation behavior ported from the lab twin
``powerline-lab/tools/device_twins.py::Fritz1220EAdapter``, which is checked
byte-for-byte against the original firmware in ``test_qca7420_zwilling.py``:
session mark echo, coverage-tracked staged PIB, close that stays silent once
while the apply runs, and the 3-byte ``31 00 30`` confirm on a rejected apply.
The factory image follows the captured 1220E layout (strings, MAC field, QoS
value, all-LEDs-on) with the two 96-byte section checksum heads.
"""

from __future__ import annotations

import struct

from custom_components.powerline.homeplug.const import (
    CC_DISCOVER_LIST_CNF,
    CC_DISCOVER_LIST_REQ,
    ETHERTYPE_HPAV,
    QCA_PIB_CHUNK,
    VS_MOD_OP_CNF,
    VS_MOD_OP_REQ,
)
from custom_components.powerline.homeplug.frames import (
    build_hpav_frame,
    build_qca_vs0_frame,
)
from custom_components.powerline.homeplug.parsers import qca_pib_checksum
from custom_components.powerline.homeplug.fritz1220 import LED_OFFSETS, PIB_SIZE
from .base import AdapterProfile

QOS_AB_WERK = {0x0ADC: 0x41, 0x0ADD: 0xFA}   # "gaming", wie im Original-PIB
SOFTWARE = b"MAC-QCA7500-3.1.0.0-00-20260916-CS"
PRODUKT = b"FRITZ!Powerline 1220E"
MODELL_FELD = b"AVM Powerline 1220E"
WERKS_MAC = b"\xde\xad\xde\xad\xde\xad\x68\x9f\x07\x4b\x8b\x02"


def _pib_kopf(pib: bytearray, beginn: int, ende: int, folge: int) -> None:
    """96-Byte-Sektionskopf mit den Pruefworten fuer Inhalt und Kopf."""
    daten = beginn + 96
    pib[beginn:beginn + 4] = b"\x01\x00\x01\x00"
    struct.pack_into("<I", pib, beginn + 8, daten)
    struct.pack_into("<I", pib, beginn + 16, ende - daten)
    struct.pack_into("<I", pib, beginn + 28, folge)
    pib[beginn + 20:beginn + 24] = qca_pib_checksum(bytes(pib[daten:ende]))
    pib[beginn + 92:beginn + 96] = qca_pib_checksum(bytes(pib[beginn:beginn + 92]))


class Fritz1220E(AdapterProfile):
    """Stateful, capture-backed FRITZ!Powerline 1220E."""

    def __init__(
        self,
        mac: str = "F0:B0:14:00:00:03",
        peer_mac: str = "02:00:00:00:01:01",
    ) -> None:
        super().__init__(mac, peer_mac)
        self.pib = bytearray(self._grundabbild())
        self.staged: bytearray | None = None
        self.coverage: bytearray | None = None
        self.write_token: bytes | None = None
        self.write_checksum: bytes | None = None
        self.reject_next_write = False
        self.stumm = 0  # der erste Schliess-Auftrag bleibt still (Anwendung laeuft)

    def _grundabbild(self) -> bytes:
        pib = bytearray(PIB_SIZE)
        for offset, text in (
            (0x200, b"PIB-QCA7500-3.1.0.0000-"), (0x3CC, WERKS_MAC),
            (0x3E4, MODELL_FELD), (0x434, PRODUKT),
        ):
            pib[offset:offset + len(text)] = text
        pib[0x3CC:0x3CC + 6] = self.mac_bytes
        for offset, wert in QOS_AB_WERK.items():
            pib[offset] = wert
        for offset in LED_OFFSETS:
            pib[offset] = 0x00  # ab Werk alle an (Wert 0), wie im Original-PIB
        _pib_kopf(pib, 0, 0x360, 0x360)
        _pib_kopf(pib, 0x360, PIB_SIZE, 0xFFFFFFFF)
        return bytes(pib)

    def handle(self, ethertype: int, frame: bytes) -> list[bytes]:
        if not self.accepts(frame) or ethertype != ETHERTYPE_HPAV:
            return []
        mmtype = self.request_type(frame)
        dst = self.requester(frame)
        request = frame[20:]  # after Ethernet + MMV/MMTYPE/OUI

        if mmtype == CC_DISCOVER_LIST_REQ:
            return [build_hpav_frame(dst, self.mac_bytes, CC_DISCOVER_LIST_CNF, b"\x00")]

        if mmtype == VS_MOD_OP_REQ:
            antwort = self._module_operation(dst, request)
            return [antwort] if antwort is not None else []

        return []

    def _confirm(self, dst: bytes, op: int, body: bytes) -> bytes:
        payload = bytes(8) + struct.pack("<BBBH", 1, op, 0, len(body) + 4) + body
        return build_qca_vs0_frame(dst, self.mac_bytes, VS_MOD_OP_CNF, payload)

    def _module_operation(self, dst: bytes, request: bytes) -> bytes | None:
        if len(request) < 17 or request[:5] != b"\x00\x00\x00\x00\x01":
            return None
        op, sitzung = request[5], request[9:17]
        if op == 0x00:  # read
            laenge, offset = struct.unpack_from("<HI", request, 17)
            stueck = bytes(self.pib[offset:offset + laenge])
            if not stueck or any(request[23:]):
                return None
            rumpf = bytes(4) + request[13:17] + struct.pack("<HI", len(stueck), offset) + stueck
        elif op == 0x10:  # write open
            if struct.unpack_from("<I", request, 22)[0] != len(self.pib):
                return None
            self.write_token = sitzung
            self.write_checksum = request[26:30]
            self.staged = bytearray(len(self.pib))
            self.coverage = bytearray(len(self.pib))
            rumpf = sitzung + b"\x01" + bytes(4)
        elif op == 0x11:  # write data
            if self.staged is None or sitzung != self.write_token:
                return None
            laenge, offset = struct.unpack_from("<HI", request, 22)
            daten = request[28:28 + laenge]
            if not laenge or len(daten) != laenge or offset + laenge > len(self.staged):
                return None
            self.staged[offset:offset + laenge] = daten
            self.coverage[offset:offset + laenge] = b"\x01" * laenge
            rumpf = request[9:28]
        elif op == 0x12:  # write close/apply
            if self.staged is None or sitzung != self.write_token:
                return None
            if self.stumm < 1:  # Anwendung laeuft noch; die App fragt erneut
                self.stumm += 1
                return None
            self.stumm = 0
            if not self.reject_next_write and all(self.coverage) \
                    and qca_pib_checksum(bytes(self.staged)) == self.write_checksum:
                self.pib = self.staged
                rumpf = sitzung + bytes(4) + b"\x01" + bytes(4)
            else:
                rumpf = None
            self.reject_next_write = False
            self.staged = self.coverage = None
            if rumpf is None:
                # Abgelehnte Uebernahme: nur die 3 Status-Byte-Antwort.
                return build_qca_vs0_frame(dst, self.mac_bytes, VS_MOD_OP_CNF,
                                           bytes.fromhex("310030"))
        else:
            return None
        return self._confirm(dst, op, rumpf)
