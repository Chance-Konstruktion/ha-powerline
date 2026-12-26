"""Fehler beim Bauen von Rahmen und beim Lesen von Antworten, die vorher kein Test merkte.

Die Nummern (M007 usw.) stehen fuer eingebaute Fehler. Jeder Test prueft
ein beobachtbares Verhalten, nicht den Wortlaut des Codes.
"""
import io
import struct
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from custom_components.powerline import homeplug as _MODULE
from custom_components.powerline.homeplug import frames as _frames
from custom_components.powerline.homeplug.frames import (
    build_hpav_frame, build_mx_frame, build_mx_set_param,
    build_qca_frame, build_qca_vs0_frame, get_iface_mac,
    list_candidate_interfaces,
)
from custom_components.powerline.homeplug.parsers import (
    parse_discover_cnf, parse_mx_discover_cnf, parse_mx_get_param_cnf,
    parse_mx_nw_info_cnf, parse_qca_nw_info_cco, parse_qca_nw_stats_cnf,
)
from custom_components.powerline.homeplug.av1300 import (
    AV1300_LED_OFFSETS, AV1300_POWERSAVE_BYTES, Av1300Mixin,
)
from custom_components.powerline.homeplug.avm_info import (
    query as avm_query, uses_1220e_checks,
)

HomeplugAV = _MODULE.HomeplugAV
DST = bytes.fromhex("001122334455")
SRC = bytes.fromhex("b01921f5dba7")


def _payload(frame, hdr):
    return frame[14 + hdr:]


class TestFrameWire(TestCase):
    """Rahmen: MMV, OUI-Position, FragInfo, SeqNum, Mindestlaenge."""

    def test_hpav_frame_declares_mmversion_1(self):
        # M007: MMV 0x01 -> 0x00.
        frame = build_hpav_frame(DST, SRC, 0x0015)
        self.assertEqual(frame[14], 0x01)

    def test_qca_frame_puts_oui_before_payload(self):
        # M008: QCA-OUI nach der Payload statt davor.
        frame = build_qca_frame(DST, SRC, 0xA039, b"\xaa\xbb")
        self.assertEqual(frame[19:22], b"\x00\xb0\x52")
        self.assertEqual(frame[22:24], b"\xaa\xbb")
        self.assertEqual(frame[24:], b"\x00" * (len(frame) - 24))

    def test_vs0_frame_declares_mmversion_0(self):
        # M009: MMV 0x00 -> 0x01.
        frame = build_qca_vs0_frame(DST, SRC, 0xA0B0, b"\x01\x00")
        self.assertEqual(frame[14], 0x00)

    def test_mx_frame_fraginfo_zero_and_seqnum_as_given(self):
        # M010: FragInfo 0 -> 1. M011: SeqNum +1.
        frame = build_mx_frame(DST, SRC, 0xA058, seq=7, payload=b"\x01")
        self.assertEqual(frame[17:19], b"\x00\x00")
        self.assertEqual(frame[22], 7)

    def test_hpav_frame_padded_to_eth_min(self):
        # M015: Padding auf ETH_MIN - 1.
        frame = build_hpav_frame(DST, SRC, 0x0015)
        self.assertGreaterEqual(len(frame), 60)

    def test_mx_set_param_empty_value_keeps_one_element(self):
        # M012: max(1, ...) entfernt -> NumElements 0 bei leerem Wert.
        frame = build_mx_set_param(DST, SRC, 0x0095, b"", seq=1)
        payload = _payload(frame, 9)
        self.assertEqual(struct.unpack("<H", payload[3:5])[0], 1)

    def test_get_iface_mac_fallback_is_a_six_byte_mac(self):
        # M006: Fallback 5 statt 6 Byte.
        with patch("builtins.open", side_effect=OSError("kein sysfs")):
            mac = get_iface_mac("eth0")
        self.assertEqual(len(mac), 6)
        self.assertEqual(mac, b"\x00" * 6)

    def test_eth_interfaces_are_preferred_over_usb(self):
        # M005: eth* nicht mehr bevorzugt.
        real_open = open

        def fake_open(path, *args, **kwargs):
            if str(path).endswith("/operstate"):
                return io.StringIO("up\n")
            return real_open(path, *args, **kwargs)

        with patch.object(_frames.os, "listdir", lambda path: ["usb0", "eth0"]), \
             patch("builtins.open", fake_open):
            self.assertEqual(list_candidate_interfaces(), ["eth0", "usb0"])


