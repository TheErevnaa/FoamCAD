# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2186 / PLAN-019 P4: undo/redo no longer recompute what they restored consistently.

`purge_consistent_touched` marks an object up to date only if it is Touched, holds the shape (same TShape) it held when
last seen up to date with these exact properties, and is built from up-to-date inputs that still hold the shapes it was
built from. Everything else recomputes as before. The stand-ins below model the pieces of a document the rule reads.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import patch_modules  # noqa: E402
from foamcad.facade import history  # noqa: E402


class FShape:
    """A TShape stand-in: `isEqual` is identity of the TShape; `geometry` is what a recompute reproduces."""

    def __init__(self, geometry):
        self.geometry = geometry

    def isNull(self):
        return False

    def isEqual(self, other):
        return self is other


class FObj:
    def __init__(self, document, name, props=None, inputs=(), builds=None, proxy=None):
        self.Document = document
        self.Name = name
        self.props = dict(props or {})
        self.OutList = list(inputs)
        self.builds = builds or (lambda obj: ("solid", name, tuple(sorted(obj.props.items())),
                                              tuple(o.Shape.geometry for o in obj.OutList)))
        self.Proxy = proxy
        self.State = ["Touched"]
        self.Shape = FShape(self.builds(self))
        self.purged = 0

    PropertiesList = property(lambda self: sorted(self.props) + ["Shape", "Label"])
    InList = property(lambda self: [o for o in self.Document.Objects if self in o.OutList])

    def getTypeIdOfProperty(self, name):
        return "Part::PropertyPartShape" if name == "Shape" else "App::PropertyString"

    def __getattr__(self, name):
        try:
            return self.__dict__["props"][name]
        except KeyError:
            raise AttributeError(name) from None

    def purgeTouched(self):
        self.purged += 1
        self.State = ["Up-to-date"]


class FDoc:
    def __init__(self, name="Doc"):
        self.Name = name
        self.Objects = []
        self.recomputes = 0
        self.recomputed = []

    def add(self, *args, **kw):
        obj = FObj(self, *args, **kw)
        self.Objects.append(obj)
        return obj

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)

    def recompute(self):
        """The kernel rule: a touched object, and what is built from it, is rebuilt into a NEW TShape."""
        self.recomputes += 1
        dirty = {o.Name for o in self.Objects if "Touched" in o.State}
        for obj in self.Objects:  # creation order is also topological here
            if obj.Name in dirty or any(i.Name in dirty for i in obj.OutList):
                dirty.add(obj.Name)
                obj.Shape = FShape(obj.builds(obj))
                obj.State = ["Up-to-date"]
                self.recomputed.append(obj.Name)

    def settle(self):
        """What the user sees after the first recompute: everything up to date."""
        for obj in self.Objects:
            obj.State = ["Up-to-date"]


def _cut_document():
    document = FDoc()
    base = document.add("Base", {"Length": "10 mm"})
    tool = document.add("Tool", {"Radius": "2 mm"})
    cut = document.add("Cut", {"Refine": "false"}, inputs=[base, tool])
    document.settle()
    return document, base, tool, cut


def _redo_after_undo(document, name):
    """A transaction restores the object with its old TShape and leaves it Touched (probe_redo.py)."""
    gone = next(o for o in document.Objects if o.Name == name)
    document.Objects.remove(gone)
    back = FObj(document, name, gone.props, inputs=gone.OutList, builds=gone.builds)
    back.Shape = gone.Shape
    document.Objects.append(back)
    return back


class ExplainLeftTests(unittest.TestCase):
    """BUG-2186: the reason an object recomputes after a redo is named, not guessed."""

    def setUp(self):
        history._STATES.clear()

    def test_names_the_rule_that_held_each_object_back(self):
        document, base, tool, cut = _cut_document()
        self.assertEqual(history.explain_left(document, ["Cut"]),
                         {"Cut": "no recorded up-to-date state"})
        history.record_consistent_state(document)
        cut.State = ["Touched"]
        cut.Shape = FShape("rebuilt elsewhere")
        self.assertEqual(history.explain_left(document, ["Cut"]),
                         {"Cut": "shape differs from every recorded state"})
        cut.Shape = history._STATES["Doc"]["Cut"][-1][0]
        cut.props["Refine"] = "true"
        self.assertEqual(history.explain_left(document, ["Cut"]),
                         {"Cut": "properties differ from the recorded state"})
        cut.Proxy = object()
        self.assertIn("python feature", history.explain_left(document, ["Cut"])["Cut"])


