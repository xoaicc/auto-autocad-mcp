"""The shopdrawing set: a .dsd sheet list, published to one PDF.

Step 3 of the workflow groups the shopdrawings into a single set and plots them
together. The Sheet Set Manager's own container (``.dst``) cannot be filled from
here: ``AcSm`` is registered ``InProcServer32`` (``AcSmComponents.dll``), so it
loads into *this* process, and its ``ImportSheet`` dereferences an AcDb context
that only exists inside ``acad.exe`` -- measured as ``access violation reading
0x10`` even with AutoCAD open. AutoCAD's PUBLISH consumes a plain-text Drawing
Set Description (``.dsd``) instead, which groups layouts *across* drawings the
same way and which ``-PUBLISH`` reads with no dialog, so this module writes that
file and, when asked, runs the publish through the live backend.

Format
------
The one AutoCAD's own batch plot writes and ``-PUBLISH`` reads: a
``[DWF6Version]`` / ``[DWF6MinorVersion]`` preamble, one ``[DWF6Sheet:<name>]``
block per sheet (its drawing, its layout, and the page setup to plot it with),
then a ``[Target]`` block naming the single output file for the whole set in
``DWF``. Every line is ``Key=Value`` and every path is double-quoted: the
project folder has a space in its name, and the parser splits an unquoted value
at the first space.

The sheet list is *handed to* ``-PUBLISH`` through LISP, not typed at its
prompt: measured on AutoCAD 2027, a path with a space is refused by that prompt
even when quoted ("Please verify the correct path was given"), where a LISP
string argument passes through as one token.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path

from .discover import ensure_open
from .profile import DEFAULT_PROFILE
from .xrefs import plot_field_unset

log = logging.getLogger("auto_autocad.sheetset")

__all__ = [
    "DSD_KINDS",
    "PIN_WHERE",
    "PROJECT_STYLE",
    "TARGET_SINGLE_FILE",
    "apply_plot_style",
    "dsd_text",
    "entry_rows",
    "order_rows",
    "plot_style_gaps",
    "publish_set",
    "restore_plot_style",
    "sheet_code",
    "sheet_tail",
    "style_expression",
    "write_dsd",
]

#: Drawing extensions a sheet list may name.
DSD_KINDS: tuple[str, ...] = (".dsd",)

#: ``[Target] Type``: 6 = one file for the whole set (one multi-page PDF), 1 =
#: one file per sheet. The reference output is a single PDF, so 6. Not a literal
#: of its own: it is the built-in profile's ``plot.target_single_file``, and the
#: runtime profile still overrides it per run.
TARGET_SINGLE_FILE: int = DEFAULT_PROFILE["plot"]["target_single_file"]

#: The DSD revision AutoCAD's own batch plot writes (``plot.dsd_version`` /
#: ``plot.dsd_minor_version``).
DSD_VERSION: int = DEFAULT_PROFILE["plot"]["dsd_version"]

#: The ``[DWF6MinorVersion]`` AutoCAD writes after the version block.
DSD_MINOR_VERSION: int = DEFAULT_PROFILE["plot"]["dsd_minor_version"]

#: The style a uniform run plots every sheet through: the project's own colour
#: table, which maps a drawing's ACI colours to pen weights and screening.
#: OUTPUT is *not* monochrome -- it carries that grey hierarchy -- and the INPUT
#: layouts are not uniform (some name a style that ships nowhere), so a run that
#: must match OUTPUT names this and every sheet is moved onto it for the plot
#: (then taken back). It is the built-in profile's ``plot.style``; the runtime
#: profile overrides it per run.
PROJECT_STYLE: str = DEFAULT_PROFILE["plot"]["style"]

#: Where ``order_rows`` may pin a sheet: the head of the whole set, or the end
#: of the ``.NN`` run the sheet's own layout belongs to.
PIN_WHERE = ("first", "last")

#: The trailing sheet number that groups a layout with its siblings: ``.01`` in
#: ``PRJ-SD-EP-24.006.01`` (a project profile's ``plot.sheet_number_re``).
_TAIL_RE = re.compile(r"\.(\d+)$")


def _section_name(dwg: Path, layout: str) -> str:
    """A ``[DWF6Sheet:...]`` name: drawing stem and layout, so two drawings that
    share a layout name do not collide inside one set."""
    return f"{dwg.stem}-{layout}"


def entry_rows(entries, *, base_dir=None) -> tuple[list[dict], list[dict]]:
    """Normalize shopdrawing entries into publish rows, plus one issue per bad row.

    Each entry is ``{dwg, layout, setup?}``; ``dwg`` is taken as given, or
    resolved against ``base_dir`` when it is not absolute. A row with no layout,
    or whose drawing is not on disk, is reported and left out: ``-PUBLISH``
    fails the whole job on a drawing it cannot open, so a bad row is never
    passed through.
    """
    rows: list[dict] = []
    issues: list[dict] = []
    for index, entry in enumerate(entries or []):
        if not isinstance(entry, dict):
            issues.append({"row": index, "error": "not an object"})
            continue
        raw = str(entry.get("dwg") or "").strip()
        layout = str(entry.get("layout") or "").strip()
        if not raw:
            issues.append({"row": index, "error": "missing dwg"})
            continue
        path = Path(raw)
        if not path.is_absolute() and base_dir:
            path = Path(base_dir) / path
        if not layout:
            issues.append({"row": index, "dwg": str(path), "error": "missing layout"})
            continue
        if not path.is_file():
            issues.append({"row": index, "dwg": str(path), "error": "drawing not found"})
            continue
        rows.append(
            {
                "dwg": str(path),
                "layout": layout,
                "setup": str(entry.get("setup") or "").strip(),
            }
        )
    return rows, issues


def sheet_tail(layout: str, *, pattern: re.Pattern = _TAIL_RE) -> str:
    """The sheet number a layout's name ends with (``"01"``), or ``""``.

    The reference OUTPUT groups a set by it: every ``.01`` sheet plots before
    every ``.02``. `pattern` is the project's sheet-number regex
    (``plot.sheet_number_re``); it defaults to :data:`_TAIL_RE`.
    """
    match = pattern.search(str(layout or "").strip())
    return match.group(1) if match else ""


def sheet_code(layout: str, *, pattern: re.Pattern = _TAIL_RE) -> str:
    """A layout's name without its trailing sheet number -- its sheet code."""
    return pattern.sub("", str(layout or "").strip())


