# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4222 (PLAN-027 audit-8 W3a): a back-to-back Pull of the same face (D21 fold) renamed the body "Pull".

The fold deletes the last Pull node and pushes a new one, which takes the deleted node's name again. The naming
pass saw that name among the objects from before the command, so it neither gave the base its name back nor
named the new node: the body read "Pull" and its base "House original". A node the command deleted and made
again is now new to the naming pass. The fold's message names the body as shown, not "House original".
Run under FoamCADCmd.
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
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for name in tuple(sys.modules):
            if name == 'foamcad' or name.startswith('foamcad.'):
                del sys.modules[name]  # test-hygiene-ok: BUG-132: only a foamcad from another tree
    from foamcad.capability import CapabilityRegistry
    from foamcad.cad import register_all as register_cad
    from foamcad.direct.handlers import register_all as register_direct
    from foamcad.facade import Actor, Command, Facade, Quantity, Source
    from foamcad.revision import RevisionGraph
    from foamcad.semantic import RegionTable


class FoldedPullLabelTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('FoldedPullLabel')
        self.model = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                            capabilities=CapabilityRegistry.from_csv())
        register_cad(self.model)
        register_direct(self.model)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def _pull(self, base, face, distance, key):
        result = self.model.execute(Command('DIRECT.PULL.PLANAR', Actor.USER, Source.GUI, self.model.head, key,
                                            dict(base=base, faces=[face], distance=Quantity(distance, 'mm'),
                                                 result_policy='modify')))
        self.assertTrue(result.succeeded, result.message)
        return result

    def test_fold_keeps_the_body_name(self):
        walls = self.doc.addObject('Part::Box', 'Walls')
        roof = self.doc.addObject('Part::Box', 'Roof')
        roof.Placement.Base = FoamApp.Vector(0, 0, 10)
        house = self.doc.addObject('Part::Fuse', 'House')
        house.Base, house.Tool = walls, roof
        walls.Visibility = roof.Visibility = False
        self.doc.recompute()
        top = next(i for i, f in enumerate(house.Shape.Faces, 1) if f.CenterOfMass.z > 19.9)
        node = self.doc.getObject(self._pull('House', top, 3.0, 'first').created[-1].identifier)
        self.assertEqual((node.Label, house.Label), ('House', 'House original'))
        moved = next(i for i, f in enumerate(node.Shape.Faces, 1) if f.CenterOfMass.z > 22.9)
        again = self._pull(node.Name, moved, 2.0, 'again')
        new = self.doc.getObject(again.created[-1].identifier)
        self.assertAlmostEqual(new.Shape.BoundBox.ZMax, 25.0, places=6)
        self.assertEqual((new.Label, house.Label), ('House', 'House original'))
        self.assertTrue(any('one step of 5 mm on House.' in w for w in again.warnings), again.warnings)


if __name__ == '__main__':
    unittest.main()
