"""Verhaltens-Tests für Lücken aus der Mutations-Prüfung.

Jeder Test prüft, was ans Gerät geht oder was angezeigt wird — nicht den
Wortlaut des Codes. Jeder ist grün am echten Code und rot am eingebauten
Fehler, den er deckt.
"""

from unittest.mock import MagicMock, patch

import pytest

from custom_components.powerline import homeplug as _MODULE
from custom_components.powerline.homeplug import HomeplugAV, fritz1220
from custom_components.powerline.homeplug.fritz import (
    AVM_PIB_SIZE,
    FRITZ_LED_OFF,
    FRITZ_LED_ON,
    FRITZ_LED_OFFSETS,
)
from custom_components.powerline.homeplug.parsers import (
    parse_mx_nw_info_cnf,
    qca_pib_checksum,
)
import struct as _struct

MX_SET_PARAM_CNF = _MODULE.MX_SET_PARAM_CNF
MX_SET_PARAM_REQ = _MODULE.MX_SET_PARAM_REQ
MX_APPLY_REQ = _MODULE.MX_APPLY_REQ
MX_APPLY_CNF = _MODULE.MX_APPLY_CNF
PARAM_LED_AUX = _MODULE.PARAM_LED_AUX
PARAM_LED_OPTIONS = _MODULE.PARAM_LED_OPTIONS
PARAM_POWER_STANDBY = _MODULE.PARAM_POWER_STANDBY
PARAM_POWER_STANDBY_AUX = _MODULE.PARAM_POWER_STANDBY_AUX
PARAM_QOS_PRIORITY_MAP = _MODULE.PARAM_QOS_PRIORITY_MAP
ETH_HDR = _MODULE.ETH_HDR
MX_MME_HDR = _MODULE.MX_MME_HDR

BROADCOM = "B0:19:21:F5:DB:A7"
QCA = "EC:08:6B:54:FE:E3"


def _mme_payload(frame):
    return frame[ETH_HDR + MX_MME_HDR:]


def _mme_type(frame):
    return _struct.unpack("<H", frame[ETH_HDR + 1:ETH_HDR + 3])[0]


def _param_id(frame):
    return _struct.unpack("<H", _mme_payload(frame)[0:2])[0]


def _capture_by_mme(hp, responder=BROADCOM, apply_cnf=True):
    frames = []

    def _capture(sock, frame, *args, **kwargs):
        frames.append(frame)
        if _mme_type(frame) == MX_APPLY_REQ:
            return [(MX_APPLY_CNF, responder, b"")] if apply_cnf else []
        if _mme_type(frame) == MX_SET_PARAM_REQ:
            return [(MX_SET_PARAM_CNF, responder, b"")]
        return []

    return frames, _capture


def _open_patched(hp):
    return patch.object(hp, "_open_hpav"), patch.object(hp, "_open_mx"), patch.object(hp, "_close")


# ── LED-Options-Werte on/off (Schreiben) ──────────────────────────


def test_led_on_uses_enable_byte_and_off_clears_it():
    """ON muss 02 a0 01 12 schicken, OFF 02 a0 01 02 — in der Reihenfolge
    AUX, dann Options, dann Apply."""
    for on, expected in ((True, bytes.fromhex("02a00112")),
                         (False, bytes.fromhex("02a00102"))):
        hp = HomeplugAV("eth0")
        hp._sock_mx = MagicMock()
        hp._sock_hpav = MagicMock()
        frames, capture = _capture_by_mme(hp)
        with _open_patched(hp)[0], _open_patched(hp)[1], _open_patched(hp)[2], \
                patch.object(hp, "_send_recv", side_effect=capture):
            assert hp.set_led(BROADCOM, on) is True
        assert len(frames) == 3
        assert _param_id(frames[0]) == PARAM_LED_AUX
        assert _param_id(frames[1]) == PARAM_LED_OPTIONS
        assert _mme_payload(frames[1])[5:9] == expected
        assert _mme_type(frames[2]) == MX_APPLY_REQ


def test_led_aux_value_enables_and_disables():
    """Der AUX-Wert (0x0095) muss bei ON 0000 und bei OFF 4700 sein —
    vertauschen würde die LED falsch schalten."""
    for on, expected_aux in ((True, bytes.fromhex("0000")),
                             (False, bytes.fromhex("4700"))):
        hp = HomeplugAV("eth0")
        hp._sock_mx = MagicMock()
        hp._sock_hpav = MagicMock()
        frames, capture = _capture_by_mme(hp)
        with _open_patched(hp)[0], _open_patched(hp)[1], _open_patched(hp)[2], \
                patch.object(hp, "_send_recv", side_effect=capture):
            assert hp.set_led(BROADCOM, on) is True
        aux = next(f for f in frames
                   if _mme_type(f) == MX_SET_PARAM_REQ
                   and _param_id(f) == PARAM_LED_AUX)
        # Set-Param-Payload: ParamID(2) + OctetsPerElement(1) +
        # NumElements(2) + Wert. Der AUX-Wert ist 1 Element à 2 Bytes.
        assert _mme_payload(aux)[5:7] == expected_aux


# ── Apply-CNF, nicht Apply-REQ, zählt als Erfolg ──────────────────


def test_apply_reply_without_apply_cnf_is_failure():
    """Ein Apply-REQ im Apply-Fenster zählt nicht als Apply-CNF.
    Erkennt den Fehler: ersetzt `MX_APPLY_CNF` durch `MX_APPLY_REQ`,
    müsste sonst `True` melden."""
    hp = HomeplugAV("eth0")
    hp._chipset_by_mac = {BROADCOM: "broadcom"}
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()
    state = {"calls": 0}

    def _capture(sock, frame, *args, **kwargs):
        state["calls"] += 1
        if _mme_type(frame) == MX_SET_PARAM_REQ and state["calls"] == 1:
            return [(MX_SET_PARAM_CNF, BROADCOM, b"")]  # AUX muss antworten
        if _mme_type(frame) == MX_APPLY_REQ:
            # Das Gerät bestätigt das Apply nicht, sondern sendet nur ein REQ.
            return [(MX_APPLY_REQ, BROADCOM, b"")]
        return []  # Options (resp2) schweigt

    with _open_patched(hp)[0], _open_patched(hp)[1], _open_patched(hp)[2], \
            patch.object(hp, "_send_recv", side_effect=_capture):
        assert hp._set_led_broadcom(BROADCOM, True) is False


# ── Erfolg bei Options- oder Apply-CNF (OR) ──────────────────────


def test_led_success_with_apply_cnf_only():
    """Ein Apply-CNF allein genügt, auch wenn die Options-Schreibantwort
    fehlt."""
    hp = HomeplugAV("eth0")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()

    state = {"calls": 0}

    def _capture(sock, frame, *args, **kwargs):
        state["calls"] += 1
        if _mme_type(frame) == MX_SET_PARAM_REQ and state["calls"] == 1:
            return [(MX_SET_PARAM_CNF, BROADCOM, b"")]  # AUX muss antworten
        if _mme_type(frame) == MX_APPLY_REQ:
            return [(MX_APPLY_CNF, BROADCOM, b"")]
        return []  # Options (resp2) schweigt

    with _open_patched(hp)[0], _open_patched(hp)[1], _open_patched(hp)[2], \
            patch.object(hp, "_send_recv", side_effect=_capture):
        assert hp.set_led(BROADCOM, True) is True


# ── QCA-LED-Wert ──────────────────────────────────────────────────


def test_qca_led_writes_zero_for_on_and_one_for_off():
    """QCA: ON schreibt 0x00 an alle 10 LED-Bytes, OFF schreibt 0x01."""
    for on, expected in ((True, 0x00), (False, 0x01)):
        hp = HomeplugAV("eth0")
        size = _MODULE.QCA_PIB_SIZE
        pib = bytearray(size)
        for o in _MODULE.QCA_LED_OFFSETS:
            pib[o] = 0x01 - expected  # entgegengesetzter Zustand
        captured = {}

        def fake_write(mac, buf):
            captured["pib"] = bytes(buf)
            return True

        with patch.object(hp, "_qca_read_pib", return_value=bytes(pib)), \
                patch.object(hp, "_qca_write_pib", side_effect=fake_write), \
                patch.object(hp, "_qca_read_chunk", return_value=b"\x00" * 8):
            assert hp._set_led_qualcomm(QCA, on) is True
        assert [captured["pib"][o] for o in _MODULE.QCA_LED_OFFSETS] == [expected] * len(
            _MODULE.QCA_LED_OFFSETS)


# ── INT-LED-Status und Reject ─────────────────────────────────


def test_int_led_nonzero_status_is_failure_and_rejected():
    """INT-LED: Status ungleich 0x00 ist ein Fehler und wird als rejected
    gemerkt."""
    hp = HomeplugAV("eth0")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()

    def _capture(sock, frame, *args, **kwargs):
        return [(_MODULE.VS_SET_LED_BEHAVIOR_CNF, QCA,
                 bytes(ETH_HDR + 6) + b"\x01")]

    with patch.object(hp, "_send_recv", side_effect=_capture):
        assert hp._set_led_int6x00(QCA, True) is False
    assert QCA.upper() in hp._write_rejected


def test_int_led_response_exactly_eth_hdr_plus_6_is_ignored():
    """Eine CNF von exakt ETH_HDR+6 Bytes enthält kein Status-Byte: sie
    darf weder Erfolg melden noch das Gerät als rejected markieren.
    Erkennt den Fehler (``>`` zu ``>=``): der Fehler liest dann
    ``data[ETH_HDR + 6]`` und wirft IndexError."""
    hp = HomeplugAV("eth0")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()

    def _capture(sock, frame, *args, **kwargs):
        return [(_MODULE.VS_SET_LED_BEHAVIOR_CNF, QCA, bytes(ETH_HDR + 6))]

    with patch.object(hp, "_send_recv", side_effect=_capture):
        assert hp._set_led_int6x00(QCA, True) is False
    assert QCA.upper() not in hp._write_rejected


# ── Standby-Timeout und Enable-Flag ───────────────────────────


def test_power_saving_preserves_timeout_and_flag():
    """Standby-Wert: low 15 bits = Timeout, Bit 0x8000 = an/aus. Ein
    gelesener Wert 0xD12C (20652s, an) bleibt beim Ausschalten 20652s und
    verliert nur das Flag."""
    hp = HomeplugAV("eth0")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()
    frames, capture = _capture_by_mme(hp)

    def _capture(sock, frame, *args, **kwargs):
        # _get_param_value liest über _send_recv: simuliere einen Standby-Wert.
        if _mme_type(frame) == _MODULE.MX_GET_PARAM_REQ:
            payload = _mme_payload(frame)
            if _struct.unpack("<H", payload[0:2])[0] == PARAM_POWER_STANDBY:
                # MX_GET_PARAM_CNF-Payload: octets(1) + num(2 LE) + value.
                # 0xD12C = Timeout 0x512C (20652 s, Bit 14 gesetzt) mit
                # gesetztem Flag: Maske 0x7FFF behält 0x512C, 0x3FFF würde
                # 0x112C abschneiden.
                return [(_MODULE.MX_GET_PARAM_CNF, BROADCOM,
                         bytes(23) + b"\x02" + _struct.pack("<H", 1)
                         + _struct.pack("<H", 0xD12C))]
        return capture(sock, frame, *args, **kwargs)

    with _open_patched(hp)[0], _open_patched(hp)[1], _open_patched(hp)[2], \
            patch.object(hp, "_send_recv", side_effect=_capture):
        assert hp.set_power_saving(BROADCOM, False) is True
    set_029 = next(f for f in frames
                   if _mme_type(f) == MX_SET_PARAM_REQ and _param_id(f) == PARAM_POWER_STANDBY)
    val = _struct.unpack("<H", _mme_payload(set_029)[5:7])[0]
    assert val == 0x512C  # Timeout 20652 bleibt, Flag weg


# ── PS-Erfolg bei Set- oder Apply-CNF (OR) ───────────────────────


def test_power_saving_success_with_apply_only():
    """Ein Apply-CNF allein genügt für Power Saving."""
    hp = HomeplugAV("eth0")
    hp._chipset_by_mac = {BROADCOM: "broadcom"}
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()

    # _get_param_value liest zuerst den Standby-Wert (MX_GET_PARAM_REQ).
    # Der 0x0029-Write (resp1) antwortet mit einer fremden mmtype —
    # nicht leer (kein Early-Bail), aber kein CNF, also set_ok == False.
    # Nur der Apply-CNF (resp2) darf den Erfolg tragen.
    def _capture(sock, frame, *args, **kwargs):
        if _mme_type(frame) == _MODULE.MX_GET_PARAM_REQ:
            return [(_MODULE.MX_GET_PARAM_CNF, BROADCOM,
                     b"\x00" + _struct.pack("<H", 2) + _struct.pack("<H", 0x812C))]
        if _mme_type(frame) == MX_SET_PARAM_REQ:
            return [(MX_APPLY_CNF, BROADCOM, b"")]  # kein Set-Param-CNF
        if _mme_type(frame) == MX_APPLY_REQ:
            return [(MX_APPLY_CNF, BROADCOM, b"")]
        return []

    with patch.object(hp, "_send_recv", side_effect=_capture):
        assert hp._set_power_saving_broadcom(BROADCOM, True) is True


