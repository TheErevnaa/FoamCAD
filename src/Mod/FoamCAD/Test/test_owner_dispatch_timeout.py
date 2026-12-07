"""BUG-096/097: a slow agent request is waited for; a never-started one is withdrawn,
naming any open modal dialog as a hint."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui.agent_session import _QtOwnerDispatcher, _run_envelope  # noqa: E402


class _Thread:
    @staticmethod
    def currentThread():
        return "worker"


class _QtCore:
    QThread = _Thread


class _Invoke:
    def __init__(self, delay):
        self.delay, self.envelopes = delay, []

    def emit(self, envelope):  # the GUI thread picks the request up after *delay*
        self.envelopes.append(envelope)
        threading.Timer(self.delay, _run_envelope, (envelope,)).start()


def dispatcher(pickup_delay, start=0.2, run=5.0, modal=""):
    d = object.__new__(_QtOwnerDispatcher)
    d._modal_title = lambda: modal
    d._QtCore, d._owner_thread = _QtCore, "gui"
    d._runner = type("R", (), {})()
    d._runner.invoke = _Invoke(pickup_delay)
    d.START_TIMEOUT, d.RUN_TIMEOUT = start, run
    return d


def _envelope(callback):
    return {"callback": callback, "done": threading.Event(), "lock": threading.Lock()}


class NestedRequestTests(unittest.TestCase):
    """BUG-2166: events pumped mid-operation (navigation) must not run a second request inside it."""

    def test_a_request_delivered_during_another_waits_for_it(self):
        import types
        from unittest import mock

        later, order = [], []
        qtcore = types.SimpleNamespace(QTimer=types.SimpleNamespace(singleShot=lambda ms, fn: later.append(fn)))
        second = _envelope(lambda: order.append("second"))

        def first():
            order.append("first starts")
            _run_envelope(second)          # delivered by the pump while "first" runs
            order.append("first ends")

        with patch_modules({"PySide": types.SimpleNamespace(QtCore=qtcore)}):
            _run_envelope(_envelope(first))
            self.assertEqual(order, ["first starts", "first ends"])
            self.assertFalse(second["done"].is_set())
            later.pop()()                  # the retry timer fires once "first" is over
        self.assertEqual(order, ["first starts", "first ends", "second"])
        self.assertTrue(second["done"].is_set())


class OwnerDispatchTimeoutTests(unittest.TestCase):
    def test_a_started_slow_request_returns_its_result(self):
        def slow():
            time.sleep(0.6)   # runs past START_TIMEOUT
            return "committed"
        self.assertEqual(dispatcher(0.0).call(slow), "committed")

    def test_a_request_never_started_is_withdrawn_and_never_runs(self):
        ran = []
        d = dispatcher(0.5)
        with self.assertRaisesRegex(TimeoutError, "withdrawn and nothing changed"):
            d.call(lambda: ran.append(1))
        time.sleep(0.6)       # the GUI thread gets to it late
        self.assertEqual(ran, [])

    def test_a_request_still_running_says_it_may_commit(self):
        d = dispatcher(0.0, start=0.1, run=0.3)
        with self.assertRaisesRegex(TimeoutError, "may still commit"):
            d.call(lambda: time.sleep(0.8))
        d._runner.invoke.envelopes[0]["done"].wait(2)   # let it finish before the next test

    def test_a_withdrawn_request_names_the_open_dialog(self):
        ran = []
        d = dispatcher(0.5, modal="Document Recovery")
        with self.assertRaisesRegex(TimeoutError, '"Document Recovery" is open.*nothing changed'):
            d.call(lambda: ran.append(1))
        time.sleep(0.6)
        self.assertEqual(ran, [])

    def test_an_open_dialog_does_not_withdraw_a_request_that_is_served(self):
        # A dialog's nested event loop still serves requests (live: Document Recovery stayed
        # open while the rotor sweep ran), so a dialog alone never withdraws one.
        self.assertEqual(dispatcher(0.1, start=1.0, modal="Document Recovery").call(lambda: "served"),
                         "served")

    def test_errors_cross_back_to_the_caller(self):
        def boom():
            raise ValueError("bad")
        with self.assertRaisesRegex(ValueError, "bad"):
            dispatcher(0.0).call(boom)


if __name__ == "__main__":
    unittest.main()
