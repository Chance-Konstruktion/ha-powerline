"""Display guarantees for Broadcom MEDIAXTREAM answers (#34, points 1/3/8).

Points 1, 3 and 8 of the ticket are fixed by earlier work; the tests here
pin the display guarantees that belong to them:

- broken/truncated Network Info answers never crash the parser,
- a truncated Network Info answer never invents a coordinator (CCo),
- a truncated station list never invents a PHY rate,
- no frame sent towards an adapter changes because of any of this.
"""

from unittest import TestCase
from unittest.mock import MagicMock, patch

from custom_components.powerline import homeplug as _MODULE
from custom_components.powerline.homeplug import HomeplugAV
from custom_components.powerline.homeplug.frames import build_mx_frame
from custom_components.powerline.homeplug.parsers import parse_mx_nw_info_cnf

ETH_HDR = _MODULE.ETH_HDR
MX_MME_HDR = _MODULE.MX_MME_HDR
MX_NW_INFO_REQ = _MODULE.MX_NW_INFO_REQ
MX_NW_INFO_CNF = _MODULE.MX_NW_INFO_CNF

HOST = "02:00:00:00:00:01"
ADAPTER = "B0:19:21:F5:DB:A7"

# Documented layout (PROTOCOL.md "Network Info confirmation (0xA029)"):
# NID(7)+SNID(1)+TEI(1)+Role(1)+CCo_MAC(6)+kind(1)+coord_count(1)+status(1).
OWN_NET = bytes.fromhex("a1b2c3d4e5f603" "07" "0e" "04"
                        "02504c000003" "00" "00" "00")          # status 0
OTHER_NET = bytes.fromhex("11223344556677" "00" "00" "01"
                          "02504c990001" "00" "00" "01")        # neighbour
BACKUP = bytes.fromhex("02504c000002")


def _nw_info_frame(payload: bytes) -> bytes:
    return bytes(ETH_HDR + MX_MME_HDR) + payload


def _truncated_two_network_payloads():
    """A two-network documented answer cut at every length of record 2."""
    head = b"\x02" + OWN_NET
    for cut in range(1, 19):
        yield head + OTHER_NET[:cut]


class TestBrokenNetworkInfoDoesNotCrash(TestCase):
    """Kaputte und abgeschnittene 0xA029-Antworten: kein Absturz."""

    def test_broken_payloads_return_without_exception(self):
        broken = [b"", b"\x00", b"\x01", b"\xff" * 100,
                  b"\x05" + OWN_NET + BACKUP,              # count > records
                  bytes(_nw_info_frame(b"\x01" + OWN_NET))[:40],  # frame cut
                  ]
        broken += list(_truncated_two_network_payloads())
        for payload in broken:
            with self.subTest(payload=payload[:24].hex()):
                parsed = parse_mx_nw_info_cnf(_nw_info_frame(payload))
                self.assertIn("networks", parsed)
                self.assertIn("stations", parsed)


class TestTruncatedAnswerInventsNoCoordinator(TestCase):
    """Kein erfundener Koordinator aus einer abgeschnittenen Antwort."""

    def test_truncated_reply_never_sets_a_cco_mac(self):
        # Record 2 is cut, so the whole answer falls back to 17-byte records
        # without a status byte. Before the fix, the consumer adopted the last
        # record's CCo MAC -- read from shifted bytes ("00:01:02:50:4C:99").
        hp = HomeplugAV("offline")
        hp._src_mac = bytes.fromhex("020000000001")
        hp._sock_mx = MagicMock()
        devices = {ADAPTER: hp._new_dev(ADAPTER)}
        invented = []
        for payload in _truncated_two_network_payloads():
            cnf = _nw_info_frame(payload)
            with patch.object(hp, "_send_recv",
                              return_value=[(MX_NW_INFO_CNF, ADAPTER, cnf)]):
                hp._roles_attempted.clear()
                hp._cco_by_mac.clear()
                hp._fetch_network_roles(devices, deadline=None)
            cco = devices[ADAPTER].get("cco_mac")
            if cco:
                invented.append(cco)
        # No coordinator may be adopted from a record whose layout does not
        # carry the documented status byte.
        self.assertEqual([], invented)

    def test_missing_backup_cco_is_not_reconstructed(self):
        # The reply carries only ONE of the two backup CCo MACs: record 2 must
        # not show a backup coordinator pieced together from padding.
        payload = b"\x02" + OWN_NET + OTHER_NET + BACKUP[:3]
        parsed = parse_mx_nw_info_cnf(_nw_info_frame(payload))
        self.assertFalse(parsed["networks"][0].get("backup_cco_mac"))
        self.assertFalse(parsed["networks"][1].get("backup_cco_mac"))


