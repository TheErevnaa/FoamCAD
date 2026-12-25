# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2611: selection observers do their whole-selection work once per event-loop turn, not once per native add.

A box selection or a C++ command adds picks one native notification at a time. The status bar's Revert history
re-read the whole selection at each one (`_record_selection` -> `_snapshot` -> getSelectionEx), and the Drafting grip
observer queued two whole-selection passes per add: 2172 faces took 5.2-7.4 s of GUI time, O(n^2). Both now coalesce
to one pass per turn. Runs without FoamCAD (stub FoamGui, a list as the event loop).
"""
from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import ast
import importlib.util
import sys
import types
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
_GUI = _MODULE / "Gui"
sys.path.insert(0, str(_MODULE))

from Gui.coalesce import Coalescer  # noqa: E402

FACES = 2172


class Selection:
    """Native adds: the selection grows by one and every whole-selection read is counted."""

    def __init__(self):
        self.names = []
        self.reads = 0

    def getSelectionEx(self):  # noqa: N802 - FoamGui API
        self.reads += 1
        obj = types.SimpleNamespace(Name="Pavilion", Document=types.SimpleNamespace(Name="Doc"))
        return [types.SimpleNamespace(Object=obj, SubElementNames=list(self.names))] if self.names else []

    def clearSelection(self):  # noqa: N802
        self.names = []

    def addSelection(self, _document, _obj, subname=""):  # noqa: N802
        self.names.append(subname)


def _load_statusbar(selection):
    gui = types.ModuleType("FoamGui")
    gui.Selection = selection
    stubs = {"FoamApp": types.ModuleType("FoamApp"), "FoamGui": gui,
             "i18n": types.SimpleNamespace(tr=lambda text, context="FoamCAD": text, kernel_words=str)}
    with patch_modules(stubs):
        spec = importlib.util.spec_from_file_location("_under_test_statusbar_2611", _GUI / "statusbar.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    module.FoamGui = gui
    return module


class RevertHistoryTests(unittest.TestCase):
    def setUp(self):
        self.selection = Selection()
        self.bar = _load_statusbar(self.selection)
        self.turn = []
        self.bar._RECORD[0] = Coalescer(self.bar._record_selection, self.turn.append)

    def add(self, count):
        for i in range(count):
            self.selection.names.append("Face%d" % (i + 1))
            self.bar._note_selection_change()

    def run_turn(self):
        while self.turn:
            self.turn.pop(0)()

    def test_many_native_adds_read_the_selection_once(self):
        self.add(FACES)
        self.assertEqual(self.selection.reads, 0)  # nothing read inside the adds
        self.run_turn()
        self.assertEqual(self.selection.reads, 1)
        self.assertEqual(len(self.bar._SELECTION_HISTORY), 1)
        self.assertEqual(len(self.bar._SELECTION_HISTORY[-1]), FACES)

    def test_each_turn_is_one_revert_step(self):
        self.add(3)
        self.run_turn()
        self.add(2)
        self.run_turn()
        self.assertEqual([len(step) for step in self.bar._SELECTION_HISTORY], [3, 5])

    def test_revert_records_a_pending_turn_first(self):
        self.add(3)
        self.run_turn()
        self.add(2)  # not yet recorded when Revert runs
        self.bar._refresh_selection = lambda body: None
        self.bar._revert_selection()
        self.assertEqual(self.selection.names, ["Face1", "Face2", "Face3"])

    def test_a_restore_or_a_gesture_records_nothing_per_add(self):
        self.bar._RESTORING[0] = True
        self.add(5)
        self.bar._RESTORING[0] = False
        self.bar._GESTURE_DEPTH[0] = 1
        self.add(5)
        self.bar._GESTURE_DEPTH[0] = 0
        self.assertEqual(self.turn, [])

    def test_a_gesture_start_records_the_pending_turn(self):
        self.add(2)
        self.bar.begin_selection_gesture()
        self.assertEqual([len(step) for step in self.bar._SELECTION_HISTORY], [2])
        self.bar.end_selection_gesture()

    def test_without_the_status_bar_installed_the_record_is_immediate(self):
        self.bar._RECORD[0] = None
        self.add(2)
        self.assertEqual(self.selection.reads, 2)


def _grip_observer(test, calls):
    """commands_drafting._GripObserver, run against stand-ins for its two passes and QTimer (while `test` runs)."""
    source = (_GUI / "commands_drafting.py").read_text(encoding="utf-8")
    node = next(n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == "_GripObserver")
    turn = []
    qtcore = types.SimpleNamespace(QTimer=types.SimpleNamespace(singleShot=lambda _ms, fn: turn.append(fn)))
    namespace = {"drop_locked_picks": lambda: calls.append("drop"),
                 "proceed_quick_pick": lambda: calls.append("quick")}  # BUG-2604: quick Trim/Extend, after a pick
    patch = patch_modules({"PySide": types.SimpleNamespace(QtCore=qtcore)})
    patch.__enter__()
    test.addCleanup(patch.__exit__, None, None, None)
    exec(compile(ast.Module([node], []), "commands_drafting.py", "exec"), namespace)  # noqa: S102
    return namespace["_GripObserver"](), turn


class GripObserverTests(unittest.TestCase):
    def test_many_adds_run_each_pass_once(self):
        calls = []
        observer, turn = _grip_observer(self, calls)
        for _ in range(FACES):
            observer.addSelection("Doc", "Pavilion", "Face1")
        self.assertEqual(len(turn), 1)
        turn.pop()()
        self.assertEqual(calls, ["drop", "quick"])

    def test_a_removal_alone_does_nothing(self):
        """BUG-2938: no grips (Draft_Edit) on selection any more, so a removal has nothing to look at."""
        calls = []
        observer, turn = _grip_observer(self, calls)
        observer.removeSelection("Doc", "Pavilion", "Face1")
        observer.clearSelection("Doc")
        turn.pop()()
        self.assertEqual((calls, turn), ([], []))

    def test_an_add_in_the_same_turn_as_a_removal_still_drops_locked_picks(self):
        calls = []
        observer, turn = _grip_observer(self, calls)
        observer.clearSelection("Doc")
        observer.addSelection("Doc", "Pavilion", "Face1")
        turn.pop()()
        self.assertEqual(calls, ["drop", "quick"])
        observer.addSelection("Doc", "Pavilion", "Face2")  # the next turn queues again
        self.assertEqual(len(turn), 1)


if __name__ == "__main__":
    unittest.main()
