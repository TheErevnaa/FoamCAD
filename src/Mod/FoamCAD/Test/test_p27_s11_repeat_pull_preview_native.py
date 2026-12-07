# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4220 (PLAN-027 audit-8 W3a): a second Pull of the face the last Pull moved, previewed on a scoped copy.

D21 folds that Pull into the last one: the picked Pull node is removed and one Pull of the summed distance is
pushed on the node's own base. On a scoped preview copy the new node takes another name, so the preview's
partition read the picked node by name, got None and stopped with "'NoneType' object has no attribute
'Placement'" (an INTERNAL_FAILURE: "FoamCAD hit an internal error"). The preview now reads the new node's base.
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
    from foamcad.facade import Actor, Command, Facade, LifecycleState, Quantity, Source
    from foamcad.facade.preview import geometry_preview
    from foamcad.revision import RevisionGraph
    from foamcad.semantic import RegionTable


class RepeatPullPreviewTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('RepeatPullPreview')
        self.model = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                            capabilities=CapabilityRegistry.from_csv())
        register_cad(self.model)
        register_direct(self.model)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def _command(self, base, face, distance, key):
        return Command('DIRECT.PULL.PLANAR', Actor.USER, Source.GUI, self.model.head, key,
                       dict(base=base, faces=[face], distance=Quantity(distance, 'mm'), result_policy='modify'))

    def test_scoped_preview_of_a_folded_pull(self):
        box = self.doc.addObject('Part::Box', 'Camera')
        box.Length, box.Width, box.Height = 34, 54, 36
        box.Placement.Base = FoamApp.Vector(84, -27, 18)
        other = self.doc.addObject('Part::Box', 'Battery')
        other.Placement.Base = FoamApp.Vector(-200, 0, 0)
        self.doc.recompute()
        top = next(i for i, f in enumerate(other.Shape.Faces, 1) if f.CenterOfMass.z > 9.9)
        self.assertTrue(self.model.execute(self._command('Battery', top, 2.0, 'other')).succeeded)
        right = next(i for i, f in enumerate(box.Shape.Faces, 1) if f.CenterOfMass.x > 117.9)
        first = self.model.execute(self._command('Camera', right, 1.5, 'first'))
        self.assertTrue(first.succeeded, first.message)
        node = self.doc.getObject(first.created[-1].identifier)
        self.assertEqual(node.Name, 'Pull001')  # the copy below has no 'Pull', so the folded pull is named apart
        moved = next(i for i, f in enumerate(node.Shape.Faces, 1) if f.CenterOfMass.x > 119.4)
        result = geometry_preview(self.model, self._command(node.Name, moved, 2.0, 'again'),
                                  scope={'Camera', node.Name})
        self.assertIs(result.status, LifecycleState.PLANNED, result.message)
        added = sum(abs(a.payload['volume']) for a in result.artifacts
                    if a.payload.get('role') == 'added' and a.payload.get('volume') is not None)
        self.assertAlmostEqual(added, 1944.0 * 2.0, delta=1.0)
        self.assertIsNotNone(self.doc.getObject(node.Name))  # the live document is untouched


if __name__ == '__main__':
    unittest.main()
