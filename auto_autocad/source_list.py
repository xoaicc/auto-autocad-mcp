"""The source drawing list: read the base design's index, mint the new codes.

From the base design's drawing list, rebuild the original rows and re-label each
one with the project's code

    <prefix>-<group>.<sequence>.<sheet>          e.g. PRJ-SD-EP-24.006.01

Nothing is drawn and no drawing is written: this step only produces data, which
is the Drawing List deliverable itself and the input to the sheet builder, the
publish set and the takeoff.

Two kinds of source index are read, chosen by the profile's ``source.kind``
(``SOURCE_KINDS``). The built-in kind, ``text_grid``, is ``TEXT`` on one layer
(the profile's ``source.layer``) laid out on a grid, two tables side by side in
one model space, and
its rows are rebuilt from geometry -- that is what the geometry reader below
does and what this module used to be. The other kind, ``acad_table``, is a real
``ACAD_TABLE`` read by :mod:`auto_autocad.source_table` through the live seat; the
rest of this module -- parsing a code, minting a project code, ordering the
rows -- is shared by both.

The grid reader's rows are rebuilt from geometry:

* the layer's texts are clustered into Y bands (a row is a band; the pitch is
  ~2082 drawing units and a band is closed after a gap wider than
  :data:`ROW_BAND`), then split left/right at :data:`TABLE_SPLIT_X`;
* on each half, the code column is the leftmost text, the title is the next
  text to its right (a small fixed window), and the scale is the first
  ``n/m`` token further right.

Two facts keep the header out of the result: the drawing-number column of the
table's *title block* sits on other layers and is filtered by layer, and the
column headings that do share the layer sit **above** the first row that
carries a code -- everything above that first code row is treated as the
table's own title area and skipped.

The source carries real errors (a header-only row with no code, a mis-numbered
row), and numbering gaps. This module **reports** them in ``issues`` and still
mints a project code for every row that has one: it never rewrites the source.

Reading the DWG goes through the core (``backends.dwg_read``), so the ODA
converter / accoreconsole route, the private staging copy and the refusal path
are the core's -- the input drawing is never written to. The pure functions
(:func:`parse_source_code`, :func:`new_code`, :func:`cluster_rows`,
:func:`to_entries`) hold all the logic and are testable without AutoCAD.
"""

from __future__ import annotations

import asyncio
import re
from collections import Counter

from .catalog import PREFIX, as_dicts, from_dicts, headings, to_rows
from .profile import DEFAULT_PROFILE, SOURCE_KINDS, Profile, active

__all__ = [
    "NEW_PREFIX",
    "ROW_BAND",
    "SOURCE_CODE_RE",
    "SOURCE_LAYER",
    "TABLE_COLUMNS",
    "TABLE_SPLIT_X",
    "cluster_rows",
    "column_indexes",
    "new_code",
    "parse_source_code",
    "parse_table_tsv",
    "read_source_list",
    "to_entries",
]

#: The layer the source table's cells live on; the title block's own texts sit
#: on other layers and are filtered out with this. These are the built-in
#: defaults; a project profile's ``source`` section (and ``codes`` for the
#: prefix / code pattern) overrides them. The neutral default is empty -- a
#: project names its own layer.
SOURCE_LAYER = ""

#: A Y gap wider than this ends the current row (the row pitch is ~2082).
ROW_BAND = 900.0

#: Where the two side-by-side tables split (left max ~6.07M, right min ~6.19M).
TABLE_SPLIT_X = 6_100_000.0

#: The cells a table row is read from, as ``(code, title, scale)`` column
#: indexes. The loose-text reader finds its columns by geometry instead; this is
#: for a real ``ACAD_TABLE``. It is the built-in profile's
#: ``source.acad_table.columns`` (``(0, 1, 4)`` built in), so a new project sets
#: it in one place.
_TABLE_COLUMNS = DEFAULT_PROFILE["source"]["acad_table"]["columns"]
TABLE_COLUMNS: tuple[int, int, int] = (
    _TABLE_COLUMNS["code"],
    _TABLE_COLUMNS["title"],
    _TABLE_COLUMNS["scale"],
)

