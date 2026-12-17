"""Uppspelning av en .grec-inspelning i originaltakt (eller snabbare/långsammare)."""
from __future__ import annotations

import threading
import time

from ..recording import read_recording
from .base import Source


class PlaybackSource(Source):
    name = "Uppspelning"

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
        self.info["source"] = f"Uppspelning: {self.path}"
        self.log(f"Öppnade inspelning {self.path}")
        return self.info

    def apply(self, cfg):
        if not self._thread:
            self._thread = threading.Thread(target=self._run, daemon=True, name="playback")
            self._thread.start()
        return ["Uppspelning visar det som spelades in; prenumerationsvalen påverkar inte."]

    def _run(self):
        while not self._stop.is_set():
            _, gen = read_recording(self.path)
            t_rec0 = t_wall0 = None
            n = 0
            for ev in gen:
                if self._stop.is_set():
                    gen.close()
                    return
                while self.paused and not self._stop.is_set():
                    time.sleep(0.05)
                    t_rec0 = None
                if t_rec0 is None:
                    t_rec0, t_wall0 = ev.t_host, time.time()
                delay = (ev.t_host - t_rec0) / max(self.speed, 0.01) - (time.time() - t_wall0)
                if delay > 0:
                    self._stop.wait(min(delay, 2.0))
                ev.t_host = time.time()
                self.sink(ev)
                n += 1
            self.log(f"Uppspelning: slut på filen ({n} poster)" + (", börjar om" if self.loop else ""))
            if not self.loop or n == 0:
                return

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
