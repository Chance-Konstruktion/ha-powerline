"""Exercise platform setup without sending adapter commands."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from custom_components.powerline import button, select, switch
from custom_components.powerline.const import DOMAIN


async def test_avm_controls_without_metadata():
    avm = ("F0:B0:14:00:00:01", "F0:B0:14:00:00:02")
    others = ("EC:08:6B:00:00:01", "02:00:00:00:00:01")
    devices = [
        {"mac": mac, "model": "", "firmware_ver": "", "tx_rate": 100,
         "supports_led_control": False}
        for mac in avm + others
    ]
    coordinator = Mock(data={"plc_devices": devices})
    coordinator.async_restart_adapter = AsyncMock(return_value=True)
    entry = SimpleNamespace(entry_id="test", data={}, options={})
    hass = SimpleNamespace(data={DOMAIN: {entry.entry_id: coordinator}})
    entities = []
    for platform in (button, switch, select):
        await platform.async_setup_entry(hass, entry, entities.extend)

    ids = [entity.unique_id for entity in entities]
    for (callback,), _ in coordinator.register_new_device_callback.call_args_list:
        callback(devices)
    assert [entity.unique_id for entity in entities] == ids
    coordinator.async_restart_adapter.assert_not_called()

    for mac in avm:
        assert ids.count(f"plc_{mac}_restart") == 1
        assert f"plc_{mac}_power_saving" not in ids
        assert f"plc_{mac}_qos" not in ids
        # LED creation currently ignores supports_led_control.
        assert f"plc_{mac}_led" in ids
        restart = entities[ids.index(f"plc_{mac}_restart")]
        assert restart.device_info["manufacturer"] == "AVM"
        assert restart.device_info["model"] == "Powerline Adapter"
        await restart.async_press()
        coordinator.async_restart_adapter.assert_awaited_once_with(mac)
        coordinator.async_restart_adapter.reset_mock()

    for mac in others:
        assert f"plc_{mac}_restart" not in ids
        assert f"plc_{mac}_power_saving" in ids
        assert f"plc_{mac}_qos" in ids
