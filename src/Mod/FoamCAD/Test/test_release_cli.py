# SPDX-License-Identifier: LGPL-2.1-or-later
"""Command-line qualification entry-point tests."""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


CLI_PATH = Path(__file__).parents[1] / "Distribution" / "release_qualification.py"
SPEC = importlib.util.spec_from_file_location("foamcad_release_qualification_cli", CLI_PATH)
CLI = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(CLI)


class ParserTests(unittest.TestCase):
    def test_parser_exposes_all_local_controls(self):
        parser = CLI.parser()
        subcommands = next(
            action for action in parser._actions
            if action.__class__.__name__ == "_SubParsersAction"
        ).choices
        self.assertEqual(
            set(subcommands),
            {
                "specs",
                "evidence-verify",
                "seal-verify",
                "recovery-discover",
                "sbom",
                "archive-seal",
                "archive-verify",
                "schema-audit",
                "policy-audit",
                "documentation-audit",
                "installer-audit",
                "confidentiality-audit",
                "security-audit",
            },
        )

    def test_missing_subcommand_is_usage_error(self):
        with self.assertRaises(SystemExit) as raised:
            CLI.parser().parse_args([])
        self.assertEqual(raised.exception.code, 2)


class CommandTests(unittest.TestCase):
    def test_specs_emit_template_not_external_results(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "specs.json"
            self.assertEqual(CLI.main(["specs", "--output", str(output)]), 0)
            value = json.loads(output.read_text("utf-8"))
            self.assertFalse(value["external_results_supplied"])
            self.assertEqual(value["status"], "template-only")
            self.assertEqual(len(value["journeys"]), 4)

    def test_schema_audit_passes_shipped_registry(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "schemas.json"
            schemas = Path(__file__).parents[1] / "Resources" / "schemas"
            code = CLI.main(["schema-audit", str(schemas), "--output", str(output)])
            value = json.loads(output.read_text("utf-8"))
            self.assertEqual(code, 0)
            self.assertEqual(value["decision"], "pass")
            self.assertGreaterEqual(len(value["schemas"]), 14)

    def test_policy_audit_passes_frozen_policy(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "policy-audit.json"
            policy = Path(__file__).parents[1] / "Resources" / "release-policy.json"
            code = CLI.main(["policy-audit", str(policy), "--output", str(output)])
            value = json.loads(output.read_text("utf-8"))
            self.assertEqual(code, 0)
            self.assertEqual(value["weakening"], [])

    def test_confidentiality_failure_returns_two(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "customer.FCStd").write_bytes(b"authoring")
            output = root / "result.json"
            code = CLI.main([
                "confidentiality-audit",
                str(root),
                "runtime",
                "--output",
                str(output),
            ])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(output.read_text("utf-8"))["decision"], "fail")

    def test_archive_round_trip(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "artifact.bin").write_bytes(b"payload")
            self.assertEqual(CLI.main(["archive-seal", str(root), "rc-1"]), 0)
            output = root.parent / f"{root.name}-verify.json"
            code = CLI.main(["archive-verify", str(root), "--output", str(output)])
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(output.read_text("utf-8"))["ok"])

    def test_controlled_error_returns_two(self):
        with tempfile.TemporaryDirectory() as temporary:
            missing = Path(temporary) / "missing-policy.json"
            self.assertEqual(CLI.main(["policy-audit", str(missing)]), 2)


if __name__ == "__main__":
    unittest.main()