# ── QoS-Tabellen-Grenze (178 Bytes reichen nicht) ─────────────


def test_qos_table_with_exactly_last_offset_is_rejected():
    """Eine Tabelle mit 177 Bytes reicht nicht: Offset 177 existiert nicht.
    len <= 177 heißt Ablehnung, der Write darf nicht laufen."""
    hp = HomeplugAV("eth0")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()
    hp._chipset_by_mac = {BROADCOM: "broadcom"}
    send = MagicMock(return_value=[(MX_SET_PARAM_CNF, BROADCOM, b"")])
    with patch.object(hp, "_get_param_value", return_value=bytes(177)), \
            patch.object(hp, "_send_recv", side_effect=send):
        assert hp._set_qos_broadcom(BROADCOM, "gaming") is False
    send.assert_not_called()


def test_qos_table_with_178_bytes_is_accepted():
    """178 Bytes reichen genau: Offset 177 ist der letzte gültige
    Index. Die Grenze ist len <= 177. Erkennt den Fehler (Grenze auf
    +1 versetzt), der eine 178-Byte-Tabelle fälschlich ablehnen würde."""
    hp = HomeplugAV("eth0")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()
    hp._chipset_by_mac = {BROADCOM: "broadcom"}
    sent = []

    def _send(sock, frame, *args, **kwargs):
        sent.append(frame)
        return [(MX_SET_PARAM_CNF, BROADCOM, b"")]

    with patch.object(hp, "_get_param_value", return_value=bytes(178)), \
            patch.object(hp, "_send_recv", side_effect=_send):
        assert hp._set_qos_broadcom(BROADCOM, "gaming") is True
    assert len(sent) == 1
    payload = _mme_payload(sent[0])
    # gaming: letztes CAP-Byte (Offset 177) = 0x78. Payload-Header
    # ParamID(2) + OctetsPerElement(1) + NumElements(2) = 5 Bytes.
    assert payload[5 + 177] == 0x78


# ── QoS letzter CAP-Offset ─────────────────────────────────────────


@pytest.mark.parametrize(
    ("modus", "werte"),
    [
        ("internet", "1818181818181818"),
        ("audio_video", "5818183858587878"),
        ("gaming", "3818183858587878"),
        ("voip", "7818183858587878"),
    ],
)
def test_qos_schreibt_je_modus_genau_die_mitgeschnittenen_bytes(modus, werte):
    """Die acht CAP-Bytes stehen wörtlich hier, nicht aus dem Code gelesen.
    Alle anderen Bytes der Tabelle gehen unverändert zurück."""
    hp = HomeplugAV("eth0")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()
    frames = []

    def _capture(sock, frame, *args, **kwargs):
        frames.append(frame)
        return [(MX_SET_PARAM_CNF, BROADCOM, b"")]

    tabelle = bytes([0xA5]) * 1000
    soll = bytearray(tabelle)
    for stelle, wert in zip((2, 27, 52, 77, 102, 127, 152, 177), bytes.fromhex(werte)):
        soll[stelle] = wert
    with _open_patched(hp)[0], _open_patched(hp)[1], _open_patched(hp)[2], \
            patch.object(hp, "_get_param_value", return_value=tabelle), \
            patch.object(hp, "_send_recv", side_effect=_capture):
        assert hp.set_qos_priority(BROADCOM, modus) is True
    assert len(frames) == 1
    assert _mme_payload(frames[0])[5:5 + 1000] == bytes(soll)


def test_qos_gaming_writes_last_cap_byte_at_offset_177():
    """Das letzte CAP-Byte muss auf Offset 177 liegen, nicht 176."""
    hp = HomeplugAV("eth0")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()
    sent = {}

    def _capture(sock, frame, *args, **kwargs):
        sent["frame"] = frame
        return [(MX_SET_PARAM_CNF, BROADCOM, b"")]

    with _open_patched(hp)[0], _open_patched(hp)[1], _open_patched(hp)[2], \
            patch.object(hp, "_get_param_value", return_value=bytes(1000)), \
            patch.object(hp, "_send_recv", side_effect=_capture):
        assert hp.set_qos_priority(BROADCOM, "gaming") is True
    value = _mme_payload(sent["frame"])[5:]
    assert value[177] == 0x78
    assert value[176] == 0x00  # unverändertes Tabellenbyte


# ── QCA-QoS No-op bei gleichem Wert ───────────────────────────────


def test_qca_qos_noop_when_already_set():
    """Ist der QoS-Wert schon gesetzt, darf kein Write laufen."""
    hp = HomeplugAV("eth0")
    size = _MODULE.QCA_PIB_SIZE
    pib = bytearray(size)
    _struct.pack_into("<H", pib, _MODULE.QCA_QOS_OFFSET, _MODULE.QCA_QOS_VALUES["gaming"])
    write = MagicMock(return_value=True)
    with patch.object(hp, "_pib_size", return_value=size), \
            patch.object(hp, "_qca_read_pib", return_value=bytes(pib)), \
            patch.object(hp, "_qca_write_pib", write), \
            patch.object(hp, "_qca_read_chunk", return_value=b"\x00" * 8):
        assert hp._set_qos_qualcomm(QCA, "gaming") is True
    write.assert_not_called()


# ── QCA-QoS High-Byte ─────────────────────────────────────────────


def test_qca_qos_writes_both_bytes_of_value():
    """QoS 0xFA41 muss als Bytes 0x41, 0xFA geschrieben werden (nicht 0xFA
    maskiert)."""
    hp = HomeplugAV("eth0")
    size = _MODULE.QCA_PIB_SIZE
    pib = bytearray(size)
    captured = {}

    def fake_write(mac, buf):
        captured["pib"] = bytes(buf)
        return True

    with patch.object(hp, "_pib_size", return_value=size), \
            patch.object(hp, "_qca_read_pib", return_value=bytes(pib)), \
            patch.object(hp, "_qca_write_pib", side_effect=fake_write), \
            patch.object(hp, "_qca_read_chunk", return_value=b"\x00" * 8):
        assert hp._set_qos_qualcomm(QCA, "gaming") is True
    assert _struct.unpack_from("<H", captured["pib"], _MODULE.QCA_QOS_OFFSET)[0] == 0xFA41


# ── QCA-Power-Saving-Werte ─────────────────────────────────────────


def test_qca_power_saving_on_writes_captured_values():
    """ON schreibt die erfassten 5 Bytes, OFF schreibt Nullen."""
    for on, expected in ((True, _MODULE.QCA_POWERSAVE_BYTES), (False, {})):
        hp = HomeplugAV("eth0")
        pib = bytearray(_MODULE.QCA_PIB_SIZE)
        captured = {}

        def fake_write(mac, buf):
            captured["pib"] = bytes(buf)
            return True

        with patch.object(hp, "_qca_read_pib", return_value=bytes(pib)), \
                patch.object(hp, "_qca_write_pib", side_effect=fake_write), \
                patch.object(hp, "_qca_read_chunk", return_value=b"\x00" * 8):
            assert hp._set_power_saving_qualcomm(QCA, on) is True
        for off, val in _MODULE.QCA_POWERSAVE_BYTES.items():
            assert captured["pib"][off] == (val if on else 0x00)


# ── set_led setzt Reject zurück ────────────────────────────────────


def test_set_led_clears_previous_rejection():
    """Ein vorher als rejected markiertes Gerät darf nach dem Zurücksetzen
    wieder geschrieben werden."""
    hp = HomeplugAV("eth0")
    hp._chipset_by_mac = {BROADCOM: "broadcom"}
    hp._write_rejected.add(BROADCOM.upper())
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()
    with _open_patched(hp)[0], _open_patched(hp)[1], _open_patched(hp)[2], \
            patch.object(hp, "_set_led_broadcom", return_value=True) as bc:
        assert hp.set_led(BROADCOM, True) is True
    bc.assert_called_once()
    assert BROADCOM.upper() not in hp._write_rejected


# ── QCA-LED alle 10 Offsets ────────────────────────────────────────


def test_qca_led_writes_all_ten_offsets():
    """Alle 10 LED-Bytes müssen geschrieben werden, auch das letzte."""
    hp = HomeplugAV("eth0")
    size = _MODULE.QCA_PIB_SIZE
    pib = bytearray(size)
    for o in _MODULE.QCA_LED_OFFSETS:
        pib[o] = 0x01
    captured = {}

    def fake_write(mac, buf):
        captured["pib"] = bytes(buf)
        return True

    with patch.object(hp, "_qca_read_pib", return_value=bytes(pib)), \
            patch.object(hp, "_qca_write_pib", side_effect=fake_write), \
            patch.object(hp, "_qca_read_chunk", return_value=b"\x00" * 8):
        assert hp._set_led_qualcomm(QCA, True) is True
    assert [captured["pib"][o] for o in _MODULE.QCA_LED_OFFSETS] == [0x00] * 10


# ── LED-Status-Byte und Bit 0x10 ──────────────────────────────


def _mx_get_param_harness(hp, params):
    def _get_param(mac, param_id, timeout=1.5):
        return params.get(param_id)
    return patch.object(hp, "_get_param_value", side_effect=_get_param)


def test_mx_led_state_reads_byte3_bit_0x10_only():
    """LED-Status: Byte 3, Bit 0x10. 0x02 (Bit 0x02) heißt AUS, 0x12 heißt
    AN."""
    hp = HomeplugAV("eth0")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()
    params = {PARAM_LED_OPTIONS: bytes((0x02, 0xA0, 0x01, 0x12))}
    with patch.object(hp, "_open_mx"), patch.object(hp, "_close"), _mx_get_param_harness(hp, params):
        assert hp.query_device_states([BROADCOM])[BROADCOM]["led"] is True
    params = {PARAM_LED_OPTIONS: bytes((0x02, 0xA0, 0x01, 0x02))}
    with patch.object(hp, "_open_mx"), patch.object(hp, "_close"), _mx_get_param_harness(hp, params):
        assert hp.query_device_states([BROADCOM])[BROADCOM]["led"] is False


def test_mx_led_state_needs_four_bytes():
    """Mit nur 3 Bytes ist der Status unbestimmt (None), nicht geraten."""
    hp = HomeplugAV("eth0")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()
    with patch.object(hp, "_open_mx"), patch.object(hp, "_close"), \
            _mx_get_param_harness(hp, {PARAM_LED_OPTIONS: b"\x02\xa0\x01"}):
        assert hp.query_device_states([BROADCOM])[BROADCOM]["led"] is None


# ── Power-Saving-Bit 0x8000 ────────────────────────────────────────


def test_mx_power_saving_reads_bit_0x8000():
    """0x812C heißt Power Saving AN, 0x012C heißt AUS (Bit 0x4000 zählt
    nicht)."""
    hp = HomeplugAV("eth0")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()
    for raw, expected in ((0x812C, True), ((0x012C), False), (0x412C, False)):
        with patch.object(hp, "_open_mx"), patch.object(hp, "_close"), \
                _mx_get_param_harness(hp, {PARAM_POWER_STANDBY: _struct.pack("<H", raw)}):
            assert hp.query_device_states([BROADCOM])[BROADCOM]["power_saving"] is expected


# ── Power-Saving-Wert braucht 2 Bytes ───────────────────────────────


def test_mx_power_saving_needs_two_bytes():
    """Ein 1-Byte-Standby-Wert darf die QoS-Abfrage desselben Adapters
    nicht mitreißen: QoS muss trotzdem gelesen werden. Erkennt den Fehler:
    mit ``>= 1`` wirft ``struct.unpack("<H", 1 Byte)`` und die
    per-Adapter-Exception schluckt den Rest des Durchlaufs."""
    hp = HomeplugAV("eth0")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()
    params = {PARAM_POWER_STANDBY: b"\x2c",
              PARAM_QOS_PRIORITY_MAP: _qos_table(HomeplugAV._QOS_CAP_MAP["gaming"])}
    with patch.object(hp, "_open_mx"), patch.object(hp, "_close"), \
            _mx_get_param_harness(hp, params):
        states = hp.query_device_states([BROADCOM])[BROADCOM]
    assert states["power_saving"] is None
    assert states["qos"] == "gaming"


# ── QoS-Muster-Matching ───────────────────────────────────────


def _qos_table(caps):
    table = bytearray(1000)
    for off, cap in zip(HomeplugAV._QOS_CAP_OFFSETS, caps):
        table[off] = cap
    return bytes(table)


