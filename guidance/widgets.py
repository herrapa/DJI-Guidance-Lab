"""Visningskomponenter: bildrutor, radar, tidsserier, 3D-moln och rådata."""
from __future__ import annotations

import collections
import ctypes as C
import math
import time

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from . import geometry, sdk
from .events import DIR_NAMES, DIR_ORDER, DIR_SHORT, KIND_NAMES, STREAM_NAMES, depth_m, disparity_px

try:
    import pyqtgraph.opengl as gl

    HAVE_GL = True
except Exception:  # pragma: no cover
    HAVE_GL = False

pg.setConfigOptions(imageAxisOrder="row-major", antialias=True)


def _install_qt_message_filter():
    """pyqtgraph 0.13.7 kopplar QStyleHints.colorSchemeChanged med UniqueConnection till en
    vanlig Python-funktion varje gång en vy skapas. PySide6 ≥ 6.8 varnar då, ofarligt men i
    mängder. Den varningen släpps; alla andra Qt-meddelanden skrivs ut som vanligt."""
    import sys

    noise = "QObject::connect(QStyleHints, QStyleHints): unique connections require"

    def handler(mode, context, message):
        if noise in message:
            return
        cat = getattr(context, "category", None) or ""
        sys.stderr.write(f"{cat + ': ' if cat and cat != 'default' else ''}{message}\n")

    QtCore.qInstallMessageHandler(handler)


_install_qt_message_filter()

# --- Tema (mörkt) ---------------------------------------------------------------
SURFACE = "#191919"
SURFACE_2 = "#222222"
BORDER = "#333333"
TEXT = "#efefef"
TEXT_2 = "#9c9c9c"
# Kategoriska serier, fast ordning (validerad mörk palett)
SERIES = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]
DIR_COLOR = {1: SERIES[0], 2: SERIES[1], 3: SERIES[2], 4: SERIES[3], 0: SERIES[4]}
XYZ_COLOR = [SERIES[0], SERIES[1], SERIES[2]]
STATUS_GOOD = "#0aac23"
STATUS_WARN = "#d28e05"
STATUS_CRIT = "#eb6263"

pg.setConfigOption("background", SURFACE)
pg.setConfigOption("foreground", TEXT_2)


def _hex_to_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))


def _lut_from_stops(stops) -> np.ndarray:
    x = np.linspace(0, 1, 256)
    cols = np.array([_hex_to_rgb(c) for _, c in stops], np.float32)
    pos = np.array([p for p, _ in stops])
    return np.stack([np.interp(x, pos, cols[:, i]) for i in range(3)], axis=1).astype(np.uint8)


def make_lut(name: str) -> np.ndarray:
    """256x3 uint8. Index 0 = längst bort, index 255 = närmast."""
    if name == "Turbo (RGB)":
        # turbo utan den mörkaste violetta änden, så att "långt bort" (blått) skiljer sig från ogiltigt (grått)
        return pg.colormap.get("turbo").getLookupTable(0.1, 1.0, 256, alpha=False).astype(np.uint8)
    if name == "Jet (RGB)":
        return _lut_from_stops([(0.0, "#00007f"), (0.125, "#0000ff"), (0.375, "#00ffff"), (0.625, "#ffff00"), (0.875, "#ff0000"), (1.0, "#7f0000")])
    if name == "Blå (sekventiell)":
        stops = [(0.0, "#0b1a2e"), (0.45, "#1c5aa6"), (0.75, "#338ced"), (1.0, "#d6ebff")]
        x = np.linspace(0, 1, 256)
        cols = np.array([_hex_to_rgb(c) for _, c in stops], np.float32)
        pos = np.array([p for p, _ in stops])
        return np.stack([np.interp(x, pos, cols[:, i]) for i in range(3)], axis=1).astype(np.uint8)
    if name == "Grå":
        g = np.arange(256, dtype=np.uint8)
        return np.stack([g, g, g], axis=1)
    cmap = pg.colormap.get(name)
    return cmap.getLookupTable(0.0, 1.0, 256, alpha=False).astype(np.uint8)


COLORMAPS = ["Turbo (RGB)", "Jet (RGB)", "Blå (sekventiell)", "magma", "viridis", "Grå"]
INVALID_RGB = np.array([40, 40, 40], np.uint8)


