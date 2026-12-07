# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-B: the pure parts of Distribution/gui_slot.py (plain CPython; no GUI, no build)."""

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE / "Distribution"))

import gui_slot as g  # noqa: E402


class TokenAndArgs(unittest.TestCase):
    def test_token_round_trip_matches_shell_format(self):
        self.assertEqual(g.make_token("p24-b", 12, 345), "p24-b 12 345")
        self.assertEqual(g.parse_token("p24-b 12 345\n"), ("p24-b", 12, 345))
        for bad in (None, "", "lane 12", "lane x 3", "a b c d"):
            self.assertIsNone(g.parse_token(bad))

    def test_split_args(self):
        lane, opts, rest = g.split_args(["b", "--exclusive", "--runtime", "p24-b", "--script", "x.py"])
        self.assertEqual((lane, opts, rest), ("b", {"exclusive": True, "runtime": "p24-b"}, ["--script", "x.py"]))
        lane, opts, rest = g.split_args(["b", "--headless", "--", "--filter", "pull"])
        self.assertEqual((opts, rest), ({"headless": True}, ["--filter", "pull"]))
        # own flags only straight after the lane: later ones belong to the passthrough
        self.assertEqual(g.split_args(["b", "--script", "s", "--exclusive"])[2], ["--script", "s", "--exclusive"])
        self.assertEqual(g.split_args(["--status"])[1], {"status": True})
        with self.assertRaises(SystemExit):
            g.split_args(["b", "--runtime"])

    def test_default_timeout(self):
        # BUG-3273: the default is gui_evidence's own (900 s), so a slow check is not recorded as a hang at 270 s
        self.assertEqual(g.DEFAULT_TIMEOUT_S, 900)
        self.assertEqual(g.with_default_timeout(["--script", "a"]), ["--timeout", "900", "--script", "a"])
        self.assertEqual(g.with_default_timeout(["--timeout", "600"]), ["--timeout", "600"])
        self.assertEqual(g.with_default_timeout(["--timeout=90"]), ["--timeout=90"])
        self.assertEqual(g.timeout_of(["--timeout", "600"]), 600)
        self.assertEqual(g.timeout_of(["--timeout=90"]), 90)
        self.assertEqual(g.timeout_of([]), 900)


    def test_missing_cmd_script_is_named(self):
        """BUG-3240: FoamCADCmd exits 0 on a path that does not exist; gui_slot --cmd refuses it first."""
        self.assertEqual(g.missing_script([r"Test\$c"], MODULE), r"Test\$c")
        self.assertEqual(g.missing_script(["Test/no_such_check.py", "out"], MODULE), "Test/no_such_check.py")
        self.assertIsNone(g.missing_script(["Test/test_gui_slot.py", "out"], MODULE))
        self.assertIsNone(g.missing_script([str(Path(__file__).resolve())], "elsewhere"))
        self.assertIsNone(g.missing_script(["--version"], MODULE))


class Runtime(unittest.TestCase):
    def test_resolve(self):
        wt, main = Path("F:/w"), Path("D:/m")
        base = g.resolve_runtime("baseline", wt, main)
        self.assertEqual(base["kind"], "baseline")
        self.assertEqual(base["home"], main / "build" / "release")
        for name in ("b", "B", "p24-b"):
            rt = g.resolve_runtime(name, wt, main)
            self.assertEqual(rt["worktree"], wt / "p24-b")
            self.assertEqual(rt["home"], wt / "runtime" / "p24-b")
            self.assertEqual(rt["module_src"], wt / "p24-b" / "src" / "Mod" / "FoamCAD")
            self.assertEqual(rt["build"], main / "build" / "release")

    def test_cmake_copy_list(self):
        text = """
set(FoamCAD_Core_SRCS
    foamcad/__init__.py   # trailing comment
    foamcad/a.py
)
set(FoamCAD_Gui_SRCS
    Gui/x.py
)
set(FoamCAD_Root_SRCS Init.py InitGui.py)
set(FoamCAD_FemIcon_NAMES
    FEM_A.svg
)
set(FoamCAD_FemIcon_SRCS)
set(FoamCAD_All_SRCS
    ${FoamCAD_Core_SRCS}
    ${FoamCAD_Root_SRCS}
)
if(FOAMCAD_BUILD_GUI)
    list(APPEND FoamCAD_All_SRCS ${FoamCAD_Gui_SRCS})
endif()
"""
        self.assertEqual(g.cmake_copy_list(text), ["Gui/x.py", "Init.py", "InitGui.py", "Resources/fem-icons/FEM_A.svg",
                                                   "foamcad/__init__.py", "foamcad/a.py"])
        self.assertNotIn("Gui/x.py", g.cmake_copy_list(text, gui=False))

    def test_cmake_copy_list_of_this_module(self):
        files = g.cmake_copy_list((MODULE / "CMakeLists.txt").read_text(encoding="utf-8"))
        for rel in ("foamcad/__init__.py", "Gui/ribbon_spec.py", "Init.py", "Distribution/gui_evidence.py",
                    "Test/nonfacade/ledger.csv"):
            self.assertIn(rel, files)
        self.assertTrue(any(f.startswith("Resources/fem-icons/") for f in files))
        self.assertFalse([f for f in files if "${" in f or f.startswith("/")])

    def test_sync_plan(self):
        copy, delete = g.sync_plan({"a": (1, 1), "b": (2, 2), "c": (3, 3)}, {"a": (1, 1), "b": (2, 9), "d": (4, 4)})
        self.assertEqual((copy, delete), (["b", "c"], ["d"]))

    def test_bin_filter(self):
        for keep in ("FoamCAD.exe", "FoamCADCmd.exe", "FoamCADGui.dll", "FoamApp.pyd", "branding.xml"):
            self.assertTrue(g.is_bin_file(keep), keep)
        for skip in ("FoamCADApp.dll.stale-zombie-3", "Part_tests_run.exe", "launch.log", "test.FCStd", "gtest.lib"):
            self.assertFalse(g.is_bin_file(skip), skip)


