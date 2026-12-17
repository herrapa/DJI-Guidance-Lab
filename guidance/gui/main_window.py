"""The main window: ties together source, worker thread, side panel and tabs.

Data flow: the source calls _sink() from its own thread -> queue -> _tick()
in the GUI thread (every 30 ms) updates telemetry, recording and views.
"""
from __future__ import annotations

import enum
import queue
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from ..events import KIND_NAMES
from ..i18n import LANGUAGES, N_, current_language, set_language, tr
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
SLOW_REFRESH_S = 0.066  # plots, raw data, overview and status bar (~15 Hz)
CLOUD_REFRESH_S = 0.1
MAX_EVENTS_PER_TICK = 2000
SETTINGS = ("GuidanceLab", "GuidanceLab")  # QSettings organization, application


class ConnState(enum.Enum):
    DISCONNECTED = N_("Disconnected")
    BUSY = N_("Working…")
    CONNECTED = N_("Connected")
    STREAMING = N_("Streaming")
    FAILED = N_("Error")

    @property
    def is_connected(self) -> bool:
        return self in (ConnState.CONNECTED, ConnState.STREAMING)


class MainWindow(QtWidgets.QMainWindow):
    _log_requested = QtCore.Signal(str)  # logging from the sources' threads
    _source_stopped = QtCore.Signal(object, str)  # (source, message), from a source's thread

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Guidance Lab – DJI Guidance via USB")
        self.resize(1500, 920)
        self.worker = Worker(self)
        self.worker.error.connect(self._on_worker_error)
        self._log_requested.connect(self.log)
        self._source_stopped.connect(self._on_source_stopped)
        self._close_requested = False  # window close deferred until a device operation finishes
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

        self._build_menu()
        self._build_toolbar()
        self._build_tabs()
        self._build_side_panel()
        self._build_status_bar()
        self._set_conn_state(ConnState.DISCONNECTED)

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(TICK_MS)

    # ------------------------------------------------------------------ UI
    def _build_menu(self) -> None:
        menu = self.menuBar().addMenu(tr("&View"))
        language_menu = menu.addMenu(tr("Language"))
        group = QtGui.QActionGroup(self)
        for code, name in LANGUAGES.items():
            action = language_menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(code == current_language())
            action.triggered.connect(lambda _checked=False, c=code: self._choose_language(c))
            group.addAction(action)

    def _choose_language(self, code: str) -> None:
        QtCore.QSettings(*SETTINGS).setValue("language", code)
        if code == current_language():
            return
        previous = current_language()
        set_language(code)  # show the message in the chosen language...
        QtWidgets.QMessageBox.information(self, tr("Language"), tr("The new language is used the next time Guidance Lab starts."))
        set_language(previous)  # ...but keep this session consistent until restart

    def _build_toolbar(self) -> None:
        tb = self.addToolBar(tr("Main"))
        tb.setMovable(False)
        tb.addWidget(QtWidgets.QLabel(" " + tr("Source:") + " "))
        self.source_choice = QtWidgets.QComboBox()
        self.source_choice.addItems(["Guidance (USB)", tr("Simulator"), tr("Playback (.grec)…")])
        tb.addWidget(self.source_choice)
        self.connect_button = self._button(tb, tr("Connect"), self.connect_source)
        self.disconnect_button = self._button(tb, tr("Disconnect"), self.disconnect_source)
        tb.addSeparator()
        self.record_button = self._button(tb, tr("● Record"), None, checkable=True)
        self.record_button.toggled.connect(self.set_recording)
        snapshot = self._button(tb, tr("Snapshot"), self.snapshot)
        snapshot.setToolTip(tr("Saves images (PNG), depth (.npy), point cloud (.ply) and telemetry (.json) in captures/"))
        tb.addSeparator()
        self.pause_button = self._button(tb, tr("Pause"), None, checkable=True)
        self.pause_button.toggled.connect(self._on_pause_toggled)
        tb.addWidget(QtWidgets.QLabel(" " + tr("Speed:") + " "))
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
        tabs = ((self.images, tr("Images")), (self.overview, tr("Overview")), (self.plots, tr("Plots")), (self.cloud, tr("3D cloud")), (self.raw, tr("Raw data")), (self.log_view, tr("Log")))
        for widget, title in tabs:
            self.tabs.addTab(widget, title)
        self.setCentralWidget(self.tabs)

    def _build_side_panel(self) -> None:
        self.panel = ControlPanel()
        dock = QtWidgets.QDockWidget(tr("Configuration"), self)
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

    # ------------------------------------------------------------ state
    def _set_conn_state(self, state: ConnState) -> None:
        self.conn_state = state
        self.state_label.setText(f"  {tr(state.value)}  ")
        busy = state is ConnState.BUSY
        idle = not state.is_connected and not busy
        self.connect_button.setEnabled(idle)
        self.source_choice.setEnabled(idle)
        self.disconnect_button.setEnabled(state.is_connected)
        self.panel.set_connection(state.is_connected, busy, isinstance(self.source, SdkSource))
        is_playback = isinstance(self.source, PlaybackSource) and state.is_connected
        self.pause_button.setEnabled(is_playback)
        self.speed_choice.setEnabled(is_playback)
        if self._close_requested and not busy:
            QtCore.QTimer.singleShot(0, self.close)  # the deferred close can go ahead now

    def log(self, message: str) -> None:
        self.log_view.appendPlainText(f"[{datetime.now():%H:%M:%S}] {message}")

    def _log_from_any_thread(self, message: str) -> None:
        self._log_requested.emit(message)  # queued to the GUI thread

    def _on_worker_error(self, message: str) -> None:
        self.log(tr("ERROR: {message}", message=message))
        self.statusBar().showMessage(message.splitlines()[0], 10000)

    # -------------------------------------------------------------- sources
    def _sink(self, ev) -> None:
        """Called from the source's thread."""
        self.events.put(ev)

    def _create_source(self) -> Source | None:
        choice = self.source_choice.currentIndex()
        if choice == SOURCE_DEVICE:
            return SdkSource(self._sink, self._log_from_any_thread)
        if choice == SOURCE_SIMULATOR:
            return SimSource(self._sink, self._log_from_any_thread)
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, tr("Open recording"), str(RECORDINGS_DIR), tr("Guidance recording (*.grec)"))
        if not path:
            return None
        return PlaybackSource(self._sink, self._log_from_any_thread, path, speed=self._playback_speed())

    def connect_source(self) -> None:
        source = self._create_source()
        if source is None:
            return
        source.on_stopped = lambda message, s=source: self._source_stopped.emit(s, message)
        self.source = source
        self._reset_views()
        self._set_conn_state(ConnState.BUSY)
        self.worker.submit(source.open, self._on_opened, tr("Connect"), on_error=lambda _m: self._abandon_source(source))

    def _abandon_source(self, source: Source) -> None:
        """Drops a source that failed to open or stopped by itself, and cleans it up in the background."""
        self.worker.submit(source.close)  # errors here are only logged
        if source is self.source:
            self.record_button.setChecked(False)
            self.source = None
            self._set_conn_state(ConnState.FAILED)

    def _on_source_stopped(self, source: Source, message: str) -> None:
        if source is self.source:
            self.statusBar().showMessage(message, 10000)
            self._abandon_source(source)

    def _on_opened(self, info: dict) -> None:
        self.info = info or {}
        self.panel.device.show_info(self.info)
        self.log(tr("Connected: {source} · {device} · online={online}", source=self.info.get("source"), device=self.info.get("device_type"), online=self.info.get("online")))
        self._set_conn_state(ConnState.CONNECTED)
        if not self._close_requested:
            self.apply_config()

    def apply_config(self) -> None:
        source = self.source
        if source is None:
            return
        cfg = self.panel.subscription.config()
        n_depth = len(set(cfg.depth) | set(cfg.disparity))
        if n_depth > 2 and not cfg.use_device_config and isinstance(source, SdkSource):
            self.log(tr("Note: depth/disparity selected for {count} directions – the SDK probably only allows 2.", count=n_depth))
        self.config = cfg
        self._set_conn_state(ConnState.BUSY)
        self.worker.submit(lambda: source.apply(cfg), self._on_applied, tr("Apply"), on_error=lambda _m: self._set_conn_state(ConnState.CONNECTED))

    def _on_applied(self, warnings: list[str]) -> None:
        for w in warnings or []:
            self.log(tr("Note: {message}", message=w))
        self._set_conn_state(ConnState.STREAMING)
        self.log(tr("Subscription applied."))

    def disconnect_source(self) -> None:
        self.record_button.setChecked(False)
        source = self.source
        if source is None:
            return
        self._set_conn_state(ConnState.BUSY)
        self.worker.submit(source.close, lambda _r: self._on_closed(), tr("Disconnect"), on_error=lambda _m: self._on_closed())

    def _on_closed(self) -> None:
        self.pause_button.setChecked(False)
        self.source = None
        self._set_conn_state(ConnState.DISCONNECTED)
        self.log(tr("Disconnected."))

    def _read_extra_info(self) -> None:
        source = self.source
        if isinstance(source, SdkSource):
            self.log(tr("Reading extra info…"))
            self.worker.submit(source.extra_info, lambda info: [self.log(f"  {k}: {v}") for k, v in info.items()], tr("Extra info"))

    def _set_exposure(self, vbus: int, auto: bool, brightness: int, exposure_ms: float, step: float) -> None:
        source = self.source
        if source is not None:
            self.worker.submit(lambda: source.set_exposure(vbus, auto, brightness, exposure_ms, step), self.log, tr("Exposure"))

    def _reset_exposure(self, vbus: int) -> None:
        source = self.source
        if source is not None:
            self.worker.submit(lambda: source.reset_exposure(vbus), self.log, tr("Exposure"))

    def _playback_speed(self) -> float:
        return PLAYBACK_SPEEDS[self.speed_choice.currentIndex()]

    def _on_speed_changed(self) -> None:
        if isinstance(self.source, PlaybackSource):
            self.source.speed = self._playback_speed()

    def _on_pause_toggled(self, paused: bool) -> None:
        if isinstance(self.source, PlaybackSource):
            self.source.paused = paused

    def _reset_views(self) -> None:
        self.pause_button.setChecked(False)
        self.state = TelemetryState()
        self.stats.reset()
        self.auto_range.reset()
        self.images.clear()
        self.plots.reset()
        self.raw.reset()
        self.overview.show_state(self.state)

    # ----------------------------------------------------------- data flow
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
                self.log(tr("Recording error: {error}", error=e))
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
        rates = [
            f"{tr(KIND_NAMES[kind]) if kind in KIND_NAMES else kind} {self.stats.current_rate(kind, now):.0f} Hz"
            for kind in self.stats.kinds
            if self.stats.current_rate(kind, now) > 0
        ]
        self.rate_label.setText("   ".join(rates))
        if self.recorder is not None:
            self.record_label.setText(f"<span style='color:{STATUS_CRIT}'>●</span> " + tr("REC {count} records, {mb:.1f} MB", count=self.recorder.count, mb=self.recorder.bytes / 1e6))

    # ---------------------------------------------------- recording etc.
    def set_recording(self, on: bool) -> None:
        if on and self.recorder is None:
            RECORDINGS_DIR.mkdir(exist_ok=True)
            path = RECORDINGS_DIR / f"guidance_{datetime.now():%Y%m%d_%H%M%S}.grec"
            header = dict(self.info, config=(self.config or SubscriptionConfig()).to_dict())
            self.recorder = Recorder(path, header)
            self.record_button.setText(tr("■ Stop recording"))
            self.log(tr("Recording to {path}", path=path))
        elif not on and self.recorder is not None:
            self.recorder.close()
            self.log(tr("Recording saved: {path} ({count} records)", path=self.recorder.path, count=self.recorder.count))
            self.recorder = None
            self.record_button.setText(tr("● Record"))
            self.record_label.setText("")

    def snapshot(self) -> None:
        directory = CAPTURES_DIR / f"{datetime.now():%Y%m%d_%H%M%S}"
        written = save_snapshot(directory, self.state, self.info, self.panel.view.depth_view())
        self.log(tr("Snapshot saved in {path} ({count} files)", path=directory, count=len(written)))
        self.statusBar().showMessage(tr("Saved in {path}", path=directory), 6000)

    def closeEvent(self, e) -> None:
        if self.conn_state is ConnState.BUSY:
            # Connecting can block for ~20 s inside the SDK. Closing now would skip
            # releasing the device, so close once the current operation is done.
            self._close_requested = True
            e.ignore()
            self.log(tr("Closing when the current device operation has finished…"))
            self.statusBar().showMessage(tr("Closing when the current device operation has finished…"))
            return
        self.set_recording(False)
        source = self.source
        if source is not None:
            closed = threading.Event()
            self.worker.submit(lambda: (source.close(), closed.set()))
            closed.wait(5)
        super().closeEvent(e)


def _pick_language(argv) -> str:
    """--lang xx on the command line, else the saved choice, else English."""
    if "--lang" in argv:
        i = argv.index("--lang")
        if i + 1 < len(argv):
            return argv[i + 1]
    return str(QtCore.QSettings(*SETTINGS).value("language", "en"))


def main(argv=None) -> int:
    argv = sys.argv if argv is None else argv
    app = QtWidgets.QApplication(argv)
    set_language(_pick_language(argv))
    apply_theme(app)
    window = MainWindow()
    if "--sim" in argv:
        window.source_choice.setCurrentIndex(SOURCE_SIMULATOR)
        QtCore.QTimer.singleShot(200, window.connect_source)
    window.show()
    return app.exec()
