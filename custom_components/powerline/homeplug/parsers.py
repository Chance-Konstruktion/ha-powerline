"""Confirmation/indication parsers and PIB checksum helpers."""
import struct

from .const import (
    ETH_HDR,
    HPAV_MME_HDR,
    MX_MME_HDR,
    QCA_CKSUM_OFFSETS,
    _LOGGER,
)
from .frames import mac_to_bytes, mac_to_str

def parse_discover_cnf(data: bytes) -> list[dict]:
    """Parse CC_DISCOVER_LIST.CNF (0x0015) from 0x88E1."""
    stations = []
    off = ETH_HDR + HPAV_MME_HDR
    if len(data) < off + 1:
        return stations
    n = data[off]; off += 1
    for _ in range(n):
        if off + 12 > len(data):
            break
        raw_mac = data[off:off+6]
        if not any(raw_mac):
            break  # padding of a reply cut short, not a station
        mac = mac_to_str(raw_mac)
        tei = data[off+6]
        same_nw = data[off+7] == 1
        off += 12
        stations.append({
            "mac": mac, "plcmac": mac,
            "tei": tei, "same_network": same_nw
        })
    return stations

def parse_mx_discover_cnf(data: bytes) -> dict | None:
    """Parse MEDIAXTREAM Discover.CNF (0xa071) from 0x8912.

    Payload after MX header: Interface(1) + HFID_Len(1) + HFID(N)
    """
    off = ETH_HDR + MX_MME_HDR
    payload = data[off:] if len(data) > off else b""
    if len(payload) < 2:
        return None
    iface_type = payload[0]  # 0x01=MII1 (Ethernet), 0x02=PLC
    hfid_len = payload[1]
    hfid = ""
    if hfid_len > 0 and len(payload) >= 2 + hfid_len:
        hfid = payload[2:2+hfid_len].decode("ascii", errors="ignore").rstrip("\x00")
    return {
        "interface": "ethernet" if iface_type == 0x01 else "plc",
        "hfid": hfid,
    }

def mx_nw_record_size(payload: bytes) -> int:
    """Length of one network record in a Network Info.CNF payload (19 or 17).

    The documented layout has 19-byte records, then one 6-byte backup CCo MAC
    per network, then only zero padding. Anything that does not fit it is read
    with the older 17-byte records followed by a station list.
    """
    num_nw = payload[0] if payload else 0
    end = 1 + 19 * num_nw
    if (num_nw and len(payload) >= end
            and not any(payload[end + 6 * num_nw:])
            # network kind (0-1) and station status (0-2) of every record
            and all(payload[p + 16] <= 1 and payload[p + 18] <= 2
                    for p in range(1, end, 19))):
        return 19
    return 17

