# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3933 (PLAN-027 step 11 lane A): Combine Merge with a Merge gap kept overlapping bodies unfused.

OCCT's fuzzy fuse of K01_box (40x30x20) and a K02_cyl copy (R15 x 40) overlapping it by 4409.65 mm3 returned both
solids, V 52274.33 = Va + Vb, at merge gap 0.5 and 1 mm. The overlapping solids are now fused again exactly.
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
    import Part
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for name in tuple(sys.modules):
            if name == 'foamcad' or name.startswith('foamcad.'):
                del sys.modules[name]  # test-hygiene-ok: BUG-132: only a foamcad from another tree
    from foamcad.cad import fuzzy_boolean


class MergeGapOverlapTests(unittest.TestCase):
    def test_overlapping_bodies_merge_into_one_solid(self):
        box = Part.makeBox(40, 30, 20)
        cyl = Part.makeCylinder(15, 40)  # the CP6 copy: a placed cylinder, box centre (44.5, 15, 10)
        cyl.Placement = FoamApp.Placement(FoamApp.Vector(44.5, 15, -10), FoamApp.Rotation())
        for gap in (0.5, 1.0):
            notes = []
            result = fuzzy_boolean.compute(box, [cyl], "Fuse", gap, False, notes)
            self.assertEqual(len(result.Solids), 1, gap)
            self.assertAlmostEqual(result.Volume, 47864.69, delta=500.0)  # not Va + Vb = 52274.33

    def test_separate_bodies_stay_separate(self):
        box = Part.makeBox(10, 10, 10)
        far = Part.makeBox(10, 10, 10, FoamApp.Vector(50, 0, 0))
        result = fuzzy_boolean.compute(box, [far], "Fuse", 1.0, False)
        self.assertEqual(len(result.Solids), 2)
        self.assertAlmostEqual(result.Volume, 2000.0, places=3)

    def test_an_unmerged_fuzzy_fuse_falls_back(self):
        # the fixture's K02_cyl copy gave 2 solids at gap 1 (not reproducible from a fresh cylinder): a kernel stand-in
        class Kernel:
            def __init__(self, unmerged):
                self.unmerged = unmerged

            def fuse(self, tools, gap=0.0):
                return type("S", (), {"Solids": [1, 2] if gap in self.unmerged else [1], "gap": gap})()

        notes = []
        self.assertEqual(fuzzy_boolean._merged_fuse(Kernel({1.0}), [], 1.0, notes).gap, 0.5)
        self.assertIn("0.5 mm was used", notes[0])
        notes = []
        self.assertEqual(fuzzy_boolean._merged_fuse(Kernel({1.0, 0.5, 0.25}), [], 1.0, notes).gap, 0.0)
        self.assertIn("merged exactly", notes[0])


if __name__ == "__main__":
    unittest.main()
