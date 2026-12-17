"""Noise filters for depth images (display only – recordings and raw data stay unfiltered).

Works on depth in meters with NaN for invalid pixels. numpy only.
"""
from __future__ import annotations

import numpy as np

from .i18n import N_

FILTER_MODES = [
    N_("Off"),
    N_("Remove speckles"),
    N_("Speckles + median 3×3"),
    N_("Speckles + median + temporal"),
]


def box_sum(a: np.ndarray, r: int) -> np.ndarray:
    """Sum over a (2r+1)² window, same shape as a (zero padded outside)."""
    k = 2 * r + 1
    p = np.pad(a, ((r + 1, r), (r + 1, r)))
    c = p.cumsum(0).cumsum(1)
    return c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]


def remove_speckles(d: np.ndarray, r: int = 2, min_frac: float = 0.4, rel_tol: float = 0.15) -> np.ndarray:
    """Removes isolated pixels and pixels that differ strongly from their neighbours."""
    valid = np.isfinite(d)
    v = valid.astype(np.float32)
    z = np.where(valid, d, 0).astype(np.float32)
    n = box_sum(v, r)
    s = box_sum(z, r)
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = s / n
    keep = valid & (n >= min_frac * (2 * r + 1) ** 2) & (np.abs(d - mean) <= rel_tol * mean)
    out = d.copy()
    out[~keep] = np.nan
    return out


def median3(d: np.ndarray, fill_min: int = 5) -> np.ndarray:
    """Median over the valid pixels of each 3×3 neighbourhood. Fills small holes where at least fill_min neighbours are valid."""
    h, w = d.shape
    p = np.pad(d, 1, constant_values=np.nan)
    stack = np.stack([p[y : y + h, x : x + w] for y in range(3) for x in range(3)])
    nvalid = np.isfinite(stack).sum(0)
    s = np.sort(stack, axis=0)  # NaN sorts last
    lo = np.take_along_axis(s, np.maximum(nvalid - 1, 0)[None] // 2, axis=0)[0]
    hi = np.take_along_axis(s, (nvalid // 2)[None].clip(max=8), axis=0)[0]
    med = np.where(nvalid % 2 == 1, lo, 0.5 * (lo + hi))
    ok = (np.isfinite(d) | (nvalid >= fill_min)) & (nvalid > 0)
    return np.where(ok, med, np.nan).astype(np.float32)


class DepthFilter:
    """Keeps temporal smoothing state per stream and caches the result per frame.

    The cache compares the frame object itself, not frame_index: the device
    sends frame_index 0 in every image."""

    def __init__(self):
        self.mode = 1
        self._state: dict = {}
        self._cache: dict = {}

    def set_mode(self, mode: int):
        if mode != self.mode:
            self.mode = mode
            self._state.clear()
            self._cache.clear()

    def __call__(self, key, frame, d: np.ndarray) -> np.ndarray:
        """frame: the frame object d comes from (only used for its identity)."""
        if self.mode == 0:
            return d
        hit = self._cache.get(key)
        if hit is not None and hit[0] is frame:
            return hit[1]
        out = remove_speckles(d)
        if self.mode >= 2:
            out = median3(out)
        if self.mode >= 3:
            out = self._temporal(key, out)
        self._cache[key] = (frame, out)
        return out

    def _temporal(self, key, d, alpha=0.35, rel_jump=0.2, hold=3):
        st = self._state.get(key)
        if st is None or st[0].shape != d.shape:
            self._state[key] = (d.copy(), np.zeros(d.shape, np.int8))
            return d
        prev, age = st
        new_ok = np.isfinite(d)
        prev_ok = np.isfinite(prev)
        both = new_ok & prev_ok
        with np.errstate(invalid="ignore"):
            jump = both & (np.abs(d - prev) > rel_jump * prev)
        out = np.where(both & ~jump, alpha * d + (1 - alpha) * prev, d)
        # keep old values for a few frames where new ones are missing
        age = np.where(new_ok, 0, np.minimum(age + 1, 127)).astype(np.int8)
        keep_old = ~new_ok & prev_ok & (age <= hold)
        out = np.where(keep_old, prev, out).astype(np.float32)
        self._state[key] = (out, age)
        return out
