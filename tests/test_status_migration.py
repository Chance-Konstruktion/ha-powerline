"""The old-status migration removes only the old per-adapter sensors.

Before the fix every sensor whose unique_id ended in '_online' was removed
on each start, including the current network sensor
'tplink_plc_adapters_online', so its user name and area were lost.
"""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

# conftest.py installs all HA stubs before this module is collected.
import custom_components.powerline as integration


class _FakeRegistry:
    def __init__(self, entities):
        self.entities = entities
        self.removed = []

    def async_remove(self, entity_id):
        self.removed.append(entity_id)


def _entity(domain, unique_id, entity_id):
    return SimpleNamespace(domain=domain, unique_id=unique_id, entity_id=entity_id)


class TestMigrateOldStatusEntities(TestCase):
    def _run(self, entities):
        reg = _FakeRegistry(entities)
        entry = SimpleNamespace(entry_id="e1")
        with patch.object(integration.er, "async_get", return_value=reg, create=True), patch.object(
            integration.er,
            "async_entries_for_config_entry",
            side_effect=lambda r, eid: r.entities,
            create=True,
        ):
            integration._migrate_old_status_entities(object(), entry)
        return reg.removed

    def test_removes_old_per_adapter_status_sensor(self):
        removed = self._run(
            [_entity("sensor", "plc_aabbccddee01_online", "sensor.adapter_status")]
        )
        self.assertEqual(removed, ["sensor.adapter_status"])

    def test_keeps_network_adapters_online_sensor(self):
        removed = self._run(
            [
                _entity(
                    "sensor",
                    "tplink_plc_adapters_online",
                    "sensor.network_powerline_network_adapter_online",
                )
            ]
        )
        self.assertEqual(removed, [])

    def test_keeps_current_binary_sensor(self):
        removed = self._run(
            [_entity("binary_sensor", "plc_aabbccddee01_online", "binary_sensor.adapter_online")]
        )
        self.assertEqual(removed, [])
