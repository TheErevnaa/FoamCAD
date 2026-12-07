"""BUG-2460: Fill refuses a heal that puts material where the body had none away from the removed faces.

Fill on the pavilion's curved top face (Pavilion_Shell_vents50, Face4) committed a solid of 4.448e12 mm3 against
8.869e11 for the body: OCCT's defeaturing closed the gap by extending the neighbours over the whole roof.  A Fill
may not reach past the body's own extent by more than its size (`stack.check_fill_reach`).  Hole, round, boss and
pocket fills must still commit through the facade.  A through hole is healed by `stack._loop_heal` (the pavilion vent
Face5-7: defeaturing spent 52 s and returned an invalid body, so Fill refused after 68.8 s).
Run under FoamCADCmd (run_checks' native lane).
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


def _faces(shape, keep):
    return [i + 1 for i, f in enumerate(shape.Faces) if keep(f)]


def hole():
    body = Part.makeBox(40, 40, 20).cut(Part.makeCylinder(5, 20, V(20, 20, 0)))
    return body, _faces(body, lambda f: type(f.Surface).__name__ == "Cylinder"), 40 * 40 * 20


def round_():
    box = Part.makeBox(40, 40, 20)
    edge = next(e for e in box.Edges if abs(e.BoundBox.ZMin - 20) < 1e-9 and abs(e.BoundBox.XMin - 40) < 1e-9)
    body = box.makeFillet(5, [edge])
    return body, _faces(body, lambda f: type(f.Surface).__name__ == "Cylinder"), 40 * 40 * 20


def boss():
    body = Part.makeBox(40, 40, 20).fuse(Part.makeCylinder(5, 10, V(20, 20, 20))).removeSplitter()
    return body, _faces(body, lambda f: f.BoundBox.ZMax > 20 + 1e-9), 40 * 40 * 20


def pocket():
    body = Part.makeBox(40, 40, 20).cut(Part.makeBox(20, 20, 10, V(10, 10, 10)))
    inner = lambda f: (f.BoundBox.ZMax <= 20 + 1e-9 and f.BoundBox.ZMin >= 10 - 1e-9  # noqa: E731
                       and f.BoundBox.XMin >= 10 - 1e-9 and f.BoundBox.XMax <= 30 + 1e-9
                       and f.BoundBox.YMin >= 10 - 1e-9 and f.BoundBox.YMax <= 30 + 1e-9)
    return body, _faces(body, inner), 40 * 40 * 20


def session():
    doc = FoamApp.newDocument("FillGuard" + uuid4().hex[:6])
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_cad(facade)
    register_direct(facade)
    return doc, graph, facade


@unittest.skipIf(FoamApp is None, native_reason())
class FillStillCommitsTests(unittest.TestCase):
    """Hole, round, boss and pocket fills commit through the facade and give the plain block back."""

    def fill(self, make):
        shape, faces, volume = make()
        self.assertTrue(faces)
        doc, graph, facade = session()
        try:
            body = doc.addObject("Part::Feature", "Body")
            body.Shape = shape
            doc.recompute()
            result = facade.execute(Command("DIRECT.FILL.FACE_SET", Actor.USER, Source.GUI, graph.head,
                                            uuid4().hex, dict(base="Body", faces=faces)))
            doc.recompute()
            self.assertTrue(result.succeeded, result.message)
            made = [o for o in doc.Objects if o.Name != "Body" and o.isDerivedFrom("Part::Feature")]
            self.assertTrue(made)
            self.assertAlmostEqual(abs(made[-1].Shape.Volume), volume, delta=volume * 1e-6)
        finally:
            FoamApp.closeDocument(doc.Name)

    def test_a_hole_fill_commits(self):
        self.fill(hole)

    def test_a_round_fill_commits(self):
        self.fill(round_)

    def test_a_boss_fill_commits(self):
        self.fill(boss)

    def test_a_pocket_fill_commits(self):
        self.fill(pocket)


def _prism(points, z0, height):
    wire = Part.makePolygon([V(x, y, z0) for x, y in points] + [V(points[0][0], points[0][1], z0)])
    return Part.Face(wire).extrude(V(0, 0, height))


def vent_plate():
    """A plate whose top is a BSpline skin, pierced by a triangular vent (the pavilion vent in miniature)."""
    top = Part.BSplineCurve()
    top.interpolate([V(0, 0, 20), V(20, 0, 26), V(40, 0, 22), V(60, 0, 28)])
    edges = [Part.LineSegment(V(0, 0, 0), V(60, 0, 0)).toShape(), Part.LineSegment(V(60, 0, 0), V(60, 0, 28)).toShape(),
             top.toShape().reversed(), Part.LineSegment(V(0, 0, 20), V(0, 0, 0)).toShape()]
    plate = Part.Face(Part.Wire(Part.__sortEdges__(edges))).extrude(V(0, 40, 0)).toNurbs()
    plate = Part.Solid(Part.Shell(plate.Faces))
    tri = _prism([(20, 12), (34, 14), (26, 28)], -5, 50)
    body = plate.cut(tri)
    walls = _faces(body, lambda f: f.BoundBox.XMin >= 20 - 1e-6
                   and f.BoundBox.XMax <= 34 + 1e-6 and f.BoundBox.YMin >= 12 - 1e-6 and f.BoundBox.YMax <= 28 + 1e-6
                   and f.BoundBox.ZMin < 1e-6)
    return body, walls, abs(plate.Volume)


@unittest.skipIf(FoamApp is None, native_reason())
class LoopHealTests(unittest.TestCase):
    """BUG-2460: a through hole is healed by dropping its loop from the faces it pierces."""

    def test_a_vent_through_a_bspline_skin_heals_to_the_plate(self):
        body, walls, volume = vent_plate()
        self.assertEqual(len(walls), 3)
        healed = stack._loop_heal(body, [body.Faces[i - 1] for i in walls])
        self.assertIsNotNone(healed)
        self.assertTrue(healed.isValid())
        self.assertEqual(len(healed.Faces), len(body.Faces) - 3)
        self.assertAlmostEqual(abs(healed.Volume), volume, delta=volume * 1e-6)
        self.assertTrue(stack.known_valid(healed))

    def test_a_vent_fill_commits_through_the_facade(self):
        FillStillCommitsTests.fill(self, vent_plate)

    def test_a_through_bore_a_boss_and_a_pocket_take_the_loop_heal(self):
        for make in (hole, boss, pocket):
            body, faces, volume = make()
            healed = stack._loop_heal(body, [body.Faces[i - 1] for i in faces])
            self.assertIsNotNone(healed, make.__name__)
            self.assertAlmostEqual(abs(healed.Volume), volume, delta=volume * 1e-6)

    def test_a_blind_hole_and_a_round_are_left_to_the_other_heals(self):
        blind = Part.makeBox(40, 40, 20).cut(Part.makeCylinder(5, 10, V(20, 20, 10)))
        walls = [f for f in blind.Faces if type(f.Surface).__name__ == "Cylinder"]
        self.assertIsNone(stack._loop_heal(blind, walls))  # the rim meets the bottom disc's outer loop
        body, faces, _volume = round_()  # the round's edges lie on its neighbours' outer loops
        self.assertIsNone(stack._loop_heal(body, [body.Faces[i - 1] for i in faces]))


def blind():
    body = Part.makeBox(40, 40, 20).cut(Part.makeCylinder(5, 10, V(20, 20, 10)))
    return body, _faces(body, lambda f: type(f.Surface).__name__ == "Cylinder"), 40 * 40 * 20


@unittest.skipIf(FoamApp is None, native_reason())
class NeighboursCannotMeetTests(unittest.TestCase):
    """BUG-2460: defeaturing is skipped, before the kernel call, when no two faces around the gap that do not touch
    yet have intersecting surfaces (the pavilion Face4: 173 s to a refusal, now about 7 s)."""

    def test_faces_whose_neighbours_can_meet_are_left_to_defeaturing(self):
        for make in (round_, boss, pocket):
            body, faces, _volume = make()
            self.assertFalse(stack._neighbours_cannot_meet(body, [body.Faces[i - 1] for i in faces]), make.__name__)

    def test_a_box_top_a_blind_hole_and_a_through_bore_are_predicted(self):
        box = Part.makeBox(40, 40, 20)
        top = [f for f in box.Faces if f.BoundBox.ZMin > 20 - 1e-9]
        self.assertTrue(stack._neighbours_cannot_meet(box, top))    # opposite walls are parallel
        for make in (blind, hole):   # two parallel end planes: the plug (blind) and loop (bore) heals close them
            body, faces, _volume = make()
            self.assertTrue(stack._neighbours_cannot_meet(body, [body.Faces[i - 1] for i in faces]), make.__name__)

    def test_a_blind_hole_still_commits_through_the_plug(self):
        FillStillCommitsTests.fill(self, blind)

    def test_a_box_top_is_refused_at_once(self):
        doc, graph, facade = session()
        try:
            body = doc.addObject("Part::Feature", "Body")
            body.Shape = Part.makeBox(40, 40, 20)
            doc.recompute()
            faces = _faces(body.Shape, lambda f: f.BoundBox.ZMin > 20 - 1e-9)
            result = facade.execute(Command("DIRECT.FILL.FACE_SET", Actor.USER, Source.GUI, graph.head,
                                            uuid4().hex, dict(base="Body", faces=faces)))
            self.assertFalse(result.succeeded)
            self.assertEqual(getattr(result, "error_code", ""), "INVALID_INPUT", result.message)
            self.assertIn("could not close the gap", result.message)
        finally:
            FoamApp.closeDocument(doc.Name)


@unittest.skipIf(FoamApp is None, native_reason())
class FarReachingHealRefusedTests(unittest.TestCase):
    """A heal that reaches past the body by more than its size is a typed refusal with the model unchanged. The
    kernel's pavilion result needs the 2172-face model and 200 s of defeaturing; here the heal is replaced by a
    solid with the same fault (a block 20 mm tall reaching 50 mm below itself)."""

    def test_a_far_reaching_heal_is_refused_and_the_model_is_unchanged(self):
        from unittest import mock

        shape, faces, _volume = hole()
        flare = Part.makeBox(40, 40, 70, V(0, 0, -50))
        doc, graph, facade = session()
        try:
            body = doc.addObject("Part::Feature", "Body")
            body.Shape = shape
            doc.recompute()
            before = sorted(o.Name for o in doc.Objects)
            with mock.patch.object(stack, "_loop_heal", lambda *a: flare):  # the first heal tried
                result = facade.execute(Command("DIRECT.FILL.FACE_SET", Actor.USER, Source.GUI, graph.head,
                                                uuid4().hex, dict(base="Body", faces=faces)))
            doc.recompute()
            self.assertFalse(result.succeeded)
            self.assertEqual(getattr(result, "error_code", ""), "INVALID_INPUT", result.message)
            self.assertIn("50 mm beyond its own extent along Z, where the body is 20 mm across", result.message)
            self.assertIn("The body is unchanged", result.message)
            self.assertEqual(sorted(o.Name for o in doc.Objects), before)
            self.assertAlmostEqual(abs(body.Shape.Volume), abs(shape.Volume), delta=1e-6)
        finally:
            FoamApp.closeDocument(doc.Name)


if __name__ == "__main__":
    unittest.main()
