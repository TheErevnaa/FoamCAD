# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4613 (plain CPython): the turntable after its document closed and a new one took the same name.

The timer found its document again by name only. Close the document and create another with the same internal name
before the next tick: the tick found the new document and read the old (deleted) view's camera node, a null-read
access violation in FoamCADGui.dll. The turn now remembers the document's Uid and stops, without touching the view,
when the document under that name is not the one it started on."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.scene_fx import turntable_live as live  # noqa: E402


class _Doc:
    def __init__(self, name, uid):
        self.Name, self.Uid = name, uid


class _DeadView:
    def __init__(self):
        self.read = 0

    def getCameraNode(self):  # noqa: N802 - FoamCAD API
        self.read += 1
        raise AssertionError("the closed document's view was read")


class NameReuse(unittest.TestCase):
    def setUp(self):
        self.timer = types.SimpleNamespace(stopped=0)
        self.timer.stop = lambda: setattr(self.timer, "stopped", self.timer.stopped + 1)
        self.view = _DeadView()
        self.saved = dict(live._state)
        live._state.update(timer=self.timer, filter=None, view=self.view, start=((0.0, 0.0, 0.0), 0.0),
                           period=15.0, frames=0, doc="Unnamed", uid="uid-old")
        for patcher in (mock.patch.object(live, "_hold"), mock.patch.object(live, "period_of", return_value=15.0)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(lambda: (live._state.clear(), live._state.update(self.saved)))

    def tick_with(self, documents):
        with mock.patch.object(live, "_document", side_effect=documents.get):
            live._tick()

    def test_a_new_document_under_the_same_name_stops_the_turn_without_reading_the_old_view(self):
        self.tick_with({"Unnamed": _Doc("Unnamed", "uid-new")})
        self.assertEqual(self.view.read, 0)
        self.assertFalse(live.running())
        self.assertEqual(self.timer.stopped, 1)

    def test_a_closed_document_stops_the_turn(self):
        self.tick_with({})
        self.assertEqual(self.view.read, 0)
        self.assertFalse(live.running())

    def test_the_same_document_keeps_turning(self):
        camera = mock.MagicMock()
        self.view.getCameraNode = lambda: camera
        coin = mock.MagicMock()
        with mock.patch.object(live, "coin", return_value=coin):
            self.tick_with({"Unnamed": _Doc("Unnamed", "uid-old")})
        self.assertTrue(live.running())
        self.assertEqual(live.frames(), 1)

    def test_uid(self):
        self.assertEqual(live._uid(_Doc("A", "u1")), "u1")
        self.assertEqual(live._uid(None), "")


if __name__ == "__main__":
    unittest.main()
