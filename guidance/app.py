"""Huvudfönstret för Guidance-labbet."""
from __future__ import annotations

import json
import queue
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from . import geometry, sdk
from .events import DIR_NAMES, DIR_ORDER, DIR_SHORT, ImageFrame, depth_m, disparity_px, quat_to_euler_deg
from .recording import Recorder
from .sources import PlaybackSource, SdkSource, SimSource, SubscriptionConfig
from .filters import FILTER_MODES, DepthFilter
from .widgets import (
    ColorBar,
    COLORMAPS,
    DIR_COLOR,
    SERIES,
    STATUS_CRIT,
    STATUS_GOOD,
    SURFACE,
    SURFACE_2,
    BORDER,
    TEXT,
    TEXT_2,
    XYZ_COLOR,
    CloudView,
    ImageGrid,
    RadarWidget,
    RawPanel,
    TimeSeriesPanel,
    colorize_nearness,
    make_lut,
)

ROOT = Path(__file__).resolve().parent.parent


class Bridge(QtCore.QObject):
    log = QtCore.Signal(str)
    done = QtCore.Signal(object, object)
    error = QtCore.Signal(str, object)


class Worker:
    """En tråd som kör alla (blockerande) SDK-anrop i tur och ordning."""

    def __init__(self, bridge: Bridge):
        self.bridge = bridge
        self.q: queue.Queue = queue.Queue()
        threading.Thread(target=self._run, daemon=True, name="sdk-worker").start()

    def submit(self, fn, on_done=None, label="", on_error=None):
        self.q.put((fn, on_done, label, on_error))

    def _run(self):
        while True:
            fn, on_done, label, on_error = self.q.get()
            try:
                res = fn()
                self.bridge.done.emit(on_done, res)
            except Exception as e:
                self.bridge.error.emit(f"{label}: {e}\n{traceback.format_exc(limit=3)}", on_error)


