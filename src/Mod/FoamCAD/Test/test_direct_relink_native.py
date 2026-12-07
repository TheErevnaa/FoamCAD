# SPDX-License-Identifier: LGPL-2.1-or-later
"""ISSUE-26: direct edits keep meaning what they meant, on real geometry.

  * a Direct Revolve about EdgeN keeps its axis when upstream edges renumber;
  * a Pull on a symmetric body that is moved follows the picked face, not the
    face that now sits where it used to be;
  * a Pull that joins or cuts into a new result object carries the pulled
    body's regions over by the Pull's own face history;
  * (round 3) the axis follows its edge when the edge can be identified, a
    Join/Cut into another body leaves its source in the model, and a tapered,
    thin-walled or two-sided pull carries the pulled face's region to its cap.
"""
import math
import sys
import unittest
from pathlib import Path
from unittest import mock
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

if native_foamcad() is None:
    def setUpModule():  # a SkipTest raised at import escapes `python -m unittest Test.test_direct_relink_native`
        raise unittest.SkipTest(native_reason())
else:

    import FoamApp  # noqa: E402
    import Part  # noqa: E402

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    # Purge only a foamcad imported from elsewhere (e.g. build/release under
    # FoamCADCmd). Purging this tree's own copy mid-collection left modules
    # loaded earlier holding the old classes while later imports got new ones
    # (BUG-132: `QueryStatus.ANSWERED is not QueryStatus.ANSWERED`).
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for _name in tuple(sys.modules):
            if _name == 'foamcad' or _name.startswith('foamcad.'):
                del sys.modules[_name]  # test-hygiene-ok: BUG-132: only when a foamcad from another tree (the build, under FoamCADCmd) is loaded
    from foamcad.agent.discovery import register_families  # noqa: E402
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.direct import stack  # noqa: E402
    from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
    from foamcad.facade.dispatch import top_level_objects  # noqa: E402
    from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
    from foamcad.semantic import RegionTable  # noqa: E402

    V = FoamApp.Vector


def _top_edge_at_x10(shape):
    """Index of the box's top edge along Y at x=10 (the revolve axis)."""
    for i, edge in enumerate(shape.Edges, 1):
        if type(edge.Curve).__name__ != 'Line':
            continue
        a, b = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
        if all(abs(p.x - 10) < 1e-9 and abs(p.z - 10) < 1e-9 for p in (a, b)):
            return i
    raise AssertionError('no top edge at x=10')


def _face(shape, test):
    return next(i for i, f in enumerate(shape.Faces, 1) if test(f.CenterOfMass))