def order_rows(rows, *, pin=None, pin_where=PIN_WHERE, pattern: re.Pattern = _TAIL_RE) -> list[dict]:
    """The set's sheets in publish order: by sheet number, then by code.

    OUTPUT groups a set by the number a layout ends with -- every ``.01`` sheet,
    then every ``.02`` -- and inside a run the sheets go by code. Discovery
    sorts by *drawing file name* instead, so a set published straight from it
    comes out in a different order from OUTPUT; this is that order.

    A sheet that belongs to no run, or that closes one, is named in `pin`:
    ``{"layout": ..., "where": "first" | "last"}``. ``"first"`` moves it to the
    head of the whole set (the drawing list); ``"last"`` to the end of the run
    its own sheet number belongs to (the elevation closing ``.01``, the title
    closing ``.02``). A pin on a layout no row carries is ignored.

    A layout whose name carries no sheet number -- the elevation is laid out as
    plain ``Layout1`` -- can name the run it closes itself: ``"run": "01"``.

    `pin_where` and `pattern` come from the profile (``plot.pin_where`` /
    ``plot.sheet_number_re``); each defaults to the module constant.
    """
    ordered = sorted(
        rows,
        key=lambda row: (
            sheet_tail(row["layout"], pattern=pattern),
            sheet_code(row["layout"], pattern=pattern).lower(),
        ),
    )
    where: dict[str, str] = {}
    runs_at: dict[str, str] = {}
    for item in pin or []:
        if not isinstance(item, dict):
            continue
        layout = str(item.get("layout") or "").strip()
        place = str(item.get("where") or "").strip().lower()
        if not layout or place not in pin_where:
            continue
        where[layout] = place
        run = str(item.get("run") or "").strip()
        if run:
            runs_at[layout] = run
    if not where:
        return ordered

    head = [row for row in ordered if where.get(row["layout"]) == "first"]
    runs: dict[str, list[dict]] = {}
    for row in ordered:
        if where.get(row["layout"]) == "first":
            continue
        runs.setdefault(
            runs_at.get(row["layout"]) or sheet_tail(row["layout"], pattern=pattern), []
        ).append(row)

    result = list(head)
    for tail in sorted(runs):
        group = runs[tail]
        result.extend(row for row in group if where.get(row["layout"]) != "last")
        result.extend(row for row in group if where.get(row["layout"]) == "last")
    return result