class PurgeRuleTests(unittest.TestCase):
    def setUp(self):
        history._STATES.clear()

    def test_redo_of_a_consistent_feature_recomputes_nothing_and_keeps_the_shape(self):
        document, _base, _tool, cut = _cut_document()
        shape = cut.Shape
        history.record_consistent_state(document)
        back = _redo_after_undo(document, "Cut")
        history._recompute_touched(document)
        self.assertEqual(document.recomputes, 0)
        self.assertEqual(back.purged, 1)
        self.assertIs(back.Shape, shape)
        self.assertEqual(back.State, ["Up-to-date"])

    def test_purge_matches_redo_plus_recompute(self):
        """Parity: the purged document and the recomputed twin end identical (state and geometry)."""
        results = []
        for use_purge in (True, False):
            history._STATES.clear()
            document, *_ = _cut_document()
            if use_purge:
                history.record_consistent_state(document)
            _redo_after_undo(document, "Cut")
            history._recompute_touched(document)
            results.append((document, [(o.Name, tuple(o.State), o.Shape.geometry) for o in document.Objects]))
        (purged, rows_purged), (recomputed, rows_recomputed) = results
        self.assertEqual(rows_purged, rows_recomputed)
        self.assertEqual((purged.recomputes, recomputed.recomputes), (0, 1))

    def test_negative_control_edit_recomputed_outside_a_transaction_still_recomputes(self):
        """The reason for TI-B-019: undoing the edit restores the parameter, not the downstream shape."""
        document, base, _tool, cut = _cut_document()
        history.record_consistent_state(document)  # the commit before the edit
        base.props["Length"] = "20 mm"  # the edit, in a transaction...
        base.State = ["Touched"]
        document.recompute()  # ...and its recompute, outside it (the shape properties are not undone)
        self.assertEqual(document.recomputes, 1)
        base.props["Length"] = "10 mm"  # undo restores the parameter only
        base.State = ["Touched"]
        cut.State = ["Touched"]
        before = cut.Shape.geometry
        history._recompute_touched(document)
        self.assertEqual(document.recomputes, 2)
        self.assertEqual(base.purged + cut.purged, 0)
        self.assertNotEqual(cut.Shape.geometry, before)  # rebuilt from the restored length
        self.assertIn("10 mm", repr(cut.Shape.geometry))

    def test_negative_control_real_undo_restores_the_input_but_not_the_untouched_dependent(self):
        """What the kernel really does (negative control, GUI run): the undo step restores Base's Length AND its shape,
        so Base alone looks consistent; the Cut was never touched and still holds the shape made from the edited Base.
        Purging Base would leave that stale Cut in place, so Base must recompute (and with it the Cut)."""
        document, base, _tool, cut = _cut_document()
        history.record_consistent_state(document)
        original_base, original_cut = base.Shape, cut.Shape
        base.props["Length"] = "20 mm"
        base.State = ["Touched"]
        document.recompute()  # outside the transaction
        history.record_consistent_state(document)  # a later commit saw the edited state
        base.props["Length"] = "10 mm"  # undo: the transaction restores the parameter and the shape of Base only
        base.Shape = original_base
        base.State = ["Touched"]
        self.assertIsNot(cut.Shape, original_cut)  # the Cut still holds the edited shape, and is not touched
        self.assertEqual(history.purge_consistent_touched(document), {"purged": [], "left": ["Base"]})
        history._recompute_touched(document)
        self.assertEqual(document.recomputes, 2)
        self.assertIn("10 mm", repr(cut.Shape.geometry))

    def test_a_dependent_known_to_match_its_inputs_does_not_block_the_purge(self):
        document, base, _tool, cut = _cut_document()
        history.record_consistent_state(document)
        base.State = ["Touched"]  # touched by the step, shape and parameters are the recorded ones
        self.assertEqual(history.purge_consistent_touched(document), {"purged": ["Base"], "left": []})

    def test_object_whose_input_changed_shape_is_not_purged(self):
        document, base, _tool, cut = _cut_document()
        history.record_consistent_state(document)
        base.Shape = FShape("another base")  # the input is not the shape the Cut was built from
        cut.State = ["Touched"]
        outcome = history.purge_consistent_touched(document)
        self.assertEqual(outcome, {"purged": [], "left": ["Cut"]})

    def test_touched_input_blocks_the_dependent_unless_it_is_purged_first(self):
        document, base, _tool, cut = _cut_document()
        history.record_consistent_state(document)
        base.State = ["Touched"]
        cut.State = ["Touched"]
        outcome = history.purge_consistent_touched(document)
        self.assertEqual(sorted(outcome["purged"]), ["Base", "Cut"])
        self.assertEqual(outcome["left"], [])

    def test_changed_parameters_are_not_purged_even_with_a_recorded_shape(self):
        document, _base, tool, _cut = _cut_document()
        history.record_consistent_state(document)
        tool.props["Radius"] = "3 mm"
        tool.State = ["Touched"]  # same TShape, different parameters: a stale shape
        self.assertEqual(history.purge_consistent_touched(document)["left"], ["Tool"])

    def test_nothing_recorded_means_everything_recomputes(self):
        document, *_ = _cut_document()
        for obj in document.Objects:
            obj.State = ["Touched"]
        self.assertEqual(history.purge_consistent_touched(document)["purged"], [])
        history._recompute_touched(document)
        self.assertEqual(document.recomputes, 1)

    def test_python_features_and_unreadable_properties_are_never_purged(self):
        document = FDoc()
        feature = document.add("Py", {"Size": 1}, proxy=object())
        odd = document.add("Odd", {"Blob": object()})  # repr carries an address
        document.settle()
        self.assertEqual(history.record_consistent_state(document), 0)
        feature.State = odd.State = ["Touched"]
        self.assertEqual(history.purge_consistent_touched(document)["left"], ["Py", "Odd"])

    def test_recording_is_cheap_when_nothing_changed_and_bounded_per_object(self):
        document, base, *_ = _cut_document()
        self.assertEqual(history.record_consistent_state(document), 3)
        self.assertEqual(history.record_consistent_state(document), 0)
        for step in range(10):
            base.props["Length"] = "%d mm" % step
            base.Shape = FShape(step)
            history.record_consistent_state(document)
        self.assertLessEqual(len(history._STATES["Doc"]["Base"]), history._STATES_PER_OBJECT)

    def test_objects_still_touched_at_the_commit_are_not_recorded(self):
        document, base, *_ = _cut_document()
        base.State = ["Touched"]
        history.record_consistent_state(document)
        self.assertNotIn("Base", history._STATES["Doc"])
        self.assertNotIn("Cut", history._STATES["Doc"])  # built from a touched input

    def test_headless_undo_redo_records_nothing(self):
        # BUG-2230: no GUI observer recorded this document, so undo/redo must not start pinning its shapes.
        document, *_ = _cut_document()
        _redo_after_undo(document, "Cut")
        history._recompute_touched(document)
        self.assertNotIn(document.Name, history._STATES)

    def test_as_many_states_are_kept_as_the_document_has_undo_steps(self):
        """BUG-5090: from the fifth undo in a row on, the state it went back to was no longer known."""
        document, base, *_ = _cut_document()
        document.MaxUndoStackSize = 20
        states = []
        for step in range(30):
            base.props["Length"], base.Shape = "%d mm" % step, FShape(step)
            history.record_consistent_state(document)
            states.append((base.props["Length"], base.Shape))
        self.assertEqual(len(history._STATES["Doc"]["Base"]), 21)
        for length, shape in reversed(states[9:-1]):  # 20 undos
            base.props["Length"], base.Shape, base.State = length, shape, ["Touched"]
            self.assertEqual(history.purge_consistent_touched(document)["left"], [])

    def test_a_shape_read_through_a_hidden_link_counts_as_an_input(self):
        """BUG-5090: the core leaves a hidden link out of OutList."""
        class Fuse:
            STATE_IN_PROPERTIES = True
            HIDDEN_INPUTS = ("Source",)

        document, base, tool, cut = _cut_document()
        fuse = document.add("Fuse", {"Source": cut}, inputs=[base, tool], proxy=Fuse())
        document.settle()
        history.record_consistent_state(document)
        fuse.State = ["Touched"]
        self.assertEqual(history.purge_consistent_touched(document)["purged"], ["Fuse"])
        fuse.State, cut.Shape = ["Touched"], FShape("moved")
        self.assertEqual(history.purge_consistent_touched(document)["left"], ["Fuse"])

    def test_the_shells_python_features_declare_their_state(self):
        from foamcad.cad.closed_shell import OperandFuse, ShellOpening
        self.assertTrue(OperandFuse.STATE_IN_PROPERTIES and ShellOpening.STATE_IN_PROPERTIES)
        self.assertEqual(OperandFuse.HIDDEN_INPUTS, ("Source",))

    def test_a_feature_in_error_is_not_the_same_state_as_without_the_error(self):
        """BUG-5090: a failed feature keeps its last shape, so its shape and properties alone do not tell."""
        document, base, _tool, cut = _cut_document()
        history.record_consistent_state(document)
        good = base.props["Length"], base.Shape
        base.props["Length"], base.Shape, cut.State = "0 mm", FShape("flat"), ["Invalid"]
        history.record_consistent_state(document)
        base.props["Length"], base.Shape = good
        base.State = ["Touched"]
        self.assertEqual(history.purge_consistent_touched(document)["left"], ["Base"])  # a recompute clears the error

    def test_forget_states_drops_a_documents_records(self):
        document, *_ = _cut_document()
        history.record_consistent_state(document)
        history.forget_states(document)
        self.assertNotIn("Doc", history._STATES)

    def test_recompute_after_the_rule_records_the_new_state_so_the_next_redo_purges(self):
        document, *_ = _cut_document()
        history._STATES[document.Name] = {}  # opted in (the GUI observer's commits record it), nothing recorded yet
        _redo_after_undo(document, "Cut")
        history._recompute_touched(document)
        self.assertEqual(document.recomputes, 1)
        again = _redo_after_undo(document, "Cut")
        history._recompute_touched(document)
        self.assertEqual(document.recomputes, 1)
        self.assertEqual(again.purged, 1)


