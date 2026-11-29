"""Tables and drawings as real AutoCAD files: DXF always, DWG when the engine can.

``export`` delivers a table as CSV or XLSX. A project may also want the table
*as a drawing* -- something to insert or xref into a frame -- and the drawing the
backend is bound to *as a file* of its own. Both live here.

A table is drawn with ``entity_create_table`` into a **new** drawing
(``drawing_new``), never into the drawing the backend is bound to: the bound
drawing is only read, its path remembered, and the binding put back
(``document_activate``) once the file is written. ``dxf`` is written by either
engine; ``dwg`` headless needs the ODA File Converter or AutoCAD's
``accoreconsole.exe`` and is a typed refusal (``dwg_write``) without either,
while a live seat writes DWG natively. Every constant of the drawing comes from
the project profile's ``export`` section.
"""

from __future__ import annotations

from pathlib import Path

from backends.capability import UnsupportedCapabilityError

from .profile import Profile, active

__all__ = ["CAD_FORMATS", "export_drawing", "is_cad_format", "write_cad_table"]

#: The AutoCAD file formats a table or a drawing can be written as.
CAD_FORMATS: tuple[str, ...] = ("dwg", "dxf")

#: What to do when ``dwg`` is asked for and the engine cannot write it.
_DWG_HINT = (
    "use fmt='dxf', or export on the live seat (AutoCAD open); headlessly "
    "install the ODA File Converter or set ACCORECONSOLE_PATH to a console"
)


def is_cad_format(name: str) -> bool:
    """Is `name` one of :data:`CAD_FORMATS`?"""
    return str(name or "").strip().lower() in CAD_FORMATS


def _resolve(path: str, fmt: str | None, allowed) -> str:
    """The format to write: `fmt`, else `path`'s own suffix; unknown is refused."""
    resolved = str(fmt or "").strip().lower() or Path(str(path)).suffix.lstrip(".").lower()
    if resolved not in allowed:
        raise ValueError(f"format must be one of {', '.join(allowed)}; got {resolved!r}")
    return resolved


def _handle(entity) -> str:
    """The handle of an ``EntityInfo`` (the core's shape) or a plain mapping."""
    if isinstance(entity, dict):
        return str(entity.get("handle") or "")
    return str(getattr(entity, "handle", "") or "")


def _file_bytes(payload: dict | None, path: str) -> int | None:
    """The written file's size: the core's own count, else read off the file.

    The DWG writer reports ``bytes``; the DXF writer reports ``sha256`` and not
    a size, so the size is taken from the file it just wrote.
    """
    reported = (payload or {}).get("bytes")
    if reported is not None:
        return reported
    if str(path or "").strip() and Path(str(path)).is_file():
        return Path(str(path)).stat().st_size
    return None


def _table_shape(section: dict) -> dict:
    """The table's geometry and layer, from the profile's ``export.table``."""
    table = section["table"]
    return {
        "layer": table["layer"],
        "origin": (float(table["origin"][0]), float(table["origin"][1])),
        "row_height": float(table["row_height"]),
        "text_height": float(table["text_height"]),
        "column_widths": [float(width) for width in table["column_widths"]] or None,
        "title": str(table["title"] or "") or None,
    }


async def _write_cad(backend, path: str, fmt: str, version: str) -> dict:
    """Write the open drawing as `fmt`; only ``dwg`` carries a version."""
    if fmt == "dwg":
        return await backend.drawing_export_dwg(path, version)
    return await backend.drawing_export_dxf(path)


