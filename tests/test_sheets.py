"""The project frame sheets: xref attach, value cells, and the output rule.

The two backends of the core only attach an xref to *model* space, so
``sheets`` composes the paper-space frame from public calls: register the xref,
drop the insert that came with it, then build the block reference and the value
texts on the layout. These tests assert exactly that sequence -- and that the
``frame=None`` path still draws the ISO block.
"""

from __future__ import annotations

import asyncio
import copy
from pathlib import Path

import pytest
from backends.capability import UnsupportedCapabilityError

from fakes import FakeBackend
from auto_autocad import sheets
from auto_autocad.catalog import DrawingEntry
from auto_autocad.profile import DEFAULT_PROFILE, Profile
from auto_autocad.sheets import (
    FRAME_LAYER,
    attach_frame,
    build_sheets,
    scale_text,
    set_frame_values,
)


def run(coro):
    return asyncio.run(coro)


#: A project frame's value cells, in the shape ``sheets.value_cells`` carries
#: them. The neutral built-in names none, so a test that writes values into a
#: frame supplies its own map -- by argument, or through a profile.
CELLS = {
    "code": {"at": [394.3, 10.2], "height": 1.2, "layer": "TITLE"},
    "scale": {"at": [388.0, 8.6], "height": 1.2, "layer": "TITLE"},
    "title_en": {"at": [367.9, 24.8], "height": 1.4, "layer": "TITLE"},
    "title_vi": {"at": [368.0, 30.0], "height": 1.4, "layer": "TITLE"},
    "revision": {"at": [368.9, 12.6], "height": 1.4, "layer": "TITLE"},
}


def frame_profile(cells: dict = CELLS) -> Profile:
    """A profile whose frame names `cells`, for ``build_sheets``."""
    data = copy.deepcopy(DEFAULT_PROFILE)
    data["sheets"]["value_cells"] = cells
    return Profile(data)


def touch(path: Path, data: bytes = b"") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def entry(code: str, *, title: str = "LAYOUT", scale: str = "1/70") -> DrawingEntry:
    return DrawingEntry(code=code, title=title, scale=scale)


# -- scale_text ------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("1/70", "1:70"), ("1/1", "1:1"), ("1:50", "1:50"), ("  1/25 ", "1:25")],
)
def test_scale_text_normalizes_the_slash(raw, expected):
    assert scale_text(raw) == expected


def test_scale_text_falls_back_when_empty():
    assert scale_text("") == "1:1"
    assert scale_text(None, "1:50") == "1:50"


# -- attach_frame ----------------------------------------------------------


def test_attach_frame_registers_the_xref_then_moves_it_to_the_layout(tmp_path):
    frame = touch(tmp_path / "X-FRAME-E.dwg")
    backend = FakeBackend(layouts=["Model", "SHEET"])

    result = run(attach_frame(backend, frame=str(frame), layout="SHEET", define=True))

    assert result["ok"] is True
    assert result["block"] == "X-FRAME-E"
    # registered once, and the model-space insert it came with is gone
    assert [call[0] for call in backend.called("xref_attach")] == ["xref_attach"]
    assert backend.deleted == ["xref:X-FRAME-E"]
    # the frame lands on the layout, not on model space
    assert backend.current_layouts == ["SHEET"]
    assert backend.blockrefs == [("X-FRAME-E", 0.0, 0.0, 1.0, 1.0, FRAME_LAYER)]
    assert result["handle"] == "ref:X-FRAME-E:1"


def test_attach_frame_skips_registration_for_the_second_sheet(tmp_path):
    frame = touch(tmp_path / "X-FRAME-E.dwg")
    backend = FakeBackend(layouts=["Model", "SHEET"])

    result = run(attach_frame(backend, frame=str(frame), layout="SHEET", define=False))

    assert result["ok"] is True
    assert backend.called("xref_attach") == []
    assert backend.deleted == []
    assert backend.blockrefs[0][0] == "X-FRAME-E"


def test_attach_frame_refuses_when_the_layout_is_missing(tmp_path):
    frame = touch(tmp_path / "X-FRAME-E.dwg")
    backend = FakeBackend(layouts=["Model"])

    result = run(attach_frame(backend, frame=str(frame), layout="NOPE", define=False))

    assert result["ok"] is False
    assert "not found" in result["error"].lower()
    assert backend.blockrefs == []


