"""Events (data from Guidance) as Python objects, independent of the source."""
from __future__ import annotations

import ctypes as C
import math
import time
from dataclasses import dataclass, field

import numpy as np

from . import geometry, sdk
from .i18n import N_

# Keys are e_vbus_index values (the SDK uses them as indices into its arrays).
# DIR_KEY is for file names and data; DIR_NAMES/DIR_SHORT are UI text (translate with tr()).
DIR_KEY = {0: "down", 1: "front", 2: "right", 3: "rear", 4: "left"}
DIR_NAMES = {
    0: N_("Down (VBUS5)"),
    1: N_("Front (VBUS1)"),
    2: N_("Right (VBUS2)"),
    3: N_("Rear (VBUS3)"),
    4: N_("Left (VBUS4)"),
}
DIR_SHORT = {0: N_("Down"), 1: N_("Front"), 2: N_("Right"), 3: N_("Rear"), 4: N_("Left")}
DIR_ORDER = [1, 2, 3, 4, 0]  # display order

STREAM_KINDS = ["grey_left", "grey_right", "depth", "disparity"]
STREAM_NAMES = {"grey_left": N_("Left greyscale"), "grey_right": N_("Right greyscale"), "depth": N_("Depth"), "disparity": N_("Disparity")}

KIND_NAMES = {
    "image": N_("Images"),
    "imu": N_("IMU"),
    "ultrasonic": N_("Ultrasonic"),
    "velocity": N_("Velocity"),
    "obstacle": N_("Obstacle distance"),
    "motion": N_("Motion"),
}


@dataclass
class Event:
    kind: str = ""
    frame_index: int = 0
    time_stamp: int = 0  # ms, device clock
    t_host: float = 0.0  # time.time() when received
    raw: bytes = b""  # the C struct as delivered by the SDK


@dataclass
class ImageFrame(Event):
    width: int = 320
    height: int = 240
    # dict[vbus] -> array; grey = uint8 (H,W), depth/disparity = int16 (H,W) fixed point
    grey_left: dict = field(default_factory=dict)
    grey_right: dict = field(default_factory=dict)
    depth: dict = field(default_factory=dict)  # meter * 128
    disparity: dict = field(default_factory=dict)  # pixels * 16

    def streams(self):
        """(kind, vbus, array) for every image stream, in display order."""
        for vbus in DIR_ORDER:
            for kind in STREAM_KINDS:
                arr = getattr(self, kind).get(vbus)
                if arr is not None:
                    yield kind, vbus, arr

    def depth_sources(self):
        """(kind, vbus) pairs that yield depth: depth images, plus disparity where a direction has no depth image."""
        out = [("depth", v) for v in self.depth]
        out += [("disparity", v) for v in self.disparity if v not in self.depth]
        return out

    def depth_of(self, kind: str, vbus: int, cali_list) -> np.ndarray:
        """Depth in meters (NaN = invalid) for a depth or disparity stream."""
        if kind == "depth":
            return depth_m(self.depth[vbus])
        return geometry.disparity_to_depth(disparity_px(self.disparity[vbus]), geometry.cali_for(cali_list, vbus))


@dataclass
class Imu(Event):
    acc: np.ndarray = None  # m/s^2 (x,y,z)
    q: np.ndarray = None  # w,x,y,z


@dataclass
class Ultrasonic(Event):
    dist_m: np.ndarray = None  # NaN = invalid
    reliability: np.ndarray = None


@dataclass
class Velocity(Event):
    v: np.ndarray = None  # m/s in body frame


@dataclass
class Obstacle(Event):
    dist_m: np.ndarray = None


@dataclass
class Motion(Event):
    q: np.ndarray = None
    attitude_status: int = 0
    pos: np.ndarray = None
    position_status: int = 0
    vel: np.ndarray = None
    velocity_status: int = 0
    unc_pos: np.ndarray = None
    unc_vel: np.ndarray = None
    imu_index: int = 0


def depth_m(raw: np.ndarray) -> np.ndarray:
    """SDK depth (int16, meters·128) -> meters, NaN where invalid."""
    d = raw.astype(np.float32) / 128.0
    d[raw <= 0] = np.nan
    return d