def test_mx_qos_state_matches_exact_pattern_only():
    """Nur ein exaktes CAP-Muster ergibt einen Modus; ein Muster mit einem
    geänderten Byte muss None bleiben."""
    hp = HomeplugAV("eth0")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()
    gaming = HomeplugAV._QOS_CAP_MAP["gaming"]
    with patch.object(hp, "_open_mx"), patch.object(hp, "_close"), \
            _mx_get_param_harness(hp, {PARAM_QOS_PRIORITY_MAP: _qos_table(gaming)}):
        assert hp.query_device_states([BROADCOM])[BROADCOM]["qos"] == "gaming"
    off_pattern = bytes((gaming[0], 0xFF)) + gaming[2:]
    with patch.object(hp, "_open_mx"), patch.object(hp, "_close"), \
            _mx_get_param_harness(hp, {PARAM_QOS_PRIORITY_MAP: _qos_table(off_pattern)}):
        assert hp.query_device_states([BROADCOM])[BROADCOM]["qos"] is None


def test_mx_qos_state_needs_table_longer_than_last_offset():
    """Eine Tabelle mit genau 177 Bytes reicht nicht für Offset 177:
    len > 177 ist erforderlich."""
    hp = HomeplugAV("eth0")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()
    with patch.object(hp, "_open_mx"), patch.object(hp, "_close"), \
            _mx_get_param_harness(hp, {PARAM_QOS_PRIORITY_MAP: bytes(177)}):
        assert hp.query_device_states([BROADCOM])[BROADCOM]["qos"] is None


def test_mx_qos_state_short_table_does_not_break_led_readback():
    """Eine zu kurze QoS-Tabelle darf die bereits gelesenen Zustände
    nicht kippen: mit ``len >= 177`` würde der Fehler bei
    ``qos_table[177]`` einen IndexError werfen, der im ``except``
    geschluckt wird. LED muss trotzdem stehen."""
    hp = HomeplugAV("eth0")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()
    with patch.object(hp, "_open_mx"), patch.object(hp, "_close"), \
            _mx_get_param_harness(hp, {PARAM_LED_OPTIONS: b"\x02\xa0\x01\x12",
                                       PARAM_QOS_PRIORITY_MAP: bytes(177)}):
        state = hp.query_device_states([BROADCOM])[BROADCOM]
    assert state["led"] is True
    assert state["qos"] is None


# ── QCA-LED-Status ─────────────────────────────────────────────


def _qca_pib(size, led_val):
    pib = bytearray(size)
    for o in _MODULE.QCA_LED_OFFSETS:
        pib[o] = led_val
    return bytes(pib)


def test_qca_led_state_uses_first_byte_value():
    """QCA: erste LED-Byte 0x00 heißt AN, 0x01 heißt AUS."""
    hp = HomeplugAV("eth0")
    hp._chipset_by_mac = {QCA: "qualcomm"}
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    for val, expected in ((0x00, True), (0x01, False)):
        with patch.object(hp, "_open_hpav"), patch.object(hp, "_close"), \
                patch.object(hp, "_pib_size", return_value=_MODULE.QCA_PIB_SIZE), \
                patch.object(hp, "_qca_read_pib", return_value=_qca_pib(_MODULE.QCA_PIB_SIZE, val)):
            assert hp.query_device_states([QCA])[QCA]["led"] is expected


def test_qca_led_state_mixed_table_is_unknown():
    """Eine Tabelle mit einem 0x42-Byte ist unbestimmt (None)."""
    hp = HomeplugAV("eth0")
    hp._chipset_by_mac = {QCA: "qualcomm"}
    hp._sock_hpav = MagicMock()
    hp._sock_hpav = MagicMock()
    pib = bytearray(_MODULE.QCA_PIB_SIZE)
    for o in _MODULE.QCA_LED_OFFSETS:
        pib[o] = 0x00
    pib[_MODULE.QCA_LED_OFFSETS[3]] = 0x42
    with patch.object(hp, "_open_hpav"), patch.object(hp, "_close"), \
            patch.object(hp, "_pib_size", return_value=_MODULE.QCA_PIB_SIZE), \
            patch.object(hp, "_qca_read_pib", return_value=bytes(pib)):
        assert hp.query_device_states([QCA])[QCA]["led"] is None


# ── AVM-Pfad nur für FRITZ-Geräte ─────────────────────────────────


def test_qca_power_saving_state_reads_probe_byte():
    """Probe-Byte 0x21EA == 0x01 heißt Power Saving AN, sonst AUS.
    Erkennt den Fehler (Probe-Offset um 1 verschoben). Die Offsets stehen
    hier bewusst als Literale — über die Konstante würde der Test einen
    verschobenen Probe-Offset selbst mitverschieben und grün bleiben."""
    hp = HomeplugAV("eth0")
    hp._chipset_by_mac = {QCA: "qualcomm"}
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    for probe_val, expected in ((0x01, True), (0x00, False), (0xFF, False)):
        pib = bytearray(_MODULE.QCA_PIB_SIZE)
        pib[0x21EA] = probe_val
        pib[0x21EB] = 0x01  # Nachbar-Byte muss ignoriert werden
        with patch.object(hp, "_open_hpav"), patch.object(hp, "_close"), \
                patch.object(hp, "_pib_size", return_value=_MODULE.QCA_PIB_SIZE), \
                patch.object(hp, "_qca_read_pib", return_value=bytes(pib)):
            assert hp.query_device_states([QCA])[QCA]["power_saving"] is expected


def test_qca_qos_state_reads_value_at_qos_offset():
    """QoS-Wert 0xFA41 an Offset 0x0ADC heißt "gaming", 0xFA42 heißt
    "audio_video"; ein unbekannter Wert bleibt None."""
    hp = HomeplugAV("eth0")
    hp._chipset_by_mac = {QCA: "qualcomm"}
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    for value, expected in ((0xFA41, "gaming"), (0xFA42, "audio_video"),
                            (0x1234, None)):
        pib = bytearray(_MODULE.QCA_PIB_SIZE)
        _struct.pack_into("<H", pib, _MODULE.QCA_QOS_OFFSET, value)
        with patch.object(hp, "_open_hpav"), patch.object(hp, "_close"), \
                patch.object(hp, "_pib_size", return_value=_MODULE.QCA_PIB_SIZE), \
                patch.object(hp, "_qca_read_pib", return_value=bytes(pib)):
            assert hp.query_device_states([QCA])[QCA]["qos"] == expected


def test_qca_led_rejects_oversized_pib():
    """Ein zu großer PIB (exakt +1 Byte) wird nicht geschrieben.
    Erkennt den Fehler: mit ``<`` statt ``!=`` würde der Oversize-PIB
    durchreichen und einen falschen Schreibbefehl erzeugen."""
    hp = HomeplugAV("eth0")
    # Literale Größe: über die Konstante QCA_PIB_SIZE würde ein um 1
    # verschobener Wert den Test selbst mitverschieben.
    pib = bytearray(0x2370 + 1)
    for o in _MODULE.QCA_LED_OFFSETS:
        pib[o] = 0x01
    with patch.object(hp, "_qca_read_pib", return_value=bytes(pib)), \
            patch.object(hp, "_qca_write_pib") as write:
        assert hp._set_led_qualcomm(QCA, True) is False
    write.assert_not_called()


def test_qca_led_accepts_exact_real_pib_size():
    """Ein PIB der echten Größe 0x2370 wird geschrieben. Erkennt den Fehler:
    eine um 1 vergrößerte QCA_PIB_SIZE-Konstante würde diesen PIB als
    falsch groß ablehnen."""
    hp = HomeplugAV("eth0")
    pib = bytearray(0x2370)
    for o in _MODULE.QCA_LED_OFFSETS:
        pib[o] = 0x01
    write = MagicMock(return_value=True)
    with patch.object(hp, "_qca_read_pib", return_value=bytes(pib)), \
            patch.object(hp, "_qca_write_pib", write), \
            patch.object(hp, "_qca_read_chunk", return_value=b"\x00" * 8):
        assert hp._set_led_qualcomm(QCA, True) is True
    write.assert_called_once()


def test_non_fritz_with_avm_size_uses_generic_qca_state():
    """Ein nicht-AVM-Gerät mit AVM-PIB-Größe darf nicht über die
    FRITZ-Offsets gelesen werden."""
    hp = HomeplugAV("eth0")
    hp._chipset_by_mac = {QCA: "qualcomm"}
    hp._sock_hpav = MagicMock()
    pib = bytearray(AVM_PIB_SIZE)
    for o in _MODULE.QCA_LED_OFFSETS:
        pib[o] = 0x01
    pib[FRITZ_LED_OFFSETS[0]] = FRITZ_LED_OFF
    pib[_MODULE.QCA_POWERSAVE_PROBE] = 0x01
    with patch.object(hp, "_open_hpav"), patch.object(hp, "_close"), \
            patch.object(hp, "_pib_size", return_value=AVM_PIB_SIZE), \
            patch.object(hp, "_qca_read_pib", return_value=bytes(pib)):
        states = hp.query_device_states([QCA])
    assert states[QCA]["led"] is False
    assert states[QCA]["power_saving"] is True


# ── FRITZ-LED-Status ───────────────────────────────────────────────


def test_fritz_led_state_first_byte():
    """FRITZ: erstes LED-Byte 0x00 heißt AN, 0x01 heißt AUS."""
    hp = HomeplugAV("eth0")
    hp._chipset_by_mac = {"5C:49:79:E6:B2:D0": "qualcomm"}
    hp._sock_hpav = MagicMock()
    mac = "5C:49:79:E6:B2:D0"
    for val, expected in ((FRITZ_LED_ON, True), (FRITZ_LED_OFF, False)):
        pib = bytearray(AVM_PIB_SIZE)
        for o in FRITZ_LED_OFFSETS:
            pib[o] = val
        with patch.object(hp, "_open_hpav"), patch.object(hp, "_close"), \
                patch.object(hp, "_pib_size", return_value=AVM_PIB_SIZE), \
                patch.object(hp, "_qca_read_pib", return_value=bytes(pib)):
            assert hp.query_device_states([mac])[mac]["led"] is expected


# ── FRITZ-Offsets und PIB-Größe ───────────────────────────────


def test_fritz_led_write_uses_all_avm_offsets_and_full_size():
    """FRITZ-LED: alle 7 AVM-Offsets, voller 9796-Byte-PIB, ON = 0x00."""
    hp = HomeplugAV("eth0")
    pib = bytearray(AVM_PIB_SIZE)
    for o in FRITZ_LED_OFFSETS:
        pib[o] = FRITZ_LED_OFF
    captured = {}
    with patch.object(hp, "_qca_read_pib", return_value=bytes(pib)) as read, \
            patch.object(hp, "_qca_write_pib",
                         side_effect=lambda mac, buf, **kw: captured.update(pib=bytes(buf)) or True):
        assert hp._set_led_fritz("5C:49:79:E6:B2:D0", True) is True
    assert read.call_args.kwargs.get("size") == AVM_PIB_SIZE or read.call_args.args[1:] == (AVM_PIB_SIZE,)
    assert len(captured["pib"]) == AVM_PIB_SIZE
    assert [captured["pib"][o] for o in FRITZ_LED_OFFSETS] == [FRITZ_LED_ON] * 7
    # kein Byte außerhalb der LED-Offsets und der Prüfsummenfelder geändert
    changed = {i for i in range(AVM_PIB_SIZE) if captured["pib"][i] != pib[i]}
    assert changed <= set(FRITZ_LED_OFFSETS) | {c + (FRITZ_LED_OFFSETS[0] & 3) for c in _MODULE.QCA_CKSUM_OFFSETS}


# ── is_fritz / is_avm_device mit einem Marker genügt ───────────


def test_fritz_detection_one_marker_is_enough():
    """Ein einzelner Marker ('FRITZ' oder 'AVM') genügt."""
    hp = HomeplugAV("eth0")
    assert hp.is_fritz("00:11:22:33:44:55", firmware="FRITZ!Powerline 510E") is True
    assert hp.is_fritz("00:11:22:33:44:55", firmware="AVM Custom 1.5") is True
    assert hp.is_fritz("00:11:22:33:44:55", firmware="TL-PA7017") is False
    from custom_components.powerline.homeplug.fritz import is_avm_device
    assert is_avm_device("00:11:22:33:44:55", {"model": "FRITZ!Powerline 510E"}) is True
    assert is_avm_device("00:11:22:33:44:55", {"firmware_ver": "AVM 1.0"}) is True


# ── 1220E led_state ────────────────────────────────────────────────


def _image1220(on=True):
    data = bytearray(22344)
    data[0x200:0x200 + 23] = b"PIB-QCA7500-3.1.0.0000-"
    data[0x3CC:0x3D2] = bytes.fromhex("f0b014000001")
    data[0x3E4:0x3E4 + 19] = b"AVM Powerline 1220E"
    data[0x434:0x434 + 21] = b"FRITZ!Powerline 1220E"
    for i in fritz1220.LED_OFFSETS:
        data[i] = int(not on)
    for start, end in [(0, 0x360), (0x360, 22344)]:
        data[start:start + 4] = bytes.fromhex("01000100")
        _struct.pack_into("<I", data, start + 8, start + 96)
        _struct.pack_into("<I", data, start + 16, end - start - 96)
        _struct.pack_into("<I", data, start + 28, 0x360 if start == 0 else 0xFFFFFFFF)
        data[start + 20:start + 24] = qca_pib_checksum(data[start + 96:end])
        data[start + 92:start + 96] = qca_pib_checksum(data[start:start + 92])
    return bytes(data)