def group(title):
    box = QtWidgets.QGroupBox(title)
    return box


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Guidance Lab – DJI Guidance via USB")
        self.resize(1500, 920)
        self.bridge = Bridge()
        self.bridge.log.connect(self.log)
        self.bridge.done.connect(lambda cb, res: cb(res) if cb else None)
        self.bridge.error.connect(self._on_error)
        self.worker = Worker(self.bridge)
        self.events: queue.SimpleQueue = queue.SimpleQueue()
        self.source = None
        self.info: dict = {}
        self.recorder: Recorder | None = None
        self.latest_image: ImageFrame | None = None
        self._new_image = False
        self.latest = {}
        self.obstacle = np.full(5, np.nan)
        self.ultra = np.full(5, np.nan)
        self.lut = make_lut(COLORMAPS[0])
        self.depth_filter = DepthFilter()
        self._auto_range = None
        self._last_cloud = 0.0
        self._last_plot = 0.0

        self._build_ui()
        self._set_state("Frånkopplad")

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(30)

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        # verktygsfält
        tb = self.addToolBar("Huvud")
        tb.setMovable(False)
        tb.addWidget(QtWidgets.QLabel(" Källa: "))
        self.src_combo = QtWidgets.QComboBox()
        self.src_combo.addItems(["Guidance (USB)", "Simulator", "Uppspelning (.grec)…"])
        tb.addWidget(self.src_combo)
        self.btn_connect = QtWidgets.QPushButton("Anslut")
        self.btn_connect.clicked.connect(self.connect_source)
        tb.addWidget(self.btn_connect)
        self.btn_disconnect = QtWidgets.QPushButton("Koppla från")
        self.btn_disconnect.clicked.connect(self.disconnect_source)
        tb.addWidget(self.btn_disconnect)
        tb.addSeparator()
        self.btn_rec = QtWidgets.QPushButton("● Spela in")
        self.btn_rec.setCheckable(True)
        self.btn_rec.toggled.connect(self.toggle_recording)
        tb.addWidget(self.btn_rec)
        self.btn_snap = QtWidgets.QPushButton("Ögonblicksbild")
        self.btn_snap.setToolTip("Sparar bilder (PNG), djup (.npy), punktmoln (.ply) och telemetri (.json) i captures/")
        self.btn_snap.clicked.connect(self.snapshot)
        tb.addWidget(self.btn_snap)
        tb.addSeparator()
        self.btn_pause = QtWidgets.QPushButton("Paus")
        self.btn_pause.setCheckable(True)
        self.btn_pause.toggled.connect(self._pause_playback)
        tb.addWidget(self.btn_pause)
        tb.addWidget(QtWidgets.QLabel(" Hastighet: "))
        self.speed = QtWidgets.QComboBox()
        self.speed.addItems(["0.25×", "0.5×", "1×", "2×", "4×"])
        self.speed.setCurrentIndex(2)
        self.speed.currentIndexChanged.connect(self._speed_changed)
        tb.addWidget(self.speed)

        # centrala flikar
        self.tabs = QtWidgets.QTabWidget()
        self.grid = ImageGrid()
        self.tabs.addTab(self.grid, "Bilder")
        self.radar = RadarWidget()
        self.tabs.addTab(self.radar, "Översikt")
        self.plots = TimeSeriesPanel()
        dirs = [(DIR_SHORT[v], DIR_COLOR[v]) for v in DIR_ORDER]
        xyz = [("x", XYZ_COLOR[0]), ("y", XYZ_COLOR[1]), ("z", XYZ_COLOR[2])]
        self.plots.add("ultra", "Ultraljud", "m", dirs, 0, 0)
        self.plots.add("obstacle", "Hinderavstånd (fusionerat)", "m", dirs, 0, 1)
        self.plots.add("vel", "Hastighet, kroppsram", "m/s", xyz, 1, 0)
        self.plots.add("acc", "Acceleration (IMU)", "m/s²", xyz, 1, 1)
        self.plots.add("att", "Attityd (IMU-kvaternion)", "°", [("roll", XYZ_COLOR[0]), ("pitch", XYZ_COLOR[1]), ("yaw", XYZ_COLOR[2])], 2, 0)
        self.plots.add("pos", "Position, global (motion)", "m", xyz, 2, 1)
        self.tabs.addTab(self.plots, "Grafer")
        self.cloud = CloudView()
        self.tabs.addTab(self.cloud, "3D-moln")
        self.raw = RawPanel()
        self.tabs.addTab(self.raw, "Rådata")
        self.logview = QtWidgets.QPlainTextEdit()
        self.logview.setReadOnly(True)
        self.logview.setFont(QtGui.QFont("Consolas", 9))
        self.tabs.addTab(self.logview, "Logg")
        self.setCentralWidget(self.tabs)

        # sidopanel
        dock = QtWidgets.QDockWidget("Konfiguration", self)
        dock.setFeatures(QtWidgets.QDockWidget.DockWidgetMovable | QtWidgets.QDockWidget.DockWidgetFloatable)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        panel = QtWidgets.QWidget()
        pl = QtWidgets.QVBoxLayout(panel)
        pl.addWidget(self._build_info_box())
        pl.addWidget(self._build_sub_box())
        pl.addWidget(self._build_view_box())
        pl.addWidget(self._build_expo_box())
        pl.addStretch(1)
        scroll.setWidget(panel)
        scroll.setMinimumWidth(380)
        dock.setWidget(scroll)
        self.addDockWidget(QtCore.Qt.LeftDockWidgetArea, dock)

        # statusrad
        self.state_lbl = QtWidgets.QLabel()
        self.rate_lbl = QtWidgets.QLabel()
        self.rec_lbl = QtWidgets.QLabel()
        self.statusBar().addWidget(self.state_lbl)
        self.statusBar().addWidget(self.rate_lbl, 1)
        self.statusBar().addPermanentWidget(self.rec_lbl)

    def _build_info_box(self):
        box = group("Enhet")
        lay = QtWidgets.QFormLayout(box)
        self.lbl_source = QtWidgets.QLabel("–")
        self.lbl_type = QtWidgets.QLabel("–")
        self.lbl_size = QtWidgets.QLabel("–")
        lay.addRow("Källa:", self.lbl_source)
        lay.addRow("Typ:", self.lbl_type)
        lay.addRow("Bildstorlek:", self.lbl_size)
        self.online_lbls = {}
        ow = QtWidgets.QWidget()
        ol = QtWidgets.QHBoxLayout(ow)
        ol.setContentsMargins(0, 0, 0, 0)
        for v in DIR_ORDER:
            l = QtWidgets.QLabel(f"{DIR_SHORT[v]}: –")
            self.online_lbls[v] = l
            ol.addWidget(l)
        lay.addRow("Sensorer:", ow)
        self.cali_table = QtWidgets.QTableWidget(5, 4)
        self.cali_table.setHorizontalHeaderLabels(["cu", "cv", "fokal [px]", "baslinje [m]"])
        self.cali_table.setVerticalHeaderLabels([DIR_SHORT[v] for v in DIR_ORDER])
        self.cali_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.cali_table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.cali_table.setFixedHeight(175)
        lay.addRow(self.cali_table)
        self.btn_extra = QtWidgets.QPushButton("Läs extra info (odokumenterade anrop)")
        self.btn_extra.setToolTip("Serienummer, firmwareversioner m.m. via exporterade men odokumenterade SDK-funktioner")
        self.btn_extra.clicked.connect(self._extra_info)
        lay.addRow(self.btn_extra)
        return box

    def _build_sub_box(self):
        box = group("Prenumeration")
        lay = QtWidgets.QVBoxLayout(box)
        g = QtWidgets.QGridLayout()
        heads = ["", "V grå", "H grå", "Djup", "Disp."]
        for c, h in enumerate(heads):
            l = QtWidgets.QLabel(f"<b>{h}</b>")
            g.addWidget(l, 0, c, alignment=QtCore.Qt.AlignCenter)
        self.chk = {}
        defaults = {("grey_left", 1), ("depth", 1)}
        for r, v in enumerate(DIR_ORDER, start=1):
            g.addWidget(QtWidgets.QLabel(f"<span style='color:{DIR_COLOR[v]}'>●</span> {DIR_NAMES[v]}"), r, 0)
            for c, kind in enumerate(["grey_left", "grey_right", "depth", "disparity"], start=1):
                cb = QtWidgets.QCheckBox()
                cb.setChecked((kind, v) in defaults)
                self.chk[(kind, v)] = cb
                g.addWidget(cb, r, c, alignment=QtCore.Qt.AlignCenter)
        lay.addLayout(g)
        fl = QtWidgets.QFormLayout()
        self.freq = QtWidgets.QComboBox()
        self.freq.addItems(["5 Hz", "10 Hz", "20 Hz"])
        self.freq.setCurrentIndex(1)
        fl.addRow("Bildfrekvens:", self.freq)
        lay.addLayout(fl)
        tl = QtWidgets.QGridLayout()
        self.chk_imu = QtWidgets.QCheckBox("IMU")
        self.chk_ultra = QtWidgets.QCheckBox("Ultraljud")
        self.chk_vel = QtWidgets.QCheckBox("Hastighet")
        self.chk_obst = QtWidgets.QCheckBox("Hinderavstånd")
        self.chk_motion = QtWidgets.QCheckBox("Rörelse (motion)")
        for i, cb in enumerate([self.chk_imu, self.chk_ultra, self.chk_vel, self.chk_obst, self.chk_motion]):
            cb.setChecked(True)
            tl.addWidget(cb, i // 3, i % 3)
        lay.addLayout(tl)
        self.chk_devcfg = QtWidgets.QCheckBox("Använd konfigurationen sparad i enheten")
        lay.addWidget(self.chk_devcfg)
        hint = QtWidgets.QLabel("USB-bandbredden räcker inte till allt: djup/disparitet går för högst 2 riktningar, och fler bilder kräver lägre frekvens.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{TEXT_2}")
        lay.addWidget(hint)
        self.btn_apply = QtWidgets.QPushButton("Tillämpa")
        self.btn_apply.clicked.connect(self.apply_config)
        lay.addWidget(self.btn_apply)
        return box

    def _build_view_box(self):
        box = group("Visning")
        lay = QtWidgets.QFormLayout(box)
        self.cmap = QtWidgets.QComboBox()
        self.cmap.addItems(COLORMAPS)
        self.cmap.currentTextChanged.connect(self._cmap_changed)
        lay.addRow("Färgskala djup:", self.cmap)
        self.dmin = QtWidgets.QDoubleSpinBox()
        self.dmin.setRange(0.0, 50)
        self.dmin.setValue(0.2)
        self.dmin.setSuffix(" m")
        self.dmax = QtWidgets.QDoubleSpinBox()
        self.dmax.setRange(0.5, 60)
        self.dmax.setValue(10.0)
        self.dmax.setSuffix(" m")
        self.auto_range = QtWidgets.QCheckBox("Auto (2–98 %)")
        self.auto_range.setToolTip("Följer 2:a–98:e percentilen av de giltiga djupvärdena")
        self.auto_range.setChecked(True)
        self.auto_range.toggled.connect(self._auto_toggled)
        lay.addRow("Intervall:", self.auto_range)
        lay.addRow("Närmast:", self.dmin)
        lay.addRow("Längst bort:", self.dmax)
        self.colorbar = ColorBar()
        lay.addRow(self.colorbar)
        for sb in (self.dmin, self.dmax):
            sb.valueChanged.connect(self._update_colorbar)
        self._auto_toggled(True)
        self.filter_combo = QtWidgets.QComboBox()
        self.filter_combo.addItems(FILTER_MODES)
        self.filter_combo.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.filter_combo.setMinimumContentsLength(14)
        self.filter_combo.setCurrentIndex(1)
        self.filter_combo.setToolTip("Gäller bara visning och 3D. Inspelningar och ögonblicksbilder sparar ofiltrerad data.")
        self.filter_combo.currentIndexChanged.connect(self.depth_filter.set_mode)
        lay.addRow("Brusfilter djup:", self.filter_combo)
        self.radar_range = QtWidgets.QDoubleSpinBox()
        self.radar_range.setRange(1, 30)
        self.radar_range.setValue(10)
        self.radar_range.setSuffix(" m")
        self.radar_range.valueChanged.connect(lambda v: (setattr(self.radar, "max_range", v), self.radar.update()))
        lay.addRow("Räckvidd översikt:", self.radar_range)
        self.window_s = QtWidgets.QSpinBox()
        self.window_s.setRange(5, 600)
        self.window_s.setValue(30)
        self.window_s.setSuffix(" s")
        self.window_s.valueChanged.connect(lambda v: setattr(self.plots, "window_s", float(v)))
        lay.addRow("Graffönster:", self.window_s)
        legend = QtWidgets.QLabel("Brusfiltret påverkar bara visningen. Inspelningar och ögonblicksbilder sparar rådata.")
        legend.setWordWrap(True)
        legend.setStyleSheet(f"color:{TEXT_2}")
        lay.addRow(legend)
        return box

    def _build_expo_box(self):
        box = group("Exponering")
        lay = QtWidgets.QFormLayout(box)
        self.expo_dir = QtWidgets.QComboBox()
        for v in DIR_ORDER:
            self.expo_dir.addItem(DIR_NAMES[v], v)
        lay.addRow("Sensor:", self.expo_dir)
        self.expo_auto = QtWidgets.QComboBox()
        self.expo_auto.addItems(["Auto (AEC)", "Konstant exponeringstid"])
        lay.addRow("Läge:", self.expo_auto)
        self.expo_bright = QtWidgets.QSpinBox()
        self.expo_bright.setRange(50, 200)
        self.expo_bright.setValue(85)
        lay.addRow("Målljusstyrka (AEC):", self.expo_bright)
        self.expo_time = QtWidgets.QDoubleSpinBox()
        self.expo_time.setRange(0.1, 20.0)
        self.expo_time.setValue(7.68)
        self.expo_time.setSuffix(" ms")
        lay.addRow("Exponeringstid:", self.expo_time)
        self.expo_step = QtWidgets.QDoubleSpinBox()
        self.expo_step.setRange(1, 50)
        self.expo_step.setValue(10)
        lay.addRow("AEC-steg:", self.expo_step)
        row = QtWidgets.QHBoxLayout()
        b1 = QtWidgets.QPushButton("Sätt")
        b1.clicked.connect(self._set_exposure)
        b2 = QtWidgets.QPushButton("Standard")
        b2.clicked.connect(self._reset_exposure)
        row.addWidget(b1)
        row.addWidget(b2)
        lay.addRow(row)
        return box

    # ------------------------------------------------------------ tillstånd
    def _set_state(self, state):
        self.state = state
        self.state_lbl.setText(f"  {state}  ")
        connected = state not in ("Frånkopplad", "Fel")
        busy = state in ("Ansluter…", "Kopplar från…")
        self.btn_connect.setEnabled(not connected and not busy)
        self.src_combo.setEnabled(not connected and not busy)
        self.btn_disconnect.setEnabled(connected and not busy)
        self.btn_apply.setEnabled(connected and not busy)
        self.btn_extra.setEnabled(isinstance(self.source, SdkSource) and connected and not busy)
        is_pb = isinstance(self.source, PlaybackSource) and connected
        self.btn_pause.setEnabled(is_pb)
        self.speed.setEnabled(is_pb)

    def log(self, msg: str):
        ts = datetime.now().strftime("%H:%M:%S")
        self.logview.appendPlainText(f"[{ts}] {msg}")

    def _on_error(self, msg, cb):
        self.log("FEL: " + msg)
        self.statusBar().showMessage(msg.splitlines()[0], 10000)
        if cb:
            cb(msg)

    # -------------------------------------------------------------- källor
    def _sink(self, ev):
        self.events.put(ev)

    def connect_source(self):
        idx = self.src_combo.currentIndex()
        if idx == 0:
            self.source = SdkSource(self._sink, self.bridge.log.emit)
        elif idx == 1:
            self.source = SimSource(self._sink, self.bridge.log.emit)
        else:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Öppna inspelning", str(ROOT / "recordings"), "Guidance-inspelning (*.grec)")
            if not path:
                return
            self.source = PlaybackSource(self._sink, self.bridge.log.emit, path, speed=self._speed_value())
        self._reset_views()
        self._set_state("Ansluter…")
        src = self.source
        self.worker.submit(src.open, self._on_opened, "Anslut", on_error=lambda _m: self._failed_open(src))

    def _failed_open(self, src):
        def cleanup():
            try:
                src.close()
            except Exception:
                pass

        self.worker.submit(cleanup)
        self.source = None
        self._set_state("Fel")
        self.btn_connect.setEnabled(True)
        self.src_combo.setEnabled(True)

    def _on_opened(self, info):
        self.info = info or {}
        self.lbl_source.setText(str(self.info.get("source", "–")))
        self.lbl_type.setText(str(self.info.get("device_type", "–")))
        self.lbl_size.setText(f"{self.info.get('width', '?')} × {self.info.get('height', '?')}")
        online = self.info.get("online") or [None] * 5
        for v, l in self.online_lbls.items():
            o = online[v] if v < len(online) else None
            if o is None:
                l.setText(f"{DIR_SHORT[v]}: –")
            else:
                col = STATUS_GOOD if o else STATUS_CRIT
                l.setText(f"<span style='color:{col}'>{'✔' if o else '✖'}</span> {DIR_SHORT[v]}")
                l.setToolTip("online" if o else "offline")
        cali = self.info.get("cali") or []
        for r, v in enumerate(DIR_ORDER):
            vals = cali[v] if v < len(cali) else [None] * 4
            for c, x in enumerate(vals):
                self.cali_table.setItem(r, c, QtWidgets.QTableWidgetItem("–" if x is None else f"{x:.4g}"))
        self.log(f"Ansluten: {self.info.get('source')} · {self.info.get('device_type')} · online={online}")
        self._set_state("Ansluten")
        self.apply_config()

    def current_config(self) -> SubscriptionConfig:
        cfg = SubscriptionConfig(grey_left=[], grey_right=[], depth=[], disparity=[])
        for (kind, v), cb in self.chk.items():
            if cb.isChecked():
                getattr(cfg, kind).append(v)
        cfg.imu = self.chk_imu.isChecked()
        cfg.ultrasonic = self.chk_ultra.isChecked()
        cfg.velocity = self.chk_vel.isChecked()
        cfg.obstacle = self.chk_obst.isChecked()
        cfg.motion = self.chk_motion.isChecked()
        cfg.freq = self.freq.currentIndex()
        cfg.use_device_config = self.chk_devcfg.isChecked()
        return cfg

    def apply_config(self):
        if not self.source:
            return
        cfg = self.current_config()
        n_depth = len(set(cfg.depth) | set(cfg.disparity))
        if n_depth > 2 and not cfg.use_device_config and isinstance(self.source, SdkSource):
            self.log(f"Obs: djup/disparitet valt för {n_depth} riktningar – SDK:t tillåter troligen bara 2.")
        self.cfg = cfg
        src = self.source
        self._set_state("Ansluter…")
        self.worker.submit(lambda: src.apply(cfg), self._on_applied, "Tillämpa", on_error=lambda _m: self._set_state("Ansluten"))

    def _on_applied(self, warnings):
        for w in warnings or []:
            self.log("Obs: " + w)
        self._set_state("Strömmar")
        self.log("Prenumeration tillämpad.")

    def disconnect_source(self):
        if self.btn_rec.isChecked():
            self.btn_rec.setChecked(False)
        src = self.source
        if not src:
            return
        self._set_state("Kopplar från…")
        self.worker.submit(src.close, lambda _r: self._on_closed(), "Koppla från", on_error=lambda _m: self._on_closed())

    def _on_closed(self):
        self.source = None
        self._set_state("Frånkopplad")
        self.log("Frånkopplad.")

    def _extra_info(self):
        src = self.source
        if isinstance(src, SdkSource):
            self.worker.submit(src.extra_info, lambda info: [self.log(f"  {k}: {v}") for k, v in info.items()], "Extra info")
            self.log("Läser extra info…")

    def _set_exposure(self):
        src = self.source
        if not src:
            return
        v = self.expo_dir.currentData()
        auto = self.expo_auto.currentIndex() == 0
        b, t, s = self.expo_bright.value(), self.expo_time.value(), self.expo_step.value()
        self.worker.submit(lambda: src.set_exposure(v, auto, b, t, s), self.log, "Exponering")

    def _reset_exposure(self):
        src = self.source
        if not src:
            return
        v = self.expo_dir.currentData()
        self.worker.submit(lambda: src.reset_exposure(v), self.log, "Exponering")

    def _speed_value(self):
        return [0.25, 0.5, 1.0, 2.0, 4.0][self.speed.currentIndex()]

    def _speed_changed(self):
        if isinstance(self.source, PlaybackSource):
            self.source.speed = self._speed_value()

    def _pause_playback(self, on):
        if isinstance(self.source, PlaybackSource):
            self.source.paused = on

    def _reset_views(self):
        self.grid.clear()
        self.plots.reset()
        self.raw.reset()
        self.latest.clear()
        self.latest_image = None
        self.obstacle = np.full(5, np.nan)
        self.ultra = np.full(5, np.nan)
        self.radar.set_data(self.obstacle, self.ultra)

    # ----------------------------------------------------------- dataflöde
    def _tick(self):
        n = 0
        while n < 2000:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            n += 1
            self._handle(ev)
        now = time.time()
        view = self._view()
        cali = self.info.get("cali")
        if self._new_image and self.latest_image is not None:
            self._new_image = False
            if self.auto_range.isChecked():
                self._update_auto_range(self.latest_image)
                view = self._view()
            self.grid.update_frame(self.latest_image, view, cali)
            if self.tabs.currentWidget() is self.cloud and now - self._last_cloud > 0.1:
                self._last_cloud = now
                self.cloud.update_frame(self.latest_image, view, cali)
        if now - self._last_plot > 0.066:
            self._last_plot = now
            if self.tabs.currentWidget() is self.plots:
                self.plots.refresh()
            if self.tabs.currentWidget() is self.raw:
                self.raw.refresh(self._summaries())
            self.radar.set_data(self.obstacle, self.ultra, self.latest.get("att"), self.latest.get("vel"))
            self._status_rates()

    def _view(self):
        dmin, dmax = self.dmin.value(), self.dmax.value()
        if dmax <= dmin:
            dmax = dmin + 0.5
        return {"dmin": dmin, "dmax": dmax, "lut": self.lut, "filter": self.depth_filter}

    def _cmap_changed(self, name):
        self.lut = make_lut(name)
        self._update_colorbar()

    def _update_colorbar(self, *_):
        v = self._view()
        self.colorbar.set_scale(self.lut, v["dmin"], v["dmax"])

    def _auto_toggled(self, on):
        self.dmin.setEnabled(not on)
        self.dmax.setEnabled(not on)
        self._auto_range = None

    def _update_auto_range(self, frame):
        """Följer 2:a och 98:e percentilen av giltiga djup, mjukt utjämnat."""
        cali = self.info.get("cali") or [None] * 5
        vals = [depth_m(a)[::4, ::4].ravel() for a in frame.depth.values()]
        for v, a in frame.disparity.items():
            if v in frame.depth:
                continue
            cu, cv, f, b = geometry.usable_cali(cali[v] if v < len(cali) else None)
            with np.errstate(divide="ignore"):
                vals.append((f * b / disparity_px(a)[::4, ::4]).ravel())
        if not vals:
            return
        z = np.concatenate(vals)
        z = z[np.isfinite(z) & (z > 0.05) & (z < 50)]
        if z.size < 50:
            return
        lo, hi = np.percentile(z, [2, 98])
        hi = max(hi, lo + 0.5)
        if self._auto_range is None:
            self._auto_range = (lo, hi)
        else:
            a = 0.15
            self._auto_range = (self._auto_range[0] * (1 - a) + lo * a, self._auto_range[1] * (1 - a) + hi * a)
        for sb, val in ((self.dmin, self._auto_range[0]), (self.dmax, self._auto_range[1])):
            sb.blockSignals(True)
            sb.setValue(round(val, 2))
            sb.blockSignals(False)
        self._update_colorbar()

    def _handle(self, ev):
        self.raw.note(ev)
        if self.recorder:
            try:
                self.recorder.write(ev)
            except Exception as e:
                self.log(f"Inspelningsfel: {e}")
                self.btn_rec.setChecked(False)
        k = ev.kind
        t = ev.t_host
        if k == "image":
            self.latest_image = ev
            self._new_image = True
        elif k == "imu":
            att = quat_to_euler_deg(ev.q)
            self.latest["att"] = att
            self.latest["imu"] = ev
            self.plots.push("acc", t, ev.acc)
            self.plots.push("att", t, att)
        elif k == "ultrasonic":
            self.ultra = ev.dist_m.copy()
            self.ultra[ev.reliability == 0] = np.nan
            self.latest["ultrasonic"] = ev
            self.plots.push("ultra", t, ev.dist_m[DIR_ORDER])
        elif k == "velocity":
            self.latest["vel"] = ev.v
            self.latest["velocity"] = ev
            self.plots.push("vel", t, ev.v)
        elif k == "obstacle":
            self.obstacle = ev.dist_m.copy()
            self.latest["obstacle"] = ev
            self.plots.push("obstacle", t, ev.dist_m[DIR_ORDER])
        elif k == "motion":
            self.latest["motion"] = ev
            self.plots.push("pos", t, ev.pos)

    def _summaries(self):
        s = {}
        f = lambda a: ", ".join("–" if not np.isfinite(x) else f"{x:.2f}" for x in a)
        L = self.latest
        if self.latest_image is not None:
            im = self.latest_image
            parts = [f"{k.replace('grey_', 'grå ')}:{','.join(DIR_SHORT[v] for v in getattr(im, k))}" for k in ("grey_left", "grey_right", "depth", "disparity") if getattr(im, k)]
            s["image"] = "  ".join(parts)
        if "imu" in L:
            s["imu"] = f"acc=({f(L['imu'].acc)})  rpy=({f(L['att'])})°"
        if "ultrasonic" in L:
            u = L["ultrasonic"]
            s["ultrasonic"] = "  ".join(f"{DIR_SHORT[v]} " + (f"{u.dist_m[v]:.2f} m" if np.isfinite(u.dist_m[v]) else "–") + f" (tillf. {u.reliability[v]})" for v in DIR_ORDER)
        if "velocity" in L:
            s["velocity"] = f"v=({f(L['velocity'].v)}) m/s"
        if "obstacle" in L:
            o = L["obstacle"]
            s["obstacle"] = "  ".join(f"{DIR_SHORT[v]} {o.dist_m[v]:.2f}m" for v in DIR_ORDER)
        if "motion" in L:
            m = L["motion"]
            s["motion"] = f"pos=({f(m.pos)}) [{m.position_status & 7}]  vel=({f(m.vel)}) [{m.velocity_status & 7}]  att={m.attitude_status}"
        return s

    def _status_rates(self):
        parts = []
        for kind, st in self.raw.stats.items():
            if st["last_t"] and time.time() - st["last_t"] < 2:
                parts.append(f"{kind} {st['hz']:.0f} Hz")
        self.rate_lbl.setText("   ".join(parts))
        if self.recorder:
            self.rec_lbl.setText(f"<span style='color:{STATUS_CRIT}'>●</span> REC {self.recorder.count} poster, {self.recorder.bytes / 1e6:.1f} MB")

    # ---------------------------------------------------- inspelning m.m.
    def toggle_recording(self, on):
        if on:
            d = ROOT / "recordings"
            d.mkdir(exist_ok=True)
            path = d / f"guidance_{datetime.now():%Y%m%d_%H%M%S}.grec"
            info = dict(self.info)
            info["config"] = getattr(self, "cfg", SubscriptionConfig()).to_dict()
            self.recorder = Recorder(path, info)
            self.btn_rec.setText("■ Stoppa inspelning")
            self.log(f"Spelar in till {path}")
        else:
            if self.recorder:
                self.recorder.close()
                self.log(f"Inspelning sparad: {self.recorder.path} ({self.recorder.count} poster)")
            self.recorder = None
            self.btn_rec.setText("● Spela in")
            self.rec_lbl.setText("")

    def snapshot(self):
        d = ROOT / "captures" / datetime.now().strftime("%Y%m%d_%H%M%S")
        d.mkdir(parents=True, exist_ok=True)
        view = self._view()
        cali = self.info.get("cali") or [None] * 5
        im = self.latest_image
        saved = 0
        if im is not None:
            for kind in ("grey_left", "grey_right"):
                for v, a in getattr(im, kind).items():
                    qi = QtGui.QImage(np.ascontiguousarray(a).data, a.shape[1], a.shape[0], a.shape[1], QtGui.QImage.Format_Grayscale8)
                    qi.save(str(d / f"{DIR_SHORT[v]}_{kind}.png"))
                    saved += 1
            for kind in ("depth", "disparity"):
                for v, a in getattr(im, kind).items():
                    if kind == "depth":
                        m = depth_m(a)
                    else:
                        cu, cv, f, b = geometry.usable_cali(cali[v] if v < len(cali) else None)
                        with np.errstate(divide="ignore"):
                            m = f * b / disparity_px(a)
                    np.save(d / f"{DIR_SHORT[v]}_{kind}_m.npy", m.astype(np.float32))
                    rgb = np.ascontiguousarray(colorize_nearness(m, view["dmin"], view["dmax"], self.lut))
                    qi = QtGui.QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.shape[1] * 3, QtGui.QImage.Format_RGB888)
                    qi.save(str(d / f"{DIR_SHORT[v]}_{kind}.png"))
                    saved += 2
            pts = []
            for v, a in im.depth.items():
                p, _ = geometry.depth_to_points(depth_m(a), cali[v] if v < len(cali) else None, v, step=1, max_range=view["dmax"] * 1.5)
                pts.append(p)
            if pts:
                P = np.concatenate(pts)
                with open(d / "punktmoln_kroppsram.ply", "w") as fh:
                    fh.write(f"ply\nformat ascii 1.0\ncomment Guidance, kroppsram x fram y hoger z ned\nelement vertex {len(P)}\nproperty float x\nproperty float y\nproperty float z\nend_header\n")
                    np.savetxt(fh, P, fmt="%.4f")
                saved += 1
        tel = {k: {f: (getattr(e, f).tolist() if isinstance(getattr(e, f), np.ndarray) else getattr(e, f)) for f in e.__dataclass_fields__ if f != "raw"} for k, e in self.latest.items() if hasattr(e, "__dataclass_fields__")}
        tel["info"] = self.info
        (d / "telemetri.json").write_text(json.dumps(tel, indent=2, default=str), encoding="utf-8")
        self.log(f"Ögonblicksbild sparad i {d} ({saved} filer + telemetri.json)")
        self.statusBar().showMessage(f"Sparat i {d}", 6000)

    def closeEvent(self, e):
        if self.recorder:
            self.recorder.close()
        if self.source:
            done = threading.Event()
            src = self.source
            self.worker.submit(lambda: (src.close(), done.set()))
            done.wait(5)
        super().closeEvent(e)


