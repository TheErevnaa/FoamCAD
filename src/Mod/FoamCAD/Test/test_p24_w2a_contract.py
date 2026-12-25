# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 2 lane 2-A: the uniform interaction contract (D9) in the shared host, pure rules and wiring.

D9 (owner, 2026-11-19, INTERACTION-CONTRACT.md): a drag fills the value box and never commits (BUG-3017); a click
on empty canvas commits at the box value in every tool (BUG-2967/3029/3089/3096); Esc closes the tool in one press
(BUG-2960/3020); an invalid value is refused with a reason beside the field (BUG-3019/3089/3099); a typed value in
the in-canvas box is taken by a click on the panel (BUG-3018); the wheel over a field scrolls the panel (BUG-2997);
Enter after a tree pick commits (BUG-3028); a card's commit button reads Done and Enter from the view commits it
(BUG-3021); an undo/redo chord is never lost to the action-state timer (BUG-3108) and Ctrl+Shift+Z redoes
(BUG-3092).
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import assembly_card_host, options_host, panel, toolmode  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_GUI = Path(__file__).resolve().parents[1] / 'Gui'
REFUSED = (False, "refused")


def _source(name):
    return (_GUI / name).read_text(encoding='utf-8')


def _body(source, start, end):
    return source[source.index(start):source.index(end, source.index(start))]


class LeaveRulesTests(unittest.TestCase):
    def test_a_drag_release_never_commits(self):  # BUG-3017
        for auto in (True, False):
            for routed in (True, False):
                self.assertEqual(options_host.leave_action('drag_release', auto_apply=auto, pending=True,
                                                           routed=routed), 'keep')

    def test_an_empty_canvas_click_commits_in_every_tool(self):  # BUG-2967/3029/3089/3096
        for auto in (True, False):
            for routed in (True, False):
                self.assertEqual(options_host.leave_action('empty_click', auto_apply=auto, pending=True,
                                                           routed=routed), 'commit')
            self.assertEqual(options_host.leave_action('empty_click', auto_apply=auto, pending=True,
                                                       gate=REFUSED), 'refuse')
            self.assertEqual(options_host.leave_action('empty_click', auto_apply=auto, pending=False), 'none')

    def test_explicit_and_switch_rules_are_unchanged(self):
        leave = options_host.leave_action
        self.assertEqual(leave('enter', auto_apply=False, pending=False), 'commit')
        self.assertEqual(leave('tool_switch', auto_apply=False, pending=True), 'notice')
        self.assertEqual(leave('document_switch', auto_apply=True, pending=True), 'notice')
        self.assertEqual(leave('empty_click', auto_apply=True, pending=True, in_flight=True), 'busy')

    def test_a_click_is_a_press_and_release_in_the_same_place(self):
        self.assertTrue(options_host.is_canvas_click((10, 10), (10, 10)))
        self.assertTrue(options_host.is_canvas_click((10, 10), (14, 6)))
        self.assertFalse(options_host.is_canvas_click((10, 10), (15, 10)))  # an orbit or a handle drag
        self.assertFalse(options_host.is_canvas_click((10, 10), (10, 30)))


class CanvasLabelKeyTests(unittest.TestCase):
    """Lane 2-B labels (FoamCADCanvasLabel_<field>) own their keys as the floating pill does."""

    def test_names(self):
        self.assertTrue(toolmode.is_canvas_box("FoamCADFloatingPill"))
        self.assertTrue(toolmode.is_canvas_box("FoamCADCanvasLabel_distance"))
        self.assertFalse(toolmode.is_canvas_box("FoamCADOptionsDock"))
        self.assertFalse(toolmode.is_canvas_box(None))

    def test_used_in_the_key_routes(self):
        src = _source('toolmode.py')
        self.assertEqual(src.count('canvas_box_has_keys(QtWidgets)'), 5)  # the def and 4 routes (BUG-4266: view value keys)
        self.assertIn('is_canvas_box(w.objectName()) and w.isAncestorOf(focus)', src)


