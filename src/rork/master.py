"""FFmpeg mastering: encode graded frame sequences + score into delivery files."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from .util import RorkError, run, sha256_file

try:  # Pillow is only needed for posters/thumbnails
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None  # type: ignore


class MasterError(RorkError):
    pass


def find_ffmpeg(ffmpeg: str | Path | None = None) -> str:
    if ffmpeg:
        p = Path(ffmpeg)
        if p.exists():
            return str(p)
    for name in ("ffmpeg", "ffmpeg.exe"):
        found = shutil.which(name)
        if found:
            return found
    raise MasterError("ffmpeg not found (pass an explicit path or configure tools.ffmpeg)")


def find_ffprobe(ffprobe: str | Path | None = None, ffmpeg: str | Path | None = None) -> str:
    if ffprobe:
        p = Path(ffprobe)
        if p.exists():
            return str(p)
    if ffmpeg:
        cand = Path(ffmpeg).with_name(Path(ffmpeg).name.replace("ffmpeg", "ffprobe"))
        if cand.exists():
            return str(cand)
    for name in ("ffprobe", "ffprobe.exe"):
        found = shutil.which(name)
        if found:
            return found
    raise MasterError("ffprobe not found (pass an explicit path or configure tools.ffprobe)")


def master_video(
    *,
    ffmpeg: str | Path,
    frames_dir: str | Path,
    frame_count: int,
    fps: int,
    width: int,
    height: int,
    out_path: str | Path,
    audio_wav: str | Path | None = None,
    duration: float | None = None,
    crf: int = 16,
    preset: str = "slow",
    audio_bitrate: str = "192k",
    target_lufs: float | None = -14.0,
    true_peak: float = -1.5,
    title: str | None = None,
    frame_pattern: str = "f_%04d.png",
    log_path: str | Path | None = None,
) -> dict[str, Any]:
    """Encode a continuous PNG sequence (+ optional WAV) to an H.264/AAC MP4."""
    frames_dir = Path(frames_dir)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    dur = float(duration) if duration else frame_count / float(fps)
    cmd: list[str] = [
        str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error",
        "-framerate", str(fps), "-start_number", "0",
        "-i", str(frames_dir / frame_pattern),
    ]
    has_audio = bool(audio_wav) and Path(audio_wav).exists()
    if has_audio:
        cmd += ["-i", str(audio_wav)]
    cmd += ["-map", "0:v:0"]
    if has_audio:
        cmd += ["-map", "1:a:0"]
    cmd += [
        "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
        "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-profile:v", "high",
        "-pix_fmt", "yuv420p",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
        "-r", str(fps), "-frames:v", str(frame_count),
        "-movflags", "+faststart",
    ]
    if has_audio:
        af = []
        if target_lufs is not None:
            af.append(f"loudnorm=I={target_lufs}:TP={true_peak}:LRA=11")
        af.append(f"apad=whole_dur={dur:.6f}")
        cmd += [
            "-c:a", "aac", "-b:a", audio_bitrate, "-ar", "48000", "-ac", "2",
            "-af", ",".join(af),
        ]
    cmd += ["-t", f"{dur:.6f}"]
    if title:
        cmd += ["-metadata", f"title={title}"]
    cmd += ["-metadata", "comment=Made with Rork (zero-cost open-source pipeline)"]
    cmd += [str(out_path)]
    res = run(cmd, log_path=log_path)
    if not out_path.exists() or out_path.stat().st_size < 1024:
        raise MasterError(f"ffmpeg did not produce a valid file: {out_path}\n{res.output[-1200:]}")
    return {
        "file": str(out_path),
        "bytes": out_path.stat().st_size,
        "sha256": sha256_file(out_path),
        "width": width,
        "height": height,
        "fps": fps,
        "frames": frame_count,
        "duration": dur,
        "has_audio": has_audio,
        "elapsed_s": round(res.duration_s, 2),
    }


def probe_media(ffprobe: str | Path, path: str | Path) -> dict[str, Any]:
    res = run(
        [
            str(ffprobe), "-v", "error", "-print_format", "json",
            "-show_format", "-show_streams", str(path),
        ]
    )
    raw = json.loads(res.stdout)
    streams = raw.get("streams", [])
    fmt = raw.get("format", {})
    v = next((s for s in streams if s.get("codec_type") == "video"), {})
    a = next((s for s in streams if s.get("codec_type") == "audio"), {})

    def rate(val: str | None) -> float:
        if not val:
            return 0.0
        if "/" in val:
            n, d = val.split("/", 1)
            return float(n) / float(d) if float(d) else 0.0
        return float(val)

    return {
        "file": str(path),
        "size_bytes": int(fmt.get("size", 0) or 0),
        "bit_rate": int(fmt.get("bit_rate", 0) or 0),
        "format_duration": float(fmt.get("duration", 0) or 0),
        "video": {
            "codec": v.get("codec_name"),
            "profile": v.get("profile"),
            "width": int(v.get("width", 0) or 0),
            "height": int(v.get("height", 0) or 0),
            "pix_fmt": v.get("pix_fmt"),
            "r_frame_rate": v.get("r_frame_rate"),
            "avg_frame_rate": v.get("avg_frame_rate"),
            "fps": round(rate(v.get("avg_frame_rate") or v.get("r_frame_rate")), 3),
            "nb_frames": int(v.get("nb_frames", 0) or 0),
            "duration": float(v.get("duration", 0) or 0),
            "color_primaries": v.get("color_primaries"),
            "color_transfer": v.get("color_transfer"),
            "color_space": v.get("color_space"),
        },
        "audio": {
            "codec": a.get("codec_name"),
            "sample_rate": int(a.get("sample_rate", 0) or 0),
            "channels": int(a.get("channels", 0) or 0),
            "bit_rate": int(a.get("bit_rate", 0) or 0),
            "duration": float(a.get("duration", 0) or 0),
        } if a else None,
    }


def verify_media(probe: dict[str, Any], *, width: int, height: int, fps: int, duration: float, expect_audio: bool = True) -> dict[str, Any]:
    """Check a probe against delivery expectations; returns {ok, checks}."""
    v = probe.get("video", {})
    a = probe.get("audio")
    checks = {
        "codec_h264": v.get("codec") == "h264",
        "pix_fmt_yuv420p": v.get("pix_fmt") == "yuv420p",
        "dimensions": v.get("width") == width and v.get("height") == height,
        "fps": abs(float(v.get("fps", 0)) - fps) < 0.02,
        "duration": abs(float(probe.get("format_duration", 0)) - duration) <= 0.12,
        "audio_aac_stereo_48k": (not expect_audio) or bool(a and a.get("codec") == "aac" and a.get("channels") == 2 and a.get("sample_rate") == 48000),
    }
    return {"ok": all(checks.values()), "checks": checks}


def make_preview(ffmpeg: str | Path, master_mp4: str | Path, out_mp4: str | Path, width: int = 1280, crf: int = 23) -> dict[str, Any]:
    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-i", str(master_mp4),
        "-vf", f"scale={width}:-2:flags=lanczos", "-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-c:a", "aac", "-b:a", "128k", str(out_mp4),
    ]
    res = run(cmd)
    return {"file": str(out_mp4), "bytes": out_mp4.stat().st_size if out_mp4.exists() else 0, "elapsed_s": round(res.duration_s, 2)}


def save_poster(frame_path: str | Path, out_path: str | Path, quality: int = 93, max_width: int | None = None) -> dict[str, Any]:
    if Image is None:
        raise MasterError("Pillow is required for posters")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(frame_path) as im:
        im = im.convert("RGB")
        if max_width and im.width > max_width:
            h = int(round(im.height * max_width / im.width))
            im = im.resize((max_width, h), Image.Resampling.LANCZOS)
        if out_path.suffix.lower() in (".jpg", ".jpeg"):
            im.save(out_path, "JPEG", quality=quality, subsampling=1, optimize=True)
        else:
            im.save(out_path, "PNG", optimize=True)
    return {"file": str(out_path), "bytes": out_path.stat().st_size}