def test_1220e_led_state_true_for_all_zero_table():
    """Alle 7 LED-Bytes 0x00 heißt AN (True), alle 0x01 heißt AUS."""
    mac = "F0:B0:14:00:00:01"
    assert fritz1220.led_state(_image1220(True), mac) is True
    assert fritz1220.led_state(_image1220(False), mac) is False


# ── 1220E set_led schreibt int(not on) ─────────────────────────────


def test_1220e_set_led_on_writes_zero_bytes(monkeypatch):
    """set_led(..., True) muss alle LED-Bytes auf 0x00 bringen.
    Erkennt den Fehler (über das echte _read/_write mit Mock-Transport)."""
    from unittest.mock import Mock
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._open_hpav = hp._open_mx = Mock()
    hp._open_socket = hp._qca_write_pib = Mock(side_effect=AssertionError)
    monkeypatch.setattr(fritz1220.secrets, "token_bytes", lambda n: bytes.fromhex("11223344"))
    before = _image1220(False)
    written = bytearray()

    def respond(sock, frame, timeout, expected_src, stop_on, record, **_kwargs):
        request = frame[20:]
        op = request[5]
        if op == 0:
            length, offset = _struct.unpack_from("<HI", request, 17)
            chunk = before[offset:offset + length]
            body = bytes(4) + request[13:17] + _struct.pack("<HI", len(chunk), offset) + chunk
        elif op == 16:
            body = request[9:18] + bytes(4)
        elif op == 17:
            length, offset = _struct.unpack_from("<HI", request, 22)
            written.extend(request[28:])
            body = request[9:28]
        else:
            body = request[9:21] + b"\x01" + bytes(4)
        cnf = hp._src_mac + bytes.fromhex("f0b014000001") + bytes.fromhex("88e100b1a000b052")
        cnf += bytes(8) + _struct.pack("<BHH", 1, op, len(body) + 4) + body
        return [(0xA0B1, "F0:B0:14:00:00:01", cnf)]

    hp._send_recv = Mock(side_effect=respond)
    assert hp.set_led("F0:B0:14:00:00:01", True) is True
    assert bytes(written) == _image1220(True)


def test_hfid_text_filters_non_printable():
    """Nur druckbare ASCII-Zeichen bleiben im HFID."""
    from custom_components.powerline.homeplug.discovery import _hfid_text
    assert _hfid_text(bytes((0x00, 0x41, 0x7E, 0x7F, 0x80, 0x20, 0x42))) == "A~ B"
    assert _hfid_text(b"TL-PA7017\x00") == "TL-PA7017"


def test_budget_left_deadline():
    """Das Budget ist abgelaufen, wenn die Zeit erreicht ist."""
    import time as _time
    assert HomeplugAV._budget_left(None) is True
    assert HomeplugAV._budget_left(_time.monotonic() + 60) is True
    assert HomeplugAV._budget_left(_time.monotonic() - 60) is False


def test_qca_two_adapter_symmetric_mirror():
    """Zwei QCA-Adapter: fehlende Richtung wird vom Gegenstück gespiegelt.
    Erkennt den Fehler (nur bei 3) und (TX/RX vertauscht)."""
    hp = HomeplugAV("eth0")
    hp._chipset_by_mac = {"AA:AA:AA:AA:AA:AA": "qualcomm",
                          "BB:BB:BB:BB:BB:BB": "qualcomm"}
    hp._src_mac = bytes(6)
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    # VS_NW_INFO gibt nur A->B her: A: tx=100, rx=0
    def _send_recv(sock, frame, timeout, expected_src=None, stop_on=None, **kw):
        if expected_src == "AA:AA:AA:AA:AA:AA":
            return [(0xA039, "AA:AA:AA:AA:AA:AA", b"\x00" * 40)]
        return []
    hp._send_recv = _send_recv
    with patch("custom_components.powerline.homeplug.discovery.parse_qca_nw_info_cnf",
               return_value=(100, 0)), \
         patch("custom_components.powerline.homeplug.discovery.parse_qca_nw_info_stations",
               return_value={}), \
         patch("custom_components.powerline.homeplug.discovery.parse_qca_nw_info_cco",
               return_value=None):
        devices = {"AA:AA:AA:AA:AA:AA": {"mac": "AA:AA:AA:AA:AA:AA", "tx_rate": 0, "rx_rate": 0},
                   "BB:BB:BB:BB:BB:BB": {"mac": "BB:BB:BB:BB:BB:BB", "tx_rate": 0, "rx_rate": 0}}
        assert hp._fetch_rates(devices) is True
    # Nur A antwortet: A meldet tx=100, rx=0. Der Spiegel übernimmt die
    # komplementäre Richtung von B (tx=0 -> rx=100), aber A bekommt keine
    # Erfindung: rx bleibt 0.
    assert devices["AA:AA:AA:AA:AA:AA"] == {"mac": "AA:AA:AA:AA:AA:AA", "tx_rate": 100, "rx_rate": 0}
    assert devices["BB:BB:BB:BB:BB:BB"] == {"mac": "BB:BB:BB:BB:BB:BB", "tx_rate": 0, "rx_rate": 100}


def test_nw_stats_unicast_ignores_zero_rates():
    """Eine NW_STATS-Station mit tx=0, rx>0 wird trotzdem übernommen.
    Erkennt den Fehler (``and`` statt ``or``). Nur Unicast antwortet, damit
    der Broadcast-Fallback den Fehler nicht verdeckt."""
    hp = HomeplugAV("eth0")
    hp._chipset_by_mac = {}
    hp._src_mac = bytes(6)
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()

    def _send_recv(sock, frame, *args, **kwargs):
        is_nw_stats = _struct.unpack("<H", frame[ETH_HDR + 1:ETH_HDR + 3])[0] == 0xA02C
        is_unicast = frame[:6] != b"\xff\xff\xff\xff\xff\xff"
        if is_nw_stats and is_unicast:
            return [(0xA02D, "AA:AA:AA:AA:AA:AA", b"\x00" * 40)]
        return []

    hp._send_recv = _send_recv
    hp._listen = MagicMock(return_value=[])
    with patch("custom_components.powerline.homeplug.discovery.parse_mx_nw_stats_cnf",
               return_value=[{"mac": "BB:BB:BB:BB:BB:BB", "tx_rate": 0, "rx_rate": 250}]):
        devices = {"AA:AA:AA:AA:AA:AA": hp._new_dev("AA:AA:AA:AA:AA:AA")}
        assert hp._fetch_rates(devices) is True
    assert devices["BB:BB:BB:BB:BB:BB"]["tx_rate"] == 0
    assert devices["BB:BB:BB:BB:BB:BB"]["rx_rate"] == 250
    assert devices["AA:AA:AA:AA:AA:AA"]["rx_rate"] == 250


def test_status_ind_record_boundaries():
    """STATION_INFO: MAC am Ende mit genau 4 Rate-Bytes wird gelesen.
    Erkennt den Fehler (``<`` statt ``<=``)."""
    hp = HomeplugAV("eth0")
    mac = "AA:BB:CC:DD:EE:FF"
    payload = bytes.fromhex("aabbccdd") + bytes.fromhex("aabbccddeeff") + _struct.pack("<HH", 100, 200)
    data = bytes(23) + payload  # ETH_HDR(14) + MX_MME_HDR(9) = 23
    devices = {mac: {"tx_rate": 0, "rx_rate": 0}}
    assert hp._parse_station_rates(data, mac, devices) is True
    assert devices[mac]["tx_rate"] == 100 and devices[mac]["rx_rate"] == 200


def test_status_ind_rate_bounds():
    """STATION_INFO: Rate 1 ist unplausibel (keine Annahme), Rate 2 ist
    gültig; eine unplausible Richtung verwirft die Station. Erkennt den Fehler (``or``) und (``<=``)."""
    hp = HomeplugAV("eth0")
    mac = "AA:BB:CC:DD:EE:FF"
    mac_bytes = bytes.fromhex("aabbccddeeff")

    def run(tx, rx):
        devices = {mac: {"tx_rate": 0, "rx_rate": 0}}
        payload = mac_bytes + _struct.pack("<HH", tx, rx)
        assert hp._parse_station_rates(bytes(23) + payload, mac, devices) is False
        return devices
    assert run(1, 100)[mac]["tx_rate"] == 0
    assert run(100, 1)[mac]["rx_rate"] == 0
    devices = {mac: {"tx_rate": 0, "rx_rate": 0}}
    payload = mac_bytes + _struct.pack("<HH", 2, 2)
    assert hp._parse_station_rates(bytes(23) + payload, mac, devices) is True
    assert devices[mac]["tx_rate"] == 2 and devices[mac]["rx_rate"] == 2


def test_fetch_rates_budget_exhausted_skips_broadcast():
    """Mit abgelaufenem Budget läuft die Broadcast-NW_STATS-Phase nicht.
    Erkennt den Fehler (Budget-Gate invertiert). Die passive 0x6046-Phase
    wird absichtlich auch ohne Budget versucht, also leere Antwort."""
    import time as _time
    hp = HomeplugAV("eth0")
    hp._chipset_by_mac = {}
    hp._src_mac = bytes(6)
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    frames = []

    def _send_recv(sock, frame, *args, **kwargs):
        frames.append(frame)
        return []

    hp._send_recv = _send_recv
    hp._listen = MagicMock(return_value=[])
    devices = {"AA:AA:AA:AA:AA:AA": hp._new_dev("AA:AA:AA:AA:AA:AA")}
    deadline = _time.monotonic() - 60
    assert hp._fetch_rates(devices, deadline=deadline) is False
    # Kein Broadcast-Rahmen an die Broadcast-MAC gedreht.
    assert all(f[:6] != b"\xff\xff\xff\xff\xff\xff" for f in frames)


def test_fetch_rates_passive_status_ind_fills_rates():
    """Die passive Phase liest 0x6046-Raten in die Geräte. Erkennt den Fehler (passiver MMTYPE invertiert)."""
    hp = HomeplugAV("eth0")
    hp._chipset_by_mac = {}
    hp._src_mac = bytes(6)
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    hp._send_recv = lambda *a, **k: []
    hp._listen = MagicMock(
        return_value=[(0x6046, "AA:AA:AA:AA:AA:AA", b"\x00" * 30)])
    with patch("custom_components.powerline.homeplug.discovery.parse_mx_status_ind",
               return_value={"mac": "AA:AA:AA:AA:AA:AA",
                             "tx_rate": 322, "rx_rate": 274}):
        devices = {"AA:AA:AA:AA:AA:AA": hp._new_dev("AA:AA:AA:AA:AA:AA")}
        assert hp._fetch_rates(devices) is True
    assert devices["AA:AA:AA:AA:AA:AA"]["tx_rate"] == 322
    assert devices["AA:AA:AA:AA:AA:AA"]["rx_rate"] == 274


def test_mirror_link_rate_fills_responder_but_never_overwrites():
    """Die Linkrate gehört auf den Responder, aber nur wenn er noch keine
    eigene hat."""
    devices = {
        "AA:AA:AA:AA:AA:AA": {"mac": "AA:AA:AA:AA:AA:AA", "tx_rate": 0, "rx_rate": 0},
        "BB:BB:BB:BB:BB:BB": {"mac": "BB:BB:BB:BB:BB:BB", "tx_rate": 422, "rx_rate": 274},
    }
    HomeplugAV._mirror_link_rate(devices, "AA:AA:AA:AA:AA:AA", "BB:BB:BB:BB:BB:BB", 422, 274)
    assert devices["AA:AA:AA:AA:AA:AA"]["tx_rate"] == 422
    assert devices["AA:AA:AA:AA:AA:AA"]["rx_rate"] == 274
    # vorhandene eigene Rate bleibt
    HomeplugAV._mirror_link_rate(devices, "BB:BB:BB:BB:BB:BB", "AA:AA:AA:AA:AA:AA", 999, 999)
    assert devices["BB:BB:BB:BB:BB:BB"]["tx_rate"] == 422
    # Selbst-Link wird ignoriert
    HomeplugAV._mirror_link_rate(devices, "AA:AA:AA:AA:AA:AA", "AA:AA:AA:AA:AA:AA", 1, 1)
    assert devices["AA:AA:AA:AA:AA:AA"]["tx_rate"] == 422


# ── _note_link ─────────────────────────────────────────────────────


