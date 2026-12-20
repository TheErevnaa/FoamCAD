# SPDX-License-Identifier: LGPL-2.1-or-later
"""R5 WP-H: the armed-tool contract, checked without a GUI.

What can honestly be tested here is the *contract*, not the interaction. A
mouse press reaching an event filter, a Coin pick turning into a sub-element
name, a dock swapping its form -- those need a session with a window, and they
are the GUI probe's job, not this file's. `Test/test_drag.py` draws the same
line for the same reason.

What is testable here is everything that decides what the interaction *means*:
which commands arm, what each one accepts, when it is ready, what the prompt
says, and -- the part that actually rots -- whether the registry still
corresponds to the commands it claims to describe. A mode naming an operation
no command runs is a plan item that reports as done and does nothing, so the
correspondence is asserted in both directions against the command modules'
own source.

Anti-vacuity, as in R4: every loop counts what it audited against the
registry's own totals, so a walk that silently skips a tool cannot pass.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path


_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(_MODULE / "Gui"))

from toolmode import (  # noqa: E402
    KEY_CANCEL,
    KEY_COMPLETE,
    KINDS,
    MODES_BY_OPERATION,
    TOOL_MODES,
    accepts,
    describe,
    filter_for,
    has_options,
    kind_of,
    kind_of_pick,
    modal_tools,
    mode_for,
    mode_for_operation,
    qualifying,
    ready,
    selection_summary,
)

# Every module `discover_family_commands()` merges, not a hand-picked pair: a
# mode naming a command that only exists in an unscraped family module would
# read as unregistered, and -- worse -- a modal command living in a family
# module nobody scrapes would never be audited at all.
_COMMAND_MODULES = tuple(
    sorted(
        "Gui/" + path.name
        for path in _MODULE.joinpath("Gui").glob("commands*.py")
    )
)


def _source(relative_path: str) -> str:
    return _MODULE.joinpath(relative_path).read_text(encoding="utf-8")


def _registered_commands() -> dict[str, str]:
    """{command name: operation id} read from the command modules' own source.

    Parsed rather than imported: `commands.py` imports FoamCAD at module scope,
    and a contract test that needs the application running is a contract test
    nobody runs.
    """
    registered: dict[str, str] = {}
    for relative_path in _COMMAND_MODULES:
        tree = ast.parse(_source(relative_path))
        operations: dict[str, str] = {}
        bases: dict[str, tuple[str, ...]] = {}
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            bases[node.name] = tuple(
                getattr(base, "id", "") for base in node.bases
            )
            for statement in node.body:
                if (
                    isinstance(statement, ast.Assign)
                    and getattr(statement.targets[0], "id", "") == "operation_id"
                    and isinstance(statement.value, ast.Constant)
                ):
                    operations[node.name] = statement.value.value
        # A family module's commands often set `operation_id` on a shared base
        # class and register the subclasses. Resolving through the bases keeps
        # those from reading as "no operation" -- which would make the
        # correspondence assertion below pass by finding nothing.
        for _ in range(len(bases)):
            for name, parents in bases.items():
                if name in operations:
                    continue
                for parent in parents:
                    if parent in operations:
                        operations[name] = operations[parent]
                        break
        for node in tree.body:
            name = ""
            if isinstance(node, ast.AnnAssign):
                name = getattr(node.target, "id", "")
            elif isinstance(node, ast.Assign):
                name = getattr(node.targets[0], "id", "")
            if name != "COMMANDS" or not isinstance(node.value, ast.Dict):
                continue
            for key, value in zip(node.value.keys, node.value.values):
                registered[key.value] = operations.get(getattr(value, "id", ""), "")
    return registered


def _guide_columns() -> dict:
    """`GUIDES` read from source: `toolguides.py` imports FoamGui at module
    scope, and the correspondence it holds is worth checking without a running
    application."""
    tree = ast.parse(_source("Gui/toolguides.py"))
    for node in tree.body:
        target = (
            getattr(getattr(node, "target", None), "id", "")
            if isinstance(node, ast.AnnAssign)
            else getattr(getattr(node, "targets", [None])[0], "id", "")
        )
        if target == "GUIDES" and isinstance(node.value, ast.Dict):
            return ast.literal_eval(node.value)
    raise AssertionError("GUIDES not found in Gui/toolguides.py")


def _method_source(relative_path: str, class_name: str, method_name: str) -> str:
    source = _source(relative_path)
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef) or node.name != class_name:
            continue
        for member in node.body:
            if isinstance(member, ast.FunctionDef) and member.name == method_name:
                return ast.get_source_segment(source, member) or ""
    raise AssertionError(
        "%s.%s not found in %s" % (class_name, method_name, relative_path)
    )


class TestRegistryCorresponds(unittest.TestCase):
    """The registry describes commands that exist, and describes them right."""

    def test_the_scrape_covers_every_family_module(self):
        """`discover_family_commands()` merges these; the audit must see them all."""
        families = sorted(
            "Gui/" + path.name for path in _MODULE.joinpath("Gui").glob("commands*.py")
        )
        self.assertGreater(len(families), 5, "family modules vanished")
        self.assertEqual(list(_COMMAND_MODULES), families)
        registered = _registered_commands()
        # The local agent session opens a document connection; it is a UI
        # entrypoint, not a facade operation or capability-matrix row.
        session_entrypoints = {
            "FoamCAD_StartAgentSession", "FoamCAD_AssemblyCopy",
            "FoamCAD_AssemblyIsolate", "FoamCAD_AssemblyExitIsolation",
            # Read-only solver report for the sketch in edit (TI-C-012).
            "FoamCAD_SketchValidate",
            # Help and display-only commands (D-03/D-04/D-05/D-07).
            "FoamCAD_CommandSearch", "FoamCAD_KeyboardShortcuts", "FoamCAD_QuickStart",
            "FoamCAD_IsolateSelection", "FoamCAD_ExitIsolation",
            # Zebra / isophote stripes are a view effect, not a model change (SM-31).
            "FoamCAD_Zebra",
            # Curvature map and combs, likewise a view effect (SM-32).
            "FoamCAD_CurvatureMap",
            # Dispatches to the DOC.EXPORT.* operation the file dialog picks; the "with Options" variant
            # opens the same command's Options form first (A6-23).
            "FoamCAD_Export", "FoamCAD_ExportWithOptions",
            # Std_Revert, active only for a document that has a file (BUG-355).
            "FoamCAD_Revert",
            # Holds and releases the document's stock recompute flag (BUG-083).
            "FoamCAD_HoldRebuild",
            # Wrappers around stock Copy / Select All / Dependency Graph / selection
            # bounding box that add feedback or state; they edit no model (R6 rows 6, 13, 14).
            "FoamCAD_Copy", "FoamCAD_SelectAll", "FoamCAD_DependencyGraph",
            "FoamCAD_BoundingBox",
            # Std_Paste after the commands still running in the document (PERF r7, BUG-2597).
            "FoamCAD_Paste",
            # Start the native Sketcher rectangle tool in its 3-point methods (SK-1); no facade op.
            "FoamCAD_SketchRectangle3", "FoamCAD_SketchRectangle3Center",
            # PLAN-021 A3-14: start the native Move / Rotate tool with Copies raised; no facade op.
            "FoamCAD_SketchLinearPattern", "FoamCAD_SketchCircularPattern",
            # PLAN-021 A3-11: flips the sketch view's Autoconstraints (view state, no model edit).
            "FoamCAD_SketchAutoConstraints",
            # PLAN-024 4-I: flips the Sketcher's SnapToGrid preference (a setting, no model edit, no undo step).
            "FoamCAD_SketchSnapToGrid",
            # View and shell commands (A10): named views, image / turntable capture and the
            # opt-in update check act on the view or the shell, not the model.
            "FoamCAD_NamedViews", "FoamCAD_SaveNamedView", "FoamCAD_CaptureImage",
            "FoamCAD_Turntable", "FoamCAD_CheckForUpdates",
            # Enter and leave the Edit in Context mode (AS-10, B8): a UI session over CAD.CONTEXT.*, which
            # the other In context commands name; entering or leaving edits no model.
            "FoamCAD_ContextEdit", "FoamCAD_ContextExit",
            # PLAN-027 D17: opens or brings forward a component's file; edits no model.
            "FoamCAD_OpenPart",
            # The see-through variant of FoamCAD_AssemblyIsolate (above): a view state only.
            "FoamCAD_AssemblyIsolateTransparent",
            # Record / replay a macro of facade calls; each replayed step runs its own operation id
            # through `invoke`, the recorder itself is no operation (A-macro, wave D).
            "FoamCAD_MacroRecord", "FoamCAD_MacroPlay",
            # Selection helpers (edge loop / ring, similar by size / colour) change the selection,
            # not the model.
            "FoamCAD_SelectEdgeLoop", "FoamCAD_SelectEdgeRing", "FoamCAD_SelectBySize",
            "FoamCAD_SelectByColour",
            # BUG-2953: Select All Instances (the object and every link to it) changes the selection only.
            "FoamCAD_SelectAllInstances",
            # Zips logs and version details for support; edits no model (BUG register, wave E).
            "FoamCAD_SupportBundle",
            # BUG-4653: opens the recovery review; restoring makes a new document, the command edits none.
            "FoamCAD_DocumentRecovery",
            # PLAN-032 D, F: lists in the File tab; they open a file, a page or a menu and edit no model.
            "FoamCAD_RecentFiles", "FoamCAD_ProjectFiles", "FoamCAD_Samples", "FoamCAD_WhatsNew",
            # Face focus (PLAN-016 §4.6): a session display state over the view provider, no model edit.
            "FoamCAD_FocusFaces", "FoamCAD_FocusFacesWireframe", "FoamCAD_FocusFacesTransparent",
            "FoamCAD_FocusOtherFaces", "FoamCAD_ExitFocus",
            # Its operation_id is a property (Auto picks CAD.LOFT / SWEEP / SURFACE.SWEEP2 / FILL /
            # NETWORK from the picked curves), which this source scrape cannot read.
            "FoamCAD_SurfaceFromCurves",
            # PLAN-024 1-I (BUG-2778): turns the view to the picked face, as MCP view_set align_to does.
            "FoamCAD_AlignToSelection",
            # PLAN-028 A5: the live turntable turns the camera until Esc; a view state only, no model edit.
            "FoamCAD_TurntableLive",
            # PLAN-028 PC (SM01-SM04): SpaceMouse switches (Spaceball Motion parameters), no model edit.
            "FoamCAD_SpaceMouseLockRotation", "FoamCAD_SpaceMouseLockTranslation", "FoamCAD_SpaceMouseLockHorizon",
            "FoamCAD_SpaceMouseOrbitSelection",
            # PLAN-034 R4b: writes a material file in the user's data folder; edits no model.
            "FoamCAD_MaterialUser",
        }
        self.assertTrue(session_entrypoints <= registered.keys())
        blank = sorted(name for name, op in registered.items()
                       if not op and name not in session_entrypoints)
        self.assertEqual(
            blank, [], "these registered commands resolve no operation_id"
        )

    def test_every_mode_names_a_registered_command_and_its_operation(self):
        registered = _registered_commands()
        self.assertGreater(len(registered), 50, "command scrape found almost nothing")

        audited = 0
        for name, mode in TOOL_MODES.items():
            self.assertEqual(name, mode.command, "registry key must be the command")
            self.assertIn(name, registered, "%s arms a command nothing registers" % name)
            self.assertEqual(
                registered[name],
                mode.operation,
                "%s claims %s; the command runs %s"
                % (name, mode.operation, registered[name]),
            )
            audited += 1
        self.assertEqual(audited, len(TOOL_MODES))
        self.assertGreaterEqual(audited, 20, "the registry has been gutted")

    def test_operations_are_unambiguous(self):
        # Two modes on one operation would make one of them unreachable through
        # `arm_if_empty`, which is the only handle a command instance has.
        self.assertEqual(len(MODES_BY_OPERATION), len(TOOL_MODES))
        for operation, mode in MODES_BY_OPERATION.items():
            self.assertIs(mode_for_operation(operation), mode)

    def test_every_mode_is_well_formed(self):
        audited = 0
        for name, mode in TOOL_MODES.items():
            self.assertTrue(mode.tool_id, "%s has no tool id" % name)
            self.assertTrue(mode.accepts, "%s accepts nothing and can never fire" % name)
            for kind in mode.accepts:
                self.assertIn(kind, KINDS, "%s accepts unknown kind %r" % (name, kind))
            self.assertEqual(len(set(mode.accepts)), len(mode.accepts))
            self.assertGreaterEqual(mode.minimum, 1)
            self.assertIn(" — ", mode.prompt, "%s prompt has no lead-in" % name)
            audited += 1
        self.assertEqual(audited, len(TOOL_MODES))

    def test_lookup_is_closed(self):
        self.assertIsNone(mode_for("FoamCAD_NotATool"))
        self.assertIsNone(mode_for(""))
        self.assertIsNone(mode_for_operation("NOPE"))
        # One-shot commands must stay one-shot: arming a report or a panel
        # would put the user in a mode with nothing to pick.
        for one_shot in ("FoamCAD_Measure", "FoamCAD_ShowStack", "FoamCAD_Select"):
            self.assertIsNone(mode_for(one_shot))


class TestPickVocabulary(unittest.TestCase):
    def test_kind_of_matches_foamcad_subelement_names(self):
        self.assertEqual(kind_of(""), "Body")
        self.assertEqual(kind_of(None), "Body")
        self.assertEqual(kind_of("Face12"), "Face")
        self.assertEqual(kind_of("Edge3"), "Edge")
        self.assertEqual(kind_of("Vertex1"), "Vertex")
        # Unrecognised prefixes are reported, not filed under Body: a pick
        # silently promoted to "the whole object" is how a face tool eats a
        # body.
        self.assertEqual(kind_of("Wire4"), "Wire4")

    def test_occurrence_is_distinct_from_body(self):
        link = type('Link', (), {'TypeId': 'App::Link'})()
        body = type('Body', (), {'TypeId': 'PartDesign::Body'})()
        self.assertEqual(kind_of_pick(link), 'Component')
        self.assertEqual(kind_of_pick(body), 'Body')
        self.assertEqual(kind_of_pick(link, 'Face2'), 'Face')
        self.assertEqual(mode_for('FoamCAD_DirectMoveComponent').accepts, ('Component',))
        self.assertEqual(mode_for('FoamCAD_DirectMoveBody').accepts, ('Body',))

    def test_selection_summary_pluralises_and_names_folders(self):
        # BUG-004: the chip read "4 bodys" and counted the Fluid volume folder as a body.
        folder = type('Folder', (), {'TypeId': 'App::DocumentObjectGroup'})()
        self.assertEqual(kind_of_pick(folder), 'Folder')
        self.assertEqual(selection_summary(['Body'] * 3), '3 bodies')
        self.assertEqual(selection_summary(['Vertex', 'Vertex']), '2 vertices')
        self.assertEqual(selection_summary(['Face']), '1 face')
        self.assertEqual(selection_summary(['Folder', 'Body', 'Body']), '3 items')
        self.assertEqual(selection_summary([]), 'Nothing selected')

    def test_accepts_follows_the_declared_kinds(self):
        pull = mode_for("FoamCAD_Pull")
        self.assertTrue(accepts(pull, "Face1"))
        self.assertTrue(accepts(pull, "Edge1"))
        self.assertFalse(accepts(pull, "Vertex1"))
        self.assertFalse(accepts(pull, ""))

        merge = mode_for("FoamCAD_DirectCombineMerge")
        self.assertTrue(accepts(merge, ""))
        self.assertFalse(accepts(merge, "Face1"))

    def test_qualifying_and_ready_ignore_picks_the_tool_cannot_use(self):
        pull = mode_for("FoamCAD_Pull")
        self.assertEqual(qualifying(pull, ["Vertex1", "Face2"]), ("Face2",))
        self.assertFalse(ready(pull, []))
        self.assertFalse(ready(pull, ["Vertex1"]))
        self.assertTrue(ready(pull, ["Face2"]))
        self.assertFalse(ready(pull, ["Face2", "Vertex1"]))

        merge = mode_for("FoamCAD_DirectCombineMerge")
        self.assertEqual(merge.minimum, 2)
        self.assertFalse(ready(merge, [""]))
        self.assertTrue(ready(merge, ["", ""]))

    def test_filter_narrows_only_when_it_can_do_so_honestly(self):
        statusbar_choices = ('("Smart", "Body", "Component", "Face", "Edge", "Vertex")')
        self.assertIn(
            statusbar_choices,
            _source("Gui/statusbar.py"),
            "the selection filter vocabulary moved; toolmode.filter_for now lies",
        )
        audited = 0
        for mode in TOOL_MODES.values():
            chosen = filter_for(mode)
            self.assertIn(chosen, ("Smart",) + KINDS)
            if len(mode.accepts) == 1:
                self.assertEqual(chosen, mode.accepts[0])
            else:
                self.assertEqual(chosen, "Smart")
            audited += 1
        self.assertEqual(audited, len(TOOL_MODES))


class TestPromptTeachesTheConvention(unittest.TestCase):
    """P4's acceptance criterion is uniformity, so the prompt is uniform."""

    def test_every_mode_states_esc_at_every_pick_count(self):
        audited = 0
        for mode in TOOL_MODES.values():
            picks = []
            for _ in range(mode.minimum + 1):
                text = describe(mode, list(picks))
                self.assertIn("Esc to cancel", text)
                self.assertEqual(
                    ready(mode, picks),
                    "Enter to apply" in text,
                    "%s: Enter is offered exactly when the tool can apply" % mode.command,
                )
                picks.append(mode.accepts[0] + "1" if mode.accepts[0] != "Body" else "")
                audited += 1
        self.assertEqual(audited, sum(m.minimum + 1 for m in TOOL_MODES.values()))

    def test_the_named_keys_are_the_keys_the_filter_binds(self):
        # The prompt says Enter and Esc; the filter must bind the Qt keys those
        # words name. A prompt that teaches a key nothing listens for is worse
        # than no prompt.
        source = _source("Gui/toolmode.py")
        self.assertEqual((KEY_COMPLETE, KEY_CANCEL), ("Return", "Escape"))
        self.assertIn("QtCore.Qt.Key_" + KEY_CANCEL, source)
        self.assertIn("QtCore.Qt.Key_" + KEY_COMPLETE, source)
        self.assertIn("QtCore.Qt.Key_Enter", source)

    def test_prompt_counts_down_the_missing_picks(self):
        merge = mode_for("FoamCAD_DirectCombineMerge")
        self.assertIn("pick 1 more body", describe(merge, [""]))
        self.assertIn("2 picked", describe(merge, ["", ""]))
        # With nothing picked the tool says what it is for, not how many more.
        self.assertNotIn("more", describe(merge, []))


