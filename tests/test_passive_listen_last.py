"""Passive 0x6046 listening only runs while a rate is missing (#34).

``_fetch_rates`` asks VS_NW_INFO and NW_STATS first. It listens only while a
non-QCA adapter still has no rate, before the slow fallbacks use up the budget.
"""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from custom_components.powerline import homeplug as _MODULE
from custom_components.powerline.homeplug.discovery import DISCOVERY_RATE_BUDGET
from custom_components.powerline.homeplug.frames import build_mx_frame
from custom_components.powerline.homeplug.parsers import (
    parse_mx_nw_info_cnf,
    parse_mx_status_ind,
)

HomeplugAV = _MODULE.HomeplugAV
MX_NW_STATS_CNF = _MODULE.MX_NW_STATS_CNF
MX_NW_STATS_REQ = _MODULE.MX_NW_STATS_REQ
MX_NW_INFO_CNF = _MODULE.MX_NW_INFO_CNF
MX_STATUS_IND = _MODULE.MX_STATUS_IND
VS_NW_INFO_CNF = _MODULE.VS_NW_INFO_CNF
VS_NW_STATS_CNF = _MODULE.VS_NW_STATS_CNF
mac_to_bytes = _MODULE.mac_to_bytes

QCA_MAC = "AA:BB:CC:DD:EE:01"
BCM_MAC = "AA:BB:CC:DD:EE:02"
PEER_MAC = "AA:BB:CC:DD:EE:03"
HOST_MAC = "AA:BB:CC:DD:EE:FE"


def _mx_frame(mmtype: int, src: str, payload: bytes = b"") -> bytes:
    """A full MEDIAXTREAM frame as ``_listen``/``_send_recv`` return it."""
    return build_mx_frame(mac_to_bytes("FF:FF:FF:FF:FF:FF"),
                          mac_to_bytes(src), mmtype, seq=1, payload=payload)


