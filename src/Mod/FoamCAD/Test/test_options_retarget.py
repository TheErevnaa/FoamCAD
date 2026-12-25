# SPDX-License-Identifier: LGPL-2.1-or-later
"""Options dock lifetime, Esc scope, scale-aware defaults and panel options.

Tool deep-dive findings P1 #10, P2 #18/#19/#20/#22/#30 (fix agent G).
"""

import ast
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from foamcad.facade import Quantity  # noqa: E402
    from Gui import commands, event_dispatch, options_host  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_COMMANDS_SOURCE = (Path(__file__).resolve().parents[1] / 'Gui' / 'commands.py').read_text(
    encoding='utf-8')
_GP7_SOURCE = (Path(__file__).resolve().parents[1] / 'Gui' / 'commands_gp7.py').read_text(
    encoding='utf-8')
_CAPTURED = (('Doc', 'Box', ('Face1',)),)
_OTHER = (('Doc', 'Box', ('Face2',)),)


def _class_source(name):
    tree = ast.parse(_COMMANDS_SOURCE)
    node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == name)
    return ast.get_source_segment(_COMMANDS_SOURCE, node)


class SelectionResponseTests(unittest.TestCase):
    """P1 #10: only close, Esc, another tool or a document change retires."""

    def test_empty_click_keeps_the_tool(self):
        self.assertEqual(options_host.selection_response(_CAPTURED, (), _CAPTURED,
                                                         can_retarget=True), 'keep')

    def test_a_placed_point_is_not_an_empty_click(self):
        # BUG-4658: a Spline's first point cleared the picked face; the form applied one point and showed
        # "click the next point" as an error
        self.assertEqual(options_host.selection_response(_CAPTURED, (), _CAPTURED, can_retarget=True,
                                                         places_clicks=True), 'same')

    def test_a_selection_a_command_made_is_not_called_a_new_pick(self):
        """M7 D-B031-8: Select Touching Faces selects its result while its panel stays open; the panel said
        "the new pick is not a valid target here"."""
        self.assertEqual(options_host.selection_response(_CAPTURED, _OTHER, _CAPTURED), 'hold')
        self.assertEqual(options_host.selection_response(_CAPTURED, _OTHER, _CAPTURED, commanded=_OTHER), 'same')
        source = (Path(options_host.__file__).parent / "commands_cfd_solver.py").read_text(encoding="utf-8")
        self.assertIn("with command_selection():  # M7 D-B031-8", source)
        # M7 D-B031-11: the Save selection as help says where the saved selection is listed
        self.assertIn("Groups tab of the Structure panel", source)

    def test_new_pick_retargets_a_form_only_command(self):
        self.assertEqual(options_host.selection_response(_CAPTURED, _OTHER, _CAPTURED,
                                                         can_retarget=True), 'retarget')

    def test_ctrl_click_that_adds_extends_the_target(self):
        # Owner 2026-11-22: keeps Face1 and adds Face2 -> extend (no commit), not a next pick
        both = (('Doc', 'Box', ('Face1', 'Face2')),)
        self.assertEqual(options_host.selection_response(_CAPTURED, both, _CAPTURED,
                                                         can_retarget=True), 'extend')
        self.assertEqual(options_host.selection_response(_CAPTURED, both, _CAPTURED), 'hold')
        self.assertEqual(options_host.selection_response(both, _OTHER, both,
                                                         can_retarget=True), 'retarget')
        self.assertEqual(options_host.selection_response((), _OTHER, (),
                                                         can_retarget=True), 'retarget')

    def test_extend_reopens_without_leaving_the_form(self):
        source = Path(options_host.__file__).read_text(encoding='utf-8')
        branch = source[source.index('elif response == "extend":'):]
        branch = branch[:branch.index('elif response == "hold":')]
        self.assertIn('singleShot(0, extend)', branch)
        self.assertNotIn('leave(', branch)

    def test_new_pick_holds_when_the_command_cannot_rerun(self):
        self.assertEqual(options_host.selection_response(_CAPTURED, _OTHER, _CAPTURED),
                         'hold')

    def test_each_selection_is_answered_once(self):
        self.assertEqual(options_host.selection_response(_CAPTURED, _OTHER, _OTHER,
                                                         can_retarget=True), 'same')
        self.assertEqual(options_host.selection_response(_CAPTURED, (), (),
                                                         can_retarget=True), 'same')

    def test_back_to_the_captured_selection_is_no_change(self):
        self.assertEqual(options_host.selection_response(_CAPTURED, _CAPTURED, (),
                                                         can_retarget=True), 'same')

    def test_measure_follows_the_live_selection(self):
        self.assertEqual(options_host.selection_response(
            (), _OTHER, (), follows_selection=True, can_retarget=True), 'same')

    def test_a_drawing_panel_is_never_held_by_a_sheet_pick(self):
        # PLAN-034 leftovers: a view clicked or dragged on the sheet under a drawing panel said "not a valid
        # target here" and Done answered "Still targeting Drawing"; the panel's Sheet / View fields are its target
        page, view = (('Doc', 'Page', ()),), (('Doc', 'View', ()),)
        self.assertEqual(options_host.selection_response(page, view, page, own_target=True), 'same')
        self.assertEqual(options_host.selection_response(page, view, page, can_retarget=True, own_target=True),
                         'same')
        self.assertEqual(options_host.selection_response(page, (), page, own_target=True), 'keep')  # empty click
        self.assertEqual(options_host.selection_response(page, view, page), 'hold')  # a model tool still holds
        source = Path(options_host.__file__).read_text(encoding='utf-8')
        run = source[source.index('    def run(callback, prefix=""):'):]
        self.assertIn('still_targeting(selection_stamp, current, follows_selection) and not own_target()',
                      run[:run.index('running[0] = "preview" if callback is preview')])
        for name in ('drawing_panels.py', 'drawing_panels_ext.py'):
            text = (Path(options_host.__file__).parent / name).read_text(encoding='utf-8')
            self.assertIn('dock._foamcad_own_target = True', text)

    def test_opening_command_is_recorded_only_during_activation(self):
        seen = []
        run = commands._records_opening(
            'FoamCAD_Pull', lambda: seen.append(options_host._OPENING[0]))
        run()
        self.assertEqual(seen, ['FoamCAD_Pull'])
        self.assertEqual(options_host._OPENING[0], '')

    def test_committing_or_live_commands_are_never_rerun(self):
        for name in ('FoamCAD_Measure',
                     'FoamCAD_PrepDefeatureHole', 'FoamCAD_PrepDefeatureFillet'):
            self.assertNotIn(name, commands.RETARGET_COMMANDS)
        # BUG-1560: an open Create Sketch Support form is waiting for a face; a face pick is its intent.
        self.assertIn('FoamCAD_CreateSketch', commands.RETARGET_COMMANDS)
        from Gui import commands_direct, commands_repair, commands_solid_features, commands_volume  # by discovery
        known = (set(commands.COMMANDS) | set(commands_repair.COMMANDS) | set(commands_volume.COMMANDS)
                 | set(commands_direct.COMMANDS) | set(commands_solid_features.COMMANDS))
        self.assertLessEqual(commands.RETARGET_COMMANDS, known)


