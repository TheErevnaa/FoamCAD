# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4528: the passes after every command look at what the command touched, with the same answers as a full scan.

The sketch workload's block cost grew 2.2x over 150 blocks (judged warm): after every command several passes listed
every object of the document. They now read the objects a command created (`_NamesBefore`, from the document
observer), the objects carrying a marker property (`objects_tagged`, from the change journal) or one feature type
(`relations_in`). Each answer must equal the full scan it replaces.
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import handlers  # noqa: E402
from foamcad.cad.handlers import objects_tagged  # noqa: E402
from foamcad.facade.dispatch import _NamesBefore  # noqa: E402


class Obj(SimpleNamespace):
    pass


class JournalDoc:
    """A document with a change journal like Document.changedSince: created objects list every property, a
    property added or set is named, undo and redo go through the same add/remove paths."""

    def __init__(self, floor=0):
        self.objects, self.seq, self.events, self.ChangeTombFloor = [], 0, [], floor
        self.next_id = 0

    @property
    def Objects(self):  # noqa: N802 - FoamCAD API name
        self.reads = getattr(self, "reads", 0) + 1
        return list(self.objects)

    @property
    def ChangeSeq(self):  # noqa: N802 - FoamCAD API name
        return self.seq

    def getObject(self, name):  # noqa: N802 - FoamCAD API name
        return next((o for o in self.objects if o.Name == name), None)

    def _log(self, obj, props):
        self.seq += 1
        self.events.append((self.seq, obj.ID, obj.Name, list(props)))

    def add(self, name, **props):
        self.next_id += 1
        obj = Obj(Name=name, ID=self.next_id, **props)
        self.objects.append(obj)
        self._log(obj, props)
        return obj

    def restore(self, obj):  # an undo bringing a deleted object back (Document._addObject)
        self.objects.append(obj)
        self._log(obj, [k for k in vars(obj) if k not in ("Name", "ID")])

    def set(self, obj, prop, value):
        setattr(obj, prop, value)
        self._log(obj, [prop])

    def drop_prop(self, obj, prop):
        delattr(obj, prop)
        self.seq += 1

    def remove(self, obj):
        self.objects.remove(obj)
        self.seq += 1

    def changedSince(self, seq):  # noqa: N802 - FoamCAD API name
        if seq < self.ChangeTombFloor or seq > self.seq:
            raise RuntimeError("ResyncRequired")
        live = {o.ID for o in self.objects}
        changed = {}
        for at, oid, name, props in self.events:
            if at > seq and oid in live:
                changed.setdefault(oid, [oid, name, []])[2].extend(props)
        return {"changed": [changed[k] for k in sorted(changed)], "deleted": [], "to": self.seq}


def full_scan(doc, props):
    return [o.Name for o in doc.objects if any(hasattr(o, p) for p in props)]


