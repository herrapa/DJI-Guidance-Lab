"""Playback of a .grec recording at its original pace (or faster/slower)."""
from __future__ import annotations

import threading
import time

from ..i18n import N_, tr
from ..recording import read_recording
from .base import Source

WAIT_SLICE_S = 0.1  # how often a wait re-checks stop, pause and speed


class PlaybackClock:
    """Maps recording time to wall-clock time at an adjustable speed.

    The anchor is (recording time, wall time, speed). When the speed changes,
    the clock re-anchors at the current playback position, so only the rest
    of the recording is played at the new speed.
    """

    def __init__(self):
        self.anchor: tuple[float, float, float] | None = None

    def reset(self) -> None:
        """Forget the anchor (e.g. after a pause); the next event plays immediately."""
        self.anchor = None

    def delay(self, t_rec: float, speed: float, now: float) -> float:
        """Seconds to wait before the event recorded at t_rec should be played."""
        speed = max(speed, 0.01)
        if self.anchor is None:
            self.anchor = (t_rec, now, speed)
        elif self.anchor[2] != speed:
            rec0, wall0, old_speed = self.anchor
            self.anchor = (rec0 + (now - wall0) * old_speed, now, speed)
        rec0, wall0, speed = self.anchor
        return (t_rec - rec0) / speed - (now - wall0)


class PlaybackSource(Source):
    name = N_("Playback")

    def __init__(self, sink, log, path, speed=1.0, loop=True):
        super().__init__(sink, log)
        self.path = path
        self.speed = speed
        self.loop = loop
        self.paused = False
        self._stop = threading.Event()
        self._thread = None
        self.info = {}

    def open(self) -> dict:
        info, gen = read_recording(self.path)
        gen.close()
        self.info = dict(info)
        self.info["source"] = tr("Playback: {path}", path=self.path)
        self.log(tr("Opened recording {path}", path=self.path))
        return self.info

    def apply(self, cfg):
        if not self._thread:
            self._thread = threading.Thread(target=self._run, daemon=True, name="playback")
            self._thread.start()
        return [tr("Playback shows what was recorded; the subscription settings have no effect.")]

    def _run(self):
        try:
            self._play()
        except Exception as e:  # e.g. the file was moved or is corrupt
            self.report_stopped(e)

    def _play(self):
        clock = PlaybackClock()
        while not self._stop.is_set():
            _, gen = read_recording(self.path)
            clock.reset()
            n = 0
            try:
                for ev in gen:
                    if not self._wait_until_due(clock, ev.t_host):
                        return
                    ev.t_host = time.time()
                    self.sink(ev)
                    n += 1
            finally:
                gen.close()
            self.log(tr("Playback: end of file ({count} records), restarting", count=n) if self.loop else tr("Playback: end of file ({count} records)", count=n))
            if not self.loop or n == 0:
                return

    def _wait_until_due(self, clock: PlaybackClock, t_rec: float) -> bool:
        """Waits until the event is due, honouring pause and speed changes. False if stopped."""
        while not self._stop.is_set():
            if self.paused:
                clock.reset()
                self._stop.wait(WAIT_SLICE_S)
                continue
            remaining = clock.delay(t_rec, self.speed, time.time())
            if remaining <= 0:
                return True
            self._stop.wait(min(remaining, WAIT_SLICE_S))
        return False

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
