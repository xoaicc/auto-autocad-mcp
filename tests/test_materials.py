"""Material takeoff: the layer rules, the aggregation, the images and the table.

The fixtures rebuild the measured shape of the real sheet (see
``_lab/k8_material_probe2.log``): a legend of symbol blocks, a conduit table
whose descriptions read ``... D21(16C)`` / ``D28(22C)`` / ``D34(28C)``, and a
wire table beside it. Conduit geometry lives on ``E-CD-<dia>(<cores>C)…``
layers, wire on ``_WIRING NOTR``, devices are ``INSERT``s on ``E_SYM``.

Nothing here touches AutoCAD: ``aggregate`` takes plain dicts, and
``read_material_takeoff`` has ``backends.dwg_read.read_dwg`` monkeypatched to
return an in-memory ezdxf document.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from auto_autocad.materials import (
    COLUMNS,
    DEFAULT_RULES,
    HEADINGS,
    UNITS,
    aggregate,
    entities_from_document,
    load_rules,
    material_table,
    read_material_takeoff,
    symbol_png,
)


def run(coro):
    return asyncio.run(coro)


def ent(layer, *, text=None, length=None, block_name=None, y=0.0):
    """One flattened entity, in the shape :func:`entities_from_document` yields."""
    record = {"type": "X", "layer": layer, "insertion": (0.0, y)}
    if text is not None:
        record["text"] = text
    if length is not None:
        record["length"] = length
    if block_name is not None:
        record["block_name"] = block_name
    return record


def by_item(items):
    return {item["item"]: item for item in items}


CONDUIT_TEXT = "ỐNG LUỒN DÂY ĐIỆN ĐI ÂM D{d}({c}C)"
WIRE_TEXT = "DÂY CU/PVC {s}mm2 x {c}"

#: The layer rules the fixtures below are built on -- ``materials.rules`` in a
#: profile. The neutral built-in matches nothing, so a test names its own.
RULES = {
    "conduit": {"layer_re": r"^E-CD-(?P<dia>\d+)\((?P<cores>\d+)C\)", "unit": "m"},
    "wire": {"layer_re": r"^_?WIRING\s+NOTR$|^e-wire\d*s?$", "unit": "m"},
    "device": {"layer_re": r"^E_SYM$", "unit": "cái"},
}


# ---------------------------------------------------------------------------
# load_rules
# ---------------------------------------------------------------------------


def test_load_rules_returns_the_defaults_with_no_file():
    rules = load_rules()
    assert set(rules) == {"conduit", "wire", "device"}
    assert rules["conduit"]["layer_re"] == DEFAULT_RULES["conduit"]["layer_re"]


def test_a_map_file_overlays_one_kind():
    import json
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "materials.map.json"
        target.write_text(json.dumps({"conduit": {"unit": "cm"}}), encoding="utf-8")
        rules = load_rules(str(target))
    assert rules["conduit"]["unit"] == "cm"
    assert rules["wire"]["unit"] == UNITS["wire"]


def test_a_map_file_that_is_not_an_object_is_refused():
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "materials.map.json"
        target.write_text("[1, 2]", encoding="utf-8")
        with pytest.raises(ValueError):
            load_rules(str(target))


def test_a_map_file_naming_an_unknown_kind_is_refused():
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "materials.map.json"
        target.write_text('{"pipe": {}}', encoding="utf-8")
        with pytest.raises(ValueError):
            load_rules(str(target))


# ---------------------------------------------------------------------------
# aggregate -- conduit identity is the conductor count (decision A-2)
# ---------------------------------------------------------------------------


def test_conduit_layers_sharing_a_conductor_count_are_one_row():
    items, _ = aggregate(
        [
            ent("E-CD-25(22C)_CL", length=2000.0),
            ent("E-CD-25(22C)_FL", length=3000.0),
            ent("E-CD-28(22C)-CL", length=500.0),
        ],
        rules=RULES,
    )
    assert len(items) == 1
    assert items[0]["kind"] == "conduit"
    assert items[0]["quantity"] == 5500.0


def test_the_conduit_table_supplies_the_diameter_and_description():
    """Layer ``E-CD-25(22C)`` has 22 cores, so it joins the table's ``D28(22C)``."""
    items, _ = aggregate(
        [
            ent("e-text", text=CONDUIT_TEXT.format(d=21, c=16), y=10_000.0),
            ent("e-text", text=CONDUIT_TEXT.format(d=28, c=22), y=9_000.0),
            ent("e-text", text=CONDUIT_TEXT.format(d=34, c=28), y=8_000.0),
            ent("E-CD-25(22C)_CL", length=2000.0),
            ent("E-CD-32(28C)-2F", length=1000.0),
        ],
        rules=RULES,
    )
    table = by_item(items)
    assert set(table) == {"D21(16C)", "D28(22C)", "D34(28C)"}
    assert table["D28(22C)"]["quantity"] == 2000.0
    assert table["D34(28C)"]["quantity"] == 1000.0
    assert table["D21(16C)"]["quantity"] == 0.0
    assert table["D28(22C)"]["description"] == CONDUIT_TEXT.format(d=28, c=22)


