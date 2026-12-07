# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4211: an input_pointer drag in the Structure tree held the GUI thread and the session bridge.

The tree starts its own drag on a mouse move (`QDrag.exec`, the system drag-and-drop loop), which follows the
physical mouse: simulated moves and the release never reach it, so W1d-2's drag-out of a group member blocked the
bridge for about 6 minutes and dropped nothing. Such a drag is now delivered as the DragEnter / DragMove / Drop
events the loop would send, carrying the tree's own mime data, and never starts the loop. Offscreen Qt.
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
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class TreeDragIsDragAndDrop(unittest.TestCase):

    def setUp(self):
        try:
            import PySide6
            from PySide6 import QtCore, QtGui, QtWidgets
        except ImportError:
            self.skipTest('PySide6 is not available')
        if 'PySide' not in sys.modules:
            sys.modules['PySide'] = PySide6
            self.addCleanup(sys.modules.pop, 'PySide', None)
        self.QtCore, self.QtGui, self.QtWidgets = QtCore, QtGui, QtWidgets
        self.app = QtWidgets.QApplication.instance()
        if self.app is None:
            with patch.dict(os.environ, {'QT_QPA_PLATFORM': os.environ.get('QT_QPA_PLATFORM', 'offscreen')}):
                self.app = QtWidgets.QApplication([])
        record = self.record = {"started": 0, "dropped": []}

        class Tree(QtWidgets.QTreeWidget):   # as Gui::TreeWidget: drag enabled, drops accepted, its own drop
            def startDrag(self, actions):  # noqa: N802 - Qt API
                record["started"] += 1      # the system loop; never reached

            def dropEvent(self, event):  # noqa: N802 - Qt API
                target = self.itemAt(event.position().toPoint())
                record["dropped"].append(([i.text(0) for i in self.selectedItems()],
                                          target.text(0) if target else None))
                event.acceptProposedAction()

        window = self.window = QtWidgets.QMainWindow()
        tree = self.tree = Tree()
        tree.setDragEnabled(True)
        tree.setAcceptDrops(True)
        tree.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        group = QtWidgets.QTreeWidgetItem(tree, ["Symmetry"])
        self.member = QtWidgets.QTreeWidgetItem(group, ["Body 2"])
        self.top = QtWidgets.QTreeWidgetItem(tree, ["Body"])
        tree.expandAll()
        window.setCentralWidget(tree)
        window.resize(400, 300)
        window.show()
        self.addCleanup(window.close)
        for _ in range(3):
            self.app.processEvents()

    def at(self, item):
        viewport = self.tree.viewport()
        return self.QtCore.QPointF(viewport.mapToGlobal(self.tree.visualItemRect(item).center()))

    def press(self, item):
        Qt, E = self.QtCore.Qt, self.QtCore.QEvent.Type
        viewport = self.tree.viewport()
        point = self.at(item)
        local = viewport.mapFromGlobal(point)
        event = self.QtGui.QMouseEvent(E.MouseButtonPress, local, point, Qt.MouseButton.LeftButton,
                                       Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        self.QtWidgets.QApplication.sendEvent(viewport, event)

    def test_a_press_on_a_tree_item_is_a_system_drag(self):
        self.assertIs(input_tools.system_drag_view(self.tree.viewport(), self.at(self.member)), self.tree)

    def test_off_the_items_or_without_drag_it_is_not(self):
        empty = self.QtCore.QPointF(self.tree.viewport().mapToGlobal(self.QtCore.QPoint(200, 280)))
        self.assertIsNone(input_tools.system_drag_view(self.tree.viewport(), empty))
        self.tree.setDragEnabled(False)
        self.assertIsNone(input_tools.system_drag_view(self.tree.viewport(), self.at(self.member)))
        self.assertIsNone(input_tools.system_drag_view(self.window, self.at(self.member)))

    def test_the_drag_drops_the_pressed_item_on_the_target_and_never_starts_the_loop(self):
        Qt = self.QtCore.Qt
        self.press(self.member)
        info = {}
        steps = input_tools.drag_and_drop_steps(self.tree, [self.at(self.member), self.at(self.top)],
                                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, 4, info)
        self.assertEqual([label for label, _ in steps], ["drag move"] * 4 + ["drop"])
        for _label, step in steps:
            step()
        self.assertEqual(self.record["started"], 0)
        self.assertEqual(self.record["dropped"], [(["Body 2"], "Body")])
        self.assertTrue(info["dropped"])
        self.assertIsNone(input_tools._HELD["receiver"])

    def test_simulated_moves_would_start_the_system_loop(self):
        # the old route: mouse moves with the button held reach the view, which starts its drag (QDrag.exec)
        Qt, E = self.QtCore.Qt, self.QtCore.QEvent.Type
        self.press(self.member)
        viewport = self.tree.viewport()
        start, end = self.at(self.member), self.at(self.top)
        for k in range(1, 9):
            point = start + (end - start) * (k / 8.0)
            event = self.QtGui.QMouseEvent(E.MouseMove, viewport.mapFromGlobal(point), point,
                                           Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                                           Qt.KeyboardModifier.NoModifier)
            self.QtWidgets.QApplication.sendEvent(viewport, event)
        self.assertEqual(self.record["started"], 1)

    def test_a_target_that_refuses_gets_no_drop(self):
        Qt = self.QtCore.Qt
        self.press(self.member)
        self.tree.setAcceptDrops(False)
        info = {}
        for _label, step in input_tools.drag_and_drop_steps(self.tree, [self.at(self.member), self.at(self.top)],
                                                            Qt.MouseButton.LeftButton,
                                                            Qt.KeyboardModifier.NoModifier, 2, info):
            step()
        self.assertEqual(self.record["dropped"], [])
        self.assertFalse(info["dropped"])

    def test_pointer_routes_tree_drags_through_it(self):
        import inspect

        source = inspect.getsource(input_tools._pointer)
        self.assertIn("dropping = system_drag_view(first, now_at(start))", source)
        self.assertIn('if action == "release" or (action == "drag" and dropping is None):', source)


class TreeWidgetDropLeavesTheDrag(TreeDragIsDragAndDrop):
    """BUG-4211 reopened (R22): Gui::TreeWidget's dropEvent never accepts the event and never ends the view's
    DraggingState (QAbstractItemView's own dropEvent does). The next mouse move, button or not, then starts
    QDrag.exec from the press position: the R22 hang dumps. The sequence now ends the drag as startDrag would."""

    def setUp(self):
        super().setUp()
        record = self.record

        def drop(event):  # as Tree.cpp TreeWidget::dropEvent: does the move, no accept, no base call
            target = self.tree.itemAt(event.position().toPoint())
            record["dropped"].append(([i.text(0) for i in self.tree.selectedItems()],
                                      target.text(0) if target else None))

        self.tree.dropEvent = drop
        self.tree.setMouseTracking(True)  # as Tree.cpp: so moves without a button reach the view

    def drag(self):
        Qt = self.QtCore.Qt
        self.press(self.member)
        info = {}
        for _label, step in input_tools.drag_and_drop_steps(self.tree, [self.at(self.member), self.at(self.top)],
                                                            Qt.MouseButton.LeftButton,
                                                            Qt.KeyboardModifier.NoModifier, 4, info):
            step()
        return info

    def move_without_button(self):
        Qt, E = self.QtCore.Qt, self.QtCore.QEvent.Type
        viewport = self.tree.viewport()
        point = self.at(self.top) + self.QtCore.QPointF(0, 30)
        event = self.QtGui.QMouseEvent(E.MouseMove, viewport.mapFromGlobal(point), point, Qt.MouseButton.NoButton,
                                       Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        self.QtWidgets.QApplication.sendEvent(viewport, event)

    def test_the_drop_is_delivered_though_the_tree_never_accepts_it(self):
        info = self.drag()
        self.assertEqual(self.record["dropped"], [(["Body 2"], "Body")])
        self.assertTrue(info["dropped"])
        self.assertFalse(info["drop_accepted"])

    def test_left_in_dragging_state_the_next_move_starts_the_system_loop(self):  # the R22 hang, reproduced
        self.drag()
        self.assertEqual(self.tree.state(), self.QtWidgets.QAbstractItemView.State.DraggingState)
        self.move_without_button()
        self.assertEqual(self.record["started"], 1)

    def test_end_view_drag_leaves_no_drag_to_start(self):
        self.drag()
        input_tools.end_view_drag(self.tree)
        self.assertEqual(self.tree.state(), self.QtWidgets.QAbstractItemView.State.NoState)
        self.move_without_button()
        self.assertEqual(self.record["started"], 0)

    def test_the_sequence_runs_its_finish_hook_once_also_when_cancelled(self):
        ran = []
        sequence = input_tools.Sequence([("settle", lambda: None)], {})
        sequence.on_finish = lambda: ran.append(1)
        sequence.cancel()
        sequence._advance()
        sequence._finish()
        self.assertEqual(ran, [1])
        self.assertTrue(sequence.wait(0))

    def test_a_failing_finish_hook_is_reported_and_the_call_answered(self):
        sequence = input_tools.Sequence([], {})
        sequence.on_finish = lambda: 1 / 0
        sequence._advance()
        self.assertTrue(sequence.wait(0))
        self.assertIn("finish: ZeroDivisionError", sequence.error)

    def test_pointer_ends_the_drag_when_its_sequence_ends(self):
        import inspect

        source = inspect.getsource(input_tools._pointer)
        self.assertIn("sequence.on_finish = lambda: end_view_drag(dropping)", source)
        self.assertIn('info["pressed"]["widget_at"]', source)


if __name__ == '__main__':
    unittest.main()
