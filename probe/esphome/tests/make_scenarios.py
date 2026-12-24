#!/usr/bin/env python3
"""Write the scenario files in scenarios/ (replayed by host_test.cpp and ref_python.py).

Line format (see the two harnesses):

    own <mac>                          our MAC
    on <ethertype> <mmtype> <dst> [at=<offset>:<hex>]
                                       a request to answer: dst is bcast, any or a MAC;
                                       at= additionally matches request bytes
    reply <delay_ms> <src mac> <ethertype hex> <body hex>
                                       one answer to the preceding "on"
    pib <mac> <size hex> <fill hex>    synthetic PIB served for module-op reads
    pibset <mac> <offset hex> <hex>    patch bytes of it
    call discover <timeout>            run /v1/discover
    call states <mac,mac,...>          run /v1/states

Bodies reuse payloads captured on real adapters wherever the test suite
already has them (tests/test_homeplug_parsing.py, tests/test_av1300.py).
"""
from __future__ import annotations

import random
import struct
from pathlib import Path

OUT = Path(__file__).resolve().parent / "scenarios"
OWN = "02:00:00:00:00:99"

# MEDIAXTREAM (Broadcom) adapters, Qualcomm adapters
BA = "B0:19:21:F5:DB:A7"
BB = "EC:08:6B:54:FE:E3"
QA = "3C:52:A1:A9:1C:4F"
QB = "9C:A2:F4:B0:E7:C0"
QC = "5C:E9:31:55:0C:92"
STRANGER = "00:11:22:33:44:55"


def mac(s):
    return bytes.fromhex(s.replace(":", ""))


def hpav_body(mmtype, payload=b"", vs=False):
    """0x88E1 body after the Ethernet header: MMV + MMTYPE + FMI [+ OUI] + payload."""
    return (b"\x01" + struct.pack("<H", mmtype) + b"\x00\x00" + (b"\x00\xb0\x52" if vs else b"") + payload).hex()


def mx_body(mmtype, payload=b"", seq=1):
    return (b"\x02" + struct.pack("<H", mmtype) + b"\x00\x00" + b"\x00\x1f\x84" + bytes([seq]) + payload).hex()


def discover_cnf(*stations):
    out = bytes([len(stations)])
    for m, same in stations:
        out += mac(m) + bytes([0x01, 1 if same else 0]) + b"\x00" * 4
    return hpav_body(0x0015, out)


def mx_discover_cnf(iface, hfid):
    h = hfid.encode()
    return mx_body(0xA071, bytes([iface, len(h)]) + h)


def stats(*recs):
    out = bytes([len(recs)])
    for m, tx, rx in recs:
        out += mac(m) + struct.pack("<HH", tx, rx)
    return out


def param(octets, num, value):
    return bytes([octets]) + struct.pack("<H", num) + value


def nw_block(cco):
    return bytes.fromhex("83789fb4d88b0f") + b"\x0f\x02\x04" + mac(cco) + b"\x00"


def nw_record(nid, cco, status):
    """One 19-byte record of the documented Network Info layout."""
    joined = status == 0
    return (bytes.fromhex(nid) + (b"\x07\x0e\x04" if joined else b"\x00\x00\x00")
            + mac(cco) + bytes((0, 0, status)))


def captured_nw_info():
    """The three real VS_NW_INFO.CNF payloads of tests/test_homeplug_parsing.py (AV1300, #108)."""
    import ast
    src = (Path(__file__).resolve().parents[3] / "tests" / "test_homeplug_parsing.py").read_text(encoding="utf-8")
    start = src.index("    FRAMES = {")
    end = src.index("    ALL = list(FRAMES)")
    frames = ast.literal_eval(src[start + len("    FRAMES = "):end].strip())
    return {QB: frames["9C:A2:F4:B0:E7:C0"], QA: frames["3C:52:A1:A9:1C:4F"], QC: frames["5C:E9:31:55:0C:92"]}


