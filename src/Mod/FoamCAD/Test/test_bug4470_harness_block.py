# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4470: the bug1483 save checks compare documents with changeset_canon on the GUI thread (Shape.Area of every
object, ~95 s on the pavilion), and the hang watcher dumped those blocks as product hangs (hang-16920-...095055,
hang-30256-...095501/095852/100222). `Gui/stall_monitor.harness_block` now marks a check's own deliberate work: the
out-of-process watcher skips the dump while the beat's harness file names a deadline ahead, the in-process monitor
files the time under origin ``harness:<label>`` (exempt) and records no hang, and changeset_canon.canon runs inside
one whenever the GUI's stall monitor is loaded. Plain CPython; no Qt, no FoamApp."""
import json
import os
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.dirname(_HERE), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import changeset_canon  # noqa: E402
from _module_stubs import patch_modules  # noqa: E402
from Gui import native_stacks, stall_monitor  # noqa: E402


class WatcherPause(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.beat = os.path.join(self.tmp.name, "beat")
        open(self.beat, "w").close()
        old = time.time() - 100.0
        os.utime(self.beat, (old, old))         # a GUI thread silent for 100 s

    def harness(self, until):
        with open(self.beat + native_stacks.HARNESS_SUFFIX, "w", encoding="utf-8") as handle:
            json.dump({"until": until, "label": "changeset_canon"}, handle)

    def test_harness_paused(self):
        now = time.time()
        self.assertFalse(native_stacks.harness_paused(self.beat, now))
        self.harness(now + 60)
        self.assertTrue(native_stacks.harness_paused(self.beat, now))
        self.harness(now - 1)                   # a harness that died inside its block stops hiding hangs
        self.assertFalse(native_stacks.harness_paused(self.beat, now))
        with open(self.beat + native_stacks.HARNESS_SUFFIX, "w") as handle:
            handle.write("not json")
        self.assertFalse(native_stacks.harness_paused(self.beat, now))

    def watch_episodes(self):
        episodes, polls = [], [0]

        def alive(pid, target):
            polls[0] += 1
            return polls[0] <= 3

        with mock.patch.object(native_stacks, "_hold", lambda pid: None), \
                mock.patch.object(native_stacks, "_alive", alive), \
                mock.patch.object(native_stacks, "_episode", lambda *a: episodes.append(a)), \
                mock.patch.object(native_stacks.time, "sleep", lambda s: None):
            native_stacks.watch(os.getpid(), self.beat, os.path.join(self.tmp.name, "out.txt"), 5.0)
        return episodes

    def test_the_watcher_dumps_a_hang_but_not_a_harness_block(self):
        self.assertEqual(len(self.watch_episodes()), 1)      # red without the pause: the old behaviour stays
        self.harness(time.time() + 60)
        self.assertEqual(self.watch_episodes(), [])

    def test_both_modules_name_the_same_file(self):
        self.assertEqual(native_stacks.HARNESS_SUFFIX, stall_monitor.HARNESS_SUFFIX)


class HarnessBlock(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.beat = os.path.join(self.tmp.name, "beat")
        open(self.beat, "w").close()
        old = time.time() - 50.0
        os.utime(self.beat, (old, old))
        self.monitor = stall_monitor.StallMonitor(100.0, stacks=False, hang_ms=1000.0)
        patcher = mock.patch.dict(stall_monitor._SHARED, {"beat": self.beat})
        patcher.start()
        self.addCleanup(patcher.stop)
        active = mock.patch.object(stall_monitor, "_ACTIVE", self.monitor)
        active.start()
        self.addCleanup(active.stop)

    def test_marks_the_watcher_and_the_monitor_then_cleans_up(self):
        marker = self.beat + stall_monitor.HARNESS_SUFFIX
        with stall_monitor.harness_block("changeset_canon", max_s=30):
            with open(marker, encoding="utf-8") as handle:
                data = json.load(handle)
            self.assertEqual(data["label"], "changeset_canon")
            self.assertAlmostEqual(data["until"], time.time() + 30, delta=5)
            self.assertTrue(native_stacks.harness_paused(self.beat, time.time()))
            # the in-process monitor: a hang check inside the block records nothing
            self.monitor._beat = self.monitor._clock() - 5.0
            self.assertIsNone(self.monitor.check_hang(self.monitor._clock()))
        self.assertFalse(os.path.exists(marker))
        self.assertGreater(os.path.getmtime(self.beat), time.time() - 5)   # touched on the way out
        span = self.monitor.spans[-1]
        self.assertEqual((span["stage"], span["owner"]), ("harness", "harness:changeset_canon"))
        # outside a block the same late beat is a hang
        self.assertIsNotNone(self.monitor.check_hang(self.monitor._clock()))

    def test_an_exception_inside_still_cleans_up(self):
        with self.assertRaises(ValueError):
            with stall_monitor.harness_block("x"):
                raise ValueError("boom")
        self.assertFalse(os.path.exists(self.beat + stall_monitor.HARNESS_SUFFIX))
        self.assertEqual(self.monitor._open.get(__import__("threading").get_ident()), [])

    def test_without_a_watcher_it_only_marks_the_stage(self):
        with mock.patch.dict(stall_monitor._SHARED, {"beat": None}):
            with stall_monitor.harness_block("x"):
                pass
        self.assertEqual(self.monitor.spans[-1]["owner"], "harness:x")

    def test_a_harness_stall_has_an_exempt_origin(self):
        origin = stall_monitor.classify_origin("", [{"stage": "harness", "owner": "harness:changeset_canon"}])
        self.assertEqual(origin, "harness:changeset_canon")
        self.assertIn(stall_monitor.origin_class(origin), stall_monitor.EXEMPT_ORIGINS)


class CanonRunsAsHarness(unittest.TestCase):
    class Doc:
        Objects = ()

    def test_canon_inside_a_harness_block_when_the_monitor_is_loaded(self):
        seen = []

        class Block:
            def __init__(self, label):
                seen.append(("enter", label))

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                seen.append(("exit",))
                return False

        fake = types.ModuleType("Gui.stall_monitor")
        fake.harness_block = Block
        with patch_modules({"Gui.stall_monitor": fake}):
            self.assertEqual(changeset_canon.canon(self.Doc())["objects"], [])
        self.assertEqual(seen, [("enter", "changeset_canon"), ("exit",)])

    def test_canon_without_the_gui_monitor(self):
        with patch_modules({"Gui.stall_monitor": None}):
            self.assertEqual(changeset_canon.canon(self.Doc())["objects"], [])

    def test_listed(self):
        with open(os.path.join(os.path.dirname(_HERE), "CMakeLists.txt"), encoding="utf-8") as handle:
            cmake = handle.read()
        self.assertIn("Test/test_bug4470_harness_block.py", cmake)


if __name__ == "__main__":
    unittest.main()
