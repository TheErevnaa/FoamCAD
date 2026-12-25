# SPDX-License-Identifier: LGPL-2.1-or-later
"""The outgoing options dock must not own the next tool's state."""

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
from pathlib import Path
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import manipulator, options_host, toolmode
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Dock:
    def __init__(self):
        self.events = []
        self._foamcad_replacing = False

    def close(self):
        self.events.append(('close', self._foamcad_replacing))
        if not self._foamcad_replacing:
            toolmode.disarm('Options closed', close_options=False)

    def setParent(self, parent):
        self.events.append(('setParent', parent))

    def deleteLater(self):
        self.events.append(('deleteLater',))


class OptionsLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.prior = toolmode._ARMED[0]
        self.prior_tool = options_host._ACTIVE_TOOL[0]
        toolmode._ARMED[0] = None
        options_host._ACTIVE_TOOL[0] = ''
        window = patch.object(options_host.FoamGui, 'getMainWindow', lambda: None, create=True)
        window.start()
        self.addCleanup(window.stop)

    def tearDown(self):
        toolmode._ARMED[0] = self.prior
        options_host._ACTIVE_TOOL[0] = self.prior_tool

    def test_dispose_marks_replacement_before_close(self):
        old = _Dock()
        options_host._ACTIVE_TOOL[0] = 'Pull'
        with patch.object(options_host, '_find', return_value=old):
            options_host._dispose_existing()
        self.assertEqual(old.events, [
            ('close', True), ('setParent', None), ('deleteLater',),
        ])
        self.assertEqual(options_host.active_tool(), '')

    def test_tool_transition_preserves_new_armed_mode(self):
        old = _Dock()
        toolmode._ARMED[0] = toolmode.mode_for('FoamCAD_Pull')
        options_host._ACTIVE_TOOL[0] = 'Pull'
        console = types.SimpleNamespace(PrintMessage=lambda *_: None)
        with (
            patch.object(options_host, '_find', return_value=old),
            patch.object(toolmode, '_install_filter'),
            patch.object(toolmode, '_observe'),
            patch.object(toolmode, '_statusbar') as status,
            patch.object(toolmode, '_guides') as guides,
            patch.object(toolmode, '_picks', return_value=[]),
            patch.object(toolmode, 'has_options', return_value=False),
            patch.object(sys.modules['FoamApp'], 'Console', console, create=True),
        ):
            status.return_value.selection_filter.return_value = 'Smart'
            guides.return_value.GUIDES = {}
            mode = toolmode.arm('FoamCAD_MoveFace')
        self.assertIs(toolmode.armed(), mode)
        self.assertEqual(mode.tool_id, 'Move')
        self.assertEqual(old.events[0], ('close', True))

    def test_escape_disarms_and_retires_form(self):
        old = _Dock()
        toolmode._ARMED[0] = toolmode.mode_for('FoamCAD_MoveFace')
        options_host._ACTIVE_TOOL[0] = 'Move'
        console = types.SimpleNamespace(PrintMessage=lambda *_: None)
        with (
            patch.object(options_host, '_find', return_value=old),
            patch.object(toolmode, '_statusbar'),
            patch.object(toolmode, '_guides'),
            patch.object(sys.modules['FoamApp'], 'Console', console, create=True),
        ):
            toolmode.disarm('Esc')
        self.assertIsNone(toolmode.armed())
        self.assertEqual(options_host.active_tool(), '')
        self.assertEqual(old.events[0], ('close', True))

    def test_selection_stamp_identifies_object_and_subelement(self):
        selection = types.SimpleNamespace(getSelectionEx=lambda: [
            types.SimpleNamespace(DocumentName='Doc', ObjectName='A', SubElementNames=['Face1'])
        ])
        with patch.object(sys.modules['FoamGui'], 'Selection', selection, create=True):
            before = options_host._selection_stamp()
            selection.getSelectionEx = lambda: [
                types.SimpleNamespace(DocumentName='Doc', ObjectName='B', SubElementNames=['Face1'])
            ]
            self.assertNotEqual(options_host._selection_stamp(), before)
            selection.getSelectionEx = lambda: [
                types.SimpleNamespace(DocumentName='Doc', ObjectName='A', SubElementNames=['Face2'])
            ]
            self.assertNotEqual(options_host._selection_stamp(), before)


class PillFilterReleaseTests(unittest.TestCase):
    def test_pill_filters_share_one_class_and_hold_the_pill_weakly(self):
        # A filter class defined per pill is held by Shiboken for the session
        # and its closure pinned every handle, dock and OptionField.
        import gc
        from Gui import manipulator

        class _QObject:
            def __init__(self, parent=None):
                self.parent = parent

        class _Pill:
            def _key_event(self, event):
                return event == 'enter'

        qtcore = types.SimpleNamespace(QObject=_QObject)
        pill = _Pill()
        with patch.object(manipulator, '_PILL_FILTER', None):
            first = manipulator._pill_filter(qtcore, pill, '_key_event', None)
            second = manipulator._pill_filter(qtcore, _Pill(), '_key_event', None)
            self.assertIs(type(first), type(second))
            self.assertTrue(first.eventFilter(None, 'enter'))
            del pill
            gc.collect()
            self.assertFalse(first.eventFilter(None, 'enter'))


class LifecycleContractTests(unittest.TestCase):
    """C2-host: the pure rules of PLAN-015 section 8.1 (toolmode, no Qt)."""

    def test_escape_closes_the_tool_in_one_press(self):
        # D9 (BUG-2960/3020): popup and modal keep their Esc; typed text and a pending value go with the tool in
        # the same press. BUG-4419: a running drag is cancelled alone first.
        self.assertEqual(toolmode.ESCAPE_ORDER, ("popup", "modal", "drag", "tool"))
        self.assertEqual(toolmode.escape_owner(popup=True, modal=True, tool_open=True), 'popup')
        self.assertEqual(toolmode.escape_owner(modal=True, field_edit=True, tool_open=True), 'modal')
        for flag in ('field_edit', 'pending', 'tool_open'):
            self.assertEqual(toolmode.escape_owner(**{flag: True}), 'tool', flag)
        self.assertEqual(toolmode.escape_owner(dragging=True, tool_open=True), 'drag')
        self.assertEqual(toolmode.escape_owner(), '')

    def test_enter_goes_to_first_owner_and_tool_only_when_free(self):
        self.assertEqual(toolmode.enter_owner(popup=True, tool_open=True), 'popup')
        self.assertEqual(toolmode.enter_owner(modal=True, pill=True, tool_open=True), 'modal')
        self.assertEqual(toolmode.enter_owner(pill=True, focus='text', tool_open=True), 'pill')
        self.assertEqual(toolmode.enter_owner(focus='button', tool_open=True), 'button')
        self.assertEqual(toolmode.enter_owner(focus='text', tool_open=True), 'field')
        self.assertEqual(toolmode.enter_owner(focus='canvas', tool_open=True), 'tool')
        self.assertEqual(toolmode.enter_owner(focus='canvas'), '')

    def test_failed_or_stale_preview_cannot_commit(self):
        gate = toolmode.commit_gate
        for state in (toolmode.PREVIEW_NONE, toolmode.PREVIEW_PENDING, toolmode.PREVIEW_READY):
            self.assertTrue(gate(state)[0], state)
        for state in (toolmode.PREVIEW_ERROR, toolmode.PREVIEW_STALE):
            allowed, reason = gate(state)
            self.assertFalse(allowed, state)
            self.assertTrue(reason)
        # a tool without a preview has no preview state to fail
        self.assertTrue(gate(toolmode.PREVIEW_ERROR, has_preview=False)[0])
        # Enter + OK in one turn is one commit
        self.assertFalse(gate(toolmode.PREVIEW_READY, in_flight=True)[0])

    def test_preview_state_follows_lifecycle_status(self):
        for status, state in (('RUNNING', 'pending'), ('CANCELLED', 'pending'),
                              ('FAILED', 'error'), ('ROLLED_BACK', 'error'),
                              ('PLANNED', 'ready'), ('PREVIEW_SKIPPED_BY_POLICY', 'ready')):
            self.assertEqual(toolmode.preview_state_for(status), state, status)
        self.assertEqual(toolmode.preview_state_for(types.SimpleNamespace(value='FAILED')), 'error')

    def test_hints_never_replace_a_blocking_preview_state(self):
        self.assertFalse(toolmode.hint_allowed(toolmode.PREVIEW_ERROR))
        self.assertFalse(toolmode.hint_allowed(toolmode.PREVIEW_STALE))
        self.assertTrue(toolmode.hint_allowed(toolmode.PREVIEW_READY))

    def test_typing_guard_leaves_keys_to_text_dialogs_and_popups(self):
        self.assertTrue(toolmode.tool_key_blocked(focus_text=True))
        self.assertTrue(toolmode.tool_key_blocked(modal=True))
        self.assertTrue(toolmode.tool_key_blocked(popup=True))
        self.assertTrue(toolmode.tool_key_blocked(pill=True))
        self.assertTrue(toolmode.tool_key_blocked(editing=True))
        self.assertFalse(toolmode.tool_key_blocked())

    def test_phases_and_states_are_the_documented_vocabulary(self):
        self.assertEqual(toolmode.PHASES, ('idle', 'targeting', 'editing'))
        self.assertEqual(toolmode.PREVIEW_STATES, ('none', 'pending', 'ready', 'error', 'stale'))


