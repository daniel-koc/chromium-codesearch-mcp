"""Gerrit (chromium-review.googlesource.com) REST helpers + commit search.

Public, auth-free JSON prefixed with the `)]}'` XSSI guard. Stdlib only.
Verified live 2026-06-27: change detail, comments, files, diff, and `?q=` search.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any

from . import config

GERRIT_BASE = "https://chromium-review.googlesource.com"
_HEADERS = {"User-Agent": "chromium-search-mcp/0.1"}


def _get(path: str, timeout: float | None = None) -> Any:
    to = timeout if timeout is not None else config.http_timeout()
    req = urllib.request.Request(f"{GERRIT_BASE}{path}", headers=_HEADERS, method="GET")
    with urllib.request.urlopen(req, timeout=to) as resp:
        if resp.status != 200:
            raise RuntimeError(f"Gerrit request failed: {resp.status}")
        text = resp.read().decode("utf-8", "replace")
    text = text.lstrip()
    if text.startswith(")]}'"):
        nl = text.find("\n")
        text = text[nl + 1 :] if nl != -1 else text[4:]
    return json.loads(text)


def _cl(cl: str | int) -> str:
    return urllib.parse.quote(str(cl), safe="")


def get_change(cl: str | int) -> dict[str, Any]:
    opts = "&".join(
        f"o={o}"
        for o in ("LABELS", "CURRENT_REVISION", "SUBMIT_REQUIREMENTS", "DETAILED_ACCOUNTS")
    )
    return _get(f"/changes/{_cl(cl)}?{opts}")


def get_comments(cl: str | int) -> dict[str, Any]:
    return _get(f"/changes/{_cl(cl)}/comments")


def get_files(cl: str | int, revision: str = "current") -> dict[str, Any]:
    return _get(f"/changes/{_cl(cl)}/revisions/{revision}/files/")


def get_file_diff(cl: str | int, file: str, revision: str = "current") -> dict[str, Any]:
    return _get(
        f"/changes/{_cl(cl)}/revisions/{revision}/files/{urllib.parse.quote(file, safe='')}/diff"
    )


def search_changes(
    query: str, limit: int = 10, extra_opts: tuple[str, ...] = ()
) -> list[dict[str, Any]]:
    n = max(1, min(limit, 50))
    opts = "".join(f"&o={o}" for o in extra_opts)
    return _get(f"/changes/?q={urllib.parse.quote(query)}&n={n}{opts}")


def search_commits(
    query: str = "", author: str = "", since: str = "", limit: int = 10
) -> list[dict[str, Any]]:
    """Search landed commits (merged changes) on chromium/src with optional filters."""
    parts = ["project:chromium/src", "status:merged"]
    if query:
        parts.append(f'message:"{query.replace(chr(34), "")}"')
    if author:
        parts.append(f"owner:{author}")
    if since:
        parts.append(f"after:{since}")
    return search_changes(" ".join(parts), limit=limit, extra_opts=("DETAILED_ACCOUNTS",))
