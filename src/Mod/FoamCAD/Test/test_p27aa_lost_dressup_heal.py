# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AA, BUG-3817 (R506) and BUG-3613 (R759): a native recompute hands lost fillets to DOC.RECOMPUTE.

DOC.RECOMPUTE re-attaches a fillet or chamfer whose edges a sketch edit renamed (BUG-3612), but two native recomputes
never reach it: the Sketcher's Close (TaskDlgEditSketch::reject recomputes after resetEdit) and the history
observer's recompute after Undo/Redo. On M6 the Fillet stayed "Invalid edge link" after Close, and after undoing
the dimension edit the Chamfer did (its re-attached edge names belong to the edited shape; the re-attach is outside
the undo stack). Now both hand the document to DOC.RECOMPUTE when a switched-on dress-up is in error, and only then.
Plain CPython; fails on 1cdc81ad5e (no ``lost_dressups`` / ``heal_lost_dressups`` / ``_heal_after_history``).
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from _module_stubs import patch_modules  # noqa: E402
from foamcad.cad import feature_repair as fr  # noqa: E402
from Gui import native_tasks as nt  # noqa: E402
from Gui.history_observer import HistoryObserver  # noqa: E402


def _obj(name, state=(), suppressed=False):
    return types.SimpleNamespace(Name=name, State=list(state), Suppressed=suppressed)


def _doc(*objects, frozen=False):
    return types.SimpleNamespace(Name="M6", Label="M6", Objects=list(objects), RecomputesFrozen=frozen,
                                 Transacting=False)


