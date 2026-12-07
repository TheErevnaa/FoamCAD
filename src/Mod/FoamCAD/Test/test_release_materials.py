# SPDX-License-Identifier: LGPL-2.1-or-later
"""Packaged templates, corresponding source, and installer compile tests."""

from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from foamcad.release.installer_compile import CompileObservation, CompilerIdentity, InstallerCompileError, evaluate as evaluate_compile, reproducibility
from foamcad.release.model import ReleaseDataError, digest_file
from foamcad.release.schemas import SCHEMAS, SchemaRegistry, audit_schema_directory
from foamcad.release.source_material import SourceComponent, SourceMaterialError, audit as audit_source, compare_to_sbom
from foamcad.release.templates import TEMPLATES, TemplateError, TemplateRegistry, audit_template_directory


ZERO = "0" * 64
ONE = "1" * 64
NOW = 10_000_000_000
MODULE_ROOT = Path(__file__).resolve().parents[1]
RESOURCE_ROOT = MODULE_ROOT / "Resources"
SCHEMA_ROOT = RESOURCE_ROOT / "schemas"


class TemplateTests(unittest.TestCase):
    def test_every_packaged_template_loads(self):
        registry = TemplateRegistry(RESOURCE_ROOT)
        self.assertEqual(len(registry.inventory()), len(TEMPLATES))
        self.assertEqual(audit_template_directory(RESOURCE_ROOT), ())

    def test_templates_are_non_evidentiary(self):
        registry = TemplateRegistry(RESOURCE_ROOT)
        for descriptor in TEMPLATES:
            value = registry.load(descriptor.name)
            self.assertIs(value["template_only"], True)
            self.assertNotIn("decision", value)
            self.assertNotIn("evidence_sha256", value)

    def test_unknown_template_rejected(self):
        with self.assertRaises(TemplateError):
            TemplateRegistry(RESOURCE_ROOT).load("unknown")

    def test_format_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for descriptor in TEMPLATES:
                value = {"format": descriptor.format, "version": 1, "template_only": True}
                if descriptor.name == "runtime-stage-plan":
                    value["format"] = "wrong"
                (root / descriptor.filename).write_text(json.dumps(value), "utf-8")
            with self.assertRaises(TemplateError):
                TemplateRegistry(root).load("runtime-stage-plan")

    def test_evidentiary_field_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            descriptor = TEMPLATES[0]
            value = {"format": descriptor.format, "version": 1, "template_only": True, "decision": "pass"}
            (root / descriptor.filename).write_text(json.dumps(value), "utf-8")
            with self.assertRaises(TemplateError):
                TemplateRegistry(root).load(descriptor.name)

    def test_schema_registry_is_complete_after_extension(self):
        registry = SchemaRegistry(SCHEMA_ROOT)
        self.assertEqual(len(registry.inventory()), len(SCHEMAS))
        self.assertEqual(audit_schema_directory(SCHEMA_ROOT), ())