class TestDiscoverParsing(TestCase):
    """Entdeckung: Null-MAC-Eintraege, Interface, HFID-Laenge."""

    def test_discover_stops_at_null_mac_padding(self):
        # Auffuellbytes nach der letzten Station sind keine Station.
        data = bytearray(60)
        data[19] = 3
        data[20:26] = DST                     # Station 1
        data[26] = 0x05
        data[27] = 1
        data[32:38] = b"\x00" * 6             # Null-MAC-Padding
        data[38] = 0x09
        data[39] = 1
        stations = parse_discover_cnf(bytes(data))
        self.assertEqual(len(stations), 1)
        self.assertEqual(stations[0]["mac"], "00:11:22:33:44:55")

    def test_mx_discover_ethernet_type_means_ethernet(self):
        # M018: Interface invertiert.
        frame = bytearray(60)
        frame[23] = 0x01
        frame[24] = 0
        result = parse_mx_discover_cnf(bytes(frame))
        self.assertEqual(result["interface"], "ethernet")

    def test_mx_discover_hfid_exact_length_is_kept(self):
        # M019: HFID-Langencheck um 1 verschärft.
        # Exakt 2 + hfid_len Byte Payload (Frame genau 28 Byte), sonst
        # greift der Padding-Schutz und der Fehler ist unsichtbar.
        frame = bytearray(28)
        frame[23] = 0x02
        frame[24] = 3
        frame[25:28] = b"ABC"
        result = parse_mx_discover_cnf(bytes(frame))
        self.assertEqual(result["hfid"], "ABC")

    def test_get_param_accepts_num_2000(self):
        # M027: num=2000 abgelehnt (< statt <=).
        frame = bytearray(60)
        frame[23] = 1
        struct.pack_into("<H", frame, 24, 2000)
        payload = bytes(frame[23:]) + b"\x00" * 2000
        frame = frame[:23] + bytearray(payload)
        self.assertEqual(parse_mx_get_param_cnf(bytes(frame)), b"\x00" * 2000)