class CommitModelTests(unittest.TestCase):
    """PLAN-021 2B: the single leave step, the per-tool policy and Esc/Enter ownership (no Qt)."""

    REFUSED = (False, "The preview was refused for these values.")

    def test_explicit_commits_apply_even_without_a_change(self):
        for reason in ("enter", "done"):
            for auto in (True, False):
                self.assertEqual(options_host.leave_action(reason, auto_apply=auto, pending=False), "commit")
                self.assertEqual(options_host.leave_action(reason, auto_apply=auto, pending=True), "commit")
                self.assertEqual(options_host.leave_action(
                    reason, auto_apply=auto, pending=True, gate=self.REFUSED), "refuse")

    def test_implicit_reasons_follow_d9(self):
        # D9 (owner, 2026-11-19): an empty canvas click commits in every tool; a drag release never commits;
        # the next pick still applies only for an auto-apply tool.
        leave = options_host.leave_action
        for auto in (True, False):
            self.assertEqual(leave("empty_click", auto_apply=auto, pending=True), "commit")
            self.assertEqual(leave("empty_click", auto_apply=auto, pending=True, gate=self.REFUSED), "refuse")
            self.assertEqual(leave("drag_release", auto_apply=auto, pending=True), "keep")
        self.assertEqual(leave("next_pick", auto_apply=True, pending=True), "commit")
        self.assertEqual(leave("next_pick", auto_apply=False, pending=True), "keep")
        self.assertEqual(leave("next_pick", auto_apply=True, pending=True, gate=self.REFUSED), "refuse")
        for reason in ("empty_click", "next_pick", "drag_release"):
            for auto in (True, False):  # nothing pending: carry on as before 2B
                self.assertEqual(leave(reason, auto_apply=auto, pending=False), "none")

    def test_tool_switch_applies_or_says_the_value_was_dropped(self):
        leave = options_host.leave_action
        self.assertEqual(leave("tool_switch", auto_apply=True, pending=True), "commit")
        self.assertEqual(leave("tool_switch", auto_apply=False, pending=True), "notice")
        self.assertEqual(leave("tool_switch", auto_apply=True, pending=True, gate=self.REFUSED), "notice")
        self.assertEqual(leave("tool_switch", auto_apply=True, pending=False), "none")

    def test_document_switch_never_applies_on_the_other_document(self):
        for auto in (True, False):
            self.assertEqual(options_host.leave_action("document_switch", auto_apply=auto, pending=True), "notice")
            self.assertEqual(options_host.leave_action("document_switch", auto_apply=auto, pending=False), "none")

    def test_a_commit_in_flight_is_never_doubled_or_cancelled_by_leaving(self):
        for reason in options_host.LEAVE_REASONS:
            expected = "detach" if reason in ("tool_switch", "document_switch") else "busy"
            self.assertEqual(options_host.leave_action(reason, auto_apply=True, pending=True, in_flight=True),
                             expected, reason)

    def test_unknown_reason_is_refused(self):
        with self.assertRaises(ValueError):
            options_host.leave_action("hover", auto_apply=True, pending=True)

    def test_policy_table_follows_d2(self):
        auto = options_host.auto_apply_for
        for tool in ("Pull", "Move", "Fillet", "Chamfer", "Measure", "Name", "Name Surface",
                     "SketchDimension", "SketchOffset", "SketchConvert"):
            self.assertTrue(auto(tool), tool)
        self.assertTrue(auto("Pull", "Offset Face"))
        for tool in ("Combine", "Repair", "Pattern", "Import", "Heal", "Volume Extract", "FoamCAD_Booleans"):
            self.assertFalse(auto(tool), tool)
        self.assertTrue(auto("Pull", "Replace Face"))  # BUG-3192: Replace Face is brought to Pull (D9)
        self.assertFalse(auto("Pull", "Shell Faces"))
        self.assertTrue(auto("Pattern", explicit=True))
        self.assertFalse(auto("Pull", explicit=False))

    def test_a_value_is_pending_only_when_a_value_field_changed(self):
        field = options_host.OptionField
        pull = (field("distance", "Distance"), field("mode", "Mode", kind="choice", choices=("A", "B")),
                field("both", "Both sides", kind="bool"))
        self.assertTrue(options_host.has_pending_value(pull, {"distance"}))
        self.assertFalse(options_host.has_pending_value(pull, {"mode", "both"}))
        self.assertFalse(options_host.has_pending_value(pull, set()))
        name = (field("name", "Name", kind="text", default=""),)
        self.assertTrue(options_host.has_pending_value(name, {"name"}))
        self.assertFalse(options_host.has_pending_value(name, set()))

    def test_a_pulled_face_is_found_again_by_geometry(self):
        top = ("Face", "Plane", (0.0, 0.0, 1.0), (10.0, 10.0, 20.0), 400.0)
        candidates = [
            ("Face1", ("Face", "Plane", (0.0, 0.0, -1.0), (10.0, 10.0, 0.0), 400.0)),
            ("Face4", ("Face", "Plane", (1.0, 0.0, 0.0), (20.0, 10.0, 12.5), 500.0)),
            ("Face6", ("Face", "Plane", (0.0, 0.0, 1.0), (10.0, 10.0, 25.0), 400.0)),
            ("Face7", ("Face", "Cylinder", None, (10.0, 10.0, 25.0), 400.0)),
        ]
        self.assertEqual(options_host.match_element(top, candidates), "Face6")
        # the same size beats a nearer face that changed size
        resized = candidates + [("Face9", ("Face", "Plane", (0.0, 0.0, 1.0), (10.0, 10.0, 20.0), 100.0))]
        self.assertEqual(options_host.match_element(top, resized), "Face6")
        self.assertIsNone(options_host.match_element(top, candidates[:2]))
        self.assertIsNone(options_host.match_element(None, candidates))

    def test_an_unchanged_element_under_its_name_needs_no_scan(self):
        # BUG-2349: `same_element` holds only where `match_element` could not rank another candidate higher
        top = ("Face", "Plane", (0.0, 0.0, 1.0), (10.0, 10.0, 20.0), 400.0)
        self.assertTrue(options_host.same_element(top, top))
        self.assertTrue(options_host.same_element(top, ("Face", "Plane", (0.0, 0.0, 1.0),
                                                        (10.0, 10.0, 20.0 + 1e-7), 400.0)))
        for other in (("Face", "Plane", (0.0, 0.0, 1.0), (10.0, 10.0, 25.0), 400.0),   # pulled
                      ("Face", "Plane", (0.0, 0.0, 1.0), (10.0, 10.0, 20.0), 300.0),   # resized
                      ("Face", "Plane", (0.0, 1.0, 0.0), (10.0, 10.0, 20.0), 400.0),   # turned
                      ("Face", "BSplineSurface", None, (10.0, 10.0, 20.0), 400.0),
                      ("Edge", "Plane", (0.0, 0.0, 1.0), (10.0, 10.0, 20.0), 400.0), None):
            self.assertFalse(options_host.same_element(top, other), other)
        curved = ("Face", "BSplineSurface", None, (1.0, 2.0, 3.0), 50.0)
        self.assertTrue(options_host.same_element(curved, curved))
        self.assertFalse(options_host.same_element(None, curved))

    def test_an_implicit_commit_that_is_not_routed_waits_for_enter(self):
        leave = options_host.leave_action
        for reason in ("next_pick", "drag_release"):
            self.assertEqual(leave(reason, auto_apply=True, pending=True, routed=False), "keep", reason)
        # D9: the empty canvas click is the user's own commit, made inline like Enter
        self.assertEqual(leave("empty_click", auto_apply=True, pending=True, routed=False), "commit")
        self.assertEqual(leave("tool_switch", auto_apply=True, pending=True, routed=False), "notice")
        for reason in ("enter", "done"):  # explicit commits are the user's own; inline runs them as before
            self.assertEqual(leave(reason, auto_apply=True, pending=True, routed=False), "commit")

    def test_routing_predicate_follows_execution_mode_and_pinned_commands(self):
        import Gui
        for mode, operation, expected in (("scheduled", "DIRECT.PULL.PLANAR", True),
                                          ("inline", "DIRECT.PULL.PLANAR", False),
                                          ("scheduled", "DOC.HISTORY.UNDO", False),
                                          ("scheduled", "PREP.AUTO", True)):  # 2D.4: unpinned (changeset_gaps_check)
            host = types.SimpleNamespace(mode=lambda mode=mode: mode)
            with patch_modules({'Gui.job_host': host}), patch.object(Gui, 'job_host', host, create=True):
                self.assertEqual(options_host.implicit_commit_routed(operation), expected, (mode, operation))

    def test_the_next_tool_never_reads_names_from_before_the_commit(self):
        order = options_host.switch_order
        running = types.SimpleNamespace(done=False)
        finished = types.SimpleNamespace(done=True)
        for action in ("none", "keep", "notice", "refuse", "busy"):
            self.assertEqual(order(action), "open", action)
        self.assertEqual(order("commit"), "reopen")
        self.assertEqual(order("commit", finished), "reopen")
        self.assertEqual(order("commit", running), "after_receipt")
        self.assertEqual(order("detach", running), "after_receipt")  # an earlier commit still running
        self.assertEqual(order("detach", finished), "open")

    def test_a_pull_form_knows_its_operation(self):
        self.assertEqual(options_host.operation_for("FoamCAD_Pull"), "DIRECT.PULL.PLANAR")
        self.assertEqual(options_host.operation_for("NoSuchCommand"), "")

    def test_pointer_help_states_the_commit_rule(self):
        from Gui import input_context
        with (patch.object(input_context, 'viewport_context_actions_enabled', lambda: True),
              patch.object(input_context, 'navigation_style', lambda: "CAD")):
            text = input_context.pointer_help_text()
        self.assertNotIn("require Done", text)
        self.assertIn("Enter or Done applies a value", text)

    def test_armed_esc_goes_to_the_form_layer_not_straight_to_disarm(self):
        # BUG-2343: tool-first Esc closed the whole tool even with a value typed
        action = toolmode.armed_key_action
        self.assertEqual(action("escape", form=True), "form_escape")
        self.assertEqual(action("escape", focus="text", form=True), "form_escape")
        self.assertEqual(action("escape"), "disarm")
        self.assertEqual(action("escape", focus="text_outside", form=True), "pass")
        self.assertEqual(action("escape", popup=True, form=True), "pass")
        self.assertEqual(action("escape", modal=True), "pass")

    def test_armed_enter_reaches_its_owner_and_the_tool_only_when_free(self):
        action = toolmode.armed_key_action
        self.assertEqual(action("enter"), "complete")
        self.assertEqual(action("enter", focus="canvas", form=True), "complete")
        for flags in (dict(pill=True), dict(focus="text"), dict(focus="text_outside"), dict(focus="button"),
                      dict(popup=True), dict(modal=True)):
            self.assertEqual(action("enter", **flags), "pass", flags)



class PickFieldTests(unittest.TestCase):
    """PLAN-021 2C.1: a field picked from the view, built on pick_list."""

    def field(self, name, kinds=(), limit=0, default=()):
        return options_host.OptionField(name, name.title(), "pick", default, kinds=kinds, limit=limit)

    def test_slot_filters_by_kind_and_limits(self):
        slot = options_host.pick_slot(self.field("axis", ("Edge",), 1))
        self.assertEqual((slot.key, slot.kinds, slot.limit), ("axis", ("Edge",), 1))
        self.assertEqual(options_host.pick_slot(self.field("faces")).kinds, options_host.PICK_KINDS)

    def test_loop_reset_keeps_the_commit_report_above_the_prompt(self):
        """M7 D-B033-6: after Done, Name Surface showed only "Pick a face in the view for Faces"."""
        done, prompt = "Name Surface applied (one undo step); the tool stays open for the next one.", "Pick a face"
        self.assertEqual(options_host.loop_status(done, prompt), done + "\n" + prompt)
        self.assertEqual(options_host.loop_status(prompt, prompt), prompt)
        self.assertEqual(options_host.loop_status("", prompt), prompt)
        self.assertEqual(options_host.loop_status(done, ""), done)

    def test_value_is_one_ref_or_a_tuple(self):
        refs = options_host.pick_refs("Box.Face3, Box.Face5,")
        self.assertEqual(refs, ("Box.Face3", "Box.Face5"))
        self.assertEqual(options_host.pick_text(refs), "Box.Face3, Box.Face5")
        self.assertEqual(options_host.pick_value(self.field("faces"), refs), refs)
        self.assertEqual(options_host.pick_value(self.field("axis", limit=1), refs[:1]), "Box.Face3")
        self.assertEqual(options_host.pick_value(self.field("axis", limit=1), ()), "")

    def test_named_slots_take_their_kinds_and_multi_pick(self):
        fields = [self.field("profile", ("Face",), 1), self.field("axis", ("Edge",), 1),
                  self.field("faces", ("Face",))]
        model = options_host.pick_model(fields, {"faces": ("Box.Face1",)})
        self.assertEqual(model.refs("faces"), ["Box.Face1"])
        model.active = "profile"
        self.assertEqual(model.add("Box.Face2"), "profile")
        self.assertEqual(model.active, "axis")  # a full slot hands on to the next with room
        self.assertIsNone(model.add_to("axis", "Box.Face4"))  # filtered by kind
        self.assertIn("does not go", model.rejected("Box.Vertex1"))
        self.assertEqual(model.add("Box.Edge7"), "axis")
        model.active = "faces"
        model.add("Box.Face6")
        self.assertEqual(model.refs("faces"), ["Box.Face1", "Box.Face6"])
        self.assertTrue(model.discard("Box.Face1"))  # clicking a picked item again removes it
        self.assertTrue(options_host.pick_prompt(model).startswith("Pick a face in the view for Faces. "))
        self.assertIsNone(options_host.pick_model([options_host.OptionField("d", "D")]))

    def test_prompt_names_kinds_and_room(self):
        model = options_host.pick_model([self.field("axis", ("Edge", "Face"), 1)])
        self.assertEqual(options_host.pick_prompt(model),
                         "Pick an edge or a face in the view for Axis (0 of 1). Click a picked item again to "
                         "remove it; Esc stops picking.")

    def test_first_empty_field_activates_only_on_an_empty_selection(self):
        fields = [self.field("profile"), self.field("axis"), options_host.OptionField("d", "D")]
        raws = {"profile": ("Box.Face1",), "axis": ()}
        self.assertEqual(options_host.first_pick_field(fields, raws, empty_selection=True), "axis")
        self.assertEqual(options_host.first_pick_field(fields, raws, empty_selection=False), "")

    def test_picks_carry_to_a_retargeted_form(self):
        fields = [self.field("axis", limit=1)]
        self.assertEqual(options_host.carried_values({"axis": ("pick", ("Box.Edge1",))}, fields),
                         {"axis": ("Box.Edge1",)})
        self.assertEqual(options_host.carried_values({"axis": ("pick", ("A.Edge1", "A.Edge2"))}, fields), {})

    def test_a_pick_field_has_no_drag_handle_and_no_implicit_commit(self):
        self.assertFalse(options_host.has_pending_value([self.field("faces")], {"faces"}))


