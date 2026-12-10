"""Lifecycle tests (#9 K3, K8): the options update listener, setup, unload.

The unit harness keeps Home Assistant at stub level (tests/conftest.py), so
these tests exercise exactly the integration glue: how the entry listener
reacts, what lands in hass.data, and what gets registered.
"""

from datetime import timedelta
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase

import custom_components.powerline as integration
from custom_components.powerline.const import (
    CONF_PROBE_URL,
    CONF_RAW_FRAMES,
    CONF_SCAN_INTERVAL,
    CONF_SIDEBAR_PANEL,
    CONF_SPATIAL_HUB,
    CONF_TOPOLOGY_ALERTS,
    DOMAIN,
)
from custom_components.powerline.homeplug._base import _HomeplugBase
from custom_components.powerline.membership import MEMBER, NEIGHBOUR

# conftest.py stubs homeassistant.const before this module is collected.
from homeassistant.const import EVENT_HOMEASSISTANT_STOP


class _FakeHass:
    def __init__(self):
        self.data = {}


class _FakeListenBus:
    """Records one-shot listeners the way hass.bus.async_listen_once does."""

    def __init__(self):
        self.listeners = {}

    def async_listen_once(self, event_type, listener):
        self.listeners.setdefault(event_type, []).append(listener)
        return lambda: None


def _coordinator():
    return SimpleNamespace(
        update_interval=None,
        power_sensors=[],
        _consumer_alerted=set(),
        _last_consumer_analysis=None,
        alerts_enabled=True,
        hp=_HomeplugBase(interface="fake0"),
    )


def _entry(options=None, entry_id="entry-1"):
    entry = SimpleNamespace(entry_id=entry_id, data={}, options=dict(options or {}))
    entry.unload_hooks = []
    entry.update_listeners = []

    def async_on_unload(hook):
        entry.unload_hooks.append(hook)

    def add_update_listener(listener):
        entry.update_listeners.append(listener)

    entry.async_on_unload = async_on_unload
    entry.add_update_listener = add_update_listener
    return entry


class TestOptionsListener(IsolatedAsyncioTestCase):
    async def test_options_update_applies_values_live(self):
        hass = _FakeHass()
        coordinator = _coordinator()
        hass.data[DOMAIN] = {"entry-1": coordinator}
        entry = _entry({
            CONF_SCAN_INTERVAL: 45,
            CONF_TOPOLOGY_ALERTS: False,
            CONF_SPATIAL_HUB: False,
        })

        await integration._async_options_updated(hass, entry)

        self.assertEqual(timedelta(seconds=45), coordinator.update_interval)
        self.assertFalse(coordinator.alerts_enabled)

    async def test_options_update_toggles_raw_frame_capture_live(self):
        """(#22) The raw_frames option must reach the transport immediately:
        switching it on starts capturing, switching it off also discards the
        frames already held (set_raw_frame_capture clears the buffer)."""
        hass = _FakeHass()
        coordinator = _coordinator()
        hass.data[DOMAIN] = {"entry-1": coordinator}

        entry = _entry({CONF_RAW_FRAMES: True, CONF_SPATIAL_HUB: False})
        await integration._async_options_updated(hass, entry)
        self.assertTrue(coordinator.hp._raw_frame_capture_enabled)

        frame = (
            bytes.fromhex("02504c4200fe") + bytes.fromhex("02504c420001")
            + (0x88E1).to_bytes(2, "big") + bytes((1,))
            + (0x0015).to_bytes(2, "little") + bytes(2)
        )
        coordinator.hp._record_raw_frame(frame)
        self.assertEqual(len(coordinator.hp.raw_frame_snapshot()), 1)

        entry = _entry({CONF_RAW_FRAMES: False, CONF_SPATIAL_HUB: False})
        await integration._async_options_updated(hass, entry)
        self.assertFalse(coordinator.hp._raw_frame_capture_enabled)
        self.assertEqual(coordinator.hp.raw_frame_snapshot(), ())

    async def test_options_update_for_unloaded_entry_is_ignored(self):
        """(#9 K3) Options/data changes arriving for a not-loaded entry (e.g.
        a device deletion via async_update_entry triggers the same listener)
        must not raise a KeyError — HA only logs it, nothing gets applied."""
        hass = _FakeHass()
        hass.data[DOMAIN] = {}  # entry is not loaded

        await integration._async_options_updated(hass, _entry())

    async def test_options_update_before_first_setup_is_ignored(self):
        """(#9 K3) DOMAIN missing from hass.data entirely (listener fired
        before any setup) must be equally harmless."""
        hass = _FakeHass()

        await integration._async_options_updated(hass, _entry())


