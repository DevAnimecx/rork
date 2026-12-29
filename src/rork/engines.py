"""Thin adapters around the native engine binaries (Sculta, Hullyeah, BoneDry, Jolteon)."""

from __future__ import annotations

import contextlib
import os
import re
import time
from pathlib import Path
from typing import Any, Iterator

from .config import Config
from .util import RorkError, read_text, run, write_text_for_engine


class EngineError(RorkError):
    pass


@contextlib.contextmanager
def sanitized_script(script_path: str | os.PathLike[str]) -> Iterator[Path]:
    """Yield a BOM-free sibling copy of *script_path* so relative engine imports still resolve.

    Jolteon fails on a leading UTF-8 BOM (`unknown function '\\ufeffimport'`); several
    engines are similarly fragile.  Rork always hands engines a clean copy and
    removes it afterwards.
    """
    src = Path(script_path).resolve()
    if not src.exists():
        raise EngineError(f"script not found: {src}")
    text = read_text(src)
    tmp = src.with_name(f".rork_{src.stem}_{os.getpid()}{src.suffix}")
    write_text_for_engine(tmp, text)
    try:
        yield tmp
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


def _check_output(path: Path, label: str, output: str) -> None:
    if not path.exists() or path.stat().st_size == 0:
        raise EngineError(f"{label} did not produce {path}\n{output[-1500:]}")


def sculta_eval(
    config: Config,
    script: str | os.PathLike[str],
    out_glb: str | os.PathLike[str],
    render_png: str | os.PathLike[str] | None = None,
    *,
    view: str = "iso",
    size: int = 1024,
    strict: bool = True,
    log_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    out_glb = Path(out_glb).resolve()
    out_glb.parent.mkdir(parents=True, exist_ok=True)
    script = Path(script).resolve()
    cmd = [config.tool("sculta"), "eval"]
    if strict:
        cmd.append("--strict")
    cmd += ["--critique", "--scene", "--out", str(out_glb), "--view", view, "--size", str(size)]
    if render_png is not None:
        render_png = Path(render_png).resolve()
        render_png.parent.mkdir(parents=True, exist_ok=True)
        cmd += ["--render", str(render_png)]
    with sanitized_script(script) as clean:
        cmd.append(str(clean))
        res = run(cmd, cwd=script.parent, log_path=log_path)
    _check_output(out_glb, "sculta", res.output)
    if render_png is not None:
        _check_output(render_png, "sculta", res.output)
    m = re.search(r"OK \[([0-9.]+)ms\]", res.output)
    return {
        "engine": "sculta",
        "glb": str(out_glb),
        "render": str(render_png) if render_png else None,
        "elapsed_s": round(res.duration_s, 2),
        "engine_ms": float(m.group(1)) if m else None,
        "output_tail": res.output.splitlines()[-8:],
    }


def hullyeah_eval(
    config: Config,
    script: str | os.PathLike[str],
    input_glb: str | os.PathLike[str],
    out_glb: str | os.PathLike[str],
    *,
    strict: bool = True,
    no_strict: bool = False,
    extra_pipe: str | None = None,
    log_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    out_glb = Path(out_glb).resolve()
    out_glb.parent.mkdir(parents=True, exist_ok=True)
    input_glb = Path(input_glb).resolve()
    script = Path(script).resolve()
    only_strict = strict and not no_strict
    res = _hullyeah_call(config, script, input_glb, out_glb, only_strict, extra_pipe, log_path)
    if only_strict and res.returncode == 2 and "strict" in (res.output or "").lower():
        # Retry non-strict: strict lints (e.g. watertight on multi-part assemblies)
        # are advisory for render delivery; the failure is surfaced in the metadata.
        retry = _hullyeah_call(config, script, input_glb, out_glb, False, extra_pipe, log_path)
        _check_output(out_glb, "hullyeah", retry.output)
        return {
            "engine": "hullyeah",
            "glb": str(out_glb),
            "elapsed_s": round(retry.duration_s, 2),
            "strict": False,
            "strict_fallback": True,
            "output_tail": retry.output.splitlines()[-8:],
        }
    if res.returncode != 0:
        raise EngineError(f"hullyeah failed (exit {res.returncode}):\n{res.output[-1500:]}")
    _check_output(out_glb, "hullyeah", res.output)
    m = re.search(r"OK \[([0-9.]+)ms\]", res.output)
    return {
        "engine": "hullyeah",
        "glb": str(out_glb),
        "elapsed_s": round(res.duration_s, 2),
        "engine_ms": float(m.group(1)) if m else None,
        "strict": only_strict,
        "strict_fallback": False,
        "output_tail": res.output.splitlines()[-8:],
    }


def _hullyeah_call(config: Config, script: Path, input_glb: Path, out_glb: Path, strict: bool, extra_pipe: str | None, log_path):
    cmd = [config.tool("hullyeah"), "eval", "--in", str(input_glb), "--strict" if strict else "--no-strict", "--out", str(out_glb)]
    if extra_pipe:
        cmd += ["-e", extra_pipe]
        return run(cmd, cwd=script.parent, log_path=log_path, check=False)
    with sanitized_script(script) as clean:
        cmd.append(str(clean))
        return run(cmd, cwd=script.parent, log_path=log_path, check=False)


def bonedry_eval(
    config: Config,
    script: str | os.PathLike[str],
    out_glb: str | os.PathLike[str],
    *,
    strict: bool = True,
    log_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    out_glb = Path(out_glb).resolve()
    out_glb.parent.mkdir(parents=True, exist_ok=True)
    script = Path(script).resolve()
    # NOTE: BoneDry resolves --out relative to its script directory in some builds;
    # always pass an absolute output path.
    cmd = [config.tool("bonedry"), "eval", "--strict" if strict else "--no-strict", "--out", str(out_glb)]
    with sanitized_script(script) as clean:
        cmd.append(str(clean))
        res = run(cmd, cwd=script.parent, log_path=log_path)
    _check_output(out_glb, "bonedry", res.output)
    frames = None
    m = re.search(r'"clip_frames"\s*:\s*(\d+)', res.output)
    if m:
        frames = int(m.group(1))
    return {
        "engine": "bonedry",
        "glb": str(out_glb),
        "frames": frames,
        "elapsed_s": round(res.duration_s, 2),
        "output_tail": res.output.splitlines()[-12:],
    }


def jolteon_eval(
    config: Config,
    script: str | os.PathLike[str],
    out_png: str | os.PathLike[str],
    *,
    backend: str = "cpu",
    no_strict: bool = True,
    log_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    out_png = Path(out_png).resolve()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    script = Path(script).resolve()
    cmd = [config.tool("jolteon"), "eval"]
    if no_strict:
        cmd.append("--no-strict")
    cmd += ["--backend", backend, "--out", str(out_png)]
    # keep import() paths relative to the original script dir: run a clean sibling copy
    with sanitized_script(script) as clean:
        cmd.insert(2, str(clean))
        res = run(cmd, cwd=script.parent, log_path=log_path, check=False)
    if not out_png.exists() or out_png.stat().st_size == 0:
        raise EngineError(f"jolteon did not produce {out_png} (exit {res.returncode}):\n{res.output[-1500:]}")
    head = res.output.splitlines()[0] if res.output else ""
    return {
        "engine": "jolteon",
        "png": str(out_png),
        "status": "OK" if head.startswith("OK") else "WARN",
        "header": head,
        "elapsed_s": round(res.duration_s, 2),
        "output_tail": res.output.splitlines()[:12],
    }
