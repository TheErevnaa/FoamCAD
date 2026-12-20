# SPDX-License-Identifier: LGPL-2.1-or-later
"""D6 (wave D) native checks: part properties, rename/comment, feature reorder, rebind, design table.

Runs under FoamCADCmd (run_checks --filter test_d6_native).
"""
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad.handlers import _all_handlers  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


def make_facade(doc, *ops):
    """A facade with only ``ops`` registered, so a neighbour's half-finished op cannot break these."""
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    handlers = _all_handlers()
    for op in ops:
        facade.register(op, handlers[op])
    return facade


def run(facade, op, **params):
    return facade.execute(Command(op, Actor.USER, Source.GUI, facade.head, uuid4().hex, params))


@unittest.skipIf(FoamApp is None, native_reason())
class PartPropertiesNative(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("D6Props")
        self.doc.UndoMode = 1
        self.box = self.doc.addObject("Part::Box", "Block")
        self.box.Length = self.box.Width = self.box.Height = 10
        self.doc.recompute()
        self.facade = make_facade(self.doc, "CAD.PART.PROPERTIES.SET")

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def payload(self, result):
        return next(a.payload for a in result.artifacts if a.kind == "assembly_operation")

    def test_library_material_sets_name_density_and_mass(self):
        result = run(self.facade, "CAD.PART.PROPERTIES.SET", objects=["Block"], material="Steel")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.box.FoamCADMaterial, "Steel")
        self.assertAlmostEqual(self.box.FoamCADDensity, 7850.0, delta=100.0)
        row = self.payload(result)["parts"][0]
        self.assertAlmostEqual(row["mass_kg"], 1000 * 1e-9 * self.box.FoamCADDensity, places=9)

    def test_unknown_material_warns_and_density_is_typed(self):
        result = run(self.facade, "CAD.PART.PROPERTIES.SET", objects=["Block"], material="Unobtainium")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.box.FoamCADDensity, 0.0)
        self.assertTrue(any("not in the material library" in w for w in result.warnings), result.warnings)
        result = run(self.facade, "CAD.PART.PROPERTIES.SET", objects=["Block"], density=1234.0)
        self.assertTrue(result.succeeded, result.message)
        self.assertAlmostEqual(self.box.FoamCADDensity, 1234.0)

    def test_negative_density_is_refused_and_nothing_moves(self):
        head = self.facade.head
        result = run(self.facade, "CAD.PART.PROPERTIES.SET", objects=["Block"], density=-5)
        self.assertFalse(result.succeeded)
        self.assertEqual(self.facade.head, head)
        self.assertFalse(hasattr(self.box, "FoamCADDensity"))

    def test_custom_table_merges_and_empty_value_deletes(self):
        run(self.facade, "CAD.PART.PROPERTIES.SET", objects=["Block"], custom={"Finish": "Anodised", "Lot": "7"})
        self.assertEqual(dict(self.box.FoamCADCustomProperties), {"Finish": "Anodised", "Lot": "7"})
        run(self.facade, "CAD.PART.PROPERTIES.SET", objects=["Block"], custom={"Lot": "", "Vendor": "Acme"})
        self.assertEqual(dict(self.box.FoamCADCustomProperties), {"Finish": "Anodised", "Vendor": "Acme"})

    def test_apply_appearance_stores_the_library_colour(self):
        result = run(self.facade, "CAD.PART.PROPERTIES.SET", objects=["Block"], material="Copper",
                     apply_appearance=True)
        self.assertTrue(result.succeeded, result.message)
        self.assertAlmostEqual(self.box.FoamCADColor[0], 184 / 255.0, places=2)

    def test_apply_appearance_without_a_library_material_is_refused(self):
        result = run(self.facade, "CAD.PART.PROPERTIES.SET", objects=["Block"], apply_appearance=True)
        self.assertFalse(result.succeeded)
        self.assertIn("library material", result.message)

    def test_an_occurrence_writes_to_the_part_it_links(self):
        link = self.doc.addObject("App::Link", "Occ")
        link.LinkedObject = self.box
        self.doc.recompute()
        result = run(self.facade, "CAD.PART.PROPERTIES.SET", objects=["Occ"], material="Brass")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.box.FoamCADMaterial, "Brass")

    def test_bom_fields_and_material_are_one_step(self):
        before = self.doc.UndoCount
        result = run(self.facade, "CAD.PART.PROPERTIES.SET", objects=["Block"], part_number="P-100",
                     revision="B", material="Steel", custom={"Finish": "Raw"})
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.doc.UndoCount, before + 1)
        self.assertEqual((self.box.FoamCADPartNumber, self.box.FoamCADRevision, self.box.FoamCADMaterial),
                         ("P-100", "B", "Steel"))

    def test_one_undo_step_restores_the_part(self):
        before = self.doc.UndoCount
        run(self.facade, "CAD.PART.PROPERTIES.SET", objects=["Block"], material="Steel",
            custom={"Finish": "Raw"})
        self.assertEqual(self.doc.UndoCount, before + 1)
        self.doc.undo()
        self.assertFalse(hasattr(self.box, "FoamCADMaterial"))
        self.assertFalse(hasattr(self.box, "FoamCADCustomProperties"))


