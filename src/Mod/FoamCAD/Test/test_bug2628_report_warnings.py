# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2628: a command's many warnings are reported with one prompt update.

Validate on the 2172-face pavilion returned 2172 warnings; `_report` sent each through `user_warning` (a console write
and a prompt restyle, 0.39 ms each on b8: 0.84 s of GUI time). `statusbar.user_warnings` gives the Report view the
same writes, one per warning and in order, 100 per event-loop turn (the Report view took 0.43 s in one turn to show
2172; one joined write cost 2.8 s), the Notices history every warning, and the prompt the last one. Runs without FoamCAD (stub modules).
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

WARNINGS = ["[FoamCAD]   blocking: Face%d of Pavilion is in no published region\n" % n for n in range(1, 2173)]


class _Recorder:
    def __init__(self):
        self.console, self.notices, self.prompt, self.turns = [], [], [], []


def _stubs(rec):
    app = types.ModuleType("FoamApp")
    app.Console = types.SimpleNamespace(PrintWarning=rec.console.append,
                                        PrintMessage=lambda text: rec.console.append(("message", text)))
    notices = types.ModuleType("notices")
    notices.record = lambda text, level="message", source="": rec.notices.append((text, level))
    return {"FoamApp": app, "FoamGui": types.ModuleType("FoamGui"), "notices": notices,
            "i18n": types.SimpleNamespace(tr=lambda text, context="FoamCAD": text, kernel_words=str)}


def _run(fn_name, texts, between=None):
    """The console writes, notice records and prompt updates `statusbar.<fn_name>` makes for `texts`.

    Queued event-loop turns (QTimer.singleShot(0, ...)) run after the call, one at a time, unless `between` (a
    message) is reported first; `rec.turns` is the number of console writes each turn made.
    """
    rec = _Recorder()
    with patch_modules(_stubs(rec)):
        spec = importlib.util.spec_from_file_location("_under_test_statusbar_2628", _GUI / "statusbar.py")
        bar = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bar)
        queued = []
        timer = types.SimpleNamespace(singleShot=lambda _ms, fn: queued.append(fn))
        bar._qt = lambda: (types.SimpleNamespace(QTimer=timer), None, None)

        def notify(text, level="message", whole=False):  # the real one records the notice, then updates the prompt
            sys.modules["notices"].record(text, level)
            rec.prompt.append((text, level))

        bar.notify = notify
        if fn_name == "user_warning":
            for text in texts:
                bar.user_warning(text)
        else:
            bar.user_warnings(iter(texts))
        rec.turns.append(len(rec.console))
        if between is not None:
            bar.user_message(between)
        while queued:
            before = len(rec.console)
            queued.pop(0)()
            rec.turns.append(len(rec.console) - before)
    return rec


class UserWarningsTests(unittest.TestCase):
    def test_same_report_writes_notices_and_last_prompt_as_one_call_each(self):
        before = _run("user_warning", WARNINGS)
        after = _run("user_warnings", WARNINGS)
        self.assertEqual(after.console, before.console)
        self.assertEqual(after.notices, before.notices)
        self.assertEqual(after.prompt[-1], before.prompt[-1])
        self.assertEqual(len(before.prompt), len(WARNINGS))
        self.assertEqual(len(after.prompt), 1)

    def test_report_view_writes_are_spread_over_turns(self):
        after = _run("user_warnings", WARNINGS)
        self.assertEqual(sum(after.turns), len(WARNINGS))
        self.assertLessEqual(max(after.turns), 100)
        self.assertEqual(len(after.turns), 22)

    def test_a_later_message_writes_the_rest_first(self):
        after = _run("user_warnings", WARNINGS, between="[FoamCAD] next\n")
        self.assertEqual(after.console, WARNINGS + [("message", "[FoamCAD] next\n")])

    def test_no_warnings_touch_nothing(self):
        after = _run("user_warnings", [])
        self.assertEqual((after.console, after.notices, after.prompt), ([], [], []))

    def test_one_warning_is_one_user_warning(self):
        self.assertEqual(vars(_run("user_warnings", WARNINGS[:1])), vars(_run("user_warning", WARNINGS[:1])))

    def test_report_sends_the_warnings_through_user_warnings(self):
        tree = ast.parse((_GUI / "commands.py").read_text(encoding="utf-8"))
        report = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_report")
        names = {c.func.id for c in ast.walk(report) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}
        self.assertIn("user_warnings", names)
        self.assertFalse([n for n in ast.walk(report) if isinstance(n, ast.For)], "a per-warning loop is back")


if __name__ == "__main__":
    unittest.main()
