"""Source drawing list: the code parser, the geometry rebuild and the minting.

The fixtures rebuild the measured geometry of the real table (see
``_lab/k8_list_dump.txt``): two side-by-side tables on layer ``e-text``, a
column-header row above the first code, a sub-section header and one row with a
title but no code. Nothing here touches AutoCAD or writes to the input tree.
"""

from __future__ import annotations

import asyncio

import pytest

from auto_autocad import catalog
from auto_autocad.source_list import (
    NEW_PREFIX,
    SOURCE_LAYER,
    cluster_rows,
    new_code,
    parse_source_code,
    read_source_list,
    to_entries,
)


def run(coro):
    return asyncio.run(coro)


def cell(x, y, text, layer=SOURCE_LAYER):
    """One table cell, in the shape :func:`cluster_rows` takes."""
    return {"x": x, "y": y, "text": text, "layer": layer}


# ---------------------------------------------------------------------------
# parse_source_code / new_code
# ---------------------------------------------------------------------------


def test_a_source_code_is_split_into_its_parts():
    assert parse_source_code("K8.CT1.EL4-24-006") == {
        "tower": "8",
        "el": "4",
        "group": "24",
        "seq": "006",
    }


def test_the_tower_and_plan_digits_are_read_off():
    parsed = parse_source_code("K9.CT1.EL3-32-009")
    assert parsed is not None and (parsed["tower"], parsed["el"]) == ("9", "3")


@pytest.mark.parametrize("raw", ["", "   ", None, "01 LIGHTING SYSTEM", "RF-1 FAÇADE", "K8.CT1"])
def test_anything_that_is_not_a_code_is_none(raw):
    assert parse_source_code(raw) is None


def test_the_new_code_carries_the_prefix_group_sequence_and_sheet():
    assert new_code(parse_source_code("K8.CT1.EL4-24-006")) == "PRJ-SD-EP-24.006.01"


def test_the_sheet_number_is_the_last_field():
    assert new_code(parse_source_code("K8.CT1.EL4-24-006"), sheet=2) == "PRJ-SD-EP-24.006.02"


def test_group_and_sequence_keep_their_width():
    assert new_code(parse_source_code("K8.CT1.EL4-30-001")) == "PRJ-SD-EP-30.001.01"


def test_the_new_prefix_is_the_catalog_prefix():
    assert NEW_PREFIX == catalog.PREFIX


# ---------------------------------------------------------------------------
# cluster_rows: the table is geometry, rebuilt row by row
# ---------------------------------------------------------------------------


FIXTURE = [
    # -- column header, above the first code: the table's title area --
    cell(5_954_428.7, 928_181.6, "DRAWING NO."),
    # -- left table --
    cell(5_953_480.9, 920_036.9, "K8.CT1.EL4-30-001"),
    cell(5_963_517.8, 920_036.9, "DRAWING LIST FOR ELECTRICITY-1 / DANH MỤC BẢN VẼ-1"),
    cell(6_032_909.2, 919_958.7, "NONE / KHÔNG"),
    cell(5_963_517.8, 913_791.2, "01 LIGHTING SYSTEM/ HỆ THỐNG CHIẾU SÁNG"),
    cell(5_953_480.9, 909_627.4, "K8.CT1.EL4-31-002"),
    cell(5_963_517.8, 909_627.4, "1F LIGHTING SYSTEM PLAN / MẶT BẰNG CHIẾU SÁNG TẦNG 1"),
    cell(6_051_969.3, 909_627.4, "1/150"),
    cell(5_963_517.8, 888_808.3, "RF-1 FAÇADE LIGHTING SYSTEM PLAN"),
    # -- right table, sharing the left rows' Y bands --
    cell(6_191_280.9, 920_036.9, "K8.CT1.EL4-24-001"),
    cell(6_201_317.8, 920_036.9, "LIGHTING SYSTEM UNIT PLAN"),
    cell(6_289_769.3, 920_036.9, "1/50"),
    cell(6_191_280.9, 917_955.0, "K8.CT1.EL4-24-002"),
    cell(6_201_317.8, 917_955.0, "LIGHTING SYSTEM UNIT PLAN 2"),
    cell(6_289_769.3, 917_876.8, "1/100"),
    # -- a title-block text on another layer, filtered out --
    cell(5_963_517.8, 920_036.9, "DANH MỤC BẢN VẼ-1", layer="e-text(번역)"),
]


