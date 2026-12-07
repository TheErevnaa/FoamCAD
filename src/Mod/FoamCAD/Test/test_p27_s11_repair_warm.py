# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 11 lane A: BUG-3762, a legacy body's repair is warmed before the commit, on plain doubles.

The vent Pull on VentSmall (2172 faces, inherited tolerance damage and location chains) committed in 34-63 s: the
commit paid the body's one-time cold repair (`tolerance_health.repair`, 25-35 s), because the preview that had
started it was killed by Enter. Now a tool that opens on a damaged picked body starts the repair on a worker
(`preview_jobs._warm_repairs` -> `JobHost.warm_repairs` -> `task_preview._warm`), and a repair of the same body in
another process waits for that one (`tolerance_health._repairing`) and reads its cache entry instead of repairing
it again beside it.
"""
import contextlib
import importlib.util
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock
try:
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
from foamcad.cad import tolerance_health as th
from foamcad.replica import task_preview


class RepairLockTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="p3762_")
        self.env = mock.patch.dict(os.environ, {"LOCALAPPDATA": self.folder})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.entries = {}
        self.repaired = []
        for name, value in (("damaged", lambda shape: True), ("_cache_key", lambda shape: "k3762"),
                            ("_cache_get", lambda key: self.entries.get(key)),
                            ("_repaired", lambda shape, key, hurt: self.repaired.append(key) or ("cold", 1, None))):
            patcher = mock.patch.object(th, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_repair_waits_for_the_one_running_elsewhere_and_takes_its_entry(self):
        holding, release = threading.Event(), threading.Event()

        def warm_up():  # the warm-up worker: holds the body's lock while it repairs, then stores the entry
            with th._repairing("k3762"):
                holding.set()
                release.wait(30)
                self.entries["k3762"] = ("warm", 1, None)
        thread = threading.Thread(target=warm_up)
        thread.start()
        self.addCleanup(thread.join)
        self.assertTrue(holding.wait(30))
        threading.Timer(0.5, release.set).start()
        started = time.monotonic()
        self.assertEqual(th.repair(object()), ("warm", 1, None))     # was: a second cold repair beside it
        self.assertGreaterEqual(time.monotonic() - started, 0.4)
        self.assertEqual(self.repaired, [])

    def test_with_nobody_repairing_it_repairs_and_the_lock_is_free_after(self):
        self.assertEqual(th.repair(object()), ("cold", 1, None))
        self.assertEqual(self.repaired, ["k3762"])
        with th._repairing("k3762") as held:                          # released: taken again at once
            self.assertIsNotNone(held.handle)

    def test_a_holder_that_does_not_finish_is_waited_for_only_so_long(self):
        with mock.patch.object(th, "REPAIR_WAIT_S", 0.3), th._repairing("k3762"):
            done = []
            thread = threading.Thread(target=lambda: done.append(th.repair(object())))
            thread.start()
            thread.join(30)
        self.assertEqual(done, [("cold", 1, None)])

    def test_a_clean_body_takes_no_lock(self):
        with mock.patch.object(th, "damaged", lambda shape: False), \
                mock.patch("foamcad.cad.closure_health.unclosed", lambda shape: 0):
            shape = object()
            self.assertEqual(th.repair(shape), (shape, None, None))
        self.assertFalse(os.path.exists(os.path.join(th._cache_dir(), "k3762.lock")))


class WarmTaskTests(unittest.TestCase):
    def test_the_worker_repairs_the_named_part_features_only(self):
        shape = types.SimpleNamespace(isNull=lambda: False)
        objects = {"VentSmall": types.SimpleNamespace(Name="VentSmall", TypeId="Part::Feature", Shape=shape),
                   "Body": types.SimpleNamespace(Name="Body", TypeId="PartDesign::Body", Shape=shape)}
        doc = types.SimpleNamespace(getObject=objects.get)
        command = types.SimpleNamespace(command_id=task_preview.WARM_COMMAND,
                                        params={"bodies": ["VentSmall", "Body", "Gone"]})
        req = types.SimpleNamespace(task_id="t1", base_seq=7)
        warmed = []
        with mock.patch.object(th, "warm", lambda s: warmed.append(s) or True):
            report = task_preview._warm(doc, req, command, {}, time.perf_counter())
        self.assertEqual((report.status, report.committed, report.base_seq), ("done", False, 7))
        self.assertEqual(report.report["outcome"]["repaired"], ["VentSmall"])
        self.assertEqual(warmed, [shape])


class WarmOnToolOpenTests(unittest.TestCase):
    def setUp(self):
        foamapp = types.ModuleType("FoamApp")
        with patch_modules({"FoamApp": foamapp}):
            spec = importlib.util.spec_from_file_location(
                "Gui._under_test_preview_jobs_3762", Path(__file__).resolve().parents[1] / "Gui" / "preview_jobs.py")
            self.jobs = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.jobs)
        self.sent = []

    def run_warm(self, picked, damaged):
        document = types.SimpleNamespace(Name="vsmall")
        gui = types.ModuleType("FoamGui")
        gui.Selection = types.SimpleNamespace(getSelectionEx=lambda name: [types.SimpleNamespace(Object=o)
                                                                           for o in picked])
        preview = types.ModuleType("Gui.preview")
        preview.lane_enabled = lambda: True
        host = types.SimpleNamespace(warm_repairs=lambda doc, facade, names: self.sent.append(list(names)))
        job_host = types.ModuleType("Gui.job_host")
        job_host.host = lambda: host
        commands = types.ModuleType("Gui.commands")
        commands.session = lambda doc: types.SimpleNamespace(_policy=types.SimpleNamespace(extensions=()))
        stubs = {"Gui.preview": preview, "Gui.job_host": job_host, "Gui.commands": commands}
        package = sys.modules.get("Gui")  # `from . import job_host` reads the package's attribute once imported
        with patch_modules(dict(stubs, FoamGui=gui)), contextlib.ExitStack() as attributes,                 mock.patch.object(th, "damaged", lambda shape: any(shape is d for d in damaged)):
            for name, module in stubs.items():
                if package is not None:
                    attributes.enter_context(mock.patch.object(package, name[4:], module, create=True))
            self.jobs._warm_repairs(document)

    def body(self, name, type_id="Part::Feature", code=1, faces=None):
        shape = types.SimpleNamespace(isNull=lambda: False, hashCode=lambda: code)
        if faces is not None:
            shape.countElement = lambda kind: faces if kind == "Face" else 0
        return types.SimpleNamespace(Name=name, TypeId=type_id, Shape=shape)

    def test_a_big_body_is_sent_without_the_chain_scan(self):
        """BUG-4477: the first options card of a session on the pavilion paid the location-chain scan (the whole
        BRep written, 0.3 s) on the GUI thread; a big body goes to the worker, whose own scan decides."""
        pavilion, small = self.body("Pavilion", code=21, faces=2172), self.body("Box", code=22, faces=6)
        scanned = []
        with mock.patch("foamcad.cad.closure_health.unclosed", lambda shape: scanned.append(shape) or 0):
            self.run_warm([pavilion, small], [])
        self.assertEqual(self.sent, [["Pavilion"]])
        self.assertEqual(scanned, [small.Shape])                       # only the small one was scanned here

    def test_a_picked_damaged_body_is_sent_once_per_state(self):
        vent, clean = self.body("VentSmall"), self.body("Box", code=2)
        self.run_warm([vent, vent, clean], [vent.Shape])
        self.assertEqual(self.sent, [["VentSmall"]])
        self.run_warm([vent], [vent.Shape])                         # the same body state: not again
        self.assertEqual(self.sent, [["VentSmall"]])
        changed = self.body("VentSmall", code=3)                       # a new state of it (an edit committed)
        self.run_warm([changed], [changed.Shape])
        self.assertEqual(self.sent, [["VentSmall"], ["VentSmall"]])

    def test_a_body_with_only_location_chains_is_sent_too(self):
        """BUG-4366: no tolerance damage, but long location chains: `repair` re-closes it, so it is warmed."""
        chained, clean = self.body("Chained", code=11), self.body("Box", code=12)
        with mock.patch("foamcad.cad.closure_health.unclosed", lambda shape: 3 if shape is chained.Shape else 0):
            self.run_warm([chained, clean], [])
        self.assertEqual(self.sent, [["Chained"]])                     # was: [], the commit paid the re-close

    def test_nothing_is_sent_for_clean_or_parametric_bodies(self):
        feature = self.body("Pad", type_id="PartDesign::Pad")
        self.run_warm([self.body("Box"), feature], [feature.Shape])
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
