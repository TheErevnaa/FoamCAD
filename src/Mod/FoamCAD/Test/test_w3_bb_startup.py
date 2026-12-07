# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W3b B-B: open / start-up stalls (BUG-1650, 1651, 1654, 1655, 1657), headless parts.

The live numbers are in Test/w3_bb_startup_gui_check.py; these are the logic checks that need no Qt session.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

import Gui  # noqa: E402,F401
from foamcad.cad.browser import FeatureNode  # noqa: E402


def _recovery_dialog():
    modules = {"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")}
    modules["FoamApp"].ParamGet = lambda _path: None
    with patch_modules(modules):
        sys.modules.pop("Gui.recovery_dialog", None)
        import importlib
        return importlib.import_module("Gui.recovery_dialog")


class RecoveryScanOffTheGuiThread(unittest.TestCase):
    """BUG-1650: ``store.pending()`` reads every checkpoint's metadata; it must not run on the GUI thread."""

    def test_the_scan_runs_on_a_worker_and_is_delivered_by_the_scheduler(self):
        dialog = _recovery_dialog()
        release = threading.Event()
        seen = {}

        class Store:
            def pending(self):
                seen["scan_thread"] = threading.current_thread()
                release.wait(5)
                return "catalog"

        ticks = []
        delivered = []
        worker = dialog.scan_in_background(
            Store(), lambda catalog, error: delivered.append((catalog, error, threading.current_thread())),
            lambda ms, fn: ticks.append(fn))
        # returned without waiting for the (blocked) scan
        self.assertTrue(worker.is_alive())
        self.assertEqual(len(ticks), 1)
        ticks.pop()()  # a scheduler tick while the scan is still running re-arms itself and delivers nothing
        self.assertEqual(delivered, [])
        self.assertEqual(len(ticks), 1)
        release.set()
        worker.join(5)
        ticks.pop()()
        self.assertEqual(len(delivered), 1)
        catalog, error, thread = delivered[0]
        self.assertEqual((catalog, error), ("catalog", None))
        self.assertIs(thread, threading.current_thread())  # delivered on the caller's (GUI) thread
        self.assertIsNot(seen["scan_thread"], threading.current_thread())
        self.assertEqual(seen["scan_thread"].name, "FoamCADRecoveryScan")

    def test_a_failing_scan_is_reported_not_lost(self):
        dialog = _recovery_dialog()

        class Store:
            def pending(self):
                raise OSError("disk gone")

        ticks = []
        delivered = []
        worker = dialog.scan_in_background(Store(), lambda c, e: delivered.append((c, e)), lambda ms, fn: ticks.append(fn))
        worker.join(5)
        ticks.pop()()
        self.assertEqual(delivered[0][0], None)
        self.assertIsInstance(delivered[0][1], OSError)


class FaceHideIgnoresInertDocuments(unittest.TestCase):
    """BUG-1651: the preview clone and a document being read must not run the face-hide bookkeeping."""

    def setUp(self):
        from Gui import face_hide
        self.face_hide = face_hide
        self.scheduled = []
        view = types.SimpleNamespace(schedule=self.scheduled.append, tracks=lambda obj: False)
        self.observer = face_hide._Observer(view)

    @staticmethod
    def _object(document_name, restoring=False, with_property=True):
        document = types.SimpleNamespace(Name=document_name, Restoring=restoring)
        obj = types.SimpleNamespace(Document=document, Name="Body")
        if with_property:
            obj.FoamCADHiddenFaces = "[1]"
        return obj

    def test_a_normal_document_is_still_scheduled(self):
        obj = self._object("Model")
        self.observer.slotChangedObject(obj, "Shape")
        self.observer.slotCreatedObject(obj)
        self.assertEqual(self.scheduled, [obj, obj])

    def test_preview_clones_are_skipped(self):
        for name in ("FoamCADPreview", "FoamCADPreview1", "FoamCADPreviewScope"):
            self.observer.slotChangedObject(self._object(name), "Shape")
            self.observer.slotCreatedObject(self._object(name))
            self.observer._sweep(types.SimpleNamespace(Name=name, Objects=[self._object(name)]))
        self.assertEqual(self.scheduled, [])

    def test_a_document_being_read_is_skipped_and_swept_when_it_finishes(self):
        obj = self._object("Model", restoring=True)
        self.observer.slotChangedObject(obj, "Shape")
        self.observer.slotCreatedObject(obj)
        self.assertEqual(self.scheduled, [])
        obj.Document.Restoring = False
        self.observer.slotFinishRestoreDocument(types.SimpleNamespace(Name="Model", Objects=[obj]))
        self.assertEqual(self.scheduled, [obj])