class SourceMaterialTests(unittest.TestCase):
    def make_component(self, root: Path, **changes):
        archive = root / "source/component.zip"
        archive.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive, "w") as package:
            package.writestr("component/README.md", "source")
            package.writestr("component/src/main.cpp", "int main() {}")
        instructions = root / "source/BUILDING.md"
        instructions.write_text("Use the pinned toolchain and run the listed commands.\n", "utf-8")
        values = dict(
            component_id="component-1", version="1.2.3", license_expression="LGPL-2.1-or-later",
            source_archive="source/component.zip", source_sha256=digest_file(archive),
            build_instructions="source/BUILDING.md",
        )
        values.update(changes)
        return SourceComponent(**values)

    def test_complete_source_material_passes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = audit_source(root, (self.make_component(root),))
            self.assertEqual(result["decision"], "pass")
            self.assertFalse(result["findings"])

    def test_changed_archive_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            component = self.make_component(root)
            (root / component.source_archive).write_bytes(b"changed")
            result = audit_source(root, (component,))
            self.assertEqual(result["decision"], "fail")
            self.assertTrue(any("digest mismatch" in item for item in result["findings"]))

    def test_missing_build_instructions_fail(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            component = self.make_component(root)
            (root / component.build_instructions).unlink()
            self.assertTrue(any("build instructions" in item for item in audit_source(root, (component,))["findings"]))

    def test_archive_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            component = self.make_component(root)
            archive = root / component.source_archive
            with zipfile.ZipFile(archive, "w") as package:
                package.writestr("../escape", "bad")
            component = SourceComponent(**({**component.__dict__, "source_sha256": digest_file(archive)}))
            self.assertTrue(any("unsafe source archive member" in item for item in audit_source(root, (component,))["findings"]))

    def test_case_collision_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            component = self.make_component(root)
            archive = root / component.source_archive
            with zipfile.ZipFile(archive, "w") as package:
                package.writestr("src/A.cpp", "a")
                package.writestr("src/a.cpp", "b")
            component = SourceComponent(**({**component.__dict__, "source_sha256": digest_file(archive)}))
            self.assertTrue(any("collision" in item for item in audit_source(root, (component,))["findings"]))

    def test_sbom_comparison_is_bidirectional(self):
        with tempfile.TemporaryDirectory() as temporary:
            component = self.make_component(Path(temporary))
            findings = compare_to_sbom((component,), ("different",))
            self.assertEqual(len(findings), 2)

    def test_invalid_digest_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(ReleaseDataError):
                self.make_component(Path(temporary), source_sha256="bad")


class InstallerCompileTests(unittest.TestCase):
    def observation(self, output: Path, **changes):
        values = dict(
            observation_id="compile-1", candidate_id="rc-1", source_sha256=ZERO,
            payload_manifest_sha256=ONE, compiler=CompilerIdentity("NSIS", "3.10", ZERO, ONE),
            argv=("makensis.exe", "/V4", "installer.nsi"), exit_code=0,
            stdout_sha256=ZERO, stderr_sha256=ZERO, output_sha256=digest_file(output),
            output_size=output.stat().st_size, duration_ms=100, host_id="host-a",
            started_ns=NOW, ended_ns=NOW + 1,
        )
        values.update(changes)
        return CompileObservation(**values)

    def test_matching_compile_passes(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "FoamCAD-setup.exe"
            output.write_bytes(b"MZ compiled installer")
            result = evaluate_compile(self.observation(output), output, expected_candidate="rc-1", expected_source_sha256=ZERO, expected_payload_sha256=ONE)
            self.assertEqual(result["decision"], "pass")

    def test_changed_output_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "installer.exe"
            output.write_bytes(b"first")
            observation = self.observation(output)
            output.write_bytes(b"second")
            self.assertEqual(evaluate_compile(observation, output, expected_candidate="rc-1", expected_source_sha256=ZERO, expected_payload_sha256=ONE)["decision"], "fail")

    def test_nonzero_exit_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "installer.exe"
            output.write_bytes(b"output")
            result = evaluate_compile(self.observation(output, exit_code=1), output, expected_candidate="rc-1", expected_source_sha256=ZERO, expected_payload_sha256=ONE)
            self.assertTrue(any("exited" in item for item in result["failures"]))

    def test_shell_metacharacters_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "installer.exe"
            output.write_bytes(b"output")
            with self.assertRaises(InstallerCompileError):
                self.observation(output, argv=("makensis.exe", "installer.nsi && bad.exe"))

    def test_two_host_reproducibility_passes(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "installer.exe"
            output.write_bytes(b"same")
            left = self.observation(output)
            right = self.observation(output, observation_id="compile-2", host_id="host-b")
            self.assertEqual(reproducibility((left, right))["decision"], "pass")

    def test_same_host_reproducibility_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "installer.exe"
            output.write_bytes(b"same")
            left = self.observation(output)
            right = self.observation(output, observation_id="compile-2")
            self.assertTrue(any("independent hosts" in item for item in reproducibility((left, right))["failures"]))


if __name__ == "__main__":
    unittest.main()
