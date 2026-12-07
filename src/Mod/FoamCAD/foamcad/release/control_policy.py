# SPDX-License-Identifier: LGPL-2.1-or-later
"""Hardened-V1 production-closure task graph.

The policy expands compact release requirements into individually leasable
tasks.  Matrix cells remain separate so one failed Windows image, recovery
fault, or migration fixture can be retried without erasing successful work.
Package-export journeys (Gate H) are placed in the final integration stage,
as they run against the installed build.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Iterable, Sequence

from .control import CampaignSpec, RetryPolicy, TaskSpec
from .model import digest_value, identifier, revision_text, utc_ns, unique


PROFILES = ("standard", "full", "worker")
BUILD_HOSTS = ("windows-host-a", "windows-host-b")
WINDOWS_RELEASES = ("win10-22h2", "win11-23h2", "win11-24h2")
PRIVILEGES = ("standard-user", "administrator")
LIFECYCLE_JOURNEYS = ("clean-install", "upgrade", "repair", "rollback", "uninstall")
RECOVERY_MODES = ("standard", "full", "worker")
RECOVERY_FAULTS = (
    "after-journal", "during-copy", "before-activation", "after-activation",
    "during-save", "during-publish", "worker-timeout", "worker-crash", "disk-full",
)
MIGRATION_KINDS = ("application", "document", "preferences", "metadata", "recovery")
MIGRATION_FIXTURES = ("minimal", "representative", "adversarial")
MIGRATION_CONTEXTS = ("gui", "headless")
RELOCATION_CLASSES = ("short-local", "spaced-local", "unicode-local", "long-local")
OPERATIONS_REHEARSALS = (
    "clean-install", "upgrade", "rollback", "recovery", "repair", "uninstall",
    "diagnostics", "worker-failure", "package-rejection", "license-request",
)
FORMAL_AUTHORITIES = ("qa", "security", "licensing", "support", "product", "release")
INTEGRATION_JOURNEYS = (
    "package-export-complete", "package-export-refused", "package-export-confidential",
)


@dataclass(frozen=True)
class ClosurePolicy:
    policy_id: str = "hardened-v1"
    build_hosts: tuple[str, ...] = BUILD_HOSTS
    linux_worker_required: bool = False
    predecessor_versions: tuple[str, ...] = ("1.0.0",)
    migration_fixtures: tuple[str, ...] = MIGRATION_FIXTURES
    include_completed_soak: bool = True
    include_product_integration: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "policy_id", identifier(self.policy_id))
        for field, what in (
            ("build_hosts", "build hosts"),
            ("predecessor_versions", "predecessor versions"),
            ("migration_fixtures", "migration fixtures"),
        ):
            values = unique(getattr(self, field), what=what)
            if not values:
                raise ValueError(f"{what} must not be empty")
            object.__setattr__(self, field, values)
        if len(self.build_hosts) < 2:
            raise ValueError("production closure requires at least two independent build hosts")

    @property
    def policy_sha256(self) -> str:
        return digest_value({
            "policy_id": self.policy_id,
            "build_hosts": list(self.build_hosts),
            "linux_worker_required": self.linux_worker_required,
            "predecessor_versions": list(self.predecessor_versions),
            "migration_fixtures": list(self.migration_fixtures),
            "include_completed_soak": self.include_completed_soak,
            "include_product_integration": self.include_product_integration,
        })


def _task(
    task_id: str,
    title: str,
    stage: str,
    gate: str,
    dependencies: Sequence[str] = (),
    formats: Sequence[str] = (),
    *,
    authorities: Sequence[str] = (),
    capabilities: Sequence[str] = (),
    external: bool = False,
    manual: bool = False,
    timeout: int = 60 * 60,
    attempts: int = 2,
    retry_failure: bool = True,
) -> TaskSpec:
    return TaskSpec(
        task_id,
        title,
        stage,
        gate,
        tuple(dependencies),
        tuple(formats),
        tuple(authorities),
        tuple(capabilities),
        external,
        manual,
        timeout,
        RetryPolicy(attempts, retry_failure, True),
    )


def _baseline_tasks() -> list[TaskSpec]:
    return [
        _task("baseline-source", "Freeze clean committed source", "baseline", "A", formats=("foamcad.source-baseline",), capabilities=("git",), retry_failure=False),
        _task("baseline-matrix", "Bind capability matrix and corpus", "baseline", "A", ("baseline-source",), ("foamcad.scope-catalog",), capabilities=("python",)),
        _task("baseline-toolchain", "Resolve pinned toolchain policy", "baseline", "A", ("baseline-source",), ("foamcad.toolchain-campaign",), external=True, capabilities=("toolchain-audit",)),
        _task("baseline-lineage", "Verify upstream and patch lineage", "baseline", "A", ("baseline-source",), ("foamcad.artifact-lineage",), capabilities=("git",)),
        _task("baseline-seal", "Seal the production baseline", "baseline", "A", ("baseline-matrix", "baseline-toolchain", "baseline-lineage"), ("foamcad.source-baseline",), capabilities=("release-seal",), retry_failure=False),
    ]


def _profile_tasks(policy: ClosurePolicy) -> list[TaskSpec]:
    tasks: list[TaskSpec] = []
    builds: dict[str, list[str]] = {profile: [] for profile in PROFILES}
    for host in policy.build_hosts:
        for profile in PROFILES:
            task_id = f"build-{profile}-{host}"
            builds[profile].append(task_id)
            capabilities = ["cmake", "compiler", "clean-root", f"profile-{profile}"]
            tasks.append(_task(
                task_id,
                f"Build {profile.title()} from clean root on {host}",
                "profiles",
                "A",
                ("baseline-seal",),
                ("foamcad.profile-attestation",),
                capabilities=capabilities,
                external=True,
                timeout=24 * 60 * 60,
                attempts=3,
            ))
    compare_ids = []
    for profile in PROFILES:
        task_id = f"compare-{profile}"
        compare_ids.append(task_id)
        tasks.append(_task(
            task_id,
            f"Compare independent {profile.title()} artifacts",
            "profiles",
            "A",
            tuple(builds[profile]),
            ("foamcad.profile-campaign",),
            capabilities=("artifact-diff",),
        ))
    if policy.linux_worker_required:
        tasks.append(_task(
            "build-worker-linux",
            "Build Worker on clean supported Linux",
            "profiles",
            "A",
            ("baseline-seal",),
            ("foamcad.profile-attestation",),
            capabilities=("linux", "cmake", "compiler", "clean-root", "profile-worker"),
            external=True,
            timeout=24 * 60 * 60,
            attempts=3,
        ))
        compare_ids.append("build-worker-linux")
    tasks.append(_task("profiles-campaign", "Close three-profile reproducibility campaign", "profiles", "A", tuple(compare_ids), ("foamcad.profile-campaign",), capabilities=("release-audit",)))
    return tasks


def _assurance_tasks(policy: ClosurePolicy) -> list[TaskSpec]:
    tasks = [
        _task("assurance-unit", "Run complete pure-Python unit suite", "assurance", "C", ("profiles-campaign",), ("foamcad.corpus-campaign",), capabilities=("python",), timeout=4 * 60 * 60, attempts=3),
        _task("assurance-corpus", "Run complete copied-build corpus", "assurance", "C", ("profiles-campaign",), ("foamcad.corpus-campaign",), capabilities=("foamcadcmd",), timeout=8 * 60 * 60, attempts=3),
        _task("assurance-gui", "Run live GUI evidence programmes", "assurance", "B", ("profiles-campaign",), ("foamcad.gui-evidence",), capabilities=("windows-gui", "interactive-desktop"), external=True, timeout=4 * 60 * 60, attempts=3),
        _task("assurance-parity", "Compare GUI and Worker outcomes", "assurance", "B", ("assurance-corpus", "assurance-gui"), ("foamcad.parity-campaign",), capabilities=("artifact-diff",)),
        _task("assurance-viewport", "Measure large-assembly viewport policy", "assurance", "B", ("assurance-gui",), ("foamcad.viewport-campaign",), capabilities=("windows-gui", "gpu-measurement"), external=True, timeout=8 * 60 * 60),
        _task("assurance-performance", "Measure deferred infrastructure benchmarks", "assurance", "B", ("assurance-corpus",), ("foamcad.performance-campaign",), capabilities=("benchmark",), external=True, timeout=8 * 60 * 60),
    ]
    if policy.include_completed_soak:
        tasks.extend([
            _task("assurance-repetitions", "Import three clean-source corpus repetitions", "assurance", "C", ("assurance-corpus",), ("foamcad.corpus-repetitions",), capabilities=("release-audit",), attempts=1, retry_failure=False),
            _task("assurance-soak", "Import eight-hour fifty-cycle soak", "assurance", "I", ("assurance-corpus",), ("foamcad.release-soak",), capabilities=("release-audit",), attempts=1, retry_failure=False),
        ])
    return tasks


def _distribution_tasks() -> list[TaskSpec]:
    tasks = [
        _task("package-stage", "Stage relocatable runtime", "distribution", "I", ("profiles-campaign",), ("foamcad.runtime-stage",), capabilities=("package-stage",), timeout=4 * 60 * 60),
        _task("package-zip", "Build deterministic ZIP bundle", "distribution", "I", ("package-stage",), ("foamcad.zip-bundle",), capabilities=("zip",)),
        _task("package-installer", "Compile NSIS installer", "distribution", "I", ("package-stage",), ("foamcad.installer-compile",), capabilities=("nsis",), external=True, timeout=2 * 60 * 60),
        _task("package-reproducibility", "Compare independently compiled installers", "distribution", "I", ("package-installer",), ("foamcad.installer-reproducibility",), capabilities=("artifact-diff",), external=True),
        _task("package-native-inventory", "Inventory all native signable artifacts", "distribution", "I", ("package-zip", "package-installer"), ("foamcad.native-closure",), capabilities=("native-inventory",)),
        _task("package-sign", "Authenticode-sign and timestamp release artifacts", "distribution", "I", ("package-native-inventory",), ("foamcad.signing-evidence",), capabilities=("signtool", "release-certificate"), external=True, timeout=2 * 60 * 60, attempts=2),
        _task("package-trust", "Verify signatures on clean trust roots", "distribution", "I", ("package-sign",), ("foamcad.trust-evaluation",), capabilities=("clean-windows", "trust-verify"), external=True),
    ]
    relocation_ids = []
    for path_class in RELOCATION_CLASSES:
        task_id = f"relocation-{path_class}"
        relocation_ids.append(task_id)
        tasks.append(_task(task_id, f"Verify moved-path install: {path_class}", "distribution", "I", ("package-sign",), ("foamcad.relocation-campaign",), capabilities=("clean-windows", "installer"), external=True, timeout=2 * 60 * 60))
    tasks.append(_task("relocation-campaign", "Close relocation campaign", "distribution", "I", tuple(relocation_ids), ("foamcad.relocation-campaign",), capabilities=("release-audit",)))
    tasks.append(_task("distribution-close", "Bind ZIP, installer, signatures, trust, and relocation", "distribution", "I", ("package-zip", "package-reproducibility", "package-trust", "relocation-campaign"), ("foamcad.package-qualification",), capabilities=("release-audit",)))
    return tasks


def _lifecycle_tasks(policy: ClosurePolicy) -> list[TaskSpec]:
    tasks: list[TaskSpec] = []
    lifecycle_ids = []
    for windows in WINDOWS_RELEASES:
        for privilege in PRIVILEGES:
            for journey in LIFECYCLE_JOURNEYS:
                task_id = f"lifecycle-{windows}-{privilege}-{journey}"
                lifecycle_ids.append(task_id)
                tasks.append(_task(task_id, f"Lifecycle {windows}/{privilege}/{journey}", "lifecycle", "I", ("distribution-close",), ("foamcad.windows-cell-result",), capabilities=("clean-windows", windows, privilege, "installer"), external=True, timeout=3 * 60 * 60, attempts=3))
    tasks.append(_task("lifecycle-campaign", "Close thirty-cell Windows lifecycle matrix", "lifecycle", "I", tuple(lifecycle_ids), ("foamcad.matrix-campaign",), capabilities=("release-audit",)))

    recovery_ids = []
    for mode in RECOVERY_MODES:
        for fault in RECOVERY_FAULTS:
            task_id = f"recovery-{mode}-{fault}"
            recovery_ids.append(task_id)
            tasks.append(_task(task_id, f"Recovery {mode}/{fault}", "recovery", "I", ("distribution-close",), ("foamcad.recovery-drill-result",), capabilities=("fault-injection", f"profile-{mode}"), external=True, timeout=2 * 60 * 60, attempts=3))
    recovery_dependencies = list(recovery_ids)
    if policy.include_completed_soak:
        recovery_dependencies.append("assurance-soak")
    tasks.append(_task("recovery-campaign", "Close twenty-seven-cell recovery matrix", "recovery", "I", tuple(recovery_dependencies), ("foamcad.recovery-campaign",), capabilities=("release-audit",)))

    migration_ids = []
    for predecessor in policy.predecessor_versions:
        safe_predecessor = predecessor.replace("+", "-")
        for kind in MIGRATION_KINDS:
            for fixture in policy.migration_fixtures:
                for context in MIGRATION_CONTEXTS:
                    task_id = f"migration-{safe_predecessor}-{kind}-{fixture}-{context}"
                    migration_ids.append(task_id)
                    capability = "windows-gui" if context == "gui" else "foamcadcmd"
                    tasks.append(_task(task_id, f"Migrate {predecessor}/{kind}/{fixture}/{context}", "migration", "I", ("distribution-close",), ("foamcad.migration-cell-result",), capabilities=("clean-windows", capability), external=True, timeout=2 * 60 * 60, attempts=3))
    tasks.append(_task("migration-campaign", "Close application and document migration matrix", "migration", "I", tuple(migration_ids), ("foamcad.migration-campaign",), capabilities=("release-audit",)))
    return tasks


def _security_tasks() -> list[TaskSpec]:
    return [
        _task("security-sbom", "Generate native-inclusive CycloneDX SBOM", "security", "I", ("package-native-inventory",), ("CycloneDX",), capabilities=("sbom",)),
        _task("security-notices", "Generate notices and license inventory", "security", "I", ("security-sbom",), ("foamcad.notices-audit",), capabilities=("license-audit",)),
        _task("security-source-material", "Assemble corresponding-source material", "security", "I", ("security-notices", "baseline-seal"), ("foamcad.source-material-audit",), capabilities=("source-material",)),
        _task("security-threat", "Execute formal threat review", "security", "I", ("distribution-close",), ("foamcad.threat-model",), authorities=("security",), capabilities=("security-review",), external=True, manual=True, timeout=7 * 24 * 60 * 60, attempts=2),
        _task("security-confidentiality", "Execute confidentiality review", "security", "I", ("distribution-close",), ("foamcad.confidentiality-review",), authorities=("security",), capabilities=("security-review",), external=True, manual=True, timeout=7 * 24 * 60 * 60, attempts=2),
        _task("security-extensions", "Execute extension-policy review", "security", "I", ("distribution-close",), ("foamcad.extension-registry-audit",), authorities=("security", "product"), capabilities=("extension-review",), external=True, manual=True, timeout=7 * 24 * 60 * 60, attempts=2),
        _task("security-license-review", "Execute formal licensing review", "security", "I", ("security-source-material",), ("foamcad.formal-review-campaign",), authorities=("licensing",), capabilities=("license-review",), external=True, manual=True, timeout=7 * 24 * 60 * 60, attempts=2),
        _task("security-close", "Close security, confidentiality, extensions, and licensing", "security", "I", ("security-threat", "security-confidentiality", "security-extensions", "security-license-review"), ("foamcad.security-audit",), capabilities=("release-audit",)),
    ]


def _operations_tasks() -> list[TaskSpec]:
    tasks: list[TaskSpec] = [
        _task("documentation-audit", "Validate final artifact documentation", "operations", "I", ("distribution-close",), ("foamcad.documentation-audit",), capabilities=("documentation-audit",)),
        _task("tutorial-campaign", "Rehearse clean-install tutorials", "operations", "I", ("documentation-audit",), ("foamcad.tutorial-campaign",), capabilities=("clean-windows", "interactive-desktop"), external=True, timeout=8 * 60 * 60),
    ]
    rehearsal_ids = []
    for rehearsal in OPERATIONS_REHEARSALS:
        task_id = f"operations-{rehearsal}"
        rehearsal_ids.append(task_id)
        tasks.append(_task(task_id, f"Operational rehearsal: {rehearsal}", "operations", "I", ("documentation-audit", "distribution-close"), ("foamcad.rehearsal-campaign",), authorities=("support",), capabilities=("clean-windows", "operations"), external=True, manual=True, timeout=8 * 60 * 60, attempts=2))
    tasks.append(_task("operations-campaign", "Close ten operational rehearsals", "operations", "I", tuple(rehearsal_ids) + ("tutorial-campaign",), ("foamcad.operations-campaign",), capabilities=("release-audit",)))
    return tasks


def _integration_tasks() -> list[TaskSpec]:
    tasks = []
    journey_ids = []
    for journey in INTEGRATION_JOURNEYS:
        task_id = f"integration-{journey}"
        journey_ids.append(task_id)
        tasks.append(_task(task_id, f"Package export journey: {journey}", "integration", "H", ("distribution-close",), ("foamcad.package-export-journey",), capabilities=("foamcadcmd", "package-export"), external=True, timeout=2 * 60 * 60, attempts=3))
    tasks.append(_task("integration-campaign", "Close three package-export journeys", "integration", "H", tuple(journey_ids), ("foamcad.integration-campaign",), capabilities=("release-audit",)))
    return tasks


def _promotion_tasks(policy: ClosurePolicy) -> list[TaskSpec]:
    dependencies = [
        "assurance-parity", "assurance-viewport", "assurance-performance",
        "distribution-close", "lifecycle-campaign", "recovery-campaign",
        "migration-campaign", "security-close", "operations-campaign",
    ]
    if policy.include_completed_soak:
        dependencies.extend(("assurance-repetitions", "assurance-soak"))
    if policy.include_product_integration:
        dependencies.append("integration-campaign")
    tasks = [
        _task("candidate-assemble", "Assemble candidate from revision-bound evidence", "promotion", "I", tuple(dependencies), ("foamcad.candidate-assembly",), capabilities=("release-audit",)),
        _task("findings-close", "Close or formally dispose all blocking findings", "promotion", "I", ("candidate-assemble",), ("foamcad.finding-dispositions",), authorities=("release",), capabilities=("finding-review",), external=True, manual=True, timeout=7 * 24 * 60 * 60, attempts=3),
    ]
    approval_ids = []
    for authority in FORMAL_AUTHORITIES:
        task_id = f"approval-{authority}"
        approval_ids.append(task_id)
        tasks.append(_task(task_id, f"Independent {authority} approval", "promotion", "I", ("findings-close",), ("foamcad.release-approval",), authorities=(authority,), capabilities=("formal-approval",), external=True, manual=True, timeout=7 * 24 * 60 * 60, attempts=2))
    tasks.extend([
        _task("approval-ledger", "Bind six independent approvals", "promotion", "I", tuple(approval_ids), ("foamcad.approval-ledger",), capabilities=("release-audit",)),
        _task("archive-seal", "Seal and sign final release archive", "promotion", "I", ("approval-ledger", "candidate-assemble"), ("foamcad.release-archive",), capabilities=("archive", "release-certificate"), external=True, timeout=4 * 60 * 60),
        _task("promotion-lock", "Create immutable promotion lock", "promotion", "I", ("archive-seal",), ("foamcad.promotion-lock",), capabilities=("release-promotion",), external=True, manual=True, authorities=("release",), attempts=1, retry_failure=False),
    ])
    return tasks


def hardened_v1_tasks(policy: ClosurePolicy | None = None) -> tuple[TaskSpec, ...]:
    policy = policy or ClosurePolicy()
    tasks = []
    for factory in (
        lambda: _baseline_tasks(),
        lambda: _profile_tasks(policy),
        lambda: _assurance_tasks(policy),
        lambda: _distribution_tasks(),
        lambda: _lifecycle_tasks(policy),
        lambda: _security_tasks(),
        lambda: _operations_tasks(),
    ):
        tasks.extend(factory())
    if policy.include_product_integration:
        tasks.extend(_integration_tasks())
    tasks.extend(_promotion_tasks(policy))
    unique((item.task_id for item in tasks), what="Hardened-V1 task IDs")
    return tuple(tasks)


def campaign_spec(
    candidate_id: str,
    source_revision: str,
    *,
    campaign_id: str = "hardened-v1-closure",
    policy: ClosurePolicy | None = None,
    created_ns: int | None = None,
) -> CampaignSpec:
    policy = policy or ClosurePolicy()
    return CampaignSpec(
        campaign_id,
        candidate_id,
        revision_text(source_revision),
        policy.policy_sha256,
        hardened_v1_tasks(policy),
        created_ns or utc_ns(),
    )


def policy_inventory(policy: ClosurePolicy | None = None) -> dict:
    policy = policy or ClosurePolicy()
    tasks = hardened_v1_tasks(policy)
    by_stage: dict[str, int] = {}
    external = manual = 0
    for task in tasks:
        by_stage[task.stage] = by_stage.get(task.stage, 0) + 1
        external += int(task.external)
        manual += int(task.manual)
    body = {
        "format": "foamcad.closure-control-policy",
        "version": 1,
        "policy_id": policy.policy_id,
        "policy_sha256": policy.policy_sha256,
        "task_count": len(tasks),
        "external_task_count": external,
        "manual_task_count": manual,
        "stages": dict(sorted(by_stage.items())),
        "profiles": list(PROFILES),
        "lifecycle_cells": len(WINDOWS_RELEASES) * len(PRIVILEGES) * len(LIFECYCLE_JOURNEYS),
        "recovery_cells": len(RECOVERY_MODES) * len(RECOVERY_FAULTS),
        "migration_cells": len(policy.predecessor_versions) * len(MIGRATION_KINDS) * len(policy.migration_fixtures) * len(MIGRATION_CONTEXTS),
        "integration_journeys": len(INTEGRATION_JOURNEYS) if policy.include_product_integration else 0,
    }
    return body | {"inventory_sha256": digest_value(body)}


def compiled_policy(policy: ClosurePolicy | None = None) -> dict:
    """Portable task policy for clean hosts that do not import FoamCAD code."""
    policy = policy or ClosurePolicy()
    inventory = policy_inventory(policy)
    tasks = hardened_v1_tasks(policy)
    body = {
        "format": "foamcad.compiled-closure-policy",
        "version": 1,
        "policy_id": policy.policy_id,
        "policy_sha256": policy.policy_sha256,
        "inventory": inventory,
        "tasks": [item.to_dict() for item in tasks],
        "topological_order": list(
            CampaignSpec(
                "compiled-policy",
                "compiled-policy",
                "unknown",
                policy.policy_sha256,
                tasks,
                1,
            ).topological_order()
        ),
    }
    # Normalize tuples and other accepted model containers into their literal
    # JSON representation.  Clean-host consumers must see the same value in
    # memory that they read back from the checked-in portable artifact.
    portable = json.loads(json.dumps(body, sort_keys=True))
    return portable | {"compiled_sha256": digest_value(portable)}