#: The project's own code prefix (== ``catalog.PREFIX``).
NEW_PREFIX = PREFIX

#: A source code: e.g. ``P1.BLD1.EL1-24-006`` -> tower 1, el 1, group 24, seq 006.
#: The neutral built-in is a placeholder shape; a project sets
#: ``codes.source_code_re``.
SOURCE_CODE_RE = re.compile(
    r"^[A-Z](?P<tower>\d)\.[A-Z0-9]+\.EL(?P<el>\d)-(?P<group>\d{2})-(?P<seq>\d{3})$"
)

#: A scale cell reads ``1/50`` (the first such token on the row is the scale).
_SCALE_RE = re.compile(r"\d+\s*/\s*\d+")

#: A sub-section header cell reads ``01 LIGHTING SYSTEM / ...``.
_SECTION_RE = re.compile(r"^\d{1,2}[\s.\-]")

#: The title column sits this far right of the code column (measured ~10 037).
_TITLE_NEAR = 2_000.0
_TITLE_FAR = 20_000.0

#: The scale column sits this far right of the code column (measured ~79 000+).
_SCALE_AFTER = 30_000.0

_LEFT, _RIGHT = "left", "right"
_SIDE_RANK = {_LEFT: 0, _RIGHT: 1}


def parse_source_code(raw: str, *, pattern=SOURCE_CODE_RE) -> dict | None:
    """``{tower, el, group, seq}`` for a source code, or ``None``.

    The code is upper-cased and single-spaced first (e.g. ``P1.BLD1.EL1-24-006`` is
    matched as written); a cell that is not a code at all -- a section header,
    a title, an empty string -- comes back ``None``. `pattern` is the project's
    source-code regex (``codes.source_code_re``).
    """
    text = " ".join(str(raw or "").strip().upper().split())
    if not text:
        return None
    match = pattern.match(text)
    return match.groupdict() if match else None


def new_code(
    source: dict,
    *,
    sheet: int = 1,
    prefix: str = NEW_PREFIX,
    group_width: int = 2,
    seq_width: int = 3,
    sheet_width: int = 2,
) -> str:
    """The project code for a parsed source object: ``PRJ-SD-EP-24.006.01``.

    ``group`` and ``seq`` are carried over as they are (padded to `group_width`
    and `seq_width` digits), ``sheet`` is the sheet number within the drawing
    (padded to `sheet_width`), and `prefix` is the project's own prefix.
    """
    group = str(source["group"]).rjust(group_width, "0")
    seq = str(source["seq"]).rjust(seq_width, "0")
    return f"{prefix}-{group}.{seq}.{int(sheet):0{sheet_width}d}"


def _scale_token(text: str, *, scale_re=_SCALE_RE) -> str:
    """The first ``n/m`` scale token in a cell, whitespace around ``/`` removed."""
    match = scale_re.search(str(text or ""))
    return re.sub(r"\s*/\s*", "/", match.group(0)) if match else ""


