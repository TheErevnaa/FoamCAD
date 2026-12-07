# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4275 (PLAN-027 step 11 lane A, from BUG-3809): Fill Face set fills a chamfer chain exactly only when every
face of it is picked; Round grows one round into its tangent chain, but chamfer faces meet at an angle, so no Grow
selection took the chain from one face (Connected takes too much). Grow selection "Chamfer chain"
(`chamfer_chain`) now takes the planar chamfer faces of the seed's width joined end to end, and Fill of that chain
gives the box back. Run under FoamCADCmd.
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
    import Part
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for name in tuple(sys.modules):
            if name == 'foamcad' or name.startswith('foamcad.'):
                del sys.modules[name]  # test-hygiene-ok: BUG-132: only a foamcad from another tree
    from foamcad.direct import handlers, stack
    from foamcad.prep import defeature_rules


def _bevels(shape):
    """The faces whose normal is not along an axis: the chamfer faces of a box."""
    return [i for i, f in enumerate(shape.Faces, 1)
            if sum(abs(c) > 1e-6 for c in f.normalAt(0, 0)) > 1]


class ChamferChainTests(unittest.TestCase):
    def setUp(self):
        box = Part.makeBox(40, 30, 20)
        top = next(f for f in box.Faces if f.CenterOfMass.z > 20 - 1e-6)
        self.body = box.makeChamfer(2, top.Edges)
        self.chain = _bevels(self.body)
        self.assertEqual(len(self.chain), 4)

    def test_one_chamfer_face_grows_into_its_chain_and_fill_gives_the_box_back(self):
        faces = handlers.chamfer_chain_faces(self.body, self.chain[0])
        self.assertEqual(faces, ["Face%d" % i for i in self.chain])
        filled = stack.compute_fill_face(self.body, faces)
        self.assertAlmostEqual(filled.Volume, 24000.0, places=2)
        self.assertEqual(len(filled.Faces), 6)

    def test_other_faces_and_other_widths_stay_out(self):
        top = next(i for i, f in enumerate(self.body.Faces, 1) if f.CenterOfMass.z > 20 - 1e-6)
        side = next(i for i, f in enumerate(self.body.Faces, 1)
                    if i not in self.chain and abs(f.CenterOfMass.z - 9.0) < 1.5 and f.Area > 500)
        self.assertEqual(defeature_rules.chamfer_chain(self.body, top), [top])
        self.assertEqual(defeature_rules.chamfer_chain(self.body, side), [side])
        # a second chamfer of another width on a bottom edge is not part of the top chain
        bottom = next(e for e in self.body.Edges if e.BoundBox.ZMax < 1e-6 and e.Length > 39)
        mixed = self.body.makeChamfer(1, [bottom])
        top_chain = _bevels(mixed)
        grown = defeature_rules.chamfer_chain(mixed, next(i for i in top_chain
                                                           if mixed.Faces[i - 1].CenterOfMass.z > 10))
        self.assertEqual(len(grown), 4)
        self.assertTrue(all(mixed.Faces[i - 1].CenterOfMass.z > 10 for i in grown))

    def test_match_chamfers_still_finds_the_four(self):
        adjacent = defeature_rules._adjacency(self.body)
        self.assertEqual(defeature_rules.match_chamfers(self.body, adjacent, 5.0), self.chain)


if __name__ == "__main__":
    unittest.main()
