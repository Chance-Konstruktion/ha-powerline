"""Evidence-backed virtual HomePlug adapter profiles."""

from .broadcom_av1000 import BroadcomAv1000
from .fritz1220e import Fritz1220E
from .qca7420_av500 import Qca7420Av500

__all__ = ["BroadcomAv1000", "Fritz1220E", "Qca7420Av500"]
