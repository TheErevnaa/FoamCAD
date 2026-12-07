# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 6 lane C2: the CELLS residue rows, pure logic (Test/p24_w6c2_gui_check.py runs them live).

BUG-3259 a deferred fit and an agent's document close: the close runs inside the lifecycle guard, waits for a
native call in flight, a frame of a closing or replaced document drops out, and a fit never animates (an animated
fit spins a nested event loop that served the close and then read the freed viewer);
BUG-3256 an empty new sketch closed at once is taken back by undoing its create;
BUG-3260 a right-click on a selected edge's line keeps the edge, and the pre-selected element in reach is the hit;
BUG-3261 a key while a combo box's list is open goes to the list (Qt's rule: the popup's focus widget);
BUG-3262 one Esc closes Find command.
"""
import os
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs

from Gui import native_calls as N  # noqa: E402
from Gui import viewport_menu as vm  # noqa: E402
from foamcad.facade import history  # noqa: E402
from _module_stubs import ModuleStubs, patch_modules  # noqa: E402

_STUBS = ModuleStubs({_name: types.ModuleType(_name) for _name in ("FoamApp", "FoamGui")})
with _STUBS:
    from Gui import draw_session as ds  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

try:
    import PySide6  # noqa: F401
    from PySide6 import QtCore, QtWidgets
except ImportError:  # pragma: no cover - no Qt in this interpreter
    QtWidgets = None


class View:
    def __init__(self, animated=True, host=None):
        self.fits, self.animated, self.during, self.host = 0, animated, [], host

    def fitAll(self):
        self.fits += 1
        self.during.append(self.animated)
        if self.host is not None and self.host.on_fit:
            self.host.on_fit()  # what a nested event loop would serve

    def isAnimationEnabled(self):
        return self.animated

    def setAnimationEnabled(self, on):
        self.animated = on


class Host:
    def __init__(self):
        self.docs, self.queue, self.drawn, self.closed, self.on_fit = {}, [], [], [], None

    def add(self, name, animated=True):
        self.docs[name] = (object(), View(animated, self))
        return self.docs[name][1]

    def has_document(self, name):
        return name in self.docs

    def active_view(self, name):
        return self.docs[name][1] if name in self.docs else None

    def document(self, name):
        return self.docs[name][0]

    def later(self, fn):
        self.queue.append(fn)

    def when_drawn(self, fn):
        self.drawn.append(fn)

    def visible_bounds(self, document):
        return (0, 0, 0, 1, 1, 1)

    def framing(self, view, bounds):
        return {"unframed": True, "shown": 0.0, "aimed": False}

    def close(self, name):
        self.closed.append(name)
        self.docs.pop(name, None)

    def drain(self):
        while self.queue:
            self.queue.pop(0)()

    def draw(self):
        while self.drawn:
            self.drawn.pop(0)()


class CloseAndFrameBug3259(unittest.TestCase):
    def setUp(self):
        self.host, self.guard = Host(), N.LifecycleGuard()
        N._CLOSING.clear()
        self.addCleanup(N._CLOSING.clear)

    def test_fit_never_animates_and_the_setting_comes_back(self):
        view = self.host.add("D", animated=True)
        self.assertTrue(N.fit_all("D", self.host, self.guard))
        self.assertEqual(view.during, [False])  # no animation, so no nested event loop during the fit
        self.assertTrue(view.animated)

    def test_close_served_during_a_fit_waits_for_it(self):
        """The crash: the close ran in the fit's nested loop and freed the view the fit still used."""
        view = self.host.add("D")
        self.host.on_fit = lambda: N.close_document("D", self.guard, self.host)
        self.assertTrue(N.fit_all("D", self.host, self.guard))
        self.assertEqual(self.host.closed, [])  # not under the fit
        self.assertIn("D", N._CLOSING)
        self.host.on_fit = None
        self.host.drain()
        self.assertEqual(self.host.closed, ["D"])
        self.assertNotIn("D", N._CLOSING)
        self.assertEqual(view.fits, 1)
        self.assertEqual(self.guard.deferred, 1)

    def test_close_runs_inside_the_guard_and_a_fit_then_drops_out(self):
        self.host.add("D")
        seen = {}

        def close(name):
            seen["busy"] = self.guard.busy
            seen["fit"] = N.fit_all(name, self.host, self.guard)  # a fit asked for during the close is deferred
            Host.close(self.host, name)
        self.host.close = close
        self.assertTrue(N.close_document("D", self.guard, self.host))
        self.assertEqual(seen, {"busy": True, "fit": False})
        self.host.drain()  # the deferred fit sees the document gone
        self.assertEqual(self.guard.ring[-1]["phase"], "skipped-closed")

    def test_frame_of_a_closing_document_drops_out(self):
        view = self.host.add("D")
        N.frame("D", always=True, host=self.host, guard=self.guard)
        N._CLOSING.add("D")
        self.host.draw()
        self.assertEqual(view.fits, 0)

    def test_frame_of_a_document_replaced_by_one_of_the_same_name_drops_out(self):
        self.host.add("D")
        N.frame("D", always=True, host=self.host, guard=self.guard)
        self.host.close("D")
        view = self.host.add("D")  # a new document took the name
        self.host.draw()
        self.assertEqual(view.fits, 0)
        self.assertEqual(self.guard.ring[-1]["phase"], "skipped-other-document")

    def test_frame_of_the_same_document_still_fits(self):
        view = self.host.add("D")
        N.frame("D", always=True, host=self.host, guard=self.guard)
        self.host.draw()
        self.assertEqual(view.fits, 1)

    def test_frame_of_no_document_queues_nothing(self):
        N.frame("Gone", always=True, host=self.host, guard=self.guard)
        self.assertEqual(self.host.drawn, [])

    def test_agent_close_goes_through_the_guard(self):
        source = (Path(__file__).resolve().parents[1] / "Gui" / "agent_session.py").read_text(encoding="utf-8")
        body = source[source.index("    def close_document(self, name: str)"):source.index("    def open_document")]
        self.assertIn("close_document(name)", body)
        self.assertNotIn("FoamApp.closeDocument", body)
        quit_body = source[source.index("    def quit(self)"):source.index("class _AgentAccessObserver")]
        self.assertNotIn("FoamApp.closeDocument", quit_body)