def test_attach_frame_honors_origin_and_scale(tmp_path):
    frame = touch(tmp_path / "X-FRAME-E.dwg")
    backend = FakeBackend(layouts=["Model", "SHEET"])

    run(attach_frame(backend, frame=str(frame), layout="SHEET", at=(5.0, 7.0), scale=2.0))

    assert backend.blockrefs == [("X-FRAME-E", 5.0, 7.0, 2.0, 2.0, FRAME_LAYER)]


# -- set_frame_values ------------------------------------------------------


def test_set_frame_values_writes_code_title_and_scale():
    backend = FakeBackend(layouts=["Model", "SHEET"])

    result = run(
        set_frame_values(
            backend,
            entry=entry("K8CT1-SD-EP-24.006.01", title="EMBEDDED CONDUIT", scale="1/70"),
            layout="SHEET",
            cells=CELLS,
        )
    )

    written = {text: (x, y, height, layer) for text, x, y, height, layer in backend.texts}
    assert written["K8CT1-SD-EP-24.006.01"] == (*CELLS["code"]["at"], 1.2, CELLS["code"]["layer"])
    assert written["1:70"] == (*CELLS["scale"]["at"], 1.2, CELLS["scale"]["layer"])
    assert written["EMBEDDED CONDUIT"] == (
        *CELLS["title_en"]["at"],
        1.4,
        CELLS["title_en"]["layer"],
    )
    assert backend.current_layouts == ["SHEET"]
    assert set(result["values"]) == {"code", "scale", "title_en"}
    assert result["skipped"] == ["title_vi", "revision"]


def test_set_frame_values_skips_the_empty_cells():
    backend = FakeBackend(layouts=["Model", "SHEET"])

    result = run(
        set_frame_values(backend, entry=entry("K8CT1-SD-EP-24.006.01"), layout="SHEET", cells=CELLS)
    )

    assert "title_vi" in result["skipped"] and "revision" in result["skipped"]
    assert all(text.strip() for text, *_ in backend.texts)
    assert set(result["skipped"]) & set(result["values"]) == set()


def test_set_frame_values_writes_the_optional_cells_when_given():
    backend = FakeBackend(layouts=["Model", "SHEET"])

    result = run(
        set_frame_values(
            backend,
            entry=entry("K8CT1-SD-EP-24.006.01"),
            layout="SHEET",
            title_vi="MAT BANG DI ONG",
            revision="B",
            cells=CELLS,
        )
    )

    assert result["skipped"] == []
    assert {text for text, *_ in backend.texts} >= {"MAT BANG DI ONG", "B"}
    assert set(result["values"]) == set(CELLS)


def test_set_frame_values_handles_every_handle():
    backend = FakeBackend(layouts=["Model", "SHEET"])

    result = run(
        set_frame_values(backend, entry=entry("K8CT1-SD-EP-24.006.01"), layout="SHEET", cells=CELLS)
    )

    assert all(cell["handle"] for cell in result["values"].values())


def test_set_frame_values_with_no_cells_skips_every_value():
    backend = FakeBackend(layouts=["Model", "SHEET"])

    result = run(set_frame_values(backend, entry=entry("K8CT1-SD-EP-24.006.01"), layout="SHEET"))

    assert result["values"] == {}
    assert sorted(result["skipped"]) == ["code", "revision", "scale", "title_en", "title_vi"]
    assert backend.texts == []


# -- build_sheets ----------------------------------------------------------


def _patch_titleblock(monkeypatch, recorder):
    async def fake(backend, *, size, metadata, origin, orientation, layout):
        recorder.append((size, metadata, layout))
        return {"ok": True, "title_text": metadata.title}

    monkeypatch.setattr(sheets, "apply_titleblock", fake)


def test_build_sheets_with_a_frame_never_draws_the_iso_block(tmp_path, monkeypatch):
    frame = touch(tmp_path / "X-FRAME-E.dwg")
    recorder: list = []

    async def refuse(*args, **kwargs):  # pragma: no cover - it must not be called
        raise AssertionError("apply_titleblock must not run with frame=...")

    monkeypatch.setattr(sheets, "apply_titleblock", refuse)
    backend = FakeBackend(layouts=["Model"])
    entries = [
        entry("K8CT1-SD-EP-24.006.01", title="ONE"),
        entry("K8CT1-SD-EP-24.006.02", title="TWO", scale="1/100"),
    ]

    result = run(build_sheets(backend, entries=entries, frame=str(frame), profile=frame_profile()))

    assert result["ok"] is True
    assert result["mode"] == "frame"
    assert result["drawn"] == 2
    assert [sheet["code"] for sheet in result["sheets"]] == [
        "K8CT1-SD-EP-24.006.01",
        "K8CT1-SD-EP-24.006.02",
    ]
    # one layout created per entry, and the xref registered exactly once
    assert backend.created == ["K8CT1-SD-EP-24.006.01", "K8CT1-SD-EP-24.006.02"]
    assert len(backend.called("xref_attach")) == 1
    assert backend.deleted == ["xref:X-FRAME-E"]
    assert [ref[0] for ref in backend.blockrefs] == ["X-FRAME-E", "X-FRAME-E"]
    assert recorder == []


