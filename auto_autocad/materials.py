"""Material takeoff: quantities by type, with the sheet's own symbols attached.

A shopdrawing carries its material tables already -- a legend of symbols and the
quantity tables (conduit, wire) -- but the quantities in those tables are the
placeholder ``(n)``, left for the engineer to fill.  This module reads the tables
for the *list* (each row's description and its symbol) and computes the
*quantities* from the drawing geometry, then hands back a table whose symbol
column :func:`auto_autocad.export.write_table` can write into XLSX as an image.

Reading the DWG goes through the core (``backends.dwg_read``), so the private
staging copy means the input drawing is never written to.  The pure functions
(:func:`aggregate`, :func:`material_table`) hold the logic and are testable
without AutoCAD.
"""

from __future__ import annotations

import asyncio
import re
import tempfile
from collections import Counter
from pathlib import Path

from .takeoff import LENGTH_UNITS

__all__ = [
    "COLUMNS",
    "HEADINGS",
    "UNITS",
    "DEFAULT_RULES",
    "MAP_FILENAME",
    "CONDUIT_LAYER_RE",
    "CONDUIT_TEXT_RE",
    "WIRE_TEXT_RE",
    "load_rules",
    "entities_from_document",
    "aggregate",
    "material_table",
    "symbol_png",
    "read_material_takeoff",
    "rules_from_profile",
]

#: Column keys and headings of the material table, left to right. The headings
#: come from the profile's ``materials.headings``; these are the defaults.
COLUMNS: tuple[str, ...] = ("seq", "symbol", "kind", "description", "unit", "quantity")
HEADINGS: dict[str, str] = {
    "seq": "STT",
    "symbol": "KÝ HIỆU",
    "kind": "LOẠI",
    "description": "MÔ TẢ",
    "unit": "ĐƠN VỊ",
    "quantity": "SỐ LƯỢNG",
}

#: Unit of each material kind -- metres for a run, pieces for a fitting. The
#: profile's ``materials.units`` overrides it; this is the built-in default.
UNITS: dict[str, str] = {"conduit": "m", "wire": "m", "device": "cái"}

#: Optional per-project override, read from the working directory.
MAP_FILENAME = "materials.map.json"

#: The conduit layers a material row is matched on -- ``materials.rules.conduit``
#: in the profile. The neutral built-in matches nothing; a project names its own
#: layers.
CONDUIT_LAYER_RE = re.compile(r"^$", re.IGNORECASE)
#: The wire layers -- ``materials.rules.wire``. Neutral: matches nothing.
WIRE_LAYER_RE = re.compile(r"^$", re.IGNORECASE)
#: The layers a device symbol sits on -- ``materials.rules.device``. Neutral:
#: matches nothing.
DEVICE_LAYER_RE = re.compile(r"^$", re.IGNORECASE)

#: Text naming a conduit, Vietnamese or English: ``... D21(16C)``.
CONDUIT_TEXT_RE = re.compile(
    r"(?:ỐNG\s+LUỒN\s+DÂY\s+ĐIỆN\s+ĐI\s+ÂM|EMBEDDED\s+ELECTRIC\s+CONDUIT)"
    r"\s*D?(?P<dia>\d+)\((?P<cores>\d+)C\)",
    re.IGNORECASE,
)
#: Text naming a wire, Vietnamese or English: ``DÂY CU/PVC 2.5mm2  x 2``.
WIRE_TEXT_RE = re.compile(
    r"(?:DÂY|WIRE)\s*CU/PVC\s*(?P<size>[\d.,]+)\s*mm2\s*x\s*(?P<cores>\d+)",
    re.IGNORECASE,
)

#: The default layer rules; a ``materials.map.json`` overrides any of them.
DEFAULT_RULES: dict[str, dict] = {
    "conduit": {"layer_re": CONDUIT_LAYER_RE.pattern, "unit": UNITS["conduit"]},
    "wire": {"layer_re": WIRE_LAYER_RE.pattern, "unit": UNITS["wire"]},
    "device": {"layer_re": DEVICE_LAYER_RE.pattern, "unit": UNITS["device"]},
}

#: How far a wire row and its conduit row may sit apart and still be one run.
PAIR_TOLERANCE = 1500.0


def load_rules(path: str | None = None, *, base: dict | None = None) -> dict[str, dict]:
    """The base layer rules, overlaid with the JSON at `path` when given.

    `base` is the starting rule set (``DEFAULT_RULES`` unless the caller has a
    profile's ``materials.rules``); the file at `path` overrides any rule in it.
    """
    rules = {kind: dict(rule) for kind, rule in (base or DEFAULT_RULES).items()}
    if path is None:
        return rules
    import json

    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("materials map must be a JSON object")
    for kind, override in raw.items():
        if kind not in rules:
            raise ValueError(f"unknown material kind {kind!r}")
        if not isinstance(override, dict):
            raise ValueError(f"rule for {kind!r} must be a JSON object")
        rules[kind].update(override)
    return rules


