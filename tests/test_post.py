from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from rork.feel import feel_to_grade
from rork.post import (
    add_grain,
    aspect_dims,
    composite_overlays,
    contact_sheet,
    crop_vertical,
    grade_array,
    overlay_alpha,
    process_plate,
    process_shot,
    render_still,
)


def _plate(w: int = 320, h: int = 180, color=(90, 70, 50)):
    arr = np.zeros((h, w, 3), dtype=np.uint8)
    arr[:, :] = color
    # bright center + darker edges so grading/bloom/crop are observable
    arr[h // 4 : 3 * h // 4, w // 3 : 2 * w // 3] = (200, 160, 110)
    return Image.fromarray(arr, "RGB")


def test_grade_array_changes_look_and_clips():
    rgb = np.random.default_rng(1).random((16, 16, 3)).astype(np.float32)
    grade = feel_to_grade({"grade": {"contrast": 1.1, "saturation": 1.2, "lift": [0.01, 0, 0], "shadows_tint": [0.9, 1.0, 1.1], "highlights_tint": [1.1, 1.0, 0.9]}})
    out = grade_array(rgb, grade)
    assert out.shape == rgb.shape and out.dtype == np.float32
    assert out.min() >= 0.0 and out.max() <= 1.0
    assert not np.allclose(out, rgb)


def test_overlay_alpha_fade_and_rise():
    ov = {"start": 0.5, "end": 2.0, "fade_in": 0.5, "fade_out": 0.5, "rise": 20}
    assert overlay_alpha(ov, 0.0) == (0.0, 0)
    assert overlay_alpha(ov, 0.49) == (0.0, 0)
    a, dy = overlay_alpha(ov, 0.75)  # halfway through fade-in
    assert abs(a - 0.5) < 1e-6 and 0 < dy < 20
    a, dy = overlay_alpha(ov, 1.25)
    assert abs(a - 1.0) < 1e-6 and dy == 0
    a, _ = overlay_alpha(ov, 1.75)
    assert abs(a - 0.5) < 1e-6
    assert overlay_alpha(ov, 2.1)[0] == 0.0
    assert overlay_alpha({"start": 0, "end": 2, "fade_in": 0}, 0.0)[0] == 1.0


def test_crop_vertical_focus():
    plate = _plate(320, 180)
    a = crop_vertical(plate, 180, 320, focus=0.0)
    b = crop_vertical(plate, 180, 320, focus=1.0)
    assert a.size == (180, 320) and b.size == (180, 320)
    # with a left-white / right-black gradient the focus changes brightness
    arr = np.zeros((180, 320, 3), dtype=np.uint8)
    arr[:, :160] = 255
    g = Image.fromarray(arr, "RGB")
    left = np.asarray(crop_vertical(g, 180, 320, focus=0.0)).mean()
    right = np.asarray(crop_vertical(g, 180, 320, focus=1.0)).mean()
    assert left > right + 60


def test_aspect_dims():
    assert aspect_dims("16x9", 1920, 1080) == (1920, 1080)
    assert aspect_dims("9x16", 1920, 1080) == (1080, 1920)
    try:
        aspect_dims("4x3", 1920, 1080)
        assert False
    except ValueError:
        pass


def test_process_plate_aspects_fades_and_titles(tmp_path: Path):
    plate = _plate(320, 180)
    grade = feel_to_grade({"grade": {
        "contrast": 1.05, "saturation": 1.0, "bloom": {"strength": 0.2, "radius": 8, "threshold": 0.7},
        "vignette": {"strength": 0.3, "start": 0.4}, "grain": {"strength": 0.01},
        "fade_in_s": 0.5, "fade_out_s": 0.5, "scrim": 0.3, "pivot": 0.42,
    }})
    # overlay: red square PNG
    ov_dir = tmp_path / "titles"
    (ov_dir / "16x9").mkdir(parents=True)
    (ov_dir / "9x16").mkdir(parents=True)
    for aspect, dims in (("16x9", (1920, 1080)), ("9x16", (1080, 1920))):
        im = Image.new("RGBA", dims, (0, 0, 0, 0))
        im.paste((255, 0, 0, 255), (0, 0, 200, 200))
        im.save(ov_dir / aspect / "shot__box.png")
    overlays = [{"file": "16x9/shot__box.png", "start": 0.0, "end": 2.0, "fade_in": 0.0, "fade_out": 0.0, "rise": 0}]
    img = process_plate(plate, aspect="16x9", grade=grade, global_t=1.0, local_t=1.0, seed=5, overlays=overlays, titles_base=ov_dir)
    assert img.size == (1920, 1080)
    assert img.mode == "RGB"
    assert img.getpixel((10, 10))[0] > 200  # red overlay composited on top
    vert = process_plate(plate, aspect="9x16", grade=grade, global_t=1.0, local_t=1.0, seed=5)
    assert vert.size == (1080, 1920)
    # animatic-sized masters (960x540 / 540x960) receive the same 1920x1080 / 1080x1920
    # overlay PNGs scaled to the canvas (regression: alpha_composite "images do not match")
    small = process_plate(plate, aspect="16x9", grade=grade, global_t=1.0, local_t=1.0, seed=5,
                          overlays=overlays, titles_base=ov_dir, master_w=960, master_h=540)
    assert small.size == (960, 540)
    assert small.getpixel((5, 5))[0] > 200  # overlay scaled 0.5x → still covers top-left 100px
    vert_ov = [{"file": "9x16/shot__box.png", "start": 0.0, "end": 2.0, "fade_in": 0.0, "fade_out": 0.0, "rise": 24}]
    small_v = process_plate(plate, aspect="9x16", grade=grade, global_t=1.0, local_t=1.0, seed=5,
                            overlays=vert_ov, titles_base=ov_dir, master_w=960, master_h=540)
    assert small_v.size == (540, 960)
    assert small_v.getpixel((5, 5))[0] > 200
    # rise still shows up (scaled 0.5 → dy small but nonzero) and stays deterministic
    a0, dy0 = overlay_alpha(dict(vert_ov[0], fade_in=4.0), 1.0)
    assert 0 < dy0 <= 24
    # first frame fade-in darkens
    first = process_plate(plate, aspect="16x9", grade=grade, global_t=0.0, local_t=0.0, seed=5, is_first=True)
    mid = process_plate(plate, aspect="16x9", grade=grade, global_t=1.0, local_t=1.0, seed=5)
    assert np.asarray(first).mean() < np.asarray(mid).mean() * 0.2
    # last frame fade-out darkens
    last = process_plate(plate, aspect="16x9", grade=grade, global_t=1.99, local_t=0.99, seed=5, total_duration=2.0, is_last=True)
    assert np.asarray(last).mean() < np.asarray(mid).mean() * 0.2
    # deterministic for same seed
    again = process_plate(plate, aspect="16x9", grade=grade, global_t=1.0, local_t=1.0, seed=5, overlays=overlays, titles_base=ov_dir)
    assert np.array_equal(np.asarray(img), np.asarray(again))
    # per-shot fade-out uses the shot end, not film end
    g2 = dict(grade, shot_fade_out_s=0.5)
    near_end = process_plate(plate, aspect="16x9", grade=g2, global_t=1.9, local_t=0.9, seed=5, shot_start_s=1.0, shot_duration_s=1.0, total_duration=10.0)
    mid2 = process_plate(plate, aspect="16x9", grade=g2, global_t=1.2, local_t=0.2, seed=5, shot_start_s=1.0, shot_duration_s=1.0, total_duration=10.0)
    assert np.asarray(near_end).mean() < np.asarray(mid2).mean()


def test_process_shot_and_render_still_and_contact_sheet(tmp_path: Path):
    raw = tmp_path / "raw"
    raw.mkdir()
    rng = np.random.default_rng(42)
    for i in range(4):
        noise = rng.integers(0, 256, (180, 320, 3), dtype=np.uint8)
        Image.fromarray(noise, "RGB").save(raw / f"f_{i:04d}.png")
    grade = feel_to_grade({"grade": {
        "contrast": 1.0, "saturation": 1.0, "bloom": {"strength": 0.0}, "vignette": {"strength": 0.0},
        "grain": {"strength": 0.0}, "scrim": 0.0, "pivot": 0.42, "fade_in_s": 0.0, "fade_out_s": 0.0,
    }})
    out = tmp_path / "graded"
    rep = process_shot(
        aspect="16x9", raw_dir=raw, out_dir=out, frame_count=4, start_frame=8, fps=24, duration=2.0,
        grade=grade, overlays=[], titles_base=None, master_w=320, master_h=180,
    )
    assert rep["written"] == 4 and rep["skipped"] == 0
    assert sorted(p.name for p in out.glob("f_*.png")) == ["f_0008.png", "f_0009.png", "f_0010.png", "f_0011.png"]
    rep2 = process_shot(
        aspect="16x9", raw_dir=raw, out_dir=out, frame_count=4, start_frame=8, fps=24, duration=2.0,
        grade=grade, overlays=[], titles_base=None, master_w=320, master_h=180,
    )
    assert rep2["written"] == 0 and rep2["skipped"] == 4
    rep3 = process_shot(
        aspect="16x9", raw_dir=raw, out_dir=out, frame_count=4, start_frame=8, fps=24, duration=2.0,
        grade=grade, overlays=[], titles_base=None, master_w=320, master_h=180, force=True,
    )
    assert rep3["written"] == 4 and rep3["skipped"] == 0
    # 9:16 takes BASE master dims and swaps them itself (regression: run_job used to pass
    # already-swapped dims and got 160x90 output back)
    vert_dir = tmp_path / "graded_vert"
    rep_v = process_shot(
        aspect="9x16", raw_dir=raw, out_dir=vert_dir, frame_count=2, start_frame=0, fps=24, duration=4.0,
        grade=grade, overlays=[], titles_base=None, master_w=160, master_h=90,
    )
    assert rep_v["written"] == 2
    with Image.open(vert_dir / "f_0000.png") as im:
        assert im.size == (90, 160)
    still = render_still(plate_path=raw / "f_0000.png", out_path=tmp_path / "still.png", aspect="9x16", grade=grade,
                         local_t=0.5, shot_start_s=0.0, total_duration=2.0, overlays=(), titles_base=None,
                         master_w=320, master_h=180)
    with Image.open(still) as im:
        assert im.size == (180, 320)
    sheet = contact_sheet([(still, "still a"), (out / "f_0008.png", "frame b")], tmp_path / "sheet.png", cols=2, thumb_w=120)
    assert sheet.exists() and sheet.stat().st_size > 500


def test_grain_is_deterministic_and_bounded():
    rgb = np.full((32, 32, 3), 0.5, dtype=np.float32)
    a = add_grain(rgb, 0.02, seed=11)
    b = add_grain(rgb, 0.02, seed=11)
    c = add_grain(rgb, 0.02, seed=12)
    assert np.array_equal(a, b)
    assert not np.array_equal(a, c)
    assert a.min() >= 0.0 and a.max() <= 1.0
    assert np.array_equal(add_grain(rgb, 0.0, seed=1), rgb)
