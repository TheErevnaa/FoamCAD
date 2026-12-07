# SPDX-License-Identifier: LGPL-2.1-or-later
"""Lasso sampling/dedupe (D-01) without a GUI."""

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

_GUI = Path(__file__).resolve().parents[1] / 'Gui'
if str(_GUI.parent) not in sys.path:  # modules load as package 'Gui': their relative imports resolve
    sys.path.insert(0, str(_GUI.parent))


def _load(name):
    stubs = {'FoamApp': types.ModuleType('FoamApp'), 'FoamGui': types.ModuleType('FoamGui')}
    with patch_modules(stubs):
        spec = importlib.util.spec_from_file_location('_under_test_' + name, _GUI / (name + '.py'))
        module = importlib.util.module_from_spec(spec)
        # statusbar's lasso filter imports its pure siblings (.selection_tools, .toolmode) at call time.
        module.__package__ = 'Gui'
        spec.loader.exec_module(module)
    return module


class TestLassoSelection(unittest.TestCase):
    def setUp(self):
        self.sb = _load('statusbar')

    def test_samples_stay_inside_the_polygon(self):
        triangle = [(0, 0), (120, 0), (0, 120)]
        samples = self.sb.lasso_samples(triangle)
        self.assertTrue(samples)
        self.assertTrue(all(x + y <= 120 for x, y in samples))
        self.assertNotIn((108, 108), samples)
        self.assertIn((48, 48), samples)

    def test_objects_narrower_than_the_grid_are_chosen_by_centre_without_picks(self):
        square = [(0, 0), (600, 0), (600, 600), (0, 600)]
        boxes = {'in': (100, 100, 104, 104), 'out': (700, 100, 704, 104),
                 'wide': (300, 300, 400, 400)}
        samples, small = self.sb.plan_lasso(square, boxes, pick_budget=10_000)
        self.assertEqual(small, ['in'])
        # Only grid points near the wide object are ray-picked.
        self.assertTrue(samples)
        self.assertTrue(all(280 <= x <= 420 and 280 <= y <= 420 for x, y in samples))

    def test_an_unprojectable_object_keeps_picks_over_the_whole_lasso(self):
        square = [(0, 0), (600, 0), (600, 600), (0, 600)]
        samples, _ = self.sb.plan_lasso(square, {'mesh': None}, pick_budget=10_000)
        self.assertEqual(samples, self.sb.lasso_samples(square))

    def test_the_pick_budget_coarsens_the_grid_into_centre_picks(self):
        square = [(0, 0), (600, 0), (600, 600), (0, 600)]
        boxes = {f'b{i}': (i * 30, 0, i * 30 + 20, 20) for i in range(20)}
        samples, small = self.sb.plan_lasso(square, boxes, pick_budget=10_000)
        self.assertEqual(small, [])
        samples, small = self.sb.plan_lasso(square, boxes, pick_budget=5)
        self.assertLessEqual(len(samples), 5)
        self.assertEqual(len(small), 20)

    def test_thousands_of_grid_hits_collapse_to_distinct_refs(self):
        hits = [('D', 'Box', 'Face1')] * 3000 + [('D', 'Box', 'Face2')] * 10 + [('D', 'Cyl', '')]
        self.assertEqual(self.sb.filtered_refs(hits),
                         [('D', 'Box', 'Face1'), ('D', 'Box', 'Face2'), ('D', 'Cyl', '')])

    def test_face_filter_drops_other_kinds_before_selecting(self):
        self.sb._SELECTION_FILTER[0] = 'Face'
        hits = [('D', 'Box', 'Edge3'), ('D', 'Box', 'Face1'), ('D', 'Box', 'Vertex2')]
        self.assertEqual(self.sb.filtered_refs(hits), [('D', 'Box', 'Face1')])