class ArmThenPickTests(unittest.TestCase):
    """PLAN-021 2C.2: every command arms its own mode on an empty selection."""

    buttons = [types.SimpleNamespace(label=label, action=action, facade=facade) for label, action, facade in (
        ("Move", "FoamCAD_MoveFace", "DIRECT.MOVE.FACE"),
        ("Move with Relations", "FoamCAD_DirectEditRelations", "DIRECT.MOVE.FACE"),
        ("Revolve", "FoamCAD_Revolve", "CAD.REVOLVE"),
    )]

    def tearDown(self):
        toolmode._REGISTERED.pop("FoamCAD_Revolve", None)
        toolmode._REGISTERED_FORMS.discard("FoamCAD_Revolve")

    def test_move_with_relations_arms_itself_not_move(self):  # BUG-2342
        mode = toolmode.resolve_mode("DIRECT.MOVE.FACE", "Move with &Relations...", buttons=self.buttons)
        self.assertEqual(mode.command, "FoamCAD_DirectEditRelations")
        self.assertEqual(mode.accepts, toolmode.mode_for("FoamCAD_MoveFace").accepts)
        self.assertTrue(mode.prompt.startswith("Move with Relations \u2014 pick a face"))
        self.assertIs(toolmode.resolve_mode("DIRECT.MOVE.FACE", "Move", buttons=self.buttons),
                      toolmode.mode_for("FoamCAD_MoveFace"))

    def test_real_ribbon_names_move_with_relations(self):
        self.assertEqual(toolmode.command_for("DIRECT.MOVE.FACE", "Move with Relations"),
                         "FoamCAD_DirectEditRelations")
        self.assertEqual(toolmode.command_for("DIRECT.MOVE.FACE"), "")  # two controls, no label: unknown

    def test_a_command_without_a_row_gets_a_generic_prompt(self):
        mode = toolmode.resolve_mode("CAD.REVOLVE", "Revolve", buttons=self.buttons, accepts=("Face", "Edge"),
                                     minimum=2, hint="the solid, then the sketch profile.")
        self.assertEqual((mode.command, mode.accepts, mode.minimum), ("FoamCAD_Revolve", ("Face", "Edge"), 2))
        self.assertEqual(mode.prompt, "Revolve \u2014 pick the solid, then the sketch profile, then press Enter")
        self.assertEqual(toolmode.describe(mode, ()).split(" \u2014 ")[0], "Revolve")

    def test_unknown_command_keeps_the_operation_mode(self):
        self.assertIs(toolmode.resolve_mode("DIRECT.PULL.PLANAR", "Nope", buttons=[]),
                      toolmode.mode_for("FoamCAD_Pull"))
        self.assertIsNone(toolmode.resolve_mode("NOPE", "Nope", buttons=[]))

    def test_registered_roles_win_and_may_fire_on_ready(self):
        mode = toolmode.register_mode("FoamCAD_Revolve", "CAD.REVOLVE", ("Face", "Edge"), minimum=2,
                                      tool_id="Revolve", roles=("the profile", "the axis"), opens_form=True)
        self.assertEqual(mode.prompt, "Revolve \u2014 pick the profile, then the axis")
        self.assertIs(toolmode.resolve_mode("CAD.REVOLVE", "Revolve", buttons=self.buttons), mode)
        self.assertTrue(toolmode.opens_form("FoamCAD_Revolve"))
        self.assertTrue(toolmode.opens_form("FoamCAD_Pull"))
        for name in ("FoamCAD_Hole", "FoamCAD_DirectEditRelations", "FoamCAD_Rib", "FoamCAD_Wrap"):
            self.assertTrue(toolmode.opens_form(name), name)  # BUG-2407: they open on the pick, not on Enter
        self.assertFalse(toolmode.opens_form("FoamCAD_Revolve_NotRegistered"))
        self.assertIsNone(toolmode.mode_for("FoamCAD_Revolve"))  # TOOL_MODES stays the reviewed table



class TypedEntryAndMemoryTests(unittest.TestCase):
    """PLAN-021 2C.5: expressions in number fields; tools remember their options."""

    def test_arithmetic_units_and_parameter_names(self):
        rows = [{"export_name": "wall", "value": 3.0, "dimension": "length"}]
        self.assertAlmostEqual(options_host.entry_value("20/4 + 1", "length", "mm"), 6.0)
        self.assertAlmostEqual(options_host.entry_value("1 in + 5 mm", "length", "mm"), 30.4)
        self.assertAlmostEqual(options_host.entry_value("1 in", "length", "in"), 1.0)
        self.assertAlmostEqual(options_host.entry_value("wall * 2", "length", "cm", rows), 0.6)
        self.assertAlmostEqual(options_host.entry_value("90 deg", "angle", "rad"), 1.5707963, 6)
        self.assertAlmostEqual(options_host.entry_value("2*3", "number", ""), 6.0)
        for bad in ("10 deg", "x + ", "nope * 2", "__import__('os')"):
            with self.assertRaises(ValueError):
                options_host.entry_value(bad, "length", "mm")

    def test_remembered_options_skip_target_defaults(self):
        fields = [options_host.OptionField("distance", "Distance"),
                  options_host.OptionField("x", "X"),
                  options_host.OptionField("side", "Side", "choice", "One", ("One", "Both")),
                  options_host.OptionField("name", "Name", "text", "")]
        opened = {"distance": (5.0, "mm"), "x": (10.0, "mm"), "side": "One", "name": ""}
        raws = {"distance": (8.0, "mm"), "x": (12.0, "mm"), "side": "Both", "name": "Inlet"}
        memory = options_host.options_memory(fields, raws, opened, {"distance", "x", "side", "name"})
        import json
        memory = json.loads(json.dumps(memory))  # as the preference store keeps it
        self.assertNotIn("name", memory["carry"])  # text names one model's things
        now = {"distance": (5.0, "mm"), "x": (40.0, "mm"), "side": "One", "name": ""}  # x follows the target
        self.assertEqual(options_host.recalled_options(memory, fields, now),
                         {"distance": (8.0, "mm"), "side": "Both"})
        self.assertEqual(options_host.recalled_options({}, fields, now), {})

    def test_model_stamp_counts_changes_without_reading_shapes(self):
        from Gui import model_state

        class Document:
            Name = "Doc"

        doc, box = Document(), types.SimpleNamespace(Document=None)
        box.Document = doc
        app = types.ModuleType("FoamApp")
        app.Document = Document
        app.addDocumentObserver = lambda _observer: None
        with patch_modules({"FoamApp": app}), patch.object(model_state, "_CACHE", None):
            first = options_host.model_stamp(doc)
            self.assertEqual(options_host.model_stamp(doc), first)
            cache = model_state._CACHE
            cache.slotChangedObject(box, "Label")
            cache.slotRecomputedDocument(doc)
            self.assertEqual(options_host.model_stamp(doc), first)  # not a model change
            for change in (lambda: cache.slotChangedObject(box, "Shape"),
                           lambda: cache.slotChangedObject(box, "Placement"),
                           lambda: cache.slotCreatedObject(box), lambda: cache.slotDeletedObject(box),
                           lambda: cache.slotUndoDocument(doc), lambda: cache.slotRedoDocument(doc)):
                before = options_host.model_stamp(doc)
                change()
                self.assertNotEqual(options_host.model_stamp(doc), before)
        self.assertEqual(options_host.model_stamp(types.SimpleNamespace(Objects=())), ())  # doubles: exact

    def test_a_finished_receipt_without_result_names_why(self):
        receipt = types.SimpleNamespace(result=None, detail="worker crashed", outcome="failed",
                                        command_id="DIRECT.PULL.PLANAR", done=True)
        result = options_host._final_result(receipt)
        if result is None:  # commands could not be imported here (no Qt): the receipt's own result
            self.skipTest("Gui.commands needs PySide")
        self.assertIn("worker crashed", result.message)
        self.assertFalse(result.succeeded)


class PillReshowTests(unittest.TestCase):
    """The in-canvas pill comes back only on a refused commit (2D sites for 2B: Pill.commit)."""

    class _Result:
        def __init__(self, ok, review=False):
            self.succeeded, self.needs_review = ok, review

    class _Receipt:
        def __init__(self):
            self.done, self.callbacks, self.result = False, [], None

        def add_done_callback(self, fn):
            self.callbacks.append(fn)

        def finish(self, result):
            self.done, self.result = True, result
            for fn in self.callbacks:
                fn(self)

    def run_case(self, result):
        from Gui.manipulator import reshow_after_commit
        shown = []
        reshow_after_commit(result, lambda: shown.append(1), final=lambda r: r.result)
        return shown

    def test_a_synchronous_refusal_reshows_at_once(self):
        self.assertEqual(self.run_case(None), [1])
        self.assertEqual(self.run_case(self._Result(False)), [1])

    def test_a_synchronous_success_does_not_reshow(self):
        self.assertEqual(self.run_case(self._Result(True)), [])
        self.assertEqual(self.run_case(self._Result(False, review=True)), [])

    def test_a_pending_receipt_waits_and_reshows_only_on_failure(self):
        for final, expected in ((self._Result(True), []), (self._Result(False), [1]), (None, [1])):
            receipt = self._Receipt()
            shown = self.run_case(receipt)
            self.assertEqual(shown, [], "the pill must not reappear while the command runs")
            receipt.finish(final)
            self.assertEqual(shown, expected)


class EnterFocusTests(unittest.TestCase):
    """Enter in the view commits the open form only when no other editor has the focus (lane 3B)."""

    class _Widget:
        def __init__(self, parent=None):
            self.parent = parent

    class _LineEdit(_Widget):
        pass

    class _SpinBox(_Widget):  # stands for QAbstractSpinBox: QuantitySpinBox, SketcherInPlaceDatum
        pass

    class _Dock(_Widget):
        def isAncestorOf(self, widget):
            while widget is not None:
                widget = widget.parent
                if widget is self:
                    return True
            return False

    def owns(self, focus, dock):
        return toolmode.focus_owns_enter(focus, dock, (self._LineEdit, self._SpinBox))

    def test_an_editor_outside_the_dock_keeps_its_enter(self):
        dock = self._Dock()
        self.assertTrue(self.owns(self._SpinBox(), dock))  # the in-place sketch dimension box
        self.assertTrue(self.owns(self._LineEdit(self._Widget()), dock))  # a stock on-view parameter box

    def test_an_editor_inside_the_dock_leaves_enter_to_the_form(self):
        dock = self._Dock()
        self.assertFalse(self.owns(self._SpinBox(self._Widget(dock)), dock))
        self.assertFalse(self.owns(self._LineEdit(dock), dock))

    def test_a_key_sent_to_an_editor_is_that_editors(self):
        """BUG-4944: in an inactive window there is no focus widget to ask."""
        editors, box, view = (self._LineEdit, self._SpinBox), self._SpinBox(), self._Widget()
        self.assertIs(toolmode.key_owner(box, None, editors), box)
        self.assertIs(toolmode.key_owner(view, box, editors), box)
        self.assertIsNone(toolmode.key_owner(view, None, editors))

    def test_no_editor_focus_lets_the_form_commit(self):
        dock = self._Dock()
        self.assertFalse(self.owns(None, dock))
        self.assertFalse(self.owns(self._Widget(), dock))  # the viewport itself


