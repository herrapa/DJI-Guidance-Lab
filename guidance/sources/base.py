"""Shared by all data sources: the subscription choice and the Source base class."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Callable

from .. import sdk
from ..events import Event
from ..i18n import tr

FREQ_HZ = {sdk.FREQ_5HZ: 5, sdk.FREQ_10HZ: 10, sdk.FREQ_20HZ: 20}


@dataclass
class SubscriptionConfig:
    grey_left: list = field(default_factory=lambda: [1])
    grey_right: list = field(default_factory=list)
    depth: list = field(default_factory=lambda: [1])
    disparity: list = field(default_factory=list)
    imu: bool = True
    ultrasonic: bool = True
    velocity: bool = True
    obstacle: bool = True
    motion: bool = True
    freq: int = sdk.FREQ_10HZ
    use_device_config: bool = False

    def to_dict(self):
        return asdict(self)


Sink = Callable[[Event], None]
Log = Callable[[str], None]


class Source:
    name = "source"

    def __init__(self, sink: Sink, log: Log):
        self.sink = sink
        self.log = log
        # Set by the GUI. Called with an error message, from the source's own
        # thread, when the source stops by itself (not through close()).
        self.on_stopped: Callable[[str], None] | None = None

    def report_stopped(self, error: BaseException) -> None:
        """For a source's thread: log why it stopped and tell the GUI."""
        message = tr("{source} stopped: {error}", source=tr(self.name), error=repr(error))
        self.log(message)
        if self.on_stopped:
            self.on_stopped(message)

    def open(self) -> dict:
        raise NotImplementedError

    def apply(self, cfg: SubscriptionConfig) -> list[str]:
        return []

    def set_exposure(self, vbus, auto, brightness, exposure_ms, step) -> str:
        return tr("This source does not support exposure settings")

    def reset_exposure(self, vbus) -> str:
        return tr("This source does not support exposure settings")

    def extra_info(self) -> dict:
        return {}

    def close(self):
        pass
