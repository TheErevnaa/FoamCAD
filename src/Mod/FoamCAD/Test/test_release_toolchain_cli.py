# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pinned toolchain policy and distribution CLI extension tests."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from foamcad.release.model import digest_file
from foamcad.release.toolchain import HostToolchainObservation, ToolObservation, ToolRequirement, ToolchainError, campaign, compare_host_tools, evaluate_host


ZERO = "0" * 64
ONE = "1" * 64
NOW = 10_000_000_000
MODULE_ROOT = Path(__file__).resolve().parents[1]


def requirement(**changes):
    values = dict(tool_id="cmake", product="CMake", version="4.0.0", executable="bin/cmake.exe", executable_sha256=ZERO, architecture="x64", purpose="configure builds")
    values.update(changes)
    return ToolRequirement(**values)


def observed(**changes):
    values = dict(tool_id="cmake", product="CMake", version="4.0.0", executable="bin/cmake.exe", executable_sha256=ZERO, architecture="x64", signature_valid=True, publisher="Kitware", version_output_sha256=ONE)
    values.update(changes)
    return ToolObservation(**values)


def host(number: int, **changes):
    values = dict(observation_id=f"tools-{number}", host_id=f"host-{number}", image_id=f"image-{number}", environment_sha256=ZERO, tools=(observed(),), captured_ns=NOW + number)
    values.update(changes)
    return HostToolchainObservation(**values)


class ToolchainTests(unittest.TestCase):
    def test_matching_host_passes(self):
        self.assertEqual(evaluate_host((requirement(),), host(1))["decision"], "pass")

    def test_missing_tool_fails(self):
        result = evaluate_host((requirement(),), host(1, tools=()))
        self.assertTrue(any("missing" in item for item in result["findings"]))

    def test_unapproved_tool_fails(self):
        extra = observed(tool_id="shell", product="Shell", executable="bin/shell.exe")
        result = evaluate_host((requirement(),), host(1, tools=(observed(), extra)))
        self.assertTrue(any("unapproved" in item for item in result["findings"]))

    def test_digest_mismatch_fails(self):
        result = evaluate_host((requirement(),), host(1, tools=(observed(executable_sha256=ONE),)))
        self.assertTrue(any("sha256 mismatch" in item for item in result["findings"]))

    def test_invalid_signature_fails(self):
        result = evaluate_host((requirement(),), host(1, tools=(observed(signature_valid=False),)))
        self.assertTrue(any("signature" in item for item in result["findings"]))

    def test_two_host_two_image_campaign_passes(self):
        self.assertEqual(campaign((requirement(),), (host(1), host(2)))["decision"], "pass")

    def test_same_image_campaign_fails(self):
        result = campaign((requirement(),), (host(1), host(2, image_id="image-1")))
        self.assertTrue(any("images" in item for item in result["failures"]))

    def test_host_comparison_detects_drift(self):
        changed = host(2, tools=(observed(version="4.0.1"),))
        self.assertEqual(compare_host_tools(host(1), changed), ("tool observation differs between hosts: cmake",))

    def test_invalid_architecture_rejected(self):
        with self.assertRaises(ToolchainError):
            requirement(architecture="x86")


def load_packaging_module():
    path = MODULE_ROOT / "Distribution/release_packaging.py"
    spec = importlib.util.spec_from_file_location("foamcad_release_packaging_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class PackagingCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = load_packaging_module()

    def test_resources_command_audits_packaged_contracts(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "resources.json"
            code = self.cli.main(["resources", str(MODULE_ROOT / "Resources"), "--output", str(output)])
            self.assertEqual(code, 0)
            value = json.loads(output.read_text("utf-8"))
            self.assertTrue(value["ok"])
            self.assertGreater(len(value["schemas"]), 30)
            self.assertEqual(len(value["templates"]), 8)

    def test_artifact_diff_command_reports_change(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            left = root / "left.json"
            right = root / "right.json"
            output = root / "diff.json"
            common = {"manifest_sha256": ZERO, "source_revision": "abcdef0", "profile": "standard"}
            left.write_text(json.dumps(common | {"entries": [{"path": "bin/app.exe", "sha256": ZERO, "size": 1}]}), "utf-8")
            right.write_text(json.dumps(common | {"entries": [{"path": "bin/app.exe", "sha256": ONE, "size": 1}]}), "utf-8")
            self.assertEqual(self.cli.main(["artifact-diff", str(left), str(right), "--output", str(output)]), 2)
            self.assertEqual(json.loads(output.read_text("utf-8"))["decision"], "fail")

    def test_source_material_command_passes_complete_archive(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "source.zip"
            with zipfile.ZipFile(archive, "w") as package:
                package.writestr("src/main.cpp", "int main(){}")
            (root / "BUILDING.md").write_text("Build with the pinned compiler.\n", "utf-8")
            catalog = root / "catalog.json"
            catalog.write_text(json.dumps({"components": [{"component_id": "component", "version": "1", "license_expression": "MIT", "source_archive": "source.zip", "source_sha256": digest_file(archive), "build_instructions": "BUILDING.md"}]}), "utf-8")
            output = root / "audit.json"
            self.assertEqual(self.cli.main(["source-material", str(root), str(catalog), "--output", str(output)]), 0)
            self.assertEqual(json.loads(output.read_text("utf-8"))["decision"], "pass")

    def test_cli_catches_unknown_input(self):
        with tempfile.TemporaryDirectory() as temporary:
            missing = Path(temporary) / "missing.json"
            self.assertEqual(self.cli.main(["artifact-diff", str(missing), str(missing)]), 2)


if __name__ == "__main__":
    unittest.main()