def test_a_conduit_layer_with_no_table_row_still_gets_a_row():
    items, _ = aggregate([ent("E-CD-25(22C)_CL", length=2000.0)], rules=RULES)
    assert items[0]["item"] == "D?(22C)"


def test_the_wire_takes_its_quantity_from_the_nearest_conduit_row():
    items, issues = aggregate(
        [
            ent("e-text", text=CONDUIT_TEXT.format(d=28, c=22), y=9_000.0),
            ent("e-text", text=WIRE_TEXT.format(s=2.5, c=2), y=9_050.0),
            ent("E-CD-25(22C)_CL", length=4000.0),
        ],
        rules=RULES,
    )
    wire = by_item(items)["2.5mm2 x 2"]
    assert wire["kind"] == "wire"
    assert wire["quantity"] == 4000.0
    assert not any(issue["type"] == "unpaired_wire" for issue in issues)


def test_a_wire_with_no_conduit_row_is_unpaired_and_has_no_quantity():
    items, issues = aggregate([ent("e-text", text=WIRE_TEXT.format(s=2.5, c=2), y=500_000.0)])
    assert items[0]["quantity"] is None
    assert [issue["type"] for issue in issues] == ["unpaired_wire"]


def test_a_zero_length_wire_is_still_a_row_with_quantity_zero():
    items, _ = aggregate(
        [
            ent("e-text", text=CONDUIT_TEXT.format(d=21, c=16), y=0.0),
            ent("e-text", text=WIRE_TEXT.format(s=2.5, c=2), y=0.0),
            ent("_WIRING NOTR", length=0.0),
        ]
    )
    assert by_item(items)["2.5mm2 x 2"]["quantity"] == 0.0


def test_devices_are_counted_by_block_name():
    items, _ = aggregate(
        [
            ent("E_SYM", block_name="WR1"),
            ent("E_SYM", block_name="WR1"),
            ent("E_SYM", block_name="WR2"),
        ],
        rules=RULES,
    )
    table = by_item(items)
    assert table["WR1"]["kind"] == "device" and table["WR1"]["quantity"] == 2
    assert table["WR2"]["quantity"] == 1


def test_a_layer_no_rule_claims_is_reported_not_counted():
    items, issues = aggregate([ent("Defpoint", length=10.0), ent("Defpoint", length=5.0)])
    assert items == []
    assert issues == [{"type": "unmapped_layer", "layer": "Defpoint", "count": 2}]


def test_a_text_cell_that_names_nothing_is_not_counted_as_material():
    items, issues = aggregate([ent("e-text", text="MÔ TẢ / DESCRIPTION", y=1.0)])
    assert items == []
    assert issues == [{"type": "unmapped_layer", "layer": "e-text", "count": 1}]


