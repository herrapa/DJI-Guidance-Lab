"""Tester för kärnan (ingen Qt, ingen hårdvara).

    .venv\\Scripts\\python -m unittest discover -s tests -v
"""
import ctypes as C
import sys
import tempfile
import time
import unittest
import warnings
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from guidance import geometry, sdk  # noqa: E402
from guidance.events import ImageFrame, depth_m, disparity_px, parse_struct  # noqa: E402
from guidance.filters import DepthFilter, box_sum, median3, remove_speckles  # noqa: E402
from guidance.recording import Recorder, read_recording  # noqa: E402
from guidance.sources import SimSource, SubscriptionConfig  # noqa: E402
from guidance.telemetry import EventStats, TelemetryState  # noqa: E402


class ParseStructTest(unittest.TestCase):
    def test_units_are_converted(self):
        us = parse_struct(sdk.E_ULTRASONIC, bytes(sdk.UltrasonicData(7, 100, (C.c_short * 5)(1500, -1, 0, 0, 0), (C.c_ushort * 5)(1, 0, 0, 0, 0))))
        self.assertAlmostEqual(us.dist_m[0], 1.5)
        self.assertTrue(np.isnan(us.dist_m[1]))  # -1 = ogiltig
        self.assertEqual((us.frame_index, us.time_stamp), (7, 100))
        vel = parse_struct(sdk.E_VELOCITY, bytes(sdk.VelocityData(0, 0, 250, -500, 0)))
        np.testing.assert_allclose(vel.v, [0.25, -0.5, 0.0])
        obs = parse_struct(sdk.E_OBSTACLE_DISTANCE, bytes(sdk.ObstacleDistanceData(0, 0, (C.c_ushort * 5)(120, 0, 0, 0, 0))))
        self.assertAlmostEqual(obs.dist_m[0], 1.2)

    def test_short_buffer_is_padded(self):
        imu = parse_struct(sdk.E_IMU, b"\x01\x00\x00\x00")
        self.assertEqual(imu.frame_index, 1)

    def test_fixed_point_images(self):
        raw = np.array([[0, 128, 256]], np.int16)
        d = depth_m(raw)
        self.assertTrue(np.isnan(d[0, 0]))
        np.testing.assert_allclose(d[0, 1:], [1.0, 2.0])
        np.testing.assert_allclose(disparity_px(np.array([[32]], np.int16)), [[2.0]])


class GeometryTest(unittest.TestCase):
    def test_disparity_depth_roundtrip(self):
        cali = (160.0, 120.0, 240.0, 0.15)
        z = geometry.disparity_to_depth(np.array([36.0, 3.6]), cali)
        np.testing.assert_allclose(z, [1.0, 10.0], rtol=1e-6)
        np.testing.assert_allclose(geometry.depth_to_disparity(z, cali), [36.0, 3.6], rtol=1e-6)

    def test_missing_calibration_uses_defaults(self):
        self.assertEqual(geometry.cali_for([(0, 0, 0, 0)], 0), geometry.DEFAULT_CALI)
        self.assertEqual(geometry.cali_for(None, 3), geometry.DEFAULT_CALI)

    def test_front_wall_lands_in_front_of_body(self):
        depth = np.full((240, 320), 2.0, np.float32)
        pts, _ = geometry.depth_to_points(depth, None, vbus=1, step=8)
        np.testing.assert_allclose(pts[:, 0], 2.0, rtol=1e-6)  # fram = +x i kroppsramen


