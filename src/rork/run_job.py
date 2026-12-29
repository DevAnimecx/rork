#!/usr/bin/env python3
"""Rork Colab/remote job runner (self-contained inside `job.zip`).

Usage::

    python rork/run_job.py --job job.json --blender /path/to/blender \
        [--device gpu|cpu|auto] [--work work] [--out deliverables] [--force] \
        [--shots id1,id2] [--skip-render] [--ffmpeg PATH] [--ffprobe PATH]

Steps: render every shot with Blender Cycles (resumable), composite/grade the
raw plates into continuous PNG sequences for every aspect (with title
overlays), encode H.264/AAC masters with FFmpeg, verify with ffprobe, export
poster frames and copy the deliverables into *out*.

Only depends on the Python standard library, NumPy, Pillow and FFmpeg/ffprobe.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

# make `rork` importable when run as `python rork/run_job.py` from the bundle root
_HERE = Path(__file__).resolve().parent
if str(_HERE.parent) not in sys.path:
    sys.path.insert(0, str(_HERE.parent))

from rork import master, post  # noqa: E402
from rork.util import now_iso  # noqa: E402


def _log(msg: str) -> None:
    print(f"[rork] {msg}", flush=True)


def _count_frames(raw_dir: Path, prefix: str, frames: int) -> int:
    n = 0
    for f in range(frames):
        p = raw_dir / f"{prefix}{f:04d}.png"
        if p.exists() and p.stat().st_size > 4096:
            n += 1
    return n


def _run_blender(blender: str, scene_py: Path, shot_json: Path, device: str, log_path: Path, force: bool) -> float:
    cmd = [blender, "-b", "--python", str(scene_py), "--", "--shot", str(shot_json), "--device", device]
    if force:
        cmd.append("--force")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    with open(log_path, "w", encoding="utf-8", errors="replace") as logf:
        logf.write("$ " + " ".join(cmd) + "\n")
        logf.flush()
        proc = subprocess.Popen(
            cmd, cwd=str(shot_json.parent), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
        assert proc.stdout is not None
        for line in proc.stdout:
            logf.write(line)
            logf.flush()
            if any(tag in line for tag in ("RORK_SHOT_START", "RORK_SHOT_DONE", "Traceback", "Error:", "ERR")):
                _log("[blender] " + line.rstrip())
        code = proc.wait()
    elapsed = time.perf_counter() - t0
    if code != 0:
        tail = "\n".join(log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-25:])
        raise RuntimeError(f"Blender failed for {shot_json.stem} (exit {code}):\n{tail}")
    return elapsed


def _find_exe(name: str, explicit: str | None = None) -> str:
    try:
        if name == "ffmpeg":
            return master.find_ffmpeg(explicit)
        ff = explicit
        if not ff:
            try:
                ff = master.find_ffmpeg()
            except Exception:  # noqa: BLE001
                ff = None
        return master.find_ffprobe(explicit, ffmpeg=ff)
    except Exception:
        raise RuntimeError(f"{name} not found on PATH (pass --ffmpeg / --ffprobe if it is elsewhere)")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Rork remote/Colab job runner")
    ap.add_argument("--job", default=str(_HERE.parent / "job.json"), help="path to job.json")
    ap.add_argument("--blender", default="blender", help="path to blender executable")
    ap.add_argument("--device", default="auto", choices=["auto", "gpu", "cpu"])
    ap.add_argument("--work", default=None, help="working directory (default: <bundle>/work)")
    ap.add_argument("--out", default=None, help="deliverables directory (default: <bundle>/deliverables)")
    ap.add_argument("--force", action="store_true", help="re-render and re-post every frame")
    ap.add_argument("--shots", default=None, help="comma-separated shot ids (partial run: skips mastering)")
    ap.add_argument("--skip-render", action="store_true", help="reuse existing raw plates; only post + master")
    ap.add_argument("--skip-master", action="store_true")
    ap.add_argument("--ffmpeg", default=None, help="explicit path to ffmpeg (default: PATH)")
    ap.add_argument("--ffprobe", default=None, help="explicit path to ffprobe (default: next to ffmpeg / PATH)")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    args = parse_args(argv)
    t_start = time.perf_counter()
    job_path = Path(args.job).resolve()
    bundle = job_path.parent
    job = json.loads(job_path.read_text(encoding="utf-8-sig"))
    work = Path(args.work).resolve() if args.work else bundle / "work"
    out_dir = Path(args.out).resolve() if args.out else bundle / "deliverables"
    logs = work / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    scene_py = bundle / "rork" / "blender_scene.py"
    titles_dir = bundle / str(job.get("titles_dir", "titles"))
    all_shots: list[dict[str, Any]] = job["shots"]
    selected_ids = [s.strip() for s in args.shots.split(",") if s.strip()] if args.shots else None
    if selected_ids:
        unknown = [s for s in selected_ids if s not in {x["id"] for x in all_shots}]
        if unknown:
            raise SystemExit(f"unknown shot id(s): {', '.join(unknown)}")
    selected = [s for s in all_shots if (selected_ids is None or s["id"] in selected_ids)]
    complete = len(selected) == len(all_shots)
    aspects = list(job["aspects"])
    fps = int(job["fps"])
    duration = float(job["duration"])
    grade = job["grade"]
    scrim = float(job.get("scrim", 0.30))
    _log(f"job '{job['project']}' · {job['frames']} frames @ {job['width']}x{job['height']} {fps} fps · aspects {aspects} · device {args.device}")
    _log(f"bundle: {bundle} · work: {work} · out: {out_dir}")

    # clear stale outputs only when forced
    if args.force:
        for s in selected:
            raw = bundle / "render" / s["id"] / "raw"
            if raw.exists():
                for f in raw.glob("*.png"):
                    f.unlink()
        for a in aspects:
            g = work / "graded" / a
            if g.exists():
                for f in g.glob("f_*.png"):
                    f.unlink()

    render_reports: list[dict[str, Any]] = []
    post_reports: dict[str, list[dict[str, Any]]] = {a: [] for a in aspects}

    for idx, shot in enumerate(all_shots):
        if shot not in selected:
            continue
        sid = shot["id"]
        frames = int(shot["frames"])
        raw_dir = bundle / "render" / sid / "raw"
        shot_json = bundle / "shots" / f"{sid}.json"
        shot_spec = json.loads(shot_json.read_text(encoding="utf-8-sig"))
        prefix = shot_spec.get("frame_prefix", "f_")

        # ---- 1. render ----------------------------------------------------
        have = _count_frames(raw_dir, prefix, frames)
        if args.skip_render:
            rep = {"shot": sid, "frames": frames, "rendered": 0, "present": have, "skipped": True}
            _log(f"render {sid}: skipped (--skip-render, {have}/{frames} plates on disk)")
        elif have == frames and not args.force:
            rep = {"shot": sid, "frames": frames, "rendered": 0, "present": have, "skipped": True}
            _log(f"render {sid}: complete ({have}/{frames}) — skipping Blender")
        else:
            _log(f"render {sid}: Cycles {shot_spec['width']}x{shot_spec['height']} {shot_spec['samples']} spp · {frames} frames ({have} on disk) …")
            dt = _run_blender(args.blender, scene_py, shot_json, args.device, logs / f"render_{sid}.log", args.force)
            have = _count_frames(raw_dir, prefix, frames)
            if have < frames:
                raise RuntimeError(f"shot '{sid}' incomplete after Blender run ({have}/{frames} raw frames)")
            rep = {"shot": sid, "frames": frames, "rendered": frames, "present": have, "seconds": round(dt, 1)}
            _log(f"render {sid}: done in {dt:.1f}s")
        render_reports.append(rep)

        # ---- 2. post across aspects --------------------------------------
        # process_plate derives 9:16 dims from the base master dims, so pass
        # the project's base width/height (NOT the already-swapped aspect dims).
        for aspect in aspects:
            def _post_log(msg: str, _aspect: str = aspect) -> None:
                _log(f"post {_aspect}: {msg}")

            rep_post = post.process_shot(
                aspect=aspect, raw_dir=raw_dir, out_dir=work / "graded" / aspect,
                frame_count=frames, start_frame=int(shot["start_frame"]), fps=fps, duration=duration,
                grade=grade, overlays=shot["overlays"][aspect], titles_base=titles_dir,
                master_w=int(job["width"]), master_h=int(job["height"]),
                is_first=idx == 0, is_last=idx == len(all_shots) - 1,
                prefix=prefix, force=args.force, log=_post_log, scrim=scrim,
                crop_focus=float(shot.get("crop_focus", 0.5)),
            )
            post_reports[aspect].append(rep_post)

    masters: dict[str, Any] = {}
    if complete and not args.skip_master:
        ffmpeg = _find_exe("ffmpeg", args.ffmpeg)
        ffprobe = _find_exe("ffprobe", args.ffprobe)
        mcfg = job.get("master", {}) or {}
        total = int(job["frames"])
        poster_cfg = job.get("poster") or {}
        poster_g = int(poster_cfg.get("global_frame", total - 1))
        for aspect in aspects:
            mw, mh = [int(x) for x in job["master_dims"][aspect]]
            graded_dir = work / "graded" / aspect
            missing = [g for g in range(total) if not (graded_dir / f"f_{g:04d}.png").exists()]
            if missing:
                raise RuntimeError(f"cannot master {aspect}: {len(missing)} graded frames missing (first {missing[0]})")
            staged_mp4 = work / "out" / f"{job['project']}_{aspect}.mp4"
            _log(f"master {aspect}: FFmpeg {mw}x{mh} @ {fps} fps → {staged_mp4.name} …")
            mres = master.master_video(
                ffmpeg=ffmpeg, frames_dir=graded_dir, frame_count=total, fps=fps, width=mw, height=mh,
                out_path=staged_mp4, audio_wav=bundle / str(job.get("audio", "audio/score.wav")),
                duration=duration, crf=int(mcfg.get("crf", 16)), preset=str(mcfg.get("preset", "slow")),
                audio_bitrate=str(mcfg.get("audio_bitrate", "192k")),
                target_lufs=float(mcfg.get("target_lufs", -14.0)), true_peak=float(mcfg.get("true_peak", -1.5)),
                title=str(job.get("title", job["project"])), log_path=logs / f"master_{aspect}.log",
            )
            probe = master.probe_media(ffprobe, staged_mp4)
            check = master.verify_media(probe, width=mw, height=mh, fps=fps, duration=duration, expect_audio=True)
            if not check["ok"]:
                failed = [k for k, v in check["checks"].items() if not v]
                raise RuntimeError(f"master verification failed for {aspect}: {', '.join(failed)} | {json.dumps(probe)}")
            final_mp4 = out_dir / staged_mp4.name
            shutil.copy2(staged_mp4, final_mp4)
            poster_info = None
            poster_frame = graded_dir / f"f_{poster_g:04d}.png"
            if poster_frame.exists():
                poster_path = out_dir / f"{job['project']}_poster_{aspect}.jpg"
                poster_info = master.save_poster(poster_frame, poster_path, quality=93, max_width=1280 if aspect == "16x9" else 1080)
            masters[aspect] = {
                "file": str(final_mp4), "bytes": final_mp4.stat().st_size, "sha256": mres["sha256"],
                "width": mw, "height": mh, "fps": fps, "frames": total, "duration": duration,
                "probe": probe, "verification": check, "poster": poster_info,
                "encode_s": mres.get("elapsed_s"),
            }
            _log(
                f"master {aspect}: OK — {final_mp4.stat().st_size / 1e6:.2f} MB, "
                f"{probe['video']['width']}x{probe['video']['height']} {probe['video']['fps']} fps, "
                f"{probe['format_duration']:.2f}s, audio {probe['audio']['codec'] if probe.get('audio') else 'none'}"
            )
    elif not complete:
        _log("partial shot selection — skipping master")

    results = {
        "ok": True, "project": job["project"], "title": job["title"], "created_at": now_iso(),
        "elapsed_s": round(time.perf_counter() - t_start, 1), "device": args.device,
        "partial": not complete, "render": render_reports, "post": post_reports, "masters": masters,
    }
    for target in (work / "results.json", out_dir / "results.json"):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    _log(f"job done in {results['elapsed_s']}s — results: {out_dir / 'results.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
