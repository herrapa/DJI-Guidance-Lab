r"""Sammanfattar en eller flera .grec-inspelningar.

    .venv\Scripts\python tools\analyze_recording.py                 # alla i recordings\
    .venv\Scripts\python tools\analyze_recording.py recordings\x.grec
"""
import collections
import glob
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # så att guidance-paketet hittas

from guidance.events import DIR_SHORT, depth_m, disparity_px, quat_to_euler_deg
from guidance.recording import read_recording


def pct(a):
    return f"{a:5.1f} %"


def analyze(path):
    info, gen = read_recording(path)
    cfg = info.get("config", {})
    cali = info.get("cali") or [None] * 5
    count = collections.Counter()
    t_first = {}
    t_last = {}
    gaps = collections.defaultdict(float)
    frame_idx = collections.defaultdict(set)
    stamps = collections.defaultdict(list)
    streams = collections.defaultdict(lambda: collections.defaultdict(list))  # kind -> vbus -> stats
    ultra = []
    obst = []
    imu = []
    vel = []
    motion = []
    for ev in gen:
        k = ev.kind
        count[k] += 1
        if k in t_last:
            gaps[k] = max(gaps[k], ev.t_host - t_last[k])
        t_first.setdefault(k, ev.t_host)
        t_last[k] = ev.t_host
        frame_idx[k].add(ev.frame_index)
        stamps[k].append(ev.time_stamp)
        if k == "image":
            for kind in ("grey_left", "grey_right"):
                for v, a in getattr(ev, kind).items():
                    streams[kind][v].append((float(a.mean()), float((a >= 250).mean()), float((a <= 5).mean())))
            for v, a in ev.depth.items():
                d = depth_m(a)
                ok = np.isfinite(d)
                streams["depth"][v].append((ok.mean(), np.nanmedian(d) if ok.any() else np.nan, np.nanpercentile(d, 5) if ok.any() else np.nan, np.nanpercentile(d, 95) if ok.any() else np.nan))
            for v, a in ev.disparity.items():
                p = disparity_px(a)
                ok = np.isfinite(p)
                streams["disparity"][v].append((ok.mean(), np.nanmedian(p) if ok.any() else np.nan))
        elif k == "ultrasonic":
            ultra.append((ev.dist_m, ev.reliability))
        elif k == "obstacle":
            obst.append(ev.dist_m)
        elif k == "imu":
            imu.append(np.concatenate([ev.acc, ev.q]))
        elif k == "velocity":
            vel.append(ev.v)
        elif k == "motion":
            motion.append(np.concatenate([ev.pos, ev.vel, [ev.position_status, ev.velocity_status, ev.attitude_status]]))

    t0 = min(t_first.values()) if t_first else 0
    t1 = max(t_last.values()) if t_last else 0
    dur = t1 - t0
    print(f"\n=== {path}")
    print(f"Källa: {info.get('source')} · {info.get('device_type')} · online={info.get('online')}")
    if cfg:
        sel = {k: [DIR_SHORT[v] for v in cfg.get(k, [])] for k in ("grey_left", "grey_right", "depth", "disparity")}
        print(f"Prenumeration: {sel} · frekvens-index {cfg.get('freq')} · enhetens config={cfg.get('use_device_config')}")
    print(f"Längd: {dur:.1f} s")
    print("\nHändelser:")
    for k, n in count.items():
        span = t_last[k] - t_first[k]
        hz = (n - 1) / span if span > 0 else 0
        fi = frame_idx[k]
        fi_txt = f"frame_index: {len(fi)} olika ({min(fi)}–{max(fi)})"
        ts = np.array(stamps[k], np.int64)
        dts = np.diff(ts)
        ts_txt = f"time_stamp Δ median {np.median(dts):.0f} ms" if len(dts) else ""
        print(f"  {k:11s} {n:6d} st  {hz:5.1f} Hz  längsta lucka {gaps[k] * 1000:6.0f} ms  {fi_txt}  {ts_txt}")

    if streams:
        print("\nBildströmmar (medel över inspelningen):")
    for kind in ("grey_left", "grey_right"):
        for v, rows in sorted(streams[kind].items()):
            a = np.array(rows)
            print(f"  {DIR_SHORT[v]:7s} {kind:10s} {len(a):4d} bilder  medelljus {a[:, 0].mean():5.1f}  mättat (≥250) {pct(a[:, 1].mean() * 100)}  svart (≤5) {pct(a[:, 2].mean() * 100)}")
    for v, rows in sorted(streams["depth"].items()):
        a = np.array(rows, float)
        valid = a[:, 0] * 100
        empty = (a[:, 0] == 0).sum()
        with np.errstate(all="ignore"):
            print(f"  {DIR_SHORT[v]:7s} depth      {len(a):4d} bilder  giltigt {valid.mean():5.1f} % (min {valid.min():4.1f}, max {valid.max():4.1f})  helt tomma {empty}  median {np.nanmedian(a[:, 1]):.2f} m  p5–p95 {np.nanmedian(a[:, 2]):.2f}–{np.nanmedian(a[:, 3]):.2f} m")
    for v, rows in sorted(streams["disparity"].items()):
        a = np.array(rows, float)
        valid = a[:, 0] * 100
        _, _, f, b = cali[v] if cali[v] else (0, 0, 0, 0)
        med = np.nanmedian(a[:, 1])
        z = f * b / med if med and f else float("nan")
        print(f"  {DIR_SHORT[v]:7s} disparity  {len(a):4d} bilder  giltigt {valid.mean():5.1f} %  median {med:.1f} px ≈ {z:.2f} m  helt tomma {(a[:, 0] == 0).sum()}")

    if ultra:
        d = np.array([u[0] for u in ultra])
        r = np.array([u[1] for u in ultra])
        print("\nUltraljud:")
        for v in (1, 2, 3, 4, 0):
            col = d[:, v]
            ok = np.isfinite(col) & (r[:, v] > 0)
            if ok.any():
                print(f"  {DIR_SHORT[v]:7s} tillförlitlig {ok.mean() * 100:5.1f} %  median {np.median(col[ok]):.2f} m  min {col[ok].min():.2f}  max {col[ok].max():.2f}")
            else:
                print(f"  {DIR_SHORT[v]:7s} inga tillförlitliga mätningar")
    if obst:
        o = np.array(obst)
        print("\nHinderavstånd: " + "  ".join(f"{DIR_SHORT[v]} median {np.median(o[:, v]):.2f} m" for v in (1, 2, 3, 4, 0)))
    if imu:
        a = np.array(imu)
        nz = np.any(a != 0, axis=1).mean() * 100
        print(f"\nIMU: {nz:.0f} % av posterna har nollskilda värden")
        if nz > 0:
            print(f"  acc medel {a[:, :3].mean(0).round(3)}  std {a[:, :3].std(0).round(3)}")
            rpy = np.array([quat_to_euler_deg(q) for q in a[:, 3:7] if np.any(q)])
            if len(rpy):
                print(f"  roll/pitch/yaw medel {rpy.mean(0).round(1)}  intervall {rpy.min(0).round(1)}–{rpy.max(0).round(1)}")
    if vel:
        v = np.array(vel)
        print(f"Hastighet: {np.any(v != 0, axis=1).mean() * 100:.0f} % nollskilda, medel {v.mean(0).round(3)} m/s")
    if motion:
        m = np.array(motion)
        print(f"Motion: position nollskild i {np.any(m[:, :3] != 0, axis=1).mean() * 100:.0f} %, status pos/vel/att (median) {np.median(m[:, 6:], 0)}")


if __name__ == "__main__":
    paths = [p for a in sys.argv[1:] for p in sorted(glob.glob(a))] or sorted(glob.glob(str(ROOT / "recordings" / "*.grec")))
    for p in paths:
        analyze(p)
