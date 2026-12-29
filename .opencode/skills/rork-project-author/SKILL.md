---
name: rork-project-author
description: Author or modify a Rork film project — write projects/<name>/rork.yaml (format, feel, shots, cameras, lights, bokeh, titles, delivery), create Feel Engine presets, and write real Sculta / Hullyeah / BoneDry scripts. Use when adding a new project, changing shots or titles, creating a feel, or building procedural geometry.
---

# Authoring Rork projects

A project is `projects/<name>/rork.yaml` plus optional engine scripts in the same folder.
`rork plan` loads and validates it (`src/rork/spec.py`), resolves the Feel preset and prints
the DAG, so use it as your linter after every edit.

## Minimal `rork.yaml`

```yaml
name: my-film              # lowercase slug: a-z 0-9 - _
title: "MY FILM — subtitle"
feel: luxury               # or energetic | editorial | minimal | {preset: …, …overrides}

format: {width: 1920, height: 1080, fps: 24, duration: 2.0}   # shots MUST sum to duration*fps

geometry: {engine: sculta, source: geometry.sculta}            # optional; omit → warning
condition: {engine: hullyeah, script: condition.hully, strict: true}
motion: {engine: bonedry, script: motion.bd, strict: true}

lookdev: {width: 1280, height: 720, spp: 24}
preview: {width: 960, height: 540, samples: 20, adaptive_threshold: 0.03, stills: {default: [6, 57]}}
animatic: {width: 480, height: 270, samples: 6, adaptive_threshold: 0.05, denoise: true, crf: 23, preset: veryfast}
render: {samples: 96, adaptive_threshold: 0.015, denoise: true}

audio: {preset: aurora_pulse, bpm: 120, sample_rate: 48000, duration: 2.0, target_lufs: -14.0, true_peak: -1.5, seed: 1}

outputs:
  aspects: [16x9, 9x16]
  crf: 16
  preset: slow
  poster: {shot: one, frame: 24}
  vertical: {focus_x: 0.5}

colab: {notebook: Rork_My_Film_Colab.ipynb}

shots:
  - id: one
    gloss: "What happens in this shot"
    frames: 48
    product: {lift: 0.075, spin_start: 14, spin_end: 0, spin_ease: smooth}
    camera:
      start: {az: 48, el: 7, dist: 0.86, fov: 30, target: [0.0, 0.0, 0.132]}
      end:   {az: 60, el: 10, dist: 0.90, fov: 30, target: [0.0, 0.0, 0.126]}
      ease: smooth
      fstop: 4.0
    look: {exposure: 0.12}          # optional per-shot override
    vertical_crop: {focus_x: 0.535}  # optional 9:16 crop bias
    lights:
      - {name: key, type: area, az: 48, el: 32, dist: 1.25, energy: [45, 80], size: [0.9, 0.7], color: [1.0, 0.807, 0.651], aim: [0.0, 0.0, 0.14]}
    bokeh:
      - {pos: [0.5, 1.02, 0.07], radius: 0.01, color: [1.0, 0.52, 0.18], strength: 14}
    titles:
      - id: wordmark
        type: text
        style: wordmark
        text: "AURORA"
        size: 38
        x: 0.5
        y: 0.026
        align: center
        start: 0.5
        end: 2.0
        fade_in: 0.75
        rise: 12
        vertical: {y: 0.022, size: 34, tracking: 20}
```

Validation rules enforced by `spec.py`:

- `name` and every shot/title `id` are lowercase slugs; duplicate ids are rejected.
- Camera `start`/`end` need `az`, `el`, `dist` (> 0.01 m). Missing `fov`/`target` are filled from
  the Feel preset (`default_fov`, default target `[0, 0, 0.13]`); `fstop` and `ease` default
  from the Feel. `end` defaults to `start`.
- Each shot needs at least one light with `name` and `energy`.
- Titles: `type` is `text` (default) or `line`; text titles need `text`; optional `font` must be
  one of `lato-light`, `lato-regular`, `lato-bold`, `cormorant-light`, `cormorant-regular`,
  `cormorant-medium`, `cormorant-italic` (files live in `assets/fonts/`).
