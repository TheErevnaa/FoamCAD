# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AB (plain CPython): BUG-4081 missing part named by the solve; BUG-4080 joint guard on undo;
BUG-3693 missing part named by its component and its relation painted red; BUG-3918 a joint on a hole
follows the hole after a pull of its part, or is lost; BUG-4094 / BUG-3920 Move Face, Target Component
moves the component the face was picked on.

The native behaviour is covered by test_p27ab_assembly_native.py (FoamCADCmd).
"""

from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

_TEST = Path(__file__).resolve().parent
for _path in (str(_TEST), str(_TEST.parent)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from _module_stubs import patch_modules  # noqa: E402
from test_assembly_operations import Doc, Obj, context  # noqa: E402
from foamcad.cad import assembly_operations as ops  # noqa: E402

_JOINT_OBJECT = _TEST.parents[1] / "Assembly" / "JointObject.py"


class MissingPart(unittest.TestCase):
    """BUG-4081: a component with no part refuses the solve by name; the solver is not run."""

    def setUp(self):
        self.doc = Doc()
        app = types.ModuleType("FoamApp")
        app.listDocuments = lambda: {self.doc.Name: self.doc}
        app.getActiveTransaction = lambda: None  # read by the merge observer, when an earlier test started it
        modules = patch_modules({"FoamApp": app})
        modules.start()
        self.addCleanup(modules.stop)

    def _solve_with_missing(self, path):
        ops.create_assembly(context(self.doc, "CAD.ASSEMBLY.CREATE", name="Assembly"))
        assembly = self.doc.getObject("Assembly")
        assembly.Document = self.doc
        link = Obj("Hinge", "App::Link")
        link.Document, link.PropertiesList = self.doc, []
        assembly.OutListRecursive = [link]
        calls = []
        assembly.solve = lambda enable_redo=False: calls.append(1) or 0
        with patch.object(ops.linked_edit, "stored_file", lambda _link, _prop="LinkedObject": path):
            with self.assertRaises(Exception) as raised:
                ops.solve_assembly(context(self.doc, "CAD.ASSEMBLY.SOLVE", assembly="Assembly"))
        self.assertEqual(calls, [])
        return str(raised.exception)

    def test_a_missing_file_is_named(self):
        message = self._solve_with_missing(r"C:\w\M9_hinge_final.foamcad")
        self.assertIn(r"Hinge: the file of its part is missing: C:\w\M9_hinge_final.foamcad", message)
        self.assertIn("Replace component", message)
        self.assertIn("Nothing was solved", message)

    def test_a_part_gone_from_its_file_is_named(self):
        with tempfile.NamedTemporaryFile(suffix=".foamcad", delete=False) as handle:
            path = handle.name
        self.addCleanup(os.unlink, path)
        self.assertIn(f"Hinge: its part is no longer in {path}", self._solve_with_missing(path))

    def test_a_link_with_no_stored_target_says_the_part_is_gone(self):
        self.assertIn("Hinge: its part is gone", self._solve_with_missing(""))


class JointUndoGuard(unittest.TestCase):
    """BUG-4080: the joint's onChanged returns while the document puts an undo or redo back."""

    def test_on_changed_returns_while_transacting_before_any_solve(self):
        text = _JOINT_OBJECT.read_text(encoding="utf-8")
        body = text[text.index("    def onChanged(self, joint, prop):"):]
        body = body[:body.index("\n    def execute(self, joint):")]
        guard = body.index('if getattr(joint.Document, "Transacting", False):\n            return')
        self.assertLess(guard, body.index('if prop == "JointType":'))
        self.assertLess(guard, body.index("solveIfAllowed("))
        self.assertLess(guard, body.index("joint.recompute()"))