class Scenario:
    def __init__(self, name, comment):
        self.name = name
        self.lines = [f"# {comment}", f"own {OWN}"]

    def on(self, ethertype, mmtype, dst="any", at=None):
        extra = f" at={at[0]}:{at[1]}" if at else ""
        self.lines.append(f"on {ethertype:04x} {mmtype:04x} {dst}{extra}")

    def reply(self, src, ethertype, body, delay=0):
        self.lines.append(f"reply {delay} {src} {ethertype:04x} {body}")

    def raw(self, line):
        self.lines.append(line)

    def save(self):
        OUT.mkdir(exist_ok=True)
        path = OUT / f"{self.name}.txt"
        nl = "\r\n" if path.exists() and b"\r\n" in path.read_bytes() else "\n"
        data = ("\n".join(self.lines) + "\n").replace("\n", nl)
        path.write_bytes(data.encode("utf-8"))


def broadcom_two():
    s = Scenario("broadcom_two", "two Broadcom adapters, active NW_STATS path, then states via Get Parameter")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(BA, 0x88E1, discover_cnf((BB, True)))
    s.reply(BB, 0x88E1, discover_cnf((BA, True), (STRANGER, False)))
    s.on(0x8912, 0xA070, "bcast")
    s.reply(BA, 0x8912, mx_discover_cnf(1, "TL-PA7017"))
    s.reply(BB, 0x8912, mx_discover_cnf(2, ""))
    # NW_STATS: own record first (capability, skipped), then the peer
    s.on(0x8912, 0xA02C, BA)
    s.reply(BA, 0x8912, mx_body(0xA02D, stats((BA, 0x683C, 0x682C), (BB, 0x4223, 0x4221))))
    s.on(0x8912, 0xA02C, BB)
    s.reply(BB, 0x8912, mx_body(0xA02D, stats((BB, 0x683C, 0x682C), (BA, 0x81A6, 0x8112))))
    # Get Parameter: manufacturer HFID (only BB lacks a model), user HFID
    s.on(0x8912, 0xA05C, BB, at=(23, "0100"))
    s.reply(BB, 0x8912, mx_body(0xA05D, param(1, 64, b"TL-PA7017 KIT\x00" * 1 + b"\x00" * 50)))
    s.on(0x8912, 0xA05C, "any", at=(23, "2500"))
    s.reply(BA, 0x8912, mx_body(0xA05D, param(1, 64, b"tpver_701E14_190426_901".ljust(64, b"\x00"))))
    # Network role (CCo)
    s.on(0x8912, 0xA028, "any", at=(23, "0001"))
    s.reply(BA, 0x8912, mx_body(0xA029, b"\x01" + nw_block(BA)))
    s.raw("call discover 3")
    # states: A has LED on, power saving on, gaming QoS; B only LED off
    caps_gaming = bytes((0x38, 0x18, 0x18, 0x38, 0x58, 0x58, 0x78, 0x78))
    table = bytearray(200)
    for off, cap in zip((2, 27, 52, 77, 102, 127, 152, 177), caps_gaming):
        table[off] = cap
    s.on(0x8912, 0xA05C, BA, at=(23, "3f00"))
    s.reply(BA, 0x8912, mx_body(0xA05D, param(1, 4, bytes.fromhex("00000112"))))
    s.on(0x8912, 0xA05C, BA, at=(23, "2900"))
    s.reply(BA, 0x8912, mx_body(0xA05D, param(2, 1, struct.pack("<H", 0x8078))))
    s.on(0x8912, 0xA05C, BA, at=(23, "6900"))
    s.reply(BA, 0x8912, mx_body(0xA05D, param(1, len(table), bytes(table))))
    s.on(0x8912, 0xA05C, BB, at=(23, "3f00"))
    s.reply(BB, 0x8912, mx_body(0xA05D, param(1, 4, bytes.fromhex("00000102"))))
    s.raw(f"call states {BA},{BB},{STRANGER.lower()},{BA.lower()}")
    s.save()


