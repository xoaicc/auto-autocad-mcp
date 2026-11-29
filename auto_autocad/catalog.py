"""The drawing index: entries in, validated rows out.

The MCP never invents the index. Entries arrive from the caller -- an
engineer's list, a transcribed table, or a DWG table read by another tool --
and this module only normalizes them, checks the project's code prefix, and
renders the rows shared by the Drawing List tool and the sheet builder.

``code`` is kept verbatim after upper-casing and whitespace collapse: a
project's own codes need not share one shape, so no single pattern is imposed
-- a code that does not start with the profile's prefix is reported as an
issue, never silently rewritten.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .profile import DEFAULT_PROFILE

__all__ = [
    "COLUMNS",
    "HEADINGS",
    "PREFIX",
    "DrawingEntry",
    "from_dicts",
    "normalize_code",
    "to_rows",
]

#: Every shopdrawing code in a set carries this prefix. It is not a literal
#: of its own: it *is* the built-in profile's ``codes.prefix``, so a new project
#: changes it in one place and every reader of this constant --
#: ``source_list.NEW_PREFIX``, the drawing-list builder -- follows. The runtime
#: profile (``auto-autocad.profile.json``) still overrides it per run.
PREFIX: str = DEFAULT_PROFILE["codes"]["prefix"]

#: Column keys, in sheet order (the ``list.columns`` profile default).
COLUMNS: tuple[str, ...] = tuple(DEFAULT_PROFILE["list"]["columns"])

#: Column key -> the heading printed on the Drawing List (``list.headings``).
HEADINGS: dict[str, str] = dict(DEFAULT_PROFILE["list"]["headings"])


@dataclass
class DrawingEntry:
    """One row of the drawing index. Strings, written verbatim."""

    code: str
    title: str
    building: str = ""
    sheet: str = ""
    revision: str = "A"
    scale: str = "1:1"


def normalize_code(raw) -> str:
    """Upper-cased, single-spaced code; ``""`` for an empty input."""
    return " ".join(str(raw or "").strip().upper().split())


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def from_dicts(
    records,
    *,
    prefix: str = PREFIX,
    default_revision: str = "A",
    default_scale: str = "1:1",
) -> tuple[list[DrawingEntry], list[dict]]:
    """Normalize index records into entries, plus one issue per bad row.

    A row with no ``code`` is dropped (an unlabelled sheet is not a sheet). A
    row whose code is missing `prefix` is kept and flagged -- the caller decides
    whether that is a typo or a different discipline. `prefix`,
    `default_revision` and `default_scale` come from the project profile.
    """
    entries: list[DrawingEntry] = []
    issues: list[dict] = []
    for index, record in enumerate(records or []):
        if not isinstance(record, dict):
            issues.append({"row": index, "error": "not an object"})
            continue
        code = normalize_code(record.get("code"))
        if not code:
            issues.append({"row": index, "error": "missing code"})
            continue
        if not code.startswith(prefix):
            issues.append(
                {"row": index, "code": code, "warning": f"code does not start with {prefix}"}
            )
        entries.append(
            DrawingEntry(
                code=code,
                title=_text(record.get("title")),
                building=_text(record.get("building")),
                sheet=_text(record.get("sheet")),
                revision=_text(record.get("revision")) or default_revision,
                scale=_text(record.get("scale")) or default_scale,
            )
        )
    return entries, issues


def to_rows(entries, *, columns=COLUMNS) -> list[list[str]]:
    """The entries as column rows, in `columns` order."""
    return [[getattr(entry, column) for column in columns] for entry in entries]


def headings(*, columns=COLUMNS, table=HEADINGS) -> list[str]:
    """The column headings, in `columns` order, named by `table`."""
    return [table[column] for column in columns]


def as_dicts(entries) -> list[dict]:
    """The entries as plain dicts (for a tool result payload)."""
    return [asdict(entry) for entry in entries]
