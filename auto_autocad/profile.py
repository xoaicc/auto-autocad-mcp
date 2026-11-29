"""The per-project profile: every constant that is specific to *one* project.

The drawing-code prefix, the plot style, the source layer, the frame's value
cells, material units and layer rules -- all of it is project data, not code.
It lives here as one JSON object so a new project is a file, not a code change.

Resolution order, for every value:

    tool parameter (non-empty)  >  auto-autocad.profile.json  >  DEFAULT_PROFILE

The file is ``auto-autocad.profile.json`` in the working directory, or the path
named by ``AUTO_AUTOCAD_PROFILE``. It is read once at server start into the process-wide
*active* profile. ``DEFAULT_PROFILE`` mirrors the built-in constants exactly, so
a run with no file behaves as before -- a test holds the two equal.

Unknown keys and type mismatches are refused, not ignored: a typo in a profile
would otherwise silently keep the default and look like the setting did nothing.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

__all__ = [
    "DEFAULT_PROFILE",
    "ENV_VAR",
    "PROFILE_FILENAME",
    "SOURCE_KINDS",
    "Profile",
    "active",
    "load_profile",
    "set_active",
]

#: Environment variable naming the profile file (an absolute path wins over cwd).
ENV_VAR = "AUTO_AUTOCAD_PROFILE"

#: The profile file looked for in the working directory when the env var is unset.
PROFILE_FILENAME = "auto-autocad.profile.json"

#: How the source drawing list is read (``source.kind``). ``text_grid`` rebuilds
#: it from loose TEXT laid out on a grid and runs offline; ``acad_table`` reads
#: a real ``ACAD_TABLE`` and needs the live seat. ``_merge`` checks that the key
#: is a string but not which string, so the value is checked here instead.
SOURCE_KINDS: tuple[str, ...] = ("text_grid", "acad_table")

#: The built-in profile: the neutral, project-less defaults. A run with no
#: profile file gets these; a real project supplies its own values in
#: ``auto-autocad.profile.json`` (``examples/sample.profile.json`` is a worked
#: example). The module constants derive from here, so this is the one place a
#: project's numbers live.
DEFAULT_PROFILE: dict = {
    "project": "",
    "app": {
        # The server's display name (``project`` + this ``title``) and the prefix
        # every tool is named with. They are identity, not business data, but
        # they are still project-specific: a new project names its tools
        # ``<tool_prefix>_seat_health`` and so on. The server reads them at
        # *import* (FastMCP names the server and its tools once, at registration),
        # so a project that wants its own names sets them here and starts the
        # server with this file in reach (cwd or ``$AUTO_AUTOCAD_PROFILE``).
        "title": "Shopdrawing MCP",
        "tool_prefix": "auto",
    },
    "codes": {
        # A project's drawing-code prefix and the pattern its base-design source
        # codes are written in (e.g. ``P1.BLD1.EL1-24-006``).
        # The neutral default is a bare placeholder a project replaces.
        "prefix": "PRJ-SD-EP",
        "source_code_re": (
            r"^[A-Z](?P<tower>\d)\.[A-Z0-9]+\.EL(?P<el>\d)-(?P<group>\d{2})-(?P<seq>\d{3})$"
        ),
        "group_width": 2,
        "seq_width": 3,
        "sheet_width": 2,
        "expect_tower": "",
        "expect_el": "",
    },
    "list": {
        "columns": ["code", "title", "building", "sheet", "revision", "scale"],
        "headings": {
            "code": "DRAWING NO",
            "title": "DRAWING TITLE",
            "building": "BUILDING",
            "sheet": "SHEET",
            "revision": "REV",
            "scale": "SCALE",
        },
        "default_revision": "A",
        "default_scale": "1:1",
    },
    "source": {
        "kind": "text_grid",
        # The layer the base design's index cells sit on; empty until a project
        # names its own.
        "layer": "",
        "acad_table": {
            "layer": "",
            "index": 0,
            "columns": {"code": 0, "title": 1, "scale": 4},
        },
        # Source groups left out of the rebuilt list (the base design's own
        # drawing-list sheets; ``["30"]`` in the worked example).
        "drop_groups": [],
        "row_band": 900.0,
        "table_split_x": 6_100_000.0,
        "title_near": 2_000.0,
        "title_far": 20_000.0,
        "scale_after": 30_000.0,
        "scale_re": r"\d+\s*/\s*\d+",
        "section_re": r"^\d{1,2}[\s.\-]",
    },
    "sheets": {
        "sizes": ["A4", "A3", "A2", "A1", "A0"],
        "size": "A3",
        "frame_origin": [0.0, 0.0],
        "frame_scale": 1.0,
        "frame_layer": "_dim",
        # Where the frame's blank cells are (paper-space millimetres), keyed by
        # the value each holds; empty until a project names its own frame and
        # cells (the worked example has a full set).
        "value_cells": {},
    },
    "plot": {
        # The plot style a publish forces on every sheet; empty plots each
        # layout with the style its own page setup names.
        "style": "",
        "pin_where": ["first", "last"],
        "sheet_number_re": r"\.(\d+)$",
        "target_single_file": 6,
        "dsd_version": 1,
        "dsd_minor_version": 1,
    },
    "materials": {
        "units": {"conduit": "m", "wire": "m", "device": "cái"},
        "pair_tolerance": 1500.0,
        "headings": {
            "seq": "STT",
            "symbol": "KÝ HIỆU",
            "kind": "LOẠI",
            "description": "MÔ TẢ",
            "unit": "ĐƠN VỊ",
            "quantity": "SỐ LƯỢNG",
        },
        "map": "materials.map.json",
        # The layer pattern each material kind is recognised on. The neutral
        # default matches nothing (``^$``); a project names its own layers.
        "rules": {
            "conduit": {"layer_re": "^$", "unit": "m"},
            "wire": {"layer_re": "^$", "unit": "m"},
            "device": {"layer_re": "^$", "unit": "cái"},
        },
    },
    "takeoff": {
        "length_units": {"mm": 1.0, "cm": 0.1, "m": 0.001},
        "headings": {"layer": "LAYER", "count": "COUNT", "length": "LENGTH"},
    },
    "export": {
        "formats": ["csv", "xlsx"],
        "dwg_version": "R2018",
        "table": {
            "layer": "TEXT",
            "row_height": 7.0,
            "text_height": 2.5,
            "origin": [0.0, 0.0],
            "column_widths": [],
            "title": "",
        },
    },
}


class Profile:
    """A resolved profile: the merged data plus where it came from."""

    __slots__ = ("data", "source", "path")

    def __init__(self, data: dict, *, source: str = "default", path: str | None = None):
        self.data = data
        self.source = source
        self.path = path

    def __getitem__(self, section: str) -> dict:
        return self.data[section]

    def value(self, dotted: str, default=None):
        """One nested value by dotted key (``"codes.prefix"``), or `default`."""
        node = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def as_dict(self) -> dict:
        return copy.deepcopy(self.data)

    def describe(self) -> dict:
        """A tool-sized view: where it came from and the project it names."""
        return {
            "source": self.source,
            "path": self.path,
            "project": self.data.get("project", ""),
        }


_ACTIVE = Profile(copy.deepcopy(DEFAULT_PROFILE), source="default")


def active() -> Profile:
    """The profile every module reads: the default until one is loaded."""
    return _ACTIVE


def set_active(profile: Profile) -> None:
    """Install `profile` process-wide (the server does this once, at startup)."""
    global _ACTIVE
    _ACTIVE = profile


def _resolve(path: str | None) -> tuple[Path | None, str]:
    """``(path, origin)``: explicit, then ``$AUTO_AUTOCAD_PROFILE``, then the cwd file."""
    if path:
        return Path(path), "explicit"
    from_env = os.environ.get(ENV_VAR)
    if from_env:
        return Path(from_env), "env"
    cwd = Path(PROFILE_FILENAME)
    if cwd.is_file():
        return cwd, "cwd"
    return None, "default"


def _type_ok(base, value) -> bool:
    """Is `value` the same shape as the default `base`? (numbers share one type.)"""
    if isinstance(base, bool):
        return isinstance(value, bool)
    if isinstance(base, (int, float)):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if isinstance(base, str):
        return isinstance(value, str)
    if isinstance(base, list):
        return isinstance(value, list)
    return True


_VALUE_CELL_SCHEMA: dict = {"at": [0.0, 0.0], "height": 1.2, "layer": ""}


def _merge(default: dict, override: dict, *, prefix: str = "") -> dict:
    """Deep-merge `override` into a copy of `default`, refusing unknown keys."""
    merged = copy.deepcopy(default)
    for key, value in override.items():
        where = f"{prefix}{key}"
        if prefix == "sheets.value_cells.":
            if not isinstance(value, dict):
                raise ValueError(f"profile key {where!r} must be a JSON object")
            merged[key] = _merge(_VALUE_CELL_SCHEMA, value, prefix=f"{where}.")
            continue
        if key not in merged:
            raise ValueError(f"unknown profile key {where!r}")
        base = merged[key]
        if isinstance(base, dict):
            if not isinstance(value, dict):
                raise ValueError(f"profile key {where!r} must be a JSON object")
            merged[key] = _merge(base, value, prefix=f"{where}.")
        elif not _type_ok(base, value):
            raise ValueError(
                f"profile key {where!r} must be {type(base).__name__}; got {type(value).__name__}"
            )
        else:
            merged[key] = value
    return merged


def load_profile(path: str | None = None) -> Profile:
    """Read and validate the profile, or hand back the built-in defaults.

    `path` (or ``$AUTO_AUTOCAD_PROFILE``) names the file explicitly; a missing
    explicit file is an error. With neither, ``auto-autocad.profile.json`` in the
    working directory is used when present, else ``DEFAULT_PROFILE``.
    """
    resolved, origin = _resolve(path)
    if resolved is None:
        return Profile(copy.deepcopy(DEFAULT_PROFILE), source="default")
    raw = json.loads(Path(resolved).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("profile must be a JSON object")
    data = _merge(DEFAULT_PROFILE, raw)
    kind = data["source"]["kind"]
    if kind not in SOURCE_KINDS:
        raise ValueError(
            f"profile key 'source.kind' must be one of {SOURCE_KINDS}; got {kind!r}"
        )
    return Profile(data, source=origin, path=str(resolved))