class TestActThenSelectIsWired(unittest.TestCase):
    """P2 is a claim about specific call sites; this is that claim, checked."""

    # Every place a modal command reads the selection and can refuse. Two of
    # these bases (`_SelectionCommand`, `_FaceCommand`) cover most of the
    # registry at once; the rest read the selection themselves and so each
    # needed its own guard.
    _SELECTION_READERS = (
        ("Gui/commands.py", "_SelectionCommand", "_selected"),
        ("Gui/commands.py", "_FaceCommand", "_require_faces"),
        ("Gui/commands.py", "Pull", "Activated"),
        ("Gui/commands.py", "FillHole", "Activated"),
        ("Gui/commands_direct.py", "PullEdgeRound", "Activated"),
        ("Gui/commands_gp7.py", "PullUpTo", "Activated"),
    )

    def test_every_selection_reader_arms_before_refusing(self):
        audited = 0
        for relative_path, class_name, method_name in self._SELECTION_READERS:
            source = _method_source(relative_path, class_name, method_name)
            self.assertIn(
                "_arm_tool(self)",
                source,
                "%s.%s refuses an empty selection without arming" % (
                    class_name, method_name,
                ),
            )
            self.assertLess(
                source.index("_arm_tool(self)"),
                source.index("user_error"),
                "%s.%s prints its refusal before it tries to arm" % (
                    class_name, method_name,
                ),
            )
            audited += 1
        self.assertEqual(audited, len(self._SELECTION_READERS))
        self.assertGreaterEqual(audited, 6, "call sites were dropped, not fixed")

    def test_no_modal_command_refuses_without_arming(self):
        """The audited list is the whole list, not a convenient subset.

        Every command a mode arms must reach the selection through one of the
        readers above -- otherwise it prints an error and vanishes on an empty
        selection, and act-then-select is a claim that holds only where it was
        checked.
        """
        guarded_bases = ("_SelectionCommand", "_FaceCommand")
        # BUG-1551 / BUG-1573: these read the selection themselves; `commands._records_opening` arms them
        # before their Activated runs (asserted below), so they need no per-class guard.
        wrapper_armed = {"FoamCAD_Pad", "FoamCAD_PrepFillHoles", "FoamCAD_PrepFixTopology", "FoamCAD_RepairFixAll"}
        commands_source = _source("Gui/commands.py")
        wrapper = next(
            ast.get_source_segment(commands_source, node)
            for node in ast.parse(commands_source).body
            if isinstance(node, ast.FunctionDef) and node.name == "_records_opening"
        )
        self.assertIn("_arm_tool(command)", wrapper)
        self.assertLess(wrapper.index("_arm_tool(command)"), wrapper.index("activated("))
        guarded_classes = {
            (path, name) for path, name, _method in self._SELECTION_READERS
        }
        unguarded = []
        for relative_path in _COMMAND_MODULES:
            tree = ast.parse(_source(relative_path))
            classes = {
                node.name: node
                for node in ast.walk(tree)
                if isinstance(node, ast.ClassDef)
            }
            registered = {}
            for node in tree.body:
                target = (
                    getattr(getattr(node, "target", None), "id", "")
                    if isinstance(node, ast.AnnAssign)
                    else getattr(getattr(node, "targets", [None])[0], "id", "")
                )
                if target == "COMMANDS" and isinstance(node.value, ast.Dict):
                    for key, value in zip(node.value.keys, node.value.values):
                        registered[key.value] = getattr(value, "id", "")
            for command_name in TOOL_MODES:
                if command_name in wrapper_armed:
                    continue
                class_name = registered.get(command_name, "")
                node = classes.get(class_name)
                if node is None:
                    continue
                if (relative_path, class_name) in guarded_classes:
                    continue
                inherited = {getattr(base, "id", "") for base in node.bases}
                # Walk one level up: family modules subclass a local base that
                # itself subclasses the guarded reader.
                for parent in list(inherited):
                    parent_node = classes.get(parent)
                    if parent_node is not None:
                        inherited |= {
                            getattr(base, "id", "") for base in parent_node.bases
                        }
                if inherited & set(guarded_bases):
                    continue
                unguarded.append("%s (%s)" % (command_name, class_name))
        self.assertEqual(
            sorted(unguarded), [],
            "these armed commands reach the selection through no guarded reader",
        )

    def test_the_hook_is_installed_with_the_rest_of_the_furniture(self):
        source = _source("InitGui.py")
        self.assertIn('("tool modes", "Gui.toolmode", "install_tool_mode")', source)