class TestStationRates(TestCase):
    """Raten: Stationen ohne *2, QCA NW_STATS Byte-Reihenfolge."""

    def _station_frame(self):
        # 17-Byte-Layout: num_nw=1 (ein 17-Byte-Netzwerkblock: NID(7),
        # SNID, TEI, Role, CCo(6), 1 Byte), dann num_sta=1, Station:
        # MAC(6), TEI, Bridge(6), 1-Byte-Raten (TX=0x40 -> 128,
        # RX=0x20 -> 64). record_size=17 wird erzwungen, weil der Block
        # kein 19er-Layout ist (payload[16] > 1).
        frame = bytearray(57)         # Payload nur 34 Byte: zwingt den
        # 1-Byte-Raten-Zweig (p+17 > len, p+15 <= len).
        frame[23] = 1                 # NumNetworks
        frame[24:31] = b"\x01" * 7    # NID
        frame[31] = 0                 # SNID
        frame[32] = 0x05              # TEI
        frame[33] = 0                 # Role
        frame[34:40] = DST            # CCo-MAC
        frame[40] = 2                 # > 1 -> kein 19er-Layout
        frame[41] = 1                 # NumStations
        frame[42:48] = DST
        frame[48] = 0x05              # TEI
        frame[49:55] = b"\xaa\xbb\xcc\xdd\xee\xff"
        frame[55] = 0x40              # TX (1 Byte, *2)
        frame[56] = 0x20              # RX (1 Byte, *2)
        return bytes(frame)

    def test_station_single_byte_rates_are_doubled(self):
        # M024: RX 1-Byte ohne *2.
        result = parse_mx_nw_info_cnf(self._station_frame())
        self.assertEqual(len(result["stations"]), 1)
        self.assertEqual(result["stations"][0]["tx_rate"], 128)
        self.assertEqual(result["stations"][0]["rx_rate"], 64)

    def _station_frame_2byte(self):
        # Wie _station_frame, aber mit 2-Byte-Raten (Frame lang genug,
        # dass p+17 <= len(payload) gilt): TX 0x0140 = 320, RX 0x00C8 = 200.
        frame = bytearray(60)
        frame[23] = 1
        frame[24:31] = b"\x01" * 7
        frame[31] = 0
        frame[32] = 0x05
        frame[33] = 0
        frame[34:40] = DST
        frame[40] = 2
        frame[41] = 1
        frame[42:48] = DST
        frame[48] = 0x05
        frame[49:55] = b"\xaa\xbb\xcc\xdd\xee\xff"
        struct.pack_into("<H", frame, 55, 0x0140)
        struct.pack_into("<H", frame, 57, 0x00C8)
        return bytes(frame)

    def test_station_two_byte_rates_are_not_doubled(self):
        # M023: 2-Byte-TX verdoppelt.
        result = parse_mx_nw_info_cnf(self._station_frame_2byte())
        self.assertEqual(len(result["stations"]), 1)
        self.assertEqual(result["stations"][0]["tx_rate"], 320)
        self.assertEqual(result["stations"][0]["rx_rate"], 200)

    def test_qca_nw_stats_reads_little_endian_rates(self):
        # M043: TX Big-Endian.
        frame = bytearray(60)
        frame[22] = 1                 # ETH_HDR + HPAV_MME_HDR + 3
        frame[23:29] = DST
        struct.pack_into("<H", frame, 29, 0x0140)   # TX = 320 LE
        struct.pack_into("<H", frame, 31, 0x00C8)   # RX = 200 LE
        stations = parse_qca_nw_stats_cnf(bytes(frame))
        self.assertEqual(len(stations), 1)
        self.assertEqual(stations[0]["tx_rate"], 320)
        self.assertEqual(stations[0]["rx_rate"], 200)


class TestQcaPibWrite(TestCase):
    """PIB-Schreibrahmen: Datenlaenge, Close-Status, Close-Versuche."""

    def setUp(self):
        self.hp = HomeplugAV("eth0")
        self.hp._src_mac = SRC
        self.mac = "AA:BB:CC:DD:EE:FF"

    def test_data_frame_length_field_is_clen_plus_23(self):
        # M056: clen+22 statt +23.
        sizes = []
        def send(dst, mac, payload):
            if payload[4:6] == b"\x01\x11":   # data frame
                sizes.append(struct.unpack_from("<H", payload, 7)[0])
            return b"\x00" * 3

        # _qca_mod_ack darf nicht ersetzt werden: der Datenrahmen geht
        # ueber _qca_mod_send, das wir hier mitzuerfassen.
        self.hp._qca_mod_send = Mock(side_effect=send)
        self.hp._qca_mod_ack = self.hp._qca_mod_send  # type: ignore
        self.assertTrue(self.hp._qca_write_pib(self.mac, bytes(_MODULE.QCA_PIB_CHUNK)))
        self.assertEqual(sizes, [_MODULE.QCA_PIB_CHUNK + 23])

    def test_close_status_with_third_byte_set_is_rejected(self):
        # M060: nur erste 2 Status-Byte geprueft.
        self.hp._qca_mod_send = Mock(side_effect=[
            b"\x00" * 3,                     # open
            b"\x00\x00\x01",                 # close: status 00 00 01
        ])
        self.hp._qca_mod_ack = Mock(return_value=True)
        self.assertFalse(self.hp._qca_write_pib(self.mac, bytes(8)))

    def test_close_is_retried_when_first_close_is_unanswered(self):
        # M061: close_retries - 1 -> keine Wiederholung.
        responses = [b"\x00" * 3, None, b"\x00\x00\x00"]
        calls = {"n": 0}

        def send(dst, mac, payload):
            calls["n"] += 1
            return responses.pop(0) if responses else b"\x00\x00\x00"

        self.hp._qca_mod_send = Mock(side_effect=send)
        self.hp._qca_mod_ack = Mock(return_value=True)
        with patch("time.sleep"):
            self.assertTrue(self.hp._qca_write_pib(self.mac, bytes(8),
                                                   close_retries=2))
        self.assertEqual(calls["n"], 3)


