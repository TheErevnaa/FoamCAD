# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4907: a project file is open in one FoamCAD tab of Erevnaa.AI at a time."""
import itertools
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # _module_stubs
from _module_stubs import patch_modules  # noqa: E402
from foamcad.facade import history  # noqa: E402
from foamcad.release.recovery_store import RecoveryStore  # noqa: E402
from foamcad.support import open_files  # noqa: E402
from Gui import open_session  # noqa: E402

_OTHER = ("import sys; sys.path.insert(0, sys.argv[1])\n"
          "from foamcad.support import open_files\n"
          "print(open_files.take(sys.argv[2]), flush=True)\n"
          "sys.stdin.readline()\n"
          "import os; os._exit(3)\n")  # ends without letting go, as a crash does


def _load_save_recovery():
    try:
        from test_save_recovery_open import _load
    except ImportError:  # run as Test.<module>
        from Test.test_save_recovery_open import _load
    return _load()


class _Tab(unittest.TestCase):
    TAB = {open_files.TAB_ENV: "3f2a9c0e8b7d4a5f9e1c2b3d4e5f6a7b"}

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="open-files-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        patcher = mock.patch.dict(os.environ, {"LOCALAPPDATA": self.tmp, **self.TAB})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(open_files.keep_only, ())
        self.file = os.path.join(self.tmp, "L\u00fcfter 1.foamcad")
        Path(self.file).write_bytes(b"x")

    def other(self, path):
        process = subprocess.Popen([sys.executable, "-c", _OTHER, _MODULE, path], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.stdout.close)
        said = process.stdout.readline().strip()

        def end():
            if process.poll() is None:
                process.communicate("\n")
            return process.returncode
        self.addCleanup(end)
        return said, end


class Locks(_Tab):
    def test_the_second_window_is_refused_until_the_first_lets_go(self):
        self.assertTrue(open_files.take(self.file))
        self.assertTrue(open_files.take(self.file.upper() if os.name == "nt" else self.file), "its own file")
        self.assertEqual(self.other(self.file)[0], "False")
        open_files.keep_only([])
        self.assertEqual(self.other(self.file)[0], "True")

    def test_a_window_that_crashed_leaves_no_lock(self):
        said, end = self.other(self.file)
        self.assertEqual(said, "True")
        self.assertTrue(open_files.elsewhere(self.file))
        self.assertFalse(open_files.take(self.file))
        self.assertEqual(end(), 3)
        self.assertFalse(open_files.elsewhere(self.file))
        self.assertTrue(open_files.take(self.file))

    def test_keep_only_holds_what_is_still_open(self):
        second = os.path.join(self.tmp, "b.foamcad")
        open_files.take(self.file), open_files.take(second)
        open_files.keep_only([second])
        self.assertEqual([self.other(self.file)[0], self.other(second)[0]], ["True", "False"])

    def test_the_open_path_says_which_file(self):
        end = self.other(self.file)[1]
        self.assertTrue(open_session.open_from_gui(self.file), "handled: refused, not left to the stock open")
        state, _name, reason = open_session.take_request(self.file)
        self.assertEqual(state, "failed")
        self.assertIn("L\u00fcfter 1.foamcad is already open in another FoamCAD tab", reason)
        end()


class Standalone(_Tab):
    TAB = {open_files.TAB_ENV: ""}

    def test_nothing_is_locked_or_refused_without_the_variable(self):
        self.assertTrue(open_files.take(self.file))
        self.assertFalse(open_files.elsewhere(self.file))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "FoamCAD")))


