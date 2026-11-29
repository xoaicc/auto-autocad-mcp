"""The retry wrapper, the seat guard and the seat check."""

from __future__ import annotations

import asyncio
import logging

import pytest

from fakes import FakeBackend
from auto_autocad import dialogs
from auto_autocad.reliability import (
    BUSY_MARKERS,
    call_with_retry,
    is_busy,
    seat_guard,
    seat_health,
)

DST_TITLE = "Sheet Set Manager - DST File Not Found"


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _quiet_dismiss(monkeypatch):
    """No dialog control in unit tests unless a test asks for it."""
    monkeypatch.setattr(dialogs, "dismiss_known", lambda *a, **k: {"dismissed": []})
    monkeypatch.setattr(dialogs, "list_dialogs", lambda: [])


# ---------------------------------------------------------------------------
# is_busy
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("marker", BUSY_MARKERS)
def test_every_measured_busy_marker_is_recognised(marker):
    assert is_busy(RuntimeError(f"AutoCAD {marker} of 'Name' (busy)")) is True


def test_a_plain_error_is_not_busy():
    assert is_busy(ValueError("path refused")) is False


# ---------------------------------------------------------------------------
# call_with_retry
# ---------------------------------------------------------------------------


def test_a_busy_call_is_retried_until_it_succeeds():
    tries: list[int] = []

    async def flaky():
        tries.append(1)
        if len(tries) < 3:
            raise RuntimeError("AutoCAD refused the lookup of 'Count' (busy)")
        return "ok"

    assert run(call_with_retry(flaky, attempts=4, base_delay=0)) == "ok"
    assert len(tries) == 3


def test_a_plain_error_is_raised_on_the_first_try():
    tries: list[int] = []

    async def broken():
        tries.append(1)
        raise ValueError("bad path")

    with pytest.raises(ValueError):
        run(call_with_retry(broken, attempts=4, base_delay=0))
    assert len(tries) == 1


def test_a_busy_call_that_never_clears_is_raised_after_the_last_attempt():
    tries: list[int] = []

    async def stuck():
        tries.append(1)
        raise RuntimeError("Call was rejected by callee")

    with pytest.raises(RuntimeError, match="rejected"):
        run(call_with_retry(stuck, attempts=3, base_delay=0))
    assert len(tries) == 3


@pytest.mark.parametrize(
    "error, attempts",
    [
        pytest.param(ValueError("path refused"), 4, id="not-busy"),
        pytest.param(
            Exception(
                -2147352567,
                "Exception occurred.",
                (0, "AutoCAD", "AutoCAD refused the lookup of 'Count' (busy)", None, 0, -2147467259),
                None,
            ),
            1,
            id="last-attempt",
        ),
    ],
)
def test_an_error_that_is_not_retried_is_logged_whole(caplog, error, attempts):
    """The whole error, ``args`` included.

    The seat says "busy" in more than one wording -- ``refused the lookup`` of
    ``'Name'`` as well as of ``'Count'``, both of them carrying hresults -- and a
    wording that is not in ``BUSY_MARKERS`` yet can only be added from a log that
    kept it. A COM error's ``str`` can hide what its ``args`` carry, so both are
    written.
    """
    async def stuck():
        raise error

    with caplog.at_level(logging.ERROR, logger="auto_autocad.reliability"):
        with pytest.raises(type(error)):
            run(call_with_retry(stuck, attempts=attempts, base_delay=0))

    assert f"(attempt 1/{attempts})" in caplog.text
    for arg in error.args:
        assert str(arg) in caplog.text


def test_before_attempt_runs_before_each_try():
    seen: list[int] = []

    async def ok():
        return "ok"

    run(call_with_retry(ok, attempts=3, base_delay=0, before_attempt=seen.append))
    assert seen == [1]


def test_a_failing_before_attempt_hook_does_not_stop_the_call():
    async def ok():
        return "ok"

    def bad_hook(_attempt):
        raise RuntimeError("no seat to clear")

    assert run(call_with_retry(ok, base_delay=0, before_attempt=bad_hook)) == "ok"


# ---------------------------------------------------------------------------
# seat_guard
# ---------------------------------------------------------------------------


def test_the_guard_lowers_ssmautoopen_and_puts_it_back():
    backend = FakeBackend()

    async def job():
        async with seat_guard(backend):
            assert backend.setvars[-1] == ("SSMAUTOOPEN", 0)

    run(job())
    # FakeBackend reads SSMAUTOOPEN as 1, so it is restored to 1.
    assert backend.setvars == [("SSMAUTOOPEN", 0), ("SSMAUTOOPEN", 1)]


def test_the_guard_keeps_dismissing_while_the_job_runs(monkeypatch):
    """The DST box Publish raises mid-plot sits behind the call already in flight."""
    calls: list[int] = []
    monkeypatch.setattr(
        dialogs, "dismiss_known", lambda *a, **k: calls.append(1) or {"dismissed": []}
    )

    async def job():
        async with seat_guard(FakeBackend(), dismiss_interval=0.01):
            await asyncio.sleep(0.06)

    run(job())
    assert len(calls) > 2  # entry + exit alone would be two