def _row_from_half(
    half: list[dict],
    *,
    side: str,
    band: int,
    code_re=SOURCE_CODE_RE,
    section_re=_SECTION_RE,
    scale_re=_SCALE_RE,
    title_near: float = _TITLE_NEAR,
    title_far: float = _TITLE_FAR,
    scale_after: float = _SCALE_AFTER,
) -> tuple[dict | None, dict | None]:
    """One table row from a half-band's texts, sorted left to right.

    A code row comes back as a row dict; a half with no code comes back as an
    issue (``section_row`` for a numbered sub-section header, ``unlabelled_row``
    for a title without a code) and no row. A half holding scale numbers only
    -- the scale column of the row in the next band overhanging into this one --
    is neither: it comes back as ``(None, None)``.

    The regexes and the column windows come from the profile (``source`` /
    ``codes``); each defaults to the module constant.
    """
    first = half[0]
    if parse_source_code(first["text"], pattern=code_re) is None:
        if section_re.match(first["text"]):
            kind = "section_row"
        elif all(_scale_token(point["text"], scale_re=scale_re) for point in half):
            return None, None
        else:
            kind = "unlabelled_row"
        return None, {"type": kind, "side": side, "y": first["y"], "text": first["text"]}

    code_x = first["x"]
    title = ""
    for point in half:
        if point is first:
            continue
        if title_near < point["x"] - code_x < title_far:
            title = point["text"]
            break

    scale = ""
    for point in half:
        if point["x"] - code_x > scale_after:
            token = _scale_token(point["text"], scale_re=scale_re)
            if token:
                scale = token
                break

    return (
        {
            "side": side,
            "band": band,
            "y": first["y"],
            "code": first["text"],
            "title": title,
            "scale": scale,
        },
        None,
    )


def cluster_rows(
    items,
    *,
    layer: str = SOURCE_LAYER,
    band: float = ROW_BAND,
    split_x: float = TABLE_SPLIT_X,
    code_re=SOURCE_CODE_RE,
    section_re=_SECTION_RE,
    scale_re=_SCALE_RE,
    title_near: float = _TITLE_NEAR,
    title_far: float = _TITLE_FAR,
    scale_after: float = _SCALE_AFTER,
) -> tuple[list[dict], list[dict]]:
    """``(rows, issues)`` rebuilt from a table's text cells.

    ``items`` are ``{x, y, text, layer}`` dicts (the texts read from a DWG).
    Only ``layer`` is kept. The cells are clustered into Y bands, split into a
    left and a right table at ``split_x``, and each half-band becomes a row or
    an issue. Bands above the topmost code -- the table's title area -- are
    skipped. The regexes and windows come from the profile's ``source`` /
    ``codes`` sections; each defaults to the module constant.
    """
    wanted = str(layer or "").strip().lower()
    points: list[dict] = []
    for item in items:
        if str(item.get("layer") or "").strip().lower() != wanted:
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        points.append({"x": float(item["x"]), "y": float(item["y"]), "text": text})

    code_ys = [point["y"] for point in points if parse_source_code(point["text"], pattern=code_re)]
    body_top = max(code_ys) if code_ys else None

    points.sort(key=lambda point: (-point["y"], point["x"]))
    bands: list[list[dict]] = []
    current: list[dict] = []
    for point in points:
        if current and current[-1]["y"] - point["y"] > band:
            bands.append(current)
            current = []
        current.append(point)
    if current:
        bands.append(current)

    rows: list[dict] = []
    issues: list[dict] = []
    for index, members in enumerate(bands):
        if body_top is not None and max(point["y"] for point in members) > body_top:
            continue
        halves = {_LEFT: [], _RIGHT: []}
        for point in members:
            halves[_LEFT if point["x"] < split_x else _RIGHT].append(point)
        for side in (_LEFT, _RIGHT):
            half = sorted(halves[side], key=lambda point: point["x"])
            if not half:
                continue
            row, issue = _row_from_half(
                half,
                side=side,
                band=index,
                code_re=code_re,
                section_re=section_re,
                scale_re=scale_re,
                title_near=title_near,
                title_far=title_far,
                scale_after=scale_after,
            )
            if row is not None:
                rows.append(row)
            if issue is not None:
                issues.append(issue)
    return rows, issues


def _cells(line: str) -> list[str]:
    """One dumped table row's cells (the writer ends every row with a tab)."""
    cells = str(line).split("\t")
    if cells and not cells[-1]:
        cells.pop()
    return [cell.strip() for cell in cells]


def _at(cells: list[str], index: int) -> str:
    """The cell at `index`, or ``""`` when the row stops short of it."""
    return cells[index] if 0 <= index < len(cells) else ""


