"""The project profile: the built-in defaults, and how a file overrides them.

Nothing here touches AutoCAD. The point is the shape of the contract:
``DEFAULT_PROFILE`` mirrors the module constants (so a run with no file behaves
as before), a file merges key by key, and a mistake -- an unknown key, a wrong
type -- is refused by name instead of silently keeping the default.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest

from fakes import FakeBackend, entity
from auto_autocad import catalog, export, materials, sheets, sheetset, source_list, takeoff
from auto_autocad import profile as profile_module
from auto_autocad.profile import (
    DEFAULT_PROFILE,
    ENV_VAR,
    PROFILE_FILENAME,
    active,
    load_profile,
)


def _json(value):
    """A constant in JSON's shape: tuples become lists (the profile is JSON)."""
    if isinstance(value, (list, tuple)):
        return [_json(item) for item in value]
    if isinstance(value, dict):
        return {key: _json(item) for key, item in value.items()}
    return value


def _write(tmp_path: Path, data: dict) -> str:
    path = tmp_path / PROFILE_FILENAME
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------------------
# The built-in default mirrors the constants
# ---------------------------------------------------------------------------


def test_default_profile_mirrors_the_module_constants():
    codes = DEFAULT_PROFILE["codes"]
    assert codes["prefix"] == catalog.PREFIX == source_list.NEW_PREFIX
    assert codes["source_code_re"] == source_list.SOURCE_CODE_RE.pattern

    listing = DEFAULT_PROFILE["list"]
    assert listing["columns"] == list(catalog.COLUMNS)
    assert listing["headings"] == catalog.HEADINGS

    source = DEFAULT_PROFILE["source"]
    assert source["layer"] == source_list.SOURCE_LAYER
    assert source["row_band"] == source_list.ROW_BAND
    assert source["table_split_x"] == source_list.TABLE_SPLIT_X
    assert source["scale_re"] == source_list._SCALE_RE.pattern
    assert source["section_re"] == source_list._SECTION_RE.pattern

    sheet = DEFAULT_PROFILE["sheets"]
    assert sheet["sizes"] == list(sheets.SIZES)
    assert sheet["frame_origin"] == list(sheets.FRAME_ORIGIN)
    assert sheet["frame_scale"] == sheets.FRAME_SCALE
    assert sheet["frame_layer"] == sheets.FRAME_LAYER
    assert _json(sheet["value_cells"]) == _json(sheets.VALUE_CELLS)

    plot = DEFAULT_PROFILE["plot"]
    assert plot["style"] == sheetset.PROJECT_STYLE
    assert plot["pin_where"] == list(sheetset.PIN_WHERE)
    assert plot["sheet_number_re"] == sheetset._TAIL_RE.pattern
    assert plot["target_single_file"] == sheetset.TARGET_SINGLE_FILE
    assert plot["dsd_version"] == sheetset.DSD_VERSION
    assert plot["dsd_minor_version"] == sheetset.DSD_MINOR_VERSION

    mat = DEFAULT_PROFILE["materials"]
    assert mat["units"] == materials.UNITS
    assert mat["pair_tolerance"] == materials.PAIR_TOLERANCE
    assert mat["headings"] == materials.HEADINGS
    assert mat["rules"] == materials.DEFAULT_RULES
    assert mat["map"] == materials.MAP_FILENAME

    assert DEFAULT_PROFILE["takeoff"]["length_units"] == takeoff.LENGTH_UNITS
    assert DEFAULT_PROFILE["takeoff"]["headings"] == takeoff.HEADINGS

    exp = DEFAULT_PROFILE["export"]
    assert exp["formats"] == list(export.FORMATS)
    assert exp["dwg_version"] == "R2018"  # the version drawing_export_dwg is asked for
    assert set(exp["table"]) == {
        "layer",
        "row_height",
        "text_height",
        "origin",
        "column_widths",
        "title",
    }


def test_no_file_hands_back_the_default():
    prof = load_profile()
    assert prof.source == "default"
    assert prof.path is None
    assert prof.data == DEFAULT_PROFILE


# ---------------------------------------------------------------------------
# Merging, refusals, resolution
# ---------------------------------------------------------------------------


