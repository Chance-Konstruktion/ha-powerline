"""Privacy-safe downloadable diagnostics for Powerline Network."""

from __future__ import annotations

import hashlib
import hmac
import os
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_RAW_FRAMES, DEFAULT_RAW_FRAMES, DOMAIN
from .homeplug.parsers import mx_nw_record_size
from .membership import device_membership

# async_redact_data applies these keys recursively, including inside config
# entries and raw protocol samples. Topology and poll records are also rebuilt
# below, because MACs can occur as values or dictionary keys, not only as
# values under a key named "mac".
TO_REDACT = {
    "mac",
    "plcmac",
    "cco_mac",
    "source_mac",
    "destination_mac",
    "responder",
    "peer",
    "ip",
    "ip_addr",
    "ip_address",
    "ipv4",
    "ipv6",
    "host",
    "hostname",
    "interface",
    "url",
    "probe_url",
    "token",
    "probe_token",
    "access_token",
    "api_key",
    "apikey",
    "password",
    "passwd",
    "secret",
    "key",
    "serial",
    "serial_number",
    "serialnumber",
    "username",
    "email",
    "address",
    "latitude",
    "longitude",
    "location",
    "name",
    "alias",
}

MAX_POLL_HISTORY = 20
MAX_RATE_SAMPLES = 200




def _collect_raw_frame_secrets(value: Any, key: str = "") -> set[bytes]:
    """Collect known network identifiers and keys for dump-local masking."""
    found: set[bytes] = set()
    secret_keys = {
        "nid", "network_id", "network_identifier", "nmk", "dak",
        "network_key", "networkkey", "network_password", "network_passphrase",
        "password", "passphrase",
    }
    if isinstance(value, dict):
        for child_key, child in value.items():
            found.update(_collect_raw_frame_secrets(child, str(child_key).lower()))
    elif isinstance(value, (list, tuple, set)):
        for child in value:
            found.update(_collect_raw_frame_secrets(child, key))
    elif key in secret_keys:
        if isinstance(value, bytes) and 7 <= len(value) <= 64:
            found.add(value)
        elif isinstance(value, str):
            text = value.strip().replace(":", "").replace("-", "")
            if 14 <= len(text) <= 128 and len(text) % 2 == 0:
                try:
                    found.add(bytes.fromhex(text))
                except ValueError:
                    pass
            elif 8 <= len(value.encode("utf-8")) <= 64:
                found.add(value.encode("utf-8"))
    return found


def _dump_pseudonym(value: bytes, salt: bytes, domain: bytes) -> bytes:
    """Create a stable-within-this-export pseudonym of exactly the input length."""
    output = bytearray()
    counter = 0
    while len(output) < len(value):
        output.extend(
            hmac.new(
                salt,
                b"powerline-diagnostics-rohrahmen-v1\x00"
                + domain
                + counter.to_bytes(4, "big")
                + value,
                hashlib.sha256,
            ).digest()
        )
        counter += 1
    return bytes(output[:len(value)])


