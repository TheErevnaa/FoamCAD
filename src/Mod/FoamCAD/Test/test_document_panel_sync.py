# SPDX-License-Identifier: LGPL-2.1-or-later
"""Document-bound docks follow the active document and selection.

TD-L7-024: the Revision Comparison combos kept the previous document's ids.
TD-L4-007 / V2-N5: Place Component opened at 0,0,0 asking for a selection that
already existed, carried the last document's pose, and had no live preview.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins below are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({})

if "FoamApp" not in sys.modules:
    foamcad = types.ModuleType("FoamApp")
    foamcad.Console = types.SimpleNamespace(
        PrintMessage=lambda *a: None, PrintWarning=lambda *a: None,
        PrintError=lambda *a: None, PrintLog=lambda *a: None)
    foamcad.ActiveDocument = None
    foamcad.Version = lambda: ("1", "0", "0")
    _STUBS.stubs["FoamApp"] = foamcad
if "FoamGui" not in sys.modules:
    gui = types.ModuleType("FoamGui")
    gui.Selection = types.SimpleNamespace(getSelection=lambda: [])
    gui.addCommand = lambda *a: None
    gui.getMainWindow = lambda: None
    _STUBS.stubs["FoamGui"] = gui

with _STUBS:
    from Gui import panel_document as panels  # noqa: E402
    from foamcad.facade import LifecycleState  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _Combo:
    def __init__(self, items=("",), current=0):
        self.items = list(items)
        self.index = current

    def clear(self):
        self.items, self.index = [], -1

    def addItem(self, text, data=None):
        self.items.append(data if data is not None else text)
        self.index = max(self.index, 0)

    def addItems(self, texts):
        for text in texts:
            self.addItem(text)

    def setCurrentIndex(self, index):
        self.index = index

    def currentText(self):
        return self.items[self.index] if 0 <= self.index < len(self.items) else ""

    currentData = currentText

    def blockSignals(self, _flag):
        return False


class _Spin:
    def __init__(self, value=0.0):
        self.v = value

    def value(self):
        return self.v

    def setValue(self, value):
        self.v = value

    def blockSignals(self, _flag):
        return False


class _Label:
    def __init__(self):
        self.text = ""
        self.props = {}

    def setText(self, text):
        self.text = text

    def setProperty(self, name, value):  # noqa: N802 - Qt API (BUG-3473: a refused key's reason state)
        self.props[name] = value

    def property(self, name):
        return self.props.get(name)


class _Enable:
    def __init__(self):
        self.enabled = False

    def setEnabled(self, flag):
        self.enabled = flag


def _doc(name, *objects):
    doc = types.SimpleNamespace(Name=name, Objects=[])
    for obj_name in objects:
        obj = types.SimpleNamespace(Name=obj_name, Label=obj_name, Document=doc,
                                    Placement=None)
        doc.Objects.append(obj)
    return doc


def _place_dock():
    return types.SimpleNamespace(
        _foamcad_position={key: _Spin() for key in "xyz"},
        _foamcad_anchor={key: _Spin() for key in "xyz"},
        _foamcad_length_unit=_Combo(["mm"]), _foamcad_rotation=_Spin(),
        _foamcad_angle_unit=_Combo(["deg"]), _foamcad_axis=_Combo(["Z"]),
        _foamcad_frame=_Combo(["Local"]), _foamcad_reference=_Combo(),
        _foamcad_status=_Label(), _foamcad_place=_Enable(), _foamcad_previewed=None,
        _foamcad_relative=types.SimpleNamespace(isChecked=lambda: True),  # W3-E: relative_rotation box
    )


class RevisionCombosFollowTheDocument(unittest.TestCase):
    def _dock(self):
        return types.SimpleNamespace(_foamcad_baseline=_Combo([]), _foamcad_against=_Combo([]),
                                     _foamcad_status=_Label())

    def _journal(self, *revs):
        entries = [types.SimpleNamespace(revision=rev, command_id="CAD.PAD", params={})
                   for rev in revs]
        return types.SimpleNamespace(journal=entries, head=revs[-1])

    def test_switching_document_reloads_the_revision_ids(self):
        first, second = _doc("First"), _doc("Second")
        facades = {"First": self._journal("rev_a1", "rev_a2"),
                   "Second": self._journal("rev_b1", "rev_b2")}
        dock = self._dock()
        with patch.object(panels, "session", side_effect=lambda d: facades[d.Name]):
            with patch.object(panels.FoamApp, "ActiveDocument", first, create=True):
                panels._load_revisions(dock)
                self.assertFalse(panels._sync_revision_dock(dock))
            self.assertEqual(dock._foamcad_against.currentData(), "rev_a2")
            with patch.object(panels.FoamApp, "ActiveDocument", second, create=True):
                self.assertTrue(panels._sync_revision_dock(dock))
            self.assertEqual(dock._foamcad_baseline.items, ["rev_b1", "rev_b2"])
            self.assertEqual(dock._foamcad_against.currentData(), "rev_b2")

    def test_the_scene_set_up_after_a_body_is_not_the_step_compared(self):  # BUG-4902
        facade = self._journal("rev_1", "rev_2", "rev_3")
        facade.journal[-1].command_id = "CAD.SCENE.ENSURE"
        dock = self._dock()
        with patch.object(panels, "session", return_value=facade), \
                patch.object(panels.FoamApp, "ActiveDocument", _doc("First"), create=True):
            panels._load_revisions(dock)
        self.assertEqual((dock._foamcad_baseline.currentData(), dock._foamcad_against.currentData()),
                         ("rev_1", "rev_3"))

    def test_closing_every_document_empties_the_combos(self):
        dock = self._dock()
        with patch.object(panels, "session", return_value=self._journal("rev_a1")), \
                patch.object(panels.FoamApp, "ActiveDocument", _doc("First"), create=True):
            panels._load_revisions(dock)
        with patch.object(panels.FoamApp, "ActiveDocument", None, create=True):
            self.assertTrue(panels._sync_revision_dock(dock))
        self.assertEqual(dock._foamcad_baseline.items, [])
        self.assertEqual(dock._foamcad_status.text, "no active document")


class PlacePanelFollowsSelection(unittest.TestCase):
    def _run(self, dock, document, selection):
        plan = types.SimpleNamespace(status=LifecycleState.PLANNED)
        facade = types.SimpleNamespace(head="rev-1")
        with patch.object(panels.FoamApp, "ActiveDocument", document, create=True), \
                patch.object(panels.FoamGui, "Selection", create=True,
                             new=types.SimpleNamespace(getSelection=lambda: list(selection))), \
                patch.object(panels, "session", return_value=facade), \
                patch.object(panels, "_use_current_anchor") as anchor, \
                patch.object(panels._preview_jobs(), "prime") as self.prime,                 patch.object(panels, "preview", return_value=plan) as preview:
            changed = panels._sync_place_panel(dock)
        return changed, anchor, preview

    def test_open_with_one_selected_component_loads_and_previews_it(self):
        doc = _doc("Assy", "Base", "BoltLink")
        dock = _place_dock()
        changed, anchor, preview = self._run(dock, doc, [doc.Objects[1]])
        self.assertTrue(changed)
        anchor.assert_called_once_with(dock)
        preview.assert_called_once()
        self.assertEqual(preview.call_args.kwargs["target"], "BoltLink")
        self.assertTrue(dock._foamcad_place.enabled)
        self.assertIn("Preview ready for BoltLink", dock._foamcad_status.text)
        self.assertEqual(dock._foamcad_reference.items, ["", "Base", "BoltLink"])

    def test_new_document_without_selection_drops_the_old_pose(self):
        old, new = _doc("Old", "PartA"), _doc("New", "PartB")
        dock = _place_dock()
        self._run(dock, old, [old.Objects[0]])
        dock._foamcad_position["x"].setValue(42.0)
        dock._foamcad_reference.setCurrentIndex(1)
        changed, anchor, preview = self._run(dock, new, [])
        self.assertTrue(changed)
        anchor.assert_not_called()
        preview.assert_not_called()
        self.assertEqual(dock._foamcad_position["x"].value(), 0.0)
        self.assertEqual(dock._foamcad_reference.items, ["", "PartB"])
        self.assertEqual(dock._foamcad_reference.currentText(), "")
        self.assertIsNone(dock._foamcad_previewed)  # BUG-3380: Done stays usable; the old preview is dropped
        self.assertEqual(dock._foamcad_status.text, "select a component in the 3D view")

    def test_same_document_and_target_keeps_the_users_edits(self):
        doc = _doc("Assy", "BoltLink")
        dock = _place_dock()
        self._run(dock, doc, [doc.Objects[0]])
        dock._foamcad_position["z"].setValue(5.0)
        changed, anchor, preview = self._run(dock, doc, [doc.Objects[0]])
        self.assertFalse(changed)
        anchor.assert_not_called()
        preview.assert_not_called()
        self.assertEqual(dock._foamcad_position["z"].value(), 5.0)

    def test_value_edit_schedules_a_live_preview(self):
        class _Timer:
            started = 0

            def start(self):
                self.started += 1

        dock = _place_dock()
        dock._foamcad_place.enabled = True
        dock._foamcad_previewed = ("doc", "BoltLink", "rev-1", {})
        dock._foamcad_preview_timer = _Timer()
        panels._schedule_place_preview(dock)
        self.assertIsNone(dock._foamcad_previewed)
        self.assertTrue(dock._foamcad_place.enabled)  # BUG-3380: an edit does not disable Done
        self.assertEqual(dock._foamcad_preview_timer.started, 1)


class PlacePreviewLeavesTheGuiThread(unittest.TestCase):
    """BUG-2583: the exact Place preview (3.5 s per pick on the pavilion) runs on the preview lane."""

    def _ask(self, dock, doc, target):
        jobs = panels._preview_jobs()
        running = types.SimpleNamespace(status=LifecycleState.RUNNING, message="Calculating exact preview")
        seen = {}

        def lane(_command, **_params):
            seen["callback"], seen["pending"] = jobs._CALLBACK, jobs._PENDING
            return running

        with patch.object(panels.FoamApp, "ActiveDocument", doc, create=True),                 patch.object(panels, "session", return_value=types.SimpleNamespace(head="rev-1")),                 patch.object(panels, "_placement_request", return_value=(target, {"target": target.Name})),                 patch.object(panels, "preview", side_effect=lane):
            result = panels._preview_place_component(dock)
        return result, seen

    def test_opening_on_a_document_primes_the_lane(self):
        doc = _doc("Assy", "BoltLink")
        run = PlacePanelFollowsSelection._run
        holder = types.SimpleNamespace()
        run(holder, _place_dock(), doc, [])
        holder.prime.assert_called_once_with(doc, tool=True)

    def test_pick_returns_at_once_and_the_lane_answer_enables_done(self):
        doc = _doc("Assy", "BoltLink")
        dock = _place_dock()
        result, seen = self._ask(dock, doc, doc.Objects[0])
        self.assertIs(result.status, LifecycleState.RUNNING)
        self.assertIsNotNone(seen["callback"])
        self.assertIsNone(panels._preview_jobs()._CALLBACK)  # routing ends with the request
        self.assertFalse(dock._foamcad_place.enabled)
        self.assertEqual(dock._foamcad_status.text, "Calculating exact preview")
        arrived = []
        dock._foamcad_preview_done = arrived.append
        plan = types.SimpleNamespace(status=LifecycleState.PLANNED)
        seen["callback"](plan)
        self.assertTrue(dock._foamcad_place.enabled)
        self.assertEqual(dock._foamcad_previewed, (doc, "BoltLink", "rev-1", {"target": "BoltLink"}))
        self.assertEqual(arrived, [plan])

    def test_a_superseded_answer_is_ignored(self):
        doc = _doc("Assy", "Base", "BoltLink")
        dock = _place_dock()
        _first, old = self._ask(dock, doc, doc.Objects[0])
        _second, new = self._ask(dock, doc, doc.Objects[1])
        old["callback"](types.SimpleNamespace(status=LifecycleState.PLANNED))
        self.assertFalse(dock._foamcad_place.enabled)
        self.assertIsNone(dock._foamcad_previewed)
        new["callback"](types.SimpleNamespace(status=LifecycleState.PLANNED))
        self.assertTrue(dock._foamcad_place.enabled)
        self.assertEqual(dock._foamcad_previewed[1], "BoltLink")


class DefeaturePreviewLeavesTheGuiThread(unittest.TestCase):
    """BUG-4777: the Defeature count and Preview run on the preview lane; a late answer replaces nothing newer."""

    def setUp(self):
        shown = [""]
        count = types.SimpleNamespace(setText=lambda text: shown.__setitem__(0, text), text=lambda: shown[0])
        self.timer = types.SimpleNamespace(started=0)
        self.timer.start = lambda: setattr(self.timer, "started", self.timer.started + 1)
        self.dock = types.SimpleNamespace(_foamcad_count=count, _foamcad_status=_Label(), _foamcad_apply=_Enable(),
                                          _foamcad_timer=self.timer, _foamcad_previewed=None)
        self.dock._foamcad_table = self.dock._foamcad_candidates = None
        self.callbacks = []

    def _run(self, action, rules):
        jobs = panels._preview_jobs()

        def lane(_command, **_params):
            self.callbacks.append(jobs._CALLBACK)
            return types.SimpleNamespace(status=LifecycleState.RUNNING, message="Calculating exact preview")

        body = types.SimpleNamespace(Name="Plate")
        with patch.object(panels.FoamGui.Selection, "getSelection", lambda *a: [body]), \
                patch.object(panels, "defeature_params", lambda _dock: rules), \
                patch.object(panels, "preview", side_effect=lane):
            return action(self.dock)

    def _answer(self, index, status, plan):
        result = types.SimpleNamespace(status=status, message="said")
        with patch.object(panels, "artifact", lambda _r, name: plan if name == "defeature_plan" else None), \
                patch.object(panels, "render_plan", lambda *a: None), \
                patch.object(panels, "render_candidates", lambda *a: None):
            self.callbacks[index](result)

    def test_only_the_newest_count_is_shown(self):
        self._run(panels.update_defeature_count, {"a": 1})
        self._run(panels.update_defeature_count, {"a": 2})
        self._answer(1, LifecycleState.PLANNED, {"faces_to_remove": 5, "faces_before": 9})
        self._answer(0, LifecycleState.PLANNED, {"faces_to_remove": 3, "faces_before": 9})
        self.assertEqual(self.dock._foamcad_count.text(), "faces removed: 5 of 9")

    def test_a_preview_of_older_rules_does_not_enable_apply(self):
        self._run(panels._preview_defeature, {"a": 1})
        self.assertEqual(self.dock._foamcad_status.text, "Calculating exact preview")
        self.assertIsNone(self._run(panels.update_defeature_count, {"a": 1}))  # the same rules: left running
        self.assertEqual(len(self.callbacks), 1)
        self._run(panels.update_defeature_count, {"a": 2})
        self._answer(0, LifecycleState.PLANNED, {"total_faces": 3})
        self.assertFalse(self.dock._foamcad_apply.enabled)
        self.assertIsNone(self.dock._foamcad_previewed)
        self.assertIn("Preview again", self.dock._foamcad_status.text)

    def test_a_preview_answer_enables_apply(self):
        self._run(panels._preview_defeature, {"a": 1})
        self._answer(0, LifecycleState.PLANNED, {"total_faces": 3})
        self.assertTrue(self.dock._foamcad_apply.enabled)
        self.assertEqual(self.dock._foamcad_previewed, ("Plate", {"a": 1}))
        self.assertEqual(self.timer.started, 1)  # the count line still said "calculating": it is asked for again


if __name__ == "__main__":
    unittest.main()
