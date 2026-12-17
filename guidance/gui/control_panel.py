"""Sidopanelen: enhetsinfo, prenumeration, visning och exponering.

Panelen äger sina kontroller och pratar med huvudfönstret via signaler,
så huvudfönstret behöver inte känna till enskilda kryssrutor.
"""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from .. import sdk
from ..events import DIR_NAMES, DIR_ORDER, DIR_SHORT, STREAM_KINDS
from ..filters import FILTER_MODES, DepthFilter
from ..sources import SubscriptionConfig
from .depth_view import COLORMAPS, DepthView, make_lut
from .image_view import ColorBar
from .theme import DIR_COLOR, STATUS_CRIT, STATUS_GOOD, muted_label

DEFAULT_STREAMS = {("grey_left", 1), ("depth", 1)}


class DeviceInfoBox(QtWidgets.QGroupBox):
    extra_info_requested = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__("Enhet", parent)
        lay = QtWidgets.QFormLayout(self)
        self.source = QtWidgets.QLabel("–")
        self.device_type = QtWidgets.QLabel("–")
        self.size = QtWidgets.QLabel("–")
        lay.addRow("Källa:", self.source)
        lay.addRow("Typ:", self.device_type)
        lay.addRow("Bildstorlek:", self.size)
        row = QtWidgets.QWidget()
        row_lay = QtWidgets.QHBoxLayout(row)
        row_lay.setContentsMargins(0, 0, 0, 0)
        self.online = {}
        for v in DIR_ORDER:
            self.online[v] = QtWidgets.QLabel(f"{DIR_SHORT[v]}: –")
            row_lay.addWidget(self.online[v])
        lay.addRow("Sensorer:", row)
        self.cali = QtWidgets.QTableWidget(5, 4)
        self.cali.setHorizontalHeaderLabels(["cu", "cv", "fokal [px]", "baslinje [m]"])
        self.cali.setVerticalHeaderLabels([DIR_SHORT[v] for v in DIR_ORDER])
        self.cali.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.cali.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.cali.setFixedHeight(175)
        lay.addRow(self.cali)
        self.extra_button = QtWidgets.QPushButton("Läs extra info (odokumenterade anrop)")
        self.extra_button.setToolTip("Serienummer, firmwareversioner m.m. via exporterade men odokumenterade SDK-funktioner")
        self.extra_button.clicked.connect(self.extra_info_requested)
        lay.addRow(self.extra_button)

    def show_info(self, info: dict) -> None:
        self.source.setText(str(info.get("source", "–")))
        self.device_type.setText(str(info.get("device_type", "–")))
        self.size.setText(f"{info.get('width', '?')} × {info.get('height', '?')}")
        online = info.get("online") or []
        for v, label in self.online.items():
            status = online[v] if v < len(online) else None
            if status is None:
                label.setText(f"{DIR_SHORT[v]}: –")
                continue
            color, mark = (STATUS_GOOD, "✔") if status else (STATUS_CRIT, "✖")
            label.setText(f"<span style='color:{color}'>{mark}</span> {DIR_SHORT[v]}")
            label.setToolTip("online" if status else "offline")
        cali = info.get("cali") or []
        for row, v in enumerate(DIR_ORDER):
            values = cali[v] if v < len(cali) else [None] * 4
            for col, x in enumerate(values):
                self.cali.setItem(row, col, QtWidgets.QTableWidgetItem("–" if x is None else f"{x:.4g}"))