def parse_mx_nw_info_cnf(data: bytes) -> dict:
    """Parse MEDIAXTREAM Network Info.CNF (0xa029) from 0x8912.

    Documented layout (pla-util wiki get-network-info, mediaxtream-dissector):
      NumNetworks(1) + [NID(7)+SNID(1)+TEI(1)+Role(1)+CCo_MAC(6)+
      NetworkKind(1)+NumCoordinatingNetworks(1)+Status(1)] +
      [Backup_CCo_MAC(6)] per network
    There is no station list in it. Status 0 marks the network the adapter has
    joined, the others are only within range.

    Other layout, see mx_nw_record_size():
      NumNetworks(1) + [NID(7)+SNID(1)+TEI(1)+Role(1)+CCo_MAC(6)+...(1)] +
      NumStations(1) + [STA_MAC(6)+TEI(1)+Bridge_MAC(6)+TX(2LE)+RX(2LE)]
    """
    result = {"networks": [], "stations": []}
    off = ETH_HDR + MX_MME_HDR
    payload = data[off:] if len(data) > off else b""
    _LOGGER.debug("MX NW_INFO payload (%d bytes): %s",
                  len(payload), payload[:80].hex())

    if len(payload) < 1:
        return result

    num_nw = payload[0]; p = 1
    result["num_networks"] = num_nw
    record_size = mx_nw_record_size(payload)
    for i in range(num_nw):
        if p + record_size > len(payload):
            break
        nid = payload[p:p+7].hex()
        snid = payload[p+7]
        tei = payload[p+8]
        role = payload[p+9]
        cco_mac = mac_to_str(payload[p+10:p+16])
        network = {
            "nid": nid, "snid": snid, "tei": tei,
            "role": role, "cco_mac": cco_mac
        }
        if record_size == 19:
            network["status"] = payload[p+18]
            backup = payload[1 + 19 * num_nw + 6 * i:][:6]
            if len(backup) == 6 and any(backup):
                network["backup_cco_mac"] = mac_to_str(backup)
        p += record_size
        result["networks"].append(network)
        _LOGGER.debug("  Net: NID=%s CCo=%s Role=%d", nid, cco_mac, role)

    if record_size == 19 or p >= len(payload):
        return result

    # Normally a station count byte follows network blocks.
    # Some Broadcom firmware responses omit it and append station-like
    # entries directly, so we support both layouts.
    remaining = len(payload) - p
    parse_implicit = False
    if remaining > 0:
        num_sta = payload[p]
        expected_min = p + 1 + (num_sta * 13)
        if num_sta == 0 and remaining >= 6 and payload[p:p+6] != b"\x00" * 6:
            parse_implicit = True
        elif num_sta > 0 and expected_min <= len(payload):
            p += 1
            _LOGGER.debug("  Stations: %d", num_sta)
            for i in range(num_sta):
                if p + 13 > len(payload):
                    break
                sta_mac = mac_to_str(payload[p:p+6])
                sta_tei = payload[p+6]
                bridge_mac = mac_to_str(payload[p+7:p+13])
                tx = 0
                rx = 0
                # Try 2-byte LE rates after bridge MAC
                if p + 17 <= len(payload):
                    tx = struct.unpack("<H", payload[p+13:p+15])[0]
                    rx = struct.unpack("<H", payload[p+15:p+17])[0]
                    p += 17
                elif p + 15 <= len(payload):
                    # 1-byte rates (multiply by 2 for PHY rate)
                    tx = payload[p+13] * 2
                    rx = payload[p+14] * 2
                    p += 15
                else:
                    p += 13
                _LOGGER.debug("  Sta[%d]: %s bridge=%s TX=%d RX=%d", i, sta_mac, bridge_mac, tx, rx)
                result["stations"].append({
                    "mac": sta_mac,
                    "plcmac": sta_mac,
                    "tei": sta_tei,
                    "tx_rate": tx,
                    "rx_rate": rx,
                })
            return result
        else:
            parse_implicit = True

    if parse_implicit:
        _LOGGER.debug("  Stations: implicit layout")
        i = 0
        while p + 6 <= len(payload):
            raw_mac = payload[p:p+6]
            if raw_mac == b"\x00" * 6:
                break
            sta_mac = mac_to_str(raw_mac)
            result["stations"].append({"mac": sta_mac, "plcmac": sta_mac, "tx_rate": 0, "rx_rate": 0})
            _LOGGER.debug("  Sta[%d]: %s (implicit)", i, sta_mac)
            i += 1
            # Undocumented Broadcom payloads often use 13-byte station blocks.
            # If fewer bytes remain, just advance by MAC length to avoid loops.
            step = 13 if p + 13 <= len(payload) else 6
            p += step

    return result

