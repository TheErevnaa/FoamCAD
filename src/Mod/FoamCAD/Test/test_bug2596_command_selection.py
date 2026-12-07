# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2596: an explicit selection command is the user's intent, so an open tool does not undo it.

With the Split form open and its tool field empty, Select All selected every body and the form's unarmed-pick
rule (BUG-2448) put its own target back 200 ms later ("Selected 2 object(s)", selection now 0). Select All,
Select Similar (by Size / Colour) and Select Edge Loop / Ring now mark what they select; the rule skips a
selection that carries the mark, and ordinary view picks keep the BUG-2448 behaviour. The other two routes:
Edit > Select All (its toolbar button and window shortcut trigger the same QAction) marks through a slot on
Std_SelectAll's QActions; Ctrl+A in the 3D view runs FoamCAD_SelectAll instead of the viewer's own select-all.
"""
import re
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import options_host, toolmode  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_GUI = Path(__file__).resolve().parents[1] / 'Gui'
_ALL = (('R6', 'Box', ()), ('R6', 'Box001', ()))
_TARGET = (('R6', 'Box', ()),)


class RuleTests(unittest.TestCase):
    def test_a_view_pick_still_goes_to_the_unarmed_pick_rule(self):
        self.assertTrue(options_host.unarmed_pick_applies(_ALL, _TARGET, None))
        self.assertTrue(options_host.unarmed_pick_applies(_ALL, _TARGET, _TARGET))

    def test_the_selection_a_command_made_is_left_alone(self):
        self.assertFalse(options_host.unarmed_pick_applies(_ALL, _TARGET, _ALL))

    def test_no_change_and_an_empty_selection_are_not_picks(self):
        self.assertFalse(options_host.unarmed_pick_applies(_TARGET, _TARGET, None))
        self.assertFalse(options_host.unarmed_pick_applies((), _TARGET, None))


class MarkTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(options_host._COMMAND_SELECTION.__setitem__, 0, None)
        options_host._COMMAND_SELECTION[0] = None

    def test_the_block_marks_what_it_selected(self):
        with patch.object(options_host, '_selection_stamp', lambda: _ALL):
            with options_host.command_selection():
                pass
        self.assertEqual(options_host._COMMAND_SELECTION[0], _ALL)

    def test_a_failing_block_still_marks_and_raises(self):
        with patch.object(options_host, '_selection_stamp', lambda: _ALL):
            with self.assertRaises(ValueError):
                with options_host.command_selection():
                    raise ValueError('command failed')
        self.assertEqual(options_host._COMMAND_SELECTION[0], _ALL)

    def test_no_gui_document_marks_nothing(self):
        def broken():
            raise AttributeError('no GUI document')

        options_host._COMMAND_SELECTION[0] = _TARGET
        with patch.object(options_host, '_selection_stamp', broken):
            with options_host.command_selection():
                pass
        self.assertIsNone(options_host._COMMAND_SELECTION[0])


def _qt():
    try:
        import PySide6
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        raise unittest.SkipTest('PySide6 is not available')
    import os
    app = QtWidgets.QApplication.instance()
    if app is None:
        with patch.dict(os.environ, {'QT_QPA_PLATFORM': os.environ.get('QT_QPA_PLATFORM', 'offscreen')}):
            app = QtWidgets.QApplication([])
    return PySide6, QtCore, QtGui, QtWidgets, app


class EditMenuSelectAllTests(unittest.TestCase):
    """Edit > Select All: a slot on Std_SelectAll's QAction marks what the command's own slot selected."""

    def setUp(self):
        _pyside, self.QtCore, self.QtGui, _widgets, self.app = _qt()
        self.addCleanup(options_host._COMMAND_SELECTION.__setitem__, 0, None)
        options_host._COMMAND_SELECTION[0] = None
        self.selection = [_TARGET]
        self.action = self.QtGui.QAction('Select All')
        self.action.triggered.connect(lambda *_: self.selection.__setitem__(0, _ALL))  # the command's own slot
        action = self.action

        class Command:
            def getAction(self):
                return [action]

        self.commands = {'Std_SelectAll': Command()}
        stamp = patch.object(options_host, '_selection_stamp', lambda: self.selection[0])
        stamp.start()
        self.addCleanup(stamp.stop)

    def get(self, name):
        if name not in self.commands:
            raise RuntimeError('No such command')
        return self.commands[name]

    def test_the_menu_action_marks_the_selection_it_made(self):
        self.assertEqual(options_host.hook_selection_commands(self.get), 1)
        self.action.trigger()
        self.assertEqual(options_host._COMMAND_SELECTION[0], _ALL)
        self.assertFalse(options_host.unarmed_pick_applies(_ALL, _TARGET, options_host._COMMAND_SELECTION[0]))

    def test_each_action_is_connected_once(self):
        options_host.hook_selection_commands(self.get)
        self.assertEqual(options_host.hook_selection_commands(self.get), 0)
        calls = []
        with patch.object(options_host, '_selection_stamp', lambda: calls.append(1) or _ALL):
            self.action.trigger()
        self.assertEqual(calls, [1])

    def test_a_missing_command_is_skipped(self):
        self.commands.clear()
        self.assertEqual(options_host.hook_selection_commands(self.get), 0)


class ViewportCtrlATests(unittest.TestCase):
    """Ctrl+A with the 3D view focused runs FoamCAD_SelectAll, not the viewer's own select-all."""

    def setUp(self):
        pyside, self.QtCore, self.QtGui, QtWidgets, self.app = _qt()
        if 'PySide' not in sys.modules:
            sys.modules['PySide'] = pyside
            self.addCleanup(sys.modules.pop, 'PySide', None)

        class View3DInventorViewer(QtWidgets.QWidget):  # the class name toolmode looks for
            pass

        self.view = View3DInventorViewer()
        self.line = QtWidgets.QLineEdit()
        self.addCleanup(self.view.deleteLater)
        self.addCleanup(self.line.deleteLater)
        self.editing = None
        gui = sys.modules['FoamGui']
        document = types.SimpleNamespace(getInEdit=lambda: self.editing)
        for item in (patch.object(gui, 'ActiveDocument', document, create=True),
                     patch.object(toolmode, 'viewport_keys_enabled', lambda: True)):
            item.start()
            self.addCleanup(item.stop)

    def command(self, watched, key=None, modifiers=None):
        Qt = self.QtCore.Qt
        event = self.QtGui.QKeyEvent(self.QtCore.QEvent.KeyPress, key or Qt.Key_A,
                                     modifiers if modifiers is not None else Qt.ControlModifier)
        return toolmode._tool_key_command(watched, event)

    def test_ctrl_a_in_the_view_is_foamcad_select_all(self):
        self.assertEqual(self.command(self.view), 'FoamCAD_SelectAll')

    def test_it_does_not_hang_on_the_single_key_tool_preference(self):
        with patch.object(toolmode, 'viewport_keys_enabled', lambda: False):
            self.assertEqual(self.command(self.view), 'FoamCAD_SelectAll')

    def test_sketch_edit_and_other_widgets_keep_their_own_ctrl_a(self):
        self.editing = object()
        self.assertIsNone(self.command(self.view))
        self.editing = None
        self.assertIsNone(self.command(self.line))

    def tree_chain(self, widget):
        return ['QWidget', 'Gui::TreeWidget'] if widget is self.line else ['Gui::TreeWidget']

    def test_ctrl_a_in_the_model_tree_is_foamcad_select_all(self):
        with patch.object(toolmode, '_class_chain', self.tree_chain):
            self.assertEqual(self.command(self.line), 'FoamCAD_SelectAll')  # any widget inside the tree

    def test_sketch_edit_keeps_the_sketchers_select_all(self):
        """The spec in sketch edit: Ctrl+A is the Sketcher's select-all (Std_SelectAll -> the sketch's own
        selectAll, every element), whose QAction marks what it selected; FoamCAD does not take the key."""
        self.editing = object()
        with patch.object(toolmode, '_class_chain', self.tree_chain):
            self.assertIsNone(self.command(self.line))
        self.assertIsNone(self.command(self.view))
        self.assertIn('Std_SelectAll', options_host.MARKED_SELECTION_COMMANDS)

    def test_other_modifiers_are_not_select_all(self):
        Qt = self.QtCore.Qt
        self.assertNotEqual(self.command(self.view, modifiers=Qt.ControlModifier | Qt.ShiftModifier),
                            'FoamCAD_SelectAll')