def test_note_link_ignores_self_and_zero_rates():
    """_note_link speichert nur echte, gerichtete Links mit Rate > 0."""
    hp = HomeplugAV("eth0")
    hp._note_link("AA", "AA", 100, 100)
    assert hp.plc_links == {}
    hp._note_link("AA", "BB", 0, 0)
    assert hp.plc_links == {}
    hp._note_link("AA", "BB", 0, 50)
    assert hp.plc_links == {("AA", "BB"): {"tx_rate": 0, "rx_rate": 50}}


# ── _fetch_network_roles ignoriert Nachbar-Netze ───────────────────


def test_network_role_ignores_neighbour_network(monkeypatch):
    """Ein Netz mit status != 0 ist kein eigenes Netz; der CCo kommt nur
    aus dem eigenen Netz."""
    hp = HomeplugAV("eth0")
    own, other = "02:50:4C:00:00:01", "02:50:4C:00:00:09"
    frame = (bytes(20) + bytes(6) + bytes.fromhex("88e100a029") + bytes(8)
             + _struct.pack("<BHH", 2, 0xA029, 0) + b"\x02" + bytes.fromhex("02504c000009")
             + bytes.fromhex("02504c000001") + bytes.fromhex("02504c000003") + bytes(6))
    # Fallback: das echte Test-Fixture-Format ist in test_homeplug_parsing
    # definiert; hier nur prüfen, dass status!=0 übersprungen wird, indem
    # parse_mx_nw_info_cnf gepatcht wird.
    networks = [{"status": 1, "cco_mac": "02:50:4C:00:00:09"},
                {"status": 0, "cco_mac": "02:50:4C:00:00:03"}]
    monkeypatch.setattr(
        "custom_components.powerline.homeplug.discovery.parse_mx_nw_info_cnf",
        lambda data: {"networks": networks, "stations": []})
    monkeypatch.setattr(hp, "_send_recv", lambda *a, **k: [(0xA029, own, frame)])
    devices = {own: {"mac": own}}
    hp._fetch_network_roles(devices)
    assert devices[own]["cco_mac"] == "02:50:4C:00:00:03"


# ── _annotate_capabilities ─────────────────────────────────────────


def test_annotate_capabilities_chipset_fallback():
    """Unbekanntes Gerät bekommt das globale Chipset, bekanntes das eigene."""
    hp = HomeplugAV("eth0")
    hp._chipset = "qualcomm"
    hp._chipset_by_mac = {"AA:AA:AA:AA:AA:AA": "broadcom"}
    devices = {"AA:AA:AA:AA:AA:AA": {"tx_rate": 0, "rx_rate": 0},
               "BB:BB:BB:BB:BB:BB": {"tx_rate": 0, "rx_rate": 0}}
    hp._annotate_capabilities(devices)
    assert devices["AA:AA:AA:AA:AA:AA"]["chipset"] == "broadcom"
    assert devices["BB:BB:BB:BB:BB:BB"]["chipset"] == "qualcomm"
    assert devices["AA:AA:AA:AA:AA:AA"]["capabilities"]["supports_vendor_mx"] is True
    assert devices["BB:BB:BB:BB:BB:BB"]["capabilities"]["supports_vendor_mx"] is True  # unknown


# ── QCA-QoS-Werte ──────────────────────────────────────────────────


def test_qca_qos_values_are_distinct_per_mode():
    """gaming (0xFA41) und audio_video (0xFA42) sind verschiedene Werte;
    verwechseln würde falsche Raten setzen."""
    assert _MODULE.QCA_QOS_VALUES["gaming"] == 0xFA41
    assert _MODULE.QCA_QOS_VALUES["audio_video"] == 0xFA42
    assert _MODULE.QCA_QOS_VALUES["voip"] == 0xFA43
    assert _MODULE.QCA_QOS_VALUES["internet"] == 0x0000


# ── INT-LED-Frame ──────────────────────────────────────────────────


def test_int_led_frame_matches_capture_bytes():
    """INT-LED-ON-Frame enthält das erfasste 7-Record-Layout, beginnend
    mit der Count-Byte 0x07. Erkennt den Fehler (Byte 0x52 -> 0x32 im
    3. Record)."""
    frame = _MODULE.build_qca_vs0_frame(bytes(6), bytes(6),
                                         _MODULE.VS_SET_LED_BEHAVIOR,
                                         _MODULE.INT_LED_BEHAVIOR[True])
    # build_qca_vs0_frame: 14-Byte-Ethernet-Header + 1 Byte MMV + 2 Byte
    # MMTYPE + 3 Byte OUI, dann der Payload.
    payload = frame[ETH_HDR + 1 + 2 + 3:]
    assert payload[0] == 7  # 7 GPIO-Records
    assert bytes.fromhex("02053250") in payload
    assert bytes.fromhex("04000000") in payload
    assert _MODULE.INT_LED_BEHAVIOR[False][:4] == bytes.fromhex("0700ff00")


# ── set_power_saving / set_qos_priority routen nach Chipset ────


def test_power_saving_routes_to_qualcomm_path_for_qualcomm_adapter():
    """Ein als qualcomm markiertes Adapter muss den QCA-PIB-Weg nehmen,
    nicht den Broadcom-Weg."""
    hp = HomeplugAV("offline")
    hp._mark_chipset(QCA, "qualcomm")
    with _open_patched(hp)[0], _open_patched(hp)[1], _open_patched(hp)[2], \
            patch.object(hp, "_set_power_saving_qualcomm", return_value=True) as qca, \
            patch.object(hp, "_set_power_saving_broadcom", return_value=False) as bc:
        assert hp.set_power_saving(QCA, True) is True
    qca.assert_called_once_with(QCA, True)
    bc.assert_not_called()


def test_qos_routes_to_qualcomm_path_for_qualcomm_adapter():
    """Ein als qualcomm markiertes Adapter muss den QCA-QoS-Weg nehmen,
    nicht den Broadcom-Weg."""
    hp = HomeplugAV("offline")
    hp._mark_chipset(QCA, "qualcomm")
    with _open_patched(hp)[0], _open_patched(hp)[1], _open_patched(hp)[2], \
            patch.object(hp, "_set_qos_qualcomm", return_value=True) as qca, \
            patch.object(hp, "_set_qos_broadcom", return_value=False) as bc:
        assert hp.set_qos_priority(QCA, "gaming") is True
    qca.assert_called_once_with(QCA, "gaming")
    bc.assert_not_called()


def test_qca_power_saving_on_writes_literal_capture_bytes():
    """Power-Saving-ON muss die erfassten Byte-Werte an den echten
    Offsets schreiben: 0x2141=0x08, 0x2142=0x96, 0x21EA=0x01, 0x2264=0x01,
    0x2273=0x02."""
    hp = HomeplugAV("offline")
    pib = bytearray(0x2370)
    written = []

    def fake_read(mac, **kwargs):
        return bytes(pib)

    with patch.object(hp, "_qca_read_pib", side_effect=fake_read), \
            patch.object(hp, "_qca_write_pib",
                         side_effect=lambda mac, data: written.append(data) or True), \
            patch.object(hp, "_qca_read_chunk", return_value=None), \
            patch("custom_components.powerline.homeplug.control.time.sleep"):
        assert hp._set_power_saving_qualcomm(QCA, True) is True
    assert written[0][0x2141] == 0x08
    assert written[0][0x2142] == 0x96
    assert written[0][0x21EA] == 0x01
    assert written[0][0x2264] == 0x01
    assert written[0][0x2273] == 0x02


def test_fritz_power_saving_and_qos_are_rejected_without_any_write():
    """Ein FRITZ-Adapter (OUI 5C:49:79) darf weder power_saving noch QoS
    schreiben — beide müssen False zurückgeben, ohne die Subpfade zu
    berühren."""
    for method, args, subpaths in (
        ("set_power_saving", (True,), ("_set_power_saving_qualcomm",
                                        "_set_power_saving_broadcom")),
        ("set_qos_priority", ("gaming",), ("_set_qos_qualcomm",
                                           "_set_qos_broadcom")),
    ):
        hp = HomeplugAV("offline")
        from contextlib import ExitStack
        with ExitStack() as stack:
            stack.enter_context(_open_patched(hp)[0])
            stack.enter_context(_open_patched(hp)[1])
            stack.enter_context(_open_patched(hp)[2])
            mocks = [stack.enter_context(
                patch.object(hp, name, return_value=True)) for name in subpaths]
            assert getattr(hp, method)("5C:49:79:00:00:01", *args) is False
        for m in mocks:
            m.assert_not_called()


def test_unknown_adapter_falls_back_to_qualcomm_led_after_broadcom_fails():
    """Unbekannte Adapter: erst Broadcom, wenn das scheitert, muss der
    QCA-PIB-Weg versucht werden."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    with _open_patched(hp)[0], _open_patched(hp)[1], _open_patched(hp)[2], \
            patch.object(hp, "_set_led_broadcom", return_value=False), \
            patch.object(hp, "is_av1300", return_value=False), \
            patch.object(hp, "_set_led_qualcomm", return_value=True) as qca, \
            patch.object(hp, "_set_led_int6x00", return_value=False):
        assert hp.set_led(QCA, True) is True
    qca.assert_called_once_with(QCA, True)


def test_recent_success_within_30_seconds_uses_patient_retry():
    """Letzter Broadcom-Erfolg vor 10 s: das 30-s-Fenster muss das
    geduldige Retry (4 Versuche, 0.5/1.5/3.5 s) auslösen, nicht nur ein
    Fenster von 5 s."""
    import time
    hp = HomeplugAV("offline")
    hp._mark_chipset(BROADCOM, "broadcom")
    hp._led_last_success[BROADCOM] = time.monotonic() - 10.0
    with _open_patched(hp)[0], _open_patched(hp)[1], _open_patched(hp)[2], \
            patch.object(hp, "_set_led_broadcom",
                         side_effect=[False, False, False, True]) as broadcom, \
            patch("custom_components.powerline.homeplug.control.time.sleep") as sleep:
        assert hp.set_led(BROADCOM, False) is True
    assert broadcom.call_count == 4
    assert [call.args[0] for call in sleep.call_args_list] == [0.5, 1.5, 3.5]


def test_qos_refusal_marks_rejected_and_skips_qualcomm_fallback():
    """Ein 0xA069 auf den Broadcom-QoS-Schreibversuch muss den Adapter als
    abgelehnt markieren und den QCA-Fallback verhindern — selbst wenn der
    QCA-Weg erfolgreich wäre."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()

    def _reply(sock, frame, *args, **kwargs):
        if _mme_type(frame) == _MODULE.MX_GET_PARAM_REQ:
            return [(_MODULE.MX_GET_PARAM_CNF, BROADCOM,
                     bytes(23) + b"\x01" + _struct.pack("<H", 200) + bytes(200))]
        if _mme_type(frame) == MX_SET_PARAM_REQ:
            return [(0xA069, BROADCOM, bytes(23))]
        return []

    with _open_patched(hp)[0], _open_patched(hp)[1], _open_patched(hp)[2], \
            patch.object(hp, "_send_recv", side_effect=_reply), \
            patch.object(hp, "_set_qos_qualcomm", return_value=True) as qca:
        assert hp.set_qos_priority(BROADCOM, "gaming") is False
    assert BROADCOM in hp._write_rejected
    qca.assert_not_called()


# ── echte Literalwerte in gesendeten Frames ────────────────


def test_qca_read_pib_uses_real_1400_byte_chunks():
    """Der Chunk-Schritt und der angeforderte Chunk muss 1400 Bytes
    (0x0578) sein — nicht der Wert einer Konstante, die mitmutiert."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    calls = []

    def fake_chunk(dst, mac, offset, clen):
        calls.append((offset, clen))
        return bytes(clen)

    with patch.object(hp, "_qca_read_chunk", side_effect=fake_chunk):
        pib = hp._qca_read_pib(QCA)
    assert pib is not None and len(pib) == 0x2370
    assert calls[0] == (0, 1400)
    assert all(clen == 1400 for _, clen in calls[:-1])
    assert calls[-1][1] == 0x2370 - (len(calls) - 1) * 1400


def _frame_param_ids(frames):
    return [_param_id(f) for f in frames
            if _mme_type(f) == MX_SET_PARAM_REQ]


def test_led_write_uses_real_param_ids_0x0095_and_0x003f():
    """LED-Schreibsequenz muss Param-IDs 0x0095 (AUX) und 0x003F (Options)
    im Frame tragen."""
    hp = HomeplugAV("offline")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()
    frames, capture = _capture_by_mme(hp)
    with _open_patched(hp)[0], _open_patched(hp)[1], _open_patched(hp)[2], \
            patch.object(hp, "_send_recv", side_effect=capture):
        assert hp.set_led(BROADCOM, True) is True
    assert _frame_param_ids(frames) == [0x0095, 0x003F]


def test_power_saving_write_uses_real_param_ids_0x0029_and_0x0074():
    """Power-Saving-Schreibsequenz muss Param-IDs 0x0029 (Standby) und,
    bei OFF, 0x0074 (Aux) im Frame tragen."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()

    def reply(sock, frame, *args, **kwargs):
        if _mme_type(frame) == _MODULE.MX_GET_PARAM_REQ:
            return [(_MODULE.MX_GET_PARAM_CNF, BROADCOM,
                     bytes(23) + b"\x02" + _struct.pack("<H", 1)
                     + _struct.pack("<H", 0x812C))]
        if _mme_type(frame) == MX_SET_PARAM_REQ:
            return [(MX_SET_PARAM_CNF, BROADCOM, b"")]
        if _mme_type(frame) == MX_APPLY_REQ:
            return [(MX_APPLY_CNF, BROADCOM, b"")]
        return []

    frames = []

    def capture(sock, frame, *args, **kwargs):
        frames.append(frame)
        return reply(sock, frame, *args, **kwargs)

    with _open_patched(hp)[0], _open_patched(hp)[1], _open_patched(hp)[2], \
            patch.object(hp, "_send_recv", side_effect=capture):
        assert hp.set_power_saving(BROADCOM, False) is True
    assert _frame_param_ids(frames) == [0x0029, 0x0074]


