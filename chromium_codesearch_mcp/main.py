"""Chromium Code Search MCP server.

A token-preserving bridge to source.chromium.org: returns paths, symbols, and
short snippets — never whole files unless an explicit range is requested.

Run as an MCP server (stdio):   uv run chromium-codesearch-mcp
Smoke-test the tools locally:   uv run chromium-codesearch-mcp --selftest
"""

from __future__ import annotations

import contextlib
import sys
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from . import config, formatting, gerrit, issues, owners, remote

mcp = FastMCP("chromium-search")

# Every tool is read-only and reaches external Chromium services (no local writes),
# so clients can treat them as safe (e.g. auto-approve them).
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True)

LARGE_FILE_LINES = 400  # cat without a range refuses files larger than this
HEAD_LINES = 80         # ...and shows this many lines instead, with a hint
MAX_RANGE_LINES = 400   # cap an open-ended read (start_line given, no end_line)
MAX_SEARCH_LIMIT = 100  # clamp result count (and thus pagination cost)
MAX_CONTEXT_LINES = 20  # clamp snippet context

_KIND_FILTER = {
    "class": "class:",
    "function": "function:",
    "usage": "usage:",
    "symbol": "symbol:",
}


@mcp.tool(annotations=READ_ONLY)
def search_chromium_code(
    query: str,
    path: str = "",
    language: str = "",
    case_sensitive: bool = False,
    exclude_generated: bool = True,
    limit: int = 20,
    context_lines: int = 2,
) -> str:
    """Search Chromium source (chromium/src @ main) and return compact snippets.

    `query` accepts Code Search syntax (e.g. 'usage:TabStripModel', 'class:WebContents',
    '"base::span<uint8_t>"', '-file:test'). `path` scopes to a directory prefix
    (e.g. 'content/browser/'). `language` adds a lang: filter (e.g. 'c++', 'mojom').
    `exclude_generated` drops generated build output (out/); third_party/ (incl.
    blink) is kept. Prefer this for discovery, then read ranges with get_chromium_file.
    """
    limit = max(1, min(limit, MAX_SEARCH_LIMIT))
    context_lines = max(0, min(context_lines, MAX_CONTEXT_LINES))
    parts: list[str] = []
    if language:
        parts.append(f"lang:{language}")
    if case_sensitive:
        parts.append("case:yes")
    parts.append(query)
    # Skip the generated-output exclude when the search deliberately targets out/
    # (otherwise it would contradict and silently return nothing).
    lowered = f"{query} {path}".lower()
    if exclude_generated and "out/" not in lowered:
        parts.append(config.GENERATED_EXCLUDES)
    composed = " ".join(p for p in parts if p)

    try:
        results = list(
            remote.search_all(
                composed, limit=limit, context_lines=max(context_lines, 1), path_prefix=path
            )
        )
    except Exception as exc:
        return f"Search failed: {exc}"
    return formatting.format_search(results, limit=limit, show_context=context_lines > 0) or (
        f"No results for: {composed}"
    )


@mcp.tool(annotations=READ_ONLY)
def find_chromium_file(name: str, path_prefix: str = "", limit: int = 10) -> str:
    """Find Chromium files by (partial) name. Returns up to ~10 matching paths.

    Fuzzy filename lookup (e.g. 'web_contents.h'). Use `path_prefix` to scope
    (e.g. 'content/'). For pattern/regex file search, use search_chromium_code
    with a file: filter instead.
    """
    limit = max(1, min(limit, 25))
    try:
        paths = remote.suggest(name, max_suggestions=limit, path_prefix=path_prefix)
    except Exception as exc:
        return f"Lookup failed: {exc}"
    return "\n".join(paths) if paths else f"No files found for '{name}'."