class ObserverWiringTests(unittest.TestCase):
    def setUp(self):
        history._STATES.clear()
        from Gui.history_observer import HistoryObserver
        from foamcad.capability.modes import default_policy
        from foamcad.observer import DocumentSnapshot
        from foamcad.revision import OperationJournal, RevisionGraph

        self.facade = types.SimpleNamespace(_graph=RevisionGraph(root_actor="human"),
                                           journal=OperationJournal(), _policy=default_policy())
        self.queue = []
        self.observer = HistoryObserver(lambda _doc: self.facade, lambda _doc: DocumentSnapshot(),
                                        defer=lambda _ms, fn: self.queue.append(fn))
        self.document, *_ = _cut_document()
        self.document.Restoring = False
        self.observer.state(self.document)

    def test_commit_records_and_redo_purges_without_a_recompute(self):
        self.observer.slotCommitTransaction(self.document)
        self.assertIn("Cut", history._STATES["Doc"])
        _redo_after_undo(self.document, "Cut")
        self.observer.slotRedoDocument(self.document)
        self.assertEqual(len(self.queue), 1)
        self.queue.pop()()
        self.assertEqual(self.document.recomputes, 0)
        self.assertEqual(self.document.Objects[-1].State, ["Up-to-date"])

    def test_redo_of_something_not_recorded_still_recomputes_once(self):
        _redo_after_undo(self.document, "Cut")
        self.observer.slotRedoDocument(self.document)
        self.queue.pop()()
        self.assertEqual(self.document.recomputes, 1)

    def _opened(self):
        """The document as read from its file, up to date and with no step yet."""
        self.document.settle()
        self.observer.states["Doc"]["loading"] = True
        self.observer.finish_restores()

    def _undo_the_first_edit(self):
        base = self.document.Objects[0]
        before = base.props["Length"], base.Shape
        self.observer.slotOpenTransaction(self.document, "Edit")
        base.props["Length"], base.Shape = "11 mm", FShape("longer")
        self.observer.slotCommitTransaction(self.document)
        base.props["Length"], base.Shape = before
        base.State = ["Touched"]
        self.queue.clear()
        self.observer.slotUndoDocument(self.document)
        self.queue.pop(0)()
        self.assertEqual(self.document.recomputes, 0)

    def test_the_undo_of_an_opened_files_first_edit_recomputes_nothing(self):
        """BUG-5090: nothing had recorded the states the file was opened with."""
        self._opened()
        while self.queue:
            self.queue.pop(0)()
        self.assertEqual(sorted(history._STATES["Doc"]), ["Base", "Cut", "Tool"])
        self._undo_the_first_edit()

    def test_an_edit_before_the_idle_slices_records_the_states_first(self):
        self._opened()
        self.assertNotIn("Doc", history._STATES)
        self._undo_the_first_edit()

    def _left_to_rebuild(self, kind, faces):
        _redo_after_undo(self.document, "Cut")
        cut = self.document.Objects[-1]
        cut.InListRecursive = []
        cut.Shape.countSubElements = lambda _kind: faces
        cut.Shape.Faces = [types.SimpleNamespace(Surface=types.SimpleNamespace(TypeId=kind))]
        started = []
        from Gui import native_tasks
        app = types.SimpleNamespace(Console=mock.Mock())  # the observer logs what is left; plain Python has no FoamApp
        with patch_modules({"FoamApp": app}), \
                mock.patch.object(native_tasks, "recompute_scheduled", lambda doc, then=None: started.append(then)), \
                mock.patch.object(native_tasks, "enabled", return_value=True):
            self.observer.slotRedoDocument(self.document)
            self.queue.pop(0)()
        return started

    def test_a_long_rebuild_runs_on_a_worker(self):
        for kind, faces in (("Part::GeomBSplineSurface", 1), ("Part::GeomPlane", 151)):
            started = self._left_to_rebuild(kind, faces)
            self.assertEqual((len(started), self.document.recomputes), (1, 0))
        self.document.settle()  # the worker's result
        started[0](types.SimpleNamespace(succeeded=True))
        self.assertIn("Cut", history._STATES["Doc"])

    def test_a_short_rebuild_stays_in_the_window(self):
        self.assertEqual(self._left_to_rebuild("Part::GeomPlane", 150), [])
        self.assertEqual(self.document.recomputes, 1)

    def test_closing_the_document_forgets_its_records(self):
        self.observer.slotCommitTransaction(self.document)
        self.observer.slotDeletedDocument(self.document)
        self.assertNotIn("Doc", history._STATES)