def rules_from_profile(profile) -> dict[str, dict]:
    """The layer rules a profile names: its ``materials.rules`` patterns, with
    the per-kind unit taken from ``materials.units`` (which also overrides the
    unit a profile's own rule entry carries)."""
    section = profile["materials"]
    units = section.get("units") or {}
    rules: dict[str, dict] = {}
    for kind, rule in (section.get("rules") or {}).items():
        merged = dict(rule)
        if kind in units:
            merged["unit"] = units[kind]
        rules[kind] = merged
    return rules


def _clean(text: str) -> str:
    return " ".join(str(text).split())


def _y(entity: dict) -> float:
    insertion = entity.get("insertion") or (0.0, 0.0)
    return float(insertion[1] if len(insertion) > 1 else 0.0)


def _curve_length(entity) -> float:
    """Drawn length of one curve entity, in drawing units (0 for the rest)."""
    kind = entity.dxftype()
    try:
        if kind == "LINE":
            return float(entity.dxf.start.distance(entity.dxf.end))
        if kind == "ARC":
            sweep = (entity.dxf.end_angle - entity.dxf.start_angle) % 360.0
            return float(entity.dxf.radius) * (sweep * 3.141592653589793 / 180.0)
        if kind == "CIRCLE":
            return 2.0 * 3.141592653589793 * float(entity.dxf.radius)
        if kind in ("LWPOLYLINE", "POLYLINE", "SPLINE", "ELLIPSE"):
            from ezdxf import path

            points = list(path.make_path(entity).flattening(0.05))
            return float(
                sum(
                    (points[i + 1] - points[i]).magnitude
                    for i in range(len(points) - 1)
                )
            )
    except Exception:  # noqa: BLE001 - an unmeasurable entity adds no length
        return 0.0
    return 0.0


def entities_from_document(document) -> list[dict]:
    """Flatten a model space into plain dicts -- no ezdxf type leaks out.

    A TEXT / MTEXT carries ``text`` and ``insertion``; an INSERT carries
    ``block_name`` and ``insertion``; a curve carries ``length``.
    """
    items: list[dict] = []
    for entity in document.modelspace():
        kind = entity.dxftype()
        record: dict = {"type": kind, "layer": str(entity.dxf.get("layer", "0"))}
        try:
            if kind == "TEXT":
                record["text"] = entity.dxf.text
                record["insertion"] = tuple(entity.dxf.insert)[:2]
            elif kind == "MTEXT":
                record["text"] = entity.plain_text()
                record["insertion"] = tuple(entity.dxf.insert)[:2]
            elif kind == "INSERT":
                record["block_name"] = str(entity.dxf.name)
                record["insertion"] = tuple(entity.dxf.insert)[:2]
            else:
                record["length"] = _curve_length(entity)
        except Exception:  # noqa: BLE001 - a broken entity is read as empty
            pass
        items.append(record)
    return items


def _nearest(rows: list[tuple[float, str]], y: float, *, tolerance: float = PAIR_TOLERANCE) -> str | None:
    """The ``cores`` of the table row whose band sits closest to `y`."""
    best = None
    best_gap = tolerance
    for row_y, cores in rows:
        gap = abs(row_y - y)
        if gap <= best_gap:
            best, best_gap = cores, gap
    return best


