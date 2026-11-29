"""Making a long job survive a live seat: retry, dialog guard, seat readiness.

Two failures were measured on a real set and both are treated here:

* **Busy.** Opening the seat and calling into it right away comes back as
  ``AutoCAD refused the lookup of 'Name' (busy)`` -- two of seven drawings failed
  that way in one run and passed on a later attempt. ``call_with_retry`` retries
  exactly that signature and nothing else: a genuine error (a bad path, a refused
  setvar) is raised on the first try rather than repeated four times.
* **Blocked.** A modal dialog stops COM until somebody clicks it (see
  ``dialogs``). ``seat_guard`` clears those boxes around a job -- and keeps
  clearing them *while* it runs, because Publish raises the DST box again for
  every drawing that lost its association, and a call already in flight is behind
  it. It also turns ``SSMAUTOOPEN`` off for the job so the Sheet Set Manager does
  not open itself and raise one in the first place. The variable is put back to
  what it was -- this is a session setting, not a change to any drawing.

``seat_health`` is the check to run *before* a job: it reports whether the seat is
there, whether a dialog is holding it, and whether the same drawing is open more
than once, which is what left dialogs and duplicates behind on earlier runs. It
reads the dialog first and drops out before touching COM, since a box that is up
is holding exactly the call it would otherwise make.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

import config

from . import dialogs

log = logging.getLogger("auto_autocad.reliability")

__all__ = [
    "BUSY_MARKERS",
    "call_with_retry",
    "is_busy",
    "seat_guard",
    "seat_health",
]

#: Substrings of the COM errors that mean "the seat was busy", not "the call was
#: wrong". Measured forms: ``AutoCAD refused the lookup of 'Name' (busy)`` and
#: ``Call was rejected by callee``; both carry AutoCAD's ``-0x7ffeffff``.
BUSY_MARKERS: tuple[str, ...] = (
    "refused the lookup",
    "was rejected by callee",
    "-0x7ffeffff",
)

#: Turning this off stops the Sheet Set Manager opening itself -- and with it the
#: *DST File Not Found* box -- while a job runs. Restored afterwards.
_AUTOOPEN = "SSMAUTOOPEN"


def is_busy(exc: BaseException) -> bool:
    """Is `exc` one of the COM errors that a retry can clear?"""
    text = str(exc).lower()
    return any(marker in text for marker in BUSY_MARKERS)


async def call_with_retry(fn, *, attempts: int = 4, base_delay: float = 2.0,
                          before_attempt=None):
    """Await ``fn()`` until it stops failing with a busy error.

    Only busy errors are retried, with a linear backoff (``base_delay`` times the
    attempt number). Anything else -- and a busy error on the last attempt --
    is logged whole and then propagates unchanged, so the caller still sees the
    real failure.
    ``before_attempt`` runs before each try and is meant for
    ``dialogs.dismiss_known``: a dialog left open by the previous call is what
    holds COM while the retry is sent.
    """
    last: BaseException | None = None
    for attempt in range(1, max(1, attempts) + 1):
        if before_attempt is not None:
            try:
                before_attempt(attempt)
            except Exception as exc:  # clearing a dialog is best-effort only
                log.debug("before_attempt failed on attempt %d: %s", attempt, exc)
        try:
            return await fn()
        except Exception as exc:
            last = exc
            if attempt >= attempts or not is_busy(exc):
                # Retrying stops here -- a genuine failure, or the last attempt.
                # The whole error goes to the log, its ``args`` named apart from
                # its text: a live seat reports "busy" in more than one wording
                # (``refused the lookup`` of ``'Name'`` as well as of ``'Count'``)
                # and the hresults a new ``BUSY_MARKERS`` entry would be written
                # from survive only if a log kept them.
                log.error(
                    "call_with_retry stopped retrying (attempt %d/%d): %s | args=%r",
                    attempt, attempts, exc, exc.args,
                )
                raise
            delay = base_delay * attempt
            log.warning(
                "seat busy (attempt %d/%d), retrying in %.1fs: %s",
                attempt, attempts, delay, exc,
            )
            await asyncio.sleep(delay)
    raise last if last is not None else RuntimeError("call_with_retry made no attempt")


def _dismiss(_attempt: int | None = None) -> dict:
    """Clear any allowlisted dialog; the retry hook's shape, callable by hand."""
    return dialogs.dismiss_known()