def test_build_sheets_frame_reports_values_and_frame_per_sheet(tmp_path):
    frame = touch(tmp_path / "X-FRAME-E.dwg")
    backend = FakeBackend(layouts=["Model"])

    result = run(
        build_sheets(
            backend,
            entries=[entry("K8CT1-SD-EP-24.006.01", title="ONE", scale="1/70")],
            frame=str(frame),
            profile=frame_profile(),
        )
    )

    sheet = result["sheets"][0]
    assert sheet["status"] == "drawn"
    assert sheet["layout"] == "K8CT1-SD-EP-24.006.01"
    assert sheet["frame"]["handle"]
    assert sheet["values"]["scale"]["text"] == "1:70"
    assert result["frame"]["name"] == "X-FRAME-E"


def test_build_sheets_without_a_frame_keeps_the_iso_block(monkeypatch):
    recorder: list = []
    _patch_titleblock(monkeypatch, recorder)
    backend = FakeBackend(layouts=["Model"])

    result = run(build_sheets(backend, entries=[entry("K8CT1-SD-EP-24.006.01")]))

    assert result["mode"] != "frame"
    assert len(recorder) == 1
    assert backend.called("xref_attach") == []
    assert result["sheets"][0]["status"] == "drawn"


def test_build_sheets_refuses_a_missing_frame(tmp_path):
    backend = FakeBackend()

    with pytest.raises(ValueError, match="does not exist"):
        run(build_sheets(backend, entries=[entry("K8CT1-SD-EP-24.006.01")], frame=str(tmp_path / "nope.dwg")))

    assert backend.called("layout_create") == []


def test_build_sheets_requires_an_output_when_saving_a_frame(tmp_path):
    frame = touch(tmp_path / "X-FRAME-E.dwg")
    backend = FakeBackend(layouts=["Model"])

    with pytest.raises(ValueError, match="output"):
        run(build_sheets(backend, entries=[entry("K8CT1-SD-EP-24.006.01")], frame=str(frame), save=True))

    assert backend.called("drawing_save") == []
    assert backend.called("drawing_save_as") == []


def test_build_sheets_saves_the_frame_to_the_output_path(tmp_path):
    frame = touch(tmp_path / "X-FRAME-E.dwg")
    out = tmp_path / "OUTPUT" / "shop.dxf"
    backend = FakeBackend(layouts=["Model"])

    result = run(
        build_sheets(
            backend,
            entries=[entry("K8CT1-SD-EP-24.006.01")],
            frame=str(frame),
            save=True,
            output=str(out),
            profile=frame_profile(),
        )
    )

    assert result["saved"] is True
    assert backend.called("drawing_save_as")[0][1][0] == str(out)
    assert backend.called("drawing_save") == []


def test_build_sheets_reports_a_dwg_output_as_an_error(tmp_path):
    frame = touch(tmp_path / "X-FRAME-E.dwg")
    out = tmp_path / "OUTPUT" / "shop.dwg"

    def refuse_dwg(path, fmt):
        raise UnsupportedCapabilityError("dwg", "ezdxf cannot write .dwg")

    backend = FakeBackend(layouts=["Model"], save_as=refuse_dwg)

    result = run(
        build_sheets(
            backend,
            entries=[entry("K8CT1-SD-EP-24.006.01")],
            frame=str(frame),
            save=True,
            output=str(out),
            profile=frame_profile(),
        )
    )

    assert result["ok"] is False
    assert result["saved"] is False
    assert "dwg" in result["error"].lower()
    # the sheets were still built; only the write failed
    assert result["drawn"] == 1


def test_build_sheets_marks_a_refused_layout(tmp_path):
    frame = touch(tmp_path / "X-FRAME-E.dwg")
    backend = FakeBackend(layouts=["Model"])

    async def refuse(name):
        return {"ok": False, "error": "Layout name must not be blank"}

    backend.layout_create = refuse
    result = run(build_sheets(backend, entries=[entry("K8CT1-SD-EP-24.006.01")], frame=str(frame)))

    assert result["sheets"][0]["status"] == "refused"
    assert result["drawn"] == 0
