"""Dialog control: the allowlist, the button press, and the enumeration."""

from __future__ import annotations

import sys
import types

import pytest

from auto_autocad import dialogs
from auto_autocad.dialogs import KNOWN_DIALOGS, acad_pids, dismiss_known, list_dialogs

DST_TITLE = "Sheet Set Manager - DST File Not Found"
DST_BUTTON = "Remove DST file associativity"
PUBLISH_TITLE = "Plot and Publish Details"
PUBLISH_BUTTON = "Close"
PROGRESS_TITLE = "Publish Job Progress"
ACAD_PID = 4242


class FakeGui:
    """Just enough of ``win32gui`` for one enumeration."""

    def __init__(self, windows=(), children=()):
        self.classes: dict[int, str] = {}
        self.titles: dict[int, str] = {}
        self.visible: dict[int, bool] = {}
        self.pids: dict[int, int] = {}
        self.kids: dict[int, list[int]] = {}
        self.posted: list[tuple] = []
        for hwnd, cls, title, is_visible, pid in windows:
            self.classes[hwnd] = cls
            self.titles[hwnd] = title
            self.visible[hwnd] = is_visible
            self.pids[hwnd] = pid
        for parent, child, cls, text in children:
            self.classes[child] = cls
            self.titles[child] = text
            self.visible[child] = True
            self.pids[child] = self.pids.get(parent, 0)
            self.kids.setdefault(parent, []).append(child)

    def EnumWindows(self, callback, param):
        for hwnd in self.pids:
            callback(hwnd, param)
        return True

    def EnumChildWindows(self, hwnd, callback, param):
        for child in self.kids.get(hwnd, []):
            callback(child, param)
        return True

    def GetClassName(self, hwnd):
        return self.classes.get(hwnd, "")

    def GetWindowText(self, hwnd):
        return self.titles.get(hwnd, "")

    def IsWindowVisible(self, hwnd):
        return self.visible.get(hwnd, False)

    def PostMessage(self, hwnd, message, wparam, lparam):
        self.posted.append((hwnd, message, wparam, lparam))
        return True


class FakeProcess:
    def __init__(self, pids):
        self.pids = pids

    def GetWindowThreadProcessId(self, hwnd):
        return (0, self.pids.get(hwnd, 0))


@pytest.fixture(autouse=True)
def _dialog_control_on(monkeypatch):
    """The module is only useful on Windows with pywin32; the tests pin it on."""
    monkeypatch.setattr(dialogs, "SUPPORTED", True)


def fake_win32(monkeypatch, gui: FakeGui):
    monkeypatch.setattr(dialogs, "_win32gui", gui, raising=False)
    monkeypatch.setattr(dialogs, "_win32process", FakeProcess(gui.pids), raising=False)
    monkeypatch.setattr(dialogs, "acad_pids", lambda: {ACAD_PID})
    return gui


def dialogs_of(*titles, buttons=()):
    """A taken listing, in the shape ``list_dialogs`` returns."""
    return [
        {
            "hwnd": 1000 + index,
            "pid": ACAD_PID,
            "title": title,
            "buttons": [button["text"] for button in buttons],
            "_handles": [dict(button) for button in buttons],
        }
        for index, title in enumerate(titles)
    ]


# ---------------------------------------------------------------------------
# the allowlist
# ---------------------------------------------------------------------------


def test_the_dst_dialog_is_the_one_known_dialog():
    assert KNOWN_DIALOGS[DST_TITLE] == DST_BUTTON


def test_the_post_publish_report_is_closed_not_cancelled():
    assert KNOWN_DIALOGS[PUBLISH_TITLE] == PUBLISH_BUTTON


def test_the_progress_box_is_the_one_running_dialog():
    assert dialogs.BUSY_DIALOGS == (PROGRESS_TITLE,)


def test_a_known_dialog_is_answered_by_its_allowlisted_button(monkeypatch):
    pressed = []
    monkeypatch.setattr(dialogs, "_press", lambda hwnd: pressed.append(hwnd))
    listing = dialogs_of(DST_TITLE, buttons=[{"hwnd": 77, "text": DST_BUTTON}])

    result = dismiss_known(listing)
    assert result["supported"] is True
    assert result["dismissed"] == [{"title": DST_TITLE, "button": DST_BUTTON, "hwnd": 77}]
    assert result["unknown"] == []
    assert pressed == [77]


def test_an_unknown_dialog_is_reported_and_never_pressed(monkeypatch):
    pressed = []
    monkeypatch.setattr(dialogs, "_press", lambda hwnd: pressed.append(hwnd))
    result = dismiss_known(dialogs_of("Something Else", buttons=[{"hwnd": 1, "text": "OK"}]))
    assert result["dismissed"] == []
    assert result["unknown"] == [{"title": "Something Else", "buttons": ["OK"]}]
    assert pressed == []


def test_a_known_dialog_without_the_expected_button_is_reported(monkeypatch):
    monkeypatch.setattr(dialogs, "_press", lambda hwnd: pytest.fail("pressed a button"))
    result = dismiss_known(dialogs_of(DST_TITLE, buttons=[{"hwnd": 5, "text": "Cancel"}]))
    assert result["dismissed"] == []
    assert result["unknown"][0]["error"] == f"no button labelled {DST_BUTTON!r}"
    assert result["unknown"][0]["buttons"] == ["Cancel"]


def test_a_listing_without_handles_still_finds_the_button(monkeypatch):
    pressed = []
    monkeypatch.setattr(dialogs, "_press", lambda hwnd: pressed.append(hwnd))
    result = dismiss_known(
        [
            {
                "hwnd": 1,
                "title": DST_TITLE,
                "buttons": [{"hwnd": 42, "text": DST_BUTTON}],
            }
        ]
    )
    assert result["dismissed"][0]["hwnd"] == 42
    assert pressed == [42]


