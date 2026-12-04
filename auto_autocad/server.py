"""auto-autocad-mcp -- the shopdrawing extension server (FastMCP 3.x).

Twelve tools over the AutoCAD MCP Pro core, which is imported as a library
(``backends``, ``engineering``, ``config``, ``security``): every tool acts on
the drawing the backend is bound to, exactly like the core's own tools.

    python -m auto_autocad.server                # STDIO (default)
    auto-autocad-mcp --transport http --port 8010

Configuration is the core's: ``AUTOCAD_MCP_BACKEND`` (auto|com|ezdxf),
``CAD_PROGID``, ``CAD_LAUNCH``, ``ALLOWED_PATHS``.

Every constant that belongs to *one* project -- the code prefix, the plot
style, the source layer, the frame's value cells, material units, and even the
server's and its tools' names -- is read from the project profile at startup
(``auto-autocad.profile.json`` in the working directory, or
``$AUTO_AUTOCAD_PROFILE``), not hard-coded here. A tool argument still wins over
the profile, and the profile wins over the built-in defaults.
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
from pathlib import Path

from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.lifespan import lifespan

import config
from security import (
    DIRECTORY,
    KINDS_DRAWING,
    KINDS_DWG,
    KINDS_PDF,
    KINDS_REPORT,
    KINDS_TABLE,
    validate_path,
)

from . import __version__
from . import dialogs, reliability, takeoff, xrefs
from .cad_export import export_drawing
from .catalog import as_dicts, from_dicts, headings, to_rows
from .discover import discover_sheets
from .export import deliver_table
from .materials import read_material_takeoff
from .profile import (
    ENV_VAR,
    PROFILE_FILENAME,
    Profile,
    active,
    load_profile,
)
from .sheets import build_sheets
from .sheetset import (
    DSD_KINDS,
    apply_plot_style,
    entry_rows,
    order_rows,
    plot_style_gaps,
    publish_set,
    restore_plot_style,
    write_dsd,
)
from .source_list import read_source_list

logging.basicConfig(
    level=config.settings.log_level,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("auto_autocad")

_WIN32 = sys.platform == "win32"


# ---------------------------------------------------------------------------
# Backend lifecycle (the core's _make_backend, kept local so the 15k-line core
# server module is never imported just to borrow it)
# ---------------------------------------------------------------------------


async def _make_backend():
    """Create the best available backend: COM on Windows, else ezdxf."""
    choice = config.settings.backend
    if choice == "ezdxf":
        from backends.ezdxf_backend import EzdxfBackend

        backend = EzdxfBackend()
        await backend.connect()
        return backend

    if choice in ("auto", "com") and _WIN32:
        try:
            from backends.com_backend import ComBackend

            backend = ComBackend()
            await backend.connect()
            log.info("Using COM backend (live AutoCAD control)")
            return backend
        except Exception as exc:
            log.warning("COM backend init failed (%s)", exc)
            if choice == "com":
                raise RuntimeError(f"COM backend requested but failed: {exc}") from exc

    from backends.ezdxf_backend import EzdxfBackend

    backend = EzdxfBackend()
    await backend.connect()
    log.info("Using ezdxf backend (headless mode)")
    return backend


@lifespan
async def app_lifespan(server):
    """One backend for the server's lifetime, and the profile read at import."""
    backend = None
    profile = _BOOT
    log.info(
        "profile: %s (%s%s)",
        profile.value("project", ""),
        profile.source,
        f":{profile.path}" if profile.path else "",
    )
    try:
        backend = await _make_backend()
        log.info("backend ready: %s", backend.name)
        yield {"backend": backend, "profile": profile}
    finally:
        if backend is not None:
            try:
                await backend.disconnect()
            except Exception as exc:
                log.warning("backend disconnect failed: %s", exc)


def _backend(ctx: Context):
    """The lifespan backend, or a ToolError naming why it is unavailable."""
    backend = ctx.lifespan_context.get("backend")
    if backend is None:
        error = ctx.lifespan_context.get("init_error", "backend not initialized")
        raise ToolError(f"AutoCAD backend unavailable: {error}")
    return backend


