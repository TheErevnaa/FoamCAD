"""KNOWN_ISSUES ISSUE-29, ISSUE-35, ISSUE-40 turned into fixes (native FoamCAD).

- ISSUE-29: CAD.DELETE of a fluid domain's last obstacle deletes the domain and
  moves the fluid region (and its named faces) back to the enclosure; Undo
  restores the domain, the obstacle and the regions as they were.
- ISSUE-35: a closed CAD.SHELL records ShellThickness, CAD.FEATURE.SET edits
  it, and a whole-body offset that silently drops a fused operand is caught
  and retried with Join=Arc.
- ISSUE-40: a boolean leaving a sliver attached to the solid warns and names
  the face; merge_gap closes it, parametrically and editable.
"""
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source, Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402


def mm(value):
    return Quantity(float(value), 'mm')


class _Native(unittest.TestCase):
    def setUp(self):
        from foamcad.cfd.handlers import register_all as register_cfd
        from foamcad.naming.handlers import register_all as register_naming
        self.doc = FoamApp.newDocument('KnownLimits')
        self.doc.UndoMode = 1
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)
        register_cfd(self.facade)
        register_naming(self.facade)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def run_op(self, op, ok=True, **params):
        result = self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade.head,
                                             uuid4().hex, params))
        if ok:
            self.assertTrue(result.succeeded, result.message)
        return result

    def box(self, name, size, at=(0, 0, 0)):
        self.run_op('CAD.PRIMITIVE.CREATE', kind='box', name=name, length=mm(size[0]),
                    width=mm(size[1]), height=mm(size[2]), position=[mm(v) for v in at])
        return self.doc.getObject(name)

    def artifact(self, result, kind):
        return next((a.payload for a in result.artifacts if a.kind == kind), None)


@unittest.skipIf(FoamApp is None, native_reason())
class LastObstacleDeleteTests(_Native):
    """ISSUE-29: the last obstacle could not be deleted at all."""

    def setUp(self):
        super().setUp()
        self.box('Tunnel', (20, 20, 20))
        self.box('Crate', (4, 4, 4), (8, 8, 8))
        self.run_op('CFD.SUBTRACT_OBSTACLE', enclosure='Tunnel', obstacle='Crate',
                    name='Domain', region_name='Fluid')

    def name_faces(self):
        faces = self.doc.Domain.Shape.Faces
        inlet = next(i for i, f in enumerate(faces, 1) if abs(f.CenterOfMass.x) < 1e-6)
        wall = next(i for i, f in enumerate(faces, 1) if abs(f.CenterOfMass.x - 8) < 1e-6)
        self.run_op('SEM.SURFACE.CREATE', name='Inlet', role='inlet', members=[f'Domain.Face{inlet}'])
        self.run_op('SEM.SURFACE.CREATE', name='CrateWall', role='wall', members=[f'Domain.Face{wall}'])

    def regions(self):
        table, head = self.facade._regions, self.facade.head
        return {r.display_name: sorted((m.object_name, m.subelement)
                                       for m in table.memberships[(r.sem_id, head)].members)
                for r in table.regions_for_revision(head)
                if table.memberships[(r.sem_id, head)].members}

    def checkpoint(self):
        # What the history observer does after a native Undo (test_region_durability).
        revision = self.facade._graph.branch(actor='human')
        self.facade._graph.commit(revision.rev_id)
        self.facade.sync_semantics_from_document()

    def test_last_obstacle_makes_the_enclosure_the_fluid_again(self):
        self.name_faces()
        before = self.regions()
        self.assertEqual(before['Fluid'], [('Domain', '')])
        result = self.run_op('CAD.DELETE', objects=['Crate'])
        self.assertIsNone(self.doc.getObject('Crate'))
        self.assertIsNone(self.doc.getObject('Domain'))
        self.assertTrue(self.doc.Tunnel.Visibility)
        after = self.regions()
        self.assertEqual(after['Fluid'], [('Tunnel', '')])
        (obj, face), = after['Inlet']
        self.assertEqual(obj, 'Tunnel')
        self.assertLess(abs(self.doc.Tunnel.Shape.getElement(face).CenterOfMass.x), 1e-6)
        self.assertNotIn('CrateWall', after)          # its faces were the obstacle's
        self.assertTrue(any('last obstacle' in w for w in result.warnings), result.warnings)
        self.assertTrue({'Domain', 'Crate'} <= {r.identifier for r in result.deleted}, result.deleted)
        payload = next(a.payload for a in result.artifacts if a.kind == 'assembly_operation')
        self.assertEqual(payload['fluid_enclosures'], ['Tunnel'])

        self.doc.undo()
        self.checkpoint()
        self.assertAlmostEqual(self.doc.Domain.Shape.Volume, 8000 - 64, places=6)
        self.assertIsNotNone(self.doc.getObject('Crate'))
        self.assertEqual(self.regions(), before)

    def test_all_fused_obstacles_deleted_together(self):
        self.box('Drum', (2, 2, 2), (2, 2, 2))
        self.run_op('CFD.SUBTRACT_OBSTACLE', enclosure='Tunnel', obstacles=['Crate', 'Drum'],
                    name='Domain2', region_name='Fluid2')
        fuse = self.doc.Domain2.Tool.Name
        self.run_op('CAD.DELETE', objects=['Domain'])  # the first domain: not this test's subject
        self.run_op('CAD.DELETE', objects=['Crate', 'Drum'])
        for name in ('Crate', 'Drum', 'Domain2', fuse):
            self.assertIsNone(self.doc.getObject(name), name)
        self.assertEqual(self.regions()['Fluid2'], [('Tunnel', '')])

    def test_domain_used_elsewhere_still_refuses(self):
        self.box('Probe', (2, 2, 30), (1, 1, -5))
        self.run_op('CAD.BOOLEAN.COMMON', base='Domain', tool='Probe', name='Slice')
        result = self.run_op('CAD.DELETE', ok=False, objects=['Crate'])
        self.assertFalse(result.succeeded)
        self.assertIn('Domain', result.message)
        self.assertIsNotNone(self.doc.getObject('Crate'))

    def test_retired_region_comes_back_on_undo(self):
        """ISSUE-29: deleting the domain itself retires its volume, F-11-28: its named faces stay with the bodies shown
        again; Undo restores them."""
        self.name_faces()
        before = self.regions()
        self.run_op('CAD.DELETE', objects=['Domain'])
        after = self.regions()
        self.assertEqual({name: [m[0] for m in members] for name, members in after.items()},
                         {'Inlet': ['Tunnel'], 'CrateWall': ['Crate']})
        self.doc.undo()
        self.checkpoint()
        self.assertIsNotNone(self.doc.getObject('Domain'))
        self.assertEqual(self.regions(), before)


