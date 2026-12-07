"""BUG-090: CAD.SHELL with no open face makes a closed hollow skin, not a refusal."""
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source, Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402


@unittest.skipIf(FoamApp is None, native_reason())
class NativeClosedShellTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('ClosedShellTest')
        self.doc.UndoMode = 1
        box = self.doc.addObject('Part::Box', 'Block')
        box.Length, box.Width, box.Height = 40, 30, 20
        sphere = self.doc.addObject('Part::Sphere', 'Ball')
        sphere.Radius = 25
        self.doc.recompute()
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def shell(self, base, t, **kw):
        return self.facade.execute(Command('CAD.SHELL', Actor.USER, Source.GUI, self.facade.head, uuid4().hex,
                                           {'base': base, 'thickness': Quantity(t, 'mm'), 'name': 'Skin', **kw}))

    def test_box_inward_closed_shell_has_cavity(self):
        result = self.shell('Block', 2)
        self.assertTrue(result.succeeded, result.message)
        skin = self.doc.getObject('Skin')
        self.assertEqual(len(skin.Shape.Solids), 1)
        self.assertEqual(len(skin.Shape.Solids[0].Shells), 2)   # outer wall + cavity
        self.assertAlmostEqual(skin.Shape.Volume, 40 * 30 * 20 - 36 * 26 * 16, places=3)
        self.assertTrue(skin.Shape.isValid())

    def test_curved_solid_outward_closed_shell(self):
        import math
        result = self.shell('Ball', 1.5, inward=False)
        self.assertTrue(result.succeeded, result.message)
        v = 4 / 3 * math.pi * (26.5 ** 3 - 25 ** 3)
        self.assertAlmostEqual(self.doc.getObject('Skin').Shape.Volume, v, delta=v * 1e-4)

    def test_failure_leaves_model_intact(self):
        head = self.facade.head
        result = self.shell('Block', 16)   # wall thicker than the half-height: nothing left inside
        self.assertFalse(result.succeeded)
        self.assertEqual(self.facade.head, head)
        self.assertIsNone(self.doc.getObject('Skin'))
        self.assertIsNone(self.doc.getObject('Skin_Offset'))


if __name__ == '__main__':
    unittest.main()
