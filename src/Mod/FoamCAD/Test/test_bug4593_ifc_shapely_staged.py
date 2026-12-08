# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4593: the bundle ships every third-party package the IFC importer's ifcopenshell helpers import.

The 1.1.0 zip opened an IFC file, then PUB.IFC_IMPORT rolled back on ``import ifcopenshell.util.element``:
"No module named 'shapely'".
"""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("foamcad_package_windows_4593",
                                              HERE / "Distribution" / "package_windows.py")
package_windows = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(package_windows)

# ifcopenshell imports lark inside try/except (stream parsing, unused by FoamCAD) and prints "No stream support".
OPTIONAL = {"lark"}
_PROBE = r"""
import json, os, sys
before = set(sys.modules)
import ifcopenshell, ifcopenshell.geom, ifcopenshell.util.element, ifcopenshell.util.unit
import ifcopenshell.util.placement, ifcopenshell.util.classification
tops = set()
for name in set(sys.modules) - before:
    path = getattr(sys.modules[name], "__file__", None) or ""
    if "site-packages" in path:
        tops.add(name.split(".")[0])
print(json.dumps(sorted(tops)))
"""


class IfcHelpersShipTheirPackages(unittest.TestCase):
    def test_shapely_is_staged_and_joins_the_closure(self):
        self.assertIn("shapely", package_windows.PYTHON_PACKAGES)
        self.assertIn("shapely", package_windows.CLOSURE_PACKAGES)  # lib.pyd imports geos_c.dll

    @unittest.skipUnless(importlib.util.find_spec("ifcopenshell"), "needs the pixi runtime's ifcopenshell")
    def test_every_package_the_ifc_reader_imports_is_staged(self):
        out = subprocess.run([sys.executable, "-c", _PROBE], capture_output=True, text=True, timeout=300)
        self.assertEqual(out.returncode, 0, out.stderr)
        imported = set(json.loads(out.stdout.strip().splitlines()[-1]))
        self.assertIn("shapely", imported)
        self.assertEqual(imported - set(package_windows.PYTHON_PACKAGES) - OPTIONAL, set())

    def test_staging_copies_shapely(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build, dependencies = root / "build", root / "dependencies"
            for payload in package_windows.PAYLOAD_DIRS:
                (build / payload).mkdir(parents=True)
            (build / "bin" / "FoamCADCmd.exe").write_bytes(b"prototype")
            shapely = dependencies / "Lib" / "site-packages" / "shapely"
            shapely.mkdir(parents=True)
            (shapely / "__init__.py").write_text("# shapely\n", "utf-8")
            platforms = dependencies / "Library" / "lib" / "qt6" / "plugins" / "platforms"
            platforms.mkdir(parents=True)
            (platforms / "qwindows.dll").write_bytes(b"plugin")
            manifest = package_windows.stage_bundle(build, dependencies, root / "staged", inspector=None)
            paths = {entry["path"].casefold() for entry in manifest["files"]}
            self.assertIn("lib/site-packages/shapely/__init__.py", paths)

    def test_the_relocation_probe_imports_the_element_helper(self):
        self.assertIn("import ifcopenshell.util.element",
                      (HERE / "Distribution" / "package_windows.py").read_text("utf-8"))


if __name__ == "__main__":
    unittest.main()
