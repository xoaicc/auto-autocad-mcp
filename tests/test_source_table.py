"""The ``ACAD_TABLE`` reader: the dump expression, its parser and the seam.

The dump itself needs a live seat, so the AutoLISP is exercised as a string --
one call, the rows written to a file, a short status -- and ``rows_from_table``
is run against the fake backend, whose ``system_run_lisp`` hook writes the TSV
the LISP would write. ``parse_table_tsv`` is imported from ``source_list``
because that is where the pure row-builders live; the reader here is what feeds
it.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest

from fakes import FakeBackend
from auto_autocad.profile import PROFILE_FILENAME, load_profile
from auto_autocad.source_list import parse_table_tsv, read_source_list
from auto_autocad.source_table import rows_from_table, table_expression


def run(coro):
    return asyncio.run(coro)


#: The file the dump expression writes to: ``(open "<path>" "w")``.
_DUMP = re.compile(r'\(open "((?:[^"\\]|\\.)*)" "w"\)')


def _unescape(text: str) -> str:
    """Undo :func:`auto_autocad.source_table._lisp_string`'s escaping."""
    out: list[str] = []
    index = 0
    while index < len(text):
        if text[index] == "\\" and index + 1 < len(text):
            out.append(text[index + 1])
            index += 2
        else:
            out.append(text[index])
            index += 1
    return "".join(out)


def dump_path(expression: str) -> str:
    """The file the dump expression writes to (also checks its escaping)."""
    match = _DUMP.search(expression)
    assert match, expression
    return _unescape(match.group(1))


#: Two columns of a table dumped as TSV: a heading row, then the body, a row
#: with no title cell, a numbered sub-section header, and a blank row.
DUMP = (
    "DRAWING NO.\tDRAWING TITLE\tBUILDING\tSHEET\tREV\tSCALE\n"
    "K8.CT1.EL4-24-001\tLIGHTING SYSTEM UNIT PLAN\t\t\t\t1/50\n"
    "K8.CT1.EL4-24-002\t\t\t\t\t1/100\n"
    "01 LIGHTING SYSTEM\tHỆ THỐNG CHIẾU SÁNG\t\t\t\t\n"
    "K8.CT1.EL4-30-001\tDRAWING LIST FOR ELECTRICITY-1\t\t\t\t\n"
    "\t\t\t\t\t\n"
)

#: The dump's column indexes (code, title, scale).
COLUMNS = {"code": 0, "title": 1, "scale": 5}


# ---------------------------------------------------------------------------
# table_expression: the one AutoLISP call
# ---------------------------------------------------------------------------


def test_the_expression_dumps_the_table_cell_by_cell():
    expression = table_expression(path="t.tsv")
    assert "ACAD_TABLE" in expression
    assert "vla-GetTextString" in expression
    assert dump_path(expression) == "t.tsv"


def test_the_rows_go_through_a_file_not_the_return_value():
    """``system_run_lisp`` reads its answer out of ``USERS1``, which truncates."""
    expression = table_expression(path="t.tsv")
    assert "write-line" in expression and "(close _k8f)" in expression
    assert "USERS1" not in expression


def test_the_dump_path_is_escaped_for_lisp():
    expression = table_expression(path=r"C:\tmp\a b.tsv")
    assert r'"C:\\tmp\\a b.tsv"' in expression
    assert dump_path(expression) == r"C:\tmp\a b.tsv"


def test_a_layer_filter_is_added_only_when_a_layer_is_named():
    assert "(cons 8" not in table_expression(path="t.tsv")
    assert '(cons 8 "e-text")' in table_expression(path="t.tsv", layer="e-text")


def test_the_index_picks_which_table_and_the_layout_where_it_sits():
    expression = table_expression(path="t.tsv", index=2, layout="LIST")
    assert "(ssname _k8ss 2)" in expression
    assert '(cons 410 "LIST")' in expression
    assert '(cons 410 "Model")' in table_expression(path="t.tsv")


# ---------------------------------------------------------------------------
# parse_table_tsv: the dump rebuilt into rows
# ---------------------------------------------------------------------------


def test_the_table_is_read_from_the_first_code_row_down():
    rows, _ = parse_table_tsv(DUMP, columns=COLUMNS)
    assert [row["code"] for row in rows] == [
        "K8.CT1.EL4-24-001",
        "K8.CT1.EL4-24-002",
        "K8.CT1.EL4-30-001",
    ]
    assert rows[0]["title"] == "LIGHTING SYSTEM UNIT PLAN"
    assert rows[0]["scale"] == "1/50"


def test_an_empty_cell_reads_as_an_empty_title():
    rows, _ = parse_table_tsv(DUMP, columns=COLUMNS)
    assert rows[1]["title"] == ""