def _safe_raw_frames(
    hp: Any,
    ids: dict[str, str],
    sensitive_sources: list[Any],
) -> dict[str, Any]:
    """Export bounded response samples with frame-layout-aware MAC/NID masking."""
    snapshot = getattr(hp, "raw_frame_snapshot", None)
    if not callable(snapshot):
        return {"frames_by_adapter": {}, "frame_count": 0, "redactions": []}

    salt = os.urandom(32)
    secrets: set[bytes] = set()
    for source in sensitive_sources:
        secrets.update(_collect_raw_frame_secrets(source))
    known_macs: set[bytes] = set()
    for mac in ids:
        try:
            raw_mac = bytes.fromhex(mac.replace(":", "").replace("-", ""))
        except (AttributeError, ValueError):
            continue
        if len(raw_mac) == 6:
            known_macs.add(raw_mac)

    frames_by_adapter: dict[str, list[dict[str, Any]]] = {}
    redactions: set[str] = set()

    for item in snapshot():
        if not isinstance(item, dict):
            continue
        frame = item.get("frame")
        if not isinstance(frame, (bytes, bytearray)) or len(frame) < 17:
            continue
        original = bytes(frame)
        ethertype = int.from_bytes(original[12:14], "big")
        mmv = original[14]
        mmtype = int.from_bytes(original[15:17], "little")
        source_mac = ":".join(f"{part:02X}" for part in original[6:12])
        adapter_id = ids.get(source_mac, "unknown_adapter")
        safe = bytearray(original)

        # Aliases are numbered independently per frame and reused within it,
        # preserving equality relationships without stable cross-export IDs.
        mac_aliases: dict[bytes, bytes] = {}
        nid_aliases: dict[bytes, bytes] = {}

        def mac_alias(value: bytes) -> bytes:
            if value not in mac_aliases:
                number = len(mac_aliases) + 1
                pseudo = bytearray(
                    _dump_pseudonym(value, salt, b"frame-mac-" + number.to_bytes(2, "big"))
                )
                pseudo[0] = (pseudo[0] & 0xFC) | 0x02
                mac_aliases[value] = bytes(pseudo)
            return mac_aliases[value]

        def nid_alias(value: bytes) -> bytes:
            if value not in nid_aliases:
                number = len(nid_aliases) + 1
                nid_aliases[value] = _dump_pseudonym(
                    value, salt, b"frame-nid-" + number.to_bytes(2, "big")
                )
            return nid_aliases[value]

        def mask_mac(offset: int) -> None:
            if offset >= 0 and offset + 6 <= len(original):
                value = original[offset:offset + 6]
                safe[offset:offset + 6] = mac_alias(value)

        def mask_nid(offset: int) -> None:
            if offset >= 0 and offset + 7 <= len(original):
                value = original[offset:offset + 7]
                safe[offset:offset + 7] = nid_alias(value)

        # Ethernet addresses are present on every captured frame, including
        # host and neighbouring stations not known to the coordinator.
        mask_mac(0)
        mask_mac(6)
        redactions.add("Ethernet destination/source MACs")
        redactions.add("Ethernet and embedded MAC addresses")

        if ethertype == 0x88E1 and mmv == 1 and mmtype == 0x0015:
            # CC_DISCOVER_LIST.CNF: count at 19; 12-byte station records,
            # with station MAC at the start of each record (parser contract).
            if len(original) > 19:
                count = original[19]
                offset = 20
                for index in range(count):
                    if offset + 12 > len(original):
                        break
                    mask_mac(offset)
                    # Preserve the record boundary and station MAC alias, but
                    # anonymize all other station fields. A firmware-specific
                    # NID or address embedded in this reserved area must not
                    # survive merely because its exact offset is unknown.
                    safe[offset + 6:offset + 12] = _dump_pseudonym(
                        original[offset + 6:offset + 12],
                        salt,
                        b"hpav-discover-record-" + index.to_bytes(2, "big"),
                    )
                    offset += 12
                if offset < len(original):
                    # Some firmware appends extra network metadata after the
                    # counted station records; do not export an unknown tail.
                    safe[offset:] = _dump_pseudonym(
                        original[offset:], salt, b"hpav-discover-tail"
                    )
                    redactions.add("CC_DISCOVER_LIST opaque station-list tail")
                redactions.add("CC_DISCOVER_LIST station MACs")

        elif ethertype == 0x8912 and mmv == 2 and mmtype == 0x6046:
            # Status indication has eight documented status/rate bytes. Keep
            # those; pseudonymize any firmware-specific extension as opaque.
            if len(original) > 31:
                safe[31:] = _dump_pseudonym(original[31:], salt, b"mx-status-extension")
                redactions.add("MEDIAXTREAM status extension")
            redactions.add("MEDIAXTREAM status Ethernet MACs")

        elif ethertype == 0x8912 and mmv == 2 and mmtype == 0xA029:
            # §3 PROTOCOL.md: payload[0] is network count, followed by records
            # of 19 (some firmware: 17) bytes that start with NID(7), SNID,
            # TEI, role, CCo MAC(6). The backup CCo MACs are part of the tail.
            if len(original) > 23:
                count = original[23]
                record_size = mx_nw_record_size(original[23:])
                offset = 24
                for _ in range(count):
                    if offset + record_size > len(original):
                        break
                    mask_nid(offset)
                    mask_mac(offset + 10)
                    offset += record_size
                if offset < len(original):
                    # A029 may append firmware-specific data after the counted
                    # network records: station lists whose entry size varies
                    # between 13, 15, and 17 bytes across firmware, or unknown
                    # extension fields. Parsing with a guessed entry size has
                    # already been shown to leave plaintext MAC bytes behind,
                    # so the complete remainder is treated as opaque.
                    safe[offset:] = _dump_pseudonym(
                        original[offset:], salt, b"mx-nw-info-tail"
                    )
                    redactions.add("MEDIAXTREAM A029 opaque station-list tail")
                redactions.add("Broadcom NID")
                redactions.add("MEDIAXTREAM A029 network NIDs and station MACs")

        elif ethertype == 0x8912 and mmv == 2 and mmtype in (0xA02D, 0xA033):
            # Network Stats / Link Stats: count followed by 10-byte records
            # (MAC(6), TX(2 LE), RX(2 LE)). Mask any firmware extension too.
            if len(original) > 23:
                count = original[23]
                offset = 24
                for _ in range(count):
                    if offset + 10 > len(original):
                        break
                    mask_mac(offset)
                    offset += 10
                if offset < len(original):
                    safe[offset:] = _dump_pseudonym(
                        original[offset:], salt, b"mx-station-stats-tail"
                    )
                    redactions.add("MEDIAXTREAM station-stat opaque tail")
                redactions.add("MEDIAXTREAM station-stat MACs")

        elif ethertype == 0x8912 and mmv == 2 and mmtype == 0xA04D:
            # Station Info confirmation: three-byte response prefix, MAC(6),
            # then two 16-bit rate values. Preserve those fields, but never
            # export firmware-specific bytes after the documented rate pair.
            if len(original) >= 32:
                mask_mac(26)
                if len(original) > 36:
                    safe[36:] = _dump_pseudonym(
                        original[36:], salt, b"mx-station-info-tail"
                    )
                    redactions.add("MEDIAXTREAM Station Info opaque tail")
                redactions.add("MEDIAXTREAM Station Info MAC")

        elif ethertype == 0x8912 and mmv == 2 and mmtype == 0xA05D:
            # Get Parameter values can carry NIDs, NMKs or other private
            # settings depending on the requested parameter ID.
            if len(original) > 23:
                safe[23:] = _dump_pseudonym(
                    original[23:], salt, b"mx-get-param-value"
                )
                redactions.add("MEDIAXTREAM Get Parameter value")

        elif ethertype == 0x88E1 and mmv == 1 and mmtype == 0xA031:
            # QCA link-stats records are firmware-specific and contain station
            # MACs/identifiers; treat the whole payload as opaque.
            if len(original) > 22:
                safe[22:] = _dump_pseudonym(
                    original[22:], salt, b"qca-link-stats"
                )
                redactions.add("QCA link-stats payload")

        elif ethertype == 0x88E1 and mmv == 1 and mmtype == 0xA049:
            # QCA NW_STATS: OUI(3), count, then 10-byte station records.
            if len(original) > 22:
                count = original[22]
                offset = 23
                for _ in range(count):
                    if offset + 10 > len(original):
                        break
                    mask_mac(offset)
                    offset += 10
                if offset < len(original):
                    safe[offset:] = _dump_pseudonym(
                        original[offset:], salt, b"qca-nw-stats-tail"
                    )
                    redactions.add("QCA NW_STATS opaque tail")
                redactions.add("QCA NW_STATS station MACs")

        elif ethertype == 0x88E1 and mmv == 1 and mmtype == 0xA075:
            # NW_INFO_STATS has no stable field map across firmware revisions;
            # pseudonymize its full QCA payload, preserving length and header.
            if len(original) > 22:
                safe[22:] = _dump_pseudonym(original[22:], salt, b"qca-nw-info-stats")
                redactions.add("QCA NW_INFO_STATS opaque payload")

        elif ethertype == 0x88E1 and mmv == 1 and mmtype == 0xA039:
            # Firmware revisions move QCA network-info fields; mask its payload.
            if len(original) > 22:
                safe[22:] = _dump_pseudonym(original[22:], salt, b"qca-network-info")
                redactions.add("QCA network-info payload")

        elif ethertype == 0x88E1 and mmv == 0 and mmtype == 0xA0B1:
            # PIB module reads may include NMK/DAK bytes; never export contents.
            if len(original) > 20:
                safe[20:] = _dump_pseudonym(original[20:], salt, b"qca-PIB-data")
                redactions.add("QCA PIB data/key material")

        # Also remove known adapters and network keys from any other response
        # layouts. Reuse this frame's aliases, so repeated values stay equal.
        for value in known_macs:
            if value in bytes(safe):
                safe = bytearray(bytes(safe).replace(value, mac_alias(value)))
        for secret in secrets:
            if secret and secret in bytes(safe):
                safe = bytearray(
                    bytes(safe).replace(
                        secret, _dump_pseudonym(secret, salt, b"network-secret")
                    )
                )
                redactions.add("Known NID/network keys")

        frames_by_adapter.setdefault(adapter_id, []).append(
            {
                "captured_at": item.get("timestamp"),
                "ethertype": f"0x{ethertype:04X}",
                "mmv": mmv,
                "mmtype": f"0x{mmtype:04X}",
                "frame_hex": bytes(safe).hex(),
            }
        )

    for rows in frames_by_adapter.values():
        del rows[:-32]
    return {
        "frames_by_adapter": frames_by_adapter,
        "frame_count": sum(len(rows) for rows in frames_by_adapter.values()),
        "redactions": sorted(redactions),
    }


