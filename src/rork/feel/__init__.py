"""Feel Engine — executable creative-direction presets.

A preset is YAML that Rork actually executes: it feeds Blender colour
management, the finishing grade, typography defaults, score synthesis and
mastering.  Presets can `extends` another preset and projects can override
individual keys under `feel_overrides` in rork.yaml.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml

from ..util import RorkError, read_text

PRESETS_DIR = Path(__file__).resolve().parent / "presets"

REQUIRED_SECTIONS = ("name", "mood", "camera", "look", "grade", "typography", "palette", "audio")
_TEMPLATES = ("{name}.yaml", "{name}.yml", "{name}")


class FeelError(RorkError):
    pass


def list_presets(presets_dir: Path | None = None) -> list[str]:
    d = presets_dir or PRESETS_DIR
    names = sorted(p.stem for p in d.glob("*.yaml")) + sorted(p.stem for p in d.glob("*.yml"))
    return sorted(set(names))


def deep_merge(base: Any, override: Any) -> Any:
    """Recursively merge mappings; lists and scalars are replaced by the override."""
    if isinstance(base, dict) and isinstance(override, dict):
        out = copy.deepcopy(base)
        for k, v in override.items():
            out[k] = deep_merge(out.get(k), v) if k in out else copy.deepcopy(v)
        return out
    return copy.deepcopy(override)


def _load_raw(name_or_path: str | Path, presets_dir: Path | None = None, _seen: tuple[str, ...] = ()) -> dict[str, Any]:
    p = Path(name_or_path)
    if not p.exists():
        d = presets_dir or PRESETS_DIR
        found = None
        for tpl in _TEMPLATES:
            cand = d / tpl.format(name=name_or_path)
            if cand.exists():
                found = cand
                break
        if found is None:
            raise FeelError(
                f"feel preset '{name_or_path}' not found; available: {', '.join(list_presets(presets_dir))}"
            )
        p = found
    key = str(p.resolve())
    if key in _seen:
        raise FeelError(f"circular feel preset inheritance: {' -> '.join([*_seen, key])}")
    data = yaml.safe_load(read_text(p)) or {}
    if not isinstance(data, dict):
        raise FeelError(f"feel preset {p} must be a YAML mapping")
    parent = data.get("extends")
    if parent:
        base = _load_raw(parent, presets_dir=p.parent, _seen=(*_seen, key))
        data = deep_merge(base, {k: v for k, v in data.items() if k != "extends"})
        data["extends"] = parent
    data.setdefault("name", p.stem)
    return data


def load_preset(name_or_path: str | Path, presets_dir: Path | None = None) -> dict[str, Any]:
    preset = _load_raw(name_or_path, presets_dir=presets_dir)
    validate_preset(preset)
    return preset


def validate_preset(preset: dict[str, Any]) -> None:
    missing = [k for k in REQUIRED_SECTIONS if k not in preset]
    if missing:
        raise FeelError(f"feel preset '{preset.get('name', '?')}' missing sections: {', '.join(missing)}")
    grade = preset["grade"]
    for key in ("contrast", "saturation", "bloom", "vignette", "grain"):
        if key not in grade:
            raise FeelError(f"feel preset '{preset['name']}' grade missing '{key}'")
    look = preset["look"]
    for key in ("view_transform", "look", "exposure"):
        if key not in look:
            raise FeelError(f"feel preset '{preset['name']}' look missing '{key}'")


def resolve_feel(project_feel: str | dict[str, Any] | None, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Resolve a project's `feel` declaration to a complete executable preset."""
    if project_feel is None:
        project_feel = "luxury"
    if isinstance(project_feel, str):
        preset = load_preset(project_feel)
    elif isinstance(project_feel, dict):
        spec = dict(project_feel)
        base_name = spec.pop("preset", spec.pop("name", "luxury"))
        base = load_preset(base_name)
        preset = deep_merge(base, spec)
        preset["name"] = base["name"] if not spec.get("name") else spec["name"]
    else:
        raise FeelError("project `feel` must be a preset name or a mapping with `preset`")
    if overrides:
        preset = deep_merge(preset, overrides)
    validate_preset(preset)
    return preset


def feel_to_grade(feel: dict[str, Any]) -> dict[str, Any]:
    """Extract the finishing grade dict (deep copy, safe to JSON-serialise)."""
    grade = copy.deepcopy(feel["grade"])
    grade.setdefault("fade_in_s", 0.0)
    grade.setdefault("fade_out_s", 0.0)
    return grade