def dsd_text(
    rows,
    *,
    output_pdf: str,
    version: int = DSD_VERSION,
    minor_version: int = DSD_MINOR_VERSION,
    target_type: int = TARGET_SINGLE_FILE,
) -> str:
    """The ``.dsd`` that publishes `rows`, in order, into one multi-page PDF.

    Every path is quoted (the project folder has a space in it). ``Setup=``
    blank means each layout is plotted through its own page setup -- a set may
    assign its plot style per layout, not per publish job. The ``[Target]``
    file is named in ``DWF``; a ``DWG`` key there is ignored and the seat then
    reports "No output folder path specified".

    `version` / `minor_version` / `target_type` come from the profile
    (``plot.dsd_version`` / ``plot.dsd_minor_version`` / ``plot.target_single_file``);
    each defaults to the module constant.
    """
    target = Path(output_pdf)
    lines = [
        "[DWF6Version]",
        f"Ver={version}",
        "[DWF6MinorVersion]",
        f"MinorVer={minor_version}",
    ]
    for row in rows:
        dwg = Path(row["dwg"])
        lines.append(f"[DWF6Sheet:{_section_name(dwg, row['layout'])}]")
        lines.append(f'Dwg="{dwg}"')
        lines.append(f"Layout={row['layout']}")
        lines.append(f"Setup={row.get('setup', '')}")
        lines.append(f'OriginalSheetPath="{dwg}"')
        lines.append("Has Plot Port=0")
        lines.append("Has3DDWF=0")
    lines.append("[Target]")
    lines.append(f"Type={target_type}")
    lines.append(f'DWF="{target}"')
    lines.append(f'OUT="{target.parent}"')
    lines.append("PWD=")
    return "\n".join(lines) + "\n"