def _integration_version(hass: HomeAssistant) -> str | None:
    """Version of the loaded integration, without file I/O on the event loop.

    Diagnostics runs on the loop; reading manifest.json there is blocking
    file I/O, so the version comes from the already-loaded integration object
    instead (#12, same pattern as spatial._integration_version).
    """
    try:
        from homeassistant.loader import async_get_loaded_integration

        version = async_get_loaded_integration(hass, DOMAIN).version
    except Exception:  # noqa: BLE001 - cosmetics must never break diagnostics
        return None
    return str(version) if version is not None else None


def _identity(value: Any) -> str | None:
    """Canonicalise an identity for use only inside this diagnostic export."""
    if value is None:
        return None
    text = str(value).strip().upper()
    return text or None


def _adapter_ids(
    devices: dict[str, Any],
    topology: dict[str, Any],
    polls: list[dict[str, Any]],
    plc_links: Any,
) -> dict[str, str]:
    """Map hardware identifiers to anonymous, dump-local adapter IDs."""
    macs: set[str] = {_identity(mac) for mac in devices if _identity(mac)}
    for node in topology.get("nodes", []) if isinstance(topology, dict) else []:
        if isinstance(node, dict) and (mac := _identity(node.get("mac"))):
            macs.add(mac)
    for poll in polls:
        for device in poll.get("devices", []) if isinstance(poll, dict) else []:
            if isinstance(device, dict) and (mac := _identity(device.get("mac"))):
                macs.add(mac)
    if isinstance(plc_links, dict):
        for pair in plc_links:
            if isinstance(pair, (tuple, list)):
                macs.update(mac for part in pair if (mac := _identity(part)))
    return {mac: f"adapter_{index:02d}" for index, mac in enumerate(sorted(macs), 1)}


