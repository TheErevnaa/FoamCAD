# SPDX-License-Identifier: LGPL-2.1-or-later
"""Coverage for adopted hunks that had none (parity-completion wave A, A4 review). Plain CPython."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from foamcad.cad import handlers
from foamcad.facade import batch
from foamcad.revision.model import geometry_signature


class AttestedSignature(unittest.TestCase):
    def test_attested_bbox_and_volume_are_used_without_touching_the_shape(self):
        class Boom:
            def isNull(self):
                raise AssertionError("the shape must not be measured")

        obj = SimpleNamespace(Shape=Boom())
        sig = geometry_signature(obj, attested={"bbox": [0, 0, 0, 1.23456789, 2, 3], "volume": 6.0000004})
        self.assertEqual(sig["bbox"], [0.0, 0.0, 0.0, 1.234568, 2.0, 3.0])
        self.assertEqual(sig["volume"], 6.0)

    def test_a_partial_attestation_is_ignored(self):
        obj = SimpleNamespace(Shape=None)
        self.assertEqual(geometry_signature(obj, attested={"bbox": [0] * 6}), {})


class DeferrableSketchOps(unittest.TestCase):
    def test_every_deferrable_op_is_a_registered_matrix_operation(self):
        text = (Path(__file__).resolve().parents[1] / "Resources" / "capability-assurance-matrix.csv").read_text(
            encoding="utf-8")
        missing = sorted(op for op in batch.DEFERRABLE if op not in text)
        self.assertEqual(missing, [], "DEFERRABLE names an op that is not in the capability matrix")


class FollowDerived(unittest.TestCase):
    def setUp(self):
        import foamcad.cad.solid_edit as solid_edit
        self.solid_edit, self.real = solid_edit, solid_edit.sync_derived

    def tearDown(self):
        self.solid_edit.sync_derived = self.real

    def ctx(self):
        return SimpleNamespace(modified=[], created=[], warnings=[])

    class Doc:
        RecomputesFrozen = False

        def __init__(self):
            self.recomputes = 0

        def recompute(self, *args):
            self.recomputes += 1

    def test_follows_until_stable_records_changes_and_reports_problems(self):
        answers = iter([(["Sketch"], ["p1"]), ([], ["p1"])])
        seen = []
        self.solid_edit.sync_derived = lambda doc, after=None: (seen.append(after), next(answers))[1]
        ctx, doc = self.ctx(), self.Doc()
        handlers._follow_derived(ctx, doc)
        self.assertEqual(doc.recomputes, 1)
        self.assertEqual([str(r.identifier) for r in ctx.modified], ["Sketch"])
        self.assertEqual(ctx.warnings, ["p1"])
        self.assertEqual(seen, [None, ["Sketch"]])  # BUG-833: the second pass is targeted at what changed

    def test_a_source_that_never_settles_stops_after_four_passes(self):
        self.solid_edit.sync_derived = lambda doc, after=None: (["Sketch"], [])
        doc, ctx = self.Doc(), self.ctx()
        handlers._follow_derived(ctx, doc)
        self.assertEqual(doc.recomputes, 4)
        # BUG-833: it used to stop silently
        self.assertEqual(len(ctx.warnings), 1)
        self.assertIn("did not settle after 4 passes (Sketch still changing)", ctx.warnings[0])


class TargetedSyncDerived(unittest.TestCase):
    """BUG-833: after the first pass only derived objects following a changed object are refreshed."""

    def test_only_followers_of_what_changed_are_refreshed(self):
        import foamcad.cad.solid_edit as solid_edit

        def obj(name, deps=()):
            return SimpleNamespace(Name=name, TypeId="Part::Feature", PropertiesList=[], InListRecursive=list(deps))

        def sketch(name, source):
            return SimpleNamespace(Name=name, TypeId="Sketcher::SketchObject",
                                   PropertiesList=["FoamDerivedSource"], FoamDerivedSource=source,
                                   InListRecursive=[])

        a_sketch, b_sketch = sketch("SketchA", "BoxA"), sketch("SketchB", "BoxB")
        objects = [obj("Pad", ()), obj("BoxA", ()), obj("BoxB", ()), a_sketch, b_sketch]
        objects[1].InListRecursive = []
        objects[0].InListRecursive = [objects[1]]  # BoxA recomputes after Pad
        doc = SimpleNamespace(Objects=objects, getObject=lambda n: next((o for o in objects if o.Name == n), None))
        refreshed = []
        real = solid_edit._refresh_profile
        solid_edit._refresh_profile = lambda d, o, problems: refreshed.append(o.Name) or False
        try:
            solid_edit.sync_derived(doc)
            self.assertEqual(refreshed, ["SketchA", "SketchB"])
            refreshed.clear()
            solid_edit.sync_derived(doc, ["Pad"])
            self.assertEqual(refreshed, ["SketchA"])
            refreshed.clear()
            solid_edit.sync_derived(doc, [])
            self.assertEqual(refreshed, [])
        finally:
            solid_edit._refresh_profile = real


class LowPrioritySupervisor(unittest.TestCase):
    def test_the_flag_defaults_off_and_is_kept(self):
        from Host.supervisor import WorkerSupervisor
        with tempfile.TemporaryDirectory() as root:
            self.assertFalse(WorkerSupervisor(Path(root), allowed_executables=[Path(sys.executable)]).low_priority)
            self.assertTrue(WorkerSupervisor(Path(root), allowed_executables=[Path(sys.executable)], low_priority=True).low_priority)


if __name__ == "__main__":
    unittest.main()
