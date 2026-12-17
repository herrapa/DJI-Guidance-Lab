"""Datakällor: riktig Guidance (SDK), simulator och uppspelning.

Alla källor levererar Event-objekt till en sink-funktion från en egen tråd.
Blockerande anrop (open/apply/close) görs från GUI:ts arbetstråd.
"""
from .base import FREQ_HZ, Source, SubscriptionConfig
from .device import SdkSource
from .playback import PlaybackSource
from .simulator import SimSource

__all__ = ["FREQ_HZ", "Source", "SubscriptionConfig", "SdkSource", "SimSource", "PlaybackSource"]