def _profile(ctx: Context) -> Profile:
    """The lifespan profile, or the process-wide active one outside a run."""
    return ctx.lifespan_context.get("profile") or active()


def _table_path(path: str) -> str:
    """A deliverable table's path: a spreadsheet (CSV/XLSX) or a drawing (DWG/DXF)."""
    validate_path(path, allow_write=True, kinds=KINDS_TABLE + KINDS_DRAWING)
    return path


#: The profile as resolved here, at *import*, and the identity it gives this
#: server: ``project`` + ``app.title`` name it, ``app.tool_prefix`` names every
#: tool (``<tool_prefix>_seat_health``, ``<tool_prefix>_sheet_set``...). FastMCP
#: names the server and its tools once, when they are registered, so the identity
#: cannot wait for the lifespan's first run -- it is read from the same file the
#: lifespan reads (``auto-autocad.profile.json`` in the working directory, or
#: ``$AUTO_AUTOCAD_PROFILE``). With no file the built-in neutral identity is used
#: -- a project-less title and the generic ``auto`` tool prefix -- so the server
#: still starts; a real project names itself through its own profile.
_BOOT = load_profile()
_PROJECT: str = _BOOT["project"]
_TITLE: str = _BOOT["app"]["title"]
TOOL_PREFIX: str = _BOOT["app"]["tool_prefix"]
_SERVER_NAME = f"{_PROJECT} {_TITLE}".strip()
_LEAD = f"{_PROJECT} " if _PROJECT else ""

mcp = FastMCP(
    name=_SERVER_NAME,
    instructions=(
        f"{_LEAD}electrical shopdrawing helpers, on top of AutoCAD "
        "MCP Pro. Tools act on the currently bound drawing. "
        f"{TOOL_PREFIX}_seat_health reports whether the seat is ready and whether a modal "
        f"dialog is blocking it. {TOOL_PREFIX}_xref_repair re-points unresolved external "
        f"references by basename (dry_run first). {TOOL_PREFIX}_plot_preflight checks every "
        "layout's plot style, device, scale and paper, and reads the plot log's "
        f"warnings. {TOOL_PREFIX}_drawing_list validates a supplied index and writes it to "
        f"CSV/XLSX. {TOOL_PREFIX}_source_list rebuilds the base design's drawing list from "
        f"its DWG table and mints the project codes. {TOOL_PREFIX}_sheet_build draws an "
        "ISO A3 frame + title block per index "
        f"entry, one layout each. {TOOL_PREFIX}_sheet_set groups shopdrawings into one "
        "publish set (a .dsd sheet list) and can publish it to a single "
        f"multi-page PDF. {TOOL_PREFIX}_sheet_discover lists the (dwg, layout) sheets under "
        f"a folder, so a set need not be listed by hand. {TOOL_PREFIX}_layer_takeoff counts "
        f"and sums length per layer and can write CSV/XLSX. {TOOL_PREFIX}_material_takeoff "
        "lists a shopdrawing's materials -- conduit, wire, devices -- with the "
        "quantities computed from its geometry, the sheet's own type tables and "
        "symbol images, and can write them to XLSX with a picture per row. "
        "Tables are written to CSV/XLSX, or -- when the project's profile lists "
        "the DWG/DXF format -- as a drawing: the table drawn into a new drawing "
        f"and the file written out. {TOOL_PREFIX}_drawing_export writes the bound drawing "
        "itself out as a DWG or a DXF. "
        f"Every project-specific default -- code prefix, plot style, source "
        f"layer, frame cells, material units -- comes from the project profile "
        f"({PROFILE_FILENAME} in the working directory, or ${ENV_VAR}); a tool "
        f"argument overrides it per call. {TOOL_PREFIX}_profile reports the profile in use."
    ),
    lifespan=app_lifespan,
    version=__version__,
)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