class EscapeScopeTests(unittest.TestCase):
    """P2 #22: Esc cancels from the tree or window, not inside other editors."""

    base = dict(dock_visible=True, armed=False, modal=False, popup=False,
                editing=False, focus_is_text=False, focus_in_dock=False)

    def decide(self, **changes):
        return options_host.should_cancel_on_escape(**{**self.base, **changes})

    def test_tree_or_viewport_focus_cancels(self):
        self.assertTrue(self.decide())

    def test_dock_field_cancels(self):
        self.assertTrue(self.decide(focus_is_text=True, focus_in_dock=True))

    def test_other_text_fields_dialogs_and_popups_keep_their_esc(self):
        self.assertFalse(self.decide(focus_is_text=True))
        self.assertFalse(self.decide(modal=True))
        self.assertFalse(self.decide(popup=True))
        self.assertFalse(self.decide(editing=True))

    def test_armed_tool_and_hidden_dock_are_left_alone(self):
        self.assertFalse(self.decide(armed=True))
        self.assertFalse(self.decide(dock_visible=False))


class EscapeFilterTests(unittest.TestCase):
    """P2 #22 on real Qt events: the installed filter, not only the rule."""

    def setUp(self):
        try:
            import PySide6
            from PySide6 import QtCore, QtWidgets
            from PySide6.QtTest import QTest
        except ImportError:
            self.skipTest('PySide6 is not available')
        if 'PySide' not in sys.modules:  # BUG-2453: the alias is this test's, not every later module's
            sys.modules['PySide'] = PySide6
            self.addCleanup(sys.modules.pop, 'PySide', None)
        self.QtCore, self.QTest = QtCore, QTest
        self.app = _app(QtWidgets)
        self.window = QtWidgets.QMainWindow()
        self.tree = QtWidgets.QTreeWidget()
        self.line = QtWidgets.QLineEdit()
        central = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(central)
        layout.addWidget(self.tree)
        layout.addWidget(self.line)
        self.window.setCentralWidget(central)
        self.dock = QtWidgets.QDockWidget('Options', self.window)
        self.field = QtWidgets.QDoubleSpinBox()
        self.dock.setWidget(self.field)
        self.window.addDockWidget(QtCore.Qt.LeftDockWidgetArea, self.dock)
        self.closed = []
        self.dock._foamcad_close = lambda: self.closed.append(1)
        gui = sys.modules['FoamGui']
        patches = (patch.object(options_host, '_find', lambda: self.dock),
                   patch.object(gui, 'activeDocument', lambda: None, create=True))
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        self.window.show()
        self.app.processEvents()
        options_host._install_escape_filter()
        self.addCleanup(self._remove_filter)

    def _remove_filter(self):
        event_dispatch.remove(self.app, options_host._ESCAPE_FILTER[0])  # BUG-2662: registered with the dispatcher
        options_host._ESCAPE_FILTER[0] = None
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def press(self, widget, modifier=None):
        widget.setFocus()
        self.app.processEvents()
        args = (widget, self.QtCore.Qt.Key_Escape) + ((modifier,) if modifier else ())
        self.QTest.keyClick(*args)
        self.app.processEvents()

    def test_a_key_event_that_reaches_python_as_a_plain_qevent_is_passed_on(self):
        # test_options_lifecycle order noise (W6-C): in the full suite a KeyPress reached the filter as a bare
        # QEvent (no key()) and the dispatcher logged "'PySide6.QtCore.QEvent' object has no attribute 'key'"
        flt = options_host._ESCAPE_FILTER[0]
        for kind in (self.QtCore.QEvent.KeyPress, self.QtCore.QEvent.ShortcutOverride):
            self.assertFalse(flt.eventFilter(self.line, self.QtCore.QEvent(kind)))
        self.assertEqual(self.closed, [])

    def test_esc_from_the_tree_closes_the_tool(self):
        self.press(self.tree)
        self.assertEqual(self.closed, [1])

    def test_esc_in_a_dock_field_closes_but_modified_esc_does_not(self):
        self.press(self.field, self.QtCore.Qt.ShiftModifier)
        self.assertEqual(self.closed, [])
        self.press(self.field)
        self.assertEqual(self.closed, [1])

    def test_esc_in_a_field_first_reverts_a_typed_edit(self):
        # ISSUE-26: Esc reverts the pending edit and keeps the tool; a second
        # Esc, with nothing left to revert, cancels it.
        pending = options_host._PendingEdits()
        self.dock._foamcad_revert_field = pending.revert
        self.field.setValue(1.0)
        self.field.setFocus()
        self.app.processEvents()
        pending.begin(self.field)
        self.QTest.keyClick(self.field, self.QtCore.Qt.Key_A, self.QtCore.Qt.ControlModifier)
        self.QTest.keyClicks(self.field, '5')
        self.app.processEvents()
        self.assertEqual(self.field.value(), 5.0)
        self.press(self.field)
        self.assertEqual((self.closed, self.field.value()), ([], 1.0))
        self.press(self.field)
        self.assertEqual(self.closed, [1])

    def test_esc_in_a_field_without_an_edit_closes(self):
        pending = options_host._PendingEdits()
        self.dock._foamcad_revert_field = pending.revert
        self.field.setFocus()
        self.app.processEvents()
        pending.begin(self.field)
        self.press(self.field)
        self.assertEqual(self.closed, [1])

    def test_esc_in_another_text_field_is_left_to_it(self):
        self.press(self.line)
        self.assertEqual(self.closed, [])