class IncrementalReconcileTests(unittest.TestCase):
    """BUG-2225: after Undo/Redo the observer re-reads only the objects the change journal names."""

    def setUp(self):
        history._STATES.clear()
        from Gui import history_observer
        from foamcad.capability.modes import default_policy
        from foamcad.revision import OperationJournal, RevisionGraph

        self.full_walks = 0
        real = history_observer.snapshot
        history_observer._BREPS.clear()
        self.addCleanup(history_observer._BREPS.clear)

        def counting(document):
            self.full_walks += 1
            return real(document)

        self.facade = types.SimpleNamespace(_graph=RevisionGraph(root_actor="human"),
                                           journal=OperationJournal(), _policy=default_policy())
        self.observer = history_observer.HistoryObserver(lambda _doc: self.facade, counting)
        self.observer.incremental = self.observer.track_changes = True
        self.document, self.base, self.tool, self.cut = _cut_document()
        self.document.Restoring = False
        self.document.ChangeSeq = 5
        self.document.journal = {"changed": [], "deleted": []}
        self.document.changedSince = lambda seq: self.document.journal
        self.document.getObject = lambda name: next((o for o in self.document.Objects if o.Name == name), None)
        self.exports = []
        for obj in self.document.Objects:
            obj.TypeId = "Part::Feature"
            obj.Shape.exportBrepToString = (lambda o=obj: self.exports.append(o.Name) or o.Name)
        self.observer.state(self.document)
        self.assertEqual(self.full_walks, 1)
        self.exports.clear()

    def _undo_cut(self):
        self.document.Objects.remove(self.cut)
        self.document.ChangeSeq = 7
        self.document.journal = {"changed": [], "deleted": [[3, "Cut"]]}
        self.observer.slotChangedObject(types.SimpleNamespace(Document=self.document, Name="Cut"), "Shape")
        self.observer.slotUndoDocument(self.document)

    def test_undo_reads_only_the_deleted_object_and_records_the_step(self):
        self._undo_cut()
        self.assertEqual(self.full_walks, 1)
        self.assertEqual(self.exports, [])
        self.assertEqual(sorted(self.observer.state(self.document)["baseline"].objects), ["Base", "Tool"])
        self.assertEqual(len(list(self.facade.journal)), 1)
        self.assertEqual(self.observer.state(self.document)["seq"], 7)

    def test_redo_reads_the_recreated_object_without_exporting_its_shape(self):
        self._undo_cut()
        back = self.document.add("Cut", {"Refine": "false"})
        back.TypeId = "Part::Feature"
        back.Shape.exportBrepToString = lambda: self.exports.append("Cut") or "Cut"
        self.document.ChangeSeq = 9
        self.document.journal = {"changed": [[3, "Cut", ["Shape"]]], "deleted": []}
        self.observer.slotCreatedObject(back)
        self.observer.slotRedoDocument(self.document)
        self.assertEqual(self.full_walks, 1)
        self.assertEqual(self.exports, [])  # a shape met for the first time is a token, not an export
        self.assertEqual(sorted(self.observer.state(self.document)["baseline"].objects), ["Base", "Cut", "Tool"])
        self.assertEqual(len(list(self.facade.journal)), 2)

    def test_a_journal_that_cannot_serve_falls_back_to_the_full_walk(self):
        def refuse(_seq):
            raise RuntimeError("resync required")

        self.document.changedSince = refuse
        self._undo_cut()
        self.assertEqual(self.full_walks, 2)
        self.assertEqual(sorted(self.observer.state(self.document)["baseline"].objects), ["Base", "Tool"])

    def test_a_document_without_a_journal_falls_back_to_the_full_walk(self):
        del self.document.ChangeSeq
        self.observer.states.clear()
        self.observer.state(self.document)
        self.full_walks = 0
        self._undo_cut()
        self.assertEqual(self.full_walks, 1)