@mcp.tool(
    name=f"{TOOL_PREFIX}_seat_health",
    annotations={"title": "seat health", "readOnlyHint": True},
    tags={TOOL_PREFIX, "seat"},
)
async def seat_health(ctx: Context) -> dict:
    """Check the live seat before a job: is AutoCAD there, and is anything blocking it?

    ``ready`` is false when a modal dialog holds the seat -- the one state that
    stalls a COM call outright, which on this project is AutoCAD's *Sheet Set
    Manager - DST File Not Found* box. Dialogs whose title is not recognised are
    named in ``unknown_dialogs`` and left alone. A box the running job raised for
    itself -- AutoCAD's plot/publish progress box -- comes back under
    ``running_dialogs``: the seat is busy, not waiting on an answer. The same
    drawing open more than once, and a seat with nothing open, come back as
    ``warnings``: they change how a job should run, not whether it can. Nothing is
    asked of COM while a dialog is up -- that is the call the box would hold -- so
    the block is reported at once and ``document_count`` comes back as null.
    """
    await ctx.info("Checking seat health")
    return await reliability.seat_health(_backend(ctx))


@mcp.tool(
    name=f"{TOOL_PREFIX}_xref_repair",
    annotations={"title": "xref repair", "readOnlyHint": False, "destructiveHint": False},
    tags={TOOL_PREFIX, "xref"},
)
async def xref_repair(
    ctx: Context,
    search_roots: list[str] | None = None,
    dry_run: bool = True,
    reload: bool = True,
    max_files: int = 20000,
    attempts: int = 4,
) -> dict:
    """Re-point unresolved external references at a file with the same basename.

    Reports every reference: one whose file is present is ``resolved``; one with
    no candidate is ``not_found``; one with several is ``ambiguous`` (never
    picked); the rest are repaired. The drawing's own folder is searched first,
    then ``search_roots``. Run with ``dry_run`` (the default) to see the plan.

    A COM ``busy`` failure -- measured right after the seat starts -- is retried
    up to ``attempts`` times, clearing any known dialog between tries; every other
    failure is raised as it is.
    """
    await ctx.info("Sweeping external references")
    return await reliability.call_with_retry(
        lambda: xrefs.xref_repair(
            _backend(ctx),
            search_roots=search_roots,
            dry_run=dry_run,
            reload=reload,
            max_files=max_files,
        ),
        attempts=attempts,
        before_attempt=lambda _attempt: dialogs.dismiss_known(),
    )


@mcp.tool(
    name=f"{TOOL_PREFIX}_plot_preflight",
    annotations={"title": "plot preflight", "readOnlyHint": True},
    tags={TOOL_PREFIX, "plot"},
)
async def plot_preflight(
    ctx: Context,
    layouts: list[str] | None = None,
    log_limit: int = 25,
) -> dict:
    """Check every paper-space layout's plot readiness, plus the plot log.

    Flags an unassigned or uninstalled plot style (.ctb/.stb), and a missing
    device, scale or paper size. ``layouts`` limits the check to named tabs. The
    plot log's own last records are included, each marked ``warning`` for
    AutoCAD's ``Plotted with Warning(s)`` status.
    """
    await ctx.info("Running plot preflight")
    return await xrefs.plot_preflight(_backend(ctx), layouts=layouts, log_limit=log_limit)


@mcp.tool(
    name=f"{TOOL_PREFIX}_drawing_list",
    annotations={"title": "drawing list", "readOnlyHint": False, "destructiveHint": False},
    tags={TOOL_PREFIX, "sheet"},
)
async def drawing_list(
    ctx: Context,
    entries: list[dict] | None = None,
    path: str | None = None,
    fmt: str | None = None,
) -> dict:
    """Validate a supplied drawing index and, with ``path``, write it out.

    Each entry is ``{code, title, building?, sheet?, revision?, scale?}``. A code
    is upper-cased and carried verbatim; one missing the project prefix (the
    profile's ``codes.prefix``) is flagged but kept, and a row with no code is
    dropped (see ``issues``). Without ``path`` the validated rows come back only.
    """
    prof = _profile(ctx)
    listing = prof["list"]
    await ctx.info(f"Building a drawing list of {len(entries or [])} entries")
    records, issues = from_dicts(
        entries,
        prefix=prof["codes"]["prefix"],
        default_revision=listing["default_revision"],
        default_scale=listing["default_scale"],
    )
    columns = listing["columns"]
    header = headings(columns=columns, table=listing["headings"])
    rows = to_rows(records, columns=columns)
    out = {
        "ok": True,
        "columns": header,
        "entries": as_dicts(records),
        "rows": rows,
        "count": len(records),
        "issues": issues,
        "written": None,
    }
    if path:
        out["written"] = await deliver_table(
            _backend(ctx), _table_path(path), header, rows, ["text"] * len(header),
            fmt=fmt, sheet_title="Drawing list",
            formats=tuple(prof["export"]["formats"]), profile=prof,
        )
    return out


