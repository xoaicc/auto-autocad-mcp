"""Tests for the one-close-per-process seat drain.

The COM half cannot run here: ``subprocess.run`` is replaced by a fake seat, so
what is tested is the decision -- which drawings a drain closes, which it leaves,
and that a dirty drawing is refused rather than dropped.
"""

from __future__ import annotations

import json

from auto_autocad import seat_drain


def row(name: str, folder: str, *, saved: bool = True) -> dict:
    return {"name": name, "full_name": f"{folder}\\{name}", "saved": saved}


class FakeSeat:
    """A seat that answers ``--probe`` and ``--close-index`` like AutoCAD does."""

    def __init__(self, rows: list[dict]):
        self.rows = list(rows)
        self.probes = 0
        self.closed: list[str] = []

    def __call__(self, cmd, capture_output, text, timeout):  # noqa: ARG002 - signature of subprocess.run
        args = list(cmd[3:])
        if "--probe" in args:
            self.probes += 1
            payload = [{"index": i, **row_} for i, row_ in enumerate(self.rows)]
        else:
            index = int(args[args.index("--close-index") + 1])
            closing = self.rows.pop(index)
            self.closed.append(closing["name"])
            payload = {"ok": True, "closed": closing["name"]}
        return _Done(json.dumps(payload))


class _Done:
    def __init__(self, stdout: str):
        self.returncode = 0
        self.stdout = stdout
        self.stderr = ""


def test_plan_closes_only_drawings_under_the_folder():
    documents = [
        {"index": 0, "name": "a.dwg", "full_name": r"C:\job\a.dwg", "saved": True},
        {"index": 1, "name": "b.dwg", "full_name": r"C:\job\sub\b.dwg", "saved": True},
        {"index": 2, "name": "c.dwg", "full_name": r"P:\other\c.dwg", "saved": True},
    ]
    chosen = seat_drain.plan(documents, under=r"C:\job")
    assert [row["name"] for row in chosen["close"]] == ["a.dwg", "b.dwg"]
    assert [row["name"] for row in chosen["keep"]] == ["c.dwg"]


def test_plan_does_not_match_a_sibling_whose_name_is_a_prefix():
    documents = [
        {"index": 0, "name": "a.dwg", "full_name": r"C:\job2\a.dwg", "saved": True},
    ]
    assert seat_drain.plan(documents, under=r"C:\job")["close"] == []


def test_plan_refuses_a_drawing_with_unsaved_changes():
    documents = [
        {"index": 0, "name": "dirty.dwg", "full_name": r"C:\job\dirty.dwg", "saved": False},
    ]
    chosen = seat_drain.plan(documents, under=r"C:\job")
    assert chosen["close"] == []
    assert [row["name"] for row in chosen["refused"]] == ["dirty.dwg"]


def test_a_drain_closes_each_drawing_from_a_fresh_contact(monkeypatch, tmp_path):
    seat = FakeSeat(
        [row("a.dwg", str(tmp_path)), row("b.dwg", str(tmp_path)), row("keep.dwg", r"P:\other")]
    )
    monkeypatch.setattr(seat_drain.subprocess, "run", seat)

    assert seat_drain.main(["--under", str(tmp_path), "--yes"]) == 0
    assert seat.closed == ["b.dwg", "a.dwg"]  # last index first: indexes stay valid
    assert [r["name"] for r in seat.rows] == ["keep.dwg"]


def test_a_dirty_drawing_stops_the_drain_and_stays_open(monkeypatch, tmp_path):
    seat = FakeSeat([row("dirty.dwg", str(tmp_path), saved=False), row("b.dwg", str(tmp_path))])
    monkeypatch.setattr(seat_drain.subprocess, "run", seat)

    assert seat_drain.main(["--under", str(tmp_path), "--yes"]) == 0
    assert seat.closed == ["b.dwg"]
    assert [r["name"] for r in seat.rows] == ["dirty.dwg"]


def test_discard_closes_a_dirty_drawing_on_purpose(monkeypatch, tmp_path):
    seat = FakeSeat([row("dirty.dwg", str(tmp_path), saved=False)])
    monkeypatch.setattr(seat_drain.subprocess, "run", seat)

    assert seat_drain.main(["--under", str(tmp_path), "--yes", "--discard"]) == 0
    assert seat.closed == ["dirty.dwg"]


def test_without_yes_it_only_prints_the_plan(monkeypatch, tmp_path, capsys):
    seat = FakeSeat([row("a.dwg", str(tmp_path))])
    monkeypatch.setattr(seat_drain.subprocess, "run", seat)

    assert seat_drain.main(["--all"]) == 0
    assert seat.closed == []
    assert "re-run with --yes" in capsys.readouterr().out


def test_an_empty_seat_says_so(monkeypatch, capsys):
    seat = FakeSeat([])
    monkeypatch.setattr(seat_drain.subprocess, "run", seat)

    assert seat_drain.main(["--all", "--yes"]) == 0
    assert "holds no drawings" in capsys.readouterr().out