def parse_mx_get_param_cnf(data: bytes) -> bytes:
    """Parse MEDIAXTREAM Get Parameter.CNF (0xa05d).

    Confirmed format from a tpPLC capture (TL-PA7017):
      OctetsPerElement(1) + NumElements(2 LE) + Value(OctetsPerElement*NumElements)
    e.g. 01 4000 <64 bytes> = HFID string; 02 0100 4700 = a 2-byte value 0x0047.
    """
    off = ETH_HDR + MX_MME_HDR
    payload = data[off:] if len(data) > off else b""
    if len(payload) < 3:
        return b""
    octets = payload[0]
    num = struct.unpack("<H", payload[1:3])[0]
    if octets in (1, 2, 4) and 0 < num <= 2000:
        end = 3 + octets * num
        if end <= len(payload):
            return payload[3:end]
    # A bad header or a value cut short yields no data: payload[3:] would be
    # whatever happens to follow. Callers treat empty as "no value".
    return b""

#: Bit 11 of a rate field is a flag, not part of the rate (#121). Kept for diagnostics.
RATE_CAPABILITY_FLAG = 0x0800

def decode_phy_rate(raw: int) -> int:
    """Decode a MEDIAXTREAM PHY rate (Mbps) from its 16-bit LE field.

    The rate is the low 11 bits; bits 11-15 are flags. e.g.
      0x819D -> 413 Mbps (AV500 link)
      0x4223 -> 547 Mbps (AV1000<->AV1000 link)
      0x682C ->  44 Mbps (AV2000<->AV2000 link)

    Bit 11 (0x0800) was once read as "rated PLC capability" and the value dropped
    (#110). That was wrong: a Netgear PLP2000 reporter (#121) found that raw - 2048
    matches the HomePlug AV integration exactly, and the TL-PA9020P samples from #110
    agree -- 0x682C/0x6839/0x683C -> 44/57/60 Mbps against a real 43-55 Mbps link,
    and 0x68F4 -> 244 equals the 0x40F4 the other end reports for the same pair.
    Masking with 0x0FFF instead published ~2100 Mbps (the original #110 symptom).
    """
    return raw & 0x07FF

def parse_mx_nw_stats_cnf(data: bytes) -> list[dict]:
    """Parse MEDIAXTREAM Network Stats.CNF — extract PHY rates.

    Format: NumStations(1) + [DA(6) + AvgTX(2 LE) + AvgRX(2 LE)] per station.
    Each rate's top five bits are flags; decode_phy_rate() keeps the low 11 bits.

    The FIRST record is the responder itself, and its "rate" is the adapter's rated PLC
    capability, not a link rate: a TL-PA9020P (AV2000) self-reports ~2100 and a TL-PA7017
    (AV1000) ~1000 — matching the "PLC 2000/1000 Mbps" the tpPLC app prints under each device.
    Treating it as a link rate invented a ~2100 Mbps link between the two AV2000 units while
    the real link was 43-55 Mbps, so self-records are skipped.

    """
    stations = []
    off = ETH_HDR + MX_MME_HDR
    payload = data[off:] if len(data) > off else b""
    _LOGGER.debug("MX NW_STATS payload (%d bytes): %s",
                  len(payload), payload[:60].hex())

    if len(payload) < 1:
        return stations
    responder = mac_to_str(data[6:12]).upper()
    n = payload[0]; p = 1
    for _ in range(n):
        if p + 10 > len(payload):
            break
        mac = mac_to_str(payload[p:p+6])
        tx_raw = struct.unpack("<H", payload[p+6:p+8])[0]
        rx_raw = struct.unpack("<H", payload[p+8:p+10])[0]
        tx = decode_phy_rate(tx_raw)
        rx = decode_phy_rate(rx_raw)
        p += 10
        if mac.upper() == responder:
            continue            # own PLC capability, not a link rate
        # The raw fields ride along for diagnostics: the rate bugs so far
        # (#110, #112, #121) were all in the flag bits, invisible once decoded.
        stations.append({"mac": mac, "plcmac": mac, "tx_rate": tx, "rx_rate": rx,
                         "tx_raw": tx_raw, "rx_raw": rx_raw})
    return stations