def aggregate(
    entities: list[dict],
    *,
    rules: dict | None = None,
    units: dict | None = None,
    pair_tolerance: float = PAIR_TOLERANCE,
) -> tuple[list[dict], list[dict]]:
    """Group `entities` into material items and pair each wire with its conduit.

    Conduit is summed by conductor count, wire is summed per grip size, device
    is counted per block name.  Returns ``(items, issues)``; each item carries
    ``kind, item, description, unit, quantity, symbol`` (lengths untouched --
    :func:`read_material_takeoff` converts them).

    `rules` names the layer patterns, `units` the reported unit per kind, and
    `pair_tolerance` how far a wire row may sit from its conduit row; each
    falls back to the module default (the profile supplies them in a run).
    """
    active = rules or load_rules()
    unit_of = units or UNITS
    conduit_re = re.compile(active["conduit"]["layer_re"], re.IGNORECASE)
    wire_re = re.compile(active["wire"]["layer_re"], re.IGNORECASE)
    device_re = re.compile(active["device"]["layer_re"], re.IGNORECASE)

    conduit_len: Counter = Counter()  # cores -> summed length
    wire_len = 0.0
    device_count: Counter = Counter()  # block name -> count
    unmatched: Counter = Counter()  # layer -> entities no rule claimed
    conduit_desc: dict[str, str] = {}  # cores -> description
    conduit_rows: list[tuple[float, str, str]] = []  # (y, dia, cores)
    wire_rows: list[tuple[float, str, int, str]] = []  # (y, size, cores, desc)
    issues: list[dict] = []

    for entity in entities:
        layer = str(entity.get("layer") or "0")
        text = entity.get("text")
        if text:
            hit = CONDUIT_TEXT_RE.search(text)
            if hit:
                cores = hit.group("cores")
                conduit_desc.setdefault(cores, _clean(text))
                conduit_rows.append((_y(entity), hit.group("dia"), cores))
                continue
            hit = WIRE_TEXT_RE.search(text)
            if hit:
                wire_rows.append(
                    (
                        _y(entity),
                        _clean(hit.group("size")),
                        int(hit.group("cores")),
                        _clean(text),
                    )
                )
                continue
        match = conduit_re.search(layer)
        if match:
            conduit_len[match.group("cores")] += float(entity.get("length") or 0.0)
            continue
        if wire_re.search(layer):
            wire_len += float(entity.get("length") or 0.0)
            continue
        if device_re.search(layer):
            if entity.get("block_name"):
                device_count[str(entity["block_name"])] += 1
            continue
        unmatched[layer] += 1

    items: list[dict] = []
    seq = 0

    # -- conduit: one row per conductor count seen in the table or geometry
    cores_order: list[str] = []
    for _, _, cores in conduit_rows:
        if cores not in cores_order:
            cores_order.append(cores)
    for cores in conduit_len:
        if cores not in cores_order:
            cores_order.append(cores)
    for cores in cores_order:
        dia = next((d for _, d, c in conduit_rows if c == cores), "?")
        seq += 1
        items.append(
            {
                "seq": seq,
                "kind": "conduit",
                "item": f"D{dia}({cores}C)",
                "description": conduit_desc.get(
                    cores, f"ỐNG LUỒN DÂY ĐIỆN ĐI ÂM D{dia}({cores}C)"
                ),
                "unit": unit_of["conduit"],
                "quantity": round(conduit_len.get(cores, 0.0), 4),
                "symbol": None,
            }
        )

    # -- wire: one row per grip size, quantity taken from the conduit it runs in
    wire_seen: dict[str, tuple[int, str]] = {}
    for y, size, cores, desc in wire_rows:
        wire_seen.setdefault(f"{size}mm2 x {cores}", (y, desc))
    for name, (y, desc) in wire_seen.items():
        cores = _nearest(
            [(row_y, c) for row_y, _, c in conduit_rows], y, tolerance=pair_tolerance
        )
        quantity = None
        if cores is None:
            issues.append({"type": "unpaired_wire", "item": name})
        else:
            quantity = round(conduit_len.get(cores, 0.0), 4)
        seq += 1
        items.append(
            {
                "seq": seq,
                "kind": "wire",
                "item": name,
                "description": desc,
                "unit": unit_of["wire"],
                "quantity": quantity,
                "symbol": "CABLE",
            }
        )

    # -- device: one row per block name
    for block, count in device_count.items():
        seq += 1
        items.append(
            {
                "seq": seq,
                "kind": "device",
                "item": block,
                "description": block,
                "unit": unit_of["device"],
                "quantity": count,
                "symbol": block,
            }
        )

    if wire_len and not wire_seen:
        issues.append({"type": "wire_layer_without_table_row", "length": round(wire_len, 4)})

    # -- a layer no rule claimed is reported, so the map can be extended
    for layer in sorted(unmatched):
        issues.append({"type": "unmapped_layer", "layer": layer, "count": unmatched[layer]})

    return items, issues


def material_table(
    items: list[dict], *, headings: dict | None = None
) -> tuple[list[str], list[list], list[str]]:
    """``(header, rows, kinds)`` for :func:`auto_autocad.export.write_table`."""
    rows: list[list] = []
    for item in items:
        quantity = item.get("quantity")
        rows.append(
            [
                item["seq"],
                item.get("symbol") or "",
                item["kind"],
                item["description"],
                item["unit"],
                quantity if quantity is not None else "",
            ]
        )
    header = list((headings or HEADINGS).values())
    kinds = ["number", "text", "text", "text", "text", "number"]
    return header, rows, kinds