class TestP3CoverageIsStatedNotAssumed(unittest.TestCase):
    """The options form appears for the tools that have one, and no others.

    `TOOL_SCHEMAS` is an approved shell contract that `test_gui_shell.py`
    asserts exactly. Five modal tools have no entry in it, so arming them
    shows the status prompt and no form. That is a real, bounded gap; pinning
    it here means widening it is a test change rather than a silence.
    """

    def test_modal_tools_split_exactly_as_recorded(self):
        with_form = tuple(t for t in modal_tools() if has_options(t))
        without = tuple(t for t in modal_tools() if not has_options(t))
        self.assertEqual(with_form, ("Pull", "Move", "Fill", "Combine"))
        # W3 N9-M1R2 (BUG-1551, BUG-1573): +6 modal tools (Fillet, Chamfer, Pad, Pocket, Repair, Volume) with no schema
        self.assertEqual(without, ("Offset", "Split", "Replace", "Shell", "Draft",
                                   "Fillet", "Chamfer", "Pad", "Pocket", "Repair", "Volume"))
        self.assertEqual(len(with_form) + len(without), len(modal_tools()))

    def test_a_tool_without_a_schema_arms_with_the_targeting_panel(self):
        """BUG-4163: Fillet and Pad armed from the ribbon showed no panel, unlike Pull."""
        source = _source("Gui/toolmode.py")
        armed = source[source.index("def arm(command"):source.index("def disarm(")]
        self.assertIn("    if show_options:", armed.splitlines())
        self.assertNotIn("has_options(", armed)
        self.assertIn("show_context_summary(mode.tool_id, toolmode_title(mode), ask=armed_ask(mode.prompt))", armed)  # M7 MD-A0272, D-B048-11

    def test_modal_tools_are_the_distinct_tool_ids(self):
        self.assertEqual(
            set(modal_tools()), {mode.tool_id for mode in TOOL_MODES.values()}
        )
        self.assertEqual(len(modal_tools()), len(set(modal_tools())))



