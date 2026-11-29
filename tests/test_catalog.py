"""The drawing index: normalization, the prefix check, and the row shape."""

from __future__ import annotations

from auto_autocad.catalog import (
    COLUMNS,
    HEADINGS,
    PREFIX,
    DrawingEntry,
    as_dicts,
    from_dicts,
    headings,
    normalize_code,
    to_rows,
)


def test_prefix_is_the_project_code():
    assert PREFIX == "PRJ-SD-EP"


def test_normalize_code_upper_cases_and_collapses_space():
    assert normalize_code("  k8ct1-sd-ep-02-19.01 ") == "K8CT1-SD-EP-02-19.01"
    assert normalize_code("a   b") == "A B"


def test_normalize_code_of_empty_is_empty():
    assert normalize_code(None) == ""
    assert normalize_code("   ") == ""
    assert normalize_code(0) == ""


def test_entry_defaults_are_revision_a_and_scale_1_1():
    entry = DrawingEntry(code="K8CT1-SD-EP-01.01", title="T")
    assert entry.revision == "A"
    assert entry.scale == "1:1"
    assert entry.building == ""
    assert entry.sheet == ""


def test_from_dicts_keeps_good_rows_and_reports_bad_ones():
    entries, issues = from_dicts(
        [
            {"code": "PRJ-SD-EP-01.01", "title": "Lighting", "building": "CT1"},
            "not an object",
            {"title": "no code at all"},
            {"code": "PRJ-SD-EP-01.02"},
        ]
    )
    assert [entry.code for entry in entries] == ["PRJ-SD-EP-01.01", "PRJ-SD-EP-01.02"]
    assert issues == [
        {"row": 1, "error": "not an object"},
        {"row": 2, "error": "missing code"},
    ]


def test_a_row_missing_the_prefix_is_kept_and_flagged():
    entries, issues = from_dicts([{"code": "EP-01.01", "title": "Other discipline"}])
    assert [entry.code for entry in entries] == ["EP-01.01"]
    assert issues == [
        {"row": 0, "code": "EP-01.01", "warning": f"code does not start with {PREFIX}"}
    ]


def test_blank_text_fields_become_empty_strings():
    (entry,), _ = from_dicts([{"code": "K8CT1-SD-EP-01.01", "title": None, "sheet": "  "}])
    assert entry.title == ""
    assert entry.sheet == ""


def test_a_supplied_revision_and_scale_win_over_the_defaults():
    (entry,), _ = from_dicts(
        [{"code": "K8CT1-SD-EP-01.01", "revision": "C", "scale": "1:50"}]
    )
    assert (entry.revision, entry.scale) == ("C", "1:50")


def test_from_dicts_of_nothing_is_no_entries_and_no_issues():
    assert from_dicts(None) == ([], [])
    assert from_dicts([]) == ([], [])


def test_to_rows_follows_the_column_order():
    entries, _ = from_dicts(
        [
            {
                "code": "K8CT1-SD-EP-01.01",
                "title": "Lighting",
                "building": "CT1",
                "sheet": "1/17",
                "revision": "B",
                "scale": "1:100",
            }
        ]
    )
    assert to_rows(entries) == [["K8CT1-SD-EP-01.01", "Lighting", "CT1", "1/17", "B", "1:100"]]


def test_headings_follow_the_column_order():
    assert headings() == [HEADINGS[column] for column in COLUMNS]
    assert headings()[0] == "DRAWING NO"
    assert len(headings()) == len(COLUMNS)


def test_as_dicts_round_trips_a_row():
    entries, _ = from_dicts([{"code": "K8CT1-SD-EP-01.01", "title": "Lighting"}])
    assert as_dicts(entries) == [
        {
            "code": "K8CT1-SD-EP-01.01",
            "title": "Lighting",
            "building": "",
            "sheet": "",
            "revision": "A",
            "scale": "1:1",
        }
    ]