@mcp.tool(
    name=f"{TOOL_PREFIX}_source_list",
    annotations={"title": "source list", "readOnlyHint": True},
    tags={TOOL_PREFIX, "sheet"},
)
async def source_list(
    ctx: Context,
    path: str,
    layer: str = "",
    kind: str = "",
    order: str = "list",
    include_catalog: bool = True,
    sheet: int = 1,
    out: str | None = None,
    fmt: str | None = None,
) -> dict:
    """Rebuild the base design's drawing list and mint the project's own codes.

    ``kind`` names the reader (the profile's ``source.kind`` when left blank).
    ``text_grid`` -- the default -- reads the ``.dwg`` headless (the core
    converts it; the input is never written), rebuilds its text table (the
    profile's ``source.layer``, ``e-text`` by default) row by row. ``acad_table``
    reads a real ``ACAD_TABLE`` instead, through the live seat: the source
    drawing is brought into AutoCAD and its table read by one AutoLISP call, so
    the seat is left on that drawing -- the one side effect of this otherwise
    read-only tool.

    Either way each row with a source code becomes a project entry (the
    profile's ``codes.prefix``). Section headers and rows with no code are
    reported in ``issues`` and left out; a tower/plan mismatch or a numbering
    gap is reported, not fixed.

    ``order="list"`` reads the left table then the right one; ``"row"``
    interleaves them top down. ``include_catalog=false`` drops the two
    drawing-list sheets. With ``out`` the list is also written to CSV/XLSX.
    """
    prof = _profile(ctx)
    await ctx.info(f"Reading the source drawing list at {path}")
    validate_path(path, kinds=KINDS_DWG)
    result = await read_source_list(
        path, layer=layer, kind=kind, order=order, include_catalog=include_catalog,
        sheet=sheet, backend=_backend(ctx), profile=prof,
    )
    if out:
        result["written"] = await deliver_table(
            _backend(ctx),
            _table_path(out),
            result["columns"],
            result["rows"],
            ["text"] * len(result["columns"]),
            fmt=fmt,
            sheet_title="Drawing list",
            formats=tuple(prof["export"]["formats"]),
            profile=prof,
        )
    return result


@mcp.tool(
    name=f"{TOOL_PREFIX}_sheet_build",
    annotations={"title": "sheet build", "readOnlyHint": False, "destructiveHint": False},
    tags={TOOL_PREFIX, "sheet"},
)
async def sheet_build(
    ctx: Context,
    entries: list[dict] | None = None,
    size: str = "",
    origin: tuple[float, float] = (0.0, 0.0),
    prefix: str = "",
    drawn_by: str = "",
    checked_by: str = "",
    date: str = "",
    company: str = "",
    frame: str | None = None,
    frame_scale: float | None = None,
    title_vi: str = "",
    revision: str | None = None,
    save: bool = False,
    output: str | None = None,
) -> dict:
    """Draw one layout per index entry: the ISO title block, or the project frame.

    A layout is created when it does not exist and drawn into when it does. Sheet
    numbers default to ``position/total`` and the revision to the entry's (the
    profile's ``list.default_revision`` if unset). ``save`` writes the drawing
    once every sheet is drawn.

    ``size`` and the project frame's own geometry come from the profile
    (``sheets.*``) unless given here. ``frame`` (a path to ``X-FRAME-E.dwg``)
    draws the project's own frame instead: the DWG is attached as an external
    reference on every layout, and the entry's code, title and scale are written
    into the frame's cells (``title_vi`` and ``revision`` fill their cells only
    when given). That path never writes the drawing the backend is bound to, so
    ``save`` requires ``output`` -- a new DWG (COM) or DXF (headless, which
    cannot write DWG).
    """
    framing = bool(frame)
    prof = _profile(ctx)
    await ctx.info(
        f"Drawing {len(entries or [])} {'project-frame' if framing else 'title-block'} sheets"
    )
    if framing:
        validate_path(frame, kinds=KINDS_DWG)
    if output:
        validate_path(output, allow_write=True, kinds=KINDS_DRAWING)
    listing = prof["list"]
    records, issues = from_dicts(
        entries,
        prefix=prefix or prof["codes"]["prefix"],
        default_revision=listing["default_revision"],
        default_scale=listing["default_scale"],
    )
    result = await build_sheets(
        _backend(ctx),
        entries=records,
        size=size,
        origin=origin,
        prefix=prefix,
        drawn_by=drawn_by,
        checked_by=checked_by,
        date=date,
        company=company,
        frame=frame,
        frame_scale=frame_scale,
        title_vi=title_vi,
        revision=revision,
        save=save,
        output=output,
        profile=prof,
    )
    result["issues"] = issues
    return result


