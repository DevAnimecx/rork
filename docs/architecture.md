# Architecture

Rork is a thin Python orchestration layer. It does not fork, patch or re-implement the
engines — it feeds them clean inputs, hashes what it produced, and composes the pieces into
one content-addressed DAG behind a CLI and a single MCP tool.

```
                    ┌───────────────────────────────────────────────┐
  OpenCode agent ──►│  achieve(project, target, force)              │◄── CLI: rork achieve
  (tools.rork)      │  src/rork/pipeline.py                         │
                    └───────────────┬───────────────────────────────┘
                                    │
   ┌─────────┬──────────┬───────────┼───────────┬────────────┬──────────────┐
   ▼         ▼          ▼           ▼           ▼            ▼              ▼
 assets    audio      titles     lookdev      shots      styleframes     animatic / colab
 Sculta   NumPy       Pillow     Jolteon      JSON       Blender         Blender + post
 Hullyeah synth       overlay    still        specs      stills +        + FFmpeg  (or bundle
 BoneDry              PNGs                                 post          for Colab GPU)
```

Every target is just a list of stage functions (see `TARGETS` in `src/rork/pipeline.py`):

| Target | Stages executed |
| --- | --- |
| `plan` | none — prints the DAG, cache status and project summary |
| `assets` | `stage_assets` |
| `audio` | `stage_audio` |
| `titles` | `stage_titles` |
| `lookdev` | `stage_assets` → `stage_lookdev` |
| `shots` | `stage_assets` → `stage_shots` |
| `styleframes` | assets → titles → shots → Cycles preview stills → graded stills → contact sheets |
| `animatic` | assets → audio → titles → shots → Cycles low-res render → post → FFmpeg → poster |
| `colab` | assets → audio → titles → shots → `colab_bundle.py` (zip + notebook) |
| `local-final` | same as `animatic` at 1920×1080 with final samples/encoding |
| `all` | assets, audio, titles, lookdev, styleframes, animatic, colab |

## Module map (`src/rork/`)

| Module | Responsibility |
| --- | --- |
| `config.py` | load `rork.config.json` (tool paths, pins, build/cache dirs, Colab URL) |
| `util.py` | BOM-free text I/O, JSON, SHA-256 helpers, `run()` wrapper with logs and timeouts |
| `cache.py` | content-addressed store `.rork/cache/<project>/<node>/<key>.json`; `get()` verifies every `outputs.files` path still exists; `put()`, `clear()`, `stats()` |
| `spec.py` | load/validate `projects/<name>/rork.yaml`, resolve the Feel preset, compute shot timings, fill camera defaults |
| `feel/` | Feel Engine: YAML presets (`luxury`, `energetic`, `editorial`, `minimal`), `extends` inheritance, override merge, `feel_to_grade()` |
| `engines.py` | adapters for Sculta / Hullyeah / BoneDry / Jolteon CLIs; strips UTF-8 BOM via temporary clean sibling copies; Hullyeah strict→no-strict fallback |
| `shotspec.py` | turns project + shot + feel + resolution into a complete `blender_scene.py` shot JSON |
| `blender_scene.py` | runs **inside Blender**: loads the GLB, builds cyclorama + polar lights + emissive bokeh, animates camera/product/spin, renders Cycles (AgX) PNG plates; resumable per frame |
| `titles.py` | renders transparent RGBA typography overlays per aspect/shot + `manifest.json`; `resolve_item()` applies feel styles and `vertical` overrides |
| `audio.py` | deterministic NumPy score synthesizer (`aurora_pulse`, `kinetic_drive`, `quiet_editorial`, `clean_minimal`) → 48 kHz stereo 16-bit WAV + `score_meta.json` |
| `post.py` | per-frame finishing: sRGB grade (contrast/lift/tints/saturation), bloom, vignette, scrim, grain, fades, title compositing, 9:16 centre crop with `crop_focus`, upscale; `process_shot()`, `render_still()`, `contact_sheet()` |
| `master.py` | FFmpeg H.264/AAC encode (BT.709, `loudnorm` target LUFS), `ffprobe` parse, `verify_media()`, posters, previews |
| `pipeline.py` | `Pipeline` (keys, stages, plan) and `achieve()` — the single public entry point |
| `colab_bundle.py` | stages `job.zip` (self-contained inputs + runtime modules) and the one-cell notebook |
| `run_job.py` | standalone remote runner inside `job.zip`: render → post → master → verify → posters → `results.json` |
| `doctor.py` | `rork doctor` checks (tools + versions vs pins, fonts, Python deps, projects) |
| `cli.py` / `__main__.py` | argparse CLI (`python -m rork …`, `rork …`) |
| `mcp.py` | stdio MCP server with one tool, `achieve` (`rork-mcp`, `python -m rork.mcp`) |

