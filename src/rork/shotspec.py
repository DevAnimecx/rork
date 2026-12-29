"""Build Blender shot JSON from the project spec + Feel preset.

Shared by the local pipeline (`build/<project>/shots/<mode>/<shot>.json`) and
the Colab bundle (`shots/<shot>.json`).  Every path inside the returned spec is
relative to the directory that will hold the shot JSON file, because
`blender_scene.py` resolves `asset` and `out_dir` relative to the JSON's own
directory (which keeps bundles portable across Windows / Linux).
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from .util import write_json


def shot_render_spec(
    project,
    shot: dict[str, Any],
    *,
    width: int,
    height: int,
    samples: int,
    adaptive_threshold: float,
    denoise: bool,
    asset_rel: str,
    out_dir_rel: str,
    frame_prefix: str = "f_",
    exposure_offset: float = 0.0,
) -> dict[str, Any]:
    """Create a complete blender_scene.py shot specification.

    *asset_rel* and *out_dir_rel* must be POSIX relative paths from the shot
    JSON's directory.
    """
    feel = project.feel
    look = copy.deepcopy(feel.get("look", {}))
    look.update(shot.get("look") or {})
    scene = feel.get("scene", {}) or {}
    camera = copy.deepcopy(shot["camera"])
    camera.setdefault("fov", look.get("fov", 30))
    cam_defaults = feel.get("camera", {})
    camera.setdefault("fstop", cam_defaults.get("default_fstop", 4.0))
    camera.setdefault("ease", cam_defaults.get("default_ease", "smooth"))
    for key in ("start", "end"):
        vec = camera.setdefault(key, camera["start"])
        vec.setdefault("fov", camera["fov"])
        vec.setdefault("target", [0.0, 0.0, 0.13])

    product = {"lift": 0.075, "spin_start": 0.0, "spin_end": 0.0, "spin_ease": "smooth"}
    product.update(shot.get("product") or {})

    spec: dict[str, Any] = {
        "id": shot["id"],
        "project": project.name,
        "width": int(width),
        "height": int(height),
        "fps": int(project.fps),
        "frame_count": int(shot["frames"]),
        "samples": int(samples),
        "adaptive_threshold": float(adaptive_threshold),
        "denoise": bool(denoise),
        "view_transform": look.get("view_transform", "AgX"),
        "look": look.get("look", "AgX - Medium High Contrast"),
        "exposure": float(look.get("exposure", 0.0)) + float(exposure_offset),
        "asset": asset_rel,
        "out_dir": out_dir_rel,
        "frame_prefix": frame_prefix,
        "product": product,
        "world": copy.deepcopy(scene.get("world", {"color": [0.014, 0.020, 0.038], "strength": 0.38})),
        "backdrop": copy.deepcopy(scene.get("backdrop", {"color": [0.008, 0.009, 0.012], "roughness": 0.28})),
        "camera": camera,
        "lights": copy.deepcopy(shot.get("lights", [])),
        "bokeh": copy.deepcopy(shot.get("bokeh", []) or shot.get("bokeh_set") or []),
    }
    if "bokeh_sets" in project.data and shot.get("bokeh_set"):
        spec["bokeh"] = copy.deepcopy(project.data["bokeh_sets"].get(shot["bokeh_set"], []))
    return spec


def write_shot_spec(path: str | Path, spec: dict[str, Any]) -> Path:
    return write_json(path, spec)
