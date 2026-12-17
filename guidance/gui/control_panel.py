"""The side panel: device info, subscription, display and exposure.

The panel owns its controls and talks to the main window through signals,
so the main window does not need to know about individual check boxes.
"""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from .. import sdk
from ..events import DIR_NAMES, DIR_ORDER, DIR_SHORT, KIND_NAMES, STREAM_KINDS
from ..filters import FILTER_MODES, DepthFilter
from ..i18n import N_, tr
from ..sources import SubscriptionConfig
from .depth_view import COLORMAPS, DEFAULT_COLORMAP, DepthView, make_lut
from .image_view import ColorBar
from .theme import DIR_COLOR, STATUS_CRIT, STATUS_GOOD, muted_label

DEFAULT_STREAMS = {("grey_left", 1), ("depth", 1)}


class DeviceInfoBox(QtWidgets.QGroupBox):
    extra_info_requested = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(tr("Device"), parent)
        lay = QtWidgets.QFormLayout(self)
        self.source = QtWidgets.QLabel("–")
        self.device_type = QtWidgets.QLabel("–")
        self.size = QtWidgets.QLabel("–")
        lay.addRow(tr("Source:"), self.source)
        lay.addRow(tr("Type:"), self.device_type)
        lay.addRow(tr("Image size:"), self.size)
        row = QtWidgets.QWidget()
        row_lay = QtWidgets.QHBoxLayout(row)
        row_lay.setContentsMargins(0, 0, 0, 0)
        self.online = {}
        for v in DIR_ORDER:
            self.online[v] = QtWidgets.QLabel(f"{tr(DIR_SHORT[v])}: –")
            row_lay.addWidget(self.online[v])
        lay.addRow(tr("Sensors:"), row)
        self.cali = QtWidgets.QTableWidget(5, 4)
        self.cali.setHorizontalHeaderLabels(["cu", "cv", tr("focal [px]"), tr("baseline [m]")])
        self.cali.setVerticalHeaderLabels([tr(DIR_SHORT[v]) for v in DIR_ORDER])
        self.cali.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.cali.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        self.cali.setFixedHeight(175)
        lay.addRow(self.cali)
        self.extra_button = QtWidgets.QPushButton(tr("Read extra info (undocumented calls)"))
        self.extra_button.setToolTip(tr("Serial number, firmware versions etc. through exported but undocumented SDK functions"))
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
                label.setText(f"{tr(DIR_SHORT[v])}: –")
                continue
            color, mark = (STATUS_GOOD, "✔") if status else (STATUS_CRIT, "✖")
            label.setText(f"<span style='color:{color}'>{mark}</span> {tr(DIR_SHORT[v])}")
            label.setToolTip(tr("online") if status else tr("offline"))
        cali = info.get("cali") or []
        for row, v in enumerate(DIR_ORDER):
            values = cali[v] if v < len(cali) else [None] * 4
            for col, x in enumerate(values):
                self.cali.setItem(row, col, QtWidgets.QTableWidgetItem("–" if x is None else f"{x:.4g}"))


