"""Snapshots: saves the latest images, depth, point cloud and telemetry to a folder."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PySide6 import QtGui

from .. import geometry
from ..events import DIR_KEY
from ..telemetry import TelemetryState
from .depth_view import DepthView


def _save_png(path: Path, image: np.ndarray) -> None:
    image = np.ascontiguousarray(image)
    h, w = image.shape[:2]
    if image.ndim == 2:
        qimg = QtGui.QImage(image.data, w, h, w, QtGui.QImage.Format_Grayscale8)
    else:
        qimg = QtGui.QImage(image.data, w, h, w * 3, QtGui.QImage.Format_RGB888)
    qimg.save(str(path))


def _write_ply(path: Path, points: np.ndarray) -> None:
    header = (
        "ply\nformat ascii 1.0\ncomment Guidance, body frame: x forward, y right, z down\n"
        f"element vertex {len(points)}\nproperty float x\nproperty float y\nproperty float z\nend_header\n"
    )
    with open(path, "w") as fh:
        fh.write(header)
        np.savetxt(fh, points, fmt="%.4f")


def save_snapshot(directory: Path, state: TelemetryState, info: dict, view: DepthView) -> list[Path]:
    """Saves unfiltered data (raw depth, not the noise-filtered display). Returns the files written."""
    directory.mkdir(parents=True, exist_ok=True)
    cali = info.get("cali")
    written: list[Path] = []

    def out(name: str) -> Path:
        path = directory / name
        written.append(path)
        return path

    frame = state.image
    if frame is not None:
        for kind, vbus, arr in frame.streams():
            name = f"{DIR_KEY[vbus]}_{kind}"
            if kind.startswith("grey"):
                _save_png(out(f"{name}.png"), arr)
                continue
            depth = frame.depth_of(kind, vbus, cali)
            np.save(out(f"{name}_m.npy"), depth.astype(np.float32))
            _save_png(out(f"{name}.png"), view.colorize(depth))
        clouds = [
            # fixed sensor range, not the display range: the export must not depend on the color settings
            geometry.depth_to_points(frame.depth_of(kind, vbus, cali), geometry.cali_for(cali, vbus), vbus, step=1)[0]
            for kind, vbus in frame.depth_sources()
        ]
        if clouds:
            _write_ply(out("point_cloud_body_frame.ply"), np.concatenate(clouds))

    telemetry = state.to_json()
    telemetry["info"] = info
    out("telemetry.json").write_text(json.dumps(telemetry, indent=2, default=str), encoding="utf-8")
    return written
