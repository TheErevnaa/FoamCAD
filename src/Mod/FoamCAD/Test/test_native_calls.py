# SPDX-License-Identifier: LGPL-2.1-or-later
"""Gui/native_calls.py: serialised, attributable view lifecycle calls (BUG-1536/1662/1750), pure logic (no Qt)."""
import os
import sys
import types
import unittest

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from Gui import native_calls  # noqa: E402
from Gui.native_calls import LifecycleGuard  # noqa: E402


class FakeView:
    def __init__(self):
        self.fits = 0

    def fitAll(self):
        self.fits += 1


class FakeHost:
    def __init__(self):
        self.docs = {}
        self.queue = []

    def has_document(self, name):
        return name in self.docs

    def active_view(self, name):
        return self.docs.get(name)

    def later(self, fn):
        self.queue.append(fn)

    def drain(self):
        while self.queue:
            self.queue.pop(0)()


class FitAllTest(unittest.TestCase):
    def setUp(self):
        self.guard = LifecycleGuard()
        self.host = FakeHost()

    def test_runs_on_an_open_document(self):
        view = self.host.docs["A"] = FakeView()
        self.assertTrue(native_calls.fit_all("A", self.host, self.guard))
        self.assertEqual(view.fits, 1)

    def test_closed_document_is_skipped_not_called(self):
        # BUG-1536: the access violation was fitAll on the view of a closed document
        view = FakeView()
        self.assertFalse(native_calls.fit_all("A", self.host, self.guard))
        self.assertEqual(view.fits, 0)
        self.assertEqual(self.guard.skipped, 1)

    def test_document_without_a_view_is_skipped(self):
        self.host.docs["A"] = None
        self.assertFalse(native_calls.fit_all("A", self.host, self.guard))
        self.assertEqual(self.guard.skipped, 1)

    def test_fit_inside_a_lifecycle_call_is_deferred_then_runs(self):
        view = self.host.docs["A"] = FakeView()
        with self.guard.call("new_document", "B"):
            self.assertFalse(native_calls.fit_all("A", self.host, self.guard))
            self.assertEqual(view.fits, 0)
        self.assertEqual(self.guard.deferred, 1)
        self.host.drain()
        self.assertEqual(view.fits, 1)

    def test_deferral_is_bounded(self):
        self.host.docs["A"] = FakeView()
        with self.guard.call("close_document", "A"):
            native_calls.fit_all("A", self.host, self.guard)
            for _ in range(native_calls.MAX_DEFERRALS + 5):
                self.host.drain()
        self.assertEqual(self.guard.deferred, native_calls.MAX_DEFERRALS)
        self.assertEqual(self.guard.skipped, 1)
        self.assertEqual(self.host.queue, [])

    def test_fit_waits_for_a_running_view_animation(self):
        """Lane R: the first-solid framing turned animations off to fit, which stopped a view preset the script had
        just started (viewIsometric right after the box) and left the camera on top."""
        view = self.host.docs["A"] = FakeView()
        view.animating = 2
        view.isAnimating = lambda: view.animating > 0
        waits = []
        self.host.after = lambda ms, fn: (waits.append(ms), setattr(view, "animating", view.animating - 1),
                                          self.host.queue.append(fn))
        self.assertFalse(native_calls.fit_all("A", self.host, self.guard))
        self.assertEqual(view.fits, 0)
        self.host.drain()
        self.assertEqual(view.fits, 1)
        self.assertEqual(waits, [native_calls.ANIMATION_POLL_MS] * 2)

    def test_document_closed_while_deferred_is_skipped(self):
        view = self.host.docs["A"] = FakeView()
        with self.guard.call("new_document", "B"):
            native_calls.fit_all("A", self.host, self.guard)
        del self.host.docs["A"]
        self.host.drain()
        self.assertEqual(view.fits, 0)


class GuardTest(unittest.TestCase):
    def test_reentrant_call_is_counted_and_attributed(self):
        guard = LifecycleGuard()
        with guard.call("new_document", "A"):
            with guard.call("close_document", "B"):
                self.assertEqual(guard.stats()["in_flight"], ["new_document", "close_document"])
        self.assertEqual(guard.reentrant, 1)
        inner = [r for r in guard.recent() if r["op"] == "close_document" and r["phase"] == "begin"][0]
        self.assertEqual(inner["outer"], "new_document")
        self.assertFalse(guard.busy)

    def test_error_is_recorded_and_stack_unwound(self):
        guard = LifecycleGuard()
        with self.assertRaises(RuntimeError):
            with guard.call("new_document", "A"):
                raise RuntimeError("boom")
        self.assertFalse(guard.busy)
        self.assertEqual(guard.recent()[-1]["phase"], "error")

    def test_ring_is_bounded(self):
        guard = LifecycleGuard()
        for index in range(native_calls.RING * 2):
            with guard.call("x", str(index)):
                pass
        self.assertEqual(len(guard.ring), native_calls.RING)


class NewCloseTest(unittest.TestCase):
    def test_new_and_close_go_through_the_guard(self):
        calls = []
        fake = types.SimpleNamespace(newDocument=lambda n: calls.append(("new", n)) or "doc",
                                     closeDocument=lambda n: calls.append(("close", n)),
                                     listDocuments=lambda: {"A": "doc"})
        saved = sys.modules.get("FoamApp")
        sys.modules["FoamApp"] = fake
        try:
            guard = LifecycleGuard()
            self.assertEqual(native_calls.new_document("A", guard), "doc")
            native_calls.close_document("A", guard)
        finally:
            if saved is None:
                del sys.modules["FoamApp"]
            else:
                sys.modules["FoamApp"] = saved
        self.assertEqual(calls, [("new", "A"), ("close", "A")])
        self.assertEqual([r["phase"] for r in guard.ring], ["begin", "end", "begin", "end"])


if __name__ == "__main__":
    unittest.main()
