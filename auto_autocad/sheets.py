"""A3 sheets, one layout per drawing-index entry.

The reference output draws a title block on every page, so the default sheet is
the core's ISO 5457 frame + ISO 7200 title block
(``engineering.sheet.titleblock.apply_titleblock``) filled from the entry: this
module decides which layout each entry lands on, maps the entry onto the
block's data fields, and numbers the sheets.

``build_sheets(frame=...)`` draws the **project's own** frame instead: it
attaches ``X-FRAME-E.dwg`` as an external reference on the layout's paper space
and writes the entry's code, title and scale into the cells the frame already
prints. Both core backends attach an xref to *model* space only, so the frame
is registered with ``xref_attach``, the model-space insert it comes with is
deleted, and the block reference and the value texts are built on the layout
(``layout_set_current`` makes that the current space).
"""

from __future__ import annotations

from pathlib import Path

from backends.capability import UnsupportedCapabilityError
from engineering.sheet.titleblock import TitleBlockMetadata, apply_titleblock

from .profile import Profile, active

__all__ = [
    "FRAME_LAYER",
    "FRAME_ORIGIN",
    "FRAME_SCALE",
    "SIZES",
    "VALUE_CELLS",
    "attach_frame",
    "build_sheets",
    "layout_name_for",
    "scale_text",
    "set_frame_values",
]

#: Sheet sizes the core's frame module knows; A3 is the reference set's sheet.
#: A project profile's ``sheets.sizes`` replaces this set.
SIZES: tuple[str, ...] = ("A4", "A3", "A2", "A1", "A0")

#: The project frame's block name is its file stem, upper-cased (``xref_attach``).
#: These are the built-in defaults; ``sheets.frame_origin`` / ``frame_scale`` /
#: ``frame_layer`` / ``value_cells`` override them.
FRAME_ORIGIN = (0.0, 0.0)
FRAME_SCALE = 1.0

#: Layer the frame reference is drawn on, as the reference layout has it.
FRAME_LAYER = "_dim"

#: The frame's value cells, in paper-space millimetres: where each value
#: (``code``, ``scale``, ``title_en``, ``title_vi``, ``revision``) is written on
#: the frame's blank cells. The neutral built-in is empty -- a project names its
#: own frame and cells in the ``sheets`` section (see the worked example).
VALUE_CELLS: dict[str, dict] = {}


def scale_text(value, default: str = "1:1") -> str:
    """The drawing scale as the frame writes it: ``1/70`` -> ``1:70``.

    An empty value falls back to ``default``; a value that already reads
    ``1:50`` is left alone (the source list mixes both spellings).
    """
    text = " ".join(str(value or "").strip().split())
    if not text:
        return default
    return text if ":" in text else text.replace("/", ":")


def _handle(entity) -> str:
    """The handle of an ``EntityInfo`` (the core's shape) or a plain mapping."""
    if isinstance(entity, dict):
        return str(entity.get("handle") or "")
    return str(getattr(entity, "handle", "") or "")


async def attach_frame(
    backend,
    *,
    frame: str,
    layout: str,
    at=FRAME_ORIGIN,
    scale: float = FRAME_SCALE,
    layer: str = FRAME_LAYER,
    define: bool = True,
) -> dict:
    """Attach the project frame to ``layout``'s paper space.

    ``define`` registers the xref (once per drawing); later sheets pass
    ``define=False`` and only build their own block reference. The insert
    ``xref_attach`` leaves on model space is deleted, so the frame exists on the
    layouts and nowhere else.
    """
    block = Path(str(frame)).stem.upper()
    x, y = float(at[0]), float(at[1])
    result = {
        "ok": True,
        "block": block,
        "name": block,
        "at": [x, y],
        "scale": float(scale),
    }

    if define:
        attached = await backend.xref_attach(frame, at=(x, y), scale=float(scale))
        result["path"] = attached.get("path")
        result["kind"] = attached.get("kind")
        handle = attached.get("handle")
        if handle:
            await backend.entity_delete(handle)

    current = await backend.layout_set_current(layout)
    if not current.get("ok", True):
        return {**result, "ok": False, "error": current.get("error")}

    reference = await backend.entity_create_block_ref(
        block,
        x,
        y,
        scale_x=float(scale),
        scale_y=float(scale),
        layer=layer,
    )
    result["handle"] = _handle(reference)
    return result


