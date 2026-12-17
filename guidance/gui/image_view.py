"""The images tab: a grid with one tile per image stream, and the depth color legend."""
from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from .. import geometry
from ..events import DIR_SHORT, STREAM_NAMES, ImageFrame
from ..i18n import tr
from .depth_view import DEFAULT_COLORMAP, INVALID_RGB, DepthView, make_lut
from .theme import BORDER, DIR_COLOR, TEXT_2, mono_font


class ColorBar(QtWidgets.QWidget):
    """Color legend for depth images: left = nearest, right = farthest, plus invalid."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(46)
        self.lut = make_lut(DEFAULT_COLORMAP)
        self.dmin, self.dmax = 0.2, 10.0

    def set_scale(self, lut: np.ndarray, dmin: float, dmax: float) -> None:
        self.lut, self.dmin, self.dmax = lut, dmin, dmax
        self.update()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        inv_w = 54
        x0, x1, y0, h = 4, self.width() - inv_w - 10, 4, 16
        grad = np.ascontiguousarray(self.lut[::-1][None, :, :].repeat(h, axis=0))  # nearest on the left
        p.drawImage(QtCore.QRectF(x0, y0, x1 - x0, h), QtGui.QImage(grad.data, 256, h, 256 * 3, QtGui.QImage.Format_RGB888))
        p.setPen(QtGui.QColor(BORDER))
        p.drawRect(QtCore.QRectF(x0, y0, x1 - x0, h))
        p.fillRect(QtCore.QRectF(x1 + 8, y0, inv_w, h), QtGui.QColor(*[int(c) for c in INVALID_RGB]))
        p.drawRect(QtCore.QRectF(x1 + 8, y0, inv_w, h))
        font = p.font()
        font.setPointSize(8)
        p.setFont(font)
        p.setPen(QtGui.QColor(TEXT_2))
        p.drawText(QtCore.QRectF(x1 + 8, y0 + h + 2, inv_w, 16), QtCore.Qt.AlignHCenter, tr("invalid"))
        span = self.dmax - self.dmin
        step = next((s for s in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20) if span / s <= 6), 50)
        v = np.ceil(self.dmin / step) * step
        while v <= self.dmax + 1e-6:
            x = x0 + (v - self.dmin) / span * (x1 - x0)
            p.drawLine(QtCore.QPointF(x, y0 + h), QtCore.QPointF(x, y0 + h + 3))
            p.drawText(QtCore.QRectF(x - 24, y0 + h + 3, 48, 16), QtCore.Qt.AlignHCenter, f"{v:g} m")
            v += step
        p.end()


def _fixed_line_label(text: str = "") -> QtWidgets.QLabel:
    """A one-line label whose text length does not affect layout (otherwise tiles jump on hover)."""
    label = QtWidgets.QLabel(text)
    label.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
    label.setMinimumWidth(1)
    label.setFixedHeight(label.fontMetrics().height() + 6)
    return label


class ImageTile(QtWidgets.QFrame):
    """One image stream: greyscale, depth or disparity for one direction, with a readout below."""

    def __init__(self, kind: str, vbus: int, parent=None):
        super().__init__(parent)
        self.kind, self.vbus = kind, vbus
        self.values: np.ndarray | None = None  # intensity, meters or pixels depending on kind
        self.cali = geometry.DEFAULT_CALI
        self._hovering = False
        self._needs_autorange = True
        self.setObjectName("tile")

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)
        lay.addWidget(_fixed_line_label(f"<span style='color:{DIR_COLOR[vbus]}'>●</span> <b>{tr(DIR_SHORT[vbus])}</b> · {tr(STREAM_NAMES[kind])}"))
        self.glw = pg.GraphicsLayoutWidget()
        self.glw.setMinimumSize(200, 150)
        self.vb = self.glw.addViewBox(lockAspect=True, invertY=True, enableMenu=False)
        self.img = pg.ImageItem()
        self.vb.addItem(self.img)
        lay.addWidget(self.glw, 1)
        self.readout = _fixed_line_label()
        self.readout.setFont(mono_font())
        self.readout.setStyleSheet(f"color:{TEXT_2};")
        lay.addWidget(self.readout)
        self.glw.scene().sigMouseMoved.connect(self._on_mouse_moved)

    @property
    def is_grey(self) -> bool:
        return self.kind.startswith("grey")

    def set_frame(self, frame: ImageFrame, view: DepthView, cali_list) -> None:
        self.cali = geometry.cali_for(cali_list, self.vbus)
        if self.is_grey:
            self.values = getattr(frame, self.kind)[self.vbus]
            self.img.setImage(self.values, autoLevels=False, levels=(0, 255))
        else:
            depth = view.filtered((self.kind, self.vbus), frame, frame.depth_of(self.kind, self.vbus, cali_list))
            self.values = depth if self.kind == "depth" else geometry.depth_to_disparity(depth, self.cali)
            self.img.setImage(view.colorize(depth), autoLevels=False)
        if self._needs_autorange:
            self.vb.autoRange(padding=0)
            self._needs_autorange = False
        if not self._hovering:
            self.readout.setText(self._summary_text())

    # -- readout -------------------------------------------------------------
    def _depth_text(self, value: float) -> str:
        if not (np.isfinite(value) and value > 0):
            return tr("invalid")
        if self.kind == "depth":
            return f"{value:.2f} m"
        _, _, f, b = self.cali
        return f"{value:.1f} px ≈ {f * b / value:.2f} m"

    def _summary_text(self) -> str:
        v = self.values
        if v is None:
            return "–"
        h, w = v.shape
        center = v[h // 2 - 10 : h // 2 + 10, w // 2 - 10 : w // 2 + 10]
        if self.is_grey:
            return tr("mean: center {center:.0f} · image {image:.0f}", center=center.mean(), image=v.mean())
        med = float(np.nanmedian(center)) if np.isfinite(center).any() else float("nan")
        return tr("center {value} · valid {percent:.0f} %", value=self._depth_text(med), percent=np.isfinite(v).mean() * 100)

    def _on_mouse_moved(self, scene_pos) -> None:
        if self.values is None:
            return
        p = self.img.mapFromScene(scene_pos)
        x, y = int(p.x()), int(p.y())
        h, w = self.values.shape
        if not (0 <= x < w and 0 <= y < h) or not self.vb.sceneBoundingRect().contains(scene_pos):
            self._hovering = False
            self.readout.setText(self._summary_text())
            return
        self._hovering = True
        v = self.values[y, x]
        text = tr("intensity {value}", value=int(v)) if self.is_grey else self._depth_text(float(v))
        self.readout.setText(f"({x:3d},{y:3d})  {text}")

    def leaveEvent(self, e):
        self._hovering = False
        self.readout.setText(self._summary_text())
        super().leaveEvent(e)


class ImageGrid(QtWidgets.QScrollArea):
    """Grid with one ImageTile per stream. Rebuilt when the set of streams changes."""

    COLUMNS_FOR_COUNT = {1: 1, 2: 2, 3: 3, 4: 2, 5: 3, 6: 3}  # more than 6 -> 4 columns

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        inner = QtWidgets.QWidget()
        self.grid = QtWidgets.QGridLayout(inner)
        self.grid.setSpacing(8)
        self.setWidget(inner)
        self.tiles: dict[tuple[str, int], ImageTile] = {}
        self.placeholder = QtWidgets.QLabel(tr("No image streams yet.\nConnect a source and choose images under Subscription."))
        self.placeholder.setAlignment(QtCore.Qt.AlignCenter)
        self.placeholder.setStyleSheet(f"color:{TEXT_2}; font-size: 14px;")
        self.grid.addWidget(self.placeholder, 0, 0)

    def update_frame(self, frame: ImageFrame, view: DepthView, cali_list) -> None:
        keys = [(kind, vbus) for kind, vbus, _ in frame.streams()]
        if keys != list(self.tiles):
            self._rebuild(keys)
        for tile in self.tiles.values():
            tile.set_frame(frame, view, cali_list)

    def clear(self) -> None:
        self._rebuild([])

    def _rebuild(self, keys) -> None:
        for tile in self.tiles.values():
            tile.setParent(None)
            tile.deleteLater()
        self.tiles.clear()
        self.placeholder.setVisible(not keys)
        n = len(keys)
        cols = self.COLUMNS_FOR_COUNT.get(n, 4)
        rows = (n + cols - 1) // cols
        for c in range(4):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)
        for r in range(1, 5):
            self.grid.setRowStretch(r, 1 if r <= rows else 0)
        for i, key in enumerate(keys):
            tile = ImageTile(*key)
            self.tiles[key] = tile
            self.grid.addWidget(tile, 1 + i // cols, i % cols)