class PointAndDirectionFieldTests(unittest.TestCase):
    """A4-08 point field and A4-09 direction field: what a pick becomes and what a command reads."""

    class _V:
        def __init__(self, x, y, z):
            self.x, self.y, self.z = x, y, z

    def point(self, **extra):
        return options_host.OptionField("origin", "Origin", kind="pick", kinds=("Point",), **extra)

    def direction(self, **extra):
        return options_host.OptionField("dir", "Direction", kind="direction", **extra)

    def test_point_and_direction_fields_take_one_pick_of_the_right_kinds(self):
        point, direction = options_host.pick_slot(self.point()), options_host.pick_slot(self.direction())
        self.assertEqual((point.kinds, point.limit), (("Vertex", "Edge", "Face"), 1))
        self.assertEqual((direction.kinds, direction.limit), (("Edge", "Face"), 1))
        self.assertTrue(options_host.is_point_field(self.point()))
        self.assertFalse(options_host.is_point_field(options_host.OptionField("f", "F", kind="pick")))
        self.assertTrue(all(options_host.takes_picks(f) for f in (self.point(), self.direction())))

    def test_a_new_pick_replaces_a_point_or_direction_instead_of_being_refused(self):
        fields = (self.point(), self.direction())
        model = options_host.pick_model(fields, {"origin": ((1.0, 2.0, 3.0), ("Box.Vertex1",)),
                                                 "dir": ("Picked", (0, 0, 1), False, ("Box.Edge1",))})
        self.assertEqual(model.add_to("origin", "Box.Face2"), "origin")
        self.assertEqual(model.add_to("dir", "Box.Edge4"), "dir")
        self.assertIsNone(model.add_to("dir", "Box.Vertex2"), "a vertex has no direction")

    def test_a_point_field_with_a_default_does_not_take_the_view_on_open(self):
        fields = (self.point(),)
        self.assertEqual(options_host.first_pick_field(fields, {"origin": ((0.0, 0.0, 0.0), ())},
                                                       empty_selection=True), "")

    def test_direction_values_are_unit_vectors_and_flip_reverses(self):
        self.assertEqual(options_host.direction_value("+X"), (1.0, 0.0, 0.0))
        self.assertEqual(options_host.direction_value("-Z", flip=True), (0.0, 0.0, 1.0))
        self.assertEqual(options_host.direction_value("Picked", (0, 3, 4)), (0.0, 0.6, 0.8))
        with self.assertRaises(ValueError):
            options_host.direction_value("Picked", None)
        with self.assertRaises(ValueError):
            options_host.unit_vector((0, 0, 0))

    def test_defaults(self):
        self.assertEqual(options_host.direction_default(self.direction()), ("+Z", None))
        self.assertEqual(options_host.direction_default(self.direction(default="-Y")), ("-Y", None))
        self.assertEqual(options_host.direction_default(self.direction(default=(2, 0, 0))),
                         ("Picked", (1.0, 0.0, 0.0)))
        self.assertEqual(options_host.point_default(self.point()), (0.0, 0.0, 0.0))
        self.assertEqual(options_host.point_default(self.point(default=(1, 2, 3))), (1.0, 2.0, 3.0))

    def test_a_tree_pick_has_no_view_point(self):
        self.assertIsNone(options_host.picked_point((0.0, 0.0, 0.0)))
        self.assertIsNone(options_host.picked_point(None))
        self.assertEqual(options_host.picked_point((1, 2, 3)), (1.0, 2.0, 3.0))

    def test_pick_geometry_reads_the_vertex_the_edge_tangent_and_the_face_normal(self):
        V = self._V
        vertex = types.SimpleNamespace(Point=V(1, 2, 3))
        self.assertEqual(options_host.pick_geometry(vertex, "Vertex"), ((1.0, 2.0, 3.0), None))
        seen = []
        curve = types.SimpleNamespace(parameter=lambda at: seen.append(at) or 0.25)
        edge = types.SimpleNamespace(Curve=curve, ParameterRange=(0.0, 1.0),
                                     valueAt=lambda u: V(u, 0, 0), tangentAt=lambda u: V(0, 2, 0))
        self.assertEqual(options_host.pick_geometry(edge, "Edge"), ((0.5, 0.0, 0.0), (0.0, 1.0, 0.0)))
        point, tangent = options_host.pick_geometry(edge, "Edge", (5, 6, 7), vector=lambda *c: c)
        self.assertEqual((point, tangent, seen), ((5.0, 6.0, 7.0), (0.0, 1.0, 0.0), [(5, 6, 7)]))
        surface = types.SimpleNamespace(parameter=lambda at: (0.1, 0.2))
        face = types.SimpleNamespace(Surface=surface, ParameterRange=(0.0, 2.0, 0.0, 4.0),
                                     valueAt=lambda u, v: V(u, v, 0), normalAt=lambda u, v: V(0, 0, -3))
        self.assertEqual(options_host.pick_geometry(face, "Face"), ((1.0, 2.0, 0.0), (0.0, 0.0, -1.0)))
        self.assertEqual(options_host.pick_geometry(face, "Face", (9, 9, 9), vector=lambda *c: c)[0],
                         (9.0, 9.0, 9.0))

    def test_re_target_carries_a_picked_point_and_direction(self):
        fields = (self.point(), self.direction())
        carry = {"origin": ("pick", ((1.0, 2.0, 3.0), ("Box.Vertex1",))),
                 "dir": ("direction", ("Picked", (0.0, 1.0, 0.0), True, ("Box.Edge1",)))}
        taken = options_host.carried_values(carry, fields)
        self.assertEqual(set(taken), {"origin", "dir"})


class StatusMeasureTests(unittest.TestCase):
    """A4-05: the quick-measure chip's tooltip carries the reading's detail; the bar computes nothing."""

    def test_the_tooltip_is_the_reading_detail_or_the_chip_name(self):
        from Gui import statusbar
        self.assertEqual(statusbar.measure_tip(""), statusbar.MEASURE_TIP)
        self.assertEqual(statusbar.measure_tip("min 2 mm"), "min 2 mm")

    def test_refresh_sets_the_tooltip_after_the_text_and_the_chip_is_selectable(self):
        from pathlib import Path
        source = (Path(__file__).resolve().parent.parent / "Gui" / "statusbar.py").read_text(encoding="utf-8")
        text = source.index("container._foamcad_measure.setText(_measurement_text())")
        tip = source.index("container._foamcad_measure.setToolTip(_measurement_tooltip())")
        self.assertLess(text, tip, "the tooltip reads the reading the text just made")
        self.assertIn("measure.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)", source)


class ViewportKeyTableTests(unittest.TestCase):
    """A4-16: Shift+H shows everything, I toggles isolation, and no key in the table clashes."""

    def test_shift_h_shows_all_and_i_toggles(self):
        self.assertEqual(toolmode.viewport_key_command("h", shift=True), "FoamCAD_ShowAll")
        self.assertEqual(toolmode.viewport_key_command("h"), "FoamCAD_HideSelection")
        self.assertEqual(toolmode.viewport_key_command("i"), "FoamCAD_IsolateSelection")
        self.assertEqual(toolmode.viewport_key_command("I", isolated=True), "FoamCAD_ExitIsolation")
        self.assertEqual(toolmode.viewport_key_command("p", isolated=True), "FoamCAD_Pull")
        self.assertIsNone(toolmode.viewport_key_command("p", shift=True), "Shift+P is not bound")
        self.assertIsNone(toolmode.viewport_key_command(""))

    def test_the_whole_key_table_has_no_clash(self):
        import re
        from pathlib import Path
        table = toolmode.key_table()
        self.assertEqual(len(table), len(toolmode.TOOL_KEYS) + len(toolmode.SHIFT_TOOL_KEYS))
        for layer in (toolmode.TOOL_KEYS, toolmode.SHIFT_TOOL_KEYS):
            for key in layer:
                self.assertTrue(len(key) == 1 and key.isalpha() and key.isupper(), key)
        commands = list(table.values()) + list(toolmode.TOGGLE_KEYS.values())
        self.assertEqual(len(commands), len(set(commands)), "one command on two keys")
        self.assertNotIn(toolmode.DELETE_KEY_COMMAND, commands)
        self.assertNotIn(toolmode.DELETE_WITH_HISTORY_KEY_COMMAND, commands)
        # No FoamCAD command declares an accelerator that a viewport key would shadow.
        gui = Path(__file__).resolve().parent.parent / "Gui"
        accels = set()
        for path in gui.glob("*.py"):
            accels.update(a.upper() for a in re.findall(r'"Accel"\s*:\s*"([^"]+)"', path.read_text(encoding="utf-8")))
        self.assertTrue(accels, "the accelerator scrape found nothing")
        self.assertFalse({key.upper() for key in table} & accels)

    def test_every_key_command_is_registered(self):
        sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
        from test_toolmode import _registered_commands
        registered = _registered_commands()
        for name in list(toolmode.key_table().values()) + list(toolmode.TOGGLE_KEYS.values()):
            if name.startswith("FoamCAD_"):
                self.assertIn(name, registered)


class ToolMenuGestureTests(unittest.TestCase):
    """A4-01 right-click Done/Cancel rows and A4-17 middle double-click fit."""

    def test_rows_for_an_armed_tool_or_an_open_form(self):
        from Gui import gestures
        self.assertEqual(gestures.tool_menu_rows(False, False, True), ())
        self.assertEqual(gestures.tool_menu_rows(False, True, False), ("title", "done", "cancel"))
        self.assertEqual(gestures.tool_menu_rows(True, False, True), ("title", "preview", "done", "cancel"))

    def test_middle_double_click_fits_the_selection_or_everything(self):
        from Gui import gestures
        self.assertEqual(gestures.fit_command(True), "Std_ViewFitSelection")
        self.assertEqual(gestures.fit_command(False), "Std_ViewFitAll")


class WaveThreeFrameworkTests(unittest.TestCase):
    """Round 6: nested pick paths, whole-body picks, loop tools, select-on-focus, reference signal, min picks."""

    def test_kind_of_reads_the_last_segment_of_a_sub_path(self):
        from Gui import pick_list as pl
        for ref, kind in (("Box", "Body"), ("Box.Face3", "Face"), ("Box.Edge1", "Edge"), ("Box.Vertex2", "Vertex"),
                          ("Asm.Part.Face1", "Face"), ("Asm.Sub.Part.Edge7", "Edge"), ("Asm.Part.", "Body"),
                          ("Box.Weird", "Weird")):
            self.assertEqual(pl.kind_of(ref), kind, ref)
        self.assertEqual(pl.object_of("Box.Face1"), "Box")
        self.assertEqual(pl.object_of("Box"), "Box")
        self.assertEqual(pl.object_of("Asm.Part.Face1"), "Asm.Part.")
        self.assertEqual(pl.object_of("Asm.Part."), "Asm.Part.")

    def test_a_whole_body_field_reduces_a_face_pick_to_its_object(self):
        field = options_host.OptionField("bodies", "Bodies", "pick", (), kinds=("Body",))
        slot = options_host.pick_slot(field)
        self.assertTrue(slot.whole)
        model = options_host.pick_model((field,), {})
        self.assertEqual(model.add_to("bodies", "Box.Face3"), "bodies")
        self.assertIsNone(model.add_to("bodies", "Box.Edge1"), "the same body twice")
        self.assertEqual(model.add_to("bodies", "Asm.Cyl.Face1"), "bodies")
        self.assertEqual(model.add_to("bodies", "Sphere"), "bodies")
        self.assertEqual(model.refs("bodies"), ["Box", "Asm.Cyl.", "Sphere"])
        self.assertEqual(options_host.pick_value(field, model.refs("bodies")), ("Box", "Asm.Cyl.", "Sphere"))
        self.assertTrue(model.discard("Asm.Cyl.Face9"))
        # A plain face field is unchanged: it lists the face.
        faces = options_host.pick_model((options_host.OptionField("f", "F", "pick", (), kinds=("Face",)),), {})
        faces.add_to("f", "Box.Face3")
        self.assertEqual(faces.refs("f"), ["Box.Face3"])
        self.assertFalse(options_host.pick_slot(options_host.OptionField("f", "F", "pick")).whole)

    def test_loop_fields_reset_to_what_they_opened_with(self):
        fields = (options_host.OptionField("faces", "Faces", "pick", (), kinds=("Face",), reset=True),
                  options_host.OptionField("name", "Name", "text", "", reset=True),
                  options_host.OptionField("patch", "Patch type", "choice", "wall", ("wall", "patch")))
        opened = {"faces": ("Box.Face1",), "name": "", "patch": "wall"}
        self.assertEqual(options_host.loop_reset(fields, opened), {"faces": (), "name": ""})
        self.assertEqual(options_host.loop_reset(fields[2:], opened), {}, "no reset field: not a loop tool")

    def test_focus_by_tab_or_click_selects_all_but_not_reactivation(self):
        qt = types.SimpleNamespace(TabFocusReason=0, BacktabFocusReason=1, MouseFocusReason=2,
                                   ShortcutFocusReason=3, ActiveWindowFocusReason=4, PopupFocusReason=5,
                                   OtherFocusReason=6)
        self.assertTrue(all(options_host.focus_selects_all(r, qt) for r in (0, 1, 2, 3)))
        self.assertFalse(any(options_host.focus_selects_all(r, qt) for r in (4, 5, 6)))

    def test_the_manipulator_follows_a_read_only_reference_on_text_changed(self):
        from Gui.manipulator import reference_signal

        class Box:
            def __init__(self, read_only):
                self.read_only = read_only
                self.textChanged, self.editingFinished = "textChanged", "editingFinished"

            def isReadOnly(self):
                return self.read_only

        self.assertEqual(reference_signal(Box(True)), "textChanged")
        self.assertEqual(reference_signal(Box(False)), "editingFinished")
        self.assertIsNone(reference_signal(object()))

    def test_min_picks_arms_until_enough_and_defaults_keep_todays_rule(self):
        self.assertEqual(toolmode.pick_minimum(), 1)
        self.assertEqual(toolmode.pick_minimum(0, None), 1)
        self.assertEqual(toolmode.pick_minimum(0, 2), 2)
        self.assertEqual(toolmode.pick_minimum(2, None), 2)
        self.assertTrue(toolmode.short_of_picks(0))
        self.assertFalse(toolmode.short_of_picks(1), "default: only an empty selection arms")
        self.assertTrue(toolmode.short_of_picks(1, 2))
        self.assertFalse(toolmode.short_of_picks(2, 2))


