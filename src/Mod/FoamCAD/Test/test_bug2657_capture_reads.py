# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2657: an agent capture with ``display="curvature"`` read every view-mesh vertex's curvature on the GUI thread.

Now `SessionService.capture` asks the host's ``view_preparer`` (on the owner thread) to start those reads in a
worker, waits for them on the caller's thread, then captures; the display draws only kept values. Without a
preparer capture is as before; a capture already on the owner thread is refused instead of waiting there.
Plain CPython: a stand-in owner thread and waiter.
"""
from __future__ import annotations

import ast
import queue
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from foamcad.agent.errors import CadApiError, ErrorCode  # noqa: E402
from foamcad.agent.session import SessionService  # noqa: E402

PATH = "C:/x.png" if sys.platform == "win32" else "/x.png"


class _Facade:
    def __init__(self):
        self.document = SimpleNamespace(Name="Doc")
        self.head = "r0"


class _Owner:
    """A stand-in GUI thread: runs dispatched callables one at a time, as `_QtOwnerDispatcher` does."""

    def __init__(self):
        self.jobs = queue.Queue()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self.calls = 0

    def _run(self):
        while True:
            job = self.jobs.get()
            if job is None:
                return
            callback, box, done = job
            try:
                box["value"] = callback()
            except BaseException as exc:  # noqa: BLE001 - re-raised on the caller's thread
                box["error"] = exc
            done.set()

    def dispatch(self, callback):
        self.calls += 1
        if threading.current_thread() is self.thread:
            return callback()
        box, done = {}, threading.Event()
        self.jobs.put((callback, box, done))
        if not done.wait(10):
            raise AssertionError("owner thread did not answer (deadlock)")
        if "error" in box:
            raise box["error"]
        return box["value"]

    def stop(self):
        self.jobs.put(None)


class _Waiter:
    def __init__(self, failure="", owner_thread=None):
        self.failure, self.owner_thread = failure, owner_thread
        self.waited, self.cancelled = [], False

    def wait(self, timeout):
        self.waited.append((threading.get_ident(), timeout))
        return self.failure

    def cancel(self):
        self.cancelled = True


def _service(dispatch):
    service = SessionService(_Facade(), session_id="bug2657", owner_mode="live_gui")
    service.set_owner_dispatcher(dispatch)
    captured = []
    service.view_capturer = lambda args: captured.append((threading.get_ident(), args)) or {"path": args["path"]}
    return service, captured


def _in_thread(fn, limit=10.0):
    """Run *fn* on a fresh caller thread; a hang fails the test instead of the suite."""
    box = {}

    def run():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    caller = threading.Thread(target=run, daemon=True)
    caller.start()
    caller.join(limit)
    if caller.is_alive():
        raise AssertionError("capture did not return (deadlock)")
    return box


class ViewPreparerTests(unittest.TestCase):
    def setUp(self):
        self.owner = _Owner()
        self.addCleanup(self.owner.stop)

    def test_unset_preparer_captures_exactly_as_before(self):
        service, captured = _service(self.owner.dispatch)
        self.assertIsNone(service.view_preparer)
        box = _in_thread(lambda: service.capture({"path": PATH}))
        self.assertEqual(box.get("value"), {"path": PATH})
        self.assertEqual(self.owner.calls, 1, "one owner call: the capture itself")
        self.assertEqual([args for _thread, args in captured], [{"path": PATH}])

    def test_reads_are_awaited_on_the_caller_thread_then_captured_on_the_owner(self):
        service, captured = _service(self.owner.dispatch)
        waiter = _Waiter()
        prepared = []

        def prepare(args):
            prepared.append(threading.get_ident())
            waiter.owner_thread = threading.get_ident()
            return waiter

        service.view_preparer = prepare
        caller = {}
        box = _in_thread(lambda: caller.setdefault("id", threading.get_ident()) and service.capture(
            {"path": PATH, "display": "curvature"}))
        self.assertEqual(box.get("value"), {"path": PATH}, box.get("error"))
        owner = self.owner.thread.ident
        self.assertEqual(prepared, [owner])
        self.assertEqual(waiter.waited, [(caller["id"], service.VIEW_PREPARE_TIMEOUT)])
        self.assertEqual([thread for thread, _args in captured], [owner])
        self.assertFalse(waiter.cancelled)

    def test_the_wait_is_bounded(self):
        self.assertGreater(SessionService.VIEW_PREPARE_TIMEOUT, 0)
        self.assertLessEqual(SessionService.VIEW_PREPARE_TIMEOUT, 3600.0)  # the owner dispatcher's RUN_TIMEOUT

    def test_a_capture_on_the_owner_thread_is_refused_not_left_waiting(self):
        service, captured = _service(lambda callback: callback())  # caller and owner are the same thread
        waiter = _Waiter()

        def prepare(args):
            waiter.owner_thread = threading.get_ident()
            return waiter

        service.view_preparer = prepare
        box = _in_thread(lambda: service.capture({"path": PATH, "display": "curvature"}))
        error = box.get("error")
        self.assertIsInstance(error, CadApiError)
        self.assertIs(error.code, ErrorCode.UNSUPPORTED_OPERATION)
        self.assertIn("GUI thread", error.message)
        self.assertEqual(waiter.waited, [], "never waits on the owner thread")
        self.assertTrue(waiter.cancelled)
        self.assertEqual(captured, [])

    def test_a_failed_or_late_read_is_a_clear_error_and_nothing_is_captured(self):
        service, captured = _service(self.owner.dispatch)
        waiter = _Waiter(failure="no answer after 600 s")
        service.view_preparer = lambda args: waiter
        box = _in_thread(lambda: service.capture({"path": PATH, "display": "curvature"}))
        error = box.get("error")
        self.assertIsInstance(error, CadApiError)
        self.assertIs(error.code, ErrorCode.INTERNAL_FAILURE)
        self.assertIn("no answer after 600 s", error.message)
        self.assertTrue(waiter.cancelled)
        self.assertEqual(captured, [])

    def test_nothing_to_read_captures_at_once(self):
        service, captured = _service(self.owner.dispatch)
        service.view_preparer = lambda args: None
        box = _in_thread(lambda: service.capture({"path": PATH}))
        self.assertEqual(box.get("value"), {"path": PATH})
        self.assertEqual(len(captured), 1)


class _Request:
    def __init__(self):
        self.outcome, self.failure, self.cancelled, self._callbacks = "", "", False, []
        self.done = False

    def add_done_callback(self, callback):
        if self.done:
            callback(self)
        else:
            self._callbacks.append(callback)

    def finish(self, failure=""):
        self.done, self.failure, self.outcome = True, failure, "failed" if failure else "adopted"
        for callback in self._callbacks:
            callback(self)

    def cancel(self):
        self.cancelled = True


class CaptureWaiterTests(unittest.TestCase):
    def setUp(self):
        from Gui.agent_session import CaptureWaiter

        self.make = CaptureWaiter

    def test_wait_returns_once_the_read_lands_and_names_a_failure(self):
        request = _Request()
        waiter = self.make(request)
        self.assertEqual(waiter.owner_thread, threading.get_ident())
        threading.Timer(0.05, request.finish).start()
        self.assertEqual(waiter.wait(5.0), "")
        failed = _Request()
        failed.finish("worker crashed")
        self.assertEqual(self.make(failed).wait(5.0), "worker crashed")

    def test_wait_gives_up_after_its_timeout(self):
        waiter = self.make(_Request())
        self.assertIn("0", waiter.wait(0.05))
        waiter.cancel()
        self.assertTrue(waiter._request.cancelled)


def _calls_in(path, names):
    tree = ast.parse((MODULE / path).read_text(encoding="utf-8"))
    found = {}
    for node in names:
        target = next(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name == node)
        found[node] = {getattr(c.func, "attr", None) or getattr(c.func, "id", None)
                       for c in ast.walk(target) if isinstance(c, ast.Call)}
    return found


class NoGuiThreadReadTests(unittest.TestCase):
    READS = {"vertex_principal", "vertex_values", "edge_teeth", "combs", "teeth"}

    def test_the_display_and_the_capture_never_read_curvature(self):
        found = _calls_in("Gui/curvature_map.py", ["CurvatureDisplay"])
        found.update(_calls_in("Gui/agent_session.py", ["capture_view"]))
        for name, calls in found.items():
            with self.subTest(name=name):
                self.assertEqual(calls & self.READS, set())

    def test_the_gui_host_injects_the_preparer(self):
        source = (MODULE / "Gui" / "agent_session.py").read_text(encoding="utf-8")
        self.assertIn("self.service.view_preparer = ", source)
        layered = (MODULE / "foamcad" / "agent" / "session.py").read_text(encoding="utf-8")
        self.assertNotIn("from Gui", layered)
        self.assertNotIn("import Gui", layered)


if __name__ == "__main__":
    unittest.main()