def column_indexes(columns) -> tuple[int, int, int]:
    """``(code, title, scale)`` column indexes from the profile's column spec.

    The profile holds them as an object (``{"code": 0, "title": 1, "scale": 4}``
    by default); a three-item sequence is accepted too, so a caller may pass
    either without reshaping it.
    """
    if isinstance(columns, dict):
        return (int(columns["code"]), int(columns["title"]), int(columns["scale"]))
    triple = tuple(int(part) for part in columns)
    if len(triple) != 3:
        raise ValueError(
            f"source.acad_table.columns must name code, title and scale; got {triple!r}"
        )
    return triple


def parse_table_tsv(
    text: str,
    *,
    columns=TABLE_COLUMNS,
    code_re=SOURCE_CODE_RE,
    section_re=_SECTION_RE,
    scale_re=_SCALE_RE,
) -> tuple[list[dict], list[dict]]:
    """``(rows, issues)`` rebuilt from an ``ACAD_TABLE`` dumped as TSV.

    One dumped line is one table row, its cells separated by tabs. A row joins
    the body once the cell in its code column matches `code_re`; every row above
    that is the table's own title area and is skipped -- the rule
    :func:`cluster_rows` already applies to the loose-text reader, which reads a
    list whose headings are of any height. Below the body top, a row whose code
    cell is not a code is reported rather than read (``section_row`` for a
    numbered sub-section header, ``unlabelled_row`` otherwise), and a row of
    empty cells is passed over in silence.

    Rows come back in the shape :func:`to_entries` takes, all of them on one
    side: a table is read top to bottom, so ``order`` does not apply to it. A
    dump with no code anywhere is reported as ``no_rows`` rather than handed on
    as a list of nothing.
    """
    code_column, title_column, scale_column = column_indexes(columns)
    lines = [_cells(line) for line in str(text or "").splitlines()]
    table = [cells for cells in lines if any(cells)]
    if not table:
        return [], [{"type": "no_rows", "hint": "the table dump held no cell"}]

    body_top = None
    for index, cells in enumerate(table):
        if parse_source_code(_at(cells, code_column), pattern=code_re) is not None:
            body_top = index
            break
    if body_top is None:
        return [], [
            {
                "type": "no_rows",
                "hint": "no cell in the code column is a source code",
                "column": code_column,
            }
        ]

    rows: list[dict] = []
    issues: list[dict] = []
    for index in range(body_top, len(table)):
        cells = table[index]
        code = _at(cells, code_column)
        if parse_source_code(code, pattern=code_re) is None:
            issues.append(
                {
                    "type": (
                        "section_row" if code and section_re.match(code) else "unlabelled_row"
                    ),
                    "row": index,
                    "text": code,
                }
            )
            continue
        rows.append(
            {
                "side": _LEFT,
                "band": index,
                "y": -float(index),
                "code": code,
                "title": _at(cells, title_column),
                "scale": _scale_token(_at(cells, scale_column), scale_re=scale_re),
            }
        )
    return rows, issues