class RoundSevenFrameworkTests(unittest.TestCase):
    """A3-13 hosted widget, A6-23 save suffix, A6-11 dimension picks, A5-28 Delete on a drawing page."""

    def test_a_hosted_widget_is_handed_back_once_and_on_close_runs_once(self):
        calls = []

        class Widget:
            def hide(self):
                calls.append("hide")

            def setParent(self, parent):  # noqa: N802 - Qt API
                calls.append(("parent", parent))

        widget = Widget()
        hosted = options_host.HostedItem("LayerManager", widget, on_close=lambda: calls.append("closed"))
        self.assertIs(hosted.release(), widget)
        self.assertIsNone(hosted.release(), "a second release (Esc after Close) does nothing")
        self.assertEqual(calls, ["hide", ("parent", None), "closed"])

    def test_retire_releases_a_hosted_item_before_the_dock_is_deleted(self):
        import inspect
        source = inspect.getsource(options_host._retire)
        self.assertLess(source.index("hosted.release()"), source.index("dock.deleteLater()"))
        self.assertIn("dock.setObjectName(DOCK_NAME)", inspect.getsource(options_host.host_widget))

    def test_a_save_name_without_an_extension_gets_the_chosen_filters(self):
        filters = "STEP (*.step *.stp);;IGES (*.igs *.iges);;All files (*)"
        self.assertEqual(options_host.filter_patterns(filters), (".step", ".stp", ".igs", ".iges"))
        self.assertEqual(options_host.with_filter_suffix("C:/out/part", "STEP (*.step *.stp)", filters),
                         "C:/out/part.step")
        self.assertEqual(options_host.with_filter_suffix("C:/out/part.stp", "STEP (*.step *.stp)", filters),
                         "C:/out/part.stp")
        self.assertEqual(options_host.with_filter_suffix("C:/out/part.igs", "STEP (*.step *.stp)", filters),
                         "C:/out/part.igs", "a known extension the user typed wins")
        self.assertEqual(options_host.with_filter_suffix("C:/out/wing.v2", "IGES (*.igs *.iges)", filters),
                         "C:/out/wing.v2.igs")
        self.assertEqual(options_host.with_filter_suffix("C:/out/part", "All files (*)", filters), "C:/out/part")
        self.assertEqual(options_host.with_filter_suffix("", "STEP (*.step)", filters), "")
        macro = "FoamCAD macro (*.foamcadmacro.json)"  # M7 D-B089-3: a two-part ending is added whole, once
        self.assertEqual(options_host.with_filter_suffix("C:/m/Pull", macro, macro), "C:/m/Pull.foamcadmacro.json")
        self.assertEqual(options_host.with_filter_suffix("C:/m/P.foamcadmacro.json", macro, macro),
                         "C:/m/P.foamcadmacro.json")

    def test_a_dimension_field_takes_constraints_and_feature_dimensions(self):
        from Gui import pick_list as pl
        self.assertEqual(pl.kind_of("Sketch.Constraint3"), "Dimension")
        self.assertEqual(pl.kind_of("Pull001.Distance"), "Dimension")
        self.assertEqual(pl.kind_of("Box.Face1"), "Face")
        self.assertEqual(pl.dimension_target("Sketch.Constraint3"), ("Sketch", "constraint", 2))
        self.assertEqual(pl.dimension_target("Asm.Sketch.Constraint1"), ("Asm.Sketch", "constraint", 0))
        self.assertEqual(pl.dimension_target("Pull001.Distance"), ("Pull001", "property", "Distance"))
        self.assertIsNone(pl.dimension_target("Box.Face1"))
        self.assertIsNone(pl.dimension_target("Sketch.Constraint0"))
        self.assertEqual(options_host.dimension_ref("Pull001", ("Label", "Placement", "Distance")), "Pull001.Distance")
        self.assertEqual(options_host.dimension_ref("Box", ("Label", "Shape")), "Box")
        self.assertEqual(options_host.dimension_ref("Sketch.Constraint2", ()), "Sketch.Constraint2")
        field = options_host.OptionField("target", "Dimension", "pick", "", kinds=("Dimension",), limit=1)
        self.assertTrue(options_host.is_dimension_field(field))
        model = options_host.pick_model((field,), {})
        self.assertIsNone(model.add_to("target", "Box.Face1"))
        self.assertIsNone(model.add_to("target", "Box"), "an object with no dimension is refused")
        self.assertEqual(model.add_to("target", "Sketch.Constraint4"), "target")
        self.assertEqual(options_host.pick_value(field, model.refs("target")), "Sketch.Constraint4")

    def test_delete_on_a_drawing_page_is_foamcads(self):
        self.assertEqual(toolmode.delete_key_surface(["QWidget", "TechDrawGui::QGVPage", "QMdiSubWindow"]), "page")
        self.assertEqual(toolmode.delete_key_surface(["TechDrawGui::MDIViewPage"]), "page")
        self.assertEqual(toolmode.delete_key_surface(["QWidget", "Gui::TreeWidget"]), "tree")
        self.assertEqual(toolmode.delete_key_surface(["QWidget", "Gui::View3DInventor"]), "view")
        self.assertEqual(toolmode.delete_key_surface(["QLineEdit", "QDockWidget"]), "")
        self.assertEqual(toolmode.DELETE_KEY_COMMAND, "FoamCAD_Delete")



class RoundEightFrameworkTests(unittest.TestCase):
    """PLAN-021 round 8: A1-13/A2-30 field errors, A1-09 expressions, A1-12 Select, A1-10 bursts, A1-08/07."""

    def test_field_error_names_its_field(self):
        error = options_host.FieldError("distance", "must be more than 0")
        self.assertIsInstance(error, ValueError)
        self.assertEqual(str(error), "must be more than 0")
        self.assertEqual(options_host.field_error(error, ["distance", "angle"]), ("distance", "must be more than 0"))
        self.assertIsNone(options_host.field_error(error, ["angle"]), "a field the form lacks stays on the status line")
        self.assertIsNone(options_host.field_error(ValueError("bad"), ["bad"]), "a plain ValueError is unchanged")
        self.assertIsNone(options_host.field_error(None, ["x"]))

    def test_a_facade_refusal_naming_a_parameter_maps_to_its_field(self):
        refusal = types.SimpleNamespace(error_code="INVALID_INPUT", message="missing required parameter 'angle'")
        self.assertEqual(options_host.field_error(refusal, ["angle"]), ("angle", refusal.message))
        bare = types.SimpleNamespace(error_code="INVALID_INPUT", message="parameter 'distance' is a bare number")
        self.assertEqual(options_host.field_error(bare, ["distance"])[0], "distance")
        self.assertIsNone(options_host.field_error(refusal, ["distance"]))
        other = types.SimpleNamespace(error_code="UNSUPPORTED_OPERATION", message="parameter 'angle' x")
        self.assertIsNone(options_host.field_error(other, ["angle"]))

    def test_entry_problem_reasons(self):
        self.assertEqual(options_host.entry_problem("20/4 + 1", "length", "mm"), "")
        self.assertEqual(options_host.entry_problem("1 in + 5 mm", "length", "mm"), "")
        rows = [{"export_name": "wall", "value": 2.0, "dimension": "length"}]
        self.assertEqual(options_host.entry_problem("wall * 2", "length", "mm", rows), "")
        self.assertEqual(options_host.entry_problem("  ", "length", "mm"), "enter a value")
        self.assertIn("angle", options_host.entry_problem("3 deg", "length", "mm"))
        self.assertTrue(options_host.entry_problem("2*", "length", "mm"))
        self.assertTrue(options_host.entry_problem("nosuch + 1", "length", "mm"))

    def test_select_is_the_unarmed_state_and_s_stays_search(self):
        from Gui import statusbar
        self.assertEqual(toolmode.state_name(None), toolmode.SELECT)
        self.assertEqual(toolmode.state_name(types.SimpleNamespace(tool_id="Pull")), "Pull")
        prior = toolmode._ARMED[0]
        toolmode._ARMED[0] = None
        try:
            with patch.object(options_host, "_ACTIVE_TOOL", [""]):
                self.assertEqual(toolmode.current_state(), "Select")
        finally:
            toolmode._ARMED[0] = prior
        self.assertEqual(toolmode.key_table()["S"], "FoamCAD_CommandSearch")
        self.assertNotIn(toolmode.SELECT_KEY, toolmode.key_table())
        self.assertEqual(toolmode.key_table(include_select=True)[toolmode.SELECT_KEY], toolmode.SELECT)
        self.assertNotIn(toolmode.SELECT_KEY, toolmode.TOOL_KEYS, "Select never takes a letter from a tool")
        self.assertTrue(statusbar.IDLE_PROMPT.startswith("Select"))
        self.assertIn("S searches", statusbar.IDLE_PROMPT)

    def test_a_burst_of_picks_is_added_once_and_refusals_are_counted(self):
        from Gui import pick_list as pl
        model = pl.PickList((pl.Slot("faces", "Faces", ("Face",)),))
        model.add("Box.Face1")
        added, refused = pl.batch_picks(model, ["Box.Face1", "Box.Face2", "Box.Edge1", "Box.Face3",
                                                "Box.Vertex1", "Box.Face2"])
        self.assertEqual(added, [("Box.Face2", "faces"), ("Box.Face3", "faces")])
        self.assertEqual(refused, ["Box.Edge1", "Box.Vertex1"])
        self.assertEqual(model.refs("faces"), ["Box.Face1", "Box.Face2", "Box.Face3"])
        notice = pl.refused_notice(model, refused)
        self.assertTrue(notice.startswith("2 picks dropped: a edge does not go on any list here"), notice)
        self.assertEqual(pl.refused_notice(model, ["Box.Edge1"]), "a edge does not go on any list here.")
        self.assertEqual(pl.refused_notice(model, []), "")

    def test_handle_rescale_rules(self):
        from Gui import manipulator as m
        self.assertFalse(m.needs_rescale(1.0, 1.05))
        self.assertTrue(m.needs_rescale(1.0, 2.0))
        self.assertTrue(m.needs_rescale(1.0, .5))
        self.assertEqual(m.rescaled_translation((4.0, 0, 0), 1.0, 2.0), (2.0, 0.0, 0.0))
        camera = types.SimpleNamespace(height=types.SimpleNamespace(getValue=lambda: 200.0))
        self.assertAlmostEqual(m.handle_world_scale(camera, m._PARAMETER_HANDLE_FRACTION), 9.0)

    def test_handle_snap_rules(self):
        from Gui import manipulator as m
        self.assertEqual(m.snap_increment(1.26, .5), 1.5)
        self.assertEqual(m.snap_increment(-0.74, .5), -0.5)
        self.assertEqual(m.snap_increment(1.26, 0), 1.26, "0 turns the increment off")
        self.assertAlmostEqual(m.snap_to_point(10.0, (0, 0, 0), (0, 0, 2), (5, 5, 7)), 17.0)
        self.assertAlmostEqual(m.snap_to_point(10.0, (0, 0, 0), (0, 0, 1), (0, 0, 7), "cm"), 10.7)
        self.assertEqual(m.snap_to_point(3.0, (0, 0, 0), (0, 0, 0), (1, 1, 1)), 3.0)
        rows = [{"Object": "Box", "Component": "Face1", "x": 0, "y": 0, "z": 0},
                {"Object": "Box", "Component": "Edge2", "x": 1, "y": 2, "z": 3},
                {"Object": "Box", "Component": "Vertex4", "x": 4.1, "y": 5, "z": 6}]
        self.assertEqual(m.snap_target(rows), (4.1, 5.0, 6.0), "a vertex wins over an edge")
        self.assertEqual(m.snap_target(rows, lambda o, c: (4, 5, 6)), (4.0, 5.0, 6.0))
        self.assertEqual(m.snap_target(rows[:2]), (1.0, 2.0, 3.0))
        self.assertIsNone(m.snap_target(rows[:1]))
        self.assertIsNone(m.snap_target([{"Component": "Vertex1", "x": 0, "y": 0, "z": 0}]), "no object, no snap")


