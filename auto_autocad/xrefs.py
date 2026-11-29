"""xref auto-repair and plot preflight.

The failure this exists for, measured on a real set: a sheet whose
``..\\tower c,d\\XREF-TC+D-1 BED CA.dwg`` no longer sits where the reference
recorded it prints the literal path as text instead of the reference, and the
plot log says nothing about it. The identical file is present elsewhere in the
project -- often just under a different parent folder -- so re-pointing the
reference at the file with the same basename is the whole repair.

Both tools are read-mostly and honest about what they could not see: a search
that finds no candidate says so, a basename that matches twice is reported
ambiguous rather than picked, and the plot log is reported as absent rather
than as clean when it cannot be found.
"""

from __future__ import annotations

import csv
import io
import os
from pathlib import Path

from security import DIRECTORY, validate_path

__all__ = [
    "find_plot_log",
    "plot_field_unset",
    "plot_log_tail",
    "xref_repair",
    "xref_status",
]

#: Drawing extensions a candidate may carry.
_DRAWING_SUFFIXES = (".dwg", ".dxf")

#: Plot-setup values AutoCAD hands back when a field has never been set. The COM
#: backend reads ``Layout.ConfigName`` through ``getattr`` and stringifies it, so
#: an unassigned plotter arrives as the four characters ``"None"`` -- truthy, and
#: therefore invisible to a plain "is it empty?" test.
_PLACEHOLDERS = frozenset({"", "none", "null", "<none>", "nil"})


def plot_field_unset(value) -> bool:
    """Is a plot-setup field unset, accounting for AutoCAD's ``'None'`` string?"""
    return str(value or "").strip().lower() in _PLACEHOLDERS


def _basename(raw: str) -> str:
    """The file name of an xref path, whichever separator the drawing used."""
    return raw.replace("\\", "/").rsplit("/", 1)[-1].strip()


def _index_by_basename(roots, *, max_files: int) -> tuple[dict[str, list[str]], int]:
    """Map ``name.lower()`` -> [full paths] over `roots`, bounded by `max_files`.

    A file is indexed once however many roots reach it. The drawing's own folder
    and its parent overlap by construction -- which is what makes a sheet in
    ``01. Shopdrawing`` able to reach ``..\\..``-level references -- and a file
    listed twice would otherwise read as two candidates, i.e. as an ambiguity
    that is really one file. Two files that genuinely share a basename still
    both land in the list and are reported as ambiguous.
    """
    index: dict[str, list[str]] = {}
    indexed: set[str] = set()
    seen = 0
    for root in roots:
        folder = Path(root)
        if not folder.is_dir():
            continue
        try:
            walker = folder.rglob("*")
            for item in walker:
                if not item.is_file() or item.suffix.lower() not in _DRAWING_SUFFIXES:
                    continue
                key = os.path.normcase(os.path.normpath(str(item)))
                if key in indexed:
                    continue
                indexed.add(key)
                seen += 1
                if seen > max_files:
                    return index, seen
                index.setdefault(item.name.lower(), []).append(str(item))
        except OSError:
            continue
    return index, seen


def _validated_roots(roots) -> tuple[list[Path], list[dict]]:
    """The search roots that pass the core's path policy, plus per-root refusals."""
    allowed: list[Path] = []
    refused: list[dict] = []
    for root in roots or []:
        text = str(root or "").strip()
        if not text:
            continue
        try:
            validate_path(text, kinds=DIRECTORY)
        except Exception as exc:  # a root outside ALLOWED_PATHS is reported, not fatal
            refused.append({"root": text, "error": str(exc)})
            continue
        allowed.append(Path(text))
    return allowed, refused


async def xref_status(backend) -> dict:
    """Every external reference of the bound drawing, as the backend reports it."""
    listing = await backend.xref_manage("", "list")
    return {
        "ok": bool(listing.get("ok", True)),
        "backend": listing.get("backend") or getattr(backend, "name", ""),
        "xrefs": list(listing.get("xrefs") or []),
    }


