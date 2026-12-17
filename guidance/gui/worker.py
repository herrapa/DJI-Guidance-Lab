"""En bakgrundstråd som kör blockerande källanrop (anslut, tillämpa, koppla från) i tur och ordning.

Resultat och fel levereras tillbaka till GUI-tråden via Qt-signaler, så
callbacks körs alltid i GUI-tråden.
"""
from __future__ import annotations

import queue
import threading
import traceback
from typing import Any, Callable, Optional

from PySide6 import QtCore

Callback = Optional[Callable[[Any], None]]


class Worker(QtCore.QObject):
    _done = QtCore.Signal(object, object)  # (callback, resultat)
    _failed = QtCore.Signal(str, object)  # (meddelande, felcallback)
    error = QtCore.Signal(str)  # för loggning i GUI:t

    def __init__(self, parent=None):
        super().__init__(parent)
        self._jobs: queue.Queue = queue.Queue()
        self._done.connect(lambda cb, result: cb(result) if cb else None)
        self._failed.connect(self._on_failed)
        threading.Thread(target=self._run, daemon=True, name="source-worker").start()

    def submit(self, fn: Callable[[], Any], on_done: Callback = None, label: str = "", on_error: Callback = None) -> None:
        """Kör fn() i arbetstråden. on_done(resultat) / on_error(meddelande) körs i GUI-tråden."""
        self._jobs.put((fn, on_done, label, on_error))

    def _run(self) -> None:
        while True:
            fn, on_done, label, on_error = self._jobs.get()
            try:
                self._done.emit(on_done, fn())
            except Exception as e:
                self._failed.emit(f"{label}: {e}\n{traceback.format_exc(limit=3)}", on_error)

    def _on_failed(self, message: str, on_error: Callback) -> None:
        self.error.emit(message)
        if on_error:
            on_error(message)
