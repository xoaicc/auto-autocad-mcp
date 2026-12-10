---
name: auto-autocad-pipeline
description: Run the electrical shop-drawing pipeline from base design to delivered sheet set, grey PDF, and material takeoff. Use for drawing lists, title-block sheets, sheet-set publish, and quantity export. Not for ad-hoc AutoCAD edits.
---

# AutoCAD Shop-Drawing Pipeline

Drives the five-stage electrical shop-drawing workflow using the `auto-autocad-mcp` server (`auto_autocad`):

1. **Drawing list** from base design
2. **Title-block / xref frame sheets**
3. **Sheet set & grey PDF publish**
4. **Material & layer takeoff (XLSX / CSV / DWG / DXF)**
5. **Packaging & PDF verification**

All project-specific constants — drawing code prefix, source layer, title-block cell coordinates, plot style (`.ctb`), material layer rules, and tool prefix — come from a JSON **project profile** (see `examples/sample.profile.json`). Load it via `$AUTO_AUTOCAD_PROFILE` or by placing `auto-autocad.profile.json` in your working directory.

Run one stage at a time and verify the artifact on disk before moving to the next. Never claim a stage passed from a tool's return value alone.

## Environment

Read [`../../MIGRATIONS.md`](../../MIGRATIONS.md) before changing anything on a live seat: it
carries the failures that a GitHub issue cannot (a seat that stopped answering, a publish that
timed out, drawings a scan left open, sysvars a crash left changed).

- **OS / CAD**: Windows with full AutoCAD running (live COM backend) for sheet-set publishing and interactive seat operations; `ezdxf` handles headless DXF operations on any platform.
- **Python**: 3.11+ environment with `auto-autocad-mcp` installed (and `pypdf` for PDF verification).
- **COM Timeout**: Shopdrawings open much slower than the 20s default. Raise the call budget before driving large sets:

```powershell
$env:AUTOCAD_MCP_BACKEND = "com"
$env:COM_CALL_TIMEOUT = "300"
```

- **Expected modal dialogs**: During publish, AutoCAD may show `"Sheet Set Manager - DST File Not Found"`. Only dialogs listed in `auto_autocad/dialogs.py::KNOWN_DIALOGS` may be dismissed automatically; never auto-dismiss an unknown dialog.
- **Headless DWG note**: In released `autocad-mcp-pro>=1.8.0,<1.9`, headless `.dwg` **reads** use the **ODA File Converter** or AutoCAD's `accoreconsole.exe`, while headless `.dwg` **writes** use the **ODA File Converter** only. Headless `.dwg` writing via `accoreconsole.exe` is not included in released `autocad-mcp-pro` 1.8.0 and currently has no public release; without ODA File Converter, export as `dxf` or run on a live AutoCAD COM seat.

## Stage 1 — Drawing List

Module: `auto_autocad/source_list.py` (`source_table.py` for `ACAD_TABLE`).

