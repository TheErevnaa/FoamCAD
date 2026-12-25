# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 step 11 lane A run 13: Q-A8 (BUG-3762/2372), a legacy body's cold repair starts when the document opens.

The tool-open warm-up (BUG-3762) started the 23-26 s repair of a 2172-face legacy body only when Pull opened, so a
commit within ~25 s of opening the tool still waited for it. Now the job host's warmer, when it gives an opened
document its scheduler, names the document's Part::Feature bodies to the same worker warm task
(`preview_jobs.warm_on_open` -> `JobHost.warm_repairs(limit=CACHE_KEEP)` -> `task_preview._warm`), off the GUI thread.
The warm task must not take the preview-warmed worker: it did, and a first preview waited for the whole repair.
"""
import contextlib
import importlib.util
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
from test_prime_preview import executor  # noqa: E402

from foamcad.cad import tolerance_health as th  # noqa: E402
from foamcad.replica import task_preview  # noqa: E402

PREVIEW = types.SimpleNamespace(kind="preview", command=types.SimpleNamespace(command_id="DIRECT.PULL.PLANAR"),
                                task_id="p")


def warm_task():
    return types.SimpleNamespace(kind="preview", command=types.SimpleNamespace(command_id=task_preview.WARM_COMMAND),
                                 task_id="w")


class WarmOnOpenTests(unittest.TestCase):
    def setUp(self):
        foamapp = types.ModuleType("FoamApp")
        foamapp.Console = types.SimpleNamespace(PrintLog=lambda text: self.logged.append(text))
        self.logged, self.sent = [], []
        self.foamapp = foamapp
        with patch_modules({"FoamApp": foamapp}):
            spec = importlib.util.spec_from_file_location(
                "Gui._under_test_preview_jobs_qa8", Path(__file__).resolve().parents[1] / "Gui" / "preview_jobs.py")
            self.jobs = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.jobs)

    def open(self, objects, lane=True, extensions=(), host=None):
        document = types.SimpleNamespace(Name="vsmall", Objects=objects,
                                         getObject={o.Name: o for o in objects}.get)
        facade = types.SimpleNamespace(_policy=types.SimpleNamespace(extensions=extensions))
        preview = types.ModuleType("Gui.preview")
        preview.lane_enabled = lambda: lane
        host = host or types.SimpleNamespace(
            warm_repairs=lambda doc, fac, names, limit=None: self.sent.append((list(names), limit)) or "receipt")
        job_host = types.ModuleType("Gui.job_host")
        job_host.host = lambda: host
        stubs = {"Gui.preview": preview, "Gui.job_host": job_host}
        package = sys.modules.get("Gui")
        with patch_modules(dict(stubs, FoamApp=self.foamapp)), contextlib.ExitStack() as attributes:
            for name, module in stubs.items():
                if package is not None:
                    attributes.enter_context(mock.patch.object(package, name[4:], module, create=True))
            return self.jobs.warm_on_open(document, facade)

    def body(self, name, type_id="Part::Feature", null=False):
        shape = types.SimpleNamespace(isNull=lambda: null, hashCode=lambda: 7)
        return types.SimpleNamespace(Name=name, TypeId=type_id, Shape=shape)

    def test_every_legacy_body_is_named_unchecked_with_the_cache_limit(self):
        objects = [self.body("VentSmall"), self.body("Pad", "PartDesign::Pad"), self.body("Empty", null=True),
                   types.SimpleNamespace(Name="Sketch", TypeId="Sketcher::SketchObject"), self.body("Roof")]
        with mock.patch.object(th, "damaged", side_effect=AssertionError("checked on the GUI thread")):
            self.assertEqual(self.open(objects), "receipt")
        self.assertEqual(self.sent, [(["VentSmall", "Roof"], th.CACHE_KEEP)])
        # BUG-5098: a tool opened on the body in repair does not send it again; one still waiting is sent on its own
        self.assertEqual(self.jobs._WARMED, {("vsmall", "VentSmall", 7)})

    def test_nothing_is_sent_without_the_lane_with_extensions_or_without_bodies(self):
        self.assertIsNone(self.open([self.body("VentSmall")], lane=False))
        self.assertIsNone(self.open([self.body("VentSmall")], extensions=("x",)))
        self.assertIsNone(self.open([self.body("Pad", "PartDesign::Pad")]))
        self.assertEqual(self.sent, [])

    def test_a_failing_host_never_reaches_the_warmer(self):
        def boom(*_a, **_k):
            raise RuntimeError("no pool")
        self.assertIsNone(self.open([self.body("VentSmall")], host=types.SimpleNamespace(warm_repairs=boom)))
        self.assertTrue(any("not repaired at open" in line for line in self.logged))


class WarmLimitTests(unittest.TestCase):
    def test_the_worker_stops_after_limit_repairs(self):
        shapes = {n: types.SimpleNamespace(isNull=lambda: False) for n in ("A", "B", "C", "D")}
        objects = {n: types.SimpleNamespace(Name=n, TypeId="Part::Feature", Shape=s) for n, s in shapes.items()}
        doc = types.SimpleNamespace(getObject=objects.get)
        command = types.SimpleNamespace(command_id=task_preview.WARM_COMMAND,
                                        params={"bodies": ["A", "B", "C", "D"], "limit": 2})
        req = types.SimpleNamespace(task_id="t1", base_seq=3)
        warmed = []
        clean = shapes["B"]
        with mock.patch.object(th, "warm", lambda s: warmed.append(s) or s is not clean):
            report = task_preview._warm(doc, req, command, {}, time.perf_counter())
        self.assertEqual(report.report["outcome"]["repaired"], ["A", "C"])     # B was clean; D never reached
        self.assertEqual(warmed, [shapes["A"], shapes["B"], shapes["C"]])
        self.assertEqual((report.status, report.committed), ("done", False))


class WarmSlotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_the_warm_task_leaves_the_preview_warmed_worker_for_the_first_preview(self):
        ex = executor(self.tmp.name)
        ex.preview_slots[:] = ["p0"]                       # p0 served the priming; both hold the document's copy
        for name in ("p0", "p1"):
            ex.master.replicas[name].acked_seq = 4
        ex._sync_slot = lambda name, allow_snapshot=True: None
        ex.make_request = lambda task, plan, threads: ("request", task.task_id)
        warm = warm_task()
        self.assertTrue(ex.can_start(warm))
        ex.start(warm, 1)
        self.assertEqual(warm.handle, "p1")                # was p0: the only warmed worker
        self.assertEqual(ex.preview_slots, ["p0"])         # and p1 is not marked as a preview worker
        self.assertTrue(ex.can_start(PREVIEW))             # was False: the preview waited for the whole repair
        self.assertEqual(ex._free_slot(PREVIEW), "p0")

    def test_with_every_worker_preview_warmed_the_warm_task_still_starts(self):
        ex = executor(self.tmp.name)
        ex.preview_slots[:] = ["p0", "p1"]
        for name in ("p0", "p1"):
            ex.master.replicas[name].acked_seq = 4
        ex._sync_slot = lambda name, allow_snapshot=True: None
        ex.make_request = lambda task, plan, threads: ("request", task.task_id)
        warm = warm_task()
        ex.start(warm, 1)
        self.assertIn(warm.handle, ("p0", "p1"))
        self.assertEqual(sorted(ex.preview_slots), ["p0", "p1"])
        self.assertTrue(ex.can_start(PREVIEW))             # the other warmed worker


if __name__ == "__main__":
    unittest.main()