class FeatureTreeVolumeIsLazy(unittest.TestCase):
    """BUG-1654: building the tree must not measure every solid."""

    class Shape:
        def __init__(self):
            self.reads = []

        @property
        def Solids(self):
            self.reads.append("Solids")
            return [object()]

        @property
        def Volume(self):
            self.reads.append("Volume")
            return 1000.0000000004

    def test_the_shape_is_not_measured_until_the_volume_is_asked_for(self):
        shape = self.Shape()
        node = FeatureNode("Box", "Box", "Part::Box")
        node._volume_shape = shape
        self.assertEqual(shape.reads, [])
        self.assertEqual(node.volume(), 1000.0)
        self.assertEqual(node.to_dict()["volume_mm3"], 1000.0)
        self.assertEqual(shape.reads, ["Solids", "Volume"])  # measured once, then remembered

    def test_a_node_without_a_solid_has_no_volume(self):
        node = FeatureNode("Face", "Face", "Part::Feature")
        node._volume_shape = types.SimpleNamespace(Solids=[], Volume=5.0)
        self.assertIsNone(node.to_dict()["volume_mm3"])

    def test_an_explicit_volume_is_kept(self):
        node = FeatureNode("Box", "Box", "Part::Box", volume_mm3=7.0)
        self.assertEqual(node.to_dict()["volume_mm3"], 7.0)


class SuspendTakesNoSecondSnapshotWhenNothingChanged(unittest.TestCase):
    """BUG-1655: a Save that persisted nothing new is two whole-document snapshots; it needs the first only."""

    def setUp(self):
        from Gui.history_observer import HistoryObserver
        from foamcad.observer import DocumentSnapshot, ObjectSnapshot
        from foamcad.revision import OperationJournal, RevisionGraph
        from foamcad.capability.modes import default_policy
        self.document = types.SimpleNamespace(value=1, Restoring=False, Name="Doc", FileName="")
        facade = types.SimpleNamespace(_graph=RevisionGraph(root_actor="human"), journal=OperationJournal(),
                                       _policy=default_policy())
        self.snapshots = 0

        def capture(doc):
            self.snapshots += 1
            result = DocumentSnapshot()
            result.add(ObjectSnapshot.of("Box", "Part::Box", properties={"Length": doc.value}))
            return result

        self.observer = HistoryObserver(lambda _doc: facade, capture)
        self.observer.state(self.document)
        self.observer.track_changes = True
        self.snapshots = 0

    def test_an_unchanged_section_takes_no_snapshot(self):
        with self.observer.suspend(self.document):
            pass
        self.assertEqual(self.snapshots, 0)

    def test_a_section_that_signals_a_change_is_snapshotted_on_exit(self):
        obj = types.SimpleNamespace(Document=self.document)
        with self.observer.suspend(self.document):
            self.document.value = 2
            self.observer.slotChangedObject(obj, "Length")
        self.assertEqual(self.snapshots, 1)
        # and the new baseline is the changed state: the next reconcile finds no difference
        self.assertEqual(self.observer.reconcile(self.document), [])

    def test_without_change_tracking_the_exit_snapshot_stays(self):
        self.observer.track_changes = False
        with self.observer.suspend(self.document):
            pass
        self.assertEqual(self.snapshots, 2)  # entry reconcile + exit baseline, as before


