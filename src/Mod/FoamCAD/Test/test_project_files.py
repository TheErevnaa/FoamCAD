# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-032 D, E, F: the project folder, the recent lists, and File in front while no model is open."""

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0] = [os.path.dirname(os.path.dirname(os.path.abspath(__file__))), os.path.dirname(os.path.abspath(__file__))]

from _module_stubs import ModuleStubs  # noqa: E402

from foamcad.support import project_files as pf  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import file_tab, options_host  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class ProjectFolder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "P")
        os.mkdir(self.root)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(pf.PROJECT_ENV, None)

    def _file(self, name, age):
        path = Path(self.root, "design", name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        os.utime(path, (1e9 - age, 1e9 - age))
        return str(path)

    def test_no_project(self):
        self.assertEqual((pf.start(), pf.project_models(), pf.where()), ("", [], {"project": None, "folder": None}))
        with patch.dict(os.environ, {pf.PROJECT_ENV: os.path.join(self.root, "gone")}):
            self.assertEqual(pf.start(), "")

    def test_design_folder_is_made_and_main_or_design_mean_the_same(self):
        design = os.path.join(self.root, "design")
        with patch.dict(os.environ, {pf.PROJECT_ENV: self.root}):
            self.assertEqual(pf.start(), design)
        self.assertTrue(os.path.isdir(design))
        self.assertEqual(pf.set_project(design), design)
        self.assertEqual(pf.where(), {"project": self.root, "folder": design})
        self.assertTrue(pf.inside_project(os.path.join(design, "a", "b.foamcad")))
        self.assertFalse(pf.inside_project(design + "2"))

    def test_a_new_model_saves_into_the_design_folder_only_in_a_project(self):
        # owner 2026-12-12: Design_00 of an Erevnaa project saves there; without a project it stays temporary
        self.assertEqual(pf.design_file("Design_00"), "")
        with patch.dict(os.environ, {pf.PROJECT_ENV: self.root}):
            design = pf.start()
            self.assertEqual(pf.design_file("Design_01"), os.path.join(design, "Design_01.foamcad"))

    def test_models_last_changed_first_without_other_files(self):
        old, new = self._file("old.foamcad", 50), self._file("sub/new.FCStd", 1)
        self._file("part.step", 0)
        self._file(".hidden/x.foamcad", 0)
        pf.set_project(self.root)
        self.assertEqual(pf.project_models(), [new, old])
        self.assertEqual([f["name"] for f in pf.listing(None, None, [old])["files"]], ["new.FCStd", "old.foamcad"])

    def test_dialogs_start_in_the_project_and_stay_inside_it(self):
        pf.set_project(self.root)
        design, sub = pf.models_folder(), os.path.join(self.root, "design", "sub")
        os.mkdir(sub)
        with patch.object(options_host, "_PROJECT_FOLDERS", {}):
            self.assertEqual(options_host.dialog_folder("k"), design)
            options_host.remember_folder("k", os.path.join(sub, "a.step"))
            self.assertEqual(options_host.dialog_folder("k"), sub)
            options_host.remember_folder("k", self.tmp.name)
            self.assertEqual(options_host.dialog_folder("k"), design)

    def test_a_file_stored_with_either_slash_is_listed_once(self):
        stored = {"MRU0": r"C:\work\a.foamcad", "MRU1": "C:/work/a.foamcad", "MRU2": "C:/work/b.foamcad"}
        group = types.SimpleNamespace(GetInt=lambda key, default: default, GetString=lambda key, default: stored.get(key, default))
        app = types.SimpleNamespace(ParamGet=lambda path: group)
        self.assertEqual(pf.recent_files(app), [r"C:\work\a.foamcad", "C:/work/b.foamcad"])


class FileTab(unittest.TestCase):
    def test_tab_to_show(self):
        show = file_tab.tab_to_show
        self.assertIsNone(show("File", set(), set()))
        self.assertEqual(show("File", set(), {"A"}), "Design")
        self.assertIsNone(show("Sketch", {"A"}, {"A", "B"}))
        self.assertIsNone(show("File", {"A"}, {"A"}), "the user went to File with a model open")
        self.assertIsNone(show("Design", {"A", "B"}, {"B"}))
        self.assertEqual(show("Design", {"A"}, set()), "File")

    def test_equal_names_show_their_folder(self):
        paths = [os.path.join("x", "a.foamcad"), os.path.join("y", "a.foamcad"), os.path.join("y", "b.foamcad")]
        self.assertEqual(file_tab.labels(paths), ["a.foamcad  (x)", "a.foamcad  (y)", "b.foamcad"])


if __name__ == "__main__":
    unittest.main()