class _Doc(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('Issue26')

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def base(self, shape):
        base = self.doc.addObject('Part::Feature', 'Base')
        base.Shape = shape
        return base


class RevolveAxisTests(_Doc):
    # The top face (10 x 10) revolved a quarter turn up about its own x=10
    # edge (edge direction -Y, so -90 deg): a quarter cylinder of radius 10
    # and length 10 standing on the top face (Pappus).
    ANGLE = -90.0
    QUARTER = math.pi * 10.0 ** 2 * 10.0 / 4.0

    def revolve(self, base):
        top = _face(base.Shape, lambda c: c.z > 9.9)
        edge = _top_edge_at_x10(base.Shape)
        node = stack.create(self.doc, base, stack.KIND_PULL_REVOLVE, [f'Face{top}'],
                            options={'axis': f'Edge{edge}', 'angle_deg': self.ANGLE})
        self.doc.recompute()
        self.assertTrue(node.isValid(), node.getStatusString())
        return node, edge

    def test_axis_survives_an_edge_renumbering(self):
        base = self.base(Part.makeBox(10, 10, 10))
        node, edge = self.revolve(base)
        self.assertAlmostEqual(node.Shape.Volume, 1000.0 + self.QUARTER, places=4)
        # Upstream change: a hole in the bottom renumbers the edges. The top
        # face and the axis line are untouched.
        base.Shape = Part.makeBox(10, 10, 10).cut(Part.makeCylinder(2, 3, V(5, 5, 0)))
        self.assertNotEqual(_top_edge_at_x10(base.Shape), edge)  # really renumbered
        self.doc.recompute()
        self.assertTrue(node.isValid(), node.getStatusString())
        hole = math.pi * 4.0 * 3.0
        self.assertAlmostEqual(node.Shape.Volume, 1000.0 - hole + self.QUARTER, places=4)
        box = node.Shape.BoundBox
        self.assertEqual((round(box.XMax, 6), round(box.ZMax, 6)), (10.0, 20.0))  # about x=10
        self.assertEqual(node.Axis, f'Edge{edge}')  # the hint is not silently switched

    def test_axis_follows_a_move_of_the_body(self):
        base = self.base(Part.makeBox(10, 10, 10))
        node, _edge = self.revolve(base)
        base.Placement = FoamApp.Placement(V(30, 0, 0), FoamApp.Rotation())
        self.doc.recompute()
        self.assertTrue(node.isValid(), node.getStatusString())
        box = node.Shape.BoundBox
        self.assertEqual((round(box.XMax, 6), round(box.ZMax, 6)), (40.0, 20.0))
        self.assertAlmostEqual(node.Shape.Volume, 1000.0 + self.QUARTER, places=4)


class SymmetricRelinkTests(_Doc):
    def test_a_cube_moved_by_its_width_pulls_the_picked_face(self):
        base = self.base(Part.makeBox(10, 10, 10))
        plus_x = _face(base.Shape, lambda c: c.x > 9.9)
        node = stack.create(self.doc, base, stack.KIND_PULL_PLANAR, [f'Face{plus_x}'], 5.0)
        self.doc.recompute()
        self.assertAlmostEqual(node.Shape.BoundBox.XMax, 15.0, places=6)
        # Moved by exactly its width: the -X face now sits where +X was.
        base.Placement = FoamApp.Placement(V(10, 0, 0), FoamApp.Rotation())
        self.doc.recompute()
        self.assertTrue(node.isValid(), node.getStatusString())
        box = node.Shape.BoundBox
        self.assertEqual((round(box.XMin, 6), round(box.XMax, 6)), (10.0, 25.0))
        self.assertEqual(list(node.Targets), [f'Face{plus_x}'])

    def test_a_cube_turned_half_way_pulls_the_picked_face(self):
        base = self.base(Part.makeBox(10, 10, 10))
        plus_x = _face(base.Shape, lambda c: c.x > 9.9)
        node = stack.create(self.doc, base, stack.KIND_PULL_PLANAR, [f'Face{plus_x}'], 5.0)
        self.doc.recompute()
        # Turned 180 deg about its own vertical centre line: the -X face lands
        # exactly on the old +X face.
        base.Placement = FoamApp.Placement(V(0, 0, 0), FoamApp.Rotation(V(0, 0, 1), 180),
                                           V(5, 5, 0))
        self.doc.recompute()
        self.assertTrue(node.isValid(), node.getStatusString())
        box = node.Shape.BoundBox
        self.assertEqual((round(box.XMin, 6), round(box.XMax, 6)), (-5.0, 10.0))


class PullRegionTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('Issue26Regions')
        self.facade = Facade(graph=RevisionGraph(root_actor='user'), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_families(self.facade)
        self.run_op('CAD.PRIMITIVE.CREATE', kind='box', name='Box', length=10, width=10, height=10)
        faces = self.doc.getObject('Box').Shape.Faces
        self.top = _face(self.doc.Box.Shape, lambda c: c.z > 9.9)
        members = {'Top': self.top,
                   'Bottom': _face(self.doc.Box.Shape, lambda c: c.z < 0.1),
                   'Side': _face(self.doc.Box.Shape, lambda c: c.x < 0.1)}
        self.assertEqual(len(faces), 6)
        for name, index in members.items():
            self.run_op('SEM.SURFACE.CREATE', name=name, role='wall', members=[f'Box.Face{index}'])

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def run_op(self, op, **params):
        params = {k: Quantity(float(v), 'mm') if k in ('length', 'width', 'height', 'distance')
                  else v for k, v in params.items()}
        result = self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade._graph.head,
                                             uuid4().hex, params))
        self.assertTrue(result.succeeded, result.message)
        return result

    def outcomes(self, result):
        return {o['display_name']: o for a in result.artifacts if a.kind == 'reconciliation'
                for o in a.payload.get('outcomes', [])}

    def assert_carried(self, result, top_z):
        outcomes = self.outcomes(result)
        self.assertEqual({n: o['outcome'] for n, o in outcomes.items()},
                         dict.fromkeys(('Top', 'Bottom', 'Side'), 'accepted_automatic'))
        self.assertEqual(str(result.status), 'LifecycleState.COMMITTED')
        pulled = self.doc.getObject('PullResult')
        centres = {}
        for name in ('Top', 'Bottom', 'Side'):
            head = self.facade._graph.head
            region = next(r for r in self.facade._regions.regions.values()
                          if r.display_name == name)
            members = self.facade._regions.memberships[(region.sem_id, head)].members
            self.assertEqual([m.object_name for m in members], [pulled.Name], name)
            centres[name] = pulled.Shape.getElement(members[0].subelement).CenterOfMass
        self.assertAlmostEqual(centres['Top'].z, top_z, places=6)
        self.assertAlmostEqual(centres['Bottom'].z, 0.0, places=6)
        self.assertAlmostEqual(centres['Side'].x, 0.0, places=6)

    def test_join_keeps_region_membership(self):
        result = self.run_op('DIRECT.PULL.PLANAR', base='Box', faces=[self.top], distance=5,
                             result_policy='join', target_body='Box')
        self.assert_carried(result, 15.0)

    def test_cut_keeps_region_membership(self):
        result = self.run_op('DIRECT.PULL.PLANAR', base='Box', faces=[self.top], distance=-4,
                             result_policy='cut', target_body='Box')
        self.assert_carried(result, 6.0)

    def test_modify_with_options_keeps_region_membership(self):
        result = self.run_op('DIRECT.PULL.PLANAR', base='Box', faces=[self.top], distance=5,
                             result_policy='modify', symmetric=False, direction='Z')
        self.assert_carried(result, 15.0)

    def test_new_body_leaves_regions_on_the_source(self):
        # The source body stays in the model beside the new body. Its bottom
        # face sits exactly on the source's top face, so a signature match
        # would move 'Top' onto the new body; the regions belong to Box.
        before = {name: self.member(name) for name in ('Top', 'Bottom', 'Side')}
        result = self.run_op('DIRECT.PULL.PLANAR', base='Box', faces=[self.top], distance=5,
                             result_policy='new_body')
        self.assertEqual(str(result.status), 'LifecycleState.COMMITTED')
        outcomes = self.outcomes(result)
        self.assertFalse({n: o['outcome'] for n, o in outcomes.items()
                          if o['outcome'] != 'accepted_automatic'})
        self.assertTrue(self.doc.getObject('Box').Visibility)
        self.assertEqual({name: self.member(name) for name in before}, before)

    def member(self, name):
        region = next(r for r in self.facade._regions.regions.values()
                      if r.display_name == name)
        members = self.facade._regions.memberships[(region.sem_id, self.facade._graph.head)].members
        return [(m.object_name, m.subelement) for m in members]



