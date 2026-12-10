"""(#23) async_discover / async_diagnose entry points.

Two defects from the !66 review: an exception during discover()/diagnose()
leaked the two raw sockets (the close only ran on the success path), and
HomeplugAV() was constructed on the event loop — its constructor runs
_find_interface() with /sys I/O when no interface is stored.
"""

import asyncio
import threading
from unittest import TestCase
from unittest.mock import MagicMock, patch

from custom_components.powerline import homeplug as _MODULE
from custom_components.powerline.homeplug.discovery import DiscoveryMixin

HomeplugAV = _MODULE.HomeplugAV


class TestAsyncEntryPoints(TestCase):
    @staticmethod
    def _open_spy(opened):
        def fake_open_socket(self, ethertype, retries=2):
            sock = MagicMock()
            opened.append(sock)
            return sock
        return fake_open_socket

    def test_discover_closes_sockets_when_send_fails(self):
        opened = []
        with patch.object(HomeplugAV, "_open_socket", self._open_spy(opened)), \
             patch.object(HomeplugAV, "_send_recv",
                          side_effect=OSError("send: network is down")), \
             self.assertRaises(OSError):
            asyncio.run(_MODULE.async_discover("eth0", 1.0))

        # Both raw sockets (0x88E1 + 0x8912) were opened and both are closed.
        self.assertEqual(2, len(opened))
        for sock in opened:
            sock.close.assert_called_once()

    def test_diagnose_closes_sockets_when_send_fails(self):
        opened = []
        with patch.object(HomeplugAV, "_open_socket", self._open_spy(opened)), \
             patch.object(HomeplugAV, "_send_recv",
                          side_effect=OSError("send: network is down")), \
             patch(
                 "custom_components.powerline.homeplug.diagnostics.get_iface_mac",
                 return_value=b"\x02" * 6,
             ), \
             self.assertRaises(OSError):
            asyncio.run(_MODULE.async_diagnose("eth0", 1.0))

        self.assertEqual(2, len(opened))
        for sock in opened:
            sock.close.assert_called_once()

    def test_homeplug_is_built_off_the_event_loop(self):
        idents = []

        def fake_find_interface():
            idents.append(threading.get_ident())
            return "eth0"

        with patch(
            "custom_components.powerline.homeplug._base._find_interface",
            fake_find_interface,
        ), patch.object(DiscoveryMixin, "discover", return_value=[]):
            asyncio.run(_MODULE.async_discover(None, 1.0))

        # The constructor ran _find_interface() — but in the executor, not
        # on the event loop thread that awaited async_discover().
        self.assertEqual(1, len(idents))
        self.assertNotEqual(threading.get_ident(), idents[0])
