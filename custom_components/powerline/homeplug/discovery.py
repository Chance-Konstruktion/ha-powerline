"""Adapter discovery and PHY-rate collection."""
import struct
import time

from .avm_info import identify, query as query_qca_info, uses_1220e_checks
from .const import (
    BROADCAST_MAC,
    CC_DISCOVER_LIST_CNF,
    CC_DISCOVER_LIST_REQ,
    ETH_HDR,
    MX_DISCOVER_CNF,
    MX_DISCOVER_REQ,
    MX_GET_PARAM_CNF,
    MX_GET_PARAM_REQ,
    MX_GET_STATION_CNF,
    MX_GET_STATION_REQ,
    MX_LINK_STATS_CNF,
    MX_LINK_STATS_REQ,
    MX_MME_HDR,
    MX_NW_INFO_CNF,
    MX_NW_INFO_REQ,
    MX_NW_STATS_CNF,
    MX_NW_STATS_REQ,
    MX_STATUS_IND,
    PARAM_MANUFACTURER_HFID,
    PARAM_USER_HFID,
    VS_NW_INFO_CNF,
    VS_NW_INFO_REQ,
    VS_NW_STATS_CNF,
    VS_NW_STATS_REQ,
    VS_SW_VER_REQ,
    _LOGGER,
    _locked,
)
from .frames import build_hpav_frame, build_mx_frame, build_qca_frame, mac_to_bytes
from .parsers import (
    RATE_CAPABILITY_FLAG,
    decode_phy_rate,
    parse_discover_cnf,
    parse_mx_discover_cnf,
    parse_mx_get_param_cnf,
    parse_mx_nw_info_cnf,
    parse_mx_nw_stats_cnf,
    parse_mx_status_ind,
    parse_qca_nw_info_cco,
    parse_qca_nw_info_cnf,
    parse_qca_nw_info_stations,
    parse_qca_nw_stats_cnf,
)

# Total budget for the rate hunt plus the info/role queries inside one
# discover() call. Locally nothing enforces a deadline, but the remote probe
# client aborts a /v1/discover request after REQUEST_TIMEOUT (30 s) and two
# failed polls flip every entity to "unavailable" (#9 M5). The fixed
# per-adapter fallback cascade ran 60+ s on a silent network with only three
# adapters. 18 s keeps the full worst case (≤5 s discovery preamble + budget
# + one 3 s window) below the client timeout. Phases are skipped only once
# nothing has answered the whole time — a network that answers returns
# earlier by design (found -> return), so it never reaches the tail.
DISCOVERY_RATE_BUDGET = 18.0


def _hfid_text(val: bytes) -> str:
    """HFID bytes as text, without control characters.

    Some Broadcom adapters answer the manufacturer HFID with a lone 0x02;
    that is not a model name and must not end up in the UI.
    """
    txt = val.decode("ascii", errors="ignore").strip("\x00").strip()
    return "".join(c for c in txt if " " <= c <= "~").strip()


#: Seconds after which model and firmware are asked for again.
DEVICE_INFO_MAX_AGE = 3600.0