def _top_edge_at(shape, x):
    """Index of the straight top (z=10) edge along Y at *x*."""
    for i, edge in enumerate(shape.Edges, 1):
        if type(edge.Curve).__name__ != 'Line':
            continue
        a, b = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
        if all(abs(p.x - x) < 1e-9 and abs(p.z - 10) < 1e-9 for p in (a, b)):
            return i
    raise AssertionError(f'no top edge at x={x}')


def _towers(slot):
    """Two 10 mm towers on a 2 mm floor: x 0..10 and 10+slot..25."""
    return Part.makeBox(25, 10, 10).cut(Part.makeBox(slot, 10, 8, V(10, 0, 2)))


class RevolveAxisFollowsItsEdgeTests(unittest.TestCase):
    """The revolve axis follows its edge when the edge can be identified.

    Tower 1's top face (x 0..10, z=10) revolves a quarter turn up about the
    inner top edge of tower 2 (x = 10 + slot). Widening the slot moves that
    edge and leaves the face alone. By Pappus the swept volume is
    (pi/2) * R * 100 with R = the axis distance from the face centroid (x=5).
    """

    def setUp(self):
        self.doc = FoamApp.newDocument('Issue26Axis')

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def revolve(self, base, axis_x):
        self.doc.recompute()
        top = _face(base.Shape, lambda c: c.z > 9.9 and c.x < 5.1)
        edge = _top_edge_at(base.Shape, axis_x)
        e = base.Shape.Edges[edge - 1]
        going = (e.Vertexes[-1].Point - e.Vertexes[0].Point).y
        angle = -90.0 if going < 0 else 90.0  # up, away from the floor
        node = stack.create(self.doc, base, stack.KIND_PULL_REVOLVE, [f'Face{top}'],
                            options={'axis': f'Edge{edge}', 'angle_deg': angle})
        self.doc.recompute()
        self.assertTrue(node.isValid(), node.getStatusString())
        return node

    def swept(self, node, base):
        return node.Shape.Volume - base.Shape.Volume

    def test_the_axis_follows_its_edge_by_the_element_map(self):
        big = self.doc.addObject('Part::Box', 'Big')
        big.Length, big.Width, big.Height = 25, 10, 10
        slot = self.doc.addObject('Part::Box', 'Slot')
        slot.Length, slot.Width, slot.Height = 5, 10, 8
        slot.Placement.Base = V(10, 0, 2)
        base = self.doc.addObject('Part::Cut', 'Base')
        base.Base, base.Tool = big, slot
        node = self.revolve(base, 15.0)
        self.assertAlmostEqual(self.swept(node, base), math.pi / 2 * 10 * 100, places=4)
        slot.Length = 8  # the axis edge moves to x=18; tower 1's top is untouched
        self.doc.recompute()
        self.assertTrue(node.isValid(), node.getStatusString())
        self.assertAlmostEqual(self.swept(node, base), math.pi / 2 * 13 * 100, places=4)
        self.assertAlmostEqual(node.Shape.BoundBox.XMax, 25.0, places=6)
        self.assertEqual(round(stack.decode_axis_line(node.AxisLine)[1][0], 6), 18.0)

    def test_the_axis_follows_an_unchanged_topology_without_an_element_map(self):
        base = self.doc.addObject('Part::Feature', 'Base')
        base.Shape = _towers(5)
        node = self.revolve(base, 15.0)
        base.Shape = _towers(8)  # same topology, same numbering, edge at x=18
        self.doc.recompute()
        self.assertTrue(node.isValid(), node.getStatusString())
        self.assertAlmostEqual(self.swept(node, base), math.pi / 2 * 13 * 100, places=4)

    def test_a_renumbered_edge_is_rematched_by_geometry_and_warns(self):
        base = self.doc.addObject('Part::Feature', 'Base')
        base.Shape = _towers(5)
        node = self.revolve(base, 15.0)
        # Moved AND renumbered (a hole in the floor), with no element map: the
        # index no longer names the edge, so the nearest parallel straight
        # edge to the authored line (x=18, 3 mm away) is followed (ISSUE-26).
        base.Shape = _towers(8).cut(Part.makeCylinder(0.5, 2, V(20, 5, 0)))
        with mock.patch.object(FoamApp.Console, 'PrintWarning') as warn:
            self.doc.recompute()
        self.assertTrue(node.isValid(), node.getStatusString())
        self.assertAlmostEqual(self.swept(node, base), math.pi / 2 * 13 * 100, places=4)
        self.assertEqual(round(stack.decode_axis_line(node.AxisLine)[1][0], 6), 18.0)
        self.assertTrue(any('nearest parallel straight edge' in str(c)
                            for c in warn.call_args_list), warn.call_args_list)