def passive_6046():
    s = Scenario("passive_6046", "Broadcom status indications arrive in the passive window")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(BA, 0x88E1, discover_cnf((BB, True)))
    s.on(0x8912, 0xA070, "bcast")
    s.reply(BA, 0x8912, mx_discover_cnf(1, "HFID-A"))
    # 8 byte header (flags, tx/2, rx/2) + extra, arriving after the discover window
    s.reply(BA, 0x8912, mx_body(0x6046, bytes.fromhex("01000000") + struct.pack("<HH", 200, 150) + b"\x00" * 8), delay=2100)
    s.reply(BB, 0x8912, mx_body(0x6046, bytes.fromhex("01000000") + struct.pack("<HH", 0, 0)), delay=2200)
    s.reply(STRANGER, 0x8912, mx_body(0x6046, bytes.fromhex("0100") ), delay=2300)  # too short -> ignored
    # _send_recv always burns its full window, so the passive window
    # opens only after Step 1 (2s), Step 2 (2s), QCA (2x1.5s) and
    # NW_STATS (2x2s), i.e. at t=12.0s. The broadcasts that actually
    # get seen arrive at 12.1-12.3s, not at 2.1-2.3s (delays are
    # measured from the Step 2 send at t=3.0s).
    s.reply(BB, 0x8912, mx_body(0x6046, bytes.fromhex("01000000") + struct.pack("<HH", 0, 0)), delay=9100)
    s.reply(BA, 0x8912, mx_body(0x6046, bytes.fromhex("01000000") + struct.pack("<HH", 200, 150) + b"\x00" * 8), delay=9200)
    s.reply(STRANGER, 0x8912, mx_body(0x6046, bytes.fromhex("0100") ), delay=9300)  # too short -> ignored
    s.on(0x8912, 0xA05C, "any", at=(23, "2500"))
    s.reply(BA, 0x8912, mx_body(0xA05D, param(1, 6, b"fw 1.2")))
    s.raw("call discover 2")
    s.save()


def passive_6046_keeps_queried():
    s = Scenario("passive_6046_keeps_queried",
                 "NW_STATS answers for BB while a 0x6046 broadcast carries different rates")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(BA, 0x88E1, discover_cnf((BB, True)))
    s.on(0x8912, 0xA070, "bcast")
    s.reply(BA, 0x8912, mx_discover_cnf(1, "HFID-A"))
    # Broadcasts attached to this rule (sent at t=3.0s): the passive
    # window opens at t=12.0s (_send_recv always burns its full window:
    # Step 1+Step 2: 4s, QCA: 2x1.5s, NW_STATS to BA silent and BB
    # answered: 2x2s), so they land at 12.1s/12.2s. BB's broadcast
    # carries different rates than its NW_STATS answer; BA's fills the
    # still-missing rate.
    s.reply(BB, 0x8912, mx_body(0x6046, bytes.fromhex("01000000") + struct.pack("<HH", 499, 444) + b"\x00" * 8), delay=9100)
    s.reply(BA, 0x8912, mx_body(0x6046, bytes.fromhex("01000000") + struct.pack("<HH", 250, 225) + b"\x00" * 8), delay=9200)
    # BB answers NW_STATS but lists QA (not in the discover list), so BA
    # still has no rate when the passive window opens and listening runs.
    s.on(0x8912, 0xA02C, BB)
    s.reply(BB, 0x8912, mx_body(0xA02D, stats((BB, 0x683C, 0x682C), (QA, 0x4223, 0x4221))))
    s.on(0x8912, 0xA05C, "any", at=(23, "0100"))
    s.reply(BB, 0x8912, mx_body(0xA05D, param(1, 64, b"TL-PA7017 KIT\x00" * 1 + b"\x00" * 50)))
    s.on(0x8912, 0xA05C, "any", at=(23, "2500"))
    s.reply(BA, 0x8912, mx_body(0xA05D, param(1, 6, b"fw 1.2")))
    s.raw("call discover 2")
    s.save()


def qca_and_silent():
    s = Scenario("qca_and_silent", "a Qualcomm adapter with rates next to one that never answers: no 0x6046, so nothing is Broadcom")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(QA, 0x88E1, discover_cnf((QC, True)))
    s.on(0x88E1, 0xA038, QA)
    s.reply(QA, 0x88E1,
            "0139a0000000b052000052000001788862a27e690a00000f0a0000000000" + mac(QA).hex() + "12" + "00" * 44 + struct.pack("<II", 124, 140).hex())
    s.raw("call discover 2")
    s.save()