def test_cluster_rows_rebuilds_a_row_per_code():
    rows, _ = cluster_rows(FIXTURE)
    assert {row["code"] for row in rows} == {
        "K8.CT1.EL4-30-001",
        "K8.CT1.EL4-31-002",
        "K8.CT1.EL4-24-001",
        "K8.CT1.EL4-24-002",
    }


def test_the_column_header_above_the_first_code_is_not_a_row():
    rows, issues = cluster_rows(FIXTURE)
    assert all("DRAWING NO." != row["code"] for row in rows)
    assert not any(issue.get("text") == "DRAWING NO." for issue in issues)


def test_a_section_header_and_an_unlabelled_row_are_issues_not_rows():
    _, issues = cluster_rows(FIXTURE)
    assert [issue["type"] for issue in issues] == ["section_row", "unlabelled_row"]


def test_the_title_is_taken_from_the_column_right_of_the_code():
    by_code = {row["code"]: row for row in cluster_rows(FIXTURE)[0]}
    assert by_code["K8.CT1.EL4-24-001"]["title"] == "LIGHTING SYSTEM UNIT PLAN"
    assert by_code["K8.CT1.EL4-30-001"]["title"].startswith("DRAWING LIST")


def test_the_scale_is_the_first_token_right_of_the_title():
    by_code = {row["code"]: row for row in cluster_rows(FIXTURE)[0]}
    assert by_code["K8.CT1.EL4-24-001"]["scale"] == "1/50"


def test_a_scale_cell_a_band_lower_is_still_the_row_s_scale():
    by_code = {row["code"]: row for row in cluster_rows(FIXTURE)[0]}
    assert by_code["K8.CT1.EL4-24-002"]["scale"] == "1/100"


def test_a_row_with_no_scale_token_has_no_scale():
    by_code = {row["code"]: row for row in cluster_rows(FIXTURE)[0]}
    assert by_code["K8.CT1.EL4-30-001"]["scale"] == ""


def test_texts_on_another_layer_are_ignored():
    rows, issues = cluster_rows(FIXTURE)
    assert all("DANH MỤC BẢN VẼ-1" != row["title"] for row in rows)
    assert all(issue.get("text") != "DANH MỤC BẢN VẼ-1" for issue in issues)


def test_no_code_at_all_yields_no_rows():
    rows, issues = cluster_rows([cell(1.0, 1.0, "hello"), cell(2.0, 5_000.0, "world")])
    assert rows == []
    assert {issue["type"] for issue in issues} == {"unlabelled_row"}
    assert len(issues) == 2


def test_a_half_band_of_scale_cells_only_is_neither_a_row_nor_an_issue():
    """A table's scale column can overhang into its neighbour's band.

    That half carries no code and no title, so it is not a row -- and so it is
    not reported as unlabelled either (the real table has one such band under
    ``32-009``).
    """
    rows, issues = cluster_rows(
        [
            cell(5_953_480.9, 859_661.6, "K8.CT1.EL4-32-009"),
            cell(5_963_517.8, 859_661.6, "21~23F SMALL POWER SYSTEM PLAN"),
            cell(6_289_769.3, 859_661.6, "1/150"),
            cell(6_298_102.5, 859_661.6, "1/300"),
        ]
    )
    assert [row["code"] for row in rows] == ["K8.CT1.EL4-32-009"]
    assert issues == []


# ---------------------------------------------------------------------------
# to_entries: order, the catalog sheets, and the source errors
# ---------------------------------------------------------------------------


ROWS = [
    {
        "side": "left",
        "band": 1,
        "y": 920_036.9,
        "code": "K8.CT1.EL4-30-001",
        "title": "DRAWING LIST FOR ELECTRICITY-1",
        "scale": "",
    },
    {
        "side": "left",
        "band": 4,
        "y": 909_627.4,
        "code": "K8.CT1.EL4-31-002",
        "title": "1F LIGHTING SYSTEM PLAN",
        "scale": "1/150",
    },
    {
        "side": "right",
        "band": 1,
        "y": 920_036.9,
        "code": "K8.CT1.EL4-24-001",
        "title": "LIGHTING SYSTEM UNIT PLAN",
        "scale": "1/50",
    },
    {
        "side": "right",
        "band": 5,
        "y": 888_808.3,
        "code": "K9.CT1.EL3-32-009",
        "title": "21~23F SMALL POWER SYSTEM PLAN",
        "scale": "1/150",
    },
]


def codes(records):
    return [record["code"] for record in records]


