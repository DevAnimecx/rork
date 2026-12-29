---
name: rork-colab
description: Prepare, explain, or troubleshoot Rork's free Google Colab GPU final render — build the self-contained job bundle and one-cell notebook, verify bundle contents, upload to Colab/Drive, resume interrupted renders, or run rork/run_job.py manually. Use when the user asks about the 1080p final render, Colab handoff, or the job zip/notebook.
---

# Rork Colab final render (free T4 GPU)

Local Rork runs previews (styleframes), the low-res animatic and all CPU-friendly stages. The
**1080p / 96 spp final** is rendered by the generated Colab notebook on a free T4 runtime.

## Build the handoff

```powershell
.\.venv\Scripts\python.exe -m rork achieve aurora-headphones --target colab
```

or `tools.rork.achieve({ project: "aurora-headphones", target: "colab" })`.

Outputs:

- `colab/<project>_job.zip` — self-contained bundle (~2.8 MB for Aurora):
  `job.json`, `shots/<id>.json` (1920×1080, 96 spp, `asset: ../assets/conditioned.glb`,
  `out_dir: ../render/<id>/raw`), `assets/conditioned.glb`, `audio/score.wav`,
  `titles/` (all overlay PNGs + `manifest.json`), `rork/{__init__,util,post,master,run_job,
  blender_scene}.py`, `README.txt`, `checksums.json`.
- `colab/<notebook>.ipynb` — one markdown cell + one code cell. The notebook checks
  `/content/<job>.zip` and `MyDrive/Rork/<job>.zip`, mounts Drive in `try/except`, extracts
  into `/content/rork_work`, downloads portable Blender from `rork.config.json →
  colab.blender_url` if no `/content/blender*/blender` exists, then runs
  `rork/run_job.py --device gpu`.

Re-run `colab` after editing inputs (project YAML, feel, titles, audio, `post.py`,
`master.py`, `blender_scene.py`, `run_job.py`, Colab config); its cache key covers all of
them. See `docs/colab.md` for the full guide.

## Handoff steps for the user

1. Open <https://colab.research.google.com> → upload `colab/Rork_Aurora_Colab.ipynb`.
2. **Runtime → Change runtime type → T4 GPU**.
3. Upload `colab/aurora-headphones_job.zip` to `/content` (drag into Files) or put it in
   `MyDrive/Rork/`.
4. **Runtime → Run all** (single cell).
5. Deliverables land in `MyDrive/Rork/aurora-headphones/` (or
   `/content/rork_output/aurora-headphones/` if Drive is unavailable):
   `aurora-headphones_16x9.mp4`, `aurora-headphones_9x16.mp4`, two poster JPEGs,
   `results.json` (ffprobe data + verification checks + render/post timings).

## What `run_job.py` does (bundle contract)

1. Renders each shot with `blender -b --python rork/blender_scene.py -- --shot shots/<id>.json
   --device gpu` (OPTIX → CUDA → HIP → METAL → ONEAPI → CPU fallback; logs
   `RORK_SHOT_START` / `RORK_SHOT_DONE`). Existing raw frames > 4 KB are skipped, so re-running
   resumes.
2. Post-processes each shot for every aspect via `post.process_shot()` — passing the project's
   **base** `job["width"] × job["height"]` (not the swapped 9:16 dims; `post` derives 9:16
   itself) with the shot's `overlays[aspect]`, `start_frame`, `crop_focus`, grade and scrim.
3. Masters each aspect with FFmpeg (`master.master_video`): H.264 High, yuv420p, BT.709,
   CRF 16, preset slow, AAC 192k 48 kHz stereo, `loudnorm` to `target_lufs` (−14 LUFS),
   `faststart`, trimmed to `duration`.
4. Verifies with `master.verify_media()` (codec, pix_fmt, dimensions, fps within 0.02,
   duration within 0.12 s, AAC stereo 48 kHz) — raises on failure.
5. Exports posters from `job["poster"]` (Aurora: `signature` frame 34 = global frame 214) and
   copies masters/posters/`results.json` to `--out`.

Manual run: `python rork/run_job.py --job job.json --blender /path/to/blender --device gpu
--work work --out deliverables [--shots a,b] [--skip-render] [--skip-master] [--force]
[--ffmpeg PATH] [--ffprobe PATH]`.

## Verifying locally without a GPU

A full 1080p local run is too slow on CPU. Instead validate the bundle mechanics with a
**mini job**: extract the zip to a scratch folder, patch `job.json` + `shots/reveal.json` to
4 frames at 160×90, 4 spp, `duration = 4/24`, `master_dims = {16x9: [160, 90], 9x16: [90, 160]}`,
`master.preset = "veryfast"`, and run `run_job.py` with `--device cpu --blender
<tools/blender/.../blender.exe> --ffmpeg tools/bin/ffmpeg.exe --ffprobe tools/bin/ffprobe.exe`.
Expect both MP4s verified and posters/results.json written. (The scratch script
`scratch/mini_colab_test.py` does exactly this.)

## Guardrails

- **Never claim the 1080p final exists locally** until a real Colab run has produced
  `output/aurora-headphones/…` (or the user downloaded `results.json` with
  `verification.ok: true`). The bundle/notebook being ready is not the final render.
- No paid APIs, no Colab Pro features, no persistent storage assumptions: free T4 + portable
  Blender + FFmpeg only. `loudnorm` and all post effects run inside the bundle — nothing
  depends on the local workspace at run time.
- The notebook keeps `/content/rork_work` for the life of the runtime. On runtime recycling,
  re-running the cell starts from fresh raw frames; a `.bundle_sha` marker clears stale
  `render/`, `work/graded/`, `work/out/` when the zip changes.
- Runtime modules copied into the bundle must stay free of BOM and of local-only imports
  (`yaml`, `rork.spec`, etc.); `run_job.py` relies only on stdlib + NumPy + Pillow + FFmpeg.