class ObjectsTagged(unittest.TestCase):
    PROPS = ("FoamDerivedSource", "FoamUpToBody")

    def setUp(self):
        handlers._TAGGED.clear()
        env = mock.patch.dict(os.environ, {"FOAMCAD_VERIFY_INCREMENTAL": "0"})
        env.start()
        self.addCleanup(env.stop)

    def names(self, doc):
        return [o.Name for o in objects_tagged(doc, self.PROPS)]

    def test_a_document_without_a_journal_is_scanned(self):
        doc = SimpleNamespace(Objects=[Obj(Name="A"), Obj(Name="S", FoamUpToBody="A"), Obj(Name="B")])
        self.assertEqual([o.Name for o in objects_tagged(doc, self.PROPS)], ["S"])
        self.assertEqual(objects_tagged(None, self.PROPS), [])
        self.assertEqual(handlers._TAGGED, {})

    def test_the_journal_answer_equals_a_full_scan_through_edits_deletes_and_undo(self):
        doc = JournalDoc()
        doc.add("Box")
        s1 = doc.add("Sketch", FoamDerivedSource="Box")
        self.assertEqual(self.names(doc), full_scan(doc, self.PROPS))  # first call: full scan
        for _ in range(30):
            doc.add("Plain")
        reads = doc.reads
        self.assertEqual(self.names(doc), ["Sketch"])
        self.assertEqual(doc.reads, reads, "one carrier: the object list is not read")
        pad = doc.add("Pad")
        doc.set(pad, "FoamUpToBody", "Box")  # a marker added later (solid_edit._tag)
        self.assertEqual(self.names(doc), full_scan(doc, self.PROPS))
        doc.drop_prop(s1, "FoamDerivedSource")  # a marker removed: checked again on every call
        self.assertEqual(self.names(doc), full_scan(doc, self.PROPS))
        doc.remove(pad)
        self.assertEqual(self.names(doc), full_scan(doc, self.PROPS))
        doc.restore(pad)  # an undo brings it back
        self.assertEqual(self.names(doc), full_scan(doc, self.PROPS))
        doc.add("Sketch001", FoamDerivedSource="Pad")
        self.assertEqual(self.names(doc), ["Pad", "Sketch001"])
        self.assertEqual(self.names(doc), full_scan(doc, self.PROPS))

    def test_document_order_when_an_undo_puts_an_older_object_last(self):
        doc = JournalDoc()
        a = doc.add("A", FoamUpToBody="X")
        doc.add("B", FoamUpToBody="X")
        self.names(doc)
        doc.remove(a)
        self.names(doc)
        doc.restore(a)
        self.assertEqual(self.names(doc), ["B", "A"])

    def test_a_journal_that_no_longer_reaches_back_is_scanned_again(self):
        doc = JournalDoc()
        doc.add("A", FoamUpToBody="X")
        self.names(doc)
        doc.objects.append(Obj(Name="Restored", ID=99, FoamUpToBody="X"))  # read by a restore: not journaled
        doc.ChangeTombFloor = doc.seq  # what Document::journalReset leaves (the read was at this sequence)
        self.assertEqual(self.names(doc), ["A", "Restored"])
        doc.objects.append(Obj(Name="Late", ID=100, FoamUpToBody="X"))
        handlers._TAGGED[(id(doc), self.PROPS)][1] = doc.seq + 10  # newer than the document: ResyncRequired
        self.assertEqual(self.names(doc), ["A", "Restored", "Late"])

    def test_verify_incremental_catches_a_journal_that_missed_a_carrier(self):
        doc = JournalDoc()
        doc.add("A", FoamUpToBody="X")
        self.names(doc)
        doc.objects.append(Obj(Name="Hidden", ID=50, FoamUpToBody="X"))  # never journaled
        doc.seq += 1
        from foamcad.param.registry import IncrementalMismatch
        with mock.patch.dict(os.environ, {"FOAMCAD_VERIFY_INCREMENTAL": "1"}), self.assertRaises(IncrementalMismatch):
            self.names(doc)

    def test_entries_are_kept_per_document_and_bounded(self):
        docs = [JournalDoc() for _ in range(20)]
        for d in docs:
            d.add("A", FoamUpToBody="X")
            self.names(d)
        self.assertLessEqual(len(handlers._TAGGED), 16)
        self.assertEqual(self.names(docs[-1]), ["A"])


class NamesBefore(unittest.TestCase):
    def test_membership_is_every_live_name_but_the_created(self):
        created = {"Fusion"}
        before = _NamesBefore(created)
        self.assertIn("Box", before)
        self.assertNotIn("Fusion", before)
        created.add("Origin")  # the observer adds while the command runs
        self.assertNotIn("Origin", before)
        later = before - {"Box"}  # result_names: a node the command deleted and made again is new
        self.assertNotIn("Box", later)
        self.assertIn("Box", before)
        self.assertNotIn("Fusion", later)

    def test_objects_are_the_live_created_ones_in_document_order(self):
        objs = {n: Obj(Name=n, ID=i) for i, n in enumerate(["Box", "Cut", "Fusion", "Origin"])}
        doc = SimpleNamespace(getObject=objs.get)
        before = _NamesBefore({"Origin", "Fusion", "Gone"})
        self.assertEqual([o.Name for o in before.objects(doc)], ["Fusion", "Origin"])
        scan = [o for o in objs.values() if o.Name not in before]
        self.assertEqual(before.objects(doc), scan)


class ShapesBeforeNew(unittest.TestCase):
    def test_new_names_an_object_whose_properties_changed_before_its_creation_was_signalled(self):
        """FoamCADCmd: a Part::Cut's properties signal a change before the observer hears it was created, so its
        (empty) shape is taken and `created` misses it; `new`, which the facade reads, has it."""
        from foamcad.cad.shapes_before import ShapesBefore

        doc = SimpleNamespace(Name="D", Objects=[])
        before = ShapesBefore(doc)
        cut = Obj(Name="Cut", Document=doc, TypeId="Part::Cut", Shape=None, hasExtension=lambda _e: False)
        before.slotBeforeChangeObject(cut, "Base")
        before.slotCreatedObject(cut)
        before.slotCreatedObject(Obj(Name="Origin", Document=doc))
        self.assertEqual(before.new, {"Cut", "Origin"})
        self.assertEqual(before.created, {"Origin"})
        before.slotCreatedObject(Obj(Name="Elsewhere", Document=SimpleNamespace(Name="Other")))
        self.assertNotIn("Elsewhere", before.new)


