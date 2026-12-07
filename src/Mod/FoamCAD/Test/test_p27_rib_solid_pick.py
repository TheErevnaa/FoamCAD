# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3853: Rib showed 'Hole004' as the solid (the picked face belongs to the Body's tip feature) and refused a
closed profile without saying what to use instead.

The Solid box now names the Body when the pick is its tip; the panel and the refusal both point a closed outline
to Pull (or Pad). The open-profile contract stays (SolidWorks' rib is the same; height comes from the profile,
a gusset is an open diagonal line).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

import types  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.ActiveDocument = None
_APP.Console = SimpleNamespace(PrintLog=lambda *_: None, PrintWarning=lambda *_: None,
                               PrintMessage=lambda *_: None, PrintError=lambda *_: None)
_APP.addDocumentObserver = lambda *_: None
_STUBS = ModuleStubs({"FoamApp": _APP, "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import commands_solid_features as features  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _obj(name, parent=None, type_id="PartDesign::Hole"):
    return SimpleNamespace(Name=name, TypeId=type_id, getParentGeoFeatureGroup=lambda: parent)


class RibSolidPick(unittest.TestCase):
    def test_tip_feature_stands_for_its_body(self):
        body = SimpleNamespace(Name="Body001", TypeId="PartDesign::Body", Tip=None)
        tip = _obj("Hole004", body)
        body.Tip = tip
        self.assertEqual(features.solid_pick_name(tip), "Body001")

    def test_other_features_and_parts_keep_their_name(self):
        body = SimpleNamespace(Name="Body001", TypeId="PartDesign::Body", Tip=None)
        self.assertEqual(features.solid_pick_name(_obj("Pad", body)), "Pad")
        self.assertEqual(features.solid_pick_name(_obj("Box", None, "Part::Box")), "Box")

    def test_closed_profile_points_to_pull(self):
        self.assertIn("Pull its sketch region", features.Rib.instructions)
        rib = (MODULE / "foamcad" / "cad" / "rib.py").read_text(encoding="utf-8")
        self.assertIn("Pull its sketch region (or Pad it)", rib)
        self.assertNotIn("(a closed outline is a pad)", rib)

    def test_panel_uses_the_body_name(self):
        text = (MODULE / "Gui" / "commands_solid_features.py").read_text(encoding="utf-8")
        block = text[text.index("class Rib(_FeatureTool):"):text.index("class Thread(")]
        self.assertIn("solid_pick_name(solids[0])", block)


if __name__ == "__main__":
    unittest.main()
