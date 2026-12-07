# SPDX-License-Identifier: LGPL-2.1-or-later
"""A private preview document must not invalidate the Options selection."""

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins below are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({})

if "FoamApp" not in sys.modules:
    _STUBS.stubs["FoamApp"] = types.ModuleType("FoamApp")

with _STUBS:
    from Gui.preview import _restore_private_preview_selection, _selection_snapshot
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class Selection:
    def __init__(self, entries=()):
        self.entries = list(entries)

    def getSelectionEx(self):
        return [types.SimpleNamespace(
            DocumentName=doc, ObjectName=obj, SubElementNames=sub)
            for doc, obj, sub in self.entries]

    def addSelection(self, doc, obj, sub=None):
        self.entries.append((doc, obj, (sub,) if sub else ()))


class TestPrivatePreviewSelection(unittest.TestCase):
    def setUp(self):
        self.document = types.SimpleNamespace(
            Name="Source", getObject=lambda name: object() if name == "Wall" else None)

    def test_restores_whole_object_after_clone_clears_selection(self):
        selection = Selection([("Source", "Wall", ())])
        before = _selection_snapshot(selection)
        selection.entries.clear()
        with patch.object(sys.modules["FoamApp"], "ActiveDocument", self.document,
                          create=True):
            _restore_private_preview_selection(self.document, selection, before)
        self.assertEqual(selection.entries, [("Source", "Wall", ())])

    def test_restores_subelement_address(self):
        selection = Selection([("Source", "Wall", ("Face1",))])
        before = _selection_snapshot(selection)
        selection.entries.clear()
        with patch.object(sys.modules["FoamApp"], "ActiveDocument", self.document,
                          create=True):
            _restore_private_preview_selection(self.document, selection, before)
        self.assertEqual(selection.entries, [("Source", "Wall", ("Face1",))])

    def test_keeps_user_selection_and_does_not_restore_to_other_document(self):
        before = (("Source", "Wall", ()),)
        selection = Selection([("Source", "Other", ())])
        with patch.object(sys.modules["FoamApp"], "ActiveDocument", self.document,
                          create=True):
            _restore_private_preview_selection(self.document, selection, before)
        self.assertEqual(selection.entries, [("Source", "Other", ())])
        selection.entries.clear()
        with patch.object(sys.modules["FoamApp"], "ActiveDocument",
                          types.SimpleNamespace(Name="Other"), create=True):
            _restore_private_preview_selection(self.document, selection, before)
        self.assertEqual(selection.entries, [])

    def test_does_not_restore_deleted_source_object(self):
        selection = Selection()
        with patch.object(sys.modules["FoamApp"], "ActiveDocument", self.document,
                          create=True):
            _restore_private_preview_selection(
                self.document, selection, (("Source", "Deleted", ()),))
        self.assertEqual(selection.entries, [])


class PickedSelection:
    """Like FoamCAD's: a sub-element added without a point reads (0, 0, 0)."""
    def __init__(self, entries=()):
        self.entries = list(entries)

    def getSelectionEx(self):
        return [types.SimpleNamespace(
            DocumentName=doc, ObjectName=obj, SubElementNames=(sub,),
            PickedPoints=[types.SimpleNamespace(x=x, y=y, z=z)])
            for doc, obj, sub, (x, y, z) in self.entries]

    def addSelection(self, doc, obj, sub=None, x=0.0, y=0.0, z=0.0):
        self.entries.append((doc, obj, sub, (x, y, z)))