class PreviewCloneCopyIsQuiet(unittest.TestCase):
    """BUG-3504: observers that never act on a preview clone are off while it is copied."""

    def test_every_factory_is_entered_around_the_copy_and_left_in_reverse(self):
        from contextlib import contextmanager
        from foamcad.facade import preview
        events = []

        def factory(tag):
            @contextmanager
            def quiet():
                events.append("off " + tag)
                try:
                    yield
                finally:
                    events.append("on " + tag)
            return quiet

        def broken():
            raise RuntimeError("cannot detach")

        with patch.object(preview, "COPY_QUIET", [factory("a"), broken, factory("b")]):
            with self.assertRaises(ValueError):
                with preview.quiet_copy():
                    events.append("copy")
                    raise ValueError("the copy failed")
        self.assertEqual(events, ["off a", "off b", "copy", "on b", "on a"])

    def test_onboarding_ignores_a_preview_clone(self):
        from Gui import onboarding
        timers = []
        qtcore = types.ModuleType("PySide.QtCore")
        qtcore.QTimer = types.SimpleNamespace(singleShot=lambda ms, fn: timers.append((ms, fn)))
        pyside = types.ModuleType("PySide")
        pyside.QtCore = qtcore
        with patch_modules({"PySide": pyside, "PySide.QtCore": qtcore}):
            onboarding._OpenObserver().slotCreatedDocument(types.SimpleNamespace(Name="FoamCADPreview001"))
        self.assertEqual(timers, [])
        self.assertNotIn("FoamCADPreview001", onboarding._AWAITING_FIRST)


class OnboardingWaitsForALoadingDocument(unittest.TestCase):
    """BUG-1657: the blank-document check must not run while the document is still being read."""

    def test_a_restoring_document_is_rechecked_later_not_revealed(self):
        from Gui import onboarding
        doc = types.SimpleNamespace(Name="Big", Restoring=True)
        foamcad = types.ModuleType("FoamApp")
        foamcad.listDocuments = lambda: {"Big": doc}
        timers = []
        qtcore = types.ModuleType("PySide.QtCore")
        qtcore.QTimer = types.SimpleNamespace(singleShot=lambda ms, fn: timers.append((ms, fn)))
        pyside = types.ModuleType("PySide")
        pyside.QtCore = qtcore
        revealed = []
        with patch_modules({"FoamApp": foamcad, "PySide": pyside, "PySide.QtCore": qtcore}), \
                patch.object(onboarding, "reveal_if_blank", lambda d: revealed.append(d) or []):
            onboarding._check("Big")
            self.assertEqual(revealed, [])
            self.assertEqual(len(timers), 1)
            doc.Restoring = False
            timers.pop()[1]()
            self.assertEqual(revealed, [doc])
            self.assertEqual(timers, [])

    def test_a_long_restore_bounds_fast_retries_then_uses_one_slow_check_until_ready(self):
        from Gui import onboarding

        class LoadingDocument:
            Name = "Big"
            Restoring = True

            @property
            def Objects(self):
                raise AssertionError("the loading document's objects must not be read")

        doc = LoadingDocument()
        foamcad = types.ModuleType("FoamApp")
        foamcad.listDocuments = lambda: {"Big": doc}
        timers = []
        qtcore = types.ModuleType("PySide.QtCore")
        qtcore.QTimer = types.SimpleNamespace(singleShot=lambda ms, fn: timers.append((ms, fn)))
        pyside = types.ModuleType("PySide")
        pyside.QtCore = qtcore
        revealed = []
        with patch_modules({"FoamApp": foamcad, "PySide": pyside, "PySide.QtCore": qtcore}), \
                patch.object(onboarding, "reveal_if_blank", lambda d: revealed.append(d) or []):
            onboarding._check("Big")
            # Bound the rapid checks rather than abandon a valid long restore.
            for _ in range(onboarding._RESTORE_RETRIES):
                self.assertEqual(len(timers), 1)
                delay, callback = timers.pop()
                self.assertEqual(delay, 300)
                self.assertEqual(revealed, [])
                callback()
            for _ in range(3):
                self.assertEqual(len(timers), 1)
                delay, callback = timers.pop()
                self.assertEqual(delay, 1000)
                self.assertEqual(revealed, [])
                callback()
            self.assertEqual(len(timers), 1)
            doc.Restoring = False
            timers.pop()[1]()
            self.assertEqual(revealed, [doc])
            self.assertEqual(timers, [])


