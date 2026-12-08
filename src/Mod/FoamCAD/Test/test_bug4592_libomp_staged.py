# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4592: the bundle ships libomp.dll, the target of every export libiomp5md.dll forwards.

Without it the first threaded MKL call (numpy.linalg.inv, assembly solve, camera render worker) ended the process
with 0xC06D007F. Forwarded exports appear in no import table, so the PE closure never found it.
"""

import importlib.util
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("foamcad_package_windows_4592",
                                              HERE / "Distribution" / "package_windows.py")
package_windows = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(package_windows)

PIXI_BIN = Path(os.environ.get("PYTHONHOME", "")) / "Library" / "bin"


def minimal_tree(root):
    build, dependencies = root / "build", root / "dependencies"
    for payload in package_windows.PAYLOAD_DIRS:
        (build / payload).mkdir(parents=True)
    (build / "bin" / "FoamCADCmd.exe").write_bytes(b"prototype")
    (dependencies / "Lib").mkdir(parents=True)
    platforms = dependencies / "Library" / "lib" / "qt6" / "plugins" / "platforms"
    platforms.mkdir(parents=True)
    (platforms / "qwindows.dll").write_bytes(b"plugin")
    (dependencies / "Library" / "bin").mkdir(parents=True)
    return build, dependencies


class LibompIsStaged(unittest.TestCase):
    def test_libomp_is_a_runtime_loaded_dll(self):
        self.assertIn("libomp.dll", package_windows.RUNTIME_LOADED_DLLS)

    def test_staging_copies_libomp_beside_libiomp5md(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build, dependencies = minimal_tree(root)
            for name in ("libiomp5md.dll", "libomp.dll"):
                (dependencies / "Library" / "bin" / name).write_bytes(b"dll")
            manifest = package_windows.stage_bundle(build, dependencies, root / "staged", inspector=None)
            paths = {entry["path"] for entry in manifest["files"]}
            self.assertIn("bin/libiomp5md.dll", paths)
            self.assertIn("bin/libomp.dll", paths)

    def test_the_relocation_probe_exercises_threaded_mkl(self):
        source = (HERE / "Distribution" / "package_windows.py").read_text("utf-8")
        self.assertIn("numpy.linalg.inv(numpy.eye(4))", source)

    @unittest.skipUnless(shutil.which("dumpbin") and (PIXI_BIN / "libiomp5md.dll").is_file(),
                         "needs dumpbin and the pixi runtime")
    def test_every_forward_target_of_a_runtime_loaded_dll_is_staged(self):
        staged = set()
        for pattern in package_windows.RUNTIME_LOADED_DLLS:
            staged |= {p.name.lower() for p in PIXI_BIN.glob(pattern)}
        for name in sorted(staged):
            out = subprocess.run(["dumpbin", "/exports", str(PIXI_BIN / name)], capture_output=True, text=True,
                                 errors="replace").stdout
            modules = {line.split("forwarded to ", 1)[1].rstrip(") ").rsplit(".", 1)[0].lower()
                       for line in out.splitlines() if "forwarded to " in line}
            targets = {m if m.endswith(".dll") else m + ".dll" for m in modules}
            missing = {t for t in targets if t not in staged and t not in package_windows.SYSTEM_DLLS
                       and not t.startswith(("api-ms-win-", "ext-ms-"))}
            self.assertEqual(missing, set(), name)


if __name__ == "__main__":
    unittest.main()