def test_a_row_below_the_body_that_is_not_a_code_is_an_issue():
    _, issues = parse_table_tsv(DUMP, columns=COLUMNS)
    assert [issue["type"] for issue in issues] == ["section_row"]


def test_a_blank_row_is_passed_over_in_silence():
    _, issues = parse_table_tsv(DUMP, columns=COLUMNS)
    assert all(issue["type"] != "unlabelled_row" for issue in issues)


def test_a_dump_with_no_code_anywhere_is_reported_as_no_rows():
    rows, issues = parse_table_tsv("DRAWING NO.\tDRAWING TITLE\n", columns=COLUMNS)
    assert rows == []
    assert [issue["type"] for issue in issues] == ["no_rows"]


# ---------------------------------------------------------------------------
# rows_from_table: the seat read, mocked
# ---------------------------------------------------------------------------


def _writing_backend(text: str) -> tuple[FakeBackend, list]:
    """A fake seat whose ``system_run_lisp`` writes `text` where the LISP would."""
    calls: list[str] = []

    def run_lisp(expression):
        calls.append(expression)
        Path(dump_path(expression)).write_text(text, encoding="utf-8")
        return {"ok": True, "expression": expression, "result": "OK 6x6"}

    return FakeBackend(documents=[], run_lisp=run_lisp), calls


def test_rows_from_table_opens_the_source_then_dumps_and_parses_it():
    backend, calls = _writing_backend(DUMP)
    result = run(rows_from_table(backend, path="base.dwg", columns=COLUMNS))

    assert backend.opened == ["base.dwg"]  # the source was brought into the seat
    assert len(calls) == 1  # one LISP call, not one per row
    assert result["ok"] is True and result["route"] == "lisp"
    assert [row["code"] for row in result["rows"]] == [
        "K8.CT1.EL4-24-001",
        "K8.CT1.EL4-24-002",
        "K8.CT1.EL4-30-001",
    ]
    assert [issue["type"] for issue in result["issues"]] == ["section_row"]


def test_rows_from_table_activates_a_drawing_the_seat_already_holds():
    backend, _ = _writing_backend(DUMP)
    backend.documents = [{"path": "base.dwg"}]

    run(rows_from_table(backend, path="base.dwg", columns=COLUMNS))

    assert backend.opened == [] and backend.activated == ["base.dwg"]


def test_rows_from_table_reports_a_refusal_from_the_seat():
    backend = FakeBackend(run_lisp=lambda expression: {"ok": False, "error": "no live AutoCAD"})
    result = run(rows_from_table(backend, path="base.dwg", columns=COLUMNS))

    assert result["ok"] is False
    assert result["issues"][0]["type"] == "table_unreadable"
    assert "AutoCAD" in result["issues"][0]["hint"]


def test_a_status_that_is_not_ok_is_a_refusal():
    backend = FakeBackend(
        run_lisp=lambda expression: {"ok": True, "result": "ERR no ACAD_TABLE at index 0"}
    )
    result = run(rows_from_table(backend, path="base.dwg", columns=COLUMNS))

    assert result["ok"] is False
    assert result["issues"][0]["hint"].startswith("ERR no ACAD_TABLE")


# ---------------------------------------------------------------------------
# read_source_list: the dispatcher picks the reader
# ---------------------------------------------------------------------------


def _table_profile(tmp_path: Path) -> str:
    path = tmp_path / PROFILE_FILENAME
    path.write_text(
        json.dumps({"source": {"kind": "acad_table", "acad_table": {"columns": COLUMNS}}}),
        encoding="utf-8",
    )
    return str(path)


def test_the_source_kind_defaults_to_the_text_grid():
    assert load_profile().value("source.kind") == "text_grid"


def test_read_source_list_dispatches_to_the_table_reader(tmp_path):
    prof = load_profile(_table_profile(tmp_path))
    backend, _ = _writing_backend(DUMP)

    result = run(read_source_list("base.dwg", backend=backend, profile=prof))

    assert result["ok"] is True
    assert result["kind"] == "acad_table" and result["route"] == "lisp"
    assert [entry["code"] for entry in result["entries"]] == [
        "PRJ-SD-EP-24.001.01",
        "PRJ-SD-EP-24.002.01",
        "PRJ-SD-EP-30.001.01",
    ]


def test_an_acad_table_run_without_a_backend_is_refused(tmp_path):
    prof = load_profile(_table_profile(tmp_path))
    with pytest.raises(ValueError, match="live seat"):
        run(read_source_list("base.dwg", profile=prof))


def test_an_unknown_kind_is_refused():
    with pytest.raises(ValueError, match="source kind"):
        run(read_source_list("base.dwg", kind="csv"))
