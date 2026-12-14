"""Read-only identification for AVM HomePlug adapters."""

import re
import struct
import time

from .const import ETHERTYPE_HPAV, QCA_OUI, VS_SW_VER_CNF, VS_SW_VER_REQ
from .frames import build_qca_frame, build_qca_vs0_frame, mac_to_bytes

# Qualcomm open-plc-utils, mme/qualcomm.h and plc/VersionInfo1.c.
VS_MFG_STRING_REQ = 0xA054
VS_MFG_STRING_CNF = 0xA055

AVM_1220E_PREFIX = "F0:B0:14"
MODEL_1220E = "FRITZ!Powerline 1220E"

# AVM's software distinguishes "1220", "1220E" and "1220E v2".
_PRODUCT = re.compile(r"(?:FRITZ!|AVM )Powerline (\d{3,4}E?(?: v\d+)?)", re.I)


def uses_1220e_checks(mac: str) -> bool:
    """Select the observed prefix for further checks, never infer a model."""
    return mac.upper().startswith(AVM_1220E_PREFIX + ":")


def parse_confirmation(frame, host, adapter, kind, mmv):
    """Return one complete successful QCA reply body, excluding MSTATUS."""
    header = host + adapter + struct.pack("!H", ETHERTYPE_HPAV)
    header += struct.pack("<BH", mmv, kind)
    if mmv == 1:
        # First FMI byte encodes fragment count/index, second is sequence.
        if len(frame) < 19 or frame[17] != 0:
            return None
        header += frame[17:19]
    elif mmv != 0:
        return None
    header += QCA_OUI + b"\x00"
    if frame.startswith(header):
        return frame[len(header):]
    return None


def version_text(body):
    """VS_SW_VER.CNF carries a chipset ID, length and version bytes."""
    if len(body) < 2 or not 0 < body[1] <= len(body) - 2:
        return ""
    raw = body[2:2 + body[1]].rstrip(b"\0")
    return raw.decode("ascii").strip() if raw and all(32 <= x <= 126 for x in raw) else ""


def product_name(text):
    """Accept an explicit product designation, never infer it from the OUI."""
    match = _PRODUCT.fullmatch(text.strip())
    return "FRITZ!Powerline " + match[1] if match else ""


def query(hp, mac, request_type, mmv, deadline):
    kind = {VS_SW_VER_REQ: VS_SW_VER_CNF, VS_MFG_STRING_REQ: VS_MFG_STRING_CNF}[request_type]
    dst = mac_to_bytes(mac)
    build = build_qca_frame if mmv else build_qca_vs0_frame
    request = build(dst, hp._src_mac, request_type)
    timeout = 1.5 if deadline is None else min(1.5, deadline - time.monotonic())
    if timeout < 0.05:
        return "deferred", ""
    outcome = "silent"
    for typ, src, frame in hp._send_recv(
        hp._sock_hpav, request, timeout, expected_src=mac
    ):
        if typ != kind or src.upper() != mac.upper():
            continue
        outcome = "invalid or rejected"
        body = parse_confirmation(frame, hp._src_mac, dst, kind, mmv)
        if body is None:
            continue
        if kind == VS_SW_VER_CNF:
            value = version_text(body)
        else:
            # Length-prefixed manufacturer label. Never surface
            # arbitrary manufacturer bytes, user names or network identifiers.
            value = ""
            if body and 0 < body[0] <= len(body) - 1:
                raw = body[1:1 + body[0]].rstrip(b"\0")
                if raw.isascii():
                    value = product_name(raw.decode("ascii"))
        if value:
            return "identified", value
        outcome = "unrecognized"
    return outcome, ""


def identify(hp, mac, dev, deadline):
    """Resume deferred reads on the next poll. Cache results per adapter."""
    info = hp._avm_info.setdefault(mac, {})
    if not dev.get("firmware_ver") and not info.get("software"):
        for mmv in (1, 0):
            key = f"version_mmv{mmv}"
            if key in info:
                continue
            status, value = query(hp, mac, VS_SW_VER_REQ, mmv, deadline)
            if status == "deferred":
                break
            info[key] = status
            if value:
                info["software"] = value
                hp.note_firmware(mac, value)
                break
    if not dev.get("model") and "manufacturer" not in info:
        status, value = query(hp, mac, VS_MFG_STRING_REQ, 0, deadline)
        if status != "deferred":
            info["manufacturer"] = status
            if value:
                info["model"] = value
    if not dev.get("model") and info.get("model"):
        dev["model"] = info["model"]
    software = info.get("software", "")
    if software and not dev.get("firmware_ver"):
        # A QCA build identifier need not be the AVM release number.
        if re.fullmatch(r"\d+(?:\.\d+){2,3}(?:-\d+)?", software):
            dev["firmware_ver"] = software
        elif dev.get("model") == MODEL_1220E:
            # The AVM report agrees on the base version. Its release suffix
            # (-39 on the tested pair) is absent from VS_SW_VER, even though
            # the QCA string has a separate two-digit field after the version.
            match = re.fullmatch(
                r"MAC-QCA7500-([0-9]+(?:\.[0-9]+){3})-[0-9]{2}-[0-9]{8}-CS",
                software,
            )
            if match:
                dev["firmware_ver"] = match[1]
