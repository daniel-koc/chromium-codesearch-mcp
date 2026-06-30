"""Remote backend: talks to the Chromium Code Search (Grimoire) API.

The Grimoire API is the service that powers source.chromium.org. Implementation
notes verified against the live API:
  * match offsets are returned as `startIndex`/`length` (converted to start/end);
  * `pathPrefix` scopes both content search and file-name suggest.
Stdlib only — no third-party deps.
"""

from __future__ import annotations

import json
import re
import secrets
import time
import urllib.parse
import urllib.request
from collections.abc import Generator
from typing import Any

from . import config
from .model import DirEntry, FileResult, MatchRange, SearchResult, Snippet, SnippetLine

# ---------------------------------------------------------------------------
# Request-id helpers (mirror the JS client source.chromium.org uses)
# ---------------------------------------------------------------------------


def _base36(n: int) -> str:
    if n == 0:
        return "0"
    chars = ""
    while n:
        n, r = divmod(n, 36)
        chars += "0123456789abcdefghijklmnopqrstuvwxyz"[r]
    return chars


def random_id() -> str:
    return "".join(_base36(b) for b in secrets.token_bytes(9))[:12]


def build_boundary() -> str:
    return f"batch{int(time.time() * 1000)}{random_id()}"


# ---------------------------------------------------------------------------
# Content Search (Batch / multipart REST)
# ---------------------------------------------------------------------------


def build_payload(
    query: str,
    page_size: int = 100,
    page_token: str = "",
    context_lines: int = 1,
    path_prefix: str = "",
) -> dict[str, Any]:
    return {
        "queryString": query,
        "searchOptions": {
            "enableDiagnostics": False,
            "exhaustive": False,
            "numberOfContextLines": 1,
            "pageSize": min(page_size, 100),
            "pageToken": page_token,
            "pathPrefix": path_prefix,
            "repositoryScope": {
                "root": {"ossProject": "chromium", "repositoryName": "chromium/src"}
            },
            "retrieveMultibranchResults": True,
            "savedQuery": "",
            "scoringModel": "",
            "showPersonalizedResults": False,
            "suppressGitLegacyResults": False,
        },
        "snippetOptions": {
            "numberOfContextLines": context_lines,
            "minSnippetLinesPerFile": max(2 * context_lines + 10, 10),
            "minSnippetLinesPerPage": max(2 * context_lines + 20, 60),
        },
    }


def build_request(
    boundary: str,
    api_key: str,
    payload: dict[str, Any],
    *,
    path: str = "/v1/contents/search",
) -> tuple[str, str]:
    url = f"{config.BASE_API_URL}/batch?%24ct=multipart%2Fmixed%3B%20boundary%3D{boundary}"
    body = "\r\n".join(
        [
            f"--{boundary}",
            "Content-Type: application/http",
            f"Content-ID: <response-{boundary}+gapiRequest@googleapis.com>",
            "",
            f"POST {path}?alt=json&key={api_key}",
            f"sessionid: {random_id()}",
            f"actionid: {random_id()}",
            "X-JavaScript-User-Agent: google-api-javascript-client/1.1.0",
            "X-Requested-With: XMLHttpRequest",
            "Content-Type: application/json",
            "X-Goog-Encode-Response-If-Executable: base64",
            "",
            json.dumps(payload),
            f"--{boundary}--",
            "",
        ]
    )
    return url, body


def extract_json(response_text: str) -> Any:
    m = re.search(r"\{[\s\S]*\}", response_text)
    if not m:
        raise RuntimeError("Could not parse API response: no JSON found")
    return json.loads(m.group(0))


def _parse_ranges(rl: dict[str, Any]) -> list[MatchRange]:
    """Match offsets. Live keys are startIndex/length; fall back to start/end."""
    out: list[MatchRange] = []
    for r in rl.get("ranges", []):
        if "startIndex" in r:
            start = int(r.get("startIndex", 0))
            out.append(MatchRange(start=start, end=start + int(r.get("length", 0))))
        elif "start" in r:
            out.append(MatchRange(start=int(r["start"]), end=int(r.get("end", r["start"]))))
    return out