@mcp.tool(
    name=f"{TOOL_PREFIX}_sheet_discover",
    annotations={"title": "sheet discover", "readOnlyHint": True},
    tags={TOOL_PREFIX, "sheet"},
)
async def sheet_discover(
    ctx: Context,
    root: str,
    include: list[str] | None = None,
    exclude: list[str] | None = None,
    exclude_empty: bool = True,
    max_drawings: int = 500,
) -> dict:
    """List the ``(dwg, layout)`` sheets under ``root``, instead of listing them by hand.

    Every drawing is opened to read its layouts, so this is a seat job, not a
    file scan; ``Model`` is never a sheet and a layout with no paper (AutoCAD's
    spare tabs plot on 0x0) is left out unless ``exclude_empty=false``.
    ``include`` / ``exclude`` are fnmatch globs against each drawing's path
    *relative to* ``root`` (``"01. Shopdrawing/*.dwg"``); an excluded drawing is
    named in ``skipped``, and one that will not open in ``issues``. Rows are
    sorted by drawing then layout, so two calls on one tree agree.

    The drawings the scan opened stay open: closing them from this session took
    AutoCAD 2027 down in testing (``auto_autocad.seat_drain``). Drain the seat
    afterwards with ``python -m auto_autocad.seat_drain --under <root>``.
    """
    await ctx.info(f"Discovering sheets under {root}")
    return await discover_sheets(
        _backend(ctx),
        root=root,
        include=include,
        exclude=exclude,
        exclude_empty=exclude_empty,
        max_drawings=max_drawings,
    )