class TestGuidesCoverEveryModalTool(unittest.TestCase):
    """P7: the guide column is per-tool spec data, and it is complete.

    The R5 plan's P7 entry recorded the whole gap in one line -- `GUIDES` had
    exactly one key -- so the fix has to be checked as a correspondence, not as
    "more keys than before". Every modal tool has a column; every column lists
    exactly the sub-modes that tool can be armed in; every row runs a command
    that is actually registered.
    """

    def test_every_modal_tool_has_a_column_and_nothing_else_does(self):
        columns = _guide_columns()
        self.assertEqual(sorted(columns), sorted(modal_tools()))
        self.assertGreaterEqual(len(columns), 9, "columns were dropped")

    def test_each_column_lists_exactly_that_tool_s_sub_modes(self):
        columns = _guide_columns()
        audited = 0
        for tool_id, rows in columns.items():
            expected = sorted(
                name for name, mode in TOOL_MODES.items() if mode.tool_id == tool_id
            )
            self.assertEqual(
                sorted(row[1] for row in rows),
                expected,
                "the %s column and its modes have drifted apart" % tool_id,
            )
            audited += len(rows)
        self.assertEqual(
            audited, len(TOOL_MODES), "guide rows and modes are not one-to-one"
        )

    def test_every_row_is_wired_to_a_registered_command_and_a_stock_icon(self):
        try:
            from Gui.icon_map import ICON_MAP
        except ImportError:  # pragma: no cover - FoamCAD's flat module path
            from icon_map import ICON_MAP  # type: ignore[no-redef]

        registered = _registered_commands()
        audited = 0
        for tool_id, rows in _guide_columns().items():
            for label, command, icon, status in rows:
                self.assertTrue(label, "%s has an unlabelled guide" % tool_id)
                self.assertIn(
                    command, registered, "%s guide %r runs nothing" % (tool_id, label)
                )
                # Reuse-only: guides borrow stock FoamCAD artwork through the
                # shipped map. A missing key would render a blank button.
                self.assertIn(
                    icon, ICON_MAP, "%s guide %r names no mapped icon" % (tool_id, label)
                )
                self.assertEqual(status, "wired")
                audited += 1
        self.assertGreaterEqual(audited, 20, "the guide spec has been gutted")

    def test_the_host_picks_the_column_by_tool_id(self):
        source = _source("Gui/options_host.py")
        # The selector, not the whole statement. The host now also gates the
        # column behind the ShowToolGuides preference, so the line reads
        # `if (tool_id in GUIDES and FoamApp.ParamGet(...)...)`. Pinning the
        # exact spelling made this test fail for a deliberate change while
        # the property it is named for -- the tool id, not a literal, picks
        # the column -- still held. The two assertions below carry that
        # property; this one only checks the id is what is looked up.
        self.assertIn("tool_id in GUIDES", source)
        self.assertIn("show_tool_guides(tool_id)", source)
        self.assertNotIn('show_tool_guides("Pull")', source)

    def test_arming_raises_the_column_so_form_less_tools_get_one(self):
        """Offset, Split, Replace, Shell and Draft have no options schema, so
        `show_options` is not the path that can put their guides on screen."""
        source = _source("Gui/toolmode.py")
        self.assertIn("guides.show_tool_guides(mode.tool_id)", source)
        self.assertIn("hide_tool_guides()", source)
        form_less = [
            tool for tool in modal_tools() if not has_options(tool)
        ]
        self.assertEqual(
            sorted(form_less),
            # W3 N9-M1R2 (BUG-1551, BUG-1573): +6 modal tools without a schema
            ["Chamfer", "Draft", "Fillet", "Offset", "Pad", "Pocket", "Repair", "Replace", "Shell", "Split", "Volume"]
        )
        columns = _guide_columns()
        for tool in form_less:
            self.assertIn(tool, columns)


