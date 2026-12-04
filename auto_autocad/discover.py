"""Finding the sheets of a set in a folder tree, instead of listing them by hand.

Step 3 groups shopdrawings into one publish set. The sheet list itself used to be
typed out by hand: every drawing that carries a sheet
is a ``(dwg, layout)`` pair that the seat can list on its own, so it is asked
instead.

Two facts decide the shape of this module:

* ``page_setup_list()`` returns one row per *paper-space* layout and never
  ``Model`` -- model space is not a sheet -- so the rows are already the
  candidates, and each carries the paper size the layout would plot on.
* a drawing holds empty spare layouts as well as real ones (``Layout2`` on the
  installation details has a 0x0 sheet), so a candidate with no paper is dropped
  unless ``exclude_empty=False`` says to keep it.

Discovery opens every drawing it reads, because a layout list comes from the
drawing and not from its name. That makes a whole-tree scan find xref drawings
too -- they carry layouts as well -- which is why ``include`` / ``exclude`` exist:
the set is a *chosen* subset, and a caller names it by folder or by file.

Those drawings stay open: closing them from the server's COM session took
``acad.exe`` down in testing (see :mod:`auto_autocad.seat_drain`), so the scan
leaves them and the operator drains the seat one drawing per process --
``python -m auto_autocad.seat_drain --under <root>``.
"""

from __future__ import annotations

import fnmatch
from pathlib import Path

from security import DIRECTORY, validate_path

__all__ = ["discover_sheets", "ensure_open"]

#: A sheet narrower or shorter than this (mm) carries no paper: AutoCAD's spare
#: layouts plot on 0x0. Half a millimetre is far below any real sheet size and
#: well above the rounding of a real one.
_EMPTY_MM = 0.5


async def ensure_open(backend, path: Path) -> None:
    """Activate `path` if the seat already holds it, otherwise open it."""
    wanted = str(path).lower()
    for document in await backend.document_list():
        if str(document.get("path") or "").lower() == wanted:
            await backend.document_activate(str(path))
            return
    await backend.drawing_open(str(path))


def _is_empty(row: dict) -> bool:
    """Does this page-setup row carry no paper to plot on?"""
    size = row.get("size_mm") or []
    try:
        width, height = float(size[0]), float(size[1])
    except (TypeError, IndexError, ValueError):
        return True
    return width < _EMPTY_MM or height < _EMPTY_MM


def _matches(relative: str, patterns) -> bool:
    """Does `relative` match any fnmatch glob? Case-insensitive, like the file system."""
    return any(
        fnmatch.fnmatch(relative.lower(), str(pattern).lower()) for pattern in patterns or []
    )


async def discover_sheets(
    backend,
    *,
    root: str,
    include: list[str] | None = None,
    exclude: list[str] | None = None,
    exclude_empty: bool = True,
    max_drawings: int = 500,
) -> dict:
    """List the ``(dwg, layout)`` sheets under `root`, in a stable order.

    ``include`` / ``exclude`` are fnmatch globs matched against each drawing's
    path *relative to* ``root`` (``"01. Shopdrawing/*.dwg"``); no ``include``
    means every drawing. An excluded drawing is reported in ``skipped`` with its
    reason rather than silently dropped. Rows come back sorted by drawing path
    then layout, so two runs agree.

    A drawing that cannot be opened, or whose layouts cannot be read, is reported
    in ``issues`` and passed over; the rest of the tree is still scanned.
    """
    validate_path(str(root), kinds=DIRECTORY)
    base = Path(root)
    if not base.is_dir():
        return {"ok": False, "error": f"not a directory: {base}", "sheets": [], "count": 0}

    drawings = sorted((p for p in base.rglob("*.dwg") if p.is_file()), key=lambda p: str(p).lower())
    scanned = 0
    sheets: list[dict] = []
    skipped: list[dict] = []
    issues: list[dict] = []

    for drawing in drawings:
        relative = drawing.relative_to(base).as_posix()
        if include and not _matches(relative, include):
            continue
        if _matches(relative, exclude):
            skipped.append({"dwg": relative, "reason": "excluded"})
            continue
        if scanned >= max_drawings:
            skipped.append({"dwg": relative, "reason": f"beyond max_drawings={max_drawings}"})
            continue
        scanned += 1
        try:
            await ensure_open(backend, drawing)
            rows = await backend.page_setup_list()
        except Exception as exc:
            issues.append({"dwg": relative, "error": str(exc)[:300]})
            continue
        for row in rows:
            layout = str(row.get("layout") or "").strip()
            if not layout:
                continue
            empty = _is_empty(row)
            if empty and exclude_empty:
                skipped.append({"dwg": relative, "layout": layout, "reason": "empty paper"})
                continue
            sheets.append(
                {
                    "dwg": str(drawing),
                    "layout": layout,
                    "paper": row.get("paper"),
                    "size_mm": row.get("size_mm"),
                    "device": row.get("device"),
                    "plot_style": row.get("plot_style"),
                    "empty": empty,
                }
            )

    sheets.sort(key=lambda sheet: (sheet["dwg"].lower(), sheet["layout"].lower()))
    return {
        "ok": True,
        "root": str(base),
        "drawings_scanned": scanned,
        "sheets": sheets,
        "count": len(sheets),
        "skipped": skipped,
        "issues": issues,
    }