def disparity_px(raw: np.ndarray) -> np.ndarray:
    """SDK disparity (int16, pixels·16) -> pixels, NaN where invalid."""
    d = raw.astype(np.float32) / 16.0
    d[raw <= 0] = np.nan
    return d


def quat_to_euler_deg(q) -> tuple[float, float, float]:
    w, x, y, z = [float(v) for v in q]
    n = math.sqrt(w * w + x * x + y * y + z * z) or 1.0
    w, x, y, z = w / n, x / n, y / n, z / n
    roll = math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y))
    sp = max(-1.0, min(1.0, 2 * (w * y - z * x)))
    pitch = math.asin(sp)
    yaw = math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))
    return math.degrees(roll), math.degrees(pitch), math.degrees(yaw)


# --- Parsing raw structs (same code for SDK, simulator and playback) ---------


def parse_struct(event_type: int, raw: bytes, t_host: float | None = None) -> Event | None:
    t_host = time.time() if t_host is None else t_host
    cls = sdk.EVENT_STRUCTS.get(event_type)
    if cls is None:
        return None
    need = C.sizeof(cls)
    if len(raw) < need:
        raw = raw + bytes(need - len(raw))
    s = cls.from_buffer_copy(raw[:need])
    base = dict(frame_index=s.frame_index, time_stamp=s.time_stamp, t_host=t_host, raw=bytes(raw))
    if event_type == sdk.E_IMU:
        return Imu(kind="imu", acc=np.array([s.acc_x, s.acc_y, s.acc_z], np.float32), q=np.array(s.q[:], np.float32), **base)
    if event_type == sdk.E_ULTRASONIC:
        u = np.array(s.ultrasonic[:], np.float32)
        d = np.where(u < 0, np.nan, u / 1000.0).astype(np.float32)
        return Ultrasonic(kind="ultrasonic", dist_m=d, reliability=np.array(s.reliability[:], np.int32), **base)
    if event_type == sdk.E_VELOCITY:
        return Velocity(kind="velocity", v=np.array([s.vx, s.vy, s.vz], np.float32) / 1000.0, **base)
    if event_type == sdk.E_OBSTACLE_DISTANCE:
        return Obstacle(kind="obstacle", dist_m=np.array(s.distance[:], np.float32) / 100.0, **base)
    if event_type == sdk.E_MOTION:
        return Motion(
            kind="motion",
            q=np.array([s.q0, s.q1, s.q2, s.q3], np.float32),
            attitude_status=s.attitude_status,
            pos=np.array([s.position_in_global_x, s.position_in_global_y, s.position_in_global_z], np.float32),
            position_status=s.position_status,
            vel=np.array([s.velocity_in_global_x, s.velocity_in_global_y, s.velocity_in_global_z], np.float32),
            velocity_status=s.velocity_status,
            unc_pos=np.array(s.uncertainty_location[:], np.float32),
            unc_vel=np.array(s.uncertainty_velocity[:], np.float32),
            imu_index=s.corresponding_imu_index,
            **base,
        )
    return None


def parse_image_pointer(ptr: int, data_len: int, width: int, height: int) -> ImageFrame:
    """Reads the image_data struct from SDK memory and copies the images out."""
    t_host = time.time()
    s = sdk.ImageData.from_address(ptr)
    raw = C.string_at(ptr, C.sizeof(sdk.ImageData))
    n = width * height
    frame = ImageFrame(kind="image", frame_index=s.frame_index, time_stamp=s.time_stamp, t_host=t_host, raw=raw, width=width, height=height)
    for i in range(sdk.CAMERA_PAIR_NUM):
        if s.grey_left[i]:
            frame.grey_left[i] = np.frombuffer(C.string_at(s.grey_left[i], n), np.uint8).reshape(height, width)
        if s.grey_right[i]:
            frame.grey_right[i] = np.frombuffer(C.string_at(s.grey_right[i], n), np.uint8).reshape(height, width)
        if s.depth[i]:
            frame.depth[i] = np.frombuffer(C.string_at(s.depth[i], 2 * n), np.int16).reshape(height, width)
        if s.disparity[i]:
            frame.disparity[i] = np.frombuffer(C.string_at(s.disparity[i], 2 * n), np.int16).reshape(height, width)
    return frame
