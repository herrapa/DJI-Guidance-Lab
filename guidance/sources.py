"""Datakällor: riktig Guidance via SDK, simulator och uppspelning av inspelning."""
from __future__ import annotations

import ctypes as C
import math
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Callable

import numpy as np

from . import geometry, sdk
from .events import DIR_NAMES, Event, ImageFrame, parse_image_pointer, parse_struct
from .recording import read_recording

FREQ_HZ = {sdk.FREQ_5HZ: 5, sdk.FREQ_10HZ: 10, sdk.FREQ_20HZ: 20}
DEVICE_TYPES = {0: "Guidance", 1: "Guidance Lite"}


@dataclass
class SubscriptionConfig:
    grey_left: list = field(default_factory=lambda: [1])
    grey_right: list = field(default_factory=list)
    depth: list = field(default_factory=lambda: [1])
    disparity: list = field(default_factory=list)
    imu: bool = True
    ultrasonic: bool = True
    velocity: bool = True
    obstacle: bool = True
    motion: bool = True
    freq: int = sdk.FREQ_10HZ
    use_device_config: bool = False

    def to_dict(self):
        return asdict(self)


Sink = Callable[[Event], None]
Log = Callable[[str], None]


class Source:
    name = "källa"

    def __init__(self, sink: Sink, log: Log):
        self.sink = sink
        self.log = log

    def open(self) -> dict:
        raise NotImplementedError

    def apply(self, cfg: SubscriptionConfig) -> list[str]:
        return []

    def set_exposure(self, vbus, auto, brightness, exposure_ms, step) -> str:
        return "Exponering stöds inte av denna källa"

    def reset_exposure(self, vbus) -> str:
        return "Exponering stöds inte av denna källa"

    def extra_info(self) -> dict:
        return {}

    def close(self):
        pass


# =============================================================================
# Riktig hårdvara
# =============================================================================


class SdkSource(Source):
    name = "Guidance (USB)"

    def __init__(self, sink, log):
        super().__init__(sink, log)
        self.sdk: sdk.GuidanceSDK | None = None
        self.width, self.height = 320, 240
        self.started = False
        self.inited = False
        self.unknown_events = 0

    def open(self) -> dict:
        lib = sdk.find_libusb0()
        if lib:
            self.log(f"libusb0.dll hittad: {lib}")
        else:
            self.log("VARNING: libusb0.dll hittades inte. Installera libusb-win32-drivrutinen för Guidance (se README).")
        self.sdk = sdk.GuidanceSDK()
        self.log("DJI_guidance.dll laddad. Väntar på att Guidance ska bli redo (upp till ~20 s)...")
        self.sdk.reset_config()
        try:
            self.sdk.init_transfer()
        except Exception:
            self.sdk.release_transfer()  # som DJI:s exempel gör vid fel
            raise
        self.inited = True
        self.log("init_transfer OK")
        online = self.sdk.get_online_status()
        cali = self.sdk.get_stereo_cali()
        dt = self.sdk.get_device_type()
        self.width, self.height = self.sdk.get_image_size()
        self.sdk.set_event_handler(self._callback)
        return {
            "source": self.name,
            "device_type": DEVICE_TYPES.get(dt, f"okänd ({dt})"),
            "width": self.width,
            "height": self.height,
            "online": online,
            "cali": cali,
        }

    def _callback(self, etype: int, dlen: int, ptr: int) -> int:
        try:
            if not ptr:
                return 0
            if etype == sdk.E_IMAGE:
                ev = parse_image_pointer(ptr, dlen, self.width, self.height)
            elif etype in sdk.EVENT_STRUCTS:
                n = C.sizeof(sdk.EVENT_STRUCTS[etype])
                if 0 < dlen <= 65536:
                    n = max(n, dlen)
                ev = parse_struct(etype, C.string_at(ptr, n))
            else:
                n = dlen if 0 < dlen <= 65536 else 64
                ev = Event(kind=f"okänd_{etype}", t_host=time.time(), raw=C.string_at(ptr, n))
                self.unknown_events += 1
            if ev is not None:
                self.sink(ev)
        except Exception as e:  # får aldrig kasta tillbaka in i C
            self.log(f"Fel i callback: {e!r}")
        return 0

    def apply(self, cfg: SubscriptionConfig) -> list[str]:
        s = self.sdk
        warnings = []
        if self.started:
            s.stop_transfer()
            time.sleep(0.3)
            self.started = False
        s.reset_config()
        if cfg.use_device_config:
            warnings.append("Använder konfigurationen som är sparad i enheten (Guidance Assistant).")
        else:
            for vbus in cfg.grey_left:
                rc = s.select_greyscale_image(vbus, True)
                if rc:
                    warnings.append(f"Vänster gråskala {DIR_NAMES[vbus]}: {sdk.err_text(rc)}")
            for vbus in cfg.grey_right:
                rc = s.select_greyscale_image(vbus, False)
                if rc:
                    warnings.append(f"Höger gråskala {DIR_NAMES[vbus]}: {sdk.err_text(rc)}")
            for vbus in cfg.depth:
                rc = s.select_depth_image(vbus)
                if rc:
                    warnings.append(f"Djup {DIR_NAMES[vbus]}: {sdk.err_text(rc)}")
            for vbus in cfg.disparity:
                rc = s.select_disparity_image(vbus)
                if rc:
                    warnings.append(f"Disparitet {DIR_NAMES[vbus]}: {sdk.err_text(rc)}")
            if cfg.imu:
                s.select_imu()
            if cfg.ultrasonic:
                s.select_ultrasonic()
            if cfg.velocity:
                s.select_velocity()
            if cfg.obstacle:
                s.select_obstacle_distance()
            if cfg.motion:
                s.select_motion()
            rc = s.set_image_frequency(cfg.freq)
            if rc:
                warnings.append(f"Bildfrekvens: {sdk.err_text(rc)}")
        self.width, self.height = s.get_image_size()
        s.start_transfer()
        self.started = True
        return warnings

    def set_exposure(self, vbus, auto, brightness, exposure_ms, step) -> str:
        rc = self.sdk.set_exposure(vbus, auto, brightness, exposure_ms, step)
        return f"set_exposure_param({DIR_NAMES[vbus]}): {sdk.err_text(rc)}"

    def reset_exposure(self, vbus) -> str:
        rc = self.sdk.reset_exposure(vbus)
        return f"Återställ exponering ({DIR_NAMES[vbus]}): {sdk.err_text(rc)}"

    def extra_info(self) -> dict:
        return self.sdk.extra_info() if self.sdk else {}

    def close(self):
        if not self.sdk:
            return
        if self.started:
            self.sdk.stop_transfer()
            time.sleep(1.0)  # som i DJI:s exempel: invänta ack från enheten
            self.started = False
        if self.inited:
            self.sdk.release_transfer()
            self.inited = False


