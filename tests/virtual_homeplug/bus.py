"""AF_PACKET-shaped socket replacement; never opens a host socket."""

from __future__ import annotations

import socket
import struct
from collections import deque


class VirtualSocket:
    """Small socket-compatible endpoint consumed by the real HomePlug code."""

    def __init__(self, bus: "VirtualBus", ethertype: int) -> None:
        self.bus = bus
        self.ethertype = ethertype
        self.timeout = None
        self.bound = None
        self.closed = False
        self.incoming: deque[bytes] = deque()

    def bind(self, address) -> None:
        self.bound = address

    def settimeout(self, timeout: float | None) -> None:
        self.timeout = timeout

    def send(self, frame: bytes) -> int:
        if self.closed:
            raise OSError("virtual socket is closed")
        self.bus.transmit(self, bytes(frame))
        return len(frame)

    def recv(self, size: int) -> bytes:
        if self.closed:
            raise OSError("virtual socket is closed")
        if not self.incoming:
            raise socket.timeout("no virtual adapter response")
        return self.incoming.popleft()[:size]

    def close(self) -> None:
        self.closed = True


class VirtualBus:
    """Dispatch real integration frames to isolated, stateful device profiles."""

    def __init__(self, profiles=()) -> None:
        self.profiles = list(profiles)
        self.requests: list[tuple[int, bytes]] = []
        self.sockets: list[VirtualSocket] = []
        self.truncate_all_replies = False
        self.duplicate_next_reply = False

    def socket_factory(self, family, sock_type, proto=0, *args, **kwargs):
        """Factory patched over socket.socket in homeplug._base."""
        if family != socket.AF_PACKET or sock_type != socket.SOCK_RAW:
            raise OSError("virtual HomePlug transport only supports AF_PACKET/SOCK_RAW")
        ethertype = socket.ntohs(proto)
        endpoint = VirtualSocket(self, ethertype)
        self.sockets.append(endpoint)
        return endpoint

    def transmit(self, endpoint: VirtualSocket, frame: bytes) -> None:
        self.requests.append((endpoint.ethertype, frame))
        for profile in self.profiles:
            for reply in profile.handle(endpoint.ethertype, frame):
                if self.truncate_all_replies:
                    reply = reply[:16]  # shorter than Ethernet + MMTYPE
                endpoint.incoming.append(reply)
                if self.duplicate_next_reply:
                    endpoint.incoming.append(reply)
                    self.duplicate_next_reply = False

    @staticmethod
    def request_type(frame: bytes) -> int | None:
        if len(frame) < 17:
            return None
        return struct.unpack_from("<H", frame, 15)[0]

    @property
    def opened_ethertypes(self) -> set[int]:
        return {sock.ethertype for sock in self.sockets}