def qca_pure():
    s = Scenario("qca_pure", "two Qualcomm adapters (real AV1300 VS_NW_INFO frames), then PIB-based states")
    frames = captured_nw_info()
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(QA, 0x88E1, discover_cnf((QB, True)))
    s.reply(QB, 0x88E1, discover_cnf((QA, True)))
    for m, f in frames.items():
        s.on(0x88E1, 0xA038, m)
        s.reply(m, 0x88E1, f)
    # VS_SW_VER: status 0, ?, length, string
    s.on(0x88E1, 0xA000, QA)
    s.reply(QA, 0x88E1, hpav_body(0xA001, b"\x00\x00\x0bMAC-QCA7420\x00\x00", vs=True))
    s.on(0x88E1, 0xA000, QB)
    s.reply(QB, 0x88E1, hpav_body(0xA001, b"\x00\x00\x10" + b"\x00" * 16, vs=True))
    s.raw("call discover 3")
    # QA: generic AV500 PIB (9072), LEDs off, QoS audio_video, power saving on
    s.raw(f"pib {QA} 2370 00")
    for off in (0x1ED3, 0x1EFB, 0x1F03, 0x1F1B, 0x1F23, 0x1F2B, 0x1F43, 0x1F4B, 0x1F53, 0x1F6B):
        s.raw(f"pibset {QA} {off:x} 01")
    s.raw(f"pibset {QA} adc 42fa")
    s.raw(f"pibset {QA} 21ea 01")
    # QB: AV1300 PIB (22344), LEDs on, QoS internet, power saving off
    s.raw(f"pib {QB} 5748 00")
    s.raw(f"call states {QA},{QB}")
    # QC answers nothing; and an AV1300 with LEDs half-set -> led null
    s.save()


def qca_av1300_variants():
    s = Scenario("qca_av1300_variants", "AV1300 PIB with power saving on and mixed LED bytes; AVM-sized PIB")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(QA, 0x88E1, discover_cnf((QB, True), (QC, True)))
    s.on(0x88E1, 0xA038, "any")
    s.reply(QA, 0x88E1, "0139a0000000b052000052000001788862a27e690a00000f0a0000000000" + "00" * 30)
    s.reply(QB, 0x88E1, "0139a0000000b052000052000001788862a27e690a00000f0a0000000000" + "00" * 30)
    s.raw("call discover 2")
    s.raw(f"pib {QA} 5748 00")
    for off, v in {0x27D5: 0x08, 0x27D6: 0x96, 0x287E: 0x01, 0x28F8: 0x01, 0x2907: 0x02}.items():
        s.raw(f"pibset {QA} {off:x} {v:02x}")
    s.raw(f"pibset {QA} 255f 01")           # mixed LED bytes -> null
    s.raw(f"pibset {QA} adc 43fa")
    s.raw(f"pib {QB} 2644 00")              # AVM size
    s.raw(f"pibset {QB} 1ed3 01")
    s.raw(f"pibset {QB} 1ef8 05")           # not an LED byte, irrelevant
    s.raw(f"pibset {QB} 1f6b 07")           # LED table implausible -> led null
    s.raw(f"pibset {QB} adc 41fa")
    s.raw(f"call states {QA},{QB}")
    s.save()


def mixed():
    s = Scenario("mixed", "one Qualcomm and one Broadcom adapter: QCA rates, then Broadcom NW_STATS fills the rest")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(QA, 0x88E1, discover_cnf((BA, True)))
    s.reply(BA, 0x88E1, discover_cnf((QA, True)))
    s.on(0x8912, 0xA070, "bcast")
    s.reply(BA, 0x8912, mx_discover_cnf(1, "TL-PA7017"))
    s.on(0x88E1, 0xA038, QA)
    s.reply(QA, 0x88E1,
            "0139a0000000b052000052000001788862a27e690a00000f0a0000000000" + mac(QA).hex() + "12" + "00" * 44 + struct.pack("<II", 124, 140).hex())
    s.on(0x8912, 0xA02C, BA)
    s.reply(BA, 0x8912, mx_body(0xA02D, stats((BA, 0x683C, 0x682C), (QA, 0x4223, 0x4221))))
    s.on(0x8912, 0xA028, "any", at=(23, "0001"))
    s.reply(BA, 0x8912, mx_body(0xA029, b"\x01" + nw_block(QA)))
    s.raw("call discover 2")
    s.save()