@mcp.tool(
    name=f"{TOOL_PREFIX}_sheet_set",
    annotations={"title": "sheet set", "readOnlyHint": False, "destructiveHint": False},
    tags={TOOL_PREFIX, "sheet"},
)
async def sheet_set(
    ctx: Context,
    entries: list[dict] | None = None,
    dsd_path: str = "",
    pdf_path: str = "",
    base_dir: str = "",
    publish: bool = False,
    discover: bool = False,
    include: list[str] | None = None,
    exclude: list[str] | None = None,
    allow_missing_styles: bool = False,
    order: bool = False,
    pin: list[dict] | None = None,
    plot_style: str = "",
) -> dict:
    """Group shopdrawings into one publish set and, with ``publish``, plot it.

    Each entry is ``{dwg, layout, setup?}``: the drawing to take the sheet from,
    the layout tab on it, and optionally the page setup to plot that sheet with
    (blank = the layout's own). ``dwg`` may be relative to ``base_dir``.

    With ``discover`` (and no ``entries``) the sheet list is read from the tree
    under ``base_dir`` instead of being supplied: every drawing's paper-space
    layouts, minus the empty ones, ordered by drawing then layout. ``include`` /
    ``exclude`` narrow that scan.

    The set is written as a ``.dsd`` sheet list at ``dsd_path`` -- the file
    AutoCAD's Publish dialog and ``-PUBLISH`` both read -- and ``pdf_path`` is
    the single multi-page PDF the set targets (default: ``dsd_path`` with a
    ``.pdf`` suffix). ``publish`` runs ``-PUBLISH`` on the live backend and
    reports the PDF it wrote; a row whose drawing is not on disk is reported in
    ``issues`` and left out, since ``-PUBLISH`` fails the whole job on it.

    Publishing holds the seat clear of the *DST File Not Found* dialog (the Sheet
    Set Manager is stopped from opening itself for the duration, and a box that
    still appears is pressed away), and judges success by the PDF on disk: see
    ``publish_set`` for the ``state`` it reports.

    Before publishing, every sheet's layout is read and its plot style checked
    against the styles AutoCAD has installed. A sheet naming a style that is not
    installed -- ``-PUBLISH`` would plot it anyway, leaving a warning only in the
    plot log -- blocks the run: nothing is plotted and ``plot_styles`` names the
    gap. Fix the layout's page setup (or install the style file) and publish
    again; pass ``allow_missing_styles`` to publish despite a known gap (the
    ``overridden`` flag in ``plot_styles`` says the override was used).

    A set published straight from discovery comes out in *discovery* order --
    by drawing file name -- which is not the reference OUTPUT's order. ``order``
    reorders the sheets the way OUTPUT groups them: by the sheet number a layout
    ends with (every ``.01`` sheet, then every ``.02``), and by code inside a
    run. The sheets that belong to no run, or that close one, are named in
    ``pin`` (``{"layout": ..., "where": "first" | "last"}``): the drawing list
    goes ``first``, the elevation and the title ``last`` in their own run. A
    layout whose name carries no sheet number (the elevation is laid out as
    plain ``Layout1``) names the run it closes: ``"run": "01"``. See
    ``order_rows``.

    ``plot_style`` moves every sheet onto one plot style for the run -- the
    project's own colour table (the profile's ``plot.style``, and the default
    when this is left blank), which is what gives OUTPUT its screened grey
    background, where the INPUT layouts are not uniform -- and takes the change
    back once the set is plotted, so no drawing is written. Because the run
    replaces every layout's style anyway, a forced style is not blocked by the
    styles the layouts already name: the change the seat did not take is in
    ``plot_style_change``, and what the undo put back in ``plot_style_restored``.
    """
    await ctx.info(f"Grouping {len(entries or [])} sheets into a publish set")
    prof = _profile(ctx)
    plot = prof["plot"]
    plot_style = str(plot_style or "").strip() or plot["style"]
    if not str(dsd_path or "").strip():
        raise ToolError(f"{TOOL_PREFIX}_sheet_set: dsd_path is required")
    validate_path(dsd_path, allow_write=True, kinds=DSD_KINDS)
    if base_dir:
        validate_path(base_dir, kinds=DIRECTORY)

    discovered = None
    if discover and not entries:
        if not base_dir:
            raise ToolError(f"{TOOL_PREFIX}_sheet_set: base_dir is required to discover sheets")
        found = await discover_sheets(
            _backend(ctx), root=base_dir, include=include, exclude=exclude
        )
        if not found.get("ok"):
            raise ToolError(
                f"{TOOL_PREFIX}_sheet_set: discovery failed — {found.get('error')}"
            )
        entries = [{"dwg": row["dwg"], "layout": row["layout"]} for row in found["sheets"]]
        discovered = {
            "root": found["root"],
            "drawings_scanned": found["drawings_scanned"],
            "count": found["count"],
            "sheets": entries,
            "skipped": found["skipped"],
            "issues": found["issues"],
        }

    rows, issues = entry_rows(entries, base_dir=base_dir or None)
    if not rows:
        raise ToolError(
            f"{TOOL_PREFIX}_sheet_set: no usable sheet — "
            "every entry is missing a drawing or a layout"
        )
    if order:
        rows = order_rows(
            rows,
            pin=pin,
            pin_where=plot["pin_where"],
            pattern=re.compile(plot["sheet_number_re"]),
        )

    target_pdf = str(pdf_path or "").strip() or str(Path(dsd_path).with_suffix(".pdf"))
    validate_path(target_pdf, allow_write=True, kinds=KINDS_PDF)

    out = {
        "ok": True,
        "issues": issues,
        "discovered": discovered,
        "dsd": write_dsd(
            dsd_path,
            rows,
            output_pdf=target_pdf,
            version=plot["dsd_version"],
            minor_version=plot["dsd_minor_version"],
            target_type=plot["target_single_file"],
        ),
        "published": None,
    }
    if publish:
        styles = await plot_style_gaps(
            _backend(ctx),
            rows,
            allow_missing_styles=allow_missing_styles or bool(plot_style),
        )
        out["plot_styles"] = styles
        if styles["blocked"]:
            out["ok"] = False
            out["error"] = (
                f"{TOOL_PREFIX}_sheet_set: publish blocked — "
                f"{styles['gap_count']} sheet(s) name a plot style AutoCAD does not have; "
                "fix the layout's page setup (or install the style) and publish again"
            )
            return out
        change = None
        async with reliability.seat_guard(_backend(ctx)):
            try:
                if plot_style:
                    change = await apply_plot_style(_backend(ctx), rows, plot_style)
                    out["plot_style_change"] = {
                        "style": change["style"],
                        "applied": change["count"],
                        "failed": change["failed"],
                    }
                out["published"] = await publish_set(
                    _backend(ctx), dsd_path=dsd_path, pdf_path=target_pdf
                )
            finally:
                if change is not None:  # the plot is out (or failed): put the styles back
                    out["plot_style_restored"] = await restore_plot_style(_backend(ctx), change)
        out["ok"] = bool(out["published"]["ok"])
    return out