class SubscriptionBox(QtWidgets.QGroupBox):
    apply_requested = QtCore.Signal()

    TELEMETRY = ["imu", "ultrasonic", "velocity", "obstacle", "motion"]  # labels from KIND_NAMES
    HEADINGS = ["", N_("L grey"), N_("R grey"), N_("Depth"), N_("Disp.")]

    def __init__(self, parent=None):
        super().__init__(tr("Subscription"), parent)
        lay = QtWidgets.QVBoxLayout(self)
        grid = QtWidgets.QGridLayout()
        for c, head in enumerate(self.HEADINGS):
            grid.addWidget(QtWidgets.QLabel(f"<b>{tr(head) if head else ''}</b>"), 0, c, alignment=QtCore.Qt.AlignCenter)
        self.stream_boxes: dict[tuple[str, int], QtWidgets.QCheckBox] = {}
        for r, v in enumerate(DIR_ORDER, start=1):
            grid.addWidget(QtWidgets.QLabel(f"<span style='color:{DIR_COLOR[v]}'>●</span> {tr(DIR_NAMES[v])}"), r, 0)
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
        form.addRow(tr("Image frequency:"), self.freq)
        lay.addLayout(form)
        tel = QtWidgets.QGridLayout()
        self.telemetry_boxes: dict[str, QtWidgets.QCheckBox] = {}
        for i, key in enumerate(self.TELEMETRY):
            box = QtWidgets.QCheckBox(tr(KIND_NAMES[key]))
            box.setChecked(True)
            self.telemetry_boxes[key] = box
            tel.addWidget(box, i // 3, i % 3)
        lay.addLayout(tel)
        self.device_config = QtWidgets.QCheckBox(tr("Use the configuration stored in the device"))
        lay.addWidget(self.device_config)
        lay.addWidget(muted_label(tr("USB bandwidth is limited: depth/disparity works for at most 2 directions, and more images need a lower frequency.")))
        self.apply_button = QtWidgets.QPushButton(tr("Apply"))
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
        """Checks exactly the given (kind, vbus) pairs."""
        streams = set(streams)
        for key, box in self.stream_boxes.items():
            box.setChecked(key in streams)


class ViewBox(QtWidgets.QGroupBox):
    """Display settings for depth (color map, range, noise filter), overview and plots."""

    changed = QtCore.Signal()
    radar_range_changed = QtCore.Signal(float)
    plot_window_changed = QtCore.Signal(float)

    def __init__(self, parent=None):
        super().__init__(tr("Display"), parent)
        self.depth_filter = DepthFilter()
        self.lut = make_lut(DEFAULT_COLORMAP)
        lay = QtWidgets.QFormLayout(self)
        self.colormap = QtWidgets.QComboBox()
        for colormap_id, label in COLORMAPS:
            self.colormap.addItem(tr(label), colormap_id)
        self.colormap.currentIndexChanged.connect(lambda _i: self._on_colormap(self.colormap.currentData()))
        lay.addRow(tr("Depth colors:"), self.colormap)
        self.auto_range = QtWidgets.QCheckBox(tr("Auto (2–98 %)"))
        self.auto_range.setToolTip(tr("Follows the 2nd–98th percentile of the valid depth values"))
        self.auto_range.setChecked(True)
        self.auto_range.toggled.connect(self._on_auto_toggled)
        lay.addRow(tr("Range:"), self.auto_range)
        self.dmin = self._meters_spin(0.0, 50.0, 0.2)
        self.dmax = self._meters_spin(0.5, 60.0, 10.0)
        lay.addRow(tr("Nearest:"), self.dmin)
        lay.addRow(tr("Farthest:"), self.dmax)
        self.colorbar = ColorBar()
        lay.addRow(self.colorbar)
        self.filter_mode = QtWidgets.QComboBox()
        self.filter_mode.addItems([tr(mode) for mode in FILTER_MODES])
        self.filter_mode.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.filter_mode.setMinimumContentsLength(14)
        self.filter_mode.setCurrentIndex(self.depth_filter.mode)
        self.filter_mode.setToolTip(tr("Only affects the display and 3D. Recordings and snapshots store unfiltered data."))
        self.filter_mode.currentIndexChanged.connect(self.depth_filter.set_mode)
        lay.addRow(tr("Depth noise filter:"), self.filter_mode)
        self.radar_range = self._meters_spin(1.0, 30.0, 10.0)
        self.radar_range.valueChanged.connect(self.radar_range_changed)
        lay.addRow(tr("Overview range:"), self.radar_range)
        self.plot_window = QtWidgets.QSpinBox()
        self.plot_window.setRange(5, 600)
        self.plot_window.setValue(30)
        self.plot_window.setSuffix(" s")
        self.plot_window.valueChanged.connect(lambda v: self.plot_window_changed.emit(float(v)))
        lay.addRow(tr("Plot window:"), self.plot_window)
        lay.addRow(muted_label(tr("The noise filter only affects the display. Recordings and snapshots store raw data.")))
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
        """Sets the range programmatically (from the auto range) without counting as a user edit."""
        for spin, value in ((self.dmin, dmin), (self.dmax, dmax)):
            spin.blockSignals(True)
            spin.setValue(round(value, 2))
            spin.blockSignals(False)
        self._update_colorbar()

    def _update_colorbar(self) -> None:
        view = self.depth_view()
        self.colorbar.set_scale(view.lut, view.dmin, view.dmax)

    def _on_colormap(self, colormap_id: str) -> None:
        self.lut = make_lut(colormap_id)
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
    exposure_requested = QtCore.Signal(int, bool, int, float, float)  # vbus, auto, brightness, time ms, step
    reset_requested = QtCore.Signal(int)  # vbus

    def __init__(self, parent=None):
        super().__init__(tr("Exposure"), parent)
        lay = QtWidgets.QFormLayout(self)
        self.sensor = QtWidgets.QComboBox()
        for v in DIR_ORDER:
            self.sensor.addItem(tr(DIR_NAMES[v]), v)
        lay.addRow(tr("Sensor:"), self.sensor)
        self.mode = QtWidgets.QComboBox()
        self.mode.addItems([tr("Auto (AEC)"), tr("Constant exposure time")])
        lay.addRow(tr("Mode:"), self.mode)
        self.brightness = QtWidgets.QSpinBox()
        self.brightness.setRange(50, 200)
        self.brightness.setValue(85)
        lay.addRow(tr("Target brightness (AEC):"), self.brightness)
        self.exposure_ms = QtWidgets.QDoubleSpinBox()
        self.exposure_ms.setRange(0.1, 20.0)
        self.exposure_ms.setValue(7.68)
        self.exposure_ms.setSuffix(" ms")
        lay.addRow(tr("Exposure time:"), self.exposure_ms)
        self.step = QtWidgets.QDoubleSpinBox()
        self.step.setRange(1, 50)
        self.step.setValue(10)
        lay.addRow(tr("AEC step:"), self.step)
        buttons = QtWidgets.QHBoxLayout()
        set_button = QtWidgets.QPushButton(tr("Set"))
        set_button.clicked.connect(self._emit_set)
        reset_button = QtWidgets.QPushButton(tr("Default"))
        reset_button.clicked.connect(lambda: self.reset_requested.emit(self.sensor.currentData()))
        buttons.addWidget(set_button)
        buttons.addWidget(reset_button)
        lay.addRow(buttons)

    def _emit_set(self) -> None:
        self.exposure_requested.emit(self.sensor.currentData(), self.mode.currentIndex() == 0, self.brightness.value(), self.exposure_ms.value(), self.step.value())


class ControlPanel(QtWidgets.QScrollArea):
    """The side panel. Its groups are attributes: device, subscription, view, exposure."""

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
