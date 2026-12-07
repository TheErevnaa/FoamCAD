"""Guard against discarding independent geometry during planar Pull."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason

if native_foamcad() is None:
    def setUpModule():  # a SkipTest raised at import escapes `python -m unittest Test.test_pull_mixed_compound_native`
        raise unittest.SkipTest(native_reason())
else:

    import FoamApp
    import Part

    # Purge only a foamcad imported from elsewhere (e.g. build/release under
    # FoamCADCmd). Purging this tree's own copy mid-collection left modules
    # loaded earlier holding the old classes while later imports got new ones
    # (BUG-132: `QueryStatus.ANSWERED is not QueryStatus.ANSWERED`).
    _loaded = sys.modules.get("foamcad")
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / "foamcad":
        for name in tuple(sys.modules):
            if name == "foamcad" or name.startswith("foamcad."):
                del sys.modules[name]  # test-hygiene-ok: BUG-132: only when a foamcad from another tree (the build, under FoamCADCmd) is loaded
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from foamcad.direct.stack import DirectEditError, compute_pull_planar


class PullMixedCompoundTests(unittest.TestCase):
    def test_independent_surface_is_not_silently_discarded(self):
        box = Part.makeBox(10, 10, 10)
        wire = Part.makePolygon([
            FoamApp.Vector(20, 0, 0), FoamApp.Vector(25, 0, 0),
            FoamApp.Vector(25, 5, 0), FoamApp.Vector(20, 5, 0),
            FoamApp.Vector(20, 0, 0),
        ])
        surface = Part.Face(wire)
        compound = Part.makeCompound([box, surface])
        self.assertEqual(len(compound.Solids), 1)
        self.assertEqual(len(compound.Faces), len(box.Faces) + 1)

        with self.assertRaisesRegex(DirectEditError, "independent|unsupported|surface"):
            compute_pull_planar(compound, ["Face6"], 2.0)
        self.assertEqual(len(compound.Faces), len(box.Faces) + 1)
        self.assertTrue(compound.isValid())


if __name__ == "__main__":
    unittest.main()