class TestAv1300Writes(TestCase):
    """AV1300: LED- und Power-Saving-Schreibpfade, Safety-Nets."""

    MAC = "AA:BB:CC:DD:EE:FF"

    def _hp(self, pib: bytes):
        hp = HomeplugAV("eth0")
        written = {}
        hp._pib_size = Mock(return_value=len(pib))
        hp._qca_read_pib = Mock(return_value=bytes(pib))
        hp._qca_write_pib = Mock(
            side_effect=lambda mac, buf, **kw: written.update(buf=bytes(buf)) or True)
        return hp, written

    def _pib(self):
        pib = bytearray(_MODULE.AV1300_PIB_SIZE if hasattr(_MODULE, "AV1300_PIB_SIZE") else 22344)
        for off in AV1300_LED_OFFSETS:
            pib[off] = 0x01                       # LED aus
        return pib

    def test_led_on_writes_zero_and_off_writes_one(self):
        # M066: Konstanten vertauscht. M075: Wert je nach on invertiert.
        hp, written = self._hp(self._pib())
        self.assertTrue(hp._set_led_av1300(self.MAC, True))
        self.assertEqual({written["buf"][o] for o in AV1300_LED_OFFSETS}, {0x00})

        hp, written = self._hp(self._pib())
        self.assertTrue(hp._set_led_av1300(self.MAC, False))
        self.assertEqual({written["buf"][o] for o in AV1300_LED_OFFSETS}, {0x01})

    def test_led_aborts_on_unexpected_table_bytes(self):
        # M074: Safety-Net invertiert.
        pib = self._pib()
        pib[AV1300_LED_OFFSETS[0]] = 0x42
        hp, written = self._hp(pib)
        self.assertFalse(hp._set_led_av1300(self.MAC, True))
        hp._qca_write_pib.assert_not_called()

    def test_power_saving_on_writes_on_values_off_writes_zero(self):
        # M076: on/off vertauscht.
        pib = bytearray(22344)
        hp, written = self._hp(pib)
        self.assertTrue(hp._set_power_saving_av1300(self.MAC, True))
        for off, val in AV1300_POWERSAVE_BYTES.items():
            self.assertEqual(written["buf"][off], val)
        hp, written = self._hp(pib)
        self.assertTrue(hp._set_power_saving_av1300(self.MAC, False))
        for off in AV1300_POWERSAVE_BYTES:
            self.assertEqual(written["buf"][off], 0x00)

    def test_power_saving_aborts_on_unexpected_byte(self):
        # M077: Safety prueft (0x00, 0xFF) statt (0x00, on_val).
        # 0xFF ist der Wert, den der Mutant als "erlaubt" sieht.
        pib = bytearray(22344)
        pib[0x27D5] = 0xFF                        # weder 0x00 noch 0x08
        hp, written = self._hp(pib)
        self.assertFalse(hp._set_power_saving_av1300(self.MAC, True))
        hp._qca_write_pib.assert_not_called()


