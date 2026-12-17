"""ctypes binding for DJI's official Guidance SDK (DJI_guidance.dll, VS2010 x64).

The DLL is built as C++ without extern "C", so its functions are exported
with MSVC name mangling (e.g. ``?init_transfer@@YAHXZ``). It loads
``libusb0.dll`` (libusb-win32) at runtime, so the device must be bound to
the libusb-win32 driver (e.g. with Zadig).
"""
from __future__ import annotations

import ctypes as C
import os
import sys
from pathlib import Path

from .i18n import N_, tr

CAMERA_PAIR_NUM = 5

# --- Structs (mirror vendor/DJI_guidance.h) ---------------------------------


class ImageData(C.Structure):
    _fields_ = [
        ("frame_index", C.c_uint),
        ("time_stamp", C.c_uint),
        ("grey_left", C.c_void_p * CAMERA_PAIR_NUM),
        ("grey_right", C.c_void_p * CAMERA_PAIR_NUM),
        ("depth", C.c_void_p * CAMERA_PAIR_NUM),
        ("disparity", C.c_void_p * CAMERA_PAIR_NUM),
    ]


class UltrasonicData(C.Structure):
    _fields_ = [
        ("frame_index", C.c_uint),
        ("time_stamp", C.c_uint),
        ("ultrasonic", C.c_short * CAMERA_PAIR_NUM),  # mm, -1 = invalid
        ("reliability", C.c_ushort * CAMERA_PAIR_NUM),
    ]


class VelocityData(C.Structure):
    _fields_ = [
        ("frame_index", C.c_uint),
        ("time_stamp", C.c_uint),
        ("vx", C.c_short),  # mm/s
        ("vy", C.c_short),
        ("vz", C.c_short),
    ]


class ObstacleDistanceData(C.Structure):
    _fields_ = [
        ("frame_index", C.c_uint),
        ("time_stamp", C.c_uint),
        ("distance", C.c_ushort * CAMERA_PAIR_NUM),  # cm
    ]


class ImuData(C.Structure):
    _fields_ = [
        ("frame_index", C.c_uint),
        ("time_stamp", C.c_uint),
        ("acc_x", C.c_float),
        ("acc_y", C.c_float),
        ("acc_z", C.c_float),
        ("q", C.c_float * 4),  # w, x, y, z
    ]


class MotionData(C.Structure):
    _fields_ = [
        ("frame_index", C.c_uint),
        ("time_stamp", C.c_uint),
        ("corresponding_imu_index", C.c_int),
        ("q0", C.c_float),
        ("q1", C.c_float),
        ("q2", C.c_float),
        ("q3", C.c_float),
        ("attitude_status", C.c_int),
        ("position_in_global_x", C.c_float),
        ("position_in_global_y", C.c_float),
        ("position_in_global_z", C.c_float),
        ("position_status", C.c_int),
        ("velocity_in_global_x", C.c_float),
        ("velocity_in_global_y", C.c_float),
        ("velocity_in_global_z", C.c_float),
        ("velocity_status", C.c_int),
        ("reserve_float", C.c_float * 8),
        ("reserve_int", C.c_int * 4),
        ("uncertainty_location", C.c_float * 3),
        ("uncertainty_velocity", C.c_float * 3),
    ]


class StereoCali(C.Structure):
    _fields_ = [
        ("cu", C.c_float),
        ("cv", C.c_float),
        ("focal", C.c_float),
        ("baseline", C.c_float),
    ]


class ExposureParam(C.Structure):
    _fields_ = [
        ("step", C.c_float),
        ("exposure_time", C.c_float),
        ("expected_brightness", C.c_uint),
        ("is_auto_exposure", C.c_uint),
        ("camera_pair_index", C.c_int),
    ]


# --- Constants ----------------------------------------------------------------

E_IMAGE, E_IMU, E_ULTRASONIC, E_VELOCITY, E_OBSTACLE_DISTANCE, E_MOTION = range(6)

EVENT_STRUCTS = {
    E_IMU: ImuData,
    E_ULTRASONIC: UltrasonicData,
    E_VELOCITY: VelocityData,
    E_OBSTACLE_DISTANCE: ObstacleDistanceData,
    E_MOTION: MotionData,
}

FREQ_5HZ, FREQ_10HZ, FREQ_20HZ = 0, 1, 2

ERRORS = {
    -7: ("e_timeout", N_("timeout")),
    -1: ("e_libusb_io_err", N_("USB I/O error")),
    0: ("e_OK", ""),
    1: ("e_load_libusb_err", N_("could not load libusb0.dll – is the libusb-win32 driver installed?")),
    2: ("e_sdk_not_inited", N_("SDK not initialized")),
    3: ("e_hardware_not_ready", N_("Guidance hardware not ready")),
    4: ("e_disparity_not_allowed", N_("depth/disparity not allowed for this selection – max 2 directions?")),
    5: ("e_image_frequency_not_allowed", N_("image frequency not allowed")),
    6: ("e_config_not_ready", N_("configuration not ready")),
    7: ("e_online_flag_not_ready", N_("online flag not ready")),
    8: ("e_stereo_cali_not_ready", N_("stereo calibration not ready")),
}


