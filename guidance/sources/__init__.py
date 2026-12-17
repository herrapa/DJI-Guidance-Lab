"""Data sources: the real Guidance (SDK), the simulator and playback.

Every source delivers Event objects to a sink function from its own thread.
Blocking calls (open/apply/close) are made from the GUI's worker thread.
"""
from .base import FREQ_HZ, Source, SubscriptionConfig
from .device import SdkSource
from .playback import PlaybackSource
from .simulator import SimSource

__all__ = ["FREQ_HZ", "Source", "SubscriptionConfig", "SdkSource", "SimSource", "PlaybackSource"]