class RoundNineFrameworkTests(unittest.TestCase):
    """PLAN-021 round 9: A6-24 path field, A6-17 marked-face tint, A1-08 triad rescale."""

    def test_path_field_problems(self):
        import os
        import tempfile
        field = options_host.OptionField("source", "Source", "path", "", required=True)
        self.assertEqual(options_host.path_problem(field, "  "), "choose a file")
        folder = options_host.OptionField("out", "Folder", "path", "", path_mode="folder", required=True)
        self.assertEqual(options_host.path_problem(folder, ""), "choose a folder")
        self.assertEqual(options_host.path_problem(folder, tempfile.gettempdir()), "")
        self.assertTrue(options_host.path_problem(folder, os.path.join(tempfile.gettempdir(), "no_such_dir_r9")))
        optional = options_host.OptionField("source", "Source", "path", "")
        self.assertEqual(options_host.path_problem(optional, ""), "")
        self.assertTrue(options_host.path_problem(optional, "Z:/no/such/file.step").startswith("no such file"))
        self.assertEqual(options_host.path_problem(optional, __file__), "")
        save = options_host.OptionField("target", "Save to", "path", "", path_mode="save", required=True)
        self.assertEqual(options_host.path_problem(save, "Z:/new/part.step"), "", "a save path need not exist")

    def test_a_path_edit_is_a_pending_value_in_a_naming_form(self):
        fields = (options_host.OptionField("source", "Source", "path", ""),)
        self.assertTrue(options_host.has_pending_value(fields, {"source"}))

    def test_tint_groups_faces_by_object(self):
        groups = options_host.tint_groups(["Box.Face1", "Box.Face3", "Box.Face1", "Asm.Part.Face2",
                                           "Box.Edge1", "Box", "Box.FaceX"])
        self.assertEqual(groups, {"Box": [1, 3], "Part": [2]})
        self.assertEqual(options_host.tint_groups([]), {})

    def test_triad_rescale_rule_is_the_handle_rule(self):
        from Gui import manipulator as m
        self.assertTrue(callable(getattr(m.MoveTriadHandle, "rescale", None)))
        self.assertTrue(callable(getattr(m.ParameterHandle, "rescale", None)))
        camera = types.SimpleNamespace(height=types.SimpleNamespace(getValue=lambda: 100.0))
        self.assertAlmostEqual(m.handle_world_scale(camera), 5.2)
        self.assertEqual(m.rescaled_translation((1.0, 2.0, 0.0), 5.2, 2.6), (2.0, 4.0, 0.0))


class RoundBFixTests(unittest.TestCase):
    """PLAN-021 round B (build 2) fixes."""

    def test_digits_typed_in_the_view_go_to_the_value_box(self):
        from Gui import manipulator as m
        for key in "0123456789.-+":
            self.assertTrue(m.pill_takes_key(key), key)
        self.assertFalse(m.pill_takes_key("5", True), "Ctrl/Alt+5 stays a shortcut")
        self.assertFalse(m.pill_takes_key("p"), "a tool letter is not a value")
        self.assertFalse(m.pill_takes_key(""))
        self.assertFalse(m.pill_takes_key("12"))

    def test_a_pick_does_not_reopen_over_the_tools_own_form(self):
        self.assertTrue(toolmode.refires_on_pick(True, False, True, False))
        self.assertFalse(toolmode.refires_on_pick(True, False, True, True), "the open form commits, then retargets")
        self.assertFalse(toolmode.refires_on_pick(True, True, True, False))
        self.assertFalse(toolmode.refires_on_pick(True, False, False, False))

    def test_an_outgoing_form_leaves_its_replacements_tint(self):
        old, new = object(), object()
        self.assertTrue(options_host.marks_belong_to(old, old))
        self.assertFalse(options_host.marks_belong_to(new, old))
        self.assertTrue(options_host.marks_belong_to(None, old), "a tint made outside a form goes with any form")

    def test_a_snap_only_pulls_from_nearby(self):
        from Gui import manipulator as m
        self.assertTrue(m.snap_in_reach(4.8, 5.0, 0.5))
        self.assertFalse(m.snap_in_reach(4.8, -20.0, 0.5), "a far edge under the cursor does not make the drag jump")
        self.assertFalse(m.snap_in_reach(4.8, 4.8, 0.0), "no handle size, no snap")

    def test_enter_on_an_entry_that_is_not_a_value_names_its_field(self):
        class Box:
            def __init__(self, reason):
                self.reason = reason

            def _foamcad_problem(self):
                return self.reason

        class Line:
            def __init__(self, parent):
                self.parent = parent

            def parentWidget(self):
                return self.parent

        bad, good = Box("incomplete expression"), Box("")
        widgets = {"distance": (bad, None), "offset": (good, None)}
        self.assertEqual(options_host.enter_problem(bad, widgets), ("distance", "incomplete expression"))
        self.assertEqual(options_host.enter_problem(Line(bad), widgets), ("distance", "incomplete expression"),
                         "Enter lands on the spin box's line edit")
        self.assertEqual(options_host.enter_problem(good, widgets), (None, ""))
        self.assertEqual(options_host.enter_problem(Box("x"), widgets), (None, ""), "not a field of this form")

    def test_a_selection_first_form_is_the_current_state(self):
        prior = toolmode._ARMED[0]
        toolmode._ARMED[0] = None
        try:
            self.assertEqual(toolmode.current_state(open_tool="Pull"), "Pull")
            with patch.object(options_host, "_ACTIVE_TOOL", ["Move"]):
                self.assertEqual(toolmode.current_state(), "Move")
            with patch.object(options_host, "_ACTIVE_TOOL", [""]):
                self.assertEqual(toolmode.current_state(), toolmode.SELECT)
            toolmode._ARMED[0] = types.SimpleNamespace(tool_id="Fill")
            self.assertEqual(toolmode.current_state(open_tool="Pull"), "Fill", "an armed tool wins")
        finally:
            toolmode._ARMED[0] = prior

    def test_a_consumed_sketch_is_not_found_again_as_its_solid(self):
        # BUG-3886: Pad reopened on its own Pad and reported "'Pad' is a solid, not a sketch" after every commit
        shape = types.SimpleNamespace()
        objects = {"Sketch": types.SimpleNamespace(TypeId="Sketcher::SketchObject", Visibility=False, Shape=shape),
                   "Box": types.SimpleNamespace(TypeId="Part::Box", Visibility=False, Shape=shape),
                   "Pad": types.SimpleNamespace(TypeId="PartDesign::Pad", Visibility=True, Shape=shape)}
        document = types.SimpleNamespace(getObject=objects.get)
        self.assertIsNone(options_host._resolve_picks(document, (("D", "Sketch", ()),), ("Pad",)))
        self.assertEqual(options_host._resolve_picks(document, (("D", "Box", ()),), ("Pad",)), [("D", "Pad", ())])
        objects["Sketch"].Visibility = True
        self.assertEqual(options_host._resolve_picks(document, (("D", "Sketch", ()),), ("Pad",)),
                         [("D", "Sketch", ())])


class RoundCFixTests(unittest.TestCase):
    """PLAN-021 source round after build 2: BUG-2416/2408/2417 and the drag snap."""

    def test_remembered_values_are_only_those_valid_without_a_pick(self):
        from Gui import solid_options
        fields = {f.name: f for f in solid_options.fields("pad")}
        keep = {"length": (12.0, "mm"), "length2": (4.0, "mm"), "reversed": True, "symmetric": True,
                "taper": (3.0, "deg"), "start_offset": (1.0, "mm"), "merge": False,
                "end_condition": "Through All"}
        drop = {"thin": True, "thin_thickness": (2.0, "mm"), "thin_side": "Both", "direction": "Z",
                "end_condition": "Up To Vertex", "direction": solid_options.REFERENCE,
                "up_to": "Box.Vertex1", "direction_ref": "Box.Edge1"}
        for name, raw in keep.items():
            self.assertTrue(options_host.rememberable(fields[name], raw), name)
        for name, raw in drop.items():
            self.assertFalse(options_host.rememberable(fields[name], raw), (name, raw))
        for end in ("Up To Face", "Up To Body", "Up To Surface", "Offset"):
            self.assertFalse(options_host.rememberable(fields["end_condition"], end), end)
        for end in ("Dimension", "Up To First", "Up To Last", "Two Sides", "Symmetric", "Blind"):
            self.assertTrue(options_host.rememberable(fields["end_condition"], end), end)
        pick = options_host.OptionField("axis", "Axis", "choice", "X", ("X", "Picked edge"))
        self.assertFalse(options_host.rememberable(pick, "Picked edge"))
        text = options_host.OptionField("name", "Name", "text", "")
        self.assertFalse(options_host.rememberable(text, "Rib"))

    def test_options_memory_and_recall_drop_reference_values(self):
        from Gui import solid_options
        fields = solid_options.fields("pad")
        edited = {"length", "thin", "end_condition"}
        raws = {"length": (12.0, "mm"), "thin": True, "end_condition": "Up To Vertex"}
        memory = options_host.options_memory(fields, raws, {"length": (10.0, "mm"), "thin": False,
                                                             "end_condition": "Dimension"}, edited)
        self.assertEqual(set(memory["carry"]), {"length"})
        old = {"carry": {"thin": ["bool", True], "end_condition": ["choice", "Up To Vertex"],
                         "length": ["length", [12.0, "mm"]]}, "before": {}}
        now = {f.name: options_host._tuples(f.default) for f in fields}
        now["length"] = (10.0, "mm")
        self.assertEqual(set(options_host.recalled_options(old, fields, now)), {"length"},
                         "a memory stored before BUG-2408 is filtered too")

    def test_a_recalled_value_is_pending_until_applied(self):
        field = options_host.OptionField("distance", "Distance", "length", 0.0)
        applied = {"distance": (0.0, "mm")}
        self.assertEqual(options_host.changed_against((field,), {"distance": (5.0, "mm")}, applied,
                                                      {"distance"}), {"distance"})
        self.assertEqual(options_host.changed_against((field,), {"distance": (5.0, "mm")}, applied, set()), set())
        self.assertTrue(options_host.has_pending_value((field,), {"distance"}))

    def test_the_snap_reads_the_drag_events_position(self):
        from Gui import manipulator as m

        class Event:
            def getPosition(self):
                return (31.9, 47.2)

        self.assertEqual(m.drag_event_position(types.SimpleNamespace(getEvent=lambda: Event())), (31, 47))
        self.assertIsNone(m.drag_event_position(types.SimpleNamespace(getEvent=lambda: None)))
        self.assertIsNone(m.drag_event_position(object()))
        owner = types.SimpleNamespace(_snap_at=None)
        self.assertIsNone(m._snap_point_under_cursor(owner), "no drag position, no snap (never the OS cursor)")

    def test_retire_is_reentrant_and_survives_a_failing_step(self):
        logged = []

        class Hosted:
            def release(self):
                raise RuntimeError("Internal C++ object (PySide6.QtCore.QTimer) already deleted")

        class Dock(_Dock):
            def close(self):
                self.events.append(("close",))
                options_host._retire(self)  # a Close filter retiring again (BUG-2417)

            def setObjectName(self, name):
                self.events.append(("name", name))

        dock = Dock()
        dock._foamcad_hosted = Hosted()
        with patch.object(options_host.FoamGui, "getMainWindow", lambda: None, create=True), \
                patch.object(options_host, "user_error", logged.append):
            options_host._retire(dock)
            options_host._retire(dock)  # a late second retire does nothing
        self.assertEqual(dock.events, [("close",), ("name", options_host.RETIRED_DOCK_NAME),
                                       ("setParent", None), ("deleteLater",)])
        self.assertTrue(dock._foamcad_retired)
        self.assertFalse(hasattr(dock, "_foamcad_hosted"))
        self.assertEqual(len(logged), 1)
        self.assertIn("RuntimeError", logged[0])
        self.assertNotIn(id(dock), options_host._RETIRING)

    def test_name_surface_validate_repro_empty_display_name(self):
        # Repro for the Name Surface traceback (commands.py _install_export_validation.validate): with the
        # export box blank it asks for a suggestion from the Name box, which is '' when the form opens.
        from foamcad.semantic.names import suggest_export_name
        for display in ("", "   ", "日本"):
            with self.assertRaises(ValueError) as caught:
                suggest_export_name(display)
            self.assertIn("contains no characters usable", str(caught.exception))
        self.assertEqual(suggest_export_name("Inlet Main"), "inlet_main")

    def test_a_receipt_is_never_read_as_a_result(self):
        import inspect
        receipt = types.SimpleNamespace(add_done_callback=lambda _cb: None, done=False)
        self.assertTrue(options_host.is_receipt(receipt))
        self.assertFalse(options_host.is_receipt(types.SimpleNamespace(status="COMMITTED", message="")))
        self.assertFalse(options_host.is_receipt(None))
        source = inspect.getsource(options_host.show_options)
        # run(): the guard sits before the preview status read that would trip ResultPending
        self.assertLess(source.rindex("if is_receipt(result):"), source.index("preview_status = str("))

    def test_a_retired_dock_is_never_the_open_form(self):
        old, new = types.SimpleNamespace(_foamcad_retired=True), types.SimpleNamespace()
        self.assertIs(options_host.live_form([old, new]), new)
        self.assertIsNone(options_host.live_form([old]))

    def test_an_event_filter_error_is_logged_not_left_pending(self):
        try:
            from PySide6 import QtCore, QtGui, QtWidgets
        except ImportError:  # pragma: no cover
            self.skipTest("no Qt")
        logged = []

        def boom(_watched, _event):
            raise RuntimeError("Cannot access attribute 'removeDraggerCallback' of deleted object")

        with (patch.object(options_host, "user_error", logged.append),
              patch.object(options_host, "_qt", lambda: (QtCore, QtGui, QtWidgets)),
              patch.object(options_host, "_FILTER_CLASS", [None])):
            flt = options_host._event_filter(boom, None)
            self.assertFalse(flt.eventFilter(None, QtCore.QEvent(QtCore.QEvent.Close)))
        self.assertIn("removeDraggerCallback", logged[0])


