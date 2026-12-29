"""Rork orchestration DAG.

Stages
------
assets       Sculta geometry -> Hullyeah conditioning -> BoneDry motion clip
audio        procedural NumPy score (48 kHz stereo 16-bit WAV)
titles       typography overlays for every aspect/shot (Pillow)
lookdev      fast Jolteon still on the conditioned mesh
shots        Blender shot JSONs for preview / animatic / final quality
styleframes  preview Blender stills -> graded 16:9 + 9:16 stills -> contact sheets
animatic     low-res local Cycles render + post + FFmpeg masters (end-to-end check)
colab        portable Colab job bundle (job.zip + one-cell notebook)
local-final  full-quality local Cycles render + post + FFmpeg masters (optional)
all          assets, audio, titles, lookdev, styleframes, animatic, colab
plan         no execution: print the DAG and cache status
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any, Callable

from .audio import synthesize_to
from .cache import Cache, make_key
from .config import Config
from .engines import bonedry_eval, hullyeah_eval, jolteon_eval, sculta_eval
from .feel import feel_to_grade
from .master import (
    find_ffmpeg,
    find_ffprobe,
    master_video,
    probe_media,
    save_poster,
    verify_media,
)
from .post import aspect_dims, contact_sheet, process_shot, render_still
from .shotspec import shot_render_spec, write_shot_spec
from .spec import Project, load_project
from .titles import build_titles
from .util import (
    RorkError,
    now_iso,
    read_json,
    read_text,
    run,
    sha256_file,
    sha256_json,
    sha256_text,
    write_json,
    write_text,
)

TARGETS: dict[str, tuple[str, ...]] = {
    "plan": (),
    "assets": ("assets",),
    "audio": ("audio",),
    "titles": ("titles",),
    "lookdev": ("lookdev",),
    "shots": ("shots",),
    "styleframes": ("styleframes",),
    "animatic": ("animatic",),
    "colab": ("colab",),
    "local-final": ("final",),
    "all": ("assets", "audio", "titles", "lookdev", "styleframes", "animatic", "colab"),
}

TARGET_HELP: dict[str, str] = {
    "plan": "Show the DAG, configuration and cache status without running anything.",
    "assets": "Build geometry.glb (Sculta), conditioned.glb (Hullyeah) and motion.glb (BoneDry).",
    "audio": "Synthesize the procedural score WAV.",
    "titles": "Render typography overlays for every aspect and shot.",
    "lookdev": "Render the fast Jolteon look-dev still (CPU).",
    "shots": "Write Blender shot JSONs for preview / animatic / final quality.",
    "styleframes": "Render preview stills in Cycles (CPU) and composite graded 16:9 + 9:16 styleframes.",
    "animatic": "Render the low-res local Cycles animatic, post-process and master MP4s.",
    "colab": "Build colab/<project>_job.zip and the one-cell Colab notebook for the 1080p GPU render.",
    "local-final": "Render the 1080p final locally on CPU (slow; normally done in Colab instead).",
    "all": "Run assets, audio, titles, lookdev, styleframes, animatic and colab.",
}


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def code_fingerprint(config: Config) -> str:
    """Hash of the Rork source tree (invalidates caches when pipeline code changes)."""
    parts = []
    for f in sorted(config.src_dir.rglob("*.py")):
        parts.append(f"{f.relative_to(config.src_dir).as_posix()}:{sha256_file(f)}")
    return sha256_text("\n".join(parts))


def audio_spec(project: Project) -> dict[str, Any]:
    fa = project.feel.get("audio", {}) or {}
    pa = project.section("audio")
    spec: dict[str, Any] = {
        "preset": fa.get("preset", "aurora_pulse"),
        "bpm": fa.get("bpm", 120),
    }
    for k in ("preset", "bpm", "sample_rate", "duration", "seed", "peak", "sections"):
        if k in pa:
            spec[k] = pa[k]
    spec.setdefault("duration", project.duration)
    spec.setdefault("sample_rate", 48000)
    return spec


def audio_master_spec(project: Project) -> dict[str, float]:
    fa = project.feel.get("audio", {}) or {}
    pa = project.section("audio")
    return {
        "target_lufs": float(pa.get("target_lufs", fa.get("target_lufs", -14.0))),
        "true_peak": float(pa.get("true_peak", fa.get("true_peak_db", -1.5))),
    }


def vertical_focus(project: Project, shot: dict[str, Any]) -> float:
    default = float((project.section("outputs").get("vertical") or {}).get("focus_x", 0.5))
    return float((shot.get("vertical_crop") or {}).get("focus_x", default))


def scrim_value(project: Project) -> float:
    return float((project.feel.get("grade") or {}).get("scrim", 0.30))


class Pipeline:
    def __init__(self, project: Project, *, force: bool = False, log: Callable[[str], None] | None = None):
        self.project = project
        self.config = project.config
        self.force = force
        self.log = log or (lambda msg: None)
        self.build = project.build_dir
        self.cache = Cache(self.config.cache_dir / project.name)
        self._code_fp: str | None = None

    # -- generic helpers -----------------------------------------------------
    def code_fp(self) -> str:
        if self._code_fp is None:
            self._code_fp = code_fingerprint(self.config)
        return self._code_fp

    def _cache_get(self, node: str, key: str) -> dict[str, Any] | None:
        if self.force:
            return None
        entry = self.cache.get(node, key)
        if not entry:
            return None
        out = dict(entry["outputs"])
        out["cached"] = True
        return out

    def _cache_put(self, node: str, key: str, outputs: dict[str, Any], elapsed_s: float) -> dict[str, Any]:
        outputs = dict(outputs)
        outputs["cached"] = False
        self.cache.put(node, key, outputs, elapsed_s=elapsed_s)
        return outputs

    def _marker_dir(self, directory: Path, marker: str, key: str, patterns: tuple[str, ...] = ("*.png",)) -> bool:
        """Return True when outputs in *directory* must be (re)generated for *key*."""
        directory.mkdir(parents=True, exist_ok=True)
        m = directory / marker
        if m.exists():
            try:
                if m.read_text(encoding="utf-8").strip() == key:
                    return False
            except OSError:
                pass
        for pat in patterns:
            for f in directory.glob(pat):
                try:
                    f.unlink()
                except OSError:
                    pass
        m.write_text(key, encoding="utf-8")
        return True

    # -- keys ------------------------------------------------------------------
    def _titles_key(self) -> str:
        p = self.project
        return make_key({
            "node": "titles", "v": 2,
            "project": p.data, "feel": p.feel,
            "code": {"titles": sha256_file(self.config.src_dir / "titles.py")},
        })

    def _lookdev_key(self) -> str:
        geo = self.project.section("geometry")
        cond = self.project.section("condition")
        lk = self.project.section("lookdev")
        asset_hash = ""
        cond_glb = self.build / "assets" / "conditioned.glb"
        if cond_glb.exists():
            asset_hash = sha256_file(cond_glb)
        return make_key({
            "node": "lookdev", "v": 2,
            "script": _lookdev_script_text(
                "conditioned.glb",
                int(lk.get("width", 1280)),
                int(lk.get("height", 720)),
                int(lk.get("spp", 24)),
            ),
            "asset": asset_hash,
            "engine": self.config.pin("jolteon"),
            "geometry": sha256_file(self.project.path(geo["source"])) if geo.get("source") else None,
            "condition": read_text(self.project.path(cond["script"])) if cond.get("script") else None,
        })

    def _preview_stills(self) -> dict[str, list[int]]:
        pv = self.project.section("preview")
        cfg = pv.get("stills") or [6, 57]
        out: dict[str, list[int]] = {}
        for s in self.project.shots:
            sid = s["id"]
            if isinstance(cfg, dict):
                frames = list(cfg.get(sid, cfg.get("default", [6, 57])))
            else:
                frames = list(cfg)
            frames = sorted({max(0, min(int(s["frames"]) - 1, int(f))) for f in frames})
            out[sid] = frames
        return out

    def _styleframes_key(self) -> str:
        pv = self.project.section("preview")
        return make_key({
            "node": "styleframes", "v": 2,
            "project": self.project.data, "feel": self.project.feel,
            "preview": pv, "stills": self._preview_stills(),
            "titles": self._titles_key(), "code": self.code_fp(),
            "pinned": self.config.data.get("pinned", {}),
        })

    # -- mode helpers ----------------------------------------------------------
    def _mode_params(self, mode: str) -> dict[str, Any]:
        p = self.project
        pv = p.section("preview")
        an = p.section("animatic")
        rn = p.section("render")
        if mode == "preview":
            return {
                "width": int(pv.get("width", 960)), "height": int(pv.get("height", 540)),
                "samples": int(pv.get("samples", 20)), "adaptive": float(pv.get("adaptive_threshold", 0.03)),
                "denoise": bool(pv.get("denoise", True)),
            }
        if mode == "animatic":
            return {
                "width": int(an.get("width", 480)), "height": int(an.get("height", 270)),
                "samples": int(an.get("samples", 6)), "adaptive": float(an.get("adaptive_threshold", 0.05)),
                "denoise": bool(an.get("denoise", True)),
            }
        if mode == "final":
            return {
                "width": p.width, "height": p.height,
                "samples": int(rn.get("samples", 96)), "adaptive": float(rn.get("adaptive_threshold", 0.015)),
                "denoise": bool(rn.get("denoise", True)),
            }
        raise RorkError(f"unknown render mode '{mode}'")

    def _shot_spec(self, shot: dict[str, Any], mode: str) -> dict[str, Any]:
        mp = self._mode_params(mode)
        return shot_render_spec(
            self.project, shot,
            width=mp["width"], height=mp["height"], samples=mp["samples"],
            adaptive_threshold=mp["adaptive"], denoise=mp["denoise"],
            asset_rel="../../assets/conditioned.glb",
            out_dir_rel=f"../../{mode}/raw/{shot['id']}" if mode != "preview" else f"../../preview/tmp/{shot['id']}",
        )

    def _film_options(self, mode: str) -> dict[str, Any]:
        p = self.project
        mp = self._mode_params(mode)
        if mode == "animatic":
            an = p.section("animatic")
            work = self.build / "animatic"
            return {
                "work": work, "out_dir": work,
                "master_w": int(an.get("master_width", mp["width"] * 2)),
                "master_h": int(an.get("master_height", mp["height"] * 2)),
                "crf": int(an.get("crf", 23)), "preset": str(an.get("preset", "veryfast")),
                "device": str(an.get("device", "cpu")), "suffix": "_animatic",
            }
        out = p.section("outputs")
        return {
            "work": self.build / "final", "out_dir": self.config.root / "output" / p.name,
            "master_w": p.width, "master_h": p.height,
            "crf": int(out.get("crf", 16)), "preset": str(out.get("preset", "slow")),
            "device": str(p.section("render").get("device", "cpu")), "suffix": "",
        }

    def _film_key(self, mode: str) -> str:
        opts = self._film_options(mode)
        return make_key({
            "node": f"film-{mode}", "v": 2,
            "project": self.project.data, "feel": self.project.feel,
            "audio": audio_spec(self.project),
            "titles": self._titles_key(),
            "code": self.code_fp(), "pinned": self.config.data.get("pinned", {}),
            "options": {k: (str(v) if isinstance(v, Path) else v) for k, v in opts.items()},
        })

    def _colab_key(self) -> str:
        p = self.project
        return make_key({
            "node": "colab", "v": 2,
            "project": p.data, "feel": p.feel, "code": self.code_fp(),
            "pinned": self.config.data.get("pinned", {}),
            "colab": self.config.colab,
            "blender_url": self.config.colab.get("blender_url"),
            "notebook": p.section("colab").get("notebook") or f"Rork_{p.name}_Colab.ipynb",
        })

    # ====================================================================== #
    # assets
    # ====================================================================== #
    def stage_assets(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        p = self.project
        adir = self.build / "assets"
        logs = self.build / "logs"
        adir.mkdir(parents=True, exist_ok=True)
        geo_cfg = p.section("geometry")
        cond_cfg = p.section("condition")
        motion_cfg = p.section("motion")
        out: dict[str, Any] = {"geometry": None, "condition": None, "motion": None, "files": []}

        geometry_glb = adir / "geometry.glb"
        if geo_cfg.get("source"):
            script = p.path(geo_cfg["source"])
            key = make_key({
                "node": "geometry", "v": 1,
                "script": sha256_file(script), "engine": self.config.pin("sculta"),
            })
            cached = self._cache_get("geometry", key)
            if cached:
                self.log(f"assets: geometry cached ({geometry_glb.name})")
                out["geometry"] = cached
            else:
                self.log("assets: Sculta generating geometry.glb …")
                pv = geo_cfg.get("preview") or {}
                res = sculta_eval(
                    self.config, script, geometry_glb, adir / "geometry_preview.png",
                    view=str(pv.get("view", "iso")), size=int(pv.get("size", 1024)),
                    strict=bool(geo_cfg.get("strict", True)), log_path=logs / "sculta.log",
                )
                outputs = {
                    "engine": "sculta", "glb": str(geometry_glb), "render": str(adir / "geometry_preview.png"),
                    "elapsed_s": res.get("elapsed_s"), "engine_ms": res.get("engine_ms"),
                    "files": [str(geometry_glb), str(adir / "geometry_preview.png")],
                }
                out["geometry"] = self._cache_put("geometry", key, outputs, time.perf_counter() - t0)
                self.log(f"assets: geometry built in {out['geometry']['elapsed_s']}s")

        cond_glb = adir / "conditioned.glb"
        if geometry_glb.exists() and cond_cfg.get("script"):
            script = p.path(cond_cfg["script"])
            key = make_key({
                "node": "condition", "v": 1,
                "script": sha256_file(script), "input": sha256_file(geometry_glb),
                "engine": self.config.pin("hullyeah"),
                "strict": bool(cond_cfg.get("strict", True)),
            })
            cached = self._cache_get("condition", key)
            if cached:
                self.log("assets: conditioning cached (conditioned.glb)")
                out["condition"] = cached
            else:
                self.log("assets: Hullyeah conditioning mesh (weld → fix_normals → uv_pack, ~1 min) …")
                t1 = time.perf_counter()
                res = hullyeah_eval(
                    self.config, script, geometry_glb, cond_glb,
                    strict=bool(cond_cfg.get("strict", True)), log_path=logs / "hullyeah.log",
                )
                outputs = {
                    "engine": "hullyeah", "glb": str(cond_glb), "elapsed_s": res.get("elapsed_s"),
                    "strict": res.get("strict", True), "strict_fallback": res.get("strict_fallback", False),
                    "files": [str(cond_glb)],
                }
                out["condition"] = self._cache_put("condition", key, outputs, time.perf_counter() - t1)
                self.log(f"assets: conditioned in {out['condition']['elapsed_s']}s")
        elif geometry_glb.exists():
            out["condition"] = {"engine": "none", "glb": str(geometry_glb), "files": [str(geometry_glb)]}

        if motion_cfg.get("script"):
            script = p.path(motion_cfg["script"])
            key = make_key({
                "node": "motion", "v": 1,
                "script": sha256_file(script), "engine": self.config.pin("bonedry"),
            })
            cached = self._cache_get("motion", key)
            if cached:
                self.log("assets: motion cached (motion.glb)")
                out["motion"] = cached
            else:
                motion_glb = adir / "motion.glb"
                self.log("assets: BoneDry rigging + turntable clip …")
                t1 = time.perf_counter()
                res = bonedry_eval(
                    self.config, script, motion_glb,
                    strict=bool(motion_cfg.get("strict", True)), log_path=logs / "bonedry.log",
                )
                outputs = {
                    "engine": "bonedry", "glb": str(motion_glb), "frames": res.get("frames"),
                    "elapsed_s": res.get("elapsed_s"), "files": [str(motion_glb)],
                }
                out["motion"] = self._cache_put("motion", key, outputs, time.perf_counter() - t1)
                self.log(f"assets: motion built in {out['motion']['elapsed_s']}s")

        conditioned = cond_glb if cond_glb.exists() else geometry_glb
        out["conditioned"] = str(conditioned) if conditioned.exists() else None
        files: list[str] = []
        for k in ("geometry", "condition", "motion"):
            if out[k]:
                files += [f for f in out[k].get("files", [])]
        out["files"] = sorted(set(files))
        if not out["conditioned"]:
            raise RorkError("no geometry asset available (configure geometry.source in rork.yaml)")
        return out

    # ====================================================================== #
    # audio
    # ====================================================================== #
    def stage_audio(self) -> dict[str, Any]:
        p = self.project
        spec = audio_spec(p)
        key = make_key({"node": "audio", "v": 1, "spec": spec, "code": sha256_file(self.config.src_dir / "audio.py")})
        cached = self._cache_get("audio", key)
        if cached:
            self.log(f"audio: cached ({Path(cached['wav']).name})")
            return cached
        wav = self.build / "audio" / "score.wav"
        meta_path = self.build / "audio" / "score_meta.json"
        self.log(f"audio: synthesizing score '{spec['preset']}' ({spec['duration']}s, {spec['sample_rate']} Hz) …")
        t0 = time.perf_counter()
        meta = synthesize_to(spec, wav, meta_path)
        outputs = {
            "engine": "rork.audio", "wav": str(wav), "meta": str(meta_path), "preset": meta["preset"],
            "rms_dbfs": meta["rms_dbfs"], "peak_dbfs": meta["peak_dbfs"], "events": len(meta["events"]),
            "files": [str(wav), str(meta_path)],
        }
        out = self._cache_put("audio", key, outputs, time.perf_counter() - t0)
        self.log(f"audio: score.wav written in {round(time.perf_counter() - t0, 1)}s (RMS {meta['rms_dbfs']} dBFS)")
        return out

    # ====================================================================== #
    # titles
    # ====================================================================== #
    def stage_titles(self) -> dict[str, Any]:
        self.log("titles: rendering typography overlays …")
        t0 = time.perf_counter()
        tdir = self.build / "titles"
        if tdir.exists():
            shutil.rmtree(tdir, ignore_errors=True)
        manifest = build_titles(self.project, tdir)
        files = sorted(str(f) for f in tdir.rglob("*.png")) + [str(tdir / "manifest.json")]
        self.log(
            "titles: {n} overlays for {a} aspects in {s}s".format(
                n=sum(len(os_list) for a in manifest["aspects"].values() for os_list in a["shots"].values()),
                a=", ".join(manifest["aspects"].keys()),
                s=round(time.perf_counter() - t0, 1),
            )
        )
        return {"dir": str(tdir), "manifest": manifest, "files": files}

    # ====================================================================== #
    # lookdev (Jolteon)
    # ====================================================================== #
    def stage_lookdev(self) -> dict[str, Any]:
        assets = self.stage_assets()
        key = self._lookdev_key()
        cached = self._cache_get("lookdev", key)
        if cached:
            self.log("lookdev: cached (lookdev.png)")
            return cached
        lk = self.project.section("lookdev")
        assets_dir = self.build / "assets"
        script_path = assets_dir / "lookdev.jolt"
        write_text(script_path, _lookdev_script_text("conditioned.glb", int(lk.get("width", 1280)), int(lk.get("height", 720)), int(lk.get("spp", 24))))
        out_png = self.build / "lookdev" / "lookdev.png"
        self.log("lookdev: Jolteon CPU still (1280x720) …")
        t0 = time.perf_counter()
        try:
            res = jolteon_eval(self.config, script_path, out_png, backend=str(lk.get("backend", "cpu")), log_path=self.build / "logs" / "jolteon.log")
        except RorkError as exc:
            self.log(f"lookdev: WARNING Jolteon failed — {str(exc).splitlines()[0]}")
            return {"status": "error", "error": str(exc)[-1200:], "files": []}
        outputs = {
            "status": "ok", "engine": "jolteon", "png": str(out_png), "header": res.get("header", ""),
            "elapsed_s": res.get("elapsed_s"), "files": [str(out_png)],
        }
        out = self._cache_put("lookdev", key, outputs, time.perf_counter() - t0)
        self.log(f"lookdev: done in {res.get('elapsed_s')}s")
        return out

    # ====================================================================== #
    # shot JSONs
    # ====================================================================== #
    def stage_shots(self) -> dict[str, Any]:
        self.stage_assets()
        shots_dir = self.build / "shots"
        files: list[str] = []
        mapping: dict[str, dict[str, str]] = {}
        for mode in ("preview", "animatic", "final"):
            mapping[mode] = {}
            for shot in self.project.shots:
                spec = self._shot_spec(shot, mode)
                path = shots_dir / mode / f"{shot['id']}.json"
                write_shot_spec(path, spec)
                mapping[mode][shot["id"]] = str(path)
                files.append(str(path))
        self.log(f"shots: wrote {len(files)} shot JSONs (preview / animatic / final)")
        return {"dir": str(shots_dir), "shots": mapping, "files": files}

    # ====================================================================== #
    # styleframes
    # ====================================================================== #
    def stage_styleframes(self) -> dict[str, Any]:
        key = self._styleframes_key()
        cached = self._cache_get("styleframes", key)
        if cached:
            self.log("styleframes: cached")
            return cached
        assets = self.stage_assets()
        titles = self.stage_titles()
        shots = self.stage_shots()
        p = self.project
        t0 = time.perf_counter()
        stills_map = self._preview_stills()
        preview_raw = self.build / "preview" / "raw"
        preview_raw.mkdir(parents=True, exist_ok=True)
        out_root = self.build / "styleframes"
        if out_root.exists():
            shutil.rmtree(out_root, ignore_errors=True)
        grade = feel_to_grade(p.feel)
        scrim = scrim_value(p)
        titles_dir = Path(titles["dir"])
        manifest = titles["manifest"]
        blender = self.config.tool("blender")
        scene_py = str(self.config.src_dir / "blender_scene.py")

        rendered: list[tuple[str, int, Path]] = []
        for si, shot in enumerate(p.shots):
            sid = shot["id"]
            shot_json = shots["shots"]["preview"][sid]
            for f in stills_map[sid]:
                plate = preview_raw / f"{sid}_{f:04d}.png"
                self.log(f"styleframes: Cycles preview {sid} frame {f} ({self._mode_params('preview')['width']}x{self._mode_params('preview')['height']}) …")
                run(
                    [
                        blender, "-b", "--python", scene_py, "--", "--shot", shot_json,
                        "--device", "cpu", "--still-frame", str(f), "--still-path", str(plate),
                    ],
                    log_path=self.build / "logs" / f"styleframe_{sid}_{f:04d}.log",
                    timeout=1800,
                )
                if not plate.exists() or plate.stat().st_size < 4096:
                    raise RorkError(f"styleframe plate missing after Blender run: {plate}")
                rendered.append((sid, f, plate))

        # composite every still in every aspect (one complete film frame incl. fades/titles)
        style_manifest: dict[str, Any] = {"project": p.name, "stills": [], "aspects": p.aspects}
        all_files: list[str] = []
        sheets = []
        for aspect in p.aspects:
            aspect_items: list[tuple[Path, str]] = []
            for si, shot in enumerate(p.shots):
                sid = shot["id"]
                for f in stills_map[sid]:
                    plate = preview_raw / f"{sid}_{f:04d}.png"
                    local_t = f / float(p.fps)
                    g = p.shot_start_frame(sid) + f
                    out_path = out_root / aspect / f"{sid}_{f:04d}.png"
                    render_still(
                        plate_path=plate, out_path=out_path, aspect=aspect, grade=grade,
                        local_t=local_t, shot_start_s=p.shot_start_time(sid), shot_duration_s=shot["frames"] / p.fps,
                        total_duration=p.duration, overlays=manifest["aspects"][aspect]["shots"][sid],
                        titles_base=titles_dir, master_w=p.width, master_h=p.height,
                        is_first=si == 0, is_last=si == len(p.shots) - 1,
                        seed=10007 + g * 7919, scrim=scrim, crop_focus=vertical_focus(p, shot),
                    )
                    all_files.append(str(out_path))
                    aspect_items.append((out_path, f"{sid} · f{f:02d}"))
                    style_manifest["stills"].append({
                        "shot": sid, "frame": f, "aspect": aspect, "file": str(out_path.relative_to(out_root).as_posix()),
                    })
            if aspect == "9x16":
                sheet = contact_sheet(aspect_items, out_root / "contact_9x16.png", cols=max(1, min(4, len(aspect_items))), thumb_w=270)
            else:
                sheet = contact_sheet(aspect_items, out_root / "contact_16x9.png", cols=4, thumb_w=480)
            sheets.append(str(sheet))
            all_files.append(str(sheet))
        style_manifest["contact_sheets"] = sheets
        write_json(out_root / "manifest.json", style_manifest)
        all_files.append(str(out_root / "manifest.json"))
        files = sorted(set([str(f) for f in assets["files"]] + [str(p_) for _, _, p_ in rendered] + all_files))
        outputs = {
            "dir": str(out_root), "stills": style_manifest["stills"], "contact_sheets": sheets,
            "files": files, "elapsed_s": round(time.perf_counter() - t0, 1),
        }
        out = self._cache_put("styleframes", key, outputs, time.perf_counter() - t0)
        self.log(f"styleframes: {len(style_manifest['stills'])} graded stills + 2 contact sheets in {out['elapsed_s']}s")
        return out

    # ====================================================================== #
    # film (animatic | final)
    # ====================================================================== #
    def stage_animatic(self) -> dict[str, Any]:
        return self._render_film("animatic")

    def stage_final(self) -> dict[str, Any]:
        return self._render_film("final")

    def _render_film(self, mode: str) -> dict[str, Any]:
        p = self.project
        key = self._film_key(mode)
        cached = self._cache_get("final" if mode == "final" else "animatic", key)
        if cached:
            self.log(f"{mode}: cached ({', '.join(Path(v['file']).name for v in cached['masters'].values())})")
            return cached

        assets = self.stage_assets()
        audio = self.stage_audio()
        titles = self.stage_titles()
        shots = self.stage_shots()
        opts = self._film_options(mode)
        work: Path = opts["work"]
        out_dir: Path = opts["out_dir"]
        logs = work / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)
        mp = self._mode_params(mode)
        grade = feel_to_grade(p.feel)
        scrim = scrim_value(p)
        titles_dir = Path(titles["dir"])
        manifest = titles["manifest"]
        blender = self.config.tool("blender")
        scene_py = str(self.config.src_dir / "blender_scene.py")
        blender_code = sha256_file(self.config.src_dir / "blender_scene.py")
        t_stage = time.perf_counter()
        render_reports: list[dict[str, Any]] = []

        # ---- 1. raw plate render (resumable per shot / per frame) -----------
        for shot in p.shots:
            sid = shot["id"]
            frames = int(shot["frames"])
            shot_json = Path(shots["shots"][mode][sid])
            spec = self._shot_spec(shot, mode)
            raw_dir = work / "raw" / sid
            raw_key = sha256_json({"spec": spec, "blender": self.config.pin("blender"), "scene": blender_code})
            cleared = self._marker_dir(raw_dir, ".rork_render_key", raw_key)
            prefix = spec.get("frame_prefix", "f_")
            existing = sum(1 for f in range(frames) if (raw_dir / f"{prefix}{f:04d}.png").exists() and (raw_dir / f"{prefix}{f:04d}.png").stat().st_size > 4096)
            if existing == frames and not self.force and not cleared:
                self.log(f"{mode}: render {sid} raw frames complete ({existing}/{frames}) — skipping Blender")
                render_reports.append({"shot": sid, "frames": frames, "rendered": 0, "skipped": existing, "cached": True})
                continue
            self.log(
                f"{mode}: Cycles render {sid} — {frames} frames @ {mp['width']}x{mp['height']}, "
                f"{mp['samples']} spp, device={opts['device']} ({existing} already on disk) …"
            )
            cmd = [blender, "-b", "--python", scene_py, "--", "--shot", str(shot_json), "--device", str(opts["device"])]
            if self.force:
                cmd.append("--force")
            t1 = time.perf_counter()
            res = run(cmd, log_path=logs / f"render_{sid}.log", timeout=None)
            done = sum(1 for f in range(frames) if (raw_dir / f"{prefix}{f:04d}.png").exists() and (raw_dir / f"{prefix}{f:04d}.png").stat().st_size > 4096)
            if done < frames:
                raise RorkError(f"{mode}: shot '{sid}' incomplete after Blender run ({done}/{frames} raw frames)")
            dt = round(time.perf_counter() - t1, 1)
            tail = next((ln for ln in reversed(res.output.splitlines()) if "RORK_SHOT_DONE" in ln), "")
            self.log(f"{mode}: rendered {sid} in {dt}s — {tail.strip() or 'done'}")
            render_reports.append({"shot": sid, "frames": frames, "rendered": frames - existing, "skipped": existing, "seconds": dt})

        # ---- 2. post-process every aspect ------------------------------------
        ffmpeg = find_ffmpeg(self.config.tool("ffmpeg") if self.config.has_tool("ffmpeg") else None)
        ffprobe = find_ffprobe(self.config.tool("ffprobe") if self.config.has_tool("ffprobe") else None, ffmpeg=ffmpeg)
        masters: dict[str, Any] = {}
        post_reports: dict[str, Any] = {}
        post_code = sha256_file(self.config.src_dir / "post.py")
        for aspect in p.aspects:
            mw, mh = aspect_dims(aspect, int(opts["master_w"]), int(opts["master_h"]))
            # combined marker so stale graded frames are cleared when any post input changes
            grad_marker = make_key({
                "node": f"graded-{mode}", "aspect": aspect, "grade": grade, "scrim": scrim,
                "titles": manifest["aspects"][aspect], "dims": [mw, mh],
                "code": post_code, "fps": p.fps, "frames": p.total_frames,
                "focus": [vertical_focus(p, s) for s in p.shots],
            })
            graded_dir = work / "graded" / aspect
            self._marker_dir(graded_dir, ".rork_post_key", grad_marker, patterns=("f_*.png",))
            for si, shot in enumerate(p.shots):
                sid = shot["id"]
                raw_dir = work / "raw" / sid

                def _log(msg: str) -> None:
                    self.log(f"{mode}: {msg}")

                rep = process_shot(
                    aspect=aspect, raw_dir=raw_dir, out_dir=graded_dir,
                    frame_count=int(shot["frames"]), start_frame=p.shot_start_frame(sid),
                    fps=p.fps, duration=p.duration, grade=grade,
                    overlays=manifest["aspects"][aspect]["shots"][sid], titles_base=titles_dir,
                    master_w=int(opts["master_w"]), master_h=int(opts["master_h"]),
                    is_first=si == 0, is_last=si == len(p.shots) - 1,
                    force=self.force, log=_log, scrim=scrim, crop_focus=vertical_focus(p, shot),
                )
                post_reports.setdefault(aspect, []).append(rep)

            # ---- 3. master with FFmpeg ---------------------------------------
            mp4 = out_dir / f"{p.name}{opts['suffix']}_{aspect}.mp4"
            audio_m = audio_master_spec(p)
            self.log(f"{mode}: FFmpeg master {mp4.name} ({mw}x{mh} @ {p.fps} fps, audio {audio_m['target_lufs']} LUFS) …")
            mres = master_video(
                ffmpeg=ffmpeg, frames_dir=graded_dir, frame_count=p.total_frames, fps=p.fps,
                width=mw, height=mh, out_path=mp4, audio_wav=audio["wav"], duration=p.duration,
                crf=int(opts["crf"]), preset=str(opts["preset"]),
                target_lufs=audio_m["target_lufs"], true_peak=audio_m["true_peak"],
                title=p.title, log_path=logs / f"master_{aspect}.log",
            )
            probe = probe_media(ffprobe, mp4)
            check = verify_media(probe, width=mw, height=mh, fps=p.fps, duration=p.duration, expect_audio=True)
            if not check["ok"]:
                failed = [k for k, v in check["checks"].items() if not v]
                raise RorkError(f"{mode}: master verification failed for {mp4.name}: {', '.join(failed)} | {json.dumps(probe)}")

            # ---- 4. poster frame --------------------------------------------
            poster_cfg = p.section("outputs").get("poster") or {}
            psid = poster_cfg.get("shot") or p.shots[-1]["id"]
            if psid not in {s["id"] for s in p.shots}:
                psid = p.shots[-1]["id"]
            pframe = max(0, min(p.shot_frame_count(psid) - 1, int(poster_cfg.get("frame", p.shot_frame_count(psid) // 2))))
            global_f = p.shot_start_frame(psid) + pframe
            poster_frame = graded_dir / f"f_{global_f:04d}.png"
            poster_mp4_info: dict[str, Any] = {}
            if poster_frame.exists():
                poster_path = out_dir / f"{p.name}{opts['suffix']}_poster_{aspect}.jpg"
                max_w = 1280 if aspect == "16x9" else 1080
                if mode == "animatic":
                    max_w = 960 if aspect == "16x9" else 540
                poster_mp4_info = save_poster(poster_frame, poster_path, quality=93, max_width=max_w)
                poster_mp4_info["file"] = str(poster_path)

            masters[aspect] = {
                "file": str(mp4), "bytes": mres["bytes"], "sha256": mres["sha256"],
                "width": mw, "height": mh, "fps": p.fps, "frames": p.total_frames, "duration": p.duration,
                "probe": probe, "verification": check, "poster": poster_mp4_info or None,
                "encode_s": mres.get("elapsed_s"),
            }
            self.log(
                f"{mode}: master {mp4.name} OK — {mres['bytes'] / 1e6:.2f} MB, "
                f"{probe['video']['width']}x{probe['video']['height']} {probe['video']['fps']} fps, "
                f"{probe['format_duration']:.2f}s, audio {probe['audio']['codec'] if probe.get('audio') else 'none'}"
            )

        report = {
            "project": p.name, "mode": mode, "created_at": now_iso(), "elapsed_s": round(time.perf_counter() - t_stage, 1),
            "plate": {"width": mp["width"], "height": mp["height"], "samples": mp["samples"]},
            "render": render_reports, "post": post_reports, "masters": masters,
        }
        report_path = work / "report.json"
        write_json(report_path, report)
        files = [str(report_path)]
        for m in masters.values():
            files.append(m["file"])
            if m.get("poster"):
                files.append(m["poster"]["file"])
        outputs = {
            "mode": mode, "masters": masters, "dir": str(out_dir), "work": str(work),
            "report": str(report_path), "files": files,
            "elapsed_s": round(time.perf_counter() - t_stage, 1),
        }
        out = self._cache_put("final" if mode == "final" else "animatic", key, outputs, time.perf_counter() - t_stage)
        self.log(f"{mode}: complete in {out['elapsed_s']}s")
        return out

    # ====================================================================== #
    # colab bundle
    # ====================================================================== #
    def stage_colab(self) -> dict[str, Any]:
        from .colab_bundle import build_colab_bundle

        key = self._colab_key()
        cached = self._cache_get("colab", key)
        if cached:
            self.log(f"colab: cached ({Path(cached['zip']).name}, {cached['zip_bytes'] / 1e6:.2f} MB)")
            return cached
        assets = self.stage_assets()
        audio = self.stage_audio()
        titles = self.stage_titles()
        shots = self.stage_shots()
        t0 = time.perf_counter()
        self.log("colab: assembling job bundle + notebook …")
        res = build_colab_bundle(self.project, assets=assets, audio=audio, titles=titles, shots=shots, log=self.log)
        outputs = {
            "zip": str(res["zip"]), "zip_bytes": res["zip_bytes"], "sha256": res["sha256"],
            "notebook": str(res["notebook"]), "staging": str(res["staging"]),
            "job": str(res["job"]), "files": res["files"], "elapsed_s": round(time.perf_counter() - t0, 1),
        }
        out = self._cache_put("colab", key, outputs, time.perf_counter() - t0)
        self.log(f"colab: bundle {Path(res['zip']).name} ({res['zip_bytes'] / 1e6:.2f} MB) + {Path(res['notebook']).name}")
        return out

    # ====================================================================== #
    # plan
    # ====================================================================== #
    def plan(self) -> list[dict[str, Any]]:
        p = self.project
        rows: list[dict[str, Any]] = []

        def status(node: str, key: str | None) -> str:
            if key is None:
                return "always"
            if self.force:
                return "miss (force)"
            return "hit" if self.cache.get(node, key) else "miss"

        # assets (individual sub-nodes)
        geo = p.section("geometry")
        cond = p.section("condition")
        motion = p.section("motion")
        adir = self.build / "assets"
        gk = ck = mk = None
        if geo.get("source"):
            gk = make_key({"node": "geometry", "v": 1, "script": sha256_file(p.path(geo["source"])), "engine": self.config.pin("sculta")})
            rows.append({"stage": "geometry", "status": status("geometry", gk), "detail": f"Sculta → {adir / 'geometry.glb'} + preview PNG"})
        if geo.get("source") and cond.get("script"):
            gpath = adir / "geometry.glb"
            if gpath.exists():
                ck = make_key({
                    "node": "condition", "v": 1, "script": sha256_file(p.path(cond["script"])),
                    "input": sha256_file(gpath), "engine": self.config.pin("hullyeah"),
                    "strict": bool(cond.get("strict", True)),
                })
            rows.append({"stage": "condition", "status": status("condition", ck), "detail": "Hullyeah weld → fix_normals → uv_pack (~1 min)"})
        if motion.get("script"):
            mk = make_key({"node": "motion", "v": 1, "script": sha256_file(p.path(motion["script"])), "engine": self.config.pin("bonedry")})
            rows.append({"stage": "motion", "status": status("motion", mk), "detail": "BoneDry rig + 2.5 s turntable clip"})

        aspec = audio_spec(p)
        ak = make_key({"node": "audio", "v": 1, "spec": aspec, "code": sha256_file(self.config.src_dir / "audio.py")})
        rows.append({"stage": "audio", "status": status("audio", ak), "detail": f"synth '{aspec['preset']}' {aspec['duration']}s @ {aspec['sample_rate']} Hz → audio/score.wav"})
        rows.append({"stage": "titles", "status": "always", "detail": f"{sum(len(s.get('titles') or []) for s in p.shots)} title definitions × aspects {', '.join(p.aspects)}"})
        lk = p.section("lookdev")
        rows.append({"stage": "lookdev", "status": status("lookdev", self._lookdev_key()), "detail": f"Jolteon {lk.get('width', 1280)}x{lk.get('height', 720)} @ {lk.get('spp', 24)} spp (CPU)"})
        for mode in ("preview", "animatic", "final"):
            m = self._mode_params(mode)
            rows.append({"stage": f"shots[{mode}]", "status": "always", "detail": f"{m['width']}x{m['height']}, {m['samples']} spp, adaptive {m['adaptive']}"})
        stills = self._preview_stills()
        rows.append({
            "stage": "styleframes", "status": status("styleframes", self._styleframes_key()),
            "detail": f"{sum(len(v) for v in stills.values())} Cycles stills @ {self._mode_params('preview')['width']}x{self._mode_params('preview')['height']} → "
                      + " + ".join(p.aspects) + " + contact sheets",
        })
        an = self._mode_params("animatic")
        aopts = self._film_options("animatic")
        rows.append({
            "stage": "animatic", "status": status("animatic", self._film_key("animatic")),
            "detail": f"{p.total_frames} frames @ {an['width']}x{an['height']}, {an['samples']} spp (CPU) → "
                      f"{aopts['master_w']}x{aopts['master_h']} + 9:16 masters + audio",
        })
        rows.append({
            "stage": "colab", "status": status("colab", self._colab_key()),
            "detail": f"job bundle (conditioned.glb, score.wav, titles, final shot JSONs) + one-cell notebook",
        })
        fn = self._mode_params("final")
        rows.append({
            "stage": "local-final", "status": status("final", self._film_key("final")),
            "detail": f"OPTIONAL local 1080p final: {p.total_frames} frames @ {fn['width']}x{fn['height']}, {fn['samples']} spp CPU",
        })
        return rows


# --------------------------------------------------------------------------- #
# lookdev script
# --------------------------------------------------------------------------- #
def _lookdev_script_text(asset: str, width: int, height: int, spp: int) -> str:
    return (
        "# generated by Rork — Jolteon fast look-dev still (paths relative to this file)\n"
        "stage = studio_cyclorama(size=4, color=(0.035,0.038,0.045), rough=0.42)\n"
        f'hero = import("{asset}", as="hero") | place(z=0.075)\n'
        'rig = env("studio_3point", ev=-1.2, rot=25)\n'
        '  + area_light("key", size=(0.7,0.45), ev=3.6, temp=3600) | aim(hero, az=42, el=40, dist=1.15)\n'
        '  + area_light("rim", size=(0.22,0.65), ev=4.4, temp=6200) | aim(hero, az=-138, el=26, dist=1.05)\n'
        '  + area_light("fill", size=(0.9,0.9), ev=2.2, temp=6500) | aim(hero, az=-58, el=12, dist=1.5)\n'
        "camera(fov=30) | frame(hero, fill=0.88, az=30, el=10)\n"
        f'render(engine="pt", res=({width},{height}), spp={spp}, tone="agx_punchy", denoise="atrous", bloom=0.02, strict=false)\n'
    )


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
def _stage_view(stage: str, value: Any) -> dict[str, Any]:
    """Compact, JSON-safe summary of each stage result for CLI/MCP output."""
    if not isinstance(value, dict):
        return {"value": value}
    out: dict[str, Any] = {"cached": bool(value.get("cached", False))}
    if stage == "assets":
        for k in ("geometry", "condition", "motion"):
            v = value.get(k)
            if v:
                out[k] = {"engine": v.get("engine"), "elapsed_s": v.get("elapsed_s"), "glb": v.get("glb"), "cached": v.get("cached")}
        out["conditioned"] = value.get("conditioned")
    elif stage == "audio":
        out.update({k: value.get(k) for k in ("wav", "preset", "rms_dbfs", "peak_dbfs", "events")})
    elif stage == "titles":
        man = value.get("manifest", {})
        out["dir"] = value.get("dir")
        out["counts"] = {a: sum(len(v) for v in info.get("shots", {}).values()) for a, info in man.get("aspects", {}).items()}
    elif stage == "lookdev":
        out.update({k: value.get(k) for k in ("status", "png", "elapsed_s", "header", "error") if k in value})
    elif stage == "shots":
        out.update({"dir": value.get("dir"), "modes": {m: len(v) for m, v in (value.get("shots") or {}).items()}})
    elif stage == "styleframes":
        out.update({"dir": value.get("dir"), "contact_sheets": value.get("contact_sheets"), "elapsed_s": value.get("elapsed_s"), "stills": len(value.get("stills") or [])})
    elif "masters" in value:
        out["dir"] = value.get("dir")
        out["elapsed_s"] = value.get("elapsed_s")
        out["masters"] = {
            a: {
                "file": m.get("file"), "bytes": m.get("bytes"),
                "width": m.get("width"), "height": m.get("height"),
                "video": (m.get("probe") or {}).get("video", {}).get("codec"),
                "fps": (m.get("probe") or {}).get("video", {}).get("fps"),
                "duration": (m.get("probe") or {}).get("format_duration"),
                "audio": (m.get("probe") or {}).get("audio"),
                "verified": (m.get("verification") or {}).get("ok"),
                "poster": (m.get("poster") or {}).get("file") if m.get("poster") else None,
            }
            for a, m in (value.get("masters") or {}).items()
        }
    elif "zip" in value:
        out.update({k: value.get(k) for k in ("zip", "zip_bytes", "sha256", "notebook", "elapsed_s")})
    else:
        out.update({k: v for k, v in value.items() if k not in ("files", "cached")})
    return out


def achieve(config: Config, project_ref: str | Path | None = None, target: str = "plan", *, force: bool = False, log: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Run a Rork DAG target for a project and return a JSON-safe result dict."""
    p = load_project(config, project_ref or config.defaults.get("project", ""))
    if target not in TARGETS:
        raise RorkError(f"unknown target '{target}' (available: {', '.join(TARGETS)})")
    pipe = Pipeline(p, force=force, log=log)
    t0 = time.perf_counter()
    result: dict[str, Any] = {
        "ok": True, "project": p.name, "title": p.title, "target": target,
        "force": force, "started_at": now_iso(), "build_dir": str(p.build_dir),
    }
    if target == "plan":
        rows = pipe.plan()
        result["plan"] = rows
        result["summary"] = p.summary()
        result["log"] = []
        result["elapsed_s"] = round(time.perf_counter() - t0, 2)
        return result
    logs: list[str] = []

    def _log(msg: str) -> None:
        logs.append(msg)
        if log:
            log(msg)

    pipe.log = _log
    stages: dict[str, Any] = {}
    for stage in TARGETS[target]:
        fn = getattr(pipe, f"stage_{stage}")
        value = fn()
        stages[stage] = _stage_view(stage, value)
    result["stages"] = stages
    result["log"] = logs
    result["elapsed_s"] = round(time.perf_counter() - t0, 2)
    return result
