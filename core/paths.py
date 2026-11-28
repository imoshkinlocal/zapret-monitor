"""Validation of relative paths used by update archives and list state."""

from __future__ import annotations

from pathlib import PurePosixPath

_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}


def safe_name(name: str) -> bool:
    """Return True when *name* is a relative POSIX path safe to extract."""
    parts = PurePosixPath(name).parts
    return bool(parts) and not name.startswith("/") and not any(
        part in (".", "..") or ":" in part or "\\" in part or part.endswith((".", " "))
        or part.split(".")[0].casefold() in _RESERVED for part in parts
    ) and str(PurePosixPath(name)) == name and not name.endswith("/")