@unittest.skipIf(FoamApp is None, native_reason())
class ClosedShellTests(_Native):
    """ISSUE-35."""

    def test_thickness_is_recorded_and_editable(self):
        self.box('Block', (40, 30, 20))
        result = self.run_op('CAD.SHELL', base='Block', thickness=mm(2), name='Skin')
        skin = self.doc.Skin
        self.assertAlmostEqual(skin.ShellThickness.Value, 2.0)
        self.assertEqual(skin.ShellMethod, 'offset-intersection')
        self.assertEqual(self.artifact(result, 'closed_shell')['method'], 'offset-intersection')
        self.run_op('CAD.FEATURE.SET', object='Skin', property='ShellThickness', value=mm(3))
        self.assertAlmostEqual(skin.Shape.Volume, 40 * 30 * 20 - 34 * 24 * 14, places=3)
        self.assertEqual(len(skin.Shape.Solids[0].Shells), 2)
        bad = self.run_op('CAD.FEATURE.SET', ok=False, object='Skin', property='ShellThickness',
                          value=mm(0))
        self.assertFalse(bad.succeeded)

    def test_outward_thickness_edit_keeps_the_direction(self):
        self.box('Block', (10, 10, 10))
        self.run_op('CAD.SHELL', base='Block', thickness=mm(1), inward=False, name='Skin')
        self.run_op('CAD.FEATURE.SET', object='Skin', property='ShellThickness', value=mm(2))
        self.assertAlmostEqual(self.doc.Skin.Shape.Volume, 14 ** 3 - 1000, delta=1.0)

    def test_offset_dropping_a_fused_operand_is_retried_with_arc(self):
        import Part
        V = FoamApp.Vector

        def ell(x, a, b, z=0):
            w = Part.Wire(Part.Edge(Part.Ellipse(V(x, 0, z), a, b)))
            w.rotate(V(x, 0, z), V(0, 1, 0), 90)
            return w
        for name, wires in (
                ('Lower', [ell(0, 30, 10), ell(100, 40, 20), ell(200, 25, 8)]),
                ('Cabin', [ell(60, 20, 8, 15), ell(110, 25, 12, 22), ell(160, 15, 6, 15)])):
            self.doc.addObject('Part::Feature', name).Shape = Part.makeLoft(wires, True, False)
        self.doc.recompute()
        self.run_op('CAD.BOOLEAN.FUSE', base='Lower', tool='Cabin', name='Body')
        result = self.run_op('CAD.SHELL', base='Body', thickness=mm(1), name='Skin')
        evidence = self.artifact(result, 'closed_shell')
        self.assertEqual(evidence['method'], 'offset-arc', evidence)
        self.assertIn('Join=Intersection', evidence['failed'][0])
        self.assertIn('sample points off', evidence['failed'][0])
        skin = self.doc.Skin
        self.assertTrue(skin.Shape.isValid())
        self.assertEqual(len(skin.Shape.Solids[0].Shells), 2)

    def test_a_boolean_tree_rebuilds_the_inner_surface(self):
        """Rung 3 on its own: a Cut is offset operand by operand."""
        from foamcad.cad import closed_shell
        self.box('Block', (40, 30, 20))
        self.run_op('CAD.PRIMITIVE.CREATE', kind='cylinder', name='Hole', radius=mm(5),
                    height=mm(40), position=[mm(20), mm(15), mm(-10)])
        self.run_op('CAD.BOOLEAN.CUT', base='Block', tool='Hole', name='Holed')
        made = []
        inner = closed_shell._tree(self.doc, self.doc.Holed, -2.0, 'T', made, lambda o: self.doc.recompute())
        self.assertEqual(inner.TypeId, 'Part::Cut')
        self.assertEqual(sorted(o.Value.Value if hasattr(o.Value, 'Value') else o.Value
                                for o in made if o.TypeId == 'Part::Offset'), [-2.0, 2.0])
        import math
        expected = 36 * 26 * 16 - math.pi * 7 ** 2 * 16
        self.assertAlmostEqual(inner.Shape.Volume, expected, delta=expected * 1e-3)

    def test_failure_lists_every_rung(self):
        self.box('Block', (40, 30, 20))
        result = self.run_op('CAD.SHELL', ok=False, base='Block', thickness=mm(16), name='Skin')
        self.assertFalse(result.succeeded)
        self.assertIsNone(self.doc.getObject('Skin'))


