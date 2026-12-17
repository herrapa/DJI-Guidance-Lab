"""Regression tests for the code review findings (no hardware)."""
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from guidance import sdk  # noqa: E402
from guidance.events import ImageFrame  # noqa: E402
from guidance.recording import Recorder  # noqa: E402
from guidance.sources.playback import PlaybackClock, PlaybackSource  # noqa: E402
from guidance.telemetry import TelemetryState  # noqa: E402


class PlaybackClockTest(unittest.TestCase):
    def test_constant_speed(self):
        clock = PlaybackClock()
        self.assertEqual(clock.delay(100.0, 1.0, now=0.0), 0.0)
        self.assertAlmostEqual(clock.delay(102.0, 1.0, now=0.5), 1.5)
        self.assertAlmostEqual(clock.delay(102.0, 1.0, now=2.0), 0.0)

    def test_slowing_down_only_affects_the_rest(self):
        """Regression: 1x -> 0.25x after 40 s used to compute a 120 s delay and stall playback."""
        clock = PlaybackClock()
        clock.delay(0.0, 1.0, now=0.0)
        # 40 s in, switch to quarter speed: the next event, 0.1 s later in the recording, is due in 0.4 s
        self.assertAlmostEqual(clock.delay(40.1, 0.25, now=40.0), 0.4)

    def test_speeding_up_only_affects_the_rest(self):
        """Regression: 1x -> 4x after 40 s used to play the rest with no pacing at all."""
        clock = PlaybackClock()
        clock.delay(0.0, 1.0, now=0.0)
        self.assertAlmostEqual(clock.delay(41.0, 4.0, now=40.0), 0.25)

    def test_reset_plays_next_event_immediately(self):
        clock = PlaybackClock()
        clock.delay(0.0, 1.0, now=0.0)
        clock.reset()
        self.assertEqual(clock.delay(50.0, 1.0, now=1.0), 0.0)


class SourceStoppedTest(unittest.TestCase):
    def test_playback_reports_when_its_thread_fails(self):
        """Regression: a failing playback thread used to die silently."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.grec"
            rec = Recorder(path, {})
            rec.write(ImageFrame(kind="image", t_host=1.0))
            rec.close()
            stopped = threading.Event()
            messages = []
            source = PlaybackSource(lambda ev: None, lambda msg: None, str(path))
            source.on_stopped = lambda msg: (messages.append(msg), stopped.set())
            source.open()
            path.write_bytes(b"not a recording")  # the file changes under the running playback
            source.apply(None)
            self.assertTrue(stopped.wait(5), "on_stopped was not called")
            source.close()
        self.assertIn("ValueError", messages[0])


class Libusb0SearchTest(unittest.TestCase):
    def test_vendor_folder_is_not_reported(self):
        """Regression: vendor/libusb0.dll was reported as found but the SDK never loads it from there."""
        self.assertNotIn(sdk.VENDOR_DIR.resolve(), [p.resolve() for p in sdk.libusb0_search_path()])


class SnapshotRangeTest(unittest.TestCase):
    def test_point_cloud_keeps_points_beyond_the_display_range(self):
        """Regression: the PLY export dropped points beyond 1.5x the color range maximum."""
        from PySide6 import QtGui

        from guidance.gui.depth_view import DepthView, make_lut
        from guidance.gui.snapshot import save_snapshot

        self.app = QtGui.QGuiApplication.instance() or QtGui.QGuiApplication([])  # QImage needs an application
        frame = ImageFrame(kind="image", width=320, height=240)
        frame.depth[1] = np.full((240, 320), int(12.0 * 128), np.int16)  # a wall 12 m in front
        state = TelemetryState()
        state.update(frame)
        view = DepthView(0.5, 3.0, make_lut("turbo"))  # display range ends at 3 m
        with tempfile.TemporaryDirectory() as tmp:
            save_snapshot(Path(tmp), state, {}, view)
            ply = (Path(tmp) / "point_cloud_body_frame.ply").read_text().splitlines()
        vertices = int(next(line for line in ply if line.startswith("element vertex")).split()[-1])
        self.assertEqual(vertices, 320 * 240)


if __name__ == "__main__":
    unittest.main()
