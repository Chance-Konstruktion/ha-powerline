"""Unit tests for coordinator LED executor handling."""

import types
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, patch

# conftest.py installs all HA stubs before this module is collected.
from custom_components.powerline.coordinator import TpLinkPowerlineCoordinator
from custom_components.powerline.homeplug import HomeplugAV
from custom_components.powerline.homeplug.const import QCA_PIB_SIZE


class _FakeHass:
    def __init__(self, result=None, exc: Exception | None = None):
        self._result = result
        self._exc = exc

    async def async_add_executor_job(self, func, *args):
        if self._exc:
            raise self._exc
        return self._result


class TestCoordinatorLed(IsolatedAsyncioTestCase):
    async def test_async_set_led_uses_executor_job_result(self):
        fake = types.SimpleNamespace(
            hass=_FakeHass(result=True),
            hp=types.SimpleNamespace(set_led=MagicMock(return_value=True)),
            led_states={},
            devices={"AA:BB:CC:DD:EE:FF": {"same_network": True}},
            is_member_adapter=lambda mac: True,
        )

        result = await TpLinkPowerlineCoordinator.async_set_led(fake, "AA:BB:CC:DD:EE:FF", True)

        self.assertTrue(result)
        self.assertTrue(fake.led_states.get("AA:BB:CC:DD:EE:FF"))

    async def test_async_set_led_returns_false_on_exception(self):
        fake = types.SimpleNamespace(
            hass=_FakeHass(exc=RuntimeError("executor failed")),
            hp=types.SimpleNamespace(set_led=MagicMock(return_value=True)),
            led_states={},
            devices={"AA:BB:CC:DD:EE:FF": {"same_network": True}},
            is_member_adapter=lambda mac: True,
        )

        result = await TpLinkPowerlineCoordinator.async_set_led(fake, "AA:BB:CC:DD:EE:FF", False)

        self.assertFalse(result)

    async def test_async_set_led_returns_false_on_timeout(self):
        import asyncio

        class _TimeoutHass:
            async def async_add_executor_job(self, func, *args):
                await asyncio.sleep(100)

        fake = types.SimpleNamespace(
            hass=_TimeoutHass(),
            hp=types.SimpleNamespace(set_led=MagicMock()),
            led_states={},
            devices={"AA:BB:CC:DD:EE:FF": {"same_network": True}},
            is_member_adapter=lambda mac: True,
        )

        # Patch LED_SET_TIMEOUT to something tiny so the test is fast
        import custom_components.powerline.coordinator as coord_mod
        original = coord_mod.LED_SET_TIMEOUT
        coord_mod.LED_SET_TIMEOUT = 0.01
        try:
            result = await TpLinkPowerlineCoordinator.async_set_led(fake, "AA:BB:CC:DD:EE:FF", True)
        finally:
            coord_mod.LED_SET_TIMEOUT = original

        self.assertFalse(result)
        # State must NOT be updated on timeout
        self.assertNotIn("AA:BB:CC:DD:EE:FF", fake.led_states)


