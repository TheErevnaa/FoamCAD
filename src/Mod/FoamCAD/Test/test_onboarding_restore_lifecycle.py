"""Pure source regression: no FoamCAD, native kernel, Qt or GUI is loaded."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import hashlib
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

path = Path(__file__).resolve().parents[1] / 'Gui' / 'onboarding.py'
# Load it inside the Gui package: reveal_if_blank imports `.native_calls` (BUG-1536), which a top-level
# module name cannot resolve. Gui/__init__.py and native_calls import nothing native at load time.
sys.path.insert(0, str(path.parents[1]))
spec = importlib.util.spec_from_file_location('Gui.onboarding_under_audit', path)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module  # test-hygiene-ok: registers the real module it has just loaded from its file under a private name, as an import would
spec.loader.exec_module(module)

class RestoreGuard(unittest.TestCase):
    def setUp(self):
        self.doc = types.SimpleNamespace(Name='Big', Label='Synthetic', Restoring=True)
        self.documents = {'Big': self.doc}
        self.fc = types.ModuleType('FoamApp')
        self.fc.listDocuments = lambda: self.documents
        self.fc.Console = types.SimpleNamespace(PrintMessage=Mock())
        self.fit = Mock()
        self.gui = types.ModuleType('FoamGui')
        self.gui_doc = types.SimpleNamespace(Modified=False, activeView=lambda: types.SimpleNamespace(fitAll=self.fit))
        self.gui.getDocument = Mock(return_value=self.gui_doc)
        self.timers = []
        core = types.ModuleType('PySide.QtCore')
        core.QTimer = types.SimpleNamespace(singleShot=lambda delay, fn: self.timers.append((delay, fn)))
        pyside = types.ModuleType('PySide')
        pyside.QtCore = core
        self.modules = patch_modules({'FoamApp': self.fc, 'FoamGui': self.gui,
                                                'PySide': pyside, 'PySide.QtCore': core})
        self.modules.start()
        self.addCleanup(self.modules.stop)
        module._AWAITING_FIRST.clear()  # PLAN-024 1-J: the created-document callback below adds to it
        self.addCleanup(module._AWAITING_FIRST.clear)
        module._READ.add('Big')  # BUG-5089: the document of these tests came from a file
        self.addCleanup(module._READ.clear)

    def test_restoring_before_limit_requeues_without_reveal(self):
        with patch.object(module, 'reveal_if_blank') as reveal:
            module._check('Big')
            reveal.assert_not_called()
            self.assertEqual(len(self.timers), 1)
            self.assertEqual(self.timers[0][0], 300)

    def test_restoring_at_retry_limit_slows_without_reveal(self):
        with patch.object(module, 'reveal_if_blank') as reveal:
            module._check('Big', module._RESTORE_RETRIES)
            reveal.assert_not_called()
            self.assertEqual([delay for delay, _ in self.timers], [1000])

    def test_restoring_after_retry_limit_slows_without_reveal(self):
        with patch.object(module, 'reveal_if_blank') as reveal:
            module._check('Big', module._RESTORE_RETRIES + 5)
            reveal.assert_not_called()
            self.assertEqual([delay for delay, _ in self.timers], [1000])

    def test_direct_reveal_during_restore_reads_no_geometry_and_changes_nothing(self):
        view = types.SimpleNamespace(Visibility=False)
        self.doc.getObject = lambda name: types.SimpleNamespace(ViewObject=view)
        with patch.object(module, '_has_visible_shape', return_value=False) as visible, \
                patch.object(module, '_records', return_value=[('Result', True, False, False, ())]) as records:
            self.assertEqual(module.reveal_if_blank(self.doc), [])
            visible.assert_not_called()
            records.assert_not_called()
            self.assertFalse(view.Visibility)
            self.fit.assert_not_called()
            self.gui.getDocument.assert_not_called()

    def test_ready_document_still_reveals_result_and_fits_once(self):
        # PLAN-024 1-J changed what this asserts: the fit used to run synchronously here, before the revealed shapes
        # were meshed and drawn, so it saw an empty scene and left the default camera (BUG-2816). It is now one
        # `native_calls.frame(..., always=True)`, which fits once the display meshes are drawn; and revealing is
        # not an edit, so a clean document stays clean.
        self.doc.Restoring = False
        view = types.SimpleNamespace(Visibility=False)
        self.doc.getObject = lambda name: types.SimpleNamespace(ViewObject=view)
        native_calls = importlib.import_module('Gui.native_calls')  # BUG-3226: not loaded yet when run alone
        with patch.object(module, '_has_visible_shape', return_value=False), \
                patch.object(module, '_records', return_value=[('Result', True, False, False, ())]), \
                patch.object(native_calls, 'frame') as frame:
            self.assertEqual(module.reveal_if_blank(self.doc), ['Result'])
            self.assertTrue(view.Visibility)
            frame.assert_called_once_with('Big', always=True)
            self.fit.assert_not_called()
            self.assertFalse(self.gui_doc.Modified)

    def test_the_reveal_is_no_step_in_the_history(self):
        # BUG-5074: recorded as an edit it made the revision an MCP client had just been given stale. What was edited
        # before it is recorded on the way in (`suspend`), so a client that missed that is still refused.
        from contextlib import contextmanager
        self.doc.Restoring = False
        log = []

        class View:
            def __setattr__(self, name, value):
                log.append((name, value))

        @contextmanager
        def suspend(document):
            log.append('in')
            yield
            log.append('out')
        self.doc.getObject = lambda name: types.SimpleNamespace(ViewObject=View())
        with patch.object(module, '_has_visible_shape', return_value=False), \
                patch.object(module, '_records', return_value=[('Result', True, False, False, ())]), \
                patch.object(importlib.import_module('Gui.history_observer'), 'suspend', suspend), \
                patch.object(importlib.import_module('Gui.native_calls'), 'frame'):
            module.reveal_if_blank(self.doc)
        self.assertEqual(log, ['in', ('Visibility', True), 'out'])

    def test_only_a_document_read_from_a_file_is_revealed(self):
        # BUG-5089: a new document had the shapes a client hid in it shown again
        observer = module._OpenObserver()
        module._READ.clear()
        self.doc.Restoring = False
        observer.slotChangedDocument(self.doc, 'FileName')  # a save
        self.assertNotIn('Big', module._READ)
        with patch.object(module, '_has_visible_shape') as looked:
            self.assertEqual(module.reveal_if_blank(self.doc), [])
            looked.assert_not_called()
        self.doc.Restoring = True
        observer.slotChangedDocument(self.doc, 'Uid')
        self.assertIn('Big', module._READ)
        observer.slotDeletedDocument(self.doc)
        self.assertNotIn('Big', module._READ)

    def test_queued_check_reveals_only_after_restore_finishes(self):
        with patch.object(module, 'reveal_if_blank') as reveal:
            module._check('Big')
            self.doc.Restoring = False
            self.timers.pop()[1]()
            reveal.assert_called_once_with(self.doc)

    def test_closed_document_queued_check_does_nothing(self):
        with patch.object(module, 'reveal_if_blank') as reveal:
            module._check('Big')
            self.documents.clear()
            self.timers.pop()[1]()
            reveal.assert_not_called()

    def test_long_restore_reveals_after_slow_retry(self):
        with patch.object(module, 'reveal_if_blank') as reveal:
            module._check('Big', module._RESTORE_RETRIES)
            self.assertEqual(len(self.timers), 1)
            self.doc.Restoring = False
            self.timers.pop()[1]()
            reveal.assert_called_once_with(self.doc)
            self.assertEqual(self.timers, [])

    def test_slow_retry_closed_document_stops(self):
        with patch.object(module, 'reveal_if_blank') as reveal:
            module._check('Big', module._RESTORE_RETRIES)
            self.documents.clear()
            self.timers.pop()[1]()
            reveal.assert_not_called()
            self.assertEqual(self.timers, [])

    def test_slow_retry_does_not_touch_reused_document_name(self):
        with patch.object(module, 'reveal_if_blank') as reveal:
            module._check('Big', module._RESTORE_RETRIES)
            self.documents['Big'] = types.SimpleNamespace(Name='Big', Restoring=False)
            self.timers.pop()[1]()
            reveal.assert_not_called()
            self.assertEqual(self.timers, [])

    def test_created_callback_does_not_touch_reused_document_name(self):
        with patch.object(module, 'reveal_if_blank') as reveal:
            module._OpenObserver().slotCreatedDocument(self.doc)
            self.documents['Big'] = types.SimpleNamespace(Name='Big', Restoring=False)
            self.timers.pop()[1]()
            reveal.assert_not_called()
            self.assertEqual(self.timers, [])


class ShippedSampleTest(unittest.TestCase):
    """F-1-13"""

    def test_only_an_unchanged_sample_in_the_examples_folder_is_a_shipped_sample(self):
        with tempfile.TemporaryDirectory() as home:
            folder, own = os.path.join(home, "examples"), os.path.join(home, "own")
            for place in (folder, own):
                os.mkdir(place)
                for name in ("A.FCStd", "Mine.FCStd", "Over.FCStd"):
                    Path(place, name).write_bytes(b"as shipped")
            shipped = hashlib.sha256(b"as shipped").hexdigest()
            Path(folder, "Over.FCStd").write_bytes(b"the user's model")
            with patch.object(module, "SHIPPED_SAMPLES", {"A.FCStd": shipped, "Over.FCStd": shipped, "Gone.FCStd": ""}):
                self.assertTrue(module.is_shipped_sample(os.path.join(folder, "A.FCStd"), folder))
                self.assertTrue(module.is_shipped_sample(os.path.join(own, "..", "examples", "A.FCStd"), folder + os.sep))
                for other in ("", os.path.join(own, "A.FCStd"), os.path.join(folder, "Mine.FCStd"),
                              os.path.join(folder, "Over.FCStd"), os.path.join(folder, "Gone.FCStd")):
                    self.assertFalse(module.is_shipped_sample(other, folder), other)

    def test_the_list_is_that_of_the_installation(self):
        examples = Path(__file__).resolve().parents[4] / "data" / "examples"
        if not (examples / "CMakeLists.txt").is_file():
            self.skipTest("the sources of the examples are not beside this tree")
        installed = (examples / "CMakeLists.txt").read_text(encoding="utf-8").partition(")")[0].split()
        self.assertEqual(module.SHIPPED_SAMPLES, {name: hashlib.sha256((examples / name).read_bytes()).hexdigest()
                                                  for name in installed if name.lower().endswith((".fcstd", ".foamcad"))})


if __name__ == '__main__':
    unittest.main()
