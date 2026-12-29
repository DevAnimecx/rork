from __future__ import annotations

import pytest

from rork.config import Config
from rork.pipeline import (
    TARGETS,
    Pipeline,
    achieve,
    audio_master_spec,
    audio_spec,
    scrim_value,
    vertical_focus,
)
from rork.spec import load_project
from rork.util import RorkError


def test_plan_rows_and_statuses(project):
    pipe = Pipeline(project)
    rows = pipe.plan()
    stages = [r["stage"] for r in rows]
    for expected in ("geometry", "condition", "motion", "audio", "titles", "lookdev",
                     "shots[preview]", "shots[animatic]", "shots[final]",
                     "styleframes", "animatic", "colab", "local-final"):
        assert expected in stages
    for row in rows:
        assert set(row) == {"stage", "status", "detail"}
        assert row["status"] in ("hit", "miss", "always", "miss (force)")
        assert row["detail"]
    by = {r["stage"]: r for r in rows}
    assert by["titles"]["status"] == "always"
    assert "96 spp" in by["shots[final]"]["detail"]
    assert "96" in by["local-final"]["detail"] and "OPTIONAL" in by["local-final"]["detail"]
    assert "one-cell notebook" in by["colab"]["detail"]


def test_plan_force_never_reports_hit(project):
    rows = Pipeline(project, force=True).plan()
    assert all(r["status"] != "hit" for r in rows)
    assert any(r["status"] == "miss (force)" for r in rows)


def test_achieve_plan_result_shape(config):
    res = achieve(config, "aurora-headphones", "plan")
    assert res["ok"] is True and res["project"] == "aurora-headphones"
    assert res["target"] == "plan" and res["force"] is False
    assert res["summary"]["frames"] == 240 and res["summary"]["aspects"] == ["16x9", "9x16"]
    assert len(res["plan"]) >= 10
    assert "stages" not in res
    assert res["log"] == [] and isinstance(res["elapsed_s"], float)
    with pytest.raises(RorkError, match="unknown target"):
        achieve(config, "aurora-headphones", "nope")


def test_targets_mapping():
    assert TARGETS["plan"] == ()
    assert TARGETS["local-final"] == ("final",)
    assert TARGETS["all"] == ("assets", "audio", "titles", "lookdev", "styleframes", "animatic", "colab")
    assert set(TARGETS["all"]) <= set(TARGETS) - {"all", "plan", "local-final"}
    assert "local-final" not in TARGETS["all"]


def test_project_helpers(project):
    assert vertical_focus(project, project.shot("reveal")) == 0.535
    assert vertical_focus(project, project.shot("detail")) == 0.5
    spec = audio_spec(project)
    assert spec["preset"] == "aurora_pulse" and spec["bpm"] == 120
    assert spec["duration"] == 10.0 and spec["sample_rate"] == 48000 and spec["seed"] == 20261229
    assert audio_master_spec(project) == {"target_lufs": -14.0, "true_peak": -1.5}
    assert scrim_value(project) == pytest.approx(0.30)
    stills = Pipeline(project)._preview_stills()
    assert stills == {"reveal": [6, 57], "detail": [26, 44], "orbit": [32, 58], "signature": [46, 58]}


def test_shot_specs_per_mode(project):
    pipe = Pipeline(project)
    reveal = project.shot("reveal")
    prev = pipe._shot_spec(reveal, "preview")
    ani = pipe._shot_spec(reveal, "animatic")
    fin = pipe._shot_spec(reveal, "final")
    assert (prev["width"], prev["height"], prev["samples"]) == (960, 540, 20)
    assert (ani["width"], ani["height"], ani["samples"]) == (480, 270, 6)
    assert (fin["width"], fin["height"], fin["samples"]) == (1920, 1080, 96)
    assert fin["frame_count"] == 60 and fin["fps"] == 24
    assert fin["view_transform"] == "AgX" and fin["look"] == "AgX - Medium High Contrast"
    assert fin["asset"] == "../../assets/conditioned.glb"
    assert fin["out_dir"] == "../../final/raw/reveal"
    assert fin["world"]["strength"] == 0.38
    assert prev["exposure"] == pytest.approx(0.15)
    sig = pipe._shot_spec(project.shot("signature"), "final")
    assert sig["exposure"] == pytest.approx(0.12)  # per-shot look override
    assert len(sig["lights"]) == 6 and len(sig["bokeh"]) == 7
    orb = pipe._shot_spec(project.shot("orbit"), "final")
    assert orb["exposure"] == pytest.approx(0.20)


def test_preview_stills_clamped_for_short_shots(tmp_workspace):
    root, cfg = tmp_workspace
    d = root / "projects" / "aurora-headphones"
    text = (d / "rork.yaml").read_text(encoding="utf-8")
    # shrink every shot's frame count so still frames 57/58 exceed the shot length
    import re

    text2 = re.sub(r"(?m)^(\s+frames:\s*)60\s*$", r"\g<1>10", text)
    text2 = re.sub(r"(?m)^(\s+duration:\s*)10\.0\s*$", r"\g<1>1.6667", text2)
    (d / "rork.yaml").write_text(text2, encoding="utf-8")
    p = load_project(cfg, "aurora-headphones")
    stills = Pipeline(p)._preview_stills()
    assert stills["reveal"] == [6, 9]
    assert stills["detail"] == [9]      # both clamp to the last frame, deduplicated
    assert stills["orbit"] == [9]
    assert stills["signature"] == [9]


def test_code_fingerprint_is_stable(project):
    pipe = Pipeline(project)
    a = pipe.code_fp()
    b = pipe.code_fp()
    assert a == b and len(a) == 64
