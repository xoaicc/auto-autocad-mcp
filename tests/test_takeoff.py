"""Layer takeoff: paging, filtering, unit conversion and the table shape."""

from __future__ import annotations

import asyncio

import pytest

from fakes import FakeBackend, entity
from auto_autocad.takeoff import LENGTH_UNITS, _unit_divisor, layer_takeoff, takeoff_table


def run(coro):
    return asyncio.run(coro)


SAMPLE = [
    entity(layer="E-LIGHT", kind="LINE", length=1000.0),
    entity(layer="E-LIGHT", kind="ARC", length=500.0),
    entity(layer="E-NOTE", kind="TEXT"),
    entity(layer="E-POWER", kind="LINE", length=2000.0),
]


def test_length_units_are_millimetre_factors():
    assert LENGTH_UNITS == {"mm": 1.0, "cm": 0.1, "m": 0.001}


def test_unit_divisor_goes_through_millimetres():
    assert _unit_divisor("mm", "m")[0] == pytest.approx(0.001)
    assert _unit_divisor("cm", "m")[0] == pytest.approx(0.01)
    assert _unit_divisor("m", "m")[0] == pytest.approx(1.0)
    assert _unit_divisor("meter", "mm")[0] == pytest.approx(1000.0)


def test_an_unknown_drawing_unit_is_assumed_millimetres_and_noted():
    divisor, note = _unit_divisor("furlong", "m")
    assert divisor == pytest.approx(0.001)
    assert note is not None and "furlong" in note


def test_a_known_drawing_unit_carries_no_note():
    assert _unit_divisor("mm", "m")[1] is None


def test_an_unknown_target_unit_is_refused():
    with pytest.raises(ValueError):
        _unit_divisor("mm", "inch")


def test_takeoff_counts_and_sums_each_layer():
    backend = FakeBackend(entities=SAMPLE, units="mm")
    result = run(layer_takeoff(backend, unit="m"))

    assert result["ok"] is True
    assert result["rows"] == [
        ["E-LIGHT", 2, 1.5],
        ["E-NOTE", 1, 0.0],
        ["E-POWER", 1, 2.0],
    ]
    assert result["total_count"] == 4
    assert result["total_length"] == pytest.approx(3.5)
    assert result["layer_count"] == 3


def test_a_layer_with_no_reported_length_still_gets_a_row():
    backend = FakeBackend(entities=[entity(layer="E-NOTE", kind="TEXT")])
    result = run(layer_takeoff(backend))
    assert result["rows"] == [["E-NOTE", 1, 0.0]]


def test_drawing_units_convert_the_summed_length():
    backend = FakeBackend(entities=[entity(layer="L", length=100.0)], units="cm")
    assert run(layer_takeoff(backend, unit="m"))["total_length"] == pytest.approx(1.0)


def test_drawing_units_and_target_units_cancel_out():
    backend = FakeBackend(entities=[entity(layer="L", length=2500.0)], units="mm")
    assert run(layer_takeoff(backend, unit="mm"))["total_length"] == pytest.approx(2500.0)


def test_an_unrecognised_drawing_unit_is_reported_not_refused():
    backend = FakeBackend(entities=[entity(layer="L", length=3.0)], units="parsec")
    result = run(layer_takeoff(backend, unit="m"))
    assert result["unit_note"] is not None
    assert result["total_length"] == pytest.approx(0.003)


def test_the_layer_filter_is_case_insensitive():
    backend = FakeBackend(entities=SAMPLE)
    result = run(layer_takeoff(backend, layers=["e-light"]))
    assert result["rows"] == [["E-LIGHT", 2, 1.5]]


def test_the_type_filter_is_case_insensitive():
    backend = FakeBackend(entities=SAMPLE)
    result = run(layer_takeoff(backend, types=["line"]))
    assert result["rows"] == [["E-LIGHT", 1, 1.0], ["E-POWER", 1, 2.0]]


def test_filters_combine():
    backend = FakeBackend(entities=SAMPLE)
    result = run(layer_takeoff(backend, layers=["E-LIGHT"], types=["ARC"]))
    assert result["rows"] == [["E-LIGHT", 1, 0.5]]


def test_the_model_space_is_paged_until_a_short_batch():
    backend = FakeBackend(entities=SAMPLE)
    result = run(layer_takeoff(backend, page=2))
    assert result["entities_scanned"] == 4
    assert [call[1] for call in backend.called("entity_list")] == [(2, 0), (2, 2), (2, 4)]


def test_max_entities_stops_the_scan_and_says_so():
    backend = FakeBackend(entities=SAMPLE)
    result = run(layer_takeoff(backend, page=2, max_entities=2))
    assert result["truncated"] is True
    assert result["entities_scanned"] == 2


def test_a_scan_that_fits_is_not_truncated():
    backend = FakeBackend(entities=SAMPLE)
    assert run(layer_takeoff(backend))["truncated"] is False


def test_an_entity_with_no_layer_counts_as_layer_zero():
    backend = FakeBackend(entities=[entity(layer="", kind="LINE", length=10.0)])
    assert run(layer_takeoff(backend))["rows"] == [["0", 1, 0.01]]


def test_a_non_numeric_length_is_not_summed():
    backend = FakeBackend(entities=[entity(layer="L", kind="LINE", length="1200")])
    assert run(layer_takeoff(backend))["rows"] == [["L", 1, 0.0]]


def test_a_boolean_length_is_not_summed():
    bad = entity(layer="L", kind="LINE")
    bad.properties["length"] = True
    backend = FakeBackend(entities=[bad])
    assert run(layer_takeoff(backend))["rows"] == [["L", 1, 0.0]]


def test_the_result_names_the_drawing_and_the_backend():
    backend = FakeBackend(entities=[], units="mm", full_path="C:/p/a.dwg")
    backend.info.name = "a.dwg"
    result = run(layer_takeoff(backend))
    assert (result["backend"], result["drawing"], result["drawing_path"]) == (
        "fake",
        "a.dwg",
        "C:/p/a.dwg",
    )


def test_rows_are_sorted_by_layer():
    backend = FakeBackend(entities=[entity(layer="Z"), entity(layer="A"), entity(layer="M")])
    assert [row[0] for row in run(layer_takeoff(backend))["rows"]] == ["A", "M", "Z"]


def test_takeoff_table_header_names_the_target_unit():
    header, rows, kinds = takeoff_table({"unit": "m", "rows": [["L", 2, 1.5]]})
    assert header == ["LAYER", "COUNT", "LENGTH (m)"]
    assert rows == [["L", 2, 1.5]]
    assert kinds == ["text", "number", "number"]