async def set_frame_values(
    backend,
    *,
    entry,
    layout: str,
    title_vi: str = "",
    revision: str | None = None,
    scale_default: str = "1:1",
    cells: dict | None = None,
) -> dict:
    """Write the entry's code, title and scale into the frame's cells.

    Cells with nothing to say are skipped and reported in ``skipped``: the
    Vietnamese title line and the revision are not in the index, so they stay
    blank unless the caller passes them. `cells` is the frame's value-cell map
    (``sheets.value_cells``); it defaults to :data:`VALUE_CELLS`.
    """
    value_cells = cells or VALUE_CELLS
    cells_wanted = {
        "code": entry.code,
        "scale": scale_text(entry.scale, scale_default),
        "title_en": entry.title,
        "title_vi": title_vi,
        "revision": revision,
    }

    current = await backend.layout_set_current(layout)
    if not current.get("ok", True):
        return {
            "ok": False,
            "error": current.get("error"),
            "values": {},
            "skipped": sorted(cells_wanted),
        }

    values: dict[str, dict] = {}
    skipped: list[str] = []
    for key, text in cells_wanted.items():
        wanted = str(text or "").strip()
        if not wanted:
            skipped.append(key)
            continue
        cell = value_cells.get(key)
        if cell is None:
            # The frame has no cell mapped for this value (the neutral built-in
            # names none); nothing to write, so it is skipped, not an error.
            skipped.append(key)
            continue
        written = await backend.entity_create_text(
            wanted,
            float(cell["at"][0]),
            float(cell["at"][1]),
            height=float(cell["height"]),
            layer=cell["layer"],
        )
        values[key] = {
            "handle": _handle(written),
            "text": wanted,
            "layer": cell["layer"],
        }

    return {"ok": True, "values": values, "skipped": skipped}


def layout_name_for(code: str, prefix: str = "") -> str:
    """The layout tab name for an entry: ``prefix`` + code, single-spaced."""
    return " ".join(f"{prefix}{code}".split())


async def _draw_frame_sheet(
    backend,
    *,
    entry,
    layout: str,
    frame: str,
    frame_scale: float,
    define: bool,
    title_vi: str,
    revision: str | None,
    scale_default: str,
    frame_origin=FRAME_ORIGIN,
    frame_layer: str = FRAME_LAYER,
    value_cells: dict | None = None,
) -> dict:
    """One project-frame sheet: attach the frame, then write the values."""
    attached = await attach_frame(
        backend,
        frame=frame,
        layout=layout,
        at=frame_origin,
        scale=frame_scale,
        layer=frame_layer,
        define=define,
    )
    if not attached.get("ok", True):
        return {
            "code": entry.code,
            "layout": layout,
            "status": "refused",
            "error": attached.get("error"),
            "frame": attached,
        }
    written = await set_frame_values(
        backend,
        entry=entry,
        layout=layout,
        title_vi=title_vi,
        revision=revision,
        scale_default=scale_default,
        cells=value_cells,
    )
    return {
        "code": entry.code,
        "layout": layout,
        "status": "drawn",
        "frame": attached,
        "values": written["values"],
        "skipped": written["skipped"],
    }


async def _save_sheets(backend, *, framing: bool, output: str | None) -> dict:
    """Write the sheets out: the open drawing, or the frame output path."""
    if not framing:
        result = await backend.drawing_save()
        return {"save": result, "saved": bool(result.get("ok", True))}
    try:
        result = await backend.drawing_save_as(output)
    except UnsupportedCapabilityError as exc:
        return {"ok": False, "saved": False, "error": str(exc), "save": exc.to_dict()}
    written = bool(result.get("ok", True))
    out = {"save": result, "saved": written}
    if not written:
        out["ok"] = False
        out["error"] = result.get("error")
    return out


