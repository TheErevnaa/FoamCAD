# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 fix lane AQ: BUG-4112 (Pad on a sketch's imprint region) and BUG-4115 (the Target line grew with the
selection). Pure halves; runs without FoamCAD."""

import sys
import types
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import commands, options_host  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class ImprintPad4112(unittest.TestCase):
    """BUG-4112 (P13a R117): New Sketch on a face, circle, Close selects the region on 'Body002_Imprint'; Pad on that
    pick was refused as "'Body002_Imprint' is a solid, not a sketch"."""

    def test_an_imprint_stands_for_its_sketch(self):
        sketch = types.SimpleNamespace(Name="Sketch", Shape=types.SimpleNamespace(Solids=[]))
        imprint = types.SimpleNamespace(Name="Body002_Imprint", SourceSketch=sketch,
                                        Shape=types.SimpleNamespace(Solids=[object()]))
        self.assertIs(commands.imprint_source(imprint), sketch)

    def test_other_picks_are_kept(self):
        sketch = types.SimpleNamespace(Name="Sketch", Shape=types.SimpleNamespace(Solids=[]))
        surface = types.SimpleNamespace(Name="Sketch_Surface", SourceSketch=sketch,  # R1-B5 region surface
                                        Shape=types.SimpleNamespace(Solids=[]))
        box = types.SimpleNamespace(Name="Box", Shape=types.SimpleNamespace(Solids=[object()]))
        for obj in (sketch, surface, box):
            self.assertIs(commands.imprint_source(obj), obj)

    def test_pad_uses_it_and_never_takes_the_imprint_face_as_a_limit(self):
        source = (_MODULE / "Gui" / "solid_options.py").read_text(encoding="utf-8")
        block = source[source.index("def _activate("):source.index("def activate_pad(")]
        self.assertIn("base.imprint_source(profile)", block)
        for call in ('_picked(entries, "Face", (profile_name,) + stand_in)',
                     '_picked(entries, "Vertex", (profile_name,) + stand_in)',
                     "_picked_direction(entries, (profile_name,) + stand_in)"):
            self.assertIn(call, block)


class TargetLine4115(unittest.TestCase):
    """BUG-4115 (P13a R307): with 158 objects picked the Pad panel's Target line listed every name, and the fields
    below it moved 130-230 px as the selection changed."""

    def test_few_targets_are_all_named(self):
        self.assertEqual(options_host.target_line(["Box.Face1", "Sketch"]), "Box.Face1 → Sketch")
        self.assertEqual(options_host.target_line([]), "Pick a target")

    def test_an_armed_tool_names_its_pick(self):
        """M7 D-B038-6: Iso Curve armed with nothing picked says "Pick a face" on its Target line."""
        with _STUBS:
            from Gui import toolmode  # noqa: PLC0415
        self.assertEqual(toolmode.armed_ask(toolmode.role_prompt("Iso Curve", (), ("Face",), enter=False)),
                         "Pick a face")
        self.assertEqual(toolmode.armed_ask("Iso Curve — pick a face  ·  Esc to cancel"), "Pick a face")
        self.assertEqual(toolmode.armed_ask("Set the threshold, then Done."), "")

    def test_many_targets_are_capped(self):
        names = ["K%02d" % i for i in range(158)]
        text = options_host.target_line(names)
        self.assertTrue(text.startswith("K00 → K01 → K02 → K03"))
        self.assertIn("+154 more", text)
        self.assertNotIn("K04", text)
        self.assertLess(len(text), 60)

    def test_many_faces_of_one_target_are_capped(self):
        self.assertEqual(options_host.target_subs(["Face1", "Face2"]), "Face1, Face2")
        text = options_host.target_subs(["Face%d" % i for i in range(1, 41)])
        self.assertEqual(text, "Face1, Face2, Face3, Face4, … (+36 more)")


if __name__ == "__main__":
    unittest.main()