class TestTruncatedStationListInventsNoRate(TestCase):
    """Keine erfundene Rate aus einer abgeschnittenen Stationsliste."""

    @staticmethod
    def _payload(station_bytes: bytes) -> bytes:
        # 17-byte fallback layout: network block, station count, then one
        # station entry cut to the given bytes (MAC+TEI+bridge = 13).
        network = bytes.fromhex("83789fb4d88b0f" "0f" "02" "04"
                                "ec086b54fee3" "02")
        return b"\x01" + network + b"\x01" + station_bytes

    def test_station_cut_before_the_rate_fields_reports_zero(self):
        for cut in (13, 14):  # bridge MAC complete, TX/RX missing or half
            with self.subTest(station_bytes=cut):
                station = (bytes.fromhex("b01921f5dba7") + b"\x05"
                           + bytes.fromhex("aabbccddeeff"))[:cut]
                parsed = parse_mx_nw_info_cnf(_nw_info_frame(self._payload(station)))
                self.assertEqual(1, len(parsed["stations"]))
                sta = parsed["stations"][0]
                self.assertEqual("B0:19:21:F5:DB:A7", sta["mac"])
                self.assertEqual(0, sta["tx_rate"])
                self.assertEqual(0, sta["rx_rate"])

    def test_station_count_cut_short_reports_no_rate(self):
        # Two stations announced, the second one arrives only as a 2-byte
        # remnant. Whatever the undocumented-layout heuristics read here,
        # not a single rate may be invented from it.
        full = (bytes.fromhex("b01921f5dba7") + b"\x05"
                + bytes.fromhex("aabbccddeeff")
                + bytes.fromhex("9d81") + bytes.fromhex("1281"))
        payload = (b"\x01" + bytes.fromhex("83789fb4d88b0f" "0f" "02" "04"
                                           "ec086b54fee3" "02")
                   + b"\x02" + full + b"\x99\x88")
        parsed = parse_mx_nw_info_cnf(_nw_info_frame(payload))
        self.assertTrue(parsed["stations"])
        for sta in parsed["stations"]:
            with self.subTest(mac=sta["mac"]):
                self.assertEqual(0, sta["tx_rate"])
                self.assertEqual(0, sta["rx_rate"])


class TestSentFramesUnchanged(TestCase):
    """No frame sent towards an adapter changes (freeze for #34 work)."""

    def test_network_roles_request_frames_are_byte_stable(self):
        # Whatever the reply looks like -- complete, truncated or absent --
        # _fetch_network_roles must always send exactly the same request.
        expected = build_mx_frame(bytes.fromhex(ADAPTER.replace(":", "")),
                                  bytes.fromhex("020000000001"),
                                  MX_NW_INFO_REQ, seq=1, payload=b"\x00\x01")
        replies = {
            "documented": _nw_info_frame(b"\x02" + OWN_NET + OTHER_NET
                                         + BACKUP + bytes(6)),
            "truncated": _nw_info_frame(b"\x02" + OWN_NET + OTHER_NET[:9]),
            "silent": None,
        }
        for label, cnf in replies.items():
            with self.subTest(reply=label):
                hp = HomeplugAV("offline")
                hp._src_mac = bytes.fromhex("020000000001")
                hp._sock_mx = MagicMock()
                sent = []

                def _responder(_sock, frame, *_args, **_kwargs):
                    sent.append(bytes(frame))
                    return ([(MX_NW_INFO_CNF, ADAPTER, cnf)] if cnf else [])

                with patch.object(hp, "_send_recv", side_effect=_responder):
                    hp._fetch_network_roles({ADAPTER: hp._new_dev(ADAPTER)},
                                            deadline=None)
                self.assertEqual([expected], sent)
