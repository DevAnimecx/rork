from __future__ import annotations

import io
import json

from rork.config import Config
from rork.mcp import StdioTransport, handle_request, serve


def _rpc(method: str, params: dict | None = None, req_id: int | None = 1) -> dict:
    msg = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        msg["params"] = params
    if req_id is not None:
        msg["id"] = req_id
    return msg


def test_initialize_and_list_tools(config: Config):
    resp = handle_request(_rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}), config=config)
    assert resp["id"] == 1
    res = resp["result"]
    assert res["protocolVersion"] == "2025-03-26"
    assert res["serverInfo"]["name"] == "rork"
    assert "tools" in res["capabilities"]
    # notifications produce no response
    assert handle_request(_rpc("notifications/initialized", req_id=None), config=config) is None
    listed = handle_request(_rpc("tools/list"), config=config)
    tools = listed["result"]["tools"]
    assert [t["name"] for t in tools] == ["achieve"]
    schema = tools[0]["inputSchema"]
    assert schema["properties"]["target"]["enum"][:3] == ["plan", "assets", "audio"]
    assert "colab" in schema["properties"]["target"]["enum"]
    ping = handle_request(_rpc("ping"), config=config)
    assert ping["result"] == {}


def test_achieve_plan_via_tool_call(config: Config):
    resp = handle_request(_rpc("tools/call", {"name": "achieve", "arguments": {"project": "aurora-headphones", "target": "plan"}}), config=config)
    res = resp["result"]
    assert res["isError"] is False
    payload = json.loads(res["content"][0]["text"])
    assert payload["ok"] is True and payload["target"] == "plan"
    assert payload["project"] == "aurora-headphones"
    assert len(payload["plan"]) >= 10
    assert any(r["stage"] == "colab" for r in payload["plan"])


def test_tool_call_errors(config: Config):
    bad_tool = handle_request(_rpc("tools/call", {"name": "fly", "arguments": {}}), config=config)
    assert bad_tool["error"]["code"] == -32602
    bad_target = handle_request(_rpc("tools/call", {"name": "achieve", "arguments": {"project": "aurora-headphones", "target": "nope"}}), config=config)
    assert bad_target["result"]["isError"] is True
    assert "unknown target" in bad_target["result"]["content"][0]["text"]
    bad_arg = handle_request(_rpc("tools/call", {"name": "achieve", "arguments": {"bogus": 1}}), config=config)
    assert bad_arg["result"]["isError"] is True
    bad_project = handle_request(_rpc("tools/call", {"name": "achieve", "arguments": {"project": "does-not-exist", "target": "plan"}}), config=config)
    assert bad_project["result"]["isError"] is True
    unknown = handle_request(_rpc("no/such/method"), config=config)
    assert unknown["error"]["code"] == -32601


def test_stdio_transport_newline_and_content_length():
    body = json.dumps(_rpc("ping", req_id=2)).encode("utf-8")
    stream = io.BytesIO(
        json.dumps(_rpc("ping", req_id=1)).encode("utf-8") + b"\n"
        + b"Content-Length: " + str(len(body)).encode() + b"\r\nContent-Type: application/vscode-jsonrpc; charset=utf-8\r\n\r\n" + body
        + b"\n" + json.dumps(_rpc("notifications/initialized", req_id=None)).encode("utf-8") + b"\n"
    )
    out = io.BytesIO()
    transport = StdioTransport(stream, out)
    msgs = list(transport.messages())
    assert [m.get("id") for m in msgs] == [1, 2, None]
    assert [m["method"] for m in msgs] == ["ping", "ping", "notifications/initialized"]
    transport.send({"jsonrpc": "2.0", "id": 9, "result": {}})
    assert out.getvalue().endswith(b"\n") and json.loads(out.getvalue())["id"] == 9


def test_serve_end_to_end(config: Config):
    msgs = [
        _rpc("initialize", {"protocolVersion": "2024-11-05"}, 1),
        _rpc("notifications/initialized", req_id=None),
        _rpc("tools/list", req_id=2),
        _rpc("tools/call", {"name": "achieve", "arguments": {"target": "plan", "project": "aurora-headphones"}}, 3),
    ]
    stdin = io.BytesIO(b"".join(json.dumps(m).encode("utf-8") + b"\n" for m in msgs))
    stdout = io.BytesIO()
    code = serve(stdin=stdin, stdout=stdout)
    assert code == 0
    lines = [json.loads(ln) for ln in stdout.getvalue().decode("utf-8").splitlines() if ln.strip()]
    assert [r["id"] for r in lines] == [1, 2, 3]
    assert lines[1]["result"]["tools"][0]["name"] == "achieve"
    assert json.loads(lines[2]["result"]["content"][0]["text"])["ok"] is True
