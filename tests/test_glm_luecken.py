"""Verhaltens-Tests für Stellen, an denen ein eingebauter Fehler unentdeckt blieb.

Jeder Test ist am echten Code grün und wird rot, wenn der zugehörige
Fehler (Nr. im Testnamen) eingebaut ist. Geprüft wird Verhalten — was
ans Gerät geht, was zurückkommt, was im Geräte-Dictionary landet —,
nicht der Wortlaut des Codes. Keine echten Netzwerkzugriffe, keine
langen Wartezeiten.
"""

import struct
from contextlib import ExitStack
from unittest.mock import MagicMock, Mock, patch

from custom_components.powerline import homeplug as _MODULE
from custom_components.powerline.homeplug import HomeplugAV, fritz1220
from custom_components.powerline.homeplug.fritz import (
    AVM_PIB_SIZE,
    FRITZ_LED_OFF,
    FRITZ_LED_ON,
    FRITZ_LED_OFFSETS,
)
from custom_components.powerline.homeplug.parsers import qca_pib_checksum

MX_SET_PARAM_CNF = _MODULE.MX_SET_PARAM_CNF
MX_GET_PARAM_REQ = _MODULE.MX_GET_PARAM_REQ
MX_APPLY_REQ = _MODULE.MX_APPLY_REQ
MX_NW_INFO_REQ = _MODULE.MX_NW_INFO_REQ
MX_NW_STATS_REQ = _MODULE.MX_NW_STATS_REQ
VS_NW_STATS_REQ = _MODULE.VS_NW_STATS_REQ  # Phase F: 0xA048

BC = "B0:19:21:F5:DB:A7"  # Broadcom-Adapter (Antwortgeber)
QCA = "EC:08:6B:54:FE:E3"
PEER = "EC:08:6B:54:FE:E4"
NEU = "EC:08:6B:54:FE:E9"  # Station, die nur im Broadcast auftaucht
DRITT = "B0:19:21:F5:DB:A9"  # Adapter ohne jede Rate
FRITZ = "5C:49:79:00:00:01"  # FRITZ!Powerline 510E
F1220 = "F0:B0:14:00:00:03"  # FRITZ!Powerline 1220E
BROADCAST = b"\xff" * 6


ETH_HDR_POS = _MODULE.ETH_HDR


def _mme_typ(frame):
    return struct.unpack("<H", frame[ETH_HDR_POS + 1:ETH_HDR_POS + 3])[0]


def _ohne_sockets(hp, stack):
    """Ersetzt Öffnen/Schließen der Rohdaten-Sockets."""
    for name in ("_open_hpav", "_open_mx", "_close"):
        stack.enter_context(patch.object(hp, name))


def _mx_stats(quelle, stationen):
    """Echte NW_STATS.CNF (0xA02D): Anzahl + je MAC(6)+TX(2LE)+RX(2LE)."""
    nutz = bytes([len(stationen)])
    for mac, tx, rx in stationen:
        nutz += _MODULE.mac_to_bytes(mac) + struct.pack("<HH", tx, rx)
    return (bytes.fromhex("020000000001") + _MODULE.mac_to_bytes(quelle)
            + struct.pack("!H", 0x8912) + b"\x02"
            + struct.pack("<HH", 0xA02D, 0) + bytes.fromhex("00c0ee")
            + b"\x01" + nutz)