class HideWithCreatedObjects(unittest.TestCase):
    def test_the_hide_passes_give_the_full_scan_answer(self):
        from foamcad.sched.worker_facade import hide_boolean_operands, hide_new_origins

        def model():
            box = Obj(Name="Box", ID=1, TypeId="Part::Box", Visibility=True, PropertiesList=[])
            cyl = Obj(Name="Cyl", ID=2, TypeId="Part::Cylinder", Visibility=True, PropertiesList=[])
            old = Obj(Name="OldCut", ID=3, TypeId="Part::Cut", Visibility=True, PropertiesList=["Base", "Tool"],
                      Base=Obj(Name="X", Visibility=True), Tool=None)
            cut = Obj(Name="Cut", ID=4, TypeId="Part::Cut", Visibility=True, PropertiesList=["Base", "Tool"],
                      Base=box, Tool=cyl)
            origin = Obj(Name="Origin", ID=5, TypeId="App::Origin", Visibility=True)
            old_origin = Obj(Name="Origin001", ID=0, TypeId="App::Origin", Visibility=True)
            return SimpleNamespace(Objects=[old_origin, box, cyl, old, cut, origin],
                                   getObject=lambda n, objs=None: None)

        full, fast = model(), model()
        known_full = {"Origin001", "Box", "Cyl", "OldCut"}
        fast_objs = {o.Name: o for o in fast.Objects}
        fast.getObject = fast_objs.get
        known_fast = _NamesBefore({"Cut", "Origin"})
        new = known_fast.objects(fast)
        hidden = hide_boolean_operands(full, known_full)
        self.assertEqual(hidden, ["Box", "Cyl"])
        self.assertEqual(hidden, hide_boolean_operands(fast, known_fast, new))
        self.assertEqual(hide_new_origins(full, known_full), hide_new_origins(fast, known_fast, new))
        self.assertEqual([(o.Name, o.Visibility) for o in full.Objects], [(o.Name, o.Visibility) for o in fast.Objects])
        self.assertEqual(hide_new_origins(full, known_full), [])


class RelationsIn(unittest.TestCase):
    def test_only_feature_pythons_are_read_with_the_same_answer(self):
        from foamcad.cad.feature_relations import KIND_PROPERTY, relations_in

        relation = Obj(Name="Relation", TypeId="App::FeaturePython", PropertiesList=[KIND_PROPERTY])
        setattr(relation, KIND_PROPERTY, "equal")
        other = Obj(Name="Other", TypeId="App::FeaturePython", PropertiesList=[])
        objects = [Obj(Name="Box", TypeId="Part::Box", PropertiesList=[]), relation, other]
        asked = []

        def find(Type):  # noqa: N803 - FoamCAD API keyword
            asked.append(Type)
            return [o for o in objects if o.TypeId == Type]
        self.assertEqual(relations_in(SimpleNamespace(Objects=objects)), [relation])
        self.assertEqual(relations_in(SimpleNamespace(Objects=objects, findObjects=find)), [relation])
        self.assertEqual(asked, ["App::FeaturePython"])


class SyncDerivedReadsTaggedObjects(unittest.TestCase):
    def test_untagged_sketches_are_not_read_and_order_is_by_id(self):
        import foamcad.cad.solid_edit as solid_edit

        handlers._TAGGED.clear()
        doc = JournalDoc()
        doc.findObjects = lambda Type: [o for o in doc.objects if getattr(o, "TypeId", "") == Type]
        for i in range(5):
            doc.add(f"Plain{i}", TypeId="Sketcher::SketchObject")
        doc.add("Pad", TypeId="PartDesign::Pad", FoamUpToBody="Box")
        doc.add("Sketch", TypeId="Sketcher::SketchObject", FoamDerivedSource="Box")
        doc.add("Feature", TypeId="Part::Feature", FoamUpToBody="Box")  # not a derived type: passed over
        seen = []
        real = solid_edit._refresh_profile, solid_edit._refresh_body_length
        solid_edit._refresh_profile = lambda d, o, problems: seen.append(o.Name) or False
        solid_edit._refresh_body_length = lambda d, o, problems: seen.append(o.Name) or False
        import foamcad.cad.edge_select as edge_select
        follow = edge_select.follow_or_refuse
        edge_select.follow_or_refuse = lambda d: []
        try:
            for _ in range(2):  # a full scan, then from the journal
                seen.clear()
                self.assertEqual(solid_edit.sync_derived(doc), ([], []))
                self.assertEqual(seen, ["Pad", "Sketch"])
        finally:
            solid_edit._refresh_profile, solid_edit._refresh_body_length = real
            edge_select.follow_or_refuse = follow


if __name__ == "__main__":
    unittest.main()