async def _watch_dialogs(interval: float) -> None:
    """Press allowlisted dialogs for as long as a job runs.

    A box raised *while* the job runs -- Publish re-raising the DST box once per
    drawing that lost its association -- holds the COM call already in flight,
    which no dismissal around the job can reach. The scan runs in a worker thread
    so the event loop, and the in-flight call's own wait, keep going.
    """
    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(dialogs.dismiss_known)
        except Exception as exc:  # a watcher that fails must not kill the job
            log.debug("dialog watch failed: %s", exc)


@contextlib.asynccontextmanager
async def seat_guard(backend, *, prevent_autoopen: bool = True, dismiss_interval: float = 2.0):
    """Hold a job clear of blocking dialogs, restoring the seat setting after.

    ``SSMAUTOOPEN`` is read, set to ``0`` and put back to the value it had -- a
    refused setvar is logged and the job continues, since the dialog guard alone
    still clears whatever appears. A background watcher presses allowlisted boxes
    that appear *during* the job, so the call in flight is not left waiting
    behind one.

    The watcher is left running for one more interval after the job, and a final
    dismissal runs after that: a job's *closing* box -- Publish's "Plot and
    Publish Details" report -- is raised once the plot is written, which is just
    after the call has returned. Stopping the moment the call returned left that
    box standing, and it holds the seat until the next job's opening dismissal.
    """
    restored = None
    if prevent_autoopen:
        try:
            restored = await backend.system_get_variable(_AUTOOPEN)
            await backend.system_set_variable(_AUTOOPEN, 0)
        except Exception as exc:
            log.debug("could not lower %s: %s", _AUTOOPEN, exc)
            restored = None
    _dismiss()
    watcher = asyncio.ensure_future(_watch_dialogs(dismiss_interval))
    try:
        yield
    finally:
        # Let the watcher cover the moment the call returns and the closing box
        # appears, then cancel it and clear whatever is still up.
        await asyncio.sleep(dismiss_interval)
        watcher.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watcher
        _dismiss()
        if restored is not None:
            try:
                await backend.system_set_variable(_AUTOOPEN, restored)
            except Exception as exc:
                log.warning("could not restore %s to %r: %s", _AUTOOPEN, restored, exc)


async def seat_health(backend) -> dict:
    """Is the seat ready for a job? Read-only; safe to call before every run.

    ``ready`` is false only when a modal dialog is holding AutoCAD -- the one
    condition that stops a job outright. Duplicate documents and an absent seat
    are reported as ``warnings`` rather than as not-ready: they change how a job
    should be run, not whether it can.

    The dialog is checked first and *nothing* is asked of COM while one is up:
    a modal box holds every call into the seat, so reading the open drawings
    would sit there until somebody clicked it instead of reporting the block.
    When that happens the drawings are left unread -- ``document_count`` is
    ``None`` rather than a made-up zero -- and the dialog itself is the answer.

    A box the running job raised for itself (see ``dialogs.BUSY_DIALOGS``) is
    named under ``running_dialogs`` rather than under ``unknown_dialogs``: it is
    the seat being busy with a job, not a question nobody has answered.
    """
    modal = dialogs.list_dialogs()
    documents: list[dict] | None = None
    duplicates: list[str] = []
    warnings: list[str] = []

    if modal:
        warnings.append("a modal dialog is holding the seat; its drawings were not read")
    else:
        documents = await backend.document_list()
        names = [str(doc.get("name") or "") for doc in documents]
        duplicates = sorted({name for name in names if name and names.count(name) > 1})
        if duplicates:
            warnings.append(
                f"{len(duplicates)} drawing(s) open more than once: {', '.join(duplicates)}"
            )
        if not names:
            warnings.append("no drawing is open in the seat")

    running = [d["title"] for d in modal if d["title"] in dialogs.BUSY_DIALOGS]
    if running:
        warnings.append(
            "a job is running on the seat (" + ", ".join(running) + "); "
            "its box is not a question to answer"
        )

    return {
        "ok": True,
        "ready": not modal,
        "modal_dialogs": [{"title": d["title"], "buttons": d.get("buttons", [])} for d in modal],
        "unknown_dialogs": [
            d["title"]
            for d in modal
            if d["title"] not in dialogs.KNOWN_DIALOGS and d["title"] not in dialogs.BUSY_DIALOGS
        ],
        "running_dialogs": running,
        "document_count": None if documents is None else len(documents),
        "duplicate_documents": duplicates,
        "com_call_timeout": getattr(config.settings, "com_call_timeout", None),
        "dialog_control": dialogs.SUPPORTED,
        "warnings": warnings,
    }