class CarryOverTests(unittest.TestCase):
    """ISSUE-26: a re-target keeps typed values the new form can take."""

    Field = options_host.OptionField

    def test_edited_values_move_to_matching_fields(self):
        fields = (self.Field('distance', 'Distance', 'length', 0.5),
                  self.Field('draft', 'Draft', 'angle', 0.0),
                  self.Field('mode', 'Mode', 'choice', 'Add', ('Add', 'Cut')),
                  self.Field('count', 'Count', 'int', 2, minimum=1, maximum=9),
                  self.Field('both', 'Both sides', 'bool', False))
        carry = {'distance': ('length', (25.0, 'mm')), 'draft': ('angle', (3.0, 'deg')),
                 'mode': ('choice', 'Cut'), 'count': ('int', 4), 'both': ('bool', True)}
        self.assertEqual(options_host.carried_values(carry, fields),
                         {name: raw for name, (_, raw) in carry.items()})

    def test_untyped_fields_keep_the_new_default(self):
        # Only edited fields are in the carry, so a scaled default is recomputed.
        fields = (self.Field('distance', 'Distance', 'length', 0.005),
                  self.Field('draft', 'Draft', 'angle', 0.0))
        self.assertEqual(options_host.carried_values(
            {'draft': ('angle', (3.0, 'deg'))}, fields), {'draft': (3.0, 'deg')})

    def test_values_the_new_form_cannot_take_are_dropped(self):
        fields = (self.Field('distance', 'Distance', 'length', 1.0, maximum=10.0),
                  self.Field('mode', 'Mode', 'choice', 'Add', ('Add',)),
                  self.Field('count', 'Count', 'number', 1.0),
                  self.Field('off', 'Off', 'bool', False, enabled=False))
        carry = {'distance': ('length', (25.0, 'mm')), 'mode': ('choice', 'Cut'),
                 'count': ('length', (2.0, 'mm')), 'off': ('bool', True),
                 'gone': ('bool', True)}
        self.assertEqual(options_host.carried_values(carry, fields), {})
        self.assertEqual(options_host.carried_values(
            {'distance': ('length', (5.0, 'deg'))}, fields), {})