@mcp.tool(annotations=READ_ONLY)
def get_chromium_file(
    path: str, start_line: int = 0, end_line: int = 0, ref: str = "refs/heads/main"
) -> str:
    """Read a Chromium file, ideally a line range (token-preserving).

    Always pass start_line/end_line when you can. With no range, large files
    (> ~400 lines) return only their head plus a notice — request a range to
    see more. `ref` may be a branch or tag (e.g. 'refs/tags/144.0.7559.98').
    """
    try:
        lines = remote.fetch_file(path, ref=ref)
    except remote.PathIsDirectory as exc:
        names = [
            e[0].rsplit("/", 1)[-1]
            for e in exc.entries
            if isinstance(e, list) and e and isinstance(e[0], str)
        ]
        shown = names[:60]
        listing = "\n".join(f"  {n}" for n in shown)
        more = "" if len(names) <= 60 else f"\n  ... (+{len(names) - 60} more)"
        return (
            f"'{path}' is a directory ({len(exc.entries)} entries). "
            f"Use list_chromium_directory for types/hashes.\n{listing}{more}"
        )
    except RuntimeError as exc:
        return f"Error: {exc}"

    total = len(lines)
    if start_line <= 0 and end_line <= 0:
        if total > LARGE_FILE_LINES:
            head = lines[:HEAD_LINES]
            return (
                f"{path} is {total} lines - showing 1-{HEAD_LINES}. "
                f"Pass start_line/end_line to read a specific range.\n"
                + formatting.format_file(path, head, 1, ref, total=total)
            )
        return formatting.format_file(path, lines, 1, ref, total=total)

    start = max(start_line, 1)
    if start > total:
        return f"{path} has {total} lines; start_line {start} is past the end."
    # Cap open-ended reads (start given, no end_line) to avoid dumping huge tails.
    end = min(end_line, total) if end_line > 0 else min(total, start - 1 + MAX_RANGE_LINES)
    body = formatting.format_file(path, lines[start - 1 : end], start, ref, total=total)
    if end < total:
        body += f"\n... {total - end} more line(s); pass end_line to read further."
    return body


@mcp.tool(annotations=READ_ONLY)
def find_chromium_symbol(
    symbol: str,
    kind: Literal["auto", "symbol", "class", "function", "usage"] = "auto",
    language: str = "",
    path: str = "",
    limit: int = 20,
) -> str:
    """Locate a symbol's definitions/usages in Chromium.

    `kind` is auto | symbol | class | function | usage. 'auto' searches for the
    symbol definition; use 'usage' to find call sites, 'class'/'function' to narrow.
    `language` narrows by language (e.g. 'c++') — helpful for common names that also
    appear in vendored Python/JS copies. `path` scopes to a directory prefix.
    """
    limit = max(1, min(limit, MAX_SEARCH_LIMIT))
    prefix = "symbol:" if kind == "auto" else _KIND_FILTER.get(kind)
    if prefix is None:
        return f"Unknown kind '{kind}'. Use one of: auto, symbol, class, function, usage."
    composed = f"{prefix}{symbol}"
    if language:
        composed += f" lang:{language}"
    if "out/" not in f"{symbol} {path}".lower():
        composed += f" {config.GENERATED_EXCLUDES}"  # drop generated build output
    try:
        results = list(remote.search_all(composed, limit=limit, context_lines=2, path_prefix=path))
    except Exception as exc:
        return f"Search failed: {exc}"
    return formatting.format_search(results, limit=limit, show_context=False) or (
        f"No matches for {composed}."
    )


@mcp.tool(annotations=READ_ONLY)
def list_chromium_directory(path: str, ref: str = "refs/heads/main") -> str:
    """List a Chromium directory's immediate contents (files, subdirs, submodules).

    Use this to explore the tree, then read a file with get_chromium_file. `ref`
    may be a branch or tag (e.g. 'refs/tags/144.0.7559.98'). Directories are shown
    with a trailing '/', submodules with '@'.
    """
    try:
        entries = remote.list_directory(path, ref=ref)
    except NotADirectoryError:
        return f"'{path}' is a file, not a directory. Use get_chromium_file to read it."
    except RuntimeError as exc:
        return f"Error: {exc}"
    return formatting.format_directory(path, entries, ref)


@mcp.tool(annotations=READ_ONLY)
def get_chromium_file_history(
    path: str, ref: str = "refs/heads/main", max_entries: int = 10
) -> str:
    """Show recent git commit history for a Chromium file or directory.

    Returns one line per commit: short SHA, date, author, and subject. `ref` may
    be a branch or tag. Use get_chromium_file to read the file at a given ref.
    """
    try:
        commits = remote.fetch_history(path, ref=ref, max_entries=max_entries)
    except RuntimeError as exc:
        return f"Error: {exc}"
    return formatting.format_history(path, commits, ref)


@mcp.tool(annotations=READ_ONLY)
def get_gerrit_cl_status(cl: str) -> str:
    """Get a Chromium Gerrit CL's status: subject, state, owner, label votes, submit
    requirements, and a link. `cl` is the change number (e.g. '6624568')."""
    try:
        change = gerrit.get_change(cl)
    except Exception as exc:
        return f"Error fetching CL {cl}: {exc}"
    return formatting.format_gerrit_status(change)


@mcp.tool(annotations=READ_ONLY)
def get_gerrit_cl_comments(cl: str, unresolved_only: bool = False) -> str:
    """Get review comments on a Gerrit CL (file, line, author, message). Set
    `unresolved_only` to see only open threads."""
    try:
        comments = gerrit.get_comments(cl)
    except Exception as exc:
        return f"Error fetching comments for CL {cl}: {exc}"
    return formatting.format_gerrit_comments(comments, unresolved_only)


