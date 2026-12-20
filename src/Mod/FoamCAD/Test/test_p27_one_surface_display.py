"""BUG-3761: the curvature capture looked the same as the zebra capture.

The tester ran Curvature (CAD.CURVATURE, numbers in Inspect) while Zebra Stripes was still on, and Curvature
Map put its colours under the zebra shader. Now Curvature Map takes a kept zebra display off and Zebra takes a
kept curvature map off (one surface analysis display at a time), and the Curvature tooltip says it draws nothing.
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import curvature_map, zebra  # noqa: E402


class _Display:
    def __init__(self, *args, **kwargs):
        self.removed = False

    def remove(self):
        self.removed = True

    def mesh_rebuilt(self, obj):
        return False


class OneSurfaceDisplay(unittest.TestCase):
    def setUp(self):
        self.doc = SimpleNamespace(Name="P27D2Doc")
        for module in (zebra, curvature_map):
            self.addCleanup(module.clear, self.doc.Name)
        patches = (mock.patch.object(zebra, "ZebraDisplay", _Display),
                   mock.patch.object(curvature_map, "CurvatureDisplay", _Display),
                   mock.patch.object(zebra._fh, "watch_mesh_objects"), mock.patch.object(zebra._fh, "unwatch_mesh"),
                   mock.patch.object(curvature_map._fh, "watch_mesh_objects"),
                   mock.patch.object(curvature_map._fh, "unwatch_mesh"))
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_curvature_map_takes_zebra_off(self):
        stripes = zebra.show(self.doc, None, [])
        curvature_map.show(self.doc, [])
        self.assertTrue(stripes.removed)
        self.assertIsNone(zebra.kept(self.doc.Name))
        self.assertIsNotNone(curvature_map.kept(self.doc.Name))

    def test_zebra_takes_curvature_map_off(self):
        colours = curvature_map.show(self.doc, [])
        zebra.show(self.doc, None, [])
        self.assertTrue(colours.removed)
        self.assertIsNone(curvature_map.kept(self.doc.Name))

    def test_curvature_tooltip_says_it_draws_nothing(self):
        text = (Path(__file__).resolve().parents[1] / "Gui" / "commands_gp7.py").read_text(encoding="utf-8")
        self.assertIn("It draws nothing on the model; Curvature Map colours the faces.", text)


if __name__ == "__main__":
    unittest.main()
