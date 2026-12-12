"""BUG-671: a solid with an OffsetSurface face is exported to STEP as a file that reads back as the model.

The Porsche 911's INT_Dashboard (a Part::Cut with a 3 mm offset of a B-spline face) is written by OCCT's STEP
translator as an offset_surface and read back as an *invalid* solid of 144 million mm3 (the model has 5.6 million):
the facade's read-back check refused the whole-model export. The writer now writes such faces as B-splines
(the mesh volume of the converted solid agrees with the original to 0.1 %). Uses the benchmark fixture; skipped
when it is absent.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_RELATIVE = Path("Plan/artifacts/porsche911-benchmark-20260930/output/P911_normalized.FCStd")
# The programme tree above this checkout, wherever it is (N:\FoamCAD here, C:\N\FoamCAD on ERE-3)
FIXTURE = next((folder / _RELATIVE for folder in Path(__file__).resolve().parents if (folder / _RELATIVE).is_file()),
               _RELATIVE)


@unittest.skipIf(FoamApp is None, native_reason())
@unittest.skipUnless(FIXTURE.is_file(), "the Porsche benchmark fixture is not on this machine")
class OffsetSurfaceExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from foamcad.capability import CapabilityRegistry
        from foamcad.cad import register_all as register_cad
        from foamcad.facade import Facade
        from foamcad.publish.handlers import register_all as register_publish
        from foamcad.revision import RevisionGraph
        from foamcad.semantic import RegionTable
        cls.doc = FoamApp.openDocument(str(FIXTURE))
        cls.facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                            capabilities=CapabilityRegistry.from_csv(), document=cls.doc)
        register_cad(cls.facade)
        register_publish(cls.facade)
        cls.work = tempfile.mkdtemp(prefix="offset_export_")

    @classmethod
    def tearDownClass(cls):
        FoamApp.closeDocument(cls.doc.Name)

    def _export(self, objects):
        from foamcad.facade import Actor, Command, Source
        path = os.path.join(self.work, "offset.step")
        return path, self.facade.execute(Command(
            command_id="DOC.EXPORT.STEP", actor=Actor.USER, source=Source.GUI, expected_revision=self.facade.head,
            idempotency_key=uuid4().hex, params={"path": path, "overwrite": True, "objects": objects}))

    def test_dashboard_exports_and_reads_back_valid(self):
        import Part
        dashboard = self.doc.getObject("INT_Dashboard")
        self.assertIn("OffsetSurface", {type(f.Surface).__name__ for f in dashboard.Shape.Faces})
        before = dashboard.Shape
        path, result = self._export(["INT_Dashboard"])
        self.assertEqual(result.status.value, "COMMITTED", result.message)
        back = Part.read(path)
        self.assertTrue(all(solid.isValid() for solid in back.Solids), "the file reads back as an invalid solid")
        self.assertEqual(len(back.Solids), 1)
        self.assertTrue(dashboard.Shape.isPartner(before), "the model's shape must be put back after the export")
        self.assertIn("OffsetSurface", {type(f.Surface).__name__ for f in dashboard.Shape.Faces})


if __name__ == "__main__":
    unittest.main()