async def build_sheets(
    backend,
    *,
    entries,
    size: str = "",
    origin=(0.0, 0.0),
    orientation: str = "landscape",
    prefix: str = "",
    drawn_by: str = "",
    checked_by: str = "",
    date: str = "",
    company: str = "",
    scale_default: str = "",
    frame: str | None = None,
    frame_scale: float | None = None,
    title_vi: str = "",
    revision: str | None = None,
    save: bool = False,
    output: str | None = None,
    profile: Profile | None = None,
) -> dict:
    """Draw one layout per entry: the ISO title block, or the project frame.

    A layout that does not exist is created; an existing one is drawn into, so
    re-running replaces nothing and appends nothing twice only if the caller
    clears the tab first. The active layout is restored by the core after each
    sheet.

    With ``frame`` the project frame is attached as an external reference on
    every layout and the entry's code, title and scale are written into it; this
    path never writes the drawing the backend is bound to, so ``save`` requires
    ``output``. Without ``frame`` the ISO title block is drawn and ``save``
    writes the open drawing, as before.

    `profile` (the project profile, or the active one) supplies the sheet sizes,
    the default size, the frame's origin / scale / layer / value cells and the
    default scale text; each argument the caller passes wins over it.
    """
    prof = profile or active()
    sheet_section = prof["sheets"]
    list_section = prof["list"]
    sizes = tuple(sheet_section["sizes"])
    size = str(size or "").strip() or sheet_section["size"]
    frame_origin = tuple(sheet_section["frame_origin"])
    frame_layer = sheet_section["frame_layer"]
    value_cells = sheet_section["value_cells"]
    scale_default = str(scale_default or "").strip() or list_section["default_scale"]
    frame_scale = float(sheet_section["frame_scale"] if frame_scale is None else frame_scale)

    if size not in sizes:
        raise ValueError(f"size must be one of {', '.join(sizes)}; got {size!r}")

    entries = list(entries or [])
    if not entries:
        raise ValueError("build_sheets: there are no drawing-index entries")

    framing = bool(frame)
    if framing:
        if not Path(str(frame)).is_file():
            raise ValueError(f"build_sheets: the frame does not exist: {frame}")
        if save and not output:
            raise ValueError(
                "build_sheets: output is required when saving frame sheets, so that "
                "the drawing the backend is bound to is never written"
            )

    listed = await backend.layout_list()
    existing = {str(name) for name in (listed.get("layouts") or [])}
    total = len(entries)
    sheets: list[dict] = []
    #: The xref is registered once per drawing; later sheets only reference it.
    defined = False

    for position, entry in enumerate(entries, start=1):
        name = layout_name_for(entry.code, prefix)
        if name not in existing:
            created = await backend.layout_create(name)
            if not created.get("ok", True):
                sheets.append(
                    {"code": entry.code, "layout": name, "status": "refused",
                     "error": created.get("error")}
                )
                continue
            existing.add(name)

        if framing:
            sheet = await _draw_frame_sheet(
                backend,
                entry=entry,
                layout=name,
                frame=frame,
                frame_scale=frame_scale,
                define=not defined,
                title_vi=title_vi,
                revision=revision,
                scale_default=scale_default,
                frame_origin=frame_origin,
                frame_layer=frame_layer,
                value_cells=value_cells,
            )
            defined = defined or sheet["status"] == "drawn"
            sheets.append(sheet)
            continue

        metadata = TitleBlockMetadata(
            title=entry.title or entry.code,
            drawing_no=entry.code,
            scale=entry.scale or scale_default,
            units="mm",
            drawn_by=drawn_by,
            checked_by=checked_by,
            date=date,
            sheet=entry.sheet or f"{position}/{total}",
            revision=entry.revision or "A",
            company=company,
        )
        result = await apply_titleblock(
            backend,
            size=size,
            metadata=metadata,
            origin=(float(origin[0]), float(origin[1])),
            orientation=orientation,
            layout=name,
        )
        sheets.append(
            {
                "code": entry.code,
                "layout": name,
                "status": "drawn",
                "title_text": result.get("title_text"),
                "value_texts": result.get("value_texts"),
                "bbox": result.get("bbox"),
                "metadata": result.get("metadata"),
            }
        )

    out = {
        "ok": True,
        "backend": getattr(backend, "name", ""),
        "size": size,
        "orientation": orientation,
        "mode": "frame" if framing else "titleblock",
        "sheets": sheets,
        "drawn": sum(1 for sheet in sheets if sheet["status"] == "drawn"),
        "saved": False,
    }
    if framing:
        out["frame"] = {
            "path": str(frame),
            "name": Path(str(frame)).stem.upper(),
            "at": list(frame_origin),
            "scale": float(frame_scale),
        }
    if save:
        out.update(await _save_sheets(backend, framing=framing, output=output))
    return out
