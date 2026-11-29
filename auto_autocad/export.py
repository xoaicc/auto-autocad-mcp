"""Deliverable tables: CSV always, XLSX when openpyxl is importable.

Cells go through the core's ``engineering.export.cells`` so a code or title
that reads ``=1+1`` is written as text in both formats and never becomes a
formula a spreadsheet would evaluate. A number column whose value is not a
finite number falls back to the text rule, same as the core's parts-list
exporter.

An XLSX can also carry images: a row's symbol (the material takeoff's block
drawing) is passed as a path and anchored over its cell, so the sheet shows the
picture where CSV can only show the block's name.

:func:`deliver_table` is the one call a tool makes: it routes to the
spreadsheet writers above for ``csv`` / ``xlsx`` and to ``cad_export`` when the
project asked for a drawing (``dwg`` / ``dxf``) -- the table drawn into a new
drawing and written out as a file.
"""

from __future__ import annotations

from importlib.util import find_spec
from pathlib import Path

from engineering.export.cells import append_xlsx_row, write_csv

from .cad_export import CAD_FORMATS, write_cad_table
from .profile import Profile

__all__ = ["FORMATS", "deliver_table", "write_table", "xlsx_available"]

#: Formats :func:`write_table` can write.
FORMATS: tuple[str, ...] = ("csv", "xlsx")

#: Longest side an embedded image is scaled down to, in pixels.
IMAGE_BOX = 96


def xlsx_available() -> bool:
    """Is openpyxl importable right now? Re-evaluated per call."""
    return find_spec("openpyxl") is not None


def _fit(image, box: int = IMAGE_BOX) -> None:
    """Scale an openpyxl image down to `box` px on its longest side (in place)."""
    width = float(getattr(image, "width", 0) or 0)
    height = float(getattr(image, "height", 0) or 0)
    if width <= 0 or height <= 0:
        return
    scale = min(1.0, box / width, box / height)
    if scale < 1.0:
        image.width = max(1.0, width * scale)
        image.height = max(1.0, height * scale)


def _embed_images(sheet, images: list[list]) -> int:
    """Anchor each path in `images` over its cell; grow the row to fit.

    `images` is row-aligned with the data (row 1 is the header), each entry a
    per-column list of PNG paths or ``None``. An unreadable or missing path is
    skipped, not raised -- a picture is never worth losing the table over.
    Returns how many images were placed.
    """
    from openpyxl.drawing.image import Image as XLImage
    from openpyxl.utils import get_column_letter

    placed = 0
    for row_index, row in enumerate(images):
        if not row:
            continue
        excel_row = row_index + 2  # +1 for the header, +1 for 1-based rows
        tallest = 0.0
        for col_index, image_path in enumerate(row):
            if not image_path or not Path(image_path).exists():
                continue
            try:
                image = XLImage(str(image_path))
            except Exception:  # noqa: BLE001 - an unreadable PNG is simply skipped
                continue
            _fit(image)
            sheet.add_image(image, f"{get_column_letter(col_index + 1)}{excel_row}")
            placed += 1
            tallest = max(tallest, float(image.height))
        if tallest:
            # pixels -> points (96 dpi), with a little padding
            height = tallest * 0.75 + 4
            if height > (sheet.row_dimensions[excel_row].height or 0):
                sheet.row_dimensions[excel_row].height = height
    return placed


def write_table(
    path: str,
    header: list[str],
    rows: list[list],
    kinds: list[str],
    *,
    fmt: str | None = None,
    sheet_title: str = "Sheet1",
    images: list[list[str | None]] | None = None,
    formats: tuple[str, ...] = FORMATS,
) -> dict:
    """Write `header` + `rows` to `path`.

    `fmt` defaults to the path's extension; a path with no useful extension is
    CSV. Refusals (an unknown format, an XLSX with openpyxl absent, a header /
    kinds length mismatch) fire before the file is created.

    `images` -- row-aligned with `rows`, each entry a per-column list of PNG
    paths -- is only honoured by XLSX; the CSV writer takes no images (its
    symbol column carries the block's name as text).

    `formats` is the set of formats this project allows
    (``export.formats``); it defaults to :data:`FORMATS`.
    """
    target = Path(path)
    resolved = (fmt or target.suffix.lstrip(".") or "csv").lower()
    if resolved not in formats:
        raise ValueError(f"format must be one of {', '.join(formats)}; got {resolved!r}")
    if len(header) != len(kinds):
        raise ValueError(f"{len(header)} header cells for {len(kinds)} column kinds")
    if resolved == "xlsx" and not xlsx_available():
        raise RuntimeError(
            "format='xlsx' needs openpyxl, which is not installed. "
            "Install it with: pip install openpyxl, or ask for format='csv'."
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    embedded = 0
    if resolved == "csv":
        write_csv(target, header, rows, kinds)
    else:
        from openpyxl import Workbook

        book = Workbook()
        sheet = book.active
        sheet.title = sheet_title
        append_xlsx_row(sheet, header, ["text"] * len(header))
        for row in rows:
            append_xlsx_row(sheet, row, kinds)
        if images:
            embedded = _embed_images(sheet, images)
        book.save(target)

    return {
        "ok": True,
        "path": str(target),
        "format": resolved,
        "rows": len(rows),
        "images": embedded,
        "bytes": target.stat().st_size,
    }


async def deliver_table(
    backend,
    path: str,
    header: list[str],
    rows: list[list],
    kinds: list[str],
    *,
    fmt: str | None = None,
    sheet_title: str = "Sheet1",
    images: list[list[str | None]] | None = None,
    formats: tuple[str, ...] = FORMATS,
    profile: Profile | None = None,
) -> dict:
    """Write `header` + `rows` to `path`, as a table file *or* as a drawing.

    The format is `fmt`, else `path`'s own suffix (no useful suffix is CSV).
    ``csv`` / ``xlsx`` go through :func:`write_table` -- a spreadsheet file,
    no backend needed; ``dwg`` / ``dxf`` go through
    :func:`cad_export.write_cad_table` -- the table drawn into a new drawing
    and the drawing written out. Anything else is refused by name.

    `formats` is the set of formats the project allows (the profile's
    ``export.formats``); a drawing format must name it to be written, and the
    ``dwg`` the engine cannot write comes back as ``{ok: false, …}``, not
    raised. `images` is honoured by XLSX only.
    """
    resolved = (fmt or Path(path).suffix.lstrip(".") or "csv").lower()
    if resolved in CAD_FORMATS:
        return await write_cad_table(
            backend,
            path,
            header,
            rows,
            kinds,
            fmt=fmt,
            profile=profile,
            formats=formats,
        )
    if resolved in FORMATS:
        return write_table(
            path,
            header,
            rows,
            kinds,
            fmt=fmt,
            sheet_title=sheet_title,
            images=images,
            formats=formats,
        )
    raise ValueError(f"format must be one of {', '.join(formats)}; got {resolved!r}")

