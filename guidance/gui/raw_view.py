"""The raw data tab: statistics per event type, decoded fields and a hex dump of the C structs."""
from __future__ import annotations

import ctypes as C
import time

from PySide6 import QtCore, QtWidgets

from .. import sdk
from ..events import KIND_NAMES, STREAM_KINDS
from ..i18n import N_, tr
from ..telemetry import EventStats
from .theme import mono_font

STRUCT_FOR_KIND = {
    "image": sdk.ImageData,
    "imu": sdk.ImuData,
    "ultrasonic": sdk.UltrasonicData,
    "velocity": sdk.VelocityData,
    "obstacle": sdk.ObstacleDistanceData,
    "motion": sdk.MotionData,
}


def hexdump(data: bytes, width: int = 16) -> str:
    lines = []
    for i in range(0, len(data), width):
        chunk = data[i : i + width]
        hx = " ".join(f"{x:02x}" for x in chunk)
        asc = "".join(chr(x) if 32 <= x < 127 else "." for x in chunk)
        lines.append(f"{i:04x}  {hx:<{width * 3}} {asc}")
    return "\n".join(lines)


def struct_fields(kind: str, raw: bytes) -> str:
    """Decodes raw bytes with the matching ctypes struct, one field per line."""
    cls = STRUCT_FOR_KIND.get(kind)
    if cls is None or not raw:
        return tr("(unknown struct)")
    s = cls.from_buffer_copy(raw[: C.sizeof(cls)].ljust(C.sizeof(cls), b"\0"))
    lines = []
    for name, _ in cls._fields_:
        v = getattr(s, name)
        if hasattr(v, "__len__"):
            v = ["0x%x" % x if x else "NULL" for x in v] if kind == "image" else [round(x, 4) if isinstance(x, float) else x for x in v]
        elif isinstance(v, float):
            v = round(v, 5)
        lines.append(f"{name:28s} = {v}")
    return "\n".join(lines)


def _payload_bytes(ev) -> int:
    if ev.kind == "image":
        return sum(a.nbytes for k in STREAM_KINDS for a in getattr(ev, k).values())
    return len(ev.raw)


class RawPanel(QtWidgets.QWidget):
    COLUMNS = [N_("Type"), N_("Count"), "Hz", "frame_index", "time_stamp [ms]", N_("Bytes"), N_("Latest values")]

    def __init__(self, stats: EventStats, parent=None):
        super().__init__(parent)
        self.stats = stats
        self.rows: dict[str, int] = {}  # kind -> table row
        lay = QtWidgets.QVBoxLayout(self)
        self.table = QtWidgets.QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels([tr(c) for c in self.COLUMNS])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(22)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setMaximumHeight(240)
        self.table.itemSelectionChanged.connect(self._show_selected)
        lay.addWidget(self.table)
        self.fields = self._text_box()
        self.hex = self._text_box()
        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        for widget, title in ((self.fields, tr("Decoded fields (selected row)")), (self.hex, tr("Hex dump of raw C struct (selected row)"))):
            box = QtWidgets.QGroupBox(title)
            QtWidgets.QVBoxLayout(box).addWidget(widget)
            split.addWidget(box)
        lay.addWidget(split, 1)

    @staticmethod
    def _text_box() -> QtWidgets.QPlainTextEdit:
        box = QtWidgets.QPlainTextEdit()
        box.setReadOnly(True)
        box.setFont(mono_font())
        return box

    def refresh(self, summaries: dict[str, str]) -> None:
        now = time.time()
        for kind, st in self.stats.kinds.items():
            row = self.rows.get(kind)
            if row is None:
                row = self.rows[kind] = self.table.rowCount()
                self.table.insertRow(row)
                for c in range(len(self.COLUMNS)):
                    self.table.setItem(row, c, QtWidgets.QTableWidgetItem(""))
            ev = st.last
            values = [
                tr(KIND_NAMES[kind]) if kind in KIND_NAMES else kind,
                str(st.count),
                f"{self.stats.current_rate(kind, now):5.1f}",
                str(ev.frame_index),
                str(ev.time_stamp),
                f"{_payload_bytes(ev):,}".replace(",", " "),
                summaries.get(kind, ""),
            ]
            for c, text in enumerate(values):
                self.table.item(row, c).setText(text)
        self._show_selected()

    def _show_selected(self) -> None:
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            return
        kind = next((k for k, r in self.rows.items() if r == selected[0].row()), None)
        if kind is None:
            return
        ev = self.stats.kinds[kind].last
        self.fields.setPlainText(struct_fields(kind, ev.raw))
        self.hex.setPlainText(tr("{count} bytes", count=len(ev.raw)) + "\n\n" + hexdump(ev.raw))

    def reset(self) -> None:
        self.rows.clear()
        self.table.setRowCount(0)
        self.fields.clear()
        self.hex.clear()