def _gui_modules():
    """Gui.open_session and Gui.assembly_tree under stand-in FoamApp/FoamGui."""
    import importlib  # noqa: PLC0415
    stubs = patch_modules({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
    stubs.start()
    try:
        return importlib.import_module("Gui.open_session"), importlib.import_module("Gui.assembly_tree"), stubs
    except BaseException:
        stubs.stop()
        raise


_REPORT = {"classification": "under_constrained", "total_dof": 2, "dof_exact": True, "redundant_joints": [],
           "missing_parts": ["Shaft"], "missing_part_joints": ["R3_shaft_concentric_bore"],
           "joints": [{"name": "R3_shaft_concentric_bore", "label": "R3_shaft_concentric_bore004"}],
           "message": "Under-constrained: 2 DOF; part file missing: Shaft "
                      "(relations skipped: R3_shaft_concentric_bore004)"}


class MissingPartShown(unittest.TestCase):
    """BUG-3693 (replay R808): the open warning named the part's object 'Body', not the component 'Shaft', and
    the relation of the missing part was not painted red because the assembly was only under-constrained."""

    def setUp(self):
        self.session, self.tree, stubs = _gui_modules()
        self.addCleanup(stubs.stop)

    def test_the_warning_names_the_component_not_the_object_in_the_part_file(self):
        row = {"owner": "Shaft", "property": "LinkedObject", "name": "Body", "file": "M7.foamcad",
               "expected_path": r"C:\w\M7.foamcad", "reason": "file_missing"}
        doc = types.SimpleNamespace(getObject=lambda name: types.SimpleNamespace(Label="Shaft") if name == "Shaft"
                                    else None)
        self.assertIn(r"Shaft (Body) -> C:\w\M7.foamcad (file not found)",
                      self.session.missing_reference_text([row], doc))
        self.assertIn("Shaft (Body) -> ", self.session.missing_reference_text([row]))

    def test_a_missing_file_is_named_once_after_all_that_link_to_it(self):
        rows = [{"owner": owner, "name": "P", "expected_path": path, "reason": "file_missing"}
                for owner, path in [("Own", "C:/a/part.foamcad"), ("Other", "C:/b/part.foamcad"), ("Sheet", "C:/a/part.foamcad")]]
        text = self.session.missing_reference_text(rows)
        self.assertEqual(1, text.count("C:/a/part.foamcad"))
        self.assertIn("Own (P), Sheet (P) -> C:/a/part.foamcad", text)
        self.assertIn("Other (P) -> C:/b/part.foamcad", text)

    def test_the_relation_of_a_missing_part_is_an_offender_by_name_and_label(self):
        _text, _tip, offenders = self.tree.dof_summary(_REPORT)
        self.assertIn("R3_shaft_concentric_bore", offenders)
        self.assertIn("R3_shaft_concentric_bore004", offenders)

    def test_an_under_constrained_assembly_with_a_missing_part_paints_the_relation(self):
        label = types.SimpleNamespace(setText=lambda _t: None, setToolTip=lambda _t: None,
                                      setProperty=lambda *_a: None)
        marked, cleared = [], []
        from foamcad.cad import assembly_diagnostics  # noqa: PLC0415
        assembly = types.SimpleNamespace(Document=types.SimpleNamespace(Name="A1"), Name="Asm", Label="A1_Assembly")
        with patch.object(self.tree, "_PANELS", [(object(), label)]), \
                patch.object(self.tree, "mark_offenders", lambda names, tip="": marked.append(list(names))), \
                patch.object(self.tree, "clear_offenders", lambda: cleared.append(1)), \
                patch.object(assembly_diagnostics, "analyze_assembly", lambda _asm, detail=False: dict(_REPORT)):
            self.tree.refresh_dof(assembly, force=True)
        self.assertEqual(cleared, [])
        self.assertEqual(len(marked), 1)
        self.assertIn("R3_shaft_concentric_bore004", marked[0])


def _cylinder_signature(z_max=8.0, area=175.93):
    return {"kind": "Face", "surface": "Cylinder", "center": [60.0, -15.0, z_max / 2], "normal": [1.0, 0.0, 0.0],
            "bounds": [56.5, -18.5, 0.0, 63.5, -11.5, z_max], "area": area}


def _cylinder(origin=(60.0, -15.0, 0.0)):
    return {"kind": "cylinder", "origin": list(origin), "dir": [0.0, 0.0, 1.0], "radius": 3.5, "concave": True}


class StaleConnector(unittest.TestCase):
    """BUG-3918: an old file's connector whose face number now names another face (the R3.5 hole's Face18 became a
    15 mm2 plane after a pull of M6) is found by its saved geometry, or is lost; never kept on that other face."""

    def setUp(self):
        from foamcad.cad import assembly_joint_repair as repair  # noqa: PLC0415
        from foamcad.cad import joint_data  # noqa: PLC0415

        self.jd, self.repair = joint_data, repair
        self.part = types.SimpleNamespace(Name="M6_Body", Label="M6")
        self.now = {"Face18": {"kind": "Face", "surface": "Plane", "center": [48.0, -11.5, 10.5],
                               "normal": [1.0, 0.0, 0.0], "bounds": [48.0, -13, 9, 48.0, -10, 12], "area": 15.0}}
        self.candidates = {"Face18": {"kind": "plane", "origin": [48.0, -11.5, 10.5], "dir": [1.0, 0.0, 0.0],
                                      "radius": None, "concave": False}}
        self.saved = _cylinder_signature()
        shape = types.SimpleNamespace(Faces=[None] * 40)
        for target, name, value in (
                (joint_data, "_element", lambda ref: (self.part, "Face18")),
                (joint_data, "_describe", lambda obj, name: dict(self.candidates[name], name=name)),
                (joint_data, "_descriptor", lambda joint, number: dict(self.candidates["Face18"], name="Face18")),
                (joint_data, "_candidates", lambda obj, element: self.candidates),
                (repair, "saved_identity", lambda joint, number: {"signature": self.saved}),
                (repair, "_local_shape", lambda obj: shape),
                (repair, "element_signature", lambda obj, name, local_shape=None: self.now.get(
                    name, {"kind": "Face", "surface": "Plane", "center": [0, 0, 0], "normal": [0, 0, 1],
                           "bounds": [0] * 6, "area": 1.0}))):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_rounding_of_a_reopen_is_the_same_element(self):
        moved = dict(self.saved, center=[60.00001, -15.0, 4.0], area=175.9300001)
        self.assertTrue(self.jd.same_signature(self.saved, moved))
        self.assertFalse(self.jd.same_signature(self.saved, _cylinder_signature(z_max=13.0, area=285.88)))
        self.assertFalse(self.jd.same_signature(self.saved, self.now["Face18"]))

    def test_the_lengthened_hole_is_found_on_its_axis(self):
        self.candidates["Face37"] = _cylinder()
        self.candidates["Face12"] = _cylinder(origin=(20.0, -15.0, 0.0))
        self.assertEqual(self.jd.on_axis_of(self.saved, self.candidates), ["Face37"])
        self.assertEqual(self.jd._from_signature(object(), 2)["name"], "Face37")

    def test_a_face_found_nowhere_is_lost_not_the_face_with_its_number(self):
        found = self.jd._from_signature(object(), 2)
        self.assertEqual(found["kind"], "lost")
        self.assertEqual(self.jd.follow(found, "Face18", self.candidates), {"status": "lost", "element": None})

    def test_an_unchanged_face_keeps_its_descriptor(self):
        self.now["Face18"] = dict(self.saved)
        self.assertEqual(self.jd._from_signature(object(), 2)["name"], "Face18")

    def test_a_rebuilt_frame_is_not_kept(self):
        calls = []

        class Proxy:
            def findPlacement(self, joint, ref, index):
                calls.append((ref, index))
                return "frame on the hole"

        joint = types.SimpleNamespace(Proxy=Proxy(), Reference2=None, Placement2="frame on the plane",
                                      Offset2="offset")
        self.jd.rebind(joint, 2, ["M6", ["Face37", "Face37"]], keep=False)
        self.assertEqual((joint.Reference2, joint.Placement2, joint.Offset2),
                         (["M6", ["Face37", "Face37"]], "frame on the hole", "offset"))
        self.assertEqual(calls, [(["M6", ["Face37", "Face37"]], 1)])
        source = (_TEST.parent / "foamcad" / "cad" / "joint_data.py").read_text(encoding="utf-8")
        self.assertIn('rebind(joint, number, ref, keep="?" in element)', source)


class MoveFaceComponent(unittest.TestCase):
    """BUG-4094 / BUG-3920: Move Face, Target Component on a face of a linked part sent the part's own tip
    ('PolarPattern001', an object of the part's file) and Done refused it; nothing was copied."""

    def setUp(self):
        # the function alone, run from its source: importing the Gui modules here would leave copies of them behind
        import ast  # noqa: PLC0415

        source = (_TEST.parent / "Gui" / "commands_direct.py").read_text(encoding="utf-8")
        nodes = [n for n in ast.parse(source).body
                 if isinstance(n, ast.FunctionDef) and n.name in ("move_base", "picked_base")]
        space = {"tr": lambda text: text}
        exec(compile(ast.Module(nodes, []), "commands_direct.py", "exec"), space)  # noqa: S102
        self.cd = types.SimpleNamespace(move_base=space["move_base"], picked_base=space["picked_base"])

    def test_component_names_the_picked_component(self):
        tip, link = types.SimpleNamespace(Name="PolarPattern001"), types.SimpleNamespace(Name="Housing")
        self.assertEqual(self.cd.move_base("Component", tip, link), "Housing")
        self.assertEqual(self.cd.move_base("Body", tip, link), "PolarPattern001")
        with self.assertRaisesRegex(ValueError, "not on an assembly component"):
            self.cd.move_base("Component", tip, None)

    def test_the_tool_keeps_the_component_from_its_pick_and_its_position_follows_it(self):
        source = (_TEST.parent / "Gui" / "commands.py").read_text(encoding="utf-8")
        block = source[source.index("class MoveFace"):]
        block = block[:block.index(chr(10) + "class ", 10)]
        self.assertIn('picked_component(FoamGui.Selection.getSelectionEx("", 0))', block)
        self.assertIn("move_base(target, obj, component)", block)
        self.assertIn("bind_frame(dock, moved)", block)
        self.assertLess(block.index("picked_component("), block.index("def params"))

    def test_face_target_on_a_part_in_another_file_names_the_component(self):
        """BUG-4118 (P13c R847): Target Face on the hinge pin sent 'Hole', the part file's feature; by Done the
        selection that maps it back is gone, so Done said "No object named 'Hole'"."""
        part_doc, assembly_doc = object(), object()
        hole = types.SimpleNamespace(Name="Hole", Document=part_doc)
        link = types.SimpleNamespace(Name="Hinge", Document=assembly_doc)
        self.assertEqual(self.cd.picked_base(hole, link), "Hinge")
        self.assertEqual(self.cd.move_base("Body", hole, link), "Hinge")
        local = types.SimpleNamespace(Name="Pad", Document=assembly_doc)  # a part in this document is edited
        self.assertEqual(self.cd.picked_base(local, link), "Pad")
        self.assertEqual(self.cd.picked_base(hole, None), "Hole")
        source = (_TEST.parent / "Gui" / "commands.py").read_text(encoding="utf-8")
        block = source[source.index("class MoveFace"):]
        block = block[:block.index(chr(10) + "class ", 10)]
        self.assertIn("base = picked_base(obj, component)", block)
        self.assertNotIn('"base": obj.Name', block)


if __name__ == "__main__":
    unittest.main()
