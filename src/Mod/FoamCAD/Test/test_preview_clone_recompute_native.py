# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2558: a PREVIEW_ONLY Pull costs what its commit costs, plus copying the model to the clone.

copyObject marks every copy touched, so the clone's first recompute rebuilt the whole copied model: the pavilion
floor_1558 +5 mm preview took 336 s against an 18.7 s commit (186 s of it rebuilding 357 untouched objects).
`preview._untouch_copies` leaves each copy as touched as its original. These tests:

1. a clone is as touched as its source, object by object (an object touched in the source stays touched);
2. on a body next to heavy features the edit does not touch, the preview recomputes only what the commit
   recomputes: its recompute time is measured with and without `_untouch_copies` (before and after) and
   against the commit, and the would-be result equals the committed one;
3. the preview still refuses a wrong body (an inside-out solid: the pull removes material) with stack.py's
   soundness reason, and leaves the document unchanged;
4. (build 8) Face.isPartOfDomain takes a list of (u, v) and answers as the one-point form, with one classifier;
5. the deviation metric's branch-and-bound near-face distances equal the whole-skin distToShape exactly.

Run under FoamCADCmd (run_checks' native lane).
"""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

#: heavy features the edit does not touch: each is a plate with HOLES x HOLES holes (a Boolean of a second or so)
HEAVY = 6
HOLES = 14


def _facade(doc):
    from foamcad.capability import CapabilityRegistry
    from foamcad.cad.handlers import register_all
    from foamcad.direct.handlers import register_all as register_direct
    from foamcad.facade import Facade
    from foamcad.revision import RevisionGraph
    from foamcad.semantic import RegionTable
    facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), document=doc)
    register_all(facade)
    register_direct(facade)
    return facade


def _pull(facade, base, face, distance, preview):
    from foamcad.facade import Actor, Command, Source
    from foamcad.facade.envelope import ExecutionMode, Quantity
    return Command(command_id="DIRECT.PULL.PLANAR", actor=Actor.USER, source=Source.GUI,
                   expected_revision=facade.head, idempotency_key=uuid4().hex,
                   params={"base": base, "faces": [face], "distance": Quantity(distance, "mm")},
                   **({"mode": ExecutionMode.PREVIEW_ONLY} if preview else {}))


def _top(shape):
    return max(range(len(shape.Faces)), key=lambda k: shape.Faces[k].CenterOfMass.z) + 1


def _model(name):
    """A box to pull and HEAVY plates the pull does not touch, recomputed and untouched."""
    import Part
    doc = FoamApp.newDocument(name)
    body = doc.addObject("Part::Box", "Body")
    body.Length, body.Width, body.Height = 100, 80, 60
    for k in range(HEAVY):
        plate = doc.addObject("Part::Box", "Plate%d" % k)
        plate.Length = plate.Width = 40.0 * HOLES
        plate.Height = 10
        plate.Placement.Base = FoamApp.Vector(500 + 700 * k, 0, 0)
        holes = doc.addObject("Part::Feature", "Holes%d" % k)
        holes.Shape = Part.makeCompound([Part.makeCylinder(5, 30, FoamApp.Vector(520 + 700 * k + 40 * i, 20 + 40 * j, -10))
                                         for i in range(HOLES) for j in range(HOLES)])
        cut = doc.addObject("Part::Cut", "Perforated%d" % k)
        cut.Base, cut.Tool = plate, holes
    doc.recompute()
    return doc, body


@unittest.skipIf(FoamApp is None, native_reason())
class PreviewCloneRecomputeTests(unittest.TestCase):
    def setUp(self):
        # The fault is in the whole-document clone. Importing Gui.preview_jobs (an earlier module of the same
        # FoamCADCmd session, e.g. test_p27_s11_preview_scope_groups_native) registers SCOPE_PROVIDER, and the
        # scoped clone would then leave the heavy plates out, so the "before" path no longer shows the fault.
        from foamcad.facade import preview
        patcher = mock.patch.object(preview, "SCOPE_PROVIDER", None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        for name in list(FoamApp.listDocuments()):
            if name.startswith("Bug2558"):
                FoamApp.closeDocument(name)

    def test_a_clone_is_as_touched_as_its_source(self):
        from foamcad.facade import preview
        doc, body = _model("Bug2558Touch")
        doc.getObject("Plate0").touch()
        touched = {o.Name for o in doc.Objects if "Touched" in o.State}
        self.assertEqual(touched, {"Plate0"})
        with preview.isolated_facade(_facade(doc)) as clone:
            staged = clone.document
            self.assertEqual(sorted(o.Name for o in staged.Objects), sorted(o.Name for o in doc.Objects))
            self.assertEqual({o.Name for o in staged.Objects if "Touched" in o.State}, touched)
            for obj in doc.Objects:                       # the copies carry the originals' shapes
                self.assertAlmostEqual(staged.getObject(obj.Name).Shape.Volume, obj.Shape.Volume, delta=1e-6)

    def test_a_pull_preview_recomputes_only_what_the_commit_recomputes(self):
        from foamcad.facade import preview
        doc, body = _model("Bug2558Cost")
        face = _top(body.Shape)
        facade = _facade(doc)

        def previewed():
            began = time.perf_counter()
            result = facade.execute(_pull(facade, body.Name, face, 5.0, True))
            metrics = next(a.payload for a in result.artifacts if a.kind == "preview_metrics")
            return time.perf_counter() - began, metrics

        with mock.patch.object(preview, "_untouch_copies", lambda source, staged: None):
            old_wall, old = previewed()                  # before BUG-2558: every copy touched
        new_wall, new = previewed()
        began = time.perf_counter()
        committed = facade.execute(_pull(facade, body.Name, face, 5.0, False))
        commit_wall = time.perf_counter() - began
        old_s, new_s = old["timings"].get("recompute_s", 0.0), new["timings"].get("recompute_s", 0.0)
        commit_s = dict(committed.timings).get("recompute_s", 0.0)
        print("\nBUG-2558 recompute_s: preview before %.3f s, after %.3f s, commit %.3f s; wall: preview before "
              "%.2f s, after %.2f s, commit %.2f s" % (old_s, new_s, commit_s, old_wall, new_wall, commit_wall),
              flush=True)
        self.assertTrue(old["would_succeed"] and new["would_succeed"] and committed.succeeded, committed.message)
        self.assertGreater(old_s, 5 * max(commit_s, 0.05))   # the fixture shows the fault: heavy, untouched work
        self.assertLessEqual(new_s, commit_s + 0.5)          # the clone recomputes what the commit recomputes
        self.assertLess(new_wall, old_wall)
        made = [o for o in new["objects"] if o.get("change") == "created"]
        node = doc.getObject(committed.created[0].identifier)
        self.assertEqual(len(made), 1)
        self.assertAlmostEqual(made[0]["volume"], abs(node.Shape.Volume), delta=1e-6 * abs(node.Shape.Volume))
        self.assertAlmostEqual(abs(node.Shape.Volume) - abs(body.Shape.Volume), 5.0 * 100 * 80, delta=1e-3)

    def test_the_preview_still_refuses_a_wrong_body(self):
        import Part
        doc = FoamApp.newDocument("Bug2558Wrong")
        wrong = doc.addObject("Part::Feature", "Wrong")
        wrong.Shape = Part.makeBox(100, 80, 60).Solids[0].reversed()    # inside-out: a pull out removes material
        doc.recompute()
        facade = _facade(doc)
        names = [o.Name for o in doc.Objects]
        result = facade.execute(_pull(facade, wrong.Name, _top(wrong.Shape), 5.0, True))
        metrics = next(a.payload for a in result.artifacts if a.kind == "preview_metrics")
        print("\nBUG-2558 wrong body preview: %s" % (result.message or "")[:300], flush=True)
        self.assertEqual(result.status.value, "CANCELLED")
        self.assertIs(metrics["would_succeed"], False)
        self.assertIn("the kernel returned a wrong body for this pull and it was refused", result.message)
        self.assertIn("a pull out should add material", result.message)
        self.assertEqual([o.Name for o in doc.Objects], names)

    def test_one_classifier_answers_a_whole_uv_grid(self):
        """Build 8 (TopoShapeFacePyImp.cpp): isPartOfDomain([(u, v), ...]) answers as the single-point form does,
        in order, building the trim classifier once; the deviation metric's UV grid uses it."""
        from foamcad.prep.surface_quality import _grid
        top = max(_plate().Faces, key=lambda f: f.CenterOfMass.z)
        self.assertEqual(len(top.Wires), 1 + HOLES * HOLES)
        u0, u1, v0, v1 = top.ParameterRange
        n = 40                       # a 40 x 40 grid: cells inside the plate, inside holes and on hole edges
        cells = [(u0 + (u1 - u0) * (i + 0.5) / n, v0 + (v1 - v0) * (j + 0.5) / n) for i in range(n) for j in range(n)]
        cells += [top.Surface.parameter(FoamApp.Vector(x, 20, 10)) for x in (20, 25)]   # a hole's centre, its edge
        cells.append((u0 - 1.0, v0 - 1.0))                                                # outside the plate
        began = time.perf_counter()
        single = [top.isPartOfDomain(u, v) for u, v in cells]
        single_s = time.perf_counter() - began
        began = time.perf_counter()
        batch = top.isPartOfDomain(cells)
        batch_s = time.perf_counter() - began
        print("\nBUG-2558 isPartOfDomain on a %d-wire face, %d points: one by one %.3f s, one classifier %.3f s"
              % (len(top.Wires), len(cells), single_s, batch_s), flush=True)
        self.assertEqual(batch, single)
        self.assertEqual(batch[-3:], [False, True, False])
        self.assertIn(True, batch)
        self.assertEqual(top.isPartOfDomain([]), [])
        self.assertEqual(top.isPartOfDomain(tuple(cells[:3])), single[:3])
        for bad in ([(1.0,)], [1.0, 2.0], 5):
            with self.assertRaises(TypeError):
                top.isPartOfDomain(bad)
        self.assertLess(batch_s * 5, single_s)
        six = [(u0 + (u1 - u0) * (i + 0.5) / 6, v0 + (v1 - v0) * (j + 0.5) / 6) for i in range(6) for j in range(6)]
        self.assertEqual([(u, v) for u, v, _ in _grid(top, 6)], [c for c in six if top.isPartOfDomain(*c)])

    def test_branch_and_bound_distances_equal_the_whole_skin_reading(self):
        """The deviation metric's near-face distances (surface_analysis._distances_near, branch and bound, nearest
        box first) read exactly what one distToShape against the whole skin reads, point by point."""
        import Part
        from foamcad.cad import surface_analysis as sa
        plate = _plate()
        points = [(x, y, z) for x in (-30.0, 7.0, 20.0, 24.0, 33.0, 300.0, 559.0, 590.0)
                  for y in (-5.0, 20.0, 26.0, 280.0) for z in (-4.0, 0.0, 5.0, 10.0, 10.5, 13.0, 60.0)]
        began = time.perf_counter()
        near = sa._distances_near(points, plate)
        near_s = time.perf_counter() - began
        began = time.perf_counter()
        whole = sa._distances(points, Part.Compound(plate.Faces))
        whole_s = time.perf_counter() - began
        worst = max(abs(a[0] - b[0]) for a, b in zip(near, whole))
        print("\nBUG-2558 branch and bound: %d points, max |difference| %.3g mm; %.2f s against %.2f s for the whole "
              "skin" % (len(points), worst, near_s, whole_s), flush=True)
        for (d, p, q), (e, _, _) in zip(near, whole):
            self.assertAlmostEqual(d, e, delta=1e-9, msg=str(p))
            self.assertAlmostEqual(FoamApp.Vector(*q).distanceToPoint(FoamApp.Vector(*p)), d, delta=1e-9)
            self.assertIs(plate.isInside(FoamApp.Vector(*q), 1e-6, True), True)   # the nearest point is on the skin
        self.assertEqual([p for _, p, _ in near], points)


def _plate():
    """A 560 x 560 x 10 plate with HOLES x HOLES holes of radius 5: a top face with 1 + HOLES**2 wires."""
    import Part
    return Part.makeBox(40.0 * HOLES, 40.0 * HOLES, 10).cut(Part.makeCompound(
        [Part.makeCylinder(5, 30, FoamApp.Vector(20 + 40 * i, 20 + 40 * j, -10))
         for i in range(HOLES) for j in range(HOLES)]))


if __name__ == "__main__":
    unittest.main()