- `frames` are positive ints summing to `round(duration * fps)`.
- `aspects` must be drawn from `16x9`, `9x16`.

## Creative controls that actually change pixels

- **Feel** feeds Blender (`look`: AgX view/look/exposure; `scene`: world + cyclorama), post
  (`grade`: contrast/pivot/saturation/lift/tints/bloom/vignette/grain/scrim/fades), titles
  (`typography` styles), score (`audio`: preset/bpm/LUFS). See `docs/feel-engine.md`.
  Override per project with `feel_overrides`, or inline `feel: {preset: luxury, grade: …}`.
- **Shot lights** are polar around the product: `az` 0 = camera-front (−Y), positive `az`
  rotates toward +X (the gold-plate cup in Aurora); `el` elevation in degrees; `dist` metres.
  `energy` may be `[start, end]` for a ramp. `type: area` uses `size: [w, h]`; `type: spot`
  uses `size` radius plus `spot_size`/`spot_blend`. `color` is **linear RGB** (Aurora comments
  show the Kelvin equivalents).
- **Product**: `lift` (default 0.075 m above the cyclorama), `spin_start`/`spin_end` degrees,
  `spin_ease` (`smooth`, `gentle`, or other blender_scene ease names).
- **Titles**: `style` pulls `font`/`tracking_em`/`color` from the Feel `typography` section;
  explicit keys win. `start`/`end` are shot-local seconds; `fade_in`, `fade_out` seconds;
  `rise` px upward drift; `tracking` px (or `tracking_em` × size). `backdrop` adds a gradient
  scrim (`edge: bottom|top`, `extent` 0..1, `alpha` 0..1). `vertical: {…}` deep-merges only
  for 9:16; `visible: false` hides on an aspect (`vertical: {visible: true}` re-enables).
- **Preview stills**: `preview.stills` is a list (same frames for every shot) or a mapping
  `{default: [6, 57], <shot>: [a, b]}`. Frames are clamped to the shot length.

## Engine scripts (real syntax only)

Copy working patterns from `projects/aurora-headphones/`:

- `geometry.sculta` — Sculta model DSL; parts, materials, bevels; run with `sculta eval
  --strict --critique --scene --out … --view iso --size 1024 --render …`. Produces GLB + PNG.
- `condition.hully` — Hullyeah chain, e.g.
  `| weld(eps=1e-4, preserve_parts=true) | fix_normals() | uv_pack(angle=45, margin=0.01)`.
  Rork runs `hullyeah eval --in geometry.glb --strict --out conditioned.glb condition.hully`
  and retries `--no-strict` if strict lints fail with exit 2.
- `motion.bd` — BoneDry assembly/rig/animate. `rig_from_parts()` can stall on large multi-part
  GLBs; keep a kinematic proxy assembly (see Aurora's `motion.bd`) and pass the clip grid into
  Blender shots via `product.spin_*`.
- `lookdev` — Rork generates `build/<p>/assets/lookdev.jolt` from a template and runs
  `jolteon eval --no-strict --backend cpu --out lookdev.png`. Jolteon `import()` paths are
  relative to the `.jolt` file directory.
- **Never write UTF-8 BOM** into any engine script; use `rork.util.write_text` (BOM-free) and
  keep files UTF-8.

## Workflow for a new project

1. Create `projects/<name>/rork.yaml` (and scripts). Keep `audio.duration` equal to
   `format.duration` unless you intentionally override `rork.yaml`.
2. Run `rork plan <name>` (or `tools.rork.achieve({project: "<name>", target: "plan"})`) —
   fix any validation error.
3. Run `--target assets` → `--target lookdev` → `--target styleframes` and review
   `build/<name>/styleframes/contact_16x9.png` / `contact_9x16.png`.
4. Run `--target animatic` for motion, audio and mastering; then `--target colab` for the
   1080p GPU handoff (see the `rork-colab` skill).
5. Do not run `local-final` on a CPU-only laptop unless explicitly requested.
