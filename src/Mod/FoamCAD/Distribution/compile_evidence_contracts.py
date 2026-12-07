# SPDX-License-Identifier: LGPL-2.1-or-later
"""Generate portable evidence-contract schemas and the compiled catalog.

Generated resources are deterministic and reviewed in source control.  This
script is intentionally dependency-free so the release engineer can reproduce
them from a copied source tree before any build environment exists.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

from foamcad.release.evidence_contract_policy import (  # noqa: E402
    MISSING_SCHEMA_NAMES,
    compiled_contract_catalog,
)
from foamcad.release.model import atomic_json  # noqa: E402


SCHEMA = "https://json-schema.org/draft/2020-12/schema"
BASE_ID = "https://foamcad.invalid/schemas/"
SHA = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
REVISION = {"type": "string", "pattern": "^(unknown|[0-9a-f]{40,64})$"}
IDENTIFIER = {"type": "string", "pattern": "^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"}


REQUIRED_BY_FORMAT = {
    "foamcad.confidentiality-review": {
        "approved": {"const": True}, "open_blockers": {"const": 0},
        "reviewer_id": IDENTIFIER,
    },
    "foamcad.documentation-audit": {
        "tutorials_validated": {"const": True}, "support_procedures_validated": {"const": True},
        "failures": {"type": "array", "maxItems": 0},
    },
    "foamcad.gui-evidence": {
        "display_backed": {"const": True}, "assertions": {"type": "integer", "minimum": 26},
        "failures": {"type": "array", "maxItems": 0},
    },
    "foamcad.integration-campaign": {
        "journeys": {"type": "array", "minItems": 3, "uniqueItems": True},
        "passed_journeys": {"type": "integer", "minimum": 3}, "exports_validated": {"const": True},
        "failures": {"type": "array", "maxItems": 0},
    },
    "foamcad.migration-campaign": {
        "cells": {"type": "array", "minItems": 30, "uniqueItems": True},
        "passed_cells": {"type": "integer", "minimum": 30},
        "failures": {"type": "array", "maxItems": 0},
    },
    "foamcad.operations-campaign": {
        "rehearsals": {"type": "array", "minItems": 10, "uniqueItems": True},
        "passed_rehearsals": {"type": "integer", "minimum": 10},
        "failures": {"type": "array", "maxItems": 0},
    },
    "foamcad.package-qualification": {
        "zip_passed": {"const": True}, "installer_passed": {"const": True},
        "signatures_passed": {"const": True}, "relocation_passed": {"const": True},
        "failures": {"type": "array", "maxItems": 0},
    },
    "foamcad.parity-campaign": {
        "required_operations": {"type": "integer", "minimum": 104},
        "target_operations": {"const": 0}, "contract_divergences": {"const": 0},
        "unattended_cycles": {"type": "integer", "minimum": 3},
        "gui_record": SHA, "headless_record": SHA,
    },
    "foamcad.performance-campaign": {
        "thresholds_frozen": {"const": True}, "interactive_part_limit": {"const": 1000},
        "assembly_classes": {"type": "array", "minItems": 4, "uniqueItems": True},
        "large_viewport_measured": {"const": True},
        "deferred_dimensions": {"type": "array", "maxItems": 0},
        "failures": {"type": "array", "maxItems": 0},
    },
    "foamcad.profile-campaign": {
        "profiles": {"type": "array", "minItems": 3, "uniqueItems": True},
        "hosts": {"type": "array", "minItems": 2, "uniqueItems": True},
        "attestations": {"type": "array", "minItems": 6, "uniqueItems": True},
        "failures": {"type": "array", "maxItems": 0},
    },
    "foamcad.promotion-lock": {
        "gates_passed": {"type": "array", "minItems": 9, "uniqueItems": True},
        "rc1": {"const": True}, "rc2": {"const": True}, "rc3": {"const": True},
        "blocking_findings": {"const": 0}, "locked": {"const": True},
    },
    "foamcad.recovery-campaign": {
        "cells": {"type": "array", "minItems": 27, "uniqueItems": True},
        "passed_cells": {"type": "integer", "minimum": 27}, "data_loss_events": {"const": 0},
        "failures": {"type": "array", "maxItems": 0},
    },
    "foamcad.security-audit": {
        "threat_review_passed": {"const": True}, "confidentiality_review_passed": {"const": True},
        "extension_review_passed": {"const": True}, "open_blockers": {"const": 0},
    },
    "foamcad.signing-evidence": {
        "signed_files": {"type": "array", "minItems": 1, "uniqueItems": True},
        "timestamped": {"const": True}, "trusted_on_clean_host": {"const": True},
        "certificate_valid": {"const": True}, "failures": {"type": "array", "maxItems": 0},
    },
}


def artifact_schema(schema_name: str, artifact_format: str) -> dict:
    specific = REQUIRED_BY_FORMAT[artifact_format]
    properties = {
        "format": {"const": artifact_format},
        "version": {"const": 1},
        "candidate_id": IDENTIFIER,
        "source_revision": REVISION,
        "created_ns": {"type": "integer", "minimum": 1},
        "decision": {"enum": ["pass", "fail", "incomplete", "blocked"]},
    } | specific
    return {
        "$schema": SCHEMA,
        "$id": BASE_ID + f"{schema_name}.schema.json",
        "title": f"FoamCAD {artifact_format} evidence",
        "type": "object",
        "additionalProperties": False,
        "required": ["format", "version", "candidate_id", "source_revision", "created_ns", "decision", *specific],
        "properties": properties,
    }


def catalog_schema() -> dict:
    return {
        "$schema": SCHEMA, "$id": BASE_ID + "evidence-contract-catalog.schema.json",
        "title": "FoamCAD evidence contract catalog", "type": "object", "additionalProperties": False,
        "required": ["format", "version", "catalog_id", "policy_sha256", "artifact_contracts", "task_contracts", "aggregates", "independence", "catalog_sha256"],
        "properties": {
            "format": {"const": "foamcad.evidence-contract-catalog"}, "version": {"const": 1},
            "catalog_id": IDENTIFIER, "policy_sha256": SHA, "catalog_sha256": SHA,
            "artifact_contracts": {"type": "array", "minItems": 1, "items": {"type": "object"}},
            "task_contracts": {"type": "array", "minItems": 1, "items": {"type": "object"}},
            "aggregates": {"type": "array", "minItems": 1, "items": {"type": "object"}},
            "independence": {"type": "array", "items": {"type": "object"}},
        },
    }


def evaluation_schema() -> dict:
    finding = {
        "type": "object", "additionalProperties": False,
        "required": ["finding_id", "code", "severity", "path", "message", "expected", "observed"],
        "properties": {
            "finding_id": IDENTIFIER, "code": IDENTIFIER, "severity": {"enum": ["blocker", "error", "warning"]},
            "path": {"type": "string", "maxLength": 512}, "message": {"type": "string", "maxLength": 4000},
            "expected": {}, "observed": {},
        },
    }
    return {
        "$schema": SCHEMA, "$id": BASE_ID + "evidence-acceptance-result.schema.json",
        "title": "FoamCAD evidence acceptance result", "type": "object", "additionalProperties": False,
        "required": ["format", "version", "campaign_id", "candidate_id", "source_revision", "spec_sha256", "catalog_sha256", "artifact", "evaluation", "decision"],
        "properties": {
            "format": {"const": "foamcad.evidence-acceptance-result"}, "version": {"const": 1},
            "campaign_id": IDENTIFIER, "candidate_id": IDENTIFIER, "source_revision": REVISION,
            "spec_sha256": SHA, "catalog_sha256": SHA, "artifact": {"type": "string"},
            "decision": {"enum": ["pass", "fail"]},
            "evaluation": {
                "type": "object", "additionalProperties": False,
                "required": ["contract_id", "artifact_format", "artifact_sha256", "producer_id", "environment_id", "host_id", "operator_id", "organization_id", "toolchain_sha256", "created_ns", "evaluated_ns", "findings", "decision", "evaluation_sha256"],
                "properties": {
                    "contract_id": IDENTIFIER, "artifact_format": IDENTIFIER, "artifact_sha256": SHA,
                    "producer_id": IDENTIFIER, "environment_id": IDENTIFIER, "host_id": IDENTIFIER,
                    "operator_id": {"type": "string"}, "organization_id": {"type": "string"},
                    "toolchain_sha256": {"oneOf": [{"const": ""}, SHA]},
                    "created_ns": {"type": "integer", "minimum": 1}, "evaluated_ns": {"type": "integer", "minimum": 1},
                    "findings": {"type": "array", "items": finding}, "decision": {"enum": ["pass", "fail"]},
                    "evaluation_sha256": SHA,
                },
            },
        },
    }


def simple_schema(name: str, artifact_format: str, required: list[str], properties: dict) -> dict:
    base = {
        "format": {"const": artifact_format}, "version": {"const": 1},
        "created_ns": {"type": "integer", "minimum": 1}, "decision": {"enum": ["pass", "fail", "incomplete"]},
    }
    return {
        "$schema": SCHEMA, "$id": BASE_ID + f"{name}.schema.json", "type": "object", "additionalProperties": False,
        "required": ["format", "version", *required], "properties": base | properties,
    }


def generated_schemas() -> dict[str, dict]:
    values = {f"{name}.schema.json": artifact_schema(name, artifact_format) for artifact_format, name in MISSING_SCHEMA_NAMES.items()}
    values |= {
        "evidence-contract-catalog.schema.json": catalog_schema(),
        "evidence-acceptance-result.schema.json": evaluation_schema(),
        "evidence-contract-coverage.schema.json": simple_schema("evidence-contract-coverage", "foamcad.evidence-contract-coverage", ["campaign_id", "spec_sha256", "catalog_sha256", "failures", "decision"], {
            "campaign_id": IDENTIFIER, "spec_sha256": SHA, "catalog_sha256": SHA,
            "task_count": {"type": "integer", "minimum": 0}, "proof_count": {"type": "integer", "minimum": 0},
            "required_format_count": {"type": "integer", "minimum": 0}, "contract_format_count": {"type": "integer", "minimum": 0},
            "failures": {"type": "array", "items": {"type": "string"}}, "coverage_sha256": SHA,
        }),
        "evidence-campaign-evaluation.schema.json": simple_schema("evidence-campaign-evaluation", "foamcad.evidence-campaign-evaluation", ["campaign_id", "candidate_id", "source_revision", "spec_sha256", "catalog_sha256", "task_evaluations", "aggregates", "independence", "evaluated_ns", "decision", "evaluation_sha256"], {
            "campaign_id": IDENTIFIER, "candidate_id": IDENTIFIER, "source_revision": REVISION, "spec_sha256": SHA,
            "catalog_sha256": SHA, "task_evaluations": {"type": "array", "items": {"type": "object"}},
            "aggregates": {"type": "array", "items": {"type": "object"}}, "independence": {"type": "array", "items": {"type": "object"}},
            "evaluated_ns": {"type": "integer", "minimum": 1}, "evaluation_sha256": SHA,
        }),
        "evidence-campaign-dashboard.schema.json": simple_schema("evidence-campaign-dashboard", "foamcad.evidence-campaign-dashboard", ["campaign_id", "candidate_id", "source_revision", "evaluation_sha256", "completion_percent", "passed_tasks", "required_tasks", "gates", "release_candidates", "stages", "independence", "blockers", "missing", "decision", "dashboard_sha256"], {
            "campaign_id": IDENTIFIER, "candidate_id": IDENTIFIER, "source_revision": REVISION, "evaluation_sha256": SHA,
            "completion_percent": {"type": "number", "minimum": 0, "maximum": 100}, "passed_tasks": {"type": "integer", "minimum": 0},
            "required_tasks": {"type": "integer", "minimum": 1}, "gates": {"type": "object"}, "release_candidates": {"type": "object"},
            "stages": {"type": "object"}, "independence": {"type": "array"}, "blockers": {"type": "array"}, "missing": {"type": "array"}, "dashboard_sha256": SHA,
        }),
        "evidence-contract-store-audit.schema.json": simple_schema("evidence-contract-store-audit", "foamcad.evidence-contract-store-audit", ["root", "failures", "decision", "created_ns", "audit_sha256"], {
            "root": {"type": "string"}, "catalog_sha256": SHA, "artifacts": {"type": "integer", "minimum": 0},
            "evaluations": {"type": "integer", "minimum": 0}, "events": {"type": "integer", "minimum": 0},
            "failures": {"type": "array", "items": {"type": "string"}}, "audit_sha256": SHA,
        }),
        "contracted-evidence-acceptance.schema.json": simple_schema("contracted-evidence-acceptance", "foamcad.contracted-evidence-acceptance", ["task_id", "artifact_path", "artifact_custody", "evaluation_custody", "campaign_attachment", "evaluation", "receipt", "campaign_generation", "decision"], {
            "task_id": IDENTIFIER, "artifact_path": {"type": "string", "minLength": 1},
            "artifact_custody": {"type": "object"}, "evaluation_custody": {"type": "object"},
            "campaign_attachment": {"type": "object"}, "evaluation": {"type": "object"},
            "receipt": {"type": "object"}, "campaign_generation": {"type": "integer", "minimum": 1},
        }),
        "contracted-task-finish.schema.json": simple_schema("contracted-task-finish", "foamcad.contracted-task-finish", ["task_id", "proof", "campaign_generation", "decision"], {
            "task_id": IDENTIFIER, "proof": {"type": "object"},
            "campaign_generation": {"type": "integer", "minimum": 1},
        }),
    }
    return values


def compile_resources(root: Path) -> dict:
    schema_root = root / "schemas"
    schema_root.mkdir(parents=True, exist_ok=True)
    schemas = generated_schemas()
    for filename, value in sorted(schemas.items()):
        atomic_json(schema_root / filename, value)
    catalog = compiled_contract_catalog()
    atomic_json(root / "evidence-contract-catalog.json", catalog)
    return {
        "schemas": len(schemas), "catalog": str(root / "evidence-contract-catalog.json"),
        "catalog_sha256": catalog["catalog_sha256"], "artifact_contracts": len(catalog["artifact_contracts"]),
        "task_contracts": len(catalog["task_contracts"]), "aggregates": len(catalog["aggregates"]),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resources", type=Path, default=MODULE / "Resources")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    if args.check:
        expected_schemas = generated_schemas()
        expected_catalog = compiled_contract_catalog()
        failures = []
        for filename, expected in sorted(expected_schemas.items()):
            path = args.resources / "schemas" / filename
            if not path.is_file() or json.loads(path.read_text("utf-8")) != expected:
                failures.append(str(path))
        catalog_path = args.resources / "evidence-contract-catalog.json"
        if not catalog_path.is_file() or json.loads(catalog_path.read_text("utf-8")) != expected_catalog:
            failures.append(str(catalog_path))
        print(json.dumps({"decision": "pass" if not failures else "fail", "mismatches": failures}, indent=2))
        return 0 if not failures else 1
    print(json.dumps(compile_resources(args.resources), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