def test_every_unit_is_metres_or_pieces():
    items, _ = aggregate(
        [
            ent("E-CD-25(22C)_CL", length=1.0),
            ent("e-text", text=WIRE_TEXT.format(s=2.5, c=2), y=0.0),
            ent("_WIRING NOTR", length=1.0),
            ent("E_SYM", block_name="WR1"),
        ]
    )
    assert {item["unit"] for item in items} <= {"m", "cái"}
    assert all(item["quantity"] is None or item["quantity"] >= 0 for item in items)


# ---------------------------------------------------------------------------
# material_table
# ---------------------------------------------------------------------------


def test_material_table_columns_match_the_headings():
    header, rows, kinds = material_table(
        [
            {
                "seq": 1,
                "symbol": "WR1",
                "kind": "device",
                "description": "WR1",
                "unit": "cái",
                "quantity": 3,
            }
        ]
    )
    assert header == [HEADINGS[key] for key in COLUMNS]
    assert rows == [[1, "WR1", "device", "WR1", "cái", 3]]
    assert kinds == ["number", "text", "text", "text", "text", "number"]


def test_a_missing_quantity_is_a_blank_cell():
    _, rows, _ = material_table(
        [{"seq": 2, "symbol": "", "kind": "wire", "description": "d", "unit": "m", "quantity": None}]
    )
    assert rows[0][-1] == ""


# ---------------------------------------------------------------------------
# entities_from_document
# ---------------------------------------------------------------------------


def test_entities_from_document_flattens_text_curves_and_inserts():
    import ezdxf

    doc = ezdxf.new()
    msp = doc.modelspace()
    msp.add_line((0, 0), (3000, 4000), dxfattribs={"layer": "E-CD-25(22C)_CL"})
    msp.add_text("hello", dxfattribs={"layer": "e-text"}).dxf.insert = (1, 2)
    doc.blocks.new("WR1")
    msp.add_blockref("WR1", (5, 6), dxfattribs={"layer": "E_SYM"})

    records = entities_from_document(doc)
    line = next(r for r in records if r["type"] == "LINE")
    text = next(r for r in records if r["type"] == "TEXT")
    insert = next(r for r in records if r["type"] == "INSERT")

    assert line["layer"] == "E-CD-25(22C)_CL"
    assert line["length"] == pytest.approx(5000.0)
    assert text["text"] == "hello" and tuple(text["insertion"]) == (1.0, 2.0)
    assert insert["block_name"] == "WR1" and tuple(insert["insertion"]) == (5.0, 6.0)


# ---------------------------------------------------------------------------
# symbol_png
# ---------------------------------------------------------------------------


def test_symbol_png_is_none_for_a_blank_name():
    assert symbol_png("", object()) is None


def test_symbol_png_is_none_for_an_unknown_block():
    import ezdxf

    assert symbol_png("NOPE", ezdxf.new()) is None


def test_symbol_png_renders_a_known_block(tmp_path):
    pytest.importorskip("matplotlib")
    import ezdxf

    doc = ezdxf.new()
    doc.blocks.new("WR1").add_line((0, 0), (10, 10))
    out = symbol_png("WR1", doc, out_dir=str(tmp_path))
    assert out is not None and Path(out).exists()


# ---------------------------------------------------------------------------
# write_table with images
# ---------------------------------------------------------------------------


def _png(path: Path) -> Path:
    pytest.importorskip("PIL")
    from PIL import Image

    Image.new("RGB", (10, 10), (255, 0, 0)).save(path)
    return path


