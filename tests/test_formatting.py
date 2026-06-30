"""Unit tests for the compact output formatters."""

from chromium_codesearch_mcp import formatting
from chromium_codesearch_mcp.model import (
    DirEntry,
    FileResult,
    MatchRange,
    SearchResult,
    Snippet,
    SnippetLine,
)


def test_line_url():
    assert (
        formatting.line_url("a.cc", 5)
        == "https://source.chromium.org/chromium/chromium/src/+/main:a.cc;l=5"
    )


def _search_result():
    return SearchResult(
        files=[
            FileResult(
                path="a.cc",
                snippets=[
                    Snippet(
                        lines=[
                            SnippetLine("match here", 10, [MatchRange(0, 5)]),
                            SnippetLine("context here", 11, []),
                        ]
                    )
                ],
            )
        ],
        estimated_result_count="100",
    )


def test_format_search_grouped_with_context():
    out = formatting.format_search([_search_result()], limit=20, show_context=True)
    assert "a.cc" in out
    assert "10: match here" in out
    assert "context here" in out
    assert "Showing 1 of ~100 results" in out
    assert "source.chromium.org" in out


def test_format_search_hides_context():
    out = formatting.format_search([_search_result()], limit=20, show_context=False)
    assert "match here" in out
    assert "context here" not in out


def test_format_search_empty():
    assert formatting.format_search([SearchResult()], limit=20, show_context=False) == ""


# --- format_file (regression: header reports the file total, not the slice) ---


def test_format_file_reports_file_total_not_slice():
    out = formatting.format_file("base/check.h", ["a", "b"], 1, "refs/heads/main", total=352)
    assert out.splitlines()[0] == "base/check.h (lines 1-2 of 352)"


def test_format_file_defaults_total_to_shown():
    out = formatting.format_file("x", ["a", "b", "c"], 1, "refs/heads/main")
    assert "of 3)" in out.splitlines()[0]


def test_format_file_ref_note():
    out = formatting.format_file("x", ["a"], 5, "refs/tags/v1", total=10)
    assert out.splitlines()[0] == "x (lines 5-5 of 10, ref refs/tags/v1)"


def test_format_file_line_numbers():
    out = formatting.format_file("x", ["foo", "bar"], 3, "refs/heads/main", total=9)
    body = out.splitlines()[1:]
    assert body[0].endswith("\tfoo")
    assert body[0].split("\t")[0].strip() == "3"
    assert body[1].split("\t")[0].strip() == "4"


# --- directory / history ---------------------------------------------------


def test_format_directory():
    entries = [DirEntry("a/foo", 3), DirEntry("a/bar.cc", 1), DirEntry("a/v8", 5)]
    out = formatting.format_directory("a", entries, "refs/heads/main")
    assert "a/ - 3 entries (1 dirs, 1 submodules/links, 1 files)" in out
    assert "  foo/" in out
    assert "  v8@" in out
    assert "  bar.cc" in out


def test_format_directory_empty():
    assert "empty or not found" in formatting.format_directory("a", [], "refs/heads/main")


def test_format_history():
    commits = [
        {
            "commitId": "abcdef1234567890",
            "commitTime": "2026-01-02T03:04:05Z",
            "author": {"name": "Jane"},
            "commitSubject": "Fix bug",
        }
    ]
    out = formatting.format_history("x.cc", commits, "refs/heads/main")
    assert "abcdef1234  2026-01-02  Jane: Fix bug" in out


def test_format_history_empty():
    assert "No history" in formatting.format_history("x", [], "refs/heads/main")


# --- gerrit ----------------------------------------------------------------


def test_format_gerrit_status_votes():
    c = {
        "_number": 123,
        "subject": "Test CL",
        "status": "NEW",
        "project": "chromium/src",
        "branch": "main",
        "owner": {"name": "Jane"},
        "updated": "2026-01-01 00:00:00.000",
        "labels": {
            "Code-Review": {"recommended": {}},
            "Verified": {"approved": {}},
            "Commit-Queue": {"disliked": {}},
            "Lint": {"rejected": {}},
        },
        "submit_requirements": [{"name": "Code-Review", "status": "UNSATISFIED"}],
    }
    out = formatting.format_gerrit_status(c)
    assert "CL 123: Test CL" in out
    assert "Code-Review:+" in out  # recommended (+1)
    assert "Verified:OK" in out  # approved (max)
    assert "Commit-Queue:-" in out  # disliked (-1)
    assert "Lint:BLOCK" in out  # rejected (min)
    assert "Code-Review=UNSATISFIED" in out
    assert "/c/chromium/src/+/123" in out


def test_format_gerrit_files_caps():
    files = {
        f"f{i}.cc": {"status": "M", "lines_inserted": 1, "lines_deleted": 0} for i in range(150)
    }
    files["/COMMIT_MSG"] = {}
    out = formatting.format_gerrit_files("9", files, max_files=100)
    assert "CL 9 - 150 file(s) changed" in out
    assert "+50 more file(s)" in out
    assert "/COMMIT_MSG" not in out


def test_format_gerrit_diff():
    diff = {"content": [{"ab": ["u1", "u2"]}, {"a": ["old"], "b": ["new1", "new2"]}]}
    out = formatting.format_gerrit_diff("f.cc", diff)
    assert "... 2 unchanged line(s) ..." in out
    assert "  - old" in out
    assert "  + new1" in out
    assert "  + new2" in out


def test_format_gerrit_diff_caps():
    big = {"content": [{"b": [f"line{i}" for i in range(300)]}]}
    out = formatting.format_gerrit_diff("f.cc", big, max_lines=50)
    assert "diff truncated at 50 changed lines" in out


def test_format_changes():
    changes = [{"_number": 7, "status": "MERGED", "owner": {"name": "Bob"}, "subject": "Do thing"}]
    out = formatting.format_changes(changes, "commits")
    assert "commits - 1 result(s)" in out
    assert "7  MERGED  Bob: Do thing" in out


def test_format_changes_empty():
    assert "no matching changes" in formatting.format_changes([], "commits")


def test_format_owners():
    results = [("a/OWNERS", ["# a comment", "alice@x.com", "set noparent"])]
    out = formatting.format_owners("a/file.cc", results)
    assert "a/OWNERS" in out
    assert "alice@x.com" in out
    assert "set noparent" in out
    assert "# a comment" not in out  # comments stripped


def test_format_owners_empty():
    assert "No OWNERS found" in formatting.format_owners("x", [])


def test_format_issue():
    out = formatting.format_issue(
        {
            "id": "123",
            "title": "Bug",
            "reporter": "a@b.com",
            "url": "https://issues.chromium.org/issues/123",
        }
    )
    assert "Issue 123: Bug" in out
    assert "reporter: a@b.com" in out
    assert "https://issues.chromium.org/issues/123" in out


def test_format_issue_no_title():
    assert "(title unavailable)" in formatting.format_issue({"id": "9", "url": "u"})