@unittest.skipIf(FoamApp is None, native_reason())
class RenameNative(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("D6Rename")
        self.a = self.doc.addObject("Part::Box", "A")
        self.b = self.doc.addObject("Part::Box", "B")
        self.doc.recompute()
        self.facade = make_facade(self.doc, "CAD.OBJECT.RENAME")

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def test_label_and_comment(self):
        result = run(self.facade, "CAD.OBJECT.RENAME", object="A", label="Housing", comment="rev B: wall 3 mm")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual((self.a.Label, self.a.Label2, self.a.Name), ("Housing", "rev B: wall 3 mm", "A"))

    def test_duplicate_or_empty_label_refused(self):
        run(self.facade, "CAD.OBJECT.RENAME", object="A", label="Housing")
        head = self.facade.head
        for bad in ("Housing", "  "):
            result = run(self.facade, "CAD.OBJECT.RENAME", object="B", label=bad)
            self.assertFalse(result.succeeded, bad)
        self.assertEqual(self.facade.head, head)
        self.assertEqual(self.b.Label, "B")


@unittest.skipIf(FoamApp is None, native_reason())
class TitleBlockNative(unittest.TestCase):
    """R1-m109: Make Drawing fills the ISO title block from the part's properties; Refresh follows a bump."""

    OPS = ("DRAWING.MAKE", "DRAWING.NEW_SHEET", "DRAWING.VIEW.BASE", "DRAWING.VIEW.PROJECTED", "DRAWING.REFRESH")

    def setUp(self):
        sys.modules["__main__"].App = FoamApp  # TechDraw removes children with App.* run in __main__
        self.doc = FoamApp.newDocument("D6Title")
        self.box = self.doc.addObject("Part::Box", "Plate")
        self.box.Length, self.box.Width, self.box.Height = 100, 50, 20
        self.doc.recompute()
        from foamcad.drawing import DRAWING_HANDLERS
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        for op in self.OPS:
            self.facade.register(op, DRAWING_HANDLERS[op])
        self.props = make_facade(self.doc, "CAD.PART.PROPERTIES.SET")

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def texts(self):
        template = next(o for o in self.doc.Objects if o.TypeId == "TechDraw::DrawSVGTemplate")
        return dict(template.EditableTexts)

    def test_make_drawing_fills_then_refresh_updates(self):
        run(self.props, "CAD.PART.PROPERTIES.SET", objects=["Plate"], part_number="QC-PLATE-7", revision="B",
            description="Base plate", material="Aluminium 6061")
        result = run(self.facade, "DRAWING.MAKE", source=["Plate"], template="A3_Landscape_titleblock", iso=False)
        self.assertTrue(result.succeeded, result.message)
        texts = self.texts()
        self.assertEqual((texts["drawing_number"], texts["revision_index"], texts["title"], texts["part_material"]),
                         ("QC-PLATE-7", "B", "Base plate", "Aluminium 6061"))
        self.assertRegex(texts["date_of_issue"], r"^\d{4}-\d{2}-\d{2}$")
        from foamcad.drawing import titleblock as TB  # noqa: PLC0415
        base = next(v for v in self.doc.Objects if getattr(v, "FcRole", "") == "base")
        self.assertEqual(texts["scale"], TB.scale_field(base.Scale))  # M7 D-B047-2: not the template's 1 : 1
        run(self.props, "CAD.PART.PROPERTIES.SET", objects=["Plate"], revision="C")
        self.assertEqual(self.texts()["revision_index"], "B")  # nothing moves on its own
        result = run(self.facade, "DRAWING.REFRESH")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.texts()["revision_index"], "C")

    def test_a_blank_template_has_no_fields_and_is_left_alone(self):
        result = run(self.facade, "DRAWING.MAKE", source=["Plate"], template="A3_Landscape", iso=False)
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.texts(), {})


