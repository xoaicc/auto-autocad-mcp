"""Tables and drawings as real AutoCAD files: DXF always, DWG when the engine can.

Same rule as the rest of the suite: the backend is a scripted double, nothing
touches AutoCAD, and every file a test writes goes to ``tmp_path``. What is
asserted is the *order* the drawing is touched in -- a table is drawn into a new
drawing and the caller's drawing is put back -- and that a ``dwg`` the engine
cannot write comes back as a typed refusal with no file left behind.
"""

from __future__ import annotations

import asyncio
import copy
from pathlib import Path

import pytest

from fakes import FakeBackend
from auto_autocad import cad_export
from auto_autocad.cad_export import export_drawing, is_cad_format, write_cad_table
from auto_autocad.export import FORMATS, deliver_table
from auto_autocad.profile import DEFAULT_PROFILE, Profile

HEADER = ["CODE", "TITLE"]
ROWS = [["K8CT1-SD-EP-01.01", "Toa A"], ["K8CT1-SD-EP-01.02", "Toa B"]]
KINDS = ["text", "text"]

ALL_FORMATS = ("csv", "xlsx", "dxf", "dwg")


def _profile(*, formats=ALL_FORMATS, table=None, dwg_version=None) -> Profile:
    """A profile that allows the CAD formats, with optional overrides."""
    data = copy.deepcopy(DEFAULT_PROFILE)
    data["export"]["formats"] = list(formats)
    if table:
        data["export"]["table"].update(table)
    if dwg_version:
        data["export"]["dwg_version"] = dwg_version
    return Profile(data)


def _order(backend: FakeBackend) -> list[str]:
    return [call[0] for call in backend.calls]


def _writes_dwg(path, version):
    target = Path(str(path))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"AC1032")
    return {"ok": True, "path": str(target), "version": version, "bytes": target.stat().st_size}


# ---------------------------------------------------------------------------
# Writing a table as a drawing
# ---------------------------------------------------------------------------


def test_is_cad_format_names_the_two_drawing_formats():
    assert is_cad_format("DXF") and is_cad_format("dwg")
    assert not is_cad_format("csv") and not is_cad_format("")


def test_write_cad_table_draws_then_writes(tmp_path):
    backend = FakeBackend(full_path=str(tmp_path / "open.dwg"))
    out = asyncio.run(
        write_cad_table(
            backend, str(tmp_path / "list.dxf"), HEADER, ROWS, KINDS, profile=_profile()
        )
    )
    names = _order(backend)
    assert names.index("drawing_new") < names.index("entity_create_table")
    assert names.index("entity_create_table") < names.index("drawing_export_dxf")
    assert out["ok"] is True
    assert out["format"] == "dxf" and out["rows"] == 2
    assert Path(out["path"]).exists()
    assert backend.tables[0]["layer"] == "TEXT"
    assert backend.tables[0]["headers"] == HEADER


def test_the_open_drawing_is_put_back(tmp_path):
    previous = str(tmp_path / "open.dwg")
    backend = FakeBackend(full_path=previous)
    out = asyncio.run(
        write_cad_table(
            backend, str(tmp_path / "list.dxf"), HEADER, ROWS, KINDS, profile=_profile()
        )
    )
    assert backend.activated == [previous]
    assert out["binding_restored"] is True
    assert backend.info.full_path == previous  # drawing_info() reports the old drawing


def test_no_binding_to_restore_when_nothing_is_open(tmp_path):
    backend = FakeBackend(full_path="")
    out = asyncio.run(
        write_cad_table(
            backend, str(tmp_path / "list.dxf"), HEADER, ROWS, KINDS, profile=_profile()
        )
    )
    assert backend.activated == []
    assert out["binding_restored"] is False


def test_an_empty_table_is_refused_before_anything_is_touched(tmp_path):
    backend = FakeBackend(full_path=str(tmp_path / "open.dwg"))
    out = asyncio.run(
        write_cad_table(
            backend, str(tmp_path / "list.dxf"), HEADER, [], KINDS, profile=_profile()
        )
    )
    assert out["ok"] is False and out["reason"] == "empty_table"
    assert backend.calls == []