def _qt(test):
    try:
        import PySide6
        from PySide6 import QtCore, QtWidgets
        from PySide6.QtTest import QTest
    except ImportError:
        test.skipTest('PySide6 is not available')
    if 'PySide' not in sys.modules:  # BUG-2453: the alias is this test's, not every later module's
        sys.modules['PySide'] = PySide6
        test.addCleanup(sys.modules.pop, 'PySide', None)
    return QtCore, QtWidgets, QTest, _app(QtWidgets)


def _app(QtWidgets):
    import os
    app = QtWidgets.QApplication.instance()
    if app is None:
        with patch.dict(os.environ, {'QT_QPA_PLATFORM': os.environ.get('QT_QPA_PLATFORM', 'offscreen')}):  # BUG-2452: only while it is created
            app = QtWidgets.QApplication([])
    return app


class HandleEditTests(unittest.TestCase):
    """ISSUE-26: a value a handle wrote is the user's, so a re-target keeps it."""

    def setUp(self):
        self.QtCore, self.QtWidgets, self.QTest, self.app = _qt(self)
        self.handle = types.SimpleNamespace(moving=False, pill=None)
        self.dock = types.SimpleNamespace(_foamcad_handle=self.handle)
        self.edited = set()

    def track(self, control, name):
        options_host._track_user_edits(
            control, name, self.edited,
            lambda: options_host._handle_is_driving(self.dock))

    def test_value_written_during_a_drag_is_an_edit(self):
        spin = self.QtWidgets.QDoubleSpinBox()
        spin.setRange(-100, 100)
        self.track(spin, 'distance')
        spin.setValue(3.0)  # a command's own sync: no focus, no drag
        self.assertEqual(self.edited, set())
        self.handle.moving = True  # ParameterHandle.motion -> widget.setValue
        spin.setValue(4.0)
        self.assertEqual(self.edited, {'distance'})

    def test_ctrl_drag_copy_choice_and_tick_are_edits(self):
        combo = self.QtWidgets.QComboBox()
        combo.addItems(['Add', 'Copy face'])
        box = self.QtWidgets.QCheckBox()
        self.track(combo, 'result_policy')
        self.track(box, 'copy')
        combo.setCurrentIndex(1)
        box.setChecked(True)
        self.assertEqual(self.edited, set())
        combo.setCurrentIndex(0)
        box.setChecked(False)
        self.handle.moving = True  # ctrl_drag_copy runs inside the drag start
        combo.setCurrentIndex(1)
        box.setChecked(True)
        self.assertEqual(self.edited, {'result_policy', 'copy'})

    def test_value_typed_into_the_handle_pill_is_an_edit(self):
        # stand-in for the box: which window has the keyboard offscreen depends on the modules run before
        spin, typed = self.QtWidgets.QDoubleSpinBox(), [False]
        self.track(spin, 'distance')
        self.handle.pill = types.SimpleNamespace(line_edit=types.SimpleNamespace(
            hasFocus=lambda: True, isModified=lambda: typed[0]))
        spin.setValue(11.0)  # the program's own value; nothing was typed (BUG-5081)
        self.assertEqual(self.edited, set())
        typed[0] = True
        spin.setValue(12.0)  # FloatingDimensionPill.apply_input_preview
        self.assertEqual(self.edited, {'distance'})

    def test_no_handle_or_a_closed_move_handle_is_not_driving(self):
        class Empty:  # MoveHandle with no active handle raises AttributeError
            def __getattr__(self, name):
                raise AttributeError(name)
        self.assertFalse(options_host._handle_is_driving(types.SimpleNamespace()))
        self.assertFalse(options_host._handle_is_driving(
            types.SimpleNamespace(_foamcad_handle=Empty())))


