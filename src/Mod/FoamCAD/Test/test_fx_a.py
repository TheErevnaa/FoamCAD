# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fix round 1.1.8, lane a: which Result a Pull of a sketch area has by itself (BUG-5131..5221).

It joins what it meets, cuts only what it is pushed into, leaves enclosures alone and never takes a body away."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

if native_foamcad() is None:
    def setUpModule():
        raise unittest.SkipTest(native_reason())
else:
    import FoamApp
    import Part
    import test_pull_areas_native as areas
    from foamcad.facade import Quantity

    from foamcad.cfd.handlers import register_all as register_cfd


class DefaultResult(unittest.TestCase):
    def setUp(self):
        areas.PullAreas.setUp(self)
        register_cfd(self.model)
        for name in ('Box', 'Sketch', 'Sketch_Surface'):  # an empty model
            self.doc.removeObject(name)

    def tearDown(self):
        areas.PullAreas.tearDown(self)

    def runop(self, operation, **params):
        return areas.PullAreas.runop(self, operation, **params)

    def draw(self, *rectangles, z=0, turned=False, between=()):
        """Outlines, and the lines at x = `between` that split them (a shared side is one line)."""
        sketch = self.doc.addObject('Sketcher::SketchObject', 'Sketch')
        sketch.Placement.Base = FoamApp.Vector(0, 0, z)
        for x0, y0, x1, y1 in rectangles:
            areas.rectangle(sketch, *((x0, y1, x1, y0) if turned else (x0, y0, x1, y1)))
        for x in between:
            sketch.addGeometry(Part.LineSegment(FoamApp.Vector(x, 0, 0), FoamApp.Vector(x, 10, 0)))
        self.doc.recompute()
        self.runop('CAD.SKETCH.REGION.SYNC', source=sketch.Name)
        return next(o for o in self.doc.Objects if getattr(o, 'SourceSketch', None) is sketch)

    def pull(self, sheet, x, y, distance, **params):
        """Pull the area at (x, y) of `sheet`, or of what is left of it."""
        sketch, sheet = sheet.SourceSketch, None
        spot = Part.Vertex(FoamApp.Vector(x, y, sketch.Placement.Base.z))
        for obj in self.doc.Objects:
            if getattr(obj, 'SourceSketch', None) is sketch and obj.Visibility:
                for i, face in enumerate(obj.Shape.Faces, 1):
                    if face.distToShape(spot)[0] < 1e-7:
                        sheet, number = obj, i
        self.assertIsNotNone(sheet, 'the area is not shown')
        result = self.runop('DIRECT.PULL.PLANAR', base=sheet.Name, faces=[number], distance=Quantity(float(distance), 'mm'),
                            **{'result_policy': 'modify', **params})
        self.doc.recompute()
        return self.doc.getObject(result.created[-1].identifier)

    def bodies(self):
        return sorted((len(o.Shape.Solids), round(o.Shape.Volume, 3)) for o in self.doc.Objects
                      if o.isDerivedFrom('Part::Feature') and o.Visibility and o.Shape.Solids)

    def test_contact_along_an_edge_makes_a_new_body(self):  # BUG-5132
        sheet = self.draw((0, 0, 20, 10), between=(10,))
        self.pull(sheet, 5, 5, 10)
        self.pull(sheet, 15, 5, -5)
        self.assertEqual(self.bodies(), [(1, 500), (1, 1000)])

    def test_the_used_area_goes(self):  # BUG-5133
        sheet = self.draw((0, 0, 10, 10), (20, 0, 30, 20))
        self.pull(sheet, 5, 5, 10)
        self.assertEqual(areas.PullAreas.shown(self), [200])
        self.doc.undo()
        self.assertEqual(areas.PullAreas.shown(self), [100, 200])

    def test_the_area_between_two_bodies_joins_both(self):  # BUG-5141
        sheet = self.draw((0, 0, 30, 10), between=(10, 20))
        self.pull(sheet, 5, 5, 10)
        self.pull(sheet, 25, 5, 10)
        solid = self.pull(sheet, 15, 5, 10)
        self.assertEqual(self.bodies(), [(1, 3000)])
        solid.Distance = 5
        self.doc.recompute()
        self.assertEqual(self.bodies(), [(1, 2500)])

    def test_an_area_across_two_touching_bodies_cuts_both(self):  # BUG-5141
        for x in (0, 10):
            box = self.doc.addObject('Part::Box', 'B')
            box.Length = box.Width = box.Height = 10
            box.Placement.Base.x = x
        self.doc.recompute()
        self.pull(self.draw((5, 2, 15, 4), z=10), 6, 3, -3)
        self.assertEqual(self.bodies(), [(1, 970), (1, 970)])
        self.assertEqual(areas.PullAreas.shown(self), [])

    def test_an_enclosure_is_left_alone(self):  # BUG-5144
        self.pull(self.draw((0, 0, 40, 30)), 5, 5, 5)
        self.runop('CFD.ENCLOSURE.BOX', around=next(o.Name for o in self.doc.Objects if o.Visibility and
                                                        getattr(o, 'ResultPolicy', '')), padding={k: Quantity(100.0, 'mm') for k in ('-x', '+x', '-y', '+y', '-z', '+z')})
        before = self.bodies()
        self.pull(self.draw((60, 0, 80, 20)), 70, 10, 30)
        self.assertEqual(self.bodies(), sorted(before + [(1, 12000)]))
        enclosure = next(o for o in self.doc.Objects if getattr(o, 'FoamCADEnclosure', False))
        self.assertEqual(enclosure.FoamCADTransparency, 70)
        cut = self.pull(self.draw((60, 40, 80, 60)), 70, 50, 30, result_policy='cut', target_body=enclosure.Name)
        self.assertEqual(cut.FoamCADTransparency, 70)

    def test_a_second_pull_fills_up(self):  # BUG-5146
        sheet = self.draw((0, 0, 50, 40), (20, 15, 30, 25))
        self.pull(sheet, 25, 20, 9)
        self.pull(sheet, 5, 5, 13)
        self.assertEqual(self.bodies(), [(1, 25600)])
        self.pull(self.draw((20, 15, 30, 25)), 25, 20, 13)
        self.assertEqual(self.bodies(), [(1, 26000)])
        with self.assertRaisesRegex(AssertionError, 'already material'):
            self.pull(self.draw((20, 15, 30, 25)), 25, 20, 13)
        self.pull(self.draw((2, 2, 12, 12)), 5, 5, 20)  # another area, pushed into the body
        self.assertEqual(self.bodies(), [(1, 24700)])

    def test_an_area_that_sticks_out_beside_the_body_builds(self):
        self.pull(self.draw((0, 0, 40, 40)), 5, 5, 20)
        self.pull(self.draw((10, 0, 50, 40)), 45, 5, 20)  # three quarters of it lie in the body
        self.assertEqual(self.bodies(), [(1, 40000)])

    def test_a_merged_body_of_two_solids(self):  # BUG-5216, BUG-5140
        sheet = self.draw((0, 0, 10, 10), (30, 0, 40, 10))
        a = self.pull(sheet, 5, 5, 10)
        b = self.pull(sheet, 35, 5, 10)
        self.runop('CAD.BOOLEAN.FUSE', base=a.Name, tools=[b.Name])
        self.assertEqual(self.bodies(), [(2, 2000)])
        self.pull(self.draw((0, 0, 10, 10)), 5, 5, -5)
        self.assertEqual(self.bodies(), [(2, 2500)])
        with self.assertRaisesRegex(AssertionError, 'already material'):
            self.pull(self.draw((30, 0, 40, 10)), 35, 5, 10)

    def test_a_mirrored_body_is_joined(self):  # BUG-5143
        body = self.pull(self.draw((5, 0, 35, 30)), 10, 10, 20)
        self.runop('CAD.MIRROR', base=body.Name, plane='YZ')
        self.pull(self.draw((25, 10, 60, 20)), 50, 15, 10)
        self.assertIn((1, 20500), self.bodies())

    def test_a_face_pulled_into_a_body_joins_it(self):  # BUG-5140
        for name, x in (('A', 0), ('B', 15)):
            box = self.doc.addObject('Part::Box', name)
            box.Length = box.Width = box.Height = 10
            box.Placement.Base.x = x
        self.doc.recompute()
        side = next(i for i, f in enumerate(self.doc.A.Shape.Faces, 1) if f.CenterOfMass.x > 9.9)
        self.runop('DIRECT.PULL.PLANAR', base='A', faces=[side], distance=Quantity(3.0, 'mm'))
        self.assertEqual(self.bodies(), [(1, 1000), (1, 1300)])
        body = next(o for o in self.doc.Objects if o.Visibility and getattr(o, 'EditKind', ''))
        side = next(i for i, f in enumerate(body.Shape.Faces, 1) if f.CenterOfMass.x > 12.9)
        self.runop('DIRECT.PULL.PLANAR', base=body.Name, faces=[side], distance=Quantity(6.0, 'mm'))
        self.assertEqual(self.bodies(), [(1, 2500)])

    def test_a_refinement_box_is_left_alone(self):  # BUG-5228
        wall = self.doc.addObject('Part::Box', 'Wall')
        wall.Length = wall.Width = wall.Height = 10
        self.doc.recompute()
        self.runop('CFD.REFINEMENT_VOLUME', around=['Wall'], margin=Quantity(5.0, 'mm'))
        top = next(i for i, f in enumerate(wall.Shape.Faces, 1) if f.CenterOfMass.z > 9.9)
        self.runop('DIRECT.PULL.PLANAR', base='Wall', faces=[top], distance=Quantity(20.0, 'mm'))
        self.assertEqual(self.bodies(), [(1, 3000), (1, 16000)])  # the box grew with the wall
        self.pull(self.draw((-3, -3, -1, -1)), -2, -2, 5)
        self.assertEqual(self.bodies(), [(1, 20), (1, 3000), (1, 16000)])

    def test_a_body_is_not_joined_with_what_was_made_of_it(self):  # BUG-5229
        box = self.doc.addObject('Part::Box', 'A')
        box.Length = box.Width = box.Height = 10
        self.doc.recompute()
        side = next(i for i, f in enumerate(box.Shape.Faces, 1) if f.CenterOfMass.x > 9.9)
        for distance in (3.0, 4.0):
            self.runop('DIRECT.PULL.PLANAR', base='A', faces=[side], distance=Quantity(distance, 'mm'))
            self.assertFalse([o.Name for o in self.doc.Objects if getattr(o, 'ResultPolicy', '')])

    def test_the_quick_shape_goes_where_the_pull_goes(self):  # BUG-5131, BUG-5221
        from foamcad.direct.ghost import ghost_pieces
        for turned in (False, True):
            sheet = self.draw((0, 0, 10, 10), (5, 5, 20, 20), turned=turned)
            for distance in (4.0, -4.0):
                (role, shape), = ghost_pieces(self.doc, 'DIRECT.PULL.PLANAR', {
                    'base': sheet.Name, 'faces': [1], 'distance': Quantity(distance, 'mm')})
                self.assertEqual(role, 'moved')
                self.assertAlmostEqual(shape.CenterOfMass.z, distance / 2)

    def test_the_preview_keeps_the_other_areas(self):  # BUG-5137, BUG-5141
        from foamcad.facade import Actor, Command, Source
        from foamcad.facade.preview import geometry_preview
        sheet = self.draw((0, 0, 30, 10), (50, 0, 60, 10), between=(10, 20))
        self.pull(sheet, 5, 5, 10)
        self.pull(sheet, 25, 5, 10)
        rest = next(o for o in self.doc.Objects if hasattr(o, 'UsedAreas') and o.Visibility)
        number = next(i for i, f in enumerate(rest.Shape.Faces, 1) if abs(f.CenterOfMass.x - 15) < 1e-6)
        result = geometry_preview(self.model, Command(
            'DIRECT.PULL.PLANAR', Actor.USER, Source.GUI, self.model.head, 'preview',
            {'base': rest.Name, 'faces': [number], 'result_policy': 'modify', 'distance': Quantity(10.0, 'mm')}))
        drawn = [a.payload for a in result.artifacts if a.kind == 'geometry-preview']
        self.assertEqual(sorted(str(p.get('role')) for p in drawn if not p.get('unchanged')), ['added', 'area'], result.message)
        self.assertEqual(len([p for p in drawn if p.get('role') == 'original']), 2)

    def test_an_offset_of_a_freeform_face_has_a_preview(self):  # BUG-5231
        import math
        from foamcad.facade import Actor, Command, Source
        from foamcad.facade.preview import geometry_preview
        rows = [[FoamApp.Vector(x * 10.0, y * 10.0, 20.0 + 3.0 * math.sin(x * 0.8) * math.cos(y * 0.9))
                 for y in range(4)] for x in range(5)]
        surface = Part.BSplineSurface()
        surface.interpolate(rows)
        body = self.doc.addObject('Part::Feature', 'Freeform')
        solid = Part.makeBox(40, 30, 60).common(surface.toShape().extrude(FoamApp.Vector(0, 0, -50))).Solids[0]
        body.Shape = solid
        self.doc.recompute()
        number = max((i for i, f in enumerate(body.Shape.Faces, 1) if isinstance(f.Surface, Part.BSplineSurface)),
                     key=lambda i: body.Shape.Faces[i - 1].Area)
        for distance in (5.0, -3.0):
            with self.subTest(distance=distance):
                result = geometry_preview(self.model, Command(
                    'DIRECT.OFFSET.FACE', Actor.USER, Source.GUI, self.model.head, 'preview',
                    {'base': 'Freeform', 'faces': [number], 'distance': Quantity(distance, 'mm')}))
                self.assertTrue([a for a in result.artifacts if a.kind == 'geometry-preview'], result.message)

    def test_a_chamfer_moved_past_its_corner(self):  # BUG-5216, session 1016
        from foamcad.direct import stack
        points = [(4.259946271, 0.820465182, 0.0), (11.22289813, 4.821108575, 0.0), (17.7999, 8.6, 5.145885057),
                  (17.7999, 8.6, 14.5), (7.371515786, 2.60825293, 14.5), (4.259946271, 0.820465182, 11.0),
                  (2.408689915, 6.829928121, 0.0), (0.1999, 14.0, 6.5), (18.001339172, 9.942927817, 6.5),
                  (0.1999, 14.0, 11.0), (18.001339172, 9.942927817, 14.5), (4.138749807, 13.102308649, 14.5)]
        body = Part.makeSolid(Part.makeShell([
            Part.Face(Part.makePolygon([FoamApp.Vector(*points[i]) for i in row + row[:1]])) for row in (
                [0, 1, 2, 3, 4, 5], [1, 0, 6], [2, 1, 6, 7, 8], [6, 0, 5, 9, 7], [3, 2, 8, 10], [5, 4, 11, 9],
                [4, 3, 10, 11], [7, 9, 11, 10, 8])]))
        other = Part.makeCylinder(3, 10, FoamApp.Vector(60, 0, 0))
        moved = stack.compute_move_face(Part.makeCompound([body, other]), ['Face5'], 11.5)
        self.assertEqual(len(moved.Solids), 2)
        # up to the corner its two walls make, as for any chamfer (BUG-4278)
        self.assertAlmostEqual(moved.Volume - other.Volume - abs(body.Volume), 8.975, places=3)


if __name__ == '__main__':
    unittest.main()
