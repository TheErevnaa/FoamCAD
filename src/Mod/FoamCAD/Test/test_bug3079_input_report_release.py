# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3079 (W7-X34): the input Sequence is freed on the owner thread, also when its report fails.

The p24_w1i_camera dump (W1/I2/crash-dumps) is a Sequence freed on the MCP client thread: PySide's auto-disconnect
of its timer ran there (Qt6Core QMetaObject::Connection::~Connection access violation, then terminate -> abort,
0xC0000409). P24-W1B2-001 frees it on the owner thread. A failed report (window_not_active, press_lifted) raised
the Sequence's stored error with a traceback whose frames held the Sequence, and the caller frees that error off the
owner thread; `session._owner_report` raises it with no traceback.
"""
import gc
import os
import sys
import unittest
import weakref

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.agent import session  # noqa: E402


class _Sequence:
    def __init__(self, failure=None):
        self.failure = failure

    def report(self):
        if self.failure is not None:
            raise self.failure
        return {"completed": True}


class OwnerReport(unittest.TestCase):
    def test_a_report_passes_through(self):
        self.assertEqual(session._owner_report([_Sequence()]), {"completed": True})

    def test_a_failed_report_keeps_no_frame_holding_the_sequence(self):
        gc.disable()  # only reference counting frees it: what a thread drops is freed on that thread
        try:
            held = [_Sequence(RuntimeError("window_not_active"))]
            ref = weakref.ref(held[0])
            with self.assertRaises(RuntimeError) as caught:
                session._owner_report(held)
            held.clear()  # what the owner thread does (P24-W1B2-001)
            self.assertIsNone(ref(), "the error still holds the Sequence: it would be freed off the owner thread")
            self.assertEqual(str(caught.exception), "window_not_active")
        finally:
            gc.enable()

    def test_the_input_path_reports_through_it(self):
        import inspect

        source = inspect.getsource(session.SessionService.input)
        self.assertIn("_owner_report(held)", source)
        self.assertIn("self._on_owner(held.clear)", source)


if __name__ == "__main__":
    unittest.main()
