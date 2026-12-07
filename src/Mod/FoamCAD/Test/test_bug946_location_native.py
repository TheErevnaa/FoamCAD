# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-946: a FeaturePython drops its shape's Location when only ``obj.Shape`` is assigned (the recompute
replaces it with the object's own Placement), so a feature over a placed body jumped back to the origin.

Each feature below sits on a source carrying a Placement and must stay where the source is (native FoamCAD,
run under FoamCADCmd; skipped under plain CPython).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
if FoamApp is not None:
    import Part  # noqa: E402
    from a7_env import Env, mm  # noqa: E402

    V = FoamApp.Vector

SHIFT = 100.0


class AssignKeepsPlacement(unittest.TestCase):
    """Runs anywhere: the helper puts the shape's Location into the object's Placement after the Shape."""

    class _Obj:
        def __init__(self, partdesign=False):
            self.order, self.partdesign = [], partdesign

        def isDerivedFrom(self, type_id):
            return self.partdesign and type_id == "PartDesign::Feature"

        def __setattr__(self, name, value):
            if name in ("Shape", "Placement"):
                self.order.append(name)
            object.__setattr__(self, name, value)

    class _Shape:
        Placement = "moved"

    def test_direct_stack_assign(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from foamcad.direct.stack import _assign
        obj = self._Obj()
        _assign(obj, self._Shape())
        self.assertEqual((obj.Placement, obj.order), ("moved", ["Shape", "Placement"]))
        body_feature = self._Obj(partdesign=True)
        _assign(body_feature, self._Shape())
        # PLAN-027 (BUG-3921): a PartDesign node is placed too; its base feature can carry a profile's Placement
        self.assertEqual((body_feature.Placement, body_feature.order), ("moved", ["Shape", "Placement"]))


@unittest.skipIf(FoamApp is None, native_reason())
class FeatureKeepsLocation(unittest.TestCase):
    def setUp(self):
        self.env = Env("Bug946%d" % id(self))
        self.addCleanup(lambda: FoamApp.closeDocument(self.env.doc.Name))
        self.doc = self.env.doc

    def placed(self, name, shape):
        obj = self.doc.addObject("Part::Feature", name)
        obj.Shape = shape
        obj.Placement = FoamApp.Placement(V(SHIFT, 0, 0), FoamApp.Rotation())
        return obj

    def assertAt(self, obj, what):
        self.doc.recompute()
        self.assertTrue(obj.isValid(), what)
        self.assertAlmostEqual(obj.Shape.BoundBox.XMin, SHIFT, places=4, msg=what)

    def test_boundary_copy_of_a_placed_edge(self):
        from foamcad.cad.filling import BoundaryCopy
        src = self.placed("Src", Part.makeBox(10, 10, 10))
        copy = self.doc.addObject("Part::FeaturePython", "Copy")
        BoundaryCopy.setup(copy, src, "Edge1")
        self.assertAt(copy, "BoundaryCopy of an edge of a body at x=%g" % SHIFT)

    def feature_of(self, result, kind):
        self.assertTrue(result.succeeded, result.message)
        return next(o for o in self.doc.Objects if o.TypeId == "Part::FeaturePython" and o.Name.startswith(kind))

    def test_orient_a_placed_single_face(self):
        self.placed("Plate", Part.makePlane(10, 10))
        result = self.env.run("CAD.SURFACE.ORIENT", source="Plate", action="flip")
        self.assertAt(self.feature_of(result, "Orient"), "Orient of a face at x=%g" % SHIFT)

    def test_to_nurbs_of_a_placed_single_face(self):
        self.placed("Plate", Part.makePlane(10, 10))
        result = self.env.run("CAD.SURFACE.TO_NURBS", source="Plate")
        self.assertAt(self.feature_of(result, "ToNurbs"), "ToNurbs of a face at x=%g" % SHIFT)

    def test_a_suppressed_direct_edit_stays_in_place_and_returns_in_place(self):
        self.placed("Block", Part.makeBox(10, 10, 10))
        result = self.env.run("DIRECT.PULL.PLANAR", base="Block", faces=[6], distance=mm(2),
                              result_policy="modify")
        node = self.feature_of(result, "Pull")
        self.assertAt(node, "the pulled block at x=%g" % SHIFT)
        node.Suppressed = True
        self.assertAt(node, "the suppressed edit passes its base through at x=%g" % SHIFT)
        self.assertAlmostEqual(node.Shape.BoundBox.ZMax, 10.0, places=4)
        node.Suppressed = False
        self.assertAt(node, "the edit applied again stays at x=%g, not x=%g" % (SHIFT, 2 * SHIFT))
        self.assertAlmostEqual(node.Shape.BoundBox.ZMax, 12.0, places=4)

    def test_healed_feature_of_a_placed_body(self):
        from foamcad.prep.handlers import HealedFeature
        from foamcad.prep.policy import RepairPolicy, Tolerance
        src = self.placed("Block", Part.makeBox(10, 10, 10))
        healed = self.doc.addObject("Part::FeaturePython", "Healed")
        HealedFeature.setup(healed, src, Tolerance(policy=RepairPolicy.DECLARED_TOLERANCE, working_mm=0.01,
                                                   maximum_mm=None))
        self.assertAt(healed, "PREP.HEAL of a body at x=%g" % SHIFT)


if __name__ == "__main__":
    unittest.main()