class TargetDefaultTests(unittest.TestCase):
    """A value the command computed from the old target stays with that target."""

    Field = options_host.OptionField

    def test_absolute_position_does_not_move_to_another_body(self):
        # Move Body: position defaults are the picked body's placement.
        fields = (self.Field('position_x', 'Position X', 'length', 40.0),
                  self.Field('rotation', 'Rotate by', 'angle', 0.0))
        carry = {'position_x': ('length', (15.0, 'mm')),
                 'rotation': ('angle', (30.0, 'deg'))}
        before = {'position_x': (0.0, 'mm'), 'rotation': (0.0, 'deg')}
        now = {'position_x': (40.0, 'mm'), 'rotation': (0.0, 'deg')}
        self.assertEqual(options_host.carried_values(carry, fields, before, now),
                         {'rotation': (30.0, 'deg')})

    def test_same_default_still_carries(self):
        fields = (self.Field('distance', 'Distance', 'length', 5.0),)
        carry = {'distance': ('length', (7.0, 'mm'))}
        same = {'distance': (5.0, 'mm')}
        self.assertEqual(options_host.carried_values(carry, fields, same, same),
                         {'distance': (7.0, 'mm')})

    def test_file_tools_have_no_target_line(self):
        """D-B025-3: Print to PDF and the imports showed "Target: Pick a target" though they take none."""
        self.assertTrue({'Import', 'Print', 'Print to PDF'} <= options_host.NO_TARGET_TOOLS)
        self.assertNotIn('Pull', options_host.NO_TARGET_TOOLS)

    def test_a_commit_report_is_scrolled_to(self):
        """D-B026-5: the message under the boxes was cut at the bottom of the panel and read only after scrolling."""
        source = Path(options_host.__file__).read_text(encoding="utf-8")
        self.assertEqual(source.count("    show_status_end()\n"), 2)  # the two status writes of a commit
        self.assertIn("scroll.ensureVisible(0, status.mapTo(", source)

    def test_an_import_opened_report_closes_with_the_next_tool(self):
        """D-B025-5: the report an import opened stays beside the view for the next import; the user's does not."""
        self.assertTrue(options_host.closes_with_next_tool(types.SimpleNamespace(_foamcad_opened_by_import=True)))
        self.assertFalse(options_host.closes_with_next_tool(types.SimpleNamespace(_foamcad_opened_by_import=False)))
        self.assertFalse(options_host.closes_with_next_tool(types.SimpleNamespace()))


class ChoiceEscapeTests(unittest.TestCase):
    """ISSUE-26: Esc in a changed combo box or checkbox reverts it first."""

    def setUp(self):
        self.QtCore, QtWidgets, self.QTest, self.app = _qt(self)
        self.window = QtWidgets.QMainWindow()
        self.window.setCentralWidget(QtWidgets.QTreeWidget())
        self.dock = QtWidgets.QDockWidget('Options', self.window)
        body = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(body)
        self.combo = QtWidgets.QComboBox()
        self.combo.addItems(['Add', 'Cut', 'Copy face'])
        self.box = QtWidgets.QCheckBox('Both sides')
        layout.addWidget(self.combo)
        layout.addWidget(self.box)
        self.dock.setWidget(body)
        self.window.addDockWidget(self.QtCore.Qt.LeftDockWidgetArea, self.dock)
        self.closed = []
        self.dock._foamcad_close = lambda: self.closed.append(1)
        self.pending = options_host._PendingEdits()
        self.dock._foamcad_revert_field = self.pending.revert
        gui = sys.modules['FoamGui']
        for item in (patch.object(options_host, '_find', lambda: self.dock),
                     patch.object(gui, 'activeDocument', lambda: None, create=True)):
            item.start()
            self.addCleanup(item.stop)
        self.window.show()
        self.app.processEvents()
        options_host._install_escape_filter()
        self.addCleanup(self._teardown)

    def _teardown(self):
        event_dispatch.remove(self.app, options_host._ESCAPE_FILTER[0])  # BUG-2662: registered with the dispatcher
        options_host._ESCAPE_FILTER[0] = None
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def esc(self, widget):
        self.QTest.keyClick(widget, self.QtCore.Qt.Key_Escape)
        self.app.processEvents()

    def focus(self, widget):
        widget.setFocus()
        self.app.processEvents()
        self.pending.begin(widget)  # the dock filter does this on FocusIn

    def test_esc_reverts_a_changed_choice_then_cancels(self):
        self.focus(self.combo)
        self.QTest.keyClick(self.combo, self.QtCore.Qt.Key_Down)  # Add -> Cut
        self.app.processEvents()
        self.assertEqual(self.combo.currentText(), 'Cut')
        self.esc(self.combo)
        self.assertEqual((self.closed, self.combo.currentText()), ([], 'Add'))
        self.esc(self.combo)
        self.assertEqual(self.closed, [1])

    def test_esc_reverts_a_changed_tick_then_cancels(self):
        self.focus(self.box)
        self.QTest.keyClick(self.box, self.QtCore.Qt.Key_Space)
        self.app.processEvents()
        self.assertTrue(self.box.isChecked())
        self.esc(self.box)
        self.assertEqual((self.closed, self.box.isChecked()), ([], False))
        self.esc(self.box)
        self.assertEqual(self.closed, [1])

    def test_unchanged_choice_cancels_at_once(self):
        self.focus(self.combo)
        self.esc(self.combo)
        self.assertEqual(self.closed, [1])

    def space_shortcut(self):
        # FoamCAD binds Space to Std_ToggleVisibility on the main window.
        from PySide6 import QtGui
        fired = []
        action = QtGui.QAction('Toggle visibility', self.window)
        action.setShortcut(QtGui.QKeySequence(self.QtCore.Qt.Key_Space))
        action.triggered.connect(lambda: fired.append(1))
        self.window.addAction(action)
        return fired

    def test_space_in_a_dock_checkbox_ticks_it_not_the_shortcut(self):
        fired = self.space_shortcut()
        self.focus(self.box)
        self.QTest.keyClick(self.box, self.QtCore.Qt.Key_Space)
        self.app.processEvents()
        self.assertEqual((fired, self.box.isChecked()), ([], True))

    def test_space_outside_the_dock_is_left_to_the_shortcut(self):
        fired = self.space_shortcut()
        tree = self.window.centralWidget()
        tree.setFocus()
        self.app.processEvents()
        self.QTest.keyClick(tree, self.QtCore.Qt.Key_Space)
        self.app.processEvents()
        self.assertEqual(fired, [1])


