"""Native dimensional edits must propagate or leave the prior model intact."""
import sys
import unittest
from pathlib import Path
from uuid import uuid4
from pathlib import Path as _P
import sys as _sys
_sys.path.insert(0, str(_P(__file__).resolve().parent))
# Not a bare `import FoamApp`: a stub left in sys.modules by another test
# module satisfies that and defeats the skip below. See _native.py.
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


@unittest.skipIf(FoamApp is None, native_reason())
class NativeFeatureSetTests(unittest.TestCase):
    def setUp(self):
        import Part
        self.doc = FoamApp.newDocument('FeatureSetTest')
        self.doc.UndoMode = 1
        self.box = self.doc.addObject('Part::Box', 'Block')
        self.box.Length, self.box.Width, self.box.Height = 20, 20, 20
        tool = self.doc.addObject('Part::Box', 'Tool')
        tool.Length, tool.Width, tool.Height = 5, 5, 30
        self.cut = self.doc.addObject('Part::Cut', 'Domain')
        self.cut.Base, self.cut.Tool = self.box, tool
        self.doc.recompute()
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def command(self, value, prop='Length'):
        return Command('CAD.FEATURE.SET', Actor.USER, Source.GUI, self.facade.head,
                       uuid4().hex, {'object': 'Block', 'property': prop, 'value': value})

    def test_dimension_updates_dependent_boolean(self):
        result = self.facade.execute(self.command(Quantity(30, 'mm')))
        self.assertTrue(result.succeeded, result.message)
        self.assertAlmostEqual(self.box.Shape.Volume, 12000)
        self.assertAlmostEqual(self.cut.Shape.Volume, 11500)
        self.assertTrue(self.cut.Shape.isValid())

    def test_invalid_dimensions_leave_model_intact(self):
        for value in (-1, float('nan'), float('inf')):
            with self.subTest(value=value):
                head = self.facade.head
                result = self.facade.execute(self.command(Quantity(value, 'mm')))
                self.assertFalse(result.succeeded)
                self.assertEqual(self.facade.head, head)
                self.assertAlmostEqual(self.box.Length.Value, 20)
                self.assertAlmostEqual(self.cut.Shape.Volume, 7500)

    def test_expression_driver_is_preserved(self):
        self.box.setExpression('Length', 'Width * 2')
        self.doc.recompute()
        expression = list(self.box.ExpressionEngine)
        result = self.facade.execute(self.command(Quantity(30, 'mm')))
        self.assertFalse(result.succeeded)
        self.assertIn('Width * 2', result.message)  # F-12-1: the expression is named
        self.assertEqual(list(self.box.ExpressionEngine), expression)
        self.assertAlmostEqual(self.box.Length.Value, 40)

    def test_preview_matches_subsequent_commit(self):
        head, undo = self.facade.head, self.doc.UndoCount
        result = geometry_preview(self.facade, self.command(Quantity(30, 'mm')))
        self.assertTrue(result.artifacts, result.message)
        volume = sum(artifact.payload['volume'] for artifact in result.artifacts)
        self.assertAlmostEqual(volume, 11500)
        self.assertEqual(self.facade.head, head)
        self.assertEqual(self.doc.UndoCount, undo)
        self.assertAlmostEqual(self.cut.Shape.Volume, 7500)
        committed = self.facade.execute(self.command(Quantity(30, 'mm')))
        self.assertTrue(committed.succeeded, committed.message)
        self.assertAlmostEqual(self.cut.Shape.Volume, volume)