def test_an_empty_path_only_draws(tmp_path):
    previous = str(tmp_path / "open.dwg")
    backend = FakeBackend(full_path=previous)
    out = asyncio.run(
        write_cad_table(
            backend, "", HEADER, ROWS, KINDS, fmt="dxf", profile=_profile()
        )
    )
    assert out["ok"] is True and out["written"] is None
    assert backend.called("drawing_export_dxf") == []
    assert backend.activated == [previous]


def test_write_cad_table_never_saves_the_open_drawing(tmp_path):
    backend = FakeBackend(full_path=str(tmp_path / "open.dwg"))
    asyncio.run(
        write_cad_table(
            backend, str(tmp_path / "list.dxf"), HEADER, ROWS, KINDS, profile=_profile()
        )
    )
    assert backend.called("drawing_save") == []
    assert backend.called("drawing_save_as") == []


# ---------------------------------------------------------------------------
# The DWG refusal (no ODA headless)
# ---------------------------------------------------------------------------


def test_dwg_headless_is_refused_and_leaves_no_file(tmp_path):
    previous = str(tmp_path / "open.dwg")
    target = tmp_path / "list.dwg"
    backend = FakeBackend(full_path=previous)
    out = asyncio.run(
        write_cad_table(backend, str(target), HEADER, ROWS, KINDS, profile=_profile())
    )
    assert out["ok"] is False and out["unsupported"] == "dwg_write"
    assert "hint" in out
    assert not target.exists()
    assert backend.activated == [previous]  # the drawing is still put back


def test_dwg_is_written_when_the_engine_can(tmp_path):
    backend = FakeBackend(full_path=str(tmp_path / "open.dwg"), export_dwg=_writes_dwg)
    out = asyncio.run(
        write_cad_table(
            backend, str(tmp_path / "list.dwg"), HEADER, ROWS, KINDS,
            profile=_profile(dwg_version="R2013"),
        )
    )
    assert out["ok"] is True and out["format"] == "dwg"
    assert out["version"] == "R2013"
    assert backend.called("drawing_export_dwg")[0][1] == (str(tmp_path / "list.dwg"), "R2013")


# ---------------------------------------------------------------------------
# The profile drives the drawing
# ---------------------------------------------------------------------------


def test_the_profile_sets_the_table_layer_and_geometry(tmp_path):
    prof = _profile(table={"layer": "K8TBL", "text_height": 3.5, "origin": [10.0, 20.0]})
    backend = FakeBackend(full_path=str(tmp_path / "open.dwg"))
    asyncio.run(
        write_cad_table(
            backend, str(tmp_path / "list.dxf"), HEADER, ROWS, KINDS, profile=prof
        )
    )
    table = backend.tables[0]
    assert table["layer"] == "K8TBL"
    assert table["text_height"] == 3.5
    assert (table["x"], table["y"]) == (10.0, 20.0)


def test_a_format_the_profile_does_not_allow_is_refused(tmp_path):
    prof = _profile(formats=("csv", "xlsx", "dxf"))  # no dwg
    with pytest.raises(ValueError, match="dwg"):
        asyncio.run(
            write_cad_table(
                FakeBackend(), str(tmp_path / "list.dwg"), HEADER, ROWS, KINDS, profile=prof
            )
        )


# ---------------------------------------------------------------------------
# deliver_table, the one call a tool makes
# ---------------------------------------------------------------------------


def test_deliver_table_routes_csv_without_touching_the_backend(tmp_path):
    backend = FakeBackend()
    out = asyncio.run(
        deliver_table(backend, str(tmp_path / "t.csv"), HEADER, ROWS, KINDS)
    )
    assert out["ok"] is True and out["format"] == "csv"
    assert backend.calls == []


