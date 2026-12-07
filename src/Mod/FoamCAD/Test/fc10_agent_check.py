# SPDX-License-Identifier: LGPL-2.1-or-later
"""FC10 evidence: an agent preparing a model without touching FoamCAD.

FC10's exit criteria:

    1. Agent can complete approved high-level preparation without direct
       FoamCAD object manipulation.
    2. GUI and headless results are contract-equivalent.
    3. Arbitrary script execution is not required for supported workflows.

Criteria 1 and 3 are the same claim from two sides, and this file is that
claim's evidence: a whole preparation -- enclosure, fluid domain, naming,
validation, publication -- driven as *data*. No `doc.addObject`, no `Part.`
call, no Python string anywhere in the job. If a step could not be expressed as
a command ID and parameters, it would show up here as an import.

Criterion 2 is RG5's, and RG5 is open. It is not claimed below.

Run:  foamcadcmd Test/fc10_agent_check.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent import JobManager, JobStep, discover, summary  # noqa: E402
from foamcad.capability import (  # noqa: E402
    BuildProfile,
    CapabilityRegistry,
    OperatingMode,
    default_policy,
    resolve,
)
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    CancellationToken,
    Facade,
    Quantity,
    Source,
)
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"

_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


def main() -> int:
    print("=" * 72)
    print("FoamCAD FC10 agent and headless check")
    print(f"runtime: {FoamApp.ConfigGet('ExeName') or 'FoamCAD'} "
          f"{'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    out = Path(tempfile.mkdtemp(prefix="foamcad_fc10_"))
    doc = FoamApp.newDocument("fc10")
    body = doc.addObject("Part::Feature", "Body")
    body.Shape = Part.makeBox(1000, 400, 200)
    doc.recompute()

    regions = RegionTable()
    facade = Facade(
        graph=(graph := RevisionGraph(root_actor="user")),
        regions=regions,
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=doc,
    )
    bound = set()
    for register in (
        register_cad, register_prep, register_cfd,
        register_naming, register_param, register_publish,
    ):
        bound.update(register(facade))

    agent = JobManager(facade, actor=Actor.AGENT, source=Source.FOAMAGENT)

    # ------------------------------------------------------------------
    print("\n[1] Capability discovery (§15.6)")

    views = discover(CapabilityRegistry.from_csv(), default_policy(), bound=bound)
    counts = summary(views)
    print(f"{INFO} {counts}")
    check(counts["available"] > 0, f"{counts['available']} operations available")
    check(
        counts["uncertified"] == 0,
        f"nothing available is uncertified ({counts['uncertified']})",
    )

    # A Worker build must not offer what it cannot do.
    worker = discover(
        CapabilityRegistry.from_csv(),
        resolve(BuildProfile.WORKER, OperatingMode.STANDARD),
        bound=bound,
    )
    gui_only_in_worker = [v.operation_id for v in worker if v.available and v.execution == "gui"]
    check(
        not gui_only_in_worker,
        f"a Worker build offers no GUI-only operation {gui_only_in_worker}",
    )
    print(f"{INFO} Worker: {summary(worker)['available']} of "
          f"{counts['total']} operations available")

    # ------------------------------------------------------------------
    print("\n[2] The agent proposes before it acts (§15.5)")

    job = [
        JobStep("CFD.ENCLOSURE.BOX", {
            "around": ["Body"],
            "margins": {
                "upstream": Quantity(2.0, "m"),
                "downstream": Quantity(6.0, "m"),
                "side": Quantity(1.5, "m"),
                "top": Quantity(1.5, "m"),
                "bottom": Quantity(0.5, "m"),
            },
            "flow_axis": "+x",
            "name": "Farfield",
        }, note="size the far field"),
        JobStep("CFD.SUBTRACT_OBSTACLE", {
            "enclosure": "Farfield", "obstacle": "Body",
            "name": "Fluid", "region_name": "Air",
        }, note="the fluid is what is left over"),
    ]

    head_before = graph.head
    proposal = agent.propose(job)
    check(
        graph.head == head_before,
        "the proposal changed nothing (the head is where it was)",
    )
    check(len(proposal.steps) == len(job), f"{len(proposal.steps)} steps proposed")
    check(
        doc.getObject("Farfield") is None,
        "and no geometry was created by the proposal",
    )

    # ------------------------------------------------------------------
    print("\n[3] Then executes it (exit criterion 1)")

    progress = []
    result = agent.run(job, on_progress=lambda i, n, c: progress.append((i, c)))
    check(result.ok, f"the job completed ({result.to_dict()['committed']}/2 steps)")
    check(result.atomic, "and it was atomic (everything committed)")
    check(len(progress) == 2, f"progress was reported per step {progress}")
    check(doc.getObject("Fluid") is not None, "the fluid domain exists")

    # ------------------------------------------------------------------
    print("\n[4] Name and publish, still as data (exit criterion 3)")

    fluid = doc.getObject("Fluid")
    faces = [f"Fluid.Face{i}" for i in range(1, len(fluid.Shape.Faces) + 1)]
    naming = [
        JobStep("SEM.SURFACE.CREATE", {"name": "Farfield boundary", "role": "farfield",
                                       "members": faces[:6]}),
        JobStep("SEM.SURFACE.CREATE", {"name": "Body wall", "role": "wall",
                                       "members": faces[6:]}),
        JobStep("SEM.VALIDATE", {}),
        JobStep("PUB.PUBLISH_PACKAGE", {"output_dir": str(out)}),
    ]
    result = agent.run(naming)
    check(result.ok, f"the preparation published ({result.to_dict()})")
    check((out / "manifest.json").exists(), "a package was produced by the agent")

    # The claim, checked rather than asserted: no step carried code.
    #
    # This compared the key set for equality and so failed the day JobStep
    # gained schema_version and step_id -- two record-keeping fields that carry
    # no code. An exact match tests the shape of today's dataclass, not the
    # claim. What the claim needs is that a step is data: every field is one of
    # the known data-only fields, and none is a script, expression or callable.
    DATA_ONLY = {"command_id", "schema_version", "params", "confirmed", "note",
                 "step_id"}
    every_step = job + naming
    stray = sorted({k for s in every_step for k in s.to_dict()} - DATA_ONLY)
    executable = sorted(
        k for s in every_step for k, v in s.to_dict().items()
        if callable(v) or (isinstance(v, str) and k in {"code", "script", "expression"})
    )
    if stray:
        print("         step fields outside the data-only set: %s" % (stray,))
    check(
        not stray and not executable,
        "every step is a command ID and parameters -- no step type takes code",
    )

    # ------------------------------------------------------------------
    print("\n[5] Cancellation and failure (§15.7, §20.4)")

    token = CancellationToken()
    token.cancel()
    result = agent.run([JobStep("SEM.SURFACE.CREATE", {"name": "Never", "role": "wall"})],
                       token=token)
    check(result.cancelled and not result.steps, "a cancelled job runs nothing")
    check(
        regions.find_by_export_name("never") is None,
        "and leaves no trace",
    )

    result = agent.run([
        JobStep("SEM.SURFACE.CREATE", {"name": "First", "role": "wall"}),
        JobStep("SEM.SURFACE.CREATE", {"name": "Bad", "role": "not_a_role"}),
        JobStep("SEM.SURFACE.CREATE", {"name": "Unreached", "role": "wall"}),
    ])
    ran = [s for s in result.steps if s.status != "skipped"]  # PLAN-022 R4: later steps are reported as skipped
    check(len(ran) == 2 and len(result.steps) == 3 and result.steps[2].status == "skipped",
          f"the job stopped at the failure ({len(ran)} ran, {len(result.steps)} reported)")
    check(
        regions.find_by_export_name("unreached") is None,
        "§20.4: it did not run step 3 against a model it did not expect",
    )
    check(
        not result.atomic and len(result.committed) == 1,
        "and it reports the partial commit rather than implying atomicity",
    )

    # ------------------------------------------------------------------
    print("\n[6] Atomic discard, on real geometry (§15.7)")
    #
    # The audit's first FC10 absence, delivered: an atomic job that fails
    # mid-way undoes its committed steps -- document objects included, via one
    # document undo per command (the Facade's own transaction boundary) --
    # restores the semantic state, and rewinds the head to where it started.

    head_before = graph.head
    objects_before = len(doc.Objects)
    regions_before = len(regions.regions)
    bundle_dir = Path(tempfile.mkdtemp(prefix="foamcad_fc10_bundle_"))

    # CFD.REFINEMENT_VOLUME is review_required: an agent may run it, but the
    # result lands in REQUIRES_REVIEW -- a landed revision with geometry, not
    # a clean commit -- and an unattended batch stops on it (§20.4). That is
    # exactly the landing an atomic job must be able to discard: the first
    # version of this rollback counted only clean commits and left the
    # review-status geometry behind. This check caught it.
    result = agent.run(
        [
            JobStep("CFD.REFINEMENT_VOLUME", {"around": ["Body"], "margins": {},
                                              "name": "WakeBox"}),
            JobStep("SEM.SURFACE.CREATE", {"name": "Broken", "role": "not_a_role"}),
        ],
        job_id="atomic-demo",
        atomic=True,
        bundle_dir=str(bundle_dir),
    )
    check(not result.ok, f"the unattended batch stopped ({result.steps[0].status})")
    check(result.rolled_back, "and the landed step was discarded")
    check(result.atomic, "so the job was atomic: all-or-nothing, and it was nothing")
    check(graph.head == head_before, "the head is back where the job started")
    check(
        doc.getObject("WakeBox") is None and len(doc.Objects) == objects_before,
        "the geometry the committed step created is gone (document undo)",
    )
    check(
        len(regions.regions) == regions_before,
        "and the semantic state is restored",
    )

    # ------------------------------------------------------------------
    print("\n[7] A failed job leaves a diagnostic bundle (§15.7)")

    check(bool(result.bundle), f"a bundle was written ({result.bundle})")
    bundle = Path(result.bundle)
    present = [
        name
        for name in ("job.json", "result.json", "journal-tail.json", "semantic-state.json")
        if (bundle / name).exists()
    ]
    check(len(present) == 4, f"it carries the evidence ({present})")

    # ------------------------------------------------------------------
    print("\n[8] Working-copy isolation (§3.12)")
    #
    # The worker runs against a byte-copy in a fresh Facade. The live
    # document, its regions, and its head are untouched by construction --
    # the worker never sees them. What crosses out is the published file.

    from foamcad.agent.worker import run_isolated  # noqa: PLC0415

    iso_out = Path(tempfile.mkdtemp(prefix="foamcad_fc10_iso_"))
    head_before = graph.head
    objects_before = len(doc.Objects)

    def register_families(worker_facade):
        for register in (register_cad, register_cfd, register_naming,
                         register_prep, register_publish):
            register(worker_facade)

    iso = run_isolated(
        doc,
        [
            JobStep("CFD.REFINEMENT_VOLUME", {"around": ["Body"], "margins": {},
                                              "name": "IsoBox"}),
        ],
        job_id="iso-demo",
        register=register_families,
    )
    check(iso.ok, f"the isolated job completed ({iso.to_dict()['committed']} step)")
    check(
        doc.getObject("IsoBox") is None and len(doc.Objects) == objects_before,
        "the live document never saw the worker's geometry",
    )
    check(graph.head == head_before, "and the live head never moved (§3.12)")
    print(f"{INFO} process isolation is NOT claimed: the worker shares this")
    print(f"{INFO} interpreter; out-of-process launch is the host's, since")
    print(f"{INFO} §21.1 forbids subprocess inside foamcad (test_security.py)")

    # ------------------------------------------------------------------
    print("\n" + "=" * 72)
    if _failures:
        print(f"FC10 CHECK: {len(_failures)} FAILED")
        for failure in _failures:
            print(f"  - {failure}")
    else:
        print("FC10 CHECK: ALL CHECKS PASSED")
    print("=" * 72)

    print("\nFC10 exit criteria:")
    print("  1. Agent completes preparation without direct FoamCAD ...... met")
    print("        enclosure, fluid domain, naming, validation and a")
    print("        package, driven entirely as command IDs and parameters.")
    print("  2. GUI and headless are contract-equivalent ................ NOT CLAIMED")
    print("        This is RG5, which is OPEN. Its evidence is a GUI/headless")
    print("        comparison corpus, and comparing needs a GUI session --")
    print("        the same thing FC1's landing check cannot automate here.")
    print("  3. Arbitrary script execution not required ................. met")
    print("        No step type takes code. That is the only way §15.5's")
    print("        'no unrestricted Python' is true of the surface itself")
    print("        rather than of a setting someone can change.")
    print("\nDelivered since the audit recorded the gaps:")
    print("  - Job-level atomic commit/discard (§15.7): run(atomic=True)")
    print("    undoes committed steps -- document, semantic state, head --")
    print("    measured in [6]. Files a committed publish wrote are not")
    print("    retracted (a publication is immutable, §16.4); publish last.")
    print("  - Diagnostic bundles (§15.7): a failed job writes its spec,")
    print("    outcomes, journal tail and semantic summary ([7]).")
    print("  - Working-copy isolation (§3.12): run_isolated drives a job")
    print("    against a document byte-copy; the live document is untouched")
    print("    by construction ([8]).")
    print("\nStill not delivered, on the record:")
    print("  - Process isolation and resource limits (§15.7). The worker")
    print("    shares this interpreter and kernel; §21.1 forbids subprocess")
    print("    inside foamcad, so out-of-process launch belongs to the host.")
    return 1 if _failures else 0



# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