def test_mx_get_param_value_returns_first_valid_cnf_value():
    """_get_param_value muss den Wert aus einer echten Get-Parameter-CNF
    zurückgeben (nicht bei einer leeren Antwort) und eine vorhergehende
    fremde MME überspringen."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_mx = MagicMock()
    cnf = (bytes.fromhex("b01921f5dba7") + bytes.fromhex("020000000001")
           + bytes.fromhex("8912") + bytes.fromhex("02 5d a0 00 00 00 1f 84 01")
           + b"\x02\x01\x00" + bytes.fromhex("47 00"))
    junk = bytes(14) + bytes.fromhex("8912") + bytes.fromhex("02 46 60 00 00 00 1f 84 01")

    def reply(sock, frame, *args, **kwargs):
        return [(0x6046, BROADCOM, junk), (_MODULE.MX_GET_PARAM_CNF, BROADCOM, cnf)]

    with patch.object(hp, "_send_recv", side_effect=reply):
        assert hp._get_param_value(BROADCOM, 0x0095) == bytes.fromhex("4700")


def test_1220e_adapter_uses_qca_state_path_and_read_led():
    """Ein F0:B0:14-Adapter muss über den QCA/1220E-Weg gelesen werden
    (read_led), auch wenn das Chipset „unknown" ist, und nie den
    MEDIAXTREAM-Get-Parameter-Weg."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    with patch.object(hp, "_open_hpav"), patch.object(hp, "_open_mx"), \
            patch.object(hp, "_close"), \
            patch("custom_components.powerline.homeplug.state.fritz1220.read_led",
                  return_value=True) as read_led, \
            patch.object(hp, "_get_param_value", side_effect=AssertionError) as get_param:
        states = hp.query_device_states(["F0:B0:14:00:00:01"])
    read_led.assert_called_once()
    get_param.assert_not_called()
    assert states["F0:B0:14:00:00:01"]["led"] is True


def test_fritz_oui_9c_c7_a6_is_recognized_as_avm():
    """Das OUI 9C:C7:A6 gehört zu AVM und muss erkannt werden."""
    from custom_components.powerline.homeplug.fritz import is_avm_mac
    assert is_avm_mac("9C:C7:A6:00:00:01") is True
    assert is_avm_mac("9C:C7:A7:00:00:01") is False


def test_1220e_led_delegates_to_fritz1220_set_led():
    """Ein F0:B0:14-Adapter muss über fritz1220.set_led geschaltet werden,
    nicht über den AVM-510E-PIB-Weg."""
    hp = HomeplugAV("offline")
    with patch.object(hp, "_qca_read_pib", side_effect=AssertionError), \
            patch("custom_components.powerline.homeplug.fritz.fritz1220.set_led",
                  return_value=True) as set_led:
        assert hp._set_led_fritz("F0:B0:14:00:00:01", True) is True
    set_led.assert_called_once()


def test_fritz_led_write_rejects_oversized_pib():
    """Ein zu großes gelesenes PIB (größer als AVM_PIB_SIZE) muss
    abgelehnt werden — kein Schreibversuch."""
    hp = HomeplugAV("offline")
    hp._qca_read_pib = MagicMock(return_value=bytearray(0x2644 + 100))
    hp._qca_write_pib = MagicMock(side_effect=AssertionError)
    assert hp._set_led_fritz("5C:49:79:00:00:01", True) is False


def test_1220e_valid_image_passes_data_checksum_offset():
    """Ein echtes, korrekt checksummiertes 1220E-Bild muss led_state
    zurückgeben. Die Daten-Checksumme steht bei header[20:24] — ein um
    ein Byte verschobener Vergleich muss das Bild verwerfen."""
    assert fritz1220.led_state(_image1220(True), "F0:B0:14:00:00:01") is True
    # Daten-Byte im ersten Abschnitt ändern: Daten-Checksumme passt nicht
    # mehr, das Bild wird verworfen.
    image = bytearray(_image1220(True))
    image[0x100] ^= 0x01
    assert fritz1220.led_state(bytes(image), "F0:B0:14:00:00:01") is None


def test_1220e_exchange_returns_exact_payload_length():
    """_exchange muss genau die Nutzlast zurückgeben (p[13:9+size]),
    nicht ein Byte mehr — auch wenn danach noch Padding folgt."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    mac = "F0:B0:14:00:00:01"
    dst = bytes.fromhex("f0b014000001")
    payload = bytes(4) + bytes(range(10))
    # CNF: src + dst + Ethertype-Block, dann 8 Null-Bytes und
    # <BHH (1, op, size) vor der Nutzlast.
    p = (bytes(8) + _struct.pack("<BHH", 1, 0, len(payload) + 4)
         + payload + b"\xff")
    frame = (hp._src_mac + dst + bytes.fromhex("88 e1 00 b1 a0 00 b0 52") + p)
    with patch.object(hp, "_send_recv",
                      return_value=[(0xA0B1, mac, frame)]):
        result = fritz1220._exchange(hp, mac, 0, b"")
    assert result == payload


def test_1220e_exchange_accepts_minimum_size_four():
    """Eine CNF mit size == 4 ist zulässig und muss angenommen werden."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    mac = "F0:B0:14:00:00:01"
    dst = bytes.fromhex("f0b014000001")
    p = bytes(8) + _struct.pack("<BHH", 1, 0, 4) + bytes(4)
    frame = (hp._src_mac + dst + bytes.fromhex("88 e1 00 b1 a0 00 b0 52") + p)
    with patch.object(hp, "_send_recv",
                      return_value=[(0xA0B1, mac, frame)]):
        result = fritz1220._exchange(hp, mac, 0, b"")
    assert result == b""


def test_qos_write_uses_real_param_id_0x0069():
    """QoS-Schreibsequenz muss Param-ID 0x0069 im Frame tragen."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_mx = MagicMock()
    hp._sock_hpav = MagicMock()

    def capture(sock, frame, *args, **kwargs):
        if _mme_type(frame) == _MODULE.MX_GET_PARAM_REQ:
            return [(_MODULE.MX_GET_PARAM_CNF, BROADCOM,
                     bytes(23) + b"\x01" + _struct.pack("<H", 200) + bytes(200))]
        if _mme_type(frame) == MX_SET_PARAM_REQ:
            return [(MX_SET_PARAM_CNF, BROADCOM, b"")]
        return []

    frames = []
    original = capture

    def recording(sock, frame, *args, **kwargs):
        frames.append(frame)
        return original(sock, frame, *args, **kwargs)

    with _open_patched(hp)[0], _open_patched(hp)[1], _open_patched(hp)[2], \
            patch.object(hp, "_send_recv", side_effect=recording):
        assert hp.set_qos_priority(BROADCOM, "internet") is True
    assert _frame_param_ids(frames) == [0x0069]


# ── D-Batch 1: discovery.py — VS_NW_INFO / NW_STATS / passive ─────────

PEER = "EC:08:6B:54:FE:E4"
PEER2 = "EC:08:6B:54:FE:E5"
BC2 = "B0:19:21:F5:DB:A8"


def _qca_cnf(src, payload):
    """VS_NW_INFO.CNF-Rahmen: 14-Byte-Ethernet + MMV 1 + Typ + QCA-OUI."""
    return (bytes.fromhex("020000000001") + _MODULE.mac_to_bytes(src)
            + _struct.pack("!H", 0x88E1) + b"\x01"
            + _struct.pack("<HH", 0xA039, 0) + bytes.fromhex("00b052") + payload)


def _vs_nw_info_payload(entries, tail_tx=100, tail_rx=100):
    """Stationsliste (24 Byte/Eintrag) plus 8-Byte-Abschluss für die
    Fallback-Lesart von parse_qca_nw_info_cnf."""
    body = bytearray(40)
    for mac, (tx, rx) in entries:
        # 24-Byte-Eintrag: MAC(6) + 10 + AVG_TX(2) + 2 + AVG_RX(2) + 2
        body += (_MODULE.mac_to_bytes(mac) + bytes(10)
                 + _struct.pack("<H", tx) + bytes(2) + _struct.pack("<H", rx)
                 + bytes(2))
    body += _struct.pack("<II", tail_tx, tail_rx)
    return bytes(body)


def _mx_stats_cnf(src, stations):
    """MX NW_STATS.CNF: payload[0]=Anzahl, dann je MAC(6)+TX(2)+RX(2)."""
    payload = bytes([len(stations)])
    for mac, tx, rx in stations:
        payload += (_MODULE.mac_to_bytes(mac) + _struct.pack("<HH", tx, rx))
    return (bytes.fromhex("020000000001") + _MODULE.mac_to_bytes(src)
            + _struct.pack("!H", 0x8912) + b"\x02"
            + _struct.pack("<HH", 0xA02D, 0) + bytes.fromhex("00c0ee")
            + bytes([1]) + payload)


def _mx_stats(src, tx, rx):
    return _mx_stats_cnf(src, [(PEER, tx, rx)])


def _status_ind(src, tx, rx):
    payload = bytes(4) + _struct.pack("<HH", tx // 2, rx // 2)
    return (bytes.fromhex("020000000001") + _MODULE.mac_to_bytes(src)
            + _struct.pack("!H", 0x8912) + b"\x02"
            + _struct.pack("<HH", 0x6046, 0) + bytes.fromhex("00c0ee")
            + bytes([1]) + payload)


def _qca_info_call(log):
    """query_qca_info-Ersatz: loggt (mac, mmv), liefert ('silent', '')."""
    def _fake(hp, mac, request_type, mmv, deadline=None):
        log.append((mac, mmv))
        return ("silent", "")
    return _fake


def _hfid_cnf(text):
    return (bytes(23) + b"\x01" + _struct.pack("<H", len(text))
            + text.encode("ascii"))


def _get_param_responder(hfid):
    def _responder(sock, frame, *args, **kwargs):
        if _mme_type(frame) == _MODULE.MX_GET_PARAM_REQ:
            return [(_MODULE.MX_GET_PARAM_CNF, BROADCOM, _hfid_cnf(hfid))]
        return []
    return _responder


def test_qca_vs_nw_info_uses_fastest_peer_and_notes_all_links():
    """per_peer: schnellster Peer bestimmt die Raten, alle Paare werden
    in plc_links notiert. Erkennt den Fehler (if per_peer invertiert) und (max->min)."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    devices = {QCA: hp._new_dev(QCA), PEER: hp._new_dev(PEER),
               PEER2: hp._new_dev(PEER2)}

    def _responder(sock, frame, *args, **kwargs):
        return [(0xA039, QCA, _qca_cnf(QCA, _vs_nw_info_payload(
            [(PEER, (100, 100)), (PEER2, (300, 300))], tail_tx=1, tail_rx=1)))]

    with patch.object(hp, "_send_recv", side_effect=_responder):
        hp._fetch_rates(devices, deadline=None)
    # Schnellster Peer (300/300 -> 393/393) gewinnt, nicht der erste.
    assert devices[QCA]["tx_rate"] == 393
    assert devices[QCA]["rx_rate"] == 393
    # Beide Paare stehen in der Topologie, auch das langsame.
    assert hp.plc_links[(QCA, PEER)] == {"tx_rate": 131, "rx_rate": 131}
    assert hp.plc_links[(QCA, PEER2)] == {"tx_rate": 393, "rx_rate": 393}