def apply_theme(app: QtWidgets.QApplication):
    app.setStyle("Fusion")
    pal = QtGui.QPalette()
    c = QtGui.QColor
    pal.setColor(QtGui.QPalette.Window, c(SURFACE_2))
    pal.setColor(QtGui.QPalette.WindowText, c(TEXT))
    pal.setColor(QtGui.QPalette.Base, c(SURFACE))
    pal.setColor(QtGui.QPalette.AlternateBase, c(SURFACE_2))
    pal.setColor(QtGui.QPalette.Text, c(TEXT))
    pal.setColor(QtGui.QPalette.Button, c("#2b2b2b"))
    pal.setColor(QtGui.QPalette.ButtonText, c(TEXT))
    pal.setColor(QtGui.QPalette.Highlight, c(SERIES[0]))
    pal.setColor(QtGui.QPalette.HighlightedText, c("#ffffff"))
    pal.setColor(QtGui.QPalette.ToolTipBase, c(SURFACE))
    pal.setColor(QtGui.QPalette.ToolTipText, c(TEXT))
    pal.setColor(QtGui.QPalette.PlaceholderText, c(TEXT_2))
    pal.setColor(QtGui.QPalette.Disabled, QtGui.QPalette.ButtonText, c("#666666"))
    pal.setColor(QtGui.QPalette.Disabled, QtGui.QPalette.Text, c("#666666"))
    pal.setColor(QtGui.QPalette.Disabled, QtGui.QPalette.WindowText, c("#666666"))
    app.setPalette(pal)
    app.setStyleSheet(
        f"""
        QGroupBox {{ border: 1px solid {BORDER}; border-radius: 6px; margin-top: 14px; padding: 8px 6px 6px 6px; }}
        QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {TEXT}; font-weight: bold; }}
        QFrame#tile {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 6px; }}
        QTabWidget::pane {{ border-top: 1px solid {BORDER}; }}
        QTabBar::tab {{ padding: 6px 14px; }}
        QPushButton {{ padding: 4px 10px; }}
        QPushButton:checked {{ background: #5a1f1f; }}
        """
    )


def main(argv=None):
    argv = sys.argv if argv is None else argv
    app = QtWidgets.QApplication(argv)
    apply_theme(app)
    w = MainWindow()
    if "--sim" in argv:
        w.src_combo.setCurrentIndex(1)
        QtCore.QTimer.singleShot(200, w.connect_source)
    w.show()
    return app.exec()