def test_a_file_overrides_only_the_keys_it_names(tmp_path):
    prof = load_profile(_write(tmp_path, {"codes": {"prefix": "X-SD-EL"}}))
    assert prof.source == "explicit"
    assert prof["codes"]["prefix"] == "X-SD-EL"
    assert prof["codes"]["seq_width"] == 3  # untouched sibling key
    assert prof["source"]["layer"] == ""  # untouched section, the neutral default


def test_the_export_section_merges_key_by_key(tmp_path):
    prof = load_profile(
        _write(
            tmp_path,
            {"export": {"formats": ["csv", "xlsx", "dxf"], "table": {"layer": "K8TBL"}}},
        )
    )
    assert prof["export"]["formats"] == ["csv", "xlsx", "dxf"]
    assert prof["export"]["table"]["layer"] == "K8TBL"
    assert prof["export"]["table"]["text_height"] == 2.5  # untouched sibling key
    assert prof["export"]["dwg_version"] == "R2018"  # untouched sibling key


def test_the_cwd_file_is_found_and_merges(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.chdir(tmp_path)
    _write(tmp_path, {"project": "X"})
    prof = load_profile()
    assert prof.source == "cwd"
    assert prof.value("project") == "X"
    assert prof["plot"]["style"] == sheetset.PROJECT_STYLE


def test_the_env_var_names_the_file_and_beats_the_cwd_one(tmp_path, monkeypatch):
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    (cwd / PROFILE_FILENAME).write_text(json.dumps({"project": "cwd"}), encoding="utf-8")
    chosen = tmp_path / "chosen.json"
    chosen.write_text(json.dumps({"project": "env"}), encoding="utf-8")
    monkeypatch.chdir(cwd)
    monkeypatch.setenv(ENV_VAR, str(chosen))
    prof = load_profile()
    assert prof.source == "env"
    assert prof.value("project") == "env"


def test_an_unknown_key_is_refused_by_name(tmp_path):
    with pytest.raises(ValueError, match="codes.prefx"):
        load_profile(_write(tmp_path, {"codes": {"prefx": "X"}}))


def test_a_wrong_type_is_refused(tmp_path):
    with pytest.raises(ValueError, match="plot.style"):
        load_profile(_write(tmp_path, {"plot": {"style": 6}}))


def test_the_source_kind_is_one_of_the_known_readers():
    assert DEFAULT_PROFILE["source"]["kind"] in profile_module.SOURCE_KINDS


def test_an_unknown_source_kind_is_refused(tmp_path):
    with pytest.raises(ValueError, match="source.kind"):
        load_profile(_write(tmp_path, {"source": {"kind": "acad-table"}}))


def test_a_section_that_is_not_an_object_is_refused(tmp_path):
    with pytest.raises(ValueError, match="codes"):
        load_profile(_write(tmp_path, {"codes": "PRJ-SD-EP"}))


def test_a_missing_explicit_file_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_profile(str(tmp_path / "nope.json"))


def test_describe_names_the_source_and_as_dict_is_a_copy(tmp_path):
    prof = load_profile(_write(tmp_path, {"project": "X"}))
    assert prof.describe() == {"source": "explicit", "path": prof.path, "project": "X"}
    copy = prof.as_dict()
    copy["codes"]["prefix"] = "MUTATED"
    assert prof["codes"]["prefix"] == "PRJ-SD-EP"  # the profile itself is untouched


def test_set_active_installs_a_profile_process_wide(tmp_path, monkeypatch):
    prof = load_profile(_write(tmp_path, {"project": "X"}))
    monkeypatch.setattr(profile_module, "_ACTIVE", prof)
    assert active() is prof


# ---------------------------------------------------------------------------
# The profile drives the modules
# ---------------------------------------------------------------------------


def test_a_prefix_mints_new_codes_and_flags_the_rest(tmp_path):
    prof = load_profile(_write(tmp_path, {"codes": {"prefix": "X-SD-EL"}}))
    assert source_list.new_code(
        {"group": "24", "seq": "6"}, prefix=prof["codes"]["prefix"]
    ) == "X-SD-EL-24.006.01"

    entries, issues = catalog.from_dicts(
        [{"code": "X-SD-EL-01.01"}], prefix=prof["codes"]["prefix"]
    )
    assert issues == [] and entries[0].code == "X-SD-EL-01.01"

    _, flagged = catalog.from_dicts(
        [{"code": "K8CT1-SD-EP-01.01"}], prefix=prof["codes"]["prefix"]
    )
    assert flagged[0]["warning"] == "code does not start with X-SD-EL"


def test_the_source_layer_selects_which_texts_are_read():
    items = [
        {"layer": "e-text", "x": 0.0, "y": 100.0, "text": "K8.CT1.EL4-24-006"},
        {"layer": "dwg-text", "x": 0.0, "y": 200.0, "text": "K8.CT1.EL4-24-007"},
    ]
    rows_default, _ = source_list.cluster_rows(items, layer="e-text")
    rows_project, _ = source_list.cluster_rows(items, layer="dwg-text")
    assert [row["code"] for row in rows_default] == ["K8.CT1.EL4-24-006"]
    assert [row["code"] for row in rows_project] == ["K8.CT1.EL4-24-007"]


def test_a_profile_sets_material_units_and_layer_rules(tmp_path):
    prof = load_profile(
        _write(
            tmp_path,
            {
                "materials": {
                    "units": {"conduit": "md", "wire": "md", "device": "pcs"},
                    "rules": {"conduit": {"layer_re": r"^X-CD-(?P<dia>\d+)"}},
                }
            },
        )
    )
    rules = materials.rules_from_profile(prof)
    assert rules["conduit"]["layer_re"] == r"^X-CD-(?P<dia>\d+)"
    assert rules["conduit"]["unit"] == "md"  # unit taken from materials.units
    assert rules["wire"]["unit"] == "md"
    assert rules["device"]["unit"] == "pcs"


def _device_doc():
    import ezdxf

    doc = ezdxf.new()
    doc.blocks.new("WR1").add_line((0, 0), (10, 10))
    doc.modelspace().add_blockref("WR1", (0, 0), dxfattribs={"layer": "E_SYM"})
    return doc


def test_the_profile_drives_the_material_takeoff(monkeypatch, tmp_path):
    import backends.dwg_read as dwg_read

    monkeypatch.setattr(
        dwg_read,
        "read_dwg",
        lambda path, *, odafc, read: (_device_doc(), {"route": "accoreconsole", "seconds": 1.0}),
    )
    prof = load_profile(
        _write(
            tmp_path,
            {
                "materials": {
                    "units": {"conduit": "m", "wire": "m", "device": "pcs"},
                    "headings": {"quantity": "QTY"},
                    "rules": {"device": {"layer_re": "^E_SYM$"}},
                }
            },
        )
    )
    result = asyncio.run(
        materials.read_material_takeoff("shop.dwg", with_images=False, profile=prof)
    )
    assert result["columns"][-1] == "QTY"
    device = next(item for item in result["items"] if item["kind"] == "device")
    assert device["unit"] == "pcs"


def test_a_profile_sets_the_takeoff_unit_factors(tmp_path):
    prof = load_profile(
        _write(tmp_path, {"takeoff": {"length_units": {"mm": 1.0, "m": 0.002}}})
    )
    backend = FakeBackend(
        entities=[entity(layer="E-LIGHT", kind="LINE", length=1000.0)], units="mm"
    )
    result = asyncio.run(takeoff.layer_takeoff(backend, unit="m", profile=prof))
    assert result["rows"][0][2] == pytest.approx(2.0)  # 1000 mm * 0.002


def test_takeoff_headings_come_from_the_profile(tmp_path):
    prof = load_profile(_write(tmp_path, {"takeoff": {"headings": {"length": "LEN"}}}))
    header, _, _ = takeoff.takeoff_table(
        {"unit": "m", "rows": [["E-LIGHT", 1, 1.0]]},
        headings=prof["takeoff"]["headings"],
    )
    assert header == ["LAYER", "COUNT", "LEN (m)"]


def test_a_restricted_export_format_refuses_the_other(tmp_path):
    with pytest.raises(ValueError, match="csv"):
        export.write_table(
            str(tmp_path / "t.xlsx"), ["A"], [["x"]], ["text"], formats=("csv",)
        )


def test_the_sheet_number_pattern_comes_from_the_profile(tmp_path):
    prof = load_profile(_write(tmp_path, {"plot": {"sheet_number_re": r"-(\d+)$"}}))
    pattern = re.compile(prof["plot"]["sheet_number_re"])
    rows = [{"dwg": "x.dwg", "layout": "A-2"}, {"dwg": "y.dwg", "layout": "B-10"}]
    assert [row["layout"] for row in sheetset.order_rows(rows, pattern=pattern)] == [
        "B-10",
        "A-2",
    ]
    # the default pattern needs a dot, so both tails are "" and the code sorts them
    assert [row["layout"] for row in sheetset.order_rows(rows)] == ["A-2", "B-10"]


def test_pin_where_comes_from_the_profile(tmp_path):
    prof = load_profile(_write(tmp_path, {"plot": {"pin_where": []}}))
    rows = [{"dwg": "a.dwg", "layout": "A.01"}, {"dwg": "b.dwg", "layout": "B.01"}]
    pin = [{"layout": "A.01", "where": "last"}]
    pinned = sheetset.order_rows(rows, pin=pin)
    disabled = sheetset.order_rows(rows, pin=pin, pin_where=prof["plot"]["pin_where"])
    assert [row["layout"] for row in pinned] == ["B.01", "A.01"]
    assert [row["layout"] for row in disabled] == ["A.01", "B.01"]


def test_the_dsd_version_and_target_come_from_the_profile(tmp_path):
    prof = load_profile(
        _write(tmp_path, {"plot": {"dsd_version": 2, "target_single_file": 1}})
    )
    plot = prof["plot"]
    text = sheetset.dsd_text(
        [{"dwg": "a.dwg", "layout": "A.01"}],
        output_pdf=str(tmp_path / "out.pdf"),
        version=plot["dsd_version"],
        minor_version=plot["dsd_minor_version"],
        target_type=plot["target_single_file"],
    )
    assert "Ver=2" in text and "MinVer=1" not in text and "Type=1" in text


def test_the_sheet_size_comes_from_the_profile(tmp_path, monkeypatch):
    prof = load_profile(_write(tmp_path, {"sheets": {"sizes": ["A2"], "size": "A2"}}))
    seen: list = []

    async def fake_titleblock(backend, *, size, metadata, origin, orientation, layout):
        seen.append(size)
        return {"ok": True, "title_text": metadata.title}

    monkeypatch.setattr(sheets, "apply_titleblock", fake_titleblock)
    backend = FakeBackend(layouts=["Model"])
    records, _ = catalog.from_dicts([{"code": "K8CT1-SD-EP-01.01", "title": "T"}])
    result = asyncio.run(sheets.build_sheets(backend, entries=records, size="", profile=prof))
    assert result["size"] == "A2"
    assert seen == ["A2"]


def test_sheets_value_cells_accepts_custom_cells_and_validates_fields(tmp_path):
    prof = load_profile(
        _write(
            tmp_path,
            {
                "sheets": {
                    "value_cells": {
                        "code": {"at": [394.3, 10.2], "height": 1.2, "layer": "TITLE-CODE"},
                    }
                }
            },
        )
    )
    assert prof["sheets"]["value_cells"]["code"] == {
        "at": [394.3, 10.2],
        "height": 1.2,
        "layer": "TITLE-CODE",
    }
    with pytest.raises(ValueError, match="sheets.value_cells.code.laryer"):
        load_profile(
            _write(
                tmp_path,
                {"sheets": {"value_cells": {"code": {"laryer": "X"}}}},
            )
        )


def test_sample_profile_loads_cleanly():
    sample = Path(__file__).resolve().parents[1] / "examples" / "sample.profile.json"
    prof = load_profile(str(sample))
    assert prof.source == "explicit"
    assert prof["app"]["tool_prefix"] == "auto"
    assert "code" in prof["sheets"]["value_cells"]