UNDO_TARGET = "foamcad.facade.history.undo_target"


class EmptySketchBug3256(unittest.TestCase):
    ds = ds

    def test_route(self):
        self.assertEqual(self.ds.discard_route(True, "rev-1", "rev-1"), "undo")  # nothing since: take it back
        self.assertEqual(self.ds.discard_route(True, "rev-1", "rev-2"), "discard")  # a commit came after it
        self.assertEqual(self.ds.discard_route(True, None, "rev-1"), "discard")  # created by another op
        self.assertIsNone(self.ds.discard_route(False, "rev-1", "rev-1"))  # something drawn: kept

    def test_discard_undoes_the_create_when_it_is_the_head(self):
        calls = []
        doc = types.SimpleNamespace(objects={"Sketch": object()})
        doc.getObject = lambda name: doc.objects.get(name)

        def invoke(op, **params):
            calls.append((op, params))
            if op == "DOC.HISTORY.UNDO":
                doc.objects.pop("Sketch")
            return types.SimpleNamespace(succeeded=True)
        commands = types.SimpleNamespace(invoke=invoke, session=lambda d: types.SimpleNamespace(head="rev-1"))
        with patch_modules({"Gui.commands": commands}), mock.patch(UNDO_TARGET, lambda facade: facade.head):
            self.ds._discard(doc, "Sketch", "rev-1")
        self.assertEqual(calls, [("DOC.HISTORY.UNDO", {})])

    def test_discard_falls_back_when_undo_is_refused_or_not_the_head(self):
        for head, undo_ok in (("rev-1", False), ("rev-2", True)):
            calls = []
            doc = types.SimpleNamespace(getObject=lambda name: object())

            def invoke(op, **params):
                calls.append(op)
                return types.SimpleNamespace(succeeded=undo_ok if op == "DOC.HISTORY.UNDO" else True)
            commands = types.SimpleNamespace(invoke=invoke, session=lambda d, h=head: types.SimpleNamespace(head=h))
            with patch_modules({"Gui.commands": commands}), mock.patch(UNDO_TARGET, lambda facade: facade.head):
                self.ds._discard(doc, "Sketch", "rev-1")
            self.assertEqual(calls[-1], "CAD.SKETCH.DISCARD_EMPTY", (head, calls))


