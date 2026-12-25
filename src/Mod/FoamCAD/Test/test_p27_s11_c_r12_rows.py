# SPDX-License-Identifier: LGPL-2.1-or-later
"""STEP 11 lane C run 12: BUG-4444 (the call-tip checks read the popup after a fixed wait) and BUG-4445 (run_checks
ran session 2 of the r10 recovery pair alone, and the lane C live checks returned 0 with [FAIL] markers).
Plain CPython: the check scripts are read from the sources and their helpers run on stubs.
"""
import ast
import os
import re
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

try:
    from _module_stubs import patch_modules
except ImportError:
    from Test._module_stubs import patch_modules

MODULE = Path(__file__).resolve().parents[1]
TEST = MODULE / "Test"
sys.path.insert(0, str(MODULE / "Distribution"))
with mock.patch.dict(os.environ):  # BUG-2452: run_checks sets FOAMCAD_VERIFY_INCREMENTAL as it imports
    import run_checks  # noqa: E402

LANE_C_CHECKS = sorted(TEST.glob("p27s11c_*_check.py"))
CALLTIP_CHECKS = ("p27s11c_r10_calltips_check.py", "p27s11c_r11_quit_restore_check.py")
_SESSION = re.compile(r"session (\d+) of (\d+)")


def _docstring(path):
    return ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or ""


def _fake_qt():
    """A PySide6 stand-in whose processEvents counts its calls."""
    widgets = types.SimpleNamespace(QApplication=types.SimpleNamespace(calls=0))

    def process_events():
        widgets.QApplication.calls += 1
    widgets.QApplication.processEvents = process_events
    package = types.ModuleType("PySide6")
    package.QtWidgets = widgets
    return package, widgets


def _load(path, stubs):
    """Exec *path* up to its last top-level def, replace the named functions with *stubs*, then run its tail.

    Returns (namespace, exit code of the tail's sys.exit, or None when it did not exit)."""
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text)
    last_def = max(i for i, node in enumerate(tree.body) if isinstance(node, ast.FunctionDef))
    namespace = {"__name__": path.stem, "__file__": str(path)}
    exec(compile(ast.Module(body=tree.body[:last_def + 1], type_ignores=[]), str(path), "exec"), namespace)
    for name, factory in stubs.items():
        namespace[name] = factory(namespace)
    try:
        exec(compile(ast.Module(body=tree.body[last_def + 1:], type_ignores=[]), str(path), "exec"), namespace)
    except SystemExit as exc:
        return namespace, exc.code
    return namespace, None