def err_text(code: int) -> str:
    if code not in ERRORS:
        return tr("unknown error code {code}", code=code)
    name, description = ERRORS[code]
    return f"{name} ({tr(description)})" if description else name


class GuidanceError(RuntimeError):
    def __init__(self, func: str, code: int):
        super().__init__(tr("{func}() returned {code}: {error}", func=func, code=code, error=err_text(code)))
        self.func = func
        self.code = code


CALLBACK = C.CFUNCTYPE(C.c_int, C.c_int, C.c_int, C.c_void_p)

# name -> (mangled export, restype, argtypes)
_FUNCS = {
    "reset_config": ("?reset_config@@YAHXZ", C.c_int, []),
    "init_transfer": ("?init_transfer@@YAHXZ", C.c_int, []),
    "select_imu": ("?select_imu@@YAXXZ", None, []),
    "select_ultrasonic": ("?select_ultrasonic@@YAXXZ", None, []),
    "select_velocity": ("?select_velocity@@YAXXZ", None, []),
    "select_motion": ("?select_motion@@YAXXZ", None, []),
    "select_obstacle_distance": ("?select_obstacle_distance@@YAXXZ", None, []),
    "select_greyscale_image": ("?select_greyscale_image@@YAHW4e_vbus_index@@_N@Z", C.c_int, [C.c_int, C.c_bool]),
    "select_depth_image": ("?select_depth_image@@YAHW4e_vbus_index@@@Z", C.c_int, [C.c_int]),
    "select_disparity_image": ("?select_disparity_image@@YAHW4e_vbus_index@@@Z", C.c_int, [C.c_int]),
    "set_image_frequecy": ("?set_image_frequecy@@YAHW4e_image_data_frequecy@@@Z", C.c_int, [C.c_int]),
    "get_device_type": ("?get_device_type@@YAHPEAW4e_device_type@@@Z", C.c_int, [C.POINTER(C.c_int)]),
    "start_transfer": ("?start_transfer@@YAHXZ", C.c_int, []),
    "stop_transfer": ("?stop_transfer@@YAHXZ", C.c_int, []),
    "release_transfer": ("?release_transfer@@YAHXZ", C.c_int, []),
    "set_sdk_event_handler": ("?set_sdk_event_handler@@YAHP6AHHHPEAD@Z@Z", C.c_int, [CALLBACK]),
    "get_stereo_cali": ("?get_stereo_cali@@YAHQEAU_stereo_cali@@@Z", C.c_int, [C.POINTER(StereoCali)]),
    "get_online_status": ("?get_online_status@@YAHQEAH@Z", C.c_int, [C.POINTER(C.c_int)]),
    "get_image_size": ("?get_image_size@@YAHPEAH0@Z", C.c_int, [C.POINTER(C.c_int), C.POINTER(C.c_int)]),
    "wait_for_board_ready": ("?wait_for_board_ready@@YAHXZ", C.c_int, []),
    "set_exposure_param": ("?set_exposure_param@@YAHPEAU_exposure_param@@@Z", C.c_int, [C.POINTER(ExposureParam)]),
    # Undocumented but exported
    "is_board_ready": ("?is_board_ready@@YA_NXZ", C.c_bool, []),
    "is_libusb_connected": ("?is_libusb_connected@@YA_NXZ", C.c_bool, []),
    "get_serial_code": ("?get_serial_code@@YAHPEAD@Z", C.c_int, [C.c_char_p]),
    "get_vision_version": ("?get_vision_version@@YAHAEAH@Z", C.c_int, [C.POINTER(C.c_int)]),
    "get_soc_version": ("?get_soc_version@@YAHXZ", C.c_int, []),
}

VENDOR_DIR = Path(__file__).resolve().parent.parent / "vendor"


