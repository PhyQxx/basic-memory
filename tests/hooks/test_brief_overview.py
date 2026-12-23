"""Tests for the session brief's project-overview section (exported notes)."""

from typing import Any

from basic_memory.hooks.brief import (
    OVERVIEW_PROGRESS_CHARS,
    OVERVIEW_SUMMARY_CHARS,
    _overview_lines,
    _strip_frontmatter,
    overview_note_paths,
)


def _row(
    file_path: str, content: str, updated_at: str = "2026-12-22T08:00:00+00:00"
) -> dict[str, Any]:
    return {
        "title": file_path.rsplit("/", 1)[-1].removesuffix(".md"),
        "permalink": file_path.removesuffix(".md"),
        "file_path": file_path,
        "external_id": "e-1",
        "content": content,
        "updated_at": updated_at,
    }


def test_overview_note_paths_joins_the_two_exports_in_display_order() -> None:
    assert overview_note_paths("项目/basic-memory") == [
        "项目/basic-memory/项目摘要.md",
        "项目/basic-memory/最新进展.md",
    ]
    # A mapping value written with stray slashes still resolves to the same paths.
    assert overview_note_paths("/项目/basic-memory/") == overview_note_paths("项目/basic-memory")


def test_strip_frontmatter_drops_the_provenance_block() -> None:
    exported = (
        "---\nsource: vault/项目/basic-memory\nexported_at: 2026-12-22\n---\n\n正文第一行。\n"
    )
    assert _strip_frontmatter(exported) == "正文第一行。\n"
    assert _strip_frontmatter("直接正文。") == "直接正文。"
    # An unterminated frontmatter opening is body text, not frontmatter.
    assert _strip_frontmatter("---\n没有收尾") == "---\n没有收尾"


def test_overview_lines_clip_summary_and_progress_to_their_caps() -> None:
    summary = "概" * 400
    progress = "展" * 600
    lines = _overview_lines(
        {
            "results": [
                _row("项目/basic-memory/项目摘要.md", summary),
                _row("项目/basic-memory/最新进展.md", progress),
            ]
        }
    )

    assert lines[0] == ""
    assert lines[1] == "## Project overview — exported 2026-12-22"
    summary_line, progress_line = lines[2], lines[3]
    assert len(summary_line) <= OVERVIEW_SUMMARY_CHARS
    assert summary_line.endswith("…")
    assert len(progress_line) <= OVERVIEW_PROGRESS_CHARS
    assert progress_line.startswith("展")


def test_overview_lines_skip_stray_notes_and_empty_bodies() -> None:
    lines = _overview_lines(
        {
            "results": [
                _row("项目/basic-memory/交接.md", "不属于导出的笔记"),
                _row("项目/basic-memory/项目摘要.md", "---\nsource: x\n---\n\n"),
                _row("项目/basic-memory/最新进展.md", "真实进展。"),
            ]
        }
    )

    assert lines == ["", "## Project overview — exported 2026-12-22", "真实进展。"]


def test_overview_lines_render_nothing_without_export() -> None:
    assert _overview_lines(None) == []
    assert _overview_lines({"results": []}) == []
    # A body that reduces to nothing still counts as no export.
    assert _overview_lines({"results": [_row("项目/basic-memory/项目摘要.md", "")]}) == []


def test_overview_lines_render_without_a_date_when_updated_at_is_malformed() -> None:
    lines = _overview_lines(
        {"results": [_row("项目/basic-memory/项目摘要.md", "概览。", updated_at="not-a-date")]}
    )

    assert lines == ["", "## Project overview", "概览。"]
