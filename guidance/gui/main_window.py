"""Huvudfönstret: kopplar ihop källa, arbetstråd, sidopanel och flikar.

Dataflöde: källan anropar _sink() från sin egen tråd -> kö -> _tick() i
GUI-tråden (var 30:e ms) uppdaterar telemetri, inspelning och vyer.
"""
from __future__ import annotations

import enum
import queue
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from ..recording import Recorder
from ..sources import PlaybackSource, SdkSource, SimSource, Source, SubscriptionConfig
from ..telemetry import EventStats, TelemetryState
from .cloud import CloudView
from .control_panel import ControlPanel
from .depth_view import AutoRange
from .image_view import ImageGrid
from .overview import RadarWidget
from .plots import TelemetryPlots
from .raw_view import RawPanel
from .snapshot import save_snapshot
from .theme import STATUS_CRIT, apply_theme, mono_font
from .worker import Worker

ROOT = Path(__file__).resolve().parents[2]
RECORDINGS_DIR = ROOT / "recordings"
CAPTURES_DIR = ROOT / "captures"

SOURCE_DEVICE, SOURCE_SIMULATOR, SOURCE_PLAYBACK = range(3)
PLAYBACK_SPEEDS = [0.25, 0.5, 1.0, 2.0, 4.0]
TICK_MS = 30
SLOW_REFRESH_S = 0.066  # grafer, rådata, översikt och statusrad (~15 Hz)
CLOUD_REFRESH_S = 0.1
MAX_EVENTS_PER_TICK = 2000


class ConnState(enum.Enum):
    DISCONNECTED = "Frånkopplad"
    BUSY = "Arbetar…"
    CONNECTED = "Ansluten"
    STREAMING = "Strömmar"
    FAILED = "Fel"

    @property
    def is_connected(self) -> bool:
        return self in (ConnState.CONNECTED, ConnState.STREAMING)


