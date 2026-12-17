"""The real Guidance, through DJI's SDK DLL."""
from __future__ import annotations

import ctypes as C
import time

from .. import sdk
from ..events import DIR_NAMES, Event, parse_image_pointer, parse_struct
from ..i18n import tr
from .base import Source, SubscriptionConfig

DEVICE_TYPES = {0: "Guidance", 1: "Guidance Lite"}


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
            self.log(tr("Found libusb0.dll: {path}", path=lib))
        else:
            self.log(tr("WARNING: libusb0.dll not found. Install the libusb-win32 driver for Guidance (see README)."))
        self.sdk = sdk.GuidanceSDK()
        self.log(tr("DJI_guidance.dll loaded. Waiting for Guidance to get ready (up to ~20 s)..."))
        self.sdk.reset_config()
        try:
            self.sdk.init_transfer()
        except Exception:
            self.sdk.release_transfer()  # as DJI's example does on error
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
            "device_type": DEVICE_TYPES.get(dt, tr("unknown ({value})", value=dt)),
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
                ev = Event(kind=f"unknown_{etype}", t_host=time.time(), raw=C.string_at(ptr, n))
                self.unknown_events += 1
            if ev is not None:
                self.sink(ev)
        except Exception as e:  # must never raise back into C
            self.log(tr("Error in callback: {error}", error=repr(e)))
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
            warnings.append(tr("Using the configuration stored in the device (Guidance Assistant)."))
        else:
            for vbus in cfg.grey_left:
                rc = s.select_greyscale_image(vbus, True)
                if rc:
                    warnings.append(tr("Left greyscale {direction}: {error}", direction=tr(DIR_NAMES[vbus]), error=sdk.err_text(rc)))
            for vbus in cfg.grey_right:
                rc = s.select_greyscale_image(vbus, False)
                if rc:
                    warnings.append(tr("Right greyscale {direction}: {error}", direction=tr(DIR_NAMES[vbus]), error=sdk.err_text(rc)))
            for vbus in cfg.depth:
                rc = s.select_depth_image(vbus)
                if rc:
                    warnings.append(tr("Depth {direction}: {error}", direction=tr(DIR_NAMES[vbus]), error=sdk.err_text(rc)))
            for vbus in cfg.disparity:
                rc = s.select_disparity_image(vbus)
                if rc:
                    warnings.append(tr("Disparity {direction}: {error}", direction=tr(DIR_NAMES[vbus]), error=sdk.err_text(rc)))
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
                warnings.append(tr("Image frequency: {error}", error=sdk.err_text(rc)))
        self.width, self.height = s.get_image_size()
        s.start_transfer()
        self.started = True
        return warnings

    def set_exposure(self, vbus, auto, brightness, exposure_ms, step) -> str:
        rc = self.sdk.set_exposure(vbus, auto, brightness, exposure_ms, step)
        return f"set_exposure_param({tr(DIR_NAMES[vbus])}): {sdk.err_text(rc)}"

    def reset_exposure(self, vbus) -> str:
        rc = self.sdk.reset_exposure(vbus)
        return tr("Reset exposure ({direction}): {error}", direction=tr(DIR_NAMES[vbus]), error=sdk.err_text(rc))

    def extra_info(self) -> dict:
        return self.sdk.extra_info() if self.sdk else {}

    def close(self):
        if not self.sdk:
            return
        if self.started:
            self.sdk.stop_transfer()
            time.sleep(1.0)  # as in DJI's example: wait for the device's ack
            self.started = False
        if self.inited:
            self.sdk.release_transfer()
            self.inited = False