def test_deliver_table_routes_xlsx_without_touching_the_backend(tmp_path):
    backend = FakeBackend()
    out = asyncio.run(
        deliver_table(
            backend, str(tmp_path / "t.xlsx"), HEADER, ROWS, KINDS, fmt="xlsx"
        )
    )
    assert out["format"] == "xlsx"
    assert backend.calls == []


def test_deliver_table_routes_a_drawing_to_the_backend(tmp_path):
    previous = str(tmp_path / "open.dwg")
    backend = FakeBackend(full_path=previous)
    out = asyncio.run(
        deliver_table(
            backend, str(tmp_path / "list.dxf"), HEADER, ROWS, KINDS,
            formats=ALL_FORMATS, profile=_profile(),
        )
    )
    assert out["format"] == "dxf"
    assert backend.called("drawing_new") and backend.called("entity_create_table")
    assert backend.activated == [previous]


def test_deliver_table_refuses_an_unknown_format(tmp_path):
    with pytest.raises(ValueError, match="csv"):
        asyncio.run(
            deliver_table(FakeBackend(), str(tmp_path / "t.pdf"), HEADER, ROWS, KINDS)
        )


# ---------------------------------------------------------------------------
# Saving the bound drawing as a file of its own
# ---------------------------------------------------------------------------


def test_export_drawing_dxf_needs_no_oda(tmp_path):
    backend = FakeBackend(full_path=str(tmp_path / "open.dwg"))
    out = asyncio.run(export_drawing(backend, str(tmp_path / "out.dxf")))
    assert out["ok"] is True and out["format"] == "dxf"
    assert backend.called("drawing_export_dxf")
    assert backend.calls == [("drawing_export_dxf", (str(tmp_path / "out.dxf"),), {})]


def test_export_drawing_dwg_uses_the_profile_version(tmp_path):
    backend = FakeBackend(full_path=str(tmp_path / "open.dwg"), export_dwg=_writes_dwg)
    out = asyncio.run(
        export_drawing(backend, str(tmp_path / "out.dwg"), profile=_profile(dwg_version="R2010"))
    )
    assert out["ok"] is True and out["version"] == "R2010"
    assert out["format"] == "dwg"


def test_export_drawing_dwg_is_refused_headless(tmp_path):
    target = tmp_path / "out.dwg"
    backend = FakeBackend(full_path=str(tmp_path / "open.dwg"))
    out = asyncio.run(export_drawing(backend, str(target)))
    assert out["ok"] is False and out["unsupported"] == "dwg_write"
    assert not target.exists()


# ---------------------------------------------------------------------------
# The tools themselves
# ---------------------------------------------------------------------------


class _Ctx:
    """The slice of FastMCP's ``Context`` an auto_autocad tool uses."""

    def __init__(self, backend, profile):
        self.lifespan_context = {"backend": backend, "profile": profile}

    async def info(self, *_args, **_kwargs):
        return None


def test_drawing_export_writes_a_dxf(tmp_path):
    from auto_autocad.server import drawing_export

    backend = FakeBackend(full_path=str(tmp_path / "open.dwg"))
    out = asyncio.run(
        drawing_export(_Ctx(backend, _profile()), path=str(tmp_path / "out.dxf"))
    )
    assert out["ok"] is True and out["format"] == "dxf"


def test_drawing_list_can_write_a_dxf(tmp_path):
    from auto_autocad.server import drawing_list

    backend = FakeBackend(full_path=str(tmp_path / "open.dwg"))
    out = asyncio.run(
        drawing_list(
            _Ctx(backend, _profile()),
            entries=[{"code": "K8CT1-SD-EP-01.01", "title": "A"}],
            path=str(tmp_path / "list.dxf"),
        )
    )
    assert out["written"]["format"] == "dxf"
    assert backend.called("entity_create_table")


def test_the_default_profile_still_offers_only_spreadsheets():
    assert DEFAULT_PROFILE["export"]["formats"] == list(FORMATS)
    assert cad_export.CAD_FORMATS == ("dwg", "dxf")