class LostDressups(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(fr, "is_dressup", side_effect=lambda o: o.Name in ("Fillet", "Chamfer"))
        patch.start()
        self.addCleanup(patch.stop)

    def test_only_switched_on_dressups_in_error(self):
        doc = _doc(_obj("Draft", ["Invalid"]), _obj("Fillet", ["Up-to-date"]),
                   _obj("Chamfer", ["Touched", "Invalid"]))
        self.assertEqual(fr.lost_dressups(doc), ["Chamfer"])
        doc.Objects[2].Suppressed = True
        self.assertEqual(fr.lost_dressups(doc), [])

    def test_a_sketch_whose_support_face_was_lost(self):
        """BUG-4088: a sketch failing on a lost support face ("?Face16") is handed to DOC.RECOMPUTE too."""
        pad = _obj("Pad002")
        lost = _obj("HoleSketch", ["Touched", "Invalid"])
        lost.AttachmentSupport, lost.MapMode = [(pad, ("?Face16",))], "FlatFace"
        named = _obj("SkRib", ["Invalid"])  # in error for another reason: its face is still there
        named.AttachmentSupport, named.MapMode = [(pad, ("Face3",))], "FlatFace"
        loose = _obj("SkFree", ["Invalid"])
        loose.AttachmentSupport, loose.MapMode = [(pad, ("?Face2",))], "Deactivated"
        doc = _doc(pad, lost, named, loose, _obj("Chamfer", ["Invalid"]))
        self.assertEqual(fr.lost_references(doc), ["Chamfer", "HoleSketch"])
        lost.State = ["Up-to-date"]
        self.assertEqual(fr.lost_references(doc), ["Chamfer"])

    def test_the_gui_hands_a_lost_support_face_to_recompute(self):
        lost = _obj("HoleSketch", ["Invalid"])
        lost.AttachmentSupport, lost.MapMode = [(_obj("Pad002"), ("?Face16",))], "FlatFace"
        doc = _doc(lost)
        with mock.patch.object(nt, "_bind"), mock.patch.object(nt, "recompute_scheduled", return_value="r") as run:
            self.assertEqual(nt.heal_lost_dressups(doc, "Recompute"), "r")
        run.assert_called_once_with(doc, label="Recompute")


class HealLostDressups(unittest.TestCase):
    def setUp(self):
        self.invoked = []
        saved = (nt.FoamApp, nt.FoamGui, nt._schedule, nt._invoke)
        self.addCleanup(lambda: setattr(nt, "FoamApp", saved[0]) or setattr(nt, "FoamGui", saved[1])
                        or setattr(nt, "_schedule", saved[2]) or setattr(nt, "_invoke", saved[3]))
        self.doc = _doc(_obj("Fillet", ["Touched", "Invalid"]))
        nt.FoamApp = types.SimpleNamespace(ActiveDocument=self.doc, setActiveDocument=lambda n: None,
                                           Console=types.SimpleNamespace(PrintWarning=lambda m: None))
        nt.FoamGui = types.SimpleNamespace()
        nt._schedule = lambda ms, fn: None
        nt._invoke = lambda: (lambda op, **kw: self.invoked.append(op) or "receipt")
        patch = mock.patch.object(fr, "is_dressup", side_effect=lambda o: o.Name in ("Fillet", "Chamfer"))
        patch.start()
        self.addCleanup(patch.stop)

    def test_a_lost_fillet_is_handed_to_doc_recompute(self):
        self.assertEqual(nt.heal_lost_dressups(self.doc, "Leave Sketch"), "receipt")
        self.assertEqual(self.invoked, ["DOC.RECOMPUTE"])

    def test_nothing_lost_runs_nothing(self):
        self.doc.Objects[0].State = ["Up-to-date"]
        self.assertIsNone(nt.heal_lost_dressups(self.doc))
        self.assertEqual(self.invoked, [])

    def test_held_recomputes_win(self):  # Hold Rebuild, or the broker's freeze whose flush runs DOC.RECOMPUTE
        self.doc.RecomputesFrozen = True
        self.assertIsNone(nt.heal_lost_dressups(self.doc))
        self.assertEqual(self.invoked, [])


class HealAfterUndo(unittest.TestCase):
    def _observer(self, document):
        observer = HistoryObserver(lambda _doc: None, lambda doc: None, lambda facade: None)
        state = observer.state(document)
        state["depth"] = 0
        observer.states = {"M6": state}
        state["document"] = document
        observer._alive = lambda doc: True
        observer._take = lambda *a, **k: None
        observer._record_states = lambda doc: None
        return observer

    def test_the_history_recompute_hands_lost_fillets_on(self):
        chamfer = _obj("Chamfer", ["Touched"])
        document = _doc(chamfer)
        document.Restoring = False

        def recompute():
            chamfer.State = ["Invalid"]  # the undone edit renamed the edge it was re-attached to

        document.recompute = recompute
        observer = self._observer(document)
        with mock.patch("foamcad.facade.history.purge_consistent_touched", return_value={"left": ["Chamfer"]}), \
                mock.patch.object(fr, "is_dressup", return_value=True), \
                mock.patch("foamcad.facade.history.explain_left", return_value={}), \
                patch_modules({"FoamApp": types.SimpleNamespace(
                    Console=types.SimpleNamespace(PrintLog=lambda m: None, PrintWarning=lambda m: None))}), \
                mock.patch("Gui.native_tasks.heal_lost_dressups") as heal:
            observer._recompute_after_history("M6")
        heal.assert_called_once_with(document, label="Undo/Redo")

    def test_nothing_lost_hands_nothing_on(self):
        document = _doc(_obj("Chamfer", ["Touched"]))
        document.Restoring = False
        document.recompute = lambda: None
        observer = self._observer(document)
        with mock.patch("foamcad.facade.history.purge_consistent_touched", return_value={"left": ["Chamfer"]}), \
                mock.patch.object(fr, "is_dressup", return_value=True), \
                mock.patch("foamcad.facade.history.explain_left", return_value={}), \
                patch_modules({"FoamApp": types.SimpleNamespace(
                    Console=types.SimpleNamespace(PrintLog=lambda m: None, PrintWarning=lambda m: None))}), \
                mock.patch("Gui.native_tasks.heal_lost_dressups") as heal:
            observer._recompute_after_history("M6")
        heal.assert_not_called()

    def test_not_inside_a_governed_step(self):
        chamfer = _obj("Chamfer", ["Touched"])
        document = _doc(chamfer)
        document.recompute = lambda: None
        observer = self._observer(document)
        observer.states["M6"]["depth"] = 1
        with mock.patch("foamcad.facade.history.purge_consistent_touched", return_value={"left": ["Chamfer"]}), \
                mock.patch("foamcad.facade.history.explain_left", return_value={}), \
                patch_modules({"FoamApp": types.SimpleNamespace(
                    Console=types.SimpleNamespace(PrintLog=lambda m: None, PrintWarning=lambda m: None))}), \
                mock.patch("Gui.native_tasks.heal_lost_dressups") as heal:
            observer._recompute_after_history("M6")
        heal.assert_not_called()


if __name__ == "__main__":
    unittest.main()