@mcp.tool(annotations=READ_ONLY)
def get_gerrit_cl_diff(cl: str, file: str = "") -> str:
    """Show a Gerrit CL's changed-files summary (path, +/- lines). Pass `file` to
    get that one file's diff instead."""
    try:
        if file:
            return formatting.format_gerrit_diff(file, gerrit.get_file_diff(cl, file))
        return formatting.format_gerrit_files(cl, gerrit.get_files(cl))
    except Exception as exc:
        return f"Error fetching diff for CL {cl}: {exc}"


@mcp.tool(annotations=READ_ONLY)
def list_gerrit_cls(query: str, limit: int = 10) -> str:
    """Search Gerrit changes with raw Gerrit query syntax (e.g. 'status:open owner:me',
    'project:chromium/src is:wip'). Returns number, status, owner, subject."""
    try:
        changes = gerrit.search_changes(query, limit=limit, extra_opts=("DETAILED_ACCOUNTS",))
    except Exception as exc:
        return f"Error searching Gerrit: {exc}"
    return formatting.format_changes(changes, f"query: {query}")


@mcp.tool(annotations=READ_ONLY)
def search_chromium_commits(
    query: str = "", author: str = "", since: str = "", limit: int = 10
) -> str:
    """Search landed Chromium commits (merged CLs). `query` matches the commit message,
    `author` is an owner email/name, `since` is a date 'YYYY-MM-DD'."""
    try:
        changes = gerrit.search_commits(query=query, author=author, since=since, limit=limit)
    except Exception as exc:
        return f"Error searching commits: {exc}"
    return formatting.format_changes(changes, "commits")


@mcp.tool(annotations=READ_ONLY)
def find_chromium_owners(path: str, ref: str = "refs/heads/main") -> str:
    """Find OWNERS for a file or directory by walking up the tree. Returns owner
    emails/rules per OWNERS file, nearest first."""
    try:
        results = owners.find_owners(path, ref=ref)
    except Exception as exc:
        return f"Error: {exc}"
    return formatting.format_owners(path, results)


@mcp.tool(annotations=READ_ONLY)
def get_chromium_issue(issue_id: str) -> str:
    """Best-effort fetch of an issues.chromium.org issue (title, reporter, URL).
    The tracker has no clean public API, so detail is limited — open the URL for full info."""
    try:
        issue = issues.get_issue(issue_id)
    except Exception as exc:
        return (
            f"Could not fetch issue {issue_id}: {exc}. "
            f"Open https://issues.chromium.org/issues/{issue_id}"
        )
    return formatting.format_issue(issue)


def _selftest() -> None:
    print("### search_chromium_code('base::span', limit=3)")
    print(search_chromium_code("base::span", limit=3))
    print("\n### find_chromium_file('web_contents.h', limit=3)")
    print(find_chromium_file("web_contents.h", limit=3))
    print("\n### get_chromium_file('base/check.h', 1, 8)")
    print(get_chromium_file("base/check.h", 1, 8))
    print("\n### get_chromium_file('content/public/browser') [directory]")
    print(get_chromium_file("content/public/browser"))
    print("\n### find_chromium_symbol('WebContents', kind='class', language='c++', limit=2)")
    print(find_chromium_symbol("WebContents", kind="class", language="c++", limit=2))
    print("\n### list_chromium_directory('base/containers')")
    print(list_chromium_directory("base/containers"))
    print("\n### get_chromium_file_history('base/check.h', max_entries=3)")
    print(get_chromium_file_history("base/check.h", max_entries=3))
    print("\n### get_gerrit_cl_status('6624568')")
    print(get_gerrit_cl_status("6624568"))
    print("\n### get_gerrit_cl_diff('6624568')")
    print("\n".join(get_gerrit_cl_diff("6624568").splitlines()[:4]))
    print("\n### search_chromium_commits('password manager', since='2025-06-01', limit=2)")
    print(search_chromium_commits("password manager", since="2025-06-01", limit=2))
    print("\n### find_chromium_owners('content/public/browser/web_contents.h')")
    print("\n".join(find_chromium_owners("content/public/browser/web_contents.h").splitlines()[:6]))
    print("\n### get_chromium_issue('422768753')")
    print(get_chromium_issue("422768753"))


def main() -> None:
    """Console-script entry point."""
    if "--selftest" in sys.argv:
        with contextlib.suppress(Exception):
            sys.stdout.reconfigure(encoding="utf-8")  # source files contain non-ASCII
        _selftest()
    else:
        mcp.run()


if __name__ == "__main__":
    main()