@unittest.skipIf(FoamApp is None, native_reason())
class ReorderNative(unittest.TestCase):
    """R1-m75: CAD.FEATURE.REORDER moves a PartDesign feature (with its profile sketch) in its Body."""

    def setUp(self):
        self.doc = FoamApp.newDocument("D6Reorder")
        self.doc.UndoMode = 1
        self.body = self.doc.addObject("PartDesign::Body", "Body")
        self.xy = next(o for o in self.body.Origin.OriginFeatures if o.Role == "XY_Plane")
        self.pad_a = self.pad("A", 0, 0, 20, 10)
        self.pad_b = self.pad("B", 40, 0, 20, 5)
        self.pocket = self.body.newObject("PartDesign::Pocket", "Cut")
        sketch = self.sketch("CutSk", 5, 5, 6, 6)
        self.pocket.Profile = sketch
        self.pocket.Length = 3
        self.pocket.Reversed = True
        self.pocket.Type = 0
        self.doc.recompute()
        self.facade = make_facade(self.doc)
        from foamcad.cad import history
        self.facade.register("CAD.FEATURE.REORDER", history.reorder)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def sketch(self, name, x, y, w, h):
        sk = self.body.newObject("Sketcher::SketchObject", name)
        sk.AttachmentSupport = (self.xy, [""])
        sk.MapMode = "FlatFace"
        pts = [FoamApp.Vector(x, y, 0), FoamApp.Vector(x + w, y, 0), FoamApp.Vector(x + w, y + w, 0),
               FoamApp.Vector(x, y + w, 0)]
        import Part
        for i in range(4):
            sk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
        return sk

    def pad(self, tag, x, y, w, length):
        sk = self.sketch("Sk" + tag, x, y, w, w)
        pad = self.body.newObject("PartDesign::Pad", "Pad" + tag)
        pad.Profile = sk
        pad.Length = length
        self.doc.recompute()
        return pad

    def order(self):
        return [o.Name for o in self.body.Group if o.TypeId.startswith("PartDesign::") and o.TypeId != "PartDesign::Body"
                and "BaseFeature" in o.PropertiesList]

    def test_independent_features_swap_and_their_sketches_follow(self):
        volume = self.body.Shape.Volume
        result = run(self.facade, "CAD.FEATURE.REORDER", feature="PadB", direction="earlier")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.order(), ["PadB", "PadA", "Cut"])
        names = [o.Name for o in self.body.Group]
        self.assertLess(names.index("SkB"), names.index("PadB"))
        self.assertLess(names.index("PadB"), names.index("SkA"))
        self.assertEqual(self.body.Tip.Name, "Cut")
        self.assertAlmostEqual(self.body.Shape.Volume, volume, places=3)
        payload = next(a.payload for a in result.artifacts if a.kind == "feature_reorder")
        self.assertEqual(payload["order"], ["PadB", "PadA", "Cut"])

    def test_later_moves_the_other_way_and_the_ends_are_refused(self):
        result = run(self.facade, "CAD.FEATURE.REORDER", feature="PadA", direction="later")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual(self.order(), ["PadB", "PadA", "Cut"])
        result = run(self.facade, "CAD.FEATURE.REORDER", feature="Cut", direction="later")
        self.assertFalse(result.succeeded)
        self.assertIn("last", result.message)

    def test_a_move_that_breaks_the_body_is_refused_and_nothing_changes(self):
        result = run(self.facade, "CAD.FEATURE.REORDER", feature="Cut", direction="earlier")
        self.assertTrue(result.succeeded, result.message)  # past PadB only: still has a base solid
        self.assertEqual(self.order(), ["PadA", "Cut", "PadB"])
        before = [o.Name for o in self.body.Group]
        volume = self.body.Shape.Volume
        head = self.facade.head
        result = run(self.facade, "CAD.FEATURE.REORDER", feature="Cut", direction="earlier")
        self.assertFalse(result.succeeded)  # first in the Body: nothing to cut
        self.assertIn("Cut", result.message)
        self.assertEqual([o.Name for o in self.body.Group], before)
        self.assertEqual(self.order(), ["PadA", "Cut", "PadB"])
        self.assertAlmostEqual(self.body.Shape.Volume, volume, places=3)
        self.assertEqual(self.facade.head, head)

    def test_one_undo_restores_the_order(self):
        before = [o.Name for o in self.body.Group]
        self.assertTrue(run(self.facade, "CAD.FEATURE.REORDER", feature="PadB", direction="earlier").succeeded)
        self.assertNotEqual([o.Name for o in self.body.Group], before)
        self.doc.undo()
        self.doc.recompute()
        self.assertEqual([o.Name for o in self.body.Group], before)
        self.assertEqual(self.order(), ["PadA", "PadB", "Cut"])

    def test_unknown_direction_and_non_features_are_refused(self):
        for params in ({"feature": "PadA", "direction": "sideways"}, {"feature": "SkA", "direction": "later"},
                       {"feature": "Body", "direction": "later"}):
            self.assertFalse(run(self.facade, "CAD.FEATURE.REORDER", **params).succeeded, params)


