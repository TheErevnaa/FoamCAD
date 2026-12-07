# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4453: the BUG-415 live check waited on the sliced-checkpoint counters, which a worker-replica checkpoint never
moves, so its completion was never seen (QRUN-20261201, QRUN-20261203-ERE3). The check now waits for the recovery
store's completion report (``autosave._report``), which every route ends in. Plain CPython, FoamCAD stubbed."""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib
import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

_MODULE_DIR = Path(__file__).resolve().parents[1]
if str(_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULE_DIR))

import Gui  # noqa: E402 - package imported once, outside the patched modules

_CHECK = _MODULE_DIR / "Test" / "bug415_autosave_timing_gui_check.py"


def _load_check():
    spec = importlib.util.spec_from_file_location("bug415_check_under_test", _CHECK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # not the run name: main() does not run
    return module


class _Document:
    Name = "Airliner"

    def isModified(self):
        return True


class WorkerRouteCompletionTests(unittest.TestCase):
    def setUp(self):
        self.foamcad = types.ModuleType("FoamApp")
        self.foamcad.ParamGet = lambda _path: types.SimpleNamespace(GetBool=lambda _n, d: d, GetInt=lambda _n, d: d)
        self.document = _Document()
        self.foamcad.listDocuments = lambda: {"Airliner": self.document}
        self.foamcad.Console = types.SimpleNamespace(PrintError=lambda _m: None, PrintWarning=lambda _m: None,
                                                     PrintLog=lambda _m: None)
        patch_modules({"FoamApp": self.foamcad, "FoamGui": types.ModuleType("FoamGui")}).start()
        self.addCleanup(patch.stopall)
        patch.dict(os.environ).start()
        os.environ.pop("FOAMCAD_AUTOSAVE_SLICED", None)  # the default: sliced on, as on ERE-3 ("sliced=True")
        sys.modules.pop("Gui.autosave", None)
        self.autosave = importlib.import_module("Gui.autosave")
        self.autosave._JOB[0] = None
        self.autosave._LAST.clear()
        self.autosave._ABORT_STREAK.clear()
        self.autosave.reset_sliced_stats()
        patch.object(self.autosave, "_single_shot", lambda ms, fn: None).start()
        store = types.SimpleNamespace(worker_busy=lambda document: False)
        patch.object(self.autosave, "recovery_store", lambda: store).start()
        # the worker replica route: save_driver takes the checkpoint and reports through on_done later
        self.pending = []
        driver = types.SimpleNamespace(jobs={}, checkpoint=lambda store, doc, on_done: (
            driver.jobs.__setitem__(doc.Name, "job"), self.pending.append(on_done), True)[-1])
        self.driver = driver
        save_driver = types.ModuleType("Gui.save_driver")
        save_driver.enabled = lambda: True
        save_driver.driver = lambda: driver
        save_driver._DRIVER = [driver]
        patch_modules({"Gui.save_driver": save_driver}).start()
        patch.object(Gui, "save_driver", save_driver, create=True).start()
        self.check = _load_check()

    def test_the_worker_route_never_moves_the_sliced_counters(self):
        before = self.autosave.sliced_stats()
        self.assertEqual(self.autosave.checkpoint_modified_documents(), 1)
        self.assertEqual(self.check.route(self.autosave, "Airliner"), "worker")
        self.pending[0]("record", None)  # the worker finished
        after = self.autosave.sliced_stats()
        for key in ("started", "done", "failed", "aborted", "sync_fallbacks"):
            self.assertEqual(after[key], before[key], key)  # what the old script waited on

    def test_the_check_sees_the_worker_completion(self):
        reports, restore = self.check.watch_reports(self.autosave)
        try:
            t0 = self.check.time.perf_counter()
            self.assertEqual(self.autosave.checkpoint_modified_documents(), 1)
            self.assertIsNone(self.check.finished(reports, "Airliner", t0))  # not yet
            record = types.SimpleNamespace(file="Airliner-1.FCStd", size=8_000_000)
            self.pending[0](record, None)
            report = self.check.finished(reports, "Airliner", t0)
        finally:
            restore()
        self.assertIsNotNone(report)
        self.assertIs(report["record"], record)
        self.assertIsNone(report["error"])
        self.assertNotIn("wrapper", self.autosave._report.__name__)  # restored

    def test_the_original_report_still_runs(self):
        seen = []
        patch.object(self.autosave, "_report", lambda d, r, e: seen.append((d.Name, r, e))).start()
        reports, restore = self.check.watch_reports(self.autosave)
        self.autosave.checkpoint_modified_documents()
        self.pending[0](None, RuntimeError("disk full"))
        restore()
        self.assertEqual(seen[0][0], "Airliner")
        self.assertIsInstance(reports[0]["error"], RuntimeError)

    def test_an_old_or_other_report_is_not_this_checkpoint(self):
        reports = [{"document": "Airliner", "at": 1.0}, {"document": "Other", "at": 5.0}]
        self.assertIsNone(self.check.finished(reports, "Airliner", 2.0))
        self.assertEqual(self.check.finished(reports + [{"document": "Airliner", "at": 3.0}], "Airliner", 2.0)["at"], 3.0)


class CheckScriptTests(unittest.TestCase):
    def test_no_wait_on_the_sliced_counters_and_failures_set_the_exit_code(self):
        source = _CHECK.read_text(encoding="utf-8")
        code = source.split('"""', 2)[2]  # past the docstring
        self.assertNotIn("sliced_stats", code)
        self.assertIn("until=lambda: finished(reports, doc.Name, t0) is not None", code)
        self.assertIn("sys.exit(1 if FAILED else 0)", code)
        self.assertIn('__name__ in ("__main__", "bug415_autosave_timing_gui_check")', code)

    def test_run_checks_leaves_it_to_a_live_session(self):
        self.assertTrue(_CHECK.name.endswith("_gui_check.py"))
        self.assertIn("gui_evidence.py --script Test/bug415_autosave_timing_gui_check.py",
                      _CHECK.read_text(encoding="utf-8"))

    def test_listed_for_the_build(self):
        cmake = (_MODULE_DIR / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("Test/bug415_autosave_timing_gui_check.py", cmake)
        self.assertIn("Test/test_bug4453_autosave_check_completion.py", cmake)


if __name__ == "__main__":
    unittest.main()