class ColdBaselineDoesNotExportShapes(unittest.TestCase):
    """BUG-1655: the first snapshot of a document exported every shape (3.0 s for a real 19 MB model)."""

    class Shape:
        exports = 0

        def __init__(self, geometry, tshape=None):
            self.geometry = geometry
            self.tshape = tshape if tshape is not None else object()
            self.Orientation = "F"
            self.Matrix = 1

        def isNull(self):
            return False

        def isEqual(self, other):
            return self.tshape is other.tshape

        def isPartner(self, other):
            return False

        def exportBrepToString(self):
            type(self).exports += 1
            return "BREP " + self.geometry

    class Object:
        PropertiesList = ["Length"]
        TypeId = "Part::Box"

        def __init__(self, name, shape):
            self.Name = name
            self.Shape = shape
            self.Length = 10

    class Document:
        Name = "ColdDoc"

        def __init__(self, objects):
            self.Objects = objects

    def setUp(self):
        from Gui import history_observer
        from foamcad.observer import diff
        self.ho = history_observer
        self.diff = diff
        self.Shape.exports = 0
        self.ho._BREPS.pop("ColdDoc", None)
        self.addCleanup(self.ho._BREPS.pop, "ColdDoc", None)

    def test_the_baseline_exports_nothing_and_an_untouched_document_reads_unchanged(self):
        document = self.Document([self.Object("A", self.Shape("a")), self.Object("B", self.Shape("b"))])
        before = self.ho.snapshot(document)
        self.assertEqual(self.Shape.exports, 0)
        after = self.ho.snapshot(document)
        self.assertEqual(self.Shape.exports, 0)
        self.assertFalse(self.diff(before, after))

    def test_a_rebuild_with_identical_geometry_is_still_no_change(self):
        a, b = self.Shape("a"), self.Shape("b")
        document = self.Document([self.Object("A", a), self.Object("B", b)])
        before = self.ho.snapshot(document)
        document.Objects[0].Shape = self.Shape("a")  # recompute: a new shape, the same geometry
        after = self.ho.snapshot(document)
        self.assertEqual(self.Shape.exports, 2)  # the old and the new one, only for the shape that changed identity
        self.assertFalse(self.diff(before, after))
        self.ho.snapshot(document)
        self.assertEqual(self.Shape.exports, 2)  # and now remembered

    def test_a_rebuild_with_different_geometry_is_an_edit(self):
        document = self.Document([self.Object("A", self.Shape("a")), self.Object("B", self.Shape("b"))])
        before = self.ho.snapshot(document)
        document.Objects[1].Shape = self.Shape("b longer")
        after = self.ho.snapshot(document)
        self.assertTrue(self.diff(before, after))
        # the edit is the new baseline: a third snapshot of the same state differs from it by nothing
        self.assertFalse(self.diff(after, self.ho.snapshot(document)))

    def test_an_object_created_after_the_baseline_gets_a_real_digest(self):
        document = self.Document([self.Object("A", self.Shape("a"))])
        self.ho.snapshot(document)
        document.Objects.append(self.Object("C", self.Shape("c")))
        after = self.ho.snapshot(document)
        self.assertEqual(self.Shape.exports, 1)
        self.assertFalse(after.objects["C"].shape_hash.startswith("cold:"))
        self.assertTrue(after.objects["A"].shape_hash.startswith("cold:"))  # the baseline's own tokens stay

    def test_a_preview_clone_gets_no_history_state(self):
        observer = self.ho.HistoryObserver(lambda _d: None, lambda _d: self.fail("a clone is not snapshotted"))
        observer.slotCreatedDocument(types.SimpleNamespace(Name="FoamCADPreview", Restoring=False))
        observer.slotCreatedDocument(types.SimpleNamespace(Name="FoamCADPreviewScope", Restoring=False))
        self.assertEqual(observer.states, {})

    def test_closing_the_document_drops_its_tokens(self):
        document = self.Document([self.Object("A", self.Shape("a"))])
        self.ho.snapshot(document)
        self.assertIn("ColdDoc", self.ho._BREPS)
        observer = self.ho.HistoryObserver(lambda _d: None, lambda _d: None)
        observer.slotDeletedDocument(document)
        self.assertNotIn("ColdDoc", self.ho._BREPS)


if __name__ == "__main__":
    unittest.main()
