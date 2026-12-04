"""Reading a drawing headlessly: a DXF is read where it is, a DWG is converted."""

from __future__ import annotations

import asyncio

import ezdxf


def run(coro):
    return asyncio.run(coro)


def test_a_dxf_is_read_by_ezdxf_without_the_dwg_converter(tmp_path, monkeypatch):
    import backends.dwg_read as dwg_read

    from auto_autocad.drawing_io import read_drawing

    path = tmp_path / "plan.dxf"
    doc = ezdxf.new("R2018")
    doc.modelspace().add_text("hello")
    doc.saveas(path)

    def refuse(*_args, **_kwargs):
        raise AssertionError("a .dxf must not go through the DWG converter")

    monkeypatch.setattr(dwg_read, "read_dwg", refuse)
    document, report = run(read_drawing(path))
    assert report["route"] == "ezdxf"
    assert len(document.modelspace()) == 1


def test_a_dwg_goes_through_the_cores_routes(tmp_path, monkeypatch):
    import backends.dwg_read as dwg_read

    from auto_autocad.drawing_io import read_drawing

    sentinel = object()
    calls: dict = {}

    def fake(path, *, odafc, read):
        calls.update(path=path, odafc=odafc)
        return sentinel, {"route": "odafc", "seconds": 0.1}

    monkeypatch.setattr(dwg_read, "read_dwg", fake)
    document, report = run(read_drawing(str(tmp_path / "plan.dwg")))
    assert document is sentinel
    assert report["route"] == "odafc"
    assert calls["path"].endswith("plan.dwg")
    assert calls["odafc"] is False or calls["odafc"] is True
