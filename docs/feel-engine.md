# Feel Engine

A **Feel preset** is executable creative direction: a YAML file whose keys are read by Rork
code, not prose for a human. Choosing `feel: luxury` in a project changes Blender's colour
management, the finishing grade, typography defaults, score synthesis and audio mastering
targets.

Presets live in `src/rork/feel/presets/*.yaml`; the engine is `src/rork/feel/__init__.py`.

## Anatomy of a preset

| Section | Keys | Consumed by |
| --- | --- | --- |
| `name`, `label`, `tagline` | identity | CLI, docs |
| `extends` | parent preset name or `null` | `feel.load_preset()` deep-merges parent → child |
| `mood` | `pace`, `energy`, `warmth`, `contrast`, `density` | creative metadata; available to planners |
| `camera` | `default_fov`, `default_fstop`, `default_ease`, `move_scale`, `orbit_deg`, `push_in` | `spec.py` fills missing shot camera keys; `shotspec.py` defaults |
| `look` | `view_transform`, `look`, `exposure` | `shotspec.py` → `blender_scene.py` colour management (AgX) |
| `scene` | `world: {color, strength}`, `backdrop: {color, roughness, wall_height, curve_start, curve_radius}` | `shotspec.py` → Blender studio cyclorama + world |
| `grade` | `scrim`, `contrast`, `pivot`, `saturation`, `lift`, `shadows_tint`, `highlights_tint`, `bloom{threshold,radius,strength}`, `vignette{strength,start}`, `grain{strength}`, `fade_in_s`, `fade_out_s` | `feel_to_grade()` → `post.py` per-frame finishing + `pipeline.py` scrim |
| `typography` | named styles `wordmark`, `display`, `accent`, `label`, `body`, `rule` (`font`, `tracking_em`, `color`) | `titles.py` when a title declares `style: <name>` |
| `palette` | `ink`, `obsidian`, `champagne`, `ivory`, `cool` | reference colours for authors |
| `audio` | `preset`, `bpm`, `target_lufs`, `true_peak_db` | `pipeline.audio_spec()` → `audio.py`; master loudness targets |
| `social` | `default_aspects`, `safe_margin` | default aspects when `outputs.aspects` is omitted |

All sections except `name` are required by `validate_preset()` (`mood`, `camera`, `look`,
`grade`, `typography`, `palette`, `audio`), plus `grade.{contrast,saturation,bloom,vignette,grain}`
and `look.{view_transform,look,exposure}`. Unknown keys are preserved (forward compatible).

## Inheritance

```yaml
# src/rork/feel/presets/minimal.yaml
name: minimal
extends: luxury
camera: {default_fov: 32, default_fstop: 8.0, …}
grade:  {scrim: 0.10, contrast: 1.03, …}
…
```

- `extends: parent` deep-merges: mappings merge recursively, lists and scalars are replaced by
  the child. The resolved preset keeps `extends: parent` for introspection.
- Inheritance is transitive and cycle-checked (`circular feel preset inheritance`).
- `editorial`, `energetic`, `minimal` all extend `luxury`.

## Project-level overrides

In `projects/<name>/rork.yaml`:

```yaml
feel: luxury                 # preset name …
feel_overrides:              # … or:
  grade:
    grain: {strength: 0.008}
    fade_in_s: 0.45
  audio:
    bpm: 96

# or inline a preset and override keys at once:
feel:
  preset: luxury
  look: {exposure: 0.30}
```

`resolve_feel(declaration, overrides)` returns the fully merged preset (stored as
`project.feel`). A shot can also override `look` (`exposure`, `look`, …) directly in
`rork.yaml`; `shotspec.py` applies it per shot.

## The four shipped presets

| | `luxury` | `energetic` | `editorial` | `minimal` |
| --- | --- | --- | --- | --- |
| extends | — | luxury | luxury | luxury |
| camera fov / f-stop / ease | 30 / 4.0 / smooth | 34 / 2.8 / ease_out | 28 / 5.6 / smooth | 32 / 8.0 / smooth |
| look | AgX Medium High Contrast, EV +0.15 | AgX Punchy, EV +0.22 | AgX Base Contrast, EV +0.30 | AgX Base Contrast, EV +0.45 |
| contrast / saturation | 1.06 / 1.04 | 1.14 / 1.16 | 0.97 / 0.86 | 1.03 / 1.00 |
| bloom / vignette / grain | 0.22 / 0.30 / 0.012 | 0.30 / 0.24 / 0.016 | 0.12 / 0.16 / 0.022 | 0.08 / 0.10 / 0.006 |
| scrim / fade in / fade out (s) | 0.30 / 0.32 / 0.42 | 0.22 / 0.10 / 0.18 | 0.36 / 0.45 / 0.60 | 0.10 / 0.24 / 0.30 |
| wordmark font | Lato Light | Lato Bold | Cormorant Medium | Lato Regular |
| accent font / colour | Cormorant Italic · `#d7b274` | Lato Bold · `#ffb347` | Cormorant Italic · `#c7b299` | Lato Light · `#9fb4c7` |
| audio preset / bpm / LUFS | aurora_pulse / 120 / −14 | kinetic_drive / 128 / −13 | quiet_editorial / 96 / −16 | clean_minimal / 100 / −15 |

Aurora uses **`luxury`**.

## Conversion function

`feel_to_grade(feel)` deep-copies `feel["grade"]` and guarantees `fade_in_s` / `fade_out_s`
exist. `Pipeline` passes this dict (plus `scrim` from `feel["grade"]["scrim"]`) into
`post.process_shot()` / `post.render_still()` and into the Colab `job.json`.

## Typography styles in practice

A title in `rork.yaml` can name a style instead of spelling out font details:

```yaml
- id: tagline
  type: text
  style: accent          # → font: cormorant-italic, color: #d7b274 from `luxury`
  text: "Silence, engineered."
  size: 66
  x: 0.5
  y: 0.795
  align: center
  start: 0.95
  end: 2.50
  fade_in: 0.9
  rise: 14
  vertical: {size: 44, y: 0.70}   # 9:16-only overrides
```

Keys on the title itself override the style. `vertical` is deep-merged only for `9x16`.
`visible: false` hides an item; `vertical: {visible: true}` re-enables it on vertical.
Titles without `style` simply use the explicit keys (with Lato Light / `#f2e9da` defaults).

## Adding a new feel

1. Create `src/rork/feel/presets/<name>.yaml` with `name: <name>` and (optionally) `extends: luxury`.
2. Only override what differs — inheritance provides the rest.
3. Run `rork plan` (or call `achieve` with `target: "plan"`); `load_project` validates the preset
   and resolves it, so mistakes surface immediately.
4. Reference it from a project with `feel: <name>` (or per-project overrides).

Because presets feed actual code paths, changing `grade.bloom.strength` or
`typography.accent.color` changes rendered pixels and overlay PNGs on the next run (cache keys
include the resolved feel).