def _status_ind(mac: str, tx: int, rx: int) -> bytes:
    """A 0x6046 indication carrying TX/RX as half-rates (parse multiplies by 2)."""
    import struct
    payload = b"\x02\x46\x04\x00" + struct.pack("<HH", tx // 2, rx // 2)
    return _mx_frame(MX_STATUS_IND, mac, payload)


def _nw_stats_cnf(src: str, peer: str, tx: int, rx: int) -> bytes:
    """An MX_NW_STATS.CNF from ``src`` reporting a peer link at tx/rx Mbps."""
    import struct
    payload = b"\x01" + mac_to_bytes(peer) + struct.pack("<HH", tx, rx)
    return _mx_frame(MX_NW_STATS_CNF, src, payload)


def _qca_nw_info_cnf(src: str, rates=(124, 140)) -> bytes:
    """A VS_NW_INFO.CNF (0x88E1) whose last two 4-byte LE values are the rates.

    ``rates=(0, 0)`` models an answered but idle link: the parser returns
    None, so the cascade must keep going instead of returning early.
    """
    import struct
    eth = mac_to_bytes("FF:FF:FF:FF:FF:FF") + mac_to_bytes(src) + b"\x88\xe1"
    body = b"\x01\x39\xa0\x00\x00\xb0\x52" + b"\x00" * 22 + mac_to_bytes(src)
    body += b"\x01" + b"\x00" * 10 + struct.pack("<II", *rates)
    return eth + body


class _Harness:
    """``_send_recv``/``_listen`` stand-ins driven by recorded frames.

    ``send_recv`` records every request frame (in order) and answers from
    ``answers``, keyed by MMTYPE; ``listen`` records its call and returns
    ``passive``. The clock is frozen unless ``ticking`` is set.
    """

    def __init__(self, answers=None, passive=None, now: float = 0.0,
                 ticking: bool = False):
        self.answers = answers or {}
        self.passive = passive or []
        self.now = now
        self.ticking = ticking
        self.requests: list[bytes] = []
        self.listen_calls: list[float] = []

    def send_recv(self, sock, frame, timeout=3.0, **_kwargs):
        self.requests.append(frame)
        return self.answers.get(self._mmtype(frame), [])

    def listen(self, sock, timeout=3.0):
        self.listen_calls.append(timeout)
        return list(self.passive)

    @staticmethod
    def _mmtype(frame: bytes) -> int:
        import struct
        return struct.unpack_from("<H", frame, 15)[0]

    def hp(self) -> HomeplugAV:
        hp = HomeplugAV("eth0")
        hp._src_mac = mac_to_bytes(HOST_MAC)
        hp._sock_hpav = MagicMock()
        hp._sock_mx = MagicMock()
        hp._send_recv = self.send_recv
        hp._listen = self.listen
        hp.plc_links = {}
        hp.rate_samples = []
        return hp

    def run(self, devices, deadline):
        hp = self.hp()
        if self.ticking:
            # Every silent request costs its full window, as on a real wire.
            def send_recv(sock, frame, timeout=3.0, **kwargs):
                replies = self.send_recv(sock, frame, timeout, **kwargs)
                self.now += 0.0 if replies else timeout
                return replies
            hp._send_recv = send_recv
        with patch(
                "custom_components.powerline.homeplug.discovery.time",
                SimpleNamespace(monotonic=lambda: self.now)):
            found = hp._fetch_rates(devices, deadline)
        return hp, found


def _devices(*macs):
    return {mac: {"mac": mac, "tx_rate": 0, "rx_rate": 0} for mac in macs}


class TestPassiveListenIsLastResort(TestCase):
    """(a) An active answer must make passive listening unnecessary."""

    def test_active_answer_skips_passive_listening(self):
        h = _Harness(answers={
            MX_NW_STATS_REQ: [(MX_NW_STATS_CNF, BCM_MAC,
                               _nw_stats_cnf(BCM_MAC, PEER_MAC, 413, 400))],
        })
        devices = _devices(BCM_MAC, PEER_MAC)
        hp, found = h.run(devices, deadline=DISCOVERY_RATE_BUDGET)

        self.assertTrue(found)
        self.assertEqual([], h.listen_calls)
        self.assertEqual(413, devices[PEER_MAC]["tx_rate"])
        self.assertEqual(400, devices[PEER_MAC]["rx_rate"])
        self.assertEqual("broadcom", hp._mac_chipset(BCM_MAC))

    def test_active_answer_is_not_overwritten_by_a_later_passive_reading(self):
        # The old code listened first and returned before NW_STATS, so a
        # stale broadcast rate won over the live query. Now the query must
        # win and listening must not run at all.
        h = _Harness(
            answers={MX_NW_STATS_REQ: [(MX_NW_STATS_CNF, BCM_MAC,
                                        _nw_stats_cnf(BCM_MAC, PEER_MAC, 413, 400))]},
            passive=[(MX_STATUS_IND, BCM_MAC, _status_ind(BCM_MAC, 100, 90))],
        )
        devices = _devices(BCM_MAC, PEER_MAC)
        hp, found = h.run(devices, deadline=DISCOVERY_RATE_BUDGET)

        self.assertTrue(found)
        self.assertEqual([], h.listen_calls)
        self.assertNotEqual(100, devices[BCM_MAC]["tx_rate"])

    def test_qca_answer_skips_passive_listening(self):
        h = _Harness(answers={
            _MODULE.VS_NW_INFO_REQ: [(VS_NW_INFO_CNF, QCA_MAC,
                                      _qca_nw_info_cnf(QCA_MAC))],
        })
        devices = _devices(QCA_MAC)
        hp, found = h.run(devices, deadline=DISCOVERY_RATE_BUDGET)

        self.assertTrue(found)
        self.assertEqual([], h.listen_calls)
        self.assertGreater(devices[QCA_MAC]["tx_rate"], 0)
        self.assertEqual("qualcomm", hp._mac_chipset(QCA_MAC))


class TestPassiveListenAsFallback(TestCase):
    """(b) When nothing active answers, listening still delivers rates."""

    def test_silent_active_queries_fall_through_to_passive_listening(self):
        h = _Harness(passive=[(MX_STATUS_IND, BCM_MAC, _status_ind(BCM_MAC, 300, 280))])
        devices = _devices(BCM_MAC)
        hp, found = h.run(devices, deadline=DISCOVERY_RATE_BUDGET)

        self.assertTrue(found)
        self.assertEqual([2.0], h.listen_calls)
        self.assertEqual(300, devices[BCM_MAC]["tx_rate"])
        self.assertEqual(280, devices[BCM_MAC]["rx_rate"])
        self.assertEqual("broadcom", hp._mac_chipset(BCM_MAC))
        self.assertEqual("broadcom", hp._chipset)

    def test_passive_listening_discovers_an_unknown_sender(self):
        # A sender that was not in the device list at all is added, as before.
        h = _Harness(passive=[(MX_STATUS_IND, PEER_MAC, _status_ind(PEER_MAC, 200, 190))])
        devices = _devices(BCM_MAC)
        hp, found = h.run(devices, deadline=DISCOVERY_RATE_BUDGET)

        self.assertTrue(found)
        self.assertIn(PEER_MAC, devices)
        self.assertEqual(200, devices[PEER_MAC]["tx_rate"])


class TestPassiveListenBudget(TestCase):
    """(c) The slow fallbacks must not eat the time for listening."""

    def test_silent_network_still_listens_with_a_running_clock(self):
        for count in range(1, 9):
            with self.subTest(adapters=count):
                h = _Harness(ticking=True, passive=[
                    (MX_STATUS_IND, BCM_MAC, _status_ind(BCM_MAC, 300, 280))])
                others = [f"AA:BB:CC:DD:EE:{i:02X}" for i in range(16, 15 + count)]
                devices = _devices(BCM_MAC, *others)
                _hp, found = h.run(devices, deadline=DISCOVERY_RATE_BUDGET)

                self.assertTrue(found)
                self.assertEqual([2.0], h.listen_calls)
                self.assertEqual(300, devices[BCM_MAC]["tx_rate"])
                # One request may overrun the budget, never a whole phase.
                self.assertLess(h.now, DISCOVERY_RATE_BUDGET + 2.0)

    def test_spent_budget_sends_nothing_but_still_listens(self):
        h = _Harness(passive=[(MX_STATUS_IND, BCM_MAC, _status_ind(BCM_MAC, 300, 280))])
        devices = _devices(BCM_MAC)
        _hp, found = h.run(devices, deadline=0.0)  # now == 0.0 == deadline

        self.assertTrue(found)
        self.assertEqual([], h.requests)
        self.assertEqual(300, devices[BCM_MAC]["tx_rate"])


class TestMixedNetwork(TestCase):
    """(d) A QCA adapter next to a Broadcom one keeps its own chipset."""

    def test_qca_adapter_is_not_marked_broadcom_by_passive_listening(self):
        # VS_NW_INFO answers for the QCA adapter but parses no rate (idle
        # link), and every other active query stays silent, so the cascade
        # reaches the passive fallback. The 0x6046 sender is the Broadcom
        # adapter only; the QCA adapter's chipset must stay "qualcomm", not
        # be flipped by the listen.
        h = _Harness(
            answers={
                _MODULE.VS_NW_INFO_REQ: [(VS_NW_INFO_CNF, QCA_MAC,
                                          _qca_nw_info_cnf(QCA_MAC, rates=(0, 0)))],
            },
            passive=[(MX_STATUS_IND, BCM_MAC, _status_ind(BCM_MAC, 300, 280))],
        )
        devices = _devices(QCA_MAC, BCM_MAC)
        hp, found = h.run(devices, deadline=DISCOVERY_RATE_BUDGET)

        self.assertTrue(found)
        self.assertEqual("qualcomm", hp._mac_chipset(QCA_MAC))
        self.assertEqual("broadcom", hp._mac_chipset(BCM_MAC))
        self.assertEqual(300, devices[BCM_MAC]["tx_rate"])
        self.assertEqual([2.0], h.listen_calls)
        # The idle QCA link produced no rate from VS_NW_INFO, and the
        # passive fallback must not invent one for it.
        self.assertEqual(0, devices[QCA_MAC]["tx_rate"])

    def test_broadcom_answer_does_not_block_qca_rate_in_mixed_network(self):
        # The old order returned on the first passive rate, so a Broadcom
        # broadcast hid the QCA adapter's VS_NW_INFO rate. Now the QCA path
        # runs first and the mixed-network fall-through keeps both.
        h = _Harness(
            answers={
                _MODULE.VS_NW_INFO_REQ: [(VS_NW_INFO_CNF, QCA_MAC,
                                          _qca_nw_info_cnf(QCA_MAC))],
                MX_NW_STATS_REQ: [(MX_NW_STATS_CNF, BCM_MAC,
                                   _nw_stats_cnf(BCM_MAC, PEER_MAC, 413, 400))],
            },
            passive=[(MX_STATUS_IND, BCM_MAC, _status_ind(BCM_MAC, 100, 90))],
        )
        devices = _devices(QCA_MAC, BCM_MAC, PEER_MAC)
        hp, found = h.run(devices, deadline=DISCOVERY_RATE_BUDGET)

        self.assertTrue(found)
        self.assertEqual([], h.listen_calls)
        self.assertEqual("qualcomm", hp._mac_chipset(QCA_MAC))
        self.assertGreater(devices[QCA_MAC]["tx_rate"], 0)
        self.assertEqual(413, devices[PEER_MAC]["tx_rate"])


    def test_silent_broadcom_keeps_its_broadcast_rate_next_to_an_active_qca(self):
        h = _Harness(
            answers={
                _MODULE.VS_NW_INFO_REQ: [(VS_NW_INFO_CNF, QCA_MAC,
                                          _qca_nw_info_cnf(QCA_MAC))],
            },
            passive=[(MX_STATUS_IND, BCM_MAC, _status_ind(BCM_MAC, 300, 280))],
        )
        devices = _devices(QCA_MAC, BCM_MAC)
        _hp, found = h.run(devices, deadline=DISCOVERY_RATE_BUDGET)

        self.assertTrue(found)
        self.assertGreater(devices[QCA_MAC]["tx_rate"], 0)
        self.assertEqual(300, devices[BCM_MAC]["tx_rate"])


class TestVirtualBroadcomNwInfo(TestCase):
    """(e) The virtual Broadcom adapter builds a 19-byte network record."""

    def _nw_info_response(self):
        from virtual_homeplug.profiles import BroadcomAv1000

        adapter = BroadcomAv1000(BCM_MAC, PEER_MAC)
        request = build_mx_frame(mac_to_bytes(BCM_MAC), mac_to_bytes(HOST_MAC),
                                 _MODULE.MX_NW_INFO_REQ, seq=1, payload=b"\x00\x01")
        replies = adapter.handle(_MODULE.ETHERTYPE_MEDIAXTREAM, request)
        self.assertEqual(1, len(replies))
        self.assertEqual(MX_NW_INFO_CNF, _Harness._mmtype(replies[0]))
        return replies[0]

    def test_virtual_adapter_reports_its_own_mac_as_cco(self):
        parsed = parse_mx_nw_info_cnf(self._nw_info_response())

        self.assertEqual([], parsed["stations"])
        self.assertEqual(1, len(parsed["networks"]))
        network = parsed["networks"][0]
        self.assertEqual(BCM_MAC, network["cco_mac"])
        self.assertEqual(0, network["status"])  # joined network
        self.assertEqual("PLCNET1".encode().hex(), network["nid"])
        self.assertEqual(1, network["snid"])
        self.assertEqual(1, network["tei"])
        self.assertEqual(0, network["role"])

    def test_virtual_adapter_backup_cco_is_the_peer_not_a_station(self):
        parsed = parse_mx_nw_info_cnf(self._nw_info_response())

        self.assertEqual(PEER_MAC, parsed["networks"][0]["backup_cco_mac"])

    def test_virtual_adapter_record_is_19_bytes(self):
        frame = self._nw_info_response()
        payload = frame[_MODULE.ETH_HDR + _MODULE.MX_MME_HDR:]
        # NumNetworks(1) + 19-byte record + 6-byte backup CCo MAC, then
        # only zero padding to the minimum Ethernet frame length.
        body, padding = payload[:1 + 19 + 6], payload[1 + 19 + 6:]
        self.assertEqual(1 + 19 + 6, len(body))
        self.assertEqual(1, body[0])
        self.assertTrue(all(b == 0 for b in padding))

    def test_virtual_adapter_nw_info_feeds_fetch_network_roles(self):
        from virtual_homeplug.profiles import BroadcomAv1000

        adapter = BroadcomAv1000(BCM_MAC, PEER_MAC)
        request = build_mx_frame(mac_to_bytes(BCM_MAC), mac_to_bytes(HOST_MAC),
                                 _MODULE.MX_NW_INFO_REQ, seq=1, payload=b"\x00\x01")
        reply = adapter.handle(_MODULE.ETHERTYPE_MEDIAXTREAM, request)[0]

        hp = HomeplugAV("eth0")
        hp._src_mac = mac_to_bytes(HOST_MAC)
        devices = {BCM_MAC: {"mac": BCM_MAC}}
        with patch.object(hp, "_send_recv", return_value=[(MX_NW_INFO_CNF, BCM_MAC, reply)]):
            hp._fetch_network_roles(devices)
        self.assertEqual(BCM_MAC, devices[BCM_MAC]["cco_mac"])


if __name__ == "__main__":
    import unittest

    unittest.main()
