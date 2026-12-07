# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3630: Pull's Round radius resizes a drafted corner round and rebuilds its rim blend.

Two small fixtures stand for Schenkel's Face318 (a cone of r 8 and 1 deg between two drafted walls, sharp on the
floor, an r1.5 rim blend to the top): a drafted block whose outer corner is a convex drafted round, and a plate
with a drafted window whose corner is a concave one. Each has an r1 rim blend along the top of its walls and round.
The round is resized smaller and larger, directly and through DIRECT.PULL.EDGE_ROUND; the result is one valid solid
whose round reads the new radius, is still tangent to both walls, ends in a rim blend of the old radius tangent to
the cap and to the walls' rim blends (neither sharp nor stepped), and has the material change of the web between the
two rounds. A round whose rim zone holds another feature is refused by name, with the body unchanged.
"""

import math
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ALPHA = math.radians(1.0)
HEIGHT = 10.0
RIM = 1.0


def _half(point, normal, size=400.0):
    """The material side (against ``normal``) of the plane through ``point``."""
    import Part
    V = FoamApp.Vector
    box = Part.makeBox(2 * size, 2 * size, size, V(-size, -size, -size))
    box.Placement = FoamApp.Placement(point, FoamApp.Rotation(V(0, 0, 1), normal))
    return box


def _rim_fillet(body):
    """``body`` with its top edges along the walls and the round blended (r RIM), the rest of the top sharp."""
    top = max((f for f in body.Faces if type(f.Surface).__name__ == "Plane" and abs(f.Surface.Axis.z) > 0.99
               and abs(f.CenterOfMass.z - HEIGHT) < 1e-6), key=lambda f: f.Area)
    edges = []
    for edge in top.Edges:
        other = next(f for f in body.ancestorsOfType(edge, __import__("Part").Face) if not f.isSame(top))
        kind = type(other.Surface).__name__
        if kind == "Cone" or (kind == "Plane" and 0.001 < abs(other.Surface.Axis.z) < 0.1):
            edges.append(edge)
    return body.makeFillet(RIM, edges).Solids[0]


def convex_block(radius=5.0):
    """A 40 x 40 block whose walls x=40 and y=40 lean in by ALPHA, their corner a drafted round of ``radius``."""
    import Part
    V = FoamApp.Vector
    n1, n2 = V(math.cos(ALPHA), 0, math.sin(ALPHA)), V(0, math.cos(ALPHA), math.sin(ALPHA))
    sharp = Part.makeBox(40, 40, HEIGHT).common(_half(V(40, 0, 0), n1)).common(_half(V(0, 40, 0), n2))
    centre = V(40 - radius, 40 - radius, 0)
    cone = Part.makeCone(radius, radius - HEIGHT * math.tan(ALPHA), HEIGHT, centre)
    tip = Part.makeBox(20, 20, HEIGHT, V(centre.x, centre.y, 0))
    return _rim_fillet(sharp.cut(tip.cut(cone)).Solids[0])


def concave_window(radius=5.0):
    """A 60 x 60 plate with the quarter x>20, y>20 cut away by walls that lean back by ALPHA (the window widens
    upwards), its corner a drafted round of ``radius``."""
    import Part
    V = FoamApp.Vector
    n1, n2 = V(-math.cos(ALPHA), 0, -math.sin(ALPHA)), V(0, -math.cos(ALPHA), -math.sin(ALPHA))
    plate = Part.makeBox(60, 60, HEIGHT)
    window = plate.common(_half(V(20, 0, 0), n1)).common(_half(V(0, 20, 0), n2))
    centre = V(20 + radius, 20 + radius, 0)
    cone = Part.makeCone(radius, radius + HEIGHT * math.tan(ALPHA), HEIGHT, centre)
    tip = Part.makeBox(radius + 1, radius + 1, HEIGHT, V(19, 19, 0)).common(window)
    body = plate.cut(window).fuse(tip.cut(cone)).removeSplitter()
    return _rim_fillet(body.Solids[0])


def round_index(solid):
    return next(i for i, f in enumerate(solid.Faces, 1) if type(f.Surface).__name__ == "Cone")


@unittest.skipIf(FoamApp is None, native_reason())
class DraftedRoundGeometry(unittest.TestCase):
    def check_resized(self, before, radius, convex):
        from foamcad.direct import drafted_round as dr
        face = before.Faces[round_index(before) - 1]
        found = dr.recognise(before, face)
        self.assertIsNotNone(found, "the fixture's round is recognised")
        self.assertEqual(found.convex, convex)
        self.assertEqual([round(e.radius, 9) for e in found.ends], [0.0, RIM] if found.ends[0].blend is None
                         else [RIM, 0.0])
        after = dr.resize(before, face, radius, "Face%d" % round_index(before))
        self.assertTrue(after.isValid())
        self.assertEqual(len(after.Solids), 1)
        new = after.Faces[round_index(after) - 1]
        self.assertAlmostEqual(new.Surface.Radius, radius, places=9)
        again = dr.recognise(after, new)
        self.assertIsNotNone(again, "the new round is tangent to both walls, to the floor's edge and to a rim blend")
        rims = [e for e in again.ends if e.blend is not None]
        self.assertEqual(len(rims), 1, "the rim blend is rebuilt (not left sharp)")
        self.assertEqual(type(rims[0].blend.Surface).__name__, "Toroid")
        self.assertAlmostEqual(rims[0].radius, RIM, places=9)
        self.assertEqual(len(rims[0].rim), 2, "the rim blend runs on into both walls' rim blends (not stepped)")
        self.assertLessEqual(abs(len(after.Faces) - len(before.Faces)), 2)
        # the web between the walls and the round: r^2 (tan(t/2) - t/2) per unit height, t the turn (90 deg here)
        web = (1.0 - math.pi / 4.0) * HEIGHT
        change = (radius ** 2 - 5.0 ** 2) * web
        expected = -change if convex else change
        self.assertLess(abs((after.Volume - before.Volume) - expected), 0.05 * abs(expected) + 0.5,
                        "dV %.3f, the web change %.3f" % (after.Volume - before.Volume, expected))
        return after

    def test_convex_round_smaller_and_larger(self):
        before = convex_block()
        for radius in (4.0, 6.5):
            self.check_resized(before, radius, True)

    def test_concave_round_smaller_and_larger(self):
        before = concave_window()
        for radius in (4.0, 6.5):
            self.check_resized(before, radius, False)

    def test_resize_and_back_is_the_same_body(self):
        from foamcad.direct import drafted_round as dr
        before = convex_block()
        larger = dr.resize(before, before.Faces[round_index(before) - 1], 6.0)
        back = dr.resize(larger, larger.Faces[round_index(larger) - 1], 5.0)
        self.assertTrue(back.isValid())
        self.assertLess(abs(back.Volume - before.Volume), 1e-3)
        self.assertEqual(len(back.Faces), len(before.Faces))

    def test_a_feature_in_the_rim_zone_is_refused_by_name(self):
        import Part
        from foamcad.direct import drafted_round as dr
        from foamcad.direct.stack import DirectEditError
        V = FoamApp.Vector
        before = convex_block()
        # a small hole drilled down into the top, just behind the round's rim blend
        holed = before.cut(Part.makeCylinder(0.6, 5.0, V(37.0, 37.0, HEIGHT - 2.0))).Solids[0]
        face = holed.Faces[round_index(holed) - 1]
        with self.assertRaises(DirectEditError) as raised:
            dr.resize(holed, face, 6.0, "FaceX")
        self.assertIn("lie in its rim blend's way", str(raised.exception))

    def test_not_a_drafted_round(self):
        import Part
        from foamcad.direct import drafted_round as dr
        cone = Part.makeCone(5, 3, 10)
        self.assertIsNone(dr.recognise(cone, next(f for f in cone.Faces if type(f.Surface).__name__ == "Cone")))
        self.assertIsNone(dr.drafted_round_radius(Part.makeBox(1, 1, 1), 1))
        block = convex_block()
        self.assertAlmostEqual(dr.drafted_round_radius(block, round_index(block)), 5.0, places=9)


@unittest.skipIf(FoamApp is None, native_reason())
class DraftedRoundThroughTheFacade(unittest.TestCase):
    def setUp(self):
        from foamcad.capability import CapabilityRegistry
        from foamcad.facade import Facade
        from foamcad.revision import RevisionGraph
        from foamcad.semantic import RegionTable
        from foamcad.cad.handlers import register_all
        from foamcad.direct.handlers import register_all as register_direct
        self.doc = FoamApp.newDocument("DraftedRound3630")
        self.doc.UndoMode = 1
        self.doc.addObject("Part::Feature", "Block").Shape = convex_block()
        self.doc.recompute()
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)
        register_direct(self.facade)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def run_op(self, op, **params):
        from foamcad.facade import Command, Actor, Source
        return self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params))

    def test_round_radius_resizes_the_drafted_round_in_one_step(self):
        from foamcad.facade import Quantity
        block = self.doc.getObject("Block")
        index, volume = round_index(block.Shape), block.Shape.Volume
        undo = self.doc.UndoCount
        result = self.run_op("DIRECT.PULL.EDGE_ROUND", base="Block", faces=[index], radius=Quantity(6.0, "mm"))
        self.assertTrue(result.succeeded, result.message)
        edits = [o for o in self.doc.Objects if o.Name != "Block" and hasattr(o, "Shape") and o.Shape.Solids]
        self.assertEqual(len(edits), 1)
        shape = edits[0].Shape
        self.assertTrue(shape.isValid())
        self.assertAlmostEqual(shape.Faces[round_index(shape) - 1].Surface.Radius, 6.0, places=9)
        self.assertLess(shape.Volume, volume)
        self.assertEqual(self.doc.UndoCount, undo + 1)


if __name__ == "__main__":
    unittest.main()