class EscapeTests(unittest.TestCase):
    def test_escape_owner_is_popup_modal_or_tool(self):  # BUG-2960/3020
        self.assertEqual(toolmode.ESCAPE_ORDER, ('popup', 'modal', 'drag', 'tool'))
        self.assertEqual(toolmode.escape_owner(field_edit=True), 'tool')
        self.assertEqual(toolmode.escape_owner(pending=True, dragging=True), 'drag')  # BUG-4419
        self.assertEqual(toolmode.escape_owner(popup=True, field_edit=True), 'popup')

    def test_the_form_escape_closes_the_tool_in_one_press(self):
        escape = _body(_source('options_host.py'), '    def escape():', '    def rerun(')
        self.assertIn('closed_by_user()', escape)  # drops the last commit's report, then close_options()
        self.assertIn('lifecycle.disarm("Esc")', escape)
        for layer in ('return "field"', 'return "pending"'):
            self.assertNotIn(layer, escape)  # no layer before the tool but a running drag (BUG-4419)

    def test_a_stock_draft_tool_still_running_after_esc_is_ended(self):  # BUG-2773
        self.assertTrue(toolmode.draft_escape_ends(True, True))
        self.assertFalse(toolmode.draft_escape_ends(True, False))   # Draft ended it and another one started
        self.assertFalse(toolmode.draft_escape_ends(False, False))  # Draft's own Esc ended it
        filt = _body(_source('toolmode.py'), '    class ToolKeyFilter(QtCore.QObject):', '    from . import event_dispatch')
        self.assertIn('_draft_escape(watched, event)', filt)

    def test_esc_in_the_view_with_nothing_open_clears_the_selection(self):  # BUG-3615
        base = dict(escape=True, modifiers=False, in_view=True, popup=False, modal=False, task_open=False,
                    editing=False, draft_running=False, selected=True)
        self.assertTrue(toolmode.escape_clears_selection(**base))
        for owner in ('popup', 'modal', 'task_open', 'editing', 'draft_running', 'modifiers'):
            self.assertFalse(toolmode.escape_clears_selection(**dict(base, **{owner: True})), owner)
        self.assertFalse(toolmode.escape_clears_selection(**dict(base, in_view=False)))
        self.assertFalse(toolmode.escape_clears_selection(**dict(base, selected=False)))
        filt = _body(_source('toolmode.py'), '    class ToolKeyFilter(QtCore.QObject):', '    from . import event_dispatch')
        self.assertIn('_clear_selection_escape(watched, event)', filt)

    def test_a_card_field_esc_goes_on_to_the_card(self):
        card = _body(_source('assembly_card_host.py'), 'class _EscapeRevert:', 'def adopt(')
        self.assertNotIn('return True', card)


class InvalidValueTests(unittest.TestCase):
    def test_a_refused_key_says_why(self):  # BUG-3019
        self.assertIn('not part of a value', options_host.typed_problem('a', 'length'))
        self.assertIn('whole number', options_host.typed_problem('x', 'int'))
        for text in ('1', '.', '-', '', '12'):
            self.assertEqual(options_host.typed_problem(text, 'length'), '', text)

    def test_the_host_marks_bad_text_on_leaving_and_while_typing(self):
        host = _source('options_host.py')
        self.assertIn('QtCore.QEvent.FocusOut, QtCore.QEvent.Wheel', host)
        interaction = _body(host, '    def field_interaction(watched, event):', '    typed_check = ')
        self.assertIn('mark_field_error(name, reason, focus=False)', interaction)
        self.assertIn('check_typed(w, before, t)', interaction)

    def test_a_marked_field_blocks_the_commit(self):  # BUG-3089/3099
        apply = _body(_source('options_host.py'), '    def apply_values(after=None):', '    def finish_apply(')
        self.assertLess(apply.index('if field_notes:'), apply.index('result = run(apply)'))


