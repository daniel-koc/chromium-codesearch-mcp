"""Unit tests for the MCP tool logic (query composition, guardrails, clamps)."""

from chromium_codesearch_mcp import main, remote


def _capture_search(monkeypatch):
    captured = {}

    def fake(query, **kw):
        captured["query"] = query
        captured["limit"] = kw.get("limit")
        captured["path"] = kw.get("path_prefix")
        return []

    monkeypatch.setattr(remote, "search_all", fake)
    return captured


def test_search_excludes_out_by_default(monkeypatch):
    cap = _capture_search(monkeypatch)
    main.search_chromium_code("RenderFrame")
    assert "-file:out/" in cap["query"]
    assert "third_party" not in cap["query"]  # regression: blink must not be hidden


def test_search_skips_exclude_when_targeting_out(monkeypatch):
    cap = _capture_search(monkeypatch)
    main.search_chromium_code("foo", path="out/gen")
    assert "-file:out/" not in cap["query"]  # would otherwise contradict and return nothing


def test_search_composes_lang_and_case(monkeypatch):
    cap = _capture_search(monkeypatch)
    main.search_chromium_code("Foo", language="c++", case_sensitive=True)
    assert "lang:c++" in cap["query"]
    assert "case:yes" in cap["query"]


def test_search_clamps_limit(monkeypatch):
    cap = _capture_search(monkeypatch)
    main.search_chromium_code("x", limit=9999)
    assert cap["limit"] == main.MAX_SEARCH_LIMIT


def test_symbol_excludes_out_and_adds_language(monkeypatch):
    cap = _capture_search(monkeypatch)
    main.find_chromium_symbol("WebContents", kind="class", language="c++")
    assert cap["query"].startswith("class:WebContents")
    assert "lang:c++" in cap["query"]
    assert "-file:out/" in cap["query"]


def test_symbol_unknown_kind():
    assert "Unknown kind" in main.find_chromium_symbol("X", kind="bogus")


def _fake_file(monkeypatch, n):
    monkeypatch.setattr(
        remote, "fetch_file", lambda path, ref="refs/heads/main", **kw: [f"l{i}" for i in range(n)]
    )


def test_get_file_range_header_shows_file_total(monkeypatch):
    _fake_file(monkeypatch, 352)
    out = main.get_chromium_file("base/check.h", 1, 8)
    assert "lines 1-8 of 352" in out  # regression: not "of 8"


def test_get_file_large_no_range_returns_head(monkeypatch):
    _fake_file(monkeypatch, 1000)
    out = main.get_chromium_file("x.cc")
    assert "is 1000 lines" in out
    assert "of 1000" in out
    assert "l900" not in out  # only the head is returned


def test_get_file_open_ended_is_capped(monkeypatch):
    _fake_file(monkeypatch, 1000)
    out = main.get_chromium_file("x.cc", start_line=1)  # start, but no end_line
    assert "more line(s)" in out
    assert "of 1000" in out


def test_get_file_directory(monkeypatch):
    def fake(path, ref="refs/heads/main", **kw):
        raise remote.PathIsDirectory(path, [["a/foo", "hash", None, None, 1]])

    monkeypatch.setattr(remote, "fetch_file", fake)
    assert "is a directory" in main.get_chromium_file("a")