class RoundDFixTests(unittest.TestCase):
    """BUG-2446 (a model's direction is not remembered) and BUG-2448 (an unarmed pick fills the empty field)."""

    FLOW = options_host.OptionField("flow_axis", "Flow axis", "choice", "+x",
                                    ("+x", "-x", "+y", "-y", "+z", "-z"), remember=False)
    MODE = options_host.OptionField("mode", "Method", "choice", "Equal distance", ("Equal distance", "Two distances"))

    def test_a_remembered_flow_axis_is_not_restored_and_a_mode_is(self):
        fields = (self.FLOW, self.MODE)
        defaults = {"flow_axis": "+x", "mode": "Equal distance"}
        memory = options_host.options_memory(fields, {"flow_axis": "+y", "mode": "Two distances"}, defaults,
                                             {"flow_axis", "mode"})
        self.assertEqual(set(memory["carry"]), {"mode"})
        old = {"carry": {"flow_axis": ["choice", "+y"], "mode": ["choice", "Two distances"]}, "before": {}}
        self.assertEqual(options_host.recalled_options(old, fields, defaults), {"mode": "Two distances"})

    def test_remember_is_a_field_property_not_a_name_match(self):
        thin = options_host.OptionField("thin_like", "Thin-ish", "bool", False)
        self.assertTrue(options_host.rememberable(thin, True), "no name matching left")
        ends = options_host.OptionField("end", "End", "choice", "Dimension", ("Dimension", "Up To Face"),
                                        remember=options_host.NO_REFERENCE_ENDS)
        self.assertTrue(options_host.rememberable(ends, "Up To First"))
        self.assertFalse(options_host.rememberable(ends, "Up To Face"))

    #: Same names that describe how the user works, not one model: an export file's up-axis convention and
    #: the zebra stripes' screen direction.
    PREFERENCES = {("commands_export.py", "up_axis"), ("commands_gp7.py", "direction")}

    def test_every_flow_and_up_axis_field_is_defined_not_remembered(self):
        import ast
        import os
        gui = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Gui")
        model_names = {"flow_axis", "flow_direction", "up_axis", "direction", "axis", "plane", "normal",
                       "side", "reference", "target", "target_body", "thin", "thin_side"}
        found = []
        for name in sorted(os.listdir(gui)):
            if not name.endswith(".py"):
                continue
            with open(os.path.join(gui, name), encoding="utf-8") as source:
                tree = ast.parse(source.read())
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "OptionField" and node.args
                        and isinstance(node.args[0], ast.Constant) and node.args[0].value in model_names):
                    kind = (node.args[2].value if len(node.args) > 2 and isinstance(node.args[2], ast.Constant)
                            else "length")
                    if kind not in ("choice", "bool") or (name, node.args[0].value) in self.PREFERENCES:
                        continue
                    found.append((name, node.lineno, node.args[0].value))
                    marked = [k for k in node.keywords if k.arg == "remember"]
                    self.assertTrue(marked and isinstance(marked[0].value, ast.Constant)
                                    and marked[0].value.value is False,
                                    "%s:%d %s is remembered" % (name, node.lineno, node.args[0].value))
        self.assertGreater(len(found), 40)
        self.assertIn("flow_axis", {entry[2] for entry in found})

    @staticmethod
    def _remembered(command):
        """{field name: remembered} of the OptionFields made in Gui/commands.py's class *command*."""
        import ast
        import os
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Gui", "commands.py")
        with open(path, encoding="utf-8") as source:
            tree = ast.parse(source.read())
        cls = next(node for node in ast.walk(tree) if isinstance(node, ast.ClassDef) and node.name == command)
        remembered = {}
        for node in ast.walk(cls):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "OptionField" and node.args
                    and isinstance(node.args[0], ast.Constant)):
                marked = [k for k in node.keywords if k.arg == "remember"]
                remembered[node.args[0].value] = not (marked and isinstance(marked[0].value, ast.Constant)
                                                      and marked[0].value.value is False)
        return remembered

    def test_the_datum_placement_values_are_not_remembered(self):
        """W7-X35: Datum's Offset/Angle/... describe one plane on its picks, like Mode; a remembered Offset 20
        put the next Midplane of a 10 mm box at z = -15 (datum_tool_gui_check 4b)."""
        remembered = self._remembered("CreateDatum")
        placement = ("mode", "offset", "angle", "rotation", "flip", "parameter",
                     "position_x", "position_y", "position_z")
        self.assertEqual({name: remembered.get(name) for name in placement}, dict.fromkeys(placement, False))
        self.assertTrue(remembered["kind"] and remembered["size"])  # how the user works is still remembered

    def test_the_datum_edit_values_are_not_remembered(self):
        """W7-X35: Move/Rotate Datum's Distance, Rotate by and Flip are one edit of one datum; a remembered
        Distance 10 from the previous move was applied again with the next 30 deg turn about an edge (the datum
        left the edge: datum_tool_gui_check 6)."""
        remembered = self._remembered("EditDatum")
        edit = ("distance", "angle", "hinge", "flip")
        self.assertEqual({name: remembered.get(name) for name in edit}, dict.fromkeys(edit, False))

    def _pick(self, name, kinds=(), limit=1, enabled=True):
        return options_host.OptionField(name, name.title(), "pick", "", kinds=kinds, limit=limit, enabled=enabled)

    def test_an_unarmed_pick_fills_the_first_empty_field_that_takes_it(self):
        fields = (self._pick("face", ("Face",)), self._pick("edge", ("Edge",)), self._pick("other", ("Face",)))
        raws = {"face": "Box.Face1", "edge": "", "other": ""}
        self.assertEqual(options_host.unarmed_pick(fields, raws, ["Box.Face4"]), ("fill", "other", ("Box.Face4",)))
        self.assertEqual(options_host.unarmed_pick(fields, raws, ["Box.Edge2"]), ("fill", "edge", ("Box.Edge2",)))
        body = (self._pick("target", ("Body",)),)
        self.assertEqual(options_host.unarmed_pick(body, {"target": ""}, ["Pad.Face2"]), ("fill", "target", ("Pad",)))

    def test_an_unarmed_pick_no_empty_field_takes_changes_nothing_and_says_why(self):
        fields = (self._pick("face", ("Face",)), self._pick("edge", ("Edge",)))
        route, name, text = options_host.unarmed_pick(fields, {"face": "Box.Face1", "edge": ""}, ["Box.Face4"])
        self.assertEqual((route, name), ("refuse", ""), "a filled field is never replaced")
        self.assertIn("an edge for Edge", text)

    def test_no_empty_shown_enabled_field_leaves_the_target_rules(self):
        fields = (self._pick("face", ("Face",)), self._pick("off", ("Face",), enabled=False),
                  self._pick("hidden", ("Face",)))
        raws = {"face": "Box.Face1", "off": "", "hidden": ""}
        self.assertEqual(options_host.unarmed_pick(fields, raws, ["Box.Face4"], shown={"face", "off"}),
                         ("none", "", ""))
        self.assertEqual(options_host.unarmed_pick(fields, raws, [], shown=None), ("none", "", ""))

    def test_an_optional_field_never_swallows_a_click_the_target_rule_takes(self):
        up_to = options_host.OptionField("up_to", "Up to", "pick", "", kinds=("Face",), limit=1,
                                         takes_unarmed_pick=False)
        advanced = options_host.OptionField("direction_ref", "Direction", "pick", "", kinds=("Edge", "Face"),
                                            limit=1, group="Advanced")
        raws = {"up_to": "", "direction_ref": ""}
        self.assertEqual(options_host.unarmed_pick((up_to, advanced), raws, ["Box.Face2"]), ("none", "", ""),
                         "Pull: a click on another face re-targets")
        main = self._pick("base", ("Body",))
        self.assertEqual(options_host.unarmed_pick((main, up_to), {"base": "", "up_to": ""}, ["Box.Face2"]),
                         ("fill", "base", ("Box",)), "the main target field takes it while it is empty")

    def test_pulls_up_to_box_is_defined_not_to_take_an_unarmed_pick(self):
        import ast
        import os
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Gui", "commands.py")
        with open(path, encoding="utf-8") as source:
            tree = ast.parse(source.read())
        pull = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "Pull")
        up_to = [n for n in ast.walk(pull) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "OptionField"
                 and n.args and getattr(n.args[0], "value", None) == "up_to"]
        self.assertTrue(up_to)
        for call in up_to:
            flag = [k for k in call.keywords if k.arg == "takes_unarmed_pick"]
            self.assertTrue(flag and flag[0].value.value is False, "Pull's Up to swallows re-target clicks")

    def test_stamp_refs(self):
        stamp = (("Doc", "Box", ("Face1", "Edge2")), ("Doc", "Pad", ()))
        self.assertEqual(options_host.stamp_refs(stamp), ["Box.Face1", "Box.Edge2", "Pad"])

    def test_an_armed_field_wins_and_an_unarmed_pick_commits_nothing(self):
        import inspect
        source = inspect.getsource(options_host.show_options)
        armed = source.index("last_seen[0] = current  # 2C.1")
        self.assertLess(armed, source.index("take_unarmed_pick(current)"), "the armed branch returns first")
        self.assertLess(source.index("take_unarmed_pick(current)"), source.index("response = selection_response("))
        body = source[source.index("def take_unarmed_pick"):source.index("def retarget")]
        for commit in ("leave(", "apply_values(", "rerun(", "run("):
            self.assertNotIn(commit, body)