def _adapter_id(value: Any, ids: dict[str, str]) -> str | None:
    identity = _identity(value)
    return ids.get(identity) if identity else None


def _safe_adapters(
    devices: dict[str, Any], ids: dict[str, str], default_chipset: Any
) -> list[dict[str, Any]]:
    """Project adapter data onto fields useful for debugging and safe to share."""
    result: list[dict[str, Any]] = []
    for mac, device in sorted(devices.items()):
        if not isinstance(device, dict):
            continue
        result.append(
            {
                "id": _adapter_id(mac, ids),
                "model": device.get("model") or "",
                "firmware": device.get("firmware_ver") or device.get("firmware") or "",
                "chipset": device.get("chipset") or default_chipset or "unknown",
                "tx_rate": device.get("tx_rate", 0),
                "rx_rate": device.get("rx_rate", 0),
                "online": bool(device.get("_online", device.get("online", True))),
                "role": device.get("role") or "",
                "same_network": device.get("same_network"),
                "membership": device_membership(device),
                "capability": device.get("capability"),
                "capabilities": device.get("capabilities")
                if isinstance(device.get("capabilities"), dict)
                else {},
            }
        )
    return result


def _safe_edge(edge: Any, ids: dict[str, str]) -> dict[str, Any] | None:
    """Copy an edge without exposing its source or destination MAC."""
    if not isinstance(edge, dict):
        return None
    source = _adapter_id(edge.get("source"), ids)
    destination = _adapter_id(edge.get("destination"), ids)
    if source is None or destination is None:
        return None
    return {
        "source": source,
        "destination": destination,
        "tx_phy_rate": edge.get("tx_phy_rate", 0),
        "rx_phy_rate": edge.get("rx_phy_rate", 0),
        "average_rate": edge.get("average_rate", 0),
        "link_quality": edge.get("link_quality"),
        "estimated": bool(edge.get("estimated", False)),
        "timestamp": edge.get("timestamp"),
    }