class Staleness(unittest.TestCase):
    NOW = 1_000_000.0

    def test_own_holder(self):
        holder = {"pid": 7, "state": "running", "session_started": self.NOW - 100, "timeout": 300}
        self.assertIsNone(g.stale_reason(holder, None, self.NOW, lambda _: True))
        self.assertIn("gone", g.stale_reason(holder, None, self.NOW, lambda _: False))
        old = dict(holder, session_started=self.NOW - 300 - g.CAP_GRACE_S - 1)
        self.assertIn("over its cap", g.stale_reason(old, None, self.NOW, lambda _: True))
        waiting = {"pid": 7, "state": "waiting", "taken": self.NOW - 3000}
        self.assertIsNone(g.stale_reason(waiting, None, self.NOW, lambda _: True))
        # holder stopped while its gui_evidence session still runs: not stale until the session ends or hits the cap
        orphaned = dict(holder, child={"pid": 8, "created": 1})
        self.assertIsNone(g.stale_reason(orphaned, None, self.NOW, lambda i: i["pid"] == 8))
        self.assertIn("gone", g.stale_reason(orphaned, None, self.NOW, lambda i: False))
        over = dict(orphaned, session_started=self.NOW - 300 - g.CAP_GRACE_S - 1)
        self.assertIn("over its cap", g.stale_reason(over, None, self.NOW, lambda i: i["pid"] == 8))

    def test_shell_holder(self):
        young = ("lane", 5, int(self.NOW) - 60)
        old = ("lane", 5, int(self.NOW) - g.SH_CAP_S - 1)
        self.assertIsNone(g.stale_reason(None, young, self.NOW, lambda _: True))
        self.assertIsNone(g.stale_reason(None, old, self.NOW, lambda _: True))
        self.assertIn("gone", g.stale_reason(None, young, self.NOW, lambda _: False))
        self.assertIsNone(g.stale_reason(None, young, self.NOW, lambda _: None))
        self.assertIn("cannot be checked", g.stale_reason(None, old, self.NOW, lambda _: None))

    def test_shell_runner_lanes(self):
        procs = [{"cmd": '"C:\\Git\\usr\\bin\\bash.exe" /d/x/preflight/gui_slot.sh p24-w0-d --script "F:\\a b.py"'},
                 {"cmd": "python gui_slot.py b --script x"}, {"cmd": None}]
        self.assertEqual(g.shell_runner_lanes(procs), {"p24-w0-d"})
        alive = g.make_alive(lambda: procs)
        self.assertTrue(alive(("p24-w0-d", 1, 2)))
        self.assertFalse(alive(("p24-W0A-q1", 1, 2)))
        self.assertIsNone(g.make_alive(lambda: [])(("x", 1, 2)))

    def test_queue_summary(self):
        q = g.summarise_queue([{"queued_s": 0}, {"queued_s": 30}, {"queued_s": 10}, {"event": "x"}])
        self.assertEqual(q, {"runs": 3, "max_queued_s": 30, "median_queued_s": 10, "total_queued_s": 40})
        self.assertEqual(g.summarise_queue([]), {"runs": 0})

    def test_find_orphans(self):
        procs = [{"pid": 1, "ppid": 0, "name": "python.exe", "cmd": "gui_slot.py"},
                 {"pid": 2, "ppid": 1, "name": "python.exe", "cmd": "gui_evidence.py"},
                 {"pid": 3, "ppid": 2, "name": "FoamCAD.exe", "cmd": "FoamCAD.exe -M C:\\T\\foamcad-gui-x\\d"},
                 {"pid": 4, "ppid": 99, "name": "FoamCAD.exe", "cmd": "FoamCAD.exe -M C:\\T\\foamcad-gui-y\\d"},
                 {"pid": 5, "ppid": 0, "name": "FoamCAD.exe", "cmd": "FoamCAD.exe"}]
        self.assertEqual([o["pid"] for o in g.find_orphans(procs, [1])], [4])