def libusb0_search_path() -> list[Path]:
    """Folders searched by the plain LoadLibraryA("libusb0.dll") inside DJI_guidance.dll.

    That call does not search the DLL's own folder or folders added with
    os.add_dll_directory, so vendor/ is deliberately not in this list.
    """
    windows = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    folders = [Path(sys.executable).parent, windows / "System32", windows, Path.cwd()]
    folders += [Path(p) for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    return folders


def find_libusb0() -> str | None:
    """Path to the libusb0.dll that DJI_guidance.dll will load, or None if it won't find one."""
    for folder in libusb0_search_path():
        candidate = folder / "libusb0.dll"
        if candidate.is_file():
            return str(candidate)
    return None


class GuidanceSDK:
    """Thin, typed access to the DLL's functions."""

    def __init__(self, dll_path: str | os.PathLike | None = None):
        dll_path = Path(dll_path) if dll_path else VENDOR_DIR / "DJI_guidance.dll"
        if not dll_path.exists():
            raise FileNotFoundError(tr("{path} not found – run tools/fetch_sdk.py", path=dll_path))
        if hasattr(os, "add_dll_directory"):
            self._dll_dir = os.add_dll_directory(str(dll_path.parent))
        self.dll = C.CDLL(str(dll_path))
        self._fn = {}
        for name, (mangled, restype, argtypes) in _FUNCS.items():
            f = getattr(self.dll, mangled)
            f.restype = restype
            f.argtypes = argtypes
            self._fn[name] = f
        self._callback_ref = None

    # -- helpers
    def _call(self, name, *args, check=True):
        rc = self._fn[name](*args)
        if check and rc:
            raise GuidanceError(name, rc)
        return rc

    # -- lifecycle
    def reset_config(self):
        return self._call("reset_config", check=False)

    def init_transfer(self):
        return self._call("init_transfer")

    def start_transfer(self):
        return self._call("start_transfer")

    def stop_transfer(self):
        return self._call("stop_transfer", check=False)

    def release_transfer(self):
        return self._call("release_transfer", check=False)

    def set_event_handler(self, py_func):
        cb = CALLBACK(py_func)
        self._callback_ref = cb  # must be kept alive while the DLL may call it
        return self._call("set_sdk_event_handler", cb)

    # -- subscriptions
    def select_imu(self):
        self._fn["select_imu"]()

    def select_ultrasonic(self):
        self._fn["select_ultrasonic"]()

    def select_velocity(self):
        self._fn["select_velocity"]()

    def select_motion(self):
        self._fn["select_motion"]()

    def select_obstacle_distance(self):
        self._fn["select_obstacle_distance"]()

    def select_greyscale_image(self, vbus: int, is_left: bool) -> int:
        return self._call("select_greyscale_image", vbus, is_left, check=False)

    def select_depth_image(self, vbus: int) -> int:
        return self._call("select_depth_image", vbus, check=False)

    def select_disparity_image(self, vbus: int) -> int:
        return self._call("select_disparity_image", vbus, check=False)

    def set_image_frequency(self, freq: int) -> int:
        return self._call("set_image_frequecy", freq, check=False)

    # -- info
    def get_online_status(self) -> list[int]:
        arr = (C.c_int * CAMERA_PAIR_NUM)()
        self._call("get_online_status", arr)
        return list(arr)

    def get_stereo_cali(self) -> list[tuple[float, float, float, float]]:
        arr = (StereoCali * CAMERA_PAIR_NUM)()
        self._call("get_stereo_cali", arr)
        return [(c.cu, c.cv, c.focal, c.baseline) for c in arr]

    def get_device_type(self) -> int:
        v = C.c_int(-1)
        self._call("get_device_type", C.byref(v), check=False)
        return v.value

    def get_image_size(self) -> tuple[int, int]:
        w, h = C.c_int(320), C.c_int(240)
        rc = self._call("get_image_size", C.byref(w), C.byref(h), check=False)
        if rc or w.value <= 0 or h.value <= 0:
            return 320, 240
        return w.value, h.value

    def set_exposure(self, vbus: int, auto: bool, brightness: int = 85, exposure_ms: float = 7.68, step: float = 10.0) -> int:
        p = ExposureParam(step, exposure_ms, brightness, 1 if auto else 0, vbus)
        return self._call("set_exposure_param", C.byref(p), check=False)

    def reset_exposure(self, vbus: int) -> int:
        p = ExposureParam(10.0, 0.0, 0, 1, vbus)  # 0/0 => back to default AEC
        return self._call("set_exposure_param", C.byref(p), check=False)

    def extra_info(self) -> dict:
        """Undocumented calls. Only run on explicit request."""
        info = {}
        info["is_libusb_connected"] = bool(self._fn["is_libusb_connected"]())
        info["is_board_ready"] = bool(self._fn["is_board_ready"]())
        buf = C.create_string_buffer(1024)
        rc = self._fn["get_serial_code"](buf)
        info["serial_code"] = f"{buf.value.decode('ascii', 'replace')} (rc={rc})"
        v = C.c_int(0)
        rc = self._fn["get_vision_version"](C.byref(v))
        info["vision_version"] = f"{v.value} / 0x{v.value & 0xFFFFFFFF:08X} (rc={rc})"
        sv = self._fn["get_soc_version"]()
        info["soc_version"] = f"{sv} / 0x{sv & 0xFFFFFFFF:08X}"
        return info
