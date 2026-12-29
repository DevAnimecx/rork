"""Small shared helpers: BOM-safe text IO, hashing, subprocess execution."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence


class RorkError(RuntimeError):
    """Base error for user-facing Rork failures."""


class RorkCommandError(RorkError):
    """A subprocess returned a non-zero exit code."""

    def __init__(self, cmd: Sequence[str], returncode: int, stdout: str, stderr: str, duration_s: float):
        self.cmd = list(cmd)
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.duration_s = duration_s
        tail = "\n".join((stdout + "\n" + stderr).strip().splitlines()[-18:])
        super().__init__(
            f"command failed (exit {returncode}) after {duration_s:.1f}s: {' '.join(str(c) for c in cmd)}\n{tail}"
        )


def strip_bom(text: str) -> str:
    return text.lstrip("\ufeff")


def read_text(path: str | os.PathLike[str], encoding: str = "utf-8-sig") -> str:
    """Read text and strip a UTF-8 BOM if present.

    Several engines (Jolteon, Sculta) choke on a leading BOM.  Rork reads every
    script through this helper and removes BOMs before handing text to engines.
    """
    text = Path(path).read_text(encoding=encoding, errors="strict")
    return strip_bom(text)


def write_text(path: str | os.PathLike[str], text: str, bom: bool = False) -> Path:
    """Write UTF-8 text atomically, without a BOM unless explicitly requested."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    text = strip_bom(text)
    data = text.encode("utf-8-sig" if bom else "utf-8")
    tmp = p.with_name(p.name + f".tmp{os.getpid()}")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    return p


def write_text_for_engine(path: str | os.PathLike[str], text: str) -> Path:
    """Write a script destined for Sculta/Hullyeah/BoneDry/Jolteon (never BOM)."""
    return write_text(path, strip_bom(text), bom=False)


def read_json(path: str | os.PathLike[str]) -> Any:
    return json.loads(read_text(path))


def write_json(path: str | os.PathLike[str], obj: Any, indent: int = 2) -> Path:
    return write_text(path, json.dumps(obj, indent=indent, ensure_ascii=False) + "\n")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | os.PathLike[str], chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def sha256_json(obj: Any) -> str:
    return sha256_text(canonical_json(obj))


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_dir(path: str | os.PathLike[str]) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


@dataclass
class RunResult:
    cmd: list[str]
    returncode: int
    stdout: str
    stderr: str
    duration_s: float

    @property
    def output(self) -> str:
        return (self.stdout + "\n" + self.stderr).strip()


def run(
    cmd: Sequence[str | os.PathLike[str]],
    *,
    cwd: str | os.PathLike[str] | None = None,
    timeout: float | None = None,
    env: dict[str, str] | None = None,
    check: bool = True,
    input_text: str | None = None,
    log_path: str | os.PathLike[str] | None = None,
) -> RunResult:
    """Run a subprocess, capture UTF-8 output, optionally tee it to a log file."""
    args = [str(c) for c in cmd]
    full_env = os.environ.copy()
    full_env.setdefault("PYTHONIOENCODING", "utf-8")
    if env:
        full_env.update(env)
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            args,
            cwd=str(cwd) if cwd else None,
            env=full_env,
            input=input_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
        )
    except FileNotFoundError as exc:
        raise RorkError(f"executable not found: {args[0]} ({exc})") from exc
    duration = time.perf_counter() - t0
    if log_path is not None:
        lp = Path(log_path)
        lp.parent.mkdir(parents=True, exist_ok=True)
        lp.write_text(
            f"$ {' '.join(args)}\n\n{proc.stdout}\n{proc.stderr}\n[exit {proc.returncode} in {duration:.2f}s]\n",
            encoding="utf-8",
        )
    if check and proc.returncode != 0:
        raise RorkCommandError(args, proc.returncode, proc.stdout, proc.stderr, duration)
    return RunResult(args, proc.returncode, proc.stdout, proc.stderr, duration)


def find_root(start: str | os.PathLike[str] | None = None) -> Path:
    """Locate the workspace root by walking up for rork.config.json."""
    env_root = os.environ.get("RORK_ROOT")
    if env_root:
        p = Path(env_root).expanduser().resolve()
        if (p / "rork.config.json").exists():
            return p
    cur = Path(start or os.getcwd()).expanduser().resolve()
    for candidate in [cur, *cur.parents]:
        if (candidate / "rork.config.json").exists():
            return candidate
    # package lives at <root>/src/rork/util.py
    pkg_root = Path(__file__).resolve().parents[2]
    if (pkg_root / "rork.config.json").exists():
        return pkg_root
    raise RorkError("could not find rork.config.json — run from inside a Rork workspace or set RORK_ROOT")


def tail_lines(text: str, n: int = 8) -> str:
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    return "\n".join(lines[-n:])


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return f"{num:.1f}{unit}" if unit != "B" else f"{int(num)}B"
        num /= 1024.0
    return f"{num:.1f}GB"


def safe_rel(path: Path, base: Path) -> str:
    """Return POSIX-style path relative to base when possible (for portable bundles)."""
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.as_posix()
