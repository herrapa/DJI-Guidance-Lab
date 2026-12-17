"""How depth is shown: color maps, distance range (fixed or automatic) and noise filter."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pyqtgraph as pg

from ..events import ImageFrame
from ..filters import DepthFilter
from ..i18n import N_

COLORMAPS = [  # (id, label)
    ("turbo", N_("Turbo (RGB)")),
    ("jet", N_("Jet (RGB)")),
    ("blue", N_("Blue (sequential)")),
    ("magma", "magma"),
    ("viridis", "viridis"),
    ("grey", N_("Grey")),
]
DEFAULT_COLORMAP = COLORMAPS[0][0]
INVALID_RGB = np.array([40, 40, 40], np.uint8)


def _hex_to_rgb(h: str):
    h = h.lstrip("#")
    return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))


def _lut_from_stops(stops) -> np.ndarray:
    x = np.linspace(0, 1, 256)
    cols = np.array([_hex_to_rgb(c) for _, c in stops], np.float32)
    pos = np.array([p for p, _ in stops])
    return np.stack([np.interp(x, pos, cols[:, i]) for i in range(3)], axis=1).astype(np.uint8)


def make_lut(colormap_id: str) -> np.ndarray:
    """Color table 256×3 uint8 where index 0 = farthest and 255 = nearest."""
    if colormap_id == "turbo":
        # without turbo's darkest violet end, so "far away" is not confused with invalid (grey)
        return pg.colormap.get("turbo").getLookupTable(0.1, 1.0, 256, alpha=False).astype(np.uint8)
    if colormap_id == "jet":
        return _lut_from_stops([(0.0, "#00007f"), (0.125, "#0000ff"), (0.375, "#00ffff"), (0.625, "#ffff00"), (0.875, "#ff0000"), (1.0, "#7f0000")])
    if colormap_id == "blue":
        return _lut_from_stops([(0.0, "#0b1a2e"), (0.45, "#1c5aa6"), (0.75, "#338ced"), (1.0, "#d6ebff")])
    if colormap_id == "grey":
        g = np.arange(256, dtype=np.uint8)
        return np.stack([g, g, g], axis=1)
    return pg.colormap.get(colormap_id).getLookupTable(0.0, 1.0, 256, alpha=False).astype(np.uint8)


def colorize_nearness(depth: np.ndarray, dmin: float, dmax: float, lut: np.ndarray) -> np.ndarray:
    """Depth in meters -> RGB (H,W,3). Near = end of the color table, NaN = grey."""
    t = 1.0 - (depth - dmin) / max(dmax - dmin, 1e-6)
    idx = np.nan_to_num(np.clip(t, 0.0, 1.0) * 255.0, nan=0.0).astype(np.uint8)
    rgb = lut[idx]
    rgb[~np.isfinite(depth)] = INVALID_RGB
    return rgb


@dataclass
class DepthView:
    """Display settings shared by image tiles, the 3D view and snapshots."""

    dmin: float
    dmax: float
    lut: np.ndarray
    filter: DepthFilter | None = None

    def colorize(self, depth: np.ndarray) -> np.ndarray:
        return colorize_nearness(depth, self.dmin, self.dmax, self.lut)

    def filtered(self, key, frame: ImageFrame, depth: np.ndarray) -> np.ndarray:
        return self.filter(key, frame, depth) if self.filter else depth


class AutoRange:
    """Follows the 2nd–98th percentile of valid depths in the frames, smoothed."""

    def __init__(self, smoothing: float = 0.15):
        self.smoothing = smoothing
        self.value: tuple[float, float] | None = None

    def reset(self) -> None:
        self.value = None

    def update(self, frame: ImageFrame, cali_list) -> tuple[float, float] | None:
        samples = [frame.depth_of(kind, vbus, cali_list)[::4, ::4].ravel() for kind, vbus in frame.depth_sources()]
        if not samples:
            return self.value
        z = np.concatenate(samples)
        z = z[np.isfinite(z) & (z > 0.05) & (z < 50)]
        if z.size < 50:
            return self.value
        lo, hi = np.percentile(z, [2, 98])
        hi = max(hi, lo + 0.5)
        if self.value is None:
            self.value = (float(lo), float(hi))
        else:
            a = self.smoothing
            self.value = (self.value[0] * (1 - a) + lo * a, self.value[1] * (1 - a) + hi * a)
        return self.value
