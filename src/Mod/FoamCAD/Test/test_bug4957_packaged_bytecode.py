# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4957: the bundle's .pyc files stay valid wherever, and at whatever file times, it is unpacked.

The 1.1.6 zip carried .pyc files that name their source's time, which unpacking shifts, and none for the library:
in a folder Python cannot write to, every start compiled everything again.
"""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "foamcad_package_windows_4957", HERE / "Distribution" / "package_windows.py")
package_windows = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(package_windows)


def _cached(source):
    return Path(importlib.util.cache_from_source(str(source)))


class PackagedBytecode(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        build, dependencies, self.output = root / "build", root / "dependencies", root / "staged"
        for payload in package_windows.PAYLOAD_DIRS:
            (build / payload).mkdir(parents=True)
        (build / "bin" / "FoamCADCmd.exe").write_bytes(b"prototype")
        module = build / "Mod" / "FoamCAD"
        (module / "Test" / "__pycache__").mkdir(parents=True)
        (module / "Init.py").write_bytes(b"VALUE = 1\n")
        (module / "broken.py").write_bytes(b"def (\n")
        (module / "Test" / "t.py").write_bytes(b"VALUE = 2\n")
        _cached(module / "Test" / "t.py").write_bytes(b"left by a run")
        _cached(module / "Init.py").parent.mkdir()
        _cached(module / "Init.py").write_bytes(b"left by a run")
        (dependencies / "Lib").mkdir(parents=True)
        (dependencies / "Lib" / "os.py").write_bytes(b"VALUE = 3\n")
        (dependencies / "python.exe").write_bytes(b"prototype")
        platforms = dependencies / "Library" / "lib" / "qt6" / "plugins" / "platforms"
        platforms.mkdir(parents=True)
        (platforms / "qwindows.dll").write_bytes(b"plugin")
        # The prototype python.exe cannot run; its part is played by the Python of this test.
        with mock.patch.object(package_windows, "_in_bundle_python",
                               lambda stage, function: getattr(package_windows, function)(stage)):
            self.manifest = package_windows.stage_bundle(build, dependencies, self.output, inspector=None)
        self.init = self.output / "Mod" / "FoamCAD" / "Init.py"

    def test_sources_ship_with_unchecked_hash_bytecode(self):
        for source in (self.init, self.output / "Lib" / "os.py"):
            with self.subTest(source=source.name):
                self.assertEqual(int.from_bytes(_cached(source).read_bytes()[4:8], "little"), 1)
        self.assertEqual(package_windows.bytecode_problems(self.output), [])

    def test_the_bytecode_names_no_folder_of_the_build_machine(self):
        self.assertNotIn(str(self.output).encode(), _cached(self.init).read_bytes())
        self.assertIn(b"Mod/FoamCAD/Init.py", _cached(self.init).read_bytes())

    def test_other_file_times_do_not_make_it_stale(self):
        os.utime(self.init, (1, 1))
        spec = importlib.util.spec_from_file_location("foamcad_4957_probe", self.init)
        module = importlib.util.module_from_spec(spec)
        with mock.patch.object(spec.loader, "source_to_code", side_effect=AssertionError("compiled again")):
            spec.loader.exec_module(module)
        self.assertEqual(module.VALUE, 1)

    def test_the_manifest_holds_the_shipped_bytes(self):
        recorded = {entry["path"].casefold(): entry["sha256"] for entry in self.manifest["files"]}
        name = _cached(self.init).relative_to(self.output).as_posix().casefold()
        self.assertEqual(recorded[name], package_windows.sha256(_cached(self.init)))

    def test_sources_that_do_not_compile_and_the_tests_ship_as_source(self):
        module = self.output / "Mod" / "FoamCAD"
        for source in (module / "broken.py", module / "Test" / "t.py"):
            with self.subTest(source=source.name):
                self.assertTrue(source.is_file())
                self.assertFalse(_cached(source).exists())

    def test_a_source_replaced_after_staging_is_found(self):
        self.init.write_bytes(b"VALUE = 9\n")
        self.assertEqual(package_windows.bytecode_problems(self.output), ["Mod/FoamCAD/Init.py"])
        _cached(self.init).unlink()
        self.assertEqual(package_windows.bytecode_problems(self.output), ["Mod/FoamCAD/Init.py"])


if __name__ == "__main__":
    unittest.main()
