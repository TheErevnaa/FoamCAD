# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure checks for the WP-A5 Windows packaging prototype."""

from __future__ import annotations

import importlib.util
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "foamcad_package_windows", HERE / "Distribution" / "package_windows.py"
)
package_windows = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(package_windows)


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / "Distribution" / filename)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


upgrade_windows = _load("foamcad_upgrade_windows", "upgrade_windows.py")
release_evidence = _load("foamcad_release_evidence", "release_evidence.py")
sign_release = _load("foamcad_sign_release", "sign_release.py")


def _bundle(root, version, content):
    root.mkdir(parents=True, exist_ok=True)
    payload = root / "bin" / "FoamCAD.exe"
    payload.parent.mkdir()
    payload.write_bytes(content)
    manifest = {
        "product": "FoamCAD",
        "version": version,
        "files": [{
            "path": "bin/FoamCAD.exe",
            "size": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        }],
    }
    (root / "bundle-manifest.json").write_text(json.dumps(manifest), "utf-8")


class TestWindowsPackaging(unittest.TestCase):
    def test_system_dlls_are_never_bundled(self):
        self.assertIn("kernel32.dll", package_windows.SYSTEM_DLLS)
        self.assertIn("user32.dll", package_windows.SYSTEM_DLLS)
        self.assertIn("opengl32.dll", package_windows.SYSTEM_DLLS)  # BUG-196: Qt 6 imports
        self.assertIn("dxgi.dll", package_windows.SYSTEM_DLLS)
        self.assertIn("propsys.dll", package_windows.SYSTEM_DLLS)  # BUG-2176: Python 3.14 _wmi.pyd imports it
        self.assertIn("windowscodecs.dll", package_windows.SYSTEM_DLLS)  # r46 q22: FoamCADThumbnail.dll imports it

    def test_payload_has_every_foamcad_runtime_root(self):
        self.assertEqual(
            package_windows.PAYLOAD_DIRS, ("bin", "Mod", "lib", "data", "Ext")
        )

    def test_hash_is_stable(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "x"
            path.write_bytes(b"foamcad")
            first = package_windows.sha256(path)
            self.assertEqual(first, package_windows.sha256(path))
            path.write_bytes(b"FoamCAD")
            self.assertNotEqual(first, package_windows.sha256(path))

    def test_nsis_prototype_requires_a_staged_tree(self):
        text = (HERE / "Distribution" / "FoamCAD-installer.nsi").read_text("utf-8")
        self.assertIn("STAGE_DIR", text)
        self.assertIn("WriteUninstaller", text)
        self.assertIn("foamcad.bat", text)

    def test_every_pyside_module_the_product_imports_joins_the_closure(self):
        # BUG-4578: a PySide6 module outside the closure ships without its Qt DLL ("DLL load failed").
        import re
        module_root = Path(__file__).resolve().parents[1]
        dotted = re.compile(r"PySide6?\.(Qt[A-Za-z0-9]+)")
        listed = re.compile(r"from PySide6? import ([A-Za-z0-9_, ]+)")
        used = set()
        for folder in ("foamcad", "Gui", "Host"):
            for source in (module_root / folder).rglob("*.py"):
                text = source.read_text("utf-8", errors="replace")
                used |= set(dotted.findall(text))
                for names in listed.findall(text):
                    used |= {name.split()[0] for name in names.split(",") if name.strip().startswith("Qt")}
        self.assertIn("QtTest", used)
        self.assertEqual(used - set(package_windows.PYSIDE_CLOSURE_MODULES), set())

    def test_minimal_bundle_is_staged_and_manifested(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build = root / "build"
            dependencies = root / "dependencies"
            output = root / "staged"
            for payload in package_windows.PAYLOAD_DIRS:
                (build / payload).mkdir(parents=True)
            (build / "bin" / "FoamCADCmd.exe").write_bytes(b"prototype")
            for leftover in ("launch.log", "test.FCStd", "sScale.foamcad", "t.20261129-190135.foamcad.bak"):
                (build / "bin" / leftover).write_bytes(b"run output")  # BUG-4575
            (build / "Mod" / "FoamCAD.py").write_text("# staged\n", "utf-8")
            (dependencies / "Lib").mkdir(parents=True)
            (dependencies / "Lib" / "os.py").write_text("# stdlib\n", "utf-8")
            (dependencies / "DLLs").mkdir()  # BUG-197: stdlib extension modules
            (dependencies / "DLLs" / "unicodedata.pyd").write_bytes(b"pyd")
            (dependencies / "DLLs" / "_testcapi.pyd").write_bytes(b"pyd")
            # BUG-4577: Qt 6's plugins live in Library/lib/qt6/plugins; without them the stager refuses.
            with self.assertRaisesRegex(RuntimeError, "Qt platform plugins"):
                package_windows.stage_bundle(build, dependencies, root / "no-plugins", inspector=None)
            platforms = dependencies / "Library" / "lib" / "qt6" / "plugins" / "platforms"
            platforms.mkdir(parents=True)
            (platforms / "qwindows.dll").write_bytes(b"plugin")

            manifest = package_windows.stage_bundle(
                build, dependencies, output, inspector=None
            )

            paths = {entry["path"] for entry in manifest["files"]}
            casefolded_paths = {path.casefold() for path in paths}
            self.assertEqual(manifest["version"], package_windows.product_version(build))
            self.assertIn("bin/FoamCADCmd.exe", paths)
            self.assertIn(package_windows.MCP_LAUNCHER, paths)  # BUG-4576
            self.assertIn("bin/plugins/platforms/qwindows.dll", paths)  # BUG-4577
            self.assertIn("Plugins = plugins", (output / "bin" / "qt.conf").read_text("ascii"))
            self.assertFalse({p for p in paths if p.startswith("bin/") and not p.endswith((".exe", ".dll", ".pyd"))} & {"bin/launch.log", "bin/test.FCStd", "bin/sScale.foamcad", "bin/t.20261129-190135.foamcad.bak"})
            self.assertIn("Mod/FoamCAD.py", paths)
            self.assertIn("bin/unicodedata.pyd", paths)
            self.assertNotIn("bin/_testcapi.pyd", paths)
            # Lib and lib are the same directory on the Windows target.
            self.assertIn("lib/os.py", casefolded_paths)
            written = (output / "bundle-manifest.json").read_text("utf-8")
            self.assertIn('\"product\": \"FoamCAD\"', written)

    def test_upgrade_and_rollback_are_transactional(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            current, candidate = root / "install", root / "candidate"
            snapshot, failed = root / "rollback", root / "failed"
            _bundle(current, "0.9.0", b"old")
            _bundle(candidate, "0.10.0", b"new")
            self.assertEqual(
                upgrade_windows.upgrade(current, candidate, snapshot),
                ("0.9.0", "0.10.0"),
            )
            self.assertEqual((current / "bin/FoamCAD.exe").read_bytes(), b"new")
            self.assertEqual(
                upgrade_windows.rollback(current, snapshot, failed),
                ("0.10.0", "0.9.0"),
            )
            self.assertEqual((current / "bin/FoamCAD.exe").read_bytes(), b"old")

    def test_tampered_upgrade_is_refused_before_install_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            current, candidate = root / "install", root / "candidate"
            _bundle(current, "0.9.0", b"old")
            _bundle(candidate, "0.10.0", b"new")
            (candidate / "bin/FoamCAD.exe").write_bytes(b"tampered")
            with self.assertRaisesRegex(upgrade_windows.UpgradeError, "verification"):
                upgrade_windows.upgrade(current, candidate, root / "rollback")
            self.assertEqual((current / "bin/FoamCAD.exe").read_bytes(), b"old")

    def test_signing_requires_sha256_https_and_a_real_thumbprint(self):
        artifact = Path("FoamCAD.exe")
        command = sign_release.sign_command(
            "signtool", artifact, thumbprint="A" * 40, timestamp_url="https://timestamp.test"
        )
        self.assertIn("SHA256", command)
        with self.assertRaises(ValueError):
            sign_release.sign_command(
                "signtool", artifact, thumbprint="not-a-thumbprint",
                timestamp_url="https://timestamp.test",
            )
        with self.assertRaises(ValueError):
            sign_release.sign_command(
                "signtool", artifact, thumbprint="A" * 40, timestamp_url="http://insecure.test"
            )

    def test_release_evidence_is_deterministic_and_reports_missing_notices(self):
        with tempfile.TemporaryDirectory() as directory:
            stage = Path(directory)
            _bundle(stage, "0.10.0", b"release")
            sbom1, report1 = release_evidence.generate(
                stage, source_url="https://example.test/source", source_revision="abc123"
            )
            sbom2, report2 = release_evidence.generate(
                stage, source_url="https://example.test/source", source_revision="abc123"
            )
            self.assertEqual(sbom1, sbom2)
            self.assertEqual(report1, report2)
            self.assertEqual(report1["status"], "fail")
            self.assertEqual(report1["file_inventory"]["coverage"], "complete")
            self.assertEqual(report1["file_inventory"]["native_files"], 1)
            native = [item for item in sbom1["components"] if item["type"] == "file"]
            self.assertEqual(len(native), 1)
            self.assertEqual(native[0]["name"], "FoamCAD.exe")
            self.assertTrue(sbom1["dependencies"][0]["dependsOn"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
