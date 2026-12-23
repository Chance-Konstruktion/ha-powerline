# Powerline Layer-2 Protocol Reference

Everything this integration knows about controlling HomePlug AV / AV2 powerline
adapters over raw Ethernet (Layer 2). The vendor-specific parts are **not in any
public spec** — they were reverse-engineered from Wireshark captures of the
official **TP-Link tpPLC** utility and verified on real hardware.

**Captured & confirmed on:**
- TP-Link **AV1000** — Broadcom **BCM60355** (uses *MEDIAXTREAM*, EtherType `0x8912`)
- Qualcomm **QCA7420** (**AV500**-class) — uses the *Qualcomm/Atheros* path, EtherType `0x88E1`

> ℹ️ "AV500 / AV600 / AV1000 / AV1200 / AV2000" are **marketing speed tiers**, not
> protocols. The two real families are **HomePlug AV** and **HomePlug AV2**
> (both IEEE 1901); they share the management layer below. What actually decides
> feature support is the **chipset** (Broadcom vs Qualcomm).

---

## 1 · EtherTypes & protocol families

| EtherType | Protocol | Used for |
|-----------|----------|----------|
| `0x88E1` | HomePlug AV (standard MMEs) | Discovery (all chipsets), Qualcomm vendor MMEs |
| `0x8912` | MEDIAXTREAM (Broadcom/Gigle) | Broadcom rates, LED, power saving, QoS, params |

Discovery + online status ride on the **standardised** `0x88E1` message
`CC_DISCOVER_LIST`, which **every** HomePlug AV/AV2 chipset answers — that is why
those two features work everywhere. Everything else is vendor-specific.

---

## 2 · Management Message Types (MMTYPE)

