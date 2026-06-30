"""Unit tests for the data model and the Code Search request/response layer."""

import pytest

from chromium_codesearch_mcp import remote
from chromium_codesearch_mcp.model import DirEntry, MatchRange, SnippetLine

# --- model -----------------------------------------------------------------


def test_direntry_name_and_kind():
    assert DirEntry("content/browser/foo", 3).name == "foo"
    assert DirEntry("content/browser/foo", 3).kind == "dir"
    assert DirEntry("a/b.cc", 1).kind == "file"
    assert DirEntry("a/v8", 5).kind == "submodule"
    assert DirEntry("a/x", 6).kind == "symlink"
    assert DirEntry("a/x", 99).kind == "other"
    assert DirEntry("a/dir/", 3).name == "dir"  # trailing slash stripped


def test_snippetline_is_match():
    assert SnippetLine("x", 1, [MatchRange(0, 1)]).is_match is True
    assert SnippetLine("x", 1).is_match is False


# --- _parse_ranges (regression: live keys are startIndex/length) -----------


def test_parse_ranges_startindex_length():
    rl = {"ranges": [{"startIndex": 29, "length": 10}]}
    assert remote._parse_ranges(rl) == [MatchRange(29, 39)]


def test_parse_ranges_fallback_start_end():
    rl = {"ranges": [{"start": 5, "end": 8}]}
    assert remote._parse_ranges(rl) == [MatchRange(5, 8)]


def test_parse_ranges_empty():
    assert remote._parse_ranges({"lineText": "x"}) == []


# --- parse_response --------------------------------------------------------


def test_parse_response():
    raw = {
        "searchResults": [
            {
                "fileSearchResult": {
                    "fileSpec": {"path": "base/x.h"},
                    "snippets": [
                        {
                            "snippetLines": [
                                {
                                    "lineText": "class X {",
                                    "lineNumber": "10",
                                    "ranges": [{"startIndex": 6, "length": 1}],
                                },
                                {"lineText": "// context", "lineNumber": "9"},
                            ]
                        }
                    ],
                }
            },
        ],
        "estimatedResultCount": "42",
        "nextPageToken": "tok",
    }
    res = remote.parse_response(raw)
    assert res.estimated_result_count == "42"
    assert res.next_page_token == "tok"
    assert len(res.files) == 1
    f = res.files[0]
    assert f.path == "base/x.h"
    lines = f.snippets[0].lines
    assert lines[0].line_number == 10
    assert lines[0].ranges == [MatchRange(6, 7)]
    assert lines[1].ranges == []  # context line, no ranges


def test_parse_response_empty():
    assert remote.parse_response({}).files == []


# --- extract_json ----------------------------------------------------------


def test_extract_json():
    assert remote.extract_json('garbage {"a": 1} trailing') == {"a": 1}


def test_extract_json_no_json():
    with pytest.raises(RuntimeError):
        remote.extract_json("no json here")


# --- payload builders ------------------------------------------------------


def test_build_payload_pathprefix_and_context():
    p = remote.build_payload("q", context_lines=3, path_prefix="content/")
    assert p["queryString"] == "q"
    assert p["searchOptions"]["pathPrefix"] == "content/"
    assert p["searchOptions"]["retrieveMultibranchResults"] is True
    assert p["searchOptions"]["pageSize"] == 100
    assert p["snippetOptions"]["numberOfContextLines"] == 3
    assert p["snippetOptions"]["minSnippetLinesPerFile"] == 16  # 2*3+10
    assert p["snippetOptions"]["minSnippetLinesPerPage"] == 60  # max(2*3+20, 60)


def test_build_payload_clamps_page_size():
    assert remote.build_payload("q", page_size=500)["searchOptions"]["pageSize"] == 100


def test_build_suggest_payload():
    p = remote.build_suggest_payload("web", max_suggestions=5, path_prefix="content/")
    assert p["queryString"] == "web"
    assert p["suggestOptions"]["maxSuggestions"] == 5
    assert p["suggestOptions"]["pathPrefix"] == "content/"


def test_build_source_root():
    assert remote.build_source_root("refs/tags/v1") == [
        [None, "chromium/src", None, None, "chromium"],
        None,
        "refs/tags/v1",
        "refs/tags/v1",
    ]
