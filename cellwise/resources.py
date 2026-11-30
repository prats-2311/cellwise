"""Locate bundled vault/ and web/ directories across repo checkouts and regular wheel installs."""
from __future__ import annotations

import atexit
import os
from contextlib import ExitStack
from importlib.resources import as_file, files
from pathlib import Path

_STACK = ExitStack()
atexit.register(_STACK.close)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _bundled(sub: str) -> Path:
    res = files("cellwise") / "_bundled" / sub
    if isinstance(res, Path):
        return res
    return _STACK.enter_context(as_file(res))


def checkout_root() -> Path | None:
    """Return the repo root if running from a source checkout, else None."""
    root = _repo_root()
    if (root / "pyproject.toml").exists() and (root / "web").is_dir():
        return root
    return None


def vault_dir() -> Path:
    """Locate the vault directory: CELLWISE_VAULT, repo checkout vault/, or bundled copy."""
    env = os.environ.get("CELLWISE_VAULT")
    if env:
        return Path(env)
    repo = _repo_root() / "vault"
    if any((repo / "Smell").glob("*.md")):
        return repo
    return _bundled("vault")


def web_dir() -> Path:
    """Locate the web directory: CELLWISE_WEB, repo checkout web/, or bundled copy."""
    env = os.environ.get("CELLWISE_WEB")
    if env:
        return Path(env)
    repo = _repo_root() / "web"
    if (repo / "index.html").exists():
        return repo
    return _bundled("web")
