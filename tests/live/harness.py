"""Tiny runner shared by the live scripts: run a step, record pass/fail, write the report JSON.

Everything here talks to a running AutoCAD seat (COM). The scripts in this
folder are never collected by pytest (they are not named ``test_*``) and run
**only after the person whose AutoCAD it is has agreed** -- see ``README.md``.
"""

from __future__ import annotations

import inspect
import json
import os
import sys
import traceback
from pathlib import Path

#: ``tests/live/harness.py`` -> repository root (``auto-autocad-mcp``).
ROOT = Path(__file__).resolve().parents[2]

#: Default to the shipped sample profile unless ``AUTO_AUTOCAD_PROFILE`` is set.
os.environ.setdefault(
    "AUTO_AUTOCAD_PROFILE", str(ROOT / "examples" / "sample.profile.json")
)

#: Where a run writes its report and any temporary output (git-ignored).
OUT = Path(os.environ.get("AUTO_AUTOCAD_LIVE_OUT", str(ROOT / ".live_out")))

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

results: list[dict] = []


async def step(label: str, fn, *args, expect_error: str = "", **kwargs):
    """Run one tool call (sync or async) and record whether it behaved.

    ``expect_error`` names a substring the call is *supposed* to fail with; a
    call that raises it passes, anything else fails.
    """
    try:
        value = fn(*args, **kwargs)
        if inspect.isawaitable(value):
            value = await value
    except Exception as err:  # noqa: BLE001 - every outcome is recorded
        ok = bool(expect_error) and expect_error in str(err)
        results.append({"step": label, "ok": ok, "error": f"{type(err).__name__}: {err}"})
        print(("PASS" if ok else "FAIL"), label, "->", err)
        if not ok:
            traceback.print_exc()
        return None
    ok = not expect_error
    results.append({"step": label, "ok": ok})
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    print(("PASS" if ok else "FAIL"), label, "->", text[:200])
    return value


def check(label: str, ok: bool, detail: str = "") -> None:
    """Record one assertion the caller made about a tool's result."""
    results.append({"step": label, "ok": bool(ok), "detail": detail})
    print(("PASS" if ok else "FAIL"), label, detail)


def skip(label: str, reason: str) -> None:
    """Record a skipped step when optional live sample paths are not configured."""
    results.append({"step": label, "ok": True, "skipped": True, "reason": reason})
    print("SKIP", label, "->", reason)


def payload(result) -> dict:
    """The tool's structured dict out of a FastMCP ``CallToolResult``."""
    data = getattr(result, "data", None)
    if isinstance(data, dict):
        return data
    return json.loads(result.content[0].text)


def finish(report: str) -> int:
    """Write the report JSON under :data:`OUT` and return an exit code."""
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{report}.json"
    path.write_text(json.dumps(results, indent=1), encoding="utf-8")
    failed = [r for r in results if not r["ok"]]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed. Report: {path}")
    return 1 if failed else 0
