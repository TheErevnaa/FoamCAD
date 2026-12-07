"""BUG-2403 stage 1: the ghost of every face-edit kind (`foamcad.direct.ghost`) on real geometry.

Each kind is one sweep, offset or transform of the picked faces -- no Boolean with the body. The checks are the
piece's role and its size (volume or position), which say the ghost stands where the edit will put material.
Run under FoamCADCmd (run_checks' native lane).
"""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if FoamApp is not None:
    import Part  # noqa: E402
    from foamcad.direct.ghost import ghost_pieces  # noqa: E402
    from foamcad.facade.envelope import Quantity  # noqa: E402

    V = FoamApp.Vector


def mm(value):
    return Quantity(value, "mm")


def deg(value):
    return Quantity(value, "deg")


@unittest.skipIf(FoamApp is None, native_reason())
class GhostKindsTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("GhostKinds")
        self.box = self.doc.addObject("Part::Feature", "Box")
        self.box.Shape = Part.makeBox(10, 10, 10)
        self.doc.recompute()
        shape = self.box.Shape
        self.top = next(i + 1 for i, f in enumerate(shape.Faces) if f.BoundBox.ZMin > 10 - 1e-9)
        self.x0 = next(i + 1 for i, f in enumerate(shape.Faces) if f.BoundBox.XMax < 1e-9)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def one(self, command_id, **params):
        params.setdefault("base", "Box")
        pieces = ghost_pieces(self.doc, command_id, params)
        self.assertEqual(len(pieces), 1, (command_id, params))
        return pieces[0]

    def volume(self, command_id, **params):
        role, shape = self.one(command_id, **params)
        return role, abs(shape.Volume)

    def test_planar_pull_and_its_options(self):
        pull = "DIRECT.PULL.PLANAR"
        self.assertEqual(self.volume(pull, faces=[self.top], distance=mm(5))[0], "added")
        self.assertAlmostEqual(self.volume(pull, faces=[self.top], distance=mm(5))[1], 500, places=6)
        self.assertAlmostEqual(self.volume(pull, faces=[self.top], distance=mm(5), symmetric=True)[1], 1000, places=6)
        self.assertAlmostEqual(self.volume(pull, faces=[self.top], distance=mm(5), direction=[0, 1, 1])[1],
                               500 / math.sqrt(2), places=6)
        role, volume = self.volume(pull, faces=[self.top], distance=mm(-1), through_all=True)
        self.assertEqual((role, round(volume, 6)), ("removed", 1000))   # to the far side of the solids' box
        self.assertAlmostEqual(self.volume(pull, faces=[self.top], distance=mm(5), thickness=mm(2))[1],
                               (100 - 36) * 5, places=6)
        drafted = self.volume(pull, faces=[self.top], distance=mm(5), taper=deg(10))[1]
        self.assertTrue(0 < drafted < 500, drafted)                      # narrower far end

    def test_through_all_ghost_reaches_the_visible_solids_only(self):
        # BUG-2403: boxing hidden Boolean stages cost 533-593 ms on the pavilion; the ghost reaches what is shown
        pull = "DIRECT.PULL.PLANAR"
        below = self.doc.addObject("Part::Feature", "Below")
        below.Shape = Part.makeBox(10, 10, 10, V(0, 0, -30))
        self.doc.recompute()
        role, volume = self.volume(pull, faces=[self.top], distance=mm(-1), through_all=True)
        self.assertEqual((role, round(volume, 6)), ("removed", 4000))    # down to Below's bottom, z = -30
        below.Visibility = False
        self.assertEqual(round(self.volume(pull, faces=[self.top], distance=mm(-1), through_all=True)[1], 6), 1000)
        self.box.Visibility = False                                       # the picked body always counts
        self.assertEqual(round(self.volume(pull, faces=[self.top], distance=mm(-1), through_all=True)[1], 6), 1000)

    def test_conical_pull_is_a_drafted_prism(self):
        volume = self.volume("DIRECT.PULL.CONICAL", faces=[self.top], distance=mm(5), taper=deg(10))[1]
        self.assertTrue(0 < volume < 500, volume)

    def test_up_to_a_plane(self):
        stop = self.doc.addObject("Part::Feature", "Stop")
        stop.Shape = Part.makeBox(10, 10, 1, V(0, 0, 30))
        bottom = next(i + 1 for i, f in enumerate(stop.Shape.Faces) if f.BoundBox.ZMax < 30 + 1e-9)
        role, volume = self.volume("DIRECT.PULL.UP_TO", faces=[self.top], target="Stop", target_face=bottom)
        self.assertEqual((role, round(volume, 6)), ("added", 2000))

    def test_curved_faces_are_their_offset(self):
        self.box.Shape = Part.makeCylinder(5, 10)
        side = next(i + 1 for i, f in enumerate(self.box.Shape.Faces) if type(f.Surface).__name__ == "Cylinder")
        expected = math.pi * (36 - 25) * 10
        for command in ("DIRECT.PULL.CYLINDRICAL", "DIRECT.OFFSET.FACE", "DIRECT.MOVE.FACE"):
            role, volume = self.volume(command, faces=[side], distance=mm(1))
            self.assertEqual(role, "added", command)
            self.assertAlmostEqual(volume, expected, delta=expected * 1e-3)

    def test_revolve_sweeps_the_face_and_a_tilt_turns_it(self):
        role, volume = self.volume("DIRECT.PULL.REVOLVE", faces=[self.x0], axis="Z", angle=deg(90))
        self.assertEqual(role, "added")
        self.assertAlmostEqual(volume, 100 * 5 * math.pi / 2, places=4)  # Pappus
        self.assertEqual(self.volume("DIRECT.PULL.REVOLVE", faces=[self.x0], axis="Z", angle=deg(90), cut=True)[0],
                         "removed")
        role, shape = self.one("DIRECT.MOVE.FACE", faces=[self.top], rotation=deg(10), axis="X")
        self.assertEqual(role, "moved")
        self.assertAlmostEqual(shape.BoundBox.ZLength, 10 * math.sin(math.radians(10)), places=6)  # tilted

    def test_a_feature_move_moves_the_wall(self):
        self.box.Shape = Part.makeBox(40, 40, 10).cut(Part.makeCylinder(5, 10, V(20, 20, 0)))
        wall = next(i + 1 for i, f in enumerate(self.box.Shape.Faces) if type(f.Surface).__name__ == "Cylinder")
        role, shape = self.one("DIRECT.MOVE.FACE", faces=[wall], feature=True, translation=[mm(5), mm(0), mm(0)])
        self.assertEqual(role, "moved")
        self.assertAlmostEqual(shape.BoundBox.XMin, 20, places=6)

    def test_a_moved_body_is_its_box_at_the_new_place(self):
        role, shape = self.one("DIRECT.MOVE.BODY", position=[mm(100), mm(0), mm(0)])
        self.assertEqual(role, "moved")
        self.assertAlmostEqual(shape.BoundBox.XMin, 100, places=6)
        self.assertEqual(len(shape.Faces), 6)                           # a box, never a copy of the body
        self.assertEqual(ghost_pieces(self.doc, "DIRECT.MOVE.BODY", {"base": "Box", "up_to": "Box"}), [])

    def test_a_sketch_region_is_extruded(self):
        sheet = self.doc.addObject("Part::Feature", "Sheet")
        sheet.Shape = Part.makePlane(10, 20)
        role, volume = self.volume("DIRECT.PULL.SKETCH_REGION", base="Sheet", distance=mm(3))
        self.assertEqual((role, round(volume, 6)), ("added", 600))
        self.assertEqual(self.volume("DIRECT.PULL.SKETCH_REGION", base="Sheet", distance=mm(3),
                                     result_policy="cut")[0], "removed")


if __name__ == "__main__":
    unittest.main()
