# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4595: an unrelated conda Library\\bin on PATH must not supply the bundle's Python packages.

Init.py's library-precedence block is executed the way FoamAppInit.py runs it (separate globals and locals) with
a fake FoamApp whose home is an unpacked bundle (Lib/site-packages/PySide6, no Library/bin) and a PATH that holds
a foreign conda environment (Library/bin beside Lib/site-packages/PySide6).
"""

import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

_MODULE = Path(__file__).resolve().parents[1]


def _precedence_block():
    source = (_MODULE / "Init.py").read_text(encoding="utf-8")
    start = source.index("import os\nimport sys\nimport sysconfig")
    end = source.index("# Preferences (15.8)")
    return source[start:end]


class InitPrefersItsOwnRuntime(unittest.TestCase):
    def _run(self, home, path_entries):
        added = []
        fake = types.SimpleNamespace(
            getHomePath=lambda: home + os.sep,
            Console=types.SimpleNamespace(PrintWarning=lambda *_: None),
        )
        saved_path = list(sys.path)
        try:
            with mock.patch.dict(os.environ, {"PATH": os.pathsep.join(path_entries)}), \
                    mock.patch.object(os, "add_dll_directory",
                                      lambda p: added.append(p) or types.SimpleNamespace(path=p), create=True):
                scope = {"FoamApp": fake, "os": os, "sys": sys, "__builtins__": __builtins__}
                local = {}
                exec(compile(_precedence_block(), "Init.py", "exec"), scope, local)
            return local["_own_site"], list(sys.path), added
        finally:
            sys.path[:] = saved_path

    def test_the_bundle_runtime_wins_over_a_foreign_conda_on_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundle = os.path.join(tmp, "FoamCAD")
            own_site = os.path.join(bundle, "Lib", "site-packages")
            os.makedirs(os.path.join(own_site, "PySide6"))
            conda = os.path.join(tmp, "anaconda3")
            os.makedirs(os.path.join(conda, "Library", "bin"))
            os.makedirs(os.path.join(conda, "Lib", "site-packages", "PySide6"))

            chosen, path, added = self._run(bundle, [os.path.join(conda, "Library", "bin"),
                                                     r"C:\Windows\System32"])

            self.assertEqual(os.path.normcase(chosen), os.path.normcase(own_site))
            self.assertEqual(os.path.normcase(path[0]), os.path.normcase(own_site))
            foreign = os.path.normcase(os.path.join(conda, "Lib", "site-packages"))
            self.assertNotIn(foreign, [os.path.normcase(p) for p in path])
            self.assertEqual(added, [])  # the foreign Library\bin never becomes a DLL directory

    def test_a_source_build_without_its_own_site_still_finds_the_pixi_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            build = os.path.join(tmp, "build", "release")
            os.makedirs(os.path.join(build, "lib"))
            pixi = os.path.join(tmp, "pixi")
            os.makedirs(os.path.join(pixi, "Library", "bin"))
            os.makedirs(os.path.join(pixi, "Lib", "site-packages", "PySide6"))

            chosen, _path, added = self._run(build, [os.path.join(pixi, "Library", "bin")])

            self.assertEqual(os.path.normcase(chosen), os.path.normcase(os.path.join(pixi, "Lib", "site-packages")))
            self.assertEqual([os.path.normcase(p) for p in added],
                             [os.path.normcase(os.path.join(pixi, "Library", "bin"))])


if __name__ == "__main__":
    unittest.main()
