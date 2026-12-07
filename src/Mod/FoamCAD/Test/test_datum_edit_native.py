"""CAD.DATUM.EDIT: move a datum by a distance along its normal and/or turn it about a hinge.

Expected poses are worked out by hand. Plane equations (unit normal n, n.x = c) are
compared rather than origins, except where the edit fixes the origin (a hinge through it).
"""
import math
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4
import sys as _sys
_sys.path.insert(0, str(Path(__file__).resolve().parent))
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
from foamcad.facade.preview import geometry_preview


def mm(*values):
    return [Quantity(v, 'mm') for v in values]


@unittest.skipIf(FoamApp is None, native_reason())
class NativeDatumEditTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('DatumEdit')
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

    # -------------------------------------------------------------- helpers
    def command(self, command_id, **params):
        return Command(command_id, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params)

    def create(self, **params):
        result = self.facade.execute(self.command('CAD.DATUM.CREATE', **params))
        self.assertTrue(result.succeeded, result.message)
        return self.doc.getObject(result.created[0].identifier)

    def edit(self, **params):
        result = self.facade.execute(self.command('CAD.DATUM.EDIT', **params))
        self.assertTrue(result.succeeded, result.message)
        return result

    def refuse_edit(self, **params):
        result = self.facade.execute(self.command('CAD.DATUM.EDIT', **params))
        self.assertFalse(result.succeeded, params)
        return result

    def box(self):
        obj = self.doc.addObject('Part::Box', 'Box')
        obj.Length, obj.Width, obj.Height = 10, 20, 30
        self.doc.recompute()
        return obj

    def edge_at(self, obj, a, b):
        wanted = [FoamApp.Vector(*a), FoamApp.Vector(*b)]
        for index, edge in enumerate(obj.Shape.Edges, 1):
            ends = [v.Point for v in edge.Vertexes]
            if all(any((p - q).Length < 1e-6 for p in ends) for q in wanted):
                return f'{obj.Name}.Edge{index}', edge
        self.fail('no such edge')

    def frame(self, obj):
        return obj.getGlobalPlacement()

    def normal(self, obj):
        return self.frame(obj).Rotation.multVec(FoamApp.Vector(0, 0, 1))

    def assertVector(self, vector, expected, msg=None):
        for got, want in zip(tuple(vector), expected):
            self.assertAlmostEqual(got, want, places=6, msg=f'{msg}: {tuple(vector)} != {expected}')

    # -------------------------------------------------------------- distance
    def test_distance_on_a_free_datum_moves_along_its_normal(self):
        datum = self.create(plane='XZ', position=mm(1, 2, 3))  # normal -Y
        self.edit(target=datum.Name, distance=Quantity(15, 'mm'))
        self.assertVector(self.frame(datum).Base, (1, 2 - 15, 3))
        self.assertVector(self.normal(datum), (0, -1, 0))
        self.edit(target=datum.Name, distance=Quantity(-5, 'mm'))
        self.assertVector(self.frame(datum).Base, (1, 2 - 10, 3))

    def test_distance_on_an_attached_datum_stays_attached_and_follows(self):
        box = self.box()
        datum = self.create(reference=f'{box.Name}.Face6', offset=Quantity(5, 'mm'))  # z = 35
        self.edit(target=datum.Name, distance=Quantity(15, 'mm'))
        self.assertEqual(datum.MapMode, 'FlatFace')
        self.assertAlmostEqual(self.frame(datum).Base.z, 50, places=6)
        self.assertAlmostEqual(datum.AttachmentOffset.Base.z, 20, places=6)
        box.Placement = FoamApp.Placement(FoamApp.Vector(0, 0, 4), FoamApp.Rotation())
        self.doc.recompute()
        self.assertAlmostEqual(self.frame(datum).Base.z, 54, places=6)

    def test_distance_runs_down_a_reversed_normal(self):
        box = self.box()
        datum = self.create(reference=f'{box.Name}.Face6', flip=True)  # z = 30, normal -Z
        self.edit(target=datum.Name, distance=Quantity(5, 'mm'))
        self.assertAlmostEqual(self.frame(datum).Base.z, 25, places=6)
        self.assertVector(self.normal(datum), (0, 0, -1))

    # ----------------------------------------------------------------- hinge
    def test_hinge_about_the_datum_own_axes(self):
        datum = self.create(plane='XY', position=mm(1, 2, 3))
        self.edit(target=datum.Name, angle=Quantity(90, 'deg'))  # hinge defaults to X: Rot(X,90) Z = -Y
        self.assertVector(self.normal(datum), (0, -1, 0))
        self.assertVector(self.frame(datum).Base, (1, 2, 3))
        other = self.create(plane='XY')
        self.edit(target=other.Name, angle=Quantity(90, 'deg'), hinge='Y')  # Rot(Y,90) Z = +X
        self.assertVector(self.normal(other), (1, 0, 0))

    def test_hinge_about_a_box_edge_30_degrees(self):
        box = self.box()
        datum = self.create(reference=f'{box.Name}.Face6')  # z = 30, normal +Z
        name, edge = self.edge_at(box, (0, 0, 30), (10, 0, 30))
        d = edge.Vertexes[-1].Point - edge.Vertexes[0].Point
        d.normalize()
        self.edit(target=datum.Name, angle=Quantity(30, 'deg'), hinge=name)
        # right-handed about d: for d = +X, Z -> (0, -sin30, cos30); for d = -X the sign of y flips
        sign = 1 if d.x > 0 else -1
        self.assertVector(self.normal(datum), (0, -0.5 * sign, math.cos(math.radians(30))))
        # the hinge line (y = 0, z = 30) stays in the plane
        n, base = self.normal(datum), self.frame(datum).Base
        self.assertAlmostEqual(n.dot(FoamApp.Vector(5, 0, 30) - base), 0, places=6)
        self.assertEqual(datum.MapMode, 'FlatFace')

    def test_hinge_about_a_world_axis_and_a_datum_line(self):
        datum = self.create(plane='XY', position=mm(5, 0, 0))
        self.edit(target=datum.Name, angle=Quantity(90, 'deg'), hinge='World Y')
        self.assertVector(self.normal(datum), (1, 0, 0))
        self.assertVector(self.frame(datum).Base, (5, 0, 0))
        line = self.create(kind='axis', axis='Y', position=mm(0, 0, 7))
        other = self.create(plane='XY', position=mm(0, 3, 0))
        self.edit(target=other.Name, angle=Quantity(90, 'deg'), hinge=line.Name)
        # about the line x = 0, z = 7 along +Y: origin (0,3,0) goes to (-7, 3, 7), normal Z -> +X
        self.assertVector(self.normal(other), (1, 0, 0))
        self.assertVector(self.frame(other).Base, (-7, 3, 7))

    def test_distance_with_angle_turns_first_then_moves_along_the_old_normal(self):
        datum = self.create(plane='XY')
        self.edit(target=datum.Name, angle=Quantity(90, 'deg'), distance=Quantity(10, 'mm'))
        self.assertVector(self.normal(datum), (0, -1, 0))
        self.assertVector(self.frame(datum).Base, (0, 0, 10))

    def test_flip_reverses_the_normal_and_keeps_the_origin(self):
        datum = self.create(plane='XY', position=mm(1, 2, 3))
        self.edit(target=datum.Name, flip=True)
        self.assertVector(self.normal(datum), (0, 0, -1))
        self.assertVector(self.frame(datum).Base, (1, 2, 3))

    def test_datum_line_moves_along_and_turns_about_itself(self):
        line = self.create(kind='axis', axis='X', position=mm(0, 5, 0))
        self.edit(target=line.Name, distance=Quantity(4, 'mm'))  # along its direction +X
        self.assertVector(self.frame(line).Base, (4, 5, 0))

    # --------------------------------------------------------------- refusals
    def test_refusals_change_nothing(self):
        box = self.box()
        datum = self.create(reference=f'{box.Name}.Face6', offset=Quantity(5, 'mm'))
        before = (FoamApp.Placement(datum.AttachmentOffset), FoamApp.Placement(datum.Placement))
        revision = self.facade.head
        for params in ({'target': box.Name, 'distance': Quantity(1, 'mm')},        # not a datum
                       {'target': datum.Name},                                      # zero edit
                       {'target': datum.Name, 'distance': Quantity(0, 'mm'), 'angle': Quantity(0, 'deg')},
                       {'target': 'Missing', 'distance': Quantity(1, 'mm')},
                       {'target': datum.Name, 'angle': Quantity(10, 'deg'), 'hinge': 'Nowhere'},
                       {'target': datum.Name, 'angle': Quantity(10, 'deg'), 'hinge': f'{box.Name}.Face1'},
                       {'distance': Quantity(1, 'mm')}):
            self.refuse_edit(**params)
        self.assertEqual(self.facade.head, revision)
        self.assertEqual(datum.AttachmentOffset, before[0])
        self.assertEqual(datum.Placement, before[1])

    # ----------------------------------------------------- body, reopen, undo
    def test_datum_inside_a_moved_body_edits_in_world_terms(self):
        datum = self.create(plane='XY', body=True)
        body = datum.getParentGeoFeatureGroup()
        body.Placement = FoamApp.Placement(FoamApp.Vector(100, 0, 0), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 90))
        self.doc.recompute()
        self.edit(target=datum.Name, distance=Quantity(10, 'mm'))
        self.assertVector(self.frame(datum).Base, (100, 0, 10))
        # hinge X is the datum's own X, which the Body turned onto world +Y: Rot(Y,90) Z = +X
        self.edit(target=datum.Name, angle=Quantity(90, 'deg'))
        self.assertVector(self.normal(datum), (1, 0, 0))
        self.assertVector(self.frame(datum).Base, (100, 0, 10))

    def test_result_survives_save_and_reopen(self):
        box = self.box()
        datum = self.create(reference=f'{box.Name}.Face6')
        self.edit(target=datum.Name, distance=Quantity(7, 'mm'), angle=Quantity(30, 'deg'))
        expected = self.frame(datum)
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / 'datum.FCStd')
            self.doc.saveAs(path)
            reopened = FoamApp.openDocument(path)
            try:
                reopened.recompute()
                restored = reopened.getObject(datum.Name)
                self.assertEqual(restored.MapMode, 'FlatFace')
                self.assertVector(restored.Placement.Base, tuple(expected.Base))
                self.assertAlmostEqual(restored.Placement.Rotation.multVec(FoamApp.Vector(0, 0, 1)).dot(
                    expected.Rotation.multVec(FoamApp.Vector(0, 0, 1))), 1.0, places=6)
            finally:
                FoamApp.closeDocument(reopened.Name)

    def test_one_undo_step_restores_the_datum(self):
        datum = self.create(plane='XY')
        undos, before = self.doc.UndoCount, FoamApp.Placement(datum.Placement)
        self.edit(target=datum.Name, distance=Quantity(5, 'mm'), angle=Quantity(30, 'deg'))
        self.assertEqual(self.doc.UndoCount, undos + 1)
        self.doc.undo()
        self.assertEqual(self.doc.getObject(datum.Name).Placement, before)

    def test_preview_leaves_the_document_unchanged(self):
        box = self.box()
        datum = self.create(reference=f'{box.Name}.Face6')
        before = (FoamApp.Placement(datum.AttachmentOffset), FoamApp.Placement(datum.Placement),
                  len(self.doc.Objects), self.doc.UndoCount, self.facade.head)
        preview = geometry_preview(self.facade, self.command(
            'CAD.DATUM.EDIT', target=datum.Name, distance=Quantity(15, 'mm'), angle=Quantity(30, 'deg')))
        self.assertEqual(preview.status.name, 'PLANNED', preview.message)
        shown = {a.payload['object']: a.payload for a in preview.artifacts}
        self.assertIn(datum.Name, shown)
        self.assertVector(shown[datum.Name]['placement']['position'], (0, 0, 45))  # the staged copy moved
        after = (datum.AttachmentOffset, datum.Placement, len(self.doc.Objects), self.doc.UndoCount, self.facade.head)
        self.assertEqual(before, after)

    def test_result_reports_the_new_pose(self):
        datum = self.create(plane='XY')
        result = self.edit(target=datum.Name, distance=Quantity(15, 'mm'))
        payload = [a.payload for a in result.artifacts if a.kind == 'datum_edit'][0]
        self.assertEqual(payload['target'], datum.Name)
        self.assertVector(payload['origin'], (0, 0, 15))
        self.assertVector(payload['normal'], (0, 0, 1))


if __name__ == '__main__':
    unittest.main()