def to_entries(
    rows,
    *,
    order: str = "list",
    sheet: int = 1,
    include_catalog: bool = True,
    prefix: str = NEW_PREFIX,
    code_re=SOURCE_CODE_RE,
    group_width: int = 2,
    seq_width: int = 3,
    sheet_width: int = 2,
    drop_groups=(),
    expect_tower: str = "",
    expect_el: str = "",
    default_revision: str = "A",
) -> tuple[list[dict], list[dict]]:
    """``(records, issues)`` for the ``catalog``: one record per code row.

    ``order="list"`` reads the left table top to bottom, then the right one
    (the default); ``order="row"`` interleaves the two by Y band, top down.
    ``include_catalog=False`` drops the drawing-list sheets (`drop_groups`).
    Issues name a tower/plan mismatch (a row whose tower or plan number differs
    from a non-empty `expect_tower` / `expect_el`; an empty expectation checks
    nothing), a numbering gap within a group, and a code minted twice. The code
    shape and prefix come from the profile.
    """
    if order not in ("list", "row"):
        raise ValueError(f"order must be 'list' or 'row'; got {order!r}")

    if order == "list":
        ordered = sorted(rows, key=lambda row: (_SIDE_RANK[row["side"]], -row["y"]))
    else:
        ordered = sorted(rows, key=lambda row: (-row["y"], _SIDE_RANK[row["side"]]))

    records: list[dict] = []
    issues: list[dict] = []
    seen: dict[str, int] = {}
    groups: dict[str, list[int]] = {}

    for row in ordered:
        source = parse_source_code(row["code"], pattern=code_re)
        if source is None:
            continue
        if not include_catalog and str(source["group"]) in set(map(str, drop_groups)):
            continue
        code = new_code(
            source,
            sheet=sheet,
            prefix=prefix,
            group_width=group_width,
            seq_width=seq_width,
            sheet_width=sheet_width,
        )
        index = len(records)
        if expect_tower and str(source["tower"]) != expect_tower:
            issues.append(
                {"type": "tower_mismatch", "row": index, "code": code, "tower": source["tower"]}
            )
        if expect_el and str(source["el"]) != expect_el:
            issues.append(
                {"type": "el_mismatch", "row": index, "code": code, "el": source["el"]}
            )
        if code in seen:
            issues.append(
                {"type": "duplicate_code", "row": index, "code": code, "first_row": seen[code]}
            )
        else:
            seen[code] = index
        groups.setdefault(str(source["group"]), []).append(int(source["seq"]))
        records.append(
            {
                "code": code,
                "title": row["title"],
                "building": "",
                "sheet": "",
                "revision": default_revision,
                "scale": row["scale"],
            }
        )

    for group in sorted(groups):
        sequences = sorted(set(groups[group]))
        for previous, following in zip(sequences, sequences[1:]):
            if following != previous + 1:
                issues.append(
                    {
                        "type": "sequence_gap",
                        "group": group,
                        "after": previous,
                        "before": following,
                    }
                )
    return records, issues


def _document_items(document) -> list[dict]:
    """``{x, y, text, layer}`` for every TEXT / MTEXT in the model space."""
    items: list[dict] = []
    for entity in document.modelspace():
        kind = entity.dxftype()
        if kind not in ("TEXT", "MTEXT"):
            continue
        insert = getattr(entity.dxf, "insert", None)
        if insert is None:
            continue
        if kind == "MTEXT":
            try:
                text = entity.plain_text()
            except Exception:  # noqa: BLE001 - a broken MTEXT is read as raw
                text = entity.text
        else:
            text = entity.dxf.text
        items.append(
            {
                "x": float(insert[0]),
                "y": float(insert[1]),
                "text": text,
                "layer": entity.dxf.layer,
            }
        )
    return items


def _odafc_available() -> bool:
    """Is the ODA File Converter on this machine right now? (the core's probe.)"""
    try:
        from ezdxf.addons import odafc

        return bool(odafc.is_installed())
    except Exception:  # noqa: BLE001 - an import failure is simply "not installed"
        return False


def _stats(rows: list[dict], issues: list[dict]) -> dict:
    """The headline counts of a run, for the tool result."""
    counted = Counter(issue.get("type") for issue in issues)
    return {
        "tables": len({row["side"] for row in rows}),
        "codes": len(rows),
        "section_rows": counted["section_row"],
        "unlabelled": counted["unlabelled_row"],
        "tower_mismatch": counted["tower_mismatch"],
        "el_mismatch": counted["el_mismatch"],
        "sequence_gaps": counted["sequence_gap"],
    }


