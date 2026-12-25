# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W6 lane OD-A: the owner decisions of 2026-11-20 (pure CPython).

One class per register row; each case was written to fail on the lane base f79bc7c301.
Run: python -m unittest discover -s Test -p "test_od_a_owner_decisions.py"
"""

from __future__ import annotations

import sys
import types
import unittest
import unittest.mock
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_MODULE = _HERE.parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(_MODULE / "Gui"))

import gestures  # noqa: E402
from gestures import RightButtonTracker  # noqa: E402
from _module_stubs import ModuleStubs  # noqa: E402
from foamcad.cad import partdesign  # noqa: E402

# the stand-ins are in sys.modules only while this module imports and runs (BUG-2453)
_STUBS = ModuleStubs({})
if "FoamApp" not in sys.modules:
    _STUBS.stubs["FoamApp"] = types.SimpleNamespace(Console=types.SimpleNamespace(PrintLog=lambda *_: None,
                                                                                    PrintWarning=lambda *_: None))
if "FoamGui" not in sys.modules:
    _STUBS.stubs["FoamGui"] = types.ModuleType("FoamGui")
with _STUBS:
    from Gui import feature_edit, ribbon  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class Bug3122ChordInStockStyles(unittest.TestCase):
    """Ctrl/Shift + right drag goes back to a non-CAD style's own stock behaviour; CAD/OpenCascade keep ours."""

    def test_non_cad_styles_get_the_chord_back(self):
        for style in ("Blender", "Inventor", "Revit", "Touchpad", "SolidWorks", "SiemensNX",
                      "Gesture", "OpenInventor", "MayaGesture", "TinkerCAD", "OpenSCAD"):
            for word in ("Ctrl", "Shift"):
                self.assertTrue(gestures.chord_replays("Gui::%sNavigationStyle" % style, word), (style, word))

    def test_cad_and_opencascade_keep_foamcad_mapping(self):
        self.assertTrue(gestures.chord_replays("Gui::CADNavigationStyle", "Ctrl"))
        self.assertTrue(gestures.chord_replays("", "Shift"))  # empty is the default, CAD
        self.assertTrue(gestures.chord_replays("Gui::OpenCascadeNavigationStyle", "Ctrl"))
        self.assertFalse(gestures.chord_replays("Gui::OpenCascadeNavigationStyle", "Shift"))

    def test_a_blender_ctrl_right_drag_is_replayed_not_swallowed(self):
        t = RightButtonTracker()
        chord = gestures.chord_replays("Gui::BlenderNavigationStyle", "Ctrl")
        self.assertEqual(t.press(True, True, False, False, (100, 100), chord=chord), "hold")
        self.assertEqual(t.move((140, 100)), "replay")
        self.assertEqual(t.release((140, 100)), "pass")  # the style owns the release too

    def test_a_still_chord_click_still_opens_the_menu(self):
        t = RightButtonTracker()
        t.press(True, True, False, False, (100, 100), chord=gestures.chord_replays("Inventor", "Shift"))
        self.assertEqual(t.release((101, 100)), "menu")

    def test_the_viewport_filter_asks_chord_replays(self):
        source = (_MODULE / "Gui" / "gestures.py").read_text(encoding="utf-8")
        self.assertIn("chord=chord and chord_replays(style, word)", source)


class Bug872KnownIssue(unittest.TestCase):
    """Patterning a whole Body copies the whole solid by design; Body features pattern as their delta."""

    def test_known_issues_entry(self):
        text = (_MODULE / "KNOWN_ISSUES.md").read_text(encoding="utf-8")
        self.assertIn("## Pattern of a whole Body copies the whole solid", text)
        entry = text.split("## Pattern of a whole Body copies the whole solid", 1)[1].split("\n## ", 1)[0]
        for words in ("BUG-872", "By design", "feature_delta", "whole solid", "`faces` option"):
            self.assertIn(words, entry)

    def test_feature_delta_is_what_the_entry_names(self):
        source = (_MODULE / "foamcad" / "cad" / "pattern_ext.py").read_text(encoding="utf-8")
        self.assertIn("def feature_delta(base):", source)
        self.assertIn("delta = None if faces else feature_delta(base)", source)


