"""xref repair and plot preflight: the basename index and the statuses."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from fakes import FakeBackend, page_setup
from auto_autocad import xrefs
from auto_autocad.xrefs import (
    _basename,
    _index_by_basename,
    _validated_roots,
    find_plot_log,
    plot_field_unset,
    plot_log_tail,
    plot_preflight,
    xref_repair,
    xref_status,
)


def run(coro):
    return asyncio.run(coro)


def touch(path: Path, data: bytes = b"") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def sheet_tree(tmp_path: Path) -> Path:
    """A project tree: one sheet, sibling folders, and two same-named files."""
    sheet = touch(tmp_path / "01. Shopdrawing" / "sheet.dwg")
    touch(tmp_path / "frames" / "X-FRAME.dwg")
    touch(tmp_path / "frames" / "X-FRAME-DUP.dwg")
    touch(tmp_path / "v1" / "X-UNIT.dwg")
    touch(tmp_path / "v2" / "X-UNIT.dwg")
    return sheet


XREFS = lambda tmp_path: [  # noqa: E731 - one shape, used by several tests
    {"name": "X-FRAME", "path": str(tmp_path / "frames" / "X-FRAME.dwg")},
    {"name": "X-MISSING", "path": "..\\gone\\X-MISSING.dwg"},
    {"name": "X-UNIT", "path": "..\\gone\\X-UNIT.dwg"},
    {"name": "X-DUP", "path": "..\\gone\\X-FRAME-DUP.dwg"},
]


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------


def test_basename_takes_the_name_after_either_separator():
    assert _basename("..\\tower c,d\\XREF-TC+D-1 BED CA.dwg") == "XREF-TC+D-1 BED CA.dwg"
    assert _basename("refs/frames/X-FRAME.dwg") == "X-FRAME.dwg"
    assert _basename("X-FRAME.dwg") == "X-FRAME.dwg"
    assert _basename("") == ""


def test_autocads_none_string_counts_as_unset():
    for placeholder in ("", "   ", None, "None", "none", "<None>", "nil"):
        assert plot_field_unset(placeholder) is True, placeholder
    assert plot_field_unset("DWG To PDF.pc3") is False
    assert plot_field_unset("K8CT1.ctb") is False


def test_the_index_counts_a_file_once_however_many_roots_reach_it(tmp_path):
    """The drawing's folder sits inside its parent: the overlap must not read
    as two candidates and so as a false ambiguity."""
    sheet_tree(tmp_path)
    index, seen = _index_by_basename([tmp_path, tmp_path / "01. Shopdrawing"], max_files=100)
    assert seen == 5
    assert len(index["x-unit.dwg"]) == 2  # two genuinely different files
    assert len(index["x-frame.dwg"]) == 1


def test_the_index_ignores_files_that_are_not_drawings(tmp_path):
    touch(tmp_path / "notes.txt")
    touch(tmp_path / "A.dwg")
    index, seen = _index_by_basename([tmp_path], max_files=100)
    assert seen == 1
    assert list(index) == ["a.dwg"]


def test_the_index_skips_a_root_that_is_not_a_folder(tmp_path):
    index, seen = _index_by_basename([tmp_path / "gone"], max_files=100)
    assert (index, seen) == ({}, 0)


def test_the_index_stops_at_max_files(tmp_path):
    touch(tmp_path / "A.dwg")
    touch(tmp_path / "B.dwg")
    index, seen = _index_by_basename([tmp_path], max_files=1)
    assert seen == 2
    assert len(index) == 1


def test_validated_roots_skips_blanks(tmp_path):
    allowed, refused = _validated_roots(["", "   ", None, str(tmp_path)])
    assert allowed == [tmp_path]
    assert refused == []


def test_a_root_outside_allowed_paths_is_refused_not_fatal(tmp_path, monkeypatch):
    import config

    allowed_dir = tmp_path / "allowed"
    allowed_dir.mkdir()
    monkeypatch.setattr(config.settings, "allowed_paths", [allowed_dir.resolve()])

    allowed, refused = _validated_roots([str(allowed_dir), str(tmp_path / "outside")])
    assert allowed == [allowed_dir]
    assert len(refused) == 1 and refused[0]["root"] == str(tmp_path / "outside")


# ---------------------------------------------------------------------------
# xref_status / xref_repair
# ---------------------------------------------------------------------------


def test_xref_status_lists_what_the_backend_reports():
    backend = FakeBackend(xrefs=[{"name": "A", "path": "a.dwg"}])
    result = run(xref_status(backend))
    assert result["ok"] is True
    assert result["xrefs"] == [{"name": "A", "path": "a.dwg"}]


def test_repair_classifies_every_reference(tmp_path):
    sheet = sheet_tree(tmp_path)
    backend = FakeBackend(xrefs=XREFS(tmp_path), full_path=str(sheet))
    result = run(xref_repair(backend))

    assert {a["name"]: a["status"] for a in result["actions"]} == {
        "X-FRAME": "resolved",
        "X-MISSING": "not_found",
        "X-UNIT": "ambiguous",
        "X-DUP": "would_repair",
    }
    assert result["xrefs"] == 4
    assert result["repairable"] == 1
    assert result["scanned_files"] == 5


def test_a_dry_run_touches_nothing(tmp_path):
    sheet = sheet_tree(tmp_path)
    backend = FakeBackend(xrefs=XREFS(tmp_path), full_path=str(sheet))
    run(xref_repair(backend, dry_run=True))
    assert [call[1] for call in backend.manage] == ["list"]


def test_repair_points_the_reference_at_the_candidate_and_reloads(tmp_path):
    sheet = sheet_tree(tmp_path)
    backend = FakeBackend(xrefs=XREFS(tmp_path), full_path=str(sheet))
    result = run(xref_repair(backend, dry_run=False, reload=True))

    action = next(a for a in result["actions"] if a["name"] == "X-DUP")
    assert action["status"] == "repaired"
    assert action["new_path"] == str(tmp_path / "frames" / "X-FRAME-DUP.dwg")
    assert action["reload"] is True
    assert ("X-DUP", "path", {"new_path": action["new_path"]}) in backend.manage
    assert ("X-DUP", "reload", {}) in backend.manage


def test_a_resolved_reference_is_never_rewritten(tmp_path):
    sheet = sheet_tree(tmp_path)
    backend = FakeBackend(xrefs=XREFS(tmp_path), full_path=str(sheet))
    run(xref_repair(backend, dry_run=False))
    written = [name for name, action, _ in backend.manage if action == "path"]
    assert written == ["X-DUP"]


def test_an_ambiguous_name_is_never_picked(tmp_path):
    sheet = sheet_tree(tmp_path)
    backend = FakeBackend(xrefs=XREFS(tmp_path), full_path=str(sheet))
    run(xref_repair(backend, dry_run=False))
    assert [name for name, action, _ in backend.manage if action == "path"] == ["X-DUP"]


def test_a_failing_reload_is_reported_beside_the_write(tmp_path):
    sheet = sheet_tree(tmp_path)
    backend = FakeBackend(xrefs=XREFS(tmp_path), full_path=str(sheet))
    backend.xref_manage = failing_reload(backend)
    result = run(xref_repair(backend, dry_run=False))
    action = next(a for a in result["actions"] if a["name"] == "X-DUP")
    assert action["status"] == "repaired"
    assert "reload_error" in action


def failing_reload(backend):
    original = backend.xref_manage

    async def patched(name, action, **kwargs):
        if action == "reload":
            raise RuntimeError("no live seat for a reload")
        return await original(name, action, **kwargs)

    return patched


def test_repair_reports_the_roots_it_searched(tmp_path):
    sheet = sheet_tree(tmp_path)
    backend = FakeBackend(xrefs=XREFS(tmp_path), full_path=str(sheet))
    result = run(xref_repair(backend, search_roots=[str(tmp_path / "frames")]))
    assert result["search_roots"] == [
        str(tmp_path / "01. Shopdrawing"),
        str(tmp_path),
        str(tmp_path / "frames"),
    ]


def test_a_drawing_with_no_path_on_disk_still_reports_its_references(tmp_path):
    backend = FakeBackend(xrefs=[{"name": "X", "path": "..\\gone\\X.dwg"}], full_path="")
    result = run(xref_repair(backend))
    assert result["actions"][0]["status"] == "not_found"
    assert result["search_roots"] == []


def test_a_reference_with_no_recorded_path_is_sought_by_name(tmp_path):
    folder = tmp_path / "01. Shopdrawing"
    touch(folder / "XFRAME.dwg")
    sheet = touch(folder / "sheet.dwg")
    backend = FakeBackend(xrefs=[{"name": "XFRAME", "path": ""}], full_path=str(sheet))
    result = run(xref_repair(backend))
    assert result["actions"][0]["status"] == "would_repair"
    assert result["actions"][0]["new_path"] == str(folder / "XFRAME.dwg")


# ---------------------------------------------------------------------------
# the plot log
# ---------------------------------------------------------------------------


LOG = (
    "VR,DWF6\n"
    "HD,SHEET NAME,Final Status,Plot Style\n"
    "JS,Job 1\n"
    "SH,A-Layout1,Plotted with Warning(s),WARNING: Incompatible or missing plot style\n"
    "SH,B-Layout1,Normal,K8CT1.ctb\n"
    "JF,Job 1,Completed\n"
)


def test_the_log_is_looked_for_where_the_environment_names_it(tmp_path, monkeypatch):
    log = touch(tmp_path / "log.csv", LOG.encode("utf-8"))
    monkeypatch.setenv("AUTOCAD_PLOT_LOG", str(log))
    assert find_plot_log() == log


def test_a_named_log_that_is_not_there_is_none(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAD_PLOT_LOG", str(tmp_path / "gone.csv"))
    assert find_plot_log() is None


def test_the_log_is_searched_for_under_autocads_folders(tmp_path, monkeypatch):
    monkeypatch.delenv("AUTOCAD_PLOT_LOG", raising=False)
    touch(tmp_path / "Autodesk" / "Plot and Publish Log File.csv", LOG.encode("utf-8"))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert find_plot_log() == tmp_path / "Autodesk" / "Plot and Publish Log File.csv"


def test_no_log_at_all_is_reported_as_absent(tmp_path, monkeypatch):
    monkeypatch.delenv("AUTOCAD_PLOT_LOG", raising=False)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    result = plot_log_tail()
    assert result["found"] is False
    assert result["records"] == []
    assert "AUTOCAD_PLOT_LOG" in result["note"]


def test_the_log_tail_maps_the_headers_and_flags_warnings(tmp_path, monkeypatch):
    log = touch(tmp_path / "log.csv", LOG.encode("utf-8"))
    monkeypatch.setenv("AUTOCAD_PLOT_LOG", str(log))
    result = plot_log_tail()

    assert result["found"] is True
    assert result["warnings"] == 1
    assert [r["kind"] for r in result["records"]] == ["sheet", "sheet", "job"]
    first = result["records"][0]
    assert first["fields"]["SHEET NAME"] == "A-Layout1"
    assert first["status"] == "Plotted with Warning(s)"
    assert first["warning"] is True
    assert result["records"][1]["warning"] is False
    assert result["records"][2]["status"] == "Completed"


def test_the_log_tail_honours_its_limit(tmp_path, monkeypatch):
    log = touch(tmp_path / "log.csv", LOG.encode("utf-8"))
    monkeypatch.setenv("AUTOCAD_PLOT_LOG", str(log))
    assert [r["kind"] for r in plot_log_tail(limit=1)["records"]] == ["job"]


def test_a_log_with_no_records_is_still_found(tmp_path, monkeypatch):
    log = touch(tmp_path / "log.csv", b"VR,DWF6\n")
    monkeypatch.setenv("AUTOCAD_PLOT_LOG", str(log))
    result = plot_log_tail()
    assert result["found"] is True
    assert result["records"] == []


# ---------------------------------------------------------------------------
# plot preflight
# ---------------------------------------------------------------------------


@pytest.fixture
def _no_real_plot_log(monkeypatch):
    """The preflight embeds the log tail: keep the machine's own log out of it.

    Not autouse -- the plot-log tests above call ``find_plot_log`` itself and
    would be blinded by this patch.
    """
    monkeypatch.setattr(xrefs, "find_plot_log", lambda: None)


def test_preflight_flags_every_unset_field(_no_real_plot_log):
    backend = FakeBackend(
        setups=[page_setup("Layout1", plot_style="", device="", scale="", size_mm=[])]
    )
    result = run(plot_preflight(backend))
    assert result["issue_count"] == 4
    assert {issue["issue"] for issue in result["issues"]} == {
        "no plot style assigned",
        "no plot device assigned",
        "no plot scale",
        "no paper size",
    }


def test_a_ready_layout_has_no_issues(_no_real_plot_log):
    backend = FakeBackend(
        setups=[page_setup("Layout1")],
        styles=[{"name": "K8CT1.ctb", "installed": True}],
    )
    result = run(plot_preflight(backend))
    assert result["layouts_checked"] == 1
    assert result["issues"] == []


def test_a_style_outside_autocads_folders_is_flagged(_no_real_plot_log):
    backend = FakeBackend(
        setups=[page_setup("Layout1", plot_style="Missing.ctb")],
        styles=[{"name": "K8CT1.ctb", "installed": True}],
    )
    result = run(plot_preflight(backend))
    assert result["issues"][0]["issue"] == (
        "plot style 'Missing.ctb' is not in AutoCAD's plot style folders"
    )


def test_an_unreadable_catalogue_does_not_call_styles_missing(_no_real_plot_log):
    backend = FakeBackend(setups=[page_setup("Layout1", plot_style="K8CT1.ctb")])

    async def no_catalogue():
        raise RuntimeError("no plot style folders")

    backend.plot_style_list = no_catalogue
    result = run(plot_preflight(backend))
    assert result["issues"] == []
    assert result["plot_style_error"] == "no plot style folders"


def test_the_layout_filter_checks_only_the_named_tabs(_no_real_plot_log):
    backend = FakeBackend(
        setups=[page_setup("Layout1"), page_setup("Layout2", plot_style="")],
        styles=[{"name": "K8CT1.ctb", "installed": True}],
    )
    result = run(plot_preflight(backend, layouts=["layout2"]))
    assert result["layouts_checked"] == 1
    assert result["layouts"][0]["layout"] == "Layout2"


def test_preflight_carries_the_plot_log_state(_no_real_plot_log):
    backend = FakeBackend(setups=[])
    result = run(plot_preflight(backend))
    assert result["plot_log"]["found"] is False