class TestIdleTicks(unittest.TestCase):
    """D-08: idle refresh ticks skip work while nothing they show changed."""

    def setUp(self):
        self.sb = _load('statusbar')
        self.edit = None
        gui = types.SimpleNamespace(getInEdit=lambda: self.edit)
        self.sb.FoamGui = types.SimpleNamespace(activeDocument=lambda: gui, activeWorkbench=lambda: None)
        self.document = types.SimpleNamespace(Name='D', UndoCount=0, RedoCount=0)
        params = types.SimpleNamespace(GetInt=lambda *_args: 0)
        self.sb.FoamApp = types.SimpleNamespace(ActiveDocument=self.document, ParamGet=lambda _path: params)

    def test_stamp_is_stable_at_idle_and_moves_with_state(self):
        stamp = self.sb.activity_stamp()
        self.assertEqual(stamp, self.sb.activity_stamp())
        self.sb._SELECTION_EVENTS[0] += 1
        self.assertNotEqual(stamp, self.sb.activity_stamp())
        stamp = self.sb.activity_stamp()
        self.document.UndoCount = 1
        self.assertNotEqual(stamp, self.sb.activity_stamp())

    def test_edit_mode_always_refreshes(self):
        self.edit = object()
        self.assertIsNone(self.sb.activity_stamp())


class TestPreviewScope(unittest.TestCase):
    """D-02: a background preview copies what its parameters name, not the document."""

    def setUp(self):
        self.jobs = _load('preview_jobs')
        objects = {'Box': object(), 'Sketch': object()}
        self.doc = types.SimpleNamespace(getObject=objects.get)
        units = types.SimpleNamespace(Quantity=self._quantity)
        self.foamcad = types.SimpleNamespace(Units=units)

    @staticmethod
    def _quantity(text):
        if not text.endswith(' mm'):
            raise ValueError(text)
        return types.SimpleNamespace(Value=float(text[:-3]))

    def names(self, command_id, params):
        with patch_modules({'FoamApp': self.foamcad}):
            return self.jobs.scope_names(self.doc, command_id, params)

    def test_named_objects_and_largest_length(self):
        found = self.names('DIRECT.PULL.PLANAR', {'base': 'Box', 'faces': [3], 'distance': '25 mm',
                                                  'profile': {'refs': ['Sketch.Edge1']}})
        self.assertEqual(found, ({'Box', 'Sketch'}, 25.0))

    def test_world_boxes_are_measured_once_per_memo(self):
        seen = []
        box = types.SimpleNamespace(enlarge=lambda _margin: None)

        def world_box(obj):
            seen.append(obj.Name)
            return box if obj.Name == 'Box' else None
        self.jobs._world_box = world_box
        objects = {name: types.SimpleNamespace(Name=name, InListRecursive=[],
                                               getParentGeoFeatureGroup=lambda: None)
                   for name in ('Box', 'Other')}
        self.doc = types.SimpleNamespace(getObject=objects.get, Objects=list(objects.values()))
        boxes = {}
        with patch_modules({'FoamApp': self.foamcad}):
            for _ in range(2):
                scope = self.jobs.preview_scope(self.doc, 'DIRECT.PULL.PLANAR', {'base': 'Box'}, boxes)
        self.assertEqual(scope, {'Box'})
        self.assertEqual(seen, ['Box', 'Other'])  # the second preview reuses both

    def test_whole_document_when_the_result_reaches_beyond_named_bodies(self):
        self.assertIsNone(self.names('CFD.ENCLOSURE.BOX', {'base': 'Box'}))
        self.assertIsNone(self.names('DIRECT.PULL.PLANAR', {'base': 'Box', 'through_all': True}))
        self.assertIsNone(self.names('DIRECT.PULL.PLANAR', {'base': 'Missing'}))


class TestReconcileSkipsUnchangedDocuments(unittest.TestCase):
    """D-02: a preview does not re-snapshot a document no signal changed."""

    def test_snapshot_only_after_a_change_signal(self):
        sys.path.insert(0, str(_GUI.parent))
        from Gui.history_observer import HistoryObserver
        calls = []
        document = types.SimpleNamespace(Name='D', Restoring=False, value=1)

        def capture(doc):
            from foamcad.observer import DocumentSnapshot, ObjectSnapshot
            calls.append(doc.value)
            result = DocumentSnapshot()
            result.add(ObjectSnapshot.of('Box', 'Part::Box', properties={'Length': doc.value}))
            return result

        observer = HistoryObserver(lambda _doc: None, capture)
        observer.track_changes = True
        observer.state(document)
        observer.reconcile(document)
        with observer.suspend_all():
            pass
        self.assertEqual(len(calls), 1)
        observer.slotChangedObject(types.SimpleNamespace(Document=document), 'Length')
        observer.reconcile(document)
        self.assertEqual(len(calls), 2)

    def test_closing_a_document_releases_its_session(self):
        # D-09: the per-document Facade must not outlive its document.
        sys.path.insert(0, str(_GUI.parent))
        from Gui.history_observer import HistoryObserver
        released = []
        observer = HistoryObserver(lambda _doc: None, lambda _doc: None)
        observer.on_deleted = released.append
        observer.slotDeletedDocument(types.SimpleNamespace(Name='Closed'))
        self.assertEqual(released, ['Closed'])