@unittest.skipIf(FoamApp is None, native_reason())
class AttachedSliverTests(_Native):
    """ISSUE-40: a sliver attached to the main solid."""

    def setUp(self):
        super().setUp()
        self.box('Plate', (10, 10, 10))
        self.box('Cutter', (20, 5, 12), (0.0005, -1, -1))   # leaves a 0.0005 mm wall

    def test_attached_sliver_is_reported(self):
        result = self.run_op('CAD.BOOLEAN.CUT', base='Plate', tool='Cutter', name='Notched')
        evidence = self.artifact(result, 'boolean_cleanup')
        self.assertTrue(evidence['attached_sliver_faces'], evidence)
        self.assertFalse(evidence['removed'])
        self.assertTrue(any('merge gap' in w for w in result.warnings), result.warnings)

    def test_merge_gap_closes_it_and_stays_editable(self):
        result = self.run_op('CAD.BOOLEAN.CUT', base='Plate', tool='Cutter', name='Notched',
                             merge_gap=mm(0.001), refine=True)
        notched = self.doc.Notched
        evidence = self.artifact(result, 'boolean_cleanup')
        self.assertEqual(evidence['attached_sliver_faces'], [], evidence)
        self.assertTrue(evidence['removed'])
        self.assertEqual(len(notched.Shape.Faces), 6)
        self.assertAlmostEqual(notched.Shape.Volume, 10 * 10 * 10 - 10 * 4 * 10, delta=0.01)
        self.assertFalse(self.doc.Plate.Visibility)
        # Parametric: a smaller cutter recomputes through the same gap.
        self.doc.Cutter.Width = 4
        self.doc.recompute()
        self.assertAlmostEqual(notched.Shape.Volume, 10 * 10 * 10 - 10 * 3 * 10, delta=0.01)
        # The gap is a Length, so FEATURE.SET edits it; 0.0001 is below the wall.
        self.run_op('CAD.FEATURE.SET', object='Notched', property='MergeGap', value=mm(0.0001))
        self.assertGreater(len(notched.Shape.Faces), 6)

    def test_merge_gap_on_a_fuse_flattens_a_step(self):
        self.box('Next', (10, 10, 10.0005), (10, 0, 0))
        plain = self.run_op('CAD.BOOLEAN.FUSE', base='Plate', tool='Next', name='Plain', refine=True)
        self.assertTrue(self.artifact(plain, 'boolean_cleanup')['attached_sliver_faces'])
        self.box('Plate2', (10, 10, 10))
        self.box('Next2', (10, 10, 10.0005), (10, 0, 0))
        gapped = self.run_op('CAD.BOOLEAN.FUSE', base='Plate2', tool='Next2', name='Flat',
                             refine=True, merge_gap=mm(0.001))
        self.assertEqual(self.artifact(gapped, 'boolean_cleanup')['attached_sliver_faces'], [])

    def test_survives_save_and_reopen(self):
        import os
        import tempfile
        self.run_op('CAD.BOOLEAN.CUT', base='Plate', tool='Cutter', name='Notched',
                    merge_gap=mm(0.001), refine=True)
        path = os.path.join(tempfile.mkdtemp(prefix='foamcad-gap-'), 'gap.FCStd')
        self.doc.saveAs(path)
        name = self.doc.Name
        FoamApp.closeDocument(name)
        self.doc = FoamApp.openDocument(path)
        notched = self.doc.getObject('Notched')
        notched.touch()
        self.doc.recompute()
        self.assertEqual(len(notched.Shape.Faces), 6)
        self.assertAlmostEqual(notched.MergeGap.Value, 0.001)


if __name__ == '__main__':
    unittest.main()
