"""Live HomePlug integration against stateful in-process Layer-2 peers.

The integration under test is the production HomeplugAV transport/parser and
the real TpLinkPowerlineCoordinator. Only socket.socket is replaced; no product
code, host interfaces, CAP_NET_RAW, NET_ADMIN, veth, or network namespaces are
needed.
"""

from __future__ import annotations

import asyncio
import struct

import pytest

from custom_components.powerline.coordinator import TpLinkPowerlineCoordinator
from custom_components.powerline.homeplug import _base as homeplug_base
from custom_components.powerline.homeplug import control as control_module
from custom_components.powerline.homeplug import pib as pib_module
from custom_components.powerline.homeplug.const import (
    ETHERTYPE_HPAV,
    ETHERTYPE_MEDIAXTREAM,
)
from custom_components.powerline.homeplug.core import HomeplugAV
from custom_components.powerline.homeplug.frames import (
    build_hpav_frame,
    mac_to_bytes,
)
from tests.virtual_homeplug import VirtualBus
from tests.virtual_homeplug.profiles import BroadcomAv1000, Qca7420Av500

HOST_MAC = "02:00:00:00:00:FE"
BROADCOM_MAC = "02:00:00:00:01:01"
QUALCOMM_MAC = "02:00:00:00:01:02"


