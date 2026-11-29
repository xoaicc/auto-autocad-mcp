"""Sheet discovery: what counts as a sheet, and the order it comes back in."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from fakes import FakeBackend, page_setup
from auto_autocad.discover import _is_empty, _matches, discover_sheets


def run(coro):
    return asyncio.run(coro)


def touch(path: Path, data: bytes = b"") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def sheet_tree(tmp_path: Path):
    """Two shopdrawings at the top and one inside a sub-folder."""
    return (
        touch(tmp_path / "a.dwg"),
        touch(tmp_path / "b.dwg"),
        touch(tmp_path / "sub" / "xref.dwg"),
    )


def backend_for(tmp_path: Path) -> FakeBackend:
    a, b, sub = sheet_tree(tmp_path)
    return FakeBackend(
        setups_by_drawing={
            str(a).lower(): [
                page_setup("Layout1"),
                page_setup("Layout2", size_mm=[0.0, 0.0]),
            ],
            str(b).lower(): [page_setup("K8CT1-SD-EP-01.01")],
            str(sub).lower(): [page_setup("Layout1")],
        }
    )


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def test_a_spare_layout_with_no_paper_is_empty():
    assert _is_empty({"size_mm": [0.0, 0.0]}) is True
    assert _is_empty({"size_mm": [0.4, 297.0]}) is True
    assert _is_empty({"size_mm": [420.0, 297.0]}) is False


def test_a_row_with_no_usable_paper_size_is_empty():
    for row in ({}, {"size_mm": None}, {"size_mm": []}, {"size_mm": ["a", "b"]}, {"size_mm": [420.0]}):
        assert _is_empty(row) is True, row


def test_a_glob_matches_a_relative_path_case_insensitively():
    assert _matches("01. Shopdrawing/A.DWG", ["01. shopdrawing/*.dwg"]) is True
    assert _matches("01. Shopdrawing/A.DWG", ["frames/*.dwg"]) is False
    assert _matches("anything", None) is False
    assert _matches("a.dwg", ["B.dwg", "a.dwg"]) is True


# ---------------------------------------------------------------------------
# discover_sheets
# ---------------------------------------------------------------------------


def test_a_root_that_is_not_a_folder_is_reported(tmp_path):
    result = run(discover_sheets(FakeBackend(), root=str(tmp_path / "gone")))
    assert result["ok"] is False
    assert result["sheets"] == []
    assert "not a directory" in result["error"]


def test_a_traversal_root_is_refused(tmp_path):
    with pytest.raises(ToolError):
        run(discover_sheets(FakeBackend(), root=str(tmp_path / "a" / ".." / "b")))


def test_every_paper_space_layout_becomes_a_sheet(tmp_path):
    result = run(discover_sheets(backend_for(tmp_path), root=str(tmp_path)))

    assert result["ok"] is True
    assert result["count"] == 3
    assert result["drawings_scanned"] == 3
    assert [Path(row["dwg"]).name for row in result["sheets"]] == ["a.dwg", "b.dwg", "xref.dwg"]
    assert [row["layout"] for row in result["sheets"]] == [
        "Layout1",
        "K8CT1-SD-EP-01.01",
        "Layout1",
    ]


def test_a_sheet_carries_the_paper_it_would_plot_on(tmp_path):
    result = run(discover_sheets(backend_for(tmp_path), root=str(tmp_path)))
    first = result["sheets"][0]
    assert first["size_mm"] == [420.0, 297.0]
    assert first["device"] == "DWG To PDF.pc3"
    assert first["plot_style"] == "K8CT1.ctb"
    assert first["empty"] is False


def test_an_empty_layout_is_skipped_and_named(tmp_path):
    result = run(discover_sheets(backend_for(tmp_path), root=str(tmp_path)))
    skipped = [row for row in result["skipped"] if row.get("reason") == "empty paper"]
    assert [row["layout"] for row in skipped] == ["Layout2"]


def test_an_empty_layout_can_be_asked_for(tmp_path):
    result = run(discover_sheets(backend_for(tmp_path), root=str(tmp_path), exclude_empty=False))
    assert result["count"] == 4
    assert [row["empty"] for row in result["sheets"]].count(True) == 1


def test_a_layout_that_is_not_named_is_not_a_sheet(tmp_path):
    a = touch(tmp_path / "a.dwg")
    backend = FakeBackend(
        setups_by_drawing={str(a).lower(): [page_setup(""), {"layout": None}]}
    )
    result = run(discover_sheets(backend, root=str(tmp_path)))
    assert result["sheets"] == []
    assert result["count"] == 0


def test_an_excluded_drawing_is_named_not_silently_dropped(tmp_path):
    result = run(
        discover_sheets(backend_for(tmp_path), root=str(tmp_path), exclude=["sub/*"])
    )
    assert result["count"] == 2
    assert [row["dwg"] for row in result["skipped"] if row["reason"] == "excluded"] == [
        "sub/xref.dwg"
    ]


def test_an_include_limits_the_scan(tmp_path):
    backend = backend_for(tmp_path)
    result = run(
        discover_sheets(backend, root=str(tmp_path), include=["a.dwg", "b.dwg"])
    )
    assert result["count"] == 2
    assert sorted(Path(path).name for path in backend.opened) == ["a.dwg", "b.dwg"]


def test_the_order_is_stable_between_two_calls(tmp_path):
    backend = backend_for(tmp_path)
    first = run(discover_sheets(backend, root=str(tmp_path)))
    second = run(discover_sheets(backend, root=str(tmp_path)))
    assert first["sheets"] == second["sheets"]


def test_a_drawing_already_open_is_activated_not_opened_again(tmp_path):
    a, _, _ = sheet_tree(tmp_path)
    backend = backend_for(tmp_path)
    backend.documents = [{"name": "a.dwg", "path": str(a)}]
    run(discover_sheets(backend, root=str(tmp_path)))
    assert backend.activated == [str(a)]
    assert str(a) not in backend.opened


def test_a_drawing_that_will_not_open_is_reported_and_the_rest_still_scanned(tmp_path):
    backend = backend_for(tmp_path)
    original = backend.drawing_open

    async def flaky(path, **kwargs):
        if Path(path).name == "b.dwg":
            raise RuntimeError("drawing is locked")
        return await original(path, **kwargs)

    backend.drawing_open = flaky
    result = run(discover_sheets(backend, root=str(tmp_path)))

    assert result["count"] == 2
    assert result["issues"] == [{"dwg": "b.dwg", "error": "drawing is locked"}]


def test_max_drawings_stops_the_walk(tmp_path):
    result = run(discover_sheets(backend_for(tmp_path), root=str(tmp_path), max_drawings=1))
    assert result["drawings_scanned"] == 1
    assert sorted(row["reason"] for row in result["skipped"]) == [
        "beyond max_drawings=1",
        "beyond max_drawings=1",
        "empty paper",
    ]


def test_the_result_names_the_root_it_scanned(tmp_path):
    result = run(discover_sheets(backend_for(tmp_path), root=str(tmp_path)))
    assert result["root"] == str(tmp_path)