class PreviewDebounceTests(unittest.TestCase):
    """D-02: the first edit after a pause previews at once; a burst coalesces."""

    def setUp(self):
        self.QtCore, QtWidgets, _, self.app = _qt(self)
        window = QtWidgets.QMainWindow()
        document = object()
        params = types.SimpleNamespace(GetBool=lambda _key, default: default,
                                       GetInt=lambda _key, default: default)
        foam_app, gui = sys.modules['FoamApp'], sys.modules['FoamGui']
        self.clock = [100.0]
        for item in (
                patch.object(foam_app, 'ActiveDocument', document),
                patch.object(foam_app, 'listDocuments', dict, create=True),
                patch.object(foam_app, 'ParamGet', lambda _: params, create=True),
                patch.object(foam_app, 'Console', types.SimpleNamespace(
                    PrintError=lambda _: None, PrintWarning=lambda _: None), create=True),
                patch.object(gui, 'getMainWindow', lambda: window, create=True),
                patch.object(gui, 'activeDocument', lambda: types.SimpleNamespace(
                    getInEdit=lambda: None), create=True),
                patch.object(gui, 'Selection', types.SimpleNamespace(
                    getSelectionEx=lambda: []), create=True),
                patch.object(options_host, 'model_stamp', lambda _doc: 'stamp'),
                patch.object(options_host, 'time', types.SimpleNamespace(
                    monotonic=lambda: self.clock[0]), create=True)):
            item.start()
            self.addCleanup(item.stop)
        from Gui import preview_jobs
        for name in ('prime', 'cancel'):
            item = patch.object(preview_jobs, name, lambda *a, **k: None)
            item.start()
            self.addCleanup(item.stop)
        window.show()
        self.addCleanup(window.close)
        self.previews = []
        fields = (options_host.OptionField('count', 'Count', 'int', 1, minimum=0, maximum=99),)
        self.dock = options_host.show_options(
            'Box', 'Box', fields, lambda values: None,
            preview=self._preview)
        self.addCleanup(options_host._dispose_existing)
        self.timer = self.dock._foamcad_preview_timer
        self.timer.stop()  # the opening preview is not under test
        self.spin = self.dock._foamcad_fields['count'][0]

    preview_seconds = 0.0  # what a preview costs on the mocked clock

    def _preview(self, values):
        self.previews.append(values['count'])
        self.clock[0] += self.preview_seconds

    def settle(self):
        for _ in range(50):
            self.app.processEvents()
            if not self.timer.isActive():
                break
            self.QtCore.QThread.msleep(10)
        self.app.processEvents()

    def test_first_edit_previews_at_once_and_a_burst_waits(self):
        self.spin.setValue(2)  # first edit after a quiet period
        self.assertEqual((self.timer.isActive(), self.timer.interval()), (True, 0))
        self.settle()
        self.assertEqual(self.previews, [2])
        self.clock[0] += 0.1  # the next keystroke of a burst
        self.spin.setValue(3)
        # M4P-A: the previous preview was cheap, so the burst window is the short one
        self.assertEqual((self.timer.isActive(), self.timer.interval()), (True, options_host._CHEAP_BURST_MS))
        self.clock[0] += 0.05
        self.spin.setValue(4)  # joins the pending preview
        self.settle()
        self.assertEqual(self.previews, [2, 4])  # coalesced; never the stale 3
        self.clock[0] += 1.0  # a pause again
        self.spin.setValue(5)
        self.assertEqual(self.timer.interval(), 0)
        self.settle()
        self.assertEqual(self.previews, [2, 4, 5])


    def test_burst_window_follows_the_cost_of_the_last_preview(self):
        # M4P-A: a light preview is followed after the short window, a costly one after the long window.
        self.preview_seconds = options_host._CHEAP_PREVIEW_S + 0.05
        self.spin.setValue(2)
        self.settle()
        self.clock[0] += 0.1
        self.spin.setValue(3)
        self.assertEqual(self.timer.interval(), 150)
        self.settle()
        self.preview_seconds = 0.05
        self.clock[0] += 0.1
        self.spin.setValue(4)  # the costly preview ran, this one is cheap -> next burst is short
        self.settle()
        self.clock[0] += 0.1
        self.spin.setValue(5)
        self.assertEqual(self.timer.interval(), options_host._CHEAP_BURST_MS)
        self.settle()