class HiddenMemoryTests(unittest.TestCase):
    """BUG-2739 (D5): only fields on screen are remembered; a recalled non-default value opens its group."""

    FIELDS = (options_host.OptionField("distance", "Distance", "length", 0.0),
              options_host.OptionField("draft", "Draft", "angle", 0.0, group="Advanced"))
    OPENED = {"distance": (0.0, "mm"), "draft": (0.0, "deg")}

    def test_a_field_in_a_closed_group_is_not_remembered_and_forgets_its_old_value(self):
        raws = {"distance": (5.0, "mm"), "draft": (10.0, "deg")}
        previous = {"carry": {"draft": ["angle", [10.0, "deg"]]}, "before": {"draft": [0.0, "deg"]}}
        memory = options_host.options_memory(self.FIELDS, raws, self.OPENED, {"distance", "draft"}, previous,
                                             shown={"distance"})
        self.assertEqual(set(memory["carry"]), {"distance"})
        self.assertNotIn("draft", memory["before"])
        shown = options_host.options_memory(self.FIELDS, raws, self.OPENED, {"distance", "draft"},
                                            shown={"distance", "draft"})
        self.assertEqual(set(shown["carry"]), {"distance", "draft"})

    def test_a_recalled_non_default_value_opens_its_group(self):
        self.assertEqual(options_host.groups_to_reveal(self.FIELDS, {"draft": (10.0, "deg")}, self.OPENED),
                         {"Advanced"})
        self.assertEqual(options_host.groups_to_reveal(self.FIELDS, {"draft": (0.0, "deg")}, self.OPENED), set())
        self.assertEqual(options_host.groups_to_reveal(self.FIELDS, {"distance": (5.0, "mm")}, self.OPENED), set())

    def test_memory_is_kept_per_tool(self):
        store = {}
        with patch.object(options_host, "_stored", lambda group, key, value=None: (
                store.__setitem__(key, value if isinstance(value, str) else __import__("json").dumps(value))
                if value is not None else store.get(key, ""))):
            options_host.save_options("Pull", {"carry": {"draft": ["angle", [10.0, "deg"]]}, "before": {}})
            self.assertEqual(options_host.load_options("Pad"), {})
            self.assertIn("draft", options_host.load_options("Pull")["carry"])
            options_host.save_options("Pull", {})  # Reset
            self.assertFalse((options_host.load_options("Pull") or {}).get("carry"))


class EnterOnUntouchedDefaults(unittest.TestCase):
    """PLAN-027 D5 (BUG-3589, 3674, 3765, 3932). GUI replay: Fillet or Scale, pick, Enter (focus + prompt), Enter."""

    FIELDS = (options_host.OptionField("factor", "Factor", "number", 2.0),
              options_host.OptionField("name", "Name", "text", ""))

    def prompts(self, shown=("factor", "name"), touched=False, primed=False, fields=None):
        return options_host.enter_prompts(fields or self.FIELDS, set(shown), touched=touched, primed=primed)

    def test_the_first_enter_asks_and_the_second_applies(self):
        self.assertTrue(self.prompts())
        self.assertFalse(self.prompts(primed=True))

    def test_a_typed_value_applies_at_once(self):
        self.assertFalse(self.prompts(touched=True))

    def test_a_form_of_picks_only_applies_at_once(self):
        """BUG-4221 (lead ruling Q-A4): a form with any editable field asks once; one of picks only applies."""
        self.assertTrue(self.prompts(shown=("name",)))  # Combine with Merge gap in a closed group: Name asks
        self.assertTrue(self.prompts(fields=self.FIELDS[1:]))
        self.assertFalse(self.prompts(shown=()))

    def test_click_outside_accepts_a_typed_value_and_leaves_a_default(self):
        def click(changed, edited):
            pending = (options_host.has_pending_value(self.FIELDS, changed, any_setting=True)
                       or options_host.typed_value(self.FIELDS, edited))
            return options_host.leave_action("empty_click", auto_apply=True, pending=pending)
        self.assertEqual(click((), ()), "none")
        self.assertEqual(click(("factor",), ("factor",)), "commit")
        self.assertEqual(click((), ("factor",)), "commit")  # the default typed again

    def test_enter_in_the_view_uses_the_forms_enter(self):
        dock = types.SimpleNamespace(_foamcad_apply="apply", _foamcad_enter="enter")
        self.assertEqual(toolmode.enter_call(dock), "enter")
        self.assertEqual(toolmode.enter_call(types.SimpleNamespace(_foamcad_apply="apply")), "apply")
        self.assertIsNone(toolmode.enter_call(None))

    def test_a_value_typed_in_the_canvas_box_is_the_users_edit(self):
        """BUG-3932: Draft's label typed 6 and a click outside applied nothing: the form took it for a default."""
        edited = set()
        manipulator.note_typed(types.SimpleNamespace(_foamcad_note_edit=edited.add), "angle")
        self.assertEqual(edited, {"angle"})
        manipulator.note_typed(types.SimpleNamespace(), "angle")


class _CopyBox:
    def __init__(self, hidden=False):
        self.hidden, self.checked = hidden, False

    def isHidden(self):
        return self.hidden

    def setChecked(self, on):
        self.checked = on


class KeepToolOpenWithoutSchema(unittest.TestCase):
    """PLAN-027 D14 (BUG-3934). GUI replay: Keep tool open on, Draft a face, Done: the Draft panel stays."""

    def test_a_tool_with_no_schema_re_arms_with_its_panel(self):
        source = (Path(options_host.__file__)).read_text(encoding="utf-8")
        kept = source[source.index("    def rearm(mode):"):source.index("    def field_interaction(")]
        self.assertIn("show_context_summary(mode.tool_id, toolmode_title(mode))", kept)  # D-B048-11
        self.assertEqual(kept.count("lifecycle.arm(mode)"), 1)  # every kept-open route goes through rearm
        self.assertFalse(toolmode.has_options("Draft"))


class PullOpensOnModify(unittest.TestCase):
    """PLAN-027 D7 (BUG-3670). GUI replay: Pull with New body, Done, Pull again (also in a new window): Modify."""

    def test_the_result_opens_on_modify(self):
        gui = Path(options_host.__file__).parent
        for name in ("commands.py", "commands_gp7.py"):
            source = (gui / name).read_text(encoding="utf-8")
            self.assertIn('OptionField("result_policy", "Result", "choice", "Modify", ', source, name)
        self.assertFalse(options_host.RECALL_LAST_USED)  # the stale New body was the last window's value


class CtrlDragCopies(unittest.TestCase):
    """PLAN-027 D1 (BUG-3559, 3678, 3560). GUI replay: Ctrl-drag a Move arrow, Done, then a plain drag and Done."""

    CTRL = 4

    def drag(self, pressed, held=0, count=1, hidden=False):
        box = _CopyBox(hidden)
        dock = types.SimpleNamespace(_foamcad_tool_id="Move", _foamcad_fields={"copy": (box, None)})
        qt = types.SimpleNamespace(Qt=types.SimpleNamespace(ControlModifier=self.CTRL))
        widgets = types.SimpleNamespace(QApplication=types.SimpleNamespace(keyboardModifiers=lambda: held))
        pointer = dict(manipulator._POINTER, modifiers=pressed, count=count)
        with patch.object(options_host, "_qt", lambda: (qt, None, widgets)),                 patch.dict(manipulator._POINTER, pointer):
            return manipulator.ctrl_drag_copy(dock), box.checked

    def test_ctrl_on_the_press_copies(self):
        self.assertEqual(self.drag(self.CTRL), (True, True))
        self.assertEqual(self.drag(0, held=self.CTRL), (True, True))

    def test_a_plain_drag_moves(self):
        self.assertEqual(self.drag(0), (False, False))
        self.assertEqual(self.drag(self.CTRL, count=0), (False, False))  # nothing tracks the view: an old press

    def test_a_target_that_cannot_copy_moves(self):
        self.assertEqual(self.drag(self.CTRL, hidden=True), (False, False))  # Move Face, target Face

    def test_the_copy_lasts_one_run(self):
        self.assertIn("copy", options_host.per_run_fields("Move"))
        self.assertEqual(options_host.per_run_fields("Pull"), set())
        dock = types.SimpleNamespace(_foamcad_per_run={"result_policy"})  # Pull's Ctrl-drag: Copy face
        self.assertEqual(options_host.per_run_fields("Pull", dock), {"result_policy"})

    def test_a_form_opening_on_a_check_box_focuses_its_value(self):
        fields = (options_host.OptionField("copy", "Copy", "bool", False),
                  options_host.OptionField("position_x", "Position X", default=0.0))
        self.assertEqual(options_host.initial_focus_field(fields, {"copy": True, "position_x": True}), "position_x")
        self.assertEqual(options_host.initial_focus_field(fields[:1], {"copy": True}), "copy")

    def test_move_shows_the_copy_box_first(self):
        source = (Path(options_host.__file__).parent / "commands_direct.py").read_text(encoding="utf-8")
        body = source[source.index("class _PlacementCommand("):source.index("def _bind_pivot(")]
        self.assertLess(body.index("OptionField('copy'"), body.index("OptionField('position_'"))


class LaneDProposals(unittest.TestCase):
    """PLAN-027 B on lane D's proposals (D/FIXES.md). GUI replay: BUG-3972/3716 stack, BUG-3617 Done then Esc."""

    def test_a_deleted_child_skips_the_reparent(self):
        """BUG-3972/3716: setParent(None) on a dock with a deleted child faulted in Qt's style propagation."""
        dead = object()
        with patch.object(options_host, "_qt_alive", lambda widget: widget is not dead):
            self.assertTrue(options_host.reparent_safe("dock", ["a", "b"]))
            self.assertFalse(options_host.reparent_safe("dock", ["a", dead]))
            self.assertFalse(options_host.reparent_safe(dead, []))

    def test_retire_skips_set_parent_and_delete_on_a_dead_dock(self):
        dock = _Dock()
        dock.setObjectName = lambda name: None
        with patch.object(options_host.FoamGui, "getMainWindow", lambda: None, create=True), \
                patch.object(options_host, "_qt_alive", lambda widget: False), \
                patch.object(options_host.sys, "stderr", types.SimpleNamespace(write=dock.events.append)):
            options_host._retire(dock)
        self.assertNotIn(("setParent", None), dock.events)
        self.assertNotIn(("deleteLater",), dock.events)
        self.assertIn("[FoamCAD] retire: dock or child already deleted, setParent skipped\n", dock.events)

    def test_an_explicit_commit_still_running_is_left_to_finish(self):
        """BUG-3617: Done/Enter then a close (Esc, Cancel) cancelled the committed job."""
        for reason in ("enter", "done", "tool_switch"):
            self.assertTrue(options_host.keeps_commit_on_close(reason, True), reason)
            self.assertFalse(options_host.keeps_commit_on_close(reason, False), reason)
        self.assertFalse(options_host.keeps_commit_on_close("empty_click", True))


class ToolsOpenAtTheirDeclaredDefault(unittest.TestCase):
    """PLAN-027 B systemic item 6 (BUG-3556/3602/3633/3670/3678/3698/3700/3717/3800/3879).

    A stored memory (Pull Result 'New body' and Distance 22 left by this or another window, Combine left at
    Subtract) is not applied when a form opens. GUI replay for the lead: Pull, Combine (Merge button), Move
    Body ('Move a copy') and New Sketch Offset each open at their default after a use with other values, and
    a second window does not inherit them.
    """

    FIELDS = [options_host.OptionField("distance", "Distance", "length", 0.0),
              options_host.OptionField("result_policy", "Result", "choice", "Modify", ("Modify", "New body")),
              options_host.OptionField("operation", "Operation", "choice", "Merge", ("Merge", "Subtract"))]
    OPENED = {"distance": (0.0, "mm"), "result_policy": "Modify", "operation": "Merge"}
    STORED = {"carry": {"distance": ["length", [22.0, "mm"]], "result_policy": ["choice", "New body"],
                        "operation": ["choice", "Subtract"]},
              "before": {"distance": [0.0, "mm"], "result_policy": "Modify", "operation": "Merge"}}

    def test_a_stored_memory_is_not_recalled(self):
        with patch.object(options_host, "load_options", lambda tool_id: self.STORED):
            self.assertTrue(options_host.recalled_options(self.STORED, self.FIELDS, self.OPENED))  # it would apply
            self.assertEqual(options_host.opening_recall("Pull", self.FIELDS, self.OPENED), {})

    def test_a_commit_writes_nothing_another_window_reads(self):
        self.assertFalse(options_host.RECALL_LAST_USED)
        source = __import__("inspect").getsource(options_host)
        self.assertIn("if RECALL_LAST_USED:\n                    save_options(tool_id, options_memory(",
                      source.replace("\r\n", "\n"))


if __name__ == '__main__':
    unittest.main()