def test_nothing_blocking_is_an_empty_answer(monkeypatch):
    result = dismiss_known([])
    assert result == {"dismissed": [], "unknown": [], "running": [], "supported": True}


def test_a_job_progress_box_is_recognised_and_never_pressed(monkeypatch):
    """The plot/publish progress box belongs to the running job; its buttons stop it."""
    monkeypatch.setattr(dialogs, "_press", lambda hwnd: pytest.fail("pressed a button"))
    result = dismiss_known(
        dialogs_of(PROGRESS_TITLE, buttons=[{"hwnd": 9, "text": "Cancel &Job"}])
    )
    assert result["dismissed"] == []
    assert result["unknown"] == []
    assert result["running"] == [{"title": PROGRESS_TITLE, "buttons": ["Cancel &Job"]}]


def test_without_pywin32_a_dialog_cannot_be_pressed(monkeypatch):
    monkeypatch.setattr(dialogs, "SUPPORTED", False)
    monkeypatch.setattr(dialogs, "_press", lambda hwnd: pytest.fail("pressed a button"))
    result = dismiss_known(dialogs_of(DST_TITLE, buttons=[{"hwnd": 77, "text": DST_BUTTON}]))
    assert result["dismissed"] == []
    assert result["supported"] is False


def test_without_pywin32_no_dialog_is_seen(monkeypatch):
    monkeypatch.setattr(dialogs, "SUPPORTED", False)
    assert list_dialogs() == []


# ---------------------------------------------------------------------------
# the press
# ---------------------------------------------------------------------------


def test_the_press_is_a_real_mouse_pair(monkeypatch):
    gui = FakeGui()
    monkeypatch.setattr(dialogs, "_win32gui", gui, raising=False)
    win32con = types.ModuleType("win32con")
    win32con.WM_LBUTTONDOWN = 0x0201
    win32con.WM_LBUTTONUP = 0x0202
    monkeypatch.setitem(sys.modules, "win32con", win32con)

    dialogs._press(77)
    assert gui.posted == [
        (77, win32con.WM_LBUTTONDOWN, 0, 0),
        (77, win32con.WM_LBUTTONUP, 0, 0),
    ]


# ---------------------------------------------------------------------------
# acad_pids
# ---------------------------------------------------------------------------


def test_the_seat_pids_come_from_the_task_list(monkeypatch):
    class Completed:
        stdout = (
            '"Image Name","PID","Session Name","Session#","Mem Usage"\n'
            '"acad.exe","1234","Console","1","500,000 K"\n'
            '"acad.exe","5678","Console","1","600,000 K"\n'
        )

    monkeypatch.setattr(dialogs.subprocess, "run", lambda *a, **k: Completed())
    assert acad_pids() == {1234, 5678}


def test_no_running_seat_is_no_pids(monkeypatch):
    class Completed:
        stdout = 'INFO: No tasks are running which match the specified criteria.\n'

    monkeypatch.setattr(dialogs.subprocess, "run", lambda *a, **k: Completed())
    assert acad_pids() == set()


def test_a_refused_task_list_is_no_pids(monkeypatch):
    def boom(*args, **kwargs):
        raise OSError("tasklist is not on the path")

    monkeypatch.setattr(dialogs.subprocess, "run", boom)
    assert acad_pids() == set()


# ---------------------------------------------------------------------------
# list_dialogs
# ---------------------------------------------------------------------------


def test_only_a_visible_seat_dialog_is_listed(monkeypatch):
    gui = FakeGui(
        windows=[
            (100, "#32770", DST_TITLE, True, ACAD_PID),
            (200, "#32770", "Another app's box", True, 999),
            (300, "Notepad", "notes", True, ACAD_PID),
            (400, "#32770", "Hidden box", False, ACAD_PID),
        ],
        children=[
            (100, 111, "Button", DST_BUTTON),
            (100, 112, "Static", "The sheet set was not found"),
        ],
    )
    fake_win32(monkeypatch, gui)

    found = list_dialogs()
    assert [dialog["hwnd"] for dialog in found] == [100]
    assert found[0]["title"] == DST_TITLE
    assert found[0]["pid"] == ACAD_PID
    assert found[0]["buttons"] == [DST_BUTTON]
    assert found[0]["_handles"] == [{"hwnd": 111, "text": DST_BUTTON}]


def test_a_dialog_with_no_buttons_is_still_reported(monkeypatch):
    fake_win32(monkeypatch, FakeGui(windows=[(100, "#32770", DST_TITLE, True, ACAD_PID)]))
    assert list_dialogs()[0]["buttons"] == []


def test_no_seat_means_no_dialogs(monkeypatch):
    fake_win32(monkeypatch, FakeGui(windows=[(100, "#32770", DST_TITLE, True, ACAD_PID)]))
    monkeypatch.setattr(dialogs, "acad_pids", lambda: set())
    assert list_dialogs() == []


def test_a_listed_dialog_is_pressed_through_the_enumeration(monkeypatch):
    gui = FakeGui(
        windows=[(100, "#32770", DST_TITLE, True, ACAD_PID)],
        children=[(100, 111, "Button", DST_BUTTON)],
    )
    fake_win32(monkeypatch, gui)
    win32con = types.ModuleType("win32con")
    win32con.WM_LBUTTONDOWN = 0x0201
    win32con.WM_LBUTTONUP = 0x0202
    monkeypatch.setitem(sys.modules, "win32con", win32con)

    result = dismiss_known()
    assert [entry["button"] for entry in result["dismissed"]] == [DST_BUTTON]
    assert [posted[0] for posted in gui.posted] == [111, 111]
