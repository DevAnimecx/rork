# M0 — toolchain verification & measurements

M0 proves every tool in the zero-cost chain works on a stock Windows laptop, is driven
through its **real CLI syntax**, and is wired into the `aurora-headphones` vertical slice.

## Machine

| | |
| --- | --- |
| OS | Windows 11 |
| CPU | Intel Core i5-1235U (CPU-only — no CUDA/OptiX; Colab T4 is the GPU path) |
| RAM | 15.7 GB |
| WSL | not installed / not required |
| Python | 3.11+ in `.venv` (NumPy 2.4.6, Pillow 13.0.0, PyYAML 6.0.5, pytest) |

## Pinned tools (`rork.config.json` + `rork doctor`)

| Tool | Location | Version / pin | Checked by | Licence / cost |
| --- | --- | --- | --- | --- |
| Sculta | `tools/bin/sculta.exe` | 0.5.1 | `sculta eval --strict --critique --scene` | local open-source binary, ₹0 |
| Hullyeah | `tools/bin/hullyeah.exe` | 0.4.0 | `hullyeah eval … --strict --out …` | local open-source binary, ₹0 |
| BoneDry | `tools/bin/bonedry.exe` | 0.2.0 | `bonedry eval … --out …` | local open-source binary, ₹0 |
| Jolteon | `tools/bin/jolteon.exe` | v0.1.0, source @ `69f0825a118a519257e09b38261cd80d39f4ec34` | `jolteon eval --no-strict --backend cpu --out …` | open source, ₹0 |
| FFmpeg / ffprobe | `tools/bin/ffmpeg.exe`, `ffprobe.exe` | 8.1.1 (gyan.dev full build) | CLI | LGPL/GPL, ₹0 |
| Blender | `tools/blender/blender-5.3.0-windows-x64/blender.exe` | 5.3.0 | `blender -b --python …` | GPL, ₹0 |
| Fonts | `assets/fonts/` | Lato Light/Regular/Bold, Cormorant Garamond Variable + Italic Variable | `rork doctor` | SIL OFL, ₹0 |
| Colab GPU | generated notebook + `aurora-headphones_job.zip` | free T4 runtime + portable Blender 5.3.0 Linux | `rork/run_job.py` | free tier, ₹0 |

`rork doctor` output on the reference machine (all checks pass):

```
[OK  ] workspace        ...\Rork - 3D Engine
[OK  ] python:numpy     2.4.6
[OK  ] python:PIL       13.0.0
[OK  ] python:yaml      6.0.5
[OK  ] tool:sculta      sculta 0.5.1 (pinned 0.5.1 ✓)
[OK  ] tool:hullyeah    hullyeah 0.4.0 (pinned 0.4.0 ✓)
[OK  ] tool:bonedry     bonedry 0.2.0 (pinned 0.2.0 ✓)
[OK  ] tool:jolteon     jolteon v0.1.0 — Headless pure-Rust/WASM EEVEE-Lite + Cycles-Lite renderer (source @ 69f0825a11)
[OK  ] tool:ffmpeg      ffmpeg version 8.1.1-full_build-www.gyan.dev (pinned 8.1.1 ✓)
[OK  ] tool:ffprobe     ffprobe version 8.1.1-full_build-www.gyan.dev
[OK  ] tool:blender     Blender 5.3.0 (pinned 5.3.0 ✓)
[OK  ] fonts            bundled: CormorantGaramond-Italic-Variable.ttf, CormorantGaramond-Variable.ttf, Lato-Bold.ttf, Lato-Light.ttf, Lato-Regular.ttf
[OK  ] projects         aurora-headphones
[OK  ] project:aurora-headphones 240 frames, feel 'luxury', aspects 16x9, 9x16
All checks passed.
```

No paid API keys are read or required anywhere; the only network access is the Colab
runtime downloading Blender (or the user uploading the bundle to Drive).

## Engine syntax actually used

| Stage | Command (via `rork/engines.py`) | Notes |
| --- | --- | --- |
| Geometry | `sculta eval --strict --critique --scene --out build/<p>/assets/geometry.glb --view iso --size 1024 --render build/<p>/assets/geometry_preview.png projects/<p>/geometry.sculta` | 17-part AURORA model, 6 PBR materials |
| Conditioning | `hullyeah eval --in build/<p>/assets/geometry.glb --strict --out build/<p>/assets/conditioned.glb projects/<p>/condition.hully` | `weld(eps=1e-4, preserve_parts=true) \| fix_normals() \| uv_pack(angle=45, margin=0.01)`; falls back to `--no-strict` if strict lints reject (exit 2) |
| Motion clip | `bonedry eval projects/<p>/motion.bd --out <abs>/build/<p>/assets/motion.glb` | kinematic proxy assembly + `rig_from_parts` + 2.5 s turntable clip (61 samples); `--out` is passed absolute |
| Look-dev | `jolteon eval build/<p>/assets/lookdev.jolt --no-strict --backend cpu --out build/<p>/lookdev/lookdev.png` | generated `.jolt` imports `../assets/conditioned.glb` |
| Shots | `blender -b --python src/rork/blender_scene.py -- --shot build/<p>/shots/<mode>/<shot>.json --device cpu` | Cycles, AgX; `--still-frame N --still-path FILE` for styleframes; raw frames are resumable |

`rork` never calls or emulates engine internals directly; the adapters only spawn these CLIs
with clean, BOM-free scripts and parse their artifacts/logs.