@mcp.tool(
    name=f"{TOOL_PREFIX}_layer_takeoff",
    annotations={"title": "layer takeoff", "readOnlyHint": False, "destructiveHint": False},
    tags={TOOL_PREFIX, "takeoff"},
)
async def layer_takeoff(
    ctx: Context,
    layers: list[str] | None = None,
    types: list[str] | None = None,
    unit: str = "m",
    path: str | None = None,
    fmt: str | None = None,
    max_entities: int = 200000,
) -> dict:
    """Count entities and sum length per layer over the model space.

    ``layers`` / ``types`` restrict the scan. Lengths are only summed where the
    core reported one (LINE / ARC / POLYLINE), converted from the drawing's own
    units to ``unit`` (mm, cm or m) using the profile's ``takeoff.length_units``.
    With ``path`` the table is written to CSV/XLSX.
    """
    prof = _profile(ctx)
    await ctx.info("Running layer takeoff")
    result = await takeoff.layer_takeoff(
        _backend(ctx),
        layers=layers,
        types=types,
        unit=unit,
        max_entities=max_entities,
        profile=prof,
    )
    if path:
        header, rows, kinds = takeoff.takeoff_table(
            result, headings=prof["takeoff"]["headings"]
        )
        result["written"] = await deliver_table(
            _backend(ctx), _table_path(path), header, rows, kinds, fmt=fmt,
            sheet_title="Takeoff",
            formats=tuple(prof["export"]["formats"]), profile=prof,
        )
    return result


