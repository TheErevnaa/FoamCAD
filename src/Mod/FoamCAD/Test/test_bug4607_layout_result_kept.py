# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4607 (plain CPython, FoamCAD and the dock faked): Master Layout result messages.

A consume that would close a cycle was refused with the chain Master.FCStd -> Part.FCStd -> Master.FCStd, and Break
Link said the geometry stays as an independent copy; within the same interaction a refresh of the tables (the
document follower's debounced timer) replaced each with "0 link(s): 0 need repair, 0 stale. 2 published.". The last
result now stays above the counts on every refresh until the next panel action."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})
for _name in ("FoamApp", "FoamGui"):
    if _name not in sys.modules:
        _STUBS.stubs[_name] = types.ModuleType(_name)

with _STUBS:
    from Gui import panel_layout  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

REFUSAL = "Consume Plane: refused: Master.FCStd -> Part.FCStd -> Master.FCStd would form a cycle"


class _Label:
    def __init__(self):
        self.text = ""

    def setText(self, text):
        self.text = text


class _Table:
    def setRowCount(self, _count):
        pass

    def currentRow(self):
        return -1

    def resizeColumnsToContents(self):
        pass


class _Result:
    message = "refused: Master.FCStd -> Part.FCStd -> Master.FCStd would form a cycle"
    status = "refused"
    warnings = ()


class ResultKept(unittest.TestCase):
    def setUp(self):
        self.dock = types.SimpleNamespace(_foamcad_links=_Table(), _foamcad_published=_Table(),
                                          _foamcad_status=_Label())
        app = sys.modules["FoamApp"]
        report = {"consumes": [], "publishes": []}
        for patcher in (mock.patch.object(panel_layout, "_find_dock", return_value=self.dock),
                        mock.patch.object(panel_layout, "_qt", return_value=(None, None)),
                        mock.patch.object(app, "ActiveDocument", object(), create=True),
                        mock.patch.object(app, "Console", mock.Mock(), create=True),
                        mock.patch("foamcad.cad.layout.where_used_report", return_value=report)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_status_text(self):
        self.assertEqual(panel_layout.status_text("1 link(s)"), "1 link(s)")
        self.assertEqual(panel_layout.status_text("1 link(s)", "Break L: done"), "Break L: done\n1 link(s)")

    def test_a_refresh_after_the_result_keeps_it(self):
        panel_layout._report(_Result(), "Consume Plane")
        self.assertIn(REFUSAL, self.dock._foamcad_status.text)
        panel_layout.refresh()  # the document follower's timer, in the same interaction
        text = self.dock._foamcad_status.text
        self.assertIn(REFUSAL, text)
        self.assertIn("0 link(s): 0 need repair, 0 stale. 0 published.", text)

    def test_a_status_message_is_kept_too(self):
        panel_layout._status("select a link first")
        panel_layout.refresh()
        self.assertIn("select a link first", self.dock._foamcad_status.text)


class AnswerColumnsFirst(unittest.TestCase):  # D-B061-1
    def test_mode_state_and_used_by_come_first(self):
        links = panel_layout.shown_order(panel_layout._LINK_COLUMNS, panel_layout._LINK_SHOWN)
        self.assertEqual([panel_layout._LINK_COLUMNS[i] for i in links[:3]], ["Link", "Mode", "State"])
        self.assertEqual(sorted(links), list(range(len(panel_layout._LINK_COLUMNS))))
        published = panel_layout.shown_order(panel_layout._PUBLISHED_COLUMNS, panel_layout._PUBLISHED_SHOWN)
        self.assertEqual([panel_layout._PUBLISHED_COLUMNS[i] for i in published[:2]], ["Interface", "Used by"])
        self.assertEqual(sorted(published), list(range(len(panel_layout._PUBLISHED_COLUMNS))))


if __name__ == "__main__":
    unittest.main()