class TestPreviewKeepsPickPoint(unittest.TestCase):
    """Agent K: after the first preview PickedPoints read (0, 0, 0), so handles
    that anchor on the pick point jumped to the face's default anchor."""
    def test_restored_face_keeps_its_pick_point(self):
        document = types.SimpleNamespace(Name="Source", getObject=lambda name: object())
        selection = PickedSelection([("Source", "Wall", "Face6", (3.5, -2.0, 10.0))])
        before = _selection_snapshot(selection)
        selection.entries.clear()
        with patch.object(sys.modules["FoamApp"], "ActiveDocument", document, create=True):
            _restore_private_preview_selection(document, selection, before)
        (restored,) = selection.getSelectionEx()
        self.assertEqual(restored.SubElementNames, ("Face6",))
        point = restored.PickedPoints[0]
        self.assertEqual((point.x, point.y, point.z), (3.5, -2.0, 10.0))

    def test_restored_whole_body_keeps_its_click_point(self):
        # ISSUE-26: a triple-clicked body's point lives only in the complete
        # selection; the Refinement Volume preview lost it on every update.
        document = types.SimpleNamespace(Name="Source", getObject=lambda name: object())
        selection = PickedSelection()
        selection.getSelectionEx = lambda: [types.SimpleNamespace(
            DocumentName="Source", ObjectName="Obj", SubElementNames=(), PickedPoints=())]
        selection.getCompleteSelection = lambda: [types.SimpleNamespace(
            DocumentName="Source", ObjectName="Obj", SubElementNames=("",),
            PickedPoints=[types.SimpleNamespace(x=80.0, y=35.0, z=10.0)])]
        before = _selection_snapshot(selection)
        self.assertEqual(before, (("Source", "Obj", (), ((80.0, 35.0, 10.0),)),))
        selection.getSelectionEx = lambda: []
        with patch.object(sys.modules["FoamApp"], "ActiveDocument", document, create=True):
            _restore_private_preview_selection(document, selection, before)
        self.assertEqual(selection.entries, [("Source", "Obj", "", (80.0, 35.0, 10.0))])


class _Doc:
    def __init__(self, name, objects=()):
        self.Name = name
        self.Objects = [types.SimpleNamespace(Name=n) for n in objects]

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)


class TestSnapshotActivation(unittest.TestCase):
    """A background snapshot must not activate the user's document again (ISSUE-26).

    Each activation updates every view, re-tests every command and wakes the
    activation observers on the GUI thread. Closing the hidden temporary
    snapshot leaves the user's document active."""

    def snapshot(self, closing_changes_active):
        user = _Doc("Model", ["Box"])
        app = types.ModuleType("FoamApp")
        app.docs, app.ActiveDocument, app.activations = {"Model": user}, user, []

        def new_document(name, label, hidden, temporary):
            staged = _Doc(name)
            staged.copyObject = lambda objs, deep: staged.Objects.extend(
                types.SimpleNamespace(Name=o.Name) for o in objs)
            staged.saveCopy = lambda path: None
            app.docs[name] = staged
            return staged  # a temporary document leaves the active one alone

        def close_document(name):
            app.docs.pop(name)
            if closing_changes_active:
                app.ActiveDocument = None

        def set_active(name):
            app.activations.append(name)
            app.ActiveDocument = app.docs[name]
        app.newDocument, app.closeDocument, app.setActiveDocument = new_document, close_document, set_active
        app.listDocuments = lambda: dict(app.docs)
        gui = types.ModuleType("FoamGui")
        gui.Selection = Selection()
        history = types.ModuleType("Gui.history_observer")
        history.suspend_all = contextmanager(lambda: (yield))
        from Gui import preview_jobs
        with patch_modules({"FoamApp": app, "FoamGui": gui, "Gui.history_observer": history}):
            copied = preview_jobs._save_scoped(user, {"Box"}, "unused.FCStd")
        return app, user, copied

    def test_an_unchanged_active_document_is_not_activated_again(self):
        app, user, copied = self.snapshot(closing_changes_active=False)
        self.assertEqual(copied, {"Box"})
        self.assertIs(app.ActiveDocument, user)
        self.assertEqual(app.activations, [])

    def test_a_lost_active_document_is_restored(self):
        app, user, _ = self.snapshot(closing_changes_active=True)
        self.assertEqual(app.activations, ["Model"])
        self.assertIs(app.ActiveDocument, user)


if __name__ == "__main__":
    unittest.main()
