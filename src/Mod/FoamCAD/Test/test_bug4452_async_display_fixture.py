# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4452: async_display_gui_check reported "0 pass / 0 fail" (an OCC "File to load not existing" before any check)
when pavilion.result.brep was missing. It now prints a [FAIL] naming the file and the variable that moves it.
Plain CPython: the check runs as far as its fixture step against stand-in modules."""
try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))
import Gui  # noqa: E402,F401 - package imported once, outside the patched modules

CHECK = MODULE / "Test" / "async_display_gui_check.py"


class _Prefs:
    def __init__(self):
        self.values = {}

    def SetInt(self, name, value):
        self.values[name] = value

    def SetBool(self, name, value):
        self.values[name] = value

    def GetBool(self, name, default):
        return self.values.get(name, default)


def _run_check(folder, fixtures):
    prefs = _Prefs()
    reads = []
    foamapp = types.ModuleType("FoamApp")
    foamapp.ParamGet = lambda _path: prefs
    part = types.ModuleType("Part")
    part.read = lambda path: reads.append(path) or types.SimpleNamespace(Faces=[])
    partgui = types.ModuleType("PartGui")
    partgui.displayStats = lambda: {}
    pyside = types.ModuleType("PySide6")
    pyside.QtCore, pyside.QtWidgets = types.ModuleType("PySide6.QtCore"), types.ModuleType("PySide6.QtWidgets")
    stall = types.ModuleType("Gui.stall_monitor")
    out = io.StringIO()
    with patch_modules({"FoamApp": foamapp, "FoamGui": types.ModuleType("FoamGui"), "Part": part,
                        "PartGui": partgui, "PySide6": pyside, "PySide6.QtCore": pyside.QtCore,
                        "PySide6.QtWidgets": pyside.QtWidgets, "Gui.stall_monitor": stall}), \
            mock.patch.object(Gui, "stall_monitor", stall, create=True), \
            mock.patch.dict(os.environ, {"FOAMCAD_RESPONSIVE_FIXTURES": folder, "FOAMCAD_ASYNC_FIXTURES": fixtures}), \
            contextlib.redirect_stdout(out):
        spec = importlib.util.spec_from_file_location("async_display_check_under_test", CHECK)
        module = importlib.util.module_from_spec(spec)
        error = None
        try:
            spec.loader.exec_module(module)  # the check calls main() at import
        except Exception as exc:  # noqa: BLE001 - past the fixture step the stand-ins end the run
            error = exc
    return out.getvalue(), error, reads, prefs


class MissingFixtureTests(unittest.TestCase):
    def test_a_missing_pavilion_is_a_named_failure_not_zero_of_zero(self):
        with tempfile.TemporaryDirectory() as folder:
            output, error, reads, prefs = _run_check(folder, "pavilion")
        expected = os.path.join(folder, "pavilion.result.brep")
        self.assertIn("[FAIL] fixture pavilion present: %s is missing" % expected, output)
        self.assertIn("FOAMCAD_RESPONSIVE_FIXTURES", output)
        self.assertEqual(reads, [], "the missing file is not handed to the kernel")
        self.assertIsNotNone(error)
        self.assertIn("no fixture to measure", str(error))
        self.assertEqual(prefs.values["BackgroundMeshFaces"], 0, "the preference is restored")

    def test_the_folder_comes_from_the_environment(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "pavilion.result.brep").write_text("x", encoding="utf-8")
            output, _error, reads, _prefs = _run_check(folder, "pavilion")
        self.assertEqual(reads, [os.path.join(folder, "pavilion.result.brep")])
        self.assertNotIn("is missing", output)

    def test_the_other_fixtures_still_run(self):
        source = CHECK.read_text(encoding="utf-8")
        loop = source[source.index("    for name in selected:"):source.index("        idle_baseline()")]
        self.assertIn("continue", loop)
        self.assertIn("its G1 gates are not measured", loop)


if __name__ == "__main__":
    unittest.main()