def test_mixed_network_falls_through_to_broadcom_nw_stats():
    """Ein QCA-Adapter antwortet, einer nicht: der nicht-QCA-Adapter muss
    über NW_STATS seine Rate bekommen, nicht die reine QCA-Schleife.
    Erkennt den Fehler (non_qca invertiert) und (Unicast überspringt
    Broadcom statt QCA)."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    devices = {QCA: hp._new_dev(QCA), BROADCOM: hp._new_dev(BROADCOM)}

    def _responder(sock, frame, *args, **kwargs):
        # QCA antwortet nur mit dem 8-Byte-Abschluss (100/100).
        if sock is hp._sock_hpav:
            return [(0xA039, QCA, _qca_cnf(
                QCA, _vs_nw_info_payload([], tail_tx=100, tail_rx=100)))]
        if _mme_type(frame) == _MODULE.MX_NW_STATS_REQ:
            return [(0xA02D, BROADCOM, _mx_stats(BROADCOM, 0x0200, 0x0180))]
        return []

    with patch.object(hp, "_send_recv", side_effect=_responder), \
            patch.object(hp, "_listen", return_value=[]):
        hp._fetch_rates(devices, deadline=None)
    # QCA-Rate aus VS_NW_INFO...
    assert devices[QCA]["tx_rate"] == 131
    assert devices[QCA]["rx_rate"] == 131
    # ...und Broadcom-Rate aus NW_STATS (0x0200 -> 512, 0x0180 -> 384).
    assert devices[BROADCOM]["tx_rate"] == 512
    assert devices[BROADCOM]["rx_rate"] == 384


def test_nw_stats_unicast_records_cnf_from_any_mtype_mismatch_check():
    """NW_STATS-CNF wird verarbeitet; ein falscher MMTYPE nicht.
    Erkennt den Fehler (if mmtype == MX_NW_STATS_CNF invertiert)."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    devices = {BROADCOM: hp._new_dev(BROADCOM), PEER: hp._new_dev(PEER)}
    frames = []

    def _responder(sock, frame, *args, **kwargs):
        if _mme_type(frame) == _MODULE.MX_NW_STATS_REQ:
            frames.append(frame)
            if len(frames) == 1:
                # Erster Unicast: falscher MMTYPE, obwohl die Nutzlast
                # eine gültige NW_STATS-Antwort ist.
                return [(0xA02C, BROADCOM, _mx_stats(BROADCOM, 0x0200, 0x0200))]
            return [(0xA02D, BROADCOM, _mx_stats(BROADCOM, 0x0200, 0x0200))]
        return []

    with patch.object(hp, "_send_recv", side_effect=_responder), \
            patch.object(hp, "_listen", return_value=[]):
        hp._fetch_rates(devices, deadline=None)
    assert devices[PEER]["tx_rate"] == 512
    assert devices[PEER]["rx_rate"] == 512
    assert devices[BROADCOM]["tx_rate"] == 512  # gespiegelt


def test_passive_status_ind_with_one_direction_fills_rates():
    """0x6046 mit nur einer Richtung > 0 ist eine echte Rate.
    Erkennt den Fehler (or -> and in get_passive_rates)."""
    hp = HomeplugAV("offline")
    hp._sock_mx = MagicMock()
    with patch.object(hp, "_open_mx"), patch.object(hp, "_close"), \
            patch.object(hp, "_listen",
                         return_value=[(0x6046, BROADCOM,
                                        _status_ind(BROADCOM, 400, 0))]):
        rates = hp.get_passive_rates(6.0)
    assert rates[BROADCOM] == {"tx_rate": 400, "rx_rate": 0}


def test_passive_phase_preserves_live_rate():
    """Die passive Phase darf eine bereits per Unicast gemessene Rate
    nicht durch eine 0x6046-Anzeige überschreiben."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    devices = {BROADCOM: hp._new_dev(BROADCOM), PEER: hp._new_dev(PEER)}

    def _responder(sock, frame, *args, **kwargs):
        if _mme_type(frame) == _MODULE.MX_NW_STATS_REQ:
            return [(0xA02D, BROADCOM, _mx_stats(BROADCOM, 0x0200, 0x0200))]
        return []

    with patch.object(hp, "_send_recv", side_effect=_responder), \
            patch.object(hp, "_listen",
                         return_value=[(0x6046, BROADCOM,
                                        _status_ind(BROADCOM, 100, 100))]):
        hp._fetch_rates(devices, deadline=None)
    # Live-Rate 512/512 bleibt, nicht die passive 100/100.
    assert devices[PEER]["tx_rate"] == 512
    assert devices[PEER]["rx_rate"] == 512
    assert devices[BROADCOM]["tx_rate"] == 512


def test_passive_phase_only_listens_while_rates_missing():
    """Alle Raten vorhanden -> kein passives 2s-Fenster."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    dev = hp._new_dev(BROADCOM)
    dev["tx_rate"] = 512
    dev["rx_rate"] = 384
    devices = {BROADCOM: dev}
    listen = MagicMock(return_value=[])

    def _responder(sock, frame, *args, **kwargs):
        return [(0xA02D, BROADCOM, _mx_stats(BROADCOM, 0x0200, 0x0180))]

    with patch.object(hp, "_send_recv", side_effect=_responder), \
            patch.object(hp, "_listen", listen):
        hp._fetch_rates(devices, deadline=None)
    # Rate schon gesetzt: passive Phase bleibt aus.
    listen.assert_not_called()
    assert devices[BROADCOM]["tx_rate"] == 512


def test_budget_gate_stops_before_broadcast():
    """Erfüllte Budget-Frist: keine weiteren Phasen (Broadcast, LINK_STATS
    usw.) laufen. Erkennt den Fehler."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    devices = {BROADCOM: hp._new_dev(BROADCOM)}
    frames = []

    def _responder(sock, frame, *args, **kwargs):
        frames.append(_mme_type(frame))
        return []

    with patch.object(hp, "_send_recv", side_effect=_responder), \
            patch.object(hp, "_listen", return_value=[]), \
            patch("custom_components.powerline.homeplug.discovery.time.monotonic",
                  return_value=1e9):
        hp._fetch_rates(devices, deadline=1e9)
    assert _MODULE.MX_NW_STATS_REQ not in frames[1:] or len(frames) <= 1


def test_nw_stats_broadcast_hit_returns_before_link_stats():
    """Broadcast-NW_STATS mit Treffer beendet _fetch_rates sofort —
    keine LINK_STATS-Phase."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    devices = {BROADCOM: hp._new_dev(BROADCOM), PEER: hp._new_dev(PEER)}
    seen = []

    def _responder(sock, frame, *args, **kwargs):
        seen.append(_mme_type(frame))
        if _mme_type(frame) == _MODULE.MX_NW_STATS_REQ:
            if len(seen) == 1:
                return []  # Unicast schweigt
            return [(0xA02D, BROADCOM, _mx_stats(BROADCOM, 0x0200, 0x0200))]
        return []

    with patch.object(hp, "_send_recv", side_effect=_responder), \
            patch.object(hp, "_listen", return_value=[]):
        hp._fetch_rates(devices, deadline=None)
    assert devices[PEER]["tx_rate"] == 512
    assert _MODULE.MX_LINK_STATS_REQ not in seen


def test_passive_listen_uses_two_second_window():
    """Die passive Phase hört 2.0 s. Erkennt den Fehler (2.0 -> 1.0)."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    devices = {BROADCOM: hp._new_dev(BROADCOM)}
    listen = MagicMock(return_value=[(0x6046, BROADCOM,
                                     _status_ind(BROADCOM, 200, 200))])
    with patch.object(hp, "_send_recv", return_value=[]), \
            patch.object(hp, "_listen", listen):
        hp._fetch_rates(devices, deadline=None)
    listen.assert_called_once_with(hp._sock_mx, 2.0)


def test_vs_nw_info_cnf_is_handled_not_skipped():
    """VS_NW_INFO-CNF muss verarbeitet werden, nicht ignoriert.
    Erkennt den Fehler (if mmtype == VS_NW_INFO_CNF invertiert)."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    devices = {QCA: hp._new_dev(QCA)}

    def _responder(sock, frame, *args, **kwargs):
        return [(0xA039, QCA, _qca_cnf(QCA, _vs_nw_info_payload(
            [], tail_tx=100, tail_rx=100)))]

    with patch.object(hp, "_send_recv", side_effect=_responder), \
            patch.object(hp, "_listen", return_value=[]):
        hp._fetch_rates(devices, deadline=None)
    assert devices[QCA]["tx_rate"] == 131
    assert devices[QCA]["rx_rate"] == 131


def test_vs_nw_info_parsed_rates_are_applied():
    """Gültige per-Peer-Raten müssen in die Anzeige übernommen werden.
    Erkennt den Fehler (if rates and src in devices invertiert)."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    devices = {QCA: hp._new_dev(QCA), PEER: hp._new_dev(PEER)}

    def _responder(sock, frame, *args, **kwargs):
        return [(0xA039, QCA, _qca_cnf(QCA, _vs_nw_info_payload(
            [(PEER, (200, 150))], tail_tx=1, tail_rx=1)))]

    with patch.object(hp, "_send_recv", side_effect=_responder), \
            patch.object(hp, "_listen", return_value=[]):
        hp._fetch_rates(devices, deadline=None)
    assert devices[QCA]["tx_rate"] == 262
    assert devices[QCA]["rx_rate"] == 196


def test_qca_vs_nw_stats_phase_fills_rates():
    """Die F-Phase (VS_NW_STATS 0xA048) füllt Raten, wenn alle anderen
    Phasen leer laufen."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    devices = {QCA: hp._new_dev(QCA), PEER: hp._new_dev(PEER)}
    payload = bytes([1]) + _MODULE.mac_to_bytes(PEER) \
        + _struct.pack("<HH", 200, 150)
    cnf_frame = (bytes.fromhex("020000000001") + _MODULE.mac_to_bytes(QCA)
                 + _struct.pack("!H", 0x88E1) + b"\x01"
                 + _struct.pack("<HH", 0xA049, 0) + bytes.fromhex("00b052")
                 + payload)

    def _responder(sock, req, *args, **kwargs):
        if sock is hp._sock_hpav and _mme_type(req) == 0xA048:
            return [(0xA049, QCA, cnf_frame)]
        return []

    with patch.object(hp, "_send_recv", side_effect=_responder), \
            patch.object(hp, "_listen", return_value=[]):
        hp._fetch_rates(devices, deadline=None)
    assert devices[PEER]["tx_rate"] == 200
    assert devices[PEER]["rx_rate"] == 150


def test_station_rates_asymmetric_tx_rx_not_swapped():
    """GET_STATION_INFO: TX steht bei idx+6, RX bei idx+8.
    Erkennt den Fehler (TX/RX vertauscht)."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    devices = {BROADCOM: hp._new_dev(BROADCOM)}
    payload = _MODULE.mac_to_bytes(BROADCOM) + _struct.pack("<HH", 400, 200)
    data = bytes(23) + payload

    def _responder(sock, frame, *args, **kwargs):
        return [(0xA04D, BROADCOM, data)]

    with patch.object(hp, "_send_recv", side_effect=_responder), \
            patch.object(hp, "_listen", return_value=[]):
        hp._fetch_rates(devices, deadline=None)
    assert devices[BROADCOM]["tx_rate"] == 400
    assert devices[BROADCOM]["rx_rate"] == 200


# ── D-Batch 2: discovery.py — Budget, Cache, discover(), Rollen, Info ──


def test_budget_left_is_strict_at_deadline():
    """Bei Ablauf der Frist (monotonic == deadline) ist das Budget
    aufgebraucht. Erkennt den Fehler (< -> <=)."""
    hp = HomeplugAV("offline")
    with patch("custom_components.powerline.homeplug.discovery.time.monotonic",
               return_value=1000.0):
        assert hp._budget_left(1000.0) is False
        assert hp._budget_left(1001.0) is True
        assert hp._budget_left(None) is True


def test_device_info_cache_age_boundary():
    """Eintrag genau 3600.0 s alt ist abgelaufen und wird neu abgefragt.
    Erkennt den Fehler (3600.0 -> 3600.1) und (< -> <=)."""
    hp = HomeplugAV("offline")
    hp._device_info_cache[BROADCOM] = {
        "at": 1000.0, "firmware_ver": "1.0.0", "model": "TL-PA7017"}
    dev = hp._new_dev(BROADCOM)
    query_calls = []

    def _fake_query(devices, deadline=None):
        query_calls.append(dict(devices[BROADCOM]))
        devices[BROADCOM]["firmware_ver"] = "2.0.0"

    with patch("custom_components.powerline.homeplug.discovery.time.monotonic",
               return_value=1000.0 + 3600.0), \
            patch.object(hp, "_query_device_info", side_effect=_fake_query):
        hp._fetch_device_info({BROADCOM: dev}, deadline=None)
    # Alter == Frist: kein Wiederverwendungsverbot — neu abgefragt,
    # und der frische Wert steht im Gerät.
    assert query_calls[0]["firmware_ver"] == ""
    assert dev["firmware_ver"] == "2.0.0"
    assert dev["model"] == "TL-PA7017"


def test_reuse_device_info_fills_missing_but_never_overwrites():
    """_reuse_device_info füllt nur leere Felder, löscht nichts.
    Erkennt den Fehler (not dev.get -> dev.get)."""
    dev = {"model": "Mein Adapter", "firmware_ver": ""}
    known = {"model": "Hersteller-Modell", "firmware_ver": "1.2.3"}
    HomeplugAV._reuse_device_info(dev, known)
    assert dev["model"] == "Mein Adapter"
    assert dev["firmware_ver"] == "1.2.3"
    empty = {"model": "", "firmware_ver": ""}
    HomeplugAV._reuse_device_info(empty, known)
    assert empty == {"model": "Hersteller-Modell", "firmware_ver": "1.2.3"}


def _discover_responder(hp, cc_resp, mx_resp):
    def _responder(sock, frame, *args, **kwargs):
        if sock is hp._sock_hpav:
            return cc_resp
        if sock is hp._sock_mx:
            return mx_resp
        return []
    return _responder


def _cc_discover_cnf(stations):
    payload = bytes([len(stations)])
    for mac, tei, same_nw in stations:
        payload += (_MODULE.mac_to_bytes(mac) + bytes([tei, 1 if same_nw else 0])
                    + bytes(4))
    return (bytes.fromhex("020000000001") + _MODULE.mac_to_bytes(BROADCOM)
            + _struct.pack("!H", 0x88E1) + b"\x01"
            + _struct.pack("<HH", 0x0015, 0) + payload)


def _mx_discover_cnf(src, hfid, iface=0x01):
    payload = bytes([iface, len(hfid)]) + hfid.encode("ascii")
    return (bytes.fromhex("020000000001") + _MODULE.mac_to_bytes(src)
            + _struct.pack("!H", 0x8912) + b"\x02"
            + _struct.pack("<HH", 0xA071, 0) + bytes.fromhex("00c0ee")
            + bytes([1]) + payload)


def test_discover_cc_list_preserves_same_network_flag():
    """CC_DISCOVER_LIST: same_network wird aus der Antwort übernommen,
    nicht erfunden. Erkennt den Fehler (invertiert) und (immer True)."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    cc = _cc_discover_cnf([(PEER, 1, True), (BC2, 2, False)])
    with patch.object(hp, "_open_hpav"), patch.object(hp, "_open_mx"), \
            patch.object(hp, "_close"), \
            patch.object(hp, "_send_recv",
                         side_effect=_discover_responder(hp,
                                                         [(0x0015, PEER, cc)], [])), \
            patch.object(hp, "_fetch_rates", return_value=False), \
            patch.object(hp, "_fetch_device_info"), \
            patch.object(hp, "_fetch_network_roles"):
        result = hp.discover()
    by_mac = {d["mac"]: d for d in result}
    assert by_mac[PEER]["same_network"] is True
    assert by_mac[BC2]["same_network"] is False


