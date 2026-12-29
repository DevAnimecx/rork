from __future__ import annotations

import json
from pathlib import Path

import pytest

from rork.feel import (
    FeelError,
    deep_merge,
    feel_to_grade,
    list_presets,
    load_preset,
    resolve_feel,
    validate_preset,
)
from rork.util import (
    RorkError,
    canonical_json,
    find_root,
    read_json,
    read_text,
    run,
    sha256_json,
    sha256_text,
    strip_bom,
    write_json,
    write_text,
    write_text_for_engine,
)


# --------------------------------------------------------------------------- #
# util
# --------------------------------------------------------------------------- #
def test_write_text_never_writes_bom_and_strips_existing(tmp_path: Path):
    p = tmp_path / "script.jolt"
    write_text(p, "\ufeffimport('a.glb')")
    assert p.read_bytes()[:3] != b"\xef\xbb\xbf"
    assert read_text(p).startswith("import")
    assert strip_bom("\ufeffhello") == "hello"


def test_write_text_for_engine_removes_bom(tmp_path: Path):
    p = tmp_path / "x.sculta"
    p.write_bytes(b"\xef\xbb\xbf" + "box(size=1)".encode("utf-8"))
    text = read_text(p)
    write_text_for_engine(p, text)
    assert not p.read_bytes().startswith(b"\xef\xbb\xbf")
    assert p.read_text(encoding="utf-8") == "box(size=1)"


def test_json_and_hash_helpers(tmp_path: Path):
    p = tmp_path / "a.json"
    write_json(p, {"b": 1, "a": [1, 2]})
    assert read_json(p) == {"b": 1, "a": [1, 2]}
    assert canonical_json({"b": 1, "a": 2}) == '{"a":2,"b":1}'
    assert sha256_json({"a": 1}) == sha256_text('{"a":1}')
    assert len(sha256_text("rork")) == 64


def test_run_success_and_error(tmp_path: Path, root: Path):
    res = run([str(root / ".venv" / "Scripts" / "python.exe"), "-c", "print('hi')"])
    assert res.returncode == 0
    assert "hi" in res.stdout
    log = tmp_path / "run.log"
    res = run([str(root / ".venv" / "Scripts" / "python.exe"), "-c", "print('logged')"], log_path=log)
    assert "logged" in log.read_text(encoding="utf-8")
    with pytest.raises(RorkError):
        run([str(root / ".venv" / "Scripts" / "python.exe"), "-c", "import sys; sys.exit(3)"])


def test_find_root(root: Path):
    assert find_root(root) == root
    assert find_root(root / "src" / "rork") == root


# --------------------------------------------------------------------------- #
# feel engine
# --------------------------------------------------------------------------- #
def test_all_presets_load_and_validate():
    names = list_presets()
    assert {"luxury", "energetic", "editorial", "minimal"} <= set(names)
    for name in names:
        preset = load_preset(name)
        assert preset["name"] == name
        for section in ("mood", "camera", "look", "grade", "scene", "typography", "palette", "audio", "social"):
            assert section in preset, f"{name} missing {section}"
        grade = preset["grade"]
        for key in ("contrast", "saturation", "bloom", "vignette", "grain"):
            assert key in grade


def test_extends_inheritance_minimal_from_luxury():
    lux = load_preset("luxury")
    mini = load_preset("minimal")
    # `minimal` extends `luxury`: untouched keys are inherited, overrides win
    assert mini["extends"] == "luxury"
    assert mini["typography"]["label"]["font"] == lux["typography"]["label"]["font"] == "lato-regular"
    assert mini["typography"]["label"]["color"] != lux["typography"]["label"]["color"]
    assert mini["typography"]["wordmark"] != lux["typography"]["wordmark"]
    assert mini["look"]["view_transform"] == lux["look"]["view_transform"] == "AgX"
    assert mini["grade"]["contrast"] != lux["grade"]["contrast"]
    assert mini["social"] == lux["social"]
    # `editorial` extends `luxury` too, and can be named "creative"
    edi = load_preset("editorial")
    assert edi["typography"]["label"]["font"] == lux["typography"]["label"]["font"] == "lato-regular"
    assert edi["camera"]["default_fov"] == 28


def test_resolve_feel_with_mapping_and_overrides():
    preset = resolve_feel({"preset": "luxury", "grade": {"contrast": 1.2}}, {"grade": {"grain": {"strength": 0.02}}})
    assert preset["name"] == "luxury"
    assert preset["grade"]["contrast"] == 1.2
    assert preset["grade"]["grain"]["strength"] == 0.02
    assert preset["grade"]["grain"]["radius"] if "radius" in preset["grade"]["grain"] else True
    grade = feel_to_grade(preset)
    assert grade["fade_in_s"] == 0.32 and grade["fade_out_s"] == 0.42
    # deep copy: mutating the grade must not touch the preset
    grade["contrast"] = 9.0
    assert preset["grade"]["contrast"] == 1.2


def test_deep_merge_and_validation_errors():
    merged = deep_merge({"a": {"b": 1, "c": [1, 2]}, "keep": 1}, {"a": {"c": [3]}})
    assert merged == {"a": {"b": 1, "c": [3]}, "keep": 1}
    with pytest.raises(FeelError):
        load_preset("does-not-exist")
    with pytest.raises(FeelError):
        validate_preset({"name": "broken"})
    bad = load_preset("luxury")
    del bad["grade"]["bloom"]
    with pytest.raises(FeelError):
        validate_preset(bad)
