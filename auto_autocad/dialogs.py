"""The modal dialogs that stall an unattended job, and how to clear them.

Measured on a real set: ``-PUBLISH`` stops dead on AutoCAD's *Sheet Set
Manager - DST File Not Found* box, and the COM call that is waiting behind it
returns only a timeout -- from the caller's side the job simply stopped, with
nothing in the plot log to say why. The seat cannot be driven past that box over
COM, so it has to be clicked.

Two things keep this narrow enough to be safe:

* only windows owned by ``acad.exe`` are considered, so another application's
  dialog is never touched;
* ``KNOWN_DIALOGS`` maps a dialog *title* to the one button to press, and a
  window that is not on that list is reported under ``unknown`` and left alone.
  Pressing whatever button happens to be first would silently answer a question
  nobody read.

A third list, ``BUSY_DIALOGS``, names the boxes a job raises *for itself* -- the
plot/publish progress box measured during ``-PUBLISH``. They are recognised so
that they are not mistaken for a question waiting on a person, and they are
never pressed either: their buttons cancel the job they belong to. They come
back under ``running``.

``BM_CLICK`` does not reach these buttons -- they are owner-drawn and ignore it,
measured as a click that changed nothing -- so the button is pressed with a
``WM_LBUTTONDOWN``/``WM_LBUTTONUP`` pair sent to the button's own window.
"""

from __future__ import annotations

import logging
import subprocess
import sys

log = logging.getLogger("auto_autocad.dialogs")

__all__ = [
    "BUSY_DIALOGS",
    "KNOWN_DIALOGS",
    "SUPPORTED",
    "acad_pids",
    "dismiss_known",
    "list_dialogs",
]

#: Dialog title -> the button to press. Anything else is reported, not answered.
KNOWN_DIALOGS: dict[str, str] = {
    "Sheet Set Manager - DST File Not Found": "Remove DST file associativity",
    # AutoCAD's post-publish report box. The job is already finished; the box only
    # holds the seat until somebody closes it, which is what stalled the next call.
    "Plot and Publish Details": "Close",
}

#: Boxes a running job raises for itself; recognised, never pressed. Every title
#: here was seen on this project's seat, not guessed at.
BUSY_DIALOGS: tuple[str, ...] = (
    "Publish Job Progress",  # -PUBLISH while it plots the sheets
)

#: The window class of a Win32 dialog box.
_DIALOG_CLASS = "#32770"

_WIN32 = sys.platform == "win32"

try:  # pywin32 is only needed to actually look at, or press, a dialog
    import win32gui as _win32gui  # noqa: F401
    import win32process as _win32process  # noqa: F401

    _PYWIN32 = True
except ImportError:
    _PYWIN32 = False

#: False where a dialog cannot be seen or pressed at all (not Windows, no pywin32).
SUPPORTED = _WIN32 and _PYWIN32

#: A job that finds no AutoCAD at all is not a failure of this module.
_UNSUPPORTED = {
    "dismissed": [],
    "unknown": [],
    "running": [],
    "supported": False,
    "reason": "dialog control needs Windows and pywin32",
}


def acad_pids() -> set[int]:
    """The process ids of every running ``acad.exe``, empty when none is open."""
    if not _WIN32:
        return set()
    try:
        completed = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq acad.exe", "/FO", "CSV"],
            capture_output=True,
            text=True,
        )
    except OSError as exc:  # tasklist missing or refused: no pids, not a crash
        log.debug("tasklist failed: %s", exc)
        return set()
    pids: set[int] = set()
    for line in completed.stdout.splitlines()[1:]:
        parts = [part.strip('"') for part in line.split(",")]
        if len(parts) >= 2 and parts[1].isdigit():
            pids.add(int(parts[1]))
    return pids


def list_dialogs() -> list[dict]:
    """Every visible dialog owned by ``acad.exe``, with the buttons it offers.

    Returns ``[]`` where a dialog cannot be seen at all (see ``SUPPORTED``) or
    where no seat is running: the caller sees "nothing blocking", which is true
    of every dialog this can see.
    """
    if not SUPPORTED:
        return []

    pids = acad_pids()
    if not pids:
        return []

    found: list[dict] = []

    def visit(hwnd, _param):
        if _win32gui.GetClassName(hwnd) != _DIALOG_CLASS or not _win32gui.IsWindowVisible(hwnd):
            return True
        _, pid = _win32process.GetWindowThreadProcessId(hwnd)
        if pid not in pids:
            return True
        buttons: list[dict] = []

        def child(control, _ignored):
            if _win32gui.GetClassName(control).lower() == "button":
                text = _win32gui.GetWindowText(control).strip()
                if text:
                    buttons.append({"hwnd": control, "text": text})
            return True

        _win32gui.EnumChildWindows(hwnd, child, None)
        found.append(
            {
                "hwnd": hwnd,
                "pid": pid,
                "title": _win32gui.GetWindowText(hwnd),
                "buttons": [button["text"] for button in buttons],
                "_handles": buttons,
            }
        )
        return True

    _win32gui.EnumWindows(visit, None)
    return found


def _press(hwnd: int) -> None:
    """Press an owner-drawn button with a real mouse pair; ``BM_CLICK`` is ignored."""
    import win32con

    _win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, 0, 0)
    _win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, 0)


def dismiss_known(dialogs: list[dict] | None = None) -> dict:
    """Press the allowlisted button of every known blocking dialog.

    ``dialogs`` reuses a listing already taken (so one enumeration serves a check
    and a dismissal); ``None`` lists them now. A dialog whose title is not on
    ``KNOWN_DIALOGS`` -- or that offers no button with the expected label -- is
    returned under ``unknown`` instead of being answered. One on ``BUSY_DIALOGS``
    (a box the running job raised for itself) is returned under ``running``: it
    is not a question, and answering it would stop the job.
    """
    if not SUPPORTED:
        return dict(_UNSUPPORTED)
    found = list_dialogs() if dialogs is None else dialogs

    dismissed: list[dict] = []
    unknown: list[dict] = []
    running: list[dict] = []
    for dialog in found:
        title = str(dialog.get("title") or "")
        if title in BUSY_DIALOGS:
            running.append({"title": title, "buttons": dialog.get("buttons", [])})
            continue
        wanted = KNOWN_DIALOGS.get(title)
        handles = dialog.get("_handles") or [
            {"hwnd": button["hwnd"], "text": button["text"]}
            for button in dialog.get("buttons", [])
            if isinstance(button, dict)
        ]
        if not wanted:
            unknown.append({"title": title, "buttons": dialog.get("buttons", [])})
            continue
        pressed = False
        for handle in handles:
            if handle["text"] == wanted:
                _press(handle["hwnd"])
                dismissed.append({"title": title, "button": wanted, "hwnd": handle["hwnd"]})
                pressed = True
                break
        if not pressed:
            unknown.append({"title": title, "buttons": dialog.get("buttons", []),
                            "error": f"no button labelled {wanted!r}"})
    return {"dismissed": dismissed, "unknown": unknown, "running": running, "supported": True}
