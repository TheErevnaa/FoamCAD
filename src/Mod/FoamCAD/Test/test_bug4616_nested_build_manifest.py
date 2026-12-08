# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4616: the bundle's nested Mod/FoamCAD/.build_manifest.json hashes the bytes the bundle ships.

The 1.1.0 zip carried one file whose content differed from the build tree copy the nested manifest had hashed
(3,479 of 3,480 digests matched). Staging now refreshes the nested digests, and the relocation check refuses a
bundle whose nested manifest disagrees with its files.
"""

import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / "Distribution" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


package_windows = _load("foamcad_package_windows_4616", "package_windows.py")
build_integrity = _load("foamcad_build_integrity_4616", "build_integrity.py")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


class NestedBuildManifestMatchesTheBundle(unittest.TestCase):
    def _build(self, root):
        build, dependencies = root / "build", root / "dependencies"
        for payload in package_windows.PAYLOAD_DIRS:
            (build / payload).mkdir(parents=True)
        (build / "bin" / "FoamCADCmd.exe").write_bytes(b"prototype")
        module = build / "Mod" / "FoamCAD"
        (module / "Test").mkdir(parents=True)
        (module / "Init.py").write_bytes(b"# init\n")
        (module / "Test" / "t.py").write_bytes(b"# committed\n")
        hashes = {"Init.py": _sha(b"# init\n"), "Test/t.py": _sha(b"# worktree copy\r\n")}  # stale digest
        (module / ".build_manifest.json").write_text(json.dumps(
            {"schema": 1, "tree_digest": build_integrity.tree_digest(hashes), "source_revision": "abc",
             "files": hashes}, indent=0, sort_keys=True), "utf-8")
        (dependencies / "Lib").mkdir(parents=True)
        platforms = dependencies / "Library" / "lib" / "qt6" / "plugins" / "platforms"
        platforms.mkdir(parents=True)
        (platforms / "qwindows.dll").write_bytes(b"plugin")
        return build, dependencies

    def test_staging_refreshes_the_nested_digests(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build, dependencies = self._build(root)
            output = root / "staged"
            manifest = package_windows.stage_bundle(build, dependencies, output, inspector=None)

            nested = json.loads((output / "Mod" / "FoamCAD" / ".build_manifest.json").read_text("utf-8"))
            self.assertEqual(nested["files"]["Test/t.py"], _sha(b"# committed\n"))
            self.assertEqual(nested["tree_digest"], build_integrity.tree_digest(nested["files"]))
            self.assertEqual(nested["source_revision"], "abc")
            # the outer manifest records the refreshed nested file
            outer = {entry["path"]: entry["sha256"] for entry in manifest["files"]}
            self.assertEqual(outer["Mod/FoamCAD/.build_manifest.json"],
                             package_windows.sha256(output / "Mod" / "FoamCAD" / ".build_manifest.json"))
            self.assertEqual(package_windows.refresh_build_manifest(output, check_only=True), [])

    def test_relocation_check_refuses_a_stale_nested_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build, dependencies = self._build(root)
            output = root / "staged"
            package_windows.stage_bundle(build, dependencies, output, inspector=None)
            # a file replaced after staging, with the outer manifest rewritten but not the nested one (1.1.0)
            (output / "Mod" / "FoamCAD" / "Test" / "t.py").write_bytes(b"# replaced\n")
            outer = json.loads((output / "bundle-manifest.json").read_text("utf-8"))
            for entry in outer["files"]:
                path = output / entry["path"]
                entry["size"], entry["sha256"] = path.stat().st_size, package_windows.sha256(path)
            (output / "bundle-manifest.json").write_text(json.dumps(outer), "utf-8")

            with self.assertRaisesRegex(RuntimeError, r"\.build_manifest\.json does not match.*Test/t\.py"):
                package_windows.verify_relocated(output)


if __name__ == "__main__":
    unittest.main()
