"""Environment + toolchain diagnostics (`rork doctor`)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from . import __version__
from .config import Config
from .spec import list_projects, load_project
from .titles import FONT_FILES
from .util import RorkError, run

_VERSION_CMD: dict[str, list[str]] = {
    "sculta": ["--version"],
    "hullyeah": ["version"],
    "bonedry": ["--version"],
    "jolteon": ["--help"],
    "ffmpeg": ["-version"],
    "ffprobe": ["-version"],
    "blender": ["--version"],
}


def _first_line(text: str) -> str:
    for ln in text.splitlines():
        if ln.strip():
            return ln.strip()
    return ""


def tool_version(name: str, path: Path, timeout: float = 25.0) -> dict[str, Any]:
    cmd = _VERSION_CMD.get(name)
    if not cmd or not path.exists():
        return {"version_line": "", "ok": path.exists(), "error": "" if path.exists() else "missing"}
    try:
        res = run([str(path), *cmd], check=False, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return {"version_line": "", "ok": False, "error": str(exc)}
    line = _first_line(res.output)
    return {"version_line": line, "ok": res.returncode == 0 or bool(line), "error": ""}


def run_doctor(config: Config) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    add("workspace", True, str(config.root))

    # --- python dependencies -------------------------------------------------
    for mod in ("numpy", "PIL", "yaml"):
        try:
            m = __import__(mod)
            add(f"python:{mod}", True, str(getattr(m, "__version__", "installed")))
        except Exception as exc:  # noqa: BLE001
            add(f"python:{mod}", False, f"missing ({exc})")

    # --- tools ---------------------------------------------------------------
    for name in config.data.get("tools", {}):
        try:
            path = config.tool_path(name)
        except RorkError as exc:
            add(f"tool:{name}", False, str(exc))
            continue
        if not path.exists():
            add(f"tool:{name}", False, f"missing: {path}")
            continue
        info = tool_version(name, path)
        pin = config.pin(name)
        line = info["version_line"]
        ok = bool(info["ok"])
        detail = line or str(path)
        # compare pins that look like semantic versions (ignore commit hashes)
        if pin and re.match(r"^\d+\.\d+", pin):
            if pin not in line:
                ok = False
                detail = f"{line} (pinned {pin})"
            else:
                detail = f"{line} (pinned {pin} ✓)"
        elif pin:
            detail = f"{line} (source @ {pin[:10]})" if line else str(path)
        add(f"tool:{name}", ok, detail)

    # --- fonts ---------------------------------------------------------------
    missing_fonts = []
    for key, (filename, _) in FONT_FILES.items():
        if not (config.fonts_dir / filename).exists():
            missing_fonts.append(filename)
    missing_fonts = sorted(set(missing_fonts))
    add("fonts", not missing_fonts, "bundled: " + ", ".join(sorted({v[0] for v in FONT_FILES.values()})) if not missing_fonts else f"missing: {', '.join(missing_fonts)}")

    # --- projects ------------------------------------------------------------
    names = list_projects(config)
    add("projects", bool(names), ", ".join(names) if names else "no projects found under projects/*/rork.yaml")
    for name in names:
        try:
            p = load_project(config, name)
            add(f"project:{name}", True, f"{p.total_frames} frames, feel '{p.feel.get('name')}', aspects {', '.join(p.aspects)}" + (f" · warnings: {'; '.join(p.warnings)}" if p.warnings else ""))
        except Exception as exc:  # noqa: BLE001
            add(f"project:{name}", False, str(exc))

    return {
        "ok": all(c["ok"] for c in checks),
        "rork_version": __version__,
        "root": str(config.root),
        "checks": checks,
    }
