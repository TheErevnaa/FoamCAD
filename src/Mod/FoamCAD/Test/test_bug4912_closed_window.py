# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4912: the recent files and the samples, read without a FoamCAD window (foamcad/support/closed_window.py)."""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.support import closed_window, project_files  # noqa: E402

CFG = """<?xml version="1.0" encoding="UTF-8" standalone="no" ?>
<FCParameters>
  <FCParamGroup Name="Root">
    <FCParamGroup Name="BaseApp"><FCParamGroup Name="Preferences"><FCParamGroup Name="RecentFiles">
      <FCInt Name="RecentFiles" Value="%d"/>
      <FCText Name="MRU1">C:/b &amp; ü.foamcad</FCText>
      <FCText Name="MRU0">C:/a.foamcad</FCText>
      <FCText Name="MRU2">C:/c.foamcad</FCText>
    </FCParamGroup></FCParamGroup></FCParamGroup>
  </FCParamGroup>
</FCParameters>
"""


class ClosedWindow(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = folder.name
        environment = mock.patch.dict(os.environ, {"FOAMCAD_USER_HOME": self.home, "TMP": self.home})
        environment.start()
        self.addCleanup(environment.stop)
        self.app = closed_window.ClosedWindow("1.1.6")

    def write(self, count=10, cut=None):
        Path(self.home, "user.cfg").write_bytes((CFG % count).encode("utf-8")[:cut])

    def test_newest_first_up_to_the_count(self):
        self.write()
        self.assertEqual(project_files.recent_files(self.app), ["C:/a.foamcad", "C:/b & ü.foamcad", "C:/c.foamcad"])
        self.write(count=2)
        self.assertEqual(project_files.recent_files(self.app), ["C:/a.foamcad", "C:/b & ü.foamcad"])
        self.assertEqual(self.app.note, "")

    def test_a_missing_or_unreadable_file_gives_an_empty_list_and_a_note(self):
        self.assertEqual(project_files.recent_files(self.app), [])
        self.assertIn("there is no", self.app.note)
        self.write(cut=200)
        self.assertEqual(project_files.recent_files(self.app), [])
        self.assertIn("could not be read", self.app.note)
        os.remove(os.path.join(self.home, "user.cfg"))
        os.mkdir(os.path.join(self.home, "user.cfg"))
        self.assertEqual(project_files.recent_files(self.app), [])
        self.assertIn("could not be read", self.app.note)

    def test_a_file_half_written_is_read_again(self):
        self.write(cut=200)
        with mock.patch.object(closed_window.time, "sleep", side_effect=lambda _s: self.write()):
            self.assertEqual(len(project_files.recent_files(self.app)), 3)
        self.assertEqual(self.app.note, "")

    def test_a_save_and_a_read_do_not_disturb_each_other(self):
        """The writer takes the lock a window takes; without it Windows refuses to replace a file being read."""
        self.write()
        target, refused, stop = os.path.join(self.home, "user.cfg"), [], threading.Event()

        def save():
            for number in range(100):
                fresh = os.path.join(self.home, "new")
                Path(fresh).write_bytes((CFG % 10).encode("utf-8"))
                try:
                    with closed_window._no_save(target):
                        os.replace(fresh, target)
                except OSError as exc:
                    refused.append((number, repr(exc)))
            stop.set()

        writer = threading.Thread(target=save)
        writer.start()
        lengths = set()
        while not stop.wait(0.002):
            lengths.add(len(project_files.recent_files(self.app)))
        writer.join()
        self.assertEqual((lengths, refused, self.app.note), ({3}, [], ""))
        self.assertEqual(os.listdir(self.home), ["user.cfg"])  # the lock is gone

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_a_lock_that_stays_does_not_stop_the_answer(self):
        self.write()
        lock = Path(self.home, "user.cfg.lock")
        lock.write_text("1", encoding="utf-8")
        with closed_window._no_save(os.path.join(self.home, "user.cfg"), 0.05):
            pass
        self.assertTrue(lock.is_file())  # not ours to remove
        with mock.patch.object(closed_window.time, "monotonic", side_effect=range(0, 1000, 10)):
            self.assertEqual(len(project_files.recent_files(self.app)), 3)

    def test_the_folder_is_the_one_a_window_uses(self):
        """ApplicationDirectories::configurePaths: FOAMCAD_USER_HOME as it is, else the newest version not above ours."""
        self.assertEqual(closed_window.config_folder("1.1.6"), self.home)
        base = os.path.join(self.home, "FoamCAD")
        with mock.patch.object(closed_window, "_settings_home", return_value=self.home), \
                mock.patch.dict(os.environ, {"FOAMCAD_USER_HOME": "", "FOAMCAD_USER_DATA": "C:/elsewhere"}):
            self.assertEqual(closed_window.config_folder("1.1.6"), os.path.join(base, "v1-1"))
            os.mkdir(base)
            self.assertEqual(closed_window.config_folder("1.1.6"), base)
            for name, expected in (("v0-21", "v0-21"), ("v1-0", "v1-0"), ("v1-2", "v1-0"), ("v1-1", "v1-1"),
                                   ("v2-0", "v1-1")):
                os.mkdir(os.path.join(base, name))
                self.assertEqual(closed_window.config_folder("1.1.6"), os.path.join(base, expected), name)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_the_settings_folder_needs_no_variable(self):
        expected = closed_window._settings_home()
        with mock.patch.dict(os.environ, {"APPDATA": "C:/wrong"}):
            self.assertEqual(closed_window._settings_home(), expected)
        self.assertTrue(os.path.isdir(expected), expected)

    def test_the_samples_are_those_of_the_release(self):
        self.assertEqual(os.path.normpath(self.app.getResourceDir()), str(ROOT.parents[1] / "data"))


if __name__ == "__main__":
    unittest.main()
