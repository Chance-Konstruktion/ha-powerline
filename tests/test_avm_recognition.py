"""Vendor detection when adapters return no firmware or model."""

from custom_components.powerline.const import MANUFACTURER, OUI_VENDORS, vendor_for_mac
from custom_components.powerline.homeplug.fritz import AVM_OUIS, is_avm_device


def test_avm_prefixes_match_registry():
    assert AVM_OUIS == {oui for oui, vendor in OUI_VENDORS.items() if vendor == "AVM"}


def test_avm_without_metadata():
    dev = {"model": "", "firmware_ver": ""}
    for mac in ("F0:B0:14:00:00:01", "f0:b0:14:00:00:02"):
        assert is_avm_device(mac, dev)
        assert vendor_for_mac(mac) == "AVM"
    for mac, vendor in (("EC:08:6B:00:00:01", "TP-Link"), ("02:00:00:00:00:01", MANUFACTURER)):
        assert not is_avm_device(mac, dev)
        assert vendor_for_mac(mac) == vendor
