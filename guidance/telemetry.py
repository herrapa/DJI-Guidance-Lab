"""Senaste kända värden från Guidance, uppdaterade händelse för händelse (utan Qt)."""
from __future__ import annotations

from dataclasses import dataclass, field, fields

import numpy as np

from .events import DIR_ORDER, DIR_SHORT, Event, ImageFrame, Imu, Motion, Obstacle, Ultrasonic, Velocity, quat_to_euler_deg


def _nan5():
    return np.full(5, np.nan, np.float32)


@dataclass
class TelemetryState:
    image: ImageFrame | None = None
    imu: Imu | None = None
    attitude_deg: tuple | None = None  # roll, pitch, yaw ur IMU-kvaternionen
    ultrasonic: Ultrasonic | None = None
    velocity: Velocity | None = None
    obstacle: Obstacle | None = None
    motion: Motion | None = None
    # per riktning (index = vbus), NaN = okänt/otillförlitligt
    obstacle_m: np.ndarray = field(default_factory=_nan5)
    ultrasonic_m: np.ndarray = field(default_factory=_nan5)

    def update(self, ev: Event) -> None:
        k = ev.kind
        if k == "image":
            self.image = ev
        elif k == "imu":
            self.imu = ev
            self.attitude_deg = quat_to_euler_deg(ev.q)
        elif k == "ultrasonic":
            self.ultrasonic = ev
            self.ultrasonic_m = np.where(ev.reliability > 0, ev.dist_m, np.nan).astype(np.float32)
        elif k == "velocity":
            self.velocity = ev
        elif k == "obstacle":
            self.obstacle = ev
            self.obstacle_m = ev.dist_m.copy()
        elif k == "motion":
            self.motion = ev

    def summaries(self) -> dict[str, str]:
        """En rad per händelsetyp med de senaste värdena, för rådatatabellen."""
        s = {}
        if self.image is not None:
            per_kind = {}
            for kind, vbus, _ in self.image.streams():
                per_kind.setdefault(kind, []).append(DIR_SHORT[vbus])
            s["image"] = "  ".join(f"{k.replace('grey_', 'grå ')}: {','.join(v)}" for k, v in per_kind.items())
        if self.imu is not None:
            s["imu"] = f"acc=({_fmt(self.imu.acc)})  rpy=({_fmt(self.attitude_deg)})°"
        if self.ultrasonic is not None:
            u = self.ultrasonic
            s["ultrasonic"] = "  ".join(f"{DIR_SHORT[v]} {_m(u.dist_m[v])} (tillf. {u.reliability[v]})" for v in DIR_ORDER)
        if self.velocity is not None:
            s["velocity"] = f"v=({_fmt(self.velocity.v)}) m/s"
        if self.obstacle is not None:
            s["obstacle"] = "  ".join(f"{DIR_SHORT[v]} {_m(self.obstacle.dist_m[v])}" for v in DIR_ORDER)
        if self.motion is not None:
            m = self.motion
            s["motion"] = f"pos=({_fmt(m.pos)}) [{m.position_status & 7}]  vel=({_fmt(m.vel)}) [{m.velocity_status & 7}]  att={m.attitude_status}"
        return s

    def to_json(self) -> dict:
        """Senaste telemetri som JSON-vänlig dict (bilder och råa bytes utelämnas)."""
        out = {}
        for name in ("imu", "ultrasonic", "velocity", "obstacle", "motion"):
            ev = getattr(self, name)
            if ev is not None:
                out[name] = {f.name: _jsonable(getattr(ev, f.name)) for f in fields(ev) if f.name != "raw"}
        if self.image is not None:
            out["image"] = {"frame_index": self.image.frame_index, "time_stamp": self.image.time_stamp, "streams": [f"{k}/{DIR_SHORT[v]}" for k, v, _ in self.image.streams()]}
        return out


def _jsonable(v):
    if isinstance(v, np.ndarray):
        return [None if isinstance(x, float) and not np.isfinite(x) else x for x in v.tolist()]
    return v


def _fmt(a) -> str:
    return ", ".join("–" if not np.isfinite(x) else f"{x:.2f}" for x in a)


def _m(x) -> str:
    return f"{x:.2f} m" if np.isfinite(x) else "–"



@dataclass
class KindStats:
    count: int = 0
    rate_hz: float = 0.0  # exponentiellt utjämnad
    last_t: float | None = None
    last: Event | None = None


class EventStats:
    """Antal och frekvens per händelsetyp, plus senaste händelsen (för rådatavyn)."""

    STALE_AFTER_S = 2.0

    def __init__(self):
        self.kinds: dict[str, KindStats] = {}

    def note(self, ev: Event) -> None:
        st = self.kinds.setdefault(ev.kind, KindStats())
        st.count += 1
        if st.last_t is not None and ev.t_host > st.last_t:
            inst = 1.0 / (ev.t_host - st.last_t)
            st.rate_hz = inst if st.rate_hz == 0 else 0.9 * st.rate_hz + 0.1 * inst
        st.last_t = ev.t_host
        st.last = ev

    def current_rate(self, kind: str, now: float) -> float:
        """Frekvensen, eller 0 om typen inte hörts av på en stund."""
        st = self.kinds.get(kind)
        if st is None or st.last_t is None or now - st.last_t > self.STALE_AFTER_S:
            return 0.0
        return st.rate_hz

    def reset(self) -> None:
        self.kinds.clear()