async def write_cad_table(
    backend,
    path: str,
    header: list[str],
    rows: list[list],
    kinds: list[str],
    *,
    fmt: str | None = None,
    profile: Profile | None = None,
    title: str = "",
    formats: tuple[str, ...] | None = None,
) -> dict:
    """Draw `header` + `rows` as a table in a new drawing and write it to `path`.

    The format comes from `fmt` or `path`'s suffix and must be ``dwg`` or ``dxf``
    *and* one of `formats` (the profile's ``export.formats``). The table's layer,
    position, row and text height, column widths and title come from the
    profile's ``export.table``; `title` wins over the profile's own.

    The drawing the backend is bound to is left alone: the table goes into a
    fresh drawing and the old binding is restored (``binding_restored`` says
    whether that worked). A ``dwg`` the engine cannot write comes back as
    ``{ok: false, unsupported: "dwg_write", …}`` rather than raised, with no file
    written. An empty `rows` is refused the same way (``empty_table``).
    """
    prof = profile or active()
    section = prof["export"]
    allowed = tuple(formats or section["formats"])
    resolved = _resolve(path, fmt, allowed)
    if resolved not in CAD_FORMATS:
        raise ValueError(
            f"write_cad_table writes {', '.join(CAD_FORMATS)}; got {resolved!r}"
        )
    if len(header) != len(kinds):
        raise ValueError(f"{len(header)} header cells for {len(kinds)} column kinds")
    if not rows:
        return {
            "ok": False,
            "reason": "empty_table",
            "path": str(path),
            "format": resolved,
            "error": "write_cad_table: there are no rows to draw",
        }

    shape = _table_shape(section)
    x, y = shape["origin"]
    draw_title = str(title or "").strip() or shape["title"]

    info = await backend.drawing_info()
    previous = str(getattr(info, "full_path", "") or "")

    out: dict = {
        "ok": True,
        "path": str(path),
        "format": resolved,
        "rows": len(rows),
        "backend": getattr(backend, "name", ""),
        "binding_restored": False,
        "written": None,
    }
    refusal: UnsupportedCapabilityError | None = None
    try:
        await backend.drawing_new()
        created = await backend.entity_create_table(
            x,
            y,
            rows,
            headers=header,
            column_widths=shape["column_widths"],
            row_height=shape["row_height"],
            text_height=shape["text_height"],
            title=draw_title,
            layer=shape["layer"],
        )
        out["table"] = {
            "handle": _handle(created),
            "layer": shape["layer"],
            "at": [x, y],
            "row_height": shape["row_height"],
            "text_height": shape["text_height"],
            "columns": len(header),
            "title": draw_title,
        }
        if str(path or "").strip():
            try:
                written = await _write_cad(backend, str(path), resolved, section["dwg_version"])
                out["written"] = written
                out["bytes"] = _file_bytes(written, str(path))
                if resolved == "dwg":
                    out["version"] = section["dwg_version"]
            except UnsupportedCapabilityError as exc:
                refusal = exc
    finally:
        if previous:
            try:
                await backend.document_activate(previous)
                out["binding_restored"] = True
            except Exception as exc:  # noqa: BLE001 - the drawing is safe; report and go on
                out["binding_error"] = str(exc)

    if refusal is not None:
        out.update(
            {
                "ok": False,
                "unsupported": refusal.capability,
                "error": str(refusal),
                "hint": _DWG_HINT,
            }
        )
    return out


async def export_drawing(
    backend,
    path: str,
    *,
    fmt: str | None = None,
    version: str = "",
    profile: Profile | None = None,
) -> dict:
    """Write the drawing the backend is bound to as a DWG or a DXF.

    The format comes from `fmt` or `path`'s suffix. ``dwg`` is written through
    ``drawing_export_dwg`` with `version` (the profile's ``export.dwg_version``
    when not given); ``dxf`` through ``drawing_export_dxf``. A ``dwg`` the engine
    cannot write comes back as ``{ok: false, unsupported: "dwg_write", …}``
    rather than raised. The drawing itself is only read.
    """
    prof = profile or active()
    section = prof["export"]
    resolved = _resolve(path, fmt, CAD_FORMATS)
    out: dict = {
        "ok": True,
        "path": str(path),
        "format": resolved,
        "backend": getattr(backend, "name", ""),
        "version": None,
    }
    dwg_version = str(version or "").strip() or section["dwg_version"]
    try:
        if resolved == "dwg":
            status = await backend.drawing_export_dwg(path, dwg_version)
            out["version"] = dwg_version
        else:
            status = await backend.drawing_export_dxf(path)
    except UnsupportedCapabilityError as exc:
        return {
            **out,
            "ok": False,
            "unsupported": exc.capability,
            "error": str(exc),
            "hint": _DWG_HINT,
        }
    out["status"] = status
    out["bytes"] = _file_bytes(status, str(path))
    return out