def _activate_virtual_bus(monkeypatch, profiles):
    bus = VirtualBus(profiles)
    monkeypatch.setattr(homeplug_base.socket, "socket", bus.socket_factory)
    monkeypatch.setattr(
        homeplug_base, "get_iface_mac",
        lambda _interface: mac_to_bytes(HOST_MAC),
    )
    # PIB writes/read-backs intentionally have no wall-clock wait in unit tests.
    monkeypatch.setattr(control_module.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(pib_module.time, "sleep", lambda _seconds: None)
    return bus


class _FakeEventBus:
    def __init__(self):
        self.events = []

    def async_fire(self, event_type, event_data):
        self.events.append((event_type, event_data))


class _FakeHass:
    def __init__(self):
        self.bus = _FakeEventBus()

    async def async_add_executor_job(self, func, *args):
        return func(*args)


@pytest.mark.asyncio
async def test_real_coordinator_discovers_both_chipsets_and_reads_state(monkeypatch):
    broadcom = BroadcomAv1000(BROADCOM_MAC, QUALCOMM_MAC)
    qca = Qca7420Av500(QUALCOMM_MAC, BROADCOM_MAC)
    bus = _activate_virtual_bus(monkeypatch, [broadcom, qca])

    hp = HomeplugAV(interface="plc-test")
    hass = _FakeHass()
    coordinator = TpLinkPowerlineCoordinator(
        hass, "plc-test", initial_devices=[], scan_interval=120, hp=hp
    )

    result = await coordinator._async_update_data()

    assert result["plc_device_count"] == 2
    assert set(result["plc_rates"]) == {BROADCOM_MAC, QUALCOMM_MAC}
    assert result["plc_rates"][BROADCOM_MAC]["tx"] > 0
    assert result["plc_rates"][QUALCOMM_MAC]["tx"] > 0
    assert coordinator.led_states[BROADCOM_MAC] is False
    assert coordinator.qos_states[BROADCOM_MAC] == "internet"
    assert coordinator.led_states[QUALCOMM_MAC] is False
    assert coordinator.qos_states[QUALCOMM_MAC] == "internet"
    assert coordinator.power_saving_states[QUALCOMM_MAC] is False
    assert {ETHERTYPE_HPAV, ETHERTYPE_MEDIAXTREAM} <= bus.opened_ethertypes


def test_broadcom_set_apply_and_readback_are_stateful(monkeypatch):
    adapter = BroadcomAv1000(BROADCOM_MAC, QUALCOMM_MAC)
    bus = _activate_virtual_bus(monkeypatch, [adapter])
    hp = HomeplugAV(interface="plc-test")
    hp._mark_chipset(BROADCOM_MAC, "broadcom")

    assert hp.set_led(BROADCOM_MAC, True)
    assert adapter.led_on is True
    assert hp.set_power_saving(BROADCOM_MAC, True)
    assert adapter.power_saving is True
    assert hp.set_qos_priority(BROADCOM_MAC, "gaming")

    state = hp.query_device_states([BROADCOM_MAC])[BROADCOM_MAC]
    assert state == {"led": True, "qos": "gaming", "power_saving": True}
    assert bus.opened_ethertypes == {ETHERTYPE_HPAV, ETHERTYPE_MEDIAXTREAM}


def test_qca_pib_controls_read_modify_write_and_check_the_open_checksum(monkeypatch):
    adapter = Qca7420Av500(QUALCOMM_MAC, BROADCOM_MAC)
    bus = _activate_virtual_bus(monkeypatch, [adapter])
    hp = HomeplugAV(interface="plc-test")
    hp._mark_chipset(QUALCOMM_MAC, "qualcomm")

    assert hp.set_led(QUALCOMM_MAC, True)
    assert all(adapter.pib[offset] == 0x00 for offset in adapter.pib and
               __import__("custom_components.powerline.homeplug.const",
                          fromlist=["QCA_LED_OFFSETS"]).QCA_LED_OFFSETS)
    assert hp.set_qos_priority(QUALCOMM_MAC, "gaming")
    assert hp.set_power_saving(QUALCOMM_MAC, True)

    state = hp.query_device_states([QUALCOMM_MAC])[QUALCOMM_MAC]
    assert state == {"led": True, "qos": "gaming", "power_saving": True}
    assert adapter.pib[0x0ADC:0x0ADE] == struct.pack("<H", 0xFA41)
    assert bus.opened_ethertypes == {ETHERTYPE_HPAV, ETHERTYPE_MEDIAXTREAM}


def test_qca_rejected_checksum_never_changes_the_live_pib(monkeypatch):
    adapter = Qca7420Av500(QUALCOMM_MAC, BROADCOM_MAC)
    bus = _activate_virtual_bus(monkeypatch, [adapter])
    hp = HomeplugAV(interface="plc-test")
    hp._mark_chipset(QUALCOMM_MAC, "qualcomm")
    before = bytes(adapter.pib)
    adapter.reject_next_write = True

    assert hp.set_led(QUALCOMM_MAC, True) is False
    assert bytes(adapter.pib) == before
    assert len(bus.requests) > 0


@pytest.mark.asyncio
async def test_offline_adapter_is_reported_as_absent_without_socket_errors(monkeypatch):
    adapter = Qca7420Av500(QUALCOMM_MAC, BROADCOM_MAC)
    adapter.online = False
    _activate_virtual_bus(monkeypatch, [adapter])
    hp = HomeplugAV(interface="plc-test")

    assert hp.discover(timeout=0.01) == []


@pytest.mark.asyncio
async def test_truncated_ethernet_replies_are_ignored_safely(monkeypatch):
    adapter = Qca7420Av500(QUALCOMM_MAC, BROADCOM_MAC)
    bus = _activate_virtual_bus(monkeypatch, [adapter])
    bus.truncate_all_replies = True
    hp = HomeplugAV(interface="plc-test")

    assert hp.discover(timeout=0.01) == []


def test_unsupported_mme_times_out_without_a_fabricated_reply(monkeypatch):
    adapter = BroadcomAv1000(BROADCOM_MAC, QUALCOMM_MAC)
    _activate_virtual_bus(monkeypatch, [adapter])
    hp = HomeplugAV(interface="plc-test")
    sock = hp._open_hpav()
    frame = build_hpav_frame(
        mac_to_bytes(BROADCOM_MAC), mac_to_bytes(HOST_MAC), 0x7FFE
    )

    assert hp._send_recv(sock, frame, timeout=0.01) == []