# =============================================================================
# Simulator
# =============================================================================


class _Scene:
    """Ett enkelt rum med en pelare och en klot som cirklar runt drönaren."""

    ROOM_MIN = np.array([-7.0, -5.0, -2.5], np.float32)
    ROOM_MAX = np.array([8.0, 6.0, 1.4], np.float32)  # golv 1.4 m under
    PILLAR = (2.6, -1.8, 0.35)

    def cast(self, o: np.ndarray, d: np.ndarray, t_now: float):
        """o: (3,), d: (N,3) i kroppsram. Returnerar (t, material, träffpunkt)."""
        with np.errstate(divide="ignore", invalid="ignore"):
            tb = np.where(d > 0, (self.ROOM_MAX - o) / d, np.where(d < 0, (self.ROOM_MIN - o) / d, np.inf))
        axis = np.argmin(tb, axis=1)
        t = tb[np.arange(len(d)), axis]
        mat = axis.astype(np.int8)  # 0: vägg x, 1: vägg y, 2: golv/tak
        # pelare (vertikal cylinder)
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
        # klot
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
    name = "Simulator"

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
        self.log("Simulator startad – syntetiskt rum med pelare och ett cirklande klot.")
        return {"source": self.name, "device_type": "Simulerad Guidance", "width": self.width, "height": self.height, "online": [1] * 5, "cali": self.cali}

    def apply(self, cfg):
        self.cfg = cfg
        if not self._thread:
            self._thread = threading.Thread(target=self._run, daemon=True, name="sim")
            self._thread.start()
        return ["Simulatorn ignorerar enhetens sparade konfiguration."] if cfg.use_device_config else []

    def _render(self, vbus, t_now, right=False):
        d = self.rays[vbus]
        o = np.zeros(3, np.float32)
        if right:
            o = geometry.CAM_TO_BODY[vbus] @ np.array([self.cali[vbus][3], 0, 0], np.float32)
        t, mat, p = self.scene.cast(o, d, t_now)
        return t.reshape(self.height, self.width), mat, p, t

    def _run(self):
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
            # som den riktiga enheten: ingen matchning i vänsterkanten, hål och utliggare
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
        return "Simulator: exponering ignoreras"

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)


# =============================================================================
# Uppspelning
# =============================================================================


class PlaybackSource(Source):
    name = "Uppspelning"

    def __init__(self, sink, log, path, speed=1.0, loop=True):
        super().__init__(sink, log)
        self.path = path
        self.speed = speed
        self.loop = loop
        self.paused = False
        self._stop = threading.Event()
        self._thread = None
        self.info = {}

    def open(self) -> dict:
        info, gen = read_recording(self.path)
        gen.close()
        self.info = dict(info)
        self.info["source"] = f"Uppspelning: {self.path}"
        self.log(f"Öppnade inspelning {self.path}")
        return self.info

    def apply(self, cfg):
        if not self._thread:
            self._thread = threading.Thread(target=self._run, daemon=True, name="playback")
            self._thread.start()
        return ["Uppspelning visar det som spelades in; prenumerationsvalen påverkar inte."]

    def _run(self):
        while not self._stop.is_set():
            _, gen = read_recording(self.path)
            t_rec0 = t_wall0 = None
            n = 0
            for ev in gen:
                if self._stop.is_set():
                    gen.close()
                    return
                while self.paused and not self._stop.is_set():
                    time.sleep(0.05)
                    t_rec0 = None
                if t_rec0 is None:
                    t_rec0, t_wall0 = ev.t_host, time.time()
                delay = (ev.t_host - t_rec0) / max(self.speed, 0.01) - (time.time() - t_wall0)
                if delay > 0:
                    self._stop.wait(min(delay, 2.0))
                ev.t_host = time.time()
                self.sink(ev)
                n += 1
            self.log(f"Uppspelning: slut på filen ({n} poster)" + (", börjar om" if self.loop else ""))
            if not self.loop or n == 0:
                return

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
