"""Rork command line interface (`rork ...`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .cache import Cache
from .config import Config
from .doctor import run_doctor
from .pipeline import TARGETS, TARGET_HELP, Pipeline, achieve
from .spec import list_projects, load_project
from .util import RorkError, human_size, now_iso


def _print_json(obj: Any) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def _fmt_plan(rows: list[dict[str, Any]]) -> str:
    w1 = max(len(r["stage"]) for r in rows) + 2
    w2 = max(len(r["status"]) for r in rows) + 2
    lines = [f"{'STAGE'.ljust(w1)}{'CACHE'.ljust(w2)}DETAIL", "-" * (w1 + w2 + 40)]
    for r in rows:
        lines.append(f"{r['stage'].ljust(w1)}{r['status'].ljust(w2)}{r['detail']}")
    return "\n".join(lines)


def _resolve_project_arg(config: Config, args: argparse.Namespace) -> str:
    return getattr(args, "project", None) or getattr(args, "project_opt", None) or config.defaults.get("project") or ""


def cmd_doctor(config: Config, args: argparse.Namespace) -> int:
    report = run_doctor(config)
    if args.json:
        _print_json(report)
    else:
        print(f"Rork {report['rork_version']} doctor — {report['root']}")
        for c in report["checks"]:
            mark = "OK  " if c["ok"] else "FAIL"
            print(f"  [{mark}] {c['name']:<16} {c['detail']}")
        print("\nAll checks passed." if report["ok"] else "\nSome checks failed.")
    return 0 if report["ok"] else 1


def cmd_projects(config: Config, args: argparse.Namespace) -> int:
    names = list_projects(config)
    if args.json:
        out = []
        for n in names:
            p = load_project(config, n)
            out.append(p.summary())
        _print_json({"projects": out, "default": config.defaults.get("project")})
    else:
        if not names:
            print("No projects found under projects/*/rork.yaml")
            return 1
        for n in names:
            p = load_project(config, n)
            s = p.summary()
            default = " (default)" if n == config.defaults.get("project") else ""
            print(f"{n}{default} — {s['title']}\n  feel: {s['feel']} · {s['format']['width']}x{s['format']['height']} @ {s['format']['fps']} fps · {s['format']['duration']:g}s · aspects {', '.join(s['aspects'])}")
    return 0


def cmd_info(config: Config, args: argparse.Namespace) -> int:
    p = load_project(config, _resolve_project_arg(config, args))
    s = p.summary()
    if args.json:
        _print_json(s)
    else:
        print(f"{p.name} — {p.title}")
        print(f"  root: {p.root}\n  feel: {s['feel']} · {s['format']['width']}x{s['format']['height']} @ {s['format']['fps']} fps, {s['format']['duration']:g}s ({s['frames']} frames)\n  aspects: {', '.join(s['aspects'])}")
        for sh in s["shots"]:
            print(f"  · {sh['id']:<10} frames {sh['start_frame']:>3}–{sh['start_frame'] + sh['frames'] - 1:<3} ({sh['start_s']:>5.2f}s) · {sh['titles']} titles · {sh['gloss']}")
        if p.warnings:
            print("  warnings: " + "; ".join(p.warnings))
    return 0


def cmd_plan(config: Config, args: argparse.Namespace) -> int:
    pname = _resolve_project_arg(config, args)
    p = load_project(config, pname)
    pipe = Pipeline(p)
    rows = pipe.plan()
    if args.json:
        _print_json({"project": p.name, "summary": p.summary(), "plan": rows})
    else:
        print(f"Plan for {p.name} — {p.title}\n  feel: {p.feel.get('name')} · {p.width}x{p.height} @ {p.fps} fps · {p.duration:g}s ({p.total_frames} frames) · aspects {', '.join(p.aspects)}\n")
        print(_fmt_plan(rows))
        print("\nRun a target with: rork achieve " + p.name + " --target <stage|all|colab|animatic>")
    return 0


def cmd_achieve(config: Config, args: argparse.Namespace) -> int:
    pname = _resolve_project_arg(config, args)
    target = args.target
    if args.json:
        def log(msg: str) -> None:
            print(msg, file=sys.stderr, flush=True)
    else:
        def log(msg: str) -> None:
            print(msg, flush=True)
    result = achieve(config, pname, target, force=bool(args.force), log=log)
    if args.json:
        _print_json(result)
        return 0 if result.get("ok") else 1
    print(f"\n✓ {result['project']} · {target} completed in {result['elapsed_s']}s")
    stages = result.get("stages", {})
    for name, info in stages.items():
        bits = []
        if name == "assets":
            for k in ("geometry", "condition", "motion"):
                if info.get(k):
                    bits.append(f"{k}:{info[k].get('engine')} {'(cached)' if info[k].get('cached') else str(info[k].get('elapsed_s')) + 's'}")
        elif "masters" in info:
            for a, m in info["masters"].items():
                bits.append(f"{a}: {Path(m['file']).name} ({human_size(m['bytes'])}, verified={m['verified']})")
        elif name == "colab":
            bits.append(f"{Path(info.get('zip', '')).name} ({human_size(info.get('zip_bytes', 0))}) + {Path(info.get('notebook', '')).name}")
        elif name == "styleframes":
            bits.append(f"{info.get('stills')} graded stills · {', '.join(Path(s).name for s in info.get('contact_sheets') or [])}")
        elif name == "titles":
            bits.append(f"{info.get('counts')}")
        elif name == "lookdev":
            bits.append(f"status={info.get('status')} · {info.get('png', '')}")
        elif name == "shots":
            bits.append(f"modes={info.get('modes')}")
        elif name == "audio":
            bits.append(f"{Path(info.get('wav', '')).name} RMS {info.get('rms_dbfs')} dBFS")
        print(f"  · {name:<11} {'cached' if info.get('cached') else 'done'}  {' | '.join(bits)}")
    return 0 if result.get("ok") else 1


def cmd_cache(config: Config, args: argparse.Namespace) -> int:
    if args.cache_cmd == "stats":
        root = config.cache_dir
        projects = [p.parent.name for p in root.glob("*/")] if root.exists() else []
        stats: dict[str, Any] = {"root": str(root), "projects": {}}
        total = 0
        for proj in sorted(projects):
            st = Cache(root / proj).stats()
            stats["projects"][proj] = st
            total += st["total"]
        stats["total"] = total
        if args.json:
            _print_json(stats)
        else:
            print(f"cache root: {stats['root']}  ({total} entries)")
            for proj, st in stats["projects"].items():
                print(f"  {proj}: " + ", ".join(f"{k}={v}" for k, v in st["entries"].items()))
        return 0
    if args.cache_cmd == "clear":
        root = config.cache_dir
        if args.project:
            n = Cache(root / args.project).clear(args.node)
        else:
            n = 0
            if root.exists():
                for d in root.iterdir():
                    if d.is_dir():
                        n += Cache(d).clear(args.node)
        print(f"cleared {n} cache entries")
        return 0
    return 1


def cmd_mcp(config: Config, args: argparse.Namespace) -> int:
    from .mcp import serve
    return serve()


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="rork",
        description="Rork — a ₹0, open-source cinematic content engine (Sculta → Hullyeah → BoneDry → Jolteon → Blender → FFmpeg → free Colab GPU).",
        epilog="Targets: " + "; ".join(f"{k} — {v}" for k, v in TARGET_HELP.items()),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--version", action="version", version=f"rork {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("doctor", help="verify tools, fonts, Python deps and projects")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("projects", help="list projects")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_projects)

    sp = sub.add_parser("info", help="show a project's shots and configuration summary")
    sp.add_argument("project", nargs="?")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_info)

    sp = sub.add_parser("plan", help="show the DAG + cache status without executing")
    sp.add_argument("project", nargs="?")
    sp.add_argument("--project", dest="project_opt")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_plan)

    sp = sub.add_parser("achieve", help="run a pipeline target (assets, audio, titles, lookdev, shots, styleframes, animatic, colab, local-final, all, plan)")
    sp.add_argument("project", nargs="?", help="project name (default: workspace default)")
    sp.add_argument("--project", dest="project_opt", help="project name (alternative to positional)")
    sp.add_argument("--target", "-t", default=None, choices=list(TARGETS.keys()), help="DAG target (default: workspace default target)")
    sp.add_argument("--force", action="store_true", help="ignore cache entries and re-run")
    sp.add_argument("--json", action="store_true", help="emit JSON on stdout; progress logs go to stderr")
    sp.set_defaults(func=cmd_achieve)

    sp = sub.add_parser("cache", help="inspect or clear the content-addressed cache")
    csub = sp.add_subparsers(dest="cache_cmd", required=True)
    c1 = csub.add_parser("stats", help="cache statistics")
    c1.add_argument("--json", action="store_true")
    c2 = csub.add_parser("clear", help="clear cache entries")
    c2.add_argument("--project")
    c2.add_argument("--node")
    sp.set_defaults(func=cmd_cache)

    sp = sub.add_parser("mcp", help="run the MCP stdio server (tool: achieve)")
    sp.set_defaults(func=cmd_mcp)

    sp = sub.add_parser("version", help="print the Rork version")
    sp.set_defaults(func=lambda cfg, a: (print(f"rork {__version__}"), 0)[1])
    return ap


def main(argv: list[str] | None = None) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:  # Windows consoles / pipes default to cp1252; Rork prints UTF-8 typography
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = Config.load()
    except RorkError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2)
    if args.command == "achieve" and getattr(args, "target", None) is None:
        args.target = config.defaults.get("target", "all")
    try:
        code = args.func(config, args)
    except RorkError as exc:
        print(f"error: {exc}", file=sys.stderr)
        code = 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        code = 130
    raise SystemExit(code)


if __name__ == "__main__":
    main()
