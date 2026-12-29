# Rork

**Rork** is a ₹0, open-source cinematic content engine for AI agents. One agent-callable
DAG — `achieve` — drives a local Windows toolchain (Sculta → Hullyeah → BoneDry → Jolteon →
Blender → FFmpeg) and prepares a self-contained bundle for a free Google Colab GPU final
render. No paid APIs, no paid render farm, no proprietary software.

The repository ships one complete vertical slice: **`aurora-headphones`**, a 10-second
1920×1080 / 24 fps promo for wireless over-ear headphones delivered in **16:9** and **9:16**.

| Surface | What it produces |
| --- | --- |
| `assets` | `geometry.glb` (Sculta), `conditioned.glb` (Hullyeah), `motion.glb` (BoneDry) |
| `audio` | `score.wav` — procedural 48 kHz stereo score (NumPy synth) |
| `titles` | Transparent typography overlays for every aspect × shot (Pillow) |
| `lookdev` | Fast Jolteon look-dev still on the conditioned mesh |
| `styleframes` | Cycles preview plates → graded 16:9 + 9:16 stills + contact sheets |
| `animatic` | Low-res local Cycles render → post → H.264/AAC master MP4s (end-to-end check) |
| `colab` | `colab/<project>_job.zip` + one-cell Colab notebook for the 1080p GPU final |
| `local-final` | Optional full-quality 1080p Cycles render on this machine (slow, CPU) |
| `all` | assets → audio → titles → lookdev → styleframes → animatic → colab |

## Run the 1080p final on a free Colab T4 — one link

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/DevAnimecx/rork/blob/main/colab/Rork_Aurora_Colab.ipynb)

**<https://colab.research.google.com/github/DevAnimecx/rork/blob/main/colab/Rork_Aurora_Colab.ipynb>**

Open the link → sign in with any Google account → confirm **Runtime → Change runtime type →
T4 GPU** → **Runtime → Run all**. The single cell downloads the job bundle (GitHub release
asset, `rork.config.json → colab.job_url`), downloads portable Blender 5.3.0 Linux, renders
all 240 frames at 1920×1080 / 96 spp on the T4, finishes the 16:9 and 9:16 masters with
audio, verification and posters, and saves them to `MyDrive/Rork/aurora-headphones/`.
Nothing needs to be uploaded by hand. See [`docs/colab.md`](docs/colab.md) for details and
troubleshooting.

## How it works

```
projects/<name>/rork.yaml          ← the film: format, feel, shots, lights, titles, delivery
        │
        ▼
  Sculta ── geometry.glb ──► Hullyeah ── conditioned.glb ─┐
  BoneDry ─ motion.glb (rig + clip)                        │
  Feel Engine (YAML) ─ look / grade / typography / audio  │
  NumPy synth ── score.wav                                 │
  Pillow ── titles/<aspect>/*.png                          │
        │                                                  │
        ▼                                                  ▼
  Blender Cycles  (blender_scene.py, per-shot JSON) ── raw plates f_0000.png …
        │
        ▼
  rork/post.py  (grade · bloom · vignette · scrim · grain · fades · titles · 9:16 crop)
        │
        ├──► FFmpeg masters + loudness (-14 LUFS) + ffprobe verification + posters
        └──► colab/<project>_job.zip + Rork_<Project>_Colab.ipynb  → free Colab T4 GPU
```

Everything is content-addressed under `.rork/cache/<project>/<node>/`; artifacts go to
`build/<project>/`, animatic masters to `build/<project>/animatic/`, final masters to
`output/<project>/`, and the Colab handoff to `colab/`.

## Quick start (Windows)

Requirements: Windows 10/11, Python 3.11+, and the portable tools placed under `tools/`
(see [`docs/m0-verification.md`](docs/m0-verification.md) for exact pins and versions).

