"""Reading the source drawing list out of a real ``ACAD_TABLE``.

The loose-text reader in :mod:`auto_autocad.source_list` rebuilds the index from
``TEXT`` laid out on a grid and runs offline (the core converts the DWG, ezdxf
reads it). A project whose source index is a real ``ACAD_TABLE`` instead needs
the live seat: ezdxf drops that entity on read, so the cells are reached the
only way left -- AutoLISP, through the core's ``system_run_lisp``.

``system_run_lisp`` reads its answer back out of the ``USERS1`` sysvar, which
AutoCAD caps in length, so the rows do not travel in the return value: one call
writes the table to a temporary TSV file and answers a short status, and the
pure parser (:func:`auto_autocad.source_list.parse_table_tsv`) turns the file into the
same ``rows`` the loose-text reader produces. Every stage after this one -- the
entry minting, the sheet builder, the publish set, the takeoff -- reads that
array and never learns which reader built it.

The table is read from the *active* document, so :func:`rows_from_table` first
brings the source drawing into the seat (``discover.ensure_open``). That is a
visible side effect of a tool whose result is otherwise read-only.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from .discover import ensure_open
from .source_list import TABLE_COLUMNS, column_indexes, parse_table_tsv

__all__ = ["TABLE_LAYOUT", "rows_from_table", "table_expression"]

#: The layout the source table sits in. A source index lives in model space; a
#: project whose table sits on a paper-space tab names that tab here.
TABLE_LAYOUT = "Model"

#: The status the dump answers with on success, before the row/column counts.
_OK = "OK"

#: The one AutoLISP call that dumps an ``ACAD_TABLE`` to a TSV file. It is a
#: single expression because ``system_run_lisp`` sends exactly one form; the
#: dump goes to a file because ``USERS1`` truncates a long answer. ``{layer}``
#: is an extra filter clause (empty for "any layer"), ``{index}`` picks which
#: table, and the rest are AutoLISP string literals.
_EXPRESSION = """\
(vl-load-com)
(setq _k8ss (ssget "_X" (list (cons 0 "ACAD_TABLE") (cons 410 {layout}){layer})))
(if (null _k8ss)
  {no_table}
  (progn
    (setq _k8e (ssname _k8ss {index}))
    (if (null _k8e)
      {no_index}
      (progn
        (setq _k8t (vlax-ename->vla-object _k8e))
        (setq _k8r (vla-get-Rows _k8t))
        (setq _k8c (vla-get-Columns _k8t))
        (setq _k8f (open {path} "w"))
        (if (null _k8f)
          {no_open}
          (progn
            (setq _k8i 0)
            (while (< _k8i _k8r)
              (setq _k8j 0)
              (setq _k8line "")
              (while (< _k8j _k8c)
                (setq _k8cell (vla-GetTextString _k8t _k8i _k8j))
                (if (null _k8cell) (setq _k8cell ""))
                (setq _k8line (strcat _k8line _k8cell))
                (if (< _k8j (1- _k8c)) (setq _k8line (strcat _k8line "\\t")))
                (setq _k8j (1+ _k8j))
              )
              (write-line _k8line _k8f)
              (setq _k8i (1+ _k8i))
            )
            (close _k8f)
            (strcat "OK " (itoa _k8r) "x" (itoa _k8c))
          )
        )
      )
    )
  )
)
"""


def _lisp_string(value: str) -> str:
    """`value` as an AutoLISP string literal (backslash and quote escaped)."""
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def table_expression(
    *,
    path: str,
    layer: str = "",
    index: int = 0,
    layout: str = TABLE_LAYOUT,
) -> str:
    """The AutoLISP call that dumps the source ``ACAD_TABLE`` to the file `path`.

    ``layer``, when named, adds ``(cons 8 "<layer>")`` to the selection so the
    table's own layer picks it out; ``index`` chooses among the tables the
    filter still matches, in ``ssget`` order.
    """
    layer = str(layer or "").strip()
    clause = f" (cons 8 {_lisp_string(layer)})" if layer else ""
    index = int(index)
    return _EXPRESSION.format(
        layout=_lisp_string(layout),
        layer=clause,
        index=index,
        path=_lisp_string(path),
        no_table=_lisp_string(f"ERR no ACAD_TABLE in layout {layout}"),
        no_index=_lisp_string(f"ERR no ACAD_TABLE at index {index}"),
        no_open=_lisp_string("ERR cannot open the dump file"),
    )


async def rows_from_table(
    backend,
    *,
    path: str,
    layer: str = "",
    index: int = 0,
    layout: str = TABLE_LAYOUT,
    columns=TABLE_COLUMNS,
    code_re=None,
    section_re=None,
    scale_re=None,
) -> dict:
    """Read the source drawing's ``ACAD_TABLE`` and rebuild its rows.

    The drawing named by `path` is brought into the seat (``ensure_open``) and
    its table at `index`, optionally on `layer`, is dumped in one
    ``system_run_lisp`` call and parsed. Returns ``{"ok", "route", "rows",
    "issues"}``: a refusal -- no table, an out-of-range index, no live seat --
    comes back ``ok: false`` with the reason as the single issue, while a dump
    that holds no code row is ``ok`` with a ``no_rows`` issue, exactly as the
    loose-text reader reports it.
    """
    await ensure_open(backend, Path(str(path)))
    wanted = column_indexes(columns)

    handle, dump = tempfile.mkstemp(prefix="auto-autocad-table-", suffix=".tsv")
    os.close(handle)
    try:
        report = await backend.system_run_lisp(
            table_expression(path=dump, layer=layer, index=index, layout=layout)
        )
        status = str(report.get("result") or "") if report.get("ok") else ""
        if not status.startswith(_OK):
            reason = status or str(report.get("error") or "the seat refused the read")
            return {
                "ok": False,
                "route": "lisp",
                "rows": [],
                "issues": [{"type": "table_unreadable", "hint": reason}],
            }
        text = Path(dump).read_text(encoding="utf-8", errors="replace")
    finally:
        try:
            os.remove(dump)
        except OSError:
            pass

    kwargs = {}
    if code_re is not None:
        kwargs["code_re"] = code_re
    if section_re is not None:
        kwargs["section_re"] = section_re
    if scale_re is not None:
        kwargs["scale_re"] = scale_re
    rows, issues = parse_table_tsv(text, columns=wanted, **kwargs)
    return {"ok": True, "route": "lisp", "rows": rows, "issues": issues}
