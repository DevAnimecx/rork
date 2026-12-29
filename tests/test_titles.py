from __future__ import annotations

from pathlib import Path

from PIL import Image

from rork.spec import load_project
from rork.titles import (
    aspect_size,
    build_titles,
    load_font,
    parse_color,
    render_line_png,
    render_text_png,
    resolve_item,
)


def test_aspect_size_and_parse_color():
    assert aspect_size("16x9", 1920, 1080) == (1920, 1080)
    assert aspect_size("9x16", 1920, 1080) == (1080, 1920)
    assert parse_color("#c9a15e") == (201, 161, 94, 255)
    assert parse_color("#fff") == (255, 255, 255, 255)
    assert parse_color([255, 0, 10]) == (255, 0, 10, 255)


def test_resolve_item_merges_style_and_vertical(project):
    feel = project.feel
    orbit = project.shot("orbit")
    land = resolve_item(orbit["titles"][0], "16x9", feel, 1920, 1080)
    vert = resolve_item(orbit["titles"][0], "9x16", feel, 1080, 1920)
    assert land.get("visible", True) is True  # features_1 shown in 16:9 …
    assert vert["visible"] is False  # … hidden in 9:16 via `vertical` override
    wordmark_land = resolve_item(project.shot("signature")["titles"][0], "16x9", feel, 1920, 1080)
    wordmark_vert = resolve_item(project.shot("signature")["titles"][0], "9x16", feel, 1080, 1920)
    assert wordmark_land["font"] == "lato-light" and wordmark_land["color"] == "#f2e9da"
    assert wordmark_vert["size"] == 38 and wordmark_vert["y"] == 0.668
    # accent style from luxury preset
    tag_land = resolve_item(project.shot("signature")["titles"][2], "16x9", feel, 1920, 1080)
    assert tag_land["font"] == "cormorant-italic" and tag_land["size"] == 66
    # tracking computed from tracking_em when absent
    eyebrow = resolve_item(project.shot("detail")["titles"][0], "16x9", feel, 1920, 1080)
    assert eyebrow["tracking"] == 5.0  # explicit in yaml


def test_build_titles_all_aspects(tmp_workspace):
    root, cfg = tmp_workspace
    p = load_project(cfg, "aurora-headphones")
    man = build_titles(p)
    out = p.build_dir / "titles"
    assert (out / "manifest.json").exists()
    assert set(man["aspects"]) == {"16x9", "9x16"}
    land = man["aspects"]["16x9"]
    vert = man["aspects"]["9x16"]
    assert land["width"] == 1920 and land["height"] == 1080
    assert vert["width"] == 1080 and vert["height"] == 1920
    assert len(land["shots"]["reveal"]) == 2
    assert len(land["shots"]["orbit"]) == 6
    assert [e["id"] for e in vert["shots"]["orbit"]] == ["features_vertical"]
    assert len(vert["shots"]["signature"]) == 4
    total = sum(len(v) for a in man["aspects"].values() for v in a["shots"].values())
    assert total == 23
    # every referenced file exists with the right dimensions
    for aspect, info in man["aspects"].items():
        for entries in info["shots"].values():
            for e in entries:
                f = out / e["file"]
                assert f.exists() and f.stat().st_size > 500
                with Image.open(f) as im:
                    assert im.size == (info["width"], info["height"])
                    assert im.mode == "RGBA"
                assert 0.0 <= e["start"] < e["end"]
    # stagger order in orbit 16:9
    starts = {e["id"]: e["start"] for e in land["shots"]["orbit"]}
    assert starts["feature_1"] < starts["feature_2"] < starts["feature_3"]


def test_render_helpers_direct(tmp_workspace):
    root, cfg = tmp_workspace
    p = load_project(cfg, "aurora-headphones")
    fonts = cfg.fonts_dir
    font = load_font(fonts, "cormorant-light", 48)
    assert font.getlength("AURORA") > 0
    img = render_text_png(
        {"id": "x", "text": "Hello\nWorld", "font": "lato-light", "size": 40, "x": 0.5, "y": 0.5, "align": "center",
         "backdrop": {"edge": "bottom", "extent": 0.3, "alpha": 0.5}},
        p.feel, fonts, 640, 360, root / "t.png",
    )
    with Image.open(img) as im:
        assert im.size == (640, 360) and im.mode == "RGBA"
        alpha = im.getchannel("A")
        assert alpha.getextrema()[1] > 100
    line = render_line_png(
        {"id": "r", "type": "line", "x": 0.5, "y": 0.5, "length": 0.2, "thickness": 4},
        p.feel, fonts, 640, 360, root / "l.png",
    )
    with Image.open(line) as im:
        assert im.mode == "RGBA"
        assert im.getchannel("A").getextrema()[1] > 0