def parse_mx_status_ind(data: bytes) -> dict | None:
    """Parse MEDIAXTREAM periodic status indication (0x6046).

    The adapter broadcasts this every 2-5 seconds on 0x8912.
    Payload (after MX header):
      Bytes 0-3: status flags / device state
      Bytes 4-5 (LE): TX rate / 2 (multiply by 2 for PHY rate in Mbps)
      Bytes 6-7 (LE): RX rate / 2 (multiply by 2 for PHY rate in Mbps)
      Bytes 8+: additional state (LED, QoS, power saving indicators)
    """
    off = ETH_HDR + MX_MME_HDR
    payload = data[off:] if len(data) > off else b""
    if len(payload) < 8:
        return None
    src = mac_to_str(data[6:12])
    tx_raw = struct.unpack("<H", payload[4:6])[0]
    rx_raw = struct.unpack("<H", payload[6:8])[0]
    result = {
        "mac": src, "plcmac": src,
        "tx_rate": tx_raw * 2,
        "rx_rate": rx_raw * 2,
    }
    # Log extended payload for state analysis (first time per session)
    if len(payload) > 8:
        _LOGGER.debug("0x6046 full payload from %s (%d bytes): %s",
                      src, len(payload), payload.hex())
    return result


def parse_qca_nw_stats_cnf(data: bytes) -> list[dict]:
    """Parse Qualcomm VS_NW_STATS.CNF (0xA049) from 0x88E1."""
    stations = []
    off = ETH_HDR + HPAV_MME_HDR + 3  # Skip QCA OUI
    if len(data) < off + 1:
        return stations
    n = data[off]; off += 1
    for _ in range(n):
        if off + 10 > len(data):
            break
        mac = mac_to_str(data[off:off+6])
        tx = struct.unpack("<H", data[off+6:off+8])[0]
        rx = struct.unpack("<H", data[off+8:off+10])[0]
        off += 10
        stations.append({"mac": mac, "plcmac": mac, "tx_rate": tx, "rx_rate": rx})
    return stations


