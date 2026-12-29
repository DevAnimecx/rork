"""Rork MCP server — one tool: `achieve`.

Speaks JSON-RPC 2.0 over stdio using newline-delimited messages (the MCP stdio
transport standard) and also understands `Content-Length:` framing on input.
Diagnostics go to stderr only; stdout carries protocol messages exclusively.

Run with `rork-mcp` (or `python -m rork.mcp`).  The tool is stateless: each
call resolves the project, runs the requested DAG target synchronously
(streaming progress lines to stderr) and returns the JSON result as text.
"""

from __future__ import annotations

import json
import sys
import traceback
from typing import Any, BinaryIO, Callable

from . import __version__
from .config import Config
from .pipeline import TARGET_HELP, TARGETS, achieve

SERVER_NAME = "rork"
DEFAULT_PROTOCOL = "2024-11-05"

TOOL_SCHEMA: dict[str, Any] = {
    "name": "achieve",
    "description": (
        "Run a Rork cinematic-pipeline target for a project and return the JSON result. "
        "Targets: plan (dry-run + cache status), assets (Sculta geometry → Hullyeah conditioning → BoneDry motion), "
        "audio (procedural score), titles (typography overlays), lookdev (Jolteon still), shots (Blender shot JSONs), "
        "styleframes (Cycles preview stills + graded styleframes + contact sheets), animatic (local low-res render/post/master), "
        "colab (job.zip + one-cell notebook for free Colab GPU final render), local-final (1080p local CPU render, slow), "
        "all (assets + audio + titles + lookdev + styleframes + animatic + colab). "
        "Costs ₹0: only local open-source tools and free Colab GPU are used."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "project": {
                "type": "string",
                "description": "Project name under projects/ (default: the workspace default project).",
            },
            "target": {
                "type": "string",
                "enum": list(TARGETS.keys()),
                "default": "plan",
                "description": "Pipeline target to execute. Use 'plan' for a read-only DAG/cache report, 'colab' to build the final-render bundle.",
            },
            "force": {
                "type": "boolean",
                "default": False,
                "description": "Ignore cache entries and re-run the stages.",
            },
        },
        "additionalProperties": False,
    },
}


def _log_err(msg: str) -> None:
    print(f"[rork-mcp] {msg}", file=sys.stderr, flush=True)


