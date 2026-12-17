"""The 3D tab: all depth images projected into the drone's body frame."""
from __future__ import annotations

import numpy as np
from PySide6 import QtGui, QtWidgets

from .. import geometry
from ..events import ImageFrame
from ..i18n import tr
from .depth_view import DepthView
from .theme import DIR_COLOR, SERIES, SURFACE, muted_label

try:
    import pyqtgraph.opengl as gl

    HAVE_GL = True
except Exception:  # PyOpenGL missing or no OpenGL driver
    HAVE_GL = False

COLOR_BY_DISTANCE, COLOR_BY_DIRECTION, COLOR_BY_GREY = range(3)
BODY_TO_DISPLAY = np.array([1, -1, -1], np.float32)  # body frame has z down, the view z up


def _rgba(hex_color: str) -> np.ndarray:
    c = QtGui.QColor(hex_color)
    return np.array([c.redF(), c.greenF(), c.blueF(), 1.0], np.float32)


class CloudView(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(self._build_toolbar())
        if not HAVE_GL:
            self.view = None
            lay.addWidget(QtWidgets.QLabel(tr("PyOpenGL is missing – the 3D view is disabled.")))
            return
        self.view = gl.GLViewWidget()
        self.view.setBackgroundColor(SURFACE)
        self.view.setCameraPosition(distance=14, elevation=28, azimuth=-135)
        grid = gl.GLGridItem()
        grid.setSize(20, 20)
        grid.setSpacing(1, 1)
        grid.setColor((80, 80, 80, 120))
        self.view.addItem(grid)
        # body axes in view coordinates: front (blue), right (orange), up (green)
        for vec, color in (((1.2, 0, 0), DIR_COLOR[1]), ((0, -1.2, 0), DIR_COLOR[2]), ((0, 0, 1.2), SERIES[2])):
            self.view.addItem(gl.GLLinePlotItem(pos=np.array([[0, 0, 0], vec], np.float32), color=tuple(_rgba(color)), width=3, antialias=True))
        self.scatter = gl.GLScatterPlotItem(pos=np.zeros((1, 3), np.float32), size=2.5, pxMode=True)
        self.view.addItem(self.scatter)
        lay.addWidget(self.view, 1)
        lay.addWidget(muted_label(tr("Body frame as on the M100: blue = front, orange = right, green = up. Left-drag rotates, wheel zooms, middle/ctrl-drag pans."), wrap=False))

    def _build_toolbar(self) -> QtWidgets.QHBoxLayout:
        bar = QtWidgets.QHBoxLayout()
        self.color_mode = QtWidgets.QComboBox()
        self.color_mode.addItems([tr("Distance"), tr("Direction"), tr("Greyscale (if selected)")])
        self.step = QtWidgets.QSpinBox()
        self.step.setRange(1, 8)
        self.step.setValue(2)
        self.size = QtWidgets.QDoubleSpinBox()
        self.size.setRange(1, 8)
        self.size.setValue(2.5)
        self.freeze = QtWidgets.QCheckBox(tr("Freeze"))
        self.count = muted_label("", wrap=False)
        for label, widget in ((tr("Color:"), self.color_mode), (tr("Subsample:"), self.step), (tr("Point size:"), self.size)):
            bar.addWidget(QtWidgets.QLabel(label))
            bar.addWidget(widget)
        bar.addWidget(self.freeze)
        bar.addStretch(1)
        bar.addWidget(self.count)
        return bar

    def update_frame(self, frame: ImageFrame, view: DepthView, cali_list) -> None:
        if self.view is None or self.freeze.isChecked():
            return
        points, colors = [], []
        for kind, vbus in frame.depth_sources():
            depth = view.filtered((kind, vbus), frame, frame.depth_of(kind, vbus, cali_list))
            pts, (rows, cols) = geometry.depth_to_points(depth, geometry.cali_for(cali_list, vbus), vbus, step=self.step.value(), max_range=view.dmax * 1.5)
            points.append(pts)
            colors.append(self._colors(pts, vbus, frame, rows, cols, view))
        if not points:
            self.count.setText(tr("No depth or disparity images selected"))
            return
        pts = np.concatenate(points)
        self.scatter.setData(pos=pts * BODY_TO_DISPLAY, color=np.concatenate(colors), size=self.size.value())
        self.count.setText(tr("{count} points", count=f"{len(pts):,}".replace(",", " ")))

    def _colors(self, pts, vbus, frame, rows, cols, view: DepthView) -> np.ndarray:
        mode = self.color_mode.currentIndex()
        n = len(pts)
        if mode == COLOR_BY_DIRECTION:
            return np.tile(_rgba(DIR_COLOR[vbus]), (n, 1))
        if mode == COLOR_BY_GREY and vbus in frame.grey_left:
            g = frame.grey_left[vbus][rows, cols].astype(np.float32) / 255.0
            return np.stack([g, g, g, np.ones_like(g)], axis=1)
        rgb = view.colorize(np.linalg.norm(pts, axis=1)).astype(np.float32) / 255.0
        return np.concatenate([rgb, np.ones((n, 1), np.float32)], axis=1)
