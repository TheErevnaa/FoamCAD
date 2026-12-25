# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-035 follow-up defects BUG-4724..4727 and BUG-4729 (plain CPython, FoamCAD faked).

BUG-4724: the tool guides show each tool's ribbon icon. BUG-4725: Isolate (selection) keeps the ribbon's key.
BUG-4726: Register Several has its own icon, not Paste's. BUG-4727: every operation `one_step` batches is admitted by
CAD.BATCH. BUG-4729: Del on assembly occurrences runs CAD.ASSEMBLY.DELETE.OCCURRENCE (several: one batch)."""

from __future__ import annotations

import ast
import sys
import types
import unittest
from unittest.mock import patch
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(MODULE / "Test"))

from Gui import icon_map, ribbon_spec  # noqa: E402
from foamcad.facade import EntityRef, params  # noqa: E402
from foamcad.facade import batch  # noqa: E402

import test_batch  # noqa: E402
import test_display_commands as tdc  # noqa: E402

display = tdc.display


def _ribbon_keys():
    keys = {}
    for _tab, _group, button in ribbon_spec.iter_buttons():
        keys.setdefault(button.action, set()).add(button.icon)
    return keys


def _class_attr(relative, class_name, attr):
    tree = ast.parse((MODULE / relative).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for stmt in node.body:
                if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                        and getattr(stmt.targets[0], "id", "") == attr):
                    return stmt.value.value
    raise AssertionError(f"{class_name}.{attr} not found in {relative}")


class IconTests(unittest.TestCase):
    def test_every_tool_guide_shows_its_ribbon_icon(self):  # BUG-4724
        guides = None
        for node in ast.parse((MODULE / "Gui" / "toolguides.py").read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "GUIDES":
                guides = ast.literal_eval(node.value)
        keys = _ribbon_keys()
        wrong = {(tool, label): (icon, sorted(keys[action]))
                 for tool, rows in guides.items() for label, action, icon, _status in rows
                 if action in keys and icon_map.ICON_MAP[icon] not in {icon_map.ICON_MAP[k] for k in keys[action]}}
        self.assertEqual(wrong, {})
        move = {label: icon for label, _action, icon, _status in guides["Move"]}
        self.assertEqual((move["Body"], move["Component"]), ("movebody", "movecomp"))

    def test_isolate_selection_command_uses_its_ribbon_key(self):  # BUG-4725
        self.assertEqual(_class_attr("Gui/commands_ux.py", "IsolateSelection", "icon_key"), "isolatesel")
        self.assertEqual(_ribbon_keys()["FoamCAD_IsolateSelection"], {"isolatesel"})
        self.assertNotEqual(icon_map.ICON_MAP["isolatesel"], icon_map.ICON_MAP["isolate"])

    def test_register_several_has_its_own_icon(self):  # BUG-4726
        self.assertEqual(_class_attr("Gui/commands_param.py", "RegisterBatch", "icon_key"), "registerbatch")
        self.assertEqual(_ribbon_keys()["FoamCAD_ParamRegisterBatch"], {"registerbatch"})
        picture = icon_map.ICON_MAP["registerbatch"]
        self.assertIn("foamcad-icons/FoamCAD_ParamRegisterBatch.svg", picture)
        users = {b.action for _t, _g, b in ribbon_spec.iter_buttons() if icon_map.ICON_MAP[b.icon] == picture}
        self.assertEqual(users, {"FoamCAD_ParamRegisterBatch"})


def _one_step_operations():
    """The operation ids of the commands_assembly classes whose Activated calls one_step(self.operation_id, ...)."""
    tree = ast.parse((MODULE / "Gui" / "commands_assembly.py").read_text(encoding="utf-8"))
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        calls = any(isinstance(n, ast.Call) and getattr(n.func, "id", "") == "one_step" for n in ast.walk(node))
        if calls:
            found.add(_class_attr("Gui/commands_assembly.py", node.name, "operation_id"))
    return found


class OneStepBatchTests(test_batch._BatchFixture):  # BUG-4727
    def setUp(self):
        super().setUp()
        self.removed = []

        def remove(ctx):
            target = ctx.command.params.get("target") or ctx.command.params.get("joint")
            if target == "refuse":
                raise RuntimeError("has native joints")
            self.removed.append((ctx.command.command_id, target))
            ctx.deleted.append(EntityRef("object", target))

        for op in batch.BATCH_ASSEMBLY_REMOVE:
            self.facade.register(op, remove)
            params.DECLARED.pop(op, None)

    def test_every_operation_one_step_batches_is_admitted(self):
        ops = _one_step_operations()
        self.assertEqual(ops, {"CAD.ASSEMBLY.JOINT.REMOVE", "CAD.ASSEMBLY.DELETE.OCCURRENCE"})
        self.assertLessEqual(ops, batch.BATCH_ASSEMBLY_REMOVE)
        self.assertFalse(batch.BATCH_ASSEMBLY_REMOVE & batch.admitted(), "kept out of Insert Feature Here")

    def steps(self, op, key, names):
        return [{"id": "s%d" % n, "operation": op, "params": {"assembly": "Assembly", key: name}}
                for n, name in enumerate(names, 1)]

    def test_two_deletes_and_two_joint_removals_are_one_revision_each(self):
        for op, key in (("CAD.ASSEMBLY.DELETE.OCCURRENCE", "target"), ("CAD.ASSEMBLY.JOINT.REMOVE", "joint")):
            head, before = self.graph.head, len(self.journal)
            result = self.run_batch(self.steps(op, key, ["A", "B"]))
            self.assertTrue(result.succeeded, result.message)
            self.assertEqual(len(self.journal), before + 1)
            self.assertEqual(self.graph.get(self.graph.head).parent, head)
        self.assertEqual([t for _op, t in self.removed], ["A", "B", "A", "B"])

    def test_a_refused_delete_rolls_back_the_batch(self):
        head = self.graph.head
        result = self.run_batch(self.steps("CAD.ASSEMBLY.DELETE.OCCURRENCE", "target", ["A", "refuse"]))
        self.assertFalse(result.succeeded)
        self.assertEqual(self.graph.head, head)


class _Asm(tdc._Obj):
    def __init__(self, name, *members):
        super().__init__(name, "Assembly::AssemblyObject", group=True)
        self.Group = list(members)
        for member in members:
            member.InList = [self]

    def isDerivedFrom(self, type_id):  # noqa: N802 - FoamCAD API
        return type_id == "Assembly::AssemblyObject"


def _joints(asm, *rows):
    """Native joints of *asm* (in its JointGroup): (name, references, grounded occurrence or None) rows."""
    made = []
    for name, refs, ground in rows:
        joint = types.SimpleNamespace(Name=name, Label=name, TypeId="App::FeaturePython", ObjectToGround=ground)
        for number, ref in enumerate(refs, 1):
            setattr(joint, "Reference%d" % number, (ref, ["Face1"]))
        for occurrence in refs + ((ground,) if ground is not None else ()):
            occurrence.InList = list(getattr(occurrence, "InList", [])) + [joint]
        made.append(joint)
    asm.Group.append(types.SimpleNamespace(Name="Joints", TypeId="Assembly::JointGroup", Group=made))
    return made


def _doc(*objects):
    doc = tdc._Doc(*objects)
    for obj in objects:
        obj.Document = doc
    return doc


def _active(asm, editing=True):
    """A Gui document whose view has *asm* as its active assembly, in edit or not; something is in edit."""
    if asm is not None:
        asm.ViewObject = types.SimpleNamespace(isInEditMode=lambda: editing)
    return types.SimpleNamespace(getInEdit=lambda: object(),
                                 ActiveView=types.SimpleNamespace(getActiveObject=lambda kind: asm))


class DeleteOccurrenceTests(unittest.TestCase):  # BUG-4729
    def test_one_occurrence_goes_to_the_facade_op(self):
        link = tdc._Obj("Box_link", "App::Link")
        asm = _Asm("Assembly", link)
        with tdc._Env(link, doc=tdc._Doc(asm, link)) as env:
            display.Delete().Activated()
        self.assertEqual(env.invoked, [("CAD.ASSEMBLY.DELETE.OCCURRENCE",
                                        {"assembly": "Assembly", "target": "Box_link"})])
        self.assertEqual(env.ran, [], "Std_Delete is not used")

    def test_several_occurrences_are_one_batch_then_the_rest_as_before(self):
        a, b = tdc._Obj("A_link", "App::Link"), tdc._Obj("B_link", "Assembly::AssemblyLink")
        asm = _Asm("Assembly", a, b)
        box, loose = tdc._Obj("Box"), tdc._Obj("Loose_link", "App::Link")  # a link in no assembly stays native
        with tdc._Env(a, b, box, loose, doc=tdc._Doc(asm, a, b, box, loose)) as env:
            display.Delete().Activated()
        self.assertEqual(env.invoked[0], ("CAD.BATCH", {"steps": [
            {"id": "s1", "operation": "CAD.ASSEMBLY.DELETE.OCCURRENCE",
             "params": {"assembly": "Assembly", "target": "A_link"}},
            {"id": "s2", "operation": "CAD.ASSEMBLY.DELETE.OCCURRENCE",
             "params": {"assembly": "Assembly", "target": "B_link"}}]}))
        self.assertEqual(env.invoked[1:], [("CAD.DELETE", {"objects": ["Box"]})])
        self.assertEqual(env.ran, [("Std_Delete", ["Loose_link"])])
        for operation in {s["operation"] for s in env.invoked[0][1]["steps"]}:
            self.assertIn(operation, batch.BATCH_ASSEMBLY_REMOVE, "CAD.BATCH admits it (BUG-4727)")

    def test_a_refused_occurrence_delete_stops_there(self):
        link = tdc._Obj("Box_link", "App::Link")
        asm, box = _Asm("Assembly", link), tdc._Obj("Box")
        with tdc._Env(link, box, doc=tdc._Doc(asm, link, box)) as env:
            env.result = types.SimpleNamespace(succeeded=False)
            display.Delete().Activated()
        self.assertEqual([op for op, _p in env.invoked], ["CAD.ASSEMBLY.DELETE.OCCURRENCE"])
        self.assertEqual(env.ran, [])

    def test_in_an_active_assembly_occurrences_still_go_to_the_facade_op(self):
        link, box = tdc._Obj("Box_link", "App::Link"), tdc._Obj("Box")
        asm = _Asm("Assembly", link)
        with tdc._Env(link, box, doc=tdc._Doc(asm, link, box)) as env:
            env.gui.ActiveDocument = _active(asm)
            display.Delete().Activated()
        self.assertEqual(env.invoked, [("CAD.ASSEMBLY.DELETE.OCCURRENCE",
                                        {"assembly": "Assembly", "target": "Box_link"})])
        self.assertEqual(env.ran, [("Std_Delete", ["Box"])], "the rest stays native while the assembly is in edit")

    def test_in_another_edit_del_stays_native(self):
        link = tdc._Obj("Box_link", "App::Link")
        asm = _Asm("Assembly", link)
        with tdc._Env(link, doc=tdc._Doc(asm, link)) as env:
            env.gui.ActiveDocument = _active(None)
            display.Delete().Activated()
        self.assertEqual(env.invoked, [])
        self.assertEqual(env.ran, [("Std_Delete", ["Box_link"])])

    def test_the_del_key_passes_an_active_assembly_only(self):
        from Gui import toolmode
        self.assertTrue(toolmode.assembly_in_edit(_active(_Asm("Assembly"))))
        self.assertFalse(toolmode.assembly_in_edit(_active(_Asm("Assembly"), editing=False)), "active, not in edit")
        self.assertFalse(toolmode.assembly_in_edit(_active(None)), "a sketch in edit, no active assembly")
        self.assertFalse(toolmode.assembly_in_edit(types.SimpleNamespace(ActiveView=object())), "a drawing page")

    def test_non_occurrence_deletes_are_unchanged(self):
        steps, rest, refusal = display.occurrence_delete_steps([tdc._Obj("Box"), tdc._Obj("L", "App::Link")])
        self.assertEqual((steps, refusal), ([], ""))
        self.assertEqual([o.Name for o in rest], ["Box", "L"])

    def test_a_mated_occurrence_is_one_delete_that_takes_its_mates(self):  # BUG-5008
        a, b = tdc._Obj("A_link", "App::Link"), tdc._Obj("B_link", "App::Link")
        asm = _Asm("Assembly", a, b)
        mate = _joints(asm, ("Mate", (a, b), None))[0]
        with tdc._Env(b, doc=_doc(asm, a, b, mate)) as env:
            display.Delete().Activated()
        self.assertEqual(env.invoked, [("CAD.ASSEMBLY.DELETE.OCCURRENCE",
                                        {"assembly": "Assembly", "target": "B_link"})])
        self.assertEqual(env.ran, [], "no Std_Delete, no question")

    def test_grounded_and_mated_occurrences_are_one_batch_of_deletes(self):  # BUG-5008
        a, b = tdc._Obj("A_link", "App::Link"), tdc._Obj("B_link", "App::Link")
        asm = _Asm("Assembly", a, b)
        joints = _joints(asm, ("Ground", (), a), ("Mate", (a, b), None))
        with tdc._Env(a, b, doc=_doc(asm, a, b, *joints)) as env:
            display.Delete().Activated()
        steps = env.invoked[0][1]["steps"]
        self.assertEqual([(s["operation"], s["params"]) for s in steps], [
            ("CAD.ASSEMBLY.DELETE.OCCURRENCE", {"assembly": "Assembly", "target": "A_link"}),
            ("CAD.ASSEMBLY.DELETE.OCCURRENCE", {"assembly": "Assembly", "target": "B_link"})])
        self.assertLessEqual({s["operation"] for s in steps}, batch.BATCH_ASSEMBLY_REMOVE, "CAD.BATCH admits them")

    def test_something_else_built_on_it_refuses_and_deletes_nothing(self):
        a, box = tdc._Obj("A_link", "App::Link"), tdc._Obj("Box")
        asm = _Asm("Assembly", a)
        mate = _joints(asm, ("Mate", (a,), None))[0]
        sketch = tdc._Obj("Sketch")
        sketch.Label = "Sketch on A"
        a.InList.append(sketch)
        warned = []
        with tdc._Env(a, box, doc=_doc(asm, a, box, mate, sketch)) as env, \
                patch.object(display, "user_warning", warned.append):
            display.Delete().Activated()
        self.assertEqual((env.invoked, env.ran), ([], []), "nothing deleted, not even Box")
        self.assertEqual(len(warned), 1)
        self.assertIn("A_link was not deleted; Sketch on A is built on it", warned[0])

    def test_a_joint_of_another_assembly_refuses(self):
        a = tdc._Obj("A_link", "App::Link")
        asm, other = _Asm("Assembly", a), _Asm("Other")
        a.InList = [asm]
        _joints(other, ("Foreign", (a,), None))
        steps, rest, refusal = display.occurrence_delete_steps([a])
        self.assertEqual(steps, [])
        self.assertIn("Foreign is built on it", refusal)


setUpModule, tearDownModule = tdc.setUpModule, tdc.tearDownModule


class HeldButtonTests(unittest.TestCase):
    """P35FIX: a card's status line grows only once no button of the card is held down (the Mate card's Done moved
    from under the pointer when the inferred text arrived between the press and the release)."""

    def test_the_status_line_waits_for_the_release(self):
        import test_p34_e1a_assembly_note as e1a  # noqa: PLC0415

        mates = e1a._gui_module("commands_assembly_mates")
        later, button = [], types.SimpleNamespace(down=True)
        button.isDown = lambda: button.down

        class Label:
            minimum, shown = 0, ""

            def setText(self, text):  # noqa: N802 - Qt API
                self.shown = text

            def text(self):
                return self.shown

            def isVisible(self):  # noqa: N802 - Qt API
                return True

            def width(self):
                return 300

            def heightForWidth(self, _width):  # noqa: N802 - Qt API
                return 40

            def minimumHeight(self):  # noqa: N802 - Qt API
                return self.minimum

            def setMinimumHeight(self, height):  # noqa: N802 - Qt API
                self.minimum = height

            def window(self):
                return types.SimpleNamespace(findChildren=lambda kind: [button] if kind is object else [])

        qt = (types.SimpleNamespace(QTimer=types.SimpleNamespace(singleShot=lambda _ms, fn: later.append(fn))),
              types.SimpleNamespace(QAbstractButton=object, QComboBox=list))
        with patch.object(mates.assembly_ui, "qt", lambda: qt):
            label = Label()
            mates._keep_whole(label)
            label.setText("Inferred: Coincident. A reason long enough to wrap.")
            self.assertEqual((label.minimum, len(later)), (0, 1), "held: the height waits")
            self.assertEqual(label.shown, "", "r116: held: the text waits too (its size hint moved Done a pixel)")
            label.setText("Inferred: Coincident.")
            self.assertEqual((label.shown, len(later)), ("", 1), "held: one wait, for the newest text")
            button.down = False
            later.pop()()
            self.assertEqual((label.minimum, later), (40, []), "released: the line is as tall as its text")
            self.assertEqual(label.shown, "Inferred: Coincident.", "released: the newest text is shown")

    def test_r116_the_inference_waits_for_the_release(self):
        # the inference landing while Done is held switches the type and shows or hides its rows: it waits
        import test_p34_e1a_assembly_note as e1a  # noqa: PLC0415

        mates = e1a._gui_module("commands_assembly_mates")
        later, ran, button = [], [], types.SimpleNamespace(down=True)
        button.isDown = lambda: button.down
        types_open = [False]  # BUG-4959: the type list of the card
        combo = types.SimpleNamespace(view=lambda: types.SimpleNamespace(isVisible=lambda: types_open[0]))
        hint = types.SimpleNamespace(window=lambda: types.SimpleNamespace(
            findChildren=lambda kind: [button] if kind is object else [combo]))
        qt = (types.SimpleNamespace(QTimer=types.SimpleNamespace(singleShot=lambda _ms, fn: later.append(fn))),
              types.SimpleNamespace(QAbstractButton=object, QComboBox=list))
        with patch.object(mates.assembly_ui, "qt", lambda: qt):
            mates._after_release(hint, lambda: ran.append(1))
            self.assertEqual((ran, len(later)), ([], 1), "held: the inferred type waits")
            later.pop()()
            self.assertEqual((ran, len(later)), ([], 1), "still held: it waits again")
            button.down, types_open[0] = False, True
            later.pop()()
            self.assertEqual((ran, len(later)), ([], 1), "BUG-4959: the type list is open: it waits")
            types_open[0] = False
            later.pop()()
            self.assertEqual((ran, later), ([1], []), "released: shown")

            def closed():
                raise RuntimeError("Internal C++ object already deleted.")
            mates._after_release(types.SimpleNamespace(window=closed), lambda: ran.append(2))
            self.assertEqual(ran, [1], "a card closed meanwhile is left alone")

if __name__ == "__main__":
    unittest.main()
