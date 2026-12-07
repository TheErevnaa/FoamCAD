"""Native Pull regression for regions imprinted by an attached sketch."""
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

if native_foamcad() is None:
    def setUpModule():  # a SkipTest raised at import escapes `python -m unittest Test.test_pull_imprint_native`
        raise unittest.SkipTest(native_reason())
else:

    import FoamApp
    import Part
    import BOPTools.SplitAPI as SplitAPI

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    # Purge only a foamcad imported from elsewhere (e.g. build/release under
    # FoamCADCmd). Purging this tree's own copy mid-collection left modules
    # loaded earlier holding the old classes while later imports got new ones
    # (BUG-132: `QueryStatus.ANSWERED is not QueryStatus.ANSWERED`).
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for name in tuple(sys.modules):
            if name == 'foamcad' or name.startswith('foamcad.'):
                del sys.modules[name]  # test-hygiene-ok: BUG-132: only when a foamcad from another tree (the build, under FoamCADCmd) is loaded
    from foamcad.direct import pull_result, stack  # noqa: E402


class ImprintedPullTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('ImprintedPull')
        self.doc.UndoMode = 1

    def tearDown(self):
        if self.doc.Name in FoamApp.listDocuments():
            FoamApp.closeDocument(self.doc.Name)

    def imprint(self, profile):
        v = FoamApp.Vector
        base = self.doc.addObject('Part::Feature', 'Block')
        base.Shape = Part.makeBox(50, 40, 25)
        if profile == 'rectangle':
            wire = Part.makePolygon([v(10, 10, 25), v(20, 10, 25),
                                     v(20, 20, 25), v(10, 20, 25), v(10, 10, 25)])
            area = 100.0
        else:
            wire = Part.Wire([Part.makeCircle(5, v(15, 15, 25))])
            area = 25 * math.pi
        source = self.doc.addObject('Part::Feature', 'Block_Imprint')
        source.Shape = SplitAPI.booleanFragments([base.Shape, wire], 'Standard')
        self.assertTrue(source.Shape.isValid())
        self.assertEqual(len(source.Shape.Solids), 1)
        self.assertEqual(len(source.Shape.Faces), 7)
        face_number = next(i for i, face in enumerate(source.Shape.Faces, 1)
                           if abs(face.Area - area) < 1e-5 and face.CenterOfMass.z > 24.9)
        return source, face_number, area

    def test_modify_and_policies_on_both_imprinted_profiles(self):
        for profile in ('rectangle', 'circle'):
            with self.subTest(profile=profile):
                source, face_number, area = self.imprint(profile)
                ref = f'Face{face_number}'
                added = stack.compute_pull_planar(source.Shape, [ref], 5)
                self.assertTrue(added.isValid())
                self.assertEqual(len(added.Solids), 1)
                self.assertAlmostEqual(added.Volume, 50000 + area * 5)
                cut = stack.compute_pull_planar(source.Shape, [ref], -5)
                self.assertTrue(cut.isValid())
                self.assertAlmostEqual(cut.Volume, 50000 - area * 5)
                for policy in ('join', 'cut', 'new_body', 'new_component'):
                    for distance in (5, -5):
                        with self.subTest(policy=policy, distance=distance):
                            target = source if policy in ('join', 'cut') else None
                            if (policy == 'join' and distance < 0) or (policy == 'cut' and distance > 0):
                                # BUG-3857 (5731f48c74): the refusal names the Result that would change material
                                with self.assertRaisesRegex(ValueError, 'Pull (adds|removes) nothing'):
                                    pull_result.compute(source, [ref], [], distance, policy, target)
                                continue
                            result = pull_result.compute(source, [ref], [], distance, policy, target)
                            self.assertTrue(result.isValid())
                            self.assertEqual(len(result.Solids), 1)
                            expected = (50000 + area * 5 if policy == 'join' else
                                        50000 - area * 5 if policy == 'cut' else area * 5)
                            self.assertAlmostEqual(abs(result.Volume), expected)
                self.doc.removeObject(source.Name)
                self.doc.removeObject('Block')

    def test_imprinted_modify_recomputes_and_reopens_with_face_link(self):
        source, face_number, _ = self.imprint('rectangle')
        ref = f'Face{face_number}'
        self.doc.openTransaction('Pull imprinted region')
        edit = stack.create(self.doc, source, stack.KIND_PULL_PLANAR, [ref], 5)
        self.doc.recompute()
        self.doc.commitTransaction()
        self.assertTrue(edit.Shape.isValid())
        self.assertAlmostEqual(edit.Shape.Volume, 50500)
        self.assertEqual(edit.Base.Name, source.Name)
        self.assertEqual(list(edit.Targets), [ref])
        edit_name = edit.Name
        self.doc.undo()
        self.assertIsNone(self.doc.getObject(edit_name))
        self.assertTrue(self.doc.getObject(source.Name).Shape.isValid())
        self.doc.redo()
        self.assertAlmostEqual(self.doc.getObject(edit_name).Shape.Volume, 50500)
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'Imprinted.FCStd')
            step_path = str(Path(folder) / 'Imprinted.step')
            Part.export([self.doc.getObject(edit_name)], step_path)
            step = Part.read(step_path)
            self.assertTrue(step.isValid())
            self.assertEqual(len(step.Solids), 1)
            self.assertAlmostEqual(step.Volume, 50500, places=4)
            self.doc.saveAs(path)
            FoamApp.closeDocument(self.doc.Name)
            self.doc = FoamApp.openDocument(path)
            restored = self.doc.getObject(edit_name)
            self.assertTrue(restored.Shape.isValid())
            self.assertAlmostEqual(restored.Shape.Volume, 50500)
            restored.Distance = 6
            self.doc.recompute()
            self.assertAlmostEqual(restored.Shape.Volume, 50600)

    def test_unsupported_or_unchanged_modify_refuses_before_feature_creation(self):
        source, face_number, _ = self.imprint('rectangle')
        ref = f'Face{face_number}'
        with self.assertRaisesRegex(stack.DirectEditError, 'nonzero'):
            stack.precheck(stack.KIND_PULL_PLANAR, source.Shape, [ref], 0, {})
        two_solids = Part.makeCompound([Part.makeBox(10, 10, 10),
                                        Part.makeBox(10, 10, 10, FoamApp.Vector(20, 0, 0))])
        # BUG-3782: two separate solids are no longer refused; the picked face's solid is pulled, the other kept
        pulled = stack.compute_pull_planar(two_solids, ['Face6'], 5)
        self.assertEqual(len(pulled.Solids), 2)
        self.assertAlmostEqual(pulled.Volume, 2500)


if __name__ == '__main__':
    unittest.main()
