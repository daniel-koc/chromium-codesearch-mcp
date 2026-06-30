"""Compact, token-preserving renderers shared by the MCP tools."""

from __future__ import annotations

from . import config
from .model import DirEntry, SearchResult


def line_url(path: str, line: int) -> str:
    return f"{config.SOURCE_URL}{path};l={line}"


def count_matches(results: list[SearchResult]) -> int:
    return sum(
        1
        for r in results
        for f in r.files
        for s in f.snippets
        for ln in s.lines
        if ln.ranges
    )


def summary_line(results: list[SearchResult], limit: int) -> str:
    total = count_matches(results)
    if total == 0:
        return ""
    try:
        est = int(results[0].estimated_result_count) if results else 0
    except (ValueError, TypeError):
        est = 0
    shown = min(total, limit)
    if est > total:
        return f"Showing {shown} of ~{est:,} results"
    if total > limit:
        return f"Showing {shown} of {total} results"
    return f"Showing {shown} result(s)"


def format_search(results: list[SearchResult], limit: int, show_context: bool) -> str:
    """Grouped, plain-text snippets: file header, `  NNN: line`, one URL per file."""
    out: list[str] = []
    summary = summary_line(results, limit)
    if summary:
        out += [summary, ""]

    match_count = 0
    for result in results:
        for file in result.files:
            file_lines: list[str] = []
            first_match: int | None = None
            prev_end = -1
            for snippet in file.snippets:
                if not any(ln.ranges for ln in snippet.lines):
                    continue
                if prev_end >= 0 and snippet.lines and snippet.lines[0].line_number > prev_end + 1:
                    file_lines.append("    ...")
                for ln in snippet.lines:
                    if ln.ranges:
                        if match_count >= limit:
                            break
                        match_count += 1
                        if first_match is None:
                            first_match = ln.line_number
                        file_lines.append(f"  {ln.line_number:>6}: {ln.line_text}")
                    elif show_context:
                        file_lines.append(f"  {ln.line_number:>6}  {ln.line_text}")
                if snippet.lines:
                    prev_end = snippet.lines[-1].line_number
                if match_count >= limit:
                    break
            if file_lines:
                out.append(file.path)
                out += file_lines
                if first_match is not None:
                    out.append(f"    -> {line_url(file.path, first_match)}")
                out.append("")
            if match_count >= limit:
                break
        if match_count >= limit:
            break
    return "\n".join(out).rstrip()


def format_file(path: str, lines: list[str], start: int, ref: str, total: int | None = None) -> str:
    shown = len(lines)
    file_total = total if total is not None else shown  # full file count, not the slice
    end = start + shown - 1 if lines else start
    header = f"{path} (lines {start}-{end} of {file_total}"
    header += ")" if ref == "refs/heads/main" else f", ref {ref})"
    body = "\n".join(f"{start + i:>6}\t{text}" for i, text in enumerate(lines))
    return f"{header}\n{body}"


def _ref_note(ref: str) -> str:
    return "" if ref == "refs/heads/main" else f" @ {ref}"


def format_directory(path: str, entries: list[DirEntry], ref: str) -> str:
    if not entries:
        return f"{path} is empty or not found{_ref_note(ref)}."
    by_name = lambda e: e.name.lower()  # noqa: E731
    dirs = sorted((e for e in entries if e.kind == "dir"), key=by_name)
    links = sorted((e for e in entries if e.kind in ("submodule", "symlink")), key=by_name)
    grouped = ("dir", "submodule", "symlink")
    files = sorted((e for e in entries if e.kind not in grouped), key=by_name)
    counts = (
        f"{len(entries)} entries ({len(dirs)} dirs, "
        f"{len(links)} submodules/links, {len(files)} files)"
    )
    out = [f"{path.rstrip('/')}/ - {counts}{_ref_note(ref)}"]
    out += [f"  {e.name}/" for e in dirs]
    out += [f"  {e.name}{'@' if e.kind == 'submodule' else ' (symlink)'}" for e in links]
    out += [f"  {e.name}" for e in files]
    return "\n".join(out)


def format_history(path: str, commits: list[dict], ref: str) -> str:
    if not commits:
        return f"No history for {path}{_ref_note(ref)}."
    out = [f"{path}{_ref_note(ref)} - {len(commits)} commit(s)"]
    for c in commits:
        sha = (c.get("commitId") or "")[:10]
        when = (c.get("commitTime") or "")[:10]
        author = (c.get("author") or {}).get("name") or (c.get("author") or {}).get("email") or "?"
        subject = c.get("commitSubject") or ""
        if not subject:
            msg = c.get("commitMessage") or ""
            subject = msg.splitlines()[0] if msg else "(no subject)"
        out.append(f"  {sha}  {when}  {author}: {subject}")
    return "\n".join(out)