```powershell
# 1. Python environment (uv is optional; plain `python -m venv .venv` works too)
uv venv --python 3.11
uv pip install --python .venv\Scripts\python.exe -e . pytest

# 2. Check the toolchain, fonts, deps and projects
.\.venv\Scripts\python.exe -m rork doctor

# 3. See the DAG + cache status for a project (no execution)
.\.venv\Scripts\python.exe -m rork plan

# 4. Run targets
.\.venv\Scripts\python.exe -m rork achieve aurora-headphones --target assets
.\.venv\Scripts\python.exe -m rork achieve aurora-headphones --target styleframes
.\.venv\Scripts\python.exe -m rork achieve aurora-headphones --target animatic
.\.venv\Scripts\python.exe -m rork achieve aurora-headphones --target colab
# or everything in sequence:
.\.venv\Scripts\python.exe -m rork achieve aurora-headphones --target all
```

Installed console scripts (`rork`, `rork-mcp`) work the same way after the editable install:
`.\.venv\Scripts\rork.exe plan`.

Run the test suite with:

```powershell
.\.venv\Scripts\python.exe -m pytest
```

## Use Rork from OpenCode

The project ships an OpenCode V2 MCP configuration at [`.opencode/opencode.jsonc`](.opencode/opencode.jsonc)
that registers a **single tool** — `rork_achieve` (grouped under Code Mode as
`tools.rork.achieve`):

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "rork": {
        "type": "local",
        "command": [".venv/Scripts/python.exe", "-m", "rork.mcp"],
        "cwd": ".",
        "protocol": "legacy"
      }
    }
  }
}
```

From an OpenCode session in this workspace the agent calls it directly:

```js
// Code Mode
await tools.rork.achieve({ project: "aurora-headphones", target: "plan" })
await tools.rork.achieve({ project: "aurora-headphones", target: "colab" })
```

Tool inputs: `project` (default: `aurora-headphones`), `target` (see the table above, default
`plan`), `force` (boolean). The tool returns the JSON result; progress logs stream to stderr.
Project skills under [`.opencode/skills/`](.opencode/skills/) teach agents how to orchestrate the
pipeline (`rork-orchestrator`), author new projects (`rork-project-author`) and run the Colab
final (`rork-colab`).

The MCP server is stateless, speaks JSON-RPC over stdio (newline-delimited and
`Content-Length` framing), and can also be run manually: `.\.venv\Scripts\rork-mcp.exe`.

## CLI reference

```
rork doctor [--json]                 verify tools, fonts, Python deps and projects
rork projects [--json]               list projects under projects/*/rork.yaml
rork info [project] [--json]         shots, timings and summary for a project
rork plan [project] [--json]         DAG + cache status, no execution
rork achieve [project] --target T    run a target (plan|assets|audio|titles|lookdev|shots|
                                     styleframes|animatic|colab|local-final|all)
           [--force] [--json]
rork cache stats [--json]            inspect content-addressed cache
rork cache clear [--project P] [--node N]
rork mcp                             run the MCP stdio server
rork version
```

`--json` on `achieve` prints progress to stderr and a single JSON document to stdout.
`--force` ignores cache entries and re-renders/re-posts.

## The vertical slice — `aurora-headphones`

*10 seconds · 1920×1080 · 24 fps · 240 frames · 16:9 + 9:16 · feel: `luxury`*

| # | Shot | Frames | Beat |
| --- | --- | --- | --- |
| 1 | `reveal` | 0–59 | Hero reveal — warm key rises while the gold plate turns to camera |
| 2 | `detail` | 60–119 | Macro on the milled champagne-gold earcup, "CRAFT 01 · Aerospace titanium / Hand-finished gold." |
| 3 | `orbit` | 120–179 | Slow arc around the whole silhouette; feature row (16:9) / consolidated line (9:16) |
| 4 | `signature` | 180–239 | Pull-back to lockup — **AURORA** / *Silence, engineered.* |

Read the full treatment in [`docs/aurora-headphones.md`](docs/aurora-headphones.md).
After running the pipeline, look at:

- `build/aurora-headphones/styleframes/contact_16x9.png` and `contact_9x16.png`
- `build/aurora-headphones/animatic/aurora-headphones_animatic_16x9.mp4` and `_9x16.mp4`
- `colab/aurora-headphones_job.zip` and `colab/Rork_Aurora_Colab.ipynb`
- (after the Colab run) `output/aurora-headphones/` — final 1080p masters, posters, `results.json`

## Zero-cost guarantee

| Layer | Tool | Licence / cost |
| --- | --- | --- |
| Geometry | Sculta 0.5.1 | local open-source binary, ₹0 |
| Conditioning | Hullyeah 0.4.0 | local open-source binary, ₹0 |
| Motion clip | BoneDry 0.2.0 | local open-source binary, ₹0 |
| Look-dev | Jolteon v0.1.0 (built from source) | open source, ₹0 |
| Render | Blender 5.3.0 (Cycles) | GPL, ₹0 |
| Audio | Rork NumPy synth | open source, ₹0 |
| Typography | Pillow + Lato / Cormorant Garamond (OFL) | ₹0 |
| Mastering | FFmpeg 8.1.1 | LGPL/GPL build, ₹0 |
| Final 1080p GPU | Google Colab free T4 runtime + portable Blender | ₹0 (free tier) |

No paid API keys are read or required anywhere in the pipeline. Interactive engines are only
run through their actual CLIs (`sculta eval`, `hullyeah eval`, `bonedry eval`, `jolteon eval`);
Rork never re-implements or forks them.

## Repository layout

```
rork.config.json            tool paths, pinned versions, Colab Blender URL
projects/aurora-headphones/ the film: rork.yaml + geometry.sculta + condition.hully + motion.bd
src/rork/                   pipeline + CLI + MCP server + Blender renderer + post/master
  feel/presets/*.yaml       executable Feel presets: luxury, energetic, editorial, minimal
  pipeline.py               DAG, keys, stage_* functions, achieve()
  blender_scene.py          Cycles shot renderer (runs inside Blender)
  post.py / titles.py / audio.py / master.py
  colab_bundle.py / run_job.py   portable Colab job + runner
  cli.py / mcp.py / doctor.py / cache.py / engines.py / shotspec.py / spec.py / config.py
assets/fonts/               bundled OFL fonts (Lato, Cormorant Garamond + licences)
.opencode/                  project MCP config + Rork skills for OpenCode agents
colab/                      generated job zip + one-cell notebook
docs/                       architecture, feel engine, treatment, Colab guide, verification
tests/                      pytest suite (55 tests)
```

## Documentation

- [`docs/architecture.md`](docs/architecture.md) — DAG, caching, artifacts, module map, Colab job format
- [`docs/feel-engine.md`](docs/feel-engine.md) — executable presets, inheritance, overrides, adding a feel
- [`docs/aurora-headphones.md`](docs/aurora-headphones.md) — creative treatment + what the spec controls
- [`docs/colab.md`](docs/colab.md) — free-GPU final render step by step, resume, troubleshooting
- [`docs/m0-verification.md`](docs/m0-verification.md) — toolchain pin table, measured timings, test results

## Known limitations & what is next

- **Final 1080p render happens in Colab**, not on this laptop (CPU-only; a single 1080p / 96 spp
  plate takes minutes). The Colab notebook and bundle are generated and their runner is verified
  locally on a mini job, but the T4 run itself is a manual handoff (see `docs/colab.md`).
- **9:16 is a centre crop of 16:9 plates** with a per-shot `focus_x` bias, plus dedicated 9:16
  title overlays. It is not a native portrait camera; the `orbit` shot's vertical framing is a
  tight close-up.
- **BoneDry rigs a kinematic proxy assembly** (`motion.bd`) rather than the full 17-part mesh,
  because rigging the full GLB hangs the tool. The turntable spin in Blender comes from the
  shot JSON; the BoneDry clip is produced and cached as part of the asset stage.
- Deferred: optional `wrong-planner` creative planning layer, multi-VM Colab sharding,
  unattended Colab login, RootCause environment baking, arbitrary character/fluid work.