class UndoUnderTheDrawingsCheckpointsBug3256(unittest.TestCase):
    """DOC.HISTORY.UNDO sees through checkpoints that only changed what the step under them created."""

    def setUp(self):
        from test_history_ops import EDIT, FakeDocument, _Fixture  # noqa: PLC0415
        self.fixture = _Fixture("run")
        self.fixture.setUp()
        self.f, self.edit_op = self.fixture, EDIT
        from foamcad.facade.envelope import EntityRef  # noqa: PLC0415

        def create(ctx):  # as the CAD handlers do: the new object is named in the result and the journal
            self.f.count += 1
            name = f"Box{self.f.count}"
            self.f.document.addObject(name)
            ctx.created.append(EntityRef("object", name))
        self.f.facade.register(EDIT, create)

    def checkpoint(self, modified=(), created=(), journaled=True):
        from foamcad.capability.modes import MutationClass  # noqa: PLC0415
        from foamcad.revision.journal import JournalEntry  # noqa: PLC0415
        from foamcad.semantic.ids import IdKind, SemanticId  # noqa: PLC0415
        graph = self.f.graph
        revision = graph.branch(actor="human")
        if journaled:
            entry = self.f.journal.append(JournalEntry(
                entry_id=SemanticId.new(IdKind.OPERATION), revision=revision.rev_id,
                mutation_class=MutationClass.OBSERVED_NATIVE, command_id="OBSERVER.DETECTED_CHANGE",
                actor="native/checkpoint-only: test", source="native/checkpoint-only: test", params={},
                status="OBSERVED", created=list(created), modified=list(modified)))
            revision.record_operation(entry.entry_id)
        graph.commit(revision.rev_id, advance_head=True)
        return revision.rev_id

    def made(self, rev):
        return [n.split(":", 1)[1] for e in self.f.journal if e.revision == rev for n in e.created]

    def test_a_checkpoint_on_what_the_step_made_does_not_block_its_undo(self):
        rev = self.f._edit()
        name = self.made(rev)[0]
        self.checkpoint(modified=[name])
        self.checkpoint(modified=[name])
        self.assertEqual(history.undo_target(self.f.facade), rev)
        result = self.f._run(history.UNDO)
        self.assertEqual(result.status.name, "COMMITTED", result.message)
        self.assertNotIn(name, self.f.document.objects)
        self.assertEqual(self.f.graph.head, self.f.graph.get(rev).parent)
        self.assertEqual(self.f._run(history.REDO).status.name, "COMMITTED")
        self.assertEqual(self.f.graph.head, rev)

    def test_a_checkpoint_on_anything_else_still_blocks(self):
        rev = self.f._edit()
        for kwargs in ({"modified": ["Other"]}, {"modified": [self.made(rev)[0]], "created": ["New"]},
                       {"journaled": False}):
            head = self.checkpoint(**kwargs)
            self.assertEqual(history.undo_target(self.f.facade), head, kwargs)
            result = self.f._run(history.UNDO)
            self.assertEqual(result.status.name, "FAILED", kwargs)

    def test_a_facade_step_on_top_is_the_target(self):
        self.f._edit()
        top = self.f._edit()
        self.assertEqual(history.undo_target(self.f.facade), top)


def P(sub, obj="Box"):
    return vm.Pick("D", obj, sub, "Part::Feature", obj)


class EdgeMenuBug3260(unittest.TestCase):
    def test_selected_edge_in_reach_keeps_the_selection(self):
        edge, face = P("Edge5"), P("Face6")
        selection, scope, _ = vm.context_target((edge,), face, candidates=[face, edge])
        self.assertEqual(selection, (edge,))
        self.assertEqual(scope, "Edge")

    def test_edge_behind_another_face_is_not_in_reach(self):
        edge, face, back = P("Edge5"), P("Face6"), P("Face5")
        selection, scope, _ = vm.context_target((edge,), face, candidates=[face, back, edge])
        self.assertEqual(selection, (face,))
        self.assertEqual(scope, "Face")

    def test_a_selected_face_behind_is_not_kept(self):
        """Only an edge or vertex of the selection counts: a back face on the ray is not under the cursor."""
        top, bottom = P("Face6"), P("Face5")
        selection, _, _ = vm.context_target((bottom,), top, candidates=[top, bottom])
        self.assertEqual(selection, (top,))

    def test_preselected_edge_in_reach_is_the_hit(self):
        edge, face = P("Edge5"), P("Face6")
        selection, scope, _ = vm.context_target((), face, candidates=[face, edge], preselected=edge)
        self.assertEqual((selection, scope), ((edge,), "Edge"))

    def test_preselected_out_of_reach_is_ignored(self):
        face, other = P("Face6"), P("Edge1", "Other")
        selection, _, _ = vm.context_target((), face, candidates=[face], preselected=other)
        self.assertEqual(selection, (face,))

    def test_hit_inside_the_selection_still_keeps_it(self):
        body = P("")
        selection, _, _ = vm.context_target((body,), P("Face6"), candidates=[P("Face6")])
        self.assertEqual(selection, (body,))

    def test_without_candidates_the_old_rule_holds(self):
        edge, face = P("Edge5"), P("Face6")
        self.assertEqual(vm.context_target((edge,), face)[0], (face,))

    def test_in_reach(self):
        a, e, b = P("Face6"), P("Edge5"), P("Face1")
        self.assertEqual(vm.in_reach(a, [a, e, b, P("Edge2")]), [a, e])
        self.assertEqual(vm.in_reach(a, [e, a]), [e, a])
        self.assertEqual(vm.in_reach(a, [None, b]), [])


