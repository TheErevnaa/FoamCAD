# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-264: handlers do what their spec says, on real FoamCAD documents.

The ET-22 sweep (Plan/artifacts/mcp-coverage-20261013/STATUS.md section 4)
found values the facade accepted that the handler then misread, ignored or
crashed on. Each test drives the registered handler through the Facade:

  * NEW-1 CFD.ENCLOSURE.SPHERE runs without a clearance and refuses a
    clearance next to a radius;
  * NEW-4 DIRECT.MOVE.FACE feature=true runs without a translation;
  * NEW-6 the rule areas take an area Quantity;
  * NEW-7 CAD.REFERENCE.IMAGE opacity takes a dimensionless Quantity;
  * NEW-8 CFD.EXTRACT_PREPARED hands its repair budget to the cap stage;
  * NEW-9 DIRECT.FILL.ROUND intent, DOC.CREATE name and the result-policy
    DIRECT.PULL.PLANAR seed are read;
  * NEW-11 None for an optional key is "absent", as the facade treats it.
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
    def setUpModule():  # a SkipTest raised at import escapes `python -m unittest Test.test_handler_spec_native`
        raise unittest.SkipTest(native_reason())
else:

    import FoamApp  # noqa: E402
    import Part  # noqa: E402

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    # Purge only a foamcad imported from elsewhere (e.g. build/release under
    # FoamCADCmd), as the other native modules do (BUG-132).
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for _name in tuple(sys.modules):
            if _name == 'foamcad' or _name.startswith('foamcad.'):
                del sys.modules[_name]  # test-hygiene-ok: BUG-132: only when a foamcad from another tree (the build, under FoamCADCmd) is loaded
    from foamcad.agent.discovery import register_families  # noqa: E402
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
    from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
    from foamcad.semantic import RegionTable  # noqa: E402

    V = FoamApp.Vector


def mm(value):
    return Quantity(float(value), 'mm')


