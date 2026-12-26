"""In-process Layer-2 bus for capture-backed HomePlug adapter profiles."""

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
        # Antworten, die ein Test auf "verspaetet" hält, bis der nächste
        # Rahmen gesendet wird (siehe VirtualBus.transmit).
        self.held: list[bytes] = []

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


class VirtualSocketModule:
    """Module facade that substitutes only AF_PACKET sockets in homeplug._base.

    The standard-library socket module is shared process-wide. Patching its
    socket attribute also intercepts unrelated sockets created by asyncio
    (notably the event loop's AF_UNIX self-pipe). A module-local facade keeps
    the replacement scoped to the production HomePlug transport.
    """

    def __init__(self, bus: "VirtualBus") -> None:
        self._bus = bus

    def __getattr__(self, name):
        return getattr(socket, name)

    def socket(self, family, sock_type, proto=0, *args, **kwargs):
        if family == socket.AF_PACKET and sock_type == socket.SOCK_RAW:
            return self._bus.socket_factory(family, sock_type, proto, *args, **kwargs)
        return socket.socket(family, sock_type, proto, *args, **kwargs)


class VirtualBus:
    """Dispatch real integration frames to isolated, stateful device profiles."""

    def __init__(self, profiles=()) -> None:
        self.profiles = list(profiles)
        self.requests: list[tuple[int, bytes]] = []
        self.sockets: list[VirtualSocket] = []
        self.truncate_all_replies = False
        self.duplicate_next_reply = False
        # Störmodi für #35, je Profil:
        #   duplicates – dieselbe Bestätigung kommt zweimal sofort (doppelt)
        #   delayed    – jede Bestätigung kommt sofort und zusätzlich noch
        #                einmal im Fenster des nächsten Auftrags: die
        #                verspätete Antwort auf den abgelaufenen Auftrag
        #                landet dort vor der frischen (verspaetet)
        # beides = beide Mengen gesetzt.
        self.duplicates: set = set()
        self.delayed: set = set()

    def socket_module(self) -> VirtualSocketModule:
        """Return a module-scoped socket facade for homeplug._base."""
        return VirtualSocketModule(self)

    def socket_factory(self, family, sock_type, proto=0, *args, **kwargs):
        """Create the virtual endpoint for the requested HomePlug EtherType."""
        if family != socket.AF_PACKET or sock_type != socket.SOCK_RAW:
            raise OSError("virtual HomePlug transport only supports AF_PACKET/SOCK_RAW")
        ethertype = socket.ntohs(proto)
        endpoint = VirtualSocket(self, ethertype)
        self.sockets.append(endpoint)
        return endpoint

    def transmit(self, endpoint: VirtualSocket, frame: bytes) -> None:
        self.requests.append((endpoint.ethertype, frame))
        # Antworten auf schon abgelaufene Aufträge kommen erst jetzt an, vor
        # der Antwort auf den Rahmen, der diesen Versand ausgelöst hat.
        while endpoint.held:
            endpoint.incoming.append(endpoint.held.pop(0))
        for profile in self.profiles:
            for reply in profile.handle(endpoint.ethertype, frame):
                if self.truncate_all_replies:
                    reply = reply[:16]  # shorter than Ethernet + MMTYPE
                for _nr in range(2 if profile in self.duplicates else 1):
                    endpoint.incoming.append(reply)
                if profile in self.delayed:
                    endpoint.held.append(reply)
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
