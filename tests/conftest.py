from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from rork.config import Config
from rork.spec import load_project

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def root() -> Path:
    return ROOT


@pytest.fixture(scope="session")
def config(root: Path) -> Config:
    return Config.load(root)


@pytest.fixture(scope="session")
def project(config: Config):
    return load_project(config, "aurora-headphones")


@pytest.fixture()
def tmp_workspace(tmp_path: Path, root: Path):
    """Isolated copy of the workspace config + project + fonts."""
    shutil.copy2(root / "rork.config.json", tmp_path / "rork.config.json")
    shutil.copytree(root / "projects", tmp_path / "projects")
    shutil.copytree(root / "assets" / "fonts", tmp_path / "assets" / "fonts")
    cfg = Config.load(tmp_path)
    return tmp_path, cfg
