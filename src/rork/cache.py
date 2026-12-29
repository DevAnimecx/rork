"""Content-addressed node cache for the Rork DAG (`.rork/cache/<project>/<node>/<key>.json`)."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from .util import now_iso, read_json, sha256_json, write_json


class Cache:
    def __init__(self, root: Path):
        self.root = Path(root)

    def _path(self, node: str, key: str) -> Path:
        return self.root / node / f"{key[:32]}.json"

    def get(self, node: str, key: str, *, verify_files: bool = True) -> dict[str, Any] | None:
        p = self._path(node, key)
        if not p.exists():
            return None
        try:
            entry = read_json(p)
        except Exception:
            return None
        if entry.get("key") != key:
            return None
        if verify_files:
            for f in entry.get("outputs", {}).get("files", []):
                if not Path(f).exists():
                    return None
        return entry

    def put(self, node: str, key: str, outputs: dict[str, Any], *, elapsed_s: float = 0.0) -> dict[str, Any]:
        entry = {
            "node": node,
            "key": key,
            "outputs": outputs,
            "elapsed_s": round(elapsed_s, 3),
            "created_at": now_iso(),
        }
        write_json(self._path(node, key), entry)
        return entry

    def clear(self, node: str | None = None) -> int:
        target = self.root / node if node else self.root
        if not target.exists():
            return 0
        count = sum(1 for _ in target.rglob("*.json"))
        shutil.rmtree(target, ignore_errors=True)
        return count

    def stats(self) -> dict[str, Any]:
        by_node: dict[str, int] = {}
        if self.root.exists():
            for d in sorted(self.root.iterdir()):
                if d.is_dir():
                    by_node[d.name] = sum(1 for _ in d.glob("*.json"))
        return {"root": str(self.root), "entries": by_node, "total": sum(by_node.values())}


def make_key(payload: dict[str, Any]) -> str:
    return sha256_json(payload)
