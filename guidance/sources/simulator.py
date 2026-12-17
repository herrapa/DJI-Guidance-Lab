"""Simulator: a synthetic room rendered by ray casting, with noise similar to the device's."""
from __future__ import annotations

import ctypes as C
import math
import threading
import time

import numpy as np

from .. import geometry, sdk
from ..events import ImageFrame, parse_struct
from ..i18n import N_, tr
from .base import FREQ_HZ, Source


class _Scene:
    """A simple room with a pillar and a ball circling the drone."""

    ROOM_MIN = np.array([-7.0, -5.0, -2.5], np.float32)
    ROOM_MAX = np.array([8.0, 6.0, 1.4], np.float32)  # golv 1.4 m under
    PILLAR = (2.6, -1.8, 0.35)

    def cast(self, o: np.ndarray, d: np.ndarray, t_now: float):
        """o: (3,), d: (N,3) in body frame. Returns (t, material, hit point)."""
        with np.errstate(divide="ignore", invalid="ignore"):
            tb = np.where(d > 0, (self.ROOM_MAX - o) / d, np.where(d < 0, (self.ROOM_MIN - o) / d, np.inf))
        axis = np.argmin(tb, axis=1)
        t = tb[np.arange(len(d)), axis]
        mat = axis.astype(np.int8)  # 0: wall x, 1: wall y, 2: floor/ceiling
        # pillar (vertical cylinder)
        px, py, pr = self.PILLAR
        dx, dy = d[:, 0], d[:, 1]
        ox, oy = o[0] - px, o[1] - py
        a = dx * dx + dy * dy
        b = 2 * (ox * dx + oy * dy)
        c = ox * ox + oy * oy - pr * pr
        disc = b * b - 4 * a * c
        with np.errstate(invalid="ignore", divide="ignore"):
            tc = (-b - np.sqrt(disc)) / (2 * a)
        hit = (disc > 0) & (tc > 0) & (tc < t)
        t = np.where(hit, tc, t)
        mat = np.where(hit, 3, mat)
        # ball
        ang = 0.35 * t_now
        cen = np.array([3.2 * math.cos(ang), 3.2 * math.sin(ang), 0.3 * math.sin(1.3 * t_now)], np.float32)
        r = 0.7
        oc = o - cen
        a = np.einsum("ij,ij->i", d, d)
        b = 2 * d @ oc
        c = oc @ oc - r * r
        disc = b * b - 4 * a * c
        with np.errstate(invalid="ignore"):
            ts = (-b - np.sqrt(disc)) / (2 * a)
        hit = (disc > 0) & (ts > 0) & (ts < t)
        t = np.where(hit, ts, t)
        mat = np.where(hit, 4, mat)
        p = o + d * t[:, None]
        return t, mat, p

    @staticmethod
    def shade(mat, p, t, rng):
        base = np.array([150, 120, 95, 200, 235], np.float32)[mat]
        chk = (np.floor(p[:, 0] * 2) + np.floor(p[:, 1] * 2) + np.floor(p[:, 2] * 2)) % 2
        tex = 0.78 + 0.22 * chk + 0.08 * np.sin(p[:, 0] * 9) * np.sin(p[:, 1] * 7 + p[:, 2] * 5)
        val = base * tex / (1 + 0.04 * t) + rng.normal(0, 3, len(t))
        return np.clip(val, 0, 255).astype(np.uint8)