class Round3Tests(unittest.TestCase):
    def test_a_value_outside_the_range_is_refused_with_a_reason(self):  # BUG-3089: radius 0, minimum 0.0001
        self.assertIn('below', options_host.range_problem(0.0, 0.0001, 1e6))
        self.assertIn('above', options_host.range_problem(2e6, 0.0001, 1e6))
        self.assertEqual(options_host.range_problem(9.0, 0.0001, 1e6), '')
        self.assertEqual(options_host.range_problem(0.0001, 0.0001, 1e6), '')
        spin = _body(_source('options_host.py'), 'def _expression_spin_box(kind):', '    _SPIN_CLASSES[kind] =')
        self.assertEqual(spin.count('range_problem('), 2)  # the validator and the field's reason

    def test_listed_picks_are_the_input_of_a_pick_list_tool(self):  # BUG-3029
        model = types.SimpleNamespace(rows={'edges': [{'ref': 'Pq.Edge1'}], 'faces': []})
        self.assertTrue(options_host.listed_picks(types.SimpleNamespace(_foamcad_picks=(model, None))))
        model.rows = {'edges': [], 'faces': []}
        self.assertFalse(options_host.listed_picks(types.SimpleNamespace(_foamcad_picks=(model, None))))
        self.assertFalse(options_host.listed_picks(types.SimpleNamespace()))  # a tool without pick lists
        leave = _body(_source('options_host.py'), '    def leave(reason):', '        action = leave_action(')
        self.assertIn('reason == "empty_click" and listed_picks(dock)', leave)
        click = _body(_source('options_host.py'), '    def empty_canvas_click(point, stamp, sheet=False):', '    def canvas_mouse(')
        # only a pick-list tool takes the click that cleared the selection (Measure reads the live selection)
        self.assertIn('not (follows_selection and listed_picks(dock))', click)

    def test_a_press_on_the_arrow_in_sketch_edit_is_the_arrows(self):  # BUG-3106
        man = _source('manipulator.py')
        ns = {}
        exec(_body(man, 'def segment_distance(', 'def _log_unbound(') , ns)  # noqa: S102 - pure helper
        self.assertAlmostEqual(ns['segment_distance']((5, 3), (0, 0), (10, 0)), 3.0)
        self.assertAlmostEqual(ns['segment_distance']((-4, 3), (0, 0), (10, 0)), 5.0)  # beyond an end
        self.assertAlmostEqual(ns['segment_distance']((1, 1), (0, 0), (0, 0)), 2 ** 0.5)  # a point
        self.assertIn('def under_press(self, point):', man)
        host = _source('options_host.py')
        press = _body(host, '    def sketch_handle_press(watched, pos, release=False):', '    def canvas_mouse(')
        self.assertIn("'Sketcher::SketchObject'", press)
        self.assertIn('FoamGui.Selection.clearPreselection()', press)
        mouse = _body(host, '    def canvas_mouse(', 'QtCore.QTimer.singleShot(80')
        self.assertIn('sketch_handle_press(watched, pos)', mouse)
        self.assertIn('sketch_handle_press(watched, pos, release=True)', mouse)  # the release of the drag too
        self.assertIn("if getattr(h, 'moving', False):", press)


class PanelTests(unittest.TestCase):
    def test_the_wheel_over_an_unfocused_field_scrolls_the_panel(self):  # BUG-2997
        interaction = _body(_source('options_host.py'), '    def field_interaction(watched, event):',
                            '    typed_check = ')
        self.assertIn('sendEvent(scroll.verticalScrollBar(), event)', interaction)

    def test_a_panel_click_takes_the_canvas_box_text(self):  # BUG-3018
        host = _source('options_host.py')
        press = _body(host, '    def panel_press(_watched, event):', '    dock._foamcad_panel_press')
        self.assertIn('pill.take_typed_text()', press)  # BUG-4187: applies the text, or notes a typed default
        self.assertIn('for owner in (body, container):', host)

    def test_an_empty_click_without_a_selection_change_is_seen(self):  # BUG-3029/3096
        host = _source('options_host.py')
        click = _body(host, '    def empty_canvas_click(point, stamp, sheet=False):', '    def canvas_mouse(')
        self.assertIn('leave("empty_click")', click)
        self.assertIn('if picking[0] is None and _selection_stamp() != stamp:', click)
        self.assertIn('stop_picking()', click)