class SlotDirectories(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.quiet = lambda *_: None
        self.confirm, g.CONFIRM_S = g.CONFIRM_S, 0

    def tearDown(self):
        g.CONFIRM_S = self.confirm
        self.tmp.cleanup()

    def test_take_and_release_only_own(self):
        a = g.Slots(self.root, "a", self.quiet)
        self.assertTrue(a.try_acquire(False))
        self.assertEqual(a.mine, [1])
        self.assertEqual((self.root / "GUI.slot1" / "owner").read_text().strip(), a.token)
        self.assertEqual(json.loads((self.root / "GUI.slot1" / "holder.json").read_text())["pid"], os.getpid())
        b = g.Slots(self.root, "b", self.quiet)
        self.assertTrue(b.try_acquire(False))
        self.assertEqual(b.mine, [2])
        b.mine = [1, 2]  # a foreign slot in the list is never removed
        b.release()
        self.assertTrue((self.root / "GUI.slot1").is_dir())
        self.assertFalse((self.root / "GUI.slot2").exists())
        a.release()
        self.assertFalse((self.root / "GUI.slot1").exists())

    def test_log_appends_are_not_lost(self):
        import threading
        workers = [threading.Thread(target=lambda k=k: [g.log_event(self.root, {"event": "run", "w": k, "i": i})
                                                        for i in range(40)]) for k in range(4)]
        for w in workers:
            w.start()
        for w in workers:
            w.join()
        self.assertEqual(len(g.read_log(self.root)), 160)
        self.assertFalse((self.root / (g.LOG_NAME + ".lock")).exists())

    def test_a_lock_being_deleted_does_not_lose_the_line(self):
        # BUG-3081: on Windows mkdir of a directory another writer is removing fails with access denied (not
        # FileExistsError); the append returned and the line was lost.
        from unittest import mock
        real, calls = Path.mkdir, []

        def flaky(path, *a, **k):
            calls.append(path)
            if path.name.endswith(".lock") and len(calls) <= 2:
                raise PermissionError(13, "Access is denied")
            return real(path, *a, **k)
        with mock.patch.object(Path, "mkdir", flaky):
            g.log_event(self.root, {"event": "run"})
        self.assertEqual(len(g.read_log(self.root)), 1)

    def test_a_lock_held_past_the_wait_still_gets_the_line(self):
        # BUG-3081: a writer that waited out the deadline dropped its line; it appends without the lock instead.
        (self.root / (g.LOG_NAME + ".lock")).mkdir()
        from unittest import mock
        with mock.patch.object(g.time, "time", side_effect=[0.0, 0.0, 100.0, 100.0, 100.0, 100.0]):
            g.log_event(self.root, {"event": "run"})
        self.assertEqual(len(g.read_log(self.root)), 1)
        self.assertTrue((self.root / (g.LOG_NAME + ".lock")).exists())  # someone else's lock is left alone

    def test_old_lock_and_exclusive_block_normal_runs(self):
        (self.root / "GUI.lock").mkdir()
        self.assertFalse(g.Slots(self.root, "a", self.quiet).try_acquire(False))
        (self.root / "GUI.lock").rmdir()
        held = g.Slots(self.root, "held", self.quiet)
        held.try_acquire(False)
        ex = g.Slots(self.root, "ex", self.quiet)
        self.assertFalse(ex.try_acquire(True))  # announced, holds 5 of 6 while slot1 is busy
        self.assertTrue((self.root / "GUI.excl").is_dir())
        self.assertEqual(sorted(ex.mine), [2, 3, 4, 5, 6])
        self.assertFalse(g.Slots(self.root, "late", self.quiet).try_acquire(False))
        held.release()
        self.assertTrue(ex.try_acquire(True))
        self.assertEqual(sorted(ex.mine), [1, 2, 3, 4, 5, 6])
        ex.release()
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [])

    def test_shell_written_slot_is_respected_and_released_by_nobody_else(self):
        (self.root / "GUI.slot1").mkdir()
        (self.root / "GUI.slot1" / "owner").write_text("p24-x 4242 %d\n" % int(time.time()))
        s = g.Slots(self.root, "a", self.quiet)
        self.assertTrue(s.try_acquire(False))
        self.assertEqual(s.mine, [2])
        self.assertEqual(s.recover(alive_fn=lambda _: True), [])
        self.assertTrue((self.root / "GUI.slot1").is_dir())
        s.release()

    def test_recover(self):
        now = time.time()
        dead = g.Slots(self.root, "dead", self.quiet)
        dead.try_acquire(False)  # slot1, then pretend its process died
        live = g.Slots(self.root, "live", self.quiet)
        live.try_acquire(False)  # slot2
        (self.root / "GUI.slot3").mkdir()  # ownerless, young
        (self.root / "GUI.slot4").mkdir()  # ownerless, old
        os.utime(self.root / "GUI.slot4", (now - 1000, now - 1000))
        (self.root / "GUI.slot5").mkdir()
        (self.root / "GUI.slot5" / "owner").write_text("gone-sh 1 %d\n" % int(now))

        def fake_alive(info):
            if isinstance(info, dict):
                return info["lane"] != "dead"
            return False

        me = g.Slots(self.root, "me", self.quiet)
        removed = dict(me.recover(now=now, alive_fn=fake_alive))
        self.assertEqual(sorted(removed), ["slot1", "slot4", "slot5"])
        self.assertTrue((self.root / "GUI.slot2").is_dir())
        self.assertTrue((self.root / "GUI.slot3").is_dir())
        log = g.read_log(self.root)
        self.assertEqual(sorted(e["slot"] for e in log if e["event"] == "recovered"), ["slot1", "slot4", "slot5"])
        # never its own slot, even when it looks stale
        self.assertTrue(me.try_acquire(False))
        self.assertEqual(me.recover(now=now, alive_fn=lambda _: False), [("slot2", "holder process %d is gone" % os.getpid())])
        self.assertTrue(me.slot(me.mine[0]).is_dir())

    def test_python_runner_slot_read_before_its_holder_json_is_not_recovered(self):
        # P24-W0C-005, 2026-11-19 12:02: runner 3 read slot5 between runner 1's owner and holder.json writes, judged
        # the Windows pid in the token as a shell runner's, found no gui_slot.sh with that lane, and freed slot5
        # while runner 1's session ran; runner 2 then took slot5 too.
        one = g.Slots(self.root, "p24-w0-c-1", self.quiet)
        for n in (1, 2, 3, 4, 6):
            (self.root / ("GUI.slot%d" % n)).mkdir()
            (self.root / ("GUI.slot%d" % n) / "owner").write_text("other-%d 1 %d\n" % (n, int(time.time())))
        self.assertTrue(one.try_acquire(False))
        self.assertEqual(one.mine, [5])
        (self.root / "GUI.slot5" / "holder.json").unlink()  # the state runner 3 saw
        procs = [{"pid": os.getpid(), "name": "python.exe",
                  "cmd": 'python.exe "F:/w/Distribution/gui_slot.py" p24-w0-c-1 --runtime c --script x.py'},
                 *({"pid": 10 + n, "name": "bash.exe", "cmd": "bash /d/x/preflight/gui_slot.sh other-%d --script y.py" % n}
                   for n in (1, 2, 3, 4, 6))]
        three = g.Slots(self.root, "p24-w0-c-3", self.quiet)
        self.assertEqual(three.recover(alive_fn=g.make_alive(lambda: procs)), [])
        self.assertEqual((self.root / "GUI.slot5" / "owner").read_text().strip(), one.token)
        two = g.Slots(self.root, "p24-w0-c-2", self.quiet)
        self.assertFalse(two.try_acquire(False))  # no slot shared
        one.release()

    def test_holder_json_is_written_before_the_owner_file(self):
        order = []
        real = g._write_atomic
        g._write_atomic = lambda path, text: (order.append(path.name), real(path, text))
        try:
            s = g.Slots(self.root, "a", self.quiet)
            s.try_acquire(False)
        finally:
            g._write_atomic = real
        self.assertEqual(order, ["holder.json", "owner"])
        self.assertEqual(sorted(p.name for p in (self.root / "GUI.slot1").iterdir()), ["holder.json", "owner"])
        s.release()

    def test_one_failed_check_never_frees_a_slot(self):
        live = g.Slots(self.root, "live", self.quiet)
        live.try_acquire(False)
        calls = []

        def flaky(info):  # dead on the first check only
            calls.append(info)
            return len(calls) > 1

        me = g.Slots(self.root, "me", self.quiet)
        self.assertEqual(me.recover(alive_fn=flaky), [])
        self.assertTrue((self.root / "GUI.slot1").is_dir())
        # a holder that is really gone is still recovered: both checks find it dead
        self.assertEqual(me.recover(alive_fn=lambda _: False), [("slot1", "holder process %d is gone" % os.getpid())])
        self.assertFalse((self.root / "GUI.slot1").is_dir())


if __name__ == "__main__":
    unittest.main()
