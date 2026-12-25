"""Native kernel evidence for isolation, exact dimensions and failed previews."""
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from uuid import uuid4
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pathlib import Path as _P
import sys as _sys
_sys.path.insert(0, str(_P(__file__).resolve().parent))
# Not a bare `import FoamApp`: a stub left in sys.modules by another test
# module satisfies that and defeats the skip below. See _native.py.
from _native import native_foamcad, native_reason
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if __name__ == '__main__':
    # FoamCAD's application initializer can import its installed module copy.
    # A standalone source test must use the source under test instead.
    for module_name in tuple(sys.modules):
        if module_name == 'foamcad' or module_name.startswith('foamcad.'):
            del sys.modules[module_name]
from foamcad.facade import Facade, Command, Actor, Source, Quantity
from foamcad.capability import CapabilityRegistry
from foamcad.revision import RevisionGraph
from foamcad.semantic import RegionTable
from foamcad.cad.handlers import register_all
from foamcad.direct.handlers import register_all as register_direct
from foamcad.prep.handlers import register_all as register_prep
from foamcad.naming.handlers import register_all as register_naming
from foamcad.facade.preview import geometry_preview, isolated_facade

@unittest.skipIf(FoamApp is None, native_reason())
class NativePreviewTests(unittest.TestCase):
    def setUp(self):
        doc = FoamApp.newDocument('PreviewTest')
        doc.UndoMode = 1
        self.model = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                           capabilities=CapabilityRegistry.from_csv())
        register_all(self.model)
        register_direct(self.model)
        register_prep(self.model)
        register_naming(self.model)

    def tearDown(self):
        FoamApp.closeDocument(self.model.document.Name)

    def command(self, command_id='CAD.PRIMITIVE.CREATE', model=None, **params):
        model = model or self.model
        return Command(command_id, Actor.USER, Source.GUI, model.head, uuid4().hex, params)

    def snapshot(self):
        model = self.model
        doc = model.document
        shapes = tuple((obj.Name, obj.Shape.hashCode()) for obj in doc.Objects
                       if hasattr(obj, 'Shape') and not obj.Shape.isNull())
        return (model.head, len(model._graph), len(model.journal),
                deepcopy(vars(model._regions)), tuple(obj.Name for obj in doc.Objects),
                shapes, doc.UndoCount, doc.FileName,
                tuple(FoamApp.listDocuments()))

    def test_exact_box_preview_preserves_model_and_undo(self):
        before = self.snapshot()
        result = geometry_preview(self.model, self.command(kind='box',
            length=Quantity(20, 'mm'), width=Quantity(30, 'mm'), height=Quantity(40, 'mm')))
        self.assertTrue(result.artifacts, result.message)
        self.assertAlmostEqual(result.artifacts[0].payload['volume'], 24000)
        self.assertIn('Separator', result.artifacts[0].payload['inventor'])
        self.assertEqual(self.snapshot(), before)

    def test_failure_closes_staging_document(self):
        before = self.snapshot()
        result = geometry_preview(self.model, self.command('CAD.PAD', profile='Missing', length=10))
        self.assertFalse(result.succeeded)
        self.assertFalse(result.artifacts)
        self.assertEqual(self.snapshot(), before)

    def test_sketch_support_does_not_hide_original_solid(self):
        self.model.execute(self.command(kind='box', name='SupportBox'))
        doc = self.model.document
        sketch = doc.addObject('Sketcher::SketchObject', 'Sketch')
        sketch.AttachmentSupport = [(doc.getObject('SupportBox'), ('Face6',))]
        doc.recompute()
        result = geometry_preview(self.model, self.command(kind='box', name='NewBox'))
        names = {artifact.payload['object'] for artifact in result.artifacts}
        self.assertIn('SupportBox', names)
        self.assertIn('NewBox', names)

    def test_origin_axes_do_not_break_primitive_preview(self):
        """Generated infinite axes are viewport furniture, not artifacts."""
        body = self.model.document.addObject('PartDesign::Body', 'Body')
        self.model.document.recompute()
        self.assertTrue(any(obj.TypeId == 'App::Line' for obj in self.model.document.Objects))

        result = geometry_preview(self.model, self.command(kind='box', name='NewBox'))

        self.assertTrue(result.artifacts, result.message)
        names = {artifact.payload['object'] for artifact in result.artifacts}
        self.assertIn('NewBox', names)
        self.assertFalse(names.intersection({'X_Axis', 'Y_Axis', 'Z_Axis'}))
        self.assertIsNotNone(body)

    def test_external_side_effect_command_never_runs(self):
        before = self.snapshot()
        result = geometry_preview(self.model, self.command('CAD.EXPORT.STEP', path='forbidden.step'))
        self.assertIn('not available', result.message)
        self.assertEqual(self.snapshot(), before)

    def test_governed_plan_previews_preserve_model_and_undo(self):
        import Part
        from foamcad.facade import LifecycleState

        body = self.model.document.addObject('Part::Feature', 'PlanBox')
        body.Shape = Part.makeBox(20, 20, 20)
        # BUG-238: ORIENT_FIX on a correctly oriented box is now refused as
        # "nothing to change", so it gets an inward-oriented box to plan on.
        inverted = self.model.document.addObject('Part::Feature', 'InvertedBox')
        reversed_shape = Part.makeBox(20, 20, 20)
        reversed_shape.reverse()
        inverted.Shape = reversed_shape
        self.model.document.recompute()
        self.assertLess(inverted.Shape.Volume, 0.0)
        cases = (
            ('DIRECT.SELECT.RULE', {'target': body.Name}, 'selection_rule'),
            ('PREP.DEFEATURE.RULE', {'target': body.Name,
                                     'min_face_area': Quantity(500, '1')},
             'defeature_plan'),
            ('PREP.ORIENT_FIX', {'target': inverted.Name}, 'operation_record'),
        )
        for operation, params, artifact_kind in cases:
            with self.subTest(operation=operation):
                target = self.model.document.getObject(params['target'])
                before = self.snapshot()
                shape_hash = target.Shape.hashCode()
                result = geometry_preview(self.model, self.command(operation, **params))
                self.assertIs(result.status, LifecycleState.PLANNED, result.message)
                self.assertIn(artifact_kind, {a.kind for a in result.artifacts})
                payload = next(a.payload for a in result.artifacts
                               if a.kind == artifact_kind)
                if operation == 'DIRECT.SELECT.RULE':
                    self.assertEqual(payload['count'], 6)
                    self.assertTrue(payload['evaluated'])
                elif operation == 'PREP.DEFEATURE.RULE':
                    self.assertEqual([row['rule'] for row in payload['rules']],
                                     ['face_area_below_threshold'])
                    self.assertEqual(payload['total_faces'], 6)
                else:
                    self.assertEqual(payload['operation'], 'PREP.ORIENT_FIX')
                self.assertIsNone(result.new_revision)
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(target.Shape.hashCode(), shape_hash)

    def test_plan_refusal_keeps_handler_reason_and_source_state(self):
        from foamcad.facade import LifecycleState
        before = self.snapshot()
        result = geometry_preview(self.model, self.command(
            'PREP.DEFEATURE.RULE', target='Missing'))
        self.assertIs(result.status, LifecycleState.FAILED)  # a name no object has is refused before the start
        self.assertIn('Missing', result.message)
        self.assertEqual(self.snapshot(), before)

    def test_interface_pair_preview_returns_both_names_without_renaming(self):
        from foamcad.facade import LifecycleState

        regions = []
        for name in ('Rotor Side', 'Stator Side'):
            created = self.model.execute(self.command(
                'SEM.SURFACE.CREATE', name=name, role='interface_side'))
            self.assertTrue(created.succeeded, created.message)
            regions.append(self.model._regions.get_region(created.semantic_impacts[0].sem_id))
        identifiers = [str(region.sem_id) for region in regions]
        names_before = [(region.display_name, region.export_name) for region in regions]
        before = self.snapshot()
        result = geometry_preview(self.model, self.command(
            'SEM.BULK_RENAME', regions=identifiers, operation='interface_pairs',
            pairs=[{'region_a': identifiers[0], 'region_b': identifiers[1],
                    'side_a': 'rotor', 'side_b': 'stator'}]))
        self.assertIs(result.status, LifecycleState.PLANNED, result.message)
        payload = next(a.payload for a in result.artifacts if a.kind == 'bulk_rename')
        self.assertEqual({row['to'] for row in payload['renamed']},
                         {'interface_rotor_to_stator', 'interface_stator_to_rotor'})
        self.assertEqual([(region.display_name, region.export_name) for region in regions],
                         names_before)
        self.assertEqual(self.snapshot(), before)

    def test_operations_materialize_only_in_staging(self):
        before = self.snapshot()
        with isolated_facade(self.model) as staged:
            first = staged.execute(self.command(model=staged, kind='box', name='Block',
                length=Quantity(20, 'mm'), width=Quantity(30, 'mm'), height=Quantity(40, 'mm')))
            self.assertTrue(first.succeeded, first.message)
            self.assertAlmostEqual(staged.document.getObject('Block').Shape.Volume, 24000)
            self.assertFalse(self.model.document.Objects)
        self.assertEqual(self.snapshot(), before)

    def test_isolated_facade_activates_the_source_once(self):
        # ISSUE-25 D-02: every activation updates each GUI view and command;
        # a synchronous preview used to activate source, copy, source (3).
        class Activations:
            def __init__(self):
                self.names = []

            def slotActivateDocument(self, doc):
                self.names.append(doc.Name)
        source = self.model.document
        FoamApp.setActiveDocument(source.Name)
        observer = Activations()
        FoamApp.addDocumentObserver(observer)
        try:
            before = self.snapshot()
            with isolated_facade(self.model) as staged:
                self.assertEqual(FoamApp.ActiveDocument.Name, staged.document.Name)
                created = staged.execute(self.command(model=staged, kind='box', name='Block',
                    length=Quantity(5, 'mm'), width=Quantity(5, 'mm'), height=Quantity(5, 'mm')))
                self.assertTrue(created.succeeded, created.message)
        finally:
            FoamApp.removeDocumentObserver(observer)
        self.assertEqual(observer.names, [source.Name])
        self.assertEqual(FoamApp.ActiveDocument.Name, source.Name)
        self.assertEqual(self.snapshot(), before)  # no undo entry, object or document left

    def test_pad_preview_matches_applied_native_volume(self):
        import Part
        import Sketcher
        doc = self.model.document
        sketch = doc.addObject('Sketcher::SketchObject', 'Profile')
        corners = [(0, 0), (25, 0), (25, 15), (0, 15)]
        for start, end in zip(corners, corners[1:] + corners[:1]):
            sketch.addGeometry(Part.LineSegment(FoamApp.Vector(*start, 0),
                                               FoamApp.Vector(*end, 0)), False)
        doc.recompute()
        before = self.snapshot()
        params = dict(profile='Profile', length=Quantity(10, 'mm'))
        preview = geometry_preview(self.model, self.command('CAD.PAD', **params))
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(preview.artifacts, preview.message)
        proposed = sum(artifact.payload['volume'] for artifact in preview.artifacts)
        self.assertAlmostEqual(proposed, 3750)
        result = self.model.execute(self.command('CAD.PAD', **params))
        self.assertTrue(result.succeeded, result.message)
        self.assertAlmostEqual(doc.getObject(result.created[0].identifier).Shape.Volume, proposed)

    def place(self, angle=0.0, **extra):
        mm = lambda v: Quantity(v, 'mm')  # noqa: E731
        return dict(target='Block', position=[mm(40), mm(-15), mm(5)], rotation=Quantity(angle, 'deg'),
                    axis='Z', frame='Local', relative_rotation=False, anchor=[mm(0), mm(0), mm(0)], **extra)

    def block(self):
        import Part
        doc = self.model.document
        body = doc.addObject('Part::Feature', 'Block')
        body.Shape = Part.makeBox(20, 30, 40)
        doc.recompute()
        return body

    def test_rigid_place_preview_skips_the_clone_and_matches_the_commit(self):
        """BUG-2587: a pure move previews the body's own geometry at the committed pose, without a clone."""
        from unittest.mock import patch
        from foamcad.facade import preview as preview_module
        from foamcad.cad import shape_memo
        body = self.block()
        local_box = shape_memo.in_own_frame(body.Shape).BoundBox
        for angle in (0.0, 30.0):
            before = self.snapshot()
            params = self.place(angle)
            with patch.object(preview_module, 'isolated_facade', side_effect=AssertionError('cloned')):
                result = geometry_preview(self.model, self.command('CAD.ASSEMBLY.PLACE', **params))
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(result.status.name, 'PLANNED', result.message)
            drawn = [a for a in result.artifacts if not a.payload.get('unchanged')]
            self.assertEqual([a.payload['object'] for a in drawn], ['Block'])
            self.assertIn('Separator', drawn[0].payload['inventor'])
            committed = self.model.execute(self.command('CAD.ASSEMBLY.PLACE', **params))
            self.assertTrue(committed.succeeded, committed.message)
            pose = drawn[0].payload['placement']
            want = body.Placement
            for got, expected in zip(pose['position'] + pose['rotation'], list(want.Base) + list(want.Rotation.Q)):
                self.assertAlmostEqual(got, expected, places=9)
            self.assertAlmostEqual(drawn[0].payload['volume'], abs(body.Shape.Volume), places=6)
            shown = local_box.transformed(FoamApp.Placement(FoamApp.Vector(*pose['position']),
                                                            FoamApp.Rotation(*pose['rotation'])).toMatrix())
            real = body.Shape.BoundBox
            if angle == 0.0:
                for key in ('XMin', 'YMin', 'ZMin', 'XMax', 'YMax', 'ZMax'):
                    self.assertAlmostEqual(getattr(shown, key), getattr(real, key), places=6)
            else:
                self.assertTrue(shown.isInside(real))

    def test_place_preview_keeps_other_bodies_on_screen(self):
        import Part
        self.block()
        other = self.model.document.addObject('Part::Feature', 'Other')
        other.Shape = Part.makeSphere(5)
        self.model.document.recompute()
        result = geometry_preview(self.model, self.command('CAD.ASSEMBLY.PLACE', **self.place()))
        kept = {a.payload['object'] for a in result.artifacts if a.payload.get('unchanged')}
        self.assertIn('Other', kept)
        self.assertNotIn('Block', kept)

    def test_place_of_a_used_or_attached_body_takes_the_full_preview(self):
        from foamcad.facade import preview as preview_module
        body = self.block()
        doc = self.model.document
        command = self.command('CAD.ASSEMBLY.PLACE', **self.place())
        self.assertIsNotNone(preview_module._placement_preview(self.model, command, None))
        cut = doc.addObject('Part::Refine', 'Uses')
        cut.Source = body
        doc.recompute()
        self.assertIsNone(preview_module._placement_preview(self.model, command, None))
        full = geometry_preview(self.model, command)
        self.assertEqual(full.status.name, 'PLANNED', full.message)

    def test_place_refusal_comes_from_the_full_path(self):
        self.block()
        result = geometry_preview(self.model, self.command('CAD.ASSEMBLY.PLACE', **dict(self.place(), target='Nope')))
        self.assertNotEqual(result.status.name, 'PLANNED')
        self.assertIn('Nope', result.message)

if __name__ == '__main__':
    unittest.main()