def test_discover_mx_discover_sets_model_from_hfid():
    """MX Discover: HFID wird als Modell übernommen, Chipset auf
    Broadcom gesetzt. Erkennt den Fehler (invertiert) und (if invertiert)."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    mx = _mx_discover_cnf(BROADCOM, "TL-PA7017")
    with patch.object(hp, "_open_hpav"), patch.object(hp, "_open_mx"), \
            patch.object(hp, "_close"), \
            patch.object(hp, "_send_recv",
                         side_effect=_discover_responder(
                             hp, [], [(0xA071, BROADCOM, mx)])), \
            patch.object(hp, "_fetch_rates", return_value=False), \
            patch.object(hp, "_fetch_device_info"), \
            patch.object(hp, "_fetch_network_roles"):
        result = hp.discover()
    by_mac = {d["mac"]: d for d in result}
    assert by_mac[BROADCOM]["model"] == "TL-PA7017"
    assert hp._mac_chipset(BROADCOM) == "broadcom"
    assert hp._chipset == "broadcom"


def _nw_info_cnf(src, networks):
    """MX NW_INFO.CNF mit 19-Byte-Netzwerkblöcken (Status = joined)."""
    payload = bytes([len(networks)])
    for status, cco in networks:
        payload += (bytes(7) + bytes([0, 1, 0]) + _MODULE.mac_to_bytes(cco)
                    + bytes([0, 0, status]))
    payload += bytes(6 * len(networks))
    return (bytes.fromhex("020000000001") + _MODULE.mac_to_bytes(src)
            + _struct.pack("!H", 0x8912) + b"\x02"
            + _struct.pack("<HH", 0xA029, 0) + bytes.fromhex("00c0ee")
            + bytes([1]) + payload)


def test_network_roles_learns_cco_only_for_joined_network():
    """Rollen: nur das beigetretene Netz (Status 0) bestimmt die CCo;
    Nachbar-Netz (Status != 0) wird ignoriert. Erkennt den Fehler (bekannt) und (Null-MAC-Ablehnung) und (CNF überspringt)."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    devices = {BROADCOM: hp._new_dev(BROADCOM)}
    cnf = _nw_info_cnf(BROADCOM, [(1, PEER), (0, BROADCOM)])

    def _responder(sock, frame, *args, **kwargs):
        return [(0xA029, BROADCOM, cnf)]

    with patch.object(hp, "_send_recv", side_effect=_responder):
        hp._fetch_network_roles(devices, deadline=None)
    assert devices[BROADCOM]["cco_mac"] == BROADCOM
    # Zweiter Aufruf: nicht erneut abgefragt.
    hp._send_recv = MagicMock(side_effect=AssertionError("doppelt"))
    hp._fetch_network_roles(devices, deadline=None)


def test_network_roles_skips_qualcomm_adapters():
    """Qualcomm-Adapter antworten nicht auf 0x8912 — sie werden bei den
    Rollen übersprungen."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    hp._mark_chipset(QCA, "qualcomm")
    devices = {QCA: hp._new_dev(QCA), BROADCOM: hp._new_dev(BROADCOM)}
    sent = []

    def _responder(sock, frame, *args, **kwargs):
        sent.append(frame)
        return [(0xA029, BROADCOM, _nw_info_cnf(BROADCOM, [(0, BROADCOM)]))]

    with patch.object(hp, "_send_recv", side_effect=_responder):
        hp._fetch_network_roles(devices, deadline=None)
    for frame in sent:
        assert frame[0:6] != _MODULE.mac_to_bytes(QCA)


def test_1220e_device_info_identifies_without_broadcom_chipset():
    """1220E-Adapter (F0:B0:14, nicht Broadcom markiert) werden über
    identify() identifiziert, nicht über den Broadcom-Pfad."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    mac = "F0:B0:14:00:00:01"
    dev = hp._new_dev(mac)
    dev["tx_rate"] = 100
    with patch.object(_MODULE.discovery, "identify") as identify, \
            patch.object(hp, "_send_recv",
                         side_effect=AssertionError("MX darf nicht fragen")):
        hp._query_device_info({mac: dev}, deadline=None)
    identify.assert_called_once_with(hp, mac, dev, None)


def test_1220e_identification_triggers_on_rate_one():
    """Rate 1 Mbit/s ist schon ein Hinweis auf ein verbundenes Gerät.
    Erkennt den Fehler (> 0 -> > 1)."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    mac = "F0:B0:14:00:00:02"
    dev = hp._new_dev(mac)
    dev["tx_rate"] = 1
    with patch.object(_MODULE.discovery, "identify") as identify, \
            patch.object(hp, "_send_recv",
                         side_effect=AssertionError("MX darf nicht fragen")):
        hp._query_device_info({mac: dev}, deadline=None)
    identify.assert_called_once()


def test_info_attempted_skips_broadcom_without_model():
    """Broadcom-Adapter, schon abgefragt, mit Firmware aber ohne Modell:
    wird erneut abgefragt (Modell fehlt). Erkennt den Fehler (== statt !=)."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    hp._mark_chipset(BROADCOM, "broadcom")
    hp._info_attempted.add(BROADCOM)
    dev = hp._new_dev(BROADCOM)
    dev["firmware_ver"] = "1.0.0"
    with patch.object(hp, "_send_recv",
                      side_effect=_get_param_responder("TL-PA7017")):
        hp._query_device_info({BROADCOM: dev}, deadline=None)
    assert dev["model"] == "TL-PA7017"


def test_mmv0_retry_only_when_silent():
    """VS_SW_VER: MMV-0 nur, wenn MMV-1 schweigt."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    hp._mark_chipset(QCA, "qualcomm")
    dev = hp._new_dev(QCA)
    log = []
    with patch.object(_MODULE.discovery, "query_qca_info",
                      side_effect=_qca_info_call(log)):
        hp._query_device_info({QCA: dev}, deadline=None)
    assert log == [(QCA, 1), (QCA, 0)]


def test_user_hfid_only_queried_when_firmware_missing():
    """User-HFID wird nur gelesen, wenn keine Firmware bekannt ist.
    Erkennt den Fehler (if invertiert)."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    hp._mark_chipset(BROADCOM, "broadcom")
    dev = hp._new_dev(BROADCOM)
    dev["firmware_ver"] = "1.0.0"
    seen = []

    def _responder(sock, frame, *args, **kwargs):
        seen.append(_struct.unpack("<H", _mme_payload(frame)[0:2])[0])
        return []

    with patch.object(hp, "_send_recv", side_effect=_responder):
        hp._query_device_info({BROADCOM: dev}, deadline=None)
    assert 0x0025 not in seen


def test_annotate_capabilities_vendor_mx_for_unknown_not_qualcomm():
    """supports_vendor_mx gilt für Broadcom und unknown, nicht für
    Qualcomm."""
    hp = HomeplugAV("offline")
    hp._chipset = "qualcomm"
    hp._mark_chipset(BROADCOM, "broadcom")
    hp._mark_chipset(QCA, "qualcomm")
    devices = {BROADCOM: hp._new_dev(BROADCOM), QCA: hp._new_dev(QCA),
               PEER: hp._new_dev(PEER)}
    hp._annotate_capabilities(devices)
    assert devices[BROADCOM]["capabilities"]["supports_vendor_mx"] is True
    assert devices[QCA]["capabilities"]["supports_vendor_mx"] is False
    assert devices[PEER]["capabilities"]["supports_vendor_mx"] is True


def test_fetch_device_info_reuses_known_after_query():
    """Nach der Abfrage wird der Cache noch einmal für leere Felder
    wiederverwendet (z. B. Modell, wenn nur die Firmware neu kam).
    Erkennt den Fehler (if known invertiert)."""
    hp = HomeplugAV("offline")
    hp._device_info_cache[BROADCOM] = {
        "at": 1000.0, "firmware_ver": "1.0.0", "model": "TL-PA7017"}

    def _fake_query(devices, deadline=None):
        devices[BROADCOM]["firmware_ver"] = "2.0.0"

    with patch("custom_components.powerline.homeplug.discovery.time.monotonic",
               return_value=1000.0 + 4000.0), \
            patch.object(hp, "_query_device_info", side_effect=_fake_query):
        dev = hp._new_dev(BROADCOM)
        hp._fetch_device_info({BROADCOM: dev}, deadline=None)
    assert dev["firmware_ver"] == "2.0.0"
    assert dev["model"] == "TL-PA7017"



def test_mirror_link_rate_keeps_single_direction_rate():
    """Ein Responder, der schon eine TX-Rate hat, darf durch den
    Spiegel nicht überschrieben werden — auch wenn RX noch 0 ist.
    Erkennt den Fehler (and -> or)."""
    hp = HomeplugAV("offline")
    devices = {BROADCOM: hp._new_dev(BROADCOM), PEER: hp._new_dev(PEER)}
    devices[BROADCOM]["tx_rate"] = 200
    devices[BROADCOM]["rx_rate"] = 0
    HomeplugAV._mirror_link_rate(devices, BROADCOM, PEER, 512, 384)
    assert devices[BROADCOM]["tx_rate"] == 200
    assert devices[BROADCOM]["rx_rate"] == 0


def test_passive_phase_ignores_qualcomm_without_rate():
    """Passive Phase hängt an nicht-Qualcomm-Geräten ohne Rate: ein
    markierter Qualcomm ohne Rate löst kein 2s-Fenster aus, wenn die
    anderen Geräte schon Raten haben."""
    hp = HomeplugAV("offline")
    hp._src_mac = bytes.fromhex("020000000001")
    hp._sock_hpav = MagicMock()
    hp._sock_mx = MagicMock()
    hp._mark_chipset(QCA, "qualcomm")
    devices = {QCA: hp._new_dev(QCA), BROADCOM: hp._new_dev(BROADCOM),
               PEER: hp._new_dev(PEER)}
    listen = MagicMock(return_value=[])

    def _responder(sock, frame, *args, **kwargs):
        if sock is hp._sock_mx and _mme_type(frame) == _MODULE.MX_NW_STATS_REQ:
            return [(0xA02D, BROADCOM, _mx_stats(BROADCOM, 0x0200, 0x0180))]
        return []

    with patch.object(hp, "_send_recv", side_effect=_responder), \
            patch.object(hp, "_listen", listen):
        hp._fetch_rates(devices, deadline=None)
    assert devices[PEER]["tx_rate"] == 512
    listen.assert_not_called()