class SubscriptionBox(QtWidgets.QGroupBox):
    apply_requested = QtCore.Signal()

    TELEMETRY = [("imu", "IMU"), ("ultrasonic", "Ultraljud"), ("velocity", "Hastighet"), ("obstacle", "Hinderavstånd"), ("motion", "Rörelse (motion)")]

    def __init__(self, parent=None):
        super().__init__("Prenumeration", parent)
        lay = QtWidgets.QVBoxLayout(self)
        grid = QtWidgets.QGridLayout()
        for c, head in enumerate(["", "V grå", "H grå", "Djup", "Disp."]):
            grid.addWidget(QtWidgets.QLabel(f"<b>{head}</b>"), 0, c, alignment=QtCore.Qt.AlignCenter)
        self.stream_boxes: dict[tuple[str, int], QtWidgets.QCheckBox] = {}
        for r, v in enumerate(DIR_ORDER, start=1):
            grid.addWidget(QtWidgets.QLabel(f"<span style='color:{DIR_COLOR[v]}'>●</span> {DIR_NAMES[v]}"), r, 0)
            for c, kind in enumerate(STREAM_KINDS, start=1):
                box = QtWidgets.QCheckBox()
                box.setChecked((kind, v) in DEFAULT_STREAMS)
                self.stream_boxes[(kind, v)] = box
                grid.addWidget(box, r, c, alignment=QtCore.Qt.AlignCenter)
        lay.addLayout(grid)
        form = QtWidgets.QFormLayout()
        self.freq = QtWidgets.QComboBox()
        self.freq.addItems(["5 Hz", "10 Hz", "20 Hz"])  # index = sdk.FREQ_*
        self.freq.setCurrentIndex(sdk.FREQ_10HZ)
        form.addRow("Bildfrekvens:", self.freq)
        lay.addLayout(form)
        tel = QtWidgets.QGridLayout()
        self.telemetry_boxes: dict[str, QtWidgets.QCheckBox] = {}
        for i, (key, label) in enumerate(self.TELEMETRY):
            box = QtWidgets.QCheckBox(label)
            box.setChecked(True)
            self.telemetry_boxes[key] = box
            tel.addWidget(box, i // 3, i % 3)
        lay.addLayout(tel)
        self.device_config = QtWidgets.QCheckBox("Använd konfigurationen sparad i enheten")
        lay.addWidget(self.device_config)
        lay.addWidget(muted_label("USB-bandbredden räcker inte till allt: djup/disparitet går för högst 2 riktningar, och fler bilder kräver lägre frekvens."))
        self.apply_button = QtWidgets.QPushButton("Tillämpa")
        self.apply_button.clicked.connect(self.apply_requested)
        lay.addWidget(self.apply_button)

    def config(self) -> SubscriptionConfig:
        cfg = SubscriptionConfig(grey_left=[], grey_right=[], depth=[], disparity=[])
        for (kind, v), box in self.stream_boxes.items():
            if box.isChecked():
                getattr(cfg, kind).append(v)
        for key, box in self.telemetry_boxes.items():
            setattr(cfg, key, box.isChecked())
        cfg.freq = self.freq.currentIndex()
        cfg.use_device_config = self.device_config.isChecked()
        return cfg

    def select_streams(self, streams) -> None:
        """Kryssar i exakt de (kind, vbus) som anges."""
        streams = set(streams)
        for key, box in self.stream_boxes.items():
            box.setChecked(key in streams)


class ViewBox(QtWidgets.QGroupBox):
    """Visningsinställningar för djup (färgskala, intervall, brusfilter), översikt och grafer."""

    changed = QtCore.Signal()
    radar_range_changed = QtCore.Signal(float)
    plot_window_changed = QtCore.Signal(float)

    def __init__(self, parent=None):
        super().__init__("Visning", parent)
        self.depth_filter = DepthFilter()
        self.lut = make_lut(COLORMAPS[0])
        lay = QtWidgets.QFormLayout(self)
        self.colormap = QtWidgets.QComboBox()
        self.colormap.addItems(COLORMAPS)
        self.colormap.currentTextChanged.connect(self._on_colormap)
        lay.addRow("Färgskala djup:", self.colormap)
        self.auto_range = QtWidgets.QCheckBox("Auto (2–98 %)")
        self.auto_range.setToolTip("Följer 2:a–98:e percentilen av de giltiga djupvärdena")
        self.auto_range.setChecked(True)
        self.auto_range.toggled.connect(self._on_auto_toggled)
        lay.addRow("Intervall:", self.auto_range)
        self.dmin = self._meters_spin(0.0, 50.0, 0.2)
        self.dmax = self._meters_spin(0.5, 60.0, 10.0)
        lay.addRow("Närmast:", self.dmin)
        lay.addRow("Längst bort:", self.dmax)
        self.colorbar = ColorBar()
        lay.addRow(self.colorbar)
        self.filter_mode = QtWidgets.QComboBox()
        self.filter_mode.addItems(FILTER_MODES)
        self.filter_mode.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.filter_mode.setMinimumContentsLength(14)
        self.filter_mode.setCurrentIndex(self.depth_filter.mode)
        self.filter_mode.setToolTip("Gäller bara visning och 3D. Inspelningar och ögonblicksbilder sparar ofiltrerad data.")
        self.filter_mode.currentIndexChanged.connect(self.depth_filter.set_mode)
        lay.addRow("Brusfilter djup:", self.filter_mode)
        self.radar_range = self._meters_spin(1.0, 30.0, 10.0)
        self.radar_range.valueChanged.connect(self.radar_range_changed)
        lay.addRow("Räckvidd översikt:", self.radar_range)
        self.plot_window = QtWidgets.QSpinBox()
        self.plot_window.setRange(5, 600)
        self.plot_window.setValue(30)
        self.plot_window.setSuffix(" s")
        self.plot_window.valueChanged.connect(lambda v: self.plot_window_changed.emit(float(v)))
        lay.addRow("Graffönster:", self.plot_window)
        lay.addRow(muted_label("Brusfiltret påverkar bara visningen. Inspelningar och ögonblicksbilder sparar rådata."))
        for spin in (self.dmin, self.dmax):
            spin.valueChanged.connect(self._on_range_edited)
        self._on_auto_toggled(True)

    @staticmethod
    def _meters_spin(lo: float, hi: float, value: float) -> QtWidgets.QDoubleSpinBox:
        spin = QtWidgets.QDoubleSpinBox()
        spin.setRange(lo, hi)
        spin.setValue(value)
        spin.setSuffix(" m")
        return spin

    def depth_view(self) -> DepthView:
        dmin, dmax = self.dmin.value(), self.dmax.value()
        return DepthView(dmin, max(dmax, dmin + 0.5), self.lut, self.depth_filter)

    @property
    def auto_range_enabled(self) -> bool:
        return self.auto_range.isChecked()

    def set_range(self, dmin: float, dmax: float) -> None:
        """Sätter intervallet programmatiskt (från auto-intervallet) utan att räknas som en användarändring."""
        for spin, value in ((self.dmin, dmin), (self.dmax, dmax)):
            spin.blockSignals(True)
            spin.setValue(round(value, 2))
            spin.blockSignals(False)
        self._update_colorbar()

    def _update_colorbar(self) -> None:
        view = self.depth_view()
        self.colorbar.set_scale(view.lut, view.dmin, view.dmax)

    def _on_colormap(self, name: str) -> None:
        self.lut = make_lut(name)
        self._update_colorbar()
        self.changed.emit()

    def _on_range_edited(self) -> None:
        self._update_colorbar()
        self.changed.emit()

    def _on_auto_toggled(self, on: bool) -> None:
        self.dmin.setEnabled(not on)
        self.dmax.setEnabled(not on)
        self.changed.emit()


class ExposureBox(QtWidgets.QGroupBox):
    exposure_requested = QtCore.Signal(int, bool, int, float, float)  # vbus, auto, ljusstyrka, tid ms, steg
    reset_requested = QtCore.Signal(int)  # vbus

    def __init__(self, parent=None):
        super().__init__("Exponering", parent)
        lay = QtWidgets.QFormLayout(self)
        self.sensor = QtWidgets.QComboBox()
        for v in DIR_ORDER:
            self.sensor.addItem(DIR_NAMES[v], v)
        lay.addRow("Sensor:", self.sensor)
        self.mode = QtWidgets.QComboBox()
        self.mode.addItems(["Auto (AEC)", "Konstant exponeringstid"])
        lay.addRow("Läge:", self.mode)
        self.brightness = QtWidgets.QSpinBox()
        self.brightness.setRange(50, 200)
        self.brightness.setValue(85)
        lay.addRow("Målljusstyrka (AEC):", self.brightness)
        self.exposure_ms = QtWidgets.QDoubleSpinBox()
        self.exposure_ms.setRange(0.1, 20.0)
        self.exposure_ms.setValue(7.68)
        self.exposure_ms.setSuffix(" ms")
        lay.addRow("Exponeringstid:", self.exposure_ms)
        self.step = QtWidgets.QDoubleSpinBox()
        self.step.setRange(1, 50)
        self.step.setValue(10)
        lay.addRow("AEC-steg:", self.step)
        buttons = QtWidgets.QHBoxLayout()
        set_button = QtWidgets.QPushButton("Sätt")
        set_button.clicked.connect(self._emit_set)
        reset_button = QtWidgets.QPushButton("Standard")
        reset_button.clicked.connect(lambda: self.reset_requested.emit(self.sensor.currentData()))
        buttons.addWidget(set_button)
        buttons.addWidget(reset_button)
        lay.addRow(buttons)

    def _emit_set(self) -> None:
        self.exposure_requested.emit(self.sensor.currentData(), self.mode.currentIndex() == 0, self.brightness.value(), self.exposure_ms.value(), self.step.value())


class ControlPanel(QtWidgets.QScrollArea):
    """Sidopanelen. Grupperna nås som attribut: device, subscription, view, exposure."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setMinimumWidth(380)
        inner = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(inner)
        self.device = DeviceInfoBox()
        self.subscription = SubscriptionBox()
        self.view = ViewBox()
        self.exposure = ExposureBox()
        for box in (self.device, self.subscription, self.view, self.exposure):
            lay.addWidget(box)
        lay.addStretch(1)
        self.setWidget(inner)

    def set_connection(self, connected: bool, busy: bool, is_device: bool) -> None:
        self.subscription.apply_button.setEnabled(connected and not busy)
        self.device.extra_button.setEnabled(connected and not busy and is_device)