@unittest.skipIf(FoamApp is None, native_reason())
class ExportOptionsNative(unittest.TestCase):
    """R1-B47: scale and up axis for the mesh formats (STEP/IGES units are a Limit: see the report)."""

    def setUp(self):
        import tempfile
        self.dir = tempfile.mkdtemp(prefix="d6export")
        self.doc = FoamApp.newDocument("D6Export")
        self.box = self.doc.addObject("Part::Box", "Slab")
        self.box.Length, self.box.Width, self.box.Height = 10.5, 20, 30
        self.doc.recompute()
        from foamcad.publish.handlers import HANDLERS
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        for op in ("DOC.EXPORT.STEP", "DOC.EXPORT.IGES", "DOC.EXPORT.STL", "DOC.EXPORT.OBJ", "DOC.EXPORT.3MF"):
            self.facade.register(op, HANDLERS[op])

    def tearDown(self):
        import shutil
        FoamApp.closeDocument(self.doc.Name)
        shutil.rmtree(self.dir, ignore_errors=True)

    def export(self, op, name, **params):
        import os
        path = os.path.join(self.dir, name)
        return path, run(self.facade, op, path=path, **params)

    def stl_extent(self, path):
        import re
        pts = [tuple(float(v) for v in m) for m in re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", open(path).read())]
        return [max(p[i] for p in pts) - min(p[i] for p in pts) for i in range(3)]

    def test_stl_scale_and_up_axis(self):
        path, result = self.export("DOC.EXPORT.STL", "plain.stl")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual([round(v, 6) for v in self.stl_extent(path)], [10.5, 20.0, 30.0])
        path, result = self.export("DOC.EXPORT.STL", "metres.stl", scale=0.001)
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual([round(v, 9) for v in self.stl_extent(path)], [0.0105, 0.02, 0.03])
        path, result = self.export("DOC.EXPORT.STL", "yup.stl", up_axis="Y")
        self.assertTrue(result.succeeded, result.message)
        self.assertEqual([round(v, 6) for v in self.stl_extent(path)], [10.5, 30.0, 20.0])
        import json
        receipt = json.load(open(path + ".json"))
        self.assertEqual((receipt["up_axis"], receipt["scale"]), ("Y", 1.0))

    def test_obj_and_3mf_follow_the_same_frame(self):
        path, result = self.export("DOC.EXPORT.OBJ", "m.obj", scale=0.001)
        self.assertTrue(result.succeeded, result.message)
        rows = [l.split()[1:] for l in open(path).read().splitlines() if l.startswith("v ")]
        xs = [float(r[0]) for r in rows]
        self.assertAlmostEqual(max(xs) - min(xs), 0.0105, places=8)
        path, result = self.export("DOC.EXPORT.3MF", "m.3mf", scale=0.001, up_axis="Y")
        self.assertTrue(result.succeeded, result.message)
        import Mesh
        box = Mesh.Mesh(path).BoundBox
        self.assertAlmostEqual(box.XLength, 0.0105, places=6)
        self.assertAlmostEqual(box.YLength, 0.03, places=6)
        self.assertAlmostEqual(box.ZLength, 0.02, places=6)

    def test_options_that_do_not_apply_are_refused(self):
        self.assertFalse(self.export("DOC.EXPORT.STEP", "s.step", scale=2.0)[1].succeeded)
        self.assertFalse(self.export("DOC.EXPORT.STEP", "u.step", units="m")[1].succeeded)  # a Limit: no such option
        self.assertFalse(self.export("DOC.EXPORT.STL", "z.stl", scale=0)[1].succeeded)
        self.assertFalse(self.export("DOC.EXPORT.STL", "y.stl", up_axis="X")[1].succeeded)


if __name__ == "__main__":
    unittest.main()
