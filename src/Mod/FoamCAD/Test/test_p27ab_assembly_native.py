# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AB: assembly rows of replay P5 (native FoamCAD, run under FoamCADCmd).

* BUG-4080 (R516): one Undo of an assembly solve puts back every placement the solve moved. The undo restored a
  joint offset, and the joint's onChanged solved the half-restored assembly, so the part moved again.
* BUG-4081 (R516): a solve with a component whose part file is missing names the file instead of an internal error.
* R509: an assembly whose part lives in the same document, with 2 instances: a Pull on a face of one instance changes
  the part, every instance shows it, status 'Edited part <name> (2 instances)'.
* BUG-3918 (R846): a joint on a hole of a part in another file, saved before joints kept their geometry, still named
  the hole's face number after a pull of the part renumbered it (a 15 mm2 plane); the solve failed (-1). On a copy of
  the plan-026 A1 fixtures (skipped when they are absent).
"""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _layout import plan_dir  # noqa: E402
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
if FoamApp is not None:
    from a7_env import Env, mm  # noqa: E402
    from foamcad.cad import register_all  # noqa: E402
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.facade import Facade  # noqa: E402
    from foamcad.revision import OperationJournal  # noqa: E402
    from foamcad.semantic import RegionTable  # noqa: E402
    from foamcad.direct import register_all as register_direct  # noqa: E402
    from foamcad.revision import RevisionGraph  # noqa: E402

#: The A1 assembly and its part files (plan-026 session w2-grid-final-a, the fixture of replay P12e).
A1_FIXTURES = Path(os.environ.get("FOAMCAD_AB_A1_GRID")
                   or (plan_dir() or Path("Plan")) / "artifacts/plan-026-20261123/sessions/w2-grid-final-a")
A1_FILES = ("A1.foamcad", "M5.foamcad", "M6_bracket.foamcad", "M7.foamcad", "M9_hinge_final.foamcad")


def _top_face(shape):
    return max(range(len(shape.Faces)), key=lambda i: shape.Faces[i].CenterOfMass.z) + 1


@unittest.skipIf(FoamApp is None, native_reason())
class AssemblyRows(unittest.TestCase):
    def setUp(self):
        self.env = Env("P27AB%d" % id(self))
        self.addCleanup(lambda: FoamApp.closeDocument(self.env.doc.Name))

    def run_ok(self, op, **params):
        result = self.env.run(op, **params)
        self.assertTrue(result.succeeded, f"{op}: {result.message}")
        return result

    def assembly(self, *sources):
        asm = self.run_ok("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        links = [c.identifier for c in self.run_ok("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=asm, sources=list(sources)).created]
        return asm, links

    def test_undo_of_a_solve_restores_every_placement(self):
        """BUG-4080: the joint's Offset2 is put back by the undo; that must not solve the assembly again."""
        doc = self.env.doc
        self.env.box("Base", 20, 20, 5)
        self.env.box("Arm", 4, 4, 10)
        asm, (base, arm) = self.assembly({"object": "Base", "name": "L_Base"}, {"object": "Arm", "name": "L_Arm"})
        self.run_ok("CAD.ASSEMBLY.GROUND", assembly=asm, target=base)
        joint = doc.getObject(self.run_ok("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, joint_type="Fixed",
                                          reference1=base, reference2=arm, name="J",
                                          keep_position=True).created[0].identifier)
        arm = doc.getObject(arm)
        # The part stands away from its joint, as in A1 before its parts were edited in their files.
        arm.Placement = FoamApp.Placement(FoamApp.Vector(30, 7, 3), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 20))
        before = arm.Placement.copy()
        doc.UndoMode = 1
        doc.openTransaction("Assembly Solve")
        arm.Label = "Arm edited"  # the component is recorded first, as the followed link is in CAD.ASSEMBLY.SOLVE
        joint.Offset2 = FoamApp.Placement(FoamApp.Vector(1, 0, 0), FoamApp.Rotation())  # joint_data.rebind
        self.assertEqual(doc.getObject(asm).solve(False), 0)
        doc.commitTransaction()
        self.assertFalse(arm.Placement.isSame(before, 1e-6), "the solve did not move the part")
        doc.undo()  # Std_Undo does not recompute; a later recompute solves the restored joints (SolveOnRecompute)
        self.assertTrue(arm.Placement.isSame(before, 1e-6), f"after one undo: {arm.Placement}, wanted {before}")
        self.assertTrue(joint.Offset2.isIdentity())

    def test_a_solve_with_a_missing_part_file_names_it(self):
        """BUG-4081: the missing path in words, nothing solved, no internal error."""
        folder = tempfile.mkdtemp(prefix="p27ab_")
        self.addCleanup(shutil.rmtree, folder, True)
        part_doc = FoamApp.newDocument("P27ABHinge")
        try:
            part = part_doc.addObject("Part::Box", "Hinge")
            part_doc.recompute()
            part_path = os.path.join(folder, "Hinge.foamcad")
            part_doc.saveAs(part_path)
            asm_path = os.path.join(folder, "A1.foamcad")
            self.env.doc.saveAs(asm_path)  # a link to another file needs both files saved
            asm = self.run_ok("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
            self.run_ok("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=asm, source=part.Name, source_document=part_doc.Name,
                        name="HingeLink")
            self.env.doc.save()
        finally:
            FoamApp.closeDocument(part_doc.Name)
        name = self.env.doc.Name
        FoamApp.closeDocument(name)
        os.replace(part_path, os.path.join(folder, "Hinge_renamed_away.foamcad"))
        self.env = Env("P27ABReopen%d" % id(self))  # setUp's cleanup closes this one
        reopened = FoamApp.openDocument(asm_path)
        self.addCleanup(lambda: FoamApp.closeDocument(reopened.Name))
        self.assertIsNone(reopened.getObject("HingeLink").LinkedObject)
        self.env.facade = Facade(graph=self.env.graph, regions=RegionTable(),
                                 capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal(),
                                 document=reopened)
        register_all(self.env.facade)
        result = self.env.run("CAD.ASSEMBLY.SOLVE", assembly=asm)
        self.assertFalse(result.succeeded)
        self.assertNotEqual(result.error_code, "INTERNAL_FAILURE", result.message)
        self.assertNotIn("internal error", result.message)
        self.assertIn("HingeLink: the file of its part is missing: ", result.message)
        self.assertIn(os.path.normcase(part_path), os.path.normcase(result.message))

    def _pull_one_instance(self, base, faces, part_label, instances):
        doc = self.env.doc
        volumes = [doc.getObject(n).Shape.Volume for n in instances]
        result = self.run_ok("DIRECT.PULL.PLANAR", base=base, faces=faces, distance=mm(3))
        doc.recompute()
        self.assertIn(f"Edited part {part_label} ({len(instances)} instances)", result.warnings)
        for name, volume in zip(instances, volumes):
            self.assertAlmostEqual(doc.getObject(name).Shape.Volume, volume + 20 * 10 * 3, delta=1e-3, msg=name)
        return result

    def test_pull_on_one_instance_of_a_part_in_this_document_edits_every_instance(self):
        """R509 in-document: the part is a body; the pick names one instance."""
        self.env.box("Bracket", 20, 10, 5)
        _asm, links = self.assembly({"object": "Bracket", "name": "Bracket1"}, {"object": "Bracket", "name": "Bracket2"})
        link = self.env.doc.getObject(links[0])
        self._pull_one_instance(links[0], [_top_face(link.Shape)], "Bracket", links)

    def test_pull_on_a_body_of_an_app_part_in_this_document_edits_every_instance(self):
        """R509 in-document, A1 shape: the component definition is an App::Part; the view pick names its body."""
        doc = self.env.doc
        self.env.box("Leaf", 20, 10, 5)
        housing = doc.addObject("App::Part", "Housing")
        housing.addObject(doc.getObject("Leaf"))
        doc.recompute()
        _asm, links = self.assembly({"object": "Housing", "name": "Housing1"}, {"object": "Housing", "name": "Housing2"})
        self._pull_one_instance("Leaf", [_top_face(doc.getObject("Leaf").Shape)], "Housing", links)


@unittest.skipIf(FoamApp is None, native_reason())
class StaleJointFace(unittest.TestCase):
    """BUG-3918: H1 joins the hinge pin to BodyLink's R3.5 hole (Face18 of M6_bracket). A pull of the bracket's base
    top lengthens the hole and the face numbers move; H1 must follow the hole, and the assembly still solves."""

    def setUp(self):
        if not all((A1_FIXTURES / name).is_file() for name in A1_FILES):
            self.skipTest(f"A1 fixtures not found in {A1_FIXTURES}")
        self.folder = tempfile.mkdtemp(prefix="p27ab_3918_")
        self.addCleanup(shutil.rmtree, self.folder, True)
        for name in A1_FILES:
            shutil.copy2(A1_FIXTURES / name, self.folder)
        self.addCleanup(self._close_all)

    def _close_all(self):
        for doc in list(FoamApp.listDocuments().values()):
            if os.path.dirname(os.path.normcase(doc.FileName or "")) == os.path.normcase(self.folder):
                FoamApp.closeDocument(doc.Name)

    @staticmethod
    def _run(doc, op, **params):
        from foamcad.facade import Actor, Command, Source  # noqa: PLC0415
        import uuid  # noqa: PLC0415
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_all(facade)
        register_direct(facade)
        return facade.execute(Command(command_id=op, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head, idempotency_key=uuid.uuid4().hex, params=params))

    def test_a_joint_on_a_hole_follows_the_hole_after_a_pull_of_its_part(self):
        from foamcad.cad import assembly_joint_repair as repair  # noqa: PLC0415
        a1 = FoamApp.openDocument(os.path.join(self.folder, "A1.foamcad"))
        h1 = a1.getObjectsByLabel("H1_hinge_hole_concentric")[0]
        hinge = a1.getObject("Hinge")
        hinge_at = hinge.Placement.copy()
        body = a1.getObject("BodyLink").LinkedObject
        self.assertEqual(h1.Reference2[1][0], "Face18")
        part = FoamApp.openDocument(body.Document.FileName) if body.Document.Partial else body.Document
        body = part.getObject(body.Name)
        top = max((f.Area, i) for i, f in enumerate(body.Shape.Faces, 1)
                  if type(f.Surface).__name__ == "Plane" and f.normalAt(0, 0).z > 0.99)[1]
        pulled = self._run(part, "DIRECT.PULL.PLANAR", base=body.Tip.Name, faces=[top], distance=mm(5))
        self.assertTrue(pulled.succeeded, pulled.message)
        part.recompute()
        part.save()
        asm = next(o for o in a1.Objects if o.TypeId == "Assembly::AssemblyObject")
        solved = self._run(a1, "CAD.ASSEMBLY.SOLVE", assembly=asm.Name)
        self.assertTrue(solved.succeeded, solved.message)
        self.assertFalse([w for w in solved.warnings if "native solver returned" in w], solved.warnings)
        face = repair._local_shape(h1.Reference2[0]).getElement(h1.Reference2[1][0])
        self.assertEqual(type(face.Surface).__name__, "Cylinder", h1.Reference2[1][0])
        self.assertAlmostEqual(face.Surface.Radius, 3.5, places=6)
        self.assertLess(FoamApp.Vector(face.Surface.Center.x - 60.0, face.Surface.Center.y + 15.0, 0).Length, 1e-6)
        self.assertFalse(h1.Suppressed)
        self.assertTrue(hinge.Placement.isSame(hinge_at, 1e-6), f"{hinge.Placement} != {hinge_at}")

    def test_every_hole_of_the_part_is_found_after_the_pull(self):
        """PLAN-038 F-5-1: Refine names three of the four holes after their own edges, not after the hole of before."""
        from foamcad.cad import face_follow as follow  # noqa: PLC0415
        a1 = FoamApp.openDocument(os.path.join(self.folder, "A1.foamcad"))
        body = a1.getObject("BodyLink").LinkedObject
        part = FoamApp.openDocument(body.Document.FileName) if body.Document.Partial else body.Document
        body = part.getObject(body.Name)
        before = body.Shape
        holes = [i for i, f in enumerate(before.Faces, 1)
                 if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - 3.5) < 1e-6]
        self.assertEqual(len(holes), 4)
        known = [(follow.name_of(before, f"Face{i}"), before.Faces[i - 1].copy(), follow.alone(before, f"Face{i}"))
                 for i in holes]
        top = max((f.Area, i) for i, f in enumerate(before.Faces, 1)
                  if type(f.Surface).__name__ == "Plane" and f.normalAt(0, 0).z > 0.99)[1]
        pulled = self._run(part, "DIRECT.PULL.PLANAR", base=body.Tip.Name, faces=[top], distance=mm(5))
        self.assertTrue(pulled.succeeded, pulled.message)
        after = part.getObject(pulled.created[0].identifier).Shape
        for name, face, alone in known:
            found = follow.find(name, face, after, alone=alone)
            self.assertEqual(len(found), 1, name)
            new = after.Faces[found[0] - 1]
            self.assertEqual(type(new.Surface).__name__, "Cylinder")
            axis = new.Surface.Center - face.Surface.Center
            self.assertLess(FoamApp.Vector(axis.x, axis.y, 0).Length, 1e-6)


if __name__ == "__main__":
    unittest.main()
