# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP 11 lane C run 6: BUG-4240 (an input_pointer ``item`` that names two buttons) and BUG-4421 (input_probe and
a click on a light gizmo disagree). Plain CPython; the button part runs offscreen Qt.

BUG-4240: the Section View panel has the picked plane's Clear before the panel's own Clear, and ``item: "Clear"``
clicked the first: the plane was forgotten and the section, its clip plane and its jack stayed. Distinct buttons with
the same text are now refused, each named by objectName. BUG-4421: the light gizmos are unpickable to a ray and take
a press in the view's event filter, so input_probe named the face behind a badge the click selected the light at;
the probe now asks the view's gizmo hook with the press mapping the filter uses.
"""
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import input_tools  # noqa: E402
    from Gui.scene_fx import gizmo  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class ItemNamesOneButton(unittest.TestCase):  # BUG-4240

    def setUp(self):
        try:
            import PySide6
            from PySide6 import QtGui, QtWidgets
        except ImportError:
            self.skipTest('PySide6 is not available')
        if 'PySide' not in sys.modules:
            sys.modules['PySide'] = PySide6
            self.addCleanup(sys.modules.pop, 'PySide', None)
        self.QtGui, self.QtWidgets = QtGui, QtWidgets
        if QtWidgets.QApplication.instance() is None:
            with patch.dict(os.environ, {'QT_QPA_PLATFORM': os.environ.get('QT_QPA_PLATFORM', 'offscreen')}):
                self.app = QtWidgets.QApplication([])
        panel = self.panel = QtWidgets.QWidget()
        panel.setWindowTitle("FoamCAD Section View")
        layout = QtWidgets.QVBoxLayout(panel)
        self.plane_clear = QtWidgets.QPushButton("Clear")
        self.plane_clear.setObjectName("FoamCADPickClear_plane")
        self.clear = QtWidgets.QPushButton("Clear")
        self.clear.setObjectName("FoamCADSectionClear")
        self.apply = QtWidgets.QPushButton("Apply")
        for button in (self.plane_clear, self.clear, self.apply):
            layout.addWidget(button)
        panel.show()
        self.addCleanup(panel.close)

    def test_two_buttons_with_the_same_text_are_refused_each_named(self):
        with self.assertRaises(Exception) as caught:
            input_tools._item(self.panel, "Clear")
        error = caught.exception
        self.assertEqual(str(getattr(error.code, "value", error.code)), "AMBIGUOUS_REFERENCE")
        self.assertIn("FoamCADPickClear_plane, FoamCADSectionClear", str(error))
        self.assertEqual([b["objectName"] for b in error.details["buttons"]],
                         ["FoamCADPickClear_plane", "FoamCADSectionClear"])

    def test_a_single_match_is_the_button(self):
        self.assertIs(input_tools._item(self.panel, "Apply")[0], self.apply)
        self.plane_clear.hide()
        self.assertIs(input_tools._item(self.panel, "Clear")[0], self.clear)

    def test_buttons_running_one_action_are_one_entry(self):
        action = self.QtGui.QAction("Clear")
        first, second = self.QtWidgets.QToolButton(), self.QtWidgets.QToolButton()
        for button in (first, second):
            button.setDefaultAction(action)
        self.assertIs(input_tools.one_button([(first, action), (second, action)], "Clear", "bar"), first)
        with self.assertRaises(Exception):
            input_tools.one_button([(first, action), (self.clear, None)], "Clear", "bar")


class FakeWidget:
    def __init__(self, ratio, height):
        self.ratio, self.h = ratio, height

    def devicePixelRatioF(self):  # noqa: N802 - Qt API
        return self.ratio

    def height(self):
        return self.h


class FakeView:
    def __init__(self):
        self.graph = object()

    def getSceneGraph(self):  # noqa: N802 - FreeCAD API
        return self.graph


class FakeHook:
    def __init__(self, view, widget, gizmos=True, found=("Key light", "badge")):
        self.view, self.widget, self.found, self.picked = view, widget, found, []
        self.layer = types.SimpleNamespace(gizmos=["one"] if gizmos else [])

    def _pick(self, pos):
        self.picked.append(pos)
        return self.found


class FakePoint:
    def __init__(self, x, y):
        self._x, self._y = x, y

    def x(self):
        return self._x

    def y(self):
        return self._y


class ProbeSeesTheGizmo(unittest.TestCase):  # BUG-4421

    def hooks(self, *hooks):
        saved = list(gizmo._HOOKS)
        gizmo._HOOKS.clear()
        for hook in hooks:
            gizmo._HOOKS.add(hook)
        self.addCleanup(lambda: (gizmo._HOOKS.clear(), [gizmo._HOOKS.add(h) for h in saved]))

    def test_the_probe_asks_the_view_hook_with_the_press_mapping(self):
        view = FakeView()
        hook = FakeHook(view, FakeWidget(1.5, 400))
        self.hooks(hook)
        self.assertEqual(gizmo.press_taken_at(view, 120, 80), ("Key light", "badge"))
        event = types.SimpleNamespace(position=lambda: FakePoint(120, 80))
        self.assertEqual(hook.picked, [gizmo.ViewHook._coin_pos(hook, event)])  # what a real press picks with

    def test_other_views_and_hidden_gizmos_take_nothing(self):
        view, other = FakeView(), FakeView()
        elsewhere, hidden = FakeHook(other, FakeWidget(1.0, 300)), FakeHook(view, FakeWidget(1.0, 300), False)
        self.hooks(elsewhere, hidden)
        self.assertIsNone(gizmo.press_taken_at(view, 10, 10))
        self.assertEqual((elsewhere.picked, hidden.picked), ([], []))

    def test_front_gizmo_is_what_input_probe_reports_as_blocked_by(self):
        with patch.object(gizmo, "press_taken_at", return_value=("Rim", "grip")):
            self.assertEqual(input_tools.front_gizmo(object(), (4, 5)),
                             {"class": "LightGizmo", "name": "light_gizmo", "light": "Rim", "handle": "grip"})
        with patch.object(gizmo, "press_taken_at", return_value=None):
            self.assertIsNone(input_tools.front_gizmo(object(), (4, 5)))

    def test_probe_checks_the_gizmo_before_the_dragger(self):
        import inspect

        source = inspect.getsource(input_tools._probe)
        self.assertLess(source.index("front_gizmo(view, (x, y))"), source.index("_front_dragger(view, viewport"))
        self.assertIn("blocked_by = blocked_by or _front_dragger", source)


if __name__ == '__main__':
    unittest.main()