class MainWindow(QtWidgets.QMainWindow):
    _log_requested = QtCore.Signal(str)  # loggning från källornas trådar

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Guidance Lab – DJI Guidance via USB")
        self.resize(1500, 920)
        self.worker = Worker(self)
        self.worker.error.connect(self._on_worker_error)
        self._log_requested.connect(self.log)
        self.events: queue.SimpleQueue = queue.SimpleQueue()
        self.source: Source | None = None
        self.info: dict = {}
        self.config: SubscriptionConfig | None = None
        self.recorder: Recorder | None = None
        self.state = TelemetryState()
        self.stats = EventStats()
        self.auto_range = AutoRange()
        self._new_image = False
        self._last_cloud = 0.0
        self._last_slow = 0.0

        self._build_toolbar()
        self._build_tabs()
        self._build_side_panel()
        self._build_status_bar()
        self._set_conn_state(ConnState.DISCONNECTED)

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(TICK_MS)

    # ------------------------------------------------------------------ UI
    def _build_toolbar(self) -> None:
        tb = self.addToolBar("Huvud")
        tb.setMovable(False)
        tb.addWidget(QtWidgets.QLabel(" Källa: "))
        self.source_choice = QtWidgets.QComboBox()
        self.source_choice.addItems(["Guidance (USB)", "Simulator", "Uppspelning (.grec)…"])
        tb.addWidget(self.source_choice)
        self.connect_button = self._button(tb, "Anslut", self.connect_source)
        self.disconnect_button = self._button(tb, "Koppla från", self.disconnect_source)
        tb.addSeparator()
        self.record_button = self._button(tb, "● Spela in", None, checkable=True)
        self.record_button.toggled.connect(self.set_recording)
        snapshot = self._button(tb, "Ögonblicksbild", self.snapshot)
        snapshot.setToolTip("Sparar bilder (PNG), djup (.npy), punktmoln (.ply) och telemetri (.json) i captures/")
        tb.addSeparator()
        self.pause_button = self._button(tb, "Paus", None, checkable=True)
        self.pause_button.toggled.connect(self._on_pause_toggled)
        tb.addWidget(QtWidgets.QLabel(" Hastighet: "))
        self.speed_choice = QtWidgets.QComboBox()
        self.speed_choice.addItems([f"{s:g}×" for s in PLAYBACK_SPEEDS])
        self.speed_choice.setCurrentIndex(PLAYBACK_SPEEDS.index(1.0))
        self.speed_choice.currentIndexChanged.connect(self._on_speed_changed)
        tb.addWidget(self.speed_choice)

    @staticmethod
    def _button(toolbar, text, on_click, checkable=False) -> QtWidgets.QPushButton:
        button = QtWidgets.QPushButton(text)
        button.setCheckable(checkable)
        if on_click:
            button.clicked.connect(on_click)
        toolbar.addWidget(button)
        return button

    def _build_tabs(self) -> None:
        self.tabs = QtWidgets.QTabWidget()
        self.images = ImageGrid()
        self.overview = RadarWidget()
        self.plots = TelemetryPlots()
        self.cloud = CloudView()
        self.raw = RawPanel(self.stats)
        self.log_view = QtWidgets.QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(mono_font())
        for widget, title in ((self.images, "Bilder"), (self.overview, "Översikt"), (self.plots, "Grafer"), (self.cloud, "3D-moln"), (self.raw, "Rådata"), (self.log_view, "Logg")):
            self.tabs.addTab(widget, title)
        self.setCentralWidget(self.tabs)

    def _build_side_panel(self) -> None:
        self.panel = ControlPanel()
        dock = QtWidgets.QDockWidget("Konfiguration", self)
        dock.setFeatures(QtWidgets.QDockWidget.DockWidgetMovable | QtWidgets.QDockWidget.DockWidgetFloatable)
        dock.setWidget(self.panel)
        self.addDockWidget(QtCore.Qt.LeftDockWidgetArea, dock)
        self.panel.subscription.apply_requested.connect(self.apply_config)
        self.panel.device.extra_info_requested.connect(self._read_extra_info)
        self.panel.exposure.exposure_requested.connect(self._set_exposure)
        self.panel.exposure.reset_requested.connect(self._reset_exposure)
        self.panel.view.changed.connect(self.auto_range.reset)
        self.panel.view.radar_range_changed.connect(self.overview.set_max_range)
        self.panel.view.plot_window_changed.connect(lambda s: setattr(self.plots, "window_s", s))

    def _build_status_bar(self) -> None:
        self.state_label = QtWidgets.QLabel()
        self.rate_label = QtWidgets.QLabel()
        self.record_label = QtWidgets.QLabel()
        self.statusBar().addWidget(self.state_label)
        self.statusBar().addWidget(self.rate_label, 1)
        self.statusBar().addPermanentWidget(self.record_label)

    # ------------------------------------------------------------ tillstånd
    def _set_conn_state(self, state: ConnState) -> None:
        self.conn_state = state
        self.state_label.setText(f"  {state.value}  ")
        busy = state is ConnState.BUSY
        idle = not state.is_connected and not busy
        self.connect_button.setEnabled(idle)
        self.source_choice.setEnabled(idle)
        self.disconnect_button.setEnabled(state.is_connected)
        self.panel.set_connection(state.is_connected, busy, isinstance(self.source, SdkSource))
        is_playback = isinstance(self.source, PlaybackSource) and state.is_connected
        self.pause_button.setEnabled(is_playback)
        self.speed_choice.setEnabled(is_playback)

    def log(self, message: str) -> None:
        self.log_view.appendPlainText(f"[{datetime.now():%H:%M:%S}] {message}")

    def _log_from_any_thread(self, message: str) -> None:
        self._log_requested.emit(message)  # köas till GUI-tråden

    def _on_worker_error(self, message: str) -> None:
        self.log("FEL: " + message)
        self.statusBar().showMessage(message.splitlines()[0], 10000)

    # -------------------------------------------------------------- källor
    def _sink(self, ev) -> None:
        """Anropas från källans tråd."""
        self.events.put(ev)

    def _create_source(self) -> Source | None:
        choice = self.source_choice.currentIndex()
        if choice == SOURCE_DEVICE:
            return SdkSource(self._sink, self._log_from_any_thread)
        if choice == SOURCE_SIMULATOR:
            return SimSource(self._sink, self._log_from_any_thread)
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Öppna inspelning", str(RECORDINGS_DIR), "Guidance-inspelning (*.grec)")
        if not path:
            return None
        return PlaybackSource(self._sink, self._log_from_any_thread, path, speed=self._playback_speed())

    def connect_source(self) -> None:
        source = self._create_source()
        if source is None:
            return
        self.source = source
        self._reset_views()
        self._set_conn_state(ConnState.BUSY)
        self.worker.submit(source.open, self._on_opened, "Anslut", on_error=lambda _m: self._on_open_failed(source))

    def _on_open_failed(self, source: Source) -> None:
        self.worker.submit(source.close)  # städa upp halvöppnad källa; fel här loggas bara
        self.source = None
        self._set_conn_state(ConnState.FAILED)

    def _on_opened(self, info: dict) -> None:
        self.info = info or {}
        self.panel.device.show_info(self.info)
        self.log(f"Ansluten: {self.info.get('source')} · {self.info.get('device_type')} · online={self.info.get('online')}")
        self._set_conn_state(ConnState.CONNECTED)
        self.apply_config()

    def apply_config(self) -> None:
        source = self.source
        if source is None:
            return
        cfg = self.panel.subscription.config()
        n_depth = len(set(cfg.depth) | set(cfg.disparity))
        if n_depth > 2 and not cfg.use_device_config and isinstance(source, SdkSource):
            self.log(f"Obs: djup/disparitet valt för {n_depth} riktningar – SDK:t tillåter troligen bara 2.")
        self.config = cfg
        self._set_conn_state(ConnState.BUSY)
        self.worker.submit(lambda: source.apply(cfg), self._on_applied, "Tillämpa", on_error=lambda _m: self._set_conn_state(ConnState.CONNECTED))

    def _on_applied(self, warnings: list[str]) -> None:
        for w in warnings or []:
            self.log("Obs: " + w)
        self._set_conn_state(ConnState.STREAMING)
        self.log("Prenumeration tillämpad.")

    def disconnect_source(self) -> None:
        self.record_button.setChecked(False)
        source = self.source
        if source is None:
            return
        self._set_conn_state(ConnState.BUSY)
        self.worker.submit(source.close, lambda _r: self._on_closed(), "Koppla från", on_error=lambda _m: self._on_closed())

    def _on_closed(self) -> None:
        self.source = None
        self._set_conn_state(ConnState.DISCONNECTED)
        self.log("Frånkopplad.")

    def _read_extra_info(self) -> None:
        source = self.source
        if isinstance(source, SdkSource):
            self.log("Läser extra info…")
            self.worker.submit(source.extra_info, lambda info: [self.log(f"  {k}: {v}") for k, v in info.items()], "Extra info")

    def _set_exposure(self, vbus: int, auto: bool, brightness: int, exposure_ms: float, step: float) -> None:
        source = self.source
        if source is not None:
            self.worker.submit(lambda: source.set_exposure(vbus, auto, brightness, exposure_ms, step), self.log, "Exponering")

    def _reset_exposure(self, vbus: int) -> None:
        source = self.source
        if source is not None:
            self.worker.submit(lambda: source.reset_exposure(vbus), self.log, "Exponering")

    def _playback_speed(self) -> float:
        return PLAYBACK_SPEEDS[self.speed_choice.currentIndex()]

    def _on_speed_changed(self) -> None:
        if isinstance(self.source, PlaybackSource):
            self.source.speed = self._playback_speed()

    def _on_pause_toggled(self, paused: bool) -> None:
        if isinstance(self.source, PlaybackSource):
            self.source.paused = paused

    def _reset_views(self) -> None:
        self.state = TelemetryState()
        self.stats.reset()
        self.auto_range.reset()
        self.images.clear()
        self.plots.reset()
        self.raw.reset()
        self.overview.show_state(self.state)

    # ----------------------------------------------------------- dataflöde
    def _tick(self) -> None:
        for _ in range(MAX_EVENTS_PER_TICK):
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            self._handle(ev)
        now = time.time()
        if self._new_image and self.state.image is not None:
            self._new_image = False
            self._show_image(self.state.image, now)
        if now - self._last_slow > SLOW_REFRESH_S:
            self._last_slow = now
            current = self.tabs.currentWidget()
            if current is self.plots:
                self.plots.refresh()
            elif current is self.raw:
                self.raw.refresh(self.state.summaries())
            self.overview.show_state(self.state)
            self._update_status_bar(now)

    def _handle(self, ev) -> None:
        self.stats.note(ev)
        self.state.update(ev)
        self.plots.push_event(ev)
        if ev.kind == "image":
            self._new_image = True
        if self.recorder is not None:
            try:
                self.recorder.write(ev)
            except Exception as e:
                self.log(f"Inspelningsfel: {e}")
                self.record_button.setChecked(False)

    def _show_image(self, frame, now: float) -> None:
        view_box = self.panel.view
        cali = self.info.get("cali")
        if view_box.auto_range_enabled:
            rng = self.auto_range.update(frame, cali)
            if rng:
                view_box.set_range(*rng)
        view = view_box.depth_view()
        self.images.update_frame(frame, view, cali)
        if self.tabs.currentWidget() is self.cloud and now - self._last_cloud > CLOUD_REFRESH_S:
            self._last_cloud = now
            self.cloud.update_frame(frame, view, cali)

    def _update_status_bar(self, now: float) -> None:
        rates = [f"{kind} {self.stats.current_rate(kind, now):.0f} Hz" for kind in self.stats.kinds if self.stats.current_rate(kind, now) > 0]
        self.rate_label.setText("   ".join(rates))
        if self.recorder is not None:
            self.record_label.setText(f"<span style='color:{STATUS_CRIT}'>●</span> REC {self.recorder.count} poster, {self.recorder.bytes / 1e6:.1f} MB")

    # ---------------------------------------------------- inspelning m.m.
    def set_recording(self, on: bool) -> None:
        if on and self.recorder is None:
            RECORDINGS_DIR.mkdir(exist_ok=True)
            path = RECORDINGS_DIR / f"guidance_{datetime.now():%Y%m%d_%H%M%S}.grec"
            header = dict(self.info, config=(self.config or SubscriptionConfig()).to_dict())
            self.recorder = Recorder(path, header)
            self.record_button.setText("■ Stoppa inspelning")
            self.log(f"Spelar in till {path}")
        elif not on and self.recorder is not None:
            self.recorder.close()
            self.log(f"Inspelning sparad: {self.recorder.path} ({self.recorder.count} poster)")
            self.recorder = None
            self.record_button.setText("● Spela in")
            self.record_label.setText("")

    def snapshot(self) -> None:
        directory = CAPTURES_DIR / f"{datetime.now():%Y%m%d_%H%M%S}"
        written = save_snapshot(directory, self.state, self.info, self.panel.view.depth_view())
        self.log(f"Ögonblicksbild sparad i {directory} ({len(written)} filer)")
        self.statusBar().showMessage(f"Sparat i {directory}", 6000)

    def closeEvent(self, e) -> None:
        self.set_recording(False)
        source = self.source
        if source is not None:
            closed = threading.Event()
            self.worker.submit(lambda: (source.close(), closed.set()))
            closed.wait(5)
        super().closeEvent(e)


def main(argv=None) -> int:
    argv = sys.argv if argv is None else argv
    app = QtWidgets.QApplication(argv)
    apply_theme(app)
    window = MainWindow()
    if "--sim" in argv:
        window.source_choice.setCurrentIndex(SOURCE_SIMULATOR)
        QtCore.QTimer.singleShot(200, window.connect_source)
    window.show()
    return app.exec()
