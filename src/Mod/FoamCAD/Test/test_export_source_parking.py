# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1570 scratch export must preserve the source undo stack and active document.

Pure CPython: export geometry is doubled; the native grouped-transaction side
 effect is modeled at scratch creation, and scratch cleanup may fail.
"""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import contextlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from foamcad.publish import handlers


class ExportSourceParking(unittest.TestCase):
    def fixture(self, *, active=True):
        source = SimpleNamespace(Name='Design', undo=['Move Body'])
        state = SimpleNamespace(active=source if active else None, calls=[], events=[])
        def activate(name):
            state.calls.append(name)
            state.active = source if name else None
        preference = SimpleNamespace(GetString=lambda *a: 'AP214IS', GetInt=lambda *a: 0)
        app = SimpleNamespace(activeDocument=lambda: state.active,
                              setActiveDocument=activate, ParamGet=lambda *a: preference)
        return source, state, app

    def run_export(self, *, scratch=True, tree=False, fault=None, active=True):
        source, state, app = self.fixture(active=active)
        @contextlib.contextmanager
        def copies(*args):
            state.events.append(('create', state.active))
            # FoamCAD groups a scratch mutation onto the active source document.
            if state.active is source:
                source.undo.insert(0, '-> Export Step')
            try:
                if fault == 'create':
                    raise RuntimeError('create failure')
                yield [], [], []
            finally:
                state.events.append(('close', state.active))
                if fault == 'close':
                    raise RuntimeError('close failure')
        def write(*args, **kwargs):
            state.events.append(('write', state.active))
            if fault == 'write':
                raise RuntimeError('write failure')
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch_modules({'FoamApp': app,
                'Import': SimpleNamespace(export=write)}))
            for name, value in {'_foamcad': lambda: app,
                                '_part': lambda: SimpleNamespace(setStaticValue=lambda *a: None),
                                '_features': lambda objects: [], '_styles': lambda objects: [],
                                '_placed_alone': lambda objects: scratch,
                                '_has_structure': lambda objects: tree,
                                '_framed_copies': copies, '_scaled_tree': copies}.items():
                stack.enter_context(mock.patch.object(handlers, name, value))
            if fault:
                with self.assertRaisesRegex(RuntimeError, fault + ' failure'):
                    handlers.write_xcaf([], 'export.step', unit='CM' if tree else 'MM')
            else:
                handlers.write_xcaf([], 'export.step', unit='CM' if tree else 'MM')
        self.assertEqual(source.undo, ['Move Body'])
        self.assertIs(state.active, source if active else None)
        return state

    def test_placed_body_scratch_does_not_add_grouped_undo(self):
        state = self.run_export()
        self.assertEqual([name for name, _ in state.events], ['create', 'write', 'close'])
        self.assertTrue(all(active is None for _, active in state.events))
        self.assertEqual(state.calls, ['', 'Design'])

    def test_scaled_assembly_scratch_stays_parked_through_close(self):
        state = self.run_export(tree=True)
        self.assertTrue(all(active is None for _, active in state.events))

    def test_writer_failure_closes_scratch_then_restores_source(self):
        state = self.run_export(fault='write')
        self.assertEqual([name for name, _ in state.events], ['create', 'write', 'close'])
        self.assertTrue(all(active is None for _, active in state.events))

    def test_scratch_creation_failure_restores_source(self):
        self.run_export(fault='create')

    def test_scratch_close_failure_restores_source(self):
        self.run_export(fault='close')

    def test_direct_export_keeps_source_active(self):
        state = self.run_export(scratch=False)
        self.assertEqual(state.calls, [])
        self.assertEqual([name for name, _ in state.events], ['write'])
        self.assertIsNotNone(state.events[0][1])

    def test_headless_export_without_active_document_stays_inactive(self):
        state = self.run_export(active=False)
        self.assertEqual(state.calls, [])
        self.assertTrue(all(active is None for _, active in state.events))

    def test_closed_source_during_export_does_not_mask_writer_failure(self):
        source, state, app = self.fixture()
        def activate(name):
            if name:
                raise RuntimeError('source already closed')
            state.active = None
        app.setActiveDocument = activate
        with patch_modules({'FoamApp': app}), mock.patch.object(handlers, '_foamcad', return_value=app):
            with self.assertRaisesRegex(ValueError, 'writer failed'):
                with handlers._park_export_source():
                    raise ValueError('writer failed')


if __name__ == '__main__':
    unittest.main()
