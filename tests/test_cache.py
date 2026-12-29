from __future__ import annotations

from pathlib import Path

from rork.cache import Cache, make_key


def test_cache_put_get_verify_files_and_clear(tmp_path: Path):
    c = Cache(tmp_path / "cache")
    out = tmp_path / "artifact.bin"
    out.write_bytes(b"hello rork")
    key = make_key({"node": "x", "v": 1})
    assert c.get("node", key) is None
    entry = c.put("node", key, {"files": [str(out)], "value": 42}, elapsed_s=1.25)
    assert entry["key"] == key and entry["elapsed_s"] == 1.25
    got = c.get("node", key)
    assert got and got["outputs"]["value"] == 42
    # a different key is a miss
    assert c.get("node", make_key({"node": "x", "v": 2})) is None
    # missing output file invalidates the entry
    out.unlink()
    assert c.get("node", key) is None
    # without file verification it still resolves
    assert c.get("node", key, verify_files=False)["outputs"]["value"] == 42
    stats = c.stats()
    assert stats["total"] == 1 and stats["entries"]["node"] == 1
    assert c.clear("node") == 1
    assert c.stats()["total"] == 0
    assert c.clear() == 0


def test_cache_key_is_stable_and_order_independent():
    a = make_key({"b": 1, "a": {"y": 2, "x": 3}})
    b = make_key({"a": {"x": 3, "y": 2}, "b": 1})
    assert a == b and len(a) == 64
    assert a != make_key({"b": 2})
