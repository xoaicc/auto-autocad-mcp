"""Test setup: the package under test and the core it borrows, on ``sys.path``.

The tests never touch AutoCAD: every backend is a scripted double (``fakes``).
They also never write inside ``INPUT`` -- what they do write goes to
``tmp_path``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parent  # mcp/auto-autocad-mcp
CORE = PACKAGE.parent / "autocad-mcp-pro"

for _path in (str(PACKAGE), str(CORE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)


@pytest.fixture(autouse=True)
def _open_paths(monkeypatch):
    """No ``ALLOWED_PATHS`` ceiling: the sandbox is ``tmp_path``, not the project.

    The path policy itself is exercised by its own tests (``test_xrefs`` sets a
    ceiling for that); every other test writes to a temporary folder, which
    would otherwise be refused on a machine whose server is scoped to the
    project.
    """
    import config

    monkeypatch.setattr(config.settings, "allowed_paths", [])
