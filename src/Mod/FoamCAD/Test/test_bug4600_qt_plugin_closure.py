# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4600: the DLLs the staged Qt plugins import are staged too.

The 1.1.0 zip shipped bin/plugins/imageformats/qwebp.dll but not the libwebpdemux.dll it imports: Qt skipped the
plugin and a WebP texture decoded to None. The PE closure scanned only the top-level binaries.
"""

import importlib.util
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("foamcad_package_windows_4600",
                                              HERE / "Distribution" / "package_windows.py")
package_windows = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(package_windows)

PIXI = Path(os.environ.get("PYTHONHOME", ""))
PLUGINS = PIXI / "Library" / "lib" / "qt6" / "plugins"


class QtPluginImportsAreStaged(unittest.TestCase):
    def test_qwebp_brings_libwebpdemux(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build, dependencies = root / "build", root / "dependencies"
            for payload in package_windows.PAYLOAD_DIRS:
                (build / payload).mkdir(parents=True)
            (build / "bin" / "FoamCADCmd.exe").write_bytes(b"prototype")
            (dependencies / "Lib").mkdir(parents=True)
            plugins = dependencies / "Library" / "lib" / "qt6" / "plugins"
            (plugins / "platforms").mkdir(parents=True)
            (plugins / "platforms" / "qwindows.dll").write_bytes(b"plugin")
            (plugins / "imageformats").mkdir()
            (plugins / "imageformats" / "qwebp.dll").write_bytes(b"plugin")
            (dependencies / "Library" / "bin").mkdir(parents=True)
            (dependencies / "Library" / "bin" / "libwebpdemux.dll").write_bytes(b"dll")
            imports = {"qwebp.dll": {"libwebpdemux.dll", "KERNEL32.dll"}}

            with mock.patch.object(package_windows, "pe_dependencies",
                                   lambda binary, _inspector: imports.get(binary.name.lower(), set())):
                manifest = package_windows.stage_bundle(build, dependencies, root / "staged", inspector="dumpbin")

            paths = {entry["path"] for entry in manifest["files"]}
            self.assertIn("bin/plugins/imageformats/qwebp.dll", paths)
            self.assertIn("bin/libwebpdemux.dll", paths)
            self.assertIn("qwebp.dll", manifest["pe_files_inspected"])

    @unittest.skipUnless(shutil.which("dumpbin") and (PLUGINS / "imageformats" / "qwebp.dll").is_file(),
                         "needs dumpbin and the pixi runtime")
    def test_the_real_plugin_closure_resolves(self):
        # Every import of the shipped plugin groups is either a Windows DLL or found in the runtime.
        index = package_windows._index_dlls([PIXI / "Library" / "bin", PIXI / "DLLs", PIXI])
        queue = [p for group in package_windows.QT_PLUGIN_GROUPS for p in (PLUGINS / group).glob("*.dll")]
        seen, missing, reached = set(), set(), set()
        while queue:
            binary = queue.pop()
            if binary in seen:
                continue
            seen.add(binary)
            for name in package_windows.pe_dependencies(binary, "dumpbin"):
                lower = name.lower()
                if lower in package_windows.SYSTEM_DLLS or lower.startswith(("api-ms-win-", "ext-ms-")):
                    continue
                if lower not in index:
                    missing.add(lower)
                elif lower not in reached:
                    reached.add(lower)
                    queue.append(index[lower])
        self.assertEqual(missing, set())
        self.assertIn("libwebpdemux.dll", reached)


if __name__ == "__main__":
    unittest.main()