class TestAvmQuery(TestCase):
    """AVM: nur Antworten des gefragten Adapters, 1220E-Praefix."""

    def test_query_ignores_reply_from_other_adapter(self):
        # M089: Quelle nicht geprueft.
        hp = HomeplugAV("eth0")
        hp._src_mac = bytes.fromhex("020000000001")
        hp._send_recv = Mock(return_value=[
            (0xA001, "F0:B0:14:00:00:02", self._reply("F0:B0:14:00:00:02")),
        ])
        status, value = avm_query(hp, "F0:B0:14:00:00:01", 0xA000, 0, None)
        self.assertEqual((status, value), ("silent", ""))

    def test_1220e_prefix_requires_the_colon_boundary(self):
        # M081: Praefix ohne Doppelpunkt -> "F0:B0:140..." zaehlt falsch.
        self.assertFalse(uses_1220e_checks("F0:B0:140:00:00:01"))
        self.assertTrue(uses_1220e_checks("F0:B0:14:00:00:01"))
        self.assertFalse(uses_1220e_checks("F0:B0:15:00:00:01"))

    def test_query_deferred_only_below_005_timeout(self):
        # M088: Timeout-Schwelle 0.06 statt 0.05. Mit ~0.055 s Budget
        # darf query NICHT deferred sein, aber auch nicht warten.
        hp = HomeplugAV("eth0")
        hp._src_mac = bytes.fromhex("020000000001")
        hp._send_recv = Mock(return_value=[])
        # Feste Uhr: 5 ms Luft waeren auf einem vollen Runner zu wenig.
        with patch("custom_components.powerline.homeplug.avm_info.time.monotonic", return_value=0.0):
            status, value = avm_query(hp, "F0:B0:14:00:00:01", 0xA000, 0, 0.055)
            self.assertEqual(avm_query(hp, "F0:B0:14:00:00:01", 0xA000, 0, 0.045), ("deferred", ""))
        self.assertEqual((status, value), ("silent", ""))
        hp._send_recv.assert_called_once()

    @staticmethod
    def _reply(mac):
        return (bytes.fromhex("020000000001")
                + bytes.fromhex(mac.replace(":", ""))
                + b"\x88\xe1\x00\x01\xa0\x00\xb0\x52\x00"
                + bytes([0x31, 5]) + b"2.3.4")

    def test_led_state_length_boundary(self):
        # M080: <= statt < in led_state_av1300.
        hp = HomeplugAV("eth0")
        full = bytearray(AV1300_LED_OFFSETS[-1] + 1)
        for off in AV1300_LED_OFFSETS:
            full[off] = 0x00
        self.assertTrue(hp.led_state_av1300(bytes(full)))
        self.assertIsNone(hp.led_state_av1300(bytes(full[:-1])))

    def test_power_saving_state_length_boundary(self):
        # M078: < statt <= in power_saving_state_av1300.
        hp = HomeplugAV("eth0")
        exact = bytearray(max(AV1300_POWERSAVE_BYTES) + 1)
        for off, val in AV1300_POWERSAVE_BYTES.items():
            exact[off] = val
        # length == max(AV1300_POWERSAVE_BYTES) -> None; +1 -> True.
        self.assertIsNone(hp.power_saving_state_av1300(bytes(exact[:-1])))
        self.assertTrue(hp.power_saving_state_av1300(bytes(exact)))

    def test_is_av1300_is_strictly_the_av1300_size(self):
        # M073: >= statt ==.
        hp = HomeplugAV("eth0")
        hp._pib_size = Mock(return_value=22345)
        self.assertFalse(hp.is_av1300("AA:BB:CC:DD:EE:FF"))
        hp._pib_size = Mock(return_value=22344)
        self.assertTrue(hp.is_av1300("AA:BB:CC:DD:EE:FF"))

    def test_pib_readable_requires_the_full_probe_window(self):
        # M072: >= statt ==.
        hp = HomeplugAV("eth0")
        hp._qca_read_chunk = Mock(return_value=b"\x00" * 17)
        self.assertFalse(hp._pib_readable("AA:BB:CC:DD:EE:FF", 0))
        hp._qca_read_chunk = Mock(return_value=b"\x00" * 16)
        self.assertTrue(hp._pib_readable("AA:BB:CC:DD:EE:FF", 0))


class TestCcoBoundary(TestCase):
    """CCo: 35 Byte sind zu kurz, 36 Byte reichen."""

    def test_cco_requires_36_bytes(self):
        # M037: Mindestlaenge 35 statt 36.
        short = bytearray(14 + 35)
        short[14 + 30:14 + 35] = b"\x00\x11\x22\x33\x44"
        self.assertIsNone(parse_qca_nw_info_cco(bytes(short)))
        full = bytearray(14 + 36)
        full[14 + 30:14 + 36] = b"\x00\x11\x22\x33\x44\x55"
        self.assertEqual(parse_qca_nw_info_cco(bytes(full)),
                         "00:11:22:33:44:55")
