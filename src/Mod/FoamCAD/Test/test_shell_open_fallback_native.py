"""ISSUE-31: an outward CAD.SHELL with an opened face, where Part::Thickness fails.

OCCT's thick-solid fails on lofts through arc-chain sections ("BRep_Tool:: no
parameter on edge"); the airliner benchmark's fuselage (nose loft + barrel +
tail loft, fused) is the recorded case. The fallback (SM-60) is the closed
shell (per operand when needed) minus the opened faces' wall.
"""
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
from _layout import plan_path  # noqa: E402  (BUG-239: FOAMCAD_PLAN_DIR)
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source, Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402

_BENCHMARK = Path("Plan/artifacts/airliner-benchmark-20260930/output/FoamCAD_Airliner_Benchmark.FCStd")
_CAPTURE = Path("Plan/artifacts/surface-modeling-20261001/bug195/capture")


def _benchmark_file():
    return plan_path(_BENCHMARK)


@unittest.skipIf(FoamApp is None, native_reason())
class OpenOutwardShellFallbackTests(unittest.TestCase):
    def facade(self, doc):
        facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv())
        register_all(facade)
        return facade

    def shell(self, facade, base, face, **kw):
        return facade.execute(Command('CAD.SHELL', Actor.USER, Source.GUI, facade.head, uuid4().hex,
                                      {'base': base, 'faces': [face], 'thickness': Quantity(0.1, 'mm'),
                                       'inward': False, 'name': 'Skin', **kw}))

    @staticmethod
    def nose_cap(shape):
        return next(i for i, f in enumerate(shape.Faces, 1)
                    if f.Surface.TypeId == "Part::GeomPlane" and f.normalAt(0, 0).x < -0.999)

    def open_benchmark(self):
        source = _benchmark_file()
        if source is None:
            self.skipTest("airliner benchmark file not in this checkout")
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        doc = FoamApp.openDocument(str(shutil.copy(source, Path(folder) / "air.FCStd")))
        self.addCleanup(FoamApp.closeDocument, doc.Name)
        doc.UndoMode = 1
        return doc

    def test_airliner_fuselage_outward_skin_with_the_nose_cap_open(self):
        doc = self.open_benchmark()
        fuselage = doc.getObject("Fuselage").Shape
        cap = self.nose_cap(fuselage)
        with self.assertRaisesRegex(Exception, "no parameter on edge"):  # the recorded OCCT failure
            fuselage.makeThickness([fuselage.Faces[cap - 1]], 0.1, 1e-7, False, False, 0, 0)
        result = self.shell(self.facade(doc), "Fuselage", cap)
        self.assertTrue(result.succeeded, result.message)
        skin = doc.getObject("Skin").Shape
        self.assertTrue(skin.isValid())
        self.assertEqual(len(skin.Solids), 1)
        wall = (fuselage.Area - fuselage.Faces[cap - 1].Area) * 0.1
        print(f"skin volume {skin.Volume:.3f} mm^3, wall area x t {wall:.3f} mm^3")
        if abs(skin.Volume - wall) > 0.01 * wall:
            # BUG-153/172: an operand dropped by the boolean tree's fuse. Keep
            # the shape and its precise volume, to tell different geometry from
            # a GProp misread (BUG-133).
            from foamcad.cad.volume import volume
            kept = Path(tempfile.gettempdir()) / ("bug153-skin-%d.brep" % time.time_ns())
            skin.exportBrep(str(kept))
            print(f"BUG-153: precise volume {volume(skin):.3f} mm^3, skin kept at {kept}")
        self.assertAlmostEqual(skin.Volume, wall, delta=0.01 * wall)
        # BUG-172: the boolean tree fuses with zero fuzzy, not Part::MultiFuse.
        closed = doc.getObject("Skin_Closed")
        self.assertEqual(closed.ShellMethod, "boolean-tree")
        fuses = [o for o in doc.Objects if o.Name.startswith("Skin_Closed_Inner")]
        self.assertTrue(fuses)
        self.assertFalse([o.Name for o in fuses if o.TypeId == "Part::MultiFuse"])
        self.assertTrue(any(getattr(o, "Operation", "") == "Fuse" and o.MergeGap.Value == 0.0 for o in fuses))
        self.assertTrue(any("Part::Thickness failed" in w for w in result.warnings), result.warnings)
        # The cap is open: no skin covers it. A point just in front of the
        # cap's centre is outside the skin; one beside the nose wall is inside.
        centre = fuselage.Faces[cap - 1].CenterOfMass
        self.assertFalse(skin.isInside(centre + FoamApp.Vector(-0.05, 0, 0), 1e-6, True))
        self.assertFalse(doc.getObject("Fuselage").Visibility)

    def test_tail_panel_skin_edits_to_a_wall_where_the_zero_gap_fuse_fails(self):
        """BUG-195: at 0.15 mm the zero-gap fuse of the three outward offsets
        is invalid with the nose dropped; the edit must still commit."""
        doc = self.open_benchmark()
        fuselage = doc.getObject("Fuselage").Shape
        tail = max((i for i, f in enumerate(fuselage.Faces, 1) if f.Surface.TypeId == "Part::GeomBSplineSurface"),
                   key=lambda i: fuselage.Faces[i - 1].CenterOfMass.x)
        facade = self.facade(doc)
        self.assertTrue(self.shell(facade, "Fuselage", tail).succeeded)
        edit = facade.execute(Command('CAD.FEATURE.SET', Actor.USER, Source.GUI, facade.head, uuid4().hex,
                                      {'object': 'Skin', 'property': 'ShellThickness',
                                       'value': Quantity(0.15, 'mm')}))
        self.assertTrue(edit.succeeded, edit.message)
        inner = doc.getObject("Skin_Closed_Inner")
        operands = [inner.Base.Shape] + [t.Shape for t in inner.Tools]
        self.assertTrue(inner.Shape.isValid())
        self.assertEqual(len(inner.Shape.Solids), 1)
        for operand in operands:  # every offset operand is inside the fuse
            self.assertTrue(inner.Shape.isInside(operand.Solids[0].CenterOfMass, 1e-3, True)
                            or not operand.isInside(operand.Solids[0].CenterOfMass, 0, False))
        skin = doc.getObject("Skin").Shape
        self.assertTrue(skin.isValid())
        self.assertEqual(len(skin.Solids), 1)
        wall = (fuselage.Area - fuselage.Faces[tail - 1].Area) * 0.15
        self.assertAlmostEqual(skin.Volume, wall, delta=0.05 * wall)

    def test_reordered_nose_offset_still_fuses_with_every_operand(self):
        """BUG-195: operands captured where Part::Offset returned the nose in
        another face order; fused nose first, the barrel is dropped at every gap."""
        folder = plan_path(_CAPTURE)
        if folder is None:
            self.skipTest("BUG-195 capture not in this checkout")
        import Part
        from foamcad.cad.closed_shell import OperandFuse, _fuse_problem
        doc = FoamApp.newDocument("bug195")
        self.addCleanup(FoamApp.closeDocument, doc.Name)
        parts = []
        for j in range(3):
            shape = Part.Shape()
            shape.read(str(folder / f"call11_op{j}.brep"))
            parts.append(doc.addObject("Part::Feature", f"Op{j}"))
            parts[-1].Shape = shape
        source = doc.addObject("Part::Feature", "Fuselage")
        source.Shape = Part.makeBox(1, 1, 1)
        shapes = [p.Shape for p in parts]
        self.assertIsNotNone(_fuse_problem(shapes[0].fuse(shapes[1:], 1e-3), shapes, 1, 1e-3))
        node = doc.addObject("Part::FeaturePython", "Inner")
        OperandFuse.setup(node, source, parts, True)
        doc.recompute()
        self.assertIsNone(_fuse_problem(node.Shape, shapes, 1, 1e-2))
        self.assertAlmostEqual(node.Shape.Volume, 1393537.6, delta=50.0)

    def test_operand_face_order_is_canonical_whatever_order_the_offset_returns(self):
        """BUG-172: Part::Offset returns the nose offset's faces in a new order
        on every recompute, and the fuse depends on that order; OperandFuse
        fuses the operands in canonical order, the same for every permutation."""
        import random
        import Part
        from foamcad.cad.closed_shell import canonical
        folder = plan_path(_CAPTURE)
        if folder is None:
            self.skipTest("BUG-195 capture not in this checkout")
        nose = Part.Shape()
        nose.read(str(folder / "call11_op0.brep"))
        rng = random.Random(172)
        orders = set()
        for _ in range(4):
            faces = list(nose.Faces)
            rng.shuffle(faces)
            shuffled = Part.Solid(Part.Shell(faces))
            fixed = canonical(shuffled)
            self.assertTrue(fixed.isValid())
            self.assertEqual(fixed.ShapeType, "Solid")
            self.assertAlmostEqual(fixed.Volume, nose.Volume, delta=1e-6 * nose.Volume)
            orders.add(tuple((round(f.Area, 9), f.Orientation) for f in fixed.Faces))
            orders.add(tuple((round(f.Area, 9), f.Orientation) for f in canonical(fixed).Faces))
        self.assertEqual(len(orders), 1)
        pair = canonical(Part.Compound([Part.makeBox(1, 1, 1, FoamApp.Vector(3, 0, 0)), Part.makeBox(2, 2, 2)]))
        self.assertEqual([round(s.Volume, 9) for s in pair.Solids], [1.0, 8.0])
        face = nose.Faces[0]
        self.assertIs(canonical(face), face)  # not solids: unchanged

    def test_inward_open_face_of_a_bare_solid_loft(self):
        """BUG-214: the nose loft Fus_Nose is a bare Solid, not a boolean
        result. Part::Thickness fails with its barrel-joint face open, and the
        fallback found no offset of that face on the core: distToShape to a
        Solid is 0 (to a Vertex) for every point inside it."""
        from foamcad.cad.closed_shell import wall_point
        doc = self.open_benchmark()
        nose = doc.getObject("Fus_Nose").Shape
        self.assertEqual(nose.ShapeType, "Solid")
        joint = max((i for i, f in enumerate(nose.Faces, 1) if f.Surface.TypeId == "Part::GeomPlane"),
                    key=lambda i: nose.Faces[i - 1].Area)
        result = self.shell(self.facade(doc), "Fus_Nose", joint, inward=True)
        self.assertTrue(result.succeeded, result.message)
        skin = doc.getObject("Skin")
        self.assertIsNotNone(getattr(skin, "ShellOpening", None))  # the closed-shell fallback ran
        shape = skin.Shape
        self.assertTrue(shape.isValid())
        self.assertEqual(len(shape.Solids), 1)
        for i, face in enumerate(nose.Faces, 1):  # the joint's wall is gone, every other wall stays
            self.assertEqual(shape.isInside(wall_point(face, 0.1, True), 1e-6, True), i != joint, i)
        removed = skin.Base.Shape.Volume - shape.Volume
        self.assertAlmostEqual(removed, nose.Faces[joint - 1].Area * 0.1, delta=0.01 * nose.Faces[joint - 1].Area * 0.1)

    def test_lost_walls_flags_a_cut_that_takes_another_faces_wall(self):
        """BUG-233: the open-shell fallback may cut away only the wall behind
        the opened faces. `lost_walls` finds a face whose wall the closed
        shell has and the open one lost, and passes a correct opening."""
        import Part
        from foamcad.cad.closed_shell import lost_walls
        base = Part.makeBox(40, 40, 40)
        closed = base.cut(Part.makeBox(30, 30, 30, FoamApp.Vector(5, 5, 5)))
        top = next(i for i, f in enumerate(base.Faces, 1) if f.CenterOfMass.z > 39.9)
        side = next(i for i, f in enumerate(base.Faces, 1) if f.CenterOfMass.x < 0.1)
        opened = closed.cut(Part.makeBox(30, 30, 10, FoamApp.Vector(5, 5, 35)))
        self.assertEqual(lost_walls(closed, opened, base, [top], 5.0, True), [])
        holed = opened.cut(Part.makeBox(5, 12, 12, FoamApp.Vector(0, 14, 14)))
        self.assertEqual(lost_walls(closed, holed, base, [top], 5.0, True), [side])

    def test_both_failing_is_refused_and_leaves_the_model_intact(self):
        doc = self.open_benchmark()
        fuselage = doc.getObject("Fuselage").Shape
        curved = next(i for i, f in enumerate(fuselage.Faces, 1) if f.Surface.TypeId != "Part::GeomPlane")
        facade = self.facade(doc)
        head, names = facade.head, {o.Name for o in doc.Objects}
        # A wall as thick as the fuselage is tall leaves no inward offset: no closed shell exists.
        result = self.shell(facade, "Fuselage", curved, inward=True,
                            thickness=Quantity(fuselage.BoundBox.ZLength, 'mm'))
        self.assertFalse(result.succeeded)
        print(f"refusal: {result.message}")
        # BUG-3664/3906 (9e85b7538d): plain words; the kernel's texts go to the diagnostics
        # BUG-4343: on a slower machine the fallback reaches its deadline before it fails; that refusal is as right
        self.assertRegex(result.message, r"The closed-shell fallback( failed too\.|'s offset .*did not finish in)")
        self.assertEqual(facade.head, head)
        self.assertEqual({o.Name for o in doc.Objects}, names)
        self.assertTrue(doc.getObject("Fuselage").Visibility)

    def test_a_good_thickness_whose_loose_box_overhangs_is_kept(self):
        """BUG-165: a B-spline loft trimmed by a box, shelled 0.9 inward at
        both cuts (the quadcopter main shell). Part::Thickness is right, but
        its pole-based BoundBox overhangs the base's; the BUG-152 check must
        not throw it away."""
        import math
        import Part

        def section(x, a, b):
            curve = Part.BSplineCurve()
            curve.interpolate([FoamApp.Vector(x, a * math.cos(t), b * math.sin(t))
                               for t in (2 * math.pi * i / 16 for i in range(16))], PeriodicFlag=True)
            return Part.Wire(curve.toShape())

        loft = Part.makeLoft([section(-180, 1, 1), section(-150, 20, 18), section(-50, 47, 42),
                              section(100, 47, 42), section(200, 25, 22), section(239, 2, 2)], True, False)
        doc = FoamApp.newDocument("bug165")
        self.addCleanup(FoamApp.closeDocument, doc.Name)
        body = doc.addObject("Part::Feature", "Body")
        body.Shape = loft.common(Part.makeBox(225.6, 200, 200, FoamApp.Vector(-125.3, -100, -100)))
        doc.recompute()
        ends = [i for i, f in enumerate(body.Shape.Faces, 1) if f.Surface.TypeId == "Part::GeomPlane"]
        facade = self.facade(doc)
        result = facade.execute(Command('CAD.SHELL', Actor.USER, Source.GUI, facade.head, uuid4().hex,
                                        {'base': 'Body', 'faces': ends, 'thickness': Quantity(0.9, 'mm'),
                                         'inward': True, 'name': 'Wall'}))
        self.assertTrue(result.succeeded, result.message)
        wall = doc.getObject("Wall")
        self.assertEqual(wall.TypeId, "Part::Thickness")
        self.assertFalse(any(a.kind == "open_shell_fallback" for a in result.artifacts))
        self.assertTrue(wall.Shape.isValid())
        self.assertAlmostEqual(wall.Shape.Volume, 55457.7, delta=55.0)


if __name__ == '__main__':
    unittest.main()
