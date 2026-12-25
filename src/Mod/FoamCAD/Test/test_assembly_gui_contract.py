"""Stubbed command-route checks; no Qt or FoamCAD process is launched."""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class Obj:
    def __init__(self, name, doc, type_id="Part::Feature", parent=None, label=None):
        self.Name = name
        self.Label = label or name
        self.Document = doc
        self.TypeId = type_id
        self.InList = [parent] if parent else []
        self.Group = []
        self.Shape = object()
        self.ViewObject = types.SimpleNamespace(Visibility=True)
        if parent:
            parent.Group.append(self)

    def isDerivedFrom(self, kind):
        return kind == self.TypeId


class Doc:
    def __init__(self, name):
        self.Name = name
        self.Objects = []

    def add(self, name, type_id="Part::Feature", parent=None, label=None):
        obj = Obj(name, self, type_id, parent, label)
        self.Objects.append(obj)
        return obj

    def getObject(self, name):
        return next((obj for obj in self.Objects if obj.Name == name), None)

    def openTransaction(self, _label):
        pass

    def commitTransaction(self):
        pass

    def abortTransaction(self):
        pass


class CommandBase:
    def GetResources(self):
        return {"ToolTip": "test"}


class N923MateCardTextTests(unittest.TestCase):
    """BUG-2606: the Mate card stays open after a mate with "Mate N created (...)"; w4_n923 A4.1 reads that as
    success, and a real refusal as a refusal."""

    def test_the_success_text_is_not_a_refusal(self):
        import re

        root = Path(__file__).resolve().parents[1]
        card = (root / "Gui" / "commands_assembly_mates.py").read_text(encoding="utf-8")
        self.assertIn('"Mate {made} created ({mate_type}). Pick the next two references, or Close."', card)
        check = (root / "Test" / "w4_n923_asm_gui_check.py").read_text(encoding="utf-8")
        self.assertIn("added == 1 and not refusal(text)", check)
        pattern = re.search(r're\.match\(r"([^"]+)", text\)', check).group(1)

        def refusal(text):
            return bool(text) and re.match(pattern, text) is None

        self.assertFalse(refusal(""))
        self.assertFalse(refusal("Mate 1 created (Distance). Pick the next two references, or Close."))
        self.assertTrue(refusal("The mate does not solve: over-constrained"))
        self.assertTrue(refusal("Mate could not be created: no such face"))

    def test_the_kit_finds_a_ribbon_menu_entry_by_the_name_the_ribbon_gives_it(self):
        """BUG-2606 A4.5: Place is an entry of Move's menu (A5-15), named "FoamCADRibbonMenu_<command>"."""
        root = Path(__file__).resolve().parents[1]
        ribbon = (root / "Gui" / "ribbon.py").read_text(encoding="utf-8")
        self.assertIn('action.setObjectName("FoamCADRibbonMenu_" + entry.action.replace(":", "_"))', ribbon)
        kit = (root / "Test" / "w4_n923_common.py").read_text(encoding="utf-8")
        self.assertIn('action.objectName() in (command, "FoamCADRibbonMenu_" + command.replace(":", "_"))', kit)

    def test_a_shortcut_key_is_sent_to_an_active_window(self):
        """BUG-2622: Ctrl+Z reached the view while another window was active, no shortcut matched, nothing undid."""
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import w4_n923_common as common

        calls = []

        class Window:
            active = False

            def isActiveWindow(self):
                return Window.active

            def raise_(self):
                calls.append("raise")

            def activateWindow(self):
                calls.append("activateWindow")

        class QTest:
            desktop_allows = False

            @staticmethod
            def qWaitForWindowActive(_window, _ms):
                calls.append("wait")
                Window.active = QTest.desktop_allows
                return Window.active

            @staticmethod
            def keyClick(_target, key, _modifier):
                calls.append(("key", key, Window.active))

        class QApplication:
            @staticmethod
            def setActiveWindow(_window):
                calls.append("setActiveWindow")
                Window.active = True

        kit = object.__new__(common.Kit)
        kit.window = Window()
        kit.QtTest = types.SimpleNamespace(QTest=QTest)
        kit.QtWidgets = types.SimpleNamespace(QApplication=QApplication)
        kit.pump = lambda ms=60: None
        self.assertEqual(kit.activate(), "qt-active")          # the desktop refused: Qt's own active window
        self.assertEqual(calls, ["raise", "activateWindow", "wait", "setActiveWindow"])
        calls.clear()
        self.assertEqual(kit.activate(), "active")
        self.assertEqual(calls, [])
        Window.active, QTest.desktop_allows = False, True
        self.assertEqual(kit.activate(), "activated")
        self.assertNotIn("setActiveWindow", calls)

        # ctrl(): settled, active, then the key, then settled on the jobs (not a longer sleep)
        calls.clear()
        Window.active, QTest.desktop_allows = False, False
        target = types.SimpleNamespace(setFocus=lambda: calls.append("focus"))
        view = types.SimpleNamespace(graphicsView=lambda: target)
        kit.FoamGui = types.SimpleNamespace(getDocument=lambda _n: types.SimpleNamespace(ActiveView=view))
        kit.Q = types.SimpleNamespace(Key_Z="Z", ControlModifier="ctrl")
        kit.settle = lambda: calls.append("settle")
        kit.wait_action_enabled = lambda name: calls.append(name)
        kit.ctrl(types.SimpleNamespace(Name="Doc"), "Z")
        self.assertEqual(calls, ["settle", "Std_Undo", "raise", "activateWindow", "wait", "setActiveWindow",
                                 "focus", ("key", "Z", True), "settle"])

    def test_the_interference_rows_check_the_whole_assembly(self):
        """BUG-2617: with LZ still selected the card compared LZ alone, so A4.6 passed on nothing."""
        import re
        root = Path(__file__).resolve().parents[1]
        card = (root / "Gui" / "commands_assembly_mates.py").read_text(encoding="utf-8")
        self.assertIn('only.setChecked(bool(picked))', card)   # the selection scopes the check by default
        self.assertIn('"{interference_count} interference(s), {contact_count} contact(s) in {parts} part(s). '
                      'Broadphase: "', card)
        self.assertIn('"{pairs_bbox_candidates} of {pairs_total} pair(s) compared exactly', card)
        check = (root / "Test" / "w4_n923_asm_gui_check.py").read_text(encoding="utf-8")
        helper = check[check.index("def interference():"):check.index("def whole(summary):")]
        self.assertLess(helper.index("Selection.clearSelection()"), helper.index('press_ribbon("FoamCAD_AssemblyInterference")'))
        self.assertLess(helper.index("only.isChecked()"), helper.index("FoamCADInterferenceCheck"))
        pattern = re.search(r're\.search\(r"([^"]+)", summary\)', check).group(1)
        self.assertTrue(re.search(pattern, "0 interference(s), 0 contact(s) in 3 part(s). Broadphase: 0 of 3 pair(s) "
                                           "compared exactly, 3 skipped by bounding box in 5 ms."))
        self.assertIsNone(re.search(pattern, "0 interference(s), 0 contact(s) in 1 part(s). Broadphase: 0 of 0 pair(s) "
                                             "compared exactly, 0 skipped by bounding box in 1 ms."))
        row = check[check.index('"A4.6 after relocation'):check.index('reach: conflict doc saved')]
        self.assertIn("whole(summary)", row)
        self.assertIn("abs(at[0] - 30.0) < 1e-6", row)
        self.assertIn("whole(summary) and xz is not None", check)  # A4.4 covers the same scope


class AssemblyGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = Doc("Destination")
        cls.other = Doc("SourceDoc")
        cls.assembly = cls.doc.add("AssemblyA", "Assembly::AssemblyObject", label="Frame")
        cls.nested = cls.doc.add("AssemblyB", "Assembly::AssemblyObject", label="Frame")
        cls.part = cls.other.add("Bolt", label="Same label")
        cls.link = cls.doc.add("BoltLink", "App::Link", cls.assembly, label="Same label")
        cls.joints = cls.doc.add("Joints", "Assembly::JointGroup", cls.assembly)
        cls.joint = cls.doc.add("Joint", "App::FeaturePython", cls.joints)
        cls.joint.JointType = "Fixed"
        cls.joint.Reference1 = (cls.link, ["Face1"])
        cls.joint.Reference2 = (cls.link, ["Face2"])
        cls.selection = []
        cls.selection_ex = []
        cls.gui_active_doc = cls.doc
        cls.calls = []
        cls.warnings = []
        cls.messages = []
        fake_fc = types.ModuleType("FoamApp")
        fake_fc.ActiveDocument = cls.doc
        fake_fc.listDocuments = lambda: {cls.doc.Name: cls.doc, cls.other.Name: cls.other}
        fake_fc.setActiveDocument = lambda _name: None
        fake_fc.Console = types.SimpleNamespace(PrintWarning=cls.warnings.append)
        fake_gui = types.ModuleType("FoamGui")
        fake_gui.Selection = types.SimpleNamespace(
            getSelection=lambda: list(cls.selection),
            getSelectionEx=lambda: list(cls.selection_ex),
            clearSelection=lambda: cls.selection.clear(),
            addSelection=lambda _doc, name: cls.selection.append(cls.doc.getObject(name)))
        fake_gui.activeDocument = lambda: types.SimpleNamespace(
            Document=cls.gui_active_doc,
            activeView=lambda: types.SimpleNamespace(getActiveObject=lambda _name: None))
        fake_gui.setActiveDocument = lambda name: setattr(
            cls, "gui_active_doc", {cls.doc.Name: cls.doc, cls.other.Name: cls.other}[name])
        fake_gui.getMainWindow = lambda: None
        fake_gui.runCommand = lambda _name: None
        fake_gui.Command = types.SimpleNamespace(update=lambda: None)  # ribbon.after_command
        fake_commands = types.ModuleType("Gui.commands")
        fake_commands._FoamCADCommand = CommandBase
        def invoke(command_id, **params):
            cls.calls.append((command_id, params))
            return types.SimpleNamespace(succeeded=True, message="ok")
        fake_commands.invoke = invoke
        fake_statusbar = types.ModuleType("Gui.statusbar")
        fake_statusbar.user_warning = cls.warnings.append
        fake_statusbar.user_message = cls.messages.append
        fake_statusbar.user_error = cls.warnings.append  # options_host imports it (A5-19 test)
        cls.module_patch = patch_modules({
            "FoamApp": fake_fc, "FoamGui": fake_gui, "Gui.commands": fake_commands,
            "Gui.statusbar": fake_statusbar})
        cls.module_patch.start()
        cls.context = importlib.import_module("Gui.assembly_context")
        cls.ui = importlib.import_module("Gui.assembly_ui")
        cls.adapter = importlib.import_module("Gui.commands_assembly")
        cls.tree = importlib.import_module("Gui.assembly_tree")

    @classmethod
    def tearDownClass(cls):
        cls.module_patch.stop()
        for name in ("Gui.commands_assembly", "Gui.assembly_ui", "Gui.assembly_context", "Gui.assembly_tree",
                     "Gui.feature_edit"):
            sys.modules.pop(name, None)

    def setUp(self):
        self.selection[:] = []
        self.selection_ex[:] = []
        self.calls.clear()
        self.warnings.clear()
        type(self).gui_active_doc = self.doc

    def test_identity_and_ambiguous_destination(self):
        self.assertIn("Destination:AssemblyA", self.context.display_name(self.assembly))
        self.assertIn("SourceDoc:Bolt", self.context.display_name(self.part))
        self.assertIsNone(self.context.selected_destination([self.assembly, self.nested]))
        self.selection[:] = [self.assembly, self.nested]
        with patch.object(self.ui, "choose_assembly", return_value=self.nested) as choose:
            self.assertIs(self.adapter.resolve_assembly(), self.nested)
            choose.assert_called_once()

    def test_local_assembly_commands_get_resources_with_real_registry(self):
        from foamcad.capability import CapabilityRegistry

        registry = CapabilityRegistry.from_csv(
            Path(__file__).resolve().parents[1] / "Resources" / "capability-assurance-matrix.csv")
        foamcad = sys.modules["FoamApp"]
        with patch.object(foamcad, "__foamcad_capabilities__", registry, create=True):
            for cls in (self.adapter.AssemblyCopy, self.adapter.AssemblyIsolate,
                        self.adapter.AssemblyExitIsolation):
                self.assertEqual(cls.operation_id, "")
                self.assertIn("ToolTip", cls().GetResources())

    def test_joint_suppress_toggle_is_one_edit(self):  # PLAN-021 A5-06: Suppress from the tree menu, one undo step
        self.assertTrue(self.adapter.suppress_target([False, True]))
        self.assertFalse(self.adapter.suppress_target([True, True]))
        self.selection[:] = [self.joint]
        self.joint.Suppressed = False
        self.adapter.AssemblyJointSuppress().Activated()
        self.assertEqual(self.calls[-1], ("CAD.ASSEMBLY.JOINT.EDIT",
                                          {"assembly": "AssemblyA", "joints": ["Joint"], "suppressed": True}))
        self.assertIn(("Suppress / unsuppress joint", "FoamCAD_AssemblyJointSuppress"),
                      importlib.import_module("Gui.assembly_tree").ASSEMBLY_ACTIONS)
        self.assertIn("FoamCAD_AssemblyJointSuppress", self.adapter.COMMANDS)

    def test_assembly_actions_are_off_without_an_assembly(self):  # BUG-2958
        tree = self.tree
        plain = Doc("Plain")
        plain.add("Box")
        commands = [command for _label, command in tree.ASSEMBLY_ACTIONS]
        enabled = [c for c in commands if tree.action_state(c, plain)[0]]
        # PLAN-035 A2: Insert part makes the assembly when the first part is placed
        self.assertEqual(enabled, ["FoamCAD_AssemblyInsert", "FoamCAD_PartProperties"])
        off, reason = tree.action_state("FoamCAD_AssemblyMate", plain)
        self.assertFalse(off)
        self.assertIn("New Assembly", reason)
        self.assertEqual(tree.action_state("FoamCAD_PartProperties", None)[0], False)
        self.assertEqual(tree.action_state("FoamCAD_AssemblyInsert", None)[0], False)
        self.assertEqual(tree.action_state("FoamCAD_AssemblyInsert", self.doc), (True, ""))
        self.assertFalse(tree.action_state("FoamCAD_AssemblyInsert", self.doc, command_active=False)[0])

    def test_insert_without_an_assembly_makes_it_at_the_first_place(self):  # PLAN-035 A2
        """Nothing is made while the picker is open; the first Place runs CAD.ASSEMBLY.CREATE and
        CAD.ASSEMBLY.INSERT as one CAD.BATCH (one undo step), the insert naming the made assembly by OutputRef."""
        plain = Doc("Plain")
        plain.add("Box")
        pending = self.adapter.PendingAssembly(plain)
        self.assertEqual((pending.Name, pending.InList), ("", []))
        self.assertIn("New assembly", pending.Label)
        self.assertIn("New assembly", self.context.display_name(pending))
        calls = []

        def invoke(operation_id, **params):
            calls.append((operation_id, params))
            plain.add("Assembly", "Assembly::AssemblyObject")
            made = types.SimpleNamespace(payload={"operation": "create", "assembly": "Assembly"})
            return types.SimpleNamespace(succeeded=True, message="ok", artifacts=[made])

        sources = [{"document": "Plain", "object": "Box"}]
        with patch.object(self.adapter, "invoke", invoke):
            pending.make({"sources": sources, "fix_first": True})
        self.assertEqual([c[0] for c in calls], ["CAD.BATCH"])
        steps = calls[0][1]["steps"]
        self.assertEqual([s["operation"] for s in steps], ["CAD.ASSEMBLY.CREATE", "CAD.ASSEMBLY.INSERT"])
        ref = steps[1]["params"]["assembly"]
        self.assertEqual((ref.step, ref.index), ("assembly", 0))
        self.assertEqual((steps[1]["params"]["sources"], steps[1]["params"]["fix_first"]), (sources, True))
        self.assertIs(pending.created, plain.getObject("Assembly"))
        self.assertEqual(pending.Name, "Assembly")  # from now on it is the made assembly
        self.assertFalse(pending.busy)

    def test_a_second_place_waits_for_the_assembly_being_made(self):  # PLAN-035 A2
        plain = Doc("Plain")
        pending = self.adapter.PendingAssembly(plain)
        callbacks = []
        receipt = types.SimpleNamespace(done=False, add_done_callback=callbacks.append)
        with patch.object(self.adapter, "invoke", lambda _op, **_p: receipt):
            self.assertIs(pending.make({"sources": []}), receipt)
            with self.assertRaises(ValueError):
                pending.make({"sources": []})  # not a second assembly
        callbacks[0](types.SimpleNamespace(result=None))  # refused in the worker: the next Place tries again
        self.assertFalse(pending.busy)
        self.assertIsNone(pending.created)

    def test_cancelled_insert_without_an_assembly_makes_nothing(self):  # PLAN-035 A2
        plain = Doc("Plain")
        plain.add("Box")
        opened = []
        with patch.object(sys.modules["FoamApp"], "ActiveDocument", plain), \
                patch.object(self.ui, "insert_picker", lambda assembly, *_a, **_k: opened.append(assembly)):
            self.adapter.AssemblyInsert().Activated()
        self.assertEqual(len(opened), 1)
        self.assertIsInstance(opened[0], self.adapter.PendingAssembly)
        self.assertEqual(self.calls, [])  # the picker closed without a Place: no operation ran
        self.assertEqual([o.Name for o in plain.Objects], ["Box"])
        self.assertFalse(self.adapter.AssemblyInsert.needs_assembly)

    def test_tree_menu_double_click_chooser_and_copy(self):  # PLAN-021 A5-16
        commands = [command for _label, command in self.tree.ASSEMBLY_ACTIONS]
        for command in ("FoamCAD_AssemblyMate", "FoamCAD_AssemblyPattern", "FoamCAD_AssemblyReplace",
                        "FoamCAD_AssemblySuppressComponent", "FoamCAD_AssemblyGround", "FoamCAD_ContextEdit"):
            self.assertIn(command, commands)
        self.assertEqual(self.tree.double_click_command(self.link), "FoamCAD_ContextEdit")
        self.assertIsNone(self.tree.double_click_command(self.assembly))
        sub = types.SimpleNamespace(TypeId="App::Link", LinkedObject=self.nested)  # a sub-assembly opens natively
        self.assertIsNone(self.tree.double_click_command(sub))
        self.assertIsNone(self.tree.double_click_command(None))
        self.assertIs(self.adapter.default_assembly([self.assembly, self.nested], "AssemblyB"), self.nested)
        self.assertIsNone(self.adapter.default_assembly([self.assembly, self.nested], None))
        self.assertIsNone(self.adapter.default_assembly([self.assembly], "Gone"))
        self.selection[:] = [self.link]
        warned, told = len(self.warnings), len(self.messages)
        self.adapter.AssemblyCopy().Activated()
        self.assertEqual(len(self.warnings), warned)            # a successful copy is not a warning
        self.assertEqual(len(self.messages), told + 1)
        self.selection.clear()

    def test_multi_item_is_one_request(self):  # PLAN-021 A5-11: one confirmation, one undo step
        op, params = self.adapter.one_step("CAD.ASSEMBLY.JOINT.REMOVE", "Asm", "joint", ["J1"])
        self.assertEqual((op, params), ("CAD.ASSEMBLY.JOINT.REMOVE", {"assembly": "Asm", "joint": "J1"}))
        op, params = self.adapter.one_step("CAD.ASSEMBLY.DELETE.OCCURRENCE", "Asm", "target", ["A", "B"])
        self.assertEqual(op, "CAD.BATCH")
        self.assertEqual([(s["operation"], s["params"]["target"]) for s in params["steps"]],
                         [("CAD.ASSEMBLY.DELETE.OCCURRENCE", "A"), ("CAD.ASSEMBLY.DELETE.OCCURRENCE", "B")])
        text = self.adapter.delete_question("Frame", ["Bolt", "Nut"])
        self.assertIn("2 occurrences", text)
        self.assertIn("Bolt, Nut", text)
        import inspect
        source = inspect.getsource(self.adapter.AssemblyIsolate) + inspect.getsource(self.adapter.AssemblyExitIsolation)
        self.assertNotIn("openTransaction", source)  # isolation is a view state, never an undo step

    def test_joint_card_wording_is_current(self):  # A5-06: Joint diagnostics reports DOF now
        import inspect
        self.assertNotIn("DOF report is unavailable", inspect.getsource(self.ui))

    def test_insert_batch_keeps_source_document_and_destination(self):
        self.selection[:] = [self.assembly]
        with patch.object(self.ui, "insert_picker", side_effect=lambda _asm, callback, _import, **_kw: callback([self.part], (1, 2, 3))):
            self.adapter.AssemblyInsert().Activated()
        self.assertEqual(self.calls[0][0], "CAD.ASSEMBLY.INSERT")
        self.assertEqual(self.calls[0][1]["assembly"], "AssemblyA")
        self.assertEqual(self.calls[0][1]["sources"], [{"document": "SourceDoc", "object": "Bolt"}])
        self.assertEqual([(value.value, value.unit) for value in self.calls[0][1]["position"]],
                         [(1, "mm"), (2, "mm"), (3, "mm")])
        self.assertIs(self.calls[0][1]["fix_first"], True)  # PLAN-021 A5-04

    def test_insert_reactivates_destination_after_opening_source_file(self):
        self.selection[:] = [self.assembly]
        fc = sys.modules["FoamApp"]
        def picker(_assembly, place, _import_step, **_kw):
            fc.ActiveDocument = self.other
            type(self).gui_active_doc = self.other
            place([self.part], (0, 0, 0))
        with patch.object(fc, "setActiveDocument", side_effect=lambda _name: setattr(fc, "ActiveDocument", self.doc)):
            with patch.object(self.ui, "insert_picker", side_effect=picker):
                self.adapter.AssemblyInsert().Activated()
        self.assertIs(fc.ActiveDocument, self.doc)
        self.assertIs(self.gui_active_doc, self.doc)
        self.assertEqual(self.calls[-1][1]["assembly"], "AssemblyA")

    def test_insert_step_file_imports_through_facade(self):
        self.selection[:] = [self.assembly]
        with patch.object(self.ui, "insert_picker",
                          side_effect=lambda _asm, _place, import_step, **_kw: import_step("C:/parts/bolt.step")):
            self.adapter.AssemblyInsert().Activated()
        self.assertEqual(self.calls, [("DOC.IMPORT.STEP", {"path": "C:/parts/bolt.step", "structure": False})])

    def test_insert_step_file_can_keep_its_assembly_structure(self):
        """BUG-444: the picker offers a structured (nested) STEP insert, not only a flat one."""
        self.selection[:] = [self.assembly]
        with patch.object(self.ui, "insert_picker",
                          side_effect=lambda _asm, _place, import_step, **_kw: import_step("C:/parts/rig.step", structure=True)):
            self.adapter.AssemblyInsert().Activated()
        self.assertEqual(self.calls, [("DOC.IMPORT.STEP", {"path": "C:/parts/rig.step", "structure": True})])

    def test_source_picker_excludes_origin_furniture_and_cyclic_assemblies(self):
        destination = self.doc.add("PickerNested", "Assembly::AssemblyObject", self.assembly)
        origin = self.doc.add("Origin001", "App::Origin")
        axis = self.doc.add("X_Axis", "App::Line", origin)
        plane = self.doc.add("XY_Plane", "App::Plane", origin)
        standalone_axis = self.doc.add("LooseAxis", "App::Line")
        candidates = self.ui._source_objects(destination)
        for unwanted in (destination, self.assembly, origin, axis, plane, standalone_axis):
            self.assertNotIn(unwanted, candidates)
        self.assertIn(self.part, candidates)
        self.assertIn(self.nested, candidates)
        self.assertIn("SourceDoc:Bolt", self.context.display_name(self.part))

    def test_source_picker_offers_a_step_group_that_holds_bodies(self):
        """BUG-444: a structured STEP import is an App::Part with no Shape; it is placed whole."""
        destination = self.doc.add("PickerNested2", "Assembly::AssemblyObject", self.assembly)
        rig = self.doc.add("Rig", "App::Part")
        sub = self.doc.add("Sub", "App::Part", rig)
        self.doc.add("Pin", "Part::Feature", sub)
        empty = self.doc.add("EmptyGroup", "App::Part")
        for group in (rig, sub, empty):
            del group.Shape  # an App::Part has no Shape
        candidates = self.ui._source_objects(destination)
        self.assertIn(rig, candidates)
        self.assertIn(sub, candidates)
        self.assertNotIn(empty, candidates)

    def test_insert_move_placed_opens_shared_move_preview(self):
        placed = self.doc.add("PlacedLink", "App::Link", self.assembly)
        self.selection[:] = [self.assembly]
        with patch.object(self.ui, "insert_picker",
                          side_effect=lambda *_a, on_move=None: on_move(placed.Name)):  # A5-03: non-modal
            with patch.object(sys.modules["FoamGui"], "runCommand") as run:
                self.adapter.AssemblyInsert().Activated()
        self.assertEqual(self.selection, [placed])
        run.assert_called_once_with("FoamCAD_DirectMoveComponent")

    def test_ground_solve_and_query_have_explicit_destination(self):
        self.selection[:] = [self.link]
        self.adapter.AssemblyGround().Activated()
        self.adapter.AssemblySolve().Activated()
        self.adapter.AssemblyJointQuery().Activated()
        # Ground, Solve, then Joint diagnostics = CAD.ASSEMBLY.DOF + CAD.ASSEMBLY.JOINT.QUERY.
        self.assertEqual([params["assembly"] for _op, params in self.calls], ["AssemblyA"] * 4)

    def test_joint_create_edit_remove_have_valid_type_and_owner(self):
        self.selection[:] = [self.link]
        self.selection_ex[:] = [types.SimpleNamespace(ObjectName="BoltLink", SubElementNames=["Face1"]),
                                types.SimpleNamespace(ObjectName="BoltLink", SubElementNames=["Face2"])]
        with patch.object(self.ui, "joint_card", side_effect=lambda _asm, **kw: kw["on_apply"]({
                "joint_type": "Fixed", "reference1": "BoltLink.Face1", "reference2": "BoltLink.Face2"})):
            self.adapter.AssemblyJointCreate().Activated()
        self.selection[:] = [self.joint]
        with patch.object(self.ui, "joint_card", side_effect=lambda _asm, **kw: kw["on_apply"]({
                "joint_type": "Fixed", "reference1": "BoltLink.Face1", "reference2": "BoltLink.Face2"})):
            self.adapter.AssemblyJointEdit().Activated()
        self.adapter.AssemblyJointRemove().Activated()
        self.assertEqual([op for op, _ in self.calls], [
            "CAD.ASSEMBLY.JOINT.CREATE", "CAD.ASSEMBLY.JOINT.EDIT", "CAD.ASSEMBLY.JOINT.REMOVE"])
        self.assertTrue(all(params["assembly"] == "AssemblyA" for _, params in self.calls))
        self.assertEqual(self.calls[0][1]["joint_type"], "Fixed")

    def test_duplicate_copy_and_reparent_payloads(self):
        self.selection[:] = [self.link]
        self.adapter.AssemblyDuplicate().Activated()
        # BUG-2988: the copy's name and the reparent's destination / preserve_world are on forms (seams here)
        box = types.SimpleNamespace(Ok=1, Cancel=2, question=lambda *_args: 1)
        with patch.object(self.ui, "qt", return_value=(None, types.SimpleNamespace(QMessageBox=box))), \
                patch.object(self.adapter, "_ask_independent", side_effect=lambda _a, _t, _m, run: run({})):
            self.adapter.AssemblyIndependentCopy().Activated()
        answer = {"destination": self.nested.Name, "preserve_world": True}
        with patch.object(self.adapter, "_ask_reparent", side_effect=lambda _d, _a, _t, run, **_k: run(answer)):
            self.adapter.AssemblyReparent().Activated()  # with its paired Fixed joint (PLAN-038 F-6-24)
            free = self.doc.add("FreeLink", "App::Link", self.assembly)
            self.selection[:] = [free]
            self.adapter.AssemblyReparent().Activated()
        self.assertEqual([op for op, _ in self.calls], [
            "CAD.ASSEMBLY.DUPLICATE", "CAD.ASSEMBLY.COPY.INDEPENDENT", "CAD.ASSEMBLY.REPARENT", "CAD.ASSEMBLY.REPARENT"])
        self.assertEqual(self.calls[2][1]["target"], "BoltLink")
        self.assertEqual(self.calls[3][1], {"assembly": "AssemblyA", "target": "FreeLink",
                                             "destination": "AssemblyB", "preserve_world": True})

    def test_reparent_with_a_grounded_joint_states_the_impact_on_the_form_not_a_modal_box(self):  # BUG-3210
        free = self.doc.add("GroundedLink", "App::Link", self.assembly)
        ground = self.doc.add("GroundJoint", "App::FeaturePython", self.joints)
        ground.ObjectToGround = free
        ground.Reference1 = ground.Reference2 = None
        self.selection[:] = [free]
        forms = []

        def modal(*_args):
            raise AssertionError("a modal QMessageBox was opened")
        box = types.SimpleNamespace(Ok=1, Cancel=2, question=modal, information=modal)
        answer = {"destination": self.nested.Name, "preserve_world": True}

        def form(_d, _a, _t, run, **options):
            forms.append(options)
            run(answer)
        with patch.object(self.ui, "qt", return_value=(None, types.SimpleNamespace(QMessageBox=box))), \
                patch.object(self.adapter, "_ask_reparent", side_effect=form):
            self.adapter.AssemblyReparent().Activated()
        self.assertIn("GroundJoint", forms[0].get("impact", ""))  # the form says which joint moves with it
        self.assertEqual(self.calls[-1], ("CAD.ASSEMBLY.REPARENT", {
            "assembly": "AssemblyA", "target": "GroundedLink", "destination": "AssemblyB", "preserve_world": True}))

    def test_duplicate_selects_new_instance_and_opens_move_preview(self):
        copied = self.doc.add("BoltLinkCopy", "App::Link", self.assembly)
        self.selection[:] = [self.link]
        artifact = types.SimpleNamespace(payload={"operation": "duplicate", "link": copied.Name})
        result = types.SimpleNamespace(artifacts=[artifact])
        with patch.object(self.adapter, "_run", return_value=result):
            with patch.object(sys.modules["FoamGui"], "runCommand") as run:
                self.adapter.AssemblyDuplicate().Activated()
        self.assertEqual(self.selection, [copied])
        run.assert_called_once_with("FoamCAD_DirectMoveComponent")

    def test_copy_paste_retains_occurrence_document_identity(self):
        self.selection[:] = [self.link]
        self.adapter.AssemblyCopy().Activated()
        self.selection[:] = [self.nested]
        self.adapter.AssemblyPasteLinked().Activated()
        self.assertEqual(self.calls[-1], ("CAD.ASSEMBLY.DUPLICATE", {
            "assembly": "AssemblyB", "targets": [{"document": "Destination", "object": "BoltLink"}]}))

    def test_nested_assembly_reparent_uses_parent_as_source(self):
        nested = self.doc.add("SubAssembly", "Assembly::AssemblyObject", self.assembly)
        self.selection[:] = [nested]
        answer = {"destination": self.nested.Name, "preserve_world": False}
        with patch.object(self.adapter, "_ask_reparent", side_effect=lambda _d, _a, _t, run, **_k: run(answer)):
            self.adapter.AssemblyReparent().Activated()
        self.assertFalse(self.calls[-1][1]["preserve_world"])  # BUG-2988: the form's preserve_world is sent
        self.assertEqual(self.calls[-1][1]["assembly"], "AssemblyA")
        self.assertEqual(self.calls[-1][1]["target"], "SubAssembly")

    def test_isolation_restores_previously_hidden_occurrences(self):
        sibling = self.doc.add("SecondLink", "App::Link", self.assembly)
        sibling.ViewObject.Visibility = False
        self.selection[:] = [self.link]
        self.adapter.AssemblyIsolate().Activated()
        self.assertTrue(self.link.ViewObject.Visibility)
        self.assertFalse(sibling.ViewObject.Visibility)
        self.adapter.AssemblyExitIsolation().Activated()
        self.assertTrue(self.link.ViewObject.Visibility)
        self.assertFalse(sibling.ViewObject.Visibility)
        self.assertEqual(self.adapter.AssemblyIsolate.operation_id, "")
        self.assertEqual(self.adapter.AssemblyCopy.operation_id, "")

    def test_tree_context_shows_identity_source_and_visibility(self):
        # BUG-237: the link is a class fixture; leaving it hidden made the
        # isolation test fail whenever this test ran first.
        self.addCleanup(setattr, self.link.ViewObject, "Visibility", self.link.ViewObject.Visibility)
        self.addCleanup(vars(self.link).pop, "LinkedObject", None)
        self.link.LinkedObject = self.part
        self.link.ViewObject.Visibility = False
        description = self.tree.describe_selection([self.link])
        self.assertIn("Destination:BoltLink", description)
        self.assertIn("SourceDoc:Bolt", description)
        self.assertIn("hidden", description)
        self.link.FoamCADSuppressed = '{"joints": []}'  # M7 D-B054-10: a suppressed component says so
        self.addCleanup(vars(self.link).pop, "FoamCADSuppressed", None)
        self.assertIn("suppressed", self.tree.describe_selection([self.link]))

    def test_tree_drop_intent_preserves_native_reorder_and_names_copy_modes(self):
        qt = types.SimpleNamespace(ControlModifier=1, ShiftModifier=2)
        self.assertIsNone(self.tree.drop_intent(self.link, self.assembly, 0, qt))
        self.assertEqual(self.tree.drop_intent(self.link, self.nested, 0, qt), "move")
        self.assertEqual(self.tree.drop_intent(self.link, self.nested, 1, qt), "linked")
        self.assertEqual(self.tree.drop_intent(self.link, self.nested, 2, qt), "independent")

    def test_tree_drop_badge_names_the_effect_and_the_switching_key(self):
        move = self.tree.drop_badge("Bolt", "Sub", "move")
        self.assertIn("Move; world placement preserved", move)
        self.assertIn("Ctrl = linked copy", move)
        self.assertIn("Shift = independent copy", move)
        self.assertIn("release Ctrl", self.tree.drop_badge("Bolt", "Sub", "linked"))
        self.assertIn("release Shift", self.tree.drop_badge("Bolt", "Sub", "independent"))

    def test_smaller_option_gaps(self):  # PLAN-021 A5-17: mate name, explode-lines configuration and clear
        mates = importlib.import_module("Gui.commands_assembly_mates")
        try:
            params, _ = mates.mate_request("Coincident", ["A.Face1", "B.Face2", "", ""], name=" Bolt seat ")
            self.assertEqual(params["name"], "Bolt seat")
            params, _ = mates.mate_request("Coincident", ["A.Face1", "B.Face2", "", ""], name="  ")
            self.assertNotIn("name", params)
            self.assertEqual(mates.explode_lines_params("Asm", {"name": "Exploded", "clear": False}),
                             {"assembly": "Asm", "name": "Exploded"})
            self.assertEqual(mates.explode_lines_params("Asm", {"name": "Exploded", "clear": True}),
                             {"assembly": "Asm", "name": "Exploded", "clear": True})
            # BUG-2991: Explode steps sends the step the Step box chose, else the progress (the facade takes one)
            self.assertEqual(mates.step_request("Ex1", 0.25), {"name": "Ex1", "progress": 0.25})
            self.assertEqual(mates.step_request("Ex1", 0.25, 2), {"name": "Ex1", "step": 2})
            source = Path(mates.__file__).read_text(encoding="utf-8")
            steps = source[source.index("def explode_steps_card("):source.index("class AssemblyExplodeSteps")]
            self.assertIn('"assembly": owner, "name": config, "progress": slider, "step": stepper', steps)
            self.assertIn("card_host.adopt(dialog, label, apply_button)", steps)
            motion = source[source.index("def motion_card("):source.index("class AssemblyMotion(")]
            self.assertIn("card_host.adopt(dialog, status)", motion)
            self.assertIn('"motion_type": kind', motion)
            self.assertIn("FoamCADMateName", source)
            lines = source[source.index("class AssemblyExplodeLines"):source.index("def _run_quiet")]
            self.assertIn("show_options(", lines)
        finally:
            sys.modules.pop("Gui.commands_assembly_mates", None)

    def test_a_scheduled_step_import_selects_its_rows_when_it_ends(self):  # round B live (nested insert)
        callbacks, got = [], []
        receipt = types.SimpleNamespace(add_done_callback=callbacks.append)  # pending: no `created` yet
        host = types.ModuleType("Gui.options_host")
        host.file_dialog = lambda *a, **k: "C:/parts/rig.step"
        with patch_modules({"Gui.options_host": host}), \
                patch.object(self.ui, "activate_destination", lambda _a: None):
            self.assertIsNone(self.ui._open_source_file(None, self.assembly, lambda path: receipt, then=got.append))
            self.assertEqual(len(callbacks), 1)
            self.doc.add("StepRoot", label="Rig")  # not a shared fixture: the import hides what it selects
            ended = types.SimpleNamespace(succeeded=True, created=[types.SimpleNamespace(identifier="StepRoot")])
            callbacks[0](types.SimpleNamespace(result=ended))
        self.assertEqual(got, [["StepRoot"]])

    @staticmethod
    def _pending():
        """A fake pending Receipt (2D.2) with no CommandResult fields; ``end(ok)`` finishes it."""
        callbacks = []
        receipt = types.SimpleNamespace(add_done_callback=callbacks.append, done=False)

        def end(ok=True, artifacts=()):
            for callback in callbacks:
                callback(types.SimpleNamespace(result=types.SimpleNamespace(
                    succeeded=ok, message="m", artifacts=list(artifacts))))
        return receipt, end

    def test_collapse_for_edit_notes_only_after_the_apply_ends(self):  # BUG-2421 A3
        status = types.ModuleType("Gui.statusbar")
        status.user_error = status.user_message = status.user_warning = lambda *_a: None
        with patch_modules({"Gui.statusbar": status}):
            config = importlib.import_module("Gui.commands_assembly_config")
        try:
            printed = []
            fc = sys.modules["FoamApp"]
            for ok in (False, True):
                receipt, end = self._pending()
                with patch.object(fc.Console, "PrintMessage", printed.append, create=True), \
                        patch.object(config.assembly_configs, "exploded_target", lambda _a: "Exploded"), \
                        patch.object(config, "_run", lambda *_a, **_k: receipt):
                    self.assertEqual(config.collapse_for_edit(self.doc.Name, [self.assembly.Name]),
                                     [self.assembly.Name])
                    self.assertEqual(printed, [])      # nothing said while the CONFIG.APPLY is pending
                    end(ok=ok)                         # a refusal says nothing; success says it once
            self.assertEqual(len(printed), 1)
            self.assertIn("collapsed to the assembled pose", printed[0])
        finally:
            sys.modules.pop("Gui.commands_assembly_config", None)

    def test_large_mode_announces_only_after_the_op_succeeds(self):  # BUG-2421 A5
        scale = importlib.import_module("Gui.commands_assembly_scale")
        try:
            forms, announced = [], []
            for ok in (False, True):
                receipt, end = self._pending()
                with patch.object(scale, "resolve_assembly", lambda **_k: self.assembly), \
                        patch.object(scale.assembly_scale, "large_mode_state", lambda _a: {"threshold": 5}), \
                        patch.object(scale.assembly_scale, "occurrences", lambda _a: []), \
                        patch.object(scale, "show_options", lambda *a, **_k: forms.append(a[3])), \
                        patch.object(scale, "_execute", lambda *_a, **_k: receipt), \
                        patch.object(scale, "announce", announced.append):
                    scale.AssemblyLargeMode().Activated()
                    self.assertIs(forms[-1]({"enabled": True, "threshold": 3}), receipt)
                    self.assertEqual(announced, [])
                    end(ok=ok)
            self.assertEqual(announced, [self.assembly])
        finally:
            sys.modules.pop("Gui.commands_assembly_scale", None)

    def test_card_follow_ups_read_the_receipt_when_it_ends(self):  # BUG-2421 A1 A2 A4 (Qt cards: source level)
        root = Path(__file__).resolve().parents[1] / "Gui"
        mates = (root / "commands_assembly_mates.py").read_text(encoding="utf-8")
        replace = mates[mates.index("def replace_card("):mates.index("class AssemblyReplace(")]
        apply = replace[replace.index("    def apply():"):replace.index("    def replaced(result):")]
        self.assertIn("when_done(result, replaced)", apply)
        self.assertNotIn(".artifacts", apply)
        occurrence = (root / "commands_assembly_occurrence.py").read_text(encoding="utf-8")
        apply = occurrence[occurrence.index("    def apply():"):occurrence.index("    def configured(result):")]
        self.assertIn("when_done(result, configured)", apply)
        self.assertNotIn(".artifacts", apply)
        tree = (root / "assembly_tree.py").read_text(encoding="utf-8")
        drop = tree[tree.index("            from .commands_assembly import _run, when_done"):]
        drop = drop[:drop.index("event.acceptProposedAction()")]
        self.assertIn("when_done(result,", drop)
        self.assertNotIn('"Dropped into " if result is not None', drop)

    def test_mate_inference_hint_does_not_need_an_instant_op(self):  # BUG-2421 instant-only site
        receipt, end = self._pending()
        commands = sys.modules["Gui.commands"]
        later = []
        payload = {"mate": "Coincident", "supported": True, "reason": "two planes"}
        with patch.object(commands, "invoke", lambda *_a, **_k: receipt), \
                patch.object(commands, "pending", lambda v: v is receipt, create=True), \
                patch.object(commands, "when_done", lambda v, then: v.add_done_callback(
                    lambda done: then(done.result)), create=True):
            self.assertIsNone(self.ui._suggested_joint_type(self.assembly, ("A.Face1", "B.Face2"),
                                                            then=later.append))
            self.assertEqual(later, [])
            end(ok=True, artifacts=[types.SimpleNamespace(payload=payload)])
        from foamcad.cad.assembly_mates import NATIVE_TYPE
        self.assertEqual(later, [(NATIVE_TYPE["Coincident"], "Coincident (a Distance joint): two planes")])  # M7 D-B053-5

    def test_flexible_second_press_sees_the_first_press(self):  # BUG-2422
        review = importlib.import_module("Gui.commands_assembly_review")
        try:
            sub = types.SimpleNamespace(Name="L_Sub", Rigid=True, Document=self.doc)
            sent, ends = [], []

            def execute(_op, **params):
                sent.append(params["flexible"])
                receipt, end = self._pending()
                ends.append(end)
                return receipt
            with patch.object(review, "_selection", lambda: [sub]), \
                    patch.object(review, "resolve_assembly", lambda _s: self.assembly), \
                    patch.object(review, "_execute", execute):
                review.AssemblyFlexible().Activated()
                review.AssemblyFlexible().Activated()   # the first has not adopted: Rigid still reads True
                self.assertEqual(sent, [True, False])
                ends[0]()
                review.AssemblyFlexible().Activated()   # the second press is still running: it counts
                self.assertEqual(sent, [True, False, True])
                ends[1]()
                ends[2]()
            self.assertEqual(review._RIGID_WANTED, {})
        finally:
            sys.modules.pop("Gui.commands_assembly_review", None)

    def test_a_native_joint_double_click_opens_the_joint_card(self):  # PLAN-021 A5-06 (3A's matches= hook)
        self.assertTrue(self.adapter.is_native_joint(self.joint))
        self.assertFalse(self.adapter.is_native_joint(self.joints))
        self.assertFalse(self.adapter.is_native_joint(self.link))
        fe = importlib.import_module("Gui.feature_edit")
        self.adapter._register_joint_editor()
        self.assertIs(fe.registered_editor(self.joint).panel, self.adapter.open_joint_edit)
        self.assertIsNone(fe.registered_editor(self.joints))
        opened = []
        with patch.object(self.ui, "joint_card", lambda assembly, **kw: opened.append((assembly, kw)) or "card"):
            self.assertEqual(self.adapter.open_joint_edit(self.joint), "card")
        self.assertIs(opened[0][0], self.assembly)
        self.assertEqual(opened[0][1]["references"], ["BoltLink.Face1", "BoltLink.Face2"])

    def test_a_typed_insert_name_numbers_each_copy(self):  # PLAN-021 A5-17
        names = self.adapter.insert_names
        self.assertEqual(names("Bracket", 3, set()), ["Bracket", "Bracket_2", "Bracket_3"])
        self.assertEqual(names(" Bracket ", 2, {"Bracket", "Bracket_2"}), ["Bracket_3", "Bracket_4"])
        source = Path(self.adapter.__file__).read_text(encoding="utf-8")
        insert = source[source.index("class AssemblyInsert"):source.index("class AssemblyGround")]
        self.assertIn("def place(sources, local_xyz, rigid=None, name=None, fix_first=True, **options)", insert)
        self.assertIn('entry["name"] = unique', insert)
        picker = Path(self.ui.__file__).read_text(encoding="utf-8")
        self.assertIn('"FoamCADAssemblyInsertName"', picker)
        self.assertIn('extra["name"] = insert_name.text().strip()', picker)

    def test_suppress_and_lightweight_toggle_on_a_selection(self):  # PLAN-021 A5-19
        scale = importlib.import_module("Gui.commands_assembly_scale")
        try:
            a, b = types.SimpleNamespace(Name="L1", on=True), types.SimpleNamespace(Name="L2", on=False)
            on = lambda o: o.on  # noqa: E731
            self.assertEqual(scale.toggle_params("Asm", [a, b], on, "suppressed"),
                             {"assembly": "Asm", "targets": ["L1", "L2"], "suppressed": True})
            self.assertEqual(scale.toggle_params("Asm", [a], on, "enabled"),
                             {"assembly": "Asm", "targets": ["L1"], "enabled": False})
            source = Path(scale.__file__).read_text(encoding="utf-8")
            suppress = source[source.index("class AssemblySuppressComponent"):source.index("def large_mode_fields")]
            self.assertNotIn("show_options(", suppress)
            self.assertIn("_run_async(", suppress)
            light = source[source.index("class AssemblyLightweight"):source.index("class AssemblySuppressComponent")]
            self.assertLess(light.index("_run_async("), light.index("show_options("))
        finally:
            sys.modules.pop("Gui.commands_assembly_scale", None)

    def test_motion_units_and_playback(self):  # PLAN-021 A5-13
        mates = importlib.import_module("Gui.commands_assembly_mates")
        try:
            self.assertEqual(mates.formula_text("90*time", "Angular", "deg"), "(90*time)*pi/180")
            self.assertEqual(mates.formula_text("1.57*time", "Angular", "rad"), "1.57*time")
            self.assertEqual(mates.formula_text("2*time", "Linear", "m"), "(2*time)*1000")
            self.assertEqual(mates.formula_text("5*time", "Linear", "mm"), "5*time")
            self.assertEqual(mates.FORMULA_UNITS["Angular"][0], "deg")   # degrees by default
            self.assertEqual(mates.next_frame(3, 5), 4)
            self.assertIsNone(mates.next_frame(4, 5))                    # Play stops on the last frame
            self.assertEqual(mates.next_frame(4, 5, loop=True), 0)
            source = Path(mates.__file__).read_text(encoding="utf-8")
            card = source[source.index("def motion_card("):source.index("class AssemblyMotion")]
            for name in ("FoamCADMotionSlider", "FoamCADMotionPlay", "FoamCADMotionUnit"):
                self.assertIn(name, card)
        finally:
            sys.modules.pop("Gui.commands_assembly_mates", None)

    def test_motion_card_default_and_name_match_the_operation(self):  # PLAN-024 BUG-2995
        """The card defaulted to 90*time and had no name; MOTION.CREATE defaulted to 30*time (rad) and takes a name."""
        from foamcad.cad import assembly_tools as tools
        mates = importlib.import_module("Gui.commands_assembly_mates")
        try:
            for kind, units in mates.FORMULA_UNITS.items():
                self.assertEqual(mates.formula_text(mates.MOTION_DEFAULT_TEXT, kind, units[0]),
                                 tools.DEFAULT_MOTION_FORMULA[kind], kind)
            source = Path(mates.__file__).read_text(encoding="utf-8")
            card = source[source.index("def motion_card("):source.index("class AssemblyMotion")]
            self.assertIn("FoamCADMotionName", card)
            self.assertIn('{"name": name.text().strip()}', card)
        finally:
            sys.modules.pop("Gui.commands_assembly_mates", None)

    def test_interference_scope_and_clash_volume(self):  # PLAN-021 A5-08
        mates = importlib.import_module('Gui.commands_assembly_mates')
        try:
            self.assertEqual(mates.scope_exclude(['A', 'B', 'C', 'D'], ['B', 'D']), ['A', 'C'])
            self.assertEqual(mates.scope_exclude(['A', 'B'], []), [])  # nothing picked: the whole assembly
            # M7 D-B054-4: one picked component is checked against the rest, not against nothing
            self.assertEqual(mates.scope_ignore(['A', 'B', 'C', 'D'], ['B']), [['A', 'C'], ['A', 'D'], ['C', 'D']])
            self.assertEqual(mates.scope_ignore(['A', 'B', 'C'], ['A', 'B']), [])
            source = Path(mates.__file__).read_text(encoding='utf-8')
            card = source[source.index('def interference_card('):source.index('def bom_dialog(')]
            self.assertIn('FoamCADInterferenceSelectedOnly', card)
            self.assertIn('overlap.measure(', card)          # the clash volume of the picked row (BUG-4909)
            self.assertIn('show_ghosts(', card)
            self.assertIn('_show(dialog, outside=True)', card)  # M7 D-B054-3: left of the view, headings whole
            self.assertIn('ResizeToContents', card)
            self.assertNotIn('interference_card(assembly, [], run)', source)  # the selection reaches the card
        finally:
            sys.modules.pop('Gui.commands_assembly_mates', None)

    def test_pattern_card_picks_and_preview(self):  # PLAN-021 A5-07
        mates = importlib.import_module("Gui.commands_assembly_mates")
        try:
            mm = lambda v: mates.Quantity(v, "mm")  # noqa: E731
            moves = mates.pattern_moves({"kind": "linear", "count": 3, "direction": "X", "spacing": mm(20.0)})
            self.assertEqual(moves, [("t", (20.0, 0.0, 0.0)), ("t", (40.0, 0.0, 0.0))])
            moves = mates.pattern_moves({"kind": "linear", "count": 2, "direction": "X",
                                         "spacing": mates.Quantity(2.0, "cm")})  # BUG-2427: read in mm
            self.assertEqual(moves, [("t", (20.0, 0.0, 0.0))])
            moves = mates.pattern_moves({"kind": "linear", "count": 2, "direction": (0.0, 0.0, 2.0),
                                         "spacing": mm(5.0)})  # a picked edge's vector is normalised
            self.assertEqual(moves, [("t", (0.0, 0.0, 5.0))])
            moves = mates.pattern_moves({"kind": "circular", "count": 4, "axis": "Z",
                                         "center": [mm(1.0), mm(2.0), mm(0.0)],
                                         "angle": mates.Quantity(360.0, "deg")})
            self.assertEqual([m[2] for m in moves], [90.0, 180.0, 270.0])
            self.assertEqual(moves[0][1], (0.0, 0.0, 1.0))
            self.assertEqual(moves[0][3], (1.0, 2.0, 0.0))
            self.assertEqual(mates.pattern_moves({"kind": "mirror", "plane": "YZ"}), [])
            self.assertEqual(mates.edge_direction((1.0, 1.0, 0.0), (4.0, 5.0, 0.0)), (0.6, 0.8, 0.0))
            source = Path(mates.__file__).read_text(encoding="utf-8")
            card = source[source.index("def pattern_card("):source.index("class AssemblyPattern")]
            for name in ("FoamCADPatternUseSelection", "FoamCADPatternFromEdge", "show_ghosts("):
                self.assertIn(name, card)
        finally:
            sys.modules.pop("Gui.commands_assembly_mates", None)

    def test_replace_card_file_route_and_repairs(self):  # PLAN-021 A5-14
        mates = importlib.import_module("Gui.commands_assembly_mates")
        try:
            items = [("Dest", "Bolt"), ("Other", "Nut"), ("Dest", "Washer")]
            self.assertEqual(mates.source_index(items, ["Washer"], "Dest"), 2)   # a STEP imported into Dest
            self.assertEqual(mates.source_index(items, [], "Other"), 1)          # a document opened
            self.assertEqual(mates.source_index(items, [], "Nowhere"), -1)
            payload = {"unmapped": [{"joint": "J1", "connector": 1}, {"joint": "J1", "connector": 2},
                                    {"joint": "J4", "connector": 1}]}
            self.assertEqual(mates.repair_joints(payload), ["J1", "J4"])
            self.assertEqual(mates.repair_joints({}), [])
        finally:
            sys.modules.pop("Gui.commands_assembly_mates", None)

    def test_a_routed_replace_refusal_keeps_its_reason_on_the_card(self):  # BUG-2606 (w4_n923 A3.4)
        mates = importlib.import_module("Gui.commands_assembly_mates")
        try:
            refused = types.SimpleNamespace(succeeded=False, message="CAD.ASSEMBLY.REPLACE: Chain broke 2 objects")
            ok = types.SimpleNamespace(succeeded=True, message="done")
            self.assertEqual(mates.refusal_reason(types.SimpleNamespace(result=refused)),
                             "CAD.ASSEMBLY.REPLACE: Chain broke 2 objects")
            self.assertEqual(mates.refusal_reason(types.SimpleNamespace(result=ok)), "")
            self.assertEqual(mates.refusal_reason(types.SimpleNamespace(result=None)), "")  # cancelled / crashed
            self.assertEqual(mates.refusal_reason(None), "")
            source = Path(mates.__file__).read_text(encoding="utf-8")
            replaced = source[source.index("    def replaced(result):"):]
            replaced = replaced[:replaced.index("        payload = ")]
            self.assertIn('getattr(dialog, "_foamcad_refusal", "")', replaced)
            apply = source[source.index("    def apply():", source.index("def replace_card(")):]
            apply = apply[:apply.index("    def replaced(result):")]
            keep = apply.index('setattr(dialog, "_foamcad_refusal", refusal_reason(done))')
            self.assertLess(keep, apply.index("when_done(result, replaced)"))  # callbacks run in order
            # the live row that drives a routed refusal from the card reads that exact text once the job ended
            check = (Path(__file__).resolve().parent / "w4_n923_asm_gui_check.py").read_text(encoding="utf-8")
            row = check[check.index('reach: refuse replace'):check.index('"A3.5 native assembly drag')]
            self.assertIn('message.startswith("Replace refused: ")', row)
            self.assertLess(row.index("g.settle()"), row.index("message = report.text()"))
            self.assertIn('tr("Replace refused: {exc}")', replaced)
        finally:
            sys.modules.pop("Gui.commands_assembly_mates", None)

    def test_w3e_form_helpers(self):  # PLAN-024 W3-E: BUG-2866 / BUG-2988 form values -> facade keys (pure)
        a = self.adapter
        self.assertEqual(a.parse_joint_references(" J1 = LC.Face2; J2=LC,"), {"J1": "LC.Face2", "J2": "LC"})
        with self.assertRaisesRegex(ValueError, "JointName=Occurrence.Face"):
            a.parse_joint_references("J1 LC.Face2")
        self.assertEqual(a.duplicate_params({}), {"with_joints": False})
        self.assertEqual(a.duplicate_params({"with_joints": True, "joint_references": "J1=LC.Face2"}),
                         {"with_joints": True, "joint_references": {"J1": "LC.Face2"}})
        with self.assertRaisesRegex(ValueError, "Copy with mates"):
            a.duplicate_params({"with_joints": False, "joint_references": "J1=LC.Face2"})
        self.assertEqual(a.name_params({"name": " Copy_1 "}), {"name": "Copy_1"})
        self.assertEqual(a.name_params({"name": ""}, 3), {})
        with self.assertRaisesRegex(ValueError, "one copy"):
            a.name_params({"name": "Copy"}, 2)
        with self.assertRaisesRegex(ValueError, "not a valid name"):
            a.name_params({"name": "2 bad"})
        self.assertEqual(a.create_params({"name": "Sub", "parent": a.ROOT}), {"name": "Sub"})
        self.assertEqual(a.create_params({"name": "", "parent": "Asm"}), {"parent": "Asm"})
        self.assertEqual(a.reparent_params({"destination": "Sub", "preserve_world": False}),
                         {"destination": "Sub", "preserve_world": False})
        with self.assertRaisesRegex(ValueError, "Choose the assembly"):
            a.reparent_params({"destination": ""})
        refusal = a.form_run(a.reparent_params, {"destination": ""}, lambda params: self.fail("ran"))
        self.assertEqual((refusal.status, refusal.succeeded), ("REJECTED", False))
        self.assertEqual(a.form_run(a.create_params, {"name": "X"}, lambda params: params), {"name": "X"})
        self.assertEqual(self.ui.insert_options(True, False, " "), {"fix_first": True})
        self.assertEqual(self.ui.insert_options(False, True, " Rounded "),
                         {"fix_first": False, "mate_references": True, "configuration": "Rounded"})
        self.assertEqual(self.ui.joint_pick_reference("Asm", "LC.Face6."), "Asm.LC.Face6")
        self.assertEqual(self.ui.joint_pick_reference("LC", ""), "LC")

    def test_w3e_cards_are_not_modal_and_map_their_keys(self):  # BUG-2794 / 2795 / 2991
        source = Path(self.adapter.__file__).read_text(encoding="utf-8")
        self.assertNotIn("dialog.exec()", source)                  # JointRepair and PartProperties
        repair = source[source.index("class AssemblyJointRepair"):source.index("class AssemblyJointRemove")]
        self.assertIn('dialog._foamcad_fields = {"reference1": edits[0], "reference2": edits[1]}', repair)
        self.assertIn("card_host.adopt(dialog, impact", repair)
        props = source[source.index("class PartProperties"):source.index("COMMANDS = {")]
        self.assertIn("card_host.adopt(dialog, status", props)
        self.assertIn("dialog._foamcad_fields = dict(editors)", props)
        self.assertNotIn("QMessageBox", source[source.index("class AssemblyDuplicate"):
                                               source.index("class AssemblyIndependentCopy")])
        card = Path(self.ui.__file__).read_text(encoding="utf-8")
        card = card[card.index("def joint_card("):card.index("def insert_options(")]
        for needle in ('"FoamCADJointName"', 'f"FoamCADJointPick{index + 1}"', "FoamGui.Selection.addObserver",
                       "FoamGui.Selection.removeObserver", 'params["name"] = joint_name.text().strip()',
                       '"reference1": refs[0], "reference2": refs[1]'):
            self.assertIn(needle, card)

    def test_m7_export_asks_to_replace_once(self):  # D-B054-12: the save dialog asked about the STEP already
        self.assertFalse(self.adapter.replace_question_needed(True, True))
        self.assertFalse(self.adapter.replace_question_needed(True, False))
        self.assertTrue(self.adapter.replace_question_needed(False, True))
        self.assertFalse(self.adapter.replace_question_needed(False, False))

    def test_m7_joint_suggestion_names_the_card_type(self):  # D-B053-5: type Distance, hint said only Coincident
        self.assertEqual(self.ui.suggestion_text("Coincident", "Distance", "two planar faces"),
                         "Coincident (a Distance joint): two planar faces")
        self.assertEqual(self.ui.suggestion_text("Parallel", "Parallel", "two planes"), "Parallel: two planes")

    def test_m7_cards_open_beside_the_view(self):  # D-B052-6 / D-B055-1: a card does not cover the model
        self.assertEqual(self.ui.side_position((100, 50, 1000, 600), (400, 300)), (112, 62))
        self.assertIsNone(self.ui.side_position((0, 0, 300, 600), (400, 300)))  # too narrow: Qt places it
        # D-B051-4: the Insert part picker opens left of the view (over the panels), else at its top left
        self.assertEqual(self.ui.left_of_view_position((500, 50, 800, 600), (460, 300), 0), (40, 62))
        self.assertEqual(self.ui.left_of_view_position((300, 50, 1000, 600), (460, 300), 0), (312, 62))
        ui_text = Path(self.ui.__file__).read_text(encoding="utf-8")
        self.assertIn("beside_view(dialog, outside=True)", ui_text[ui_text.index("def insert_picker("):])
        gui = Path(self.ui.__file__).resolve().parent
        ui = (gui / "assembly_ui.py").read_text(encoding="utf-8")
        self.assertIn("beside_view(dialog)", ui[ui.index("def _exec("):ui.index("def front(")])
        mates = (gui / "commands_assembly_mates.py").read_text(encoding="utf-8")
        self.assertIn("assembly_ui.beside_view(dialog, outside)", mates[mates.index("def _show("):mates.index("MATE_FIELDS")])

    def test_w3e_cards_take_the_keyboard(self):  # D9: one Esc closes a card a menu opened, Enter commits it
        gui = Path(self.ui.__file__).resolve().parent
        ui = (gui / "assembly_ui.py").read_text(encoding="utf-8")
        front = ui[ui.index("def front(dialog):"):ui.index("def warn(")]
        for needle in ("app.activePopupWidget() is not None", "app.activeWindow() not in (None, main)",
                       "dialog.activateWindow()", "app.focusWindowChanged.connect(changed)"):
            self.assertIn(needle, front)
        self.assertIn("front(dialog)", ui[ui.index("def _exec("):ui.index("def front(")])
        mates = (gui / "commands_assembly_mates.py").read_text(encoding="utf-8")
        self.assertIn("assembly_ui.front(dialog)", mates[mates.index("def _show("):mates.index("MATE_FIELDS")])
        self.assertNotIn("_EscStopsPicking", mates)                 # BUG-3188: one Esc, picking included
        steps = mates[mates.index("def explode_steps_card("):mates.index("class AssemblyExplodeSteps")]
        self.assertIn("apply_button.setDefault(True)", steps)       # BUG-2991: Enter in Step applies
        self.assertIn("button.setAutoDefault(False)", steps)
        context = (gui / "context_edit.py").read_text(encoding="utf-8")
        card = context[context.index("def reference_card("):]
        self.assertIn("assembly_ui.front(dialog)", card)
        may_exit = context[context.index("def _escape_may_exit("):context.index("def _install_escape(")]
        self.assertIn("app.activeWindow() not in (None, FoamGui.getMainWindow())", may_exit)
        place = (gui / "panel_document.py").read_text(encoding="utf-8")
        self.assertEqual(place.count("_focus_place(dock)"), 3)  # the def and both returns
        self.assertIn('.get("position_x")', place[place.index("def _focus_place("):])

    def test_joint_card_is_not_modal(self):  # PLAN-021 A5-06: the view stays usable while it is open
        source = Path(self.ui.__file__).read_text(encoding="utf-8")
        seam = source[source.index("def _exec(dialog):"):source.index("def ", source.index("def _exec(dialog):") + 5)]
        self.assertNotIn(".exec()", seam)
        self.assertIn(".show()", seam)
        card = source[source.index("def joint_card("):source.index("def insert_options(")]
        self.assertIn("dialog.finished.connect(", card)   # the preview timer and overlay end with the card
        self.assertIn("WA_DeleteOnClose", card)

    def test_configurations_are_forms_not_modal_prompts(self):  # PLAN-021 A5-10
        status = types.ModuleType("Gui.statusbar")
        status.user_error = status.user_message = status.user_warning = lambda *_a: None
        with patch_modules({"Gui.statusbar": status}):
            config = importlib.import_module("Gui.commands_assembly_config")
        try:
            self.assertEqual(config.save_answer({"name": " Open ", "description": " lid off ", "placements": True,
                                                 "joints": False, "appearance": True}),
                             ("Open", "lid off", True, ["appearance"], False, {}))
            fields = config.save_fields(["Configuration 1"])
            self.assertEqual(fields[0].default, "Configuration 2")
            # PLAN-021 A5-17: CONFIG.SAVE's visible and metadata are on the form
            self.assertEqual([f.name for f in fields][-2:], ["visible", "metadata"])
            answer = config.save_answer({"name": "Lid", "visible": config.SELECTED_ONLY,
                                         "metadata": "revision = B; finish=anodised;"})
            self.assertEqual(answer[4:], (True, {"revision": "B", "finish": "anodised"}))
            with self.assertRaisesRegex(ValueError, "key=value"):
                config.parse_notes("revision B")
            import inspect
            store = inspect.getsource(config.AssemblyConfigSave.Activated)
            self.assertIn('{"visible": selected}', store)
            self.assertIn('{"metadata": metadata}', store)
            source = Path(config.__file__).read_text(encoding="utf-8")
            self.assertNotIn("dialog.exec", source)        # Save is an options form
            self.assertNotIn("QInputDialog", source)       # Apply / Delete pick from a list form
            # the seams the live checks answer: a patched _ask_* returns at once, the form calls back later
            self.assertIn("def _ask_save(assembly, names, saved)", source)
            self.assertIn("def _ask_choice(title, label, items, chosen)", source)
        finally:
            sys.modules.pop("Gui.commands_assembly_config", None)

    def test_mate_reference_is_one_form(self):  # PLAN-021 A5-09
        status = types.ModuleType("Gui.statusbar")
        status.user_error = status.user_message = status.user_warning = lambda *_a: None
        with patch_modules({"Gui.statusbar": status}):
            matereg = importlib.import_module("Gui.commands_assembly_matereg")
        try:
            self.assertEqual(matereg.split_ref("Shaft.Face3"), ("Shaft", "Face3"))
            # M7 D-B053-3: a pick through an assembly names the component that owns the element
            self.assertEqual(matereg.split_ref("Asm.Shaft.Edge2"), ("Shaft", "Edge2"))
            self.assertEqual(matereg.split_ref("Asm.Shaft.;#14:1;:G0;XTR;:Hf89:8,F.Face6"), ("Shaft", "Face6"))
            self.assertEqual(matereg.split_ref("Asm.Shaft."), ("Shaft", ""))
            self.assertEqual(matereg.split_ref(""), ("", ""))
            # M7 D-B053-4: List mate references reads the component behind a face or tree row, not the assembly
            self.assertEqual(matereg.picked_part("Assembly", ["BaseLink.Face6"]), "BaseLink")
            self.assertEqual(matereg.picked_part("Assembly", ["BaseLink."]), "BaseLink")
            self.assertEqual(matereg.picked_part("Base", []), "Base")
            self.assertEqual(matereg.picked_part("Base", ["Face6"]), "Base")
            params = matereg.form_params({"element": "Shaft.Face3", "name": " seat ", "role": "secondary",
                                          "mate_type": "Concentric"})
            self.assertEqual(params, {"part": "Shaft", "name": "seat", "element": "Face3", "role": "secondary",
                                      "mate_type": "Concentric"})
            with self.assertRaises(ValueError):
                matereg.form_params({"element": "", "name": "seat", "role": "primary", "mate_type": "Auto"})
            source = Path(matereg.__file__).read_text(encoding="utf-8")
            body = source[source.index("class MateReference("):source.index("class MateReferenceApply")]
            self.assertNotIn("QInputDialog", body)          # one form, not three prompts
            self.assertIn("show_options(", body)
            self.assertIn("reset=True", source)             # a loop tool: pick, name, Enter, pick again
            listing = source[source.index("class MateReferenceList"):]
            self.assertNotIn("getItem", listing)            # the list is a card with a Delete per row
        finally:
            sys.modules.pop("Gui.commands_assembly_matereg", None)

    def test_mate_reference_apply_form_sends_every_key(self):  # PLAN-024 BUG-2752
        status = types.ModuleType("Gui.statusbar")
        status.user_error = status.user_message = status.user_warning = lambda *_a: None
        with patch_modules({"Gui.statusbar": status}):
            matereg = importlib.import_module("Gui.commands_assembly_matereg")
        try:
            owners = {"LA": "AsmM", "LB": "AsmM", "LC": "AsmM", "LX": "AsmN"}
            of = owners.get
            # a tree row (Asm + "LB.") and a view pick inside the linked part both name the occurrence
            self.assertEqual(matereg.occurrence_name("AsmM.LB.", lambda n: n in owners), "LB")
            self.assertEqual(matereg.occurrence_name("AsmM.LB.Box.Face3", lambda n: n in owners), "LB")
            self.assertEqual(matereg.occurrence_name("LB"), "LB")
            self.assertEqual(matereg.apply_params({"targets": ("AsmM.LB.",)}, of),
                             {"assembly": "AsmM", "targets": ["LB"]})
            full = matereg.apply_params({"targets": ("AsmM.LB.", "LC"), "others": ("AsmM.LA.Face2",),
                                         "names": "shaft, seat;shaft", "all_matches": True}, of)
            self.assertEqual(full, {"assembly": "AsmM", "targets": ["LB", "LC"], "others": ["LA"],
                                    "names": ["shaft", "seat"], "all_matches": True})
            for bad, why in (({"targets": ()}, "pick"), ({"targets": ("AsmM",)}, "not a component"),
                             ({"targets": ("LB", "LX")}, "one assembly"),
                             ({"targets": ("LB",), "others": ("LX",)}, "not a component of AsmM"),
                             ({"targets": ("LB",), "others": ("LB",)}, "both"),
                             ({"targets": ("LB",), "names": "a.b"}, "no '.'")):
                with self.assertRaisesRegex(ValueError, why):
                    matereg.apply_params(bad, of)
            source = Path(matereg.__file__).read_text(encoding="utf-8")
            body = source[source.index("class MateReferenceApply("):source.index("class MateReferenceList")]
            self.assertIn("show_options(", body)  # a form with every key, not a one-shot on the first row
            for key in ("targets", "others", "names", "all_matches"):
                self.assertIn('OptionField("%s"' % key, body)
        finally:
            sys.modules.pop("Gui.commands_assembly_matereg", None)

    def test_mate_card_pick_slots_and_request(self):
        """PLAN-021 A5-01/A5-02: view picks fill the first empty shown slot; one request feeds preview and commit."""
        mates = importlib.import_module("Gui.commands_assembly_mates")
        try:
            self.assertEqual(mates.next_mate_slot(["", "", "", ""], 2), 0)
            self.assertEqual(mates.next_mate_slot(["A.Face1", "", "", ""], 2), 1)
            self.assertIsNone(mates.next_mate_slot(["A.Face1", "B.Face2", "", ""], 2))
            self.assertEqual(mates.next_mate_slot(["A.Face1", "B.Face2", "", ""], 3), 2)  # Symmetric: the plane
            self.assertEqual(mates.pick_reference("Asm", "BoltLink.Box.Face3."), "Asm.BoltLink.Box.Face3")
            self.assertEqual(mates.pick_reference("BoltLink", ""), "BoltLink")
            params, problem = mates.mate_request("Distance", ["A.Face1", "B.Face2", "", ""], distance=12.5)
            self.assertEqual(problem, "")
            self.assertEqual((params["mate_type"], params["reference1"], params["reference2"]),
                             ("Distance", "A.Face1", "B.Face2"))
            self.assertEqual((params["distance"].value, params["distance"].unit), (12.5, "mm"))
            self.assertNotIn("angle", params)
            _params, problem = mates.mate_request("Coincident", ["A.Face1", "", "", ""])
            self.assertIn("two references", problem)
            _params, problem = mates.mate_request("Symmetric", ["A.Face1", "B.Face2", "", ""])
            self.assertIn("symmetry plane", problem)
            params, _ = mates.mate_request("Angle", ["A.Face1", "B.Face2", "", ""], angle=30.0, flip=True, keep=True)
            self.assertEqual((params["angle"].value, params["flip"], params["keep_position"]), (30.0, True, True))
            # BUG-4757: a range goes without the one value; BUG-4756: an Angle range takes its hinge axes
            params, _ = mates.mate_request("Distance", ["A.Face1", "B.Face2", "", ""], distance=12.5,
                                           limits={"length_min": 5.0, "length_max": None})
            self.assertEqual((params["length_min"], "distance" in params, "length_max" in params), (5.0, False, False))
            _params, problem = mates.mate_request("Angle", ["A.Face1", "B.Face2", "", ""], limits={"angle_max": 40.0})
            self.assertIn("hinge axis", problem)
            params, _ = mates.mate_request("Angle", ["A.Face1", "B.Face2", "A.Face3", "B.Face3"],
                                           limits={"angle_max": 40.0})
            self.assertEqual((params["reference3"], params["reference4"], "angle" in params),
                             ("A.Face3", "B.Face3", False))
            params, _ = mates.mate_request("Angle", ["A.Face1", "B.Face2", "A.Face3", ""], angle=30.0,
                                           limits={"angle_min": None})
            self.assertNotIn("reference3", params)
            from foamcad.facade.preview import GEOMETRY_COMMANDS
            self.assertIn("CAD.ASSEMBLY.MATE.CREATE", GEOMETRY_COMMANDS)  # the card's live preview is admitted
        finally:
            sys.modules.pop("Gui.commands_assembly_mates", None)

    def test_review_card_helpers(self):
        review = importlib.import_module("Gui.commands_assembly_review")
        try:
            params = review.drag_params("Bolt", {"dx": 5.0, "angle": 30.0, "axis": "Y", "stop": True})
            self.assertEqual(params["axis"], [0, 1, 0])
            self.assertTrue(params["stop_at_collision"])
            self.assertEqual(params["translation"][0].value, 5.0)
            self.assertNotIn("rotation", review.drag_params("Bolt", {"dx": 1.0}))
            text = review.drag_summary({"position_mm": [1, 2, 3], "reached": 0.5, "would_move": ["B"],
                                        "collisions": [{"other": "Plate", "common_volume_mm3": 12.0}],
                                        "notes": []})
            self.assertIn("stopped at 50%", text)
            self.assertIn("COLLIDES with Plate", text)
            self.assertIn("no collision", review.drag_summary({"position_mm": [0, 0, 0], "collisions": []}))
            # PLAN-021 A5-05: an in-view drag is the focal-plane delta; the release commits that delta alone.
            self.assertEqual(review.drag_delta((1.0, 2.0, 3.0), (4.5, 2.0, 1.0)), (3.5, 0.0, -2.0))
            # round B live (assembly_drag_view): Esc's ShortcutOverride is accepted so the KeyPress drops the drag
            event = Path(review.__file__).read_text(encoding="utf-8")
            event = event[event.index("    def _event(self, watched, event):"):event.index("def drag_card(")]
            self.assertLess(event.index("QEvent.ShortcutOverride"), event.index("QEvent.KeyPress"))
            # BUG-2419 build 5 live: Esc goes to the focus widget, not the viewport: the key filter is app-wide
            source = Path(review.__file__).read_text(encoding="utf-8")
            start = source[source.index("    def start(self):"):source.index("    def stop(self):")]
            stop = source[source.index("    def stop(self):"):source.index("    def active(self):")]
            self.assertIn("event_dispatch.install(QtCore.QCoreApplication.instance(), self.esc_filter,", start)  # BUG-2662
            self.assertIn("event_dispatch.remove(QtCore.QCoreApplication.instance(), esc)", stop)
            self.assertFalse(review.drag_started((10, 10), (12, 11)))
            self.assertTrue(review.drag_started((10, 10), (16, 10)))
            merged = review.view_drag_values({"dx": 9.0, "angle": 30.0, "axis": "Y", "stop": True}, (1.0, 2.0, 3.0))
            self.assertEqual((merged["dx"], merged["dy"], merged["dz"], merged["angle"]), (1.0, 2.0, 3.0, 0.0))
            self.assertTrue(merged["stop"])
            self.assertNotIn("rotation", review.drag_params("Bolt", merged))
            cells = review.mass_rows_text({"label": "Bolt", "density_source": None, "volume_mm3": 2.0,
                                           "density_kg_m3": None, "mass_kg": None})
            self.assertEqual(cells[1:3], ("unweighted", ""))
            # PLAN-021 A5-17: the kg/m³ column is a per-part densities table
            rows = [{"occurrence": "L1", "label": "Bolt", "density_kg_m3": 7850.0},
                    {"occurrence": "L2", "label": "Nut", "density_kg_m3": None}]
            self.assertEqual(review.mass_overrides(rows, ["7850", ""], {}), {})
            self.assertEqual(review.mass_overrides(rows, ["2700", "1,2e3"], {}), {"L1": 2700.0, "L2": 1200.0})
            self.assertEqual(review.mass_overrides(rows, ["7850", ""], {"L1": 7850.0, "L2": 900.0}),
                             {"L1": 7850.0, "L2": 900.0})  # unchanged cells keep their override
            self.assertEqual(review.mass_overrides(rows, ["", ""], {"L1": 7850.0}), {})  # cleared: dropped
            self.assertEqual(review.mass_overrides(rows, ["2,700", ""], {}), {"L1": 2700.0})  # was 2.7 kg/m³
            with self.assertRaises(ValueError):
                review.mass_overrides(rows, ["1,2,3", ""], {})
            with self.assertRaisesRegex(ValueError, "Nut"):
                review.mass_overrides(rows, ["7850", "-3"], {})
            import inspect
            source = inspect.getsource(review.mass_card)
            self.assertIn('params["densities"]', source)
            self.assertNotIn("NoEditTriggers", source)
            self.assertIn("FoamCADMassOverlapNote", source)  # M7 D-B054-11: overlaps count in each part
        finally:
            sys.modules.pop("Gui.commands_assembly_review", None)
            sys.modules.pop("Gui.commands_assembly_mates", None)


if __name__ == "__main__":
    unittest.main()