class CardTests(unittest.TestCase):
    def test_the_commit_button_reads_done_with_the_verb_as_tooltip(self):  # BUG-3021
        self.assertEqual(assembly_card_host.commit_wording('Mate'), ('Done', 'Mate'))
        self.assertEqual(assembly_card_host.commit_wording('&Place'), ('Done', 'Place'))
        self.assertEqual(assembly_card_host.commit_wording('OK'), ('Done', ''))
        self.assertEqual(assembly_card_host.commit_wording(''), ('Done', ''))

    def test_no_open_card_commits_nothing(self):
        assembly_card_host._OPEN[:] = []
        self.assertIsNone(assembly_card_host.open_card())
        self.assertFalse(assembly_card_host.commit_open_card())

    def test_an_empty_canvas_click_commits_the_card(self):  # D9 C03 for cards
        host = _source('assembly_card_host.py')
        click = _body(host, 'def card_canvas_click(dialog):', 'def adopt(')
        self.assertIn('canvas_commit_card(dialog)', click)  # W7-X4 BUG-3384: stays open, commits after an edit
        self.assertIn('commit_open_card()', _body(host, 'def canvas_commit_card(', 'def close_open_card('))
        self.assertIn('ActiveView.getObjectsInfo(point)', click)
        self.assertIn('card_canvas_click(dialog)', _body(host, 'def adopt(', 'dialog.finished.connect('))

    def test_a_refused_card_key_is_explained(self):  # D9 C11 for cards
        host = _source('assembly_card_host.py')
        self.assertIn('typed_problem(', _body(host, '    def refused_key(', 'def card_canvas_click('))

    def test_view_enter_falls_through_to_an_open_card(self):
        commit = _body(_source('toolmode.py'), 'def _commit_open_options(watched, event):', 'def _commit_open_card(')
        self.assertIn('return _commit_open_card(QtWidgets)', commit)


