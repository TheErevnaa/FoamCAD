# SPDX-License-Identifier: LGPL-2.1-or-later
"""Regression tests for the prep improvement items IB-03, IB-05, IB-06, IB-07.

* IB-03: defeaturing runs under a declared budget by default and is
  feature-aware -- Remove Rounds by radius must not delete a bore of the same
  radius; diagnosis thresholds are size-relative.
* IB-05 stage 1: PREP.MESH_TO_SOLID turns a closed STL into a solid.
* IB-06: overlap / self-intersection / thin-gap findings carry a location.
* IB-07: a non-planar opening is capped with a filled surface.

The budget and threshold arithmetic runs on a bare interpreter. The geometry
tests need FoamCAD's Part module and are skipped without it; they run under
FoamCADCmd (import this module and hand it to unittest).
"""

from __future__ import annotations

import itertools
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.prep import HANDLERS, RepairPolicy, thresholds  # noqa: E402
from foamcad.prep.diagnose import SHORT_EDGE_MM, SLIVER_ASPECT, _aspect  # noqa: E402
from foamcad.prep.handlers import _defeature_tolerance  # noqa: E402

try:
    import FoamApp  # noqa: F401
    import Part

    # Other test modules register empty FoamCAD/Part stubs; only the real module has newDocument.
    HAVE_PART = hasattr(FoamApp, "newDocument") and hasattr(Part, "makeBox")
except ImportError:
    HAVE_PART = False


def _box(diagonal: float):
    return SimpleNamespace(Faces=[object()], BoundBox=SimpleNamespace(DiagonalLength=diagonal))


def _wire(*lengths):
    return SimpleNamespace(OrderedEdges=[SimpleNamespace(Length=length) for length in lengths])


class TestDefeatureBudget(unittest.TestCase):
    """IB-03: DECLARED_TOLERANCE is the default, with a budget."""

    def test_default_is_declared_with_feature_size_ceiling(self):
        tolerance, source = _defeature_tolerance({}, 2.5)
        self.assertIs(tolerance.policy, RepairPolicy.DECLARED_TOLERANCE)
        self.assertEqual(source, "feature_size")
        self.assertAlmostEqual(tolerance.ceiling_mm, 2.51)

    def test_max_deviation_is_the_ceiling(self):
        tolerance, source = _defeature_tolerance({"max_deviation": Quantity(0.1, "mm")}, 2.5)
        self.assertEqual(source, "max_deviation")
        self.assertAlmostEqual(tolerance.ceiling_mm, 0.1)

    def test_explicit_policies_are_kept(self):
        unbounded, source = _defeature_tolerance({"policy": "unbounded"}, 2.5)
        self.assertEqual(source, "policy")
        self.assertIsNone(unbounded.ceiling_mm)
        structural, _ = _defeature_tolerance({"policy": "structural_only"}, 2.5)
        self.assertEqual(structural.ceiling_mm, 0.0)


class TestRelativeThresholds(unittest.TestCase):
    """IB-03: diagnosis is size-relative and uses SLIVER_ASPECT."""

    def test_short_edge_scales_with_the_part(self):
        self.assertAlmostEqual(thresholds(_box(1000.0))["short_edge_mm"], 0.1)
        self.assertEqual(thresholds(_box(1.0))["short_edge_mm"], SHORT_EDGE_MM)

    def test_target_size_overrides_the_diagonal(self):
        t = thresholds(_box(1000.0), target_size_mm=5.0)
        self.assertEqual(t["basis"], "target_size")
        self.assertAlmostEqual(t["short_edge_mm"], 0.5)
        self.assertAlmostEqual(t["sliver_area_mm2"], 0.25)

    def test_aspect_of_a_thin_strip(self):
        strip = SimpleNamespace(Area=100 * 0.01, Wires=[_wire(100, 0.01, 100, 0.01)])
        self.assertGreater(_aspect(strip), SLIVER_ASPECT)
        square = SimpleNamespace(Area=1.0, Wires=[_wire(1, 1, 1, 1)])
        self.assertAlmostEqual(_aspect(square), 4.0)


class TestMeshToSolidRegistration(unittest.TestCase):
    """IB-05 stage 1 is registered with the other PREP ops."""

    def test_registered_and_in_the_matrix(self):
        self.assertIn("PREP.MESH_TO_SOLID", HANDLERS)
        row = CapabilityRegistry.from_csv().get("PREP.MESH_TO_SOLID")
        self.assertEqual(row.capability_family, "geometry_prep")
        self.assertIn("creates", row.semantic_impact)


