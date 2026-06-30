"""OWNERS discovery: walk up the directory tree reading OWNERS files via the
Chromium File Service (already verified). Stdlib only."""

from __future__ import annotations

from . import remote


def find_owners(
    path: str, ref: str = "refs/heads/main", max_levels: int = 8
) -> list[tuple[str, list[str]]]:
    """Return [(owners_file_path, lines), ...] from the nearest directory upward."""
    cleaned = path.strip("/")
    parts = cleaned.split("/") if cleaned else []
    # If the last segment looks like a file (has an extension), drop it.
    dirs = parts[:-1] if parts and "." in parts[-1] else parts

    results: list[tuple[str, list[str]]] = []
    for _ in range(max_levels + 1):
        directory = "/".join(dirs)
        owners_path = f"{directory}/OWNERS" if directory else "OWNERS"
        try:
            lines = remote.fetch_file(owners_path, ref=ref)
            results.append((owners_path, lines))
            # A bare `set noparent` seals ownership here; parent OWNERS don't apply.
            if any(ln.strip() == "set noparent" for ln in lines):
                break
        except Exception:
            pass  # no OWNERS at this level
        if not dirs:
            break
        dirs = dirs[:-1]
    return results
