"""Geometry: camera mounting, disparity <-> depth and projecting depth images to 3D.

Body frame (as on the M100): x forward, y right, z down.
Camera frame: x right in the image, y down in the image, z = optical axis.
The mounting below assumes Guidance installed as on a Matrice 100. The
downward sensor's rotation about z is a guess (top of image towards front).
"""
from __future__ import annotations

import numpy as np

# body = R @ cam
CAM_TO_BODY = {
    1: np.array([[0, 0, 1], [1, 0, 0], [0, 1, 0]], np.float32),  # front
    2: np.array([[-1, 0, 0], [0, 0, 1], [0, 1, 0]], np.float32),  # right
    3: np.array([[0, 0, -1], [-1, 0, 0], [0, 1, 0]], np.float32),  # rear
    4: np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], np.float32),  # left
    0: np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]], np.float32),  # down
}

DEFAULT_CALI = (160.0, 120.0, 240.0, 0.15)  # cu, cv, focal, baseline (typical Guidance values)
MAX_RANGE_M = 20.0  # Guidance's specified maximum depth; anything beyond is noise


def usable_cali(cali) -> tuple[float, float, float, float]:
    """(cu, cv, focal, baseline). Replaces missing/zeroed calibration (e.g. an offline sensor) with typical values."""
    if cali is None:
        return DEFAULT_CALI
    cu, cv, f, b = cali
    if f <= 1 or b <= 0:
        return DEFAULT_CALI
    return float(cu), float(cv), float(f), float(b)


def cali_for(cali_list, vbus: int) -> tuple[float, float, float, float]:
    """Calibration for one sensor from the device info list (which may be missing or short)."""
    if cali_list and 0 <= vbus < len(cali_list):
        return usable_cali(cali_list[vbus])
    return DEFAULT_CALI


def disparity_to_depth(disp_px: np.ndarray, cali) -> np.ndarray:
    """Disparity (px, NaN = invalid) -> depth (m) using Z = f·b/d."""
    _, _, f, b = usable_cali(cali)
    with np.errstate(divide="ignore", invalid="ignore"):
        return (f * b / disp_px).astype(np.float32)


def depth_to_disparity(depth_m: np.ndarray, cali) -> np.ndarray:
    """Depth (m) -> disparity (px). Inverse of disparity_to_depth."""
    return disparity_to_depth(depth_m, cali)  # same formula: d = f·b/Z


def pixel_rays(width: int, height: int, cali) -> np.ndarray:
    """Unscaled rays (Z=1) in the camera frame, shape (H, W, 3)."""
    cu, cv, f, _ = usable_cali(cali)
    u, v = np.meshgrid(np.arange(width, dtype=np.float32), np.arange(height, dtype=np.float32))
    return np.stack([(u - cu) / f, (v - cv) / f, np.ones_like(u)], axis=-1)


def depth_to_points(depth_m: np.ndarray, cali, vbus: int | None = None, step: int = 2, max_range: float = MAX_RANGE_M):
    """Depth image (meters, NaN = invalid) -> points (N,3) in body or camera frame, plus pixel indices."""
    h, w = depth_m.shape
    rays = pixel_rays(w, h, cali)[::step, ::step]
    z = depth_m[::step, ::step]
    ok = np.isfinite(z) & (z > 0.05) & (z < max_range)
    pts = rays[ok] * z[ok][:, None]
    if vbus is not None:
        pts = pts @ CAM_TO_BODY[vbus].T
    vv, uu = np.nonzero(ok)
    return pts.astype(np.float32), (vv * step, uu * step)
