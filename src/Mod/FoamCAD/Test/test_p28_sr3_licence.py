# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 section 1: ShowRoom (LGPL-2.1-or-later) and Display Tools (MIT) in FoamCAD's licensing terms."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
REPOSITORY = MODULE.parents[2]
SPEC = importlib.util.spec_from_file_location("foamcad_license_audit_p28", MODULE / "Distribution" / "license_audit.py")
license_audit = importlib.util.module_from_spec(SPEC)


def setUpModule():  # noqa: N802 - unittest hook
    sys.modules[SPEC.name] = license_audit  # dataclasses look their module up while it loads
    try:
        SPEC.loader.exec_module(license_audit)
    finally:
        del sys.modules[SPEC.name]


class LicenceTextTests(unittest.TestCase):
    def test_mit_notice_ships_in_licenses(self):
        text = (REPOSITORY / "LICENSES" / "MIT-DisplayTools.txt").read_text(encoding="utf-8")
        self.assertIn("Copyright (c) 2025 [OficineRobotica]", text)
        self.assertIn("Permission is hereby granted, free of charge", text)

    def test_notice_has_the_display_effects_paragraph(self):
        text = (MODULE / "Distribution" / "NOTICE.txt").read_text(encoding="utf-8")
        for term in ("Display effects", "ShowRoom", "OficineRobotica", "LGPL-2.1-or-later",
                     "https://github.com/oficinerobotica/ShowRoom", "Display Tools", "MIT",
                     "LICENSES/MIT-DisplayTools.txt"):
            self.assertIn(term, text)

    def test_about_copyright_names_both(self):
        text = (MODULE / "Distribution" / "branding.xml").read_text(encoding="utf-8")
        self.assertIn("ShowRoom (C) 2025-2026 OficineRobotica", text)
        self.assertIn("Display Tools", text)

    def test_catalog_rows(self):
        catalog = json.loads((MODULE / "Resources" / "notice-catalog.template.json").read_text(encoding="utf-8"))
        rows = {row["name"]: row for row in catalog["components"]}
        self.assertEqual(rows["ShowRoom"]["license_expression"], "LGPL-2.1-or-later")
        self.assertEqual(rows["Display Tools"]["license_expression"], "MIT")
        for row in rows.values():
            self.assertTrue((REPOSITORY / row["license_text_path"]).is_file(), row["license_text_path"])
            self.assertTrue(set(catalog["component_fields"]) <= set(row))

    def test_packaging_copies_the_mit_text(self):
        text = (MODULE / "Distribution" / "package_windows.py").read_text(encoding="utf-8")
        self.assertIn('"MIT-DisplayTools.txt"', text)


class AuditTests(unittest.TestCase):
    def audit(self, notice_text):
        with tempfile.TemporaryDirectory() as temporary:
            stage = Path(temporary) / "stage"
            (stage / "LICENSES").mkdir(parents=True)
            (stage / "NOTICE.txt").write_text(notice_text, encoding="utf-8")
            (stage / "LICENSES" / "MIT-DisplayTools.txt").write_text(
                (REPOSITORY / "LICENSES" / "MIT-DisplayTools.txt").read_text(encoding="utf-8"), encoding="utf-8")
            sbom = Path(temporary) / "sbom.json"
            sbom.write_text(json.dumps({"bomFormat": "CycloneDX", "metadata": {"component": {
                "name": "FoamCAD", "version": "1", "licenses": [{"license": {"id": "LGPL-2.1-or-later"}}]}},
                "components": []}), encoding="utf-8")
            return license_audit.audit(stage, sbom, source_url="u", source_revision="r")

    def test_rules_list_showroom_and_display_tools(self):
        rules = {rule.identifier: rule for rule in license_audit.RULES}
        self.assertEqual(rules["showroom"].license_expression, "LGPL-2.1-or-later")
        self.assertEqual(rules["display-tools"].license_expression, "MIT")

    def test_shipped_notice_covers_both(self):
        notice = (MODULE / "Distribution" / "NOTICE.txt").read_text(encoding="utf-8")
        result = self.audit(notice)
        coverage = {item["rule"]: item for item in result["rule_notice_coverage"]}
        self.assertEqual(coverage["showroom"]["missing_notice_terms"], [])
        self.assertEqual(coverage["display-tools"]["missing_notice_terms"], [])
        self.assertIn("LICENSES/MIT-DisplayTools.txt", [item["path"] for item in result["notice_inventory"]])

    def test_missing_paragraph_is_a_finding(self):
        coverage = {item["rule"]: item for item in self.audit("FoamCAD LGPL")["rule_notice_coverage"]}
        self.assertIn("showroom", coverage["showroom"]["missing_notice_terms"])


if __name__ == "__main__":
    unittest.main()