def test_write_table_embeds_images_in_xlsx(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    from auto_autocad.export import write_table

    png = _png(tmp_path / "sym.png")
    out = tmp_path / "t.xlsx"
    result = write_table(
        str(out), ["A", "B"], [[1, "x"]], ["number", "text"], images=[[None, str(png)]]
    )
    assert result["images"] == 1
    assert len(load_workbook(out).active._images) == 1


def test_a_missing_image_path_is_skipped_not_raised(tmp_path):
    pytest.importorskip("openpyxl")

    from auto_autocad.export import write_table

    result = write_table(
        str(tmp_path / "t.xlsx"),
        ["A", "B"],
        [[1, "x"]],
        ["number", "text"],
        images=[[None, str(tmp_path / "nope.png")]],
    )
    assert result["images"] == 0


def test_csv_takes_no_images(tmp_path):
    from auto_autocad.export import write_table

    png = _png(tmp_path / "sym.png")
    out = tmp_path / "t.csv"
    result = write_table(
        str(out), ["A", "B"], [[1, "x"]], ["number", "text"], images=[[None, str(png)]]
    )
    assert result["format"] == "csv" and result["images"] == 0
    assert "x" in out.read_text(encoding="utf-8-sig")


# ---------------------------------------------------------------------------
# read_material_takeoff -- the DWG route, mocked
# ---------------------------------------------------------------------------


def _takeoff_document():
    import ezdxf

    doc = ezdxf.new()
    msp = doc.modelspace()
    msp.add_text(CONDUIT_TEXT.format(d=21, c=16), dxfattribs={"layer": "e-text"}).dxf.insert = (
        0,
        10_000,
    )
    msp.add_text(CONDUIT_TEXT.format(d=28, c=22), dxfattribs={"layer": "e-text"}).dxf.insert = (
        0,
        9_000,
    )
    msp.add_text(WIRE_TEXT.format(s=2.5, c=2), dxfattribs={"layer": "e-text"}).dxf.insert = (0, 9_050)
    msp.add_line((0, 0), (3000, 4000), dxfattribs={"layer": "E-CD-25(22C)_CL"})
    doc.blocks.new("WR1").add_line((0, 0), (10, 10))
    msp.add_blockref("WR1", (5000, 5000), dxfattribs={"layer": "E_SYM"})
    return doc


def _patch_read(monkeypatch, document):
    seen = []

    def fake_read(path, *, odafc, read):
        seen.append((str(path), odafc))
        return document, {"route": "accoreconsole", "seconds": 2.5}

    import backends.dwg_read as dwg_read

    monkeypatch.setattr(dwg_read, "read_dwg", fake_read)
    return seen


def test_read_material_takeoff_goes_through_the_core_and_converts_to_metres(monkeypatch):
    seen = _patch_read(monkeypatch, _takeoff_document())

    result = run(read_material_takeoff("shop.dwg", with_images=False, rules=RULES))

    assert seen and seen[0][0] == "shop.dwg"
    assert result["ok"] is True
    assert result["route"] == "accoreconsole"
    assert result["seconds"] == pytest.approx(2.5)
    assert result["unit"] == "m"
    assert result["columns"] == [HEADINGS[key] for key in COLUMNS]
    assert result["count"] == 4
    assert result["written"] is None
    assert result["images"] is None

    table = by_item(result["items"])
    assert table["D28(22C)"]["quantity"] == pytest.approx(5.0)
    assert table["D21(16C)"]["quantity"] == 0.0
    assert table["2.5mm2 x 2"]["quantity"] == pytest.approx(5.0)
    assert table["WR1"]["quantity"] == 1
    assert result["stats"] == {
        "conduit": 2,
        "wire": 1,
        "device": 1,
        "images": 0,
        "unmapped_layers": 0,
        "unpaired_wire": 0,
        "image_skipped": 0,
    }


def test_read_material_takeoff_renders_symbol_images(monkeypatch, tmp_path):
    pytest.importorskip("matplotlib")
    _patch_read(monkeypatch, _takeoff_document())

    result = run(
        read_material_takeoff("shop.dwg", with_images=True, images_dir=str(tmp_path), rules=RULES)
    )

    assert result["images"] is not None
    device = by_item(result["items"])["WR1"]
    assert device["image"] and Path(device["image"]).exists()
    # the wire's ``CABLE`` block is not defined in this drawing
    assert any(issue["type"] == "image_skipped" for issue in result["issues"])


def test_read_material_takeoff_refuses_an_unknown_unit(monkeypatch):
    _patch_read(monkeypatch, _takeoff_document())
    with pytest.raises(ValueError):
        run(read_material_takeoff("shop.dwg", unit="inch"))
