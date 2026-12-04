"""Closing the drawings a scan left in the seat, one drawing per process.

Discovery opens every drawing it reads, because a layout list comes from the
drawing and not from its name, and closing them again from the same COM session
is what this module exists to avoid. Measured 2026-12-04 on AutoCAD 2027
(32.0.156.0): a scan that closed seven drawings inside the server's session took
``acad.exe`` down with heap corruption (``c0000374``) in two of three runs; the
same scan without the closes finished, and closing the same seven drawings one
per fresh process never failed. So this module does exactly that -- every COM
contact is its own short-lived process, and the caller here only reads JSON.

Usage::

    python -m auto_autocad.seat_drain                  # list what is open
    python -m auto_autocad.seat_drain --under <dir>    # close drawings under dir
    python -m auto_autocad.seat_drain --all --yes      # close everything

A drawing with unsaved changes is never closed: it is reported as ``dirty`` and
left alone, because dropping someone's edits is worse than a full seat.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

__all__ = ["main", "plan"]

#: Each COM contact gets this many seconds; a seat busy with a plot can take a
#: while to answer the first call.
_CALL_TIMEOUT = 120


def plan(
    documents: list[dict],
    *,
    under: str | None = None,
    close_all: bool = False,
    allow_dirty: bool = False,
) -> dict:
    """Split the seat's documents into what to close and what to leave.

    ``documents`` are the rows from ``--probe`` (``index``, ``name``,
    ``full_name``, ``saved``). A row is closable when the caller asked for it
    (``close_all`` or a path under ``under``) and it is not dirty; a dirty row is
    refused by name rather than closed, unless ``allow_dirty`` says the caller
    means to drop those edits.
    """
    target: list[dict] = []
    keep: list[dict] = []
    refused: list[dict] = []
    root = str(under).lower().rstrip("\\/") if under else None
    for row in documents:
        full = str(row.get("full_name") or "").lower()
        wanted = close_all or (
            root is not None and (full == root or full.startswith(root + "\\") or full.startswith(root + "/"))
        )
        if not wanted:
            keep.append(row)
        elif not row.get("saved", True) and not allow_dirty:
            refused.append(row)
        else:
            target.append(row)
    return {"close": target, "keep": keep, "refused": refused}


def _run_json(args: list[str]) -> object:
    done = subprocess.run(
        [sys.executable, "-m", "auto_autocad.seat_drain", *args],
        capture_output=True,
        text=True,
        timeout=_CALL_TIMEOUT,
    )
    if done.returncode != 0:
        raise SystemExit((done.stderr or done.stdout or "").strip() or f"seat_drain failed ({done.returncode})")
    return json.loads(done.stdout)


def _probe() -> list[dict]:
    # A fresh process per contact: see the module docstring.
    return _run_json(["--probe"])  # type: ignore[return-value]


def _close(index: int, discard: bool) -> dict:
    args = ["--close-index", str(index)]
    if discard:
        args.append("--discard")
    return _run_json(args)  # type: ignore[return-value]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m auto_autocad.seat_drain")
    parser.add_argument("--under", default=None, help="only close drawings under this folder")
    parser.add_argument("--all", action="store_true", help="close every open drawing")
    parser.add_argument("--yes", action="store_true", help="close without asking for a plan first")
    parser.add_argument("--discard", action="store_true", help="also close drawings with unsaved changes")
    # Internal: one COM contact per process.
    parser.add_argument("--probe", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--close-index", type=int, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.probe:
        print(json.dumps(_probe_com(), ensure_ascii=False))
        return 0
    if args.close_index is not None:
        print(json.dumps(_close_one_com(args.close_index, args.discard), ensure_ascii=False))
        return 0

    documents = _probe()
    if not documents:
        print("the seat holds no drawings")
        return 0
    chosen = plan(documents, under=args.under, close_all=args.all, allow_dirty=args.discard)
    for row in chosen["keep"]:
        print(f"keep    {row['index']}  {row['name']}")
    for row in chosen["refused"]:
        print(f"dirty   {row['index']}  {row['name']}  -- unsaved changes, pass --discard to drop them")
    if not chosen["close"]:
        print("nothing to close")
        return 0
    for row in chosen["close"]:
        print(f"close   {row['index']}  {row['name']}")
    if not args.yes:
        print("re-run with --yes to close them")
        return 0

    closed = 0
    # Each round re-reads the seat, so indexes are never reused after a close.
    for _ in range(len(chosen["close"]) + 2):
        try:
            documents = _probe()
        except SystemExit as exc:  # a seat that stopped answering ends the run
            print(f"stopped: {exc}")
            break
        remaining = plan(documents, under=args.under, close_all=args.all, allow_dirty=args.discard)
        if not remaining["close"]:
            break
        row = remaining["close"][-1]
        try:
            result = _close(int(row["index"]), args.discard)
        except SystemExit as exc:
            print(f"stopped at {row['name']}: {exc}")
            break
        if not result.get("ok"):
            print(f"refused {row['name']}: {result.get('error')}")
            break
        closed += 1
        print(f"closed  {row['name']}")
    try:
        left = len(_probe())
    except SystemExit as exc:
        print(f"closed {closed} drawing(s); the seat stopped answering: {exc}")
        return 0
    print(f"closed {closed} drawing(s); {left} still open")
    return 0


def _acad():
    """The running seat, with its documents readable.

    Asking for the application right after a close can hand back a proxy that
    answers nothing (``AutoCAD.Application.Documents`` AttributeError, measured
    2026-12-04 while a publish was still settling), so the contact is retried a
    few times before the drain gives up on that drawing.
    """
    import time

    import win32com.client  # local: only the COM contacts need pywin32

    last: Exception | None = None
    for _ in range(5):
        try:
            app = win32com.client.GetActiveObject("AutoCAD.Application")
            int(app.Documents.Count)  # the proxy is only useful once this answers
            return app
        except Exception as exc:  # noqa: BLE001 - a busy seat is not a failure yet
            last = exc
            time.sleep(1.0)
    raise SystemExit(f"could not reach the AutoCAD seat: {last}")


def _probe_com() -> list[dict]:
    app = _acad()
    documents = app.Documents
    rows = []
    for index in range(int(documents.Count)):
        doc = documents.Item(index)
        rows.append(
            {
                "index": index,
                "name": str(doc.Name),
                "full_name": str(doc.FullName),
                "saved": bool(doc.Saved),
            }
        )
    return rows


def _close_one_com(index: int, discard: bool) -> dict:
    app = _acad()
    documents = app.Documents
    if index < 0 or index >= int(documents.Count):
        return {"ok": False, "error": f"no document at index {index}"}
    doc = documents.Item(index)
    name = str(doc.Name)
    if not bool(doc.Saved) and not discard:
        return {"ok": False, "error": f"{name!r} has unsaved changes"}
    # Close(False): never write, and never raise AutoCAD's Save dialog.
    doc.Close(False)
    return {"ok": True, "closed": name}


if __name__ == "__main__":
    raise SystemExit(main())
