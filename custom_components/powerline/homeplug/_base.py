"""Shared transport: dual raw sockets, send/recv, framing."""
import socket
import struct
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from .const import ETHERTYPE_HPAV, ETHERTYPE_MEDIAXTREAM, ETH_HDR, _LOGGER
from .frames import _find_interface, get_iface_mac, mac_to_str

# How long a response that does not match its request waits for a better one.
_MATCH_GRACE_SECONDS = 0.5
_MAX_WAITING_FRAMES = 200

class _HomeplugBase:
    """Dual-protocol HomePlug AV communication.

    Opens TWO raw sockets:
      - 0x88E1 for standard HomePlug AV (CC_DISCOVER_LIST works everywhere)
      - 0x8912 for MEDIAXTREAM/Broadcom (NW_INFO, GET_PARAM, etc.)

    Auto-detects chipset based on which protocol responds.
    """

    def __init__(self, interface: str | None = None):
        self.interface = interface or _find_interface()
        self._sock_hpav: socket.socket | None = None
        self._sock_mx: socket.socket | None = None
        self._src_mac = b"\x00" * 6
        self._seq = 1
        # Optional diagnostic capture; disabled unless the user opts in.
        self._raw_frame_capture_enabled = False
        self._raw_frame_responses: dict[str, deque[dict[str, Any]]] = {}
        self._chipset = "unknown"  # network-wide hint; per-adapter map below
        # Per-adapter chipset ("broadcom"/"qualcomm"), learned during discovery.
        # A network can be MIXED (AV1000/Broadcom + AV500/Qualcomm), so control,
        # state and rate code must branch per MAC — never on one global guess.
        self._chipset_by_mac: dict[str, str] = {}
        self._led_success_macs: set[str] = set()
        # Adapters that explicitly refused the last write (as opposed to
        # staying silent). Every control command clears its adapter first.
        self._write_rejected: set[str] = set()
        # Monotonic time of the last confirmed Broadcom LED write per adapter.
        # A second Apply immediately afterwards can hit firmware commit busy time.
        self._led_last_success: dict[str, float] = {}
        # Last full PIB per adapter, and the bytes of a refused write the
        # adapter may still serve: {offset: (stored, refused)}. See pib.py.
        self._pib_last_read: dict[str, bytes] = {}
        self._pib_refused: dict[str, dict[int, tuple[int, int]]] = {}
        # Adapters whose LED was switched through the PIB in this session.
        self._led_via_pib: set[str] = set()
        # Firmware/HFID strings learned during discovery, used by FritzMixin to
        # identify AVM "Custom" firmware on AVM OUIs we don't list explicitly.
        self._fw_hint: dict[str, str] = {}
        # MACs whose firmware/model we already tried — avoids re-querying
        # (and timing out on) device info every single poll.
        self._avm_info: dict[str, dict[str, str]] = {}
        self._info_attempted: set[str] = set()
        # Learned model/firmware per MAC and when it was read ("at"), copied
        # onto the fresh device dict of every poll.
        self._device_info_cache: dict[str, dict] = {}
        # MACs whose network role (CCo MAC) we already queried this session,
        # and the CCo MAC each adapter reported.
        self._roles_attempted: set[str] = set()
        self._cco_by_mac: dict[str, str] = {}
        # Directed per-link PHY rates learned during the last discover():
        # {(responder_mac, peer_mac): {"tx_rate": int, "rx_rate": int}}.
        # NW_STATS replies carry the responder's rate to each peer, which is
        # the only true pairwise link data the protocol exposes.
        self.plc_links: dict[tuple[str, str], dict[str, int]] = {}
        # Every rate field parsed during the last discover(), decoded value
        # alongside the raw 16-bit word. Diagnostics only - never feeds the
        # topology graph - so capability-flagged records are kept here even
        # though they are deliberately dropped as link rates.
        self.rate_samples: list[dict[str, Any]] = []
        # Serializes the socket-using public methods across executor threads.
        self._lock = threading.RLock()

    def _mac_chipset(self, mac: str) -> str:
        """Chipset of one adapter: 'broadcom', 'qualcomm', or 'unknown'.

        'unknown' means "not yet identified" — callers should then try both
        protocols rather than fall back to the (possibly wrong) network-wide
        ``self._chipset``, which is what broke mixed networks.
        """
        return self._chipset_by_mac.get(mac.upper(), "unknown")

    def _mark_chipset(self, mac: str, chipset: str) -> None:
        """Record a per-adapter chipset once a protocol response identifies it."""
        if mac:
            self._chipset_by_mac[mac.upper()] = chipset

    def write_rejected(self, mac: str) -> bool:
        """True if the adapter explicitly refused the last write."""
        return mac.upper() in self._write_rejected

    def set_raw_frame_capture(self, enabled: bool) -> None:
        """Enable a bounded in-memory window of received response frames."""
        with self._lock:
            self._raw_frame_capture_enabled = bool(enabled)
            if not self._raw_frame_capture_enabled:
                self._raw_frame_responses.clear()

    def raw_frame_snapshot(self) -> tuple[dict[str, Any], ...]:
        """Return a snapshot; callers must redact before exporting."""
        with self._lock:
            return tuple(
                {"adapter_mac": mac, "timestamp": item["timestamp"], "frame": bytes(item["frame"])}
                for mac, frames in self._raw_frame_responses.items()
                for item in frames
            )

    def _record_raw_frame(self, frame: bytes) -> None:
        """Retain only discovery/query confirmations, bounded per adapter."""
        with self._lock:
            if not self._raw_frame_capture_enabled or len(frame) < ETH_HDR + 3:
                return
            mmtype = struct.unpack("<H", frame[ETH_HDR + 1:ETH_HDR + 3])[0]
            if mmtype not in {
                0x0015, 0x6046,
                0xA001, 0xA031, 0xA039, 0xA049, 0xA071, 0xA029,
                0xA02D, 0xA033, 0xA04D, 0xA05D, 0xA075, 0xA0B1,
            }:
                return
            adapter_mac = mac_to_str(frame[6:12]).upper()
            if not adapter_mac or adapter_mac == "00:00:00:00:00:00":
                return
            if adapter_mac not in self._raw_frame_responses:
                if len(self._raw_frame_responses) >= 64:
                    self._raw_frame_responses.pop(next(iter(self._raw_frame_responses)), None)
                self._raw_frame_responses[adapter_mac] = deque(maxlen=32)
            self._raw_frame_responses[adapter_mac].append(
                {"timestamp": time.time(), "frame": bytes(frame)}
            )

    def _next_seq(self) -> int:
        s = self._seq
        self._seq = (self._seq % 255) + 1
        return s

    def _open_socket(self, ethertype: int, retries: int = 2) -> socket.socket:
        """Open a raw socket with retry on transient errors."""
        if not self.interface:
            raise OSError("No Ethernet interface found")
        last_err: Exception | None = None
        for attempt in range(1 + retries):
            s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW,
                              socket.htons(ethertype))
            try:
                s.bind((self.interface, ethertype))
                self._src_mac = get_iface_mac(self.interface)
                return s
            except OSError as e:
                # bind/get_iface_mac failed: the socket would otherwise leak
                # one fd per retry (interface gone, capabilities dropped).
                s.close()
                last_err = e
                if attempt < retries:
                    time.sleep(0.5 * (attempt + 1))
                    _LOGGER.debug("Socket open retry %d for 0x%04X: %s",
                                  attempt + 1, ethertype, e)
        raise last_err  # type: ignore[misc]

    def _open_hpav(self) -> socket.socket:
        if self._sock_hpav:
            return self._sock_hpav
        self._sock_hpav = self._open_socket(ETHERTYPE_HPAV)
        return self._sock_hpav

    def _open_mx(self) -> socket.socket:
        if self._sock_mx:
            return self._sock_mx
        self._sock_mx = self._open_socket(ETHERTYPE_MEDIAXTREAM)
        return self._sock_mx

    def _close(self):
        for attr in ("_sock_hpav", "_sock_mx"):
            s = getattr(self, attr, None)
            if s:
                try:
                    s.close()
                except OSError:
                    pass
                setattr(self, attr, None)

    def _drop_waiting(self, sock: socket.socket) -> None:
        """Drop what already waits in the socket, without waiting for more.

        For requests whose answer carries nothing that ties it to them: a
        leftover confirmation would otherwise count as the new one (#35).
        """
        try:
            sock.settimeout(0)
            for _ in range(_MAX_WAITING_FRAMES):
                self._record_raw_frame(sock.recv(4096))
        except OSError:  # nothing left
            pass

    def _send_recv(self, sock: socket.socket, frame: bytes,
                   timeout: float = 3.0,
                   expected_src: str | None = None,
                   stop_on: frozenset[int] | None = None,
                   *, record: bool = True,
                   match: Callable[[bytes], bool] | None = None,
                   strict: bool = False,
                   ) -> list[tuple[int, str, bytes]]:
        """Send frame, collect responses until timeout.

        If expected_src is given (unicast command), drop frames that do not
        originate from that MAC. This prevents unrelated background traffic
        (e.g. 0x6046 status broadcasts from other adapters) from being
        misinterpreted as a response to our request.

        If stop_on is given, return as soon as a response with one of those
        MMTYPEs is received. The 0x8912 bus carries heavy background traffic
        (0xA070 beacons, 0x6046 status), so without this every control command
        would block for the full timeout — three sequential LED writes then
        exceed the coordinator's 10s budget and the switch reports a failure.

        match tells whether a stop_on response answers this very request. A
        duplicated or late answer to an earlier one does not end the wait
        (#35). Not every firmware is known to echo the compared field, so
        unless strict is set such a response still counts when nothing better
        arrives within _MATCH_GRACE_SECONDS.
        """
        sock.settimeout(timeout)
        sock.send(frame)
        results = []
        unmatched = None
        expect = expected_src.upper() if expected_src else None
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                sock.settimeout(max(0.05, deadline - time.monotonic()))
                data = sock.recv(4096)
                if len(data) < ETH_HDR + 3:
                    continue
                mmtype = struct.unpack("<H", data[ETH_HDR+1:ETH_HDR+3])[0]
                src = mac_to_str(data[6:12])
                if expect is not None and src.upper() != expect:
                    continue
                if record:  # Keep private PIB transactions out of raw diagnostics.
                    self._record_raw_frame(data)
                stops = stop_on is not None and mmtype in stop_on
                if stops and match is not None and not match(data):
                    if not strict:
                        if unmatched is None:
                            deadline = min(deadline, time.monotonic()
                                           + _MATCH_GRACE_SECONDS)
                        unmatched = (mmtype, src, data)
                    continue
                results.append((mmtype, src, data))
                if stops:
                    return results
            except socket.timeout:
                break
            except OSError:
                break
        if unmatched is not None:
            results.append(unmatched)
        return results

    def _listen(self, sock: socket.socket,
                timeout: float = 3.0) -> list[tuple[int, str, bytes]]:
        """Listen without sending."""
        results = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                sock.settimeout(max(0.05, deadline - time.monotonic()))
                data = sock.recv(4096)
                if len(data) < ETH_HDR + 3:
                    continue
                mmtype = struct.unpack("<H", data[ETH_HDR+1:ETH_HDR+3])[0]
                src = mac_to_str(data[6:12])
                self._record_raw_frame(data)
                results.append((mmtype, src, data))
            except socket.timeout:
                break
            except OSError:
                break
        return results