def parse_response(raw: dict[str, Any]) -> SearchResult:
    files: list[FileResult] = []
    for sr in raw.get("searchResults", []):
        fsr = sr.get("fileSearchResult")
        if not fsr:
            continue
        snippets: list[Snippet] = []
        for raw_snippet in fsr.get("snippets", []):
            lines = [
                SnippetLine(
                    line_text=rl.get("lineText", ""),
                    line_number=int(rl.get("lineNumber", "0")),
                    ranges=_parse_ranges(rl),
                )
                for rl in raw_snippet.get("snippetLines", [])
            ]
            snippets.append(Snippet(lines=lines))
        files.append(FileResult(path=fsr["fileSpec"]["path"], snippets=snippets))
    return SearchResult(
        files=files,
        estimated_result_count=raw.get("estimatedResultCount", "0"),
        next_page_token=raw.get("nextPageToken", ""),
    )


def _post_batch(api_key: str, payload: dict[str, Any], timeout: float, *, path: str) -> Any:
    boundary = build_boundary()
    url, body = build_request(boundary, api_key, payload, path=path)
    req = urllib.request.Request(
        url,
        data=body.encode(),
        headers={
            "Content-Type": "text/plain; charset=UTF-8",
            "Origin": "https://source.chromium.org",
            "Referer": "https://source.chromium.org/",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status != 200:
            raise RuntimeError(f"API request failed: {resp.status} {resp.reason}")
        return extract_json(resp.read().decode())


def fetch_search(api_key: str, payload: dict[str, Any], timeout: float) -> SearchResult:
    return parse_response(_post_batch(api_key, payload, timeout, path="/v1/contents/search"))


def search_all(
    query: str,
    limit: int = 25,
    context_lines: int = 1,
    path_prefix: str = "",
    api_key: str | None = None,
    timeout: float | None = None,
    max_pages: int = 10,
) -> Generator[SearchResult, None, None]:
    key = api_key or config.api_key()
    to = timeout if timeout is not None else config.http_timeout()
    page_token = ""
    matches = 0
    pages = 0
    while matches < limit and pages < max_pages:
        payload = build_payload(
            query, page_size=100, page_token=page_token,
            context_lines=context_lines, path_prefix=path_prefix,
        )
        result = fetch_search(key, payload, to)
        pages += 1
        yield result
        matches += sum(
            1 for f in result.files for s in f.snippets for ln in s.lines if ln.ranges
        )
        if not result.next_page_token or not result.files:
            break
        page_token = result.next_page_token


# ---------------------------------------------------------------------------
# Suggest (file-name autocomplete, Batch / multipart REST)
# ---------------------------------------------------------------------------


def build_suggest_payload(
    query: str, max_suggestions: int = 10, path_prefix: str = ""
) -> dict[str, Any]:
    return {
        "queryString": query,
        "suggestOptions": {
            "enableDiagnostics": False,
            "maxSuggestions": max_suggestions,
            "pathPrefix": path_prefix,
            "repositoryScope": {
                "root": {"ossProject": "chromium", "repositoryName": "chromium/src"}
            },
            "retrieveMultibranchResults": True,
            "savedQuery": "",
            "showPersonalizedResults": False,
            "suppressGitLegacyResults": False,
        },
    }


def suggest(
    query: str,
    max_suggestions: int = 10,
    path_prefix: str = "",
    api_key: str | None = None,
    timeout: float | None = None,
) -> list[str]:
    key = api_key or config.api_key()
    to = timeout if timeout is not None else config.http_timeout()
    payload = build_suggest_payload(query, max_suggestions, path_prefix)
    raw = _post_batch(key, payload, to, path="/v1/contents/suggest")
    return [
        s["fileSpec"]["path"]
        for s in raw.get("suggestions", [])
        if "fileSpec" in s and "path" in s["fileSpec"]
    ]


# ---------------------------------------------------------------------------
# File Service (gRPC-Web) — file content and directory listings, any ref/tag
# ---------------------------------------------------------------------------


def build_source_root(ref: str = "refs/heads/main") -> list[Any]:
    return [[None, "chromium/src", None, None, "chromium"], None, ref, ref]


def fetch_grpc_web(
    api_key: str,
    body: list[Any],
    timeout: float,
    *,
    service: str = "devtools.grimoire.FileService",
    method: str = "GetContentsStreaming",
) -> Any:
    headers_str = (
        f"X-Goog-Api-Key:{api_key}\n"
        "Content-Type:application/json+protobuf\n"
        "X-User-Agent:grpc-web-javascript/0.1"
    )
    encoded = urllib.parse.quote(headers_str, safe="")
    url = f"{config.BASE_API_URL}/$rpc/{service}/{method}?$httpHeaders={encoded}"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            "Origin": "https://source.chromium.org",
            "Referer": "https://source.chromium.org/",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status != 200:
            raise RuntimeError(f"API request failed: {resp.status}")
        return json.loads(resp.read().decode())


class PathIsDirectory(Exception):
    """Raised when fetch_file is given a directory path."""

    def __init__(self, path: str, entries: list[Any]):
        super().__init__(f"{path} is a directory")
        self.path = path
        self.entries = entries


def fetch_file(
    path: str,
    ref: str = "refs/heads/main",
    api_key: str | None = None,
    timeout: float | None = None,
) -> list[str]:
    """Return file content as a list of lines. Raises PathIsDirectory for dirs."""
    key = api_key or config.api_key()
    to = timeout if timeout is not None else config.http_timeout()
    body: list[Any] = [[build_source_root(ref), path], 1, None, 1, None, None, None, None, 1]
    try:
        response = fetch_grpc_web(key, body, to)
    except Exception as exc:
        raise RuntimeError(f"File not found: {path} at {ref}") from exc
    try:
        node = response[0][0]
    except (IndexError, TypeError) as exc:
        raise RuntimeError(f"No content returned for {path} at {ref}") from exc

    content_container = node[1] if len(node) > 1 else None
    if content_container is None:
        # Directory: entries live at node[0][0].
        try:
            entries = node[0][0]
        except (IndexError, TypeError):
            entries = []
        raise PathIsDirectory(path, entries or [])

    try:
        content = content_container[2]
    except (IndexError, TypeError) as exc:
        raise RuntimeError(f"No content returned for {path} at {ref}") from exc
    if not isinstance(content, str):
        raise RuntimeError(f"No content returned for {path} at {ref}")
    return content.split("\n")


def list_directory(
    path: str,
    ref: str = "refs/heads/main",
    api_key: str | None = None,
    timeout: float | None = None,
) -> list[DirEntry]:
    """List a directory's immediate children. Raises NotADirectoryError for files."""
    key = api_key or config.api_key()
    to = timeout if timeout is not None else config.http_timeout()
    body: list[Any] = [
        [build_source_root(ref), path.rstrip("/")], 1, None, 1, None, None, None, None, 1
    ]
    try:
        response = fetch_grpc_web(key, body, to)
    except Exception as exc:
        raise RuntimeError(f"Path not found: {path} at {ref}") from exc
    try:
        node = response[0][0]
    except (IndexError, TypeError) as exc:
        raise RuntimeError(f"No listing for {path} at {ref}") from exc
    if len(node) > 1 and node[1] is not None:
        raise NotADirectoryError(f"{path} is a file, not a directory")
    try:
        raw_entries = node[0][0]
    except (IndexError, TypeError):
        raw_entries = []
    entries: list[DirEntry] = []
    for e in raw_entries or []:
        if not (isinstance(e, list) and e and isinstance(e[0], str)):
            continue
        type_code = e[4] if len(e) > 4 and isinstance(e[4], int) else 0
        ehash = e[1] if len(e) > 1 and isinstance(e[1], str) else ""
        entries.append(DirEntry(path=e[0], type_code=type_code, hash=ehash))
    return entries


def fetch_history(
    path: str,
    ref: str = "refs/heads/main",
    max_entries: int = 10,
    api_key: str | None = None,
    timeout: float | None = None,
) -> list[dict[str, Any]]:
    """Return up to `max_entries` commit-log entries for a file or directory (any ref)."""
    key = api_key or config.api_key()
    to = timeout if timeout is not None else config.http_timeout()
    params = {
        "logForPath": "true",
        "logForPathWithPagination": "true",
        "maxLogEntries": str(max(1, min(max_entries, 100))),
        "path": path,
        "repositoryKey.ossProject": "chromium",
        "repositoryKey.repositoryName": "chromium/src",
        "starts": ref,
        "alt": "json",
        "key": key,
    }
    url = f"{config.BASE_API_URL}/v1/history/list?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(
        url,
        headers={
            "Origin": "https://source.chromium.org",
            "Referer": "https://source.chromium.org/",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=to) as resp:
            if resp.status != 200:
                raise RuntimeError(f"API request failed: {resp.status}")
            raw = extract_json(resp.read().decode())
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"History unavailable for {path} at {ref}") from exc
    return raw.get("commitLogEntries", []) or []