def _work_functions(path):
    """The functions the check's main runs: main itself when it does the work, else the module functions it calls."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    defs = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    called = {n.func.id for n in ast.walk(defs["main"]) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    helpers = sorted(called & set(defs) - {"check", "pump", "pump_until"})
    return helpers or ["main"]


class Bug4445SessionPairs(unittest.TestCase):
    def test_lane_c_checks_found(self):
        names = [p.name for p in LANE_C_CHECKS]
        for expected in ("p27s11c_r10_recovery_seed_check.py", "p27s11c_r10_recovery_offer_check.py") + CALLTIP_CHECKS:
            self.assertIn(expected, names)

    def test_r10_recovery_pair_is_skipped_by_design_alike(self):
        for name in ("p27s11c_r10_recovery_seed_check.py", "p27s11c_r10_recovery_offer_check.py"):
            reason = run_checks.gui_only_reason(name, TEST / name)
            self.assertIsNotNone(reason, name)
            self.assertIn("gui_evidence.py --script Test/%s" % name, reason)

    def test_every_session_pair_is_classified_alike(self):
        """Any check that calls itself session N of M names its partner; run_checks must treat both the same."""
        pairs = 0
        for path in sorted(TEST.glob("*_check.py")):
            doc = _docstring(path)
            if not _SESSION.search(doc):
                continue
            mine = run_checks.gui_only_reason(path.name, path) is not None
            for partner in set(re.findall(r"\b(\w+_check\.py)\b", doc)) - {path.name}:
                if (TEST / partner).is_file():
                    pairs += 1
                    self.assertEqual(mine, run_checks.gui_only_reason(partner, TEST / partner) is not None,
                                     "%s and %s are classified differently" % (path.name, partner))
        self.assertGreaterEqual(pairs, 2)

    def test_every_lane_c_live_check_is_skipped_by_run_checks(self):
        for path in LANE_C_CHECKS:
            self.assertIsNotNone(run_checks.gui_only_reason(path.name, path), path.name)

    def test_exit_code_matches_the_markers(self):
        """Each lane C check exits 1 when it printed a [FAIL] marker and 0 when it printed only [PASS]."""
        for path in LANE_C_CHECKS:
            work = _work_functions(path)
            for ok, expected in ((True, 0), (False, 1)):
                def stub(namespace, ok=ok):
                    def run(*_args, **_kwargs):
                        namespace["check"]("stubbed step", ok)
                        return set()  # r11's bug_4441 hands its document set to bug_4442
                    return run
                with mock.patch("builtins.print"):
                    _namespace, code = _load(path, {name: stub for name in work})
                self.assertEqual(code, expected, "%s with %s check: exit %r" % (path.name, ok, code))

    def test_offer_check_fails_fast_without_the_seed(self):
        """Session 2 alone says that session 1 has not run instead of waiting 90 s for an offer that cannot come."""
        text = (TEST / "p27s11c_r10_recovery_offer_check.py").read_text(encoding="utf-8")
        main = text[text.index("def main"):]
        self.assertLess(main.index("recovery_store().pending()"), main.index("pump_until(lambda: offered()"))
        self.assertIn("run session 1 first", main)


class Bug4444CallTipWait(unittest.TestCase):
    def _pump_until(self, path):
        package, widgets = _fake_qt()
        with patch_modules({"PySide6": package}), mock.patch("builtins.print"):
            namespace, _code = _load(path, {name: (lambda _ns: (lambda *a, **k: None))
                                            for name in _work_functions(path)})
        return namespace, package, widgets

    def test_waits_on_the_popup_state_not_a_fixed_time(self):
        for name in CALLTIP_CHECKS:
            text = (TEST / name).read_text(encoding="utf-8")
            for match in re.finditer(r"QTest\.keyClicks\(console, [^)]*\)", text):
                after = text[match.end():]
                read = after.index("shown = tips_list()") if "shown = tips_list()" in after else after.index(
                    "tips = tips_list()")
                between = after[:read]
                self.assertIn("pump_until(", between, name)
                self.assertRegex(between, r"isVisible\(\) and tips_list\(\)\.count\(\) > 0", name)
                self.assertNotRegex(between, r"\bpump\(\d", name)

    def test_pump_until_returns_as_soon_as_the_state_is_reached(self):
        for name in CALLTIP_CHECKS:
            namespace, package, widgets = self._pump_until(TEST / name)
            state = {"n": 0}

            def shown_after_three():
                state["n"] += 1
                return state["n"] >= 3
            started = time.time()
            with patch_modules({"PySide6": package}):
                self.assertTrue(namespace["pump_until"](shown_after_three, namespace["TIPS_TIMEOUT"]))
            self.assertLess(time.time() - started, 1.0, name)
            self.assertEqual(widgets.QApplication.calls, 3, name)

    def test_pump_until_is_bounded(self):
        for name in CALLTIP_CHECKS:
            namespace, package, _widgets = self._pump_until(TEST / name)
            started = time.time()
            with patch_modules({"PySide6": package}):
                self.assertFalse(namespace["pump_until"](lambda: False, 0.2))
            self.assertLess(time.time() - started, 2.0, name)
            self.assertGreaterEqual(namespace["TIPS_TIMEOUT"], 5.0, name)


if __name__ == "__main__":
    unittest.main()