@mcp.tool(
    name=f"{TOOL_PREFIX}_material_takeoff",
    annotations={"title": "material takeoff", "readOnlyHint": True},
    tags={TOOL_PREFIX, "takeoff"},
)
async def material_takeoff(
    ctx: Context,
    path: str,
    out: str | None = None,
    fmt: str | None = None,
    rules: str | None = None,
    unit: str = "m",
    with_images: bool = True,
    images_dir: str | None = None,
) -> dict:
    """List a shopdrawing's materials and compute their quantities from geometry.

    The sheet's own tables name the types -- its legend and the conduit / wire
    quantity tables -- while the quantities, a placeholder ``(n)`` on the
    drawing, are computed here: conduit and wire by summed drawn length, devices
    by count. A conduit type is identified by its conductor count, so the
    geometry on every ``E-CD-…(nC)…`` layer of a type adds up into the table's
    row for it.

    The ``.dwg`` is read headless (the core converts it; the input is never
    written). Devices and wire carry a symbol block, rendered to PNG and, with
    ``out``, embedded in the XLSX's ``KÝ HIỆU`` column (CSV keeps the block's
    name as text instead). ``rules`` is an optional ``materials.map.json``
    overriding the layer rules from the profile's ``materials`` section. A layer
    no rule claims, a wire with no conduit to pair with, and a symbol that will
    not render are reported in ``issues``, never guessed.
    """
    prof = _profile(ctx)
    await ctx.info(f"Reading the material takeoff at {path}")
    validate_path(path, kinds=KINDS_DWG)
    if rules:
        validate_path(rules, kinds=KINDS_REPORT)
    if images_dir:
        validate_path(images_dir, allow_write=True, kinds=DIRECTORY)

    target_dir = images_dir
    if with_images and out and not target_dir:
        target_dir = str(Path(out).parent / f"{Path(out).stem}_symbols")

    result = await read_material_takeoff(
        path, rules=rules, unit=unit, with_images=with_images, images_dir=target_dir,
        profile=prof,
    )

    if out:
        images = None
        if result.get("images"):
            images = [[None] * len(result["columns"]) for _ in result["rows"]]
            for row_images, png in zip(images, result["images"]):
                if png:
                    row_images[1] = png
        result["written"] = await deliver_table(
            _backend(ctx),
            _table_path(out),
            result["columns"],
            result["rows"],
            result["kinds"],
            fmt=fmt,
            sheet_title="Material takeoff",
            images=images,
            formats=tuple(prof["export"]["formats"]),
            profile=prof,
        )
    return result


@mcp.tool(
    name=f"{TOOL_PREFIX}_drawing_export",
    annotations={"title": "drawing export", "readOnlyHint": False, "destructiveHint": False},
    tags={TOOL_PREFIX, "export"},
)
async def drawing_export(
    ctx: Context,
    path: str,
    fmt: str = "",
    version: str = "",
) -> dict:
    """Write the drawing the backend is bound to out as a DWG or a DXF.

    The one way to get the open drawing as a file of its own -- after a sheet
    build, say -- without touching it: nothing is drawn and the bound drawing is
    only read.

    The format is ``fmt`` or ``path``'s suffix. ``dxf`` is always written;
    ``dwg`` is written through ``drawing_export_dwg`` with ``version`` (the
    profile's ``export.dwg_version`` when left blank), which headless needs the
    ODA File Converter and returns a typed refusal (``dwg_write``) without one,
    while a live seat writes DWG natively.
    """
    prof = _profile(ctx)
    await ctx.info(f"Writing the bound drawing to {path}")
    validate_path(path, allow_write=True, kinds=KINDS_DRAWING)
    return await export_drawing(
        _backend(ctx), path, fmt=fmt or None, version=version, profile=prof
    )


@mcp.tool(
    name=f"{TOOL_PREFIX}_profile",
    annotations={"title": "profile", "readOnlyHint": True},
    tags={TOOL_PREFIX, "profile"},
)
async def profile(ctx: Context) -> dict:
    """Report the project profile this server is running with.

    ``source`` says where it came from -- ``default`` (the built-in defaults),
    ``cwd`` (``auto-autocad.profile.json`` in the working directory) or
    ``env`` (``$AUTO_AUTOCAD_PROFILE``) -- and ``path`` names the file when there is
    one. ``profile`` is the merged profile the tools read: every constant a new
    project would set, so you can see the run's defaults without reading code.
    A tool argument still overrides any of them for a single call.
    """
    await ctx.info("Reporting the active project profile")
    prof = _profile(ctx)
    out = prof.describe()
    out["profile"] = prof.as_dict()
    return out


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description=f"Run the {_SERVER_NAME} server"
    )
    parser.add_argument("--transport", default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8010)
    args = parser.parse_args()

    if args.transport == "stdio":
        mcp.run()
        return
    if args.host not in ("127.0.0.1", "localhost", "::1") and not config.settings.allow_remote_http:
        raise SystemExit(
            f"refusing to bind {args.host}: set ALLOW_REMOTE_HTTP=true to serve off-loopback"
        )
    mcp.run(transport=args.transport, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
