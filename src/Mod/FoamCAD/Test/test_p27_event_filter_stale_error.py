# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3911: an exception at ``event.type()`` must not leave the application event filter.

Both crash reports (crash-2026-11-23T21-11-26-78004.txt, crash-2026-11-23T21-32-00-79540.txt)
end in Gui/event_dispatch.eventFilter at ``kind = event.type()`` with SystemError caused by a
pending ``RuntimeError: Unknown file exception happened``. The filter now consumes it and
leaves the event to Qt.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from Gui import event_dispatch  # noqa: E402
from test_bug2662_event_dispatch import _application  # noqa: E402


class _BadEvent:
    def type(self):
        raise SystemError("<function EnumType.__call__> returned a result with an exception set")


class StaleErrorAtEventType(unittest.TestCase):
    def setUp(self):
        self.QtCore, _gui, _widgets, self.app = _application(self)
        event_dispatch._STALE["reported"] = False

    def test_filter_returns_false_and_reports_once(self):
        flt = event_dispatch.registry(self.app).filter
        with mock.patch.object(sys, "stderr") as err:
            self.assertFalse(flt.eventFilter(self.QtCore.QObject(), _BadEvent()))
            self.assertFalse(flt.eventFilter(self.QtCore.QObject(), _BadEvent()))
        self.assertEqual(err.write.call_count, 1)


if __name__ == "__main__":
    unittest.main()