class TestCoordinatorAllLeds(IsolatedAsyncioTestCase):
    async def test_applies_to_every_adapter_and_refreshes(self):
        fake = types.SimpleNamespace(
            devices={
                "AA:BB:CC:DD:EE:01": {"same_network": True},
                "AA:BB:CC:DD:EE:02": {"same_network": True},
            },
            led_states={},
            async_set_led=AsyncMock(return_value=True),
            async_update_listeners=MagicMock(),
        )

        ok = await TpLinkPowerlineCoordinator.async_set_all_leds(fake, True)

        self.assertTrue(ok)
        self.assertEqual(2, fake.async_set_led.await_count)
        fake.async_set_led.assert_any_await("AA:BB:CC:DD:EE:01", True)
        fake.async_set_led.assert_any_await("AA:BB:CC:DD:EE:02", True)
        self.assertEqual({"AA:BB:CC:DD:EE:01": True, "AA:BB:CC:DD:EE:02": True},
                         fake.led_states)
        fake.async_update_listeners.assert_called_once()

    async def test_returns_false_and_skips_refresh_without_adapters(self):
        fake = types.SimpleNamespace(
            devices={},
            led_states={},
            async_set_led=AsyncMock(return_value=True),
            async_update_listeners=MagicMock(),
        )

        ok = await TpLinkPowerlineCoordinator.async_set_all_leds(fake, False)

        self.assertFalse(ok)
        fake.async_set_led.assert_not_awaited()
        fake.async_update_listeners.assert_not_called()

    async def test_reflects_requested_state_even_when_ack_missing(self):
        # Regression: a QCA (AV500) adapter can apply the LED write but drop the
        # close ack, so async_set_led returns False even though the LED changed.
        # The dashboard must still show the requested state for every adapter.
        fake = types.SimpleNamespace(
            devices={
                "AA:BB:CC:DD:EE:01": {"same_network": True},
                "AA:BB:CC:DD:EE:02": {"same_network": True},
            },
            led_states={"AA:BB:CC:DD:EE:01": True, "AA:BB:CC:DD:EE:02": True},
            async_set_led=AsyncMock(return_value=False),  # ack missing on both
            async_update_listeners=MagicMock(),
        )

        ok = await TpLinkPowerlineCoordinator.async_set_all_leds(fake, False)

        self.assertTrue(ok)
        self.assertEqual({"AA:BB:CC:DD:EE:01": False, "AA:BB:CC:DD:EE:02": False},
                         fake.led_states)
        fake.async_update_listeners.assert_called_once()

    async def test_refused_write_keeps_the_old_state(self):
        # Through the real HomeplugAV: one adapter says no, one stays silent.
        refusals = {
            # Broadcom: 0xA069 to the Set Parameter, the Apply is confirmed.
            "broadcom": lambda mme: {0xA058: (0xA069, b""), 0xA020: (0xA021, b"")}.get(mme),
            # Qualcomm: the PIB write is closed with status 31 00 30.
            "qualcomm": lambda mme: (0xA0B1, b"\x31\x00\x30") if mme == 0xA0B0 else None,
        }
        refusing, silent = "02:50:4C:00:00:01", "02:50:4C:00:00:02"
        for chipset, answer in refusals.items():
            with self.subTest(chipset=chipset):
                hp = HomeplugAV("eth0")
                hp._chipset_by_mac = {refusing: chipset, silent: chipset}

                def send_recv(_sock, frame, *_args, answer=answer, **_kwargs):
                    if frame[:6] != bytes.fromhex(refusing.replace(":", "")):
                        return []
                    reply = answer(int.from_bytes(frame[15:17], "little"))
                    return [(reply[0], refusing, bytes(20) + reply[1])] if reply else []

                class _Hass:
                    async def async_add_executor_job(self, func, *args):
                        return func(*args)

                fake = types.SimpleNamespace(
                    hass=_Hass(), hp=hp, is_member_adapter=lambda mac: True,
                    devices={mac: {"same_network": True} for mac in (refusing, silent)},
                    led_states={refusing: True, silent: True},
                    async_update_listeners=MagicMock(),
                )
                fake.async_set_led = types.MethodType(
                    TpLinkPowerlineCoordinator.async_set_led, fake)
                with patch.object(hp, "_send_recv", send_recv), \
                     patch.object(hp, "_open_hpav"), patch.object(hp, "_open_mx"), \
                     patch.object(hp, "_pib_size", return_value=QCA_PIB_SIZE), \
                     patch.object(hp, "_qca_read_pib", return_value=bytes(QCA_PIB_SIZE)), \
                     patch("time.sleep"):
                    ok = await TpLinkPowerlineCoordinator.async_set_all_leds(fake, False)

                self.assertFalse(ok)
                self.assertEqual({refusing: True, silent: False}, fake.led_states)

    async def test_unconfirmed_1220e_is_not_marked_successful(self):
        avm, other = "F0:B0:14:00:00:01", "EC:08:6B:00:00:02"
        fake = types.SimpleNamespace(
            devices={mac: {"same_network": True} for mac in (avm, other)},
            led_states={avm: True, other: True},
            async_set_led=AsyncMock(side_effect=[False, True]),
            async_update_listeners=MagicMock(),
        )
        self.assertFalse(await TpLinkPowerlineCoordinator.async_set_all_leds(fake, False))
        self.assertEqual(fake.led_states, {avm: True, other: False})
        self.assertEqual(fake.async_set_led.await_count, 2)