class HintStatusTests(PreviewDebounceTests):
    """BUG-1212 (C2-host): a selection hint never replaces the preview status line."""

    test_first_edit_previews_at_once_and_a_burst_waits = None  # the inherited scenario is not under test here

    def setUp(self):
        self.stamp = [_CAPTURED]
        item = patch.object(options_host, '_selection_stamp', lambda: self.stamp[0])
        item.start()
        self.addCleanup(item.stop)
        super().setUp()

    def _wait_for_context_tick(self):
        for _ in range(40):
            self.app.processEvents()
            self.QtCore.QThread.msleep(20)

    def test_an_empty_click_goes_to_the_target_line_not_the_status(self):
        status = self.dock._foamcad_status
        status.setText('Preview: model unchanged')
        self.stamp[0] = ()  # an empty click: the captured target stays
        self._wait_for_context_tick()
        self.assertEqual(status.text(), 'Preview: model unchanged')
        label = self.dock.findChild(options_host._qt()[2].QLabel, 'FoamCADOptionsTarget')
        self.assertIn('kept', label.text())


class SurfaceQualitySelectionTests(unittest.TestCase):
    """ISSUE-26: Surface Quality keeps the selection it opened on."""

    def test_opening_does_not_clear_the_selection(self):
        tree = ast.parse(_GP7_SOURCE)
        node = next(n for n in tree.body if isinstance(n, ast.ClassDef)
                    and n.name == 'SurfaceQuality')
        self.assertNotIn('clearSelection', ast.get_source_segment(_GP7_SOURCE, node))



class ScaledDefaultTests(unittest.TestCase):
    """P2 #18: familiar values on normal parts, fitted values on small ones."""

    def test_normal_parts_keep_round_defaults(self):
        self.assertEqual(options_host.scaled_default(1.0, 20.0, 0.25), 1.0)   # F03 fillet
        self.assertEqual(options_host.scaled_default(2.0, 8.0, 0.5), 2.0)     # F07 wall
        self.assertEqual(options_host.scaled_default(2.0, 400.0, 0.01), 2.0)  # F03 faces

    def test_small_parts_get_a_rounded_fitting_value(self):
        self.assertEqual(options_host.scaled_default(1.0, 0.02, 0.25), 0.005)          # F33a
        self.assertEqual(options_host.scaled_default(2.0, 1.4142, 0.5), 0.5)           # F09
        self.assertEqual(options_host.scaled_default(2.0, 0.02 * 0.02, 0.01), 2e-6)    # F33a

    def test_unknown_size_keeps_the_nominal(self):
        self.assertEqual(options_host.scaled_default(2.0, None, 0.5), 2.0)
        self.assertEqual(options_host.scaled_default(2.0, 0.0, 0.5), 2.0)

    def test_decimals_show_three_significant_digits(self):
        self.assertEqual(options_host.decimals_for(2.0), 4)
        self.assertEqual(options_host.decimals_for(0.005), 5)
        self.assertEqual(options_host.decimals_for(2e-6), 8)

    def test_shortest_edge_reads_picked_edges_first(self):
        shape = types.SimpleNamespace(Edges=[types.SimpleNamespace(Length=v)
                                             for v in (40.0, 0.02, 30.0)])
        self.assertEqual(commands.shortest_edge(shape), 0.02)
        self.assertEqual(commands.shortest_edge(shape, [1, 3]), 30.0)
        self.assertIsNone(commands.shortest_edge(object()))


class FaceTypeTests(unittest.TestCase):
    """P2 #19: refuse the wrong face type in plain words before opening."""

    def test_wrong_type_is_named(self):
        text = options_host.face_type_problem(['Plane'], ('Cylinder',), 'Pull Radius')
        self.assertEqual(text, 'Pull Radius works on cylindrical faces only; the selection '
                               'includes a planar face. Pick cylindrical faces.')
        self.assertIn('spherical', options_host.face_type_problem(
            ['Sphere'], ('Cylinder',), 'Pull Radius'))
        self.assertIn('cylindrical face', options_host.face_type_problem(
            ['Cylinder', 'Plane'], ('Plane',), 'Offset Face'))

    def test_right_type_passes(self):
        self.assertIsNone(options_host.face_type_problem(['Cylinder'], ('Cylinder',), 'x'))
        self.assertIsNone(options_host.face_type_problem([], ('Plane',), 'x'))

    def test_kinds_come_from_the_surface_class(self):
        class Plane:
            pass
        shape = types.SimpleNamespace(Faces=[types.SimpleNamespace(Surface=Plane())])
        self.assertEqual(commands.surface_kinds(shape, [1, 9]), ['Plane'])

    def test_precheck_runs_before_the_form(self):
        source = _class_source('PullRadius')
        self.assertIn('("Cylinder",)', source)
        self.assertLess(source.index('face_type_problem('), source.index('show_options('))

    def test_offset_face_takes_every_face_type(self):
        # BUG-2442: DIRECT.OFFSET.FACE offsets curved and freeform faces, so Offset Face refuses no face type before
        # the form; what the kernel cannot offset is refused by the operation with the reason.
        self.assertNotIn('face_type_problem(', _class_source('OffsetFace'))