class _SetupHass(_FakeHass):
    """Fake hass with the attributes async_setup_entry touches."""

    def __init__(self):
        super().__init__()
        self.bus = _FakeListenBus()
        self.http = SimpleNamespace(register_static_path=lambda *a, **k: None)
        self.forwarded = None
        self.unloaded = None

        async def run_executor_job(func, *args):
            # In real Home Assistant this runs in a thread; the synchronous
            # call is enough to exercise what setup hands to the executor.
            return func(*args)

        self.async_add_executor_job = run_executor_job

        async def forward_entry_setups(entry, platforms):
            self.forwarded = (entry, platforms)

        async def unload_platforms(entry, platforms):
            self.unloaded = (entry, platforms)
            return True

        self.config_updates = []

        def update_entry(entry, data=None):
            entry.data = data
            self.config_updates.append(dict(data or {}))

        self.config_entries = SimpleNamespace(
            async_forward_entry_setups=forward_entry_setups,
            async_unload_platforms=unload_platforms,
            async_update_entry=update_entry,
        )


def _probe_entry(options=None, entry_id="entry-1"):
    """An entry configured against a remote probe (no raw sockets needed)."""
    entry = _entry(options, entry_id)
    entry.data = {
        "interface": None,
        "devices": [],
        "probe_url": "http://probe.invalid",
        "probe_token": "test-token",
    }
    return entry


