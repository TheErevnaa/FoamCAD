# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4085: Fill of a box top plus a boss wall was applied and made the body a box 10 mm taller.

Tilted K03 (40 x 30 x 20) with a Pad boss r 8.6, 10 mm: Fill with the top plane and the boss wall picked committed
a 6-face box of V 36000 (was 26324). Defeaturing stretched the four side walls up to the boss cap, faces that no
picked face lay between. Fill now refuses that in words and adds nothing (`stack.fill_joins_strangers`); the boss
fill (wall + cap), a pocket, a round, a chamfer, a ring of rounds and a blind hole still commit.
Fails on 1cdc81ad5e (the fill succeeded with V 36000). Run under FoamCADCmd (run_checks' native lane).
"""
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if FoamApp is not None:
    import Part  # noqa: E402
    from foamcad.cad import register_all as register_cad  # noqa: E402
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.direct import register_all as register_direct  # noqa: E402
    from foamcad.direct import stack  # noqa: E402
    from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
    from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
    from foamcad.semantic import RegionTable  # noqa: E402

    V = FoamApp.Vector


def _kind(face):
    return type(face.Surface).__name__


def _faces(shape, keep):
    return [i + 1 for i, f in enumerate(shape.Faces) if keep(f)]


def _tilt(shape):
    shape = shape.copy()
    shape.Placement = FoamApp.Placement(V(5, 7, 3), FoamApp.Rotation(0, 30, 30))
    return shape


def k03_pad():
    """K03 with the merged Pad boss of the replay: V 26324, 8 faces."""
    return Part.makeBox(40, 30, 20).fuse(Part.makeCylinder(8.6, 10, V(20, 15, 20))).removeSplitter()


def session():
    doc = FoamApp.newDocument("FillStrangers" + uuid4().hex[:6])
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_cad(facade)
    register_direct(facade)
    return doc, graph, facade


def fill(shape, faces):
    """Run DIRECT.FILL.FACE_SET on a body of *shape*; return (result, made objects, body shape after)."""
    doc, graph, facade = session()
    try:
        body = doc.addObject("Part::Feature", "Body")
        body.Shape = shape
        doc.recompute()
        result = facade.execute(Command("DIRECT.FILL.FACE_SET", Actor.USER, Source.GUI, graph.head,
                                        uuid4().hex, dict(base="Body", faces=faces)))
        doc.recompute()
        made = [o.Shape.copy() for o in doc.Objects if o.Name != "Body" and o.isDerivedFrom("Part::Feature")]
        return result, made, doc.getObject("Body").Shape.copy()
    finally:
        FoamApp.closeDocument(doc.Name)


@unittest.skipIf(FoamApp is None, native_reason())
class TopPlusBossWallIsRefused(unittest.TestCase):

    def check_refused(self, shape):
        top = _faces(shape, lambda f: _kind(f) == "Plane" and len(f.Wires) == 2)
        wall = _faces(shape, lambda f: _kind(f) == "Cylinder")
        self.assertEqual(len(top) + len(wall), 2)
        result, made, after = fill(shape, top + wall)
        self.assertFalse(result.succeeded, "Fill committed the box top plus the boss wall")
        self.assertEqual(getattr(result, "error_code", ""), "INVALID_INPUT", result.message)
        self.assertIn("Fill was refused", result.message)
        self.assertIn("The body is unchanged", result.message)
        self.assertEqual(made, [])  # nothing applied
        self.assertAlmostEqual(after.Volume, shape.Volume, delta=1e-6 * shape.Volume)

    def test_flat(self):
        self.check_refused(k03_pad())

    def test_tilted(self):
        self.check_refused(_tilt(k03_pad()))

    def test_the_guard_names_the_side_walls_and_the_cap(self):
        shape = k03_pad()
        removed = [f for f in shape.Faces if _kind(f) == "Cylinder" or len(f.Wires) == 2]
        joined = stack.fill_joins_strangers(shape, removed, shape.defeaturing(removed))
        cap = _faces(shape, lambda f: _kind(f) == "Plane" and abs(f.Area - 3.141592653589793 * 8.6 ** 2) < 1e-3)
        self.assertEqual(len(joined), 4)
        self.assertTrue(all(cap[0] in pair for pair in joined), joined)


def _boss_fill():
    shape = k03_pad()
    return shape, _faces(shape, lambda f: f.BoundBox.ZMin > 20 + 1e-9 or _kind(f) == "Cylinder"), 24000.0


def _chamfer():
    box = Part.makeBox(40, 40, 20)
    edge = next(e for e in box.Edges if abs(e.BoundBox.ZMin - 20) < 1e-9 and abs(e.BoundBox.XMin - 40) < 1e-9)
    shape = box.makeChamfer(4, [edge])
    slanted = lambda f: _kind(f) == "Plane" and 1e-6 < abs(f.normalAt(0, 0).z) < 1 - 1e-6  # noqa: E731
    return shape, _faces(shape, slanted), 32000.0


def _top_rounds():
    box = Part.makeBox(40, 40, 20)
    shape = box.makeFillet(4, [e for e in box.Edges if abs(e.BoundBox.ZMin - 20) < 1e-9])
    return shape, _faces(shape, lambda f: _kind(f) != "Plane"), 32000.0


def _pocket_floor_ring():
    pocket = Part.makeBox(40, 40, 20).cut(Part.makeBox(20, 20, 10, V(10, 10, 10)))
    floor = [e for e in pocket.Edges if abs(e.BoundBox.ZMax - 10) < 1e-9 and abs(e.BoundBox.ZMin - 10) < 1e-9]
    shape = pocket.makeFillet(3, floor)
    return shape, _faces(shape, lambda f: _kind(f) != "Plane"), 28000.0


@unittest.skipIf(FoamApp is None, native_reason())
class RealFillsStillCommit(unittest.TestCase):
    """Fills whose new edges join faces a removed face lay between are untouched by the guard."""

    def check(self, make):
        for tilted in (False, True):
            shape, faces, volume = make()
            if tilted:
                shape = _tilt(shape)
            self.assertTrue(faces)
            result, made, _after = fill(shape, faces)
            self.assertTrue(result.succeeded, f"{make.__name__} tilted={tilted}: {result.message}")
            self.assertAlmostEqual(abs(made[-1].Volume), volume, delta=volume * 1e-6)

    def test_the_boss_wall_and_cap(self):
        self.check(_boss_fill)

    def test_a_chamfer(self):
        self.check(_chamfer)

    def test_a_ring_of_rounds_round_the_top(self):
        self.check(_top_rounds)

    def test_the_rounds_round_a_pocket_floor(self):
        self.check(_pocket_floor_ring)


if __name__ == "__main__":
    unittest.main()