- Reads the base design's drawing list DWG (`source.kind = "text_grid"` or `"acad_table"`) and mints project codes matching `<codes.prefix>-<group>.<seq>.<sheet>`.
- Tool: `auto_source_list(path=..., out=..., fmt="xlsx"|"csv"|"dwg"|"dxf")` (replace `auto_` with your profile's `app.tool_prefix` if customized).
- To validate or export an already-assembled list: `auto_drawing_list(entries=..., path=..., fmt=...)`.
- Check the returned `issues` list for rows without codes, tower/plan mismatches, or numbering gaps.

## Stage 2 — Title-Block / Project-Frame Sheets

Module: `auto_autocad/sheets.py`.

- Two modes:
  - **ISO title block** (default): draws an ISO frame and title block onto each layout.
  - **Project xref frame**: pass `frame="<path-to-frame.dwg>"` to attach the project's xref frame on every layout and populate `sheets.value_cells` from your profile.
- Tool: `auto_sheet_build(entries=..., frame=..., frame_scale=1.0, revision=..., save=True, output=...)`.
- Pass the entries produced in Stage 1 so sheet layouts carry consistent drawing codes. Note that xref-frame mode requires `output` when `save=True` (`.dwg` on COM, `.dxf` headless).

## Stage 3 — Sheet Set & Grey PDF Publish

Modules: `auto_autocad/discover.py`, `auto_autocad/sheetset.py`, `auto_autocad/xrefs.py`.

1. Run `auto_seat_health` to confirm AutoCAD is responsive and no modal dialog is blocking COM.
2. Run `auto_xref_repair(dry_run=True)` on open drawings if xrefs need re-pointing.
3. Run `auto_plot_preflight` to verify plot devices, paper sizes, and installed `.ctb`/`.stb` plot styles.
4. Discover or supply the sheet list (`auto_sheet_discover`), order/pin sheets as required by your drawing list, and call `auto_sheet_set(..., publish=True, order=True, pin=..., plot_style=...)`.

**Critical AutoCAD `-PUBLISH` behavior:**
- Multi-sheet `-PUBLISH` reads each sheet's page setup from the **DWG file on disk**, ignoring in-memory-only `StyleSheet` edits when plotting multiple layouts. If you are preparing a permanent handover pack (including a `.dst` Sheet Set built via AutoCAD's `AcSmSheetSetMgr` COM API), ensure each drawing's page setup is saved to disk with the project `.ctb` before publishing.
- Judge success by the published PDF appearing on disk with a fresh modification timestamp, not solely by the `-PUBLISH` command return value.

## Stage 4 — Material & Layer Takeoff

Modules: `auto_autocad/materials.py`, `auto_autocad/takeoff.py`.

- **Material takeoff**: `auto_material_takeoff(path=..., out=..., fmt="xlsx", with_images=True)`
  - Classifies geometry into `conduit`, `wire`, and `device` using `materials.rules` regexes from the profile, pairs annotations within `materials.pair_tolerance`, and optionally renders symbol PNGs into the XLSX output.
- **Layer takeoff**: `auto_layer_takeoff(unit="m", path=..., fmt="csv"|"xlsx")`
  - Counts entities and sums drawn lengths per layer on the currently bound drawing.

## Stage 5 — Verify & Deliver

Before reporting completion or zipping a handover package, verify the output PDF on disk:

```powershell
$PY = "$env:VIRTUAL_ENV\Scripts\python.exe"
& $PY "<path-to-skill>/scripts/check_pdf.py" "<path-to-published.pdf>" --expect-pages <N>
```

Check and report all four criteria with exact numbers:
1. PDF page count matches the expected sheet count (`.dst` / `.dsd` sheet count).
2. `TOTAL NON-GREY OPS: 0` (when publishing with a monochrome/screened CTB).
3. PDF bookmark order matches the drawing list order.
4. Delivery folder contains no `.bak`, `.ds$`, or temporary staging leftovers (close AutoCAD before deleting `.ds$` lock files).

## Contributing back from a job

This pipeline grows from real jobs. Read `references/contributing.md` (it travels with this skill) or the full [`../../CONTRIBUTING.md`](../../CONTRIBUTING.md) before you add anything to it.

- **Two triggers.** (a) You noticed a repeat — the same tool sequence, the same manual step outside the tools (a sysvar, a dialog clicked past), the same throw-away script twice, the same project value typed on every call. Finish the job, then ask once, in one line, what to do with it; do not implement it before the answer. (b) The user says to keep it ("save this", "make it reusable", "lưu lại") — capture it in the same turn and say which rung of the ladder it lands on.
- **The ladder, lowest rung first.** A project *value* → a profile key. A project *procedure* → a recipe at `<project>/docs/recipes/<name>.md`. A *capability* the tools cannot express → a module in `auto_autocad/` plus a tool in `server.py`, with tests. A *seat failure* → a `MIGRATIONS.md` entry. A tool is the last resort.
- **Write the capture** to `auto-autocad.candidates.md` at the project root (beside the profile), one entry per candidate, using the template in `references/contributing.md`. Never in this public repository, never with client names or credentials.
- **A candidate ships with** a test against `tests/fakes.py`, live evidence with numbers from a copy of a real drawing, a `CHANGELOG.md` line under *Unreleased*, a `MIGRATIONS.md` line if the seat or an old profile is affected, and a PR — `main` moves only when the owner says so.