## Content-addressed caching

Each cache node is a JSON file named by `sha256(canonical_json(key))` under
`.rork/cache/<project>/<node>/`. Keys are built from everything that can change the output:

| Node | Key ingredients |
| --- | --- |
| `geometry` | source `.sculta` hash, Sculta pin |
| `condition` | `.hully` hash, `geometry.glb` hash, Hullyeah pin, strict flag |
| `motion` | `.motion.bd` hash, BoneDry pin |
| `audio` | audio spec (preset, bpm, duration, sample rate, seed, sections), `audio.py` hash |
| `lookdev` | generated `.jolt` text, conditioned GLB hash, Jolteon pin |
| `styleframes` | project YAML, resolved feel, preview section, still frame map, titles key, source tree fingerprint, pins |
| `animatic` / `final` | project + feel + audio + titles key + source fingerprint + pins + resolved mode options (paths, size, CRF, preset, device) |
| `colab` | project + feel + source fingerprint + pins + Colab config/Blender URL + notebook name |

A `Cache.get()` hit is only valid when **every path listed in `outputs.files` exists and is
non-empty**. The source fingerprint hashes all `src/rork/*.py`, so code changes invalidate
cached entries conservatively.

Long-running frame directories carry their own markers so stale frames are not reused after a
spec change:

- raw plates: `<raw_dir>/.rork_render_key` = hash of shot JSON + Blender pin + `blender_scene.py` hash. When it changes, existing `*.png` in that directory are deleted.
- graded frames: `.rork_post_key` = hash of grade, scrim, titles manifest for that aspect, master dims, `post.py` hash, fps, frames, per-shot vertical focus. Stale `f_*.png` are cleared.
- The animatic/final stage is **resumable**: raw frames already on disk are skipped by
  `blender_scene.py` (unless `--force`), and post frames already on disk are skipped by
  `process_shot()` (unless `force`).

## Artifacts

```
build/<project>/
  assets/     geometry.glb, geometry_preview.png, conditioned.glb, motion.glb, lookdev.jolt
  audio/      score.wav, score_meta.json
  titles/     manifest.json + 16x9/*.png + 9x16/*.png
  lookdev/    lookdev.png
  shots/      preview/<shot>.json, animatic/<shot>.json, final/<shot>.json
  preview/    raw/<shot>_<frame>.png (styleframe plates), tmp/<shot>/f_*.png
  styleframes/ 16x9/<shot>_<frame>.png, 9x16/…, contact_16x9.png, contact_9x16.png, manifest.json
  animatic/   raw/<shot>/f_*.png, graded/<aspect>/f_*.png, logs/, report.json
  final/      same layout as animatic for the optional local 1080p run
  colab/job/  staged bundle contents
  logs/       sculta.log, hullyeah.log, bonedry.log, jolteon.log, styleframe logs, animatic_*.log
output/<project>/   local-final masters (if run): <project>_<aspect>.mp4, posters, results
colab/              <project>_job.zip, Rork_<Project>_Colab.ipynb
```

Note: the animatic masters are written to `build/<project>/animatic/` (not `output/`); only
`local-final` and Colab write to `output/<project>/`.

## Shot JSON contract

`shotspec.shot_render_spec()` emits the full spec consumed by `blender_scene.py`:

- `width`, `height`, `fps`, `frame_count`, `samples`, `adaptive_threshold`, `denoise`
- `view_transform` / `look` / `exposure` from the Feel look (AgX)
- `asset` and `out_dir` — **relative to the directory holding the shot JSON** (portable across
  Windows/Linux and between `build/` and the Colab bundle)
- `frame_prefix` (`f_`), `product` (`lift`, `spin_start`, `spin_end`, `spin_ease`)
- `world` and `backdrop` from the Feel `scene` section (may be overridden per shot/project)
- `camera` (`start`/`end`: `az`, `el`, `dist`, `fov`, `target`; `fstop`, `ease`)
- `lights` (polar `az`/`el`/`dist`, `energy` scalar or `[start, end]`, `size`, linear `color`, `aim`, optional `spot_size`/`spot_blend`)
- `bokeh` (emissive spheres: `pos`, `radius`, linear `color`, `strength`)