async def read_source_list(
    path: str,
    *,
    layer: str = "",
    kind: str = "",
    order: str = "list",
    include_catalog: bool = True,
    sheet: int = 1,
    backend=None,
    profile: Profile | None = None,
) -> dict:
    """Read the source drawing list at ``path`` and mint the project codes.

    The reader is the profile's ``source.kind`` unless `kind` says otherwise.
    ``text_grid`` (the default) converts the DWG through the core
    (``backends.dwg_read``; ODA, then accoreconsole) off the event loop and
    rebuilds the rows from geometry; ``acad_table`` reads a real ``ACAD_TABLE``
    from the live seat and so needs `backend`. Either way the rows, the entries
    and the ``issues`` come back in one shape and nothing is written. `profile`
    (the project profile, or the active one) supplies the source layer, the
    table geometry, the code shape and the list columns; an explicit `layer`
    wins over the profile's, and so does `kind`.
    """
    prof = profile or active()
    codes = prof["codes"]
    source = prof["source"]
    listing = prof["list"]

    kind = str(kind or "").strip() or source["kind"]
    if kind not in SOURCE_KINDS:
        raise ValueError(f"source kind must be one of {SOURCE_KINDS}; got {kind!r}")
    code_re = re.compile(codes["source_code_re"])

    if kind == "acad_table":
        from .source_table import rows_from_table  # deferred: it imports this module back

        if backend is None:
            raise ValueError("reading an 'acad_table' source needs the live seat; no backend")
        table = source["acad_table"]
        layer = str(layer or "").strip() or table["layer"]
        read = await rows_from_table(
            backend,
            path=str(path),
            layer=layer,
            index=table["index"],
            columns=table["columns"],
            code_re=code_re,
            section_re=re.compile(source["section_re"]),
            scale_re=re.compile(source["scale_re"]),
        )
        if not read["ok"]:
            return {
                "ok": False,
                "source_path": str(path),
                "kind": kind,
                "route": read["route"],
                "issues": read["issues"],
                "error": read["issues"][0].get("hint"),
                "written": None,
            }
        rows, cluster_issues = read["rows"], read["issues"]
        route, seconds = read["route"], None
    else:
        import ezdxf

        from backends import dwg_read

        def _convert():
            return dwg_read.read_dwg(str(path), odafc=_odafc_available(), read=ezdxf.readfile)

        document, report = await asyncio.to_thread(_convert)

        layer = str(layer or "").strip() or source["layer"]
        rows, cluster_issues = cluster_rows(
            _document_items(document),
            layer=layer,
            band=source["row_band"],
            split_x=source["table_split_x"],
            code_re=code_re,
            section_re=re.compile(source["section_re"]),
            scale_re=re.compile(source["scale_re"]),
            title_near=source["title_near"],
            title_far=source["title_far"],
            scale_after=source["scale_after"],
        )
        route, seconds = report.get("route"), report.get("seconds")

    records, entry_issues = to_entries(
        rows,
        order=order,
        sheet=sheet,
        include_catalog=include_catalog,
        prefix=codes["prefix"],
        code_re=code_re,
        group_width=codes["group_width"],
        seq_width=codes["seq_width"],
        sheet_width=codes["sheet_width"],
        drop_groups=source["drop_groups"],
        expect_tower=codes["expect_tower"],
        expect_el=codes["expect_el"],
        default_revision=listing["default_revision"],
    )
    entries, catalog_issues = from_dicts(
        records,
        prefix=codes["prefix"],
        default_revision=listing["default_revision"],
        default_scale=listing["default_scale"],
    )
    issues = [*cluster_issues, *entry_issues, *catalog_issues]

    return {
        "ok": True,
        "source_path": str(path),
        "kind": kind,
        "route": route,
        "seconds": seconds,
        "layer": layer,
        "order": order,
        "project": prof.value("project", ""),
        "columns": headings(columns=listing["columns"], table=listing["headings"]),
        "entries": as_dicts(entries),
        "rows": to_rows(entries, columns=listing["columns"]),
        "count": len(entries),
        "issues": issues,
        "stats": _stats(rows, issues),
        "written": None,
    }