class RoutedAdoptionDigestTests(unittest.TestCase):
    """BUG-2349: the snapshot that ends a routed adoption's suspension exports no adopted shape."""

    def setUp(self):
        from Gui import history_observer

        self.ho = history_observer
        history_observer._BREPS.clear()
        self.addCleanup(history_observer._BREPS.clear)
        self.document, self.base, _tool, _cut = _cut_document()
        for obj in self.document.Objects:
            obj.TypeId = "Part::Feature"
        self.exports = []
        self.baseline = history_observer.snapshot(self.document)   # the document's first: tokens, no export

    def _adopt_new_shape(self):
        self.base.Shape = FShape(("moved", "Base"))
        self.base.Shape.exportBrepToString = lambda: self.exports.append("Base") or "Base-moved"

    def _result(self):
        ref = types.SimpleNamespace(kind="object", identifier="Base")
        return types.SimpleNamespace(created=(), modified=(ref,))

    def test_a_primed_adoption_is_read_without_an_export(self):
        self._adopt_new_shape()
        self.ho.prime_adopted(types.SimpleNamespace(_document=self.document),
                              types.SimpleNamespace(rev_id="rev-1"), self._result())
        after = self.ho.snapshot_incremental(self.document, self.baseline, {"Base"})
        self.assertEqual(self.exports, [])
        self.assertEqual(after.objects["Base"].shape_hash, "routed:rev-1:Base")
        self.assertNotEqual(after.objects["Base"].shape_hash, self.baseline.objects["Base"].shape_hash)

    def test_without_the_hook_the_adopted_shape_is_exported(self):
        self._adopt_new_shape()
        self.ho.snapshot_incremental(self.document, self.baseline, {"Base"})
        self.assertIn("Base", self.exports)

    def test_only_object_refs_with_a_shape_are_primed(self):
        result = types.SimpleNamespace(created=(types.SimpleNamespace(kind="region", identifier="Base"),
                                                types.SimpleNamespace(kind="object", identifier="Gone")),
                                       modified=())
        self.ho.prime_adopted(types.SimpleNamespace(_document=self.document),
                              types.SimpleNamespace(rev_id="rev-2"), result)
        held = self.ho._BREPS.get(self.document.Name, {})
        self.assertFalse(any(isinstance(v[1], str) and v[1].startswith("routed:") for v in held.values()))


