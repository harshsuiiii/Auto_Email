"""Versioned prompt files: `<name>_<version>.md`."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

_PROMPT_DIR = Path(__file__).parent
_VERSION = re.compile(r"^v\d+[a-z0-9_]*$")


@lru_cache
def load_prompt(name: str, version: str) -> str:
    """Return the prompt text for `name` at `version` (e.g. classify, v1)."""
    if not _VERSION.match(version):
        raise ValueError(f"invalid prompt version {version!r}")
    path = _PROMPT_DIR / f"{name}_{version}.md"
    if not path.is_file():
        raise FileNotFoundError(f"prompt {name} {version} not found at {path}")
    return path.read_text(encoding="utf-8").strip()
