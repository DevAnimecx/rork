from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from rork.spec import SpecError, load_project
from rork.util import read_text, write_text


def test_aurora_project_loads(project):
    s = project.summary()
    assert s["name"] == "aurora-headphones"
    assert s["feel"] == "luxury"
    assert (s["format"]["width"], s["format"]["height"], s["format"]["fps"], s["format"]["duration"]) == (1920, 1080, 24, 10.0)
    assert s["frames"] == 240
    assert s["aspects"] == ["16x9", "9x16"]
    assert [sh["id"] for sh in s["shots"]] == ["reveal", "detail", "orbit", "signature"]
    assert [sh["start_frame"] for sh in s["shots"]] == [0, 60, 120, 180]
    assert [sh["frames"] for sh in s["shots"]] == [60, 60, 60, 60]
    assert project.shot_start_time("orbit") == 5.0
    assert project.total_frames == 240
    assert project.warnings == []


def test_shot_lookup_and_titles(project):
    shot = project.shot("signature")
    assert shot["frames"] == 60
    titles = project.shot_titles("signature")
    assert [t["id"] for t in titles] == ["wordmark", "rule", "tagline", "micro"]
    assert all("shot" in t for t in project.all_titles())
    with pytest.raises(SpecError):
        project.shot("nope")


def test_shot_camera_validation_and_defaults(project):
    for shot in project.shots:
        cam = shot["camera"]
        assert {"az", "el", "dist"} <= set(cam["start"])
        assert {"fov", "target"} <= set(cam["start"])
        assert cam["fstop"] >= 0
        assert len(shot["lights"]) >= 5
    reveal = project.shot("reveal")
    assert reveal["product"]["spin_start"] == 14


def _write_project(root: Path, data: dict) -> Path:
    d = root / "projects" / "tmp-test"
    d.mkdir(parents=True, exist_ok=True)
    base = {
        "name": "tmp-test",
        "format": {"width": 1920, "height": 1080, "fps": 24, "duration": 2.0},
        "shots": [
            {
                "id": "one",
                "frames": 48,
                "camera": {"start": {"az": 0, "el": 5, "dist": 1.0, "fov": 30, "target": [0, 0, 0.13]}},
                "lights": [{"name": "key", "energy": 10}],
            }
        ],
    }
    (d / "rork.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    return d


def _tmp_config(tmp_workspace):
    return tmp_workspace[1]


def test_frame_sum_mismatch_raises(tmp_workspace):
    root, cfg = tmp_workspace
    _write_project(root, {
        "name": "tmp-test",
        "format": {"width": 1920, "height": 1080, "fps": 24, "duration": 2.0},
        "shots": [{
            "id": "one", "frames": 47,
            "camera": {"start": {"az": 0, "el": 5, "dist": 1.0, "fov": 30, "target": [0, 0, 0.13]}},
            "lights": [{"name": "key", "energy": 10}],
        }],
    })
    with pytest.raises(SpecError, match="shots sum to 47 frames"):
        load_project(cfg, "tmp-test")


def test_missing_geometry_and_bad_title(tmp_workspace):
    root, cfg = tmp_workspace
    _write_project(root, {
        "name": "tmp-test",
        "format": {"width": 1920, "height": 1080, "fps": 24, "duration": 2.0},
        "geometry": {"source": "missing.sculta"},
        "shots": [{
            "id": "one", "frames": 48,
            "camera": {"start": {"az": 0, "el": 5, "dist": 1.0, "fov": 30, "target": [0, 0, 0.13]}},
            "lights": [{"name": "key", "energy": 10}],
        }],
    })
    with pytest.raises(SpecError, match="geometry.source not found"):
        load_project(cfg, "tmp-test")
    _write_project(root, {
        "name": "tmp-test",
        "format": {"width": 1920, "height": 1080, "fps": 24, "duration": 2.0},
        "shots": [{
            "id": "one", "frames": 48,
            "camera": {"start": {"az": 0, "el": 5, "dist": 1.0, "fov": 30, "target": [0, 0, 0.13]}},
            "lights": [{"name": "key", "energy": 10}],
            "titles": [{"id": "t", "type": "text", "text": "hi", "font": "comic-sans"}],
        }],
    })
    with pytest.raises(SpecError, match="unknown font"):
        load_project(cfg, "tmp-test")


def test_camera_defaults_filled_from_feel(tmp_workspace):
    root, cfg = tmp_workspace
    _write_project(root, {
        "name": "tmp-test",
        "feel": "energetic",
        "format": {"width": 1920, "height": 1080, "fps": 24, "duration": 2.0},
        "shots": [{
            "id": "one", "frames": 48,
            "camera": {"start": {"az": 0, "el": 5, "dist": 1.0}, "end": {"az": 4, "el": 6, "dist": 0.9}},
            "lights": [{"name": "key", "energy": 10}],
        }],
    })
    p = load_project(cfg, "tmp-test")
    cam = p.shot("one")["camera"]
    assert cam["start"]["fov"] == p.feel["camera"]["default_fov"] == 34
    assert cam["end"]["fov"] == 34
    assert cam["end"]["target"] == [0.0, 0.0, 0.13]
    assert "fstop" in cam and "ease" in cam
    assert p.feel["name"] == "energetic"


def test_project_name_must_be_slug(tmp_workspace):
    root, cfg = tmp_workspace
    pdir = _write_project(root, {
        "name": "Bad Name!",
        "format": {"width": 1920, "height": 1080, "fps": 24, "duration": 2.0},
        "shots": [{
            "id": "one", "frames": 48,
            "camera": {"start": {"az": 0, "el": 5, "dist": 1.0, "fov": 30, "target": [0, 0, 0.13]}},
            "lights": [{"name": "key", "energy": 10}],
        }],
    })
    with pytest.raises(SpecError, match="lowercase slug"):
        load_project(cfg, pdir)
