"""Live acceptance batch for auto-autocad-mcp: drive tools against a running AutoCAD seat.

    python tests/live/verify_all.py                 # run default groups
    python tests/live/verify_all.py seat drawing    # run only selected groups

The tools are driven in-process through FastMCP's in-memory client, so the
lifespan -- and with it the COM backend and ``seat_guard`` -- runs just as it
does over STDIO.

Groups
------
``seat``      <prefix>_seat_health
``discover``  <prefix>_sheet_discover (requires AUTO_AUTOCAD_TEST_SET_ROOT)
``source``    <prefix>_source_list    (requires AUTO_AUTOCAD_TEST_LIST_DWG)
``drawing``   <prefix>_drawing_list -> csv
``xref``      <prefix>_xref_repair (dry run on the bound drawing)
``plot``      <prefix>_plot_preflight (on the bound drawing)
``layer``     <prefix>_layer_takeoff -> csv (on the bound drawing)
``material``  <prefix>_material_takeoff (requires AUTO_AUTOCAD_TEST_SAMPLE_DWG)
``set``       <prefix>_sheet_set      (requires AUTO_AUTOCAD_TEST_SET_ROOT)
``build``     <prefix>_sheet_build    (opt-in; requires scratch drawing + optional AUTO_AUTOCAD_TEST_FRAME_DWG)
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import traceback
from pathlib import Path

from harness import OUT, check, finish, payload, skip, step

os.environ.setdefault("AUTOCAD_MCP_BACKEND", "com")
os.environ.setdefault("COMMAND_DEADLINE_S", "300")

from fastmcp import Client  # noqa: E402

from auto_autocad.profile import load_profile  # noqa: E402
from auto_autocad.server import TOOL_PREFIX, mcp  # noqa: E402

PROFILE = load_profile()
CODE_PREFIX = PROFILE["codes"]["prefix"]
PROJECT_STYLE = PROFILE["plot"]["style"]

TEST_SET_ROOT = os.environ.get("AUTO_AUTOCAD_TEST_SET_ROOT", "").strip()
TEST_LIST_DWG = os.environ.get("AUTO_AUTOCAD_TEST_LIST_DWG", "").strip()
TEST_SAMPLE_DWG = os.environ.get("AUTO_AUTOCAD_TEST_SAMPLE_DWG", "").strip()
TEST_FRAME_DWG = os.environ.get("AUTO_AUTOCAD_TEST_FRAME_DWG", "").strip()


def tool_name(suffix: str) -> str:
    return f"{TOOL_PREFIX}_{suffix}"


async def call(client, suffix: str, args: dict | None = None):
    """Call one tool and return its structured payload, or None if it raised."""
    name = tool_name(suffix)
    result = await step(name, client.call_tool, name, args or {})
    return None if result is None else payload(result)


async def group_seat(client) -> None:
    out = await call(client, "seat_health")
    if out is None:
        return
    check("seat: ready is a bool", isinstance(out.get("ready"), bool), f"ready={out.get('ready')}")
    check(
        "seat: no modal dialog holds it",
        out.get("ready") is True,
        f"modal={out.get('modal_dialogs')} unknown={out.get('unknown_dialogs')}",
    )
    print("   document_count:", out.get("document_count"), "| warnings:", out.get("warnings"))


async def group_discover(client) -> None:
    if not TEST_SET_ROOT:
        skip("discover", "set AUTO_AUTOCAD_TEST_SET_ROOT to run sheet discovery")
        return
    args = {"root": TEST_SET_ROOT}
    first = await call(client, "sheet_discover", args)
    second = await call(client, "sheet_discover", args)
    if first is None or second is None:
        return
    rows1 = [(Path(s["dwg"]).name, s["layout"]) for s in first["sheets"]]
    rows2 = [(Path(s["dwg"]).name, s["layout"]) for s in second["sheets"]]
    print("   drawings_scanned:", first["drawings_scanned"], "| count:", first["count"])
    check("discover: found >= 1 sheet", first["count"] >= 1, f"got {first['count']}")
    check("discover: stable order over two calls", rows1 == rows2)
    check("discover: no drawing failed to open", first["issues"] == [], str(first["issues"][:3]))


async def group_source(client) -> None:
    if not TEST_LIST_DWG:
        skip("source", "set AUTO_AUTOCAD_TEST_LIST_DWG to run source list extraction")
        return
    out = await call(
        client,
        "source_list",
        {"path": TEST_LIST_DWG, "out": str(OUT / "source_drawing_list.xlsx"), "fmt": "xlsx"},
    )
    if out is None:
        return
    check("source: count >= 1", out.get("count", 0) >= 1, f"got {out.get('count')}")
    check(
        f"source: every code carries {CODE_PREFIX}",
        all(e["code"].startswith(CODE_PREFIX) for e in out["entries"]),
    )
    written = out.get("written") or {}
    check("source: xlsx written", bool(written.get("path")) and Path(written["path"]).is_file())


async def group_drawing(client) -> None:
    out = await call(
        client,
        "drawing_list",
        {
            "entries": [
                {
                    "code": f"{CODE_PREFIX.lower()}-01.001.01",
                    "title": "LIGHTING SYSTEM PLAN",
                    "building": "B1",
                    "sheet": "1/2",
                    "revision": "A",
                    "scale": "1:50",
                },
                {"code": f"{CODE_PREFIX}-01.001.02", "title": "SMALL POWER PLAN"},
                {"title": "no code"},
                {"code": "OTHER-99.001.01", "title": "wrong prefix"},
            ],
            "path": str(OUT / "drawing_list.csv"),
            "fmt": "csv",
        },
    )
    if out is None:
        return
    check(
        "drawing: 3 rows kept, 2 issues",
        out["count"] == 3 and len(out["issues"]) == 2,
        f"count={out['count']} issues={out['issues']}",
    )
    check(
        "drawing: code upper-cased verbatim",
        out["entries"][0]["code"] == f"{CODE_PREFIX}-01.001.01",
        out["entries"][0]["code"],
    )
    check("drawing: csv written", Path((out.get("written") or {}).get("path", "")).is_file())


async def group_xref(client) -> None:
    out = await call(client, "xref_repair", {"dry_run": True})
    if out is None:
        return
    check("xref: ran dry", out.get("dry_run") is True)
    check("xref: actions list returned", isinstance(out.get("actions"), list))


async def group_plot(client) -> None:
    out = await call(client, "plot_preflight", {})
    if out is None:
        return
    check("plot: preflight ran", out.get("ok") is True)
    check("plot: >= 1 layout checked", out.get("layouts_checked", 0) >= 1)


async def group_layer(client) -> None:
    out = await call(
        client,
        "layer_takeoff",
        {"unit": "m", "path": str(OUT / "layer_takeoff.csv")},
    )
    if out is None:
        return
    check("layer: takeoff ran", out.get("ok") is True)
    check("layer: csv written", Path((out.get("written") or {}).get("path", "")).is_file())


async def group_material(client) -> None:
    if not TEST_SAMPLE_DWG:
        skip("material", "set AUTO_AUTOCAD_TEST_SAMPLE_DWG to run material takeoff")
        return
    out = await call(
        client,
        "material_takeoff",
        {"path": TEST_SAMPLE_DWG, "out": str(OUT / "material_takeoff.xlsx"), "fmt": "xlsx"},
    )
    if out is None:
        return
    check("material: takeoff ran", out.get("ok") is True)
    check("material: xlsx written", Path((out.get("written") or {}).get("path", "")).is_file())


async def group_build(client) -> None:
    """Opt-in: draws into the active scratch drawing on the live seat."""
    target = OUT / "frame_sheet.dwg"
    args: dict = {
        "entries": [
            {
                "code": f"{CODE_PREFIX}-99.001.01",
                "title": "LIVE HARNESS SHEET",
                "scale": "1/50",
                "revision": "A",
            }
        ],
        "save": True,
        "output": str(target),
    }
    if TEST_FRAME_DWG:
        args["frame"] = TEST_FRAME_DWG
        args["frame_scale"] = 1.0
    out = await call(client, "sheet_build", args)
    if out is None:
        return
    check("build: one sheet drawn", out.get("drawn") == 1, str(out.get("drawn")))
    check("build: saved to output path", out.get("saved") is True, str(out.get("saved")))


async def group_set(client) -> None:
    if not TEST_SET_ROOT:
        skip("set", "set AUTO_AUTOCAD_TEST_SET_ROOT to run sheet-set publish")
        return
    pdf = OUT / "live_set.pdf"
    before = pdf.stat().st_mtime if pdf.is_file() else None
    start = time.time()
    out = await call(
        client,
        "sheet_set",
        {
            "dsd_path": str(OUT / "live_set.dsd"),
            "pdf_path": str(pdf),
            "base_dir": TEST_SET_ROOT,
            "publish": True,
            "discover": True,
            "order": True,
            "plot_style": PROJECT_STYLE,
        },
    )
    if out is None:
        return
    pub = out.get("published") or {}
    after = pdf.stat().st_mtime if pdf.is_file() else None
    print(f"   publish: ok={out['ok']} state={pub.get('state')} elapsed={time.time() - start:.0f}s")
    check("set: published ok", out.get("ok") is True, str(pub.get("error")))
    check("set: PDF updated on disk", after is not None and (before is None or after > before))


GROUPS = {
    "seat": group_seat,
    "discover": group_discover,
    "source": group_source,
    "drawing": group_drawing,
    "xref": group_xref,
    "plot": group_plot,
    "layer": group_layer,
    "material": group_material,
    "set": group_set,
    "build": group_build,
}

ORDER = [
    "seat",
    "discover",
    "source",
    "drawing",
    "xref",
    "plot",
    "layer",
    "material",
    "set",
    "build",
]
OPT_IN = {"build"}


async def main(selected: set[str]) -> int:
    names = [n for n in ORDER if n in selected] if selected else [n for n in ORDER if n not in OPT_IN]
    OUT.mkdir(parents=True, exist_ok=True)
    async with Client(mcp) as client:
        for name in names:
            print(f"\n== {name} ==")
            try:
                await GROUPS[name](client)
            except Exception as err:  # noqa: BLE001
                check(f"{name}: group raised", False, f"{type(err).__name__}: {err}")
                traceback.print_exc()
    return finish("verify_all")


if __name__ == "__main__":
    sys.exit(asyncio.run(main(set(sys.argv[1:]))))