class CardActivationTests(unittest.TestCase):
    """BUG-3209: when another window took FoamCAD's activation and it came back, the open adopted card -- not the
    main window -- gets it back, and Esc with the main window holding the keyboard closes the card (as Enter
    commits it, BUG-3021)."""

    class Card:
        def __init__(self, doc="Asm1", visible=True):
            self._foamcad_doc, self.visible, self.rejected = doc, visible, 0

        def isVisible(self):
            return self.visible

        def reject(self):
            self.rejected += 1

    def setUp(self):
        self.saved = list(assembly_card_host._OPEN)
        self.addCleanup(lambda: assembly_card_host._OPEN.__setitem__(slice(None), self.saved))

    def test_close_open_card_rejects_the_newest_visible_card_once(self):
        from unittest import mock
        older, newest, hidden = self.Card(), self.Card(), self.Card(visible=False)
        assembly_card_host._OPEN[:] = [older, newest, hidden]
        with mock.patch.object(assembly_card_host, '_documents', return_value=("Asm1", {"Asm1"})):
            self.assertTrue(assembly_card_host.close_open_card())
        self.assertEqual((older.rejected, newest.rejected, hidden.rejected), (0, 1, 0))
        assembly_card_host._OPEN[:] = []
        with mock.patch.object(assembly_card_host, '_documents', return_value=("Asm1", {"Asm1"})):
            self.assertFalse(assembly_card_host.close_open_card())

    def test_the_guard_activates_the_open_card_before_the_main_window(self):
        window, card = object(), object()
        self.assertIs(options_host.activation_target(window, card), card)
        self.assertIs(options_host.activation_target(window, None), window)
        settle = _body(_source('options_host.py'), 'def _settle_active_window():', '_ACTIVATION_GUARD = [None]')
        self.assertIn('activation_target(window, _open_card()).activateWindow()', settle)

    def test_the_guard_leaves_the_keyboard_alone_while_another_app_is_in_front(self):  # W7-X32, BUG-3509
        takes = options_host.view_takes_keyboard
        self.assertTrue(takes(True, None, False))
        self.assertFalse(takes(False, None, False))  # inactive: the window keeps the field it remembers
        self.assertFalse(takes(True, object(), False))
        self.assertFalse(takes(True, None, True))
        settle = _body(_source('options_host.py'), 'def _settle_active_window():', '_ACTIVATION_GUARD = [None]')
        self.assertIn('if view_takes_keyboard(active, app.focusWidget(), modal):', settle)

    def test_the_guard_completes_an_activation_qt_missed(self):
        """W7-X38 (BUG-3517): in front for Windows, no active window for Qt: the guard tells Qt."""
        missed = options_host.qt_missed_activation
        self.assertTrue(missed(True, None, False))
        self.assertFalse(missed(False, None, False))     # another application in front: left alone (BUG-3509)
        self.assertFalse(missed(True, object(), False))  # healthy
        self.assertFalse(missed(True, None, True))       # a dialog or popup owns the keyboard
        settle = _body(_source('options_host.py'), 'def _settle_active_window():', '_ACTIVATION_GUARD = [None]')
        self.assertIn('if qt_missed_activation(window.isActiveWindow(), app.activeWindow(), modal):', settle)
        self.assertIn('QtWidgets.QApplication.setActiveWindow(window)', settle)

    def test_esc_in_the_main_window_closes_an_open_card(self):
        closes = toolmode.escape_closes_card
        self.assertTrue(closes(escape=True, popup=False, modal=False, options_open=False, in_main=True,
                               editing=False))
        for blocker in ('popup', 'modal', 'options_open', 'editing'):
            args = dict(escape=True, popup=False, modal=False, options_open=False, in_main=True, editing=False)
            args[blocker] = True
            self.assertFalse(closes(**args), blocker)
        self.assertFalse(closes(escape=True, popup=False, modal=False, options_open=False, in_main=False,
                                editing=False))  # the card's own window handles its Esc
        self.assertFalse(closes(escape=False, popup=False, modal=False, options_open=False, in_main=True,
                                editing=False))
        source = _source('toolmode.py')
        self.assertIn('return _commit_open_options(watched, event) or _close_open_card(watched, event)', source)
        self.assertIn('assembly_card_host.close_open_card()', _body(source, 'def _close_open_card(', '\n\n\n'))


class CardScopeTests(unittest.TestCase):
    def test_a_card_of_a_closed_document_is_stale(self):
        scope = assembly_card_host.card_scope
        self.assertEqual(scope("Asm1", "Asm1", {"Asm1"}), "current")
        self.assertEqual(scope("", "Asm1", {"Asm1"}), "current")
        self.assertEqual(scope("Asm1", "Box2", {"Asm1", "Box2"}), "other")
        self.assertEqual(scope("Asm1", "Box2", {"Box2"}), "stale")

    def test_open_card_skips_other_documents_and_closes_stale_cards(self):
        body = _body(_source('assembly_card_host.py'), 'def open_card():', 'def commit_open_card():')
        self.assertIn('dialog.reject()', body)
        self.assertIn('dialog._foamcad_doc = _documents()[0]', _source('assembly_card_host.py'))

    def test_a_card_closes_when_its_document_closes(self):  # BUG-3136
        class Card:
            def __init__(self, doc):
                self._foamcad_doc, self.rejected = doc, False

            def reject(self):
                self.rejected = True

        mine, other = Card("Asm1"), Card("Box2")
        self.assertEqual(assembly_card_host.cards_of("Asm1", [mine, other]), [mine])
        self.assertEqual(assembly_card_host.cards_of("", [Card("")]), [])
        saved = list(assembly_card_host._OPEN)
        assembly_card_host._OPEN[:] = [mine, other]
        try:
            assembly_card_host._CloseWithDocument().slotDeletedDocument(types.SimpleNamespace(Name="Asm1"))
        finally:
            assembly_card_host._OPEN[:] = saved
        self.assertEqual((mine.rejected, other.rejected), (True, False))
        self.assertIn('_watch_documents()', _body(_source('assembly_card_host.py'), 'def adopt(', 'def finished('))


