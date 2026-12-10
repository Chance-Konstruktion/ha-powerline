"""Composed HomeplugAV facade and module-level entry points."""
import asyncio
import socket

from .const import ETHERTYPE_HPAV
from .frames import _find_interface, list_candidate_interfaces
from ._base import _HomeplugBase
from .discovery import DiscoveryMixin
from .state import StateMixin
from .pib import QcaPibMixin
from .control import ControlMixin
from .diagnostics import DiagnosticsMixin
from .fritz import FritzMixin
from .av1300 import Av1300Mixin


class HomeplugAV(
    _HomeplugBase,
    FritzMixin,
    Av1300Mixin,
    DiscoveryMixin,
    StateMixin,
    QcaPibMixin,
    ControlMixin,
    DiagnosticsMixin,
):
    """Dual-protocol HomePlug AV adapter control, composed from mixins."""


async def async_discover(interface: str | None = None,
                         timeout: float = 5.0) -> list[dict]:
    loop = asyncio.get_running_loop()

    def _run() -> list[dict]:
        # The constructor runs _find_interface() (/sys I/O) when no interface
        # is stored — that must not block the event loop, so the whole run
        # (build + discover) happens in the executor.
        hp = HomeplugAV(interface)
        try:
            return hp.discover(timeout)
        finally:
            # discover() closes its sockets on the success path; a send/recv
            # exception must not leak the two raw sockets.
            hp._close()

    return await loop.run_in_executor(None, _run)

async def async_diagnose(interface: str | None = None,
                         timeout: float = 10.0) -> str:
    loop = asyncio.get_running_loop()

    def _run() -> str:
        hp = HomeplugAV(interface)
        try:
            return hp.diagnose(timeout)
        finally:
            # diagnose() closes before returning; an exception mid-scan
            # would otherwise leave both sockets open.
            hp._close()

    return await loop.run_in_executor(None, _run)

def find_interface() -> str | None:
    return _find_interface()

def list_interfaces() -> list[str]:
    return list_candidate_interfaces()

def is_available() -> bool:
    try:
        s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW,
                          socket.htons(ETHERTYPE_HPAV))
        s.close()
        return True
    except (PermissionError, OSError):
        return False


__all__ = ["HomeplugAV", "find_interface", "is_available",
           "list_interfaces", "async_discover", "async_diagnose"]