class TestPreviewOverlayKeptUntilReplaced(unittest.TestCase):
    """ISSUE-25 D-02: the old overlay stays while the next one computes and goes when stale."""

    def setUp(self):
        sys.path.insert(0, str(_GUI.parent))
        from Gui import preview_jobs
        self.jobs = preview_jobs
        self.cleared, self.results = [], []
        self.doc = types.SimpleNamespace(Name='D')
        self.facade = types.SimpleNamespace(head='r1')
        self.stamps = {'model': 'm1'}
        manager = object.__new__(preview_jobs.Manager)
        manager.events, manager.heartbeat_delays, manager.completed = [], [], []
        manager.epoch = types.SimpleNamespace(value=lambda _doc: 7, reasons={})
        manager.payload = None
        manager.pool = types.SimpleNamespace(cancel=lambda: None,
                                             take=lambda *_a, **_k: manager.payload)
        ticket = types.SimpleNamespace(generation=1, key='k', submitted=0.0)
        manager.current = (ticket, self.doc, self.facade, 'm1', 's1', self.results.append,
                           'DIRECT.PULL.PLANAR', {'revision': 'r1'}, 7, None)
        self.manager = manager

    def deliver(self, active):
        foamcad = types.SimpleNamespace(ActiveDocument=active)
        options_host = types.SimpleNamespace(model_stamp=lambda _doc: self.stamps['model'],
                                             _selection_stamp=lambda: 's1')
        with patch_modules({'FoamApp': foamcad, 'Gui.options_host': options_host}), \
                patch.object(self.jobs, '_clear_overlay', lambda: self.cleared.append(1)):
            self.manager._deliver(0)

    def test_overlay_is_kept_while_the_next_preview_computes(self):
        self.deliver(self.doc)
        self.assertEqual(self.cleared, [])
        self.assertIsNotNone(self.manager.current)

    def test_stale_request_clears_the_kept_overlay(self):
        self.deliver(object())  # another document became active
        self.assertEqual(self.cleared, [1])
        self.assertEqual(self.results[0].status.value, 'CANCELLED')

    def test_model_change_at_delivery_clears_the_kept_overlay(self):
        self.manager.payload = {'status': 'PLANNED'}
        self.stamps['model'] = 'm2'
        self.deliver(self.doc)
        self.assertEqual(self.cleared, [1])
        self.assertEqual(self.results[0].status.value, 'CANCELLED')

    def test_submit_does_not_remove_the_overlay(self):
        import inspect
        source = inspect.getsource(self.jobs.Manager.submit)
        self.assertNotIn('clear()', source)


class TestHandleReleasesViewCallbacks(unittest.TestCase):
    """ISSUE-25: the view kept each Pull handle, and so its Options dock, alive."""

    def test_unbind_removes_with_the_names_it_added(self):
        manipulator = _load('manipulator')
        registered = []

        class View:  # View3DInventorPy accepts only add* names, for remove too.
            def addDraggerCallback(self, dragger, kind, method):
                registered.append((kind, method))

            def removeDraggerCallback(self, dragger, kind, method):
                if not kind.startswith('add'):
                    raise TypeError(kind)
                registered.remove((kind, method))

        handle = object.__new__(manipulator.ParameterHandle)
        handle.view, handle.dragger = View(), object()
        handle.bind()
        self.assertEqual(len(registered), 3)
        handle.unbind()
        self.assertEqual(registered, [])


if __name__ == '__main__':
    unittest.main()
