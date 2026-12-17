"""Geometri: kamerornas montering och projektion av djupbilder till 3D.

Kroppsram (som på M100): x framåt, y höger, z nedåt.
Kameraram: x höger i bilden, y nedåt i bilden, z = optisk axel.
Monteringen nedan antar Guidance monterad som på Matrice 100. Nedåtsensorns
rotation kring z-axeln är en gissning (bildens överkant mot fram).
"""
from __future__ import annotations

import numpy as np

# body = R @ cam
CAM_TO_BODY = {
    1: np.array([[0, 0, 1], [1, 0, 0], [0, 1, 0]], np.float32),  # fram
    2: np.array([[-1, 0, 0], [0, 0, 1], [0, 1, 0]], np.float32),  # höger
    3: np.array([[0, 0, -1], [-1, 0, 0], [0, 1, 0]], np.float32),  # bak
    4: np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], np.float32),  # vänster
    0: np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]], np.float32),  # ned
}

DEFAULT_CALI = (160.0, 120.0, 240.0, 0.15)  # cu, cv, focal, baseline (typiska Guidance-värden)


def usable_cali(cali) -> tuple[float, float, float, float]:
    """(cu, cv, fokal, baslinje). Ersätter saknad/nollad kalibrering (t.ex. offline-sensor) med typvärden."""
    if cali is None:
        return DEFAULT_CALI
    cu, cv, f, b = cali
    if f <= 1 or b <= 0:
        return DEFAULT_CALI
    return float(cu), float(cv), float(f), float(b)


def cali_for(cali_list, vbus: int) -> tuple[float, float, float, float]:
    """Kalibreringen för en sensor ur enhetsinfons lista (som kan saknas eller vara kort)."""
    if cali_list and 0 <= vbus < len(cali_list):
        return usable_cali(cali_list[vbus])
    return DEFAULT_CALI


def disparity_to_depth(disp_px: np.ndarray, cali) -> np.ndarray:
    """Disparitet (px, NaN = ogiltig) -> djup (m) med Z = f·b/d."""
    _, _, f, b = usable_cali(cali)
    with np.errstate(divide="ignore", invalid="ignore"):
        return (f * b / disp_px).astype(np.float32)


def depth_to_disparity(depth_m: np.ndarray, cali) -> np.ndarray:
    """Djup (m) -> disparitet (px). Inversen av disparity_to_depth."""
    return disparity_to_depth(depth_m, cali)  # samma formel: d = f·b/Z


def pixel_rays(width: int, height: int, cali) -> np.ndarray:
    """Oskalade strålar (Z=1) i kameraram, form (H, W, 3)."""
    cu, cv, f, _ = usable_cali(cali)
    u, v = np.meshgrid(np.arange(width, dtype=np.float32), np.arange(height, dtype=np.float32))
    return np.stack([(u - cu) / f, (v - cv) / f, np.ones_like(u)], axis=-1)


def depth_to_points(depth_m: np.ndarray, cali, vbus: int | None = None, step: int = 2, max_range: float = 20.0):
    """Djupbild (meter, NaN = ogiltig) -> punkter (N,3) i kropps- eller kameraram + pixelindex."""
    h, w = depth_m.shape
    rays = pixel_rays(w, h, cali)[::step, ::step]
    z = depth_m[::step, ::step]
    ok = np.isfinite(z) & (z > 0.05) & (z < max_range)
    pts = rays[ok] * z[ok][:, None]
    if vbus is not None:
        pts = pts @ CAM_TO_BODY[vbus].T
    vv, uu = np.nonzero(ok)
    return pts.astype(np.float32), (vv * step, uu * step)
