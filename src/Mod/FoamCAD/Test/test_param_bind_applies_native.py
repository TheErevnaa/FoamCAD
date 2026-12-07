# SPDX-License-Identifier: LGPL-2.1-or-later
"""A binding takes effect when it is made (BUG-2484).

PARAM.BIND.PROPERTY / SKETCH / SPREADSHEET / DIRECT_EDIT used to record the binding and leave the target at its old
value until the next PARAM.REGENERATE: a revolve whose Base.x was bound to a 20 mm parameter kept Base.x = 30 and its
old volume, and a box Length bound to 25 kept 10. Now the bind writes the parameter's value and rebuilds in the same
step, as PARAM.SET rebuild=True does. For every bind kind:

- after the bind the target reads the parameter's value and the volume is the analytic one;
- the bind is one undo step; Undo restores both the binding and the old value; Redo re-applies both;
- a PARAM.REGENERATE that follows changes nothing (the value is not applied twice);
- replaying the recorded steps (macro dump/load, the facade entry point) on a fresh document gives the same model;
- a bind whose rebuild fails is refused and leaves the document, the undo stack and the binding table unchanged.
"""
import math
import sys
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
# Not a bare `import FoamApp`: see _native.py.
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if __name__ == '__main__':
    for name in tuple(sys.modules):
        if name == 'foamcad' or name.startswith('foamcad.'):
            del sys.modules[name]
from foamcad.agent import macro  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

if FoamApp is not None:
    from foamcad.cad import register_all as register_cad  # noqa: E402
    from foamcad.direct import register_all as register_direct  # noqa: E402
    from foamcad.param import register_all as register_param  # noqa: E402


def mm(v):
    return Quantity(float(v), 'mm')


