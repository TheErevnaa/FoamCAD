# SPDX-License-Identifier: LGPL-2.1-or-later
"""Closure worker execution, imports, reports, and exchange bundle tests."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))
if str(MODULE / "Distribution") not in sys.path:
    sys.path.insert(0, str(MODULE / "Distribution"))

from foamcad.release.control import (  # noqa: E402
    CampaignSpec,
    ControlError,
    Decision,
    RetryPolicy,
    TaskSpec,
    TaskState,
    create_snapshot,
    lease,
)
from foamcad.release.control_bundle import (  # noqa: E402
    create_request_bundle,
    extract_request,
    inspect_bundle,
)
from foamcad.release.control_recipe import (  # noqa: E402
    ArtifactExpectation,
    CommandStep,
    ExecutionRecipe,
)
from foamcad.release.control_recipe_catalog import (  # noqa: E402
    ArtifactTemplate,
    RecipeCatalog,
    RecipeTemplate,
    StepTemplate,
    render_template,
)
from control_executor import (  # noqa: E402
    execute_recipe,
    execute_step,
    inspect_artifacts,
)
from foamcad.release.control_import import (  # noqa: E402
    ImportPolicy,
    import_inventory,
    import_receipt,
    inspect_artifact,
)
from foamcad.release.control_policy import ClosurePolicy, campaign_spec  # noqa: E402
from foamcad.release.control_report import (  # noqa: E402
    blockers,
    execution_waves,
    longest_path,
    ownership,
    progress,
    remaining_critical_path,
)
from foamcad.release.schemas import SchemaRegistry  # noqa: E402


REVISION = "b0434f78d14a08dc567af825e812019e81883dbf"
SHA_A = "a" * 64
SHA_B = "b" * 64


def execution_spec(now_ns: int) -> CampaignSpec:
    return CampaignSpec(
        "execution-campaign",
        "candidate-one",
        REVISION,
        SHA_A,
        (
            TaskSpec(
                "execute",
                "Execute recipe",
                "assurance",
                "C",
                required_formats=("foamcad.source-baseline",),
                capabilities=("python",),
                timeout_seconds=300,
                retry=RetryPolicy(2, True, True),
            ),
        ),
        now_ns,
    )


def active_lease(spec: CampaignSpec, now_ns: int):
    snapshot = create_snapshot(spec, now_ns=now_ns)
    snapshot = lease(
        spec,
        snapshot,
        "execute",
        worker_id="worker-one",
        worker_environment_sha256=SHA_A,
        nonce_sha256=SHA_B,
        worker_capabilities=("python",),
        now_ns=now_ns + 1,
    )
    return snapshot.record("execute").lease


def recipe(spec: CampaignSpec) -> ExecutionRecipe:
    script = (
        "import json,pathlib; "
        "p=pathlib.Path('result.json'); "
        f"p.write_text(json.dumps({{'format':'foamcad.source-baseline','version':1,'source_revision':'{REVISION}','decision':'pass'}}))"
    )
    return ExecutionRecipe(
        "recipe-one",
        "execute",
        REVISION,
        spec.spec_sha256,
        (CommandStep("generate", ("python", "-c", script), "work", 30),),
        (ArtifactExpectation("baseline", "work/result.json", "foamcad.source-baseline"),),
    )


class CommandModelTests(unittest.TestCase):
    def test_empty_argv_rejected(self):
        with self.assertRaises(ControlError):
            CommandStep("step", (), "work", 30)

    def test_unsafe_workdir_rejected(self):
        with self.assertRaises(Exception):
            CommandStep("step", ("python",), "../outside", 30)

    def test_sensitive_environment_rejected(self):
        with self.assertRaises(ControlError):
            CommandStep("step", ("python",), "work", 30, environment=(("GITHUB_TOKEN", "secret"),))

    def test_duplicate_environment_rejected(self):
        with self.assertRaises(Exception):
            CommandStep("step", ("python",), "work", 30, environment=(("MODE", "a"), ("MODE", "b")))

    def test_timeout_bounds(self):
        with self.assertRaises(ControlError):
            CommandStep("step", ("python",), "work", 0)

    def test_output_bounds(self):
        with self.assertRaises(ControlError):
            CommandStep("step", ("python",), "work", 30, output_limit_bytes=10)

    def test_artifact_path_rejected(self):
        with self.assertRaises(Exception):
            ArtifactExpectation("artifact", "../escape", "foamcad.test")

    def test_artifact_size_bounds(self):
        with self.assertRaises(ControlError):
            ArtifactExpectation("artifact", "output/file", "foamcad.test", 10, 1)

    def test_recipe_requires_step(self):
        spec = execution_spec(time.time_ns())
        with self.assertRaises(ControlError):
            ExecutionRecipe("recipe", "execute", REVISION, spec.spec_sha256, (), ())

    def test_duplicate_artifact_paths(self):
        spec = execution_spec(time.time_ns())
        step = CommandStep("step", ("python", "--version"), "work", 30)
        one = ArtifactExpectation("one", "output/file", "foamcad.one")
        two = ArtifactExpectation("two", "output/file", "foamcad.two")
        with self.assertRaises(Exception):
            ExecutionRecipe("recipe", "execute", REVISION, spec.spec_sha256, (step,), (one, two))

    def test_recipe_template_render(self):
        spec = execution_spec(time.time_ns())
        template = RecipeTemplate(
            "execute-template",
            "execute",
            (StepTemplate("run", ("python", "{SCRIPT}")),),
            (ArtifactTemplate("baseline", "output/{NAME}", "foamcad.source-baseline"),),
            ("SCRIPT", "NAME"),
        )
        rendered = render_template(spec, template, {"SCRIPT": "script.py", "NAME": "result.json"})
        self.assertEqual(rendered.steps[0].argv, ("python", "script.py"))
        self.assertEqual(rendered.artifacts[0].path, "output/result.json")

    def test_recipe_template_missing_variable(self):
        spec = execution_spec(time.time_ns())
        template = RecipeTemplate(
            "execute-template", "execute",
            (StepTemplate("run", ("python", "{SCRIPT}")),),
            (ArtifactTemplate("baseline", "output/result", "foamcad.source-baseline"),),
            ("SCRIPT",),
        )
        with self.assertRaises(ControlError):
            render_template(spec, template, {})

    def test_recipe_template_undeclared_placeholder(self):
        with self.assertRaises(ControlError):
            RecipeTemplate(
                "template", "execute",
                (StepTemplate("run", ("python", "{SCRIPT}")),),
                (),
                (),
            )

    def test_recipe_catalog_audit(self):
        spec = execution_spec(time.time_ns())
        template = RecipeTemplate(
            "execute-template", "execute",
            (StepTemplate("run", ("python", "--version")),),
            (ArtifactTemplate("baseline", "output/result", "foamcad.source-baseline"),),
        )
        catalog = RecipeCatalog((template,))
        self.assertEqual(catalog.audit(spec)["decision"], "pass")
        self.assertEqual(catalog.for_task("execute"), template)

    def test_recipe_template_environment_render(self):
        spec = execution_spec(time.time_ns())
        template = RecipeTemplate(
            "environment-template", "execute",
            (StepTemplate("run", ("python", "--version"), environment=(("MODE", "{MODE}"),)),),
            (ArtifactTemplate("baseline", "output/result", "foamcad.source-baseline"),),
            ("MODE",),
        )
        rendered = render_template(spec, template, {"MODE": "qualification"})
        self.assertEqual(rendered.steps[0].environment, (("MODE", "qualification"),))

    def test_recipe_template_unexpected_variable(self):
        spec = execution_spec(time.time_ns())
        template = RecipeTemplate(
            "fixed-template", "execute",
            (StepTemplate("run", ("python", "--version")),),
            (ArtifactTemplate("baseline", "output/result", "foamcad.source-baseline"),),
        )
        with self.assertRaises(ControlError):
            render_template(spec, template, {"EXTRA": "not-declared"})

    def test_recipe_template_empty_variable(self):
        spec = execution_spec(time.time_ns())
        template = RecipeTemplate(
            "variable-template", "execute",
            (StepTemplate("run", ("python", "{SCRIPT}")),),
            (ArtifactTemplate("baseline", "output/result", "foamcad.source-baseline"),),
            ("SCRIPT",),
        )
        with self.assertRaises(ControlError):
            render_template(spec, template, {"SCRIPT": ""})

    def test_recipe_template_unsupported_braces(self):
        spec = execution_spec(time.time_ns())
        template = RecipeTemplate(
            "variable-template", "execute",
            (StepTemplate("run", ("python", "{SCRIPT}")),),
            (ArtifactTemplate("baseline", "output/result", "foamcad.source-baseline"),),
            ("SCRIPT",),
        )
        with self.assertRaises(ControlError):
            render_template(spec, template, {"SCRIPT": "script-{unsafe}.py"})

    def test_recipe_template_unused_variable(self):
        with self.assertRaises(ControlError):
            RecipeTemplate(
                "unused-template", "execute",
                (StepTemplate("run", ("python", "--version")),),
                (),
                ("UNUSED",),
            )

    def test_recipe_template_invalid_variable_name(self):
        with self.assertRaises(ControlError):
            RecipeTemplate(
                "invalid-template", "execute",
                (StepTemplate("run", ("python", "{VALID}")),),
                (),
                ("not-upper",),
            )

    def test_recipe_template_duplicate_steps(self):
        step = StepTemplate("run", ("python", "--version"))
        with self.assertRaises(Exception):
            RecipeTemplate("duplicate-step-template", "execute", (step, step), ())

    def test_recipe_template_duplicate_artifacts(self):
        artifact = ArtifactTemplate("baseline", "output/result", "foamcad.source-baseline")
        with self.assertRaises(Exception):
            RecipeTemplate(
                "duplicate-artifact-template", "execute",
                (StepTemplate("run", ("python", "--version")),),
                (artifact, artifact),
            )

    def test_recipe_catalog_duplicate_task_rejected(self):
        step = (StepTemplate("run", ("python", "--version")),)
        artifacts = (ArtifactTemplate("baseline", "output/result", "foamcad.source-baseline"),)
        one = RecipeTemplate("template-one", "execute", step, artifacts)
        two = RecipeTemplate("template-two", "execute", step, artifacts)
        with self.assertRaises(Exception):
            RecipeCatalog((one, two))

    def test_recipe_catalog_unknown_lookup(self):
        catalog = RecipeCatalog()
        with self.assertRaises(ControlError):
            catalog.template("missing")
        with self.assertRaises(ControlError):
            catalog.for_task("missing")

    def test_recipe_catalog_reports_unknown_task(self):
        spec = execution_spec(time.time_ns())
        template = RecipeTemplate(
            "unknown-template", "unknown-task",
            (StepTemplate("run", ("python", "--version")),),
            (),
        )
        audit = RecipeCatalog((template,)).audit(spec)
        self.assertEqual(audit["decision"], "fail")
        self.assertEqual(audit["unknown_tasks"], ["unknown-task"])

    def test_recipe_catalog_reports_missing_format(self):
        spec = execution_spec(time.time_ns())
        template = RecipeTemplate(
            "missing-format-template", "execute",
            (StepTemplate("run", ("python", "--version")),),
            (ArtifactTemplate("other", "output/other", "foamcad.other"),),
        )
        audit = RecipeCatalog((template,)).audit(spec)
        self.assertEqual(audit["decision"], "fail")
        self.assertEqual(audit["format_failures"][0]["task_id"], "execute")

    def test_recipe_template_digest_is_deterministic(self):
        template = RecipeTemplate(
            "digest-template", "execute",
            (StepTemplate("run", ("python", "--version")),),
            (ArtifactTemplate("baseline", "output/result", "foamcad.source-baseline"),),
        )
        self.assertEqual(template.template_sha256, template.template_sha256)
        self.assertEqual(len(template.template_sha256), 64)


class ExecutorTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temporary.name) / "workspace"
        self.workspace.mkdir()
        for name in ("input", "work", "output", "logs"):
            (self.workspace / name).mkdir()
        self.now_ns = time.time_ns()
        self.spec = execution_spec(self.now_ns)
        self.lease = active_lease(self.spec, self.now_ns)
        self.recipe = recipe(self.spec)

    def tearDown(self):
        self.temporary.cleanup()

    def test_execute_recipe(self):
        result = execute_recipe(
            self.spec,
            self.lease,
            self.recipe,
            workspace=self.workspace,
            allowed_tools={"python": sys.executable},
        )
        self.assertEqual(result["decision"], "pass")
        self.assertEqual(result["artifacts"][0]["artifact_format"], "foamcad.source-baseline")
        self.assertTrue((self.workspace / "logs/generate.stdout.log").is_file())

    def test_tool_allowlist(self):
        with self.assertRaises(ControlError):
            execute_recipe(self.spec, self.lease, self.recipe, workspace=self.workspace, allowed_tools={})

    def test_recipe_binding(self):
        wrong = replace(self.recipe, spec_sha256=SHA_B)
        with self.assertRaises(ControlError):
            execute_recipe(self.spec, self.lease, wrong, workspace=self.workspace, allowed_tools={"python": sys.executable})

    def test_dirty_workspace(self):
        (self.workspace / "unexpected.txt").write_text("dirty", "utf-8")
        with self.assertRaises(ControlError):
            execute_recipe(self.spec, self.lease, self.recipe, workspace=self.workspace, allowed_tools={"python": sys.executable})

    def test_nonzero_exit(self):
        step = CommandStep("fail", ("python", "-c", "raise SystemExit(7)"), "work", 30)
        result = execute_step(step, workspace=self.workspace, logs=self.workspace / "logs", allowed_tools={"python": sys.executable})
        self.assertEqual(result["returncode"], 7)
        self.assertEqual(result["decision"], "fail")

    def test_expected_nonzero_exit(self):
        step = CommandStep("expected", ("python", "-c", "raise SystemExit(7)"), "work", 30, expected_exit_codes=(7,))
        result = execute_step(step, workspace=self.workspace, logs=self.workspace / "logs", allowed_tools={"python": sys.executable})
        self.assertEqual(result["decision"], "pass")

    def test_output_limit(self):
        step = CommandStep("noisy", ("python", "-c", "print('x'*5000)"), "work", 30, output_limit_bytes=1024)
        result = execute_step(step, workspace=self.workspace, logs=self.workspace / "logs", allowed_tools={"python": sys.executable})
        self.assertTrue(result["output_exceeded"])
        self.assertEqual(result["decision"], "fail")

    def test_cancel(self):
        cancel = threading.Event()
        cancel.set()
        step = CommandStep("sleep", ("python", "-c", "import time; time.sleep(5)"), "work", 30)
        result = execute_step(step, workspace=self.workspace, logs=self.workspace / "logs", allowed_tools={"python": sys.executable}, cancel_event=cancel)
        self.assertTrue(result["cancelled"])

    def test_missing_artifact(self):
        artifacts, failures = inspect_artifacts(
            self.workspace,
            (ArtifactExpectation("missing", "output/missing", "foamcad.test"),),
        )
        self.assertEqual(artifacts, [])
        self.assertTrue(failures)

    def test_small_artifact(self):
        path = self.workspace / "output/small"
        path.write_bytes(b"x")
        artifacts, failures = inspect_artifacts(
            self.workspace,
            (ArtifactExpectation("small", "output/small", "foamcad.test", minimum_bytes=2),),
        )
        self.assertEqual(len(artifacts), 1)
        self.assertTrue(failures)


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.schemas = SchemaRegistry(MODULE / "Resources" / "schemas")
        now = time.time_ns()
        self.spec = CampaignSpec(
            "import-campaign",
            "candidate-one",
            REVISION,
            SHA_A,
            (TaskSpec("sbom", "Import SBOM", "security", "I", required_formats=("CycloneDX",)),),
            now,
        )
        self.now = now + 10_000_000
        self.path = self.root / "sbom.json"
        self.path.write_text(json.dumps({
            "bomFormat": "CycloneDX",
            "specVersion": "1.5",
            "version": 1,
            "source_revision": REVISION,
            "candidate_id": "candidate-one",
            "decision": "pass",
            "created_ns": now,
        }), "utf-8")
        self.policy = ImportPolicy("producer", "environment", False, True, True, require_embedded_candidate=True)

    def tearDown(self):
        self.temporary.cleanup()

    def test_inspect(self):
        value, descriptor, digest = inspect_artifact(self.path, schemas=self.schemas)
        self.assertEqual(descriptor.name, "sbom")
        self.assertEqual(len(digest), 64)
        self.assertEqual(value["decision"], "pass")

    def test_import_receipt(self):
        item = import_receipt(
            self.spec, "sbom", self.path, schemas=self.schemas, policy=self.policy,
            receipt_id="receipt-sbom", verified=True, now_ns=self.now,
        )
        self.assertEqual(item.artifact_format, "CycloneDX")
        self.assertEqual(item.decision, Decision.PASS)

    def test_revision_mismatch(self):
        value = json.loads(self.path.read_text("utf-8"))
        value["source_revision"] = "c" * 40
        self.path.write_text(json.dumps(value), "utf-8")
        with self.assertRaises(ControlError):
            import_receipt(self.spec, "sbom", self.path, schemas=self.schemas, policy=self.policy, receipt_id="receipt", verified=True, now_ns=self.now)

    def test_candidate_mismatch(self):
        value = json.loads(self.path.read_text("utf-8"))
        value["candidate_id"] = "other"
        self.path.write_text(json.dumps(value), "utf-8")
        with self.assertRaises(ControlError):
            import_receipt(self.spec, "sbom", self.path, schemas=self.schemas, policy=self.policy, receipt_id="receipt", verified=True, now_ns=self.now)

    def test_failure_artifact_rejected(self):
        value = json.loads(self.path.read_text("utf-8"))
        value["decision"] = "fail"
        self.path.write_text(json.dumps(value), "utf-8")
        with self.assertRaises(ControlError):
            import_receipt(self.spec, "sbom", self.path, schemas=self.schemas, policy=self.policy, receipt_id="receipt", verified=True, now_ns=self.now)

    def test_stale_artifact_rejected(self):
        policy = replace(self.policy, maximum_age_seconds=60)
        with self.assertRaises(ControlError):
            import_receipt(self.spec, "sbom", self.path, schemas=self.schemas, policy=policy, receipt_id="receipt", verified=True, now_ns=self.now + 61 * 1_000_000_000)

    def test_inventory_collects_failures(self):
        result = import_inventory(
            self.spec,
            {"sbom": self.path, "missing-task": self.path},
            schemas=self.schemas,
            policy_for_task=lambda _: self.policy,
            now_ns=self.now,
        )
        self.assertEqual(result["decision"], "fail")
        self.assertEqual(len(result["receipts"]), 1)
        self.assertEqual(len(result["failures"]), 1)


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.policy = ClosurePolicy(include_product_integration=False, include_completed_soak=False)
        self.spec = campaign_spec("candidate", REVISION, policy=self.policy, created_ns=time.time_ns())
        self.snapshot = create_snapshot(self.spec)

    def test_execution_waves_cover_graph(self):
        waves = execution_waves(self.spec)
        flattened = [task for wave in waves for task in wave]
        self.assertEqual(set(flattened), {item.task_id for item in self.spec.tasks})
        self.assertEqual(len(flattened), len(set(flattened)))

    def test_longest_path(self):
        path, seconds = longest_path(self.spec)
        self.assertTrue(path)
        self.assertGreater(seconds, 0)
        for prior, current in zip(path, path[1:]):
            self.assertIn(prior, self.spec.task(current).dependencies)

    def test_custom_negative_duration(self):
        with self.assertRaises(ValueError):
            longest_path(self.spec, {self.spec.tasks[0].task_id: -1})

    def test_remaining_path(self):
        path, seconds = remaining_critical_path(self.spec, self.snapshot)
        self.assertTrue(path)
        self.assertGreater(seconds, 0)

    def test_blockers(self):
        rows = blockers(self.spec, self.snapshot)
        self.assertEqual(len(rows), len(self.spec.tasks))
        self.assertTrue(any(row["external"] for row in rows))

    def test_ownership(self):
        result = ownership(self.spec, self.snapshot)
        self.assertIn("release", result["authorities"])
        self.assertEqual(result["unowned_manual_tasks"], [])

    def test_progress(self):
        result = progress(self.spec, self.snapshot)
        self.assertEqual(result["decision"], "incomplete")
        self.assertEqual(result["passed_tasks"], 0)
        self.assertGreater(result["external"]["total"], 0)
        self.assertGreater(len(result["remaining_critical_path"]), 0)


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.now = time.time_ns()
        self.spec = execution_spec(self.now)
        self.lease = active_lease(self.spec, self.now)
        self.recipe = recipe(self.spec)
        self.bundle = self.root / "request.zip"

    def tearDown(self):
        self.temporary.cleanup()

    def test_create_and_inspect(self):
        result = create_request_bundle(self.bundle, self.spec, self.lease, self.recipe)
        self.assertTrue(self.bundle.is_file())
        self.assertEqual(result["manifest"]["direction"], "request")
        audit = inspect_bundle(self.bundle, expected_direction="request")
        self.assertEqual(audit["decision"], "pass")

    def test_input_round_trip(self):
        source = self.root / "input.txt"
        source.write_text("input", "utf-8")
        create_request_bundle(self.bundle, self.spec, self.lease, self.recipe, inputs={"nested/input.txt": source})
        destination = self.root / "extracted"
        extract_request(self.bundle, destination)
        self.assertEqual((destination / "input/nested/input.txt").read_text("utf-8"), "input")

    def test_existing_destination_rejected(self):
        self.bundle.write_bytes(b"existing")
        with self.assertRaises(ControlError):
            create_request_bundle(self.bundle, self.spec, self.lease, self.recipe)

    def test_wrong_binding_rejected(self):
        wrong = replace(self.recipe, task_id="other")
        with self.assertRaises(ControlError):
            create_request_bundle(self.bundle, self.spec, self.lease, wrong)

    def test_direction_rejected(self):
        create_request_bundle(self.bundle, self.spec, self.lease, self.recipe)
        with self.assertRaises(ControlError):
            inspect_bundle(self.bundle, expected_direction="response")

    def test_manifest_tamper_rejected(self):
        create_request_bundle(self.bundle, self.spec, self.lease, self.recipe)
        tampered = self.root / "tampered.zip"
        with zipfile.ZipFile(self.bundle, "r") as source, zipfile.ZipFile(tampered, "w") as output:
            for info in source.infolist():
                payload = source.read(info)
                if info.filename == "manifest.json":
                    value = json.loads(payload)
                    value["direction"] = "response"
                    payload = json.dumps(value).encode("utf-8")
                output.writestr(info.filename, payload)
        with self.assertRaises(ControlError):
            inspect_bundle(tampered)

    def test_zip_traversal_rejected(self):
        malicious = self.root / "malicious.zip"
        with zipfile.ZipFile(malicious, "w") as archive:
            archive.writestr("../escape", b"bad")
            archive.writestr("manifest.json", b"{}")
        with self.assertRaises(ControlError):
            inspect_bundle(malicious)


if __name__ == "__main__":
    unittest.main()