@unittest.skipIf(FoamApp is None, native_reason())
class NativeShellFluidTests(unittest.TestCase):
    """BUG-011: a shell's thickness is editable. BUG-009: its fluid follows."""

    def setUp(self):
        from foamcad.cfd.handlers import register_all as register_cfd
        self.doc = FoamApp.newDocument('ShellFluidTest')
        self.doc.UndoMode = 1
        box = self.doc.addObject('Part::Box', 'Block')
        box.Length, box.Width, box.Height = 20, 20, 20
        self.doc.recompute()
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)
        register_cfd(self.facade)
        top = next(i for i, f in enumerate(box.Shape.Faces, 1) if abs(f.CenterOfMass.z - 20) < 1e-6)
        self.execute('CAD.SHELL', base='Block', faces=[top], thickness=Quantity(2, 'mm'), name='Shell')
        rim = next(i for i, f in enumerate(self.doc.Shell.Shape.Faces, 1)
                   if abs(f.CenterOfMass.z - 20) < 1e-6)
        self.execute('CFD.EXTRACT_INTERNAL', walls=['Shell'], openings=[f'Shell.Face{rim}'], name='Fluid')
        self.fluid = next(o for o in self.doc.Objects if o.Name.startswith('Fluid'))
        self.assertAlmostEqual(self.fluid.Shape.Volume, 16 * 16 * 18, places=3)

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def execute(self, op, **params):
        result = self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade.head,
                                             uuid4().hex, params))
        self.assertTrue(result.succeeded, result.message)
        return result

    def test_thickness_edit_re_extracts_the_fluid(self):
        result = self.execute('CAD.FEATURE.SET', object='Shell', property='Value',
                          value=Quantity(-3, 'mm'))
        self.assertAlmostEqual(self.doc.Shell.Value.Value, -3)
        self.assertAlmostEqual(self.fluid.Shape.Volume, 14 * 14 * 17, places=3)
        self.assertAlmostEqual(self.doc.Shell.Shape.Volume + self.fluid.Shape.Volume,
                               20 * 20 * 20, places=3)
        self.assertTrue(any('re-extracted' in w for w in result.warnings), result.warnings)

    def test_an_obstacle_cut_from_an_extracted_fluid_keeps_its_one_region(self):
        """BUG-024: the cut added a second 'fluid' region and needed review."""
        before = {sid for sid, r in self.facade._regions.regions.items() if r.is_published}
        obstacle = self.doc.addObject('Part::Box', 'Obstacle')
        obstacle.Length, obstacle.Width, obstacle.Height = 4, 4, 4
        obstacle.Placement.Base = FoamApp.Vector(8, 8, 8)
        self.doc.recompute()
        self.execute('CFD.SUBTRACT_OBSTACLE', enclosure=self.fluid.Name, obstacle='Obstacle',
                     name='Domain', region_name='Fluid')
        published = [r for r in self.facade._regions.regions.values() if r.is_published]
        self.assertEqual({r.sem_id for r in published}, before)
        members = self.facade._regions.membership(published[0].sem_id, self.facade.head).members
        self.assertEqual([m.object_name for m in members], ['Domain'])
        self.assertAlmostEqual(self.doc.Domain.Shape.Volume, 16 * 16 * 18 - 64, places=3)

    def test_a_zone_split_replaces_the_fluid_it_splits(self):
        """BUG-029: the split fluid stayed published beside its two halves."""
        from foamcad.facade.dispatch import top_level_objects
        regions = self.facade._regions
        before = {sid for sid, r in regions.regions.items() if r.is_published}
        self.execute('CFD.ROTATING_REGION', fluid=self.fluid.Name, zone='cylinder',
                     radius=Quantity(3, 'mm'), height=Quantity(4, 'mm'),
                     base=[Quantity(10, 'mm'), Quantity(10, 'mm'), Quantity(8, 'mm')],
                     axis=[0, 0, 1], name='Rotor', outside_name='Outer')
        published = {sid for sid, r in regions.regions.items() if r.is_published}
        self.assertTrue(before < published)
        # one new volume (the zone); FoamMesh F4 also names the shared faces as a slidingInterface pair
        new = [regions.regions[sid] for sid in published - before]
        self.assertEqual(len([r for r in new if r.sem_id.kind.value == 'volreg']), 1)
        self.assertEqual([r.pair.kind for r in regions.regions.values() if r.pair is not None], ['slidingInterface'])
        kept = regions.membership(next(iter(before)), self.facade.head).members
        self.assertEqual([m.object_name for m in kept], ['Outer'])
        self.assertNotIn(self.fluid.Name, [o.Name for o in top_level_objects(self.doc)])

    def test_the_fluid_follows_a_wall_replaced_by_a_boolean(self):
        """BUG-031: a wall consumed by a new body left the fluid on the old wall."""
        self.execute('CAD.PRIMITIVE.CREATE', kind='box', name='Rib', length=Quantity(2, 'mm'),
                     width=Quantity(2, 'mm'), height=Quantity(2, 'mm'),
                     position=[Quantity(2, 'mm'), Quantity(2, 'mm'), Quantity(2, 'mm')])
        result = self.execute('CAD.BOOLEAN.FUSE', base='Shell', tool='Rib', name='RibbedShell')
        self.assertAlmostEqual(self.fluid.Shape.Volume, 16 * 16 * 18 - 8, places=3)
        self.assertTrue(any('re-extracted' in w for w in result.warnings), result.warnings)

    def test_delete_removes_a_fluid_and_retires_its_region(self):
        """BUG-032: no facade op deleted a body, so a stale fluid could not be removed."""
        regions = self.facade._regions
        mine = [sid for sid in regions.regions
                if any(m.object_name == self.fluid.Name
                       for m in regions.membership(sid, self.facade.head).members)]
        self.assertTrue(mine)
        name = self.fluid.Name
        result = self.execute('CAD.DELETE', objects=[name])
        self.assertIsNone(self.doc.getObject(name))
        self.assertIsNotNone(self.doc.getObject('Shell'))
        self.assertFalse(set(mine) & set(regions.regions))
        self.assertIn(f'object:{name}', [str(ref) for ref in result.deleted])
        self.doc.undo()
        self.assertAlmostEqual(self.doc.getObject(name).Shape.Volume, 16 * 16 * 18, places=3)

    def test_delete_takes_the_operands_a_body_alone_consumes(self):
        result = self.execute('CAD.DELETE', objects=['Shell'], operands=True)
        self.assertIsNone(self.doc.getObject('Shell'))
        self.assertIsNone(self.doc.getObject('Block'))
        self.assertTrue(any('Block' in w for w in result.warnings), result.warnings)

    def test_delete_keeps_and_shows_the_operands_by_default(self):
        """BUG-054: deleting a boolean silently deleted the part it was built from."""
        self.execute('CAD.PRIMITIVE.CREATE', kind='box', name='Probe', length=Quantity(4, 'mm'),
                     width=Quantity(4, 'mm'), height=Quantity(40, 'mm'))
        self.execute('CAD.BOOLEAN.COMMON', base='Shell', tool='Probe', name='Slice')
        self.assertFalse(self.doc.Probe.Visibility)
        result = self.execute('CAD.DELETE', objects=['Slice'])
        self.assertIsNone(self.doc.getObject('Slice'))
        self.assertIsNotNone(self.doc.getObject('Shell'))
        self.assertIsNotNone(self.doc.getObject('Block'))
        self.assertTrue(self.doc.Probe.Visibility)
        self.assertEqual([str(ref) for ref in result.deleted], ['object:Slice'])

    def test_delete_drops_one_obstacle_and_the_domain_follows(self):
        """BUG-033: a subtracted obstacle could not be deleted at all."""
        for name, at in (('Crate', 5), ('Drum', 10)):
            box = self.doc.addObject('Part::Box', name)
            box.Length = box.Width = box.Height = 2
            box.Placement.Base = FoamApp.Vector(at, at, at)
        self.doc.recompute()
        self.execute('CFD.SUBTRACT_OBSTACLE', enclosure=self.fluid.Name, obstacles=['Crate', 'Drum'],
                     name='Domain', region_name='Fluid')
        self.assertAlmostEqual(self.doc.Domain.Shape.Volume, 16 * 16 * 18 - 16, places=3)
        self.execute('CAD.DELETE', objects=['Crate'])
        self.assertIsNone(self.doc.getObject('Crate'))
        self.assertAlmostEqual(self.doc.Domain.Shape.Volume, 16 * 16 * 18 - 8, places=3)

    def test_delete_refuses_an_operand_another_body_is_built_from(self):
        result = self.facade.execute(Command('CAD.DELETE', Actor.USER, Source.GUI, self.facade.head,
                                             uuid4().hex, {'objects': ['Block']}))
        self.assertFalse(result.succeeded)
        self.assertIn('Shell', result.message)
        self.assertIsNotNone(self.doc.getObject('Block'))

    def test_the_zone_halves_follow_the_fluid_they_split(self):
        """BUG-030: the halves were copies an edit upstream of the fluid never reached."""
        self.execute('CFD.ROTATING_REGION', fluid=self.fluid.Name, zone='cylinder',
                     radius=Quantity(3, 'mm'), height=Quantity(4, 'mm'),
                     base=[Quantity(10, 'mm'), Quantity(10, 'mm'), Quantity(8, 'mm')],
                     axis=[0, 0, 1], name='Rotor', outside_name='Outer')
        result = self.execute('CAD.FEATURE.SET', object='Shell', property='Value',
                              value=Quantity(-3, 'mm'))
        self.assertAlmostEqual(self.fluid.Shape.Volume, 14 * 14 * 17, places=3)
        self.assertAlmostEqual(self.doc.Rotor.Shape.Volume + self.doc.Outer.Shape.Volume,
                               14 * 14 * 17, places=3)
        self.assertTrue(any('re-split' in w for w in result.warnings), result.warnings)

    def test_a_baffle_survives_a_command_that_does_not_touch_it(self):
        """A baffle's faces were stored without signatures and lost to any next edit."""
        plate = self.doc.addObject('Part::Plane', 'Plate')
        plate.Length, plate.Width = 10, 10
        plate.Placement.Base = FoamApp.Vector(5, 5, 10)
        other = self.doc.addObject('Part::Box', 'Other')
        other.Placement.Base = FoamApp.Vector(50, 0, 0)
        self.doc.recompute()
        self.execute('CFD.BAFFLE_DEFINE', object='Plate', name='Baffle')
        self.execute('CAD.FEATURE.SET', object=other.Name, property='Length', value=Quantity(5, 'mm'))
        baffle = next(r for r in self.facade._regions.regions.values() if r.display_name == 'Baffle')
        members = self.facade._regions.membership(baffle.sem_id, self.facade.head).members
        self.assertEqual([str(m) for m in members], [f'{self.doc.Name}#Plate.Face1'])

    def test_a_baffle_across_the_fluid_wall_is_refused(self):
        """BUG-028: a baffle half in the fluid, half in the wall, was accepted."""
        plate = self.doc.addObject('Part::Plane', 'Straddle')
        plate.Length, plate.Width = 30, 10
        plate.Placement.Base = FoamApp.Vector(5, 5, 10)
        self.doc.recompute()
        result = self.facade.execute(Command('CFD.BAFFLE_DEFINE', Actor.USER, Source.GUI, self.facade.head,
                                             uuid4().hex, {'object': 'Straddle', 'name': 'Baffle'}))
        self.assertFalse(result.succeeded)
        self.assertIn('crosses a fluid boundary', result.message)

    def test_a_command_that_leaves_the_walls_alone_does_not_re_extract(self):
        other = self.doc.addObject('Part::Box', 'Other')
        self.doc.recompute()
        result = self.execute('CAD.FEATURE.SET', object=other.Name, property='Length',
                              value=Quantity(5, 'mm'))
        self.assertFalse(any('re-extracted' in w for w in result.warnings), result.warnings)
        self.assertAlmostEqual(self.fluid.Shape.Volume, 16 * 16 * 18, places=3)

    def test_the_opening_is_found_after_its_faces_are_renumbered(self):
        """BUG-014: a feature that adds faces to the wall moves the opening's FaceN."""
        pin = self.doc.addObject('Part::Cylinder', 'Pin')
        pin.Radius, pin.Height = 1, 1  # z -5..-4: clear of the wall
        pin.Placement.Base = FoamApp.Vector(10, 10, -5)
        wall = self.doc.addObject('Part::Cut', 'Wall')
        wall.Base, wall.Tool = self.doc.Shell, pin
        self.doc.recompute()
        rim = next(i for i, f in enumerate(wall.Shape.Faces, 1) if abs(f.CenterOfMass.z - 20) < 1e-6)
        self.execute('CFD.EXTRACT_INTERNAL', walls=['Wall'], openings=[f'Wall.Face{rim}'],
                     name='CutFluid', region_name='CutFluid')
        fluid = next(o for o in self.doc.Objects if o.Name.startswith('CutFluid'))
        # The pin grows 1 mm into the 2 mm floor: a blind pocket from outside,
        # which adds faces to the wall but leaves the cavity as it was.
        result = self.execute('CAD.FEATURE.SET', object='Pin', property='Height', value=Quantity(6, 'mm'))
        moved = next(i for i, f in enumerate(wall.Shape.Faces, 1) if abs(f.CenterOfMass.z - 20) < 1e-6)
        self.assertNotEqual(moved, rim, 'the fixture must renumber the rim face')
        self.assertTrue(any('re-extracted' in w for w in result.warnings), result.warnings)
        self.assertAlmostEqual(fluid.Shape.Volume, 16 * 16 * 18, places=3)

    def test_cht_split_after_share_topology_keeps_both_interface_sides(self):
        """BUG-016: the second imprint names a shared face after one body only."""
        self.execute('PREP.SHARE_TOPOLOGY', bodies=['Shell', self.fluid.Name])
        result = self.execute('CFD.CHT_SPLIT', fluid=self.fluid.Name, solid='Shell')
        self.assertFalse(any('could not be mapped' in w for w in result.warnings), result.warnings)

    def test_share_topology_leaves_the_bodies_top_level(self):
        """BUG-017: the hidden compound mirrors its bodies; it does not replace them."""
        from foamcad.facade.dispatch import top_level_objects
        self.execute('PREP.SHARE_TOPOLOGY', bodies=['Shell', self.fluid.Name])
        names = {o.Name for o in top_level_objects(self.doc)}
        self.assertIn('Shell', names)
        self.assertIn(self.fluid.Name, names)
        self.assertFalse(any(n.startswith('SharedTopology') for n in names), names)