class _Regions(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument('Issue26R3')
        self.facade = Facade(graph=RevisionGraph(root_actor='user'), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_families(self.facade)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def run_op(self, op, **params):
        units = {'length': 'mm', 'width': 'mm', 'height': 'mm', 'distance': 'mm',
                 'thickness': 'mm', 'taper': 'deg'}
        params = {k: Quantity(float(v), units[k]) if k in units else v for k, v in params.items()}
        result = self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade._graph.head,
                                             uuid4().hex, params))
        self.assertTrue(result.succeeded, result.message)
        return result

    def box(self, name, at=(0, 0, 0)):
        self.run_op('CAD.PRIMITIVE.CREATE', kind='box', name=name, length=10, width=10, height=10)
        obj = self.doc.getObject(name)
        obj.Placement.Base = V(*at)
        self.doc.recompute()
        return obj

    def region(self, name, obj, test):
        self.run_op('SEM.SURFACE.CREATE', name=name, role='wall',
                    members=[f'{obj.Name}.Face{_face(obj.Shape, test)}'])

    def outcomes(self, result):
        return {o['display_name']: o['outcome'] for a in result.artifacts
                if a.kind == 'reconciliation' for o in a.payload.get('outcomes', [])}

    def members(self, name):
        region = next(r for r in self.facade._regions.regions.values() if r.display_name == name)
        m = self.facade._regions.memberships[(region.sem_id, self.facade._graph.head)].members
        return [(x.object_name, x.subelement) for x in m]

    def centres(self, name):
        return [self.doc.getObject(o).Shape.getElement(s).CenterOfMass for o, s in self.members(name)]