class FilterTest(unittest.TestCase):
    def test_box_sum_matches_brute_force(self):
        a = np.arange(20, dtype=np.float32).reshape(4, 5)
        ref = np.array([[a[max(0, y - 1) : y + 2, max(0, x - 1) : x + 2].sum() for x in range(5)] for y in range(4)])
        np.testing.assert_allclose(box_sum(a, 1), ref)

    def test_median3_matches_nanmedian(self):
        rng = np.random.default_rng(0)
        d = rng.uniform(0.5, 10, (40, 50)).astype(np.float32)
        d[rng.random(d.shape) < 0.4] = np.nan
        p = np.pad(d, 1, constant_values=np.nan)
        stack = np.stack([p[y : y + 40, x : x + 50] for y in range(3) for x in range(3)])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            ref = np.nanmedian(stack, 0)
        np.testing.assert_allclose(median3(d, fill_min=1), ref, equal_nan=True)

    def test_speckles_are_removed(self):
        d = np.full((60, 80), 3.0, np.float32)
        d[30, 40] = 12.0  # utliggare
        self.assertTrue(np.isnan(remove_speckles(d)[30, 40]))
        self.assertEqual(remove_speckles(d)[10, 10], 3.0)

    def test_cache_follows_frame_object_not_frame_index(self):
        """Regression: enheten skickar frame_index 0 i varje bild, så cachen får inte nyckla på det."""
        f = DepthFilter()
        empty = np.full((20, 20), np.nan, np.float32)
        full = np.full((20, 20), 3.0, np.float32)
        first, second = ImageFrame(frame_index=0), ImageFrame(frame_index=0)
        f(("depth", 2), first, empty)
        self.assertGreater(np.isfinite(f(("depth", 2), second, full)).mean(), 0.5)


class RecordingTest(unittest.TestCase):
    def test_roundtrip(self):
        frame = ImageFrame(kind="image", frame_index=3, time_stamp=50, t_host=10.0, width=320, height=240)
        frame.grey_left[1] = np.random.default_rng(1).integers(0, 255, (240, 320), dtype=np.uint8)
        frame.depth[1] = np.full((240, 320), 256, np.int16)
        imu = parse_struct(sdk.E_IMU, bytes(sdk.ImuData(3, 50, 0.0, 0.0, -9.8, (C.c_float * 4)(1, 0, 0, 0))), t_host=10.01)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.grec"
            rec = Recorder(path, {"source": "test"})
            rec.write(frame)
            rec.write(imu)
            rec.close()
            info, gen = read_recording(path)
            events = list(gen)
        self.assertEqual(info["source"], "test")
        self.assertEqual([e.kind for e in events], ["image", "imu"])
        np.testing.assert_array_equal(events[0].grey_left[1], frame.grey_left[1])
        np.testing.assert_array_equal(events[0].depth[1], frame.depth[1])
        self.assertAlmostEqual(events[1].acc[2], -9.8, places=5)


class TelemetryTest(unittest.TestCase):
    def test_unreliable_ultrasonic_is_hidden(self):
        state = TelemetryState()
        state.update(parse_struct(sdk.E_ULTRASONIC, bytes(sdk.UltrasonicData(0, 0, (C.c_short * 5)(1000, 2000, 0, 0, 0), (C.c_ushort * 5)(1, 0, 0, 0, 0)))))
        self.assertAlmostEqual(state.ultrasonic_m[0], 1.0)
        self.assertTrue(np.isnan(state.ultrasonic_m[1]))
        self.assertIn("ultrasonic", state.summaries())

    def test_rate_estimate(self):
        stats = EventStats()
        for i in range(20):
            stats.note(parse_struct(sdk.E_VELOCITY, bytes(sdk.VelocityData()), t_host=100.0 + i * 0.05))
        self.assertAlmostEqual(stats.current_rate("velocity", now=101.0), 20.0, places=3)
        self.assertEqual(stats.current_rate("velocity", now=200.0), 0.0)


class SimulatorTest(unittest.TestCase):
    def test_produces_all_streams(self):
        got = {}
        sim = SimSource(lambda ev: got.setdefault(ev.kind, ev), lambda msg: None)
        sim.open()
        sim.apply(SubscriptionConfig(grey_left=[1], grey_right=[1], depth=[1], disparity=[2], freq=sdk.FREQ_20HZ))
        deadline = time.time() + 5
        while len(got) < 6 and time.time() < deadline:
            time.sleep(0.05)
        sim.close()
        self.assertEqual(set(got), {"image", "imu", "ultrasonic", "velocity", "obstacle", "motion"})
        frame = got["image"]
        self.assertEqual([(k, v) for k, v, _ in frame.streams()], [("grey_left", 1), ("grey_right", 1), ("depth", 1), ("disparity", 2)])
        self.assertEqual(frame.depth_sources(), [("depth", 1), ("disparity", 2)])


if __name__ == "__main__":
    unittest.main()