def colorize_nearness(depth: np.ndarray, dmin: float, dmax: float, lut: np.ndarray) -> np.ndarray:
    """Djup i meter -> RGB, där nära = slutet av LUT (rött i turbo/jet, ljust i övriga)."""
    t = 1.0 - (depth - dmin) / max(dmax - dmin, 1e-6)
    t = np.clip(t, 0.0, 1.0)
    idx = np.nan_to_num(t * 255.0, nan=0.0).astype(np.uint8)
    rgb = lut[idx]
    rgb[~np.isfinite(depth)] = INVALID_RGB
    return rgb


class ColorBar(QtWidgets.QWidget):
    """Färglegend för djupbilderna: vänster = närmast, höger = längst bort, plus ogiltigt."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(46)
        self.lut = make_lut(COLORMAPS[0])
        self.dmin, self.dmax = 0.2, 10.0

    def set_scale(self, lut, dmin, dmax):
        self.lut, self.dmin, self.dmax = lut, dmin, dmax
        self.update()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        inv_w = 54
        x0, x1, y0, h = 4, self.width() - inv_w - 10, 4, 16
        # gradient: nära (slutet av LUT) till vänster
        grad = np.ascontiguousarray(self.lut[::-1][None, :, :].repeat(h, axis=0))
        img = QtGui.QImage(grad.data, 256, h, 256 * 3, QtGui.QImage.Format_RGB888)
        p.drawImage(QtCore.QRectF(x0, y0, x1 - x0, h), img)
        p.setPen(QtGui.QColor(BORDER))
        p.drawRect(QtCore.QRectF(x0, y0, x1 - x0, h))
        # ogiltigt
        p.fillRect(QtCore.QRectF(x1 + 8, y0, inv_w, h), QtGui.QColor(*[int(c) for c in INVALID_RGB]))
        p.drawRect(QtCore.QRectF(x1 + 8, y0, inv_w, h))
        f = p.font()
        f.setPointSize(8)
        p.setFont(f)
        p.setPen(QtGui.QColor(TEXT_2))
        p.drawText(QtCore.QRectF(x1 + 8, y0 + h + 2, inv_w, 16), QtCore.Qt.AlignHCenter, "ogiltigt")
        # skalstreck
        span = self.dmax - self.dmin
        step = next(s for s in (0.1, 0.2, 0.5, 1, 2, 5, 10, 20) if span / s <= 6)
        v = np.ceil(self.dmin / step) * step
        while v <= self.dmax + 1e-6:
            x = x0 + (v - self.dmin) / span * (x1 - x0)
            p.setPen(QtGui.QColor(TEXT_2))
            p.drawLine(QtCore.QPointF(x, y0 + h), QtCore.QPointF(x, y0 + h + 3))
            p.drawText(QtCore.QRectF(x - 24, y0 + h + 3, 48, 16), QtCore.Qt.AlignHCenter, f"{v:g} m")
            v += step
        p.end()


# =============================================================================
# Bildruta
# =============================================================================


class ImageTile(QtWidgets.QFrame):
    def __init__(self, kind: str, vbus: int, parent=None):
        super().__init__(parent)
        self.kind, self.vbus = kind, vbus
        self.values = None
        self.cali = None
        self.setObjectName("tile")
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)
        head = QtWidgets.QLabel(f"<span style='color:{DIR_COLOR[vbus]}'>●</span> <b>{DIR_SHORT[vbus]}</b> · {STREAM_NAMES[kind]}")
        self._freeze_label(head)
        lay.addWidget(head)
        self.glw = pg.GraphicsLayoutWidget()
        self.glw.setMinimumSize(200, 150)
        self.vb = self.glw.addViewBox(lockAspect=True, invertY=True, enableMenu=False)
        self.img = pg.ImageItem()
        self.vb.addItem(self.img)
        lay.addWidget(self.glw, 1)
        self.readout = QtWidgets.QLabel("–")
        self.readout.setStyleSheet(f"color:{TEXT_2};")
        self.readout.setFont(QtGui.QFont("Consolas", 9))
        self._freeze_label(self.readout)
        lay.addWidget(self.readout)
        self.glw.scene().sigMouseMoved.connect(self._hover)
        self._hovering = False
        self._first = True

    @staticmethod
    def _freeze_label(label: QtWidgets.QLabel):
        """Textens längd får inte påverka layouten (annars hoppar rutorna vid hover)."""
        label.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        label.setMinimumWidth(1)
        label.setFixedHeight(label.fontMetrics().height() + 6)
        label.setWordWrap(False)

    def set_frame(self, arr: np.ndarray, view: dict, cali, frame=None):
        self.cali = geometry.usable_cali(cali)
        filt = view.get("filter")
        if self.kind.startswith("grey"):
            self.values = arr
            self.img.setImage(arr, autoLevels=False, levels=(0, 255))
        elif self.kind == "depth":
            d = depth_m(arr)
            if filt:
                d = filt(("depth", self.vbus), frame, d)
            self.values = d
            self.img.setImage(colorize_nearness(d, view["dmin"], view["dmax"], view["lut"]), autoLevels=False)
        else:  # disparity
            f, b = self.cali[2], self.cali[3]
            with np.errstate(divide="ignore"):
                z = f * b / disparity_px(arr)
                if filt:
                    z = filt(("disparity", self.vbus), frame, z)
                self.values = f * b / z
            self.img.setImage(colorize_nearness(z, view["dmin"], view["dmax"], view["lut"]), autoLevels=False)
        if self._first:
            self.vb.autoRange(padding=0)
            self._first = False
        if not self._hovering:
            self.readout.setText(self._center_text())

    def _center_text(self):
        v = self.values
        if v is None:
            return "–"
        h, w = v.shape
        c = v[h // 2 - 10 : h // 2 + 10, w // 2 - 10 : w // 2 + 10]
        if self.kind.startswith("grey"):
            return f"medel: centrum {float(np.mean(c)):.0f} · bild {float(np.mean(v)):.0f}"
        valid = np.isfinite(v)
        frac = 100.0 * valid.mean()
        med = np.nanmedian(c) if np.isfinite(c).any() else float("nan")
        if self.kind == "depth":
            return f"centrum {med:.2f} m · giltigt {frac:.0f} %"
        f, b = self.cali[2], self.cali[3]
        return f"centrum {med:.1f} px ≈ {f * b / med if med > 0 else float('nan'):.2f} m · giltigt {frac:.0f} %"

    def _hover(self, pos):
        if self.values is None:
            return
        p = self.img.mapFromScene(pos)
        x, y = int(p.x()), int(p.y())
        h, w = self.values.shape
        if not (0 <= x < w and 0 <= y < h) or not self.vb.sceneBoundingRect().contains(pos):
            self._hovering = False
            self.readout.setText(self._center_text())
            return
        self._hovering = True
        v = self.values[y, x]
        if self.kind.startswith("grey"):
            txt = f"({x:3d},{y:3d})  intensitet {int(v)}"
        elif self.kind == "depth":
            txt = f"({x:3d},{y:3d})  djup {v:6.2f} m" if np.isfinite(v) else f"({x:3d},{y:3d})  ogiltig"
        else:
            f, b = self.cali[2], self.cali[3]
            txt = f"({x:3d},{y:3d})  disparitet {v:6.2f} px ≈ {f * b / v:6.2f} m" if np.isfinite(v) and v > 0 else f"({x:3d},{y:3d})  ogiltig"
        self.readout.setText(txt)

    def leaveEvent(self, e):
        self._hovering = False
        self.readout.setText(self._center_text())
        super().leaveEvent(e)


class ImageGrid(QtWidgets.QScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.inner = QtWidgets.QWidget()
        self.grid = QtWidgets.QGridLayout(self.inner)
        self.grid.setSpacing(8)
        self.setWidget(self.inner)
        self.tiles: dict[tuple[str, int], ImageTile] = {}
        self.placeholder = QtWidgets.QLabel("Inga bildströmmar ännu.\nAnslut en källa och välj bilder under Prenumeration.")
        self.placeholder.setAlignment(QtCore.Qt.AlignCenter)
        self.placeholder.setStyleSheet(f"color:{TEXT_2}; font-size: 14px;")
        self.grid.addWidget(self.placeholder, 0, 0)

    def update_frame(self, frame, view, cali_list):
        keys = []
        for vbus in DIR_ORDER:
            for kind in ("grey_left", "grey_right", "depth", "disparity"):
                if vbus in getattr(frame, kind):
                    keys.append((kind, vbus))
        if set(keys) != set(self.tiles):
            self._rebuild(keys)
        for (kind, vbus), tile in self.tiles.items():
            cali = cali_list[vbus] if cali_list and vbus < len(cali_list) else None
            tile.set_frame(getattr(frame, kind)[vbus], view, cali, frame)

    def _rebuild(self, keys):
        for t in self.tiles.values():
            t.setParent(None)
            t.deleteLater()
        self.tiles.clear()
        self.placeholder.setVisible(not keys)
        n = len(keys)
        cols = {1: 1, 2: 2, 3: 3, 4: 2, 5: 3, 6: 3}.get(n, 4)
        for c in range(4):
            self.grid.setColumnStretch(c, 1 if c < cols else 0)
        for r in range(1, 5):
            self.grid.setRowStretch(r, 1 if r <= (n + cols - 1) // cols else 0)
        for i, k in enumerate(keys):
            t = ImageTile(*k)
            self.tiles[k] = t
            self.grid.addWidget(t, 1 + i // cols, i % cols)

    def clear(self):
        self._rebuild([])


# =============================================================================
# Radar / översikt
# =============================================================================


class RadarWidget(QtWidgets.QWidget):
    """Ovanifrån: hinderavstånd (fusionerat) som sektorer, ultraljud som bågar, höjd som stapel."""

    ANG = {1: -90, 2: 0, 3: 90, 4: 180}  # skärmvinklar: fram = upp

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(420, 420)
        self.obstacle = np.full(5, np.nan)
        self.ultra = np.full(5, np.nan)
        self.max_range = 10.0
        self.att = None
        self.vel = None

    def set_data(self, obstacle=None, ultra=None, att=None, vel=None):
        if obstacle is not None:
            self.obstacle = obstacle
        if ultra is not None:
            self.ultra = ultra
        if att is not None:
            self.att = att
        if vel is not None:
            self.vel = vel
        self.update()

    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.fillRect(self.rect(), QtGui.QColor(SURFACE))
        W, H = self.width(), self.height()
        bar_w = 90
        cx, cy = (W - bar_w) / 2, H / 2
        R = max(50.0, min(W - bar_w, H) / 2 - 36)
        scale = R / self.max_range
        # avståndsringar
        p.setPen(QtGui.QPen(QtGui.QColor(BORDER), 1))
        step = 1 if self.max_range <= 5 else 2 if self.max_range <= 12 else 5
        font = p.font()
        font.setPointSize(8)
        p.setFont(font)
        r = step
        while r <= self.max_range + 1e-6:
            p.setPen(QtGui.QPen(QtGui.QColor(BORDER), 1))
            p.drawEllipse(QtCore.QPointF(cx, cy), r * scale, r * scale)
            p.setPen(QtGui.QColor(TEXT_2))
            p.drawText(QtCore.QPointF(cx + 3, cy - r * scale - 2), f"{r:g} m")
            r += step
        # sektorer
        for vbus, ang in self.ANG.items():
            col = QtGui.QColor(DIR_COLOR[vbus])
            d = float(self.obstacle[vbus])
            if np.isfinite(d) and d > 0:
                rr = min(d, self.max_range) * scale
                fill = QtGui.QColor(col)
                fill.setAlpha(70)
                p.setBrush(fill)
                p.setPen(QtGui.QPen(col, 2))
                rect = QtCore.QRectF(cx - rr, cy - rr, 2 * rr, 2 * rr)
                p.drawPie(rect, int((-ang - 30) * 16), int(60 * 16))
            u = float(self.ultra[vbus])
            if np.isfinite(u) and u > 0:
                ru = min(u, self.max_range) * scale
                pen = QtGui.QPen(QtGui.QColor(TEXT), 2, QtCore.Qt.DashLine)
                p.setPen(pen)
                p.setBrush(QtCore.Qt.NoBrush)
                p.drawArc(QtCore.QRectF(cx - ru, cy - ru, 2 * ru, 2 * ru), int((-ang - 20) * 16), int(40 * 16))
            # etikett
            a = math.radians(ang)
            lx, ly = cx + math.cos(a) * (R + 18), cy + math.sin(a) * (R + 18)
            near = np.isfinite(d) and d < 1.0
            txt = f"{DIR_SHORT[vbus]}  {d:.2f} m" if np.isfinite(d) else f"{DIR_SHORT[vbus]}  –"
            if np.isfinite(u):
                txt += f"\nUL {u:.2f} m"
            if near:
                txt = "⚠ NÄRA\n" + txt
            font.setPointSize(9)
            font.setBold(near)
            p.setFont(font)
            p.setPen(QtGui.QColor(STATUS_CRIT if near else TEXT))
            br = QtCore.QRectF(lx - 70, ly - 22, 140, 44)
            p.drawText(br, QtCore.Qt.AlignCenter, txt)
        # drönare
        p.setPen(QtGui.QPen(QtGui.QColor(TEXT), 2))
        p.setBrush(QtGui.QColor(SURFACE_2))
        s = 12
        for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            p.drawLine(QtCore.QPointF(cx, cy), QtCore.QPointF(cx + dx * s, cy + dy * s))
            p.drawEllipse(QtCore.QPointF(cx + dx * s, cy + dy * s), 5, 5)
        p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(cx, cy - 26), QtCore.QPointF(cx - 6, cy - 16), QtCore.QPointF(cx + 6, cy - 16)]))
        # höjdstapel (ned)
        bx = W - bar_w + 20
        top, bot = 40, H - 40
        p.setPen(QtGui.QPen(QtGui.QColor(BORDER), 1))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRect(QtCore.QRectF(bx, top, 26, bot - top))
        font.setPointSize(9)
        font.setBold(False)
        p.setFont(font)
        p.setPen(QtGui.QColor(TEXT))
        p.drawText(QtCore.QRectF(bx - 30, 8, 90, 28), QtCore.Qt.AlignCenter, "Ned")
        hmax = self.max_range
        for val, color, w in ((self.obstacle[0], DIR_COLOR[0], 26), (self.ultra[0], TEXT, 10)):
            val = float(val)
            if np.isfinite(val) and val > 0:
                hh = min(val, hmax) / hmax * (bot - top)
                c = QtGui.QColor(color)
                if w == 26:
                    c.setAlpha(110)
                p.fillRect(QtCore.QRectF(bx + (26 - w) / 2, top, w, hh), c)
        d0, u0 = float(self.obstacle[0]), float(self.ultra[0])
        lines = [f"{d0:.2f} m" if np.isfinite(d0) else "–"]
        if np.isfinite(u0):
            lines.append(f"UL {u0:.2f}")
        p.drawText(QtCore.QRectF(bx - 32, bot + 2, 90, 36), QtCore.Qt.AlignHCenter | QtCore.Qt.AlignTop, "\n".join(lines))
        # attityd/hastighet
        p.setPen(QtGui.QColor(TEXT_2))
        font.setPointSize(9)
        p.setFont(font)
        info = []
        if self.att is not None:
            info.append("roll {:6.1f}°  pitch {:6.1f}°  yaw {:6.1f}°".format(*self.att))
        if self.vel is not None:
            info.append("v = ({:5.2f}, {:5.2f}, {:5.2f}) m/s".format(*self.vel))
        info.append("Fyllt fält = fusionerat hinderavstånd · streckad båge = ultraljud")
        p.drawText(QtCore.QRectF(8, H - 58, W - bar_w, 54), QtCore.Qt.AlignLeft | QtCore.Qt.AlignBottom, "\n".join(info))
        p.end()


# =============================================================================
# Tidsserier
# =============================================================================


class TimeSeriesPanel(pg.GraphicsLayoutWidget):
    def __init__(self, parent=None, window_s=30.0):
        super().__init__(parent)
        self.window_s = window_s
        self.t0 = time.time()
        self.plots = {}
        self._dirty = set()
        self._proxy = pg.SignalProxy(self.scene().sigMouseMoved, rateLimit=30, slot=self._mouse)

    def add(self, key, title, unit, series, row, col):
        plt = self.addPlot(row=row, col=col)
        plt.setTitle(f"<span style='color:{TEXT}'>{title}</span>")
        plt.setLabel("left", unit)
        plt.setLabel("bottom", "tid", "s")
        plt.showGrid(x=True, y=True, alpha=0.15)
        leg = plt.addLegend(offset=(6, 6), labelTextColor=TEXT_2, brush=pg.mkBrush(25, 25, 25, 200))
        curves = []
        for label, color in series:
            curves.append(plt.plot([], [], pen=pg.mkPen(color, width=2), name=label))
        vline = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen(TEXT_2, width=1, style=QtCore.Qt.DashLine))
        vline.setVisible(False)
        plt.addItem(vline, ignoreBounds=True)
        readout = pg.TextItem(anchor=(1, 0), color=TEXT, fill=pg.mkBrush(25, 25, 25, 220))
        readout.setVisible(False)
        plt.addItem(readout, ignoreBounds=True)
        self.plots[key] = dict(plot=plt, curves=curves, labels=[s[0] for s in series], buf=collections.deque(maxlen=6000), vline=vline, readout=readout, unit=unit)
        if len(self.plots) > 1:
            plt.setXLink(next(iter(self.plots.values()))["plot"])

    def push(self, key, t, values):
        self.plots[key]["buf"].append((t - self.t0, np.asarray(values, np.float32)))
        self._dirty.add(key)

    def refresh(self):
        now = time.time() - self.t0
        for key in list(self._dirty):
            p = self.plots[key]
            buf = p["buf"]
            while buf and buf[0][0] < now - self.window_s - 5:
                buf.popleft()
            if not buf:
                continue
            t = np.fromiter((b[0] for b in buf), np.float64, len(buf))
            v = np.stack([b[1] for b in buf])
            for i, c in enumerate(p["curves"]):
                c.setData(t, v[:, i], connect="finite")
        self._dirty.clear()
        first = next(iter(self.plots.values()), None)
        if first:
            first["plot"].setXRange(max(0, now - self.window_s), max(self.window_s, now), padding=0)

    def reset(self):
        self.t0 = time.time()
        for p in self.plots.values():
            p["buf"].clear()
            for c in p["curves"]:
                c.setData([], [])

    def _mouse(self, evt):
        pos = evt[0]
        for p in self.plots.values():
            plt = p["plot"]
            inside = plt.sceneBoundingRect().contains(pos) and plt.vb.sceneBoundingRect().contains(pos)
            p["vline"].setVisible(inside)
            p["readout"].setVisible(inside)
            if not inside or not p["buf"]:
                continue
            x = plt.vb.mapSceneToView(pos).x()
            buf = p["buf"]
            t = np.fromiter((b[0] for b in buf), np.float64, len(buf))
            i = int(np.clip(np.searchsorted(t, x), 0, len(t) - 1))
            tt, vals = buf[i]
            p["vline"].setPos(tt)
            lines = [f"t = {tt:.2f} s"] + [f"{lab}: {val:.3f} {p['unit']}" for lab, val in zip(p["labels"], vals)]
            p["readout"].setText("\n".join(lines))
            (x0, x1), (y0, y1) = plt.vb.viewRange()
            p["readout"].setPos(x1, y1)


# =============================================================================
# 3D-punktmoln
# =============================================================================


class CloudView(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        bar = QtWidgets.QHBoxLayout()
        bar.addWidget(QtWidgets.QLabel("Färg:"))
        self.color_mode = QtWidgets.QComboBox()
        self.color_mode.addItems(["Avstånd", "Riktning", "Gråskala (om vald)"])
        bar.addWidget(self.color_mode)
        bar.addWidget(QtWidgets.QLabel("Gles:"))
        self.step = QtWidgets.QSpinBox()
        self.step.setRange(1, 8)
        self.step.setValue(2)
        bar.addWidget(self.step)
        bar.addWidget(QtWidgets.QLabel("Punktstorlek:"))
        self.size = QtWidgets.QDoubleSpinBox()
        self.size.setRange(1, 8)
        self.size.setValue(2.5)
        bar.addWidget(self.size)
        self.freeze = QtWidgets.QCheckBox("Frys")
        bar.addWidget(self.freeze)
        bar.addStretch(1)
        self.count = QtWidgets.QLabel("")
        self.count.setStyleSheet(f"color:{TEXT_2}")
        bar.addWidget(self.count)
        lay.addLayout(bar)
        self.last_pts = None
        if not HAVE_GL:
            lay.addWidget(QtWidgets.QLabel("PyOpenGL saknas – 3D-vyn är avstängd."))
            self.view = None
            return
        self.view = gl.GLViewWidget()
        self.view.setBackgroundColor(SURFACE)
        self.view.setCameraPosition(distance=14, elevation=28, azimuth=-135)
        grid = gl.GLGridItem()
        grid.setSize(20, 20)
        grid.setSpacing(1, 1)
        grid.setColor((80, 80, 80, 120))
        self.view.addItem(grid)
        # kroppsaxlar: x fram (blå), y höger (orange), z upp i visningen (grön)
        for vec, col in (((1.2, 0, 0), DIR_COLOR[1]), ((0, -1.2, 0), DIR_COLOR[2]), ((0, 0, 1.2), SERIES[2])):
            c = QtGui.QColor(col)
            self.view.addItem(gl.GLLinePlotItem(pos=np.array([[0, 0, 0], vec], np.float32), color=(c.redF(), c.greenF(), c.blueF(), 1), width=3, antialias=True))
        self.scatter = gl.GLScatterPlotItem(pos=np.zeros((1, 3), np.float32), size=2.5, pxMode=True)
        self.view.addItem(self.scatter)
        lay.addWidget(self.view, 1)
        hint = QtWidgets.QLabel("Kroppsram som på M100: blå = fram, orange = höger, grön = upp. Vänsterdrag roterar, hjul zoomar, mitten/ctrl-drag panorerar.")
        hint.setStyleSheet(f"color:{TEXT_2}")
        lay.addWidget(hint)

    def update_frame(self, frame, view, cali_list):
        if self.view is None or self.freeze.isChecked():
            return
        step = self.step.value()
        pts_all, cols_all = [], []
        mode = self.color_mode.currentIndex()
        lut = view["lut"]
        filt = view.get("filter")
        for vbus, raw in frame.depth.items():
            d = depth_m(raw)
            if filt:
                d = filt(("depth", vbus), frame, d)
            cali = cali_list[vbus] if cali_list else None
            pts, (vv, uu) = geometry.depth_to_points(d, cali, vbus, step=step, max_range=view["dmax"] * 1.5)
            pts_all.append(pts)
            cols_all.append(self._colors(mode, pts, vbus, frame, vv, uu, view, lut))
        for vbus, raw in frame.disparity.items():
            if vbus in frame.depth:
                continue
            p = disparity_px(raw)
            cu, cv, f, b = geometry.usable_cali(cali_list[vbus] if cali_list else None)
            with np.errstate(divide="ignore"):
                d = f * b / p
            if filt:
                d = filt(("disparity", vbus), frame, d)
            pts, (vv, uu) = geometry.depth_to_points(d, cali_list[vbus] if cali_list else None, vbus, step=step, max_range=view["dmax"] * 1.5)
            pts_all.append(pts)
            cols_all.append(self._colors(mode, pts, vbus, frame, vv, uu, view, lut))
        if not pts_all:
            self.count.setText("Inga djup- eller disparitetsbilder valda")
            return
        pts = np.concatenate(pts_all)
        cols = np.concatenate(cols_all)
        self.last_pts = (pts, cols)
        gl_pts = pts * np.array([1, -1, -1], np.float32)  # kropp (z ned) -> visning (z upp)
        self.scatter.setData(pos=gl_pts, color=cols, size=self.size.value())
        self.count.setText(f"{len(pts):,} punkter".replace(",", " "))

    @staticmethod
    def _colors(mode, pts, vbus, frame, vv, uu, view, lut):
        n = len(pts)
        if mode == 1:
            c = QtGui.QColor(DIR_COLOR[vbus])
            return np.tile(np.array([c.redF(), c.greenF(), c.blueF(), 1.0], np.float32), (n, 1))
        if mode == 2 and vbus in frame.grey_left:
            g = frame.grey_left[vbus][vv, uu].astype(np.float32) / 255.0
            return np.stack([g, g, g, np.ones_like(g)], axis=1)
        r = np.linalg.norm(pts, axis=1)
        rgb = colorize_nearness(r, view["dmin"], view["dmax"], lut).astype(np.float32) / 255.0
        return np.concatenate([rgb, np.ones((n, 1), np.float32)], axis=1)


# =============================================================================
# Rådata
# =============================================================================


def hexdump(b: bytes, width=16) -> str:
    out = []
    for i in range(0, len(b), width):
        chunk = b[i : i + width]
        hx = " ".join(f"{x:02x}" for x in chunk)
        asc = "".join(chr(x) if 32 <= x < 127 else "." for x in chunk)
        out.append(f"{i:04x}  {hx:<{width * 3}} {asc}")
    return "\n".join(out)


STRUCT_FOR_KIND = {"imu": sdk.ImuData, "ultrasonic": sdk.UltrasonicData, "velocity": sdk.VelocityData, "obstacle": sdk.ObstacleDistanceData, "motion": sdk.MotionData, "image": sdk.ImageData}


def struct_fields(kind: str, raw: bytes) -> str:
    cls = STRUCT_FOR_KIND.get(kind)
    if cls is None or not raw:
        return "(okänd struktur)"
    buf = raw[: C.sizeof(cls)].ljust(C.sizeof(cls), b"\0")
    s = cls.from_buffer_copy(buf)
    lines = []
    for name, typ in cls._fields_:
        v = getattr(s, name)
        if hasattr(v, "__len__"):
            if kind == "image":
                v = ["0x%x" % x if x else "NULL" for x in v]
            else:
                v = [round(x, 4) if isinstance(x, float) else x for x in v]
            v = list(v)
        elif isinstance(v, float):
            v = round(v, 5)
        lines.append(f"{name:28s} = {v}")
    return "\n".join(lines)


class RawPanel(QtWidgets.QWidget):
    COLS = ["Typ", "Antal", "Hz", "frame_index", "time_stamp [ms]", "Bytes", "Senaste värden"]

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        self.table = QtWidgets.QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.verticalHeader().setDefaultSectionSize(22)
        self.table.setMaximumHeight(240)
        lay.addWidget(self.table)
        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        mono = QtGui.QFont("Consolas", 9)
        self.fields = QtWidgets.QPlainTextEdit()
        self.fields.setReadOnly(True)
        self.fields.setFont(mono)
        self.hex = QtWidgets.QPlainTextEdit()
        self.hex.setReadOnly(True)
        self.hex.setFont(mono)
        for w, t in ((self.fields, "Avkodade fält (vald rad)"), (self.hex, "Hexdump av rå C-struktur (vald rad)")):
            box = QtWidgets.QGroupBox(t)
            bl = QtWidgets.QVBoxLayout(box)
            bl.addWidget(w)
            split.addWidget(box)
        lay.addWidget(split, 1)
        self.rows: dict[str, int] = {}
        self.stats: dict[str, dict] = {}
        self.table.itemSelectionChanged.connect(self._show_selected)

    def note(self, ev):
        st = self.stats.get(ev.kind)
        if st is None:
            st = self.stats[ev.kind] = dict(count=0, hz=0.0, last_t=None, ev=None)
        st["count"] += 1
        if st["last_t"] is not None:
            dt = ev.t_host - st["last_t"]
            if dt > 0:
                inst = 1.0 / dt
                st["hz"] = inst if st["hz"] == 0 else 0.9 * st["hz"] + 0.1 * inst
        st["last_t"] = ev.t_host
        st["ev"] = ev

    def refresh(self, summaries: dict):
        now = time.time()
        for kind, st in self.stats.items():
            if kind not in self.rows:
                r = self.table.rowCount()
                self.table.insertRow(r)
                self.rows[kind] = r
                for c in range(len(self.COLS)):
                    self.table.setItem(r, c, QtWidgets.QTableWidgetItem(""))
            r = self.rows[kind]
            ev = st["ev"]
            hz = st["hz"] if st["last_t"] and now - st["last_t"] < 2 else 0.0
            nbytes = len(ev.raw)
            if kind == "image":
                nbytes = sum(a.nbytes for k in ("grey_left", "grey_right", "depth", "disparity") for a in getattr(ev, k).values())
            vals = [KIND_NAMES.get(kind, kind), str(st["count"]), f"{hz:5.1f}", str(ev.frame_index), str(ev.time_stamp), f"{nbytes:,}".replace(",", " "), summaries.get(kind, "")]
            for c, v in enumerate(vals):
                self.table.item(r, c).setText(v)
        self._show_selected()

    def _show_selected(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        r = rows[0].row()
        kind = next((k for k, v in self.rows.items() if v == r), None)
        if not kind:
            return
        ev = self.stats[kind]["ev"]
        self.fields.setPlainText(struct_fields(kind, ev.raw))
        self.hex.setPlainText(f"{len(ev.raw)} bytes\n\n" + hexdump(ev.raw))

    def reset(self):
        self.stats.clear()
        self.rows.clear()
        self.table.setRowCount(0)
        self.fields.clear()
        self.hex.clear()