# --- Phase 4: Gerrit / commits / OWNERS / issues -----------------------------

GERRIT_WEB = "https://chromium-review.googlesource.com"


def _account(a: dict | None) -> str:
    a = a or {}
    return a.get("name") or a.get("email") or "?"


def format_gerrit_status(c: dict) -> str:
    num = c.get("_number")
    out = [f"CL {num}: {c.get('subject', '')}"]
    out.append(f"  status: {c.get('status')}  |  {c.get('project')} @ {c.get('branch')}")
    out.append(f"  owner: {_account(c.get('owner'))}  |  updated: {(c.get('updated') or '')[:19]}")
    votes = []
    for name, info in (c.get("labels") or {}).items():
        # The presence of the key signals the vote; its value is the voter account.
        if "approved" in info:
            votes.append(f"{name}:OK")
        elif "rejected" in info:
            votes.append(f"{name}:BLOCK")
        elif "recommended" in info:
            votes.append(f"{name}:+")
        elif "disliked" in info:
            votes.append(f"{name}:-")
    if votes:
        out.append("  labels: " + ", ".join(votes))
    reqs = [f"{r.get('name')}={r.get('status')}" for r in (c.get("submit_requirements") or [])]
    if reqs:
        out.append("  submit: " + ", ".join(reqs))
    out.append(f"  {GERRIT_WEB}/c/{c.get('project')}/+/{num}")
    return "\n".join(out)


def format_gerrit_comments(comments: dict, unresolved_only: bool) -> str:
    out: list[str] = []
    total = 0
    for file, items in comments.items():
        rows = []
        for cm in items:
            if unresolved_only and not cm.get("unresolved"):
                continue
            total += 1
            flag = "" if cm.get("unresolved") else " (resolved)"
            msg = " ".join(str(cm.get("message", "")).split())
            rows.append(f"  L{cm.get('line', '-')} {_account(cm.get('author'))}{flag}: {msg[:160]}")
        if rows:
            out.append(file)
            out += rows
    if not out:
        return "No unresolved comments." if unresolved_only else "No comments."
    return f"{total} comment(s)\n" + "\n".join(out)


def format_gerrit_files(cl: str, files: dict, max_files: int = 100) -> str:
    changed = sorted(f for f in files if f != "/COMMIT_MSG")
    out = [f"CL {cl} - {len(changed)} file(s) changed"]
    for f in changed[:max_files]:
        info = files[f]
        out.append(
            f"  {info.get('status', 'M')}  +{info.get('lines_inserted', 0)} "
            f"-{info.get('lines_deleted', 0)}  {f}"
        )
    if len(changed) > max_files:
        out.append(f"  ... +{len(changed) - max_files} more file(s)")
    return "\n".join(out)


def format_gerrit_diff(file: str, diff: dict, max_lines: int = 200) -> str:
    out = [f"diff: {file}"]
    emitted = 0
    for block in diff.get("content", []):
        if "ab" in block:
            out.append(f"  ... {len(block['ab'])} unchanged line(s) ...")
            continue
        changed = [f"  - {ln}" for ln in block.get("a", [])]
        changed += [f"  + {ln}" for ln in block.get("b", [])]
        for line in changed:
            if emitted >= max_lines:
                out.append(f"  ... diff truncated at {max_lines} changed lines ...")
                return "\n".join(out)
            out.append(line)
            emitted += 1
    return "\n".join(out)


def format_changes(changes: list[dict], header: str) -> str:
    if not changes:
        return f"{header} - no matching changes."
    out = [f"{header} - {len(changes)} result(s)"]
    for c in changes:
        out.append(
            f"  {c.get('_number')}  {c.get('status', '')}  "
            f"{_account(c.get('owner'))}: {str(c.get('subject', ''))[:60]}"
        )
    return "\n".join(out)


def format_owners(path: str, results: list[tuple[str, list[str]]]) -> str:
    if not results:
        return f"No OWNERS found for {path}."
    out = [f"OWNERS for {path} (nearest first):"]
    for owners_path, lines in results:
        entries = [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]
        out.append(f"\n{owners_path}")
        out += [f"  {e}" for e in entries[:25]]
        if len(entries) > 25:
            out.append(f"  ... (+{len(entries) - 25} more)")
    return "\n".join(out)


def format_issue(issue: dict) -> str:
    out = [f"Issue {issue.get('id')}: {issue.get('title') or '(title unavailable)'}"]
    if issue.get("reporter"):
        out.append(f"  reporter: {issue['reporter']}")
    out.append(f"  {issue.get('url')}")
    out.append("  (best-effort - issue tracker has no clean API; open the URL for detail)")
    return "\n".join(out)
