"""CAD.DATUM.CREATE plane modes: a plane is always a datum, never a Part::Plane surface.

Expected poses are worked out by hand from the fixture, and compared as plane
equations (unit normal n and offset c with n.x = c) because a datum's origin
within its plane is the Attacher's choice, not the user's.
"""
import math
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4
import sys as _sys
_sys.path.insert(0, str(Path(__file__).resolve().parent))
# Not a bare `import FoamApp`: see _native.py.
from _native import native_foamcad, native_reason
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if __name__ == '__main__':
    for name in tuple(sys.modules):
        if name == 'foamcad' or name.startswith('foamcad.'):
            del sys.modules[name]
from foamcad.facade import Facade, Command, Actor, Source, Quantity
from foamcad.capability import CapabilityRegistry
from foamcad.revision import RevisionGraph
from foamcad.semantic import RegionTable
from foamcad.cad.handlers import register_all

SQ2 = math.sqrt(2.0)


def mm(*values):
    return [Quantity(v, 'mm') for v in values]


class InferPlaneModeTests(unittest.TestCase):
    """The pure part of the contract (runs under plain CPython too)."""

    def test_inference_follows_the_plan(self):
        from foamcad.cad.datum_ops import PLANE_MODES, infer_plane_mode
        cases = {
            ('plane',): 'offset', ('plane', 'line'): 'angle', ('line', 'plane'): 'angle',
            ('point', 'point', 'point'): 'three_points', ('curve',): 'normal_to_curve',
            ('point', 'curve'): 'normal_to_curve', ('plane', 'plane'): 'midplane',
            ('point', 'curved_face'): 'tangent', ('line',): 'normal_to_curve', ('other',): 'auto', (): 'auto',
            ('plane', 'plane', 'plane'): 'auto', ('point', 'point'): 'auto',
        }
        for kinds, mode in cases.items():
            self.assertEqual(infer_plane_mode(list(kinds)), mode, kinds)
            self.assertIn(mode, PLANE_MODES)