class ReusedNameDigestTests(unittest.TestCase):
    """BUG-2597: a Paste right after Cut makes a new object that takes the deleted one's name between two
    snapshots. Its shape is a new object's (a token, no export), not an edit of the deleted body (which exported
    both shapes: about 1 s on the GUI thread for the pavilion)."""

    def setUp(self):
        from Gui import history_observer

        self.ho = history_observer
        history_observer._BREPS.clear()
        self.addCleanup(history_observer._BREPS.clear)
        self.document = FDoc()
        self.body = self.document.add("Body", {"Length": "10 mm"})
        self.body.ID = 1
        self.body.TypeId = "Part::Feature"
        self.exports = []
        self.body.Shape.exportBrepToString = lambda: self.exports.append("old") or "old"
        self.baseline = history_observer.snapshot(self.document)   # the first snapshot: a token, no export
        self.assertEqual(self.exports, [])

    def _cut_then_paste(self, ident):
        self.document.Objects.remove(self.body)
        copy = self.document.add("Body", {"Length": "10 mm"})
        copy.ID = ident
        copy.TypeId = "Part::Feature"
        copy.Shape.exportBrepToString = lambda: self.exports.append("new") or "new"
        return copy

    def test_a_pasted_copy_that_takes_the_cut_name_is_not_exported(self):
        self._cut_then_paste(2)
        after = self.ho.snapshot_incremental(self.document, self.baseline, {"Body"})
        self.assertEqual(self.exports, [])
        self.assertTrue(after.objects["Body"].shape_hash.startswith(self.ho._COLD_PREFIX))
        self.assertNotEqual(after.objects["Body"].shape_hash, self.baseline.objects["Body"].shape_hash)

    def test_the_same_object_with_a_new_shape_is_still_compared(self):
        self.body.Shape = FShape(("moved", "Body"))
        self.body.Shape.exportBrepToString = lambda: self.exports.append("new") or "new"
        self.ho.snapshot_incremental(self.document, self.baseline, {"Body"})
        self.assertEqual(sorted(self.exports), ["new", "old"])   # unchanged: a baseline token is compared by export

    def test_a_primed_token_belongs_to_the_object_it_was_primed_for(self):
        copy = self._cut_then_paste(3)
        self.ho.prime_shape_digest(self.document, "Body", copy.Shape, "routed:rev-9:Body")
        after = self.ho.snapshot_incremental(self.document, self.baseline, {"Body"})
        self.assertEqual(self.exports, [])
        self.assertEqual(after.objects["Body"].shape_hash, "routed:rev-9:Body")


