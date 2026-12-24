"""Live2D Forge: diagnose, render, edit and perform Live2D models."""

import os
from pathlib import Path


def repo_root() -> Path:
    """The live2d-forge checkout: $FORGE_HOME, else two levels above this package (src/live2d_forge).
    Only forge-core and building the viewer need one."""
    env = os.environ.get("FORGE_HOME")
    return Path(env).resolve() if env else Path(__file__).resolve().parents[2]


def cache_dir() -> Path:
    """Downloads shared by every checkout and installation."""
    return Path(os.environ.get("FORGE_CACHE") or Path.home() / ".cache" / "live2d-forge")