class _Ctx:
    def __init__(self, **params):
        self.command = types.SimpleNamespace(params=params, command_id="CAD.PAD")


class Bug3023BodyDefault(unittest.TestCase):
    """MCP CAD.PAD / POCKET / HOLE default to a Body as the GUI does; body=False keeps the Part result."""

    def test_pad_and_pocket_without_body_take_the_body_path(self):
        with unittest.mock.patch.object(partdesign, "check_profile", lambda ctx, profile: None):
            self.assertTrue(partdesign.body_by_default(_Ctx(), object()))
            self.assertFalse(partdesign.body_by_default(_Ctx(body=False), object()))
            self.assertFalse(partdesign.body_by_default(_Ctx(body=True), object()))  # asked for: wanted() owns it

    def test_a_profile_the_body_path_cannot_take_keeps_the_part_path(self):
        def bad(ctx, profile):
            raise partdesign.GeometryError("open profile")
        with unittest.mock.patch.object(partdesign, "check_profile", bad):
            self.assertFalse(partdesign.body_by_default(_Ctx(), object()))

    def test_hole_default_follows_the_hole_tools_body_box(self):
        base = dict(face="Face6", diameter=4)
        self.assertTrue(partdesign.hole_body_by_default(base))
        self.assertTrue(partdesign.hole_body_by_default(dict(base, hole_type="counterbore")))
        self.assertTrue(partdesign.hole_body_by_default(dict(base, end_condition="blind")))
        for extra in ({"body": False}, {"positions": [[0, 0, 0], [1, 1, 0]]}, {"series": [1]},
                      {"up_to": "Stop.Face5"}, {"hole_type": "slot"}, {"hole_type": "tapped"},
                      {"end_condition": "up_to_surface"}):
            self.assertFalse(partdesign.hole_body_by_default(dict(base, **extra)), extra)
        self.assertFalse(partdesign.hole_body_by_default({"diameter": 4}))  # no face: the legacy axis placement
        self.assertTrue(partdesign.hole_wanted(base))

    def test_handlers_ask_for_the_default(self):
        cad = _MODULE / "foamcad" / "cad"
        self.assertIn("partdesign.body_by_default(ctx, profile)", (cad / "handlers.py").read_text(encoding="utf-8"))
        self.assertIn("partdesign.body_by_default(ctx, profile)", (cad / "features.py").read_text(encoding="utf-8"))

    def test_a_reedit_of_a_loose_result_stays_part(self):
        obj = types.SimpleNamespace(Label="Pad", Name="Pad", InList=[])
        try:
            _op, params = feature_edit.rerun_request(obj, "CAD.PAD", {"profile": "S"}, {"length": 5})
        except ValueError as exc:
            self.fail("rerun_request refused a free result: %s" % exc)
        self.assertIs(params.get("body"), False)
        self.assertEqual(set(feature_edit.LOOSE_BY_BODY_FALSE), {"CAD.PAD", "CAD.POCKET", "CAD.HOLE"})

    def test_the_gui_hole_says_body_false_for_its_part_hole(self):
        source = (_MODULE / "Gui" / "commands.py").read_text(encoding="utf-8")
        self.assertIn('payload.setdefault("body", False)  # BUG-3023', source)

    def test_route_replay_no_longer_sends_body_true(self):
        source = (_HERE / "p24_w4e_route_gui_check.py").read_text(encoding="utf-8")
        self.assertIn('if params.get("body") is True:', source)


class _Doc:
    def __init__(self, restoring, stepped=False):
        self.Restoring = restoring
        self.stepped = stepped

    def isRestoringStepped(self):  # noqa: N802 - FoamCAD API
        return self.stepped


