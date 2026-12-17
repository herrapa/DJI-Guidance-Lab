"""Recording and playback of Guidance data in a simple binary format (.grec).

File format:
    b"GUIDREC1"
    u32 len + JSON (device info)
    records: u8 event_type, f64 t_host, u32 len, payload
      event_type 0 (image): <IIHH frame_index,time_stamp,width,height> u8 n,
                            n * (u8 kind_idx, u8 vbus, image data)
      others: the raw C struct as delivered by the SDK
"""
from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np

from . import sdk
from .events import STREAM_KINDS, Event, ImageFrame, parse_struct
from .i18n import tr

MAGIC = b"GUIDREC1"
KIND_TO_TYPE = {"imu": sdk.E_IMU, "ultrasonic": sdk.E_ULTRASONIC, "velocity": sdk.E_VELOCITY, "obstacle": sdk.E_OBSTACLE_DISTANCE, "motion": sdk.E_MOTION}


class Recorder:
    def __init__(self, path: str | Path, info: dict | None):
        self.path = Path(path)
        self.f = open(self.path, "wb")
        self.f.write(MAGIC)
        hdr = json.dumps(info or {}, default=str).encode()
        self.f.write(struct.pack("<I", len(hdr)) + hdr)
        self.count = 0
        self.bytes = 0

    def write(self, ev: Event):
        if isinstance(ev, ImageFrame):
            parts = [struct.pack("<IIHH", ev.frame_index, ev.time_stamp, ev.width, ev.height)]
            items = []
            for ki, kind in enumerate(STREAM_KINDS):
                for vbus, arr in getattr(ev, kind).items():
                    items.append(struct.pack("<BB", ki, vbus) + np.ascontiguousarray(arr).tobytes())
            parts.append(struct.pack("<B", len(items)))
            parts.extend(items)
            payload = b"".join(parts)
            etype = sdk.E_IMAGE
        else:
            etype = KIND_TO_TYPE.get(ev.kind)
            if etype is None:
                return
            payload = ev.raw
        self.f.write(struct.pack("<BdI", etype, ev.t_host, len(payload)))
        self.f.write(payload)
        self.count += 1
        self.bytes += len(payload) + 13

    def close(self):
        try:
            self.f.close()
        except Exception:
            pass


def _read_header(f) -> dict:
    if f.read(8) != MAGIC:
        raise ValueError(tr("Not a .grec file: {path}", path=f.name))
    (n,) = struct.unpack("<I", f.read(4))
    return json.loads(f.read(n).decode() or "{}")


def read_recording(path: str | Path):
    """Returns (info, generator of Event).

    The file is only held open while the generator runs, so an info-only read
    (or a generator that is closed before it starts) leaves no open handle.
    """
    with open(path, "rb") as f:
        info = _read_header(f)

    def gen():
        with open(path, "rb") as f:
            _read_header(f)
            while True:
                hdr = f.read(13)
                if len(hdr) < 13:
                    return
                etype, t_host, ln = struct.unpack("<BdI", hdr)
                payload = f.read(ln)
                if len(payload) < ln:
                    return
                if etype == sdk.E_IMAGE:
                    yield _decode_image(payload, t_host)
                else:
                    ev = parse_struct(etype, payload, t_host)
                    if ev is not None:
                        yield ev

    return info, gen()


def _decode_image(payload: bytes, t_host: float) -> ImageFrame:
    fi, ts, w, h = struct.unpack_from("<IIHH", payload, 0)
    off = 12
    (n,) = struct.unpack_from("<B", payload, off)
    off += 1
    fr = ImageFrame(kind="image", frame_index=fi, time_stamp=ts, t_host=t_host, width=w, height=h, raw=payload[:12])
    for _ in range(n):
        ki, vbus = struct.unpack_from("<BB", payload, off)
        off += 2
        kind = STREAM_KINDS[ki]
        if kind.startswith("grey"):
            size, dt = w * h, np.uint8
        else:
            size, dt = 2 * w * h, np.int16
        arr = np.frombuffer(payload, dt, count=w * h, offset=off).reshape(h, w)
        off += size
        getattr(fr, kind)[vbus] = arr
    return fr
