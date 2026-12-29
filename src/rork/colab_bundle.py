"""Portable Colab job bundle: `job.zip` + one-cell notebook.

The bundle is fully self-contained (conditioned GLB, score WAV, title overlays,
final-quality shot JSONs, the Blender shot renderer and the Rork post/master
modules) so the Colab notebook only needs to download Blender 5.3.0 for Linux
and call `rork/run_job.py`.
"""

from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path
from typing import Any, Callable

from .feel import feel_to_grade
from .post import aspect_dims
from .pipeline import audio_master_spec, scrim_value, vertical_focus
from .shotspec import shot_render_spec
from .util import now_iso, sha256_file, sha256_json, write_json, write_text

BUNDLE_RORK_FILES = ("__init__.py", "util.py", "post.py", "master.py", "run_job.py", "blender_scene.py")


def _job_spec(project, *, assets: dict[str, Any], audio: dict[str, Any], titles: dict[str, Any]) -> dict[str, Any]:
    p = project
    out_cfg = p.section("outputs")
    rn = p.section("render")
    am = audio_master_spec(p)
    poster_cfg = out_cfg.get("poster") or {}
    psid = poster_cfg.get("shot") or p.shots[-1]["id"]
    if psid not in {s["id"] for s in p.shots}:
        psid = p.shots[-1]["id"]
    pframe = max(0, min(p.shot_frame_count(psid) - 1, int(poster_cfg.get("frame", p.shot_frame_count(psid) // 2))))
    manifest = titles["manifest"]
    shots = []
    start = 0
    for shot in p.shots:
        sid = shot["id"]
        n = int(shot["frames"])
        shots.append({
            "id": sid,
            "frames": n,
            "start_frame": start,
            "crop_focus": vertical_focus(p, shot),
            "overlays": {a: manifest["aspects"][a]["shots"][sid] for a in p.aspects},
        })
        start += n
    job = {
        "format": 1,
        "project": p.name,
        "title": p.title,
        "created_at": now_iso(),
        "fps": p.fps,
        "duration": p.duration,
        "frames": p.total_frames,
        "width": p.width,
        "height": p.height,
        "aspects": list(p.aspects),
        "master_dims": {a: list(aspect_dims(a, p.width, p.height)) for a in p.aspects},
        "grade": feel_to_grade(p.feel),
        "scrim": scrim_value(p),
        "render": {
            "samples": int(rn.get("samples", 96)),
            "adaptive_threshold": float(rn.get("adaptive_threshold", 0.015)),
            "denoise": bool(rn.get("denoise", True)),
        },
        "shots": shots,
        "titles_dir": "titles",
        "audio": "audio/score.wav",
        "audio_meta": "audio/score_meta.json",
        "master": {
            "crf": int(out_cfg.get("crf", 16)),
            "preset": str(out_cfg.get("preset", "slow")),
            "audio_bitrate": "192k",
            "target_lufs": am["target_lufs"],
            "true_peak": am["true_peak"],
        },
        "poster": {"shot": psid, "frame": pframe, "global_frame": p.shot_start_frame(psid) + pframe},
    }
    return job


def notebook_dict(project, *, blender_url: str, job_zip_name: str, job_url: str = "") -> dict[str, Any]:
    p = project
    if job_url:
        bundle_step = (
            f"1. The cell downloads the job bundle (`{job_zip_name}`) automatically — or uses a local copy in "
            "`/content` / `MyDrive/Rork/` if you uploaded one (local copies win).\n"
        )
    else:
        bundle_step = (
            "1. Upload `" + job_zip_name + "` to `/content` **or** copy it to `MyDrive/Rork/` (the cell checks both).\n"
        )
    md = (
        f"# Rork · {p.title} — 1080p GPU render (Colab)\n\n"
        "**One-cell job.** In Colab choose **Runtime → Change runtime type → T4 GPU** (or better), then run the cell below.\n\n"
        + bundle_step +
        "2. The cell downloads portable Blender 5.3.0 Linux, renders every shot with Cycles GPU,\n"
        "   post-processes both aspects, masters H.264/AAC MP4s and copies deliverables to\n"
        f"   `MyDrive/Rork/{p.name}/`.\n"
        "3. Rendering is **resumable**: if the runtime disconnects, re-run the cell. Completed frames are skipped.\n\n"
        "Everything is free and open-source: Colab free GPU + portable Blender + FFmpeg + NumPy/Pillow.\n"
    )
    code_lines = [
        "# ═══════════════════════════════════════════════════════════════════════════",
        f"#  RORK · {p.title} — {p.width}x{p.height} @ {p.fps} fps · {p.duration:g} s · one-cell Colab job",
        "#  Runtime → Change runtime type → T4 GPU (or better) → Run this cell.",
        "#  The job bundle is downloaded automatically (or read from /content or Drive/MyDrive/Rork/);",
        f"#  deliverables go to Drive/MyDrive/Rork/{p.name}/ (or /content/rork_output/{p.name}/ without Drive).",
        "#  Re-running resumes: frames already on disk are skipped.",
        "# ═══════════════════════════════════════════════════════════════════════════",
        "import json, shutil, subprocess, sys, urllib.request, zipfile",
        "from pathlib import Path",
        "",
        f'PROJECT = "{p.name}"',
        f'JOB_ZIP = "{job_zip_name}"',
        f'JOB_URL = "{job_url}"',
        f'BLENDER_URL = "{blender_url}"',
        'CONTENT = Path("/content")',
        'WORK = CONTENT / "rork_work"',
        'DRIVE_ROOT = CONTENT / "drive" / "MyDrive"',
        'DRIVE_OUT = DRIVE_ROOT / "Rork" / PROJECT',
        'FALLBACK_OUT = CONTENT / "rork_output" / PROJECT',
        "",
        "# 1 ── mount Google Drive (optional)",
        "try:",
        "    from google.colab import drive",
        '    drive.mount("/content/drive")',
        "except Exception as exc:",
        '    print("[rork] Google Drive not mounted (fine for a local run):", exc)',
        "",
        "# 2 ── locate & extract the job bundle",
        "candidates = [",
        "    CONTENT / JOB_ZIP,",
        '    DRIVE_ROOT / "Rork" / JOB_ZIP,',
        "    DRIVE_ROOT / JOB_ZIP,",
        "]",
        "zip_path = next((p for p in candidates if p.exists()), None)",
        "if zip_path is None and JOB_URL:",
        '    print("[rork] downloading job bundle:", JOB_URL)',
        "    zip_path = CONTENT / JOB_ZIP",
        "    urllib.request.urlretrieve(JOB_URL, zip_path)",
        "if zip_path is None:",
        '    raise FileNotFoundError(f"Upload {JOB_ZIP} to /content or to Drive/MyDrive/Rork/ and re-run this cell.")',
        'print("[rork] using bundle:", zip_path)',
        "WORK.mkdir(parents=True, exist_ok=True)",
        "import hashlib",
        "zip_sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()",
        'marker = WORK / ".bundle_sha"',
        "if marker.exists() and marker.read_text().strip() != zip_sha:",
        "    # bundle changed: drop stale raw/graded frames but keep the work folder layout",
        '    for stale in (WORK / "render", WORK / "work" / "graded", WORK / "work" / "out"):',
        "        shutil.rmtree(stale, ignore_errors=True)",
        "with zipfile.ZipFile(zip_path) as zf:",
        "    zf.extractall(WORK)",
        "marker.write_text(zip_sha)",
        'job = json.loads((WORK / "job.json").read_text(encoding="utf-8"))',
        'print(f"[rork] {job[\'title\']} · {job[\'frames\']} frames · {job[\'width\']}x{job[\'height\']} @ {job[\'fps\']} fps · aspects {job[\'aspects\']}")',
        "",
        "# 3 ── locate / download portable Blender",
        "def _find_blender():",
        '    for cand in sorted(CONTENT.glob("blender*/blender")):',
        "        if cand.is_file():",
        "            return str(cand)",
        '    return shutil.which("blender")',
        "",
        "blender = _find_blender()",
        "if blender is None:",
        '    archive = CONTENT / "blender.tar.xz"',
        '    print("[rork] downloading Blender:", BLENDER_URL)',
        "    urllib.request.urlretrieve(BLENDER_URL, archive)",
        '    subprocess.check_call(["tar", "-xJf", str(archive), "-C", str(CONTENT)])',
        "    archive.unlink(missing_ok=True)",
        "    blender = _find_blender()",
        "if blender is None:",
        '    raise RuntimeError("Blender download finished but no blender binary was found under /content")',
        'print("[rork] blender:", blender)',
        "",
        "# 4 ── render · post · master · verify · copy to Drive (resumable)",
        'out_dir = DRIVE_OUT if DRIVE_ROOT.exists() else FALLBACK_OUT',
        "cmd = [",
        '    sys.executable, str(WORK / "rork" / "run_job.py"),',
        '    "--job", str(WORK / "job.json"),',
        '    "--blender", blender,',
        '    "--device", "gpu",',
        '    "--work", str(WORK / "work"),',
        '    "--out", str(out_dir),',
        "]",
        'print("[rork] running:", " ".join(cmd))',
        "proc = subprocess.Popen(cmd, cwd=str(WORK), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)",
        "for line in proc.stdout:",
        "    print(line, end=\"\", flush=True)",
        "code = proc.wait()",
        "if code != 0:",
        '    raise RuntimeError(f"Rork job failed with exit code {code}")',
        'results = json.loads((Path(out_dir) / "results.json").read_text(encoding="utf-8"))',
        'print("\\n[rork] DONE — deliverables:")',
        'for aspect, info in results["masters"].items():',
        '    print(f"  {aspect}: {info[\'file\']}  ({info[\'bytes\'] / 1e6:.2f} MB, verified={info[\'verification\'][\'ok\']})")',
        'print("  output folder:", out_dir)',
    ]
    code = "\n".join(code_lines) + "\n"
    return {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "colab": {"provenance": [], "gpuType": "T4"},
            "kernelspec": {"display_name": "Python 3", "name": "python3"},
            "language_info": {"name": "python"},
            "accelerator": "GPU",
        },
        "cells": [
            {"cell_type": "markdown", "metadata": {}, "source": md.splitlines(keepends=True)},
            {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [], "source": code.splitlines(keepends=True)},
        ],
    }


def _readme_text(project, job: dict[str, Any], config) -> str:
    p = project
    return (
        f"RORK · {p.title} — Colab job bundle\n"
        f"{'=' * 60}\n\n"
        f"Project : {p.name}\nFormat  : {p.width}x{p.height} @ {p.fps} fps, {p.duration:g} s ({p.total_frames} frames)\n"
        f"Aspects : {', '.join(p.aspects)}\n\n"
        "How to run (free Colab GPU):\n"
        f"  1. Open colab/{p.section('colab').get('notebook') or 'Rork_' + p.name + '_Colab.ipynb'} in Google Colab.\n"
        "  2. Runtime → Change runtime type → T4 GPU (or better).\n"
        f"  3. Upload {p.name}_job.zip to /content or copy it to Drive/MyDrive/Rork/.\n"
        "  4. Run the single cell. It downloads Blender 5.3.0 Linux, renders every shot with\n"
        "     Cycles GPU, finishes (grade/bloom/grain/titles) both aspects, masters H.264/AAC\n"
        f"     with loudness {job['master']['target_lufs']} LUFS, verifies with ffprobe and copies\n"
        f"     deliverables to Drive/MyDrive/Rork/{p.name}/.\n\n"
        "Resume: re-run the cell after a disconnect — raw frames and graded frames already\n"
        "on disk are reused; the work folder inside the bundle survives only while the runtime\n"
        "lives, so a fresh runtime re-renders missing frames.\n\n"
        "Bundle layout:\n"
        "  job.json               master manifest consumed by rork/run_job.py\n"
        f"  shots/<id>.json        Blender shot specs (final quality, {job['width']}x{job['height']}, {job['render']['samples']} spp)\n"
        "  assets/conditioned.glb conditioned product mesh (Hullyeah)\n"
        "  audio/score.wav        procedural score (48 kHz stereo)\n"
        "  titles/                transparent title overlays per aspect + manifest.json\n"
        "  rork/                  post.py, master.py, run_job.py, blender_scene.py, util.py\n"
        "  checksums.json         SHA-256 of bundle inputs\n\n"
        "Manual run (once the bundle is extracted):\n"
        "  python rork/run_job.py --job job.json --blender /path/to/blender --device gpu \\\n"
        "      --work work --out deliverables\n"
    )


def build_colab_bundle(
    project,
    *,
    assets: dict[str, Any],
    audio: dict[str, Any],
    titles: dict[str, Any],
    shots: dict[str, Any] | None = None,
    log: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    p = project
    config = p.config
    log = log or (lambda msg: None)
    staging = p.build_dir / "colab" / "job"
    if staging.exists():
        shutil.rmtree(staging)
    for sub in ("assets", "audio", "titles", "shots", "rork"):
        (staging / sub).mkdir(parents=True, exist_ok=True)

    # --- assets / audio / titles ------------------------------------------
    conditioned = Path(assets["conditioned"])
    shutil.copy2(conditioned, staging / "assets" / "conditioned.glb")
    shutil.copy2(audio["wav"], staging / "audio" / "score.wav")
    if audio.get("meta") and Path(audio["meta"]).exists():
        shutil.copy2(audio["meta"], staging / "audio" / "score_meta.json")
    # copy every overlay PNG + manifest (never rely on the local titles dir at run time)
    titles_src = Path(titles["dir"])
    for f in sorted(titles_src.rglob("*")):
        if f.is_file():
            rel = f.relative_to(titles_src)
            dst = staging / "titles" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst)

    # --- final-quality shot JSONs -----------------------------------------
    rn = p.section("render")
    shot_specs: dict[str, Any] = {}
    for shot in p.shots:
        sid = shot["id"]
        spec = shot_render_spec(
            p, shot, width=p.width, height=p.height,
            samples=int(rn.get("samples", 96)),
            adaptive_threshold=float(rn.get("adaptive_threshold", 0.015)),
            denoise=bool(rn.get("denoise", True)),
            asset_rel="../assets/conditioned.glb",
            out_dir_rel=f"../render/{sid}/raw",
        )
        write_json(staging / "shots" / f"{sid}.json", spec)
        shot_specs[sid] = spec

    # --- rork runtime modules ---------------------------------------------
    src_dir = config.src_dir
    for name in BUNDLE_RORK_FILES:
        shutil.copy2(src_dir / name, staging / "rork" / name)
    # runtime modules must not carry a BOM

    # --- job manifest ------------------------------------------------------
    job = _job_spec(project, assets=assets, audio=audio, titles=titles)
    job["blender_url"] = str(config.colab.get("blender_url", ""))
    job["pipeline"] = {
        "rork_version": __import__("rork").__version__,
        "pinned": config.data.get("pinned", {}),
        "code": sha256_json({name: sha256_file(src_dir / name) for name in BUNDLE_RORK_FILES}),
    }
    write_json(staging / "job.json", job)
    write_text(staging / "README.txt", _readme_text(project, job, config))

    checks: dict[str, str] = {}
    for rel in ("job.json", "assets/conditioned.glb", "audio/score.wav", "titles/manifest.json",
                *[f"shots/{s['id']}.json" for s in p.shots]):
        f = staging / rel
        if f.exists():
            checks[rel] = sha256_file(f)
    write_json(staging / "checksums.json", checks)

    # --- zip (deterministic file order; atomic replace) --------------------
    config.colab_dir.mkdir(parents=True, exist_ok=True)
    zip_path = config.colab_dir / f"{p.name}_job.zip"
    tmp_zip = zip_path.with_suffix(".zip.tmp")
    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for f in sorted(staging.rglob("*")):
            if f.is_file():
                zf.write(f, arcname=f.relative_to(staging).as_posix())
    tmp_zip.replace(zip_path)

    # --- notebook ------------------------------------------------------------
    notebook_name = str(p.section("colab").get("notebook") or f"Rork_{p.name}_Colab.ipynb")
    nb_path = config.colab_dir / notebook_name
    nb = notebook_dict(
        project,
        blender_url=str(config.colab.get("blender_url", "")),
        job_zip_name=zip_path.name,
        job_url=str(config.colab.get("job_url", "") or ""),
    )
    write_json(nb_path, nb)

    files = [str(zip_path), str(nb_path)]
    if log:
        log(f"colab: staged {sum(1 for f in staging.rglob('*') if f.is_file())} files into {staging}")
    return {
        "zip": zip_path,
        "zip_bytes": zip_path.stat().st_size,
        "sha256": sha256_file(zip_path),
        "notebook": nb_path,
        "staging": staging,
        "job": staging / "job.json",
        "files": files,
        "job_spec": job,
        "shot_specs": shot_specs,
    }