class Bug2683LoadSync(unittest.TestCase):
    """Ribbon buttons are enabled when a document finishes loading (the BUG-2874 sync, for every ribbon command)."""

    def _trigger(self, clock):
        self.queue, self.synced, self.passes = [], [], []
        return ribbon.RefreshTrigger(lambda: self.passes.append(clock[0]),
                                     lambda delay, fn: self.queue.append((clock[0] + delay / 1000.0,
                                                                          len(self.queue), fn)),
                                     clock=lambda: clock[0], sync=lambda: self.synced.append(clock[0]))

    def _step(self, clock):
        """Run the timer that is due first, at its due time (a fake event loop)."""
        self.queue.sort(key=lambda q: (q[0], q[1]))
        due, _seq, fn = self.queue.pop(0)
        clock[0] = max(clock[0], due)
        fn()

    def _drain(self, clock, limit=500):
        for _ in range(limit):
            if not self.queue:
                return
            self._step(clock)

    def test_a_load_syncs_the_actions_once_it_is_no_longer_restoring(self):
        clock = [100.0]
        trigger = self._trigger(clock)
        doc = _Doc(restoring=True)
        trigger.slotCreatedDocument(types.SimpleNamespace(Document=doc))  # the Gui document of a file being read
        for _ in range(8):
            self._step(clock)
        self.assertEqual(self.synced, [])  # still being read: nothing synced yet
        doc.Restoring = False
        self._drain(clock)
        self.assertEqual(len(self.synced), 1)
        self.assertTrue(self.passes and self.passes[-1] >= self.synced[0])

    def test_a_stepped_open_between_its_slices_is_still_loading(self):
        # Gui/open_session.py reads a file in slices: Restoring is False between them, the stepped session is not
        clock = [5.0]
        trigger = self._trigger(clock)
        doc = _Doc(restoring=False, stepped=True)
        trigger.slotCreatedDocument(doc)
        for _ in range(8):
            self._step(clock)
        self.assertEqual(self.synced, [])
        doc.stepped = False
        self._drain(clock)
        self.assertEqual(len(self.synced), 1)

    def test_a_selection_soon_after_a_load_syncs_too_and_a_late_one_does_not(self):
        clock = [10.0]
        trigger = self._trigger(clock)
        trigger.slotCreatedDocument(_Doc(restoring=False))
        self._drain(clock)
        n = len(self.synced)
        self.assertGreaterEqual(n, 1)
        clock[0] += 0.5
        trigger.addSelection()
        self._drain(clock)
        self.assertEqual(len(self.synced), n + 1)
        clock[0] += ribbon.RefreshTrigger.LOAD_SYNC_S + 1.0
        trigger.addSelection()
        self._drain(clock)
        self.assertEqual(len(self.synced), n + 1)

    def test_without_a_load_nothing_is_synced(self):
        clock = [0.0]
        trigger = self._trigger(clock)
        trigger.addSelection()
        self._drain(clock)
        self.assertEqual(self.synced, [])
        self.assertTrue(self.passes)

    def test_a_finished_stepped_open_syncs_and_mirrors_every_button_at_once(self):
        clock = [3.0]
        trigger = self._trigger(clock)
        steps = []

        def sliced():
            for n in range(5):
                steps.append(n)
                yield

        trigger._refresh = sliced
        trigger.load_finished(object(), "a.FCStd")  # open_session.AFTER_OPEN calls it with (document, path)
        self.assertEqual(self.synced, [3.0])
        self.assertEqual(steps, [0, 1, 2, 3, 4])  # the whole pass ran in this call, not one slice
        source = (_MODULE / "Gui" / "ribbon.py").read_text(encoding="utf-8")
        self.assertIn("open_session.AFTER_OPEN.append(trigger.load_finished)", source)
        self.assertTrue(trigger.load_finished.at_once)  # BUG-5034

    def test_the_session_trigger_is_given_the_sync(self):
        source = (_MODULE / "Gui" / "ribbon.py").read_text(encoding="utf-8")
        self.assertIn("sync=lambda: sync_ribbon_actions(),  # BUG-2683", source)


if __name__ == "__main__":
    unittest.main()
