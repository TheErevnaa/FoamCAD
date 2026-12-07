# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P7-GATE: origin classification of stall events and the by_origin summary (no Qt).

The console and macro stacks below are the text a real GUI session produced (faulthandler snapshot of the GUI thread
during time.sleep run from the Python console and from a macro file): Plan/artifacts/multicore-20261106/P7/GATE/origin_stacks.json.
"""
import os
import sys
import unittest

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from Gui.stall_monitor import StallMonitor, classify_origin, origin_class  # noqa: E402

_HARNESS = r'''  File "C:\Temp\FoamCADGuiEvidenceDriver\InitGui.py", line 55, in _run_one
  File "D:\x\probe_origin.py", line 59, in <module>
'''
CONSOLE = _HARNESS + '  File "<input>", line 1, in <module>\n'
MACRO = (_HARNESS + '  File "<string>", line 1, in <module>\n'
         + r'  File "C:\Users\kiran\AppData\Local\Temp\p7_probe.FCMacro", line 4, in <module>' + "\n"
         + r'  File "C:\Users\kiran\AppData\Local\Temp\p7_probe.FCMacro", line 3, in slow' + "\n")
INVOKE = (r'  File "N:\FoamCAD\Gui\commands.py", line 268, in invoke' + "\n"
          + r'  File "N:\FoamCAD\foamcad\cad\ops.py", line 9, in cut' + "\n")


class TestClassify(unittest.TestCase):
    def test_console_frame(self):
        self.assertEqual(classify_origin(CONSOLE), "console")

    def test_macro_frame_names_the_file_and_beats_the_console_frame(self):
        self.assertEqual(classify_origin(MACRO), "macro:p7_probe.FCMacro")
        self.assertEqual(classify_origin('  File "<input>", line 1, in <module>\n' + MACRO), "macro:p7_probe.FCMacro")

    def test_native_stage_owner(self):
        self.assertEqual(classify_origin("", [{"owner": "native:Part_Cut"}]), "native:Part_Cut")

    def test_facade_by_stack_or_stage(self):
        self.assertEqual(classify_origin(INVOKE), "facade")
        self.assertEqual(classify_origin("", [{"owner": "facade:CAD.CUT"}]), "facade")

    def test_unknown_is_the_default_and_stage_owners_of_other_pipelines_do_not_count(self):
        self.assertEqual(classify_origin(""), "unknown")
        self.assertEqual(classify_origin("", [{"owner": "preview.display"}]), "unknown")

    def test_origin_class(self):
        self.assertEqual(origin_class("macro:a.FCMacro"), "macro")
        self.assertEqual(origin_class("native:Std_Paste"), "native")
        self.assertEqual(origin_class("console"), "console")


class TestByOrigin(unittest.TestCase):
    def test_events_carry_origin_and_summary_groups_them(self):
        monitor = StallMonitor(threshold_ms=100, interval_ms=20)
        monitor.observe(0.0)
        monitor.observe(0.52, stack=CONSOLE)       # 480 ms
        monitor.observe(1.52, stack=CONSOLE)       # 980 ms
        monitor.observe(2.02, stack=MACRO)         # 480 ms
        monitor.observe(3.02)                      # 980 ms, no stack
        self.assertEqual([e["origin"] for e in monitor.events], ["console", "console", "macro:p7_probe.FCMacro", "unknown"])
        by = monitor.summary()["by_origin"]
        self.assertEqual(by["console"]["count"], 2)
        self.assertAlmostEqual(by["console"]["max_ms"], 980.0, delta=1)
        self.assertAlmostEqual(by["console"]["total_ms"], 1480.0, delta=2)
        self.assertEqual(by["unknown"]["count"], 1)

    def test_open_native_stage_tags_the_stall(self):
        monitor = StallMonitor(threshold_ms=100, interval_ms=20, clock=lambda: 0.1)
        monitor.observe(0.0)
        monitor.begin("input", "native:Std_Paste", "")
        event = monitor.observe(0.6)
        self.assertEqual(event["origin"], "native:Std_Paste")

    def test_no_stall_no_origin_rows(self):
        monitor = StallMonitor()
        for i in range(10):
            monitor.observe(i * 0.02)
        self.assertEqual(monitor.summary()["by_origin"], {})


if __name__ == "__main__":
    unittest.main()