def symbol_png(block_name: str, document, *, out_dir: str | None = None) -> str | None:
    """Render one block definition to a PNG, or ``None`` when it cannot be.

    The core's drawing add-on draws the block inserted at the origin on a
    throwaway document, so the source drawing is only read.  A missing
    matplotlib, a block that is not in the drawing, or a block that will not
    draw all come back as ``None`` rather than an exception.
    """
    if not block_name:
        return None
    try:
        import matplotlib

        matplotlib.use("Agg")
        import ezdxf
        from ezdxf.addons.drawing import matplotlib as drawing

        source = document.blocks.get(block_name)
    except Exception:  # noqa: BLE001 - no matplotlib / no such block
        return None
    try:
        scratch = ezdxf.new()
        clone = scratch.blocks.new(block_name)
        for entity in source:
            clone.add_entity(entity.copy())
        scratch.modelspace().add_blockref(block_name, (0.0, 0.0))

        folder = Path(out_dir) if out_dir else Path(tempfile.mkdtemp(prefix="k8sym_"))
        folder.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", block_name)[:60] or "symbol"
        target = folder / f"{safe}.png"
        drawing.qsave(scratch.modelspace(), str(target), bg="#FFFFFF")
        return str(target) if target.exists() else None
    except Exception:  # noqa: BLE001 - an undrawable block is simply not shown
        return None


def _odafc_available() -> bool:
    """Is the ODA File Converter on this machine right now? (the core's probe.)"""
    try:
        from ezdxf.addons import odafc

        return bool(odafc.is_installed())
    except Exception:  # noqa: BLE001 - an import failure is simply "not installed"
        return False


def _stats(items: list[dict], issues: list[dict], images: int) -> dict:
    counted = Counter(item["kind"] for item in items)
    return {
        "conduit": counted["conduit"],
        "wire": counted["wire"],
        "device": counted["device"],
        "images": images,
        "unmapped_layers": sum(1 for issue in issues if issue["type"] == "unmapped_layer"),
        "unpaired_wire": sum(1 for issue in issues if issue["type"] == "unpaired_wire"),
        "image_skipped": sum(1 for issue in issues if issue["type"] == "image_skipped"),
    }


async def read_material_takeoff(
    path: str,
    *,
    rules: dict | str | None = None,
    unit: str = "m",
    with_images: bool = True,
    images_dir: str | None = None,
    profile=None,
) -> dict:
    """Read the drawing at `path`, list its materials and compute the quantities.

    The DWG is converted by the core (``backends.dwg_read``; ODA, then
    accoreconsole) off the event loop.  ``rules`` may be the mapping dict itself
    or a path to a ``materials.map.json``.  Lengths are read as millimetres
    (the shopdrawing unit) and reported in `unit`.  Nothing is written.

    `profile` (the project profile) supplies the layer rules, the unit labels,
    the pairing tolerance and the table headings; a ``materials.map.json`` named
    by the profile overlays its rules, and an explicit `rules` argument wins
    over both.
    """
    section = profile["materials"] if profile is not None else None
    takeoff_section = profile["takeoff"] if profile is not None else None
    length_units = (takeoff_section or {}).get("length_units") or LENGTH_UNITS
    units = (section or {}).get("units") or UNITS
    pair_tolerance = (section or {}).get("pair_tolerance", PAIR_TOLERANCE)
    headings = (section or {}).get("headings") or HEADINGS

    if unit not in length_units:
        raise ValueError(f"unit must be one of {', '.join(length_units)}; got {unit!r}")
    import ezdxf

    from backends import dwg_read

    def _convert():
        return dwg_read.read_dwg(str(path), odafc=_odafc_available(), read=ezdxf.readfile)

    document, report = await asyncio.to_thread(_convert)

    base = rules_from_profile(profile) if profile is not None else DEFAULT_RULES
    if isinstance(rules, dict):
        active_rules = rules
    else:
        map_path = rules
        if map_path is None and section is not None:
            named = section.get("map")
            map_path = named if named and Path(named).is_file() else None
        active_rules = load_rules(map_path, base=base)
    items, issues = aggregate(
        entities_from_document(document),
        rules=active_rules,
        units=units,
        pair_tolerance=pair_tolerance,
    )

    factor = length_units[unit]
    for item in items:
        if item["kind"] in ("conduit", "wire") and item["quantity"] is not None:
            item["quantity"] = round(item["quantity"] * factor, 4)

    images: list[str | None] = [None] * len(items)
    rendered = 0
    if with_images:
        for index, item in enumerate(items):
            if not item.get("symbol"):
                continue
            png = symbol_png(item["symbol"], document, out_dir=images_dir)
            if png:
                item["image"] = png
                images[index] = png
                rendered += 1
            else:
                issues.append(
                    {
                        "type": "image_skipped",
                        "item": item["item"],
                        "symbol": item["symbol"],
                    }
                )

    header, rows, kinds = material_table(items, headings=headings)
    return {
        "ok": True,
        "source_path": str(path),
        "route": report.get("route"),
        "seconds": report.get("seconds"),
        "unit": unit,
        "columns": header,
        "kinds": kinds,
        "items": items,
        "rows": rows,
        "images": images if with_images else None,
        "count": len(items),
        "issues": issues,
        "stats": _stats(items, issues, rendered),
        "written": None,
    }