class WiringTests(unittest.TestCase):
    """The GUI-only parts: the form's selection check and the commands that select."""

    def test_the_form_gates_the_unarmed_pick_rule_on_the_mark(self):
        source = (_GUI / 'options_host.py').read_text(encoding='utf-8')
        self.assertRegex(source, r"unarmed_pick_applies\(current, last_seen\[0\], _COMMAND_SELECTION\[0\]\)\s*"
                                 r"\n\s*and take_unarmed_pick\(current\)")
        self.assertNotIn("current != last_seen[0] and take_unarmed_pick(current)", source)
        self.assertIn("hook_selection_commands(lambda name: FoamGui.Command.get(name))", source)

    def test_every_selection_command_selects_inside_the_mark(self):
        display = (_GUI / 'commands_display.py').read_text(encoding='utf-8')
        tools = (_GUI / 'commands_selecttools.py').read_text(encoding='utf-8')
        self.assertRegex(display, r"with command_selection\(\):[^\n]*\n\s+FoamGui\.runCommand\(\"Std_SelectAll\"\)")
        self.assertRegex(tools, r"with command_selection\(\):[^\n]*\n\s+done = select_edge_loop\(")
        self.assertRegex(tools, r"with command_selection\(\):[^\n]*\n\s+FoamGui\.Selection\.clearSelection\(\)"
                                r"\n\s+select_refs\(")
        self.assertEqual(len(re.findall(r"with command_selection\(\)", tools)), 2)


if __name__ == '__main__':
    unittest.main()