Verified against [`serock/mediaxtream-dissector`](https://github.com/serock/mediaxtream-dissector)
and [`serock/pla-util`](https://github.com/serock/pla-util), then confirmed live.

### Standard HomePlug AV (`0x88E1`)
| MMTYPE | Name |
|--------|------|
| `0x0014` / `0x0015` | `CC_DISCOVER_LIST` request / confirm |

### MEDIAXTREAM (`0x8912`, Broadcom)
| MMTYPE | Name | Notes |
|--------|------|-------|
| `0xA070` / `0xA071` | Discover req/cnf | not always answered |
| `0xA028` / `0xA029` | Network Info | station list |
| `0xA02C` / `0xA02D` | **Network Stats** | **PHY rates** — `pla-util get-network-stats` |
| `0xA04C` / `0xA04D` | Station Info | |
| `0xA05C` / `0xA05D` | **Get Parameter** | read a setting |
| `0xA058` / `0xA059` | **Set Parameter** | write a setting (LED, QoS, power saving …) |
| `0xA020` / `0xA021` | **Apply / commit** | sent after writes that must persist |

> ⚠️ The previous build used `0xA034` for Network Stats and `0xA080` for Station
> Info — **both wrong**; the adapter never answered, so TX/RX always read 0.

### Qualcomm / Atheros (`0x88E1` + QCA OUI `00:B0:52`)
Values from [`qca/open-plc-utils` `mme/qualcomm.h`](https://github.com/qca/open-plc-utils/blob/master/mme/qualcomm.h) (the canonical reference).

| MMTYPE | Name | Use |
|--------|------|-----|
| `0xA000` / `0xA001` | `VS_SW_VER` | firmware version — **read, safe** |
| `0xA038` / `0xA039` | `VS_NW_INFO` | network info + PHY rates — **read, safe** |
| `0xA030` / `0xA031` | `VS_LNK_STATS` | per-link statistics — **read, safe** |
| `0xA074` / `0xA075` | `VS_NW_INFO_STATS` | extended network info/stats — **read, safe** |
| `0xA024` / `0xA025` | `VS_RD_MOD` | read module (PIB/MAC) — **read, safe** |
| `0xA020` | `VS_WR_MOD` | **write** module (PIB) — ⚠️ risky |
| `0xA028` | `VS_MOD_NVM` | commit module to NVM — ⚠️ risky |
| `0xA0B0` / `0xA0B1` | module read/write (chunked) | what the **QCA7420** firmware actually uses (see §9) — the **verified** LED/QoS/power-saving path (PIB read-modify-write) |
| `0xA094` | `VS_SET_LED_BEHAVIOR` | declared in `qualcomm.h` but **never implemented** (no payload struct) |

Module codes for `VS_RD_MOD` / `VS_WR_MOD`: `VS_MODULE_MAC = 1<<0`, `VS_MODULE_PIB = 1<<1`, `VS_MODULE_FORCE = 1<<4`.

> ⚠️ Older builds used `0xA048` ("VS_NW_STATS") for QCA rates — it is **not** in
> `qualcomm.h` and never got a confirmed response. Use `VS_NW_INFO` (`0xA038`)
> or `VS_LNK_STATS` (`0xA030`) instead.

---

## 3 · MEDIAXTREAM frame format

```
 Ethernet ─┬ DST            6 bytes
           ├ SRC            6 bytes
           └ EtherType      2 bytes   = 0x8912
 MME ──────┬ Version        1 byte    = 0x02
           ├ MMTYPE         2 bytes   little-endian
           ├ FragInfo       2 bytes   = 0x0000
           ├ OUI            3 bytes   = 00 1F 84  (Gigle)
           └ SeqNum         1 byte
 Payload ── variable
```

### Network Info confirmation (`0xA029`) field offsets

The MEDIAXTREAM Ethernet header is 14 bytes and its MME header is 9 bytes
(§3), so the response payload begins at absolute frame offset **23**. The first
payload byte is `NumNetworks`; each network record is 19 bytes:

| Absolute frame offset | Field | Length |
|---|---|---:|
| `24:31` | NID | 7 bytes |
| `31` | SNID | 1 byte |
| `32` | TEI | 1 byte |
| `33` | Role | 1 byte |
| `34:40` | CCo MAC | 6 bytes |
| `40` | Network kind (0 in-home, 1 access) | 1 byte |
| `41` | Number of coordinating networks | 1 byte |
| `42` | Station status (0 joined, 1 and 2 not joined) | 1 byte |

Further network records repeat in 19-byte increments. After the last record
follows one 6-byte backup CCo MAC per network (all zero: none), then zero
padding; there is no station list. Adapters also list networks that are merely
in range, so only the record with status 0 names the adapter's own CCo.
Source: `serock/pla-util` (wiki) and `serock/mediaxtream-dissector`.

These are the offsets used by `parse_mx_nw_info_cnf()` and by the diagnostics
redactor; the NID and CCo MAC occupy the exact byte ranges above, not offsets
relative to the payload. A response that does not fit this layout is still read
as 17-byte records followed by a station list (`mx_nw_record_size()`).

### Get Parameter (`0xA05C`)
```
request payload : ParamID            (2 bytes LE)
confirm payload : OctetsPerElement   (1 byte)
                  NumElements        (2 bytes LE)
                  Value              (OctetsPerElement × NumElements)   ← no ParamID echo
```

### Set Parameter (`0xA058`)
```
payload : ParamID            (2 bytes LE)
          OctetsPerElement   (1 byte)
          NumElements        (2 bytes LE)
          Value              (OctetsPerElement × NumElements)
confirm : 0xA059 with empty payload = success
          0xA069 = refused: reason (1 byte), version (1 byte) and
          MMTYPE (2 bytes LE) of the refused request
```

---

## 4 · Parameter IDs

| ID | Name | Notes |
|----|------|-------|
| `0x0001` | Manufacturer HFID | model string |
| `0x0024` | User NMK | network key |
| `0x0025` | User HFID | firmware / friendly name (`tpver_…`) |
| `0x0029` | **Power Manager Standby** | low 15 bits = timeout (s), **bit `0x8000` = enabled** |
| `0x003E` | LED Control | **read-only here** — always reads 0, not the real state |
| `0x003F` | **LED Options** | 4-byte; **byte 3 bit `0x10` = LED on** |
| `0x0069` | **QoS Priority Map** | ~1000-byte classifier table (see §7) |
| `0x0074` | Power-saving companion | tpPLC clears it (`=0`) when disabling power saving |
| `0x0095` | LED companion | written alongside `0x003F` (`0x0000` on / `0x0047` off) |

---

## 5 · PHY data rates (`NW_STATS` 0xA02C)

```
confirm payload : NumStations  (1 byte)
                  per station:  MAC (6)  AvgTX (2 LE)  AvgRX (2 LE)
```

**Rate encoding (confirmed on two link types):** the rate is the **low 12 bits**;
the **top nibble is a status flag**, *not* part of the value.

```
rate_mbps = raw & 0x0FFF
```

| Raw (LE) | Masked | Real (tpPLC) | Link |
|----------|--------|--------------|------|
| `0x819D` | `0x19D` = 413 | ~422 | AV1000 ↔ AV500 |
| `0x4223` | `0x223` = 547 | 547 | AV1000 ↔ AV1000 |
| `0x4221` | `0x221` = 545 | 545 | AV1000 ↔ AV1000 |

> Masking only the top bit (`0x7FFF`) was wrong — it left `0x4223` reading **16931 Mbps**.

`NW_STATS` reports the rate against the **peer** MAC, so a 2-adapter network would
only show a speed on one device. The integration mirrors the link rate onto the
responding adapter too, so both ends report a speed.

---

## 6 · LED control (Broadcom)

A three-step Set Parameter + Apply sequence (captured byte-for-byte):

| Step | MMTYPE | Param | Value ON | Value OFF |
|------|--------|-------|----------|-----------|
| 1 | `0xA058` | `0x0095` | `00 00` | `47 00` |
| 2 | `0xA058` | `0x003F` | `02 a0 01 12` | `02 a0 01 02` |
| 3 | `0xA020` | — (apply) | *(empty)* | *(empty)* |

Byte 3 of `0x003F` carries the enable bit `0x10` (`0x12` = on, `0x02` = off).
The integration **bails after step 1** if the adapter doesn't answer — a
non-MEDIAXTREAM adapter (e.g. Qualcomm) then fails fast instead of timing out.

<details><summary>Real captured frames (TL-PA7017)</summary>

```
LED OFF  A058 param=0x0095 val=4700        -> A059
         A058 param=0x003F val=02a00102     -> A059
         A020 (apply)                       -> A021
LED ON   A058 param=0x0095 val=0000         -> A059
         A058 param=0x003F val=02a00112     -> A059
         A020 (apply)                       -> A021
```
</details>

---

## 7 · Power saving (Broadcom)

Param `0x0029` is a 16-bit value encoding **both** the standby timeout (low 15
bits, seconds) **and** an enabled flag (`0x8000`) — the same flag scheme as the
PHY rate field.

| Action | Param `0x0029` | Extra |
|--------|----------------|-------|
| ON  | `timeout | 0x8000` (e.g. `0x812C` = 300 s) | Apply `0xA020` |
| OFF | `timeout` (e.g. `0x012C`) | Set `0x0074 = 00`, then Apply `0xA020` |

The integration reads the current value first and **preserves the timeout**,
toggling only the enable bit.

---

## 8 · QoS priority (Broadcom)

QoS is a **read-modify-write** of the priority-map table, param `0x0069`
(~1000 bytes). tpPLC reads it (`0xA05C`), rewrites **8 channel-access-priority
(CAP) bytes**, and writes it back (`0xA058`) — **no Apply needed**.

CAP encoding: `0x18` = CAP0 (low) · `0x38` = CAP1 · `0x58` = CAP2 · `0x78` = CAP3 (high).

**CAP bytes live at value offsets** `2, 27, 52, 77, 102, 127, 152, 177`.

| Mode | 8 CAP bytes |
|------|-------------|
| Internet | `18 18 18 18 18 18 18 18` |
| Audio / Video | `58 18 18 38 58 58 78 78` |
| Gaming | `38 18 18 38 58 58 78 78` |
| VoIP | `78 18 18 38 58 58 78 78` |

State read-back matches the live CAP bytes against these patterns.

---

## 9 · Qualcomm (QCA / AV500) — implemented & verified

### What works
**Read (safe):** discovery (`CC_DISCOVER_LIST`), online status, firmware
(`VS_SW_VER`), and the read MMEs in §2 (`VS_NW_INFO`, `VS_LNK_STATS`,
`VS_NW_INFO_STATS`). The **Diagnose** button sends all of these to a QCA adapter
and dumps the raw responses.

**Control (verified):** LED, QoS and power saving — applied via a PIB
read-modify-write and **confirmed applying on two different AV500 adapters**
(`54:FE:E3` and `55:09:3F`), with no factory reset needed.

### How control works — PIB read-modify-write (safe)
QCA has no usable single-command control MME: `VS_SET_LED_BEHAVIOR` (`0xA094`)
is declared in `qualcomm.h` but **has no implementation** in open-plc-utils (no
payload struct). The only path tpPLC uses is editing the **Parameter Information
Block (PIB)** — the same path we now reproduce:

1. **Read** the adapter's *own* current PIB (chunked `0xA0B0`, op `01 00`).
2. **Flip only** the bytes that change — the LED table, the QoS word, the
   power-saving bytes (offsets below) — keeping the two section checksums
   consistent.
3. Recompute the **universal open checksum**: `~xorfold32` over the whole PIB
   (open-plc-utils `checksum32`), which the firmware validates before applying.
4. **Write** the chunks back (`0xA0B0`, open `01 10` / data `01 11` /
   close `01 12`) and check the close status (`00 00 00` = applied).

The captured PIB signature confirms the target:

```
PIB-QCA7420-1.1.0.844-01-FINAL-20120919...
QCA7420/6410/7000 MAC SW v1.1.0 Rev:01 FINAL
Qualcomm Atheros HomePlug AV Device
```

> 🛡️ **Why this can't brick an adapter.** We never write a hard-coded PIB — only
> the device's own image with a handful of bytes changed, and the frames are
> **byte-identical to tpPLC's** (verified against captures from both adapters).
> A malformed write is **rejected** at the close (status `31 00 30` or
> `31 00 5d`) and never stored, and the integration detects that and reverts the
> entity. Raw `VS_WR_MOD` (`0xA020`) /
> `VS_MOD_NVM` (`0xA028`), which *could* corrupt the config, are deliberately
> **never** sent.

### Decoded: LED on/off (QCA7420) — captured & diffed
A tpPLC capture (LED off → on → off) on a QCA7420 reveals the real mechanism.
The module access uses MME **`0xA0B0`** (request) / **`0xA0B1`** (confirm) — a
chunked module read/write (this firmware's variant of `VS_RD_MOD/WR_MOD`), OUI
`00:b0:52`, header `MMV(1)=00 + MMTYPE(2 LE) + OUI(3)`. tpPLC reads the whole
PIB in ~1400-byte chunks, edits it, and writes it all back.

But diffing the written PIB across the three toggles shows **only 10 bytes ever
change** — a LED-behavior table:

| State | Value | PIB offsets |
|-------|-------|-------------|
| LED **off** | `0x01` | `0x1ED3, 0x1EFB, 0x1F03, 0x1F1B, 0x1F23, 0x1F2B, 0x1F43, 0x1F4B, 0x1F53, 0x1F6B` |
| LED **on**  | `0x00` | (same offsets) |

Key safety findings:
- Writing the **same** state twice produces **byte-identical** frames (off-cycle 1
  == off-cycle 3), so there is **no per-write counter**.
- **No checksum churn**: the PIB image signature in the write "open" command
  (`…7023 0000 89c5 80ea`) is identical for on *and* off — flipping these 10 bytes
  needs no checksum recompute.

⇒ Implemented exactly this way: **read this device's real PIB → flip only those
10 bytes → write the chunks back → commit** — never a hard-coded PIB. Power
saving and QoS reuse the same module read/write code, and **0.1.11** added the
universal open checksum (`~xorfold32` of the whole PIB) so writes apply on
**every** adapter.

#### Module read/write wire format (0xA0B0/0xA0B1)
Frame: `eth + MMV(0x00) + MMTYPE(2 LE) + OUI(00:b0:52) + payload` (no FMI).
The PIB is `0x2370` (9072) bytes, transferred in `0x578` (1400)-byte chunks.

| Op | payload[4:6] | Key fields (payload offsets) |
|----|--------------|------------------------------|
| read req   | `01 00` | len@17(LE), off@19(LE) |
| read cnf   | `01 00` (echo) | len@21(LE), off@**23**(LE u32), **data@27** |
| write open | `01 10` | token@13, total-len@22(LE)=`0x2370`, checksum@26(LE u32) |
| write data | `01 11` | token@13, len@22(LE), off@**24**(LE u32), **data@28** |
| write close| `01 12` | token@13 |

> ⚠️ The read **confirm** packs offset/data one byte earlier (off@23, data@27)
> than the write **request** (off@24, data@28). An earlier revision read data at
> pl[25] and wrote it at pl[26] — both shifted `+2` from the true offsets — and
> because the read and write shifts *cancel* for the PIB payload, one adapter
> (`54:FE:E3`) appeared to work. Only the **open checksum** (computed over the
> whole PIB) did not cancel, so a second adapter (`55:09:3F`) rejected every
> write with close status `31 00 30`. The offsets above are the true tpPLC
> offsets, verified byte-identical against captures from **both** adapters.

The `token` is a client-chosen 2-byte transaction id (same across open/data/close);
on the wire it appears as `00 XX XX 00` at payload offset 13.
The write-open `checksum` is the value the adapter validates to **apply** (not
just store) the write — send a wrong one and the close confirm returns status
`31 00 30` and the write is not stored; a correct one returns `00 00 00`.
**Cracked:** it is the open-plc-utils `checksum32` —
the bitwise complement of a 32-bit XOR-fold over the whole PIB (little-endian
words), stored little-endian:

```python
fold = 0
for i in range(0, len(pib) - 3, 4):
    fold ^= u32_le(pib, i)
checksum = (~fold) & 0xFFFFFFFF   # stored LE
```

This is **universal** (no adapter-specific key) and is computed directly from the
PIB being written by `qca_pib_checksum()`. The previous `0x0376 XOR 91 cb ab 39`
formula was an artifact cracked from a single adapter and did not generalize.

**What the close checks** (QCA7420 firmware 1.4.0.20 and 1.5.0.26): first the
open checksum over the whole transferred image (`31 00 30`), then the checksums
inside the PIB's own section headers (`31 00 5d`).

> ⚠️ **A rejected write is still readable.** The data frames change the running
> PIB before the close is checked. After `31 00 30` or `31 00 5d` a read returns
> the new bytes until the adapter restarts, although nothing was stored. Whoever
> edits that image next would store the rejected change too. `_qca_read_pib()`
> puts the stored values back until the adapter stops serving the rejected ones.

### Decoded: QoS + PHY rate (QCA7420)
**QoS** is a 2-byte value in the PIB at **`0x0ADC`** (LE):

| Mode | value |
|------|-------|
| Internet | `0x0000` |
| Gaming | `0xFA41` |
| Audio / Video | `0xFA42` |
| VoIP | `0xFA43` |

**Power saving** sets 5 PIB bytes (off = all zero):

| Offset | on value |
|--------|----------|
| `0x2141` | `0x08` |
| `0x2142` | `0x96` |
| `0x21EA` | `0x01` |
| `0x2264` | `0x01` |
| `0x2273` | `0x02` |

Both QoS and power saving also update two checksum fields at **`0x0374`** and
**`0x03BC`**. These section checksums are **XOR-linear** with a simple fold: a PIB
byte at offset `o` XORs into checksum byte **`o % 4`** of *both* fields. Verified
across QoS and two power-saving captures (predicted delta `01 08 97 02` == actual
on both fields). So a config write **reads the device's PIB, sets the bytes, and
XORs each delta into the checksums at `o % 4`** — no need to know the checksum
algorithm, and it reproduces tpPLC's bytes exactly. `qca_pib_set_byte()`
implements this; LED/QoS/power saving all go through the PIB read-modify-write.

> The 10 LED bytes all sit at offset `o % 4 == 3`, so each changed byte
> contributes its XOR delta to byte 3 of both section checksums via
> `qca_pib_set_byte()`. In the uniform tpPLC captures all ten bytes change
> together, an even count whose XOR deltas cancel; this is why those captures
> show no section-checksum delta. The factory WPA4220 V5 table is mixed
> (`0 0 0 0 0 1 1 1 1 1`): switching it to all-on changes only five bytes,
> so both section-checksum bytes must be updated. The whole-PIB **open checksum**
> is independently recalculated from the complete PIB on every write.

**PHY rate** comes from `VS_NW_INFO` (`0xA039`). The confirm ends in a **station
list**, one 24-byte entry per peer:

```
 MAC        6 bytes   the peer adapter
 TEI        1 byte
 BLE_TX     1 byte    bit-loading estimate, 0 on some firmware
 BLE_RX     1 byte
 rsvd       1 byte
 BDA        6 bytes   the device behind that peer (its wired client)
 AVG_TX     2 bytes   LE, Mbit/s
 rsvd       2 bytes   0x0022 on AV1300, 0x0000 on AV500
 AVG_RX     2 bytes   LE, Mbit/s
 rsvd       2 bytes
```

Look the **known peer MAC** up in the payload and read the rates that follow it
(use the *last* occurrence — a peer that is also the CCO appears in the header
too). The header length varies with the number of AVLNs, so a fixed offset is
not safe.

> On a 2-adapter AV500 network there is exactly one entry and the middle field
> is zero, so `AVG_TX`+`rsvd` and `AVG_RX`+`rsvd` read as two 4-byte LE values at
> the very end — which is why the older "last two 4-byte values" rule worked
> there. With a third adapter a second entry follows and that rule lands on
> padding, yielding no rate at all (issue #108).

tpPLC displays `floor(raw * 21/16)`; the integration applies the same factor
(verified 124→162, 140→183, 141→185, 142→186 on QCA7420).

**Confirmed on AV1300** (TL-WPA8631P v3 + v4, TL-PA8010P v4, issue #108): all
three adapters answer `VS_NW_INFO` and every link comes back mirrored from both
ends — 613/709 from one side, 709/613 from the other — which is what pins the
offsets down.

The `21/16` factor holds on AV1300 as well, **confirmed against tpPLC from a
Diagnose run and screenshots taken in the same minute** (#108):

| link | raw | tpPLC | `raw * 21/16` |
|---|---|---|---|
| PA8010P → 8631P v3 | 694 | 910 | **910** |
| 8631P v3 → PA8010P | 603 | 791 | **791** |
| 8631P v3 → 8631P v4 | 184 | 240 | 241 |
| 8631P v4 → 8631P v3 | 165 | 215 | 216 |

Two three-digit values land exactly and two more within 1 Mbit/s, which settles
the constant — an earlier attempt with readings 31 hours apart could not, because
the links themselves drift (a weak link wanders by several percent between two
polls, so only a simultaneous reading proves anything here).

### 9c · TP-Link AV1300 (TL-WPA8631P, TL-PA8010P) — implemented

Same Qualcomm mechanics as §9, two differences, both from tpPLC captures of
three adapters in [#108](https://github.com/Chance-Konstruktion/ha-powerline/issues/108):

| | AV1300 | generic QCA7420 |
|---|---|---|
| PIB size | **22344** (`0x5748`) | 9072 (`0x2370`) |
| LED table | `0x255F`, `0x2587`–`0x25CF` in an 8-byte raster — 11 bytes | `QCA_LED_OFFSETS` |
| QoS | `0x0ADC`, same four values | **identical** |
| power saving | `0x27D5`, `0x27D6`, `0x287E`, `0x28F8`, `0x2907` | `QCA_POWERSAVE_BYTES` |
| checksums | `0x0374` / `0x03BC` | **identical** |

`0x00` = LEDs on, `0x01` = off. Every LED and QoS write in the captures folds
its delta into the two checksum fields exactly as `qca_pib_set_byte` does, so
that function is used unchanged — e.g. eleven LED bytes changing by `0x01`
(an odd count) took checksum byte 3 from `0x61` to `0x60`, which is what the
capture shows.

The 22344 is the length tpPLC declares in its **write-open** — identical in
all fourteen captures. It first reads back only the leading 20888 bytes and
then writes all 22344; mistaking that read length for the PIB size makes the
LED silently do nothing while QoS still works, because `0x0ADC` sits inside
even the generic 9072 bytes and `0x255F` does not.

**Detection is the PIB length itself.** `VS_SW_VER` returns all zeros on these
adapters, so there is no firmware string and no model name to match on. The
probe reads a short window just below a candidate size and again *at* it, and
only accepts the size when the first read succeeds and the second fails — an
adapter that answers every offset is therefore never promoted to a larger PIB.
On failure it falls back to the generic size.

**Power saving** carries the *same five values in the same order* as the AV500
table, shifted by a constant `0x694`. Like the LED table it lives beyond the
generic 9072 bytes — the other reason it could not work before the PIB size was
right.

LED, QoS and power saving are all **confirmed on the reporter's hardware**, not
merely decoded: the LED (individually and via "All LEDs on/off") and power
saving on the TL-PA8010P, QoS on all three adapters.

Note that the **TL-WPA8631P has no power-saving setting of its own** — tpPLC
offers it only on the TL-PA8010P and gives the Wi-Fi models "Lower PLC-to-VDSL
Interference Mode" instead. Nothing in the protocol reports that capability, so
the switch is still created; what these five bytes mean on those models is
untested. The write checks first that every one of them holds either its "on"
value or zero, and refuses rather than guessing if it does not.

> ⛔ **LED on the TL-WPA8631P cannot work over powerline.** Those models have a
> web interface, and tpPLC toggles their LED with an HTTP `POST /userRpm/appPost`
> to the adapter's IP — no management frame is sent at all (confirmed by a
> capture in #108). Only the TL-PA8010P, which has no web UI, is reachable at
> layer 2. This is a property of the hardware, not a gap in the implementation.

### How to add more QCA control safely — capture recipe
The proven method (every Broadcom feature was built this way): capture the
official **tpPLC** app performing the action against your QCA7420, then decode it.

1. Run tpPLC on a PC wired to the QCA adapter; start a Wireshark capture on that
   NIC with display filter:
   ```
   eth.type == 0x88e1
   ```
2. Toggle the LED (then QoS, then power saving) **one action at a time**, noting
   the order. Save each as a separate `.pcapng`.
3. For each action, look at the frames the **PC sends** (not the adapter's
   replies). If they are `VS_WR_MOD` (`0xA020`) PIB writes, diff the PIB bytes
   between the "on" and "off" captures to find the changed offset(s).
4. Also run the integration's **Diagnose** button and grab its QCA section — it
   shows which read MMEs your firmware answers.

Share the captures (or the changed PIB offsets) and a verified, minimal-write
QCA control path can be added here — same as `_set_led_broadcom` / `_set_qos_broadcom`.

---

## 9b · FRITZ!Powerline (AVM Qualcomm adapters)

The FRITZ!Powerline **510E** (firmware `1.5.0.2-24`) uses a
Qualcomm **QCA7420** chip, so discovery, online status and PHY rates work via the
QCA read MMEs in §9. **LED control works** via the same PIB read-modify-write as
§9 — but it needs two AVM-specific adjustments, handled in `homeplug/fritz.py`.
The 510E has **no QoS and no power-saving** controls (the FRITZ!Powerline app
only offers LED, restart and reset), so those entities are not created for AVM
adapters and the corresponding writes are not attempted.

**Why the generic QCA path failed first** (user log: `QCA write REJECTED …
close status 31 00 5d`):

1. **Different PIB size.** A captured 510E PIB is **9796 bytes** (`0x2644`); the
   generic AV500 PIB is **9072 bytes** (`0x2370`, `QCA_PIB_SIZE`). The generic
   read/write used `QCA_PIB_SIZE`, so it read/wrote only the **first 9072 bytes**
   of the 9796-byte image. The fix reads/writes the adapter's **real size**
   (`AVM_PIB_SIZE = 0x2644`); the open length and checksum are derived from
   `len(pib)`. The short length was **not** what `31 00 5d` complained about:
   the firmware accepts 9072 bytes on such an adapter if all checksums match and
   keeps the remaining bytes. `5d` means a section checksum inside the PIB is
   wrong. The LED path of that time changed LED bytes without updating those
   checksums, which is the likely cause.
2. **Different LED-table offsets.** AVM's larger PIB lays out **7** LED-enable
   bytes at `FRITZ_LED_OFFSETS = (0x1ED3, 0x1EFB, 0x1F03, 0x1F0B, 0x1F13,
   0x1F1B, 0x1F23)` (`0x00` = on, `0x01` = off) — different from the generic
   `QCA_LED_OFFSETS`. Each change is folded into the two section checksums
   (`0x0374`/`0x03BC`) via `qca_pib_set_byte`.

(The PIB header layout — version `0x0154`/`0x0200`, HFIDs `0x03E4`/`0x0433`,
chipset `0x04E4` — matches the generic QCA7420; the extra ~724 bytes are
appended.)

**Verification.** A capture of the Windows FRITZ!Powerline app toggling the LED
contains two full `0xA0B0` module-op PIB writes (LED off vs on). Diffing the two
9796-byte images shows **exactly** the 7 `FRITZ_LED_OFFSETS` (`01`↔`00`) plus the
two folded checksum bytes `0x0377`/`0x03BF`. Replaying our path on the captured
"off" image reproduces the app's "on" image **byte-for-byte**, and
`qca_pib_checksum()` equals the open checksum the app sends (`6950e9ce`). The app
chose token `9e5bc488`/`d43bc488` at open offset 13; the length `0x2644` sits at
open offset 22 and the checksum at offset 26 — same layout `pib.py` already uses.

**Asynchronous apply.** Unlike the generic adapters, the AVM firmware acks the
**close** only once it has finished applying the PIB; in the capture the app
re-sends the close several times until it gets the `0x0112` confirm (status
all-zero). `_qca_write_pib(..., close_retries=8)` mirrors this.

**Detection** (`fritz.py`): AVM OUI (`5C:49:79`, …) or an `AVM`/`FRITZ` marker in
the firmware/HFID string. PIB length `0x2644` is only a transfer boundary, not
an AVM identity: the TL-WPA4220 V5 also has this length. State reads therefore
select AVM-specific LED offsets and the no-power-saving result only after the
OUI/firmware identity check; otherwise generic QCA offsets and power-saving
bytes remain in use.

### FRITZ!Powerline 1220E identification (QCA7500)

Two 1220E adapters with prefix `F0:B0:14` returned the same discovery
results. This sanitized excerpt comes from the test build's status attributes.

```text
version_mmv1: silent
version_mmv0: identified
software: MAC-QCA7500-3.1.0.0-00-20260916-CS
manufacturer: identified
model: FRITZ!Powerline 1220E
```

For members with this prefix, discovery first tries the usual MMV 1
`VS_SW_VER` request. If that yields no version, it tries MMV 0
(`0xA000` / `0xA001`) without fragmentation fields. A separate MMV 0
`VS_MFG_STRING` query (`0xA054` / `0xA055`) provides the product label.
The prefix selects the queries. Only an explicit label identifies the model.

The AVM utility reported `3.1.0.0-39`. The software string confirms the base
version `3.1.0.0` only. Discovery leaves the AVM release suffix unresolved.
The tests use synthetic Ethernet frames with the observed display values.

### FRITZ!Powerline 1220E LED control (QCA7500)

The Windows AVM app (01.08.04) wrote a 22,344-byte configuration on a
1220E running 3.1.0.0-39. This matches the length of the TP-Link AV1300
configuration, but only six LED positions overlap. The 510E uses 9,796 bytes.

The prefix `F0:B0:14` selects a strict read path. The current PIB must match
the target MAC, both 1220E labels, the captured `PIB-QCA7500-3.1.0.0000-`
marker and both sections' boundaries and checksums. Mixed or unexpected LED
values leave the state unknown and prevent writing. The adapter's own
configuration carries these identifiers even when discovery metadata is empty.

The app used MMV 0 module operations with a four-byte session ID. It requested
1,400 bytes per read, receiving 1,344 bytes in the last reply. The writer
checks the target, operation, status, session and chunk echoes. Only an
unanswered close is repeated. The integration excludes these exchanges from
raw frame diagnostics because PIBs contain private configuration.

Sanitized offline replay, one remote adapter, both directions

```text
LED off    16 chunks    22,344 bytes matched    close acknowledged    readback off
LED on     16 chunks    22,344 bytes matched    close acknowledged    readback on
```

Relative to the read preceding each write, only LED bytes `0x2567`, `0x2597`,
`0x259F`, `0x25A7`, `0x25AF`, `0x25B7`, `0x25BF` (0 on, 1 off) and checksum
bytes `0x0377` and `0x03BF` changed. Other fields varied between reads, so
always edit a fresh image.

Live verification on one remote 1220E (firmware `3.1.0.0-39`): the individual
Home Assistant LED switch disabled and then re-enabled the LEDs. After each
change the user refreshed the FRITZ!Powerline app and confirmed the matching
setting. The local switch remained on in HA. The network-wide controls and
local adapter writes were not tested.

### Restart (implemented)

The app's **restart** action sends the QCA reset MME `VS_RS_DEV` and the adapter
reboots. Captured from the 510E:

| | MMV | MMTYPE | OUI | payload |
|---|---|---|---|---|
| req | `0x00` | `0xA01C` (LE `1c a0`) | `00 b0 52` | *(empty)* |
| cnf | `0x00` | `0xA01D` | `00 b0 52` | *(empty)* |

Note MMV is **0x00** with **no FMI** (like the module-op frames), not the
MMV=0x01+FMI form of `build_qca_frame`. Exposed as a per-adapter **Restart**
button (`button.py` → `coordinator.async_restart_adapter` → `HomeplugAV.restart`,
which sends `build_qca_vs0_frame(..., VS_RS_DEV_REQ)` and waits for `0xA01D`).
This is a **soft reboot, not a factory reset**.

### Still open: reset (factory)

The app's **reset** (factory) action is a separate one-shot MME, not yet
captured. Capture it alone (`eth.type == 0x88e1`, OUI `00:b0:52`) to add it.

---

## 9d · TP-Link Wi-Fi adapters: restart over HTTP (experimental)

Some TP-Link adapters with Wi-Fi restart the whole unit (powerline chip **and**
Wi-Fi SoC) only through their web interface. `VS_RS_DEV` (§9b) would at best
restart the powerline chip, and it is unverified on TP-Link. So for an adapter
the user configured with IP address and web-admin password, `tplink_web.py`
talks to the adapter's own HTTP API. Confirmed call sequence on the
**TL-WPA4220 V5**, firmware 1.0.12 Build 230309:

| step | request | reply |
|---|---|---|
| tokens | `POST /?code=7&asyn=1` | 6 lines: `00007`, `00004`, `00000`, *nonce*, *dictionary*, … |
| login | `POST /?code=7&asyn=0&id=<sid>` | `00000` (anything else: wrong password) |
| reboot | `POST /?code=6&asyn=1&id=<sid>` | `00000`, then the unit restarts |

`sid = securityEncode(nonce, orgAuthPwd(password), dictionary)`, where
`orgAuthPwd(p) = securityEncode(p, "RDpbLfCPsJZ7fiv", <fixed 255-char table>)`.
`securityEncode(a, b, c)` walks to the longer of `a` and `b`; at each position
both code units default to 187 and are replaced by the string's own character
where it has one; `c[(x ^ y) % len(c)]` is appended. Both functions come from
TP-Link's own web-interface JavaScript and have been described publicly for
TP-Link devices since at least 2019 (e.g. for the TL-WR886N router). The
`code=7`/`code=6` sequence on the WPA4220 V5 was first described by
[tarokker](https://github.com/tarokker/TL-WPA4220); we later checked it, and
the login details (key in the 401 reply, status lines), against the adapter's
original 1.0.12 Build 230309 firmware. The Python implementation here is
independent; no third-party code is copied.

The options flow only runs the **login** to check host and password (it never
sends `code=6`). The encoding is obfuscation, not encryption — on the LAN the
password is as exposed as on the adapter's own web page. Other TP-Link web
generations (RSA login, `/admin/...` forms, as in TP-Link's online emulator
of another TL-WPA4220 hardware version) answer the token request differently and are reported as
unsupported, never guessed at.

---

## 10 · References

- [`serock/mediaxtream-dissector`](https://github.com/serock/mediaxtream-dissector) — Wireshark MEDIAXTREAM dissector
- [`serock/pla-util`](https://github.com/serock/pla-util) — Ada HomePlug AV utility
- [`jbit/powerline`](https://github.com/jbit/powerline) — Rust PLC library (Broadcom + QCA)
- [`qca/open-plc-utils`](https://github.com/qca/open-plc-utils) — Qualcomm's open toolset
- TP-Link **tpPLC** Utility — the source of all captures above
