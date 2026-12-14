"""Keep paths that come from outside (GitHub, an LLM) inside the folder they belong to."""

from pathlib import Path


def inside(root: Path, relative: str) -> Path:
    """root/relative, resolved. Raises ValueError if it escapes root (e.g. '../../etc/passwd')."""
    target = (root / relative).resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError(f"path escapes the repository: {relative}")
    return target