class BaselineOnlySnapshotTests(unittest.TestCase):
    """BUG-3282 (BUG-2597 residue): after Cut then Paste, the recompute job's result replaces the pasted copy's
    shape, and the snapshot that ends the job's suspension compared it with the copy's token by exporting both
    shapes (0.9 s on the GUI thread for the pavilion). That snapshot only becomes the new baseline; nothing is
    diffed against it, so the comparison is left to the next snapshot that is diffed, if the shape changes again."""

    def setUp(self):
        from Gui import history_observer
        from foamcad.observer import diff

        self.ho = history_observer
        self.diff = diff
        history_observer._BREPS.clear()
        self.addCleanup(history_observer._BREPS.clear)
        self.document = FDoc()
        self.body = self.document.add("Body", {"Length": "10 mm"})
        self.body.TypeId = "Part::Feature"
        self.exports = []
        self._shape("old")
        self.baseline = history_observer.snapshot(self.document)   # a token, no export
        self.assertTrue(self.baseline.objects["Body"].shape_hash.startswith(history_observer._COLD_PREFIX))

    def _shape(self, text):
        shape = FShape(("solid", "Body", text))
        shape.exportBrepToString = lambda: self.exports.append(text) or text
        self.body.Shape = shape
        return shape

    def test_a_baseline_only_snapshot_does_not_export_a_replaced_token_shape(self):
        self._shape("old")   # the recompute job: a new TShape, the same geometry
        base = self.ho.snapshot(self.document, compare=False)
        self.assertEqual(self.exports, [])
        self.assertTrue(base.objects["Body"].shape_hash.startswith(self.ho._COLD_PREFIX))
        after = self.ho.snapshot(self.document)   # the next native-edit check: the same shape, no edit
        self.assertEqual(self.exports, [])
        self.assertFalse(self.diff(base, after))

    def test_the_incremental_path_takes_the_same_shortcut(self):
        self._shape("old")
        base = self.ho.snapshot_incremental(self.document, self.baseline, {"Body"}, compare=False)
        self.assertEqual(self.exports, [])
        self.assertFalse(self.diff(base, self.ho.snapshot_incremental(self.document, base, {"Body"})))

    def test_an_edit_after_it_is_still_seen(self):
        self._shape("old")
        base = self.ho.snapshot(self.document, compare=False)
        self._shape("longer")   # a native edit
        after = self.ho.snapshot(self.document)
        self.assertEqual(sorted(self.exports), ["longer", "old"])   # compared now that it is needed
        self.assertTrue(self.diff(base, after))

    def test_a_rebuild_with_the_same_geometry_after_it_is_still_no_change(self):
        self._shape("old")
        base = self.ho.snapshot(self.document, compare=False)
        self._shape("old")
        self.assertFalse(self.diff(base, self.ho.snapshot(self.document)))

    def test_a_snapshot_that_is_diffed_still_compares(self):
        self._shape("old")
        after = self.ho.snapshot(self.document)
        self.assertEqual(sorted(self.exports), ["old", "old"])
        self.assertFalse(self.diff(self.baseline, after))

    def test_a_new_object_in_a_baseline_only_walk_still_gets_a_real_digest(self):
        """The BUG-1655 rule (test_w3_bb_startup) holds for this snapshot too."""
        copy = self.document.add("Copy", {"Length": "10 mm"})
        copy.TypeId = "Part::Feature"
        copy.Shape.exportBrepToString = lambda: self.exports.append("copy") or "copy"
        base = self.ho.snapshot(self.document, compare=False)
        self.assertEqual(self.exports, ["copy"])
        self.assertFalse(base.objects["Copy"].shape_hash.startswith(self.ho._COLD_PREFIX))

    def test_the_end_of_a_suspension_takes_its_baseline_without_comparing(self):
        observer = self.ho.HistoryObserver(lambda _d: self.fail("no native edit to record"))
        observer.state(self.document)
        with observer.suspend(self.document):
            self._shape("old")   # a governed command (the recompute job) installs its result
        self.assertEqual(self.exports, [])
        self.assertEqual(observer.reconcile(self.document), [])   # and the next check reads no edit
        self.assertEqual(self.exports, [])


class MeshSwapOverlayTests(unittest.TestCase):
    """B2: the overlays follow the view provider's asynchronous mesh swap (MeshGeneration / MeshStale)."""

    def setUp(self):
        from Gui import face_hide

        self.fh = face_hide
        self.fh._MESH_LISTENERS.clear()

    def tearDown(self):
        self.fh._MESH_LISTENERS.clear()

    def test_stale_means_the_property_says_so_and_an_old_build_never_is(self):
        self.assertTrue(self.fh.mesh_stale(types.SimpleNamespace(MeshStale=True)))
        self.assertFalse(self.fh.mesh_stale(types.SimpleNamespace(MeshStale=False)))
        self.assertFalse(self.fh.mesh_stale(types.SimpleNamespace()))  # no C++ side yet

    def test_face_hide_writes_nothing_while_the_mesh_is_stale(self):
        view = self.fh.FaceHideView(defer=lambda fn: None)
        obj = types.SimpleNamespace(ViewObject=types.SimpleNamespace(RootNode=object(), MeshStale=True))
        self.assertTrue(view.apply(obj))  # done for now: MeshGeneration brings it back after the swap

    def test_mesh_generation_is_a_face_hide_trigger_and_reaches_every_listener(self):
        self.assertIn("MeshGeneration", self.fh._VIEW_PROPERTIES)
        calls, scheduled = [], []
        self.fh.watch_mesh("a", lambda doc, name: calls.append(("a", doc, name)))
        self.fh.watch_mesh("boom", lambda doc, name: 1 / 0)  # a failing overlay must not stop the next
        self.fh.watch_mesh("b", lambda doc, name: calls.append(("b", doc, name)))
        view = types.SimpleNamespace(defer=lambda fn: scheduled.append(fn), schedule=lambda obj: calls.append("sched"),
                                     apply=lambda obj: calls.append("apply"))
        observer = types.SimpleNamespace(view=view, _has_state=lambda obj: True)
        gui = self.fh._GuiObserver(observer)
        obj = types.SimpleNamespace(Document=types.SimpleNamespace(Name="D"), Name="Cut")
        vobj = types.SimpleNamespace(Object=obj)
        gui.slotChangedObject(vobj, "MeshGeneration")
        gui.slotChangedObject(vobj, "MeshStale")  # not a trigger
        self.assertEqual(len(scheduled), 1)
        scheduled[0]()
        # BUG-1301: the hidden faces are re-applied to the fresh nodes before the overlays are told
        self.assertEqual(calls, ["apply", "sched", ("a", "D", "Cut"), ("b", "D", "Cut")])

    def test_unwatch_stops_the_callback(self):
        calls = []
        self.fh.watch_mesh("a", lambda doc, name: calls.append(name))
        self.fh.unwatch_mesh("a")
        self.fh._mesh_rebuilt("D", "Cut")
        self.assertEqual(calls, [])

    def test_face_focus_ghosts_the_new_mesh_after_a_swap(self):
        from Gui import face_focus as ff

        class Backend:
            def __init__(self):
                self.look, self.watched, self.fresh = ["red", "blue"], [], None

            supports = staticmethod(lambda mode: (True, ""))
            visible_parts = staticmethod(lambda doc: ["Box"])
            signature = staticmethod(lambda doc, name: (2, 0))
            snapshot = lambda self, doc, name: list(self.look)
            apply = lambda self, doc, name, mode, focus, snap: setattr(
                self, "look", [snap[i] if i + 1 in focus else "ghost" for i in range(2)])
            restore = lambda self, doc, name, snap, topology_changed=False: setattr(self, "look", list(snap))
            watch = lambda self, callback: self.watched.append(callback)
            unwatch = lambda self: self.watched.clear()
            rebuilt_snapshot = lambda self, doc, name: self.fresh

        backend = Backend()
        state = ff.FocusState(backend)
        self.assertTrue(state.start("D", [("Box", 1)])[0])
        self.assertEqual(backend.watched, [state.mesh_rebuilt])
        self.assertEqual(backend.look, ["red", "ghost"])
        self.assertFalse(state.mesh_rebuilt("D", "Box"))  # still our own edit (rebuilt_snapshot says None)
        backend.look, backend.fresh = ["new1", "new2"], ["new1", "new2"]  # the swap reset the nodes
        self.assertTrue(state.mesh_rebuilt("D", "Box"))
        self.assertEqual(backend.look, ["new1", "ghost"])
        state.exit_focus()
        self.assertEqual(backend.look, ["new1", "new2"])  # leaving restores the NEW mesh, not the old one
        self.assertEqual(backend.watched, [])

    def test_analysis_overlay_ignores_objects_it_did_not_paint_and_stale_meshes(self):
        from Gui import analysis_overlay as ao

        overlay = ao.Overlay()
        obj = types.SimpleNamespace(Name="Cut", ViewObject=types.SimpleNamespace(MeshStale=False))
        self.assertFalse(overlay.mesh_rebuilt(obj))
        overlay.painted["Cut"] = {1: (1, 0, 0)}
        obj.ViewObject.MeshStale = True
        self.assertFalse(overlay.mesh_rebuilt(obj))
        self.assertIn("Cut", overlay.painted)  # kept for the swap that follows