class PanelOptionTests(unittest.TestCase):
    """P2 #20 and #30: what the handlers read is on the panel."""

    def test_measure_refuses_a_third_pick(self):
        self.assertEqual(commands.measure_entities(['A.Face1', 'A.Face2']),
                         ['A.Face1', 'A.Face2'])
        with self.assertRaisesRegex(ValueError, 'one or two picks at a time; 3 are selected'):
            commands.measure_entities(['A.Face1', 'A.Face2', 'A.Face3'])

    def test_profile_is_chosen_by_type_not_order(self):
        body = types.SimpleNamespace(Name='Body', TypeId='Part::Feature')
        sketch = types.SimpleNamespace(Name='Sketch', TypeId='Sketcher::SketchObject')
        self.assertEqual(commands.profile_and_base([body, sketch]), (body, sketch))
        self.assertEqual(commands.profile_and_base([sketch, body]), (body, sketch))
        self.assertEqual(commands.profile_and_base([body]), (None, body))

    def test_revolve_axis_lies_in_the_profile_plane(self):
        sketch = types.SimpleNamespace(TypeId='Sketcher::SketchObject')
        self.assertEqual(commands.revolve_default_axis(sketch), 'V_Axis')

        def planar(x, y, z):
            normal = types.SimpleNamespace(x=x, y=y, z=z)
            face = types.SimpleNamespace(normalAt=lambda u, v: normal)
            return types.SimpleNamespace(TypeId='Part::Feature',
                                         Shape=types.SimpleNamespace(Faces=[face]))
        self.assertEqual(commands.revolve_default_axis(planar(0, 0, 1)), 'X')
        self.assertEqual(commands.revolve_default_axis(planar(1, 0, 0)), 'Y')
        self.assertEqual(commands.revolve_default_axis(object()), 'Z')
        self.assertIn('revolve_default_axis(selection[-1])', _class_source('Revolve'))

    def test_extract_seed_is_sent_only_when_enabled(self):
        mm = lambda v: Quantity(v, 'mm')  # noqa: E731
        values = {'use_seed': False, 'seed_x': mm(1), 'seed_y': mm(2), 'seed_z': mm(3),
                  'leak_max_gap': mm(10.0)}
        self.assertEqual(commands.extract_leak_params(values), {'leak_max_gap': mm(10.0)})
        values['use_seed'] = True
        self.assertEqual(commands.extract_leak_params(values)['seed'], [mm(1), mm(2), mm(3)])

    def test_check_geometry_thresholds_zero_means_automatic(self):
        self.assertEqual(commands.analyze_params({
            'target_size': Quantity(0.0, 'mm'), 'gap': Quantity(0.0, 'mm'),
            'interference': True}), {'interference': True})
        params = commands.analyze_params({
            'target_size': Quantity(2.0, 'mm'), 'gap': Quantity(0.1, 'mm'),
            'interference': False})
        self.assertEqual(sorted(params), ['gap', 'interference', 'target_size'])

    def test_panels_offer_the_handler_fields(self):
        self.assertIn('"stationary_volume", "exclusion_volume"', _class_source('NameVolume'))
        self.assertIn('"keep_through"', _class_source('PrepDefeatureHole'))
        self.assertIn('"Require a closed solid"', _class_source('PrepSew'))
        heal = _class_source('PrepHeal')
        self.assertIn('"tolerance"', heal)
        self.assertIn('"max_deviation"', heal)
        # AFU (BUG-3195): the sketch-region payload (Draft -> taper) is built by commands_direct.sketch_region_params
        self.assertIn('sketch_region_params(values, base)', _class_source('Pull'))
        direct = (Path(__file__).resolve().parents[1] / 'Gui' / 'commands_direct.py').read_text(encoding='utf-8')
        self.assertIn('payload["taper"] = taper', direct[direct.index('def sketch_region_params'):])

    def test_enclosure_names_the_real_button(self):
        source = _class_source('EnclosureBox')
        self.assertNotIn('choose Apply', source)
        self.assertIn('before choosing Done', source)

    def test_a_kept_open_enclosure_waits_for_a_new_pick(self):
        """M7 D-B029-8: it reopened on the model with a default-size preview over the enclosure just made."""
        self.assertIn('dock._foamcad_rearm_after_commit = True', _class_source('EnclosureBox'))


if __name__ == '__main__':
    unittest.main()