class ViewActivationTests(unittest.TestCase):
    def test_a_view_does_not_take_the_keyboard_back_from_a_panel_field(self):  # BUG-3115
        keep = toolmode.view_activation_keeps_field
        self.assertTrue(keep(True, True, True))     # the view took it on re-activation: give it back
        self.assertFalse(keep(True, True, False))   # the user moved it elsewhere: left alone
        self.assertFalse(keep(False, True, True))   # not active again yet
        self.assertFalse(keep(True, False, True))   # the field is gone

    def test_a_missed_deactivation_still_guards_the_field(self):  # W7-X32, BUG-3509
        field, child = object(), object()
        self.assertIs(toolmode.activation_field(field, child), field)  # held at the deactivation
        self.assertIs(toolmode.activation_field(None, child), child)   # the blip was seen as an activation only
        self.assertIsNone(toolmode.activation_field(None, None))       # focus in a view or nowhere: nothing
        self.assertIn('activation_field(self.held, child if outside else None)', _source('toolmode.py'))

    def test_another_tools_command_ends_the_armed_tool(self):  # W7-X32b, BUG-3514
        replaces = toolmode.replaces_armed
        self.assertTrue(replaces("FoamCAD_Rib", "FoamCAD_Dome"))   # Dome refuses or opens: Rib ends either way
        self.assertFalse(replaces("FoamCAD_Rib", "FoamCAD_Rib"))   # the armed tool's own re-fire
        self.assertFalse(replaces("", "FoamCAD_Dome"))             # nothing armed
        self.assertFalse(replaces("FoamCAD_Rib", ""))              # a command that cannot be named
        self.assertTrue(toolmode.opens_form("FoamCAD_Dome"))       # armed Dome opens its form on the face pick
        body = _body(_source('toolmode.py'), 'def end_replaced_tool(command):', 'def install_tool_mode():')
        self.assertIn('_dispose_existing()', body)
        self.assertIn('disarm("%s started" % command, close_options=False)', body)
        selected = _body(_source('commands.py'), 'class _SelectionCommand(_FoamCADCommand):', 'class Revolve(')
        self.assertIn('_end_replaced_tool(self)', selected.split('selection = FoamGui.Selection.getSelection()')[0])

    def test_the_keeper_watches_activation_changes(self):
        src = _source('toolmode.py')
        self.assertIn('(QtCore.QEvent.ActivationChange,)', src)
        self.assertIn('field.setFocus(QtCore.Qt.ActiveWindowFocusReason)', src)
        self.assertTrue(callable(getattr(toolmode, '_ViewActivationKeeper', None)))


class KeepOpenTests(unittest.TestCase):
    def test_a_tool_stays_open_only_when_double_clicked(self):  # OD-1 (owner 2026-12-19) replaces D9 C14
        try:
            for stays in (False, True):
                options_host._STAYS_OPEN[0] = stays
                self.assertEqual(options_host.keep_open_default("FoamCAD_PrepFillFaces", False), stays)
                self.assertEqual(options_host.keep_open_default("FoamCAD_Camera", True), stays)
            options_host.remember_keep_open(False)  # the box changed by hand holds for the reopened form
            self.assertFalse(options_host.keep_open_default("FoamCAD_Pull", False))
        finally:
            options_host._STAYS_OPEN[0] = False
        ribbon = _source('ribbon.py')
        self.assertIn('return _launch(name, False)', ribbon)
        self.assertIn('QtCore.QEvent.MouseButtonDblClick', ribbon)
        self.assertIn('_launch(name, True)', ribbon)
        self.assertIn("_STAYS_OPEN[0] = False  # OD-1: Esc", _source('options_host.py'))