def fallback_linkstats():
    s = Scenario("fallback_linkstats", "NW_STATS silent, LINK_STATS (0xA032) answers")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(BA, 0x88E1, discover_cnf((BB, True)))
    s.on(0x8912, 0xA032, BA)
    s.reply(BA, 0x8912, mx_body(0xA033, stats((BA, 0x683C, 0x682C), (BB, 0x8200, 0x8210))))
    s.on(0x8912, 0xA032, BB)
    s.reply(BB, 0x8912, mx_body(0xA033, stats((BA, 0x8210, 0x8200))))
    s.raw("call discover 2")
    s.save()


def fallback_nwinfo():
    s = Scenario("fallback_nwinfo", "only NW_INFO answers: explicit 17-byte stations, then implicit layout")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(BA, 0x88E1, discover_cnf((BB, True)))
    # explicit: 1 network, count byte 2, two stations of 13+4 bytes
    sta = lambda m, tx, rx: mac(m) + b"\x05" + mac(STRANGER) + struct.pack("<HH", tx, rx)
    payload = b"\x01" + nw_block(BA) + b"\x02" + sta(BB, 291, 273) + sta(QA, 100, 90)
    s.on(0x8912, 0xA028, BA, at=(23, "0001"))
    s.reply(BA, 0x8912, mx_body(0xA029, payload))
    s.raw("call discover 2")
    s.save()
    s = Scenario("fallback_nwinfo_implicit", "NW_INFO with the implicit station layout (rates 0 -> nothing found), then STATION_INFO")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(BA, 0x88E1, discover_cnf((BB, True)))
    impl = b"\x01" + nw_block(BA) + mac(BB) + b"\x00" * 7 + mac(QA) + b"\x00" * 7
    s.on(0x8912, 0xA028, BA, at=(23, "0001"))
    s.reply(BA, 0x8912, mx_body(0xA029, impl))
    # STATION_INFO: junk, the MAC of BB, then plausible rates 100 / 200
    s.on(0x8912, 0xA04C, BA)
    s.reply(BA, 0x8912, mx_body(0xA04D, b"\x00\x01\x02" + mac(BB) + struct.pack("<HH", 100, 200) + b"\x00" * 6))
    s.raw("call discover 2")
    s.save()


def broadcom_neighbour():
    s = Scenario("broadcom_neighbour", "NW_INFO lists the own and a neighbour's network: the own CCo counts")
    a, b = "02:50:4C:00:00:01", "02:50:4C:00:00:02"
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(a, 0x88E1, discover_cnf((b, True)))
    s.on(0x8912, 0xA02C, a)
    s.reply(a, 0x8912, mx_body(0xA02D, stats((b, 0x4223, 0x4221))))
    own, other = nw_record("a1b2c3d4e5f603", b, 0), nw_record("11223344556677", STRANGER, 1)
    s.on(0x8912, 0xA028, a, at=(23, "0001"))
    s.reply(a, 0x8912, mx_body(0xA029, b"\x02" + own + other + mac(a) + bytes(6)))
    s.on(0x8912, 0xA028, b, at=(23, "0001"))
    s.reply(b, 0x8912, mx_body(0xA029, (b"\x01" + own + mac(a)).ljust(37, b"\x00")))
    s.raw("call discover 2")
    s.save()


def fallback_qca_stats():
    s = Scenario("fallback_qca_stats", "last resort: Qualcomm VS_NW_STATS (0xA048) broadcast")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(BA, 0x88E1, discover_cnf((BB, True)))
    s.on(0x88E1, 0xA048, "bcast")
    s.reply(BA, 0x88E1, hpav_body(0xA049, bytes([2]) + mac(BB) + struct.pack("<HH", 150, 120)
                                  + mac(STRANGER) + struct.pack("<HH", 9, 9), vs=True))
    s.raw("call discover 2")
    s.save()