def write_dsd(
    path: str,
    rows,
    *,
    output_pdf: str,
    version: int = DSD_VERSION,
    minor_version: int = DSD_MINOR_VERSION,
    target_type: int = TARGET_SINGLE_FILE,
) -> dict:
    """Write the ``.dsd`` to `path`; report what it lists and what it targets.

    `version` / `minor_version` / `target_type` are handed to :func:`dsd_text`
    (the profile's ``plot.*`` values; each defaults to the module constant).
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        dsd_text(
            rows,
            output_pdf=output_pdf,
            version=version,
            minor_version=minor_version,
            target_type=target_type,
        ),
        encoding="utf-8",
    )
    return {
        "path": str(target),
        "bytes": target.stat().st_size,
        "sheets": len(rows),
        "drawings": len({row["dwg"] for row in rows}),
        "output_pdf": str(Path(output_pdf)),
    }


async def _settle(pdf: Path, before, *, timeout: float, interval: float = 1.0) -> tuple[str, tuple | None]:
    """Wait for `pdf` to appear or change, and say what it settled as.

    ``-PUBLISH`` is synchronous (``BACKGROUNDPLOT=0``), so the file is normally
    already there. The wait covers the one case that is not: the COM call gave up
    while the seat went on plotting, and the file lands a moment later. Running
    the command again in that window would plot the whole set twice, so the
    caller is told ``unchanged`` instead of being handed a false failure.
    """
    deadline = time.monotonic() + timeout
    stamp = _stamp(pdf)
    while True:
        stamp = _stamp(pdf)
        if stamp is not None and stamp != before:
            return "written", stamp
        if time.monotonic() >= deadline:
            break
        await asyncio.sleep(interval)
    if stamp is None:
        return "missing", None
    return ("unchanged" if before is not None else "written"), stamp


def _stamp(pdf: Path) -> tuple[float, int] | None:
    """``(mtime, size)`` of `pdf`, or ``None`` when it is not there."""
    try:
        stat = pdf.stat()
    except OSError:
        return None
    return (stat.st_mtime, stat.st_size)


#: What a PDF that did not come out means, per settle state.
_STATE_ERROR = {
    "missing": "PUBLISH returned but wrote no PDF — check the plot log",
    "unchanged": (
        "the PDF on disk did not change — the seat may still be plotting; "
        "not re-run, which would plot the set a second time"
    ),
}


def style_expression(layout: str, style: str) -> str:
    """The LISP that puts `style` on `layout` -- the field the page setup writes.

    A sheet plots through its own layout's page setup (the ``.dsd`` leaves
    ``Setup=`` blank), so this is how a whole set is moved onto one style for a
    run. ``vla-put-StyleSheet`` with a name AutoCAD does not have installed is
    ignored *silently* -- the value is left as it was, no error raised -- so the
    change can only be taken back by an undo, never by writing the old name back
    (see ``restore_plot_style``).
    """
    return (
        "(vl-load-com)"
        "(vla-put-StyleSheet "
        "(vla-item (vla-get-Layouts (vla-get-ActiveDocument (vlax-get-acad-object))) "
        f'"{layout}") "{style}")'
    )


async def apply_plot_style(backend, rows, style) -> dict:
    """Put `style` on every layout in `rows`, so the run plots as one style.

    Returns the change to hand to ``restore_plot_style``: what was set, what the
    layouts carried *before* (read here, so the restore can tell when it is
    done), and whatever would not take it. A drawing that will not open, or a
    layout the seat refuses, is reported and left out rather than failing the
    run -- the sheets that did take the style still plot as asked.
    """
    by_drawing: dict[str, list[dict]] = {}
    for row in rows:
        by_drawing.setdefault(str(row["dwg"]).lower(), []).append(row)

    applied: list[dict] = []
    failed: list[dict] = []
    before: dict[str, list] = {}
    for key, group in by_drawing.items():
        try:
            await ensure_open(backend, Path(group[0]["dwg"]))
            before[key] = await backend.page_setup_list()
        except Exception as exc:
            failed.extend(
                {"dwg": row["dwg"], "layout": row["layout"], "error": str(exc)[:200]}
                for row in group
            )
            continue
        for row in group:
            try:
                await backend.system_run_lisp(style_expression(row["layout"], style))
            except Exception as exc:
                failed.append(
                    {"dwg": row["dwg"], "layout": row["layout"], "error": str(exc)[:200]}
                )
                continue
            applied.append({"dwg": row["dwg"], "layout": row["layout"]})
    return {
        "style": style,
        "applied": applied,
        "failed": failed,
        "before": before,
        "count": len(applied),
    }


async def restore_plot_style(backend, change, *, max_steps: int = 12) -> dict:
    """Undo ``apply_plot_style``'s change, drawing by drawing.

    The style goes back by *undoing* the change, not by writing each layout's
    old name back: a layout whose own page setup names a style AutoCAD does not
    have installed keeps that name on the layout, and ``vla-put-StyleSheet``
    with it is refused silently -- so writing it back would restore nothing. Each
    drawing is read *before* anything is undone, and the undo is repeated only
    while the layouts still differ from what was read before the change: a seat
    that already carried the style took no change from ``apply_plot_style``, so
    there is no record of ours to undo and undoing would eat an edit that is not
    ours. A drawing that is still different after `max_steps` undos is reported
    in ``pending`` instead of being undone further.

    `max_steps` has to outlast the publish: the run applies the style, *plots*
    it (``publish_set`` sets ``PUBLISHCOLLATE``/``BACKGROUNDPLOT`` and runs
    ``-PUBLISH``), and only then restores. Every one of those is an undo record
    of its own, left *above* ours -- measured live, one
    drawing's own record was seven deep, and most records above it change
    nothing a ``page_setup_list`` can see, so "no observed change" is no reason
    to stop. Each undo is cheap and the loop ends the moment the layouts read as
    they did, so the cap is generous rather than tight.
    """
    by_drawing: dict[str, list[dict]] = {}
    for row in change.get("applied") or []:
        by_drawing.setdefault(str(row["dwg"]).lower(), []).append(row)
    before = change.get("before") or {}

    restored: list[str] = []
    pending: list[dict] = []
    undos = 0
    for key, group in by_drawing.items():
        dwg = group[0]["dwg"]
        wanted = {
            str(setup.get("layout", "")).lower(): str(setup.get("plot_style") or "")
            for setup in before.get(key, [])
        }
        layouts = {str(row["layout"]).lower() for row in group}
        try:
            await ensure_open(backend, Path(dwg))
            now = {
                str(setup.get("layout", "")).lower(): str(setup.get("plot_style") or "")
                for setup in await backend.page_setup_list()
            }
        except Exception as exc:
            pending.append({"dwg": dwg, "error": str(exc)[:200]})
            continue
        if all(now.get(layout) == wanted.get(layout) for layout in layouts):
            # The layouts already read as they did before the change -- either the
            # style never took (a seat that already carried it, so no undo record
            # was written) or it was taken and is already back. Undoing here would
            # eat an edit that is not ours, so nothing is undone.
            restored.append(dwg)
            continue
        for _ in range(max_steps):
            try:
                await ensure_open(backend, Path(dwg))
                await backend.drawing_undo()
                undos += 1
                now = {
                    str(setup.get("layout", "")).lower(): str(setup.get("plot_style") or "")
                    for setup in await backend.page_setup_list()
                }
            except Exception as exc:
                pending.append({"dwg": dwg, "error": str(exc)[:200]})
                break
            if all(now.get(layout) == wanted.get(layout) for layout in layouts):
                restored.append(dwg)
                break
        else:
            pending.append({"dwg": dwg, "error": "layouts still differ after undo"})
    return {"restored": restored, "pending": pending, "undos": undos}


async def plot_style_gaps(backend, rows, *, allow_missing_styles: bool = False) -> dict:
    """Every sheet whose layout names a plot style AutoCAD does not have installed.

    A sheet plots through its own page setup (the ``.dsd`` leaves ``Setup=``
    blank), so the style that decides a plot is the one on its *layout*, read
    here from the drawing itself. ``-PUBLISH`` plots such a sheet anyway -- the
    plot log then carries ``Incompatible or missing plot style`` -- so an
    unattended run only learns of a missing style once the whole set is out;
    reading the layouts first turns that into a list the caller can act on.

    An unreadable catalogue (``plot_style_list`` failing) is reported under
    ``error`` and nothing is called a gap -- the rule ``plot_preflight`` also
    follows: a catalogue that cannot be read is not a plot failure. ``blocked``
    is the whole verdict: true only when the catalogue was read *and* a gap was
    found *and* ``allow_missing_styles`` was not set, so neither an unreadable
    catalogue nor an explicit override blocks a publish. An override that
    actually suppressed a block is reported as ``overridden``.
    """
    installed: set[str] = set()
    try:
        for row in await backend.plot_style_list():
            if row.get("installed") is True:
                installed.add(str(row.get("name", "")).lower())
    except Exception as exc:
        return {
            "checked": False,
            "blocked": False,
            "overridden": False,
            "error": str(exc)[:200],
            "installed": [],
            "gaps": [],
            "gap_count": 0,
        }

    by_drawing: dict[str, list[dict]] = {}
    for row in rows:
        by_drawing.setdefault(str(row["dwg"]).lower(), []).append(row)

    gaps: list[dict] = []
    for group in by_drawing.values():
        try:
            await ensure_open(backend, Path(group[0]["dwg"]))
            setups = await backend.page_setup_list()
        except Exception as exc:  # a sheet that cannot be read is named, not passed
            gaps.extend(
                {
                    "dwg": row["dwg"],
                    "layout": row["layout"],
                    "issue": "layout could not be read",
                    "error": str(exc)[:200],
                }
                for row in group
            )
            continue
        styles = {
            str(setup.get("layout", "")).lower(): str(setup.get("plot_style") or "")
            for setup in setups
        }
        for row in group:
            style = styles.get(str(row["layout"]).lower())
            if style is None:
                gaps.append(
                    {"dwg": row["dwg"], "layout": row["layout"],
                     "issue": "layout not found in the drawing"}
                )
            elif plot_field_unset(style):
                gaps.append(
                    {"dwg": row["dwg"], "layout": row["layout"], "plot_style": style,
                     "issue": "no plot style assigned"}
                )
            elif style.lower() not in installed:
                gaps.append(
                    {"dwg": row["dwg"], "layout": row["layout"], "plot_style": style,
                     "issue": f"plot style {style!r} is not in AutoCAD's plot style folders"}
                )

    return {
        "checked": True,
        "blocked": bool(gaps) and not allow_missing_styles,
        "overridden": bool(gaps) and allow_missing_styles,
        "installed": sorted(installed),
        "gaps": gaps,
        "gap_count": len(gaps),
    }


async def _restore_sysvars(backend, previous: dict) -> dict:
    """Put the seat's own setvars back, best effort; a failure is reported.

    Runs after the plot settled. A setvar sent while the seat is still plotting
    is refused, and by then the PDF is already out, so nothing is lost by
    waiting. ``None`` means the value could not be read before the job, so there
    is nothing to put back.
    """
    restored: dict = {}
    for name, value in previous.items():
        if value is None:
            restored[name] = None
            continue
        try:
            await backend.system_set_variable(name, value)
            restored[name] = value
        except Exception as exc:
            log.warning("could not restore %s to %r: %s", name, value, exc)
            restored[name] = {"error": str(exc)[:200]}
    return restored


async def publish_set(backend, *, dsd_path: str, pdf_path: str, settle_s: float = 120.0) -> dict:
    """Run ``-PUBLISH`` on `dsd_path` and report the PDF it wrote.

    ``PUBLISHCOLLATE=1`` makes the set one multi-page file,
    ``BACKGROUNDPLOT=0`` makes the command finish before this returns, so the
    PDF is read back from disk rather than assumed, and ``FILEDIA=0`` keeps
    ``-PUBLISH`` from raising its *Select List of Sheets* file picker -- the box
    that stalled a real job, because the DSD path is already in the command and
    nobody is there to browse for it. All three are set first and all three are
    put back to the seat's own values afterwards -- a publish job must not leave
    the owner's seat configured for it. ``restored`` reports what went back; a
    seat that refuses the restore keeps its value, and that is named there
    rather than hidden.

    The list is handed over through LISP -- ``(command "_.-PUBLISH" ...)`` -- not
    typed at the command's own prompt: a path with a space (the project folder
    has one) is refused there even when quoted, where a LISP string argument is
    passed through as one token. The path goes in with forward slashes so no
    part of it reads as a LISP escape. Requires the live backend --
    ``-PUBLISH`` does not exist headlessly.

    ``ok`` is the PDF on disk, not the command's own report. The file is compared
    against what was there before the call and given `settle_s` seconds to land,
    so a call that timed out while the seat kept plotting reads as written rather
    than as a failure; ``state`` names which of ``written`` / ``unchanged`` /
    ``missing`` it settled as, and ``com_error`` keeps the seat's own complaint
    even when the plot came out.

    `settle_s` defaults to two minutes because the seat's own COM budget is one
    (``COM_CALL_TIMEOUT``) and a 17-sheet set plots in about that long: measured
    live, a plot that outran the call was still writing the PDF half a minute
    later. The wait ends the moment the file changes, so the full window is only
    ever spent when the plot really did not land.
    """
    pdf = Path(pdf_path)
    before = _stamp(pdf)

    sysvars: dict = {}
    previous: dict = {}
    for name, value in (("PUBLISHCOLLATE", 1), ("BACKGROUNDPLOT", 0), ("FILEDIA", 0)):
        try:
            previous[name] = await backend.system_get_variable(name)
        except Exception as exc:  # nothing to put back; the set still goes on
            previous[name] = None
            log.debug("could not read %s to restore it: %s", name, exc)
        try:
            sysvars[name] = await backend.system_set_variable(name, value)
        except Exception as exc:  # a setvar the seat refuses is reported, not fatal
            sysvars[name] = {"ok": False, "error": str(exc)[:200]}

    expression = f'(command "_.-PUBLISH" "{Path(dsd_path).as_posix()}")'
    com_error = None
    run = None
    try:
        run = await backend.system_run_lisp(expression)
    except Exception as exc:  # the plot may still be running: judge by the file
        com_error = str(exc)[:400]

    state, stamp = await _settle(pdf, before, timeout=settle_s)
    written = state == "written"
    restored = await _restore_sysvars(backend, previous)
    return {
        "ok": written,
        "state": state,
        "expression": expression,
        "sysvars": sysvars,
        "restored": restored,
        "publish": run,
        "pdf": str(pdf) if stamp is not None else None,
        "bytes": stamp[1] if stamp is not None else 0,
        "com_error": com_error,
        "error": None if written else _STATE_ERROR.get(state, "publish did not write a PDF"),
    }
