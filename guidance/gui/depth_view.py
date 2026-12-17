"""Hur djup visas: färgskalor, avståndsintervall (fast eller automatiskt) och brusfilter."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pyqtgraph as pg

from ..events import ImageFrame
from ..filters import DepthFilter

COLORMAPS = ["Turbo (RGB)", "Jet (RGB)", "Blå (sekventiell)", "magma", "viridis", "Grå"]
INVALID_RGB = np.array([40, 40, 40], np.uint8)


def _hex_to_rgb(h: str):
    h = h.lstrip("#")
    return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))


def _lut_from_stops(stops) -> np.ndarray:
    x = np.linspace(0, 1, 256)
    cols = np.array([_hex_to_rgb(c) for _, c in stops], np.float32)
    pos = np.array([p for p, _ in stops])
    return np.stack([np.interp(x, pos, cols[:, i]) for i in range(3)], axis=1).astype(np.uint8)


def make_lut(name: str) -> np.ndarray:
    """Färgtabell 256×3 uint8 där index 0 = längst bort och 255 = närmast."""
    if name == "Turbo (RGB)":
        # utan turbos mörkaste violetta ände, så att "långt bort" inte förväxlas med ogiltigt (grått)
        return pg.colormap.get("turbo").getLookupTable(0.1, 1.0, 256, alpha=False).astype(np.uint8)
    if name == "Jet (RGB)":
        return _lut_from_stops([(0.0, "#00007f"), (0.125, "#0000ff"), (0.375, "#00ffff"), (0.625, "#ffff00"), (0.875, "#ff0000"), (1.0, "#7f0000")])
    if name == "Blå (sekventiell)":
        return _lut_from_stops([(0.0, "#0b1a2e"), (0.45, "#1c5aa6"), (0.75, "#338ced"), (1.0, "#d6ebff")])
    if name == "Grå":
        g = np.arange(256, dtype=np.uint8)
        return np.stack([g, g, g], axis=1)
    return pg.colormap.get(name).getLookupTable(0.0, 1.0, 256, alpha=False).astype(np.uint8)


def colorize_nearness(depth: np.ndarray, dmin: float, dmax: float, lut: np.ndarray) -> np.ndarray:
    """Djup i meter -> RGB (H,W,3). Nära = slutet av färgtabellen, NaN = grått."""
    t = 1.0 - (depth - dmin) / max(dmax - dmin, 1e-6)
    idx = np.nan_to_num(np.clip(t, 0.0, 1.0) * 255.0, nan=0.0).astype(np.uint8)
    rgb = lut[idx]
    rgb[~np.isfinite(depth)] = INVALID_RGB
    return rgb


@dataclass
class DepthView:
    """Visningsinställningar som delas av bildrutor, 3D-vy och ögonblicksbilder."""

    dmin: float
    dmax: float
    lut: np.ndarray
    filter: DepthFilter | None = None

    def colorize(self, depth: np.ndarray) -> np.ndarray:
        return colorize_nearness(depth, self.dmin, self.dmax, self.lut)

    def filtered(self, key, frame: ImageFrame, depth: np.ndarray) -> np.ndarray:
        return self.filter(key, frame, depth) if self.filter else depth


class AutoRange:
    """Följer 2:a–98:e percentilen av giltiga djup i bildrutorna, mjukt utjämnat."""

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