async def xref_repair(
    backend,
    *,
    search_roots=None,
    dry_run: bool = True,
    reload: bool = True,
    max_files: int = 20000,
) -> dict:
    """Re-point unresolved external references at a file with the same basename.

    The bound drawing's own folder and its parent are always searched, before any
    caller root: on this project the sheet sits in ``01. Shopdrawing`` while the
    frames and unit-room references sit in sibling folders, so a reference like
    ``..\\tower c,d\\XREF-TC+D-1 BED CA.dwg`` is one level out. ``dry_run``
    reports the plan without touching the drawing. A reference whose file is
    already present is left alone; one with no candidate, or with more than one,
    is reported and skipped.
    """
    allowed, refused = _validated_roots(search_roots)

    drawing_dir: Path | None = None
    try:
        info = await backend.drawing_info()
        full = str(getattr(info, "full_path", "") or "")
        if full:
            drawing_dir = Path(full).parent
    except Exception:  # a drawing with no path on disk still has xrefs to report
        drawing_dir = None

    roots: list[Path] = []
    if drawing_dir is not None:
        for base in (drawing_dir, drawing_dir.parent):
            if base.is_dir():
                roots.append(base)
    roots.extend(allowed)
    seen_roots: set[str] = set()
    roots = [
        root
        for root in roots
        if not (str(root).lower() in seen_roots or seen_roots.add(str(root).lower()))
    ]

    rows = list((await backend.xref_manage("", "list")).get("xrefs") or [])
    index: dict[str, list[str]] = {}
    scanned = 0
    actions: list[dict] = []

    for row in rows:
        name = row.get("name")
        recorded = str(row.get("path") or "")
        here = recorded.replace("\\", os.sep).replace("/", os.sep)
        candidates = []
        if recorded:
            for base in (Path(here), (drawing_dir / here) if drawing_dir else None):
                if base is not None and base.is_file():
                    candidates = [str(base)]
                    break
        if candidates:
            actions.append({"name": name, "recorded": recorded, "status": "resolved"})
            continue

        wanted = _basename(recorded) or f"{name}.dwg"
        if not index:
            index, scanned = _index_by_basename(roots, max_files=max_files)
        found = index.get(wanted.lower(), [])
        if not found:
            actions.append(
                {"name": name, "recorded": recorded, "status": "not_found", "wanted": wanted}
            )
            continue
        if len(found) > 1:
            actions.append(
                {
                    "name": name,
                    "recorded": recorded,
                    "status": "ambiguous",
                    "wanted": wanted,
                    "candidates": found,
                }
            )
            continue

        new_path = found[0]
        if dry_run:
            actions.append(
                {
                    "name": name,
                    "recorded": recorded,
                    "status": "would_repair",
                    "new_path": new_path,
                }
            )
            continue

        result = await backend.xref_manage(name, "path", new_path=new_path)
        entry = {
            "name": name,
            "recorded": recorded,
            "status": "repaired",
            "new_path": new_path,
            "ok": bool(result.get("ok", True)),
        }
        if reload:
            try:
                entry["reload"] = bool((await backend.xref_manage(name, "reload")).get("ok", True))
            except Exception as exc:  # reload needs a live seat; the path write does not
                entry["reload_error"] = str(exc)[:200]
        actions.append(entry)

    repaired = sum(1 for a in actions if a["status"] in ("repaired", "would_repair"))
    return {
        "ok": True,
        "dry_run": dry_run,
        "backend": getattr(backend, "name", ""),
        "search_roots": [str(root) for root in roots],
        "refused_roots": refused,
        "scanned_files": scanned,
        "xrefs": len(rows),
        "repairable": repaired,
        "actions": actions,
    }


def find_plot_log() -> Path | None:
    """The AutoCAD plot-and-publish log, or None when it cannot be found.

    ``AUTOCAD_PLOT_LOG`` names it outright. Otherwise AutoCAD's own folders under
    ``%APPDATA%`` / ``%LOCALAPPDATA%`` are searched for the log's default file
    name, then for any ``*Plot*Log*.csv``.
    """
    override = os.environ.get("AUTOCAD_PLOT_LOG", "").strip()
    if override:
        candidate = Path(override)
        return candidate if candidate.is_file() else None

    roots = []
    for variable in ("APPDATA", "LOCALAPPDATA"):
        base = os.environ.get(variable, "").strip()
        if base:
            roots.append(Path(base) / "Autodesk")

    patterns = ("**/Plot and Publish Log File.csv", "**/*Plot*Log*.csv")
    for root in roots:
        if not root.is_dir():
            continue
        for pattern in patterns:
            try:
                for hit in sorted(root.glob(pattern)):
                    if hit.is_file():
                        return hit
            except OSError:
                continue
    return None


