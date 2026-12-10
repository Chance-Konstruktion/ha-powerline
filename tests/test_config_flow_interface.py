"""Interface selection: candidate scan and the config flow's interface step."""

import asyncio

import pytest

from custom_components.powerline import config_flow as cf
from custom_components.powerline.const import (
    CONF_INTERFACE,
    CONF_HIDE_NEIGHBOURS,
    CONF_POWER_SENSORS,
    CONF_RAW_FRAMES,
    INTERFACE_AUTO,
    INTERFACE_PROBE,
)
from custom_components.powerline.homeplug import frames


class FakeHass:
    """Runs executor jobs inline — the flow only needs the awaitable."""

    async def async_add_executor_job(self, func, *args):
        return func(*args)


def _fake_sysfs(monkeypatch, ifaces: dict[str, str]) -> None:
    """Pretend /sys/class/net contains ``ifaces`` mapping name -> operstate."""
    monkeypatch.setattr(frames.os, "listdir", lambda path: list(ifaces))

    real_open = open

    def fake_open(path, *args, **kwargs):
        prefix, _, rest = str(path).partition("/sys/class/net/")
        if prefix == "" and rest.endswith("/operstate"):
            name = rest[: -len("/operstate")]
            if name not in ifaces:
                raise OSError("no such interface")
            import io

            return io.StringIO(ifaces[name] + "\n")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(frames, "open", fake_open, raising=False)


def test_candidate_interfaces_order_ethernet_first(monkeypatch):
    _fake_sysfs(
        monkeypatch,
        {
            "lo": "up",
            "docker0": "up",
            "hassio": "up",
            "veth1234": "up",
            "enp0s19": "up",
            "enp0s18": "up",
            "usb0": "unknown",
        },
    )
    # eth*/en* first (alphabetically), then the rest; loopback, docker/veth
    # and the HAOS-internal hassio bridge never show up as candidates.
    assert frames.list_candidate_interfaces() == ["enp0s18", "enp0s19", "usb0"]


def test_candidate_interfaces_skip_down_links(monkeypatch):
    _fake_sysfs(monkeypatch, {"enp0s18": "down", "enp0s19": "up"})
    assert frames.list_candidate_interfaces() == ["enp0s19"]


def test_find_interface_is_first_candidate(monkeypatch):
    _fake_sysfs(monkeypatch, {"enp0s18": "up", "enp0s19": "up"})
    assert frames._find_interface() == "enp0s18"


def test_find_interface_none_when_no_candidates(monkeypatch):
    _fake_sysfs(monkeypatch, {"lo": "up"})
    assert frames._find_interface() is None


@pytest.fixture
def flow(monkeypatch):
    """A config flow with discovery/permission checks stubbed out."""
    monkeypatch.setattr(cf, "is_available", lambda: True)
    monkeypatch.setattr(cf, "list_interfaces", lambda: ["enp0s18", "enp0s19"])
    monkeypatch.setattr(cf, "find_interface", lambda: "enp0s18")

    probed: list[str] = []

    class FakeHomeplugAV:
        def __init__(self, interface):
            self.interface = interface

        def discover(self, timeout):
            probed.append(self.interface)
            # Only the VLAN leg actually has adapters on it.
            if self.interface == "enp0s19":
                return [{"mac": "AA:BB:CC:DD:EE:FF", "same_network": True}]
            return []

    monkeypatch.setattr(cf, "HomeplugAV", FakeHomeplugAV)

    handler = cf.TpLinkPowerlineConfigFlow()
    handler.hass = FakeHass()
    handler.probed = probed
    return handler


def _felder(data_schema):
    """Die Feldabbildung eines Formulars.

    Ist voluptuous echt installiert, steckt sie in ``.schema``; baut die
    conftest es nach, ist das Formular selbst schon die Abbildung. Der
    Test soll beides koennen -- er ist einmal daran zerbrochen, dass
    voluptuous inzwischen wirklich mitinstalliert wird.
    """
    return getattr(data_schema, "schema", data_schema)


def _auswahl(pruefer):
    """Die erlaubten Werte eines ``vol.In`` -- echt oder nachgebaut."""
    return list(getattr(pruefer, "container", pruefer))


