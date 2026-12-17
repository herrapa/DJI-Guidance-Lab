"""Dark theme: colors, Qt palette, style sheet and pyqtgraph settings.

Import this module before any pyqtgraph views are created.
"""
from __future__ import annotations

import sys

import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

SURFACE = "#191919"
SURFACE_2 = "#222222"
BORDER = "#333333"
TEXT = "#efefef"
TEXT_2 = "#9c9c9c"
DISABLED = "#666666"

# Categorical series colors in fixed order (palette validated for a dark background)
SERIES = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]
DIR_COLOR = {1: SERIES[0], 2: SERIES[1], 3: SERIES[2], 4: SERIES[3], 0: SERIES[4]}  # per vbus
XYZ_COLOR = SERIES[:3]

STATUS_GOOD = "#0aac23"
STATUS_CRIT = "#eb6263"

MONO_FONT = ("Consolas", 9)

pg.setConfigOptions(imageAxisOrder="row-major", antialias=True, background=SURFACE, foreground=TEXT_2)


def muted_label(text: str, wrap: bool = True) -> QtWidgets.QLabel:
    """Small explanatory text in the secondary color."""
    label = QtWidgets.QLabel(text)
    label.setWordWrap(wrap)
    label.setStyleSheet(f"color:{TEXT_2}")
    return label


def mono_font() -> QtGui.QFont:
    return QtGui.QFont(*MONO_FONT)


def install_qt_message_filter() -> None:
    """Drops a harmless warning that would otherwise be printed in large numbers.

    pyqtgraph 0.13.7 (the last version for Python 3.9) connects
    QStyleHints.colorSchemeChanged with UniqueConnection to a plain Python
    function every time a view is created, which PySide6 >= 6.8 warns about.
    All other Qt messages are printed as usual.
    """
    noise = "QObject::connect(QStyleHints, QStyleHints): unique connections require"

    def handler(mode, context, message):
        if noise in message:
            return
        cat = getattr(context, "category", None) or ""
        sys.stderr.write(f"{cat + ': ' if cat and cat != 'default' else ''}{message}\n")

    QtCore.qInstallMessageHandler(handler)


def apply_theme(app: QtWidgets.QApplication) -> None:
    app.setStyle("Fusion")
    c = QtGui.QColor
    P = QtGui.QPalette
    pal = P()
    for role, color in (
        (P.Window, SURFACE_2),
        (P.WindowText, TEXT),
        (P.Base, SURFACE),
        (P.AlternateBase, SURFACE_2),
        (P.Text, TEXT),
        (P.Button, "#2b2b2b"),
        (P.ButtonText, TEXT),
        (P.Highlight, SERIES[0]),
        (P.HighlightedText, "#ffffff"),
        (P.ToolTipBase, SURFACE),
        (P.ToolTipText, TEXT),
        (P.PlaceholderText, TEXT_2),
    ):
        pal.setColor(role, c(color))
    for role in (P.ButtonText, P.Text, P.WindowText):
        pal.setColor(P.Disabled, role, c(DISABLED))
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


install_qt_message_filter()