class ToolDockTests(unittest.TestCase):
    def test_esc_and_enter_in_a_tool_dock(self):  # BUG-2869/2993/2967
        key = toolmode.tool_dock_key
        for where in ('dock', 'view', 'tree'):
            self.assertEqual(key('escape', where=where), 'escape')
            self.assertEqual(key('enter', where=where), 'commit')
        self.assertEqual(key('escape', where=''), '')                       # a key elsewhere is left alone
        self.assertEqual(key('escape', where='ribbon'), 'escape')           # BUG-3154: focus left on the ribbon
        self.assertEqual(key('enter', where='ribbon'), '')                  # a ribbon button keeps its Enter
        self.assertEqual(key('escape', where='dock', popup=True), '')       # a popup takes its own Esc
        self.assertEqual(key('enter', where='dock', modal=True), '')
        self.assertEqual(key('escape', where='view', options_open=True), '')  # the Options form's own layer
        self.assertEqual(key('enter', where='view', modifiers=True), '')
        self.assertEqual(key('tab', where='dock'), '')

    def test_the_tool_docks_and_their_commit_button(self):
        self.assertIn('FoamCADAssemblyPlace', panel.TOOL_DOCKS)
        self.assertNotIn('FoamCADNamedRegions', panel.TOOL_DOCKS)  # a standing panel is not closed by Esc
        self.assertEqual(panel.commit_button_text(['Preview', '&Done']), 1)
        self.assertEqual(panel.commit_button_text(['Use current anchor position', 'Create']), 1)
        self.assertIsNone(panel.commit_button_text(['Preview', 'Close']))

    def test_the_key_filter_routes_tool_dock_keys_when_nothing_is_armed(self):
        filt = _body(_source('toolmode.py'), '    class ToolKeyFilter(QtCore.QObject):', '    from . import event_dispatch')
        self.assertIn('if _ARMED[0] is None and _tool_dock_key(', filt)

    def test_the_creation_panel_reads_done_and_cancel(self):  # D9 buttons
        self.assertIn('frame.buttons("Done", "Cancel")', _source('panel.py'))


