# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4436: FOAMCAD_USER_HOME naming a folder that does not exist must not fall back to the default profile.

``ApplicationDirectories::getCustomPaths`` (src/App/ApplicationDirectories.cpp, the live copy; the older
``getCustomPaths`` in Application.cpp is only reached from the unused ``Application::ExtractUserPath``) cleared a
missing folder, so the session silently used %APPDATA%. R25's first window wrote into the audit profile that way.
Now the folder is created; a folder that cannot be created stops the start with a message naming the variable.
``Application::initConfig`` logs which profile the session uses.

The runtime tests start the built FoamCADCmd (skipped when there is no build, or its FoamCADApp library is older than
the source it must contain).
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _layout import build_bin, source_dir  # noqa: E402

SOURCE = source_dir() / "App" / "ApplicationDirectories.cpp"
APPLICATION = source_dir() / "App" / "Application.cpp"


def _custom_paths_body(text):
    start = text.index("ApplicationDirectories::getCustomPaths()")
    return text[start:text.index("\n}\n", start)]


class SourceTests(unittest.TestCase):
    def setUp(self):
        if not SOURCE.is_file():
            self.skipTest("C++ sources not present: %s" % SOURCE)

    def test_missing_folder_is_created_not_cleared(self):
        body = _custom_paths_body(SOURCE.read_text(encoding="utf-8"))
        self.assertIn("QDir().mkpath(path)", body)
        self.assertNotIn("path.clear()", body, "a missing folder must not silently become the default profile")
        self.assertIn("throw Base::FileSystemError", body)
        for name in ("FOAMCAD_USER_HOME", "FOAMCAD_USER_DATA", "FOAMCAD_USER_TEMP"):
            self.assertIn('toNativePath(%s, "%s")' % (
                {"FOAMCAD_USER_HOME": "userHome", "FOAMCAD_USER_DATA": "userData",
                 "FOAMCAD_USER_TEMP": "userTemp"}[name], name), body)

    def test_start_up_error_handler_survives_an_error_before_python_starts(self):
        # The refusal is thrown before Python starts; MainCmd/MainGui's handlers print getPythonPath(), which
        # crashed in python314.dll (0xC0000005) without an interpreter.
        text = (source_dir() / "Base" / "Interpreter.cpp").read_text(encoding="utf-8")
        start = text.index("std::string InterpreterSingleton::getPythonPath()")
        body = text[start:text.index("PySys_GetObject", start)]
        self.assertIn("if (!Py_IsInitialized())", body)

    def test_profile_in_use_is_logged(self):
        text = APPLICATION.read_text(encoding="utf-8")
        logged = text.find('Base::Console().log("User profile: %s (%s)\\n"')
        attached = text.find("Base::Console().attachObserver(_pConsoleObserverFile)")
        self.assertGreater(logged, attached, "the profile line is logged once the log file is attached")
        self.assertGreater(attached, 0)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.exe = build_bin() / ("FoamCADCmd.exe" if os.name == "nt" else "FoamCADCmd")
        library = build_bin() / ("FoamCADApp.dll" if os.name == "nt" else "libFoamCADApp.so")
        if not self.exe.is_file() or not library.is_file():
            self.skipTest("no FoamCADCmd build at %s" % build_bin())
        base = build_bin() / ("FoamCADBase.dll" if os.name == "nt" else "libFoamCADBase.so")
        interpreter = source_dir() / "Base" / "Interpreter.cpp"
        for built, source in ((library, SOURCE), (base, interpreter)):
            if source.is_file() and built.is_file() and built.stat().st_mtime < source.stat().st_mtime:
                self.skipTest("%s is older than %s; build it first" % (built.name, source.name))
        self.scratch = Path(tempfile.mkdtemp(prefix="bug4436-"))
        self.addCleanup(shutil.rmtree, self.scratch, True)

    def _run(self, home):
        env = dict(os.environ)
        env["FOAMCAD_USER_HOME"] = str(home)
        env.pop("FOAMCAD_USER_DATA", None)
        env.pop("FOAMCAD_USER_TEMP", None)
        prefix = Path(sys.prefix)
        env["PYTHONHOME"] = str(prefix)
        env["PATH"] = os.pathsep.join([str(self.exe.parent), str(prefix), str(prefix / "Library" / "bin"),
                                       str(prefix / "DLLs"), env.get("PATH", "")])
        log = self.scratch / "cmd.log"
        code = "import FoamApp; print('APPDATA=' + FoamApp.getUserAppDataDir())"
        done = subprocess.run([str(self.exe), "--log-file", str(log), "-c", code], env=env, capture_output=True,
                              text=True, timeout=180, cwd=str(self.scratch))
        return done, (log.read_text(encoding="utf-8", errors="replace") if log.is_file() else "")

    def test_missing_folder_is_created_and_used(self):
        home = self.scratch / "fresh" / "profile"
        self.assertFalse(home.exists())
        done, log = self._run(home)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(home.is_dir(), "FOAMCAD_USER_HOME was not created")
        line = [x for x in done.stdout.splitlines() if x.startswith("APPDATA=")]
        self.assertTrue(line, done.stdout)
        self.assertEqual(os.path.normcase(line[0][len("APPDATA="):].rstrip("\\/")),
                         os.path.normcase(str(home.resolve())), "the session did not use the named profile")
        self.assertIn("User profile: %s" % str(home.resolve()), log)
        self.assertIn("custom: FOAMCAD_USER_HOME", log)

    def test_folder_that_cannot_be_created_is_refused(self):
        blocker = self.scratch / "a-file"
        blocker.write_text("not a folder", encoding="utf-8")
        done, _log = self._run(blocker / "profile")
        self.assertNotEqual(done.returncode, 0, "a start with an uncreatable FOAMCAD_USER_HOME must be refused")
        self.assertIn("FOAMCAD_USER_HOME names the folder", done.stdout + done.stderr)
        self.assertNotIn("APPDATA=", done.stdout)


if __name__ == "__main__":
    unittest.main()
