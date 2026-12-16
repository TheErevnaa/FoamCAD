# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4711 (plain CPython): Extrude Region was greyed right after Leave Sketch or Close. Both leave the face of the
sketch's surface (`Sketch_Surface`) selected, and the command only took a selected sketch or the one in edit. Now
the selected region's own sketch (the surface's SourceSketch) is the target."""
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _module_stubs import patch_modules  # noqa: E402


def sketch(name="Sketch"):
    return types.SimpleNamespace(Name=name, TypeId="Sketcher::SketchObject")


def surface(source, solids=()):
    return types.SimpleNamespace(Name="Sketch_Surface", TypeId="Part::Feature", SourceSketch=source,
                                 Shape=types.SimpleNamespace(Solids=list(solids)))


class ExtrudeRegionPick(unittest.TestCase):
    def setUp(self):
        self.gui = types.ModuleType("FoamGui")
        self.gui.Selection = mock.Mock()
        self.gui.activeDocument = lambda: None
        commands = types.ModuleType("Gui.commands")
        commands._FoamCADCommand = type("_FoamCADCommand", (), {"IsActive": lambda self: True})
        self.patch = patch_modules({"FoamGui": self.gui, "Gui.commands": commands})
        self.patch.start()
        sys.modules.pop("Gui.commands_sketch", None)
        self.module = importlib.import_module("Gui.commands_sketch")
        sys.modules.pop("Gui.commands_sketch", None)

    def tearDown(self):
        self.patch.stop()

    def test_a_sketch_surface_is_a_region_of_its_sketch(self):
        source = sketch()
        self.assertIs(self.module.region_sketch(surface(source)), source)

    def test_other_picks_are_not_regions(self):
        box = types.SimpleNamespace(Name="Box", TypeId="Part::Box", Shape=types.SimpleNamespace(Solids=[1]))
        self.assertIsNone(self.module.region_sketch(box))                          # no source sketch
        self.assertIsNone(self.module.region_sketch(surface(None)))               # the link is empty
        self.assertIsNone(self.module.region_sketch(surface(box)))                # not a sketch
        self.assertIsNone(self.module.region_sketch(surface(sketch(), [1])))      # a solid made from a sketch

    def test_the_button_is_live_on_the_face_leave_sketch_selects(self):
        source = sketch()
        self.gui.Selection.getSelection.return_value = [surface(source)]
        self.assertIs(self.module.extrude_target(), source)
        self.assertTrue(self.module.SketchExtrudeRegion().IsActive())

    def test_a_selected_sketch_still_wins_and_nothing_selected_stays_greyed(self):
        first = sketch("Sketch001")
        self.gui.Selection.getSelection.return_value = [surface(sketch()), first]
        self.assertIs(self.module.extrude_target(), first)
        self.gui.Selection.getSelection.return_value = []
        self.assertIsNone(self.module.extrude_target())
        self.assertFalse(self.module.SketchExtrudeRegion().IsActive())


if __name__ == "__main__":
    unittest.main()