@unittest.skipIf(FoamApp is None, native_reason())
class NativeDatumModeTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('DatumModes')
        self.doc_name = self.doc.Name
        self.doc.UndoMode = 1
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)

    def tearDown(self):
        try:
            if FoamApp.getDocument(self.doc_name) is not None:
                FoamApp.closeDocument(self.doc_name)
        except (NameError, ReferenceError):
            pass

    # -------------------------------------------------------------- fixtures
    def box(self, name='Box', length=10, width=20, height=30):
        """Corner at the origin: x 0..10, y 0..20, z 0..30. Face1/2 = -X/+X, 3/4 = -Y/+Y, 5/6 = -Z/+Z."""
        obj = self.doc.addObject('Part::Box', name)
        obj.Length, obj.Width, obj.Height = length, width, height
        self.doc.recompute()
        return obj

    def feature(self, name, shape):
        import Part
        obj = self.doc.addObject('Part::Feature', name)
        obj.Shape = shape
        self.doc.recompute()
        return obj

    def sub_at(self, obj, kind, *points):
        """Name of the Edge/Vertex of `obj` whose ends are the given world points."""
        wanted = [FoamApp.Vector(*p) for p in points]
        for index, element in enumerate(getattr(obj.Shape, 'Edges' if kind == 'Edge' else 'Vertexes'), 1):
            ends = [v.Point for v in (element.Vertexes if kind == 'Edge' else [element])]
            if len(ends) == len(wanted) and all(
                    any((a - b).Length < 1e-6 for a in ends) for b in wanted):
                return f'{obj.Name}.{kind}{index}'
        self.fail(f'{obj.Name} has no {kind} at {points}')

    def datum(self, **params):
        result = self.facade.execute(Command('CAD.DATUM.CREATE', Actor.USER, Source.GUI,
                                             self.facade.head, uuid4().hex, params))
        self.assertTrue(result.succeeded, result.message)
        return self.doc.getObject(result.created[0].identifier)

    def refused(self, **params):
        before = len(self.doc.Objects)
        result = self.facade.execute(Command('CAD.DATUM.CREATE', Actor.USER, Source.GUI,
                                             self.facade.head, uuid4().hex, params))
        self.assertFalse(result.succeeded, params)
        self.assertEqual(len(self.doc.Objects), before, params)
        return result

    def pose(self, obj):
        """(unit normal, c) of the datum plane: points x with n.x = c."""
        placement = obj.getGlobalPlacement()
        n = placement.Rotation.multVec(FoamApp.Vector(0, 0, 1))
        return n, n.dot(placement.Base)

    def assertPlane(self, obj, normal, c, msg=None):
        n, actual = self.pose(obj)
        length = math.sqrt(sum(v * v for v in normal))
        expected = [v / length for v in normal]
        for got, want in zip((n.x, n.y, n.z), expected):
            self.assertAlmostEqual(got, want, places=6, msg=f'{msg} normal {tuple(n)}')
        self.assertAlmostEqual(actual, c / length, places=6, msg=f'{msg} offset')

    def assertSamePlane(self, obj, normal, c, msg=None):
        """As assertPlane, but either side of the plane may be 'up'."""
        n, actual = self.pose(obj)
        length = math.sqrt(sum(v * v for v in normal))
        sign = 1 if n.dot(FoamApp.Vector(*normal)) > 0 else -1
        self.assertPlane(obj, [sign * v for v in normal], sign * c, msg)

    # ------------------------------------------------------- K1: always a datum
    def test_world_plane_is_a_datum_never_a_surface(self):
        """BUG (datum-tool audit D1): a plane with no reference was a Part::Plane BRep surface."""
        for plane in ('XY', 'XZ', 'YZ'):
            obj = self.datum(plane=plane)
            self.assertEqual(obj.TypeId, 'Part::DatumPlane', plane)
            self.assertFalse(obj.isDerivedFrom('Part::Feature'))
        self.assertEqual(len([o for o in self.doc.Objects if o.TypeId == 'Part::Plane']), 0)

    def test_world_plane_in_a_body_is_a_partdesign_plane(self):
        obj = self.datum(plane='XZ', body=True)
        self.assertEqual(obj.TypeId, 'PartDesign::Plane')

    def test_legacy_pose_semantics(self):
        """Normals (XZ is -Y, YZ is +X), offset along local Z, rotation about local axis, position."""
        for plane, normal in (('XY', (0, 0, 1)), ('XZ', (0, -1, 0)), ('YZ', (1, 0, 0))):
            self.assertPlane(self.datum(plane=plane, offset=Quantity(2, 'cm')), normal, 20, plane)
        self.assertPlane(self.datum(plane='XY', position=mm(-30, -30, 450)), (0, 0, 1), 450)
        # rotation 90 deg about local X turns +Z into -Y (right-handed)
        self.assertPlane(self.datum(plane='XY', rotation=Quantity(90, 'deg'), axis='X'), (0, -1, 0), 0)
        # default axis is Z: a turn about the normal leaves the plane where it was
        self.assertPlane(self.datum(plane='XY', offset=Quantity(5, 'mm'), rotation=Quantity(40, 'deg')),
                         (0, 0, 1), 5)

    def test_legacy_support_routes_to_a_reference(self):
        box = self.box()
        datum = self.datum(support=box.Name, support_face=6, offset=Quantity(2, 'mm'),
                           rotation=Quantity(30, 'deg'), axis='X')
        self.assertEqual(datum.TypeId, 'Part::DatumPlane')
        self.assertEqual(datum.MapMode, 'FlatFace')
        self.assertAlmostEqual(datum.AttachmentOffset.Rotation.Angle, math.pi / 6)
        base = self.datum(plane='XY', offset=Quantity(10, 'mm'))
        on_plane = self.datum(support=base.Name, offset=Quantity(5, 'mm'))
        self.assertEqual(on_plane.MapMode, 'ObjectXY')
        self.assertPlane(on_plane, (0, 0, 1), 15)

    def test_legacy_refusals_create_nothing(self):
        box = self.box()
        before = len(self.doc.Objects)
        for params in ({'size': Quantity(0, 'mm')}, {'axis': 'bad'}, {'support': 'Missing', 'support_face': 1},
                       # position with offset is accepted since BUG-3440 (test_primitive_placement_native)
                       {'position': mm(1, 2, 3), 'support': box.Name, 'support_face': 6},
                       {'support': box.Name, 'support_face': 6, 'plane': 'XZ'},
                       {'plane': 'AB'}):
            self.refused(**params)
        self.assertEqual(len(self.doc.Objects), before)

    def test_size_sets_a_partdesign_plane(self):
        plane = self.datum(plane='XY', body=True, size=Quantity(40, 'mm'))
        self.assertEqual(plane.ResizeMode, 'Manual')
        self.assertEqual((plane.Length.Value, plane.Width.Value), (40.0, 40.0))
        self.datum(plane='XY', size=Quantity(40, 'mm'))  # Part::DatumPlane: the side of the drawn square (BUG-4707)

    # ----------------------------------------------------------------- offset
    def test_offset_from_a_face_follows_it(self):
        box = self.box()
        datum = self.datum(reference=f'{box.Name}.Face6', mode='offset', offset=Quantity(5, 'mm'))
        self.assertEqual(datum.MapMode, 'FlatFace')
        self.assertPlane(datum, (0, 0, 1), 35)
        box.Placement = FoamApp.Placement(FoamApp.Vector(0, 0, 4), FoamApp.Rotation())
        self.doc.recompute()
        self.assertPlane(datum, (0, 0, 1), 39)

    def test_inferred_offset_from_a_whole_datum_plane(self):
        """Select first: a whole datum plane is a plane reference (audit D2)."""
        base = self.datum(plane='XY', offset=Quantity(10, 'mm'))
        datum = self.datum(reference=base.Name, offset=Quantity(5, 'mm'))  # mode left to infer
        self.assertEqual(datum.MapMode, 'ObjectXY')
        self.assertPlane(datum, (0, 0, 1), 15)
        base.Placement = FoamApp.Placement(FoamApp.Vector(0, 0, 20), FoamApp.Rotation())
        self.doc.recompute()
        self.assertPlane(datum, (0, 0, 1), 25)

    def test_flip_reverses_normal_and_offset_direction(self):
        box = self.box()
        datum = self.datum(reference=f'{box.Name}.Face6', offset=Quantity(5, 'mm'), flip=True)
        self.assertTrue(datum.MapReversed)
        self.assertPlane(datum, (0, 0, -1), -25)  # offset now runs down the reversed normal: z = 25
        free = self.datum(plane='XY', flip=True)
        self.assertPlane(free, (0, 0, -1), 0)

    def test_auto_and_raw_modes(self):
        box = self.box()
        self.assertEqual(self.datum(reference=f'{box.Name}.Face6', mode='auto').MapMode, 'FlatFace')
        self.assertEqual(self.datum(reference=box.Name, mode='ObjectXY').MapMode, 'ObjectXY')

    # ------------------------------------------------------------------ angle
    def test_angle_about_a_datum_line_is_hand_computed(self):
        """XY plane (n=+Z) turned 90 deg about the line y=5,z=0 along +X: Rot(X,90)(Z) = -Y; c = -5."""
        base = self.datum(plane='XY')
        line = self.datum(kind='axis', axis='X', position=mm(0, 5, 0))
        datum = self.datum(reference=[base.Name, line.Name], mode='angle', angle=Quantity(90, 'deg'))
        self.assertEqual(datum.MapMode, 'ObjectXY')
        self.assertPlane(datum, (0, -1, 0), -5)
        # attached to the plane: moving it by +2 in y carries the angled plane along (decision 3)
        base.Placement = FoamApp.Placement(FoamApp.Vector(0, 2, 0), FoamApp.Rotation())
        self.doc.recompute()
        self.assertPlane(datum, (0, -1, 0), -7)

    def test_angle_about_a_box_edge_is_inferred_and_contains_the_hinge(self):
        box = self.box()
        edge = self.sub_at(box, 'Edge', (0, 0, 0), (10, 0, 0))
        datum = self.datum(reference=[f'{box.Name}.Face5', edge], angle=Quantity(30, 'deg'))  # mode inferred
        n, c = self.pose(datum)
        n0 = FoamApp.Vector(0, 0, -1)  # Face5 is the bottom face, outward normal -Z
        direction = self.doc.getObject(box.Name).Shape.getElement(edge.split('.')[1])
        d = direction.Vertexes[-1].Point - direction.Vertexes[0].Point
        d.normalize()
        expected = FoamApp.Rotation(d, 30).multVec(n0)
        for got, want in zip(tuple(n), tuple(expected)):
            self.assertAlmostEqual(got, want, places=6)
        self.assertAlmostEqual(abs(n.dot(n0)), math.cos(math.radians(30)), places=6)
        self.assertAlmostEqual(n.dot(d), 0, places=6)
        self.assertAlmostEqual(c, 0, places=6)  # the hinge line passes through the origin

    def test_angle_needs_a_hinge(self):
        box = self.box()
        self.refused(reference=[f'{box.Name}.Face5'], mode='angle', angle=Quantity(30, 'deg'))

    # ------------------------------------------------------------ three points
    def test_three_points_follow_their_vertices(self):
        box = self.box()
        refs = [self.sub_at(box, 'Vertex', p) for p in ((0, 0, 0), (10, 0, 0), (0, 20, 0))]
        datum = self.datum(reference=refs)  # mode inferred from three vertices
        self.assertEqual(datum.MapMode, 'ThreePointsPlane')
        self.assertPlane(datum, (0, 0, 1), 0)  # (p2-p1) x (p3-p1) = X x Y = +Z
        box.Placement = FoamApp.Placement(FoamApp.Vector(0, 0, 7), FoamApp.Rotation())
        self.doc.recompute()
        self.assertPlane(datum, (0, 0, 1), 7)

    # ---------------------------------------------------------- normal to curve
    def test_normal_to_curve_at_a_parameter_and_a_vertex(self):
        import Part
        line = self.feature('Line', Part.makeLine(FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 40)))
        datum = self.datum(reference=f'{line.Name}.Edge1', mode='normal_to_curve', parameter=0.25)
        self.assertSamePlane(datum, (0, 0, 1), 10)
        top = self.sub_at(line, 'Vertex', (0, 0, 40))
        at_vertex = self.datum(reference=[f'{line.Name}.Edge1', top])  # inferred: curve + point
        self.assertEqual(at_vertex.MapMode, 'NormalToEdge')
        self.assertSamePlane(at_vertex, (0, 0, 1), 40)
        line.Placement = FoamApp.Placement(FoamApp.Vector(0, 0, 3), FoamApp.Rotation())
        self.doc.recompute()
        self.assertSamePlane(datum, (0, 0, 1), 13)

    def test_normal_to_a_circle_quarter_point(self):
        import Part
        circle = self.feature('Circle', Part.makeCircle(10))
        datum = self.datum(reference=f'{circle.Name}.Edge1', mode='normal_to_curve', parameter=0.25)
        # start (10,0,0), quarter turn -> (0,10,0) where the tangent is +-X
        self.assertSamePlane(datum, (1, 0, 0), 0)
        self.assertAlmostEqual(datum.getGlobalPlacement().Base.y, 10, places=6)

    def test_parameter_out_of_range_is_refused(self):
        import Part
        line = self.feature('Line', Part.makeLine(FoamApp.Vector(0, 0, 0), FoamApp.Vector(0, 0, 40)))
        self.refused(reference=f'{line.Name}.Edge1', mode='normal_to_curve', parameter=1.5)

    # --------------------------------------------------------------- midplane
    def test_midplane_between_parallel_faces(self):
        box = self.box()
        datum = self.datum(reference=[f'{box.Name}.Face5', f'{box.Name}.Face6'])  # inferred
        self.assertSamePlane(datum, (0, 0, 1), 15)

    def test_midplane_bisects_angled_planes(self):
        """YZ (n=+X, c=0) and XZ moved to y=4 (n=-Y, c=-4): signed-equal-distance plane is x+y=4."""
        first = self.datum(plane='YZ')
        second = self.datum(plane='XZ', position=mm(0, 4, 0))
        datum = self.datum(reference=[first.Name, second.Name], mode='midplane')
        self.assertPlane(datum, (1, 1, 0), 4)
        for point in ((4, 0, 0), (0, 4, 0), (2, 2, 9)):
            self.assertAlmostEqual(self.pose(datum)[0].dot(FoamApp.Vector(*point)), self.pose(datum)[1], places=6)

    # ---------------------------------------------------------------- tangent
    def test_tangent_to_a_cylinder_at_a_vertex(self):
        cylinder = self.doc.addObject('Part::Cylinder', 'Cyl')
        cylinder.Radius, cylinder.Height = 5, 40
        self.doc.recompute()
        vertex = self.sub_at(cylinder, 'Vertex', (5, 0, 0))
        datum = self.datum(reference=[f'{cylinder.Name}.Face1', vertex])  # inferred: curved face + point
        self.assertEqual(datum.MapMode, 'TangentPlane')
        self.assertSamePlane(datum, (1, 0, 0), 5)

    # ------------------------------------------------------------ body + reopen
    def test_computed_mode_survives_reopen(self):
        base = self.datum(plane='XY')
        line = self.datum(kind='axis', axis='X', position=mm(0, 5, 0))
        datum = self.datum(reference=[base.Name, line.Name], mode='angle', angle=Quantity(90, 'deg'))
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'datum.FCStd')
            self.doc.saveAs(path)
            reopened = FoamApp.openDocument(path)
            try:
                restored = reopened.getObject(datum.Name)
                self.assertEqual(restored.TypeId, 'Part::DatumPlane')
                reopened.recompute()
                n = restored.Placement.Rotation.multVec(FoamApp.Vector(0, 0, 1))
                self.assertAlmostEqual(n.y, -1, places=6)
            finally:
                FoamApp.closeDocument(reopened.Name)

    # --------------------------------------------- K2: a Part::DatumPlane is a plane
    def run_op(self, command_id, **params):
        result = self.facade.execute(Command(command_id, Actor.USER, Source.GUI,
                                             self.facade.head, uuid4().hex, params))
        self.assertTrue(result.succeeded, result.message)
        return result

    def test_sketch_attaches_to_a_whole_datum_plane(self):
        datum = self.datum(plane='XY', offset=Quantity(10, 'mm'))
        self.assertEqual(datum.TypeId, 'Part::DatumPlane')
        result = self.run_op('CAD.SKETCH.CREATE', support=datum.Name, name='OnDatum')
        sketch = self.doc.getObject('OnDatum')
        self.assertEqual(sketch.AttachmentSupport[0][0].Name, datum.Name)
        self.assertAlmostEqual(sketch.Placement.Base.z, 10, places=6)
        self.assertAlmostEqual(sketch.Placement.Rotation.multVec(FoamApp.Vector(0, 0, 1)).z, 1, places=6)

    def test_mirror_about_a_whole_datum_plane(self):
        box = self.box('Slab')
        box.Placement = FoamApp.Placement(FoamApp.Vector(5, 0, 0), FoamApp.Rotation())  # x 5..15
        self.doc.recompute()
        datum = self.datum(plane='YZ')  # x = 0, normal +X
        result = self.run_op('CAD.MIRROR', base=box.Name, plane=datum.Name, name='Mirrored')
        mirrored = [self.doc.getObject(ref.identifier) for ref in result.created]
        boxes = [o.Shape.BoundBox for o in mirrored if getattr(o, 'Shape', None) is not None
                 and not o.Shape.isNull() and o.Shape.Solids]
        self.assertTrue(boxes, [o.Name for o in mirrored])
        self.assertAlmostEqual(boxes[0].XMin, -15, places=5)
        self.assertAlmostEqual(boxes[0].XMax, -5, places=5)

    def test_refused_requests_leave_nothing(self):
        box = self.box()
        self.refused(reference=f'{box.Name}.Face6', mode='three_points')
        self.refused(reference=f'{box.Name}.Face6', mode='Bogus')
        self.refused(reference=f'{box.Name}.Face99')


if __name__ == '__main__':
    unittest.main()