@unittest.skipUnless(HAVE_PART, "needs FoamCAD's Part module (run under FoamCADCmd)")
class TestPrepGeometry(unittest.TestCase):
    _counter = itertools.count()

    def setUp(self):
        from foamcad.cad import register_all as register_cad
        from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source
        from foamcad.prep import register_all as register_prep
        from foamcad.revision import OperationJournal, RevisionGraph
        from foamcad.semantic import RegionTable

        self.doc = FoamApp.newDocument(f"prepib{next(self._counter)}")
        graph = RevisionGraph(root_actor="user")
        facade = Facade(
            graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(), document=self.doc,
        )
        register_cad(facade)
        register_prep(facade)

        def run(command_id, **params):
            return facade.execute(Command(
                command_id=command_id, actor=Actor.USER, source=Source.GUI,
                expected_revision=graph.head, mode=ExecutionMode.EXECUTE,
                idempotency_key=f"prepib-{next(self._counter)}", params=params,
            ))

        self.run_op = run

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def add(self, name, shape):
        obj = self.doc.addObject("Part::Feature", name)
        obj.Shape = shape
        self.doc.recompute()
        return obj.Name

    def created_shape(self, result):
        return self.doc.getObject(result.created[0].identifier).Shape

    @staticmethod
    def radii(shape):
        return sorted(round(f.Surface.Radius, 3) for f in shape.Faces
                      if type(f.Surface).__name__ == "Cylinder")

    def artifact(self, result, kind):
        return next(a.payload for a in result.artifacts if a.kind == kind)

    # IB-03 -------------------------------------------------------------
    def test_fillet_by_radius_keeps_a_bore(self):
        """The reproduced bug: max_radius=3.5 deleted the r=2.5 bore."""
        V = FoamApp.Vector
        block = Part.makeBox(60, 40, 20)
        vertical = [e for e in block.Edges
                    if abs(e.Vertexes[0].Point.z - e.Vertexes[-1].Point.z) > 1][:1]
        block = block.makeFillet(3, vertical).cut(Part.makeCylinder(2.5, 20, V(40, 20, 0)))
        result = self.run_op("PREP.DEFEATURE.FILLET", target=self.add("Part", block),
                             max_radius=Quantity(3.5, "mm"))
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.radii(self.created_shape(result)), [2.5])

    def test_hole_over_budget_is_refused_unchanged(self):
        block = Part.makeBox(20, 20, 10).cut(
            Part.makeCylinder(2.5, 4, FoamApp.Vector(10, 10, 6)))  # blind hole
        name = self.add("Part", block)
        result = self.run_op("PREP.DEFEATURE.HOLE", target=name,
                             max_deviation=Quantity(0.1, "mm"))
        self.assertFalse(result.succeeded)
        self.assertIn("exceeds", result.message)
        self.assertEqual(len(self.doc.Objects), 1)

    def test_hole_reports_through_passages_and_can_keep_them(self):
        V = FoamApp.Vector
        block = Part.makeBox(30, 20, 10)
        block = block.cut(Part.makeCylinder(2, 10, V(8, 10, 0)))    # through
        block = block.cut(Part.makeCylinder(2, 4, V(22, 10, 6)))    # blind
        name = self.add("Part", block)
        result = self.run_op("PREP.DEFEATURE.HOLE", target=name)
        self.assertTrue(result.succeeded, result.message)
        kinds = sorted(f["kind"] for f in self.artifact(result, "defeature_features")["features"])
        self.assertEqual(kinds, ["blind", "through"])
        self.assertTrue(any("keep_through" in w for w in result.warnings))

        kept = self.run_op("PREP.DEFEATURE.HOLE", target=name, keep_through=True)
        self.assertTrue(kept.succeeded, kept.message)
        self.assertEqual(self.radii(self.created_shape(kept)), [2.0])

    def test_step_strip_is_a_sliver_by_aspect(self):
        from foamcad.prep import analyze

        base = Part.makeBox(100, 100, 50)
        shape = base.fuse(Part.makeBox(100, 0.01, 50.01, FoamApp.Vector(0, 50, 0)))
        ids = [f.finding_id for f in analyze(shape, "step").findings]
        self.assertIn("GEOM.SLIVER_FACES", ids)
        self.assertEqual([f.finding_id for f in analyze(base, "box").findings], [])

    # IB-06 -------------------------------------------------------------
    def test_overlap_and_thin_gap_have_locations(self):
        from foamcad.prep import interference_findings

        V = FoamApp.Vector
        a = Part.makeBox(10, 10, 10)
        overlap = interference_findings([("A", a), ("B", Part.makeBox(10, 10, 10, V(5, 5, 5)))])
        self.assertEqual([f.finding_id for f in overlap], ["GEOM.OVERLAP"])
        self.assertEqual(overlap[0].evidence["location_mm"], [7.5, 7.5, 7.5])
        self.assertAlmostEqual(overlap[0].evidence["volume_mm3"], 125.0)

        gap = interference_findings([a, Part.makeBox(10, 10, 10, V(10.05, 0, 0))], gap_mm=0.1)
        self.assertEqual([f.finding_id for f in gap], ["GEOM.THIN_GAP"])
        self.assertAlmostEqual(gap[0].evidence["location_mm"][0], 10.025)

        apart = interference_findings([a, Part.makeBox(10, 10, 10, V(20, 0, 0))], gap_mm=0.1)
        self.assertEqual(apart, [])

    def test_analyze_op_reports_overlap_and_openings(self):
        V = FoamApp.Vector
        compound = Part.makeCompound([Part.makeBox(10, 10, 10),
                                      Part.makeBox(10, 10, 10, V(5, 5, 5))])
        result = self.run_op("PREP.ANALYZE", target=self.add("Pair", compound))
        payload = self.artifact(result, "diagnosis")
        ids = [f["id"] for f in payload["findings"]]
        self.assertIn("GEOM.OVERLAP", ids)
        self.assertEqual(payload["openings"], [])

    # IB-07 -------------------------------------------------------------
    def test_openings_are_listed(self):
        from foamcad.prep import openings

        box = Part.makeBox(10, 10, 10)
        open_box = Part.Shell(box.Faces[:-1])
        listed = openings(open_box)
        self.assertEqual(len(listed), 1)
        self.assertTrue(listed[0]["closed"] and listed[0]["planar"])
        self.assertEqual(len(listed[0]["edges"]), 4)

    def test_non_planar_opening_gets_a_filled_cap(self):
        V = FoamApp.Vector
        tube = Part.makeCylinder(10, 60, V(0, 0, -30))
        lateral = next(f for f in tube.Faces if type(f.Surface).__name__ == "Cylinder")
        cross = Part.makeCylinder(15, 60, V(-30, 0, 0), V(1, 0, 0))
        saddle = lateral.common(cross)
        result = self.run_op("PREP.CAP_OPENING", target=self.add("Saddle", saddle))
        self.assertTrue(result.succeeded, result.message)
        caps = self.artifact(result, "opening_caps")
        self.assertEqual(caps["cap_kinds"], ["filled", "filled"])
        self.assertTrue(caps["complete"], caps["unresolved"])
        shape = self.created_shape(result)
        self.assertEqual(shape.ShapeType, "Solid")
        self.assertTrue(shape.isValid())

    # IB-05 -------------------------------------------------------------
    def test_mesh_to_solid(self):
        import Mesh

        path = os.path.join(tempfile.mkdtemp(), "sphere.stl")
        Mesh.createSphere(10.0, 30).write(path)
        result = self.run_op("PREP.MESH_TO_SOLID", path=path)
        self.assertTrue(result.succeeded, result.message)
        shape = self.created_shape(result)
        self.assertEqual(shape.ShapeType, "Solid")
        self.assertTrue(shape.isValid())
        self.assertGreater(shape.Volume, 0.9 * 4 / 3 * 3.14159 * 1000)

    def test_mesh_to_solid_refuses_an_open_mesh(self):
        import Mesh

        mesh = Mesh.createBox(10, 10, 10)
        mesh.removeFacets([0, 1])  # a whole square face: 4 boundary edges
        path = os.path.join(tempfile.mkdtemp(), "open.stl")
        mesh.write(path)
        result = self.run_op("PREP.MESH_TO_SOLID", path=path, max_hole_edges=3)
        self.assertFalse(result.succeeded)
        self.assertEqual(len(self.doc.Objects), 0)


if __name__ == "__main__":
    unittest.main()