def phy_rate_flag():
    s = Scenario("phy_rate_flag", "NW_STATS peer records with bit 11 set: rate is the low 11 bits")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(BA, 0x88E1, discover_cnf((BB, True)))
    s.on(0x8912, 0xA02C, BA)
    s.reply(BA, 0x8912, mx_body(0xA02D, stats((BA, 0x683C, 0x682C), (BB, 0x683C, 0x682C))))
    s.on(0x8912, 0xA02C, BB)
    s.reply(BB, 0x8912, mx_body(0xA02D, stats((BB, 0x683C, 0x682C), (BA, 0x68F4, 0x40F4))))
    s.raw("call discover 2")
    s.save()


def bad_param_reply():
    s = Scenario("bad_param_reply", "Get Parameter replies with a bad or cut-short header yield no value")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(BA, 0x88E1, discover_cnf((BB, True)))
    s.on(0x8912, 0xA05C, BA, at=(23, "0100"))
    s.reply(BA, 0x8912, mx_body(0xA05D, param(0, 1, b"BADMODEL")))
    s.on(0x8912, 0xA05C, BA, at=(23, "2500"))
    s.reply(BA, 0x8912, mx_body(0xA05D, bytes([1, 40, 0]) + b"BADFW"))
    s.raw("call discover 2")
    s.save()


def bad_sw_ver():
    s = Scenario("bad_sw_ver", "VS_SW_VER confirmations with a cut-short body or bad header yield no firmware")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(QA, 0x88E1, discover_cnf((QB, True)))
    s.on(0x88E1, 0xA000, QA)
    s.reply(QA, 0x88E1, hpav_body(0xA001, b"\x00\x00\x0bMA", vs=True))
    s.on(0x88E1, 0xA000, QB)
    s.reply(QB, 0x88E1, "0101a0010000b05200000b" + "MAC-QCA7420".encode().hex() + "0000")
    s.raw("call discover 2")
    s.save()


def sw_ver_wrong_src():
    s = Scenario("sw_ver_wrong_src", "a VS_SW_VER confirmation from another station is ignored")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(QA, 0x88E1, discover_cnf((QB, True)))
    s.on(0x88E1, 0xA000, QA, at=(14, "01"))
    s.reply(STRANGER, 0x88E1, hpav_body(0xA001, b"\x00\x00\x0bBOGUS-VER11", vs=True))
    s.raw("call discover 2")
    s.save()


def sw_ver_mmv0():
    s = Scenario("sw_ver_mmv0", "VS_SW_VER retries with MMV 0 after MMV 1 stays silent")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(QA, 0x88E1, discover_cnf((QB, True)))
    s.on(0x88E1, 0xA000, QA, at=(14, "00"))
    s.reply(QA, 0x88E1, "0001a000b05200310a332e312e302e302d3339")
    s.raw("call discover 2")
    s.save()


def fritz_avm_state():
    s = Scenario("fritz_avm_state", "AVM FRITZ!Powerline PIB: AVM-sized PIB uses AVM LED offsets and no power-saving guess")
    fritz = "5C:49:79:11:22:33"
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(fritz, 0x88E1, discover_cnf())
    s.on(0x88E1, 0xA038, fritz)
    s.reply(fritz, 0x88E1,
            "0139a0000000b052000052000001788862a27e690a00000f0a0000000000" + mac(fritz).hex() + "12" + "00" * 44 + struct.pack("<II", 124, 140).hex())
    s.raw("call discover 2")
    s.raw(f"pib {fritz} 2644 00")
    s.raw(f"pibset {fritz} 1f2b 42")
    s.raw(f"pibset {fritz} 21ea 01")
    s.raw(f"call states {fritz}")
    s.save()


def _pib_checksum(data):
    fold = 0
    for i in range(0, len(data) - 3, 4):
        fold ^= struct.unpack_from("<I", data, i)[0]
    return struct.pack("<I", (~fold) & 0xFFFFFFFF)