## Measured timings (reference laptop, CPU-only)

| Stage | What ran | Wall time |
| --- | --- | --- |
| `assets` · geometry | Sculta 17-part model → GLB + preview | 0.45 s |
| `assets` · condition | Hullyeah weld + fix_normals + uv_pack → `conditioned.glb` (1.6 MB, V=17208 F=34336) | 24.06 s |
| `assets` · motion | BoneDry proxy rig + 2.5 s clip → `motion.glb` | 0.15 s |
| `audio` | NumPy synth `aurora_pulse` → 10.0 s 48 kHz stereo WAV (RMS −12.04 dBFS, 8.1 s) | ~8 s |
| `titles` | 23 overlays (14 × 16:9, 9 × 9:16) + manifest | 1.0 s |
| `lookdev` | Jolteon 1280×720 @ 24 spp → lookdev.png | 13.2 s |
| `styleframes` | 8 Cycles stills @ 960×540 / 20 spp → 16 graded stills + 2 contact sheets | 305.6 s (~38 s per still incl. post) |
| `animatic` · render | 240 frames @ 480×270, 6 spp, CPU: reveal 267.5 s, detail 261.4 s, orbit 284.8 s, signature 314.1 s | 1027.8 s (~4.3 s/frame) |
| `animatic` · post + master | 480 graded frames (16:9 + 9:16) + 2 FFmpeg H.264/AAC masters (4.86 s + 5.76 s encode) + ffprobe verification + 2 posters | 404.2 s (~0.8 s/frame) |
| `animatic` · re-master (cached frames) | resume after code restart: skips 240 raw renders + 480 graded frames, re-encodes both masters | 14.6 s |
| `colab` bundle | zip (2,777,406 bytes, 40 files) + one-cell notebook | 3.6 s (cached inputs) |
| `local-final` (optional) | 240 frames @ 1920×1080, 96 spp, CPU | **not run** — hours; Colab T4 is the final path |

`docs/colab.md` explains the final render path; the bundle's `run_job.py` was validated
end-to-end on a mini job (4 frames at 160×90 → both aspects → FFmpeg masters → verification →
posters → `results.json`) using the real Blender/FFmpeg binaries (≈17 s render).

## Test suite

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

**54 tests pass** (`.venv`, Python 3.11): util/feel inheritance, spec validation, title
resolution + vertical overrides, audio synthesis determinism, post pipeline (grade, bloom,
grain, fades, crops, overlays at project and animatic resolutions, contact sheets),
content-addressed cache, Colab bundle + notebook contract + standalone `run_job` contract,
master verification, MCP stdio protocol, and pipeline plan/targets/shot specs.

## Tool quirks found during M0 (handled in Rork)

| Symptom | Cause | Handling |
| --- | --- | --- |
| Jolteon `unknown function '\ufeffimport'` | UTF-8 BOM in `.jolt` script | `engines.sanitized_script()` writes a BOM-free temporary sibling and removes it; `util.write_text` never writes a BOM |
| Jolteon exits 1 but wrote a PNG | tool's exit-code behaviour with `--no-strict` | PNG existence is the success criterion |
| `jolteon --version` invalid | flag not supported | `--help` output carries the version; pinned to source commit |
| Hullyeah strict lint failure | strict mode rejects some multi-part geometry | `engines.py` retries `--no-strict` and logs it |
| BoneDry `rig_from_parts()` stalls on the 17-part GLB | tool limitation on large multi-part assemblies | `motion.bd` rigs a kinematic proxy assembly; production spin is keyed in Blender shot JSON from the same 2.5 s / 24 fps grid |
| BoneDry relative `--out` resolved against script dir | tool behaviour | always pass an absolute `--out` |
| `CUEW initialization failed` in Cycles logs | Blender CUDA probe on a machine without CUDA | harmless warning; `--device auto` falls back to CPU |
| `✓`/`—` crash on Windows console | cp1252 stdout | CLI/MCP reconfigure stdout/stderr to UTF-8 with `errors="replace"` |
| PowerShell `Set-Content -Encoding utf8` BOM | editor/shell | repo files written via `write`/Python UTF-8; engines get sanitized copies |

## Vertical-slice verification checklist

| Check | Result |
| --- | --- |
| `rork doctor` | all checks pass |
| `rork plan` | DAG rows + cache statuses for Aurora (13 rows) |
| `assets` | geometry.glb, geometry_preview.png, conditioned.glb, motion.glb, lookdev.jolt |
| `audio` | score.wav 10.0 s 48 kHz stereo, score_meta.json |
| `titles` | 23 overlay PNGs + manifest.json |
| `lookdev` | lookdev.png reviewed |
| `styleframes` | 8 stills → 16 graded + contact_16x9.png / contact_9x16.png reviewed |
| `animatic` | 240 rendered plates → 16:9 + 9:16 masters (960×540 / 540×960, 24 fps, 10.00 s, H.264 yuv420p + AAC stereo 48 kHz, `verified=True`, posters + report.json) |
| `colab` | `colab/aurora-headphones_job.zip` (2.78 MB, 40 files) + `colab/Rork_Aurora_Colab.ipynb` with `JOB_URL` auto-download; release asset on GitHub; one-click Colab link in README |
| remote runner | mini job on real Blender + FFmpeg → verified MP4s + results.json |
| pytest | 54 passed |
