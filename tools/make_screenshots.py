r"""Takes the README screenshots from the simulator (no hardware, nothing from the real world).

    .venv\Scripts\python tools\make_screenshots.py              # English, into docs/images/
    .venv\Scripts\python tools\make_screenshots.py --lang sv    # Swedish UI (file names get a _sv suffix)

The window is shown while the script runs; do not cover it, since some
platforms only render visible windows.
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # so the guidance package is found

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from guidance import i18n  # noqa: E402

OUT_DIR = ROOT / "docs" / "images"
WINDOW_SIZE = (1500, 900)
SAVE_WIDTH = 1200  # keeps the PNGs small enough for a repository
STREAMS = {(kind, vbus) for kind in ("grey_left", "depth") for vbus in (1, 2)} | {("disparity", 2)}


def main(argv) -> int:
    lang = argv[argv.index("--lang") + 1] if "--lang" in argv else "en"
    suffix = "" if lang == "en" else f"_{lang}"
    app = QtWidgets.QApplication([])
    i18n.set_language(lang)

    from guidance.gui import main_window as mw  # imported after the language is set
    from guidance.gui.theme import apply_theme

    apply_theme(app)
    tmp = Path(tempfile.mkdtemp())
    mw.RECORDINGS_DIR = tmp / "recordings"  # never touch the user's folders
    mw.CAPTURES_DIR = tmp / "captures"

    window = mw.MainWindow()
    window.resize(*WINDOW_SIZE)
    window.show()
    window.panel.subscription.select_streams(STREAMS)
    window.panel.subscription.freq.setCurrentIndex(1)  # 10 Hz
    window.panel.view.plot_window.setValue(10)  # so ~10 s of simulated data fills the plots
    window.source_choice.setCurrentIndex(mw.SOURCE_SIMULATOR)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    def save(name):
        image = window.grab().toImage().scaledToWidth(SAVE_WIDTH, QtCore.Qt.SmoothTransformation)
        path = OUT_DIR / f"{name}{suffix}.png"
        image.convertToFormat(QtGui.QImage.Format_RGB888).save(str(path), "PNG", 9)
        print(f"{path.relative_to(ROOT)}  ({path.stat().st_size // 1024} KiB)")

    def show_tab(widget):
        return lambda: window.tabs.setCurrentWidget(widget)

    def frame_cloud():
        if window.cloud.view is not None:
            window.cloud.view.setCameraPosition(distance=16, elevation=30, azimuth=-120)

    def select_raw_row():
        window.raw.table.selectRow(0)

    steps = [
        (300, window.connect_source),
        (9000, lambda: save("images")),  # ~10 s of data so the plots below are filled
        (100, show_tab(window.overview)),
        (1200, lambda: save("overview")),
        (100, show_tab(window.plots)),
        (1500, lambda: save("plots")),
        (100, show_tab(window.cloud)),
        (300, frame_cloud),
        (1500, lambda: save("cloud")),
        (100, show_tab(window.raw)),
        (800, select_raw_row),
        (800, lambda: save("raw_data")),
        (100, window.close),
        (1500, app.quit),
    ]
    t = 0
    for delay, action in steps:
        t += delay
        QtCore.QTimer.singleShot(t, action)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