def _fritz1220e_image(mac_str, led=None, corrupt=None, mixed=False):
    """A complete valid 1220E PIB image (see tests/test_fritz1220.py)."""
    data = bytearray(22344)
    data[0x200:0x200 + 23] = b"PIB-QCA7500-3.1.0.0000-"
    data[0x3CC:0x3D2] = mac(mac_str)
    data[0x3E4:0x3E4 + 19] = b"AVM Powerline 1220E"
    data[0x434:0x434 + 21] = b"FRITZ!Powerline 1220E"
    data[0x4DC:0x4E0] = b"keep"
    for off in (0x2567, 0x2597, 0x259F, 0x25A7, 0x25AF, 0x25B7, 0x25BF):
        data[off] = 0 if led else 1
    if mixed:
        data[0x2567] = 1
    for start, end in [(0, 0x360), (0x360, 22344)]:
        data[start:start + 4] = bytes.fromhex("01000100")
        struct.pack_into("<I", data, start + 8, start + 96)
        struct.pack_into("<I", data, start + 16, end - start - 96)
        struct.pack_into("<I", data, start + 28, 0x360 if start == 0 else 0xFFFFFFFF)
        data[start + 20:start + 24] = _pib_checksum(data[start + 96:end])
        data[start + 92:start + 96] = _pib_checksum(data[start:start + 92])
    if corrupt is not None:
        data[corrupt] ^= 1
    return bytes(data)


def _emit_pib(s, mac_str, data):
    s.raw(f"pib {mac_str} {len(data):x} 00")
    i = 0
    while i < len(data):
        if data[i] == 0:
            i += 1
            continue
        j = i
        while j < len(data) and data[j] != 0:
            j += 1
        s.raw(f"pibset {mac_str} {i:x} {data[i:j].hex()}")
        i = j


def fritz_1220e_state():
    s = Scenario("fritz_1220e_state", "FRITZ!Powerline 1220E: validated PIB read, LED on/off/mixed/invalid")
    on = "F0:B0:14:00:00:11"
    off = "F0:B0:14:00:00:12"
    mixed = "F0:B0:14:00:00:13"
    bad = "F0:B0:14:00:00:14"
    _emit_pib(s, on, _fritz1220e_image(on, led=True))
    _emit_pib(s, off, _fritz1220e_image(off, led=False))
    _emit_pib(s, mixed, _fritz1220e_image(mixed, led=True, mixed=True))
    _emit_pib(s, bad, _fritz1220e_image(bad, led=True, corrupt=0x500))
    s.raw(f"call states {mixed},{on},{off},{bad}")
    s.save()


def _mutate(rng, body):
    raw = bytearray.fromhex(body)
    mode = rng.randrange(4)
    if mode == 0:
        raw = raw[:rng.randint(1, len(raw))]
    elif mode == 1:
        for _ in range(rng.randint(1, 4)):
            raw[rng.randrange(len(raw))] ^= 1 << rng.randrange(8)
    elif mode == 2:
        raw = bytearray(rng.randrange(256) for _ in range(rng.randint(1, min(48, len(raw) + 8))))
    else:
        n = rng.randint(0, min(16, len(raw)))
        raw = raw[:n] + bytearray(rng.randrange(256) for _ in range(rng.randint(1, 8)))
    return raw.hex()