class Retention(_Tab):
    """Two tabs with an unsaved Design_00 each: one label, no file to tell them apart."""

    def test_restoring_one_leaves_a_live_window_its_own(self):
        """BUG-4936: a crashed window's Design_00 is restored while another window has a Design_00 of its own."""
        clock = itertools.count(5_000_000_000_000).__next__
        alive = {"11:1"}
        stores = {owner: RecoveryStore(Path(self.tmp) / "rec", clock_ns=clock, owner=owner, alive=alive.__contains__)
                  for owner in ("11:1", "22:1", "33:1")}
        for owner in ("11:1", "22:1"):
            stores[owner].checkpoint(types.SimpleNamespace(Label="Design_00", Name="Design_00", FileName="",
                                                           saveCopy=lambda target: Path(target).write_bytes(b"x")))
        offered = stores["33:1"].pending().records
        self.assertEqual([r.owner for r in offered], ["22:1"])
        stores["33:1"].mark_recovered(offered[0])
        self.assertEqual(stores["33:1"].pending().records, ())
        alive.clear()  # the first one crashes too
        self.assertEqual([r.owner for r in stores["33:1"].pending().records], ["11:1"])

    def owners(self):
        clock = itertools.count(5_000_000_000_000).__next__
        found = []
        for owner in ("11:1", "22:1"):
            store = RecoveryStore(Path(self.tmp) / "rec", keep=1, clock_ns=clock, alive=lambda _token: True)
            store.owner = owner
            store.checkpoint(types.SimpleNamespace(Label="Design_00", Name="Design_00", FileName="",
                                                   saveCopy=lambda target: Path(target).write_bytes(b"x")))
            found = sorted(r.owner for r in store.list("Design_00"))
        return found

    def test_the_other_tabs_checkpoint_stays(self):
        self.assertEqual(self.owners(), ["11:1", "22:1"])

    def test_so_does_an_ordinary_windows(self):
        with mock.patch.dict(os.environ, {open_files.TAB_ENV: ""}):  # BUG-4936
            self.assertEqual(self.owners(), ["11:1", "22:1"])


class InterruptedSaves(_Tab):
    """A save another tab is writing looks like an interrupted one: its temporary file is complete and newer."""

    def offered(self):
        module = _load_save_recovery()
        found = []
        module.offer = lambda save: found.append(save.target)
        module.recent_files = lambda: [self.file]
        module.check_recent_files()
        return found

    def test_not_offered_while_another_tab_has_the_file(self):
        for path, stamp in ((self.file, 1_000), (self.file + ".1a2b3c4d", 2_000)):
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("Document.xml", "<Document/>")
            os.utime(path, (stamp, stamp))
        end = self.other(self.file)[1]
        self.assertEqual(self.offered(), [])
        end()  # that tab has crashed: now it is an interrupted save
        self.assertEqual(self.offered(), [self.file])


class Saving(_Tab):
    """BUG-4937: nothing is saved over a file that another tab has open."""

    def test_the_operation_refuses(self):
        document = types.SimpleNamespace(FileName="", Label="A", saveAs=lambda path: self.fail("written"))
        command = types.SimpleNamespace(params={"path": self.file, "overwrite": True}, mode=None)
        self.other(self.file)
        with self.assertRaisesRegex(history._Refused, "L\u00fcfter 1.foamcad.* is open in another FoamCAD tab"):
            history._save_as(types.SimpleNamespace(document=document), command)


class OpenHere(unittest.TestCase):
    """PLAN-038 F-15-2: nor over the file of another document of this window."""

    def setUp(self):
        self.folder = os.path.realpath(tempfile.mkdtemp())
        self.file = os.path.join(self.folder, "a.foamcad")
        self.a = types.SimpleNamespace(Name="A", Label="Housing", FileName=self.file)
        self.b = types.SimpleNamespace(Name="B", Label="Lid", FileName="")
        app = types.SimpleNamespace(listDocuments=lambda: {"A": self.a, "B": self.b})
        patch = patch_modules({"FoamApp": app})
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_other_document_is_named(self):
        self.assertIs(open_files.open_here(self.file, self.b), self.a)
        self.assertRegex(open_files.refusal(self.file, self.b), "a.foamcad is open in this window as 'Housing'")
        self.assertEqual(open_files.refusal(self.file, self.a), "", "its own file")
        self.assertEqual(open_files.refusal(os.path.join(self.folder, "b.foamcad"), self.b), "")

    def test_a_pack_over_an_open_file_runs_in_the_window(self):
        from foamcad.facade.envelope import ExecutionMode
        from foamcad.sched.scheduler import Scheduler

        scheduler = Scheduler.__new__(Scheduler)
        scheduler.facade = types.SimpleNamespace(document=None)
        scheduler._is_instant = lambda command_id: False
        for target, route in ((self.folder, "pinned"), (self.folder + "2", "routed")):
            command = types.SimpleNamespace(command_id="DOC.PACK_AND_GO", mode=ExecutionMode.EXECUTE,
                                            params={"target": target, "overwrite": True})
            self.assertEqual(scheduler.classify(command), route)


if __name__ == "__main__":
    unittest.main()