class KeyTests(unittest.TestCase):
    def test_tree_enter_commits_the_open_form(self):  # BUG-3028
        commit = _body(_source('toolmode.py'), 'def _commit_open_options(watched, event):', 'def _commit_open_card(')
        self.assertIn('delete_key_surface(_class_chain(watched)) not in ("tree", "page")', commit)
        self.assertEqual(toolmode.delete_key_surface(['QWidget', 'Gui::TreeWidget']), 'tree')

    def test_undo_redo_chords(self):  # BUG-3092
        chord = toolmode.undo_redo_command
        self.assertEqual(chord('Z', ctrl=True), 'Std_Undo')
        self.assertEqual(chord('Y', ctrl=True), 'Std_Redo')
        self.assertEqual(chord('Z', ctrl=True, shift=True), 'Std_Redo')
        self.assertEqual(chord('Z'), '')
        self.assertEqual(chord('Y', ctrl=True, shift=True), '')
        self.assertEqual(chord('Z', ctrl=True, alt=True), '')

    def test_a_stale_disabled_action_does_not_drop_the_chord(self):  # BUG-3108
        fires = toolmode.stock_shortcut_fires
        self.assertTrue(fires(True, True, True))       # stock shortcut, enabled: Qt runs it
        self.assertFalse(fires(True, False, True))     # active but the action is still disabled: FoamCAD runs it
        self.assertFalse(fires(True, True, False))     # Ctrl+Shift+Z is not the stock chord: FoamCAD runs it
        self.assertTrue(fires(False, False, True))     # nothing to redo: left alone

    def test_a_field_with_no_history_passes_undo_to_the_document(self):  # BUG-3515
        keeps = toolmode.field_keeps_chord
        self.assertTrue(keeps('Std_Undo', True, False))     # typed text: Ctrl+Z undoes the typing
        self.assertFalse(keeps('Std_Undo', False, True))    # freshly reopened field: Ctrl+Z undoes the commit
        self.assertTrue(keeps('Std_Redo', False, True))
        self.assertFalse(keeps('Std_Redo', True, False))
        body = _body(_source('toolmode.py'), 'def _undo_redo_key(', 'def _flag(')
        self.assertIn('field_keeps_chord(name, *_field_history(focus, QtWidgets))', body)
        self.assertIn('if not text_field and stock_shortcut_fires(active, enabled, stock):', body)

    def test_a_two_pick_tool_adds_a_plain_second_click(self):  # BUG-2999
        greedy = toolmode.greedy_picking
        self.assertTrue(greedy(2, 0))
        self.assertTrue(greedy(2, 1))
        self.assertFalse(greedy(2, 2))   # ready: a plain click replaces again
        self.assertFalse(greedy(1, 0))   # one-pick tools keep the normal style
        source = _source('toolmode.py')
        self.assertIn('_sync_greedy(mode, len(picks))', _body(source, 'def selection_changed():', 'def greedy_picking('))
        self.assertIn('_sync_greedy(None, 0)', _body(source, 'def disarm(', 'def fire('))

    def test_the_key_filter_sees_undo_redo_first(self):
        source = _source('toolmode.py')
        filt = _body(source, '    class ToolKeyFilter(QtCore.QObject):', '    from . import event_dispatch')
        self.assertLess(filt.index('_undo_redo_key('), filt.index('_run_tool_key('))


class Round2Tests(unittest.TestCase):
    """Lane 2-A round 2 (BUG-3148, BUG-3149)."""

    def test_an_empty_click_takes_a_changed_setting_as_the_edit(self):  # BUG-3148
        field = options_host.OptionField
        stitch = (field("tolerance", "Tolerance", "length", 0.01), field("name", "Name", "text", ""),
                  field("mode", "Mode", "choice", "A", ("A", "B")), field("faces", "Faces", "pick", ""))
        self.assertFalse(options_host.has_pending_value(stitch, {"name"}))  # next pick, tool switch: unchanged
        self.assertTrue(options_host.has_pending_value(stitch, {"name"}, any_setting=True))
        # BUG-4187 (ruling Q-A2 (b)): Tolerance is a value field, so a changed Mode alone is not the edit
        self.assertFalse(options_host.has_pending_value(stitch, {"mode"}, any_setting=True))
        self.assertTrue(options_host.has_pending_value(stitch[1:], {"mode"}, any_setting=True))
        self.assertFalse(options_host.has_pending_value(stitch, {"faces"}, any_setting=True))
        self.assertFalse(options_host.has_pending_value(stitch, set(), any_setting=True))
        leave = _body(_source('options_host.py'), '    def leave(reason):', '    def escape():')
        self.assertIn('any_setting=reason == "empty_click" and gate[0]', leave)

    def test_the_typed_check_clears_only_its_own_note(self):  # BUG-3149
        host = _source('options_host.py')
        check = _body(host, '    def check_expression():', '    typed_check.timeout.connect(')
        self.assertIn('elif name in typed_notes:', check)
        mark = _body(host, '    def mark_field_error(', '    def changed_fields():')
        self.assertIn('typed_notes.add(name) if typed else typed_notes.discard(name)', mark)
        self.assertIn('typed=True', _body(host, '    def check_typed(', '    def check_expression():'))


if __name__ == '__main__':
    unittest.main()