`blender_scene.py` supports `--still-frame N --still-path FILE` for preview stills, and
`--frame-offset N --frame-limit N` for partial tests; `--device auto|cpu|gpu` tries
OPTIX/CUDA/HIP/METAL/ONEAPI then falls back to CPU. Progress lines `RORK_SHOT_START` /
`RORK_SHOT_DONE` are printed for logs and the remote runner.

## Post pipeline (`post.py`)

Plates come out of Blender clean AgX renders. Finishing happens in Python/NumPy:

1. **Aspect**: 16:9 → `master_w × master_h`; 9:16 → centre-crop a 9:16 window from the 16:9
   plate (`crop_focus` in 0..1 biases horizontally, default 0.5), then Lanczos upscale to
   `master_h × master_w`.
2. **Grade**: exposure-safe contrast around `pivot`, lift, shadow/highlight tints, saturation.
3. **Bloom**: threshold + separable Gaussian at reduced resolution, screen blend.
4. **Atmosphere**: radial vignette, smoothstep bottom scrim (behind titles), deterministic
   per-frame film grain seeded by `10007 + global_frame * 7919`.
5. **Fades**: global fade-in/out plus optional per-shot dip (`grade.shot_fade_out_s`).
6. **Titles**: overlays are cached RGBA PNGs; per overlay `start`/`end`/`fade_in`/`fade_out`/
   `rise` produce a smooth eased alpha and vertical offset.
7. Saved as 8-bit RGB PNG; memory stays low because each frame is processed independently.

## Colab job format (`job.zip`)

```
job.json            project, title, fps, duration, frames, width, height, aspects, master_dims,
                    grade, scrim, render (samples/adaptive/denoise), shots[{id, frames,
                    start_frame, crop_focus, overlays{aspect}}], titles_dir, audio, master
                    (crf, preset, bitrate, target_lufs, true_peak), poster{shot, frame,
                    global_frame}, blender_url, pipeline{rork_version, pinned, code hashes}
shots/<id>.json     final-quality shot JSONs: 1920x1080, 96 spp, asset ../assets/conditioned.glb,
                    out_dir ../render/<id>/raw
assets/conditioned.glb
audio/score.wav (+ score_meta.json)
titles/…            every overlay PNG + manifest.json
rork/               __init__.py util.py post.py master.py run_job.py blender_scene.py
README.txt, checksums.json
```

The zip is ~2.8 MB for Aurora because the overlay PNGs are mostly transparent and the GLB is
1.6 MB. `rork/run_job.py` depends only on the standard library + NumPy + Pillow + FFmpeg;
it never imports `yaml`, `spec.py` or the local workspace.

## MCP server (`mcp.py`)

- Transport: JSON-RPC 2.0 over stdio, newline-delimited responses; accepts both
  newline-delimited and `Content-Length:`-framed input.
- Handshake: `initialize` (echoes requested protocol version, capabilities `tools.listChanged=false`,
  server name `rork`, instructions for the model), `notifications/initialized`, `ping`.
- Methods: `tools/list`, `tools/call`, `resources/list` (empty), `prompts/list` (empty),
  `shutdown`, `exit`.
- Tool: `achieve` with `{project?, target?, force?}`; returns a text content block containing
  the pretty-printed JSON result, `isError` on failure. Progress logs go to stderr only.
- Errors: unknown method → JSON-RPC `-32601`; unknown tool → `-32602`; parse errors →
  `-32700`; tool failures are reported in the result with `isError: true`.
- The workspace config is loaded lazily so the server starts even before the workspace is valid.

## Robustness details

- **UTF-8 BOM**: PowerShell's `Set-Content -Encoding utf8` and some editors add a BOM, which
  breaks Jolteon and other engines. `util.write_text` never writes a BOM, and `engines.py`
  strips any existing BOM by handing the engine a clean temporary sibling file (so relative
  `import()` statements still resolve).
- **Engine syntax**: only real CLI syntax is used — `sculta eval`, `hullyeah eval`, `bonedry eval`,
  `jolteon eval`. See `docs/m0-verification.md`.
- **BoneDry output paths**: `--out` is always passed as an absolute path because some builds
  resolve relative output paths against the script directory.
- **Jolteon**: `--no-strict`, PNG existence is the success criterion (exit code 1 with a written
  PNG is treated as success); `jolteon --version` is not a valid flag, `--help` prints the version.
- **Windows console encoding**: CLI/MCP reconfigure stdout/stderr to UTF-8 with `errors="replace"`.
