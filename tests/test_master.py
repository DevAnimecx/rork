from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from rork.audio import synthesize_score
from rork.master import (
    find_ffmpeg,
    find_ffprobe,
    make_preview,
    master_video,
    probe_media,
    save_poster,
    verify_media,
)

FFMPEG = Path(__file__).resolve().parents[1] / "tools" / "bin" / "ffmpeg.exe"


def _probe(**over):
    base = {
        "format_duration": 10.0,
        "video": {"codec": "h264", "pix_fmt": "yuv420p", "width": 1920, "height": 1080, "fps": 24.0},
        "audio": {"codec": "aac", "sample_rate": 48000, "channels": 2},
    }
    base.update(over)
    return base


def test_verify_media_checks():
    ok = verify_media(_probe(), width=1920, height=1080, fps=24, duration=10.0)
    assert ok["ok"] is True and all(ok["checks"].values())
    bad = verify_media(_probe(format_duration=10.5, video={"codec": "h264", "pix_fmt": "yuv420p", "width": 1280, "height": 720, "fps": 30.0}, audio=None), width=1920, height=1080, fps=24, duration=10.0)
    assert bad["ok"] is False
    assert bad["checks"]["dimensions"] is False and bad["checks"]["fps"] is False and bad["checks"]["duration"] is False
    assert bad["checks"]["audio_aac_stereo_48k"] is False


@pytest.fixture(scope="module")
def small_frames(tmp_path_factory):
    d = tmp_path_factory.mktemp("frames")
    for i in range(24):
        im = Image.new("RGB", (160, 90), (10 + i * 8, 20 + i * 3, 60))
        im.save(d / f"f_{i:04d}.png")
    return d


@pytest.fixture(scope="module")
def short_score(tmp_path_factory):
    p = tmp_path_factory.mktemp("score") / "s.wav"
    synthesize_score({"preset": "clean_minimal", "duration": 1.0, "sample_rate": 48000, "seed": 1}, p)
    return p


@pytest.mark.skipif(not FFMPEG.exists(), reason="bundled ffmpeg not present")
def test_ffmpeg_master_probe_verify_preview_poster(tmp_path: Path, small_frames: Path, short_score: Path):
    ffmpeg = find_ffmpeg(FFMPEG)
    ffprobe = find_ffprobe(FFMPEG.with_name("ffprobe.exe"), ffmpeg=ffmpeg)
    mp4 = tmp_path / "out.mp4"
    res = master_video(
        ffmpeg=ffmpeg, frames_dir=small_frames, frame_count=24, fps=24, width=160, height=90,
        out_path=mp4, audio_wav=short_score, duration=1.0, crf=28, preset="veryfast",
        target_lufs=-14.0, true_peak=-1.5, title="Rork test", log_path=tmp_path / "ff.log",
    )
    assert mp4.exists() and res["bytes"] > 2000 and res["has_audio"] is True and len(res["sha256"]) == 64
    probe = probe_media(ffprobe, mp4)
    assert probe["video"]["codec"] == "h264" and probe["video"]["width"] == 160 and probe["video"]["height"] == 90
    assert probe["video"]["pix_fmt"] == "yuv420p" and abs(probe["video"]["fps"] - 24) < 0.02
    assert probe["video"]["nb_frames"] == 24
    assert probe["audio"]["codec"] == "aac" and probe["audio"]["channels"] == 2 and probe["audio"]["sample_rate"] == 48000
    check = verify_media(probe, width=160, height=90, fps=24, duration=1.0, expect_audio=True)
    assert check["ok"] is True, (check, probe)
    prev = make_preview(ffmpeg, mp4, tmp_path / "preview.mp4", width=80, crf=30)
    assert prev["bytes"] > 500
    poster = save_poster(small_frames / "f_0005.png", tmp_path / "poster.jpg", quality=90, max_width=80)
    assert poster["bytes"] > 200
    with Image.open(tmp_path / "poster.jpg") as im:
        assert im.size == (80, 45)
    # log file was written
    assert "[exit 0" in (tmp_path / "ff.log").read_text(encoding="utf-8", errors="replace")