class PullIntoAnotherBodyTests(_Regions):
    """A Join/Cut of A's face into body B only reads A: A stays in the model
    with its regions, B's regions move to the result.

    The result links A without consuming it, so for the reconciler it is a
    body derived from A. On the Join the result's prism starts exactly on A's
    +X face -- an exact twin -- and the twin tie-break must still keep
    'APlusX' on A, not move it and not send it to review.
    """

    def pull(self, policy, distance, b_at):
        a, b = self.box('A'), self.box('B', b_at)
        self.region('APlusX', a, lambda c: c.x > 9.9)
        self.region('ATop', a, lambda c: c.z > 9.9)
        self.region('BTop', b, lambda c: c.z > b.Shape.BoundBox.ZMax - 0.1)
        before = {n: self.members(n) for n in ('APlusX', 'ATop')}
        plus_x = _face(a.Shape, lambda c: c.x > 9.9)
        result = self.run_op('DIRECT.PULL.PLANAR', base='A', faces=[plus_x], distance=distance,
                             result_policy=policy, target_body='B')
        pulled = self.doc.getObject('PullResult')
        self.assertTrue(a.Visibility)
        self.assertFalse(b.Visibility)
        self.assertEqual(sorted(o.Name for o in top_level_objects(self.doc)), ['A', 'PullResult'])
        outcomes = self.outcomes(result)
        self.assertEqual((outcomes.get('APlusX', 'accepted_automatic'),
                          outcomes.get('ATop', 'accepted_automatic'), outcomes['BTop']),
                         ('accepted_automatic',) * 3)
        self.assertEqual({n: self.members(n) for n in before}, before)  # A keeps its own
        self.assertEqual([o for o, _s in self.members('BTop')], [pulled.Name])
        self.assertEqual(str(result.status), 'LifecycleState.COMMITTED')
        return pulled

    def test_join_into_another_body_leaves_the_source_in_the_model(self):
        pulled = self.pull('join', 10, (20, 0, 0))
        self.assertAlmostEqual(pulled.Shape.Volume, 2000.0, places=4)
        self.assertAlmostEqual(self.centres('BTop')[0].z, 10.0, places=6)
        # The twin the tie-break had to settle really is there.
        self.assertTrue(any(abs(f.CenterOfMass.x - 10) < 1e-9 and abs(f.Area - 100) < 1e-6
                            for f in pulled.Shape.Faces))

    def test_cut_into_another_body_leaves_the_source_in_the_model(self):
        pulled = self.pull('cut', 10, (15, 2, 2))
        self.assertAlmostEqual(self.centres('BTop')[0].z, 12.0, places=6)


class PullHistoryOptionsTests(_Regions):
    """The pulled face's region follows the Pull's own cap, whatever the options."""

    def setUp(self):
        super().setUp()
        box = self.box('Box')
        self.top = _face(box.Shape, lambda c: c.z > 9.9)
        self.region('Top', box, lambda c: c.z > 9.9)
        self.region('Bottom', box, lambda c: c.z < 0.1)
        self.region('Side', box, lambda c: c.x < 0.1)

    def pull(self, **params):
        result = self.run_op('DIRECT.PULL.PLANAR', base='Box', faces=[self.top],
                             target_body='Box', **params)
        self.assertEqual(self.outcomes(result),
                         dict.fromkeys(('Top', 'Bottom', 'Side'), 'accepted_automatic'))
        self.assertEqual(str(result.status), 'LifecycleState.COMMITTED')
        return sorted(round(c.z, 6) for c in self.centres('Top'))

    def test_a_tapered_join_carries_the_top_to_the_drafted_cap(self):
        self.assertEqual(self.pull(result_policy='join', distance=5, taper=10), [15.0])

    def test_a_tapered_cut_carries_the_top_to_the_drafted_floor(self):
        self.assertEqual(self.pull(result_policy='cut', distance=-4, taper=10), [6.0])

    def test_a_thin_wall_join_carries_the_top_to_both_its_parts(self):
        self.assertEqual(self.pull(result_policy='join', distance=5, thickness=2), [10.0, 15.0])

    def test_both_sides_on_the_body_carries_each_face_to_its_own_cap(self):
        self.assertEqual(self.pull(result_policy='join', distance=3, symmetric=True), [13.0])
        self.assertEqual([round(c.z, 6) for c in self.centres('Bottom')], [-3.0])


if __name__ == '__main__':
    unittest.main()
