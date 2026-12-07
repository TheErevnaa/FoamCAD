# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-700/715: SHARED.lock / GUI.lock taken by the scripts, reentrant per owner.txt. Plain CPython."""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Distribution"))

import dirlock  # noqa: E402


class DirLock(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.lock = Path(self._tmp.name) / "x.lock"
        self.msgs = []

    def tearDown(self):
        self._tmp.cleanup()

    def acquire(self, **kw):
        kw.setdefault("report", self.msgs.append)
        kw.setdefault("poll", 0.02)
        kw.setdefault("environ", {})
        return dirlock.acquire(self.lock, **kw)

    def test_free_lock_is_taken_stamped_and_released(self):
        with self.acquire():
            self.assertTrue(self.lock.is_dir())
            self.assertIn("pid=%d" % os.getpid(), (self.lock / "owner.txt").read_text())
        self.assertFalse(self.lock.exists())

    def test_named_owner_is_reentrant_and_does_not_release(self):
        self.lock.mkdir()
        (self.lock / "owner.txt").write_text("A4\n")
        with self.acquire(owner="A4"):
            pass
        self.assertTrue(self.lock.is_dir(), "the caller's own lock must survive")

    def test_named_owner_from_environment(self):
        self.lock.mkdir()
        (self.lock / "owner.txt").write_text("A4")
        with self.acquire(environ={dirlock.OWNER_ENV: "A4"}):
            pass
        self.assertTrue(self.lock.is_dir())

    def test_other_owner_waits_then_times_out(self):
        self.lock.mkdir()
        (self.lock / "owner.txt").write_text("A5")
        with self.assertRaises(dirlock.LockTimeout) as ctx:
            with self.acquire(owner="A4", wait_s=0.2):
                pass
        self.assertIn("A5", str(ctx.exception))
        self.assertTrue(self.lock.is_dir())

    def test_other_owner_gets_the_lock_when_released(self):
        self.lock.mkdir()
        (self.lock / "owner.txt").write_text("A5")

        def release():
            time.sleep(0.15)
            (self.lock / "owner.txt").unlink()
            self.lock.rmdir()

        t = threading.Thread(target=release)
        t.start()
        with self.acquire(owner="A4", wait_s=5):
            self.assertIn("pid=%d" % os.getpid(), (self.lock / "owner.txt").read_text())
        t.join()
        self.assertFalse(self.lock.exists())

    def test_unnamed_caller_with_hand_made_lock_is_assumed_to_hold_it_only_when_not_strict(self):
        # The old protocol: `mkdir SHARED.lock; echo agent > owner.txt` then run the script.
        self.lock.mkdir()
        (self.lock / "owner.txt").write_text("A4")
        with self.acquire(environ={dirlock.STRICT_ENV: "0"}):
            pass
        self.assertTrue(self.lock.is_dir())
        self.assertTrue(any("assum" in m for m in self.msgs))

    def test_unnamed_caller_waits_for_hand_made_lock_by_default(self):
        # BUG-1095: another agent's bare-name lock is not the caller's.
        self.lock.mkdir()
        (self.lock / "owner.txt").write_text("A4")
        with self.assertRaises(dirlock.LockTimeout):
            with self.acquire(wait_s=0.1):
                pass

    def test_script_lock_of_a_live_process_blocks_everyone(self):
        self.lock.mkdir()
        (self.lock / "owner.txt").write_text("pid=%d script=locked_build\n" % os.getpid())
        with self.assertRaises(dirlock.LockTimeout):
            with self.acquire(wait_s=0.1):
                pass

    def test_script_lock_of_a_dead_process_is_stale_and_replaced(self):
        self.lock.mkdir()
        (self.lock / "owner.txt").write_text("pid=999999 script=locked_build\n")
        with self.acquire(wait_s=1):
            self.assertIn("pid=%d" % os.getpid(), (self.lock / "owner.txt").read_text())
        self.assertFalse(self.lock.exists())
        self.assertTrue(any("stale" in m for m in self.msgs))

    def test_a_lock_without_owner_is_waited_for_never_assumed(self):
        # BUG-2601: "has no owner.txt; assuming the caller holds it" let two GUI sessions overlap.
        self.lock.mkdir()
        with self.assertRaises(dirlock.LockTimeout):
            with self.acquire(wait_s=0.3):
                pass
        self.assertFalse(any("assum" in m for m in self.msgs))
        self.assertTrue(self.lock.is_dir(), "someone else's lock is left alone")

    def test_the_lock_never_appears_without_its_owner(self):
        seen = []
        stop = threading.Event()

        def watch():
            while not stop.is_set():
                if self.lock.is_dir():
                    seen.append(dirlock._read_owner(self.lock))

        t = threading.Thread(target=watch)
        t.start()
        try:
            for _ in range(30):
                with self.acquire():
                    pass
        finally:
            stop.set()
            t.join()
        # a read can lose to the release (the directory renamed away), never find it ownerless while held
        self.assertTrue(all(text is None or text.startswith("pid=") for text in seen))

    def _contend(self, threads, rounds):
        state = {"inside": 0, "most": 0, "done": 0, "errors": []}
        guard = threading.Lock()

        def worker():
            try:
                for _ in range(rounds):
                    with dirlock.acquire(self.lock, report=lambda m: None, poll=0.001, wait_s=60, environ={}):
                        with guard:
                            state["inside"] += 1
                            state["most"] = max(state["most"], state["inside"])
                        time.sleep(0.002)
                        with guard:
                            state["inside"] -= 1
                            state["done"] += 1
            except Exception as exc:  # noqa: BLE001 - reported below
                state["errors"].append(exc)

        workers = [threading.Thread(target=worker) for _ in range(threads)]
        for w in workers:
            w.start()
        for w in workers:
            w.join()
        return state

    def test_concurrent_acquirers_never_overlap(self):
        state = self._contend(threads=8, rounds=10)
        self.assertEqual(state["errors"], [])
        self.assertEqual(state["done"], 80)
        self.assertEqual(state["most"], 1, "two holders inside the lock at once")
        self.assertFalse(self.lock.exists())
        self.assertEqual(sorted(p.name for p in self.lock.parent.iterdir()), [], "no staged or dropped leftovers")

    def test_concurrent_reclaimers_of_a_stale_lock_never_overlap(self):
        self.lock.mkdir()
        (self.lock / "owner.txt").write_text("pid=999999 script=gui_evidence.py\n")
        state = self._contend(threads=8, rounds=5)
        self.assertEqual(state["errors"], [])
        self.assertEqual(state["done"], 40)
        self.assertEqual(state["most"], 1, "two holders inside the lock at once")
        self.assertFalse(self.lock.exists())

    def test_a_reclaimer_does_not_remove_a_lock_retaken_meanwhile(self):
        stale = "pid=999999 script=gui_evidence.py"
        self.lock.mkdir()
        (self.lock / "owner.txt").write_text("pid=%d script=other id=x\n" % os.getpid())  # retaken, live
        self.assertFalse(dirlock._reclaim(self.lock, stale))
        self.assertIn("script=other", dirlock._read_owner(self.lock))

    def test_disabled_by_environment(self):
        with self.acquire(environ={dirlock.DISABLE_ENV: "1"}):
            self.assertFalse(self.lock.exists())

    def test_default_paths_resolve_next_to_the_plan_tree(self):
        # The defaults, not the caller's overrides: env.sh sets FOAMCAD_SHARED_LOCK to a per-tree lock.
        shared = dirlock.shared_lock_path(environ={})
        gui = dirlock.gui_lock_path(environ={})
        if shared is not None:
            self.assertEqual(shared.name, "SHARED.lock")
            self.assertEqual(gui.name, "GUI.lock")

    def test_a_worktree_outside_the_programme_finds_the_machine_wide_lock(self):
        # BUG-3012: a git worktree on another drive must take the same GUI.lock as the main checkout.
        with tempfile.TemporaryDirectory() as tmp:
            prog = Path(tmp, "prog")
            (prog / "Plan" / "artifacts").mkdir(parents=True)
            (prog / "foamcad-src" / ".git" / "worktrees" / "lane").mkdir(parents=True)
            tree = Path(tmp, "elsewhere", "lane")
            module = tree / "src" / "Mod" / "FoamCAD" / "Distribution"
            module.mkdir(parents=True)
            (tree / ".git").write_text("gitdir: %s\n" % (prog / "foamcad-src" / ".git" / "worktrees" / "lane"))
            self.assertEqual(dirlock._programme_root(module / "dirlock.py"), prog.resolve())
            self.assertIsNone(dirlock._programme_root(Path(tmp, "nowhere", "x.py")))


if __name__ == "__main__":
    unittest.main()
