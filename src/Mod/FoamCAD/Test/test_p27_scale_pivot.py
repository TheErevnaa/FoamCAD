# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3723 / owner decision D18 (SolidWorks parity): Scale's fixed point.

The panel shows "Scale about" in view with four choices: Centroid (the default, the facade's centre_of_mass),
Origin, Coordinate system (a picked datum coordinate system: its origin, per-axis factors along its axes) and
Anchor point (a picked vertex or point, or typed x, y, z). The GUI always writes `about` explicitly; MCP keeps
'origin' as its default. D2's "bounding box centre" is gone from the GUI list (the facade keeps the value).
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

import types  # noqa: E402
from types import SimpleNamespace  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_APP.Console = SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                               PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_APP.addDocumentObserver = lambda *_: None
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import solid_feature_params as sp  # noqa: E402
    from Gui.options_host import FieldError  # noqa: E402
    from foamcad.cad.units import UnitError, to_mm  # noqa: E402
    from foamcad.facade.envelope import Quantity  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

BASE = {"factor": 2.0, "factors": "", "copy": False, "name": "", "frame": "", "anchor": (0.0, 0.0, 0.0)}


class ScaleAbout(unittest.TestCase):
    def test_every_choice_centroid_first(self):
        self.assertEqual(sp.SCALE_ABOUT,
                         ("Centroid", "Bounding box centre", "Origin", "Coordinate system", "Anchor point"))

    def test_panel_field_is_in_view_with_its_picks(self):
        text = (MODULE / "Gui" / "commands_solid_features.py").read_text(encoding="utf-8")
        block = text[text.index("class Scale(_FeatureTool):"):text.index("class SplitLine(")]
        field = re.search(r'OptionField\("about".*?\)\s*,\s*\n', block, re.S).group(0)
        self.assertIn('"Scale about"', field)
        self.assertIn("sp.SCALE_ABOUT", field)
        self.assertNotIn('group="More"', field)

        self.assertIn('OptionField("frame", "Coordinate system", "pick"', block)
        self.assertIn('OptionField("anchor", "Anchor point", "pick", (0.0, 0.0, 0.0), kinds=("Point",)', block)

    def test_each_choice_is_written_explicitly(self):
        def about(**values):
            return sp.scale_params(dict(BASE, **values), ["A"])["about"]

        self.assertEqual(about(about="Centroid"), "centre_of_mass")
        self.assertEqual(about(), "centre_of_mass")
        self.assertEqual(about(about="Bounding box centre"), "bounding_box_centre")  # BUG-4789
        self.assertEqual(about(about="Origin"), "origin")
        self.assertEqual(about(about="Coordinate system", frame="LCS001"), "LCS001")
        self.assertEqual(about(about="Coordinate system", frame="LCS001.X_Axis"), "LCS001")
        self.assertEqual(about(about="Anchor point", anchor=(10.0, -2.5, 3.0)),
                         [Quantity(10.0, "mm"), Quantity(-2.5, "mm"), Quantity(3.0, "mm")])
        self.assertEqual(about(about="Anchor point", anchor="Box.Vertex3"), "Box.Vertex3")

    def test_typed_anchor_point_is_in_mm_for_the_op(self):
        """BUG-4074 (R316): the typed Anchor point went out as bare floats; CAD.SCALE reads each coordinate with
        to_mm, which refuses a unit-bare value, so Done was refused with a float-vs-Quantity error."""
        point = sp.scale_params(dict(BASE, about="Anchor point", anchor=(10.0, -2.5, 3.0)), ["A"])["about"]
        self.assertEqual([to_mm(c) for c in point], [10.0, -2.5, 3.0])
        with self.assertRaises(UnitError):
            to_mm(10.0)  # what the panel sent before the fix
        typed = sp.scale_params(dict(BASE, about="Anchor point", anchor=(Quantity(1.0, "cm"), 0.0, 0.0)), ["A"])
        self.assertEqual(to_mm(typed["about"][0]), 10.0)  # a value that already carries its unit is kept

    def test_empty_coordinate_system_is_refused_beside_its_box(self):
        with self.assertRaises(FieldError) as caught:
            sp.scale_params(dict(BASE, about="Coordinate system"), ["A"])
        self.assertEqual(caught.exception.field, "frame")

    def test_facade_takes_a_coordinate_system(self):
        source = (MODULE / "foamcad" / "cad" / "scale_feature.py").read_text(encoding="utf-8")
        self.assertIn('"coordinate_system", frame', source)
        self.assertIn("to_frame.multiply(scale).multiply(to_frame.inverse())", source)
        spec = (MODULE / "foamcad" / "facade" / "param_spec.py").read_text(encoding="utf-8")
        block = spec[spec.index("    'CAD.SCALE': {"):]
        self.assertIn("DOTTED,\n                         OBJECT)", block[:600])
        self.assertIn("default=\"'origin'\"", block[:900])


if __name__ == "__main__":
    unittest.main()