class DiscoveryMixin:
    """Adapter discovery and PHY-rate collection."""

    def _new_dev(self, mac: str) -> dict:
        return {
            "mac": mac,
            "plcmac": mac,
            "model": "",
            "firmware_ver": "",
            "tx_rate": 0,
            "rx_rate": 0,
            "same_network": None,
        }

    def _note_link(self, responder: str, peer: str, tx: int, rx: int) -> None:
        """Record one directed link measurement responder→peer.

        NW_STATS-style confirms list the responder's PHY rate towards each
        peer station, so (responder, peer) pairs are real pairwise link data
        — the basis for the topology graph's edges.
        """
        if not responder or not peer or responder.upper() == peer.upper():
            return
        if tx <= 0 and rx <= 0:
            return
        self.plc_links[(responder.upper(), peer.upper())] = {
            "tx_rate": tx, "rx_rate": rx,
        }

    def _note_rate_sample(self, responder: str, peer: str,
                          tx_raw: int | None, rx_raw: int | None) -> None:
        """Record one parsed rate pair verbatim, for diagnostics.

        Called BEFORE the "is this a usable rate" filter, so a record that is
        dropped as a link rate - an AV2000 pairing reporting its rated
        capability with bit 11 set (#112) - still shows up in diagnostics.
        That is precisely the case that is impossible to diagnose from
        decoded output alone.
        """
        if tx_raw is None and rx_raw is None:
            return
        for direction, raw in (("tx", tx_raw), ("rx", rx_raw)):
            if raw is None:
                continue
            self.rate_samples.append({
                "responder": (responder or "").upper(),
                "peer": (peer or "").upper(),
                "direction": direction,
                "raw": f"0x{raw:04X}",
                "flag_nibble": f"0x{(raw >> 12) & 0xF:X}",
                "capability_bit": bool(raw & RATE_CAPABILITY_FLAG),
                "rate": decode_phy_rate(raw),
            })

    def _annotate_capabilities(self, devices: dict[str, dict]) -> None:
        """Attach capability hints per adapter for diagnostics."""
        for mac, dev in devices.items():
            cs = self._mac_chipset(mac)
            dev["chipset"] = cs if cs != "unknown" else self._chipset
            dev["capabilities"] = {
                "supports_standard_discovery": True,
                "supports_vendor_mx": cs in ("broadcom", "unknown"),
                "supports_vendor_qca": cs in ("qualcomm", "unknown"),
                "supports_rate_polling": (
                    dev.get("tx_rate", 0) > 0 or dev.get("rx_rate", 0) > 0
                ),
                "supports_led_control": mac.upper() in self._led_success_macs,
            }

    # ── Discovery ──────────────────────────────────────────

    @_locked
    def discover(self, timeout: float = 5.0) -> list[dict]:
        try:
            self._open_hpav()
            self._open_mx()
        except PermissionError:
            _LOGGER.error("HomePlug AV requires root or CAP_NET_RAW.")
            self._close()
            return []
        except OSError as e:
            _LOGGER.error("Cannot open raw socket: %s", e)
            self._close()
            return []

        try:
            devices: dict[str, dict] = {}
            self.plc_links = {}
            self.rate_samples = []

            # Step 1: CC_DISCOVER_LIST on 0x88E1 (works on ALL chipsets)
            frame = build_hpav_frame(BROADCAST_MAC, self._src_mac,
                                     CC_DISCOVER_LIST_REQ)
            for mmtype, src, data in self._send_recv(self._sock_hpav, frame, min(timeout, 3.0)):
                if mmtype == CC_DISCOVER_LIST_CNF:
                    # The Ethernet source that answered our broadcast is the
                    # adapter on this LAN, independent of PLC peer rates. This is
                    # positive local-membership evidence for QCA single-adapter
                    # setups and links whose partner is offline.
                    local_device = devices.setdefault(src, self._new_dev(src))
                    local_device["_local_responder"] = True
                    for sta in parse_discover_cnf(data):
                        m = sta["mac"]
                        devices.setdefault(m, self._new_dev(m))
                        # None means the protocol did not provide an affirmative
                        # membership result; never promote an unknown station.
                        devices[m]["same_network"] = sta.get("same_network")
                        devices[m]["tei"] = sta.get("tei")
            _LOGGER.debug("CC_DISCOVER_LIST (0x88E1): %d devices", len(devices))

            # Step 2: MEDIAXTREAM Discover on 0x8912 (Broadcom only)
            frame = build_mx_frame(BROADCAST_MAC, self._src_mac, MX_DISCOVER_REQ,
                                   seq=self._next_seq())
            for mmtype, src, data in self._send_recv(self._sock_mx, frame, 2.0):
                if mmtype == MX_DISCOVER_CNF:
                    self._chipset = "broadcom"
                    self._mark_chipset(src, "broadcom")
                    devices.setdefault(src, self._new_dev(src))
                    devices[src]["_broadcom_discovered"] = True
                    info = parse_mx_discover_cnf(data)
                    if info:
                        if info.get("hfid"):
                            devices[src]["model"] = info["hfid"]
                        devices[src]["_interface"] = info.get("interface", "")
                    _LOGGER.debug("MX Discover: %s iface=%s hfid=%s",
                                  src,
                                  info.get("interface") if info else "?",
                                  info.get("hfid") if info else "?")

            if self._chipset == "broadcom":
                _LOGGER.info("Broadcom chipset detected (BCM60xxx)")
            else:
                _LOGGER.info("No MEDIAXTREAM responses; trying Qualcomm path")

            # Steps 3-5 run against one shared budget so a single discover() can
            # never outlast the remote probe's client timeout (#9 M5).
            deadline = time.monotonic() + DISCOVERY_RATE_BUDGET
            # Step 3: Get TX/RX rates
            self._fetch_rates(devices, deadline)

            # Step 4: Get firmware/model info
            self._fetch_device_info(devices, deadline)

            # Step 5: Network role (CCo MAC) for the topology graph
            self._fetch_network_roles(devices, deadline)
            self._annotate_capabilities(devices)

            _LOGGER.info("HomePlug AV: %d adapters (chipset=%s)",
                         len(devices), self._chipset)
            for m, d in devices.items():
                _LOGGER.debug("  %s  TX=%d RX=%d  FW=%s  Model=%s",
                              m, d.get("tx_rate", 0), d.get("rx_rate", 0),
                              d.get("firmware_ver", ""), d.get("model", ""))
            return list(devices.values())
        finally:
            self._close()

    # ── Passive Rate Monitoring ─────────────────────────────

    @_locked
    def get_passive_rates(self, timeout: float = 6.0) -> dict[str, dict[str, int]]:
        """Listen passively for 0x6046 status indications (Broadcom).

        The adapter broadcasts TX/RX rates every 2-5 seconds.
        Returns {mac: {"tx_rate": int, "rx_rate": int}}.
        """
        try:
            self._open_mx()
        except (PermissionError, OSError) as e:
            _LOGGER.debug("Cannot open MX socket for passive rates: %s", e)
            return {}

        rates: dict[str, dict[str, int]] = {}
        try:
            for mmtype, src, data in self._listen(self._sock_mx, timeout):
                if mmtype == MX_STATUS_IND:
                    info = parse_mx_status_ind(data)
                    if info and (info["tx_rate"] > 0 or info["rx_rate"] > 0):
                        rates[info["mac"]] = {
                            "tx_rate": info["tx_rate"],
                            "rx_rate": info["rx_rate"],
                        }
                        _LOGGER.debug("0x6046 passive: %s TX=%d RX=%d",
                                      info["mac"], info["tx_rate"], info["rx_rate"])
        finally:
            self._close()
        return rates

    # ── Rate Fetching ─────────────────────────────────────

    @staticmethod
    def _mirror_link_rate(devices: dict, responder: str, peer: str,
                          tx: int, rx: int) -> None:
        """A PLC link rate belongs to both endpoints.

        NW_STATS lists only the peer station, so the responding adapter would
        otherwise show 0. In a typical 2-adapter setup that means only one
        device reports a speed. Mirror the rate onto the responder too (only if
        it has none yet, so a directly reported rate always wins).
        """
        if responder and peer and responder != peer and responder in devices:
            d = devices[responder]
            if d.get("tx_rate", 0) == 0 and d.get("rx_rate", 0) == 0:
                d["tx_rate"] = tx
                d["rx_rate"] = rx

    @staticmethod
    def _budget_left(deadline: float | None) -> bool:
        """True while the discovery budget still has room (None = no budget)."""
        return deadline is None or time.monotonic() < deadline

    def _fetch_rates(self, devices: dict, deadline: float | None = None) -> bool:
        found = False

        # Note: even a single adapter can report its own PHY rate to other
        # peers on the powerline (e.g. passive 0x6046 status indications,
        # or NW_STATS if it has ever linked). So we always attempt.

        # ── Q: Qualcomm VS_NW_INFO (0xA038) — the correct QCA rate/topology MME.
        # The QCA7420 answers this (confirmed via Diagnose); the old 0xA048 does
        # not. If an adapter replies, this is a Qualcomm network: read the PHY
        # rates here and SKIP the slow Broadcom (0x8912) methods below — they
        # only time out (~40s) on a QCA network.
        _LOGGER.debug("Trying QCA VS_NW_INFO (0xA038) on 0x88E1...")
        qca = False
        macs = list(devices.keys())
        for mac in macs:
            if not self._budget_left(deadline):
                break
            dst = mac_to_bytes(mac)
            frame = build_qca_frame(dst, self._src_mac, VS_NW_INFO_REQ)
            for mmtype, src, data in self._send_recv(
                    self._sock_hpav, frame, 1.5, expected_src=mac,
                    stop_on=frozenset((VS_NW_INFO_CNF,))):
                if mmtype == VS_NW_INFO_CNF:
                    self._chipset = "qualcomm"
                    self._mark_chipset(src, "qualcomm")
                    qca = True
                    # The confirm carries a station list: one entry per peer
                    # with that link's rates. Read it first — with more than two
                    # adapters the older "two 4-byte values at the end" reading
                    # lands on the second entry's padding and yields nothing
                    # (issue #108). Take the adapter's fastest link, which is
                    # the one its traffic actually rides on.
                    cco = parse_qca_nw_info_cco(data)
                    if cco and src in devices:
                        devices[src]["cco_mac"] = cco
                    peers = [m for m in devices if m != src]
                    per_peer = parse_qca_nw_info_stations(data, peers)
                    rates = None
                    if per_peer:
                        # Every pair is a real measurement — hand each one to
                        # the topology graph, or the slowest edge in a mesh
                        # never shows up (only each adapter's best link would).
                        for pmac, (ptx, prx) in per_peer.items():
                            self._note_link(src, pmac, ptx, prx)
                        peer, rates = max(per_peer.items(),
                                          key=lambda kv: kv[1][0] + kv[1][1])
                        _LOGGER.debug("VS_NW_INFO stations from %s: %s "
                                      "(using %s for the adapter's own rates)",
                                      src, per_peer, peer)
                    if rates is None:
                        rates = parse_qca_nw_info_cnf(data)
                    if rates and src in devices:
                        devices[src]["tx_rate"], devices[src]["rx_rate"] = rates
                        found = True
                        _LOGGER.info("VS_NW_INFO: %s TX=%d RX=%d",
                                     src, rates[0], rates[1])
        if qca:
            # Adapters that did NOT answer QCA may be Broadcom (e.g. an AV1000
            # next to AV500s). Only take the pure-QCA shortcut if EVERY adapter is
            # QCA; a mixed network falls through to the Broadcom rate methods below
            # (whose unicast loops skip the QCA adapters, so no extra timeout).
            non_qca = [m for m in devices if self._mac_chipset(m) != "qualcomm"]
            if not non_qca:
                # Pure QCA. In a 2-adapter link the rate is symmetric: a
                # VS_NW_INFO reply often reports only one direction, so fill each
                # 0 from the peer's complementary value (both ends then agree).
                if len(devices) == 2:
                    ms = list(devices)
                    a, b = devices[ms[0]], devices[ms[1]]
                    ab = a.get("tx_rate", 0) or b.get("rx_rate", 0)
                    ba = a.get("rx_rate", 0) or b.get("tx_rate", 0)
                    if ab or ba:
                        a["tx_rate"], a["rx_rate"] = ab, ba
                        b["tx_rate"], b["rx_rate"] = ba, ab
                        found = True
                if not found:
                    _LOGGER.info(
                        "QCA VS_NW_INFO answered but no PHY rate parsed "
                        "(idle link or unconfirmed layout). Use Diagnose for raw bytes.")
                return found
            # Mixed network: do NOT apply the QCA symmetric mirror — it would
            # guess a rate for the non-QCA adapter and then block its real
            # NW_STATS reading, leaving the two ends inconsistent (one stuck at
            # 0 Mbit/s). Fall through so NW_STATS fills the link rate on both ends.
            _LOGGER.debug("Mixed network: %d non-QCA adapter(s) — also trying "
                          "Broadcom rate methods", len(non_qca))

        # ── A: MX NW_STATS (0xA02C) — primary Broadcom rate method ──
        # This is the dedicated PHY rate request for Broadcom chipsets.
        # Unicast to each adapter, then broadcast as fallback.
        _LOGGER.debug("Trying MX NW_STATS (0xA02C) unicast...")
        for mac in list(devices.keys()):
            if not self._budget_left(deadline):
                break
            if self._mac_chipset(mac) == "qualcomm":
                continue  # QCA adapter — answered VS_NW_INFO, skip MEDIAXTREAM
            dst = mac_to_bytes(mac)
            frame = build_mx_frame(dst, self._src_mac,
                                   MX_NW_STATS_REQ,
                                   seq=self._next_seq())
            for mmtype, src, data in self._send_recv(
                    self._sock_mx, frame, 2.0):
                if mmtype == MX_NW_STATS_CNF:
                    self._chipset = "broadcom"
                    self._mark_chipset(src, "broadcom")
                    for sta in parse_mx_nw_stats_cnf(data):
                        m = sta["mac"]
                        tx = sta.get("tx_rate", 0)
                        rx = sta.get("rx_rate", 0)
                        self._note_rate_sample(src, m, sta.get("tx_raw"),
                                               sta.get("rx_raw"))
                        if tx > 0 or rx > 0:
                            devices.setdefault(m, self._new_dev(m))
                            devices[m]["tx_rate"] = tx
                            devices[m]["rx_rate"] = rx
                            self._mirror_link_rate(devices, src, m, tx, rx)
                            self._note_link(src, m, tx, rx)
                            found = True
                            _LOGGER.info("NW_STATS unicast: "
                                         "%s TX=%d RX=%d", m, tx, rx)

        # ── P: Passive 0x6046 listening (Broadcom) ──
        # Some adapters broadcast rates every 2-5s and answer no query at all.
        # Listen only while a non-QCA adapter still has no rate, so a network
        # that answers does not pay the 2s window on every poll. This
        # comes before the slow fallbacks and ignores the budget on purpose:
        # on a silent network those fallbacks use up all of it, and an adapter
        # that only broadcasts would lose its rate.
        missing = [m for m, d in devices.items()
                   if self._mac_chipset(m) != "qualcomm"
                   and not (d.get("tx_rate") or d.get("rx_rate"))]
        if missing or not found:
            _LOGGER.debug("Trying passive 0x6046 listening (2s)...")
            for mmtype, src, data in self._listen(self._sock_mx, 2.0):
                if mmtype == MX_STATUS_IND:
                    info = parse_mx_status_ind(data)
                    if not info:
                        continue
                    m = info["mac"]
                    devices.setdefault(m, self._new_dev(m))
                    self._mark_chipset(m, "broadcom")  # 0x6046 is Broadcom-only
                    if devices[m].get("tx_rate") or devices[m].get("rx_rate"):
                        continue  # the live query is the better source
                    if info["tx_rate"] > 0 or info["rx_rate"] > 0:
                        devices[m]["tx_rate"] = info["tx_rate"]
                        devices[m]["rx_rate"] = info["rx_rate"]
                        found = True
                        self._chipset = "broadcom"
                        _LOGGER.info("0x6046 passive: %s TX=%d RX=%d",
                                     m, info["tx_rate"], info["rx_rate"])
            if found:
                return True

        if not found and not self._budget_left(deadline):
            # Budget spent: nothing has answered the whole time — the
            # remaining fallback phases only burn fixed windows (#9 M5).
            return found
        if not found:
            _LOGGER.debug("Trying MX NW_STATS (0xA02C) broadcast...")
            frame = build_mx_frame(BROADCAST_MAC, self._src_mac,
                                   MX_NW_STATS_REQ,
                                   seq=self._next_seq())
            for mmtype, src, data in self._send_recv(
                    self._sock_mx, frame, 3.0):
                if mmtype == MX_NW_STATS_CNF:
                    self._chipset = "broadcom"
                    for sta in parse_mx_nw_stats_cnf(data):
                        m = sta["mac"]
                        tx = sta.get("tx_rate", 0)
                        rx = sta.get("rx_rate", 0)
                        self._note_rate_sample(src, m, sta.get("tx_raw"),
                                               sta.get("rx_raw"))
                        if tx > 0 or rx > 0:
                            devices.setdefault(m, self._new_dev(m))
                            devices[m]["tx_rate"] = tx
                            devices[m]["rx_rate"] = rx
                            self._mirror_link_rate(devices, src, m, tx, rx)
                            self._note_link(src, m, tx, rx)
                            found = True
                            _LOGGER.info("NW_STATS broadcast: "
                                         "%s TX=%d RX=%d", m, tx, rx)

        if found:
            return True

        # ── B: MX LINK_STATS (0xA032) UNICAST — per-link rate query ──
        if not self._budget_left(deadline):
            # Budget spent: nothing has answered the whole time — the
            # remaining fallback phases only burn fixed windows (#9 M5).
            return found
        _LOGGER.debug("Trying MX LINK_STATS (0xA032) unicast...")
        for mac in list(devices.keys()):
            if not self._budget_left(deadline):
                break
            dst = mac_to_bytes(mac)
            frame = build_mx_frame(dst, self._src_mac,
                                   MX_LINK_STATS_REQ,
                                   seq=self._next_seq())
            for mmtype, src, data in self._send_recv(
                    self._sock_mx, frame, 2.0):
                if mmtype == MX_LINK_STATS_CNF:
                    self._chipset = "broadcom"
                    for sta in parse_mx_nw_stats_cnf(data):
                        m = sta["mac"]
                        tx = sta.get("tx_rate", 0)
                        rx = sta.get("rx_rate", 0)
                        self._note_rate_sample(src, m, sta.get("tx_raw"),
                                               sta.get("rx_raw"))
                        if tx > 0 or rx > 0:
                            devices.setdefault(m, self._new_dev(m))
                            devices[m]["tx_rate"] = tx
                            devices[m]["rx_rate"] = rx
                            self._note_link(src, m, tx, rx)
                            found = True
                            _LOGGER.info("LINK_STATS: "
                                         "%s TX=%d RX=%d", m, tx, rx)

        if found:
            return True

        # ── C: MX GET_STATION_INFO (0xA04C) UNICAST to each adapter ──
        if not self._budget_left(deadline):
            return found
        _LOGGER.debug("Trying MX GET_STATION_INFO (0xA04C) unicast...")
        for mac in list(devices.keys()):
            if not self._budget_left(deadline):
                break
            dst = mac_to_bytes(mac)
            frame = build_mx_frame(dst, self._src_mac,
                                   MX_GET_STATION_REQ,
                                   seq=self._next_seq())
            for mmtype, src, data in self._send_recv(
                    self._sock_mx, frame, 2.0):
                payload = data[ETH_HDR:min(len(data), ETH_HDR+80)]
                _LOGGER.debug("  STATION_INFO from %s: MME=0x%04X "
                              "hex=%s", src, mmtype, payload.hex())
                if mmtype == MX_GET_STATION_CNF:
                    if self._parse_station_rates(data, mac, devices):
                        found = True

        if found:
            return True

        # ── D: MX NW_INFO UNICAST (0xA028) per adapter ──
        if not self._budget_left(deadline):
            return found
        _LOGGER.debug("Trying MX NW_INFO (0xA028) UNICAST per adapter...")
        for mac in list(devices.keys()):
            if not self._budget_left(deadline):
                break
            dst = mac_to_bytes(mac)
            frame = build_mx_frame(
                dst, self._src_mac, MX_NW_INFO_REQ,
                seq=self._next_seq(),
                payload=b"\x00\x01")
            for mmtype, src, data in self._send_recv(
                    self._sock_mx, frame, 2.0):
                if mmtype == MX_NW_INFO_CNF:
                    self._chipset = "broadcom"
                    info = parse_mx_nw_info_cnf(data)
                    for sta in info.get("stations", []):
                        m = sta["mac"]
                        tx = sta.get("tx_rate", 0)
                        rx = sta.get("rx_rate", 0)
                        if tx > 0 or rx > 0:
                            devices.setdefault(m, self._new_dev(m))
                            devices[m]["tx_rate"] = tx
                            devices[m]["rx_rate"] = rx
                            self._note_link(src, m, tx, rx)
                            found = True
                            _LOGGER.info("NW_INFO unicast: "
                                         "%s TX=%d RX=%d", m, tx, rx)

        if found:
            return True

        # ── E: MX NW_INFO BROADCAST (0xA028) ──
        if not self._budget_left(deadline):
            return found
        _LOGGER.debug("Trying MX NW_INFO (0xA028) broadcast...")
        frame = build_mx_frame(
            BROADCAST_MAC, self._src_mac, MX_NW_INFO_REQ,
            seq=self._next_seq(), payload=b"\x00\x01")
        for mmtype, src, data in self._send_recv(self._sock_mx, frame, 3.0):
            if mmtype == MX_NW_INFO_CNF:
                self._chipset = "broadcom"
                info = parse_mx_nw_info_cnf(data)
                for sta in info.get("stations", []):
                    m = sta["mac"]
                    tx = sta.get("tx_rate", 0)
                    rx = sta.get("rx_rate", 0)
                    if tx > 0 or rx > 0:
                        devices.setdefault(m, self._new_dev(m))
                        devices[m]["tx_rate"] = tx
                        devices[m]["rx_rate"] = rx
                        self._note_link(src, m, tx, rx)
                        found = True

        if found:
            return True

        # ── F: Qualcomm VS_NW_STATS on 0x88E1 (fallback) ──
        if not self._budget_left(deadline):
            return found
        _LOGGER.debug("Trying QCA VS_NW_STATS (0xA048) on 0x88E1...")
        frame = build_qca_frame(BROADCAST_MAC, self._src_mac,
                                VS_NW_STATS_REQ)
        for mmtype, src, data in self._send_recv(
                self._sock_hpav, frame, 3.0):
            if mmtype == VS_NW_STATS_CNF:
                self._chipset = "qualcomm"
                for sta in parse_qca_nw_stats_cnf(data):
                    m = sta["mac"]
                    if m in devices:
                        devices[m]["tx_rate"] = sta["tx_rate"]
                        devices[m]["rx_rate"] = sta["rx_rate"]
                        self._note_link(src, m, sta["tx_rate"], sta["rx_rate"])
                        found = True
            elif mmtype not in (0x6046, CC_DISCOVER_LIST_REQ,
                                0xA000):
                _LOGGER.debug("  QCA resp: 0x%04X from %s",
                              mmtype, src)

        if not found:
            num_devs = len(devices)
            if num_devs <= 1:
                _LOGGER.debug(
                    "No TX/RX rates (chipset=%s, %d adapter). "
                    "Rates require at least 2 paired adapters with active PLC link.",
                    self._chipset, num_devs)
            else:
                _LOGGER.info(
                    "No TX/RX rates obtained (chipset=%s, %d adapters). "
                    "Adapters may be idle or firmware does not expose rates. "
                    "Use Diagnose button for raw protocol analysis.",
                    self._chipset, num_devs)
        return found

    def _parse_station_rates(self, data: bytes, queried_mac: str,
                              devices: dict) -> bool:
        """Try to parse PHY rates from GET_STATION_INFO.CNF (0xA081).

        The format is undocumented. Look for MAC addresses of known
        devices followed by rate-like 16-bit values.
        """
        off = ETH_HDR + MX_MME_HDR
        payload = data[off:] if len(data) > off else b""
        _LOGGER.debug("STATION_INFO payload (%d bytes): %s",
                      len(payload), payload[:60].hex())
        found = False
        # Scan for any known MAC in the payload
        for mac in list(devices.keys()):
            mac_bytes = mac_to_bytes(mac)
            idx = payload.find(mac_bytes)
            if idx >= 0 and idx + 10 <= len(payload):
                # Try 16-bit LE rates after the MAC
                tx = struct.unpack("<H", payload[idx+6:idx+8])[0]
                rx = struct.unpack("<H", payload[idx+8:idx+10])[0]
                if 1 < tx < 3000 and 1 < rx < 3000:
                    devices[mac]["tx_rate"] = tx
                    devices[mac]["rx_rate"] = rx
                    _LOGGER.info("STATION_INFO: %s TX=%d RX=%d",
                                 mac, tx, rx)
                    found = True
                else:
                    _LOGGER.debug(
                        "STATION_INFO: found %s at offset %d "
                        "but values TX=%d RX=%d look wrong",
                        mac, idx, tx, rx)
        return found

    # ── Network Roles (CCo detection) ─────────────────────

    def _fetch_network_roles(self, devices: dict, deadline: float | None = None) -> None:
        """Learn each network's Central Coordinator via MX NW_INFO (0xA028).

        The confirm's network block carries the CCo MAC, which the topology
        graph uses to mark the root adapter. Queried once per adapter per
        session — roles only change on re-pairing or power cycling, and the
        unicast times out on adapters that don't implement the MME.
        Qualcomm-only adapters don't answer 0x8912 at all, so they are
        skipped; their role stays unknown.
        """
        for mac in list(devices.keys()):
            if not self._budget_left(deadline):
                # Not marked attempted: the next poll retries (#9 M5).
                break
            if self._mac_chipset(mac) == "qualcomm":
                continue
            if mac in self._roles_attempted:
                # Keep the previously learned value visible on the fresh dict.
                continue
            self._roles_attempted.add(mac)
            dst = mac_to_bytes(mac)
            frame = build_mx_frame(dst, self._src_mac, MX_NW_INFO_REQ,
                                   seq=self._next_seq(), payload=b"\x00\x01")
            for mmtype, src, data in self._send_recv(self._sock_mx, frame, 1.5):
                if mmtype != MX_NW_INFO_CNF:
                    continue
                info = parse_mx_nw_info_cnf(data)
                # Without the documented status byte only a single announced
                # network is certainly the adapter's own (its CCo sits at the
                # same offset in both layouts). With several, a cut answer
                # would supply a neighbour's or a misaligned MAC (#34).
                single = info.get("num_networks") == 1
                for nw in info.get("networks", []):
                    status = nw.get("status")
                    if status or (status is None and not single):
                        continue  # not joined: a neighbour's network in range
                    cco = (nw.get("cco_mac") or "").upper()
                    if cco and cco != "00:00:00:00:00:00":
                        self._cco_by_mac[src.upper()] = cco
                        _LOGGER.debug("NW_INFO roles: %s reports CCo=%s",
                                      src, cco)
        for mac, dev in devices.items():
            cco = self._cco_by_mac.get(mac.upper())
            if cco:
                dev["cco_mac"] = cco

    # ── Device Info ───────────────────────────────────────

    def _fetch_device_info(self, devices: dict, deadline: float | None = None):
        """Fill in model and firmware, reusing answers of earlier polls.

        Every poll starts from empty device dicts. A recent answer is reused
        instead of queried again. After DEVICE_INFO_MAX_AGE the adapter is
        asked again, so a firmware update shows up without a restart; if it
        stays silent then, the last known values remain.
        """
        cache = self._device_info_cache
        now = time.monotonic()
        reused = set()
        for mac, dev in devices.items():
            known = cache.get(mac)
            if known and now - known["at"] < DEVICE_INFO_MAX_AGE:
                reused.add(mac)
                self._reuse_device_info(dev, known)
        self._query_device_info(devices, deadline)
        for mac, dev in devices.items():
            known = cache.get(mac)
            if dev.get("firmware_ver"):
                cache[mac] = {
                    "at": known["at"] if mac in reused else now,
                    "firmware_ver": dev["firmware_ver"],
                    "model": dev.get("model") or (known or {}).get("model", ""),
                }
            if known:
                self._reuse_device_info(dev, known)

    @staticmethod
    def _reuse_device_info(dev: dict, known: dict) -> None:
        for key in ("model", "firmware_ver"):
            if not dev.get(key) and known.get(key):
                dev[key] = known[key]

    def _query_device_info(self, devices: dict, deadline: float | None = None):
        for mac in list(devices.keys()):
            # Firmware/model rarely change and the queries are slow (and time
            # out on adapters that don't answer). Try each adapter only once
            # per session instead of every poll.
            dev = devices[mac]
            if uses_1220e_checks(mac) and self._mac_chipset(mac) != "broadcom":
                if (dev.get("_local_responder") or dev.get("same_network") is True
                        or (dev.get("tx_rate") or 0) > 0 or (dev.get("rx_rate") or 0) > 0):
                    identify(self, mac, dev, deadline)
                continue
            if (mac in self._info_attempted and dev.get("firmware_ver")
                    and (dev.get("model")
                         or self._mac_chipset(mac) != "broadcom")):
                continue
            if not self._budget_left(deadline):
                # Not marked attempted: the next poll retries (#9 M5).
                break
            self._info_attempted.add(mac)
            dst = mac_to_bytes(mac)
            cs = self._mac_chipset(mac)

            if cs in ("broadcom", "unknown"):
                # MX Get Parameter: Manufacturer HFID
                if not devices[mac].get("model"):
                    frame = build_mx_frame(
                        dst, self._src_mac, MX_GET_PARAM_REQ,
                        seq=self._next_seq(),
                        payload=struct.pack("<H", PARAM_MANUFACTURER_HFID))
                    for mmtype, src, data in self._send_recv(
                            self._sock_mx, frame, 1.5):
                        if mmtype == MX_GET_PARAM_CNF:
                            val = parse_mx_get_param_cnf(data)
                            hfid = _hfid_text(val)
                            if hfid:
                                devices[mac]["model"] = hfid
                                _LOGGER.debug("MX HFID %s: %s", mac, hfid)

                # MX Get Parameter: User HFID (firmware/name)
                if not devices[mac].get("firmware_ver"):
                    frame = build_mx_frame(
                        dst, self._src_mac, MX_GET_PARAM_REQ,
                        seq=self._next_seq(),
                        payload=struct.pack("<H", PARAM_USER_HFID))
                    for mmtype, src, data in self._send_recv(
                            self._sock_mx, frame, 1.5):
                        if mmtype == MX_GET_PARAM_CNF:
                            val = parse_mx_get_param_cnf(data)
                            ver = _hfid_text(val)
                            if ver:
                                devices[mac]["firmware_ver"] = ver

            if cs in ("qualcomm", "unknown"):
                # QCA VS_SW_VER: try the usual MMV 1 first. Only if the adapter
                # is completely silent do we retry MMV 0 (unfragmented); a
                # confirmation on MMV 1, even one with an unusable version body,
                # must not trigger an extra request.
                if not devices[mac].get("firmware_ver"):
                    status, ver = query_qca_info(
                        self, mac, VS_SW_VER_REQ, 1, deadline)
                    if status == "silent":
                        status, ver = query_qca_info(
                            self, mac, VS_SW_VER_REQ, 0, deadline)
                    if ver:
                        devices[mac]["firmware_ver"] = ver
                        # Let FritzMixin recognise AVM "Custom" firmware
                        # (e.g. "...-CS") on AVM OUIs we don't list.
                        self.note_firmware(mac, ver)