def fuzz_frames():
    rng = random.Random(20261224)
    s = Scenario("fuzz_frames", "fixed-seed cut-short, bit-flipped and random replies")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(BA, 0x88E1, _mutate(rng, discover_cnf((BB, True))))
    s.reply(BB, 0x88E1, _mutate(rng, discover_cnf((BA, True), (STRANGER, False))))
    s.on(0x8912, 0xA070, "bcast")
    s.reply(BA, 0x8912, _mutate(rng, mx_discover_cnf(1, "TL-PA7017")))
    s.on(0x8912, 0xA02C, BA)
    s.reply(BA, 0x8912, _mutate(rng, mx_body(0xA02D, stats((BA, 0x683C, 0x682C), (BB, 0x4223, 0x4221)))))
    s.on(0x8912, 0xA02C, BB)
    s.reply(BB, 0x8912, _mutate(rng, mx_body(0xA02D, stats((BB, 0x683C, 0x682C), (BA, 0x81A6, 0x8112)))))
    s.on(0x88E1, 0xA038, BA)
    s.reply(BA, 0x88E1, _mutate(rng, hpav_body(0xA039, bytes.fromhex("0139a0000000b052000052000001788862a27e690a") + bytes(30), vs=True)))
    s.on(0x88E1, 0xA038, BB)
    s.reply(BB, 0x88E1, _mutate(rng, hpav_body(0xA039, bytes(rng.randrange(256) for _ in range(64)), vs=True)))
    for adapter in (BA, BB):
        s.on(0x88E1, 0xA000, adapter)
        s.reply(adapter, 0x88E1, _mutate(rng, hpav_body(0xA001, b"\x00\x00\x0bMAC-QCA7420\x00\x00", vs=True)))
    s.on(0x8912, 0xA05C, BA, at=(23, "0100"))
    s.reply(BA, 0x8912, _mutate(rng, mx_body(0xA05D, param(1, 12, b"TL-PA7017 KI"))))
    s.on(0x8912, 0xA05C, BB, at=(23, "2500"))
    s.reply(BB, 0x8912, _mutate(rng, mx_body(0xA05D, param(1, 8, b"fw 1.2.3"))))
    s.on(0x8912, 0xA028, "any", at=(23, "0001"))
    s.reply(BA, 0x8912, _mutate(rng, mx_body(0xA029, b"\x01" + nw_block(BA))))
    s.on(0x88E1, 0xA048, "bcast")
    s.reply(BA, 0x88E1, _mutate(rng, hpav_body(0xA049, bytes([2]) + mac(BB) + struct.pack("<HH", 150, 120), vs=True)))
    s.on(0x88E1, 0xA0B0, BA)
    s.reply(BA, 0x88E1, _mutate(rng, hpav_body(0xA0B1, bytes(16), vs=True)))
    s.on(0x88E1, 0xA0B0, BB)
    s.reply(BB, 0x88E1, _mutate(rng, hpav_body(0xA0B1, bytes(30), vs=True)))
    s.raw("call discover 2")
    s.raw(f"call states {BA},{BB}")
    s.save()


def empty():
    s = Scenario("empty", "nothing answers")
    s.raw("call discover 1")
    s.raw(f"call states {BA}")
    s.raw("call states ")
    s.save()


def short_station_list():
    s = Scenario("short_station_list", "Station count 2, but only padding where the second one should be")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(BA, 0x88E1, discover_cnf((BB, True), ("00:00:00:00:00:00", False)))
    s.raw("call discover 2")
    s.save()


def odd_strings():
    s = Scenario("odd_strings", "HFID/firmware strings with NULs, whitespace, controls and non-ASCII bytes")
    s.on(0x88E1, 0x0014, "bcast")
    s.reply(BA, 0x88E1, discover_cnf((BB, True)))
    s.on(0x8912, 0xA070, "bcast")
    s.reply(BA, 0x8912, mx_discover_cnf(1, "A\x00\x00"))
    s.on(0x8912, 0xA05C, "any", at=(23, "0100"))
    s.reply(BB, 0x8912, mx_body(0xA05D, param(1, 12, b'\x00 Mod"el\\\x01\xc3\xa9 \x00')))
    s.on(0x8912, 0xA05C, "any", at=(23, "2500"))
    s.reply(BA, 0x8912, mx_body(0xA05D, param(1, 10, b"\x1f v1\x00x\t \x00\x00")))
    s.reply(BB, 0x8912, mx_body(0xA05D, param(1, 2, b"\x00 ")))
    s.raw("call discover 2")
    s.save()


if __name__ == "__main__":
    for fn in (broadcom_two, passive_6046, passive_6046_keeps_queried, qca_and_silent, qca_pure,
               qca_av1300_variants, mixed, fallback_linkstats,
               fallback_nwinfo, broadcom_neighbour, fallback_qca_stats, empty,
               short_station_list, odd_strings, phy_rate_flag, bad_param_reply, bad_sw_ver, sw_ver_wrong_src, sw_ver_mmv0, fritz_avm_state, fritz_1220e_state, fuzz_frames):
        fn()
    print("written to", OUT)
