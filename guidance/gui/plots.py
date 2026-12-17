"""The plots tab: rolling time series with hover readout."""
from __future__ import annotations

import collections
import time
from dataclasses import dataclass, field

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore

from ..events import DIR_ORDER, DIR_SHORT, Event, quat_to_euler_deg
from ..i18n import tr
from .theme import DIR_COLOR, TEXT, TEXT_2, XYZ_COLOR


@dataclass
class _Plot:
    item: pg.PlotItem
    curves: list
    labels: list[str]
    unit: str
    vline: pg.InfiniteLine
    readout: pg.TextItem
    buf: collections.deque = field(default_factory=lambda: collections.deque(maxlen=6000))  # (t, values)

    def times(self) -> np.ndarray:
        return np.fromiter((b[0] for b in self.buf), np.float64, len(self.buf))


class TimeSeriesPanel(pg.GraphicsLayoutWidget):
    """A grid of plots with a shared, rolling time axis."""

    def __init__(self, parent=None, window_s: float = 30.0):
        super().__init__(parent)
        self.window_s = window_s
        self.t0 = time.time()
        self.plots: dict[str, _Plot] = {}
        self._dirty: set[str] = set()
        self._proxy = pg.SignalProxy(self.scene().sigMouseMoved, rateLimit=30, slot=self._on_mouse_moved)

    def add(self, key: str, title: str, unit: str, series: list[tuple[str, str]], row: int, col: int) -> None:
        """series: [(label, color), ...]"""
        item = self.addPlot(row=row, col=col)
        item.setTitle(f"<span style='color:{TEXT}'>{title}</span>")
        item.setLabel("left", unit)
        item.setLabel("bottom", tr("time"), "s")
        item.showGrid(x=True, y=True, alpha=0.15)
        item.addLegend(offset=(6, 6), labelTextColor=TEXT_2, brush=pg.mkBrush(25, 25, 25, 200))
        curves = [item.plot([], [], pen=pg.mkPen(color, width=2), name=label) for label, color in series]
        vline = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen(TEXT_2, width=1, style=QtCore.Qt.DashLine))
        readout = pg.TextItem(anchor=(1, 0), color=TEXT, fill=pg.mkBrush(25, 25, 25, 220))
        for overlay in (vline, readout):
            overlay.setVisible(False)
            item.addItem(overlay, ignoreBounds=True)
        if self.plots:
            item.setXLink(next(iter(self.plots.values())).item)
        self.plots[key] = _Plot(item, curves, [s[0] for s in series], unit, vline, readout)

    def push(self, key: str, t_host: float, values) -> None:
        self.plots[key].buf.append((t_host - self.t0, np.asarray(values, np.float32)))
        self._dirty.add(key)

    def refresh(self) -> None:
        now = time.time() - self.t0
        for key in self._dirty:
            plot = self.plots[key]
            while plot.buf and plot.buf[0][0] < now - self.window_s - 5:
                plot.buf.popleft()
            if not plot.buf:
                continue
            t = plot.times()
            v = np.stack([b[1] for b in plot.buf])
            for i, curve in enumerate(plot.curves):
                curve.setData(t, v[:, i], connect="finite")
        self._dirty.clear()
        if self.plots:
            next(iter(self.plots.values())).item.setXRange(max(0, now - self.window_s), max(self.window_s, now), padding=0)

    def reset(self) -> None:
        self.t0 = time.time()
        for plot in self.plots.values():
            plot.buf.clear()
            for curve in plot.curves:
                curve.setData([], [])

    def _on_mouse_moved(self, evt) -> None:
        pos = evt[0]
        for plot in self.plots.values():
            inside = plot.item.vb.sceneBoundingRect().contains(pos)
            plot.vline.setVisible(inside)
            plot.readout.setVisible(inside)
            if not inside or not plot.buf:
                continue
            x = plot.item.vb.mapSceneToView(pos).x()
            i = int(np.clip(np.searchsorted(plot.times(), x), 0, len(plot.buf) - 1))
            t, values = plot.buf[i]
            plot.vline.setPos(t)
            plot.readout.setText("\n".join([f"t = {t:.2f} s"] + [f"{lab}: {val:.3f} {plot.unit}" for lab, val in zip(plot.labels, values)]))
            (_, x1), (_, y1) = plot.item.vb.viewRange()
            plot.readout.setPos(x1, y1)


class TelemetryPlots(TimeSeriesPanel):
    """The six plots of Guidance telemetry, and how events become points in them."""

    def __init__(self, parent=None):
        super().__init__(parent)
        dirs = [(tr(DIR_SHORT[v]), DIR_COLOR[v]) for v in DIR_ORDER]
        xyz = list(zip(("x", "y", "z"), XYZ_COLOR))
        self.add("ultra", tr("Ultrasonic"), "m", dirs, 0, 0)
        self.add("obstacle", tr("Obstacle distance (fused)"), "m", dirs, 0, 1)
        self.add("vel", tr("Velocity, body frame"), "m/s", xyz, 1, 0)
        self.add("acc", tr("Acceleration (IMU)"), "m/s²", xyz, 1, 1)
        self.add("att", tr("Attitude (IMU quaternion)"), "°", list(zip(("roll", "pitch", "yaw"), XYZ_COLOR)), 2, 0)
        self.add("pos", tr("Position, global (motion)"), "m", xyz, 2, 1)

    def push_event(self, ev: Event) -> None:
        t = ev.t_host
        if ev.kind == "imu":
            self.push("acc", t, ev.acc)
            self.push("att", t, quat_to_euler_deg(ev.q))
        elif ev.kind == "ultrasonic":
            self.push("ultra", t, ev.dist_m[DIR_ORDER])
        elif ev.kind == "obstacle":
            self.push("obstacle", t, ev.dist_m[DIR_ORDER])
        elif ev.kind == "velocity":
            self.push("vel", t, ev.v)
        elif ev.kind == "motion":
            self.push("pos", t, ev.pos)
