"""BUG-095 follow-up: the agent STEP handoff judges freeform solids on meshes,
as DOC.EXPORT.STEP does, and keeps the strict BRep check for analytic ones."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.agent import handoff  # noqa: E402
from foamcad.agent.errors import CadApiError  # noqa: E402
from test_step_freeform_readback_native import trimmed_blade  # noqa: E402


@unittest.skipIf(FoamApp is None, native_reason())
class HandoffFreeformTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("HandoffFreeform")
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def add(self, name, shape):
        obj = self.doc.addObject("Part::Feature", name)
        obj.Shape = shape
        return obj

    def written_as(self, shape):
        """Make the handoff write `shape` instead of the model."""
        return mock.patch("foamcad.publish.handlers.write_xcaf",
                          lambda objects, path: shape.exportStep(path))

    def test_freeform_prop_round_trips(self):
        import Part
        prop = self.add("Prop", trimmed_blade())
        path = os.path.join(self.dir, "probe.step")
        prop.Shape.exportStep(path)
        drift = abs(Part.read(path).Volume - prop.Shape.Volume)
        self.assertGreater(drift, prop.Shape.Volume * 2e-6,
                           "fixture no longer shows the BRep integral drift")
        result = handoff.export_step([prop], self.dir)
        self.assertTrue(result["roundtrip_verified"])
        sidecar = json.loads(Path(self.dir, "model.step.json").read_text(encoding="utf-8"))
        self.assertEqual(sidecar["roundtrip_volume_method"], "mesh")

    def test_wrong_freeform_file_is_still_refused(self):
        prop = self.add("Prop", trimmed_blade())
        wrong = prop.Shape.copy()
        wrong.scale(1.02)  # 6 % more volume
        with self.written_as(wrong), self.assertRaisesRegex(CadApiError, "volume drift"):
            handoff.export_step([prop], self.dir)
        self.assertFalse(Path(self.dir, "model.step").exists())

    def test_analytic_part_keeps_the_strict_check(self):
        import Part
        box = self.add("Box", Part.makeBox(10, 10, 10))
        with self.written_as(Part.makeBox(10, 10, 10.01)), \
                self.assertRaisesRegex(CadApiError, "volume drift"):  # 0.1 %: a mesh would pass it
            handoff.export_step([box], self.dir)
        result = handoff.export_step([box], self.dir)
        sidecar = json.loads(Path(self.dir, "model.step.json").read_text(encoding="utf-8"))
        self.assertTrue(result["roundtrip_verified"])
        self.assertEqual(sidecar["roundtrip_volume_method"], "brep")


if __name__ == "__main__":
    unittest.main()
