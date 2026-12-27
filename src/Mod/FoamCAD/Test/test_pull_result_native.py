"""Native geometry and persistence qualification for explicit Pull policies."""
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4
import unittest as _unittest
import sys as _sys
from pathlib import Path as _P
_sys.path.insert(0, str(_P(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

# Module-level SkipTest, not a bare `import FoamApp`. These imports cannot be
# deferred into setUp, and without the native runtime the loader reports the
# module as an ERROR -- which reads as a broken product. A stub FoamCAD left in
# sys.modules by another test module satisfies a bare import and makes it worse:
# the module loads, then dies on the first `Part` reference. See _native.py.
if native_foamcad() is None:
    def setUpModule():  # a SkipTest raised at import escapes `python -m unittest Test.test_pull_result_native`
        raise _unittest.SkipTest(native_reason())
else:

    import FoamApp
    import Part
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    # Purge only a foamcad imported from elsewhere (e.g. build/release under
    # FoamCADCmd). Purging this tree's own copy mid-collection left modules
    # loaded earlier holding the old classes while later imports got new ones
    # (BUG-132: `QueryStatus.ANSWERED is not QueryStatus.ANSWERED`).
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for name in tuple(sys.modules):
            if name == 'foamcad' or name.startswith('foamcad.'):
                del sys.modules[name]  # test-hygiene-ok: BUG-132: only when a foamcad from another tree (the build, under FoamCADCmd) is loaded
    from foamcad.facade import Facade, Command, Actor, Source, Quantity
    from foamcad.cad.handlers import register_all
    from foamcad.direct.handlers import register_all as register_direct
    from foamcad.capability import CapabilityRegistry
    from foamcad.revision import RevisionGraph
    from foamcad.semantic import RegionTable
    from foamcad.facade.preview import geometry_preview


class PullPolicyTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('PullPolicies')
        self.doc.UndoMode = 1
        self.model = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                            capabilities=CapabilityRegistry.from_csv())
        register_all(self.model)
        register_direct(self.model)
        result = self.runop('CAD.PRIMITIVE.CREATE', kind='box', length=10, width=10, height=10, name='Box')
        self.assertTrue(result.succeeded, result.message)
        self.base = self.doc.getObject('Box')
        self.top = next(i+1 for i, f in enumerate(self.base.Shape.Faces) if f.CenterOfMass.z > 9.9)

    def tearDown(self):
        if self.doc.Name in FoamApp.listDocuments():
            FoamApp.closeDocument(self.doc.Name)

    def command(self, op='DIRECT.PULL.PLANAR', **params):
        params = {key: Quantity(value, 'mm') if key in ('length', 'width', 'height', 'distance') else value
                  for key, value in params.items()}
        return Command(op, Actor.USER, Source.GUI, self.model.head, uuid4().hex, params)

    def runop(self, op='DIRECT.PULL.PLANAR', **params):
        return self.model.execute(self.command(op, **params))

    def pull(self, policy, distance=2, **extra):
        return self.runop(base='Box', faces=[self.top], distance=distance, result_policy=policy, **extra)

    def result(self, response):
        self.assertTrue(response.succeeded, response.message)
        return self.doc.getObject(response.created[-1].identifier)

    def test_new_body_preserves_source_and_is_editable(self):
        obj = self.result(self.pull('new_body'))
        self.assertAlmostEqual(obj.Shape.Volume, 200)
        self.assertTrue(self.base.Visibility)
        obj.Distance = 4
        self.doc.recompute()
        self.assertAlmostEqual(obj.Shape.Volume, 400)

    def test_join(self):
        obj = self.result(self.pull('join', target_body='Box'))
        self.assertAlmostEqual(obj.Shape.Volume, 1200)

    def test_cut(self):
        obj = self.result(self.pull('cut', -2, target_body='Box'))
        self.assertAlmostEqual(obj.Shape.Volume, 800)

    def test_missing_target_rolls_back(self):
        before = tuple(o.Name for o in self.doc.Objects)
        response = self.pull('join')
        self.assertFalse(response.succeeded)
        self.assertEqual(before, tuple(o.Name for o in self.doc.Objects))

    def test_no_intersection_cut_refused(self):
        self.assertFalse(self.pull('cut', target_body='Box').succeeded)
        self.assertAlmostEqual(self.base.Shape.Volume, 1000)

    def test_zero_refused(self):
        self.assertFalse(self.pull('new_body', 0).succeeded)

    def test_component(self):
        obj = self.result(self.pull('new_component', component_name='Wing'))
        self.assertEqual(obj.getParentGeoFeatureGroup().Label, 'Wing')
        self.assertIsNone(self.base.getParentGeoFeatureGroup())
        self.assertAlmostEqual(obj.Shape.Volume, 200)

    def test_single_undo_restores_source(self):
        obj = self.result(self.pull('cut', -2, target_body='Box'))
        name = obj.Name
        self.doc.undo()
        self.assertIsNone(self.doc.getObject(name))
        self.assertAlmostEqual(self.doc.Box.Shape.Volume, 1000)
        self.doc.redo()
        self.assertAlmostEqual(self.doc.getObject(name).Shape.Volume, 800)

    def test_moved_result_component_stays_moved_on_dimension_edit(self):
        from foamcad.direct.pull_result import world_shape
        obj = self.result(self.pull('new_component'))
        component = obj.getParentGeoFeatureGroup()
        component.Placement.Base = FoamApp.Vector(20, 0, 0)
        obj.Distance = 3
        self.doc.recompute()
        self.assertAlmostEqual(world_shape(obj).BoundBox.XMin, 20)
        self.assertAlmostEqual(obj.Shape.Volume, 300)

    def test_sketch_with_hole_preserves_void(self):
        sketch = self.doc.addObject('Sketcher::SketchObject', 'Profile')
        for radius in (5, 2):
            sketch.addGeometry(Part.Circle(FoamApp.Vector(), FoamApp.Vector(0,0,1), radius), False)
        self.doc.recompute()
        obj = self.result(self.runop('DIRECT.PULL.SKETCH_REGION', base='Profile',
                                    distance=3, result_policy='new_body'))
        self.assertAlmostEqual(obj.Shape.Volume, 63 * 3.141592653589793)

    def test_separate_body_retained_in_semantic_inventory(self):
        from foamcad.facade.dispatch import top_level_objects
        from foamcad.query.read_models import ReadModels
        obj = self.result(self.pull('new_component'))
        names = [o.Name for o in top_level_objects(self.doc)]
        component = next(parent for parent in self.doc.Objects
                         if parent.TypeId == 'App::Part' and obj in parent.Group)
        # BUG-005: a component's Shape is its members' compound, so the
        # member body stands in for it.
        self.assertNotIn(component.Name, names)
        self.assertIn(obj.Name, names)
        self.assertIsNotNone(self.doc.getObject('Box'))
        self.assertTrue(obj.Shape.isValid())
        self.assertAlmostEqual(obj.Shape.Volume, 200)
        inventory = ReadModels(document=self.doc, graph=self.model._graph,
                               regions=self.model._regions).document_inventory()
        rows = {row['name']: row for row in inventory['objects']}
        self.assertIn(obj.Name, rows)
        self.assertIn('Box', rows)
        self.assertTrue(rows[obj.Name]['has_shape'])
        self.assertTrue(rows[obj.Name]['is_top_level'])
        self.assertIn(obj.Name, inventory['top_level'])

    def test_relative_rotation_preserves_existing_orientation(self):
        self.base.Placement.Rotation = FoamApp.Rotation(FoamApp.Vector(0,0,1), 30)
        response = self.runop('DIRECT.MOVE.BODY', base='Box',
                              rotation=Quantity(15, 'deg'), axis='Z', relative_rotation=True)
        self.assertTrue(response.succeeded, response.message)
        self.assertAlmostEqual(self.base.Placement.Rotation.Angle * 180 / 3.141592653589793, 45)

    def test_rotated_source_component(self):
        component = self.doc.addObject('App::Part', 'Assembly')
        component.addObject(self.base)
        component.Placement = FoamApp.Placement(FoamApp.Vector(30, 0, 0), FoamApp.Rotation(FoamApp.Vector(0,1,0), 90))
        self.doc.recompute()
        obj = self.result(self.pull('new_body'))
        # F-2-14: the result is held by the component, so its Shape is in the component's frame and the model shows it
        # at container * Shape. Reading the world number X 40 off the Shape asked for the component's place twice.
        self.assertIs(obj.getParentGeoFeatureGroup(), component)
        shape = obj.Shape.copy()
        shape.transformShape((obj.getGlobalPlacement() * obj.Placement.inverse()).toMatrix(), True)
        box = shape.BoundBox
        # local x 0..10, y 0..10, z 10..12; turned 90 deg about Y: (x, y, z) -> (30 + z, y, -x)
        for got, want in zip((box.XMin, box.XMax, box.YMin, box.YMax, box.ZMin, box.ZMax), (40, 42, 0, 10, -10, 0)):
            self.assertAlmostEqual(got, want)
        self.assertAlmostEqual(shape.Volume, 200)

    def test_preview_keeps_both_bodies_and_source_unchanged(self):
        before = (self.model.head, len(self.doc.Objects), self.doc.UndoCount)
        response = geometry_preview(self.model, self.command(base='Box', faces=[self.top],
                                    distance=2, result_policy='new_body'))
        self.assertEqual(len(response.artifacts), 2, response.message)
        self.assertAlmostEqual(sum(a.payload['volume'] for a in response.artifacts), 1200)
        self.assertEqual(before, (self.model.head, len(self.doc.Objects), self.doc.UndoCount))

    def test_save_reopen_edit(self):
        obj = self.result(self.pull('new_body'))
        with tempfile.TemporaryDirectory() as path:
            filename = str(Path(path) / 'Pull.FCStd')
            name = obj.Name
            self.doc.saveAs(filename)
            FoamApp.closeDocument(self.doc.Name)
            reopened = FoamApp.openDocument(filename)
            self.doc = reopened
            restored = reopened.getObject(name)
            restored.Distance = 3
            reopened.recompute()
            self.assertAlmostEqual(restored.Shape.Volume, 300)


    # TI-A-23: both sides, through all, thin wall, direction and face copy.
    def test_symmetric_new_body_straddles_the_face(self):
        obj = self.result(self.pull('new_body', symmetric=True))
        self.assertAlmostEqual(obj.Shape.Volume, 400)
        self.assertAlmostEqual(obj.Shape.BoundBox.ZMin, 8)
        self.assertAlmostEqual(obj.Shape.BoundBox.ZMax, 12)

    def test_modify_with_options_joins_or_cuts_the_same_body(self):
        obj = self.result(self.pull('modify', symmetric=True))
        self.assertEqual(obj.ResultPolicy, 'join')
        self.assertIs(obj.TargetBody, self.base)
        # ISSUE-24: Both sides + Modify moves the opposite face out too.
        self.assertAlmostEqual(obj.Shape.Volume, 1400)
        self.assertAlmostEqual(obj.Shape.BoundBox.ZMin, -2)
        self.assertAlmostEqual(obj.Shape.BoundBox.ZMax, 12)
        self.assertTrue(obj.Symmetric)

    def test_symmetric_modify_shrinks_both_sides(self):
        obj = self.result(self.pull('modify', -2, symmetric=True))
        self.assertEqual(obj.ResultPolicy, 'cut')
        self.assertAlmostEqual(obj.Shape.Volume, 600)
        self.assertAlmostEqual(obj.Shape.BoundBox.ZMin, 2)
        self.assertAlmostEqual(obj.Shape.BoundBox.ZMax, 8)

    def test_draft_combines_with_result_and_both_sides(self):
        from math import radians, tan
        t = 2 * tan(radians(10))
        frustum = 2 * (100 - t * 20 + 4.0 / 3.0 * t * t)
        taper = Quantity(10, 'deg')
        one = self.result(self.pull('new_body', taper=taper))
        self.assertAlmostEqual(one.Shape.Volume, frustum, places=4)
        both = self.result(self.pull('new_body', symmetric=True, taper=taper))
        self.assertAlmostEqual(both.Shape.Volume, 2 * frustum, places=4)
        slanted = self.result(self.pull('new_body', direction='Z', taper=taper))
        self.assertAlmostEqual(slanted.Shape.Volume, frustum, places=4)
        self.assertFalse(self.pull('new_body', taper=taper, thickness=Quantity(1, 'mm')).succeeded)
        self.assertFalse(self.pull('copy_face', taper=taper).succeeded)

    def test_direction_reference_follows_the_reference(self):
        result = self.runop('CAD.PRIMITIVE.CREATE', kind='box', length=1, width=1, height=5, name='Ref')
        self.assertTrue(result.succeeded, result.message)
        ref = self.doc.getObject('Ref')
        ref.Placement.Base = FoamApp.Vector(20, 0, 0)
        self.doc.recompute()
        edge = next(i + 1 for i, e in enumerate(ref.Shape.Edges)
                    if abs((e.Vertexes[-1].Point - e.Vertexes[0].Point).z) > 4)
        obj = self.result(self.pull('new_body', direction='Ref.Edge%d' % edge))
        self.assertAlmostEqual(obj.Shape.Volume, 200)
        self.assertIs(obj.DirectionLink[0], ref)
        ref.Placement.Rotation = FoamApp.Rotation(FoamApp.Vector(0, 1, 0), 45)
        self.doc.recompute()
        self.assertAlmostEqual(obj.Shape.Volume, 200 * 2 ** -0.5)
        self.assertAlmostEqual(abs(obj.Direction.x), 2 ** -0.5)

    def test_move_copy_is_parametric(self):
        pulled = self.result(self.pull('new_body'))
        moved = self.runop('DIRECT.MOVE.BODY', base=pulled.Name, copy=True,
                           position=[Quantity(20, 'mm'), Quantity(0, 'mm'), Quantity(0, 'mm')])
        self.assertTrue(moved.succeeded, moved.message)
        copy = self.doc.getObject(moved.created[-1].identifier)
        self.assertEqual(copy.TypeId, pulled.TypeId)
        self.assertTrue(hasattr(copy, 'Distance'))
        self.assertAlmostEqual(copy.Placement.Base.x, 20)
        self.assertAlmostEqual(pulled.Placement.Base.x, 0)
        copy.Distance = 3
        self.doc.recompute()
        self.assertAlmostEqual(copy.Shape.Volume, 300)
        self.assertAlmostEqual(pulled.Shape.Volume, 200)

    def test_thin_wall_new_body_and_modify(self):
        wall = Quantity(1, 'mm')
        obj = self.result(self.pull('new_body', thickness=wall))
        self.assertAlmostEqual(obj.Shape.Volume, 72)
        joined = self.result(self.pull('modify', 2, thickness=wall))
        self.assertAlmostEqual(joined.Shape.Volume, 1072)

    def test_thin_wall_thicker_than_face_refused(self):
        self.assertFalse(self.pull('new_body', thickness=Quantity(6, 'mm')).succeeded)

    def test_through_all_cuts_through_the_target(self):
        result = self.runop('CAD.PRIMITIVE.CREATE', kind='box', length=4, width=4, height=4, name='Peg')
        self.assertTrue(result.succeeded, result.message)
        peg = self.doc.getObject('Peg')
        peg.Placement.Base = FoamApp.Vector(3, 3, 10)
        self.doc.recompute()
        top = next(i + 1 for i, f in enumerate(peg.Shape.Faces) if f.CenterOfMass.z > 13.9)
        obj = self.result(self.runop(base='Peg', faces=[top], distance=0, result_policy='cut',
                                     target_body='Box', through_all=True))
        self.assertAlmostEqual(obj.Shape.Volume, 840)

    def test_through_all_reaches_visible_solids_source_and_target_only(self):
        # BUG-4360: hidden Boolean stages cost 30-77 ms each to box and reached bodies the user cannot see
        for name, z in (('Peg', 10), ('Far', -30)):
            self.assertTrue(self.runop('CAD.PRIMITIVE.CREATE', kind='box', length=4, width=4, height=4,
                                       name=name).succeeded)
            self.doc.getObject(name).Placement.Base = FoamApp.Vector(3, 3, z)
        self.doc.recompute()
        peg, far = self.doc.getObject('Peg'), self.doc.getObject('Far')
        top = next(i + 1 for i, f in enumerate(peg.Shape.Faces) if f.CenterOfMass.z > 13.9)
        reach = self.result(self.runop(base='Peg', faces=[top], distance=-1, result_policy='new_body',
                                       through_all=True))
        self.assertAlmostEqual(reach.Shape.Volume, 16 * 44)              # down to Far's bottom, z = -30
        far.Visibility = reach.Visibility = False
        self.doc.recompute()
        self.assertAlmostEqual(self.result(self.runop(base='Peg', faces=[top], distance=-1, result_policy='new_body',
                                                      through_all=True)).Shape.Volume, 16 * 14)  # Box's bottom
        self.base.Visibility = False                                     # the Cut target always counts
        cut = self.result(self.runop(base='Peg', faces=[top], distance=0, result_policy='cut',
                                     target_body='Box', through_all=True))
        self.assertAlmostEqual(cut.Shape.Volume, 840)
        peg.Visibility = False                                           # the source too, on a later recompute
        cut.touch()
        self.doc.recompute()
        self.assertAlmostEqual(cut.Shape.Volume, 840)

    def test_through_all_with_nothing_beyond_refused(self):
        self.assertFalse(self.pull('new_body', 1, through_all=True).succeeded)

    def test_direction_axis_vector_and_reference(self):
        slanted = self.result(self.pull('new_body', direction=(1, 0, 1)))
        self.assertAlmostEqual(slanted.Shape.Volume, 200 * 2 ** -0.5)
        self.assertAlmostEqual(slanted.Shape.BoundBox.XMax, 10 + 2 ** 0.5)
        slanted.Visibility = False  # BUG-5140: the next pull would run into it and join it
        edge = next(i + 1 for i, e in enumerate(self.base.Shape.Edges)
                    if abs((e.Vertexes[-1].Point - e.Vertexes[0].Point).z) > 9)
        along = self.result(self.pull('modify', 3, direction='Box.Edge%d' % edge))
        self.assertAlmostEqual(abs(along.Shape.Volume), 1300)
        self.assertFalse(self.pull('new_body', direction='X').succeeded)
        self.assertFalse(self.pull('new_body', direction='Box.Edge99').succeeded)

    def test_copy_face_leaves_the_body(self):
        obj = self.result(self.pull('copy_face', 5))
        self.assertEqual(len(obj.Shape.Solids), 0)
        self.assertAlmostEqual(obj.Shape.Area, 100)
        self.assertAlmostEqual(obj.Shape.BoundBox.ZMin, 15)
        self.assertTrue(self.base.Visibility)
        self.assertAlmostEqual(self.base.Shape.Volume, 1000)

    def test_option_previews(self):
        for extra, policy in (({'symmetric': True}, 'modify'), ({}, 'copy_face'),
                              ({'thickness': Quantity(1, 'mm')}, 'new_body')):
            before = (self.model.head, len(self.doc.Objects))
            response = geometry_preview(self.model, self.command(
                base='Box', faces=[self.top], distance=2, result_policy=policy, **extra))
            self.assertTrue(response.artifacts, (policy, response.message))
            self.assertIn('added', [a.payload.get('role') for a in response.artifacts], policy)
            self.assertEqual(before, (self.model.head, len(self.doc.Objects)))

    def test_options_survive_save_reopen(self):
        obj = self.result(self.pull('new_body', symmetric=True, thickness=Quantity(1, 'mm')))
        with tempfile.TemporaryDirectory() as path:
            filename = str(Path(path) / 'PullOptions.FCStd')
            name = obj.Name
            self.doc.saveAs(filename)
            FoamApp.closeDocument(self.doc.Name)
            self.doc = FoamApp.openDocument(filename)
            restored = self.doc.getObject(name)
            restored.Distance = 3
            self.doc.recompute()
            self.assertAlmostEqual(restored.Shape.Volume, 36 * 6)

    def test_draft_still_routes_to_conical(self):
        response = self.runop('DIRECT.PULL.CONICAL', base='Box', faces=[self.top],
                              distance=2, taper=Quantity(10, 'deg'))
        self.assertTrue(response.succeeded, response.message)


class RotateFaceTests(unittest.TestCase):
    """ISSUE-23: Move Face › Rotate re-solves neighbours and takes several faces."""

    @staticmethod
    def top(shape, z):
        from foamcad.direct import stack
        return next('Face%d' % i for i, f in enumerate(shape.Faces, 1)
                    if abs(f.CenterOfMass.z - z) < 1e-6 and stack.outward_normal(f).z > 1 - 1e-9)

    @staticmethod
    def planes(shape):
        from foamcad.direct import stack
        return {tuple(round(v, 4) for v in (*stack.outward_normal(f), stack.outward_normal(f).dot(f.CenterOfMass)))
                for f in shape.Faces}

    def test_draft_walls_follow_their_own_planes(self):
        from foamcad.direct import stack
        V = FoamApp.Vector
        b = [V(0, 0, 0), V(10, 0, 0), V(10, 10, 0), V(0, 10, 0)]
        t = [V(2, 2, 10), V(8, 2, 10), V(8, 8, 10), V(2, 8, 10)]
        faces = [Part.Face(Part.makePolygon(b + b[:1])), Part.Face(Part.makePolygon(t + t[:1]))]
        faces += [Part.Face(Part.makePolygon([b[i], b[(i + 1) % 4], t[(i + 1) % 4], t[i], b[i]]))
                  for i in range(4)]
        frustum = Part.makeSolid(Part.makeShell(faces))
        if frustum.Volume < 0:
            frustum.complement()
        result = stack.compute_rotate_face(frustum, [self.top(frustum, 10)], 0.0, angle_deg=10, axis='X')
        self.assertTrue(result.isValid())
        self.assertEqual(len(result.Faces), 6)
        new = self.planes(result) - self.planes(frustum)
        self.assertEqual(len(new), 1, new)  # only the tilted top; the draft walls are kept

    def test_boss_on_the_face_is_kept(self):
        from foamcad.direct import stack
        body = Part.makeBox(20, 20, 10).fuse(
            Part.makeCylinder(3, 5, FoamApp.Vector(10, 10, 10))).removeSplitter()
        result = stack.compute_rotate_face(body, [self.top(body, 10)], 0.0, angle_deg=5, axis='X')
        self.assertTrue(result.isValid())
        self.assertEqual(len(result.Solids), 1)
        self.assertTrue(any(abs(f.CenterOfMass.z - 15) < 1e-6 for f in result.Faces))

    def test_several_faces_in_one_rotate(self):
        from foamcad.direct import stack
        step = Part.makeBox(20, 10, 10).fuse(
            Part.makeBox(10, 10, 5, FoamApp.Vector(20, 0, 0))).removeSplitter()
        result = stack.compute_rotate_face(step, [self.top(step, 10), self.top(step, 5)], 0.0,
                                           angle_deg=5, axis='Y')
        self.assertTrue(result.isValid())
        tilted = [p for p in self.planes(result) if 0.9 < p[2] < 0.999]
        self.assertEqual(len(tilted), 2, tilted)


def _frustum():
    """10 x 10 at z=0, 6 x 6 at z=10: every wall drafted inward."""
    V = FoamApp.Vector
    b = [V(0, 0, 0), V(10, 0, 0), V(10, 10, 0), V(0, 10, 0)]
    t = [V(2, 2, 10), V(8, 2, 10), V(8, 8, 10), V(2, 8, 10)]
    faces = [Part.Face(Part.makePolygon(b + b[:1])), Part.Face(Part.makePolygon(t + t[:1]))]
    faces += [Part.Face(Part.makePolygon([b[i], b[(i + 1) % 4], t[(i + 1) % 4], t[i], b[i]]))
              for i in range(4)]
    solid = Part.makeSolid(Part.makeShell(faces))
    if solid.Volume < 0:
        solid.complement()
    return solid


class SynchronousPullTests(unittest.TestCase):
    """IA-A-01 stage 1: a Pull/Move continues drafted planar walls on their planes."""

    def test_pull_out_extends_the_draft(self):
        from foamcad.direct import stack
        frustum = _frustum()
        top = RotateFaceTests.top(frustum, 10)
        self.assertTrue(stack.extends_planar_neighbours(frustum, stack._resolve_faces(frustum, [top])))
        result = stack.compute_pull_planar(frustum, [top], 5.0)
        self.assertTrue(result.isValid())
        self.assertEqual(len(result.Faces), 6)  # was 10: a straight block on top
        self.assertAlmostEqual(result.Volume, 5.0 * (100 + 16 + 40), places=6)
        new = RotateFaceTests.planes(result) - RotateFaceTests.planes(frustum)
        self.assertEqual(len(new), 1, new)  # only the top moved; the walls kept their planes

    def test_push_in_trims_along_the_draft(self):
        from foamcad.direct import stack
        frustum = _frustum()
        result = stack.compute_move_face(frustum, [RotateFaceTests.top(frustum, 10)], -5.0)
        self.assertTrue(result.isValid())
        self.assertEqual(len(result.Faces), 6)  # was 10: a pocket and a thin rim
        self.assertAlmostEqual(result.Volume, 5.0 / 3.0 * (100 + 64 + 80), places=6)

    def test_square_walls_and_rounds_keep_the_slab(self):
        from foamcad.direct import stack
        box = Part.makeBox(10, 10, 10)
        top = RotateFaceTests.top(box, 10)
        self.assertFalse(stack.extends_planar_neighbours(box, stack._resolve_faces(box, [top])))
        self.assertAlmostEqual(stack.compute_pull_planar(box, [top], 5.0).Volume, 1500, places=6)
        rounded = box.makeFillet(2, [e for e in box.Edges if abs(e.CenterOfMass.z - 10) < 1e-6])
        rtop = RotateFaceTests.top(rounded, 10)
        self.assertFalse(stack.extends_planar_neighbours(rounded, stack._resolve_faces(rounded, [rtop])))

    def test_touching_pulled_faces_keep_the_slab_corners(self):
        from foamcad.direct import stack
        frustum = _frustum()
        picked = [RotateFaceTests.top(frustum, 10)] + [
            'Face%d' % i for i, f in enumerate(frustum.Faces, 1)
            if stack.outward_normal(f).x > 0.5]
        self.assertFalse(stack.extends_planar_neighbours(
            frustum, stack._resolve_faces(frustum, picked)))


def _named(shape, keep):
    return ['Face%d' % i for i, f in enumerate(shape.Faces, 1) if keep(f)]


def _plane_at(shape, axis, level):
    return lambda f: (type(f.Surface).__name__ == 'Plane'
                      and abs(getattr(f.CenterOfMass, axis) - level) < 1e-6
                      and abs(getattr(f.Surface.Axis, axis)) > 1 - 1e-9)


class FollowNeighbourPullTests(unittest.TestCase):
    """IA-A-01 stage 2 (ISSUE-25): curved, rounded and touching neighbours follow."""

    def pull(self, shape, targets, distance):
        from foamcad.direct import stack, handlers
        followed = stack.follow_neighbours(shape, stack._resolve_faces(shape, targets), distance)
        self.assertIsNotNone(followed)
        result = stack.compute_pull_planar(shape, targets, distance)
        self.assertTrue(result.isValid())
        self.assertEqual(len(result.Solids), 1)
        self.assertAlmostEqual(result.Volume, followed.Volume, places=6)
        self.assertEqual(handlers._shaped_neighbours(shape, targets, distance), [])
        return result

    def test_cylinder_adjacent_wall_follows(self):
        V = FoamApp.Vector
        # a box with a convex cylindrical cap (r 8, not tangent to the walls)
        cap = Part.makeCylinder(8, 10, V(5, 0, 4), V(0, 1, 0)).common(Part.makeBox(10, 10, 10, V(0, 0, 10)))
        body = Part.makeBox(10, 10, 10).fuse(cap).removeSplitter()
        side = _named(body, _plane_at(body, 'x', 10))
        result = self.pull(body, side, 2.0)
        self.assertEqual(len(result.Faces), len(body.Faces))  # no step, no rim
        caps = [f for f in result.Faces if type(f.Surface).__name__ == 'Cylinder']
        self.assertEqual(len(caps), 1)
        self.assertAlmostEqual(caps[0].Surface.Radius, 8.0, places=9)
        self.assertAlmostEqual(caps[0].BoundBox.XMax, 12.0, places=6)  # the cap was extended
        # a concave cove pushed in: the cylinder is trimmed on its own surface
        cove = Part.makeBox(10, 10, 10).cut(Part.makeCylinder(5, 10, V(10, 0, 10), V(0, 1, 0)))
        result = self.pull(cove, _named(cove, _plane_at(cove, 'x', 10)), -2.0)
        self.assertEqual(len(result.Faces), len(cove.Faces))

    def test_cone_wall_follows(self):
        import math
        cone = Part.makeCone(5, 3, 10)  # the wall shrinks 0.2 mm per mm
        top = _named(cone, _plane_at(cone, 'z', 10))
        frustum = lambda h, r: math.pi * h / 3 * (25 + 5 * r + r * r)  # noqa: E731
        self.assertAlmostEqual(self.pull(cone, top, 5.0).Volume, frustum(15, 2), places=6)
        self.assertAlmostEqual(self.pull(cone, top, -5.0).Volume, frustum(5, 4), places=6)

    def test_fillet_adjacent_round_is_reapplied(self):
        box = Part.makeBox(10, 10, 10)
        rounded = box.makeFillet(2, [e for e in box.Edges if abs(e.CenterOfMass.z - 10) < 1e-6])
        top = _named(rounded, _plane_at(rounded, 'z', 10))
        for distance in (5.0, -3.0):
            result = self.pull(rounded, top, distance)
            self.assertEqual(len(result.Faces), len(rounded.Faces))
            self.assertAlmostEqual(result.Volume, rounded.Volume + 100 * distance, places=6)
        side = _named(rounded, _plane_at(rounded, 'x', 10))
        longer = Part.makeBox(13, 10, 10)
        expected = longer.makeFillet(2, [e for e in longer.Edges if abs(e.CenterOfMass.z - 10) < 1e-6])
        self.assertAlmostEqual(self.pull(rounded, side, 3.0).Volume, expected.Volume, places=6)

    def test_two_touching_faces_follow_their_drafted_walls(self):
        from foamcad.direct import stack
        frustum = _frustum()
        picked = [RotateFaceTests.top(frustum, 10)] + [
            'Face%d' % i for i, f in enumerate(frustum.Faces, 1)
            if stack.outward_normal(f).x > 0.5]
        result = self.pull(frustum, picked, 2.0)
        self.assertEqual(len(result.Faces), 6)
        new = RotateFaceTests.planes(result) - RotateFaceTests.planes(frustum)
        self.assertEqual(len(new), 2, new)  # the two picked planes moved; the walls kept theirs

    def test_unsupported_neighbours_keep_the_slab_and_warn(self):
        from foamcad.direct import stack, handlers
        V = FoamApp.Vector
        box = Part.makeBox(10, 10, 10)
        # rounds of two radii: there is no single round to re-apply
        mixed = box.makeFillet(2, [e for e in box.Edges if abs(e.CenterOfMass.z - 10) < 1e-6
                                   and abs(e.CenterOfMass.x - 10) < 1e-6])
        mixed = mixed.makeFillet(1, [e for e in mixed.Edges if type(e.Curve).__name__ == 'Line'
                                     and abs(e.CenterOfMass.z - 10) < 1e-6
                                     and abs(e.CenterOfMass.x) < 1e-6])
        # a wall tangent to a half-cylinder: OCCT offsets the whole tangent chain
        tomb = Part.makeBox(10, 10, 10).fuse(
            Part.makeCylinder(5, 10, V(5, 0, 10), V(0, 1, 0))).removeSplitter()
        for shape, targets in ((mixed, _named(mixed, _plane_at(mixed, 'z', 10))),
                               (tomb, _named(tomb, _plane_at(tomb, 'x', 10)))):
            self.assertIsNone(stack.follow_neighbours(
                shape, stack._resolve_faces(shape, targets), 3.0))
            result = stack.compute_pull_planar(shape, targets, 3.0)
            self.assertTrue(result.isValid())
            self.assertGreater(result.Volume, shape.Volume)
            self.assertTrue(handlers._shaped_neighbours(shape, targets, 3.0))


if __name__ == '__main__':
    unittest.main()