@unittest.skipIf(FoamApp is None, native_reason())
class NativeChtEditTests(unittest.TestCase):
    """BUG-018: a wall edit must not move a CHT interface side onto the other body."""

    def setUp(self):
        from foamcad.cfd.handlers import register_all as register_cfd
        self.doc = FoamApp.newDocument('ChtEditTest')
        self.doc.UndoMode = 1
        outer = self.doc.addObject('Part::Cylinder', 'Outer')
        outer.Radius, outer.Height = 10, 50
        bore = self.doc.addObject('Part::Cylinder', 'Bore')
        bore.Radius, bore.Height = 8, 50
        pipe = self.doc.addObject('Part::Cut', 'Pipe')
        pipe.Base, pipe.Tool = outer, bore
        self.doc.recompute()
        self.regions = RegionTable()
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=self.regions,
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)
        register_cfd(self.facade)
        ends = [f'Pipe.Face{i}' for i, f in enumerate(pipe.Shape.Faces, 1)
                if f.Surface.__class__.__name__ == 'Plane']
        # 'Coolant' sorts before 'Pipe': a tie broken by name went to the fluid.
        self.execute('CFD.EXTRACT_INTERNAL', walls=['Pipe'], openings=ends, name='Coolant')
        self.fluid = next(o for o in self.doc.Objects if o.Name.startswith('Coolant'))
        self.execute('PREP.SHARE_TOPOLOGY', bodies=['Pipe', self.fluid.Name])
        self.execute('CFD.CHT_SPLIT', fluid=self.fluid.Name, solid='Pipe')

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def execute(self, op, **params):
        return self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade.head,
                                           uuid4().hex, params))

    def sides(self):
        table = self.regions
        return {r.display_name: {str(m).split('#')[-1] for m in
                                 table.membership(r.sem_id, self.facade.head).members}
                for r in table.regions.values()
                if r.role.value == 'interface_side' and ' to ' in r.display_name}

    def test_each_side_keeps_its_own_body_after_a_wall_edit(self):
        # The bore -- the interface -- is untouched, so the wall's face and the
        # fluid's coincident face are exact twins of each other.
        result = self.execute('CAD.FEATURE.SET', object='Outer', property='Radius',
                              value=Quantity(12, 'mm'))
        self.assertIn(result.status.value, ('COMMITTED', 'REQUIRES_REVIEW'), result.message)
        sides = self.sides()
        self.assertEqual(set(sides), {f'Pipe to {self.fluid.Label}', f'{self.fluid.Label} to Pipe'})
        for name, members in sides.items():
            owner = name.split(' to ')[0]
            self.assertTrue(members, name)
            self.assertEqual({m.split('.')[0] for m in members}, {self.doc.getObjectsByLabel(owner)[0].Name},
                             (name, members))


if __name__ == '__main__':
    unittest.main()
