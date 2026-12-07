# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X15: Esc never finishes a Draft tool a second time from inside its own finish.

BUG-3466 (Arc, 3 clicks then Esc) and BUG-3467 (B-spline / Bezier, Esc after points) crashed FoamCAD. Stock
Draft's finish() spins the event loop for 100 ms (``end_callbacks`` -> ``end_all_events``); the deferred end that
toolmode queues on Esc (``end_active_draft_tool``) ran inside that loop while the tool was still the active Draft
command and finished it again. The outer finish then finalized the trackers a second time
(``Tracker._removeSwitch()`` TypeError in Draft's queue) or read its deleted temporary object (``gui_splines``
finish: ReferenceError), and the process died in Coin. A panel Esc arriving in that loop did the same through
``DraftToolBar.escape``.

Runs without FoamCAD.
"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
from test_draft_helpers_install import _drafting_module  # noqa: E402


class EndFromInsideTheToolsFinish(unittest.TestCase):
    def setUp(self):
        self.module, self.panels = _drafting_module()

    def _run(self, cmd):
        ended = []
        app = types.SimpleNamespace(activeDraftCommand=cmd)
        with patch_modules({"FoamApp": app}), \
                mock.patch.object(self.module, "end_draft_tool", side_effect=ended.append):
            cmd.finish()
            inside = list(ended)
            self.module.end_active_draft_tool()
        return inside, ended

    def test_esc_end_inside_the_spun_loop_is_left_to_the_finish(self):
        module = self.module

        class Arc:
            def finish(self, cont=False):
                self.end_callbacks()

            def end_callbacks(self):
                module.end_active_draft_tool()  # what end_all_events' processEvents ran (toolmode's end_if_same)

        cmd = Arc()
        inside, ended = self._run(cmd)
        self.assertEqual(inside, [], "finished a second time from inside its own finish")
        self.assertEqual(ended, [cmd], "outside its finish Esc's end still ends a tool left running")

    def test_a_spline_finishes_once_and_never_reads_its_deleted_object(self):
        module = self.module
        log = []

        class BSpline:
            def __init__(self):
                self.obj = types.SimpleNamespace(Name="Temp")

            def finish(self, cont=False):
                log.append("finish")
                module.end_active_draft_tool()  # the spun loop, before the temporary object goes
                self.obj.Name  # noqa: B018 - stock reads it; a deleted object raises ReferenceError
                self.obj = None  # stand-in for the deletion Draft queues

        cmd = BSpline()
        app = types.SimpleNamespace(activeDraftCommand=cmd)
        with patch_modules({"FoamApp": app}), \
                mock.patch.object(module, "end_draft_tool", side_effect=lambda c: c.finish()):
            cmd.finish()
        self.assertEqual(log, ["finish"])


class PanelEscInsideTheFinish(unittest.TestCase):
    def test_the_toolbar_escape_does_not_finish_the_finishing_tool_again(self):
        module, panels = _drafting_module()
        calls = []

        def cls(name, **attrs):
            return type(name, (), attrs)

        toolbar = cls("DraftToolBar", escape=lambda self: calls.append(("stock escape", self.sourceCmd)))
        stubs = {
            "DraftGui": types.SimpleNamespace(DraftToolBar=toolbar),
            "draftguitools": types.ModuleType("draftguitools"),
            "draftguitools.gui_beziers": types.SimpleNamespace(BezCurve=cls("BezCurve"),
                                                               CubicBezCurve=cls("CubicBezCurve")),
            "draftguitools.gui_splines": types.SimpleNamespace(BSpline=cls("BSpline")),
            "draftguitools.gui_lines": types.SimpleNamespace(Wire=cls("Wire")),
            "Gui": types.ModuleType("Gui"),
            "Gui.drafting_panels": panels,
        }
        for sub in ("gui_beziers", "gui_splines", "gui_lines"):
            setattr(stubs["draftguitools"], sub, stubs["draftguitools." + sub])
        stubs["Gui"].__path__ = []
        bar = toolbar()

        class BSpline(stubs["draftguitools.gui_splines"].BSpline):
            node = ["a", "b"]

            def finish(self, cont=False):
                bar.escape()  # a panel Esc arriving in the spun loop

        with patch_modules(stubs):
            self.assertTrue(module.install_escape_cancels())
            cmd = BSpline()
            bar.sourceCmd = cmd
            cmd.finish()
            self.assertEqual(calls, [], "the panel Esc finished the finishing tool again")
            self.assertEqual(cmd.node, ["a", "b"], "nothing dropped from inside the finish")
            bar.escape()
        self.assertEqual(calls, [("stock escape", cmd)], "outside the finish the panel Esc still cancels")
        self.assertEqual(cmd.node, [], "and drops the unfinished points (BUG-3356)")


if __name__ == "__main__":
    unittest.main()
