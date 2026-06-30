"""Data model shared by the remote (Grimoire) and local (ripgrep) backends."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class MatchRange:
    """Column range of a match within a line. `end` is exclusive."""

    start: int
    end: int


@dataclass
class SnippetLine:
    line_text: str
    line_number: int
    ranges: list[MatchRange] = field(default_factory=list)  # non-empty => match line

    @property
    def is_match(self) -> bool:
        return bool(self.ranges)


@dataclass
class Snippet:
    lines: list[SnippetLine] = field(default_factory=list)


@dataclass
class FileResult:
    path: str
    snippets: list[Snippet] = field(default_factory=list)


@dataclass
class SearchResult:
    files: list[FileResult] = field(default_factory=list)
    estimated_result_count: str = "0"
    next_page_token: str = ""


@dataclass
class DirEntry:
    """One child of a directory listing. `type_code`: 1=file, 3=dir, 5=submodule, 6=symlink."""

    path: str
    type_code: int
    hash: str = ""

    @property
    def name(self) -> str:
        return self.path.rstrip("/").rsplit("/", 1)[-1]

    @property
    def kind(self) -> str:
        return {1: "file", 3: "dir", 5: "submodule", 6: "symlink"}.get(self.type_code, "other")