def parse_qca_nw_info_cnf(data: bytes) -> tuple[int, int] | None:
    """Parse the responder's PHY link rate from QCA VS_NW_INFO.CNF (0xA039).

    Confirmed on QCA7420 (2-adapter network, captured from tpPLC): the
    responder's average PHY data rates to its peer are the **last two 4-byte
    little-endian** values of the confirm — TX at end-8, RX at end-4 (Mbit/s).
    e.g. tail ``...7c000000 8c000000`` => TX=124, RX=140. Returns (tx, rx) or
    None if the values are out of range. The full payload is logged at debug.
    """
    payload = data[ETH_HDR:]
    _LOGGER.debug("QCA VS_NW_INFO payload (%d bytes): %s",
                  len(payload), payload.hex())
    if len(payload) < 8:
        return None
    tx = struct.unpack_from("<I", payload, len(payload) - 8)[0]
    rx = struct.unpack_from("<I", payload, len(payload) - 4)[0]
    # Accept a partial reply (one direction may be 0 / idle); the caller fills a
    # 0 from the peer's complementary direction. The raw field is the firmware's
    # average PHY rate; tpPLC displays floor(raw * 21/16), so apply the same
    # factor (verified: 124->162, 140->183, 141->185, 142->186).
    if tx > 5000 or rx > 5000 or (tx == 0 and rx == 0):
        return None
    return (tx * 21 // 16, rx * 21 // 16)


def parse_qca_nw_info_stations(data: bytes, peers: list[str]) -> dict[str, tuple[int, int]]:
    """Parse the per-peer PHY rates from a QCA VS_NW_INFO.CNF (0xA039).

    The confirm ends in a station list; each entry is 24 bytes::

        MAC(6) TEI(1) BLE_TX(1) BLE_RX(1) rsvd(1) BDA(6)
        AVG_TX(2 LE) rsvd(2) AVG_RX(2 LE) rsvd(2)

    Rather than trust a fixed offset (the header length varies with the number
    of AVLNs), we look up each **known** peer MAC and read the rates that follow
    it. The last occurrence is the station entry — a peer that happens to be the
    CCO also appears earlier in the header.

    Confirmed on a 3-adapter AV1300 network (TL-WPA8631P v3/v4 + TL-PA8010P v4,
    issue #108): every pair reports mirrored values from both ends, e.g.
    613/709 from one side and 709/613 from the other. The AV500 tail layout the
    older parser assumes is the same structure with a single entry and a zero
    middle field, which is why reading it as two 4-byte values worked there.

    Returns ``{peer_mac: (tx, rx)}`` in Mbit/s, scaled the way tpPLC displays
    them; peers with no plausible entry are omitted.
    """
    payload = data[ETH_HDR:]
    out: dict[str, tuple[int, int]] = {}
    for peer in peers:
        needle = mac_to_bytes(peer)
        pos = payload.rfind(needle)
        if pos < 0 or pos + 24 > len(payload):
            continue
        tx, rx = struct.unpack_from("<H", payload, pos + 16)[0],             struct.unpack_from("<H", payload, pos + 20)[0]
        if (tx or rx) and tx <= 5000 and rx <= 5000:
            out[peer] = (tx * 21 // 16, rx * 21 // 16)
    return out


def parse_qca_nw_info_cco(data: bytes) -> str | None:
    """The network's central coordinator (CCo) MAC from VS_NW_INFO.CNF.

    It sits at payload offset 30, followed by its TEI. Verified across six
    captured confirms from three adapters in two separate runs (#108): within a
    run all three name the same CCo, and between runs it had changed — which is
    normal, powerline networks re-elect the coordinator.

    Without this the topology view labels every adapter's role "unknown".
    """
    payload = data[ETH_HDR:]
    if len(payload) < 36:
        return None
    mac = payload[30:36]
    if not any(mac) or mac == b"\xff" * 6:
        return None
    return mac_to_str(mac)


def qca_pib_checksum(pib: bytes) -> bytes:
    """The 4-byte PIB checksum the write-open carries to *apply* the change.

    It is the standard open-plc-utils ``checksum32``: the complement of the
    32-bit XOR-fold of the whole PIB, stored little-endian. Verified against
    every captured open command on both adapters (LED, QoS, power saving,
    start). Sending a wrong value makes the adapter store the bytes but never
    apply them (close returns status ``31 00 30`` instead of ``00 00 00``).
    """
    fold = 0
    for i in range(0, len(pib) - 3, 4):
        fold ^= struct.unpack_from("<I", pib, i)[0]
    return struct.pack("<I", (~fold) & 0xFFFFFFFF)


def qca_pib_set_byte(buf: bytearray, offset: int, value: int) -> None:
    """Set a PIB byte and keep the two QCA XOR checksums valid.

    A byte at offset ``o`` folds into checksum byte ``o % 4`` of both fields
    (0x0374, 0x03BC) — verified across QoS and power-saving captures, so this
    reproduces tpPLC's checksum bytes exactly.
    """
    old = buf[offset]
    if old == value:
        return
    buf[offset] = value
    idx = offset & 3
    for coff in QCA_CKSUM_OFFSETS:
        buf[coff + idx] ^= old ^ value

__all__ = [
    "decode_phy_rate",
    "RATE_CAPABILITY_FLAG",
    "parse_discover_cnf",
    "parse_mx_discover_cnf",
    "parse_mx_get_param_cnf",
    "mx_nw_record_size",
    "parse_mx_nw_info_cnf",
    "parse_mx_nw_stats_cnf",
    "parse_mx_status_ind",
    "parse_qca_nw_info_cco",
    "parse_qca_nw_info_cnf",
    "parse_qca_nw_info_stations",
    "parse_qca_nw_stats_cnf",
    "qca_pib_checksum",
    "qca_pib_set_byte",
]