def test_form_offers_auto_plus_detected_interfaces(flow):
    result = asyncio.run(flow.async_step_user())

    assert result["type"] == "form"
    felder = _felder(result["data_schema"])
    key = next(k for k in felder if k == CONF_INTERFACE)
    assert _auswahl(felder[key]) == [
        INTERFACE_AUTO, "enp0s18", "enp0s19", INTERFACE_PROBE,
    ]


def test_auto_uses_find_interface(flow):
    result = asyncio.run(
        flow.async_step_user({CONF_INTERFACE: INTERFACE_AUTO})
    )

    assert flow.probed == ["enp0s18"]
    # No adapters on the auto-picked NIC — the issue's exact symptom.
    assert result["type"] == "form"
    assert result["errors"] == {"base": "no_devices_found"}


def test_explicit_interface_is_probed_and_stored(flow):
    result = asyncio.run(flow.async_step_user({CONF_INTERFACE: "enp0s19"}))

    assert flow.probed == ["enp0s19"]
    assert result["type"] == "form"
    assert result["step_id"] == "confirm"

    entry = asyncio.run(flow.async_step_confirm({}))
    assert entry["type"] == "create_entry"
    assert entry["data"]["interface"] == "enp0s19"
    assert entry["data"]["device_count"] == 1


def test_unique_id_follows_selected_interface(flow):
    asyncio.run(flow.async_step_user({CONF_INTERFACE: "enp0s19"}))
    assert flow.unique_id == "powerline_enp0s19"


def test_confirm_counts_only_local_members_and_keeps_neighbour_visible():
    flow = cf.TpLinkPowerlineConfigFlow()
    flow._interface = "enp0s19"
    flow._discovered = [
        {
            "mac": f"AA:BB:CC:DD:EE:{suffix}",
            "same_network": True,
            "tx_rate": 250,
            "rx_rate": 220,
        }
        for suffix in ("13", "14", "15")
    ] + [
        {
            "mac": "AA:BB:CC:DD:EE:01",
            "tei": 1,
            "snid": 0,
            "same_network": False,
            "tx_rate": 0,
            "rx_rate": 0,
        }
    ]

    result = asyncio.run(flow.async_step_confirm({}))

    assert result["data"]["device_count"] == 3
    assert len(result["data"]["devices"]) == 4
    neighbour = next(
        device for device in result["data"]["devices"]
        if device["mac"] == "AA:BB:CC:DD:EE:01"
    )
    assert neighbour["membership"] == "neighbour"


def test_options_form_has_optional_power_sensor_selector():
    """Only power-class sensor entities are offered for correlation."""
    import types

    options_flow = cf.TpLinkPowerlineOptionsFlow()
    options_flow.config_entry = types.SimpleNamespace(options={})
    result = asyncio.run(options_flow.async_step_init())

    assert result["type"] == "form"
    fields = _felder(result["data_schema"])
    hide_key = next(k for k in fields if k == CONF_HIDE_NEIGHBOURS)
    default = getattr(hide_key, "default", False)
    if callable(default):
        default = default()
    assert default is False
    raw_key = next(k for k in fields if k == CONF_RAW_FRAMES)
    raw_default = getattr(raw_key, "default", False)
    if callable(raw_default):
        raw_default = raw_default()
    assert raw_default is False
    key = next(k for k in fields if k == CONF_POWER_SENSORS)
    selector = fields[key]
    assert selector.config.domain == "sensor"
    assert selector.config.device_class == "power"
    assert selector.config.multiple is True

def test_discovery_os_error_shows_own_error(monkeypatch, flow):
    """(#23) An OSError from hp.discover() must end in its own error message,
    not abort the flow with "Unknown error"."""
    class FailingHomeplugAV:
        def __init__(self, interface):
            self.interface = interface

        def discover(self, timeout):
            raise OSError("interface vanished mid-discovery")

    monkeypatch.setattr(cf, "HomeplugAV", FailingHomeplugAV)

    result = asyncio.run(flow.async_step_user({CONF_INTERFACE: "enp0s19"}))

    assert result["type"] == "form"
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "discovery_failed"}


def test_discovery_failed_error_is_translated():
    """(#23) The discovery_failed key exists in all three language files."""
    import json
    import pathlib

    base = pathlib.Path(cf.__file__).parent
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        data = json.loads((base / name).read_text(encoding="utf-8"))
        assert data["config"]["error"]["discovery_failed"], name
