"""Workspace configuration (rork.config.json)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .util import RorkError, find_root, read_json

DEFAULT_CONFIG: dict[str, Any] = {
    "tools": {},
    "pinned": {},
    "colab": {},
    "builds": {"dir": "build", "cache_dir": ".rork/cache"},
    "defaults": {"project": "aurora-headphones", "target": "colab"},
}


@dataclass
class Config:
    root: Path
    data: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, root: str | Path | None = None) -> "Config":
        r = find_root(root) if root is None else Path(root).expanduser().resolve()
        cfg_path = r / "rork.config.json"
        if not cfg_path.exists():
            raise RorkError(f"rork.config.json not found in {r}")
        data = read_json(cfg_path)
        merged = {**DEFAULT_CONFIG, **data}
        return cls(root=r, data=merged)

    # -- tools -------------------------------------------------------------
    def tool_path(self, name: str) -> Path:
        tools = self.data.get("tools", {})
        if name not in tools:
            raise RorkError(f"tool '{name}' is not configured in rork.config.json")
        p = Path(tools[name])
        return p if p.is_absolute() else (self.root / p)

    def tool(self, name: str) -> str:
        """Absolute tool path as string (checks existence lazily)."""
        return str(self.tool_path(name))

    def pin(self, name: str) -> str:
        return str(self.data.get("pinned", {}).get(name, ""))

    def has_tool(self, name: str) -> bool:
        try:
            return self.tool_path(name).exists()
        except RorkError:
            return False

    # -- directories -------------------------------------------------------
    @property
    def projects_dir(self) -> Path:
        return self.root / "projects"

    @property
    def assets_dir(self) -> Path:
        return self.root / "assets"

    @property
    def fonts_dir(self) -> Path:
        return self.assets_dir / "fonts"

    @property
    def build_root(self) -> Path:
        return self.root / self.data.get("builds", {}).get("dir", "build")

    def project_build_dir(self, project_name: str) -> Path:
        return self.build_root / project_name

    @property
    def cache_dir(self) -> Path:
        return self.root / self.data.get("builds", {}).get("cache_dir", ".rork/cache")

    @property
    def colab_dir(self) -> Path:
        return self.root / "colab"

    @property
    def src_dir(self) -> Path:
        return Path(__file__).resolve().parent

    # -- misc --------------------------------------------------------------
    @property
    def colab(self) -> dict[str, Any]:
        return self.data.get("colab", {})

    @property
    def defaults(self) -> dict[str, Any]:
        return self.data.get("defaults", {})

    def project_dir(self, name: str) -> Path:
        return self.projects_dir / name