def _response(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _error(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def handle_request(msg: dict[str, Any], config: Config | None = None, log: Callable[[str], None] | None = None) -> dict[str, Any] | None:
    """Dispatch one JSON-RPC message; returns the response dict or None for notifications."""
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}
    is_notification = "id" not in msg

    if method == "initialize":
        proto = params.get("protocolVersion") or DEFAULT_PROTOCOL
        result = {
            "protocolVersion": proto,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": __version__},
            "instructions": (
                "Rork is a zero-cost cinematic content engine. Call `achieve` with a project and target. "
                "Start with target 'plan' to inspect the DAG, then 'assets' / 'styleframes' / 'animatic' / 'colab'. "
                "Final 1080p rendering happens on a free Colab GPU via colab/<project>_job.zip + notebook."
            ),
        }
        return None if is_notification else _response(req_id, result)
    if method in ("notifications/initialized", "initialized"):
        return None
    if method == "ping":
        return None if is_notification else _response(req_id, {})
    if method == "tools/list":
        return None if is_notification else _response(req_id, {"tools": [TOOL_SCHEMA]})
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if name != "achieve":
            err = _error(req_id, -32602, f"unknown tool '{name}' (only 'achieve' is available)")
            return None if is_notification else err
        unknown = [k for k in arguments if k not in ("project", "target", "force")]
        if unknown:
            res = {"content": [{"type": "text", "text": f"unknown argument(s): {', '.join(unknown)}"}], "isError": True}
            return None if is_notification else _response(req_id, res)
        try:
            cfg = config or Config.load()
            project = arguments.get("project") or cfg.defaults.get("project")
            if not project:
                raise ValueError("no project given and no default project configured")
            target = str(arguments.get("target") or "plan")
            if target not in TARGETS:
                raise ValueError(f"unknown target '{target}' (available: {', '.join(TARGETS)})")
            force = bool(arguments.get("force", False))
            _log_err(f"achieve project={project} target={target} force={force}")

            def _progress(line: str) -> None:
                _log_err(line)

            result = achieve(cfg, project, target, force=force, log=_progress)
            text = json.dumps(result, indent=2, ensure_ascii=False)
            res = {"content": [{"type": "text", "text": text}], "isError": False}
            _log_err(f"achieve done: target={target} ok={result.get('ok')} in {result.get('elapsed_s')}s")
            return None if is_notification else _response(req_id, res)
        except Exception as exc:  # noqa: BLE001
            _log_err(f"achieve failed: {exc}")
            _log_err(traceback.format_exc())
            res = {"content": [{"type": "text", "text": f"achieve failed: {exc}"}], "isError": True}
            return None if is_notification else _response(req_id, res)
    if method == "resources/list":
        return None if is_notification else _response(req_id, {"resources": []})
    if method == "prompts/list":
        return None if is_notification else _response(req_id, {"prompts": []})
    if method == "shutdown":
        return None if is_notification else _response(req_id, {})
    if is_notification:
        return None
    return _error(req_id, -32601, f"method not found: {method}")


class StdioTransport:
    """Reads newline-delimited JSON-RPC or Content-Length framed messages."""

    def __init__(self, stream: BinaryIO, out: BinaryIO):
        self.stream = stream
        self.out = out

    def messages(self):
        while True:
            line = self.stream.readline()
            if not line:
                return
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.lower().startswith(b"content-length:"):
                try:
                    length = int(stripped.split(b":", 1)[1].strip())
                except ValueError:
                    continue
                # consume remaining headers until blank line
                while True:
                    h = self.stream.readline()
                    if not h or not h.strip():
                        break
                body = self.stream.read(length)
                if not body:
                    return
                try:
                    yield json.loads(body.decode("utf-8"))
                except Exception:  # noqa: BLE001
                    yield {"jsonrpc": "2.0", "id": None, "method": "__parse_error__"}
                continue
            try:
                msg = json.loads(stripped.decode("utf-8-sig"))
            except Exception:  # noqa: BLE001
                yield {"jsonrpc": "2.0", "id": None, "method": "__parse_error__"}
                continue
            if isinstance(msg, list):
                for m in msg:
                    if isinstance(m, dict):
                        yield m
            elif isinstance(msg, dict):
                yield msg

    def send(self, msg: dict[str, Any]) -> None:
        self.out.write((json.dumps(msg, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
        self.out.flush()


def serve(stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> int:
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    in_stream = stdin or sys.stdin.buffer
    out_stream = stdout or sys.stdout.buffer
    transport = StdioTransport(in_stream, out_stream)
    config: Config | None = None
    config_error: str | None = None
    try:
        config = Config.load()
    except Exception as exc:  # noqa: BLE001
        config_error = str(exc)
        _log_err(f"workspace config not loaded yet: {exc}")
    _log_err(f"rork-mcp {__version__} ready (workspace: {config.root if config else 'unknown'})")
    for msg in transport.messages():
        if msg.get("method") == "__parse_error__":
            transport.send(_error(None, -32700, "parse error"))
            continue
        if msg.get("method") == "exit":
            break
        try:
            if config is None and msg.get("method") == "tools/call":
                try:
                    config = Config.load()
                    config_error = None
                except Exception as exc:  # noqa: BLE001
                    resp = _response(msg.get("id"), {"content": [{"type": "text", "text": f"workspace error: {config_error or exc}"}], "isError": True})
                    transport.send(resp)
                    continue
            resp = handle_request(msg, config=config)
        except Exception as exc:  # noqa: BLE001
            _log_err(traceback.format_exc())
            resp = _error(msg.get("id"), -32603, f"internal error: {exc}")
        if resp is not None:
            transport.send(resp)
    return 0


def main() -> None:
    raise SystemExit(serve())


if __name__ == "__main__":
    main()
