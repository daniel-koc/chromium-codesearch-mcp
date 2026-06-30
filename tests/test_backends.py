"""Unit tests for the owners, issues, and gerrit backends (HTTP layer monkeypatched)."""

import json

from chromium_codesearch_mcp import gerrit, issues, owners

# --- owners.find_owners ----------------------------------------------------


def test_find_owners_walks_up_and_stops_at_noparent(monkeypatch):
    files = {
        "a/b/OWNERS": ["bob@x.com"],
        "a/OWNERS": ["alice@x.com", "set noparent"],
        "OWNERS": ["root@x.com"],
    }

    def fake_fetch(path, ref="refs/heads/main", **kw):
        if path in files:
            return files[path]
        raise RuntimeError("not found")

    monkeypatch.setattr(owners.remote, "fetch_file", fake_fetch)
    res = owners.find_owners("a/b/foo.cc")
    # stops at a/OWNERS (bare `set noparent`); never reaches root OWNERS
    assert [p for p, _ in res] == ["a/b/OWNERS", "a/OWNERS"]


def test_find_owners_directory_path(monkeypatch):
    def fake_fetch(path, ref="refs/heads/main", **kw):
        if path == "a/OWNERS":
            return ["x@y.com"]
        raise RuntimeError("not found")

    monkeypatch.setattr(owners.remote, "fetch_file", fake_fetch)
    res = owners.find_owners("a/b")  # no extension -> treated as a directory
    assert ("a/OWNERS", ["x@y.com"]) in res


# --- issues ----------------------------------------------------------------


def test_deep_get():
    data = [["x", [None, "y"]]]
    assert issues._deep_get(data, (0, 0)) == "x"
    assert issues._deep_get(data, (0, 1, 1)) == "y"
    assert issues._deep_get(data, (5,)) is None
    assert issues._deep_get("not a list", (0,)) is None


class _FakeResp:
    def __init__(self, data: bytes):
        self._data = data

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_get_issue_parses_title_and_reporter(monkeypatch):
    state = [None, None, None, None, None, "My Title", [None, "rep@x.com"]]
    node22 = [None, None, state]  # [2] -> state
    inner = [None] * 22 + [node22]  # inner[22] -> node22
    payload = ")]}'\n" + json.dumps([["b.IssueFetchResponse", inner]])
    monkeypatch.setattr(
        issues.urllib.request, "urlopen", lambda req, timeout=None: _FakeResp(payload.encode())
    )
    out = issues.get_issue("123")
    assert out["title"] == "My Title"
    assert out["reporter"] == "rep@x.com"
    assert out["url"] == "https://issues.chromium.org/issues/123"


def test_get_issue_degrades_on_bad_shape(monkeypatch):
    payload = ")]}'\n" + json.dumps([1, 2, 3])
    monkeypatch.setattr(
        issues.urllib.request, "urlopen", lambda req, timeout=None: _FakeResp(payload.encode())
    )
    out = issues.get_issue("9")
    assert out["url"].endswith("/9")
    assert out.get("title") is None


# --- gerrit ----------------------------------------------------------------


def test_cl_quoting():
    assert gerrit._cl(123) == "123"
    assert gerrit._cl("a/b") == "a%2Fb"


def test_search_commits_composes_query(monkeypatch):
    captured = {}

    def fake_search(query, limit=10, extra_opts=()):
        captured["query"] = query
        captured["limit"] = limit
        return []

    monkeypatch.setattr(gerrit, "search_changes", fake_search)
    gerrit.search_commits(query='pass"word', author="a@b.com", since="2025-01-01", limit=5)
    q = captured["query"]
    assert "project:chromium/src" in q
    assert "status:merged" in q
    assert 'message:"password"' in q  # double-quote stripped
    assert "owner:a@b.com" in q
    assert "after:2025-01-01" in q
    assert captured["limit"] == 5
