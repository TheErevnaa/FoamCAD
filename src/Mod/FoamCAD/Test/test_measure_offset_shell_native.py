"""BUG-167: CAD.MEASURE on an inward shell whose faces include offset surfaces.

The Porsche benchmark's dashboard (INT_Dash_Notched shelled 3 mm inward):
Plane, B-spline and offset faces. The BUG-133 volume helper converted the
whole shape to NURBS first, which raised an access violation, so MEASURE
rolled back and the benchmark's interior module stopped. The wall is thin and
closed, so half its area x 3 mm is a check of the measured volume; the GProp
`Shape.Volume` is about 25 % low on this shape.

The benchmark file is copied first; the Plan artifact is never opened in place.
"""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
from _layout import plan_path  # noqa: E402  (BUG-239: FOAMCAD_PLAN_DIR)
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source, Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402

_PORSCHE = Path("Plan/artifacts/porsche911-benchmark-20260930/output/P911_prestyle.FCStd")


def _benchmark_file():
    return plan_path(_PORSCHE)


@unittest.skipIf(FoamApp is None, native_reason())
class MeasureOffsetShellTests(unittest.TestCase):
    def test_shelled_dashboard_measures_its_wall(self):
        source = _benchmark_file()
        if source is None:
            self.skipTest("Porsche benchmark file not in this checkout")
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        doc = FoamApp.openDocument(str(shutil.copy(source, Path(folder) / "p911.FCStd")))
        self.addCleanup(FoamApp.closeDocument, doc.Name)
        facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv())
        register_all(facade)

        def run(op, **params):
            return facade.execute(Command(op, Actor.USER, Source.GUI, facade.head, uuid4().hex, params))

        shelled = run("CAD.SHELL", base="INT_Dash_Notched", thickness=Quantity(3.0, "mm"),
                      inward=True, name="Dash")
        self.assertTrue(shelled.succeeded, shelled.message)
        shape = doc.getObject("Dash").Shape
        self.assertIn("OffsetSurface", {type(f.Surface).__name__ for f in shape.Faces})
        measured = run("CAD.MEASURE", target="Dash")
        self.assertTrue(measured.succeeded, measured.message)
        volume = next(a.payload for a in measured.artifacts if a.kind == "measurement")["volume_mm3"]
        wall = shape.Area / 2 * 3.0
        print(f"measured {volume:.0f} mm^3, half area x t {wall:.0f} mm^3, GProp {shape.Volume:.0f} mm^3")
        self.assertAlmostEqual(volume, wall, delta=0.002 * wall)


if __name__ == "__main__":
    unittest.main()
