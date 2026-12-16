# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2589: the Thicken direction arrow redraws after Coin's traversal, once per burst.

A handle drag writes the offsets from inside Coin's dragger callback; their valueChanged reaches
``ThickenDirectionArrow.refresh``, whose ``setPart`` swaps scene nodes. ``refresh`` must therefore
defer the swap to the next event-loop turn and coalesce a burst of drag steps into one redraw of the
latest side. Pure Python: the two methods are read from the source and run against stubs. The live
drag is checked in ``surface_thicken_gui_check.py`` (T2).

BUG-4714: while the press that flipped is still down the arrow keeps its parts (turned, it left the pointer, the
release went to the model and the dragger stayed active, grabbing the view); it turns once the release reached it.
``manipulator.release_grab`` lets go of the view's grab before a dragger that holds it leaves the scene.
"""
from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import ast
import sys
import types
import unittest
from pathlib import Path

_SOURCE = Path(__file__).resolve().parents[1] / "Gui" / "commands_surface.py"
_MANIPULATOR = Path(__file__).resolve().parents[1] / "Gui" / "manipulator.py"


def _arrow_class():
    tree = ast.parse(_SOURCE.read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ThickenDirectionArrow")
    methods = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in ("refresh", "_draw_side", "on_finish")]
    stub = ast.ClassDef(name="Arrow", bases=[], keywords=[], body=methods, decorator_list=[])
    module = ast.Module(body=[stub], type_ignores=[])
    ast.fix_missing_locations(module)
    namespace = {}
    exec(compile(module, str(_SOURCE), "exec"), namespace)
    return namespace["Arrow"]


class _Field:
    def __init__(self, value):
        self.value = value

    def getValue(self):  # noqa: N802 - Coin's name
        return self.value


class _Dragger:
    def __init__(self):
        self.parts = []
        self.isActive = _Field(False)
        self.translation = None

    def setPart(self, name, part):  # noqa: N802 - Coin's name
        self.parts.append((name, part))


def _arrow(cls):
    arrow = cls()
    arrow.closed = False
    arrow.side = "Normal"
    arrow.dragger = _Dragger()
    arrow._part = lambda side: "part:" + side
    arrow._grab = None
    return arrow


class ArrowRedrawDeferred(unittest.TestCase):
    def setUp(self):
        self.queued = []
        timer = types.SimpleNamespace(singleShot=lambda ms, fn: self.queued.append((ms, fn)))
        qtcore = types.SimpleNamespace(QTimer=timer)
        pyside = types.ModuleType("PySide6")
        pyside.QtCore = qtcore
        patcher = patch_modules({"PySide6": pyside, "PySide6.QtCore": qtcore})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cls = _arrow_class()

    def run_queued(self):
        queued, self.queued = self.queued, []
        for _ms, fn in queued:
            fn()

    def test_refresh_swaps_no_scene_node_synchronously(self):
        arrow = _arrow(self.cls)
        arrow.refresh("Reverse")
        self.assertEqual(arrow.dragger.parts, [], "setPart ran inside the caller (Coin's traversal)")
        self.assertEqual(arrow.side, "Reverse", "the side itself is known at once")
        self.assertEqual([ms for ms, _ in self.queued], [0])
        self.run_queued()
        self.assertEqual(arrow.dragger.parts, [("translator", "part:Reverse"), ("translatorActive", "part:Reverse")])
        self.assertEqual(arrow.drawn_side, "Reverse")

    def test_a_burst_of_drag_steps_is_one_redraw_of_the_latest_side(self):
        arrow = _arrow(self.cls)
        for side in ("Reverse", "Normal", "Symmetric", "Normal"):
            arrow.refresh(side)
        self.assertEqual(len(self.queued), 1, "one pending redraw covers the burst")
        self.run_queued()
        self.assertEqual(arrow.dragger.parts, [("translator", "part:Normal"), ("translatorActive", "part:Normal")])
        arrow.refresh("Reverse")  # a later step queues again
        self.assertEqual(len(self.queued), 1)

    def test_a_closed_arrow_is_not_redrawn(self):
        arrow = _arrow(self.cls)
        arrow.refresh("Reverse")
        arrow.closed = True  # the panel closed before the next event-loop turn
        self.run_queued()
        self.assertEqual(arrow.dragger.parts, [])
        arrow.refresh("Normal")
        self.assertEqual(self.queued, [], "a closed arrow queues nothing")

    def test_a_view_going_away_is_swallowed(self):
        arrow = _arrow(self.cls)

        def gone(*_a):
            raise RuntimeError("Internal C++ object already deleted")

        arrow.dragger.setPart = gone
        arrow.refresh("Reverse")
        self.run_queued()  # no exception escapes the timer
        self.assertFalse(arrow._redraw_pending)

    def test_a_held_press_keeps_the_arrow_under_the_pointer(self):
        # BUG-4714: the press on the arrow flips at once; the arrow turns only after its release
        arrow = _arrow(self.cls)
        arrow.dragger.isActive.value = True
        arrow.refresh("Reverse")
        self.run_queued()
        self.assertEqual(arrow.dragger.parts, [], "the arrow turned under a held press")
        self.assertEqual(arrow.side, "Reverse")
        arrow.dragger.isActive.value = False  # Coin clears it before the finish callbacks
        arrow.on_finish(arrow.dragger)
        self.assertEqual(arrow.dragger.parts, [], "setPart ran inside the release (Coin's traversal)")
        self.run_queued()
        self.assertEqual(arrow.dragger.parts, [("translator", "part:Reverse"), ("translatorActive", "part:Reverse")])
        arrow.on_finish(arrow.dragger)  # a later click with nothing held back redraws nothing
        self.assertEqual(self.queued, [])


def _release_grab():
    tree = ast.parse(_MANIPULATOR.read_text(encoding="utf-8"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "release_grab")
    module = ast.Module(body=[fn], type_ignores=[])
    namespace = {}
    exec(compile(module, str(_MANIPULATOR), "exec"), namespace)
    return namespace["release_grab"]


class _Node:
    def __init__(self, address):
        self.this = address


class _Action:
    def __init__(self, grabber):
        self.grabber = grabber
        self.released = 0

    def getGrabber(self):  # noqa: N802 - Coin's name
        return self.grabber

    def releaseGrabber(self):  # noqa: N802 - Coin's name
        self.grabber = None
        self.released += 1


def _view(action):
    manager = types.SimpleNamespace(getHandleEventAction=lambda: action)
    viewer = types.SimpleNamespace(getSoEventManager=lambda: manager)
    return types.SimpleNamespace(getViewer=lambda: viewer)


class ReleaseGrab(unittest.TestCase):
    def setUp(self):
        self.release_grab = _release_grab()

    def test_the_grab_of_a_leaving_dragger_is_released(self):
        action = _Action(_Node(0x1234))  # another proxy of the same C++ dragger
        self.release_grab(_view(action), (_Node(0x99), _Node(0x1234)))
        self.assertEqual(action.released, 1)

    def test_another_draggers_grab_is_kept(self):
        action = _Action(_Node(0x1234))
        self.release_grab(_view(action), (_Node(0x99), None))
        self.assertEqual(action.released, 0)

    def test_no_grab_no_view_and_a_dead_view_are_nothing(self):
        action = _Action(None)
        self.release_grab(_view(action), (_Node(1),))
        self.assertEqual(action.released, 0)
        self.release_grab(None, (_Node(1),))

        def gone():
            raise RuntimeError("Internal C++ object already deleted")

        self.release_grab(types.SimpleNamespace(getViewer=gone), (_Node(1),))


if __name__ == "__main__":
    unittest.main()