def _safe_topology(topology: Any, ids: dict[str, str]) -> dict[str, Any]:
    """Return topology and analysis with all hardware addresses pseudonymised."""
    if not isinstance(topology, dict):
        topology = {}
    nodes: list[dict[str, Any]] = []
    for node in topology.get("nodes", []):
        if not isinstance(node, dict):
            continue
        adapter_id = _adapter_id(node.get("mac"), ids)
        if adapter_id is None:
            continue
        nodes.append(
            {
                "id": adapter_id,
                "model": node.get("model") or "",
                "manufacturer": node.get("manufacturer") or "",
                "firmware": node.get("firmware") or "",
                "chipset": node.get("chipset") or "",
                "role": node.get("role") or "",
                "online": bool(node.get("online", True)),
                "same_network": node.get("same_network"),
                "membership": node.get("membership") or "unknown",
                "last_update": node.get("last_update"),
            }
        )

    edges = [
        safe_edge
        for edge in topology.get("edges", [])
        if (safe_edge := _safe_edge(edge, ids)) is not None
    ]
    analysis_source = topology.get("analysis")
    if not isinstance(analysis_source, dict):
        analysis_source = {}
    analysis = {
        "worst_link": _safe_edge(analysis_source.get("worst_link"), ids),
        "best_adapter": _adapter_id(analysis_source.get("best_adapter"), ids),
        "offline_adapters": [
            adapter_id
            for item in analysis_source.get("offline_adapters", [])
            if (adapter_id := _adapter_id(item, ids)) is not None
        ],
        "new_adapters": [
            adapter_id
            for item in analysis_source.get("new_adapters", [])
            if (adapter_id := _adapter_id(item, ids)) is not None
        ],
    }
    if "most_unstable_link" in analysis_source:
        analysis["most_unstable_link"] = _safe_edge(
            analysis_source.get("most_unstable_link"), ids
        )
    return {"nodes": nodes, "edges": edges, "analysis": analysis}


def _safe_plc_links(plc_links: Any, ids: dict[str, str]) -> list[dict[str, Any]]:
    """Flatten and pseudonymise the HomePlug directed-link table."""
    result: list[dict[str, Any]] = []
    if not isinstance(plc_links, dict):
        return result
    for pair, rates in sorted(plc_links.items(), key=lambda item: str(item[0])):
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            continue
        responder = _adapter_id(pair[0], ids)
        peer = _adapter_id(pair[1], ids)
        if responder is None or peer is None or not isinstance(rates, dict):
            continue
        result.append(
            {
                "responder": responder,
                "peer": peer,
                "tx_rate": rates.get("tx_rate", 0),
                "rx_rate": rates.get("rx_rate", 0),
            }
        )
    return result