class Model:
    """One document with the CAD, Direct and Parameter operations registered."""

    _count = 0

    def __init__(self):
        Model._count += 1
        self.doc = FoamApp.newDocument('BindApplies%d' % Model._count)
        self.doc.UndoMode = 1
        self.facade = Facade(document=self.doc, graph=RevisionGraph(root_actor='user'), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
        register_cad(self.facade)
        register_direct(self.facade)
        register_param(self.facade)

    def run(self, op, **params):
        return self.facade.execute(Command(op, Actor.USER, Source.API, self.facade.head, uuid4().hex, params))

    def bindings(self, parameter):
        for row in self.facade.parameters():
            if row['export_name'] == parameter:
                rows = [row['binding'], *row['extra_bindings']]
                return [(b['object_name'], b['target']) for b in rows if b['kind'] != 'none']
        return None

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


# --------------------------------------------------------------- fixtures: each returns (object, read target)


def wheel(m):
    """The register case: a 10 x 10 profile at x 40..50 revolved about Z through (30, 0, 0)."""
    m.run('CAD.SKETCH.CREATE', name='P', plane='XZ', position=[mm(0), mm(0), mm(0)])
    corners = [(40, 0), (50, 0), (50, 10), (40, 10)]
    for a, b in zip(corners, corners[1:] + corners[:1]):
        m.run('CAD.SKETCH.GEOMETRY.CREATE', sketch='P', geometry='line', start=(mm(a[0]), mm(a[1])),
              end=(mm(b[0]), mm(b[1])))
    r = m.run('CAD.REVOLVE', profile='P', axis='Z', axis_base=[mm(30), mm(0), mm(0)], name='Wheel')
    assert r.succeeded, r.message
    return 'Wheel', lambda: m.doc.getObject('Wheel').Base.x


def box(m):
    r = m.run('CAD.PRIMITIVE.CREATE', kind='box', name='Box', length=mm(10), width=mm(10), height=mm(10))
    assert r.succeeded, r.message
    return 'Box', lambda: float(m.doc.getObject('Box').Length)


def sketch_pad(m):
    """A fully constrained 20 x 10 rectangle with a named width datum, extruded 5."""
    import Part  # noqa: PLC0415
    import Sketcher  # noqa: PLC0415

    doc = m.doc
    sketch = doc.addObject('Sketcher::SketchObject', 'Profile')
    corners = [FoamApp.Vector(0, 0, 0), FoamApp.Vector(20, 0, 0), FoamApp.Vector(20, 10, 0), FoamApp.Vector(0, 10, 0)]
    for i in range(4):
        sketch.addGeometry(Part.LineSegment(corners[i], corners[(i + 1) % 4]), False)
    for i in range(4):
        sketch.addConstraint(Sketcher.Constraint('Coincident', i, 2, (i + 1) % 4, 1))
    for kind, i in (('Horizontal', 0), ('Horizontal', 2), ('Vertical', 1), ('Vertical', 3)):
        sketch.addConstraint(Sketcher.Constraint(kind, i))
    sketch.addConstraint(Sketcher.Constraint('Coincident', 0, 1, -1, 1))
    sketch.addConstraint(Sketcher.Constraint('DistanceX', 0, 1, 0, 2, 20.0))
    sketch.renameConstraint(sketch.ConstraintCount - 1, 'profile_width')
    sketch.addConstraint(Sketcher.Constraint('DistanceY', 1, 1, 1, 2, 10.0))
    sketch.renameConstraint(sketch.ConstraintCount - 1, 'profile_height')
    pad = doc.addObject('Part::Extrusion', 'Pad')
    pad.Base = sketch
    pad.DirMode = 'Normal'
    pad.LengthFwd = 5.0
    pad.Solid = True
    doc.recompute()
    return 'Pad', lambda: float(sketch.getDatum('profile_width'))


def sheet_box(m):
    """A 10 x 10 x 10 box whose Length is an expression on spreadsheet alias plate_len."""
    doc = m.doc
    sheet = doc.addObject('Spreadsheet::Sheet', 'Params')
    sheet.set('B1', '10')
    sheet.setAlias('B1', 'plate_len')
    doc.recompute()
    plate = doc.addObject('Part::Box', 'Plate')
    plate.Length = plate.Width = plate.Height = 10.0
    plate.setExpression('Length', 'Params.plate_len')
    doc.recompute()
    return 'Plate', lambda: float(plate.Length)


def pulled(m):
    """A Direct Edit Stack pull of a 10 x 10 x 10 box's top face by 2 (ADR-RG1-001)."""
    blank = m.doc.addObject('Part::Box', 'Blank')
    blank.Length = blank.Width = blank.Height = 10.0
    m.doc.recompute()
    top = max(range(1, 7), key=lambda i: blank.Shape.Faces[i - 1].CenterOfMass.z)
    r = m.run('DIRECT.PULL.PLANAR', base='Blank', faces=[top], distance=mm(2), name='Pulled')
    assert r.succeeded and r.created, r.message
    node = m.doc.getObject(r.created[0].identifier)
    return node.Name, lambda: float(node.Distance)


# (label, fixture, bind operation, target keyword, target, value, analytic volume before, after)
CASES = (
    ('property: revolve Base.x', wheel, 'PARAM.BIND.PROPERTY', 'property', 'Base.x', 20.0,
     2 * math.pi * 15.0 * 100.0, 2 * math.pi * 25.0 * 100.0),
    ('property: box Length', box, 'PARAM.BIND.PROPERTY', 'property', 'Length', 25.0, 1000.0, 2500.0),
    ('sketch: named datum', sketch_pad, 'PARAM.BIND.SKETCH', 'constraint', 'profile_width', 30.0, 1000.0, 1500.0),
    ('spreadsheet: alias', sheet_box, 'PARAM.BIND.SPREADSHEET', 'alias', 'plate_len', 40.0, 1000.0, 4000.0),
    ('direct edit: pull Distance', pulled, 'PARAM.BIND.DIRECT_EDIT', 'property', 'Distance', 5.0, 1200.0, 1500.0),
)

# (label, fixture, bind operation, target keyword, target, a value whose rebuild fails)
REFUSED = (
    ('property: an axis inside the profile', wheel, 'PARAM.BIND.PROPERTY', 'property', 'Base.x', 45.0),
    ('property: a box of zero length', box, 'PARAM.BIND.PROPERTY', 'property', 'Length', 0.0),
)


def _bind_target(m, obj):
    """The object a bind names: a spreadsheet alias is bound on the sheet, a sketch datum on the sketch."""
    return {'Plate': 'Params', 'Pad': 'Profile'}.get(obj, obj)


@unittest.skipIf(FoamApp is None, native_reason())
class BindAppliesTests(unittest.TestCase):
    def _volume(self, m, obj):
        shape = m.doc.getObject(obj).Shape
        self.assertTrue(shape.isValid() and len(shape.Solids) == 1, obj)
        return shape.Volume

    @staticmethod
    def _geometry(m, obj):
        """Volume, bounds and face count: what a rebuild would change (a BREP string also renumbers locations)."""
        shape = m.doc.getObject(obj).Shape
        box = shape.BoundBox
        return (round(shape.Volume, 6), len(shape.Faces),
                tuple(round(v, 6) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)))

    def _steps(self, op, keyword, bound, target, value):
        return [{'op': 'PARAM.REGISTER', 'params': {'name': 'drive', 'dimension': 'length', 'unit': 'mm',
                                                     'value': mm(value)}},
                {'op': op, 'params': {'parameter': 'drive', 'object': bound, keyword: target}}]

    def test_each_bind_kind_applies_in_one_undo_step(self):
        for label, fixture, op, keyword, target, value, before, after in CASES:
            with self.subTest(label):
                m = Model()
                try:
                    obj, read = fixture(m)
                    bound = _bind_target(m, obj)
                    old = read()
                    self.assertAlmostEqual(self._volume(m, obj), before, delta=1e-6 * before)
                    register, bind = self._steps(op, keyword, bound, target, value)
                    self.assertTrue(m.run(register['op'], **register['params']).succeeded)
                    undo0 = m.doc.UndoCount

                    r = m.run(bind['op'], **bind['params'])
                    self.assertTrue(r.succeeded, r.message)
                    self.assertAlmostEqual(read(), value, places=9)
                    self.assertAlmostEqual(self._volume(m, obj), after, delta=1e-6 * after)
                    self.assertEqual(m.doc.UndoCount - undo0, 1, list(m.doc.UndoNames))
                    self.assertEqual(m.bindings('drive'), [(bound, target)])

                    m.doc.undo()
                    m.facade.sync_semantics_from_document()
                    self.assertEqual(m.doc.UndoCount, undo0)
                    self.assertAlmostEqual(read(), old, places=9)
                    self.assertAlmostEqual(self._volume(m, obj), before, delta=1e-6 * before)
                    self.assertEqual(m.bindings('drive'), [])

                    m.doc.redo()
                    m.facade.sync_semantics_from_document()
                    self.assertAlmostEqual(read(), value, places=9)
                    self.assertAlmostEqual(self._volume(m, obj), after, delta=1e-6 * after)
                    self.assertEqual(m.bindings('drive'), [(bound, target)])

                    # No double apply: the model already holds the value, so a REGENERATE leaves it as it is.
                    built = self._geometry(m, obj)
                    r = m.run('PARAM.REGENERATE')
                    self.assertTrue(r.succeeded or r.needs_review, r.message)
                    self.assertAlmostEqual(read(), value, places=9)
                    self.assertEqual(self._geometry(m, obj), built)
                finally:
                    m.close()

    def test_replay_of_the_recorded_steps_builds_the_same_model(self):
        for label, fixture, op, keyword, target, value, _before, after in CASES:
            with self.subTest(label):
                m = Model()
                try:
                    obj, read = fixture(m)
                    steps = self._steps(op, keyword, _bind_target(m, obj), target, value)
                    steps.append({'op': 'PARAM.REGENERATE', 'params': {}})
                    steps = macro.load(macro.dump(steps))
                    report = macro.replay(steps, m.run)
                    self.assertTrue(report.ok, report.message)
                    self.assertAlmostEqual(read(), value, places=9)
                    self.assertAlmostEqual(self._volume(m, obj), after, delta=1e-6 * after)
                finally:
                    m.close()

    def test_a_formula_waiting_on_a_forward_reference_is_bound_and_applied_once_it_resolves(self):
        m = Model()
        try:
            obj, read = box(m)
            r = m.run('PARAM.REGISTER', name='drive', dimension='length', unit='mm', formula='later * 2')
            self.assertTrue(r.succeeded, r.message)
            r = m.run('PARAM.BIND.PROPERTY', parameter='drive', object=obj, property='Length')
            self.assertTrue(r.succeeded, r.message)
            self.assertTrue(any('later' in w for w in r.warnings), r.warnings)
            self.assertEqual((read(), m.bindings('drive')), (10.0, [(obj, 'Length')]))
            self.assertTrue(m.run('PARAM.REGISTER', name='later', value=mm(15)).succeeded)
            r = m.run('PARAM.REGENERATE')
            self.assertTrue(r.succeeded or r.needs_review, r.message)
            self.assertAlmostEqual(read(), 30.0, places=9)
            self.assertAlmostEqual(self._volume(m, obj), 3000.0, delta=1e-6 * 3000.0)
        finally:
            m.close()

    def test_a_bind_whose_rebuild_fails_changes_nothing(self):
        for label, fixture, op, keyword, target, value in REFUSED:
            with self.subTest(label):
                m = Model()
                try:
                    obj, read = fixture(m)
                    register, bind = self._steps(op, keyword, obj, target, value)
                    self.assertTrue(m.run(register['op'], **register['params']).succeeded)
                    old, undo0 = read(), m.doc.UndoCount
                    built = self._geometry(m, obj)

                    r = m.run(bind['op'], **bind['params'])
                    self.assertFalse(r.succeeded, r.message)
                    self.assertEqual(read(), old)
                    self.assertEqual(self._geometry(m, obj), built)
                    self.assertEqual(m.doc.UndoCount, undo0, list(m.doc.UndoNames))
                    self.assertEqual(m.bindings('drive'), [])
                    print('[bug2484] %s refused: %s' % (label, r.message), flush=True)
                finally:
                    m.close()


if __name__ == '__main__':
    unittest.main()