class TestGuiSideRemainsGuiSide(unittest.TestCase):
    """Architecture Contract 7, and the headless-import property this file needs."""

    def test_the_pure_half_imports_nothing_from_the_application(self):
        tree = ast.parse(_source("Gui/toolmode.py"))
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [
                    getattr(node, "module", "") or ""
                ] + [alias.name for alias in node.names]
                for name in names:
                    self.assertNotIn(
                        name.split(".")[0],
                        ("FoamApp", "FoamGui", "PySide", "pivy"),
                        "toolmode imports %s at module scope" % name,
                    )

    def test_no_geometry_crosses_into_this_module(self):
        source = _source("Gui/toolmode.py")
        for forbidden in ("Part.", "makeShape", "recompute()", "Shape ="):
            self.assertNotIn(forbidden, source)
        # Persistence must be the same command, not a second path to the edit.
        self.assertIn("FoamGui.runCommand(mode.command)", source)


if __name__ == "__main__":
    unittest.main()


class ToolEndsWithItsDocument(unittest.TestCase):
    """open-190 G-N7: a tool armed on a document that closes is disarmed (guides and chip go with it)."""

    def test_closing_the_armed_document_disarms_and_another_does_not(self):
        import toolmode  # noqa: PLC0415

        ended = []
        saved = (toolmode._ARMED[0], toolmode._ARMED_DOC[0], toolmode.disarm)
        try:
            toolmode.disarm = lambda reason="", **_kw: ended.append(reason) or "mode"
            toolmode._ARMED[0], toolmode._ARMED_DOC[0] = next(iter(TOOL_MODES.values())), "Pav"
            self.assertIsNone(toolmode.document_closed("Other"))
            self.assertEqual(ended, [])
            self.assertEqual(toolmode.document_closed("Pav"), "mode")
            self.assertEqual(ended, ["its document was closed"])
            toolmode._ARMED[0] = None
            self.assertIsNone(toolmode.document_closed("Pav"))     # nothing armed: nothing to end
        finally:
            toolmode._ARMED[0], toolmode._ARMED_DOC[0], toolmode.disarm = saved

    def test_a_pick_after_the_armed_document_closed_ends_the_tool_before_the_late_disarm(self):
        """BUG-3518: the G-N7 disarm runs a turn after the close; a pick in the next document came first, the
        armed tool opened its form there and the late disarm then closed that form (a7 Draft (outward))."""
        import toolmode  # noqa: PLC0415

        self.assertTrue(toolmode.armed_document_gone("A7Draftinward", ["A7Draftoutward"]))
        self.assertFalse(toolmode.armed_document_gone("A7Draftinward", ["A7Draftinward", "Other"]))
        self.assertFalse(toolmode.armed_document_gone(None, ["Other"]))   # armed with no document: nothing to end
        ended = []
        saved = (toolmode._ARMED[0], toolmode._ARMED_DOC[0], toolmode.disarm, toolmode._open_document_names,
                 toolmode._picks)
        try:
            toolmode.disarm = lambda reason="", **_kw: ended.append(reason) or "mode"
            toolmode._open_document_names = lambda: ["Next"]
            toolmode._picks = lambda: self.fail("the closed document's tool must not read the new pick")
            toolmode._ARMED[0], toolmode._ARMED_DOC[0] = next(iter(TOOL_MODES.values())), "Closed"
            self.assertEqual(toolmode.selection_changed(), "mode")
            self.assertEqual(ended, ["its document was closed"])
            self.assertIsNone(toolmode._ARMED_DOC[0])
        finally:
            (toolmode._ARMED[0], toolmode._ARMED_DOC[0], toolmode.disarm, toolmode._open_document_names,
             toolmode._picks) = saved

    def test_the_closed_documents_pick_filter_ends_with_the_delete(self):
        """BUG-3518: a body selected in the next document before the late disarm was rejected by the closed
        document's Face filter; the filter and greedy picking go back at the delete itself."""
        import toolmode  # noqa: PLC0415

        filters, greedy = [], []

        class Bar:
            def set_selection_filter(self, mode):
                filters.append(mode)

        saved = (toolmode._ARMED[0], toolmode._ARMED_DOC[0], toolmode._PRIOR_FILTER[0], toolmode._statusbar,
                 toolmode._sync_greedy)
        try:
            toolmode._statusbar = Bar
            toolmode._sync_greedy = lambda mode, count: greedy.append((mode, count))
            toolmode._ARMED[0], toolmode._ARMED_DOC[0] = next(iter(TOOL_MODES.values())), "Closed"
            toolmode._PRIOR_FILTER[0] = "Smart"
            self.assertFalse(toolmode.document_deleting("Other"))
            self.assertEqual((filters, greedy), ([], []))
            self.assertTrue(toolmode.document_deleting("Closed"))
            self.assertEqual((filters, greedy), (["Smart"], [(None, 0)]))
            self.assertIsNotNone(toolmode._ARMED[0])   # the rest of the disarm stays a turn later
        finally:
            (toolmode._ARMED[0], toolmode._ARMED_DOC[0], toolmode._PRIOR_FILTER[0], toolmode._statusbar,
             toolmode._sync_greedy) = saved
