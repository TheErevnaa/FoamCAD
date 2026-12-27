# SPDX-License-Identifier: LGPL-2.1-or-later
"""1.1.8, tools on a Symmetry / Pattern group (BUG-5147, 5169, 5170, 5177, 5191, 5200, 5208, 5209, 5214, 5218) and
previews beside a group or a thickened body (BUG-5195, 5213, 5215, 5226). Run under FoamCADCmd.
"""
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@unittest.skipIf(FoamApp is None, native_reason())
class Groups(unittest.TestCase):
    def setUp(self):
        from foamcad.cad.handlers import register_all
        from foamcad.direct.handlers import register_all as register_direct
        from foamcad.capability import CapabilityRegistry
        from foamcad.facade import Facade
        from foamcad.revision import RevisionGraph
        from foamcad.semantic import RegionTable

        self.doc = FoamApp.newDocument("FxBGroups")
        self.doc.UndoMode = 1
        self.model = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                            capabilities=CapabilityRegistry.from_csv())
        register_all(self.model)
        register_direct(self.model)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def command(self, op, params):
        from foamcad.facade import Actor, Command, Quantity, Source

        params = {k: Quantity(v, "mm") if isinstance(v, float) and k != "factor" else v for k, v in params.items()}
        return Command(op, Actor.USER, Source.GUI, self.model.head, uuid4().hex, params)

    def run_(self, op, ok=True, **params):
        result = self.model.execute(self.command(op, params))
        self.assertEqual(result.succeeded, ok, result.message)
        return result

    def preview(self, op, **params):
        from foamcad.facade.preview import geometry_preview

        result = geometry_preview(self.model, self.command(op, params))
        rows = [a.payload for a in result.artifacts if a.kind == "geometry-preview"]
        self.assertTrue(rows, result.message)
        return rows

    def box(self, name="A", size=(20, 20, 20), at=(0, 0, 0)):
        o = self.doc.addObject("Part::Box", name)
        o.Length, o.Width, o.Height = size
        o.Placement.Base = FoamApp.Vector(*at)
        self.doc.recompute()
        return o

    def pattern(self, **box):
        self.box(**box)
        self.run_("CAD.PATTERN.LINEAR", base="A", count=3, spacing=30.0, axis="X")
        return self.doc.Pattern

    def mirror(self, **box):
        self.box(**{"at": (5, 0, 0), **box})
        self.run_("CAD.MIRROR", base="A", plane="YZ")
        return self.doc.Symmetry

    def face(self, name, way, k=0):
        rows = [(f.CenterOfMass.x, i) for i, f in enumerate(self.doc.getObject(name).Shape.Faces, 1)
                if f.normalAt(0, 0).dot(FoamApp.Vector(*way)) > 0.99]
        return sorted(rows)[k][1]

    def shown(self):
        """(solids, volume) of every body in the view, and no feature in error."""
        self.doc.recompute()
        self.assertEqual([o.Name for o in self.doc.Objects if "Invalid" in o.State], [])
        shapes = [o.Shape for o in self.doc.Objects if o.Visibility and hasattr(o, "Shape") and hasattr(o, "Placement")
                  and o.getParentGeoFeatureGroup() is None and o.Shape.Solids]
        return sum(len(s.Solids) for s in shapes), round(sum(s.Volume for s in shapes), 1)

    def test_split_body(self):
        self.pattern()
        self.run_("DIRECT.SPLIT.BODY", base="Pattern")
        self.assertEqual(self.shown(), (3, 24000.0))

    def test_split_body_of_a_mirrored_pair(self):
        self.mirror()
        self.run_("DIRECT.SPLIT.BODY", base="Symmetry")
        self.assertEqual(self.shown(), (2, 16000.0))

    def test_scale(self):
        self.pattern()
        self.run_("CAD.SCALE", target="Pattern", factor=2)
        self.assertEqual(self.shown(), (3, 192000.0))

    def test_scale_of_a_member_still_scales_the_source(self):
        self.pattern()
        self.run_("CAD.SCALE", target="LinearPattern", factor=0.5)
        self.assertEqual(self.shown(), (3, 3000.0))

    def test_offset_face(self):
        self.pattern()
        self.run_("DIRECT.OFFSET.FACE", base="Pattern", faces=[self.face("Pattern", (0, -1, 0), 1)], distance=-6.0)
        self.assertEqual(self.shown(), (3, 16800.0))

    def test_offset_face_on_the_copy_of_a_mirror(self):
        self.mirror()
        face = self.face("Symmetry", (0, 0, 1), 0)
        self.run_("DIRECT.OFFSET.FACE", base="Symmetry", faces=[face], distance=5.0)
        self.assertEqual(self.shown(), (2, 20000.0))

    def test_combine(self):
        for op, solids, volume in (("MERGE", 1, 18000.0), ("INTERSECT", 2, 4000.0), ("SUBTRACT", None, 12000.0)):
            with self.subTest(op):
                self.tearDown()
                self.setUp()
                self.mirror(at=(0, 0, 0) if op == "MERGE" else (5, 0, 0))
                self.box("B", (60, 10, 10), (-30, 5, 5))
                self.run_("DIRECT.COMBINE." + op, base="Symmetry", tool="B")
                got = self.shown()
                self.assertEqual(got[1], volume)
                self.assertIn(solids, (None, got[0]))

    def test_subtract_a_pattern(self):
        self.pattern(size=(6, 6, 30), at=(10, 10, -10))
        self.box("Block", (100, 30, 10))
        self.run_("DIRECT.COMBINE.SUBTRACT", base="Block", tool="Pattern")
        self.assertEqual(self.shown(), (1, 28920.0))

    def test_merge_of_overlapping_halves(self):
        self.mirror(size=(30, 20, 20), at=(-5, 0, 0))
        self.box("B", (30, 20, 20), (10, 10, 0))
        self.run_("DIRECT.COMBINE.MERGE", base="Symmetry", tool="B")
        whole = self.doc.A.Shape.fuse(self.doc.Mirror.Shape).fuse(self.doc.B.Shape)
        self.assertEqual(self.shown(), (1, round(whole.Volume, 1)))

    def test_hole(self):
        self.mirror()
        self.run_("CAD.HOLE", base="Symmetry", face=f"Face{self.face('Symmetry', (0, 0, 1))}", diameter=5.0, through=True)
        solids, volume = self.shown()
        self.assertEqual(solids, 2)
        self.assertAlmostEqual(volume, 2 * (8000 - 3.14159265 * 6.25 * 20), delta=1)

    def test_pattern_of_a_group(self):
        for make in (self.mirror, self.pattern):
            for op, more in (("LINEAR", {"count": 2, "spacing": 200.0, "axis": "Y"}), ("CIRCULAR", {"count": 2})):
                with self.subTest(make.__name__ + op):
                    self.tearDown()
                    self.setUp()
                    group = make(at=(100, 50, 0)).Name
                    solids = self.shown()[0]
                    self.run_("CAD.PATTERN." + op, base=group, **more)
                    self.assertEqual(self.shown()[0], 2 * solids)

    def test_hole_on_a_pattern_of_a_pattern(self):
        self.pattern(at=(100, 0, 0))
        self.run_("CAD.PATTERN.CIRCULAR", base="LinearPattern", count=2)
        result = self.run_("CAD.HOLE", base="CircularPattern", face=f"Face{self.face('CircularPattern', (0, 0, 1))}",
                           diameter=5.0, through=True)
        solids, volume = self.shown()
        self.assertEqual(solids, 6)
        self.assertAlmostEqual(volume, 6 * (8000 - 3.14159265 * 6.25 * 20), delta=2)
        self.assertIn("6 linked members", " ".join(result.warnings))

    def test_thicken_survives_a_recompute(self):
        self.pattern()
        self.run_("CAD.SURFACE.THICKEN", source=[f"Pattern.Face{self.face('Pattern', (0, 0, 1))}"], thickness=3.0)
        before = self.shown()
        for o in self.doc.Objects:
            o.touch()
        self.assertEqual(self.shown(), before)
        self.assertEqual(before, (4, 25200.0))

    def test_second_mirror_is_refused(self):
        self.mirror()
        result = self.run_("CAD.MIRROR", ok=False, base="A", plane="YZ")
        self.assertIn("already has this mirror copy", result.message)
        self.assertEqual(self.shown(), (2, 16000.0))
        self.run_("CAD.MIRROR", base="A", plane="XZ")

    def test_a_batch_may_make_a_second_mirror_to_move_it_next(self):  # BUG-5230: older recipes do
        self.mirror()
        result = self.run_("CAD.BATCH", steps=[{"id": "again", "operation": "CAD.MIRROR",
                                                "params": {"base": "A", "plane": "YZ"}}])
        self.assertIn("already has this mirror copy", " ".join(result.warnings))

    def test_pull_preview_beside_a_pattern_and_on_it(self):
        self.pattern()
        for base in ("LinearPattern", "Pattern"):
            rows = self.preview("DIRECT.PULL.PLANAR", base=base, faces=[self.face("LinearPattern", (0, -1, 0))], distance=4.0,
                                result_policy="modify")
            roles = {r.get("role"): round(r["volume"], 1) for r in rows}
            self.assertEqual(roles.get("added"), 4800.0, roles)
            self.assertNotIn("removed", roles)

    def test_pull_of_an_area_beside_a_pattern(self):
        import Part

        self.box()
        self.run_("CAD.PATTERN.LINEAR", base="A", count=3, spacing=10.0, axis="X")  # one solid, and so has the group
        sheet = self.doc.addObject("Part::Feature", "Sheet")
        sheet.Shape = Part.makePlane(10, 10, FoamApp.Vector(0, 40, 0))
        self.doc.recompute()
        self.run_("DIRECT.PULL.PLANAR", base="Sheet", faces=[1], distance=5.0, result_policy="modify")
        self.assertEqual(self.shown(), (2, 16500.0))

    def test_pull_preview_on_one_half_shows_both(self):
        self.mirror()
        rows = self.preview("DIRECT.PULL.PLANAR", base="A", faces=[self.face("A", (0, -1, 0))], distance=-5.5,
                            result_policy="modify")
        removed = [(r["object"], round(r["volume"], 1)) for r in rows if r.get("role") == "removed"]
        self.assertEqual(sorted(removed), [("A", 2200.0), ("Mirror", 2200.0)])

    def test_offset_face_on_a_thickened_pattern(self):
        self.pattern()
        self.run_("CAD.SURFACE.THICKEN", source=[f"LinearPattern.Face{self.face('LinearPattern', (0, 0, 1))}"], thickness=3.0)
        face = self.face("LinearPattern", (0, -1, 0))
        rows = {r["object"]: r for r in self.preview("DIRECT.OFFSET.FACE", base="LinearPattern", faces=[face], distance=-4.0)
                if r.get("role") not in ("removed", "added")}
        self.assertAlmostEqual(rows["LinearPattern"]["volume"], 19200.0, delta=1)
        self.assertAlmostEqual(rows["Thicken"]["volume"], 960.0, delta=1)
        self.run_("DIRECT.OFFSET.FACE", base="LinearPattern", faces=[face], distance=-4.0)
        self.assertAlmostEqual(self.doc.Thicken.Shape.Volume, 960.0, delta=1)

    def test_the_body_under_a_thicken_stays_in_the_preview(self):
        self.box("Post")
        self.box("Block", at=(60, 0, 0))
        self.run_("CAD.SURFACE.THICKEN", source=[f"Post.Face{self.face('Post', (0, 0, 1))}"], thickness=3.0)
        rows = {r["object"]: r for r in self.preview("CAD.FILLET", base="Block", edges=[1], radius=2.0)}
        self.assertTrue(rows["Post"].get("unchanged"), rows.keys())
        self.assertIn("Thicken", rows)

    def test_the_thickened_block_keeps_its_side(self):
        from foamcad.facade.preview import isolated_facade

        self.box("Post", (40, 30, 20))
        self.run_("CAD.HOLE", base="Post", face=f"Face{self.face('Post', (0, 0, 1))}", diameter=5.0, through=True)
        self.run_("CAD.SURFACE.THICKEN", source=[f"Body.Face{self.face('Body', (1, 0, 0))}"], thickness=3.0)
        edge = next(i for i, e in enumerate(self.doc.Body.Shape.Edges, 1)
                    if abs(e.CenterOfMass.x) < 1e-6 and abs(e.CenterOfMass.y) < 1e-6)
        round_ = {"base": "Body", "edges": [edge], "radius": 3.0}
        with isolated_facade(self.model) as clone:
            self.assertEqual([o.Name for o in clone.document.Objects if "Touched" in o.State], [])
            self.assertTrue(clone.execute(self.command("CAD.FILLET", round_)).succeeded)
            box = clone.document.Thicken.Shape.BoundBox
            self.assertEqual([round(v, 6) for v in (box.XMin, box.XMax, box.YMax)], [40, 43, 30])
        rows = {r["object"]: r for r in self.preview("CAD.FILLET", **round_)}
        self.assertAlmostEqual(rows["Thicken"]["volume"], 1800, places=3)
        self.assertGreater(rows["Body"]["volume"], 23000)


if __name__ == "__main__":
    unittest.main()