def test_order_list_reads_the_left_table_then_the_right_one():
    records, _ = to_entries(ROWS, order="list")
    assert codes(records) == [
        "PRJ-SD-EP-30.001.01",
        "PRJ-SD-EP-31.002.01",
        "PRJ-SD-EP-24.001.01",
        "PRJ-SD-EP-32.009.01",
    ]


def test_order_row_interleaves_the_two_tables_by_band():
    records, _ = to_entries(ROWS, order="row")
    assert codes(records) == [
        "PRJ-SD-EP-30.001.01",
        "PRJ-SD-EP-24.001.01",
        "PRJ-SD-EP-31.002.01",
        "PRJ-SD-EP-32.009.01",
    ]


def test_an_unknown_order_is_refused():
    with pytest.raises(ValueError):
        to_entries(ROWS, order="diagonal")


def test_the_catalog_sheets_can_be_left_out():
    records, _ = to_entries(ROWS, include_catalog=False, drop_groups=["30"])
    assert all(not code.startswith("PRJ-SD-EP-30.") for code in codes(records))
    assert len(records) == 3


def test_a_tower_and_plan_mismatch_is_reported_not_fixed():
    records, issues = to_entries(ROWS, expect_tower="8", expect_el="4")
    assert "PRJ-SD-EP-32.009.01" in codes(records)
    kinds = [issue["type"] for issue in issues]
    assert kinds.count("tower_mismatch") == 1
    assert kinds.count("el_mismatch") == 1


def test_a_record_keeps_the_title_and_the_scale_and_defaults_the_rest():
    records, _ = to_entries(ROWS, order="list")
    first = records[0]
    assert first["title"] == "DRAWING LIST FOR ELECTRICITY-1"
    assert (first["building"], first["sheet"], first["revision"]) == ("", "", "A")
    assert records[2]["scale"] == "1/50"


def test_a_gap_in_the_numbering_of_a_group_is_reported():
    rows = [
        {
            "side": "left",
            "band": 1,
            "y": 1.0,
            "code": "K8.CT1.EL4-31-010",
            "title": "a",
            "scale": "",
        },
        {
            "side": "left",
            "band": 2,
            "y": 2.0,
            "code": "K8.CT1.EL4-31-021",
            "title": "b",
            "scale": "",
        },
    ]
    _, issues = to_entries(rows)
    gaps = [issue for issue in issues if issue["type"] == "sequence_gap"]
    assert len(gaps) == 1
    assert (gaps[0]["group"], gaps[0]["after"], gaps[0]["before"]) == ("31", 10, 21)


# ---------------------------------------------------------------------------
# read_source_list: the DWG route, mocked
# ---------------------------------------------------------------------------


def _document(*cells):
    import ezdxf

    doc = ezdxf.new()
    msp = doc.modelspace()
    for item in cells:
        entity = msp.add_text(item["text"], dxfattribs={"layer": item["layer"]})
        entity.dxf.insert = (item["x"], item["y"])
    return doc


def test_read_source_list_goes_through_the_core_and_mints_the_codes(monkeypatch):
    document = _document(*FIXTURE)
    seen = []

    def fake_read(path, *, odafc, read):
        seen.append((str(path), odafc))
        return document, {"route": "accoreconsole", "seconds": 2.7}

    import backends.dwg_read as dwg_read

    monkeypatch.setattr(dwg_read, "read_dwg", fake_read)

    result = run(read_source_list("base.dwg"))

    assert seen and seen[0][0] == "base.dwg"
    assert result["ok"] is True
    assert result["route"] == "accoreconsole"
    assert result["seconds"] == pytest.approx(2.7)
    assert result["count"] == 4
    assert result["columns"] == catalog.headings()
    assert result["stats"] == {
        "tables": 2,
        "codes": 4,
        "section_rows": 1,
        "unlabelled": 1,
        "tower_mismatch": 0,
        "el_mismatch": 0,
        "sequence_gaps": 0,
    }
    assert result["written"] is None


def test_every_minted_code_carries_the_project_prefix(monkeypatch):
    def fake_read(path, *, odafc, read):
        return _document(*FIXTURE), {"route": "fake", "seconds": 0.0}

    import backends.dwg_read as dwg_read

    monkeypatch.setattr(dwg_read, "read_dwg", fake_read)

    result = run(read_source_list("base.dwg"))
    assert result["entries"]
    assert all(entry["code"].startswith(catalog.PREFIX) for entry in result["entries"])
