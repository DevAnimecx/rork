"""Project specification loader and validator (projects/<name>/rork.yaml)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .config import Config
from .feel import FeelError, resolve_feel
from .util import RorkError, read_text

SUPPORTED_ASPECTS = ("16x9", "9x16")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


class SpecError(RorkError):
    pass


@dataclass
class Project:
    config: Config
    root: Path
    data: dict[str, Any] = field(default_factory=dict)
    feel: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    # -- identity ----------------------------------------------------------
    @property
    def name(self) -> str:
        return str(self.data["name"])

    @property
    def slug(self) -> str:
        return re.sub(r"[^a-z0-9]+", "_", self.name.lower()).strip("_")

    @property
    def title(self) -> str:
        return str(self.data.get("title", self.name))

    @property
    def fmt(self) -> dict[str, Any]:
        return self.data["format"]

    @property
    def width(self) -> int:
        return int(self.fmt["width"])

    @property
    def height(self) -> int:
        return int(self.fmt["height"])

    @property
    def fps(self) -> int:
        return int(self.fmt["fps"])

    @property
    def duration(self) -> float:
        return float(self.fmt["duration"])

    @property
    def total_frames(self) -> int:
        return int(round(self.duration * self.fps))

    @property
    def shots(self) -> list[dict[str, Any]]:
        return list(self.data["shots"])

    @property
    def build_dir(self) -> Path:
        return self.config.project_build_dir(self.name)

    @property
    def aspects(self) -> list[str]:
        aspects = self.data.get("outputs", {}).get("aspects") or self.feel.get("social", {}).get("default_aspects") or ["16x9"]
        return [a for a in aspects if a in SUPPORTED_ASPECTS]

    def path(self, value: str) -> Path:
        p = Path(value)
        return p if p.is_absolute() else (self.root / p)

    # -- shots -------------------------------------------------------------
    def shot(self, shot_id: str) -> dict[str, Any]:
        for s in self.shots:
            if s["id"] == shot_id:
                return s
        raise SpecError(f"unknown shot '{shot_id}' in project {self.name}")

    def shot_frame_count(self, shot_id: str) -> int:
        return int(self.shot(shot_id)["frames"])

    def shot_start_frame(self, shot_id: str) -> int:
        start = 0
        for s in self.shots:
            if s["id"] == shot_id:
                return start
            start += int(s["frames"])
        raise SpecError(f"unknown shot '{shot_id}'")

    def shot_start_time(self, shot_id: str) -> float:
        return self.shot_start_frame(shot_id) / self.fps

    def shot_titles(self, shot_id: str) -> list[dict[str, Any]]:
        return list(self.shot(shot_id).get("titles", []) or [])

    def all_titles(self) -> list[dict[str, Any]]:
        out = []
        for s in self.shots:
            for t in s.get("titles", []) or []:
                item = dict(t)
                item["shot"] = s["id"]
                out.append(item)
        return out

    # -- sub-specs ---------------------------------------------------------
    def section(self, key: str) -> dict[str, Any]:
        val = self.data.get(key)
        return val if isinstance(val, dict) else {}

    def summary(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "root": str(self.root),
            "feel": self.feel.get("name"),
            "format": {"width": self.width, "height": self.height, "fps": self.fps, "duration": self.duration},
            "frames": self.total_frames,
            "aspects": self.aspects,
            "shots": [
                {
                    "id": s["id"],
                    "frames": int(s["frames"]),
                    "start_frame": self.shot_start_frame(s["id"]),
                    "start_s": round(self.shot_start_time(s["id"]), 3),
                    "gloss": s.get("gloss", ""),
                    "titles": len(s.get("titles", []) or []),
                }
                for s in self.shots
            ],
        }


def list_projects(config: Config) -> list[str]:
    if not config.projects_dir.exists():
        return []
    return sorted(p.parent.name for p in config.projects_dir.glob("*/rork.yaml"))


def load_project(config: Config, name_or_path: str | Path) -> Project:
    candidate = Path(name_or_path)
    if candidate.exists() and candidate.is_dir():
        root = candidate.expanduser().resolve()
    elif candidate.exists() and candidate.name in ("rork.yaml", "rork.yml"):
        root = candidate.expanduser().resolve().parent
    else:
        root = config.project_dir(str(name_or_path))
    spec_path = root / "rork.yaml"
    if not spec_path.exists():
        spec_path = root / "rork.yml"
    if not spec_path.exists():
        available = ", ".join(list_projects(config)) or "(none)"
        raise SpecError(f"project '{name_or_path}' not found (no rork.yaml). Available: {available}")
    data = yaml.safe_load(read_text(spec_path))
    if not isinstance(data, dict):
        raise SpecError(f"{spec_path} must contain a YAML mapping")
    warnings: list[str] = []

    # --- feel resolution ------------------------------------------------
    feel_decl = data.get("feel", "luxury")
    feel_overrides = data.get("feel_overrides") or {}
    try:
        feel = resolve_feel(feel_decl, feel_overrides)
    except FeelError as exc:
        raise SpecError(str(exc)) from exc

    # --- format & shots validation ----------------------------------------
    _require(data, ("name", "format", "shots"), "project")
    if not _ID_RE.match(str(data["name"])):
        raise SpecError(f"project name '{data['name']}' must be lowercase slug (a-z, 0-9, -, _)")
    fmt = data["format"]
    if not isinstance(fmt, dict):
        raise SpecError("format must be a mapping")
    _require(fmt, ("width", "height", "fps", "duration"), "format")
    for k in ("width", "height", "fps"):
        if not isinstance(fmt[k], int) or fmt[k] <= 0:
            raise SpecError(f"format.{k} must be a positive integer")
    if float(fmt["duration"]) <= 0:
        raise SpecError("format.duration must be positive")

    shots = data["shots"]
    if not isinstance(shots, list) or not shots:
        raise SpecError("shots must be a non-empty list")
    seen: set[str] = set()
    total = 0
    for i, shot in enumerate(shots):
        if not isinstance(shot, dict):
            raise SpecError(f"shots[{i}] must be a mapping")
        sid = shot.get("id")
        if not isinstance(sid, str) or not _ID_RE.match(sid):
            raise SpecError(f"shots[{i}].id must be a lowercase slug")
        if sid in seen:
            raise SpecError(f"duplicate shot id '{sid}'")
        seen.add(sid)
        frames = shot.get("frames")
        if not isinstance(frames, int) or frames <= 0:
            raise SpecError(f"shot '{sid}': frames must be a positive integer")
        total += frames
        _validate_camera(shot, sid, feel)
        lights = shot.get("lights")
        if not isinstance(lights, list) or not lights:
            raise SpecError(f"shot '{sid}': lights must be a non-empty list")
        for li, light in enumerate(lights):
            if not isinstance(light, dict) or "name" not in light:
                raise SpecError(f"shot '{sid}': lights[{li}] needs a name")
            if "energy" not in light:
                raise SpecError(f"shot '{sid}': light '{light.get('name')}' needs energy")
        if "product" in shot and not isinstance(shot["product"], dict):
            raise SpecError(f"shot '{sid}': product must be a mapping")
        if "titles" in shot:
            if not isinstance(shot["titles"], list):
                raise SpecError(f"shot '{sid}': titles must be a list")
            tids: set[str] = set()
            for ti, title in enumerate(shot["titles"]):
                if not isinstance(title, dict):
                    raise SpecError(f"shot '{sid}': titles[{ti}] must be a mapping")
                tid = title.get("id")
                if not tid or not _ID_RE.match(str(tid)):
                    raise SpecError(f"shot '{sid}': titles[{ti}].id must be a slug")
                if tid in tids:
                    raise SpecError(f"shot '{sid}': duplicate title id '{tid}'")
                tids.add(tid)
                kind = title.get("type", "text")
                if kind not in ("text", "line"):
                    raise SpecError(f"shot '{sid}': title '{tid}' has unknown type '{kind}'")
                if kind == "text" and not title.get("text"):
                    raise SpecError(f"shot '{sid}': title '{tid}' needs text")
                if title.get("font") and title["font"] not in ("lato-light", "lato-regular", "lato-bold",
                                                               "cormorant-light", "cormorant-regular", "cormorant-medium",
                                                               "cormorant-italic"):
                    raise SpecError(f"shot '{sid}': title '{tid}' unknown font '{title['font']}'")

    expected = int(round(float(fmt["duration"]) * int(fmt["fps"])))
    if total != expected:
        raise SpecError(
            f"shots sum to {total} frames but format.duration*fps = {float(fmt['duration'])}*{fmt['fps']} = {expected}"
        )

    # --- outputs ----------------------------------------------------------
    outputs = data.get("outputs") or {}
    aspects = outputs.get("aspects") or feel.get("social", {}).get("default_aspects") or ["16x9"]
    for a in aspects:
        if a not in SUPPORTED_ASPECTS:
            raise SpecError(f"outputs.aspects contains unsupported aspect '{a}' (supported: {', '.join(SUPPORTED_ASPECTS)})")

    # --- referenced source scripts ---------------------------------------
    geo = data.get("geometry") or {}
    if geo.get("source") and not (root / geo["source"]).exists():
        raise SpecError(f"geometry.source not found: {root / geo['source']}")
    cond = data.get("condition") or {}
    if cond.get("script") and not (root / cond["script"]).exists():
        raise SpecError(f"condition.script not found: {root / cond['script']}")
    motion = data.get("motion") or {}
    if motion.get("script") and not (root / motion["script"]).exists():
        raise SpecError(f"motion.script not found: {root / motion['script']}")
    if not geo.get("source"):
        warnings.append("no geometry.source configured; pipeline will skip geometry/conditioning")

    return Project(config=config, root=root, data=data, feel=feel, warnings=warnings)


def _require(mapping: dict[str, Any], keys: tuple[str, ...], where: str) -> None:
    missing = [k for k in keys if k not in mapping]
    if missing:
        raise SpecError(f"{where}: missing required key(s): {', '.join(missing)}")


def _validate_camera(shot: dict[str, Any], sid: str, feel: dict[str, Any]) -> None:
    cam = shot.get("camera")
    if not isinstance(cam, dict):
        raise SpecError(f"shot '{sid}': camera mapping is required")
    start = cam.get("start")
    if not isinstance(start, dict):
        raise SpecError(f"shot '{sid}': camera.start is required")
    end = cam.get("end", start)
    cam_defaults = feel.get("camera", {})
    for label, vec in (("start", start), ("end", end)):
        if not isinstance(vec, dict):
            raise SpecError(f"shot '{sid}': camera.{label} must be a mapping")
        for k in ("az", "el", "dist"):
            if k not in vec:
                raise SpecError(f"shot '{sid}': camera.{label}.{k} is required")
        if float(vec["dist"]) <= 0.01:
            raise SpecError(f"shot '{sid}': camera.{label}.dist must be > 0.01 m")
    for k in ("fov", "target"):
        if k not in start:
            if k == "fov" and "default_fov" in cam_defaults:
                start[k] = cam_defaults["default_fov"]
            elif k == "target":
                start[k] = [0.0, 0.0, 0.13]
            else:
                raise SpecError(f"shot '{sid}': camera.start.{k} is required")
        if k not in end:
            end[k] = start[k]
    if "fstop" not in cam and "default_fstop" in cam_defaults:
        cam["fstop"] = cam_defaults["default_fstop"]
    if "ease" not in cam and "default_ease" in cam_defaults:
        cam["ease"] = cam_defaults["default_ease"]
    if not isinstance(cam.get("fstop", 0), (int, float)) or float(cam.get("fstop", 0)) < 0:
        raise SpecError(f"shot '{sid}': camera.fstop must be >= 0")