def _safe_poll_history(
    history: list[dict[str, Any]], ids: dict[str, str]
) -> list[dict[str, Any]]:
    """Keep recent poll outcomes while replacing each MAC with a local ID."""
    result: list[dict[str, Any]] = []
    for poll in history[-MAX_POLL_HISTORY:]:
        if not isinstance(poll, dict):
            continue
        devices: list[dict[str, Any]] = []
        for device in poll.get("devices", []):
            if not isinstance(device, dict):
                continue
            adapter_id = _adapter_id(device.get("mac"), ids)
            if adapter_id is None:
                continue
            devices.append(
                {
                    "id": adapter_id,
                    "status": device.get("status"),
                    "error": device.get("error"),
                    "timed_out": bool(device.get("timed_out", False)),
                    "online": bool(device.get("online", True)),
                    "missed_polls": device.get("missed_polls", 0),
                    "model": device.get("model") or "",
                    "firmware": device.get("firmware") or "",
                    "chipset": device.get("chipset") or "",
                    "tx_rate": device.get("tx_rate", 0),
                    "rx_rate": device.get("rx_rate", 0),
                    "same_network": device.get("same_network"),
                    "membership": device_membership(device),
                }
            )
        result.append(
            {
                "timestamp": poll.get("timestamp"),
                "status": poll.get("status"),
                "discovered_count": poll.get("discovered_count", 0),
                "error_type": poll.get("error_type"),
                "timed_out": bool(poll.get("timed_out", False)),
                "state_query_error_type": poll.get("state_query_error_type"),
                "devices": devices,
            }
        )
    return result


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics with identifiers and connection details removed."""
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if coordinator is None:
        return {
            "integration": {"domain": DOMAIN, "version": _integration_version(hass)},
            "error": "coordinator not loaded",
        }

    hp = getattr(coordinator, "hp", None)
    devices = getattr(coordinator, "devices", {}) or {}
    coordinator_data = getattr(coordinator, "data", None)
    if not isinstance(coordinator_data, dict):
        coordinator_data = {}
    topology = coordinator_data.get("topology", {})
    polls = list(getattr(coordinator, "poll_history", []) or [])
    plc_links = getattr(hp, "plc_links", {}) if hp is not None else {}
    ids = _adapter_ids(devices, topology, polls, plc_links)

    samples = list(getattr(hp, "rate_samples", []) or []) if hp is not None else []
    samples = samples[-MAX_RATE_SAMPLES:]
    capability = [
        sample
        for sample in samples
        if isinstance(sample, dict) and sample.get("capability_bit")
    ]

    entry_data = async_redact_data(dict(entry.data), TO_REDACT)
    options = async_redact_data(dict(entry.options), TO_REDACT)

    result = {
        "integration": {"domain": DOMAIN, "version": _integration_version(hass)},
        "entry": {
            "version": entry.version,
            "minor_version": entry.minor_version,
            "data": entry_data,
            "options": options,
        },
        "chipset": getattr(hp, "_chipset", None) if hp is not None else None,
        "adapters": _safe_adapters(
            devices, ids, getattr(hp, "_chipset", None) if hp is not None else None
        ),
        "topology": _safe_topology(topology, ids),
        "plc_links": _safe_plc_links(plc_links, ids),
        "poll_history": _safe_poll_history(polls, ids),
        "rate_samples": async_redact_data(samples, TO_REDACT),
        "rate_sample_summary": {
            "total": len(samples),
            "capability_flagged": len(capability),
            "usable": len(samples) - len(capability),
            "implausible_over_1200": sorted(
                {
                    sample["rate"]
                    for sample in samples
                    if isinstance(sample, dict) and (sample.get("rate") or 0) > 1200
                }
            ),
        },
    }

    if entry.options.get(CONF_RAW_FRAMES, DEFAULT_RAW_FRAMES):
        result["rohrahmen"] = _safe_raw_frames(
            hp, ids, [entry.data, entry.options, coordinator_data, devices]
        )
    return result
