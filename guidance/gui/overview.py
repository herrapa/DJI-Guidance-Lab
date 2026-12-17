"""The overview tab: top-down view with obstacle distance, ultrasonic and height."""
from __future__ import annotations

import math

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from ..events import DIR_SHORT
from ..i18n import tr
from ..telemetry import TelemetryState
from .theme import BORDER, DIR_COLOR, STATUS_CRIT, SURFACE, SURFACE_2, TEXT, TEXT_2

NEAR_WARNING_M = 1.0


class RadarWidget(QtWidgets.QWidget):
    """Top-down: fused obstacle distance as sectors, ultrasonic as arcs, height (down) as a bar."""

    SCREEN_ANGLE = {1: -90, 2: 0, 3: 90, 4: 180}  # vbus -> screen angle in degrees; front = up
    BAR_AREA_W = 90

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(420, 420)
        self.max_range = 10.0
        self.obstacle = np.full(5, np.nan)
        self.ultra = np.full(5, np.nan)
        self.att = None
        self.vel = None

    def show_state(self, state: TelemetryState) -> None:
        self.obstacle = state.obstacle_m
        self.ultra = state.ultrasonic_m
        self.att = state.attitude_deg
        self.vel = state.velocity.v if state.velocity is not None else None
        self.update()

    def set_max_range(self, meters: float) -> None:
        self.max_range = meters
        self.update()

    # -- drawing -------------------------------------------------------------
    def paintEvent(self, e):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.fillRect(self.rect(), QtGui.QColor(SURFACE))
        w, h = self.width(), self.height()
        cx, cy = (w - self.BAR_AREA_W) / 2, h / 2
        radius = max(50.0, min(w - self.BAR_AREA_W, h) / 2 - 36)
        scale = radius / self.max_range
        self._draw_rings(p, cx, cy, scale)
        for vbus, angle in self.SCREEN_ANGLE.items():
            self._draw_direction(p, vbus, angle, cx, cy, radius, scale)
        self._draw_drone(p, cx, cy)
        self._draw_height_bar(p, w - self.BAR_AREA_W + 20, 40, h - 40)
        self._draw_info(p, w, h)
        p.end()

    @staticmethod
    def _set_font(p: QtGui.QPainter, size: int, bold: bool = False) -> None:
        font = p.font()
        font.setPointSize(size)
        font.setBold(bold)
        p.setFont(font)

    def _draw_rings(self, p, cx, cy, scale):
        step = 1 if self.max_range <= 5 else 2 if self.max_range <= 12 else 5
        self._set_font(p, 8)
        r = step
        while r <= self.max_range + 1e-6:
            p.setPen(QtGui.QPen(QtGui.QColor(BORDER), 1))
            p.drawEllipse(QtCore.QPointF(cx, cy), r * scale, r * scale)
            p.setPen(QtGui.QColor(TEXT_2))
            p.drawText(QtCore.QPointF(cx + 3, cy - r * scale - 2), f"{r:g} m")
            r += step

    def _draw_direction(self, p, vbus, angle, cx, cy, radius, scale):
        d, u = float(self.obstacle[vbus]), float(self.ultra[vbus])
        color = QtGui.QColor(DIR_COLOR[vbus])
        if np.isfinite(d) and d > 0:  # filled sector = fused obstacle distance
            rr = min(d, self.max_range) * scale
            fill = QtGui.QColor(color)
            fill.setAlpha(70)
            p.setBrush(fill)
            p.setPen(QtGui.QPen(color, 2))
            p.drawPie(QtCore.QRectF(cx - rr, cy - rr, 2 * rr, 2 * rr), int((-angle - 30) * 16), int(60 * 16))
        if np.isfinite(u) and u > 0:  # dashed arc = ultrasonic
            ru = min(u, self.max_range) * scale
            p.setPen(QtGui.QPen(QtGui.QColor(TEXT), 2, QtCore.Qt.DashLine))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawArc(QtCore.QRectF(cx - ru, cy - ru, 2 * ru, 2 * ru), int((-angle - 20) * 16), int(40 * 16))
        near = np.isfinite(d) and d < NEAR_WARNING_M
        name = tr(DIR_SHORT[vbus])
        lines = [f"{name}  {d:.2f} m" if np.isfinite(d) else f"{name}  –"]
        if np.isfinite(u):
            lines.append(tr("US {value:.2f} m", value=u))
        if near:
            lines.insert(0, tr("⚠ CLOSE"))
        a = math.radians(angle)
        lx, ly = cx + math.cos(a) * (radius + 18), cy + math.sin(a) * (radius + 18)
        self._set_font(p, 9, bold=near)
        p.setPen(QtGui.QColor(STATUS_CRIT if near else TEXT))
        p.drawText(QtCore.QRectF(lx - 70, ly - 22, 140, 44), QtCore.Qt.AlignCenter, "\n".join(lines))

    @staticmethod
    def _draw_drone(p, cx, cy):
        p.setPen(QtGui.QPen(QtGui.QColor(TEXT), 2))
        p.setBrush(QtGui.QColor(SURFACE_2))
        arm = 12
        for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            p.drawLine(QtCore.QPointF(cx, cy), QtCore.QPointF(cx + dx * arm, cy + dy * arm))
            p.drawEllipse(QtCore.QPointF(cx + dx * arm, cy + dy * arm), 5, 5)
        p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(cx, cy - 26), QtCore.QPointF(cx - 6, cy - 16), QtCore.QPointF(cx + 6, cy - 16)]))

    def _draw_height_bar(self, p, x, top, bottom):
        bar_w = 26
        p.setPen(QtGui.QPen(QtGui.QColor(BORDER), 1))
        p.setBrush(QtCore.Qt.NoBrush)
        p.drawRect(QtCore.QRectF(x, top, bar_w, bottom - top))
        self._set_font(p, 9)
        p.setPen(QtGui.QColor(TEXT))
        p.drawText(QtCore.QRectF(x - 30, 8, 90, 28), QtCore.Qt.AlignCenter, tr(DIR_SHORT[0]))
        obstacle, ultra = float(self.obstacle[0]), float(self.ultra[0])
        for value, color, width, alpha in ((obstacle, DIR_COLOR[0], bar_w, 110), (ultra, TEXT, 10, 255)):
            if np.isfinite(value) and value > 0:
                c = QtGui.QColor(color)
                c.setAlpha(alpha)
                height = min(value, self.max_range) / self.max_range * (bottom - top)
                p.fillRect(QtCore.QRectF(x + (bar_w - width) / 2, top, width, height), c)
        lines = [f"{obstacle:.2f} m" if np.isfinite(obstacle) else "–"]
        if np.isfinite(ultra):
            lines.append(tr("US {value:.2f}", value=ultra))
        p.drawText(QtCore.QRectF(x - 32, bottom + 2, 90, 36), QtCore.Qt.AlignHCenter | QtCore.Qt.AlignTop, "\n".join(lines))

    def _draw_info(self, p, w, h):
        lines = []
        if self.att is not None:
            lines.append("roll {:6.1f}°  pitch {:6.1f}°  yaw {:6.1f}°".format(*self.att))
        if self.vel is not None:
            lines.append("v = ({:5.2f}, {:5.2f}, {:5.2f}) m/s".format(*self.vel))
        lines.append(tr("Filled sector = fused obstacle distance · dashed arc = ultrasonic"))
        self._set_font(p, 9)
        p.setPen(QtGui.QColor(TEXT_2))
        p.drawText(QtCore.QRectF(8, h - 58, w - self.BAR_AREA_W, 54), QtCore.Qt.AlignLeft | QtCore.Qt.AlignBottom, "\n".join(lines))