if __name__ == "__main__":
    unittest.main()


class TopologyShortcutTests(unittest.TestCase):
    """W7-X35 (BUG-3044, display_undo_gui_check): undo and redo of the pavilion Cut replace Base's shape, and the
    reconcile exported it to tell an edit from a rebuild (0.34 s on undo, 0.55 s on redo, G2 allows 50 ms per
    turn). A replaced shape whose face, edge or vertex count differs is an edit whatever its BREP says: it gets a
    new token, no export. The same topology is still exported and compared, so a rebuild reads as no change."""

    def setUp(self):
        from Gui import history_observer
        from foamcad.observer import diff

        self.ho = history_observer
        self.diff = diff
        history_observer._BREPS.clear()
        self.addCleanup(history_observer._BREPS.clear)
        self.document = FDoc()
        self.body = self.document.add("Body", {"Length": "10 mm"})
        self.body.TypeId = "Part::Feature"
        self.exports = []
        self._shape("box", faces=6)
        self.first = self.ho.snapshot(self.document)

    def _shape(self, text, faces):
        shape = FShape(("solid", "Body", text))
        shape.exportBrepToString = lambda: self.exports.append(text) or text
        shape.ShapeType = "Solid"
        shape.countElement = lambda kind: {"Face": faces, "Edge": 2 * faces, "Vertex": faces}[kind]
        self.body.Shape = shape
        return shape

    def test_a_replaced_shape_with_other_topology_is_an_edit_without_an_export(self):
        self.exports.clear()
        self._shape("box with a hole", faces=7)
        after = self.ho.snapshot(self.document)
        self.assertEqual(self.exports, [])
        self.assertTrue(self.diff(self.first, after))

    def test_the_same_topology_is_still_compared(self):
        self.exports.clear()
        self._shape("box", faces=6)  # a rebuild: a new TShape, the same geometry
        after = self.ho.snapshot(self.document)
        self.assertIn("box", self.exports)
        self.assertFalse(self.diff(self.first, after))
        self._shape("longer box", faces=6)  # an edit that keeps the topology
        self.assertTrue(self.diff(after, self.ho.snapshot(self.document)))

    def test_the_token_shape_is_reused_until_it_is_replaced(self):
        self._shape("box with a hole", faces=7)
        after = self.ho.snapshot(self.document)
        self.exports.clear()
        self.assertFalse(self.diff(after, self.ho.snapshot(self.document)))
        self.assertEqual(self.exports, [])
