"""Layer takeoff: count and summed length per layer, to CSV/XLSX.

The core's takeoff is for P&ID / plant schematics (pipe and cable runs read off
tags); this is the electrical shopdrawing question -- how much of each layer is
in the drawing -- so it pages the model space once and aggregates by layer,
summing the ``length`` the core already computes for LINE / ARC / POLYLINE
entities (both engines report it in ``EntityInfo.properties``).
"""

from __future__ import annotations

from collections import Counter

__all__ = ["LENGTH_UNITS", "layer_takeoff", "takeoff_table"]

#: Target unit -> the factor that turns one *millimetre* into it (1 mm = 0.001 m).
LENGTH_UNITS: dict[str, float] = {"mm": 1.0, "cm": 0.1, "m": 0.001}

#: Drawing-unit names (as ``DrawingInfo.units`` reports them) -> millimetres each.
_UNIT_TO_MM: dict[str, float] = {
    "mm": 1.0,
    "millimeter": 1.0,
    "millimeters": 1.0,
    "millimetre": 1.0,
    "millimetres": 1.0,
    "cm": 10.0,
    "centimeter": 10.0,
    "centimeters": 10.0,
    "m": 1000.0,
    "meter": 1000.0,
    "meters": 1000.0,
    "metre": 1000.0,
    "metres": 1000.0,
    "in": 25.4,
    "inch": 25.4,
    "inches": 25.4,
    "ft": 304.8,
    "foot": 304.8,
    "feet": 304.8,
}

#: Column keys and headings of the takeoff table.
COLUMNS: tuple[str, ...] = ("layer", "count", "length")
HEADINGS: dict[str, str] = {"layer": "LAYER", "count": "COUNT", "length": "LENGTH"}


def _unit_divisor(
    drawing_units: str, unit: str, *, length_units: dict = LENGTH_UNITS
) -> tuple[float, str | None]:
    """Factor turning one drawing unit into `unit`, plus an assumption note.

    `length_units` is the target-unit -> millimetre-factor map
    (``takeoff.length_units``); it defaults to :data:`LENGTH_UNITS`.
    """
    if unit not in length_units:
        raise ValueError(
            f"unit must be one of {', '.join(length_units)}; got {unit!r}"
        )
    key = str(drawing_units or "").strip().lower()
    to_mm = _UNIT_TO_MM.get(key)
    note = None
    if to_mm is None:
        to_mm = 1.0
        note = (
            f"drawing units {drawing_units!r} are not recognised; lengths read as if "
            "one drawing unit were one millimetre"
        )
    # through millimetres: one drawing unit is `to_mm` mm, and one mm is
    # `length_units[unit]` of the target unit.
    return to_mm * length_units[unit], note


async def layer_takeoff(
    backend,
    *,
    layers=None,
    types=None,
    unit: str = "m",
    max_entities: int = 200000,
    page: int = 2000,
    profile=None,
) -> dict:
    """Aggregate the model space by layer: entity count and summed length.

    ``layers`` / ``types`` restrict the scan (both optional and case-insensitive).
    A length is only added where the core reported one, so a TEXT layer comes
    back with a count and a zero length rather than a guess.

    `profile` (the project profile) supplies the target-unit factors
    (``takeoff.length_units``); with no profile the built-in defaults apply.
    """
    chosen_layers = {str(name).strip().lower() for name in (layers or [])}
    chosen_types = {str(name).strip().upper() for name in (types or [])}

    length_units = (
        profile["takeoff"]["length_units"] if profile is not None else None
    ) or LENGTH_UNITS

    info = await backend.drawing_info()
    drawing_units = str(getattr(info, "units", "") or "")
    divisor, unit_note = _unit_divisor(drawing_units, unit, length_units=length_units)

    counts: Counter = Counter()
    lengths: Counter = Counter()
    total_seen = 0
    offset = 0
    truncated = False

    while True:
        batch = await backend.entity_list(limit=page, offset=offset)
        if not batch:
            break
        for entity in batch:
            layer = str(getattr(entity, "layer", "") or "0")
            kind = str(getattr(entity, "type", "") or "").upper()
            if chosen_layers and layer.lower() not in chosen_layers:
                continue
            if chosen_types and kind not in chosen_types:
                continue
            counts[layer] += 1
            length = (getattr(entity, "properties", None) or {}).get("length")
            if isinstance(length, (int, float)) and not isinstance(length, bool):
                lengths[layer] += float(length)
        total_seen += len(batch)
        offset += len(batch)
        if len(batch) < page:
            break
        if total_seen >= max_entities:
            truncated = True
            break

    rows = [
        [layer, counts[layer], round(lengths[layer] * divisor, 4)]
        for layer in sorted(counts)
    ]
    return {
        "ok": True,
        "backend": getattr(backend, "name", ""),
        "drawing": getattr(info, "name", ""),
        "drawing_path": getattr(info, "full_path", ""),
        "drawing_units": drawing_units,
        "unit": unit,
        "unit_note": unit_note,
        "entities_scanned": total_seen,
        "truncated": truncated,
        "layer_count": len(rows),
        "total_count": sum(counts.values()),
        "total_length": round(sum(lengths.values()) * divisor, 4),
        "rows": rows,
    }


def takeoff_table(takeoff: dict, *, headings: dict | None = None) -> tuple[list[str], list[list], list[str]]:
    """``(header, rows, kinds)`` of a takeoff result, for the CSV/XLSX writer.

    `headings` is the column-label map (``takeoff.headings``); it defaults to
    :data:`HEADINGS`.
    """
    table = headings or HEADINGS
    header = [table["layer"], table["count"], f"{table['length']} ({takeoff['unit']})"]
    kinds = ["text", "number", "number"]
    return header, list(takeoff["rows"]), kinds
