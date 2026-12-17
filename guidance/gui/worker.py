"""A background thread that runs blocking source calls (connect, apply, disconnect) one at a time.

Results and errors are delivered back to the GUI thread through Qt signals,
so callbacks always run in the GUI thread.
"""
from __future__ import annotations

import queue
import threading
import traceback
from typing import Any, Callable, Optional

from PySide6 import QtCore

Callback = Optional[Callable[[Any], None]]


class Worker(QtCore.QObject):
    _done = QtCore.Signal(object, object)  # (callback, result)
    _failed = QtCore.Signal(str, object)  # (message, error callback)
    error = QtCore.Signal(str)  # for logging in the GUI

    def __init__(self, parent=None):
        super().__init__(parent)
        self._jobs: queue.Queue = queue.Queue()
        self._done.connect(lambda cb, result: cb(result) if cb else None)
        self._failed.connect(self._on_failed)
        threading.Thread(target=self._run, daemon=True, name="source-worker").start()

    def submit(self, fn: Callable[[], Any], on_done: Callback = None, label: str = "", on_error: Callback = None) -> None:
        """Runs fn() in the worker thread. on_done(result) / on_error(message) run in the GUI thread."""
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