def plot_log_tail(limit: int = 25) -> dict:
    """The last `limit` plot/job records of the log, each marked for a warning.

    AutoCAD writes this file as tagged CSV, not a plain table: ``VR`` is the
    format version, ``HD`` the header row, ``JS`` opens a job, ``SH`` records one
    plotted sheet and ``JF`` closes the job with its final status. The rows that
    matter are ``SH`` and ``JF``; each is mapped onto the ``HD`` header and
    flagged when any value contains ``"WARNING"`` -- which is how both the extra
    ``WARNING: Incompatible or missing plot style`` cell and the ``JF`` status
    ``Plotted with Warning(s)`` are found, without assuming a column position.
    """
    path = find_plot_log()
    if path is None:
        return {
            "found": False,
            "path": None,
            "records": [],
            "note": (
                "Plot log not found. Set AUTOCAD_PLOT_LOG to its path, or switch on "
                "'Plot and Publish Log' in AutoCAD Options."
            ),
        }
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        return {"found": True, "path": str(path), "records": [], "error": str(exc)}

    table = [row for row in csv.reader(io.StringIO(text)) if any(cell.strip() for cell in row)]
    if not table:
        return {"found": True, "path": str(path), "records": [], "header": []}

    header: list[str] = []
    rows: list[tuple[str, list[str]]] = []
    for row in table:
        tag = row[0].strip().upper()
        if tag == "HD":
            header = row
        elif tag in ("SH", "JF"):
            rows.append((tag, row))

    header = header or []
    records = []
    for tag, row in rows[-limit:]:
        fields = {
            (header[i] if i < len(header) else f"col{i}"): value
            for i, value in enumerate(row[: max(len(header), len(row))])
        }
        flagged = any("warning" in str(value).lower() for value in row)
        records.append(
            {
                "kind": "sheet" if tag == "SH" else "job",
                "fields": fields,
                "status": fields.get("Final Status", ""),
                "warning": flagged,
            }
        )
    return {
        "found": True,
        "path": str(path),
        "header": header,
        "records": records,
        "warnings": sum(1 for record in records if record["warning"]),
    }


async def plot_preflight(backend, *, layouts=None, log_limit: int = 25) -> dict:
    """Every paper-space layout's plot readiness, plus the plot log's warnings.

    A layout is flagged for an unassigned or uninstalled plot style, a missing
    device, scale or paper size. The plot-style catalogue comes from the core's
    ``plot_style_list`` (which reads AutoCAD's own plot-style folders), so a
    style installed outside them is not called missing.
    """
    wanted = {str(name).strip().lower() for name in (layouts or [])}
    setups = await backend.page_setup_list()

    style_error: str | None = None
    installed: set[str] = set()
    try:
        for row in await backend.plot_style_list():
            if row.get("installed") is True:
                installed.add(str(row.get("name", "")).lower())
    except Exception as exc:  # a backend with no catalogue is not a plot failure
        style_error = str(exc)[:200]

    checked: list[dict] = []
    issues: list[dict] = []
    for row in setups:
        name = str(row.get("layout", ""))
        if wanted and name.lower() not in wanted:
            continue
        found: list[str] = []
        style = str(row.get("plot_style") or "")
        if plot_field_unset(style):
            found.append("no plot style assigned")
        elif style_error is None and style.lower() not in installed:
            found.append(f"plot style {style!r} is not in AutoCAD's plot style folders")
        if plot_field_unset(row.get("device")):
            found.append("no plot device assigned")
        if plot_field_unset(row.get("scale")):
            found.append("no plot scale")
        if not row.get("size_mm"):
            found.append("no paper size")
        checked.append({**row, "issues": found})
        issues.extend({"layout": name, "issue": text} for text in found)

    return {
        "ok": True,
        "backend": getattr(backend, "name", ""),
        "layouts_checked": len(checked),
        "layouts": checked,
        "issues": issues,
        "issue_count": len(issues),
        "installed_plot_styles": sorted(installed),
        "plot_style_error": style_error,
        "plot_log": plot_log_tail(log_limit),
    }
