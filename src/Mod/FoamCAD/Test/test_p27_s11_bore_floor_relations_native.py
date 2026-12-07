# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4326 (R12-A3): Pull Cylindrical +1 on M8's tube bore (R15, Face13) gave dV -18,448 with Keep relations off
and -19,072 with it on. Off grows the picked wall only; on grows the whole inferred bore cylinder, which also holds
the tube wall seen at the floors of the three branch bores (Face36, 39, 40). On was right to grow them, but Face40
(one vertex: its skin's plain volume read 339.84 against 346.62 wanted, 346.64 adaptive) was skipped in silence and
stayed at R15. The skin is now accepted on the adaptive reading too: on gives -19,418.5 adaptive (off -18,448.3 less
the three floors' 346.8 + 277.0 + 346.6), and no R15 face is left. Run under FoamCADCmd.

The fixture is the same shape in small: a tube along x with a branch pipe standing in its bore, whose own bore ends
on the tube wall, the one-vertex floor patch the relations edit hands over with the wall. Its skin reads true on the
plain volume too (M8's BSpline-edged floor does not), so this pins the end result; the reading itself is
test_p27_s11_bore_floor_skin.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

if native_foamcad() is None:
    def setUpModule():
        raise unittest.SkipTest(native_reason())
else:
    import FoamApp
    import Part
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for name in tuple(sys.modules):
            if name == 'foamcad' or name.startswith('foamcad.'):
                del sys.modules[name]  # test-hygiene-ok: BUG-132: only a foamcad from another tree
    from foamcad.direct import stack


def _bore_faces(shape, radius):
    return [i for i, f in enumerate(shape.Faces, 1)
            if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - radius) < 1e-7
            and abs(abs(f.Surface.Axis.x) - 1.0) < 1e-9]


class BoreFloorGrowsWithTheWall(unittest.TestCase):
    def test_keep_relations_grows_the_one_vertex_floor_too(self):
        v = FoamApp.Vector
        bore = Part.makeCylinder(15, 100, v(-50, 0, 0), v(1, 0, 0))
        tube = Part.makeCylinder(25, 100, v(-50, 0, 0), v(1, 0, 0)).cut(bore)
        stub = Part.makeCylinder(13, 20, v(0, -20, 0), v(0, 1, 0)).common(bore)
        hole = Part.makeCylinder(10, 20, v(0, -20, 0), v(0, 1, 0)).common(bore)
        shape = tube.fuse(stub).cut(hole).removeSplitter()
        faces = _bore_faces(shape, 15.0)
        wall = max(faces, key=lambda i: shape.Faces[i - 1].Area)
        floor = [i for i in faces if len(shape.Faces[i - 1].Vertexes) == 1]
        self.assertEqual(len(floor), 1)  # the fixture has M8's one-vertex floor (Face40)
        area = shape.Faces[floor[0] - 1].Area

        off = stack.compute_pull_cylindrical(shape, ["Face%d" % wall], 1.0)
        on = stack.compute_pull_cylindrical(shape, ["Face%d" % i for i in faces], 1.0)

        self.assertTrue(on.isValid())
        self.assertEqual(len(on.Solids), 1)
        self.assertEqual(len(_bore_faces(off, 15.0)), 1)  # off: the picked wall only
        self.assertEqual(_bore_faces(on, 15.0), [])  # on: the floor grows with the wall
        grown = [on.Faces[i - 1].Area for i in _bore_faces(on, 16.0)]
        self.assertTrue(any(abs(a - area * 16.0 / 15.0) < 1e-3 * area for a in grown), (area, grown))
        self.assertAlmostEqual(off.Volume - on.Volume, area * (1.0 + 1.0 / 30.0), delta=1e-2 * area)


if __name__ == "__main__":
    unittest.main()