class SimSource(Source):
    name = N_("Simulator")

    def __init__(self, sink, log):
        super().__init__(sink, log)
        self.width, self.height = 320, 240
        self.cali = [(160.0, 120.0, 240.0, 0.15)] * 5
        self.cfg = None
        self.scene = _Scene()
        self.rng = np.random.default_rng(1)
        self.rays = {v: (geometry.pixel_rays(self.width, self.height, self.cali[v]).reshape(-1, 3) @ geometry.CAM_TO_BODY[v].T) for v in range(5)}
        self._stop = threading.Event()
        self._thread = None
        self.frame = 0

    def open(self) -> dict:
        self.log(tr("Simulator started – synthetic room with a pillar and a circling ball."))
        return {"source": tr(self.name), "device_type": tr("Simulated Guidance"), "width": self.width, "height": self.height, "online": [1] * 5, "cali": self.cali}

    def apply(self, cfg):
        self.cfg = cfg
        if not self._thread:
            self._thread = threading.Thread(target=self._run, daemon=True, name="sim")
            self._thread.start()
        return [tr("The simulator ignores the configuration stored in the device.")] if cfg.use_device_config else []

    def _render(self, vbus, t_now, right=False):
        d = self.rays[vbus]
        o = np.zeros(3, np.float32)
        if right:
            o = geometry.CAM_TO_BODY[vbus] @ np.array([self.cali[vbus][3], 0, 0], np.float32)
        t, mat, p = self.scene.cast(o, d, t_now)
        return t.reshape(self.height, self.width), mat, p, t

    def _run(self):
        try:
            self._simulate()
        except Exception as e:
            self.report_stopped(e)

    def _simulate(self):
        t0 = time.time()
        next_img = next_tel = t0
        pos = np.zeros(3, np.float32)
        while not self._stop.is_set():
            now = time.time()
            ts = now - t0
            cfg = self.cfg
            img_period = 1.0 / FREQ_HZ.get(cfg.freq, 10)
            self.frame += 1
            if now >= next_tel:
                next_tel = now + 0.05
                self._emit_telemetry(cfg, ts, pos)
                pos += np.array([0.3 * math.sin(0.5 * ts), 0.2 * math.cos(0.3 * ts), 0.05 * math.sin(ts)], np.float32) * 0.05
            if now >= next_img:
                next_img = now + img_period
                self._emit_image(cfg, ts)
            time.sleep(0.005)

    def _emit_image(self, cfg, ts):
        fr = ImageFrame(kind="image", frame_index=self.frame, time_stamp=int(ts * 1000), t_host=time.time(), width=self.width, height=self.height)
        fr.raw = bytes(sdk.ImageData(self.frame, int(ts * 1000)))
        needed_left = set(cfg.grey_left) | set(cfg.depth) | set(cfg.disparity)
        for vbus in needed_left:
            z, mat, p, t = self._render(vbus, ts)
            if vbus in cfg.grey_left:
                fr.grey_left[vbus] = self.scene.shade(mat, p, t, self.rng).reshape(self.height, self.width)
            zz = z.copy()
            zz[(zz > 20) | (zz < 0.2)] = 0
            noise = self.rng.normal(0, 0.002, zz.shape) * zz * zz
            zn = np.where(zz > 0, zz + noise, 0)
            # like the real device: no matches along the left edge, holes and outliers
            zn[:, :64] = 0
            zn[self.rng.random(zn.shape) < 0.25] = 0
            spk = self.rng.random(zn.shape) < 0.04
            zn[spk] = self.rng.uniform(0.3, 15, int(spk.sum()))
            if vbus in cfg.depth:
                fr.depth[vbus] = np.clip(zn * 128, 0, 32767).astype(np.int16)
            if vbus in cfg.disparity:
                f, b = self.cali[vbus][2], self.cali[vbus][3]
                with np.errstate(divide="ignore"):
                    disp = np.where(zn > 0, f * b / zn, 0)
                fr.disparity[vbus] = np.clip(disp * 16, 0, 32767).astype(np.int16)
        for vbus in cfg.grey_right:
            z, mat, p, t = self._render(vbus, ts, right=True)
            fr.grey_right[vbus] = self.scene.shade(mat, p, t, self.rng).reshape(self.height, self.width)
        self.sink(fr)

    def _center_dist(self, vbus, ts):
        cu, cv = 160, 120
        rays = geometry.pixel_rays(self.width, self.height, self.cali[vbus])[cv - 20 : cv + 20 : 4, cu - 30 : cu + 30 : 4].reshape(-1, 3)
        d = rays @ geometry.CAM_TO_BODY[vbus].T
        t, _, _ = self.scene.cast(np.zeros(3, np.float32), d, ts)
        return float(np.min(t))

    def _emit_telemetry(self, cfg, ts, pos):
        fi, stamp = self.frame, int(ts * 1000)
        dists = [self._center_dist(v, ts) for v in range(5)] if (cfg.ultrasonic or cfg.obstacle) else [0] * 5
        if cfg.imu:
            yaw = math.radians(10 * math.sin(0.1 * ts))
            q = (math.cos(yaw / 2), 0.0, 0.0, math.sin(yaw / 2))
            acc = self.rng.normal(0, 0.05, 3) + np.array([0, 0, -9.81])
            s = sdk.ImuData(fi, stamp, *acc, (C.c_float * 4)(*q))
            self.sink(parse_struct(sdk.E_IMU, bytes(s)))
        if cfg.ultrasonic:
            us = [int(d * 1000) if d < 5.0 else -1 for d in dists]
            s = sdk.UltrasonicData(fi, stamp, (C.c_short * 5)(*us), (C.c_ushort * 5)(*[1 if u >= 0 else 0 for u in us]))
            self.sink(parse_struct(sdk.E_ULTRASONIC, bytes(s)))
        if cfg.velocity:
            v = [0.3 * math.sin(0.5 * ts), 0.2 * math.cos(0.3 * ts), 0.05 * math.sin(ts)]
            s = sdk.VelocityData(fi, stamp, *[int(x * 1000) for x in v])
            self.sink(parse_struct(sdk.E_VELOCITY, bytes(s)))
        if cfg.obstacle:
            s = sdk.ObstacleDistanceData(fi, stamp, (C.c_ushort * 5)(*[int(min(d, 20) * 100) for d in dists]))
            self.sink(parse_struct(sdk.E_OBSTACLE_DISTANCE, bytes(s)))
        if cfg.motion:
            m = sdk.MotionData()
            m.frame_index, m.time_stamp, m.corresponding_imu_index = fi, stamp, fi
            m.q0, m.attitude_status = 1.0, 1
            m.position_in_global_x, m.position_in_global_y, m.position_in_global_z = [float(x) for x in pos]
            m.position_status = 1
            m.velocity_in_global_x = 0.3 * math.sin(0.5 * ts)
            m.velocity_in_global_y = 0.2 * math.cos(0.3 * ts)
            m.velocity_status = 1
            self.sink(parse_struct(sdk.E_MOTION, bytes(m)))

    def set_exposure(self, vbus, auto, brightness, exposure_ms, step):
        return tr("Simulator: exposure ignored")

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