def test_the_watcher_stops_when_the_job_ends(monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(
        dialogs, "dismiss_known", lambda *a, **k: calls.append(1) or {"dismissed": []}
    )

    async def job():
        async with seat_guard(FakeBackend(), dismiss_interval=0.01):
            await asyncio.sleep(0.03)

    run(job())
    settled = len(calls)
    asyncio.run(asyncio.sleep(0.05))  # let any stray task run
    assert len(calls) == settled


def test_the_guard_clears_the_box_publish_raises_as_it_returns(monkeypatch):
    """Publish writes its report box once the plot is done -- after the call has
    returned -- so a guard that stops watching at that moment leaves it standing."""
    standing = {"box": False}
    cleared: list[int] = []

    def dismiss(*_a, **_k):
        if standing["box"]:
            standing["box"] = False
            cleared.append(1)
        return {"dismissed": []}

    monkeypatch.setattr(dialogs, "dismiss_known", dismiss)

    async def job():
        async with seat_guard(FakeBackend(), dismiss_interval=0.05):
            # the publish call returns, and only then does AutoCAD raise the box
            asyncio.get_running_loop().call_later(0.01, standing.__setitem__, "box", True)

    run(job())
    assert cleared, "the post-publish report box was left standing"


def test_a_refused_setvar_does_not_stop_the_job():
    backend = FakeBackend()

    async def refuse(name, value):
        raise RuntimeError("setvar refused")

    backend.system_set_variable = refuse
    ran: list[int] = []

    async def job():
        async with seat_guard(backend):
            ran.append(1)

    run(job())
    assert ran == [1]


def test_the_guard_can_skip_the_autoopen_setvar():
    backend = FakeBackend()

    async def job():
        async with seat_guard(backend, prevent_autoopen=False):
            pass

    run(job())
    assert backend.setvars == []


# ---------------------------------------------------------------------------
# seat_health
# ---------------------------------------------------------------------------


def test_a_clear_seat_is_ready():
    backend = FakeBackend(documents=[{"name": "a.dwg"}])
    out = run(seat_health(backend))
    assert out["ready"] is True
    assert out["document_count"] == 1
    assert out["modal_dialogs"] == []
    assert out["warnings"] == []


def test_a_modal_dialog_makes_the_seat_not_ready(monkeypatch):
    monkeypatch.setattr(
        dialogs,
        "list_dialogs",
        lambda: [{"title": DST_TITLE, "buttons": ["Remove DST file associativity"]}],
    )
    out = run(seat_health(FakeBackend(documents=[{"name": "a.dwg"}])))
    assert out["ready"] is False
    assert out["modal_dialogs"] == [
        {"title": DST_TITLE, "buttons": ["Remove DST file associativity"]}
    ]
    assert out["unknown_dialogs"] == []  # the DST box is on the allowlist


def test_a_blocked_seat_is_answered_without_calling_com(monkeypatch):
    """A box that is up holds COM, so the check must not wait behind it."""
    monkeypatch.setattr(dialogs, "list_dialogs", lambda: [{"title": DST_TITLE, "buttons": []}])
    backend = FakeBackend(documents=[{"name": "a.dwg"}])

    out = run(seat_health(backend))

    assert backend.called("document_list") == []
    assert out["document_count"] is None
    assert any("not read" in warning for warning in out["warnings"])


def test_a_dialog_off_the_allowlist_is_reported_as_unknown(monkeypatch):
    monkeypatch.setattr(
        dialogs, "list_dialogs", lambda: [{"title": "Something Else", "buttons": ["OK"]}]
    )
    out = run(seat_health(FakeBackend(documents=[{"name": "a.dwg"}])))
    assert out["ready"] is False
    assert out["unknown_dialogs"] == ["Something Else"]


def test_a_running_job_box_is_reported_as_a_job_not_as_unknown(monkeypatch):
    """AutoCAD's plot/publish progress box is the seat working, not a question."""
    monkeypatch.setattr(
        dialogs,
        "list_dialogs",
        lambda: [{"title": "Publish Job Progress", "buttons": ["Cancel &Job"]}],
    )
    out = run(seat_health(FakeBackend(documents=[{"name": "a.dwg"}])))

    assert out["ready"] is False
    assert out["running_dialogs"] == ["Publish Job Progress"]
    assert out["unknown_dialogs"] == []
    assert any("a job is running" in warning for warning in out["warnings"])


def test_a_duplicate_document_is_a_warning_not_a_block():
    backend = FakeBackend(documents=[{"name": "a.dwg"}, {"name": "a.dwg"}])
    out = run(seat_health(backend))
    assert out["ready"] is True
    assert out["duplicate_documents"] == ["a.dwg"]
    assert any("more than once" in warning for warning in out["warnings"])


def test_no_open_document_is_a_warning_not_a_block():
    out = run(seat_health(FakeBackend(documents=[])))
    assert out["ready"] is True
    assert any("no drawing is open" in warning for warning in out["warnings"])