class TestSetupEntry(IsolatedAsyncioTestCase):
    """(#9 K8) async_setup_entry / async_unload_entry were never exercised."""

    async def _setup(self, hass, entry):
        from unittest.mock import AsyncMock, patch

        from custom_components.powerline.coordinator import (
            TpLinkPowerlineCoordinator,
        )

        with patch.object(
            TpLinkPowerlineCoordinator,
            "async_config_entry_first_refresh",
            new=AsyncMock(),
            create=True,  # the unit stub base has no such method
        ):
            ok = await integration.async_setup_entry(hass, entry)
        return ok

    async def test_setup_entry_registers_and_returns_true(self):
        hass = _SetupHass()
        entry = _probe_entry({
            CONF_SCAN_INTERVAL: 45,
            CONF_SIDEBAR_PANEL: False,
            CONF_SPATIAL_HUB: False,
        })

        ok = await self._setup(hass, entry)

        self.assertTrue(ok)
        # The coordinator is reachable by entry id, the platforms were
        # forwarded and the update listener is registered on the entry.
        self.assertIn(entry.entry_id, hass.data[DOMAIN])
        self.assertEqual((entry, integration.PLATFORMS), hass.forwarded)
        # The options update listener and the history stop flush (#11) are
        # registered on the entry.
        self.assertEqual(2, len(entry.unload_hooks))
        # The websocket commands got registered once.
        self.assertEqual(4, len(hass.registered_websocket_commands))
        # And the card script is injected into the frontend.
        self.assertEqual(1, len(hass.extra_js_urls))

    async def test_setup_migrates_legacy_snapshot_before_seeding_entities(self):
        hass = _SetupHass()
        entry = _probe_entry({CONF_SIDEBAR_PANEL: False, CONF_SPATIAL_HUB: False})
        legacy = {"mac": "54:FE:E3:00:00:09", "model": "Older adapter"}
        entry.data["devices"] = [legacy]

        await self._setup(hass, entry)

        coordinator = hass.data[DOMAIN][entry.entry_id]
        self.assertEqual(
            [{"mac": legacy["mac"], "model": "Older adapter", "membership": MEMBER}],
            entry.data["devices"],
        )
        self.assertEqual(MEMBER, coordinator.devices[legacy["mac"]]["membership"])
        self.assertIn(legacy["mac"], coordinator._entity_macs)
        self.assertEqual("http://probe.invalid", entry.data["probe_url"])

    async def test_setup_persists_devices_seen_on_first_refresh(self):
        """A device first discovered during setup must be remembered for the next restart."""
        from unittest.mock import patch

        from custom_components.powerline.coordinator import TpLinkPowerlineCoordinator

        hass = _SetupHass()
        entry = _probe_entry({CONF_SIDEBAR_PANEL: False, CONF_SPATIAL_HUB: False})
        discovered = {
            "mac": "54:FE:E3:00:00:01",
            "manufacturer": "Broadcom",
            "model": "Powerline Adapter",
            "firmware_ver": "1.2.3",
            "tx_rate": 420,
            "rx_rate": 380,
            "_online": True,
        }

        async def first_refresh(coordinator):
            coordinator.devices[discovered["mac"]] = dict(discovered)

        with patch.object(
            TpLinkPowerlineCoordinator,
            "async_config_entry_first_refresh",
            new=first_refresh,
            create=True,
        ):
            await integration.async_setup_entry(hass, entry)

        self.assertEqual(
            [{
                "mac": discovered["mac"],
                "membership": "member",
                "manufacturer": "Broadcom",
                "model": "Powerline Adapter",
                "firmware_ver": "1.2.3",
            }],
            entry.data["devices"],
        )
        self.assertEqual("http://probe.invalid", entry.data["probe_url"])
        self.assertNotIn("tx_rate", entry.data["devices"][0])
        self.assertNotIn("_online", entry.data["devices"][0])

    async def test_later_discoveries_are_persisted_once(self):
        """Runtime discovery callbacks remember new adapters without duplicates."""
        hass = _SetupHass()
        entry = _probe_entry({CONF_SIDEBAR_PANEL: False, CONF_SPATIAL_HUB: False})
        await self._setup(hass, entry)

        coordinator = hass.data[DOMAIN][entry.entry_id]
        discovered = {
            "mac": "54:FE:E3:00:00:02",
            "model": "Second Adapter",
            "tx_rate": 120,
        }
        callback = coordinator._new_device_callbacks[0]
        callback([discovered])
        callback([discovered])

        self.assertEqual(
            [{
                "mac": discovered["mac"],
                "membership": "member",
                "model": "Second Adapter",
            }],
            entry.data["devices"],
        )
        self.assertEqual(1, len(hass.config_updates))

    async def test_setup_migrates_legacy_neighbour_snapshot_as_neighbour(self):
        """(#21) A legacy entry with same_network=False is stored as neighbour."""
        hass = _SetupHass()
        entry = _probe_entry({CONF_SIDEBAR_PANEL: False, CONF_SPATIAL_HUB: False})
        legacy = {"mac": "54:FE:E3:00:00:0A", "same_network": False}
        entry.data["devices"] = [legacy]

        await self._setup(hass, entry)

        self.assertEqual(
            [{"mac": legacy["mac"], "same_network": False, "membership": NEIGHBOUR}],
            entry.data["devices"],
        )

    async def test_known_member_is_demoted_when_discovery_reports_neighbour(self):
        """(#21) A stored member later seen with same_network=False is stored
        as neighbour; runtime values are still not persisted."""
        hass = _SetupHass()
        entry = _probe_entry({CONF_SIDEBAR_PANEL: False, CONF_SPATIAL_HUB: False})
        mac = "54:FE:E3:00:00:0B"
        entry.data["devices"] = [{"mac": mac, "membership": MEMBER, "model": "Neighbour"}]
        await self._setup(hass, entry)
        hass.config_updates.clear()

        coordinator = hass.data[DOMAIN][entry.entry_id]
        seen = coordinator._devices_seen_callbacks[0]
        seen([{
            **coordinator.devices[mac],
            "same_network": False,
            "tx_rate": 0,
            "rx_rate": 0,
            "_online": True,
        }])

        self.assertEqual(
            [{
                "mac": mac,
                "membership": NEIGHBOUR,
                "model": "Neighbour",
                "same_network": False,
            }],
            entry.data["devices"],
        )
        self.assertEqual(1, len(hass.config_updates))

    async def test_offline_member_without_data_stays_member(self):
        """(#21) Missing membership data must never demote an own adapter."""
        hass = _SetupHass()
        entry = _probe_entry({CONF_SIDEBAR_PANEL: False, CONF_SPATIAL_HUB: False})
        mac = "54:FE:E3:00:00:0C"
        stored = {"mac": mac, "membership": MEMBER, "same_network": True}
        entry.data["devices"] = [dict(stored)]
        await self._setup(hass, entry)

        coordinator = hass.data[DOMAIN][entry.entry_id]
        seen = coordinator._devices_seen_callbacks[0]
        # A station answering without any membership evidence ...
        seen([{"mac": mac, "same_network": None, "tx_rate": 0, "rx_rate": 0}])
        # ... and the bare offline record both leave the entry untouched.
        seen([{"mac": mac, "membership": MEMBER, "_online": False}])

        self.assertEqual([stored], entry.data["devices"])
        self.assertEqual([], hass.config_updates)

    async def test_unchanged_membership_does_not_update_entry(self):
        """(#21) Re-seeing a known station unchanged writes nothing."""
        hass = _SetupHass()
        entry = _probe_entry({CONF_SIDEBAR_PANEL: False, CONF_SPATIAL_HUB: False})
        member = {"mac": "54:FE:E3:00:00:0D", "membership": MEMBER, "same_network": True}
        neighbour = {
            "mac": "54:FE:E3:00:00:0E",
            "membership": NEIGHBOUR,
            "same_network": False,
        }
        entry.data["devices"] = [dict(member), dict(neighbour)]
        await self._setup(hass, entry)

        coordinator = hass.data[DOMAIN][entry.entry_id]
        seen = coordinator._devices_seen_callbacks[0]
        seen([
            {**member, "tx_rate": 300, "rx_rate": 200, "_online": True},
            {**neighbour, "tx_rate": 0, "rx_rate": 0, "_online": True},
        ])

        self.assertEqual([member, neighbour], entry.data["devices"])
        self.assertEqual([], hass.config_updates)

    async def test_setup_preloads_notification_catalogs(self):
        """(#12) Alerts are raised from the poll callback on the event loop,
        so setup must warm the catalog lru_cache in the executor first — the
        first alert may not open a translation file on the loop."""
        from custom_components.powerline import alert_translations

        alert_translations._catalog.cache_clear()
        hass = _SetupHass()
        entry = _probe_entry({
            CONF_SIDEBAR_PANEL: False,
            CONF_SPATIAL_HUB: False,
        })

        await self._setup(hass, entry)

        self.assertEqual(
            len(alert_translations.LOCALES),
            alert_translations._catalog.cache_info().currsize,
        )

    async def test_setup_flushes_history_on_stop(self):
        """(#11) The cadence save only runs on polls; setup must register the
        EVENT_HOMEASSISTANT_STOP listener so short sessions flush the last
        few minutes of link-rate history instead of dropping it."""
        hass = _SetupHass()
        entry = _probe_entry({
            CONF_SIDEBAR_PANEL: False,
            CONF_SPATIAL_HUB: False,
        })

        await self._setup(hass, entry)

        coordinator = hass.data[DOMAIN][entry.entry_id]
        self.assertEqual(
            [coordinator.async_flush_history],
            hass.bus.listeners[EVENT_HOMEASSISTANT_STOP],
        )

        # And the flush really writes through to the store.
        class _SaveStore:
            def __init__(self):
                self.saved = []

            async def async_save(self, data):
                self.saved.append(data)

        coordinator.history_store = _SaveStore()
        await coordinator.async_flush_history("event")
        self.assertEqual(1, len(coordinator.history_store.saved))

    async def test_setup_without_raw_sockets_and_without_probe_fails_cleanly(self):
        """(#9 K8) The setup error path: no raw sockets and no probe must
        return False instead of half-registering anything."""
        from unittest.mock import patch

        hass = _SetupHass()
        entry = _entry()
        entry.data = {"interface": None, "devices": []}

        with patch("custom_components.powerline.is_available", return_value=False):
            ok = await integration.async_setup_entry(hass, entry)

        self.assertFalse(ok)
        self.assertNotIn(DOMAIN, hass.data)
        self.assertIsNone(hass.forwarded)

    async def test_unload_entry_drops_the_coordinator(self):
        hass = _SetupHass()
        entry = _probe_entry({
            CONF_SIDEBAR_PANEL: False,
            CONF_SPATIAL_HUB: False,
        })
        await self._setup(hass, entry)

        ok = await integration.async_unload_entry(hass, entry)

        self.assertTrue(ok)
        self.assertNotIn(entry.entry_id, hass.data[DOMAIN])
        self.assertEqual((entry, integration.PLATFORMS), hass.unloaded)
