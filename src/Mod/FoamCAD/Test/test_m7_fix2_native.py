# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 fix2: four faults seen during the M7 round.

1. DIRECT.COMBINE.MERGE with an object that has no shape (a Scene) beside a BIM Column was an internal error; it is
   refused by name, and the column still merges with a solid.
2. ArchStructure.onDocumentRestored raised IndexError in a document with no program version (a change-set replica).
3. PREP.SHARE_TOPOLOGY with a body that has no shape (a Scene) was an internal error; it is refused by name.
4. A change set that adds a dynamic property to an existing object: undo of the apply removes the property (it
   was set back to its default), redo brings it back with its value.
"""
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

if native_foamcad() is None:
    def setUpModule():  # a SkipTest raised at import escapes `python -m unittest`
        raise unittest.SkipTest(native_reason())
else:
    import FoamApp  # noqa: E402
    import Part  # noqa: E402

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for _name in tuple(sys.modules):
            if _name == 'foamcad' or _name.startswith('foamcad.'):
                del sys.modules[_name]  # test-hygiene-ok: BUG-132: only when a foamcad from another tree is loaded
    from foamcad.agent.discovery import register_families  # noqa: E402
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
    from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
    from foamcad.semantic import RegionTable  # noqa: E402

    V = FoamApp.Vector


def _new_doc(test, prefix):
    doc = FoamApp.newDocument(prefix + uuid4().hex[:6])
    test.addCleanup(lambda: FoamApp.closeDocument(doc.Name))
    doc.UndoMode = 1
    return doc


class FacadeRefusals(unittest.TestCase):
    def setUp(self):
        self.doc = _new_doc(self, "Fix2F")
        self.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal(),
                             document=self.doc)
        register_families(self.facade)

    def run_op(self, operation, **params):
        return self.facade.execute(Command(operation, Actor.USER, Source.API, self.facade.head,
                                           uuid4().hex, params))

    def box(self, name, size, at=(0, 0, 0)):
        obj = self.doc.addObject("Part::Feature", name)
        obj.Shape = Part.makeBox(size, size, size, V(*at))
        return obj

    def assertRefusedNaming(self, result, label, words):
        self.assertFalse(result.succeeded)
        self.assertNotEqual(str(result.error_code), "INTERNAL_FAILURE", result.message)
        self.assertNotIn("internal error", result.message)
        self.assertIn(label, result.message)
        self.assertIn(words, result.message)

    def test_combine_with_a_shapeless_object_is_refused(self):
        made = self.run_op("CAD.BIM.STRUCTURE", kind="column", position=[Quantity(0.0, "mm")] * 3)
        self.assertTrue(made.succeeded, made.message)
        column = self.doc.getObject(made.created[0].identifier)
        self.doc.addObject("App::FeaturePython", "Scene")
        block = self.box("Block", 500, (-250, -250, column.Shape.BoundBox.ZMax - 250))
        self.doc.recompute()
        for params in ({"base": column.Name, "tools": ["Scene"]}, {"base": "Scene", "tools": [column.Name]},
                       {"base": column.Name, "tool": "Scene"}):
            self.assertRefusedNaming(self.run_op("DIRECT.COMBINE.MERGE", **params), "Scene", "no shape")
        for op in ("DIRECT.COMBINE.SUBTRACT", "DIRECT.COMBINE.INTERSECT"):
            self.assertRefusedNaming(self.run_op(op, base=column.Name, tool="Scene"), "Scene", "no shape")
        merged = self.run_op("DIRECT.COMBINE.MERGE", base=column.Name, tools=[block.Name])
        self.assertTrue(merged.succeeded, merged.message)

    def test_share_topology_with_a_shapeless_body_is_refused(self):
        self.box("Left", 10)
        self.box("Right", 10, (10, 0, 0))
        self.doc.addObject("App::FeaturePython", "Scene")
        self.doc.recompute()
        for bodies in (["Left", "Right", "Scene"], ["Left", "Scene"]):
            self.assertRefusedNaming(self.run_op("PREP.SHARE_TOPOLOGY", bodies=bodies), "Scene", "not a solid body")
        shared = self.run_op("PREP.SHARE_TOPOLOGY", bodies=["Left", "Right"])
        self.assertTrue(shared.succeeded, shared.message)


class ArchStructureRestored(unittest.TestCase):
    def test_no_program_version(self):
        import Arch  # noqa: PLC0415

        doc = _new_doc(self, "Fix2A")
        self.assertEqual(doc.getProgramVersion(), "")  # a document not read from a file
        column = Arch.makeStructure(length=300, width=300, height=2000)
        doc.recompute()
        column.Proxy.onDocumentRestored(column)  # raised IndexError
        replica = _new_doc(self, "Fix2R")
        data, _ = doc.exportChangeSet(0)
        replica.applyChangeSet(data)
        self.assertAlmostEqual(replica.getObject(column.Name).Shape.Volume, column.Shape.Volume, places=6)


class ChangeSetAddedPropertyUndo(unittest.TestCase):
    def test_undo_removes_an_added_property(self):
        master = _new_doc(self, "Fix2M")
        replica = _new_doc(self, "Fix2C")
        master.addObject("Part::Box", "Box")
        master.recompute()
        data, _ = master.exportChangeSet(0)
        applied = replica.applyChangeSet(data)["to"]
        master.openTransaction("add property")
        master.Box.addProperty("App::PropertyFloat", "Fix2Probe", "Base")
        master.Box.Fix2Probe = 2.5
        master.Box.Length = 12
        master.commitTransaction()
        if replica.ChangeSeq != applied:
            replica.adoptChangeSeq(applied)
        data, _ = master.exportChangeSet(applied)
        replica.openTransaction("apply")
        replica.applyChangeSet(data)
        replica.commitTransaction()
        box = replica.Box
        self.assertEqual((box.Fix2Probe, box.Length.Value), (2.5, 12.0))
        replica.undo()
        self.assertNotIn("Fix2Probe", box.PropertiesList)  # was kept at its default 0.0
        self.assertEqual(box.Length.Value, 10.0)
        replica.redo()
        self.assertEqual((getattr(box, "Fix2Probe", None), box.Length.Value), (2.5, 12.0))


if __name__ == "__main__":
    unittest.main()