class _Doc(unittest.TestCase):
    def setUp(self):
        # A fresh name each time: the parameter registry is keyed by document name.
        self.doc = FoamApp.newDocument('Bug264_' + uuid4().hex[:8])
        self.facade = Facade(graph=RevisionGraph(root_actor='user'), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_families(self.facade)

    def tearDown(self):
        if FoamApp.getDocument(self.doc.Name) is not None:
            FoamApp.closeDocument(self.doc.Name)

    def execute(self, op, **params):
        return self.facade.execute(Command(op, Actor.USER, Source.GUI, self.facade._graph.head,
                                           uuid4().hex, params))

    def run_op(self, op, **params):
        result = self.execute(op, **params)
        self.assertTrue(result.succeeded, result.message)
        return result

    def feature(self, name, shape):
        obj = self.doc.addObject('Part::Feature', name)
        obj.Shape = shape
        self.doc.recompute()
        return obj

    def box(self, name='Box', size=10):
        return self.feature(name, Part.makeBox(size, size, size))

    def artifact(self, result, kind):
        found = [a.payload for a in result.artifacts if a.kind == kind]
        self.assertEqual(len(found), 1, [a.kind for a in result.artifacts])
        return found[0]


class EnclosureSphereTests(_Doc):
    """NEW-1: the bare 0.0 clearance default made every call without one a UnitError."""

    def test_no_clearance_is_the_circumscribing_sphere(self):
        self.box()
        result = self.run_op('CFD.ENCLOSURE.SPHERE', around=['Box'])
        sphere = self.artifact(result, 'enclosure')['sphere']
        self.assertAlmostEqual(self.doc.getObject('Enclosure').Radius.Value, 5 * math.sqrt(3), places=6)
        self.assertTrue(sphere)

    def test_clearance_adds_to_the_circumscribing_radius(self):
        self.box()
        self.run_op('CFD.ENCLOSURE.SPHERE', around=['Box'], clearance=mm(5))
        self.assertAlmostEqual(self.doc.getObject('Enclosure').Radius.Value, 5 * math.sqrt(3) + 5, places=6)

    def test_radius_and_clearance_together_are_refused(self):
        self.box()
        result = self.execute('CFD.ENCLOSURE.SPHERE', around=['Box'], radius=mm(50), clearance=mm(5))
        self.assertFalse(result.succeeded)
        self.assertEqual(result.error_code, 'INVALID_INPUT', result.message)
        self.assertIn('not both', result.message)
        self.assertIsNone(self.doc.getObject('Enclosure'))


class MoveFeatureTests(_Doc):
    """NEW-4: a rotate-only feature move had bare-int (0, 0, 0) as its translation."""

    def test_feature_move_without_translation(self):
        holed = self.feature('Plate', Part.makeBox(40, 40, 10).cut(
            Part.makeCylinder(3, 10, V(10, 20, 0))))
        wall = next(i for i, f in enumerate(holed.Shape.Faces, 1)
                    if type(f.Surface).__name__ == 'Cylinder')
        from foamcad.direct import handlers as direct  # noqa: PLC0415
        pushed = []
        # The mocked _push returns None, which the design-intent path (BUG-530: _check_result on the
        # pushed object) cannot judge; this test is about the plain-move options, so no relation scope.
        with mock.patch.object(direct, '_push', lambda *a, **k: pushed.append(k['options'])), \
                mock.patch.object(direct, '_relation_scope', lambda *a, **k: None):
            self.run_op('DIRECT.MOVE.FACE', base='Plate', faces=[wall], feature=True,
                        rotation=Quantity(90.0, 'deg'))
        self.assertEqual(pushed[0]['translation'], (0.0, 0.0, 0.0))
        self.assertEqual(pushed[0]['angle_deg'], 90.0)


class RuleAreaTests(_Doc):
    """NEW-6: the rule areas read only a dimensionless value; mm^2 / cm^2 were refused."""

    def matched(self, **area):
        result = self.run_op('DIRECT.SELECT.RULE', target='Plate', **area)
        payload = next(a.payload for a in result.artifacts if 'matches' in a.payload or 'faces' in a.payload)
        return payload.get('matches', payload.get('faces'))

    def test_area_quantities_in_any_area_unit(self):
        # Two 40x40 faces (1600 mm^2), four 40x10 faces (400 mm^2).
        self.feature('Plate', Part.makeBox(40, 40, 10))
        by_mm2 = self.matched(min_area=Quantity(1000, 'mm^2'))
        self.assertEqual(len(by_mm2), 2)
        self.assertEqual(self.matched(min_area=Quantity(10, 'cm^2')), by_mm2)
        self.assertEqual(self.matched(min_area=Quantity(1000, '')), by_mm2)  # the historical form


class ReferenceImageOpacityTests(unittest.TestCase):
    """NEW-7: the spec types opacity as a number, which a dimensionless Quantity is."""

    def test_dimensionless_quantity_is_an_opacity(self):
        from foamcad.cad.handlers import GeometryError  # noqa: PLC0415
        from foamcad.cad.reference_image import _opacity  # noqa: PLC0415
        self.assertEqual(_opacity({'opacity': Quantity(0.5, '')}), 0.5)
        self.assertEqual(_opacity({'opacity': 0.25}), 0.25)
        for bad in (Quantity(0.5, 'mm'), True, 1.5, 'half'):
            with self.subTest(value=bad), self.assertRaises(GeometryError):
                _opacity({'opacity': bad})


class ExtractPreparedCapTests(_Doc):
    """NEW-8: policy / tolerance / max_deviation were validated and never reached the cap stage."""

    def test_repair_budget_reaches_the_cap_stage(self):
        box = Part.makeBox(10, 10, 10)
        self.feature('Duct', Part.Shell(box.Faces[:-1]))  # one open end
        from foamcad.cfd import extraction_workflow as workflow  # noqa: PLC0415
        seen = []

        def cap(ctx):
            seen.append(dict(ctx.command.params))
            raise ValueError('stop after the cap stage')

        with mock.patch.object(workflow, 'cap_opening', cap):
            result = self.execute('CFD.EXTRACT_PREPARED', walls=['Duct'], cap_openings=True,
                                  policy='kernel_tolerance', tolerance=mm(0.01),
                                  max_deviation=mm(0.05))
        self.assertFalse(result.succeeded)
        self.assertEqual(seen, [{'target': 'Duct', 'policy': 'kernel_tolerance',
                                 'tolerance': mm(0.01), 'max_deviation': mm(0.05)}])


class FaceRangeTests(_Doc):
    """NEW-3: a face index past the body's faces leaked IndexError from DEFEATURE.HOLE."""

    def test_defeature_face_out_of_range_is_an_input_error(self):
        self.box()
        for op in ('PREP.DEFEATURE.HOLE', 'PREP.DEFEATURE.FILLET'):
            with self.subTest(op=op):
                result = self.execute(op, target='Box', faces=[999999])
                self.assertFalse(result.succeeded)
                self.assertEqual(result.error_code, 'INVALID_INPUT', result.message)
                self.assertIn('no face [999999]', result.message)


class WiredKeyTests(_Doc):
    """NEW-9: keys that were accepted and ignored are read now."""

    def test_fill_round_intent_single_takes_the_seed_only(self):
        block = Part.makeBox(20, 20, 20)
        rounded = self.feature('Rounded', block.makeFillet(2, block.Edges))
        seed = next(i for i, f in enumerate(rounded.Shape.Faces, 1)
                    if type(f.Surface).__name__ == 'Cylinder')
        from foamcad.direct import handlers as direct  # noqa: PLC0415
        pushed = []
        with mock.patch.object(direct, '_push', lambda ctx, base, kind, faces, *a, **k: pushed.append(faces)):
            self.run_op('DIRECT.FILL.ROUND', base='Rounded', seed=seed)
            self.run_op('DIRECT.FILL.ROUND', base='Rounded', seed=seed, intent='single')
        chain, single = pushed
        self.assertGreater(len(chain), 1)
        self.assertEqual(single, [f'Face{seed}'])
        self.assertIn(f'Face{seed}', chain)

    def test_doc_create_name_is_the_label(self):
        # BUG-2969: DOC.CREATE records the document it runs on and never renames it; another name is refused
        self.doc.Label = 'Wing study'
        result = self.run_op('DOC.CREATE', name='Wing study')
        self.assertEqual(result.artifacts[0].payload.get('label'), 'Wing study')
        refused = self.execute('DOC.CREATE', name='Other study')
        self.assertFalse(refused.succeeded)
        self.assertEqual(self.doc.Label, 'Wing study')

    def test_result_policy_pull_grows_its_seed(self):
        self.box()
        top = next(i for i, f in enumerate(self.doc.Box.Shape.Faces, 1) if f.CenterOfMass.z > 9.9)
        from foamcad.direct import pull_result  # noqa: PLC0415
        seen = []
        real = pull_result.compute

        def compute(source, targets, *args, **kwargs):
            seen.append(list(targets))
            return real(source, targets, *args, **kwargs)

        with mock.patch.object(pull_result, 'compute', compute):
            self.run_op('DIRECT.PULL.PLANAR', base='Box', seed=top, intent='single',
                        distance=mm(5), result_policy='new_body')
        self.assertTrue(seen)  # once per run (preview and commit)
        self.assertEqual({tuple(t) for t in seen}, {(f'Face{top}',)})


class NoneIsAbsentTests(_Doc):
    """NEW-11/NEW-12: None reached these handlers as a value (TypeError / KeyError)."""

    def same(self, op, key, **params):
        """The call with key=None ends as the call without it does, each on a fresh box."""
        outcomes = []
        for extra in ({}, {key: None}):
            self.tearDown()
            self.setUp()
            self.box()
            outcomes.append(self.execute(op, **params, **extra))
        without, with_none = outcomes
        self.assertEqual((with_none.succeeded, with_none.error_code),
                         (without.succeeded, without.error_code), (without.message, with_none.message))
        self.assertNotIn('NoneType', with_none.message or '')
        return with_none

    def test_optional_keys_given_as_none(self):
        cases = [
            ('CAD.HOLE', 'position', dict(base='Box', diameter=mm(2), end_condition='through_all')),
            ('DIRECT.PULL.PLANAR', 'result_policy', dict(base='Box', faces=[6], distance=mm(2))),
            ('DIRECT.SELECT', 'seed', dict(target='Box')),
            ('DIRECT.SELECT', 'intent', dict(target='Box', seed=1)),
            ('DIRECT.SHELL', 'faces', dict(base='Box', thickness=mm(1))),
            ('CAD.CURVE.ANALYZE', 'samples', dict(target='Box')),
            ('PARAM.REGISTER', 'choices', dict(name='L', dimension='length', default=mm(5))),
            ('PARAM.REGISTER', 'constraints', dict(name='L', dimension='length', default=mm(5))),
            ('PREP.HEAL', 'policy', dict(target='Box')),
            # NEW-12: the zone cylinder/box iterated base/axis/position=None.
            ('CFD.POROUS_REGION', 'base', dict(fluid='Box', radius=mm(2), height=mm(4))),
            ('CFD.POROUS_REGION', 'axis', dict(fluid='Box', radius=mm(2), height=mm(4))),
            ('CFD.ROTATING_REGION', 'base', dict(fluid='Box', radius=mm(2), height=mm(4))),
            ('CFD.POROUS_REGION', 'position', dict(fluid='Box', zone='box', lengths=[mm(2)] * 3)),
            # Thicken T2: null is absent, as for every optional key.
            *(('CAD.SURFACE.THICKEN', key, dict(source=['Box.Face6'], offset1=mm(1)))
              for key in ('offset2', 'reverse', 'tolerance', 'thickness', 'side')),
            *(('CAD.SURFACE.THICKEN', key, dict(source=['Box.Face6'], thickness=mm(1)))
              for key in ('side', 'offset1', 'offset2', 'reverse')),
        ]
        for op, key, params in cases:
            with self.subTest(op=op, key=key):
                self.same(op, key, **params)


if __name__ == '__main__':
    unittest.main()
