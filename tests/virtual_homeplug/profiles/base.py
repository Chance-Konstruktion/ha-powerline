"""Shared Ethernet handling for the virtual HomePlug profiles."""

from __future__ import annotations

import struct

from custom_components.powerline.homeplug.const import BROADCAST_MAC
from custom_components.powerline.homeplug.frames import mac_to_bytes


class AdapterProfile:
    def __init__(self, mac: str, peer_mac: str | None = None) -> None:
        self.mac = mac.upper()
        self.mac_bytes = mac_to_bytes(self.mac)
        self.peer_mac = (peer_mac or "02:00:00:00:00:02").upper()
        self.peer_bytes = mac_to_bytes(self.peer_mac)
        self.online = True

    def accepts(self, frame: bytes) -> bool:
        return (
            self.online
            and len(frame) >= 17
            and frame[:6] in (self.mac_bytes, BROADCAST_MAC)
        )

    @staticmethod
    def request_type(frame: bytes) -> int:
        return struct.unpack_from("<H", frame, 15)[0]

    @staticmethod
    def destination(frame: bytes) -> bytes:
        return frame[:6]

    @staticmethod
    def requester(frame: bytes) -> bytes:
        return frame[6:12]
