"""Broadcom BCM60355 / TL-PA7017 profile (MEDIAXTREAM 0x8912).

The response shapes and values here are constrained by PROTOCOL.md §§2–8:
Gigle OUI/MMTYPEs, Get/Set Parameter records, Network Stats, and the captured
three-step LED Set Parameter + Apply sequence.
"""

from __future__ import annotations

import struct

from custom_components.powerline.homeplug.const import (
    CC_DISCOVER_LIST_CNF,
    CC_DISCOVER_LIST_REQ,
    ETHERTYPE_HPAV,
    ETHERTYPE_MEDIAXTREAM,
    MX_APPLY_CNF,
    MX_APPLY_REQ,
    MX_DISCOVER_CNF,
    MX_DISCOVER_REQ,
    MX_ERROR_CNF,
    MX_GET_PARAM_CNF,
    MX_GET_PARAM_REQ,
    MX_NW_INFO_CNF,
    MX_NW_INFO_REQ,
    MX_NW_STATS_CNF,
    MX_NW_STATS_REQ,
    MX_SET_PARAM_CNF,
    MX_SET_PARAM_REQ,
    PARAM_LED_AUX,
    PARAM_LED_OPTIONS,
    PARAM_MANUFACTURER_HFID,
    PARAM_POWER_STANDBY,
    PARAM_POWER_STANDBY_AUX,
    PARAM_QOS_PRIORITY_MAP,
    PARAM_USER_HFID,
)
from custom_components.powerline.homeplug.frames import (
    build_hpav_frame,
    build_mx_frame,
)
from .base import AdapterProfile


class BroadcomAv1000(AdapterProfile):
    """Stateful, capture-backed TL-PA7017-like adapter."""

    QOS_OFFSETS = (2, 27, 52, 77, 102, 127, 152, 177)
    QOS_CAPS = {
        "internet": bytes((0x18,) * 8),
        "gaming": bytes((0x38, 0x18, 0x18, 0x38, 0x58, 0x58, 0x78, 0x78)),
        "audio_video": bytes((0x58, 0x18, 0x18, 0x38, 0x58, 0x58, 0x78, 0x78)),
        "voip": bytes((0x78, 0x18, 0x18, 0x38, 0x58, 0x58, 0x78, 0x78)),
    }

    def __init__(
        self,
        mac: str = "02:00:00:00:01:01",
        peer_mac: str = "02:00:00:00:01:02",
    ) -> None:
        super().__init__(mac, peer_mac)
        qos = bytearray(256)
        for offset, value in zip(self.QOS_OFFSETS, self.QOS_CAPS["internet"]):
            qos[offset] = value
        self.params = {
            PARAM_MANUFACTURER_HFID: b"TP-Link TL-PA7017",
            PARAM_USER_HFID: b"1.0.0",
            PARAM_POWER_STANDBY: struct.pack("<H", 300),
            PARAM_POWER_STANDBY_AUX: b"\x00\x00",
            PARAM_LED_AUX: b"\x47\x00",
            PARAM_LED_OPTIONS: bytes.fromhex("02a00102"),
            PARAM_QOS_PRIORITY_MAP: bytes(qos),
        }
        self.pending: dict[int, bytes] = {}
        self.led_on = False
        self.power_saving = False
        self.qos = "internet"
        # Diesen Set Parameter mit 0xA069 ablehnen (Schalter fuer #35).
        self.reject_next_set: int | None = None

    def handle(self, ethertype: int, frame: bytes) -> list[bytes]:
        if not self.accepts(frame):
            return []
        mmtype = self.request_type(frame)
        dst = self.requester(frame)

        if ethertype == ETHERTYPE_HPAV and mmtype == CC_DISCOVER_LIST_REQ:
            return [build_hpav_frame(dst, self.mac_bytes, CC_DISCOVER_LIST_CNF, b"\x00")]

        if ethertype != ETHERTYPE_MEDIAXTREAM:
            return []
        # Das SeqNum-Byte ist antraglokal und wird in der Bestaetigung
        # zurueckgespiegelt (Mitschnitt-Beleg: tl-pa7017-v4.json,
        # variable_fields "mediaxtream_sequence": copy-from-request).
        seq = frame[22]
        request = frame[23:]

        if mmtype == MX_DISCOVER_REQ:
            model = b"TP-Link TL-PA7017"
            return [build_mx_frame(
                dst, self.mac_bytes, MX_DISCOVER_CNF, seq=seq,
                payload=b"\x01" + bytes((len(model),)) + model,
            )]

        if mmtype == MX_NW_STATS_REQ:
            rates = b"\x01" + self.peer_bytes + struct.pack("<HH", 413, 400)
            return [build_mx_frame(dst, self.mac_bytes, MX_NW_STATS_CNF, seq=seq,
                                   payload=rates)]

        if mmtype == MX_NW_INFO_REQ:
            # One 19-byte network record (see parse_mx_nw_info_cnf):
            # NID(7)+SNID(1)+TEI(1)+Role(1)+CCo_MAC(6)+NetworkKind(1)+
            # NumCoordinatingNetworks(1)+Status(1), then the 6-byte backup
            # CCo MAC (the peer) per network. This adapter is the CCo of
            # its joined network (Status 0) and reports the peer as backup.
            network = (
                b"PLCNET1"
                + bytes((1, 1, 0))           # SNID, TEI, Role
                + self.mac_bytes             # CCo MAC
                + bytes((0, 0, 0))           # kind, coordinating count, status
            )
            payload = b"\x01" + network + self.peer_bytes
            return [build_mx_frame(dst, self.mac_bytes, MX_NW_INFO_CNF, seq=seq,
                                   payload=payload)]

        if mmtype == MX_GET_PARAM_REQ:
            if len(request) < 2:
                return []
            param_id = struct.unpack_from("<H", request)[0]
            value = self.params.get(param_id)
            if value is None:
                return []
            payload = b"\x01" + struct.pack("<H", len(value)) + value
            return [build_mx_frame(dst, self.mac_bytes, MX_GET_PARAM_CNF, seq=seq,
                                   payload=payload)]

        if mmtype == MX_SET_PARAM_REQ:
            if len(request) < 5:
                return []
            param_id = struct.unpack_from("<H", request)[0]
            width = request[2]
            count = struct.unpack_from("<H", request, 3)[0]
            value = request[5:5 + width * count]
            if width == 0 or len(value) != width * count:
                return []
            if self.reject_next_set is not None and param_id == self.reject_next_set:
                self.reject_next_set = None
                return [build_mx_frame(dst, self.mac_bytes, MX_ERROR_CNF, seq=seq)]
            if param_id == PARAM_QOS_PRIORITY_MAP:
                # The documented Broadcom QoS operation has no Apply step.
                self.params[param_id] = value
                for name, caps in self.QOS_CAPS.items():
                    if bytes(value[offset] for offset in self.QOS_OFFSETS) == caps:
                        self.qos = name
                        break
            else:
                self.pending[param_id] = value
            return [build_mx_frame(dst, self.mac_bytes, MX_SET_PARAM_CNF, seq=seq)]

        if mmtype == MX_APPLY_REQ:
            self.params.update(self.pending)
            self.pending.clear()
            standby = self.params[PARAM_POWER_STANDBY]
            self.power_saving = bool(struct.unpack("<H", standby[:2])[0] & 0x8000)
            led = self.params[PARAM_LED_OPTIONS]
            self.led_on = bool(len(led) >= 4 and led[3] & 0x10)
            return [build_mx_frame(dst, self.mac_bytes, MX_APPLY_CNF, seq=seq)]

        return []
