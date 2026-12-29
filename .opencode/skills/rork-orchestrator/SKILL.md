---
name: rork-orchestrator
description: Drive the Rork cinematic pipeline in this workspace — plan the DAG, run targets (assets, audio, titles, lookdev, styleframes, animatic, colab, all), inspect cache state, read results and logs, and recover from failures. Use whenever someone asks to render, build, preview, animate, or produce a Rork project or asks what Rork can do.
---

# Rork orchestrator

Rork is a zero-cost cinematic content engine. Everything it does is reachable through **one
operation**, `achieve(project, target, force)`, exposed as the project MCP tool
`rork_achieve` (Code Mode: `tools.rork.achieve`) and as the CLI.

## How to call it

Prefer the MCP tool from Code Mode:

```js
await tools.rork.achieve({ project: "aurora-headphones", target: "plan" })
await tools.rork.achieve({ project: "aurora-headphones", target: "styleframes" })
```

or from a shell in the workspace root:

```powershell
.\.venv\Scripts\python.exe -m rork doctor
.\.venv\Scripts\python.exe -m rork plan
.\.venv\Scripts\python.exe -m rork achieve aurora-headphones --target animatic
.\.venv\Scripts\python.exe -m rork achieve aurora-headphones --target colab --json
```

`project` defaults to `aurora-headphones`. Targets: `plan`, `assets`, `audio`, `titles`,
`lookdev`, `shots`, `styleframes`, `animatic`, `colab`, `local-final`, `all`.

## Target cheat sheet

| Need | Target | Typical local cost |
| --- | --- | --- |
| dry-run + cache status, no execution | `plan` | instant |
| mesh + conditioning + motion clip | `assets` | ~25 s first time, cached after |
| procedural score WAV | `audio` | ~8 s |
| typography overlays | `titles` | ~1 s |
| fast Jolteon look-dev still | `lookdev` | ~13 s CPU |
| shot JSONs only | `shots` | instant |
| graded styleframes + contact sheets | `styleframes` | ~5 min CPU (8 Cycles stills) |
| low-res full animatic with audio + masters | `animatic` | ~25–30 min CPU; resumable |
| Colab job zip + notebook | `colab` | ~15 s |
| 1080p local CPU final | `local-final` | hours — avoid unless explicitly asked |
| everything except local-final | `all` | styleframes + animatic + colab |

## Working rules

1. Start with `plan` when you need to know cache state or what a target will do. It never
   executes anything.
2. In the shell, long targets (`styleframes`, `animatic`, `all`, `local-final`) should run in
   the background with output teed to a log under `build/<project>/logs/`; do not busy-poll.
   The MCP `achieve` call is synchronous and may run for minutes.
3. Do not pass `force: true` unless the user asks for a re-render; it clears cache hits and
   re-renders raw plates. `--force` on the CLI is the same.
4. Rork caches by content hash; editing any `src/rork/*.py` invalidates most cache nodes, so
   avoid gratuitous source edits between runs. Raw/graded frame directories have their own
   keys and stale PNGs are cleared when the spec changes.
5. Never call `sculta`, `hullyeah`, `bonedry`, `jolteon` or Blender directly to produce Rork
   deliverables — go through `achieve` so caching, logs and manifests stay consistent.
   (Direct CLI use is fine only for diagnosing an engine.)
6. Never edit `C:\Users\india\.config\opencode\opencode.json` to wire Rork. The project
   `.opencode/opencode.jsonc` already registers the MCP server.

## Reading results

`achieve` returns JSON (and the CLI `--json` flag prints the same to stdout with logs on
stderr):

- `ok`, `project`, `target`, `elapsed_s`, `stages.{stage}.cached`
- `stages.assets`: `geometry` / `condition` / `motion` engine, elapsed, GLB path; `conditioned`
- `stages.audio`: `wav`, `rms_dbfs`, `peak_dbfs`, `events`
- `stages.titles`: overlay counts per aspect
- `stages.styleframes`: `dir`, `stills` count, `contact_sheets`
- `stages.animatic` / `stages.local-final`: `masters.{16x9,9x16}` with `file`, `bytes`,
  `width`, `height`, `fps`, `duration`, `audio`, `verified`, `poster`
- `stages.colab`: `zip`, `zip_bytes`, `sha256`, `notebook`

Key paths: `build/<project>/` (working artifacts, `logs/`), `build/<project>/animatic/`
(animatic masters), `output/<project>/` (local-final only), `colab/` (zip + notebook).

## Failure recovery

- `rork doctor` shows missing tools, wrong pins, missing fonts, bad projects.
- Engine failures are logged to `build/<project>/logs/{sculta,hullyeah,bonedry,jolteon}.log`;
  Cycles/FFmpeg logs live under `build/<project>/logs/` and `build/<project>/animatic/logs/`.
- `UTF-8 BOM` errors from engines mean a script was rewritten by PowerShell; use
  `rork.util.write_text` / `rork.util.write_text_for_engine` (BOM-free) or re-save as UTF-8
  without BOM. `engines.py` strips BOM via sanitized copies, but keep sources clean.
- An interrupted `animatic` / `local-final` resumes on the next call: existing raw frames and
  graded frames are skipped. `rork cache stats` / `rork cache clear` inspect and reset cache.
- If the MCP tool is missing from the catalog, check `.opencode/opencode.jsonc` matches the V2
  shape (`mcp.servers.rork` with `type: "local"`) and run `/reload` or `opencode mcp list`.