@unittest.skipIf(QtWidgets is None, "PySide6 is not available")
class ComboCellBug3261(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls.app = QtWidgets.QApplication([])
        from Gui import input_tools
        cls.tools = input_tools

    def test_a_key_goes_to_the_focus_widget_of_the_open_popup(self):
        frame = QtWidgets.QFrame(None, QtCore.Qt.WindowType.Popup)
        listing = QtWidgets.QListView(frame)
        self.addCleanup(frame.deleteLater)
        frame.show()
        listing.setFocus()
        self.app.processEvents()
        with mock.patch.object(self.tools, "_app", return_value=types.SimpleNamespace(
                activePopupWidget=lambda: frame)), mock.patch.object(frame, "focusWidget", return_value=listing):
            self.assertIs(self.tools._focus_target(), listing)

    def test_a_popup_without_a_focus_child_takes_the_key(self):
        menu = QtWidgets.QMenu()
        self.addCleanup(menu.deleteLater)
        with mock.patch.object(self.tools, "_app", return_value=types.SimpleNamespace(
                activePopupWidget=lambda: menu)), mock.patch.object(menu, "focusWidget", return_value=None):
            self.assertIs(self.tools._focus_target(), menu)

    def test_a_focus_widget_outside_the_popup_is_not_used(self):
        """A completer list's focus is its field, outside the popup: the list takes the key and forwards it."""
        popup = QtWidgets.QListView(None)
        popup.setWindowFlags(QtCore.Qt.WindowType.Popup)
        field = QtWidgets.QLineEdit()
        self.addCleanup(popup.deleteLater)
        self.addCleanup(field.deleteLater)
        with mock.patch.object(self.tools, "_app", return_value=types.SimpleNamespace(
                activePopupWidget=lambda: popup)), mock.patch.object(popup, "focusWidget", return_value=field):
            self.assertIs(self.tools._focus_target(), popup)


class FindEscBug3262(unittest.TestCase):
    """Live find-d2 run 2: another application took the activation after Find command opened; with no window
    active the keys fell back to the main window, the tools activated it and Esc went to the 3D view."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance()
        if cls.app is None:
            with mock.patch.dict(os.environ, {"QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}):
                cls.app = QtWidgets.QApplication([])
        from Gui import input_tools
        cls.tools = input_tools

    def setUp(self):
        self.main = QtWidgets.QWidget()
        self.addCleanup(self.main.deleteLater)
        self.dialog = QtWidgets.QDialog()
        self.field = QtWidgets.QLineEdit(self.dialog)
        self.addCleanup(self.dialog.deleteLater)
        self.dialog.show()
        self.tools._focus_changed(None, self.field)
        self.addCleanup(self.tools._ACTIVATION.pop, "window", None)

    def target(self):
        app = mock.Mock(activePopupWidget=lambda: None, activeWindow=lambda: None)
        with mock.patch.object(self.tools, "_app", return_value=app), \
                mock.patch.object(self.tools, "_window", return_value=self.main), \
                mock.patch.object(self.tools, "_modal", return_value=None), \
                mock.patch.object(self.tools, "_open_card", return_value=None, create=True), \
                mock.patch.object(self.dialog, "focusWidget", return_value=self.field):
            return self.tools._focus_target()

    def test_with_no_window_active_the_key_goes_to_the_last_active_dialog(self):
        self.assertIs(self.target(), self.field)

    def test_a_closed_dialog_gives_the_key_back_to_the_main_window(self):
        self.dialog.hide()
        self.assertIs(self.target(), self.main)

    def test_the_tools_watch_the_focus_to_know_the_last_window(self):
        self.tools._ACTIVATION.pop("window", None)
        self.tools._watch_activation()
        self.field.setFocus()
        self.app.processEvents()
        self.assertIs(self.tools._last_window(), self.dialog)


if __name__ == "__main__":
    unittest.main()
