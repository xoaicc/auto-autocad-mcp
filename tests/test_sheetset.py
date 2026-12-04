"""The shopdrawing set: the entry rules, the .dsd text, and the publish verdict."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import pytest

from fakes import FakeBackend, page_setup
from auto_autocad.sheetset import (
    DSD_KINDS,
    PIN_WHERE,
    PROJECT_STYLE,
    TARGET_SINGLE_FILE,
    _settle,
    _stamp,
    apply_plot_style,
    dsd_text,
    entry_rows,
    order_rows,
    plot_style_gaps,
    publish_set,
    restore_plot_style,
    sheet_code,
    sheet_tail,
    style_expression,
    write_dsd,
)


def run(coro):
    return asyncio.run(coro)


def touch(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


# ---------------------------------------------------------------------------
# entry_rows
# ---------------------------------------------------------------------------


def test_dsd_kinds_is_the_one_extension(tmp_path):
    assert DSD_KINDS == (".dsd",)


def test_a_good_entry_becomes_a_row(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    rows, issues = entry_rows([{"dwg": str(dwg), "layout": " Layout1 ", "setup": "P1"}])
    assert rows == [{"dwg": str(dwg), "layout": "Layout1", "setup": "P1"}]
    assert issues == []


def test_a_relative_drawing_resolves_against_base_dir(tmp_path):
    touch(tmp_path / "dwg" / "A.dwg")
    rows, issues = entry_rows([{"dwg": "A.dwg", "layout": "Layout1"}], base_dir=str(tmp_path / "dwg"))
    assert rows == [{"dwg": str(tmp_path / "dwg" / "A.dwg"), "layout": "Layout1", "setup": ""}]
    assert issues == []


def test_a_row_with_no_drawing_is_reported(tmp_path):
    rows, issues = entry_rows([{"layout": "Layout1"}])
    assert rows == []
    assert issues == [{"row": 0, "error": "missing dwg"}]


def test_a_row_with_no_layout_is_reported(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    rows, issues = entry_rows([{"dwg": str(dwg)}])
    assert rows == []
    assert issues == [{"row": 0, "dwg": str(dwg), "error": "missing layout"}]


def test_a_drawing_that_is_not_on_disk_is_reported_not_passed_through(tmp_path):
    rows, issues = entry_rows([{"dwg": str(tmp_path / "gone.dwg"), "layout": "Layout1"}])
    assert rows == []
    assert issues == [
        {"row": 0, "dwg": str(tmp_path / "gone.dwg"), "error": "drawing not found"}
    ]


def test_a_non_object_entry_is_reported():
    assert entry_rows(["A.dwg"])[1] == [{"row": 0, "error": "not an object"}]


def test_entry_rows_of_nothing_is_empty():
    assert entry_rows(None) == ([], [])


# ---------------------------------------------------------------------------
# dsd_text / write_dsd
# ---------------------------------------------------------------------------


def test_dsd_text_is_the_format_publish_reads(tmp_path):
    dwg = tmp_path / "A.dwg"
    pdf = tmp_path / "out" / "set.pdf"
    rows = [{"dwg": str(dwg), "layout": "Layout1", "setup": ""}]
    expected = "\n".join(
        [
            "[DWF6Version]",
            "Ver=1",
            "[DWF6MinorVersion]",
            "MinorVer=1",
            "[DWF6Sheet:A-Layout1]",
            f'Dwg="{dwg}"',
            "Layout=Layout1",
            "Setup=",
            f'OriginalSheetPath="{dwg}"',
            "Has Plot Port=0",
            "Has3DDWF=0",
            "[Target]",
            f"Type={TARGET_SINGLE_FILE}",
            f'DWF="{pdf}"',
            f'OUT="{pdf.parent}"',
            "PWD=",
        ]
    ) + "\n"
    assert dsd_text(rows, output_pdf=str(pdf)) == expected


def test_a_sheet_name_carries_the_drawing_stem(tmp_path):
    rows = [
        {"dwg": str(tmp_path / "A.dwg"), "layout": "Layout1", "setup": ""},
        {"dwg": str(tmp_path / "B.dwg"), "layout": "Layout1", "setup": ""},
    ]
    text = dsd_text(rows, output_pdf=str(tmp_path / "s.pdf"))
    assert "[DWF6Sheet:A-Layout1]" in text
    assert "[DWF6Sheet:B-Layout1]" in text


def test_write_dsd_reports_what_it_lists(tmp_path):
    rows = [
        {"dwg": str(tmp_path / "A.dwg"), "layout": "Layout1", "setup": ""},
        {"dwg": str(tmp_path / "A.dwg"), "layout": "Layout2", "setup": ""},
        {"dwg": str(tmp_path / "B.dwg"), "layout": "Layout1", "setup": ""},
    ]
    pdf = tmp_path / "set.pdf"
    out = write_dsd(str(tmp_path / "set.dsd"), rows, output_pdf=str(pdf))
    assert out["sheets"] == 3
    assert out["drawings"] == 2
    assert out["output_pdf"] == str(pdf)
    assert out["bytes"] > 0
    assert Path(out["path"]).read_text(encoding="utf-8") == dsd_text(rows, output_pdf=str(pdf))


def test_write_dsd_creates_the_folder(tmp_path):
    target = tmp_path / "made" / "up" / "set.dsd"
    write_dsd(str(target), [], output_pdf=str(tmp_path / "s.pdf"))
    assert target.is_file()


# ---------------------------------------------------------------------------
# _stamp / _settle
# ---------------------------------------------------------------------------


def test_stamp_of_a_missing_file_is_none(tmp_path):
    assert _stamp(tmp_path / "no.pdf") is None


def test_stamp_carries_mtime_and_size(tmp_path):
    pdf = touch(tmp_path / "a.pdf", b"12345")
    stamp = _stamp(pdf)
    assert stamp is not None and stamp[1] == 5


def test_settle_reads_a_file_that_is_already_there_as_written(tmp_path):
    pdf = touch(tmp_path / "a.pdf")
    state, stamp = run(_settle(pdf, None, timeout=0.05, interval=0.01))
    assert state == "written"
    assert stamp == _stamp(pdf)


def test_settle_leaves_an_untouched_file_unchanged(tmp_path):
    pdf = touch(tmp_path / "a.pdf")
    state, _ = run(_settle(pdf, _stamp(pdf), timeout=0.05, interval=0.01))
    assert state == "unchanged"


def test_settle_of_a_file_that_never_lands_is_missing(tmp_path):
    state, stamp = run(_settle(tmp_path / "a.pdf", None, timeout=0.05, interval=0.01))
    assert (state, stamp) == ("missing", None)


def test_settle_waits_for_a_file_that_lands_late(tmp_path):
    pdf = tmp_path / "late.pdf"

    async def writer():
        await asyncio.sleep(0.05)
        touch(pdf)

    async def settle_while_writing():
        task = asyncio.ensure_future(writer())
        try:
            return await _settle(pdf, None, timeout=2.0, interval=0.02)
        finally:
            await task

    state, stamp = run(settle_while_writing())
    assert state == "written"
    assert stamp is not None


# ---------------------------------------------------------------------------
# plot_style_gaps
# ---------------------------------------------------------------------------


def _tool(backend, rows):
    return run(plot_style_gaps(backend, rows))


def test_a_sheet_whose_style_is_installed_has_no_gap(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    backend = FakeBackend(
        setups_by_drawing={str(dwg).lower(): [page_setup("Layout1")]},
        styles=[{"name": "K8CT1.ctb", "installed": True}],
    )
    result = _tool(backend, [{"dwg": str(dwg), "layout": "Layout1", "setup": ""}])
    assert result["checked"] is True
    assert result["blocked"] is False
    assert result["gaps"] == []
    assert result["gap_count"] == 0


def test_a_style_autocad_does_not_have_is_a_gap(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    backend = FakeBackend(
        setups_by_drawing={
            str(dwg).lower(): [page_setup("Layout1", plot_style="K8CT1_FILE IN.ctb")]
        },
        styles=[{"name": "K8CT1.ctb", "installed": True}],
    )
    result = _tool(backend, [{"dwg": str(dwg), "layout": "Layout1", "setup": ""}])
    assert result["blocked"] is True
    assert result["gaps"] == [
        {
            "dwg": str(dwg),
            "layout": "Layout1",
            "plot_style": "K8CT1_FILE IN.ctb",
            "issue": "plot style 'K8CT1_FILE IN.ctb' is not in AutoCAD's plot style folders",
        }
    ]


def test_a_layout_with_no_style_is_a_gap(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    backend = FakeBackend(
        setups_by_drawing={str(dwg).lower(): [page_setup("Layout1", plot_style="")]},
        styles=[{"name": "K8CT1.ctb", "installed": True}],
    )
    result = _tool(backend, [{"dwg": str(dwg), "layout": "Layout1", "setup": ""}])
    assert [gap["issue"] for gap in result["gaps"]] == ["no plot style assigned"]


def test_a_layout_the_drawing_does_not_carry_is_a_gap(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    backend = FakeBackend(
        setups_by_drawing={str(dwg).lower(): [page_setup("Layout1")]},
        styles=[{"name": "K8CT1.ctb", "installed": True}],
    )
    result = _tool(backend, [{"dwg": str(dwg), "layout": "Gone", "setup": ""}])
    assert [gap["issue"] for gap in result["gaps"]] == ["layout not found in the drawing"]


def test_a_style_installed_outside_the_catalogue_is_not_a_gap(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    backend = FakeBackend(
        setups_by_drawing={str(dwg).lower(): [page_setup("Layout1", plot_style="Only.ctb")]},
        styles=[{"name": "Only.ctb", "installed": True}],
    )
    assert _tool(backend, [{"dwg": str(dwg), "layout": "Layout1", "setup": ""}])["gaps"] == []


def test_an_unreadable_catalogue_calls_nothing_a_gap(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    backend = FakeBackend(setups_by_drawing={str(dwg).lower(): [page_setup("Layout1")]})

    async def no_catalogue():
        raise RuntimeError("no plot style folders")

    backend.plot_style_list = no_catalogue
    result = _tool(backend, [{"dwg": str(dwg), "layout": "Layout1", "setup": ""}])
    assert result["checked"] is False
    assert result["blocked"] is False
    assert result["error"] == "no plot style folders"
    assert result["gaps"] == []


def test_a_drawing_that_will_not_open_is_named_not_left_clean(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    backend = FakeBackend(
        setups_by_drawing={str(dwg).lower(): [page_setup("Layout1")]},
        styles=[{"name": "K8CT1.ctb", "installed": True}],
    )

    async def locked(_path, **_kwargs):
        raise RuntimeError("drawing is locked")

    backend.drawing_open = locked
    result = _tool(backend, [{"dwg": str(dwg), "layout": "Layout1", "setup": ""}])
    assert result["gaps"] == [
        {
            "dwg": str(dwg),
            "layout": "Layout1",
            "issue": "layout could not be read",
            "error": "drawing is locked",
        }
    ]


def test_each_drawing_is_read_under_its_own_setups(tmp_path):
    a = touch(tmp_path / "A.dwg")
    b = touch(tmp_path / "B.dwg")
    backend = FakeBackend(
        setups_by_drawing={
            str(a).lower(): [page_setup("Layout1")],
            str(b).lower(): [page_setup("Layout1", plot_style="Missing.ctb")],
        },
        styles=[{"name": "K8CT1.ctb", "installed": True}],
    )
    result = _tool(
        backend,
        [
            {"dwg": str(a), "layout": "Layout1", "setup": ""},
            {"dwg": str(b), "layout": "Layout1", "setup": ""},
        ],
    )
    assert [Path(gap["dwg"]).name for gap in result["gaps"]] == ["B.dwg"]
    assert sorted(Path(path).name for path in backend.opened) == ["A.dwg", "B.dwg"]


def test_an_already_open_drawing_is_activated_not_opened_again(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    backend = FakeBackend(
        setups_by_drawing={str(dwg).lower(): [page_setup("Layout1")]},
        styles=[{"name": "K8CT1.ctb", "installed": True}],
    )
    backend.documents = [{"name": "A.dwg", "path": str(dwg)}]
    _tool(backend, [{"dwg": str(dwg), "layout": "Layout1", "setup": ""}])
    assert backend.activated == [str(dwg)]
    assert backend.opened == []


def test_allow_missing_styles_turns_the_block_into_an_override(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    backend = FakeBackend(
        setups_by_drawing={
            str(dwg).lower(): [page_setup("Layout1", plot_style="K8CT1_FILE IN.ctb")]
        },
        styles=[{"name": "K8CT1.ctb", "installed": True}],
    )
    result = run(
        plot_style_gaps(
            backend,
            [{"dwg": str(dwg), "layout": "Layout1", "setup": ""}],
            allow_missing_styles=True,
        )
    )
    assert result["blocked"] is False
    assert result["overridden"] is True
    assert result["gap_count"] == 1          # the gap is still named, just not fatal


def test_the_override_is_not_claimed_when_there_was_nothing_to_override(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    backend = FakeBackend(
        setups_by_drawing={str(dwg).lower(): [page_setup("Layout1")]},
        styles=[{"name": "K8CT1.ctb", "installed": True}],
    )
    result = run(
        plot_style_gaps(
            backend,
            [{"dwg": str(dwg), "layout": "Layout1", "setup": ""}],
            allow_missing_styles=True,
        )
    )
    assert result["blocked"] is False
    assert result["overridden"] is False


# ---------------------------------------------------------------------------
# publish_set
# ---------------------------------------------------------------------------


def test_publish_set_forces_collate_and_a_foreground_plot(tmp_path):
    pdf = tmp_path / "set.pdf"
    backend = FakeBackend(run_lisp=lambda _e: touch(pdf, b"%PDF-1.4\n"))
    run(publish_set(backend, dsd_path=str(tmp_path / "set.dsd"), pdf_path=str(pdf)))
    assert ("PUBLISHCOLLATE", 1) in backend.setvars
    assert ("BACKGROUNDPLOT", 0) in backend.setvars
    # FILEDIA=0 keeps -PUBLISH from raising its "Select List of Sheets" picker.
    assert ("FILEDIA", 0) in backend.setvars


def test_publish_set_puts_the_seats_own_setvars_back(tmp_path):
    """A publish job must not leave the seat configured for it."""
    pdf = tmp_path / "set.pdf"
    own = {"PUBLISHCOLLATE": 0, "BACKGROUNDPLOT": 2, "FILEDIA": 1}

    async def get(name):
        return own[name]

    backend = FakeBackend(run_lisp=lambda _e: touch(pdf, b"%PDF-1.4\n"))
    backend.system_get_variable = get
    result = run(publish_set(backend, dsd_path=str(tmp_path / "set.dsd"), pdf_path=str(pdf)))
    assert backend.setvars == [
        ("PUBLISHCOLLATE", 1),
        ("BACKGROUNDPLOT", 0),
        ("FILEDIA", 0),
        ("PUBLISHCOLLATE", 0),
        ("BACKGROUNDPLOT", 2),
        ("FILEDIA", 1),
    ]
    assert result["restored"] == {"PUBLISHCOLLATE": 0, "BACKGROUNDPLOT": 2, "FILEDIA": 1}


def test_setvars_go_back_even_when_the_publish_call_is_rejected(tmp_path):
    backend = FakeBackend()
    backend.run_lisp = lambda _e: (_ for _ in ()).throw(RuntimeError("rejected"))
    result = run(
        publish_set(
            backend, dsd_path=str(tmp_path / "set.dsd"),
            pdf_path=str(tmp_path / "set.pdf"), settle_s=0.05,
        )
    )
    assert result["ok"] is False
    assert backend.setvars[-3:] == [
        ("PUBLISHCOLLATE", 1), ("BACKGROUNDPLOT", 1), ("FILEDIA", 1),
    ]


def test_a_refused_restore_is_reported_not_hidden(tmp_path):
    pdf = tmp_path / "set.pdf"
    backend = FakeBackend(run_lisp=lambda _e: touch(pdf, b"%PDF-1.4\n"))
    calls = {"n": 0}

    async def setvar(name, value):
        calls["n"] += 1
        if calls["n"] > 3:  # the three job sets go through, the restores do not
            raise RuntimeError("seat is busy")
        backend.setvars.append((name, value))
        return {"ok": True}

    backend.system_set_variable = setvar
    result = run(publish_set(backend, dsd_path=str(tmp_path / "set.dsd"), pdf_path=str(pdf)))
    assert result["ok"] is True
    assert result["restored"]["PUBLISHCOLLATE"] == {"error": "seat is busy"}
    assert result["restored"]["BACKGROUNDPLOT"] == {"error": "seat is busy"}
    assert result["restored"]["FILEDIA"] == {"error": "seat is busy"}


def test_publish_set_hands_the_list_to_publish_through_lisp(tmp_path):
    pdf = tmp_path / "set.pdf"
    dsd = tmp_path / "my set" / "set.dsd"
    backend = FakeBackend(run_lisp=lambda _e: touch(pdf, b"%PDF-1.4\n"))
    result = run(publish_set(backend, dsd_path=str(dsd), pdf_path=str(pdf)))
    assert result["expression"] == f'(command "_.-PUBLISH" "{dsd.as_posix()}")'


def test_publish_set_judges_success_by_the_pdf_on_disk(tmp_path):
    pdf = tmp_path / "set.pdf"
    backend = FakeBackend(run_lisp=lambda _e: touch(pdf, b"%PDF-1.4\n"))
    result = run(publish_set(backend, dsd_path=str(tmp_path / "s.dsd"), pdf_path=str(pdf)))
    assert result["ok"] is True
    assert result["state"] == "written"
    assert result["pdf"] == str(pdf)
    assert result["bytes"] == len(b"%PDF-1.4\n")
    assert result["error"] is None
    assert result["com_error"] is None


def test_a_seat_that_timed_out_but_wrote_the_pdf_still_reads_as_written(tmp_path):
    pdf = tmp_path / "set.pdf"

    def flaky(_expression):
        touch(pdf, b"%PDF-1.4\n")  # the plot went out before the call was rejected
        raise RuntimeError("Call was rejected by callee")

    backend = FakeBackend(run_lisp=flaky)
    result = run(publish_set(backend, dsd_path=str(tmp_path / "s.dsd"), pdf_path=str(pdf)))
    assert result["ok"] is True
    assert result["com_error"] == "Call was rejected by callee"


def test_a_pdf_that_lands_after_the_call_gave_up_is_waited_for(tmp_path):
    """The seat plots on after COM gives up: the file is waited for, not failed.

    Measured live on the 17-sheet set -- the plot outran the seat's one-minute
    COM budget and wrote its PDF half a minute later.
    """
    pdf = tmp_path / "set.pdf"

    def timed_out(_expression):
        threading.Timer(0.05, touch, (pdf, b"%PDF-1.4\n")).start()
        raise TimeoutError("AutoCAD did not respond within 60s")

    backend = FakeBackend(run_lisp=timed_out)
    result = run(
        publish_set(
            backend, dsd_path=str(tmp_path / "s.dsd"), pdf_path=str(pdf), settle_s=2.0
        )
    )
    assert result["state"] == "written"
    assert result["ok"] is True
    assert result["error"] is None
    assert result["com_error"] == "AutoCAD did not respond within 60s"


def test_a_run_that_wrote_no_pdf_is_a_failure(tmp_path):
    pdf = tmp_path / "set.pdf"
    backend = FakeBackend()
    result = run(
        publish_set(
            backend, dsd_path=str(tmp_path / "s.dsd"), pdf_path=str(pdf), settle_s=0.05
        )
    )
    assert result["ok"] is False
    assert result["state"] == "missing"
    assert "no PDF" in result["error"]


def test_a_pdf_that_did_not_change_is_not_reported_as_written(tmp_path):
    pdf = touch(tmp_path / "set.pdf", b"old")
    backend = FakeBackend()
    result = run(
        publish_set(
            backend, dsd_path=str(tmp_path / "s.dsd"), pdf_path=str(pdf), settle_s=0.05
        )
    )
    assert result["ok"] is False
    assert result["state"] == "unchanged"
    assert "did not change" in result["error"]


def test_a_refused_setvar_is_reported_without_failing_the_plot(tmp_path):
    pdf = tmp_path / "set.pdf"
    backend = FakeBackend(run_lisp=lambda _e: touch(pdf, b"%PDF-1.4\n"))

    async def refused(name, value):
        raise RuntimeError(f"{name} is not settable")

    backend.system_set_variable = refused
    result = run(publish_set(backend, dsd_path=str(tmp_path / "s.dsd"), pdf_path=str(pdf)))
    assert result["ok"] is True
    assert result["sysvars"]["PUBLISHCOLLATE"] == {
        "ok": False,
        "error": "PUBLISHCOLLATE is not settable",
    }


def test_publish_set_reports_the_commands_own_answer(tmp_path):
    pdf = tmp_path / "set.pdf"

    def plotted(_expression):
        touch(pdf)
        return {"ok": True, "log": "plotted"}

    backend = FakeBackend(run_lisp=plotted)
    result = run(publish_set(backend, dsd_path=str(tmp_path / "s.dsd"), pdf_path=str(pdf)))
    assert result["publish"] == {"ok": True, "log": "plotted"}


# ---------------------------------------------------------------------------
# sheet_tail / sheet_code / order_rows
# ---------------------------------------------------------------------------


def test_the_sheet_number_is_the_tail_of_a_layout_name():
    assert sheet_tail("K8CT1-SD-EP-24.006.01") == "01"
    assert sheet_tail("DETAIL 02-19.02") == "02"
    assert sheet_tail("Layout2") == ""


def test_the_sheet_code_is_the_layout_name_without_the_number():
    assert sheet_code("K8CT1-SD-EP-24.006.01") == "K8CT1-SD-EP-24.006"
    assert sheet_code("DETAIL 02-19.02") == "DETAIL 02-19"
    assert sheet_code("Layout2") == "Layout2"


def _row(layout: str, dwg: str = "A.dwg") -> dict:
    return {"dwg": dwg, "layout": layout}


def test_order_rows_runs_the_sheet_numbers_then_sorts_the_codes():
    rows = [
        _row("K8CT1-SD-EP-44.009.01", "D.dwg"),
        _row("K8CT1-SD-EP-24.006.02", "B.dwg"),
        _row("K8CT1-SD-EP-24.006.01"),
        _row("K8CT1-SD-EP-44.009.02", "C.dwg"),
    ]
    assert [row["layout"] for row in order_rows(rows)] == [
        "K8CT1-SD-EP-24.006.01",
        "K8CT1-SD-EP-44.009.01",
        "K8CT1-SD-EP-24.006.02",
        "K8CT1-SD-EP-44.009.02",
    ]


def test_a_pinned_cover_opens_the_set_and_a_cover_closes_its_own_run():
    rows = [
        _row("K8CT1-SD-EP-02-002.05", "LIST.dwg"),
        _row("K8CT1-SD-EP-24.006.01"),
        _row("K8CT1-SD-EP-24.007.01", "E.dwg"),
        _row("K8CT1-SD-EP-24.006.02", "B.dwg"),
        _row("K8CT1-SD-EP-24.007.02", "T.dwg"),
    ]
    pin = [
        {"layout": "K8CT1-SD-EP-02-002.05", "where": "first"},
        {"layout": "K8CT1-SD-EP-24.007.01", "where": "last"},
        {"layout": "K8CT1-SD-EP-24.007.02", "where": "last"},
    ]
    assert [row["layout"] for row in order_rows(rows, pin=pin)] == [
        "K8CT1-SD-EP-02-002.05",
        "K8CT1-SD-EP-24.006.01",
        "K8CT1-SD-EP-24.007.01",
        "K8CT1-SD-EP-24.006.02",
        "K8CT1-SD-EP-24.007.02",
    ]


def test_a_pin_may_name_the_run_a_layout_without_a_number_closes():
    rows = [
        _row("K8CT1-SD-EP-24.006.01"),
        _row("Layout1", "DETAIL.dwg"),
        _row("K8CT1-SD-EP-24.006.02", "B.dwg"),
    ]
    pin = [{"layout": "Layout1", "where": "last", "run": "01"}]
    assert [row["layout"] for row in order_rows(rows, pin=pin)] == [
        "K8CT1-SD-EP-24.006.01",
        "Layout1",
        "K8CT1-SD-EP-24.006.02",
    ]


def test_a_pin_that_names_no_row_or_no_place_is_ignored():
    rows = [_row("K8CT1-SD-EP-24.006.01")]
    assert order_rows(rows, pin=[{"layout": "Gone", "where": "first"}]) == rows
    assert order_rows(rows, pin=[{"layout": "K8CT1-SD-EP-24.006.01", "where": "middle"}]) == rows
    assert order_rows(rows, pin=["K8CT1-SD-EP-24.006.01"]) == rows


def test_pin_where_is_the_two_places_a_sheet_may_be_put():
    assert PIN_WHERE == ("first", "last")


# ---------------------------------------------------------------------------
# style_expression / apply_plot_style / restore_plot_style
# ---------------------------------------------------------------------------


def test_the_style_expression_writes_the_layouts_page_setup_style():
    assert style_expression("L1", "MY PROJECT.ctb") == (
        "(vl-load-com)"
        "(vla-put-StyleSheet "
        "(vla-item (vla-get-Layouts (vla-get-ActiveDocument (vlax-get-acad-object))) "
        '"L1") "MY PROJECT.ctb")'
    )


def test_apply_plot_style_puts_the_style_on_every_layout_of_every_drawing(tmp_path):
    a = touch(tmp_path / "A.dwg")
    b = touch(tmp_path / "B.dwg")
    backend = FakeBackend(
        setups_by_drawing={
            str(a).lower(): [page_setup("L1")],
            str(b).lower(): [page_setup("L1", plot_style="K8CT1_FILE IN.ctb")],
        }
    )
    change = run(
        apply_plot_style(
            backend,
            [{"dwg": str(a), "layout": "L1"}, {"dwg": str(b), "layout": "L1"}],
            PROJECT_STYLE,
        )
    )
    assert change["style"] == PROJECT_STYLE
    assert change["count"] == 2
    assert change["failed"] == []
    assert [call[1][0] for call in backend.called("system_run_lisp")] == [
        style_expression("L1", PROJECT_STYLE),
        style_expression("L1", PROJECT_STYLE),
    ]
    assert sorted(backend.opened) == sorted([str(a), str(b)])


def test_apply_plot_style_keeps_what_the_layouts_carried_before(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    original = [page_setup("L1", plot_style="K8CT1.ctb")]
    backend = FakeBackend(setups_by_drawing={str(dwg).lower(): original})
    change = run(apply_plot_style(backend, [{"dwg": str(dwg), "layout": "L1"}], PROJECT_STYLE))
    assert change["before"] == {str(dwg).lower(): original}


def test_a_style_the_seat_refuses_is_reported_not_fatal(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    backend = FakeBackend(setups_by_drawing={str(dwg).lower(): [page_setup("L1")]})

    def busy(_expression):
        raise RuntimeError("AutoCAD is busy")

    backend.run_lisp = busy
    change = run(apply_plot_style(backend, [{"dwg": str(dwg), "layout": "L1"}], PROJECT_STYLE))
    assert change["applied"] == []
    assert change["failed"] == [{"dwg": str(dwg), "layout": "L1", "error": "AutoCAD is busy"}]


def test_a_drawing_that_will_not_open_is_reported_not_fatal(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    backend = FakeBackend()

    async def locked(_path, **_kwargs):
        raise RuntimeError("drawing is locked")

    backend.drawing_open = locked
    change = run(apply_plot_style(backend, [{"dwg": str(dwg), "layout": "L1"}], PROJECT_STYLE))
    assert change["count"] == 0
    assert change["before"] == {}
    assert change["failed"] == [{"dwg": str(dwg), "layout": "L1", "error": "drawing is locked"}]


def test_restore_undoes_until_the_layouts_are_back(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    key = str(dwg).lower()
    original = [page_setup("L1", plot_style="K8CT1.ctb")]
    backend = FakeBackend(setups_by_drawing={key: [page_setup("L1", plot_style=PROJECT_STYLE)]})
    backend.undo = lambda: backend.setups_by_drawing.__setitem__(key, original) or {"ok": True}
    change = {"applied": [{"dwg": str(dwg), "layout": "L1"}], "before": {key: original}}
    assert run(restore_plot_style(backend, change)) == {
        "restored": [str(dwg)],
        "pending": [],
        "undos": 1,
    }


def test_restore_leaves_a_drawing_that_already_reads_back_alone(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    key = str(dwg).lower()
    already = [page_setup("L1", plot_style="K8CT1.ctb")]
    # The seat already carries what ``apply_plot_style`` read before the change --
    # a layout that would not take the style, so no undo record of ours exists.
    # Undoing here would eat an edit that is not ours to touch.
    backend = FakeBackend(setups_by_drawing={key: already})
    change = {"applied": [{"dwg": str(dwg), "layout": "L1"}], "before": {key: already}}
    assert run(restore_plot_style(backend, change)) == {
        "restored": [str(dwg)],
        "pending": [],
        "undos": 0,
    }
    assert backend.undos == []


def test_restore_keeps_undoing_while_the_layouts_still_differ(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    key = str(dwg).lower()
    original = [page_setup("L1", plot_style="K8CT1.ctb")]
    backend = FakeBackend(setups_by_drawing={key: [page_setup("L1", plot_style=PROJECT_STYLE)]})

    def one_at_a_time():
        if len(backend.undos) >= 2:
            backend.setups_by_drawing[key] = original
        return {"ok": True}

    backend.undo = one_at_a_time
    change = {"applied": [{"dwg": str(dwg), "layout": "L1"}], "before": {key: original}}
    result = run(restore_plot_style(backend, change))
    assert result["restored"] == [str(dwg)]
    assert result["undos"] == 2


def test_a_restore_that_never_comes_back_is_not_undone_further(tmp_path):
    dwg = touch(tmp_path / "A.dwg")
    key = str(dwg).lower()
    original = [page_setup("L1", plot_style="K8CT1.ctb")]
    backend = FakeBackend(setups_by_drawing={key: [page_setup("L1", plot_style=PROJECT_STYLE)]})
    change = {"applied": [{"dwg": str(dwg), "layout": "L1"}], "before": {key: original}}
    result = run(restore_plot_style(backend, change, max_steps=2))
    assert result["restored"] == []
    assert result["undos"] == 2
    assert result["pending"] == [{"dwg": str(dwg), "error": "layouts still differ after undo"}]


def test_restore_of_nothing_asks_for_no_undo():
    backend = FakeBackend()
    assert run(restore_plot_style(backend, {"applied": [], "before": {}})) == {
        "restored": [],
        "pending": [],
        "undos": 0,
    }
    assert backend.undos == []
