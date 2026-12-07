# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4194: the in-canvas label layer kept ticking after its 3D view was closed.

`CanvasLabels._state` swallows the failed camera read of a closed view and returns a key whose camera part is
None. `tick` took that change as a camera move and called `camera_moved` (rescale) and `refresh` (screen), which
called `getCameraNode`/`getPointOnScreen` on the dead view three more times: four access violations per closed
view in fault.log (each turned into a Python error by the SEH translator). A key without a camera now stops the
tick before anything touches the view.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import manipulator  # noqa: E402


class DeadView:
    def __init__(self):
        self.calls = 0

    def getCameraNode(self):
        self.calls += 1
        raise RuntimeError("Access violation")

    def getPointOnScreen(self, *_):
        self.calls += 1
        raise RuntimeError("Access violation")


class Parent:
    def width(self):
        return 800

    def height(self):
        return 600


class Main:
    closed = False
    moving = False
    companions = ()
    pill = None

    def __init__(self, view):
        self.view = view
        self.moved = 0

    def camera_moved(self):
        self.moved += 1


class DeadViewTick(unittest.TestCase):
    def layer(self):
        view = DeadView()
        main = Main(view)
        layer = manipulator.CanvasLabels.__new__(manipulator.CanvasLabels)
        layer.main, layer.parent, layer._key = main, Parent(), ((0.0,), None, (800, 600))
        layer.refreshed = 0
        layer.refresh = lambda: setattr(layer, 'refreshed', layer.refreshed + 1)
        return layer, main, view

    def test_closed_view_is_not_taken_for_a_camera_move(self):
        layer, main, view = self.layer()
        layer.tick()
        self.assertEqual(view.calls, 1)  # only the probe in _state
        self.assertEqual(main.moved, 0)
        self.assertEqual(layer.refreshed, 0)

    def test_first_tick_on_a_closed_view_does_nothing(self):
        layer, main, _view = self.layer()
        layer._key = None
        layer.tick()
        self.assertEqual((main.moved, layer.refreshed), (0, 0))


if __name__ == "__main__":
    unittest.main()
