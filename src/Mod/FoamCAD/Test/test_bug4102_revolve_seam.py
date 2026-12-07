# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4102 / BUG-4103: after a sketch is revolved (or padded) its derived region surface (Sketch_Surface, Draw's
pull target) is hidden with the sketch. Left shown, the flat face lay in the revolve's seam plane inside the solid:
its outline was drawn as a line down the hub wall, across the top ring and the flange, and a hole cut through that
plane showed the grey face as a wedge. Seam edges of periodic faces are no longer drawn (DisplayMesh.cpp).
Plain CPython with stand-ins; the real kernel is in bug4102_revolve_seam_check.py, the GUI in
bug4102_revolve_seam_gui_check.py."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import region_surfaces as sketch_surface  # noqa: E402  (no FoamApp needed)

DOC = types.SimpleNamespace(Name="Doc")


class Obj:
    def __init__(self, name, type_id="Part::FeaturePython", visible=True, **links):
        self.Name, self.TypeId, self.Visibility, self.Document = name, type_id, visible, DOC
        self.InList = []
        for key, value in links.items():
            setattr(self, key, value)


def sketch_with(*users):
    sketch = Obj("Sketch", "Sketcher::SketchObject", visible=False)
    sketch.InList = list(users)
    return sketch


class HideRegionSurfaces(unittest.TestCase):
    def test_hides_the_shown_region_surface_of_the_sketch(self):
        sketch = sketch_with()
        surface = Obj("Sketch_Surface", SourceSketch=sketch)
        sketch.InList = [surface, Obj("Revolution", "PartDesign::Revolution")]
        self.assertEqual(sketch_surface.hide_region_surfaces(sketch), ["Sketch_Surface"])
        self.assertFalse(surface.Visibility)

    def test_leaves_an_imprint_and_other_sketches_surfaces_alone(self):
        sketch = sketch_with()
        other = Obj("Other", "Sketcher::SketchObject")
        imprint = Obj("Box_Imprint", SourceSketch=sketch, Base=Obj("Box", "Part::Box"))
        foreign = Obj("Other_Surface", SourceSketch=other)
        sketch.InList = [imprint, foreign]
        self.assertEqual(sketch_surface.hide_region_surfaces(sketch), [])
        self.assertTrue(imprint.Visibility and foreign.Visibility)

    def test_an_already_hidden_surface_is_not_reported(self):
        sketch = sketch_with()
        sketch.InList = [Obj("Sketch_Surface", visible=False, SourceSketch=sketch)]
        self.assertEqual(sketch_surface.hide_region_surfaces(sketch), [])

    def test_a_non_sketch_operand_has_none(self):
        self.assertEqual(sketch_surface.hide_region_surfaces(Obj("Box", "Part::Box")), [])


class ConsumedRegionSurfaces(unittest.TestCase):
    def doc(self, *users, visible=True):
        sketch = sketch_with()
        surface = Obj("Sketch_Surface", visible=visible, SourceSketch=sketch)
        sketch.InList = [surface, *users]
        return types.SimpleNamespace(Objects=[sketch, surface, *users]), surface

    def test_a_revolved_sketchs_shown_surface_is_found(self):
        doc, surface = self.doc(Obj("Body", "PartDesign::Body"), Obj("Revolution", "PartDesign::Revolution"))
        self.assertEqual(sketch_surface.consumed_region_surfaces(doc), [surface])

    def test_a_sketch_only_in_its_body_keeps_its_pull_target(self):
        doc, _surface = self.doc(Obj("Body", "PartDesign::Body"))
        self.assertEqual(sketch_surface.consumed_region_surfaces(doc), [])

    def test_a_sketch_with_no_feature_keeps_its_pull_target(self):
        doc, _surface = self.doc()
        self.assertEqual(sketch_surface.consumed_region_surfaces(doc), [])

    def test_a_hidden_surface_is_not_listed(self):
        doc, _surface = self.doc(Obj("Pad", "PartDesign::Pad"), visible=False)
        self.assertEqual(sketch_surface.consumed_region_surfaces(doc), [])


class Wiring(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[1]

    def text(self, relative):
        return (self.ROOT / relative).read_text(encoding="utf-8")

    def test_part_and_body_features_hide_the_surface(self):
        self.assertIn("hide_region_surfaces(operand)", self.text("foamcad/cad/handlers.py"))
        self.assertIn("hide_region_surfaces(profile)", self.text("foamcad/cad/partdesign.py"))

    def test_an_opened_model_hides_a_consumed_surface(self):
        source = self.text("Gui/open_session.py")
        self.assertIn("AFTER_OPEN.append(hide_consumed_region_surfaces)", source)

    def test_display_mesh_cuts_seam_edges_to_zero_length(self):
        # BUG-4124: a one-point slot crashed Coin picks; the seam slot is its first point twice
        source = (self.ROOT.parents[1] / "Mod" / "Part" / "App" / "DisplayMesh.cpp").read_text(encoding="utf-8")
        self.assertIn("BRep_Tool::IsClosed(aEdge, TopoDS::Face(it.Value()))", source)
        self.assertIn("seam ? indices.Lower() : indices.Upper()", source)
        self.assertIn("lineSetMap[edgeIndex].push_back(lineSetMap[edgeIndex].back());  // BUG-4124", source)


if __name__ == "__main__":
    unittest.main()