def _status_ind(quelle, tx, rx):
    """Echte 0x6046-Statusanzeige; Raten stehen halbiert im Payload."""
    nutz = bytes(4) + struct.pack("<HH", tx // 2, rx // 2)
    return (bytes.fromhex("020000000001") + _MODULE.mac_to_bytes(quelle)
            + struct.pack("!H", 0x8912) + b"\x02"
            + struct.pack("<HH", 0x6046, 0) + bytes.fromhex("00c0ee")
            + b"\x01" + nutz)


def _bild1220(an=True):
    """Gültiges 1220E-PIB-Bild (Abschnitte checksummiert), LED = an/aus."""
    data = bytearray(22344)
    data[0x200:0x200 + 23] = b"PIB-QCA7500-3.1.0.0000-"
    data[0x3CC:0x3D2] = bytes.fromhex("f0b014000001")
    data[0x3E4:0x3E4 + 19] = b"AVM Powerline 1220E"
    data[0x434:0x434 + 21] = b"FRITZ!Powerline 1220E"
    for i in fritz1220.LED_OFFSETS:
        data[i] = int(not an)
    for start, end in [(0, 0x360), (0x360, 22344)]:
        data[start:start + 4] = bytes.fromhex("01000100")
        struct.pack_into("<I", data, start + 8, start + 96)
        struct.pack_into("<I", data, start + 16, end - start - 96)
        struct.pack_into("<I", data, start + 28,
                         0x360 if start == 0 else 0xFFFFFFFF)
        data[start + 20:start + 24] = qca_pib_checksum(data[start + 96:end])
        data[start + 92:start + 96] = qca_pib_checksum(data[start:start + 92])
    return bytes(data)


# ── Lücke 2: NW_INFO-Broadcast darf 0/0-Stationen nicht übernehmen ──


def test_luecke2_broadcast_station_ohne_rate_wird_nicht_uebernommen():
    """Eine Station mit tx=0/rx=0 im NW_INFO-Broadcast ist keine Rate:
    sie darf weder als Gerät auftauchen noch die Suche vor Phase F (0xA048)
    abbrechen."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    frames = []

    def _antwort(sock, frame, *args, **kwargs):
        frames.append(frame)
        if _mme_typ(frame) == MX_NW_INFO_REQ and frame[:6] == BROADCAST:
            # Inhalt egal, der Parser ist gepatcht.
            return [(0xA029, BC, b"\x00" * 40)]
        return []

    hp._send_recv = _antwort
    hp._listen = MagicMock(return_value=[])
    devices = {BC: hp._new_dev(BC)}
    with patch("custom_components.powerline.homeplug.discovery."
               "parse_mx_nw_info_cnf",
               return_value={"networks": [],
                             "stations": [{"mac": NEU, "tx_rate": 0,
                                           "rx_rate": 0}]}):
        assert hp._fetch_rates(devices, deadline=None) is False
    assert NEU not in devices
    # Die Suche darf nicht vorzeitig enden: Phase F wurde noch gefragt.
    assert any(_mme_typ(f) == VS_NW_STATS_REQ for f in frames)


# ── Lücke 6: gemischte FRITZ-LED-Tabelle ist erlaubt ───────────


def test_luecke6_fritz_led_gemischte_led_tabelle_wird_geschrieben():
    """Eine Tabelle aus 0x00 und 0x01 ist Teilmenge der erlaubten Werte
    und muss als Einschalt-Bild geschrieben werden, nicht abgelehnt."""
    hp = HomeplugAV("offline")
    pib = bytearray(AVM_PIB_SIZE)
    for i, o in enumerate(FRITZ_LED_OFFSETS):
        pib[o] = FRITZ_LED_ON if i % 2 == 0 else FRITZ_LED_OFF
    geschrieben = {}

    def _schreib(mac, buf, **kwargs):
        geschrieben["pib"] = bytes(buf)
        return True

    with patch.object(hp, "_qca_read_pib", return_value=bytes(pib)), \
            patch.object(hp, "_qca_write_pib", side_effect=_schreib):
        assert hp._set_led_fritz(FRITZ, True) is True
    assert [geschrieben["pib"][o] for o in FRITZ_LED_OFFSETS] \
        == [FRITZ_LED_ON] * 7


# ── Lücke 7: restart ohne Socket ist kein Erfolg ───────────────


def test_luecke7_restart_ohne_socket_ist_kein_erfolg():
    """Schlägt das Öffnen des Rohdaten-Sockets fehl, kam kein Befehl ans
    Gerät — restart muss False melden."""
    hp = HomeplugAV("offline")
    with patch.object(hp, "_open_hpav", side_effect=OSError("kein Socket")), \
            patch.object(hp, "_send_recv", side_effect=AssertionError):
        assert hp.restart(BC) is False


# ── Lücke 12: Set-Parameter-CNF genügt für Power Saving ────────


def test_luecke12_set_param_cnf_genuegt_fuer_power_saving():
    """Standby-Write mit 0xA059 bestätigt, Apply bleibt unbeantwortet:
    trotzdem Erfolg (Set-CNF ODER Apply-CNF), nicht Fehlschlag."""
    hp = HomeplugAV("offline")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()

    def _antwort(sock, frame, *args, **kwargs):
        typ = _mme_typ(frame)
        if typ == MX_GET_PARAM_REQ:
            return []  # kein gespeicherter Standby-Wert
        if typ == _MODULE.MX_SET_PARAM_REQ:
            return [(MX_SET_PARAM_CNF, BC, b"")]
        if typ == MX_APPLY_REQ:
            return []  # Apply bleibt aus
        return []

    with patch.object(hp, "_send_recv", side_effect=_antwort):
        assert hp._set_power_saving_broadcom(BC, True) is True


# ── Lücke 16: 1220E — fremdes Modell bricht nach dem ersten Chunk ab ──


def test_luecke16_fremdes_modell_wird_nach_erstem_chunk_abgebrochen():
    """Ein PIB ohne die „AVM Powerline 1220E"-Kennung wird nach dem ersten
    Lese-Chunk abgebrochen — das Gerät darf nicht komplett ausgelesen
    werden (set_led bleibt False, kein Write)."""
    bild = bytearray(_bild1220(True))
    bild[0x3E4:0x3E4 + 19] = b"AVM Powerline 1230E"  # fremdes Modell
    liest = []
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._open_hpav = hp._open_mx = Mock()

    def _antwort(sock, frame, timeout, expected_src, stop_on, record, **_kwargs):
        anfrage = frame[20:]
        op = anfrage[5]
        assert op == 0  # es darf nur gelesen, nichts geschrieben werden
        laenge, offset = struct.unpack_from("<HI", anfrage, 17)
        liest.append(offset)
        chunk = bytes(bild[offset:offset + laenge])
        body = (bytes(4) + anfrage[13:17]
                + struct.pack("<HI", len(chunk), offset) + chunk)
        cnf = (hp._src_mac + _MODULE.mac_to_bytes(F1220)
               + bytes.fromhex("88e100b1a000b052") + bytes(8)
               + struct.pack("<BHH", 1, op, len(body) + 4) + body)
        return [(0xA0B1, F1220, cnf)]

    hp._send_recv = Mock(side_effect=_antwort)
    with patch.object(fritz1220.secrets, "token_bytes", lambda n: bytes(4)):
        assert hp.set_led(F1220, True) is False
    assert len(liest) == 1  # Abbruch nach dem ersten Chunk


# ── Lücke 17: Broadcast-Treffer beendet die Ratensuche ─────────


def test_luecke17_nw_info_broadcast_treffer_beendet_die_ratensuche():
    """Hat Phase E (NW_INFO-Broadcast) echte Raten geliefert, endet die
    Suche mit True — Phase F (0xA048) fragt das Gerät nicht mehr."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    frames = []

    def _antwort(sock, frame, *args, **kwargs):
        frames.append(frame)
        if _mme_typ(frame) == MX_NW_INFO_REQ and frame[:6] == BROADCAST:
            return [(0xA029, BC, b"\x00" * 40)]
        return []

    hp._send_recv = _antwort
    hp._listen = MagicMock(return_value=[])
    devices = {BC: hp._new_dev(BC)}
    with patch("custom_components.powerline.homeplug.discovery."
               "parse_mx_nw_info_cnf",
               return_value={"networks": [],
                             "stations": [{"mac": PEER, "tx_rate": 512,
                                           "rx_rate": 384}]}):
        assert hp._fetch_rates(devices, deadline=None) is True
    assert devices[PEER]["tx_rate"] == 512
    assert devices[PEER]["rx_rate"] == 384
    assert not any(_mme_typ(f) == VS_NW_STATS_REQ for f in frames)


# ── Lücke 18: INT6x00-Erfolg muss als True melden ──────────────


def test_luecke18_int_led_erfolg_muss_als_true_melden():
    """Schaltet der INT6x00-MME erfolgreich, darf set_led nicht False
    melden — der Schalter würde einen vollzogenen Vorgang als Fehler
    anzeigen."""
    hp = HomeplugAV("offline")
    hp._mark_chipset(QCA, "qualcomm")
    with ExitStack() as stack:
        _ohne_sockets(hp, stack)
        stack.enter_context(patch.object(hp, "is_av1300", return_value=False))
        stack.enter_context(patch.object(hp, "_set_led_qualcomm",
                                         return_value=False))
        int_led = stack.enter_context(patch.object(hp, "_set_led_int6x00",
                                                   return_value=True))
        assert hp.set_led(QCA, True) is True
    int_led.assert_called_once()


# ── Lücke 20: einseitige Rate ist kein „fehlender" Adapter ─────


def test_luecke20_einseitige_rate_oeffnet_kein_passiv_fenster():
    """Wer schon eine TX-Rate hat, fehlt nicht: das 2-s-passive Hörfenster
    wird nicht geöffnet, nur Geräte ohne jede Rate rechtfertigen es."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes(6)
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()

    def _antwort(sock, frame, *args, **kwargs):
        if _mme_typ(frame) == MX_NW_STATS_REQ:
            return [(0xA02D, BC, _mx_stats(BC, [(PEER, 512, 0)]))]
        return []

    hp._send_recv = _antwort
    hoeren = MagicMock(return_value=[])
    hp._listen = hoeren
    devices = {BC: hp._new_dev(BC)}
    assert hp._fetch_rates(devices, deadline=None) is True
    hoeren.assert_not_called()
    assert devices[PEER]["tx_rate"] == 512
    assert devices[PEER]["rx_rate"] == 0


# ── Lücke 21: TX-only-Messung bleibt in den Diagnose-Rohdaten ──


def test_luecke21_tx_only_messung_wird_roh_gespeichert():
    """_note_rate_sample muss einen Datensatz mit nur TX-Rohwert speichern —
    genau dafür wird es vor dem „brauchbare Rate"-Filter aufgerufen."""
    hp = HomeplugAV("offline")
    hp._note_rate_sample(BC, PEER, 0x0064, None)
    assert len(hp.rate_samples) == 1
    satz = hp.rate_samples[0]
    assert satz["responder"] == BC
    assert satz["peer"] == PEER
    assert satz["direction"] == "tx"
    assert satz["raw"] == "0x0064"
    assert satz["rate"] == 100


# ── Lücke 24: RX = 3000 ist unplausibel ────────────────────────


def test_luecke24_rx_genau_3000_ist_unplausibel():
    """RX = 3000 Mbit/s liegt außerhalb des plausiblen Fensters (< 3000) und
    darf weder übernommen werden noch die Station als gefunden melden."""
    hp = HomeplugAV("offline")
    nutz = _MODULE.mac_to_bytes(BC) + struct.pack("<HH", 100, 3000)
    devices = {BC: {"tx_rate": 0, "rx_rate": 0}}
    assert hp._parse_station_rates(bytes(23) + nutz, BC, devices) is False
    assert devices[BC] == {"tx_rate": 0, "rx_rate": 0}


# ── Lücke 26: FRITZ-Close bekommt genau acht Versuche ───


def test_luecke26_fritz_close_bekommt_genau_acht_wiederholungen():
    """Der FRITZ-Write sendet höchstens 8 Close-Frames. Bestätigt das Gerät den
    Close erst bei einem neunten Anlauf, muss der Write trotzdem als
    fehlgeschlagen gelten (False) — der Fehler (9 Wiederholungen) würde
    ihn fälschlich als Erfolg melden."""
    hp = HomeplugAV("offline")
    pib = bytearray(AVM_PIB_SIZE)
    for o in FRITZ_LED_OFFSETS:
        pib[o] = FRITZ_LED_OFF
    schliess = {"n": 0}

    def _antwort(sock, frame, *args, **kwargs):
        nutz = frame[20:]
        op = nutz[5]
        if op == 0x10:  # open
            return [(0xA0B1, FRITZ, bytes(20) + nutz[:9] + bytes(4))]
        if op == 0x11:  # data
            return [(0xA0B1, FRITZ, bytes(20) + nutz[:28])]
        if op == 0x12:  # close
            schliess["n"] += 1
            if schliess["n"] < 9:
                return []  # Anwendung dauert noch
            return [(0xA0B1, FRITZ, bytes(20) + bytes(24))]  # Status 0
        return []

    with patch.object(hp, "_qca_read_pib", return_value=bytes(pib)), \
            patch.object(hp, "_send_recv", side_effect=_antwort), \
            patch("custom_components.powerline.homeplug.pib.time.sleep"):
        assert hp._set_led_fritz(FRITZ, True) is False
    assert schliess["n"] == 8


# ── Lücke 27: falsch großer PIB wird nicht geschrieben ─────────


def test_luecke27_falsch_grosser_pib_wird_nicht_geschrieben():
    """Ein PIB mit 9073 statt 9072 Bytes darf weder ans Gerät gehen noch
    als Erfolg gemeldet werden."""
    hp = HomeplugAV("offline")
    with patch.object(hp, "_qca_read_pib", return_value=bytes(0x2370 + 1)), \
            patch.object(hp, "_qca_write_pib") as schreiben, \
            patch.object(hp, "_qca_read_chunk", return_value=None), \
            patch("custom_components.powerline.homeplug.control.time.sleep"):
        assert hp._set_power_saving_qualcomm(QCA, True) is False
    schreiben.assert_not_called()


# ── Lücke 28: passive Anzeige überschreibt keine Live-Rate ─────


def test_luecke28_passive_anzeige_ueberschreibt_einseitige_live_rate_nicht():
    """PEER hat per NW_STATS 512/0 — die passive 0x6046-Anzeige (100/100)
    darf das nicht überschreiben; nur rate-lose Geräte werden gefüllt."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes(6)
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()

    def _antwort(sock, frame, *args, **kwargs):
        if _mme_typ(frame) == MX_NW_STATS_REQ:
            return [(0xA02D, BC, _mx_stats(BC, [(PEER, 512, 0)]))]
        return []

    hp._send_recv = _antwort
    hp._listen = MagicMock(return_value=[(0x6046, PEER,
                                          _status_ind(PEER, 100, 100))])
    devices = {BC: hp._new_dev(BC), PEER: hp._new_dev(PEER),
               DRITT: hp._new_dev(DRITT)}
    assert hp._fetch_rates(devices, deadline=None) is True
    assert devices[PEER]["tx_rate"] == 512
    assert devices[PEER]["rx_rate"] == 0
