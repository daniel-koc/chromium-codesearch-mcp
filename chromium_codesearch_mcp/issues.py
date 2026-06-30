"""Best-effort issue fetch from issues.chromium.org.

There is NO clean public API for the Chromium issue tracker (the official
issuetracker.googleapis.com requires auth; the web UI's `action/issues` endpoint
returns an undocumented, unlabeled positional array). We defensively pull a few
fields from known positions and always return the canonical URL. If the structure
shifts, fields degrade to None rather than returning wrong data.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Any

from . import config

ISSUE_PAGE = "https://issues.chromium.org/issues/"
_HEADERS = {"User-Agent": "chromium-search-mcp/0.1"}


def _deep_get(node: Any, path: tuple[int, ...]) -> Any:
    for idx in path:
        if not isinstance(node, list) or idx >= len(node):
            return None
        node = node[idx]
    return node


def get_issue(issue_id: str | int, timeout: float | None = None) -> dict[str, Any]:
    to = timeout if timeout is not None else config.http_timeout()
    iid = urllib.parse.quote(str(issue_id), safe="")
    url = f"https://issues.chromium.org/action/issues/{iid}?format=JSON"
    req = urllib.request.Request(url, headers=_HEADERS, method="GET")
    with urllib.request.urlopen(req, timeout=to) as resp:
        text = resp.read().decode("utf-8", "replace")
    text = text.lstrip()
    if text.startswith(")]}'"):
        nl = text.find("\n")
        text = text[nl + 1 :] if nl != -1 else text[4:]
    data = json.loads(text)

    out: dict[str, Any] = {"id": str(issue_id), "url": f"{ISSUE_PAGE}{issue_id}"}
    # Issue "state" object observed at [0][1][22][2]; title=[5], reporter=[6][1].
    state = _deep_get(data, (0, 1, 22, 2))
    if isinstance(state, list):
        title = _deep_get(state, (5,))
        out["title"] = title if isinstance(title, str) else None
        reporter = _deep_get(state, (6, 1))
        out["reporter"] = reporter if isinstance(reporter, str) else None
    return out
