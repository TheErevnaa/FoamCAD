# SPDX-License-Identifier: LGPL-2.1-or-later
"""Wait helpers for live-GUI checks (PLAN-019 P3).

Scheduled GUI commands run on pool workers and return a pending Receipt;
these helpers pump the Qt event loop (never block the GUI thread) until
the jobs are done and their GUI-thread finish callbacks have run.
"""

import time


def jobs_idle():
    """True when no job is running or queued."""
    try:
        from Gui import job_host
    except ImportError:
        return True
    return not job_host.host().jobs()


def _pump_until(cond, timeout):
    from PySide6 import QtWidgets
    app = QtWidgets.QApplication.instance()
    end = time.time() + timeout
    while True:
        if app is not None:
            app.processEvents()
        if cond():
            return True
        if time.time() >= end:
            return False
        time.sleep(0.005)


def wait_idle(timeout=300.0):
    """Pump events until no job is running or queued; False on timeout."""
    return _pump_until(jobs_idle, timeout)


class ResolveTimeout(AssertionError):
    """A Receipt did not end within the check's timeout: a timeout is never a pass (BUG-2421)."""


def resolve(value, timeout=300.0):
    """A Receipt's final result once done (`commands.receipt_result`: a cancelled or crashed command gives a FAILED /
    CANCELLED result naming why, never None); other values unchanged. Raises ResolveTimeout when it does not end."""
    if hasattr(value, "add_done_callback") and hasattr(value, "done"):
        if not _pump_until(lambda: bool(value.done), timeout):
            raise ResolveTimeout("%r did not end within %.0f s" % (value, timeout))
        wait_idle(5.0)
        from Gui.commands import receipt_result  # noqa: PLC0415 - the GUI is up whenever a Receipt is
        return receipt_result(value)
    return value


def in_front(window, timeout=30.0):
    """Make *window* the active window before a key that is a shortcut: Qt runs shortcuts, and gives focus-outs, in the
    active window only, and another session on the machine may hold it. False when it stays inactive.
    (`isActiveWindow()` stays True while the application is inactive, so the application is asked.)"""
    from PySide6 import QtWidgets
    app, end = QtWidgets.QApplication.instance(), time.time() + timeout
    while app.activeWindow() is None and time.time() < end:
        window.raise_()
        window.activateWindow()
        _pump_until(lambda: app.activeWindow() is not None, 1.0)
    return app.activeWindow() is not None


def agent_execute(service, request, timeout=300.0):
    """``service.execute_command(request)`` the way an MCP client's request arrives: on a worker thread, while
    the GUI thread pumps events and serves the session's dispatch (BUG-3528: called on the GUI thread itself a
    scheduled request only answers PENDING). Raises ResolveTimeout when it does not answer in time."""
    import threading

    box = []
    worker = threading.Thread(target=lambda: box.append(_call(service.execute_command, request)),
                              daemon=True, name="check-agent-request")
    worker.start()
    if not _pump_until(lambda: not worker.is_alive(), timeout):
        raise ResolveTimeout("agent request %s did not answer within %.0f s" % (request.operation_id, timeout))
    kind, value = box[0]
    if kind == "raise":
        raise value
    return value


def _call(fn, *args):
    try:
        return "return", fn(*args)
    except BaseException as exc:  # noqa: BLE001 - re-raised on the GUI thread
        return "raise", exc


def preview_result(dock, timeout=90.0):
    """The final outcome of `dock._foamcad_preview()`.

    A tool preview is scheduled (PLAN-019 P5): the call returns a RUNNING placeholder ("in background") and the
    real outcome reaches the tool's `_foamcad_preview_done` hook on the GUI thread. Pump until it arrives and return
    it; a preview that ran synchronously is returned unchanged.
    """
    arrived = []
    previous = getattr(dock, "_foamcad_preview_done", None)

    def done(outcome):
        arrived.append(outcome)
        if previous is not None:
            previous(outcome)

    dock._foamcad_preview_done = done
    try:
        result = dock._foamcad_preview()
        pending = (result is not None and str(getattr(getattr(result, "status", None), "value", "")) == "RUNNING"
                   and "in background" in str(getattr(result, "message", "")))
        if pending:
            _pump_until(lambda: bool(arrived), timeout)
            if arrived:
                return arrived[-1]
            try:
                from Gui import preview as lane
                print("   preview_result: no outcome in %.0f s; lane telemetry %r" % (timeout, lane.lane_telemetry()[-3:]))
                from Gui.options_host import _selection_stamp
                from Gui.commands import session
                import FoamApp
                print("   now: head %s, selection %r" % (session(FoamApp.ActiveDocument).head, _selection_stamp()))
            except Exception:  # noqa: BLE001 - diagnostics only
                pass
        return result
    finally:
        dock._foamcad_preview_done = previous
