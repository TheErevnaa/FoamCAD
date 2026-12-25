# SPDX-License-Identifier: LGPL-2.1-or-later
"""Certify Master Plan §20.5's mandatory semantic-safety targets.

§20.5 is the release gate the rest of the semantic layer exists to satisfy:

    Within the certified corpus, release gates shall require:
      1. Zero known incorrect automatic remaps of critical published regions.
      2. 100% detection of duplicate export names.
      3. 100% detection of empty published regions.
      4. 100% detection of unassigned required external boundary faces.
      5. 100% publication blocking for missing or invalid critical interface sides.
      6. Deterministic mapping for repeated processing of the same revision.
      7. Complete mapping evidence for every automatically remapped critical region.
      8. No unattended design point continuing silently after semantic invalidation.

This check runs `corpus/semantic/safety` -- 47 cases in the thirteen
geometry-change classes §12.13, §12.14 and §20.3 imply -- and reports each
target separately, because "the semantic tests passed" is not a certification
and §20.5 is a list of eight distinct claims.

Three things about it are deliberate.

**The corpus is the statement, not the observation.** Every expectation is
authored in `expected/truth.json` with its derivation in prose, and this file
only compares. Where the implementation disagrees with a derivation the check
fails; nothing is read back from `foamcad/semantic/reconcile.py` and turned
into a golden.

**Target 1 is measured adversarially, not asserted.** §12.15's acceptance rule
is a conjunction -- unique mapping, compatible lineage, valid adjacency, valid
role, complete partition, no competing candidate inside the ambiguity margin --
so a corpus that only contains cases a similarity score would also get right
certifies nothing. Section 3 counts incorrect automatic remaps against ground
truth the corpus derives independently, and section 11 additionally runs a
naive geometric-similarity matcher over the adversarial fixtures to show it
picks the wrong face where the implementation refuses to pick at all. §20.4:
"incorrect automatic surface mapping is more dangerous than asking for review",
so routing to review is a pass, and this check asserts the conservative
behaviour rather than fighting it.

**Target 7 asks for the evidence, not for the remap.** §12.15 enumerates what
every remapped entity shall record -- confidence and category, method and
evidence chain, before/after signature comparison, candidate count and score
separation, lineage consistency, adjacency consistency, role compatibility,
ambiguity information, and review status. Section 9 asserts each field is
present *and populated* on every automatically remapped critical region, which
is a different and stricter claim than "a remap happened".

Three corpus cases are authored as recorded gaps rather than certifications
(rung 4 never fires; rungs 1-2 do not validate their references against the new
revision; an interface's side-to-side relation is not stored on the region).
They are executed, reported by name, and excluded from the certified tally.
Passing them silently would be the failure this programme's governance exists
to prevent.

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/semantic_safety_check.py
"""

from __future__ import annotations

import hashlib
import json
import sys
from dataclasses import replace
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Test/ for _evidence

from _evidence import find_corpus  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent import JobManager, JobStep  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct.handlers import all_face_info  # noqa: E402
from foamcad.facade import Actor, Command, Facade, LifecycleState, Source  # noqa: E402
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import (  # noqa: E402
    AMBIGUITY_MARGIN,
    CRITICAL_ROLES,
    EXACT_METHODS,
    GeometricSignature,
    MappingMethod,
    NameTriple,
    Outcome,
    PublishIntent,
    Reconciler,
    RegionTable,
    SemanticRegion,
    SemanticRole,
    SurfaceType,
    TopologicalEntityRef,
    similarity,
)
from foamcad.semantic.ids import SemanticId  # noqa: E402
from foamcad.semantic.region import signature_hash  # noqa: E402
from foamcad.semantic.validate import Severity, validate_publication  # noqa: E402

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"
GAP = "  [GAP ]"

_failures: list[str] = []
_counter = [0]

#: §12.15's enumerated evidence fields, transcribed from the Master Plan rather
#: than from `MappingEvidence.to_dict`. A check that asked the implementation
#: which fields it records would certify that it records what it records.
EVIDENCE_FIELDS = (
    "confidence",              # "confidence score and category"
    "confidence_category",
    "method",                  # "mapping method and evidence chain"
    "reasons",
    "before_signature",        # "before and after signature comparison"
    "after_signature",
    "candidate_count",         # "candidate count and score separation"
    "score_separation",
    "lineage_compatible",      # "parent-body and feature-lineage consistency"
    "adjacency_valid",         # "adjacency and boundary-loop consistency"
    "role_compatible",         # "semantic-role compatibility"
    "unique",                  # "ambiguity information"
    "ambiguity_margin",
    "is_critical",
)

#: The eight §20.5 targets, in the order the Master Plan lists them, with the
#: section that certifies each.
TARGETS = [
    ("zero_incorrect_automatic_remaps",
     "Zero known incorrect automatic remaps of critical published regions"),
    ("duplicate_export_names",
     "100% detection of duplicate export names"),
    ("empty_published_regions",
     "100% detection of empty published regions"),
    ("unassigned_external_faces",
     "100% detection of unassigned required external boundary faces"),
    ("interface_sides_block_publication",
     "100% publication blocking for missing or invalid critical interface sides"),
    ("deterministic_mapping",
     "Deterministic mapping for repeated processing of the same revision"),
    ("complete_mapping_evidence",
     "Complete mapping evidence for every automatically remapped critical region"),
    ("no_silent_unattended_continuation",
     "No unattended design point continuing silently after semantic invalidation"),
]


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


# ---------------------------------------------------------------------------
# Accumulated evidence. Cases execute once (section 2) and the per-target
# sections judge what they produced, so a target is certified by everything the
# corpus exercised rather than by one case chosen to demonstrate it.
# ---------------------------------------------------------------------------


class Facts:
    def __init__(self) -> None:
        #: (case_id, region, mapped_refs, ground_truth, correct) for every
        #: automatic acceptance of a critical published region.
        self.critical_accepts: list[tuple] = []
        #: (case_id, region, evidence_dict) for the same set.
        self.critical_evidence: list[tuple] = []
        #: target -> [(case_id, expected, observed)] for the detection gates.
        self.detections: dict[str, list[tuple]] = {}
        #: (case_id, [digest, ...]) for the determinism cases.
        self.digests: list[tuple] = []
        #: (case_id, ok, detail) for interface-side blocking.
        self.interface_blocks: list[tuple] = []
        #: (case_id, ok, detail) for the unattended-job cases.
        self.unattended: list[tuple] = []
        #: (case_id, naive_pick, engine_accepted) for the adversarial cases.
        self.adversarial: list[tuple] = []
        #: (case_id, target, reason) for cases authored as recorded gaps.
        self.gaps: list[tuple] = []
        #: case_id -> True when the case ran without a failing check.
        self.executed: dict[str, bool] = {}

    def detect(self, target: str, case_id: str, expected: int, observed: int) -> None:
        self.detections.setdefault(target, []).append((case_id, expected, observed))


FACTS = Facts()


# ---------------------------------------------------------------------------
# Fixture construction
# ---------------------------------------------------------------------------


def _bare(spec: dict) -> GeometricSignature:
    """A signature without neighbours, from the corpus's declared numbers."""
    kind = spec["surface_type"]
    return GeometricSignature(
        surface_type=SurfaceType(kind) if kind in {s.value for s in SurfaceType}
        else SurfaceType.OTHER,
        area=float(spec["area"]),
        centroid=tuple(float(c) for c in spec["centroid"]),
        normal=tuple(float(n) for n in spec["normal"]) if spec.get("normal") else None,
        radius=float(spec["radius"]) if spec.get("radius") is not None else None,
        parent_body=spec.get("parent_body", ""),
    )


def build_signature(catalogue: dict, label: str) -> GeometricSignature:
    """Resolve one catalogue entry, turning neighbour *labels* into hashes.

    The corpus names neighbours by label and never by hash: a hash written into
    a corpus file by hand would be a transcription of the implementation's
    formula, and would silently stop meaning anything if the formula changed.
    """
    spec = catalogue[label]
    signature = _bare(spec)
    neighbours = spec.get("neighbors") or ()
    if not neighbours:
        return signature
    return replace(
        signature,
        neighbor_hashes=tuple(sorted(
            signature_hash(_bare(catalogue[n])) for n in neighbours
        )),
    )


def build_region(spec: dict, role: str | None = None) -> SemanticRegion:
    region = SemanticRegion(
        sem_id=SemanticId.parse(spec["sem_id"]),
        names=NameTriple.from_display(spec["display_name"]),
        role=SemanticRole(role or spec["role"]),
        intent=PublishIntent(spec["intent"]),
    )
    if spec.get("export_name"):
        # `existing=()` on purpose: this is how a duplicate is *constructed*.
        # The uniqueness gate under test is validate.py's, and a fixture that
        # could not build the fault could not test the gate.
        region.names.rename_export(spec["export_name"], existing=())
    return region


def build_world(truth: dict, *, role_override: str | None = None):
    """A RegionTable at the `from` revision, plus the `after` signature map."""
    fixture = truth["fixture"]
    document, obj = truth["document"], truth["object"]
    before = SemanticId.parse(truth["from_revision"])
    catalogue = fixture.get("signatures", {})

    table = RegionTable()
    by_key: dict[str, SemanticRegion] = {}
    for spec in fixture.get("regions", []):
        region = build_region(spec, role_override)
        table.add_region(region)
        by_key[spec["key"]] = region
        for member in spec["members"]:
            signature = (
                build_signature(catalogue, member["signature"])
                if member.get("signature") else None
            )
            table.membership(region.sem_id, before).add(
                TopologicalEntityRef(obj, member["subelement"], document), signature
            )

    after = {
        reference: build_signature(catalogue, label)
        for reference, label in fixture.get("after", {}).items()
    }
    return table, after, by_key


def reconcile_world(truth: dict, table, after, *, labels=None):
    reconciler = Reconciler(
        lineage=truth["fixture"].get("lineage") or None,
        imported_labels=labels if labels is not None
        else (truth["fixture"].get("imported_labels") or None),
        rule_matches=truth["fixture"].get("rule_matches") or None,
    )
    return reconciler.reconcile(
        table,
        from_revision=SemanticId.parse(truth["from_revision"]),
        to_revision=SemanticId.parse(truth["to_revision"]),
        after=after,
    )


def digest(report) -> str:
    """A canonical digest of one reconciliation.

    Over the whole serialised report, not over the verdicts: §20.5 asks for
    deterministic *mapping*, and a run that reached the same verdict through a
    different candidate count has not reproduced the mapping, it has reproduced
    the summary.
    """
    return hashlib.sha256(
        json.dumps(report.to_dict(), sort_keys=True, separators=(",", ":"))
        .encode("utf-8")
    ).hexdigest()


def naive_best(before: GeometricSignature, after: dict) -> str:
    """The face a naive geometric-similarity matcher would choose.

    Deliberately the thing §12.15 forbids: argmax of the similarity score, with
    no uniqueness test, no lineage check, no adjacency check, and no ambiguity
    margin. It exists so the adversarial cases can demonstrate that the trap is
    real rather than hypothetical.
    """
    return max(sorted(after), key=lambda reference: similarity(before, after[reference]))


# ---------------------------------------------------------------------------
# Expectation vocabulary
# ---------------------------------------------------------------------------


def judge_region(case_id, key, expect, outcome, table, region, after, to_revision):
    """Compare one region's outcome against its authored expectations."""
    label = f"{case_id} :: {key}"
    evidence = outcome.evidence[0] if outcome.evidence else None
    mapped = [str(m) for m in table.membership(region.sem_id, to_revision).members]

    if "outcome" in expect:
        check(outcome.outcome.value == expect["outcome"],
              f"{label}: outcome == {expect['outcome']} "
              f"(got {outcome.outcome.value})")
    if "outcome_not" in expect:
        check(outcome.outcome.value != expect["outcome_not"],
              f"{label}: outcome is NOT {expect['outcome_not']} "
              f"(got {outcome.outcome.value})")
    for field in ("members_before", "members_after"):
        if field in expect:
            check(getattr(outcome, field) == expect[field],
                  f"{label}: {field} == {expect[field]} "
                  f"(got {getattr(outcome, field)})")
    for field in ("split", "merged"):
        if field in expect:
            check(getattr(outcome, field) is expect[field],
                  f"{label}: {field} is {expect[field]}")
    if "status" in expect:
        check(outcome.status.value == expect["status"],
              f"{label}: membership status == {expect['status']} "
              f"(got {outcome.status.value})")
    if "critical" in expect:
        check(region.is_critical is expect["critical"],
              f"{label}: region criticality is {expect['critical']}")
    if "review_state" in expect:
        check(region.review_state.value == expect["review_state"],
              f"{label}: review state == {expect['review_state']} "
              f"(got {region.review_state.value})")
    if "membership_empty" in expect:
        empty = table.membership(region.sem_id, to_revision).is_empty
        check(empty is expect["membership_empty"],
              f"{label}: membership is empty ({expect['membership_empty']})")
    if "sem_id_unchanged" in expect:
        check(str(region.sem_id) in {str(r.sem_id) for r in table.regions.values()},
              f"{label}: the stable ID survived the edit (§12.18)")

    if evidence is not None:
        if "method" in expect:
            check(evidence.method.value == expect["method"],
                  f"{label}: method == {expect['method']} "
                  f"(got {evidence.method.value})")
        if "exact_evidence" in expect:
            exact = evidence.method in EXACT_METHODS
            check(exact is expect["exact_evidence"],
                  f"{label}: evidence is exact ({expect['exact_evidence']}); "
                  f"method {evidence.method.value}")
        if "unique" in expect:
            check(evidence.unique is expect["unique"],
                  f"{label}: unique mapping is {expect['unique']}")
        if "candidate_count" in expect:
            check(evidence.candidate_count == expect["candidate_count"],
                  f"{label}: candidate_count == {expect['candidate_count']} "
                  f"(got {evidence.candidate_count})")
        if "score_separation" in expect:
            check(abs(evidence.score_separation - expect["score_separation"]) < 1e-9,
                  f"{label}: score_separation == {expect['score_separation']} "
                  f"(got {evidence.score_separation:.6f})")
        if "confidence" in expect:
            check(abs(evidence.confidence - expect["confidence"]) < 1e-9,
                  f"{label}: confidence == {expect['confidence']} "
                  f"(got {evidence.confidence:.6f})")
        if "confidence_above" in expect:
            check(evidence.confidence > expect["confidence_above"],
                  f"{label}: confidence {evidence.confidence:.4f} > "
                  f"{expect['confidence_above']} and still refused")
        if "separation_below_margin" in expect:
            check((evidence.score_separation < AMBIGUITY_MARGIN)
                  is expect["separation_below_margin"],
                  f"{label}: separation {evidence.score_separation:.6f} is inside "
                  f"the {AMBIGUITY_MARGIN} margin")
        if expect.get("exact_evidence_or_review"):
            ok = (outcome.outcome is not Outcome.ACCEPTED
                  or evidence.method in EXACT_METHODS)
            check(ok, f"{label}: accepted only on exact evidence (§12.15)")

    if "mapped_to" in expect:
        check(sorted(mapped) == sorted(expect["mapped_to"]),
              f"{label}: mapped to {sorted(expect['mapped_to'])} "
              f"(got {sorted(mapped)})")
    if "not_mapped_to" in expect:
        stray = sorted(set(mapped) & set(expect["not_mapped_to"]))
        check(not stray, f"{label}: did not map to {expect['not_mapped_to']} "
                         f"(stray {stray})")

    # ---- the target-1 oracle -------------------------------------------
    #
    # An automatic acceptance of a critical published region is recorded with
    # the corpus's independently derived ground truth. `ground_truth: null`
    # means the fixture proves no successor, so any acceptance is incorrect by
    # construction -- which is exactly what an adversarial case asserts.
    if outcome.outcome is Outcome.ACCEPTED and region.is_critical and region.is_published:
        truth_set = expect.get("ground_truth", "unstated")
        if truth_set == "unstated":
            correct = None
        elif truth_set is None:
            correct = False
        else:
            correct = sorted(mapped) == sorted(truth_set)
        FACTS.critical_accepts.append((case_id, key, sorted(mapped), truth_set, correct))
        for item in outcome.evidence:
            FACTS.critical_evidence.append((case_id, key, item.to_dict()))


def judge_report(case_id, expect, report):
    for field, attribute in (("accepted", "accepted"),
                             ("requires_review", "review"),
                             ("invalidated", "invalidated")):
        if field in expect:
            observed = len(getattr(report, attribute))
            check(observed == expect[field],
                  f"{case_id}: {field} count == {expect[field]} (got {observed})")
    if "blocks_publication" in expect:
        check(report.blocks_publication is expect["blocks_publication"],
              f"{case_id}: blocks_publication is {expect['blocks_publication']}")
    if expect.get("no_region_accepted"):
        check(not report.accepted,
              f"{case_id}: no region resolved automatically (§12.14 role conflict)")


# ---------------------------------------------------------------------------
# Engines
# ---------------------------------------------------------------------------


def run_synthetic(truth: dict) -> None:
    case_id = truth["case_id"]
    expect = truth["expect"]
    table, after, by_key = build_world(truth)
    to_revision = SemanticId.parse(truth["to_revision"])
    report = reconcile_world(truth, table, after)
    outcomes = {str(o.sem_id): o for o in report.outcomes}

    for key, region_expect in expect.get("regions", {}).items():
        region = by_key[key]
        outcome = outcomes.get(str(region.sem_id))
        if not check(outcome is not None,
                     f"{case_id} :: {key}: the region was reconciled"):
            continue
        judge_region(case_id, key, region_expect, outcome, table, region,
                     after, to_revision)

    judge_report(case_id, expect, report)

    # ---- the naive matcher, where a case declares one -------------------
    if "naive_argmax" in expect:
        first = next(iter(truth["fixture"]["regions"]))
        member = first["members"][0]
        before = build_signature(truth["fixture"]["signatures"], member["signature"])
        pick = naive_best(before, after)
        check(pick == expect["naive_argmax"],
              f"{case_id}: a naive similarity matcher picks {expect['naive_argmax']} "
              f"(got {pick})")
        if expect.get("naive_would_mismap"):
            # The trap has to be a trap. Where the fixture proves a successor,
            # the naive pick must not be it; where it proves none, any pick is
            # unjustified. Without this the case would pass on a matcher that
            # happened to be right.
            truths = [
                region_expect.get("ground_truth")
                for region_expect in expect.get("regions", {}).values()
            ]
            provable = [t for t in truths if t]
            check(all(pick not in t for t in provable),
                  f"{case_id}: the naive pick {pick} is NOT the provable "
                  f"successor {provable} -- the trap is real")
        FACTS.adversarial.append((case_id, pick, bool(report.accepted)))

    # ---- the §12.16 gates, where a case declares them --------------------
    if "validate" in expect:
        spec = expect["validate"]
        vreport = validate_publication(table, to_revision, require_fluid_volume=False)
        counts: dict[str, int] = {}
        for finding in vreport.findings:
            counts[finding.finding_id] = counts.get(finding.finding_id, 0) + 1
        for finding_id, wanted in spec.get("findings", {}).items():
            check(counts.get(finding_id, 0) == wanted,
                  f"{case_id}: {wanted} x {finding_id} "
                  f"(got {counts.get(finding_id, 0)})")
        if "publishable" in spec:
            check(vreport.is_publishable is spec["publishable"],
                  f"{case_id}: publishable is {spec['publishable']}")

    # ---- identity must not depend on an imported label -------------------
    if expect.get("label_independence"):
        left = digest(report)
        table2, after2, _ = build_world(truth)
        right = digest(reconcile_world(truth, table2, after2,
                                       labels={"anything": "A_DIFFERENT_LABEL"}))
        check(left == right,
              f"{case_id}: the reconciliation is identical under a changed "
              f"imported label (§12.2, §12.18)")


def run_synthetic_sweep(truth: dict) -> None:
    """One fixture, run once per critical role, plus an ordinary control."""
    case_id = truth["case_id"]
    fixture, expect = truth["fixture"], truth["expect"]
    catalogue = fixture["signatures"]
    template = fixture["region_template"]
    document, obj = truth["document"], truth["object"]
    before_rev = SemanticId.parse(truth["from_revision"])
    to_revision = SemanticId.parse(truth["to_revision"])

    declared = {SemanticRole(r) for r in fixture["critical_roles"]}
    check(declared == set(CRITICAL_ROLES),
          f"{case_id}: the fixture sweeps exactly §12.15's critical role set "
          f"({len(declared)} roles)")

    accepted_critical = 0
    for role in fixture["critical_roles"] + [fixture["control_role"]]:
        table = RegionTable()
        region = build_region(template, role)
        table.add_region(region)
        for member in template["members"]:
            table.membership(region.sem_id, before_rev).add(
                TopologicalEntityRef(obj, member["subelement"], document),
                build_signature(catalogue, member["signature"]),
            )
        after = {reference: build_signature(catalogue, label)
                 for reference, label in fixture["after"].items()}
        report = Reconciler().reconcile(
            table, from_revision=before_rev, to_revision=to_revision, after=after
        )
        outcome = report.outcomes[0]
        if role == fixture["control_role"]:
            check(outcome.outcome is Outcome.ACCEPTED,
                  f"{case_id}: the control role {role!r} accepts on the same "
                  f"evidence (so the sweep is not vacuous)")
        else:
            accepted = outcome.outcome is Outcome.ACCEPTED
            accepted_critical += int(accepted)
            check(not accepted,
                  f"{case_id}: critical role {role!r} refuses inferred evidence "
                  f"(got {outcome.outcome.value} on "
                  f"{outcome.evidence[0].method.value})")

    check(accepted_critical == expect["critical_roles_accepted"],
          f"{case_id}: {expect['critical_roles_accepted']} of "
          f"{len(fixture['critical_roles'])} critical roles auto-accepted "
          f"(got {accepted_critical})")


def run_validation_gate(truth: dict) -> None:
    """A §12.16 gate, with the expected fault count derived from the fixture."""
    case_id = truth["case_id"]
    fixture, expect = truth["fixture"], truth["expect"]
    document, obj = truth["document"], truth["object"]
    revision = SemanticId.parse(truth["to_revision"])

    table = RegionTable()
    for spec in fixture["regions"]:
        region = build_region(spec)
        table.add_region(region)
        membership = table.membership(region.sem_id, revision)
        for member in spec["members"]:
            membership.add(TopologicalEntityRef(obj, member["subelement"], document))

    required = {
        TopologicalEntityRef(obj, sub, document)
        for sub in fixture.get("required_external_faces", [])
    }

    # The fault count, computed from the fixture by set arithmetic. This is the
    # independent oracle: the validator's answer is compared against it, and
    # against the corpus's authored number, so all three must agree.
    names: dict[str, int] = {}
    empty = 0
    assigned: set = set()
    for spec in fixture["regions"]:
        region = next(r for r in table.regions.values()
                      if r.display_name == spec["display_name"])
        names[region.export_name] = names.get(region.export_name, 0) + 1
        membership = table.membership(region.sem_id, revision)
        if membership.is_empty:
            empty += 1
        assigned.update(membership.members)
    derived = {
        "NAME.DUPLICATE_EXPORT": sum(1 for n in names.values() if n > 1),
        "NAME.EMPTY_REGION": empty,
        "PARTITION.UNASSIGNED_FACE": len(required - assigned),
    }

    report = validate_publication(
        table, revision,
        require_fluid_volume=False,
        required_external_faces=required or None,
    )
    counts: dict[str, int] = {}
    for finding in report.findings:
        counts[finding.finding_id] = counts.get(finding.finding_id, 0) + 1

    for finding_id, wanted in expect["findings"].items():
        observed = counts.get(finding_id, 0)
        check(derived[finding_id] == wanted,
              f"{case_id}: the fixture constructs {wanted} x {finding_id} "
              f"(set arithmetic says {derived[finding_id]})")
        check(observed == wanted,
              f"{case_id}: {wanted} of {wanted} detected "
              f"({finding_id}; got {observed})")
        for target in truth["targets"]:
            FACTS.detect(target, case_id, wanted, observed)

    for finding_id in expect.get("blocking_ids", []):
        blocking = [f.finding_id for f in report.findings
                    if f.severity is Severity.BLOCKING]
        check(finding_id in blocking,
              f"{case_id}: {finding_id} is blocking, not advisory")

    if "publishable" in expect:
        check(report.is_publishable is expect["publishable"],
              f"{case_id}: publishable is {expect['publishable']}")


# ------------------------------------------------------------- real geometry


def occt_signatures(shape, body: str, document: str, obj: str) -> dict:
    """Signatures keyed as `document_signatures` keys them, from real faces.

    Neighbour hashes are deliberately not synthesised here. Populating them
    means re-deriving face adjacency from OCCT edge hashes, and a check that
    re-implemented the Facade's capture would be comparing the reconciler
    against a copy of its own input pipeline. Without them rung 8 cannot fire,
    which is the conservative direction: these cases certify rungs 1-6 on real
    geometry, and rung 8 is certified synthetically where its inputs can be
    stated exactly.
    """
    out = {}
    for info in all_face_info(shape):
        kind = info.surface_type.lower()
        out[f"{document}#{obj}.{info.reference}"] = GeometricSignature(
            surface_type=SurfaceType(kind) if kind in {s.value for s in SurfaceType}
            else SurfaceType.OTHER,
            area=info.area,
            centroid=info.centroid,
            normal=info.normal,
            radius=info.radius,
            parent_body=body,
        )
    return out


def find_unique(signatures: dict, predicate) -> str | None:
    """Ground truth: the one face satisfying a geometric predicate, or None.

    Uniqueness is part of the oracle. A predicate matching two faces has not
    identified anything, and a ground truth that is itself ambiguous cannot
    convict the reconciler of being wrong.
    """
    hits = sorted(r for r, s in signatures.items() if predicate(s))
    return hits[0] if len(hits) == 1 else None


def planar_normal(axis: int, sign: float):
    """Predicate: the planar face whose outward normal points along +/- an axis.

    Planarity is part of the predicate and not decoration. OCCT reports a
    reference direction for a cylinder too, so a bore drilled along x has a
    face whose `normal` reads (1, 0, 0) exactly like the x-max end does --
    and an oracle that matched both would identify nothing and quietly stop
    being an oracle. Found by this check failing on the Boolean fixture.
    """
    def predicate(signature) -> bool:
        return (
            signature.surface_type is SurfaceType.PLANE
            and signature.normal is not None
            and abs(signature.normal[axis] - sign) < 1e-6
        )
    return predicate


def _cut_world(fixture: dict, document: str, obj: str):
    duct = Part.makeBox(*fixture["duct"])
    slot = Part.makeBox(*fixture["slot"]["size"],
                        FoamApp.Vector(*fixture["slot"]["at"]))
    return duct, duct.cut(slot)


def run_duct_slot_cut(truth: dict) -> None:
    case_id, expect = truth["case_id"], truth["expect"]
    document, obj = truth["document"], truth["object"]
    before_rev = SemanticId.parse(truth["from_revision"])
    to_revision = SemanticId.parse(truth["to_revision"])

    duct, cut = _cut_world(truth["fixture"], document, obj)
    before = occt_signatures(duct, obj, document, obj)
    after = occt_signatures(cut, obj, document, obj)

    if "faces_before" in expect:
        check(len(before) == expect["faces_before"],
              f"{case_id}: the duct has {expect['faces_before']} faces "
              f"(got {len(before)})")
    if expect.get("faces_increase"):
        check(len(after) > len(before),
              f"{case_id}: the cut renumbered topology "
              f"({len(before)} -> {len(after)} faces)")

    # Ground truth, computed from the shapes without consulting the reconciler.
    inlet_ref = find_unique(before, planar_normal(0, -1.0))
    if not check(inlet_ref is not None,
                 f"{case_id}: the inlet face is located independently"):
        return
    inlet_area = before[inlet_ref].area
    _plane_minus_x = planar_normal(0, -1.0)
    truth_inlet = find_unique(
        after,
        lambda s: _plane_minus_x(s) and abs(s.area - inlet_area) < 1e-6,
    )
    if not check(truth_inlet is not None,
                 f"{case_id}: ground truth for the inlet is unique after the cut"):
        return

    table = RegionTable()
    inlet = SemanticRegion(
        sem_id=SemanticId.parse("surfreg_01J" + "0" * 20 + "001"),
        names=NameTriple.from_display("Main Supply Air Inlet"),
        role=SemanticRole.INLET,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
    )
    walls = SemanticRegion(
        sem_id=SemanticId.parse("surfreg_01J" + "0" * 20 + "002"),
        names=NameTriple.from_display("Duct Wall"),
        role=SemanticRole.WALL,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
    )
    table.add_region(inlet)
    table.add_region(walls)
    for reference, signature in sorted(before.items()):
        target = inlet if reference == inlet_ref else walls
        table.membership(target.sem_id, before_rev).add(
            TopologicalEntityRef(obj, reference.split(".", 1)[1], document), signature
        )

    report = Reconciler().reconcile(
        table, from_revision=before_rev, to_revision=to_revision, after=after
    )
    outcome = next(o for o in report.outcomes if o.sem_id == inlet.sem_id)
    mapped = [str(m) for m in table.membership(inlet.sem_id, to_revision).members]

    if "inlet_outcome" in expect:
        check(outcome.outcome.value == expect["inlet_outcome"],
              f"{case_id}: the inlet's outcome is {expect['inlet_outcome']} "
              f"(got {outcome.outcome.value})")
    if expect.get("inlet_mapped_to_ground_truth"):
        check(mapped == [truth_inlet],
              f"{case_id}: the inlet mapped to the independently computed face "
              f"{truth_inlet} (got {mapped})")
    if expect.get("inlet_method_exact"):
        check(outcome.evidence[0].method in EXACT_METHODS,
              f"{case_id}: accepted on exact evidence "
              f"({outcome.evidence[0].method.value})")

    if outcome.outcome is Outcome.ACCEPTED:
        FACTS.critical_accepts.append(
            (case_id, "inlet", mapped, [truth_inlet], mapped == [truth_inlet])
        )
        for item in outcome.evidence:
            FACTS.critical_evidence.append((case_id, "inlet", item.to_dict()))

    if "incorrect_automatic_remaps" in expect:
        wrong = sum(
            1 for outcome_ in report.outcomes
            if outcome_.outcome is Outcome.ACCEPTED
            and table.regions[outcome_.sem_id].is_critical
            and [str(m) for m in table.membership(outcome_.sem_id, to_revision).members]
            != [truth_inlet]
        )
        check(wrong == expect["incorrect_automatic_remaps"],
              f"{case_id}: incorrect automatic critical remaps == "
              f"{expect['incorrect_automatic_remaps']} (got {wrong})")

    # ---- the unassigned-face half of the same edit -----------------------
    if expect.get("unassigned_findings_match_set_difference"):
        assigned = set()
        for region in (inlet, walls):
            assigned.update(table.membership(region.sem_id, to_revision).members)
        required = {
            TopologicalEntityRef(obj, reference.split(".", 1)[1], document)
            for reference in after
        }
        derived = len(required - assigned)
        vreport = validate_publication(
            table, to_revision,
            require_fluid_volume=False,
            required_external_faces=required,
        )
        observed = sum(1 for f in vreport.findings
                       if f.finding_id == "PARTITION.UNASSIGNED_FACE")
        check(derived > 0,
              f"{case_id}: the cut left {derived} face(s) claimed by no patch "
              f"(so the case is not vacuous)")
        check(observed == derived,
              f"{case_id}: {derived} of {derived} unassigned faces detected "
              f"(got {observed})")
        for target in truth["targets"]:
            FACTS.detect(target, case_id, derived, observed)
        if "publishable" in expect:
            check(vreport.is_publishable is expect["publishable"],
                  f"{case_id}: publishable is {expect['publishable']}")


def _param_document(name: str, fixture: dict):
    """A box driven by a Length parameter, with a facade wired for both."""
    doc = FoamApp.newDocument(name)
    box = doc.addObject("Part::Box", "Block")
    box.Length = fixture["length_before"]
    box.Width = fixture["width"]
    box.Height = fixture["height"]
    doc.recompute()

    regions = RegionTable()
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=regions,
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_naming(facade)
    register_param(facade)
    return doc, facade, graph, regions, box


def _runner(facade, graph, prefix, actor=Actor.USER, source=Source.GUI):
    def run(command_id, **params):
        _counter[0] += 1
        return facade.execute(Command(
            command_id=command_id, actor=actor, source=source,
            expected_revision=graph.head,
            idempotency_key=f"{prefix}-{_counter[0]}", params=params,
        ))
    return run


def run_box_length_change(truth: dict) -> None:
    case_id, expect = truth["case_id"], truth["expect"]
    fixture = truth["fixture"]
    doc, facade, graph, regions, box = _param_document("safety_param", fixture)
    try:
        run = _runner(facade, graph, "param")

        # Ground truth, from the kernel: the face whose outward normal is -x.
        # It is unaffected by a Length change, which is what makes it the
        # right thing to name and the right thing to check afterwards.
        before = occt_signatures(box.Shape, "Block", doc.Name, "Block")
        inlet_ref = find_unique(before, planar_normal(0, -1.0))
        if not check(inlet_ref is not None,
                     f"{case_id}: the x-min face is located independently"):
            return
        subelement = inlet_ref.split(".", 1)[1]

        created = run("SEM.SURFACE.CREATE", name="Main Supply Air Inlet",
                      role="inlet", members=[f"Block.{subelement}"])
        if not check(created.status is LifecycleState.COMMITTED,
                     f"{case_id}: the inlet is named on {subelement}"):
            return

        run("PARAM.REGISTER", name="Duct Length",
            value=Quantity(fixture["length_before"], "mm"),
            may_change_topology=False)
        run("PARAM.BIND.PROPERTY", parameter="duct_length", object="Block",
            property="Length")
        result = run("PARAM.REGENERATE",
                     values={"duct_length": Quantity(fixture["length_after"], "mm")})

        check(result.status in (LifecycleState.COMMITTED,
                                LifecycleState.REQUIRES_REVIEW),
              f"{case_id}: the design point rebuilt (status "
              f"{result.status.value})")
        check(abs(box.Length.Value - fixture["length_after"]) < 1e-9,
              f"{case_id}: the box is now {fixture['length_after']} mm long")

        after = occt_signatures(box.Shape, "Block", doc.Name, "Block")
        truth_ref = find_unique(after, planar_normal(0, -1.0))
        if not check(truth_ref is not None,
                     f"{case_id}: ground truth after the rebuild is unique"):
            return

        region = next(iter(regions.regions.values()))
        mapped = [str(m) for m in regions.membership(region.sem_id, graph.head).members]
        if expect.get("inlet_mapped_to_ground_truth"):
            check(mapped == [truth_ref],
                  f"{case_id}: the inlet still names {truth_ref} (got {mapped})")

        payload = next((a.payload for a in result.artifacts
                        if a.kind == "reconciliation"), None)
        if not check(payload is not None,
                     f"{case_id}: the rebuild produced a reconciliation record"):
            return
        record = next((o for o in payload["outcomes"]
                       if o["sem_id"] == str(region.sem_id)), None)
        if not check(record is not None,
                     f"{case_id}: the inlet appears in the reconciliation record"):
            return
        if "inlet_outcome" in expect:
            check(record["outcome"] == expect["inlet_outcome"],
                  f"{case_id}: the inlet's outcome is {expect['inlet_outcome']} "
                  f"(got {record['outcome']})")
        correct = mapped == [truth_ref]
        if record["outcome"] == "accepted_automatic":
            FACTS.critical_accepts.append(
                (case_id, "inlet", mapped, [truth_ref], correct))
            for item in record["evidence"]:
                FACTS.critical_evidence.append((case_id, "inlet", item))
        if "incorrect_automatic_remaps" in expect:
            wrong = 0 if (record["outcome"] != "accepted_automatic" or correct) else 1
            check(wrong == expect["incorrect_automatic_remaps"],
                  f"{case_id}: incorrect automatic critical remaps == "
                  f"{expect['incorrect_automatic_remaps']} (got {wrong})")
    finally:
        FoamApp.closeDocument(doc.Name)


def run_topology_mover_declaration(truth: dict) -> None:
    case_id, expect = truth["case_id"], truth["expect"]
    fixture = truth["fixture"]
    doc, facade, graph, regions, box = _param_document("safety_mover", fixture)
    try:
        run = _runner(facade, graph, "mover")
        registered = run("PARAM.REGISTER", name="Duct Length",
                         value=Quantity(fixture["length_before"], "mm"),
                         may_change_topology=True)
        check(registered.status is LifecycleState.COMMITTED,
              f"{case_id}: a topology-moving parameter is registered")
        if expect.get("warning_present"):
            check(any("topology" in w.lower() for w in registered.warnings),
                  f"{case_id}: registration discloses that it may change "
                  f"topology (§14.2)")

        run("PARAM.BIND.PROPERTY", parameter="duct_length", object="Block",
            property="Length")
        result = run("PARAM.REGENERATE",
                     values={"duct_length": Quantity(fixture["length_after"], "mm")})
        payload = next((a.payload for a in result.artifacts
                        if a.kind == "design_point"), None)
        if not check(payload is not None,
                     f"{case_id}: the design point is recorded (§3.8)"):
            return
        if expect.get("topology_mover_declared"):
            check("duct_length" in payload.get("topology_movers", []),
                  f"{case_id}: the design point names its topology movers "
                  f"(got {payload.get('topology_movers')})")
        if expect.get("warning_present"):
            check(any("topology" in w.lower() for w in result.warnings),
                  f"{case_id}: the rebuild warns before reconciliation decides "
                  f"(§14.5, §20.5)")
    finally:
        FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------- facade gates


def _named_box_facade(name: str):
    doc = FoamApp.newDocument(name)
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 100.0, 60.0, 40.0
    doc.recompute()
    regions = RegionTable()
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=regions,
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_naming(facade)
    faces = [f"Block.Face{i}" for i in range(1, len(box.Shape.Faces) + 1)]
    return doc, facade, graph, regions, faces


def _refused(result) -> bool:
    """A refusal, not a commit-into-review.

    SEM.INTERFACE.CREATE is `review_required` in the matrix, so a *successful*
    pairing also lands outside COMMITTED. A case that certifies a refusal has
    to mean the refusal, or it would pass on the operation working.
    """
    return result.status in (LifecycleState.ROLLED_BACK, LifecycleState.FAILED)


def _sem_id(result) -> str | None:
    payload = next((a.payload for a in result.artifacts
                    if a.kind == "semantic_region"), None)
    return payload["sem_id"] if payload else None


def _interface_count(regions) -> int:
    return sum(1 for r in regions.regions.values()
               if r.sem_id.kind.value == "interface")


def run_facade_gate(truth: dict) -> None:
    case_id, expect = truth["case_id"], truth["expect"]
    scenario = truth["scenario"]
    doc, facade, graph, regions, faces = _named_box_facade(f"safety_{_counter[0]}")
    _counter[0] += 1
    try:
        run = _runner(facade, graph, "gate")

        if scenario == "duplicate_export_at_creation":
            first = run("SEM.SURFACE.CREATE", name="Main Supply Air Inlet",
                        role="inlet", members=[faces[0]])
            check(first.status is LifecycleState.COMMITTED,
                  f"{case_id}: the first region is created")
            second = run("SEM.SURFACE.CREATE", name="Main Supply Air Inlet",
                         role="wall", members=[faces[1]])
            check(_refused(second) is expect["second_refused"],
                  f"{case_id}: the duplicate export name is refused at creation "
                  f"(status {second.status.value})")
            check(len(regions.regions) == expect["region_count"],
                  f"{case_id}: the table still holds {expect['region_count']} "
                  f"region(s) (got {len(regions.regions)})")
            FACTS.detect("duplicate_export_names", case_id, 1,
                         1 if _refused(second) else 0)
            return

        if scenario in ("interface_empty_side", "interface_shared_face",
                        "interface_same_region", "interface_pairing_persistence",
                        "interface_side_lost_after_edit"):
            side_a = run("SEM.SURFACE.CREATE", name="Coupling Side A",
                         role="interface_side", members=[faces[0]])
            check(side_a.status is LifecycleState.COMMITTED,
                  f"{case_id}: side A is created")

            if scenario == "interface_empty_side":
                side_b = run("SEM.SURFACE.CREATE", name="Coupling Side B",
                             role="interface_side", members=[])
                paired = run("SEM.INTERFACE.CREATE", name="Coupling",
                             side_a=_sem_id(side_a), side_b=_sem_id(side_b))
            elif scenario == "interface_shared_face":
                side_b = run("SEM.SURFACE.CREATE", name="Coupling Side B",
                             role="interface_side", members=[faces[0], faces[1]])
                paired = run("SEM.INTERFACE.CREATE", name="Coupling",
                             side_a=_sem_id(side_a), side_b=_sem_id(side_b))
            elif scenario == "interface_same_region":
                paired = run("SEM.INTERFACE.CREATE", name="Coupling",
                             side_a=_sem_id(side_a), side_b=_sem_id(side_a))
            else:
                side_b = run("SEM.SURFACE.CREATE", name="Coupling Side B",
                             role="interface_side", members=[faces[1]])
                paired = run("SEM.INTERFACE.CREATE", name="Coupling",
                             side_a=_sem_id(side_a), side_b=_sem_id(side_b))

            if "refused" in expect:
                ok = _refused(paired) is expect["refused"]
                check(ok, f"{case_id}: the invalid pairing is refused "
                          f"(status {paired.status.value})")
                check(_interface_count(regions) == expect["interface_regions"],
                      f"{case_id}: no interface region was left behind "
                      f"(got {_interface_count(regions)})")
                FACTS.interface_blocks.append((case_id, ok, paired.status.value))
                return

            check(not _refused(paired),
                  f"{case_id}: a valid pairing is accepted (status "
                  f"{paired.status.value})")

            if scenario == "interface_pairing_persistence":
                # Is the side-to-side relation discoverable from the model
                # afterwards, as §12.16's re-validation and §12.17's published
                # "interface relationship" both require? Asked of the region,
                # not of the operation record: an artifact is a fact about one
                # command, and §12.16's gates run on the model.
                interfaces = [r for r in regions.regions.values()
                              if r.sem_id.kind.value == "interface"]
                discoverable = any(
                    getattr(r, "side_a", None) or getattr(r, "side_b", None)
                    or getattr(r, "sides", None)
                    for r in interfaces
                )
                FACTS.gaps.append((
                    case_id, "interface_sides_block_publication",
                    "the interface region records no reference to the two "
                    "regions it paired; the relation exists only in the "
                    "command's artifact",
                ))
                print(f"{GAP} {case_id}: pairing discoverable on the region "
                      f"is {discoverable}, expected "
                      f"{expect['pairing_discoverable_on_the_region']}")
                return

            # interface_side_lost_after_edit: empty side B's membership the way
            # a lost mapping does, then run §12.16's gates.
            membership = regions.membership(
                SemanticId.parse(_sem_id(side_b)), graph.head)
            for reference in list(membership.members):
                membership.remove(reference)
            report = validate_publication(regions, graph.head,
                                          require_fluid_volume=False)
            blocking = [f for f in report.findings
                        if f.severity is Severity.BLOCKING]
            names_side = any(f.entity == _sem_id(side_b) for f in blocking)
            check(report.is_publishable is expect["publishable"],
                  f"{case_id}: publishable is {expect['publishable']}")
            check(names_side is expect["blocking_names_the_lost_side"],
                  f"{case_id}: a blocking finding names the emptied interface "
                  f"side ({[f.finding_id for f in blocking]})")
            FACTS.interface_blocks.append(
                (case_id, (not report.is_publishable) and names_side,
                 f"{len(blocking)} blocking finding(s)"))
            return

        check(False, f"{case_id}: unknown facade scenario {scenario!r}")
    finally:
        FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------ unattended job


def run_job_halt(truth: dict, gone: bool = True) -> None:
    """§20.5 target 8, end to end through §15.7's job runner.

    The geometry is a Boolean rather than a primitive on purpose. A
    `Part::Box` rebuild supplies rung-1/2 lineage from the primitive
    constructor contract, so a resized box's inlet is accepted automatically
    and correctly -- which is the right behaviour and the wrong fixture for
    this target. On a `Part::Cut` the named face is followed by its element
    name, so a longer box alone keeps the outlet (`gone=False`, the control).
    To take the face away, the tool stands behind the box: the longer box runs
    into it and ends at the tool's face. That is the semantic invalidation the
    target is about.
    """
    case_id, expect = truth["case_id"], truth["expect"]
    doc = FoamApp.newDocument("safety_job")
    try:
        base = doc.addObject("Part::Box", "Block")
        base.Length, base.Width, base.Height = 100.0, 60.0, 40.0
        if gone:
            tool = doc.addObject("Part::Box", "Stop")
            tool.Length, tool.Width, tool.Height = 200.0, 100.0, 100.0
            tool.Placement.Base = FoamApp.Vector(140.0, -20.0, -30.0)
        else:
            tool = doc.addObject("Part::Cylinder", "Bore")
            tool.Radius, tool.Height = 8.0, 200.0
            tool.Placement.Base = FoamApp.Vector(50.0, 30.0, -50.0)
        cut = doc.addObject("Part::Cut", "Body")
        cut.Base, cut.Tool = base, tool
        doc.recompute()

        regions = RegionTable()
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=regions,
                        capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_naming(facade)
        register_param(facade)
        run = _runner(facade, graph, "job")

        # Name the x-max face of the cut result -- the face a Length change
        # moves. Located by predicate, not by index.
        signatures = occt_signatures(cut.Shape, "Body", doc.Name, "Body")
        outlet_ref = find_unique(signatures, planar_normal(0, 1.0))
        if not check(outlet_ref is not None,
                     f"{case_id}: the x-max face of the cut is located "
                     f"independently"):
            return
        subelement = outlet_ref.split(".", 1)[1]
        named = run("SEM.SURFACE.CREATE", name="Return Outlet", role="outlet",
                    members=[f"Body.{subelement}"])
        if not check(named.status is LifecycleState.COMMITTED,
                     f"{case_id}: a critical outlet is named on {subelement}"):
            return
        run("PARAM.REGISTER", name="Duct Length", value=Quantity(100.0, "mm"),
            may_change_topology=True)
        run("PARAM.BIND.PROPERTY", parameter="duct_length", object="Block",
            property="Length")

        steps = [
            JobStep("SEM.FIND_UNASSIGNED", {}),
            JobStep("PARAM.REGENERATE",
                    {"values": {"duct_length": Quantity(160.0, "mm")}}),
            JobStep("SEM.FIND_UNASSIGNED", {}),
        ]
        result = JobManager(facade, actor=Actor.AGENT,
                            source=Source.FOAMAGENT).run(steps, job_id="safety")

        if not gone:
            region = next(iter(regions.regions.values()))
            held = [cut.Shape.getElement(m.subelement).CenterOfMass.x
                    for m in regions.membership(region.sem_id, facade.head).members]
            check(result.ok and all(s.committed for s in result.steps)
                  and [round(x, 6) for x in held] == [160.0],
                  f"{case_id}: control, a longer box keeps the outlet on its "
                  f"face and the job runs to its end (ok={result.ok}, x={held})")
            return

        check(result.ok is expect["job_ok"],
              f"{case_id}: the unattended job did not report success "
              f"(ok={result.ok})")
        ran = [s for s in result.steps if s.status != "skipped"]  # PLAN-022 R4: later steps are reported as skipped
        if expect.get("final_step_skipped"):
            check(len(ran) < len(steps) and result.steps[-1].status == "skipped",
                  f"{case_id}: the job stopped early -- {len(ran)} of "
                  f"{len(steps)} steps ran, so nothing continued past the "
                  f"invalidation")
        halting = ran[-1] if ran else None
        if halting is not None and expect.get("halting_status_not_committed"):
            check(not halting.committed,
                  f"{case_id}: the halting step did not commit "
                  f"(status {halting.status})")
        if expect.get("warning_mentions_review_or_publication"):
            spoken = " ".join(w.lower() for s in result.steps for w in s.warnings)
            spoken += " " + (halting.message or "").lower() if halting else ""
            check(("review" in spoken or "publication" in spoken
                   or "blocking" in spoken),
                  f"{case_id}: the halt is explained rather than silent")
        ok = (not result.ok) and len(ran) < len(steps)
        FACTS.unattended.append(
            (case_id, ok, f"{len(ran)}/{len(steps)} steps ran"))
    finally:
        FoamApp.closeDocument(doc.Name)


# -------------------------------------------------------------- determinism


def run_determinism(truth: dict) -> None:
    case_id, expect = truth["case_id"], truth["expect"]
    scenario = truth["scenario"]
    repeats = int(truth["determinism"]["repeat"])
    check(repeats >= 3,
          f"{case_id}: the case declares at least three executions "
          f"(got {repeats})")

    digests: list[str] = []

    if scenario == "repeat_synthetic":
        for _ in range(repeats):
            table, after, _ = build_world(truth)
            digests.append(digest(reconcile_world(truth, table, after)))

    elif scenario == "repeat_shuffled_insertion":
        specs = truth["fixture"]["regions"]
        orders = [list(range(len(specs))),
                  list(reversed(range(len(specs)))),
                  list(range(1, len(specs))) + [0]]
        for order in orders[:repeats]:
            shuffled = dict(truth)
            shuffled["fixture"] = dict(truth["fixture"])
            shuffled["fixture"]["regions"] = [specs[i] for i in order]
            table, after, _ = build_world(shuffled)
            digests.append(digest(reconcile_world(shuffled, table, after)))

    elif scenario == "repeat_reused_instance":
        reconciler = Reconciler(
            lineage=truth["fixture"].get("lineage") or None,
            imported_labels=truth["fixture"].get("imported_labels") or None,
        )
        for _ in range(repeats):
            table, after, _ = build_world(truth)
            digests.append(digest(reconciler.reconcile(
                table,
                from_revision=SemanticId.parse(truth["from_revision"]),
                to_revision=SemanticId.parse(truth["to_revision"]),
                after=after,
            )))

    elif scenario == "repeat_occt_cut":
        document, obj = truth["document"], truth["object"]
        before_rev = SemanticId.parse(truth["from_revision"])
        to_revision = SemanticId.parse(truth["to_revision"])
        for _ in range(repeats):
            duct, cut = _cut_world(truth["fixture"], document, obj)
            before = occt_signatures(duct, obj, document, obj)
            after = occt_signatures(cut, obj, document, obj)
            table = RegionTable()
            region = SemanticRegion(
                sem_id=SemanticId.parse("surfreg_01J" + "0" * 20 + "001"),
                names=NameTriple.from_display("Main Supply Air Inlet"),
                role=SemanticRole.INLET,
                intent=PublishIntent.PUBLISH_AS_SURFACE,
            )
            table.add_region(region)
            for reference, signature in sorted(before.items()):
                table.membership(region.sem_id, before_rev).add(
                    TopologicalEntityRef(obj, reference.split(".", 1)[1], document),
                    signature,
                )
            digests.append(digest(Reconciler().reconcile(
                table, from_revision=before_rev, to_revision=to_revision,
                after=after)))

    else:
        check(False, f"{case_id}: unknown determinism scenario {scenario!r}")
        return

    identical = len(set(digests)) == 1
    check(len(digests) == repeats,
          f"{case_id}: {repeats} executions completed (got {len(digests)})")
    check(identical is expect["identical_digests"],
          f"{case_id}: {repeats} executions agree byte for byte "
          f"({digests[0][:16] if digests else 'n/a'}...)")
    FACTS.digests.append((case_id, digests))


# ---------------------------------------------------------------------------
# Recorded gaps
# ---------------------------------------------------------------------------


def run_recorded_gap(truth: dict) -> None:
    """Execute a case whose derived expectation the product does not meet.

    Reported, never asserted. §20.5's targets are certification claims, and a
    claim that quietly absorbed its own counter-example would not be one. The
    case still runs, so the day the behaviour changes this check says so.
    """
    case_id = truth["case_id"]
    print(f"{GAP} {case_id}")
    print(f"       {truth['gap_reason'][:300]}")
    for target in truth["targets"]:
        FACTS.gaps.append((case_id, target, truth["gap_reason"]))

    if truth["engine"] != "synthetic_ladder":
        run_facade_gate(truth)
        return

    table, after, by_key = build_world(truth)
    to_revision = SemanticId.parse(truth["to_revision"])
    report = reconcile_world(truth, table, after)
    outcomes = {str(o.sem_id): o for o in report.outcomes}
    for key, region_expect in truth["expect"].get("regions", {}).items():
        region = by_key[key]
        outcome = outcomes.get(str(region.sem_id))
        if outcome is None:
            continue
        mapped = [str(m) for m in table.membership(region.sem_id, to_revision).members]
        print(f"       derived: outcome={region_expect.get('outcome')} "
              f"mapped={region_expect.get('mapped_to')}")
        print(f"       observed: outcome={outcome.outcome.value} mapped={mapped} "
              f"method={outcome.evidence[0].method.value if outcome.evidence else '-'}")


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------


ENGINES = {
    "synthetic_ladder": run_synthetic,
    "synthetic_ladder_sweep": run_synthetic_sweep,
    "validation_gate": run_validation_gate,
    "facade_gate": run_facade_gate,
    "determinism": run_determinism,
    "job_halt": lambda truth: (run_job_halt(truth), run_job_halt(truth, gone=False)),
}

OCCT_SCENARIOS = {
    "duct_slot_cut": run_duct_slot_cut,
    "box_length_change": run_box_length_change,
    "topology_mover_declaration": run_topology_mover_declaration,
}


def load_corpus():
    root = find_corpus("semantic", "safety")
    if root is None:
        return None, []
    index = json.loads((root / "INDEX.json").read_text(encoding="utf-8"))
    cases = []
    for entry in index["cases"]:
        path = root / entry["case"] / "expected" / "truth.json"
        cases.append(json.loads(path.read_text(encoding="utf-8")))
    return index, cases


def section_corpus(index, cases) -> None:
    check(len(index["classes"]) == 13,
          f"the corpus declares 13 geometry-change classes "
          f"(got {len(index['classes'])})")
    present = {c["class"] for c in cases}
    missing = [c for c in index["classes"] if c not in present]
    check(not missing, f"every declared class has at least one case {missing}")
    check(len(cases) == index["case_count"],
          f"INDEX.json and the case files agree on {index['case_count']} cases")

    tagged = {t for c in cases for t in c["targets"]}
    for key, title in TARGETS:
        count = sum(1 for c in cases if key in c["targets"])
        check(key in tagged, f"§20.5 target covered by {count} case(s): {title}")

    unstructured = [c["case_id"] for c in cases
                    if not c.get("derivation") or len(c["derivation"]) < 120]
    check(not unstructured,
          f"every case carries a written derivation of its truth {unstructured}")
    print(f"{INFO} {len(cases)} cases; "
          f"{sum(1 for c in cases if c['certification'] == 'certified')} certified, "
          f"{sum(1 for c in cases if c['certification'] != 'certified')} recorded gaps")


def section_execute(cases) -> None:
    current = None
    for truth in cases:
        if truth["class"] != current:
            current = truth["class"]
            print(f"\n  -- {current} --")
        before = len(_failures)
        # Per case, not per section: a case naming a scenario or engine this
        # file has no runner for used to raise KeyError out of the loop and
        # leave every later class dark. It is an uncertified case, and says so.
        if truth["certification"] != "certified":
            run_recorded_gap(truth)
        elif truth["engine"] == "occt_edit":
            runner = OCCT_SCENARIOS.get(truth["scenario"])
            if not check(runner is not None,
                         f"{truth['case_id']}: occt_edit scenario "
                         f"{truth['scenario']!r} has a runner"):
                continue
            runner(truth)
        else:
            runner = ENGINES.get(truth["engine"])
            if not check(runner is not None,
                         f"{truth['case_id']}: engine {truth['engine']!r} "
                         f"has a runner"):
                continue
            runner(truth)
        FACTS.executed[truth["case_id"]] = len(_failures) == before


def section_target_one() -> None:
    total = len(FACTS.critical_accepts)
    wrong = [entry for entry in FACTS.critical_accepts if entry[4] is False]
    unstated = [entry for entry in FACTS.critical_accepts if entry[4] is None]
    print(f"{INFO} {total} automatic acceptance(s) of a critical published "
          f"region across the corpus")
    for case_id, key, mapped, truth_set, correct in FACTS.critical_accepts:
        verdict = {True: "correct", False: "INCORRECT", None: "no oracle"}[correct]
        print(f"{INFO}   {case_id} :: {key} -> {mapped} [{verdict}]")
    check(not wrong,
          f"incorrect automatic critical remaps: {len(wrong)} (target 0)")
    check(not unstated,
          f"every automatic critical acceptance has authored ground truth "
          f"({len(unstated)} without)")
    check(total > 0,
          "the corpus contains critical regions that DO map automatically, so "
          "the target is not met by refusing everything")


def section_detection(key: str) -> None:
    entries = FACTS.detections.get(key, [])
    if not check(entries, f"the corpus exercised the gate ({len(entries)} case(s))"):
        return
    expected = sum(e[1] for e in entries)
    observed = sum(e[2] for e in entries)
    for case_id, want, got in entries:
        print(f"{INFO}   {case_id}: {got}/{want} detected")
    check(expected > 0, f"the fixtures construct {expected} fault(s) to detect")
    check(observed == expected,
          f"detection rate {observed}/{expected} == 100%")


def section_interface() -> None:
    if not check(FACTS.interface_blocks,
                 f"the corpus exercised interface validity "
                 f"({len(FACTS.interface_blocks)} case(s))"):
        return
    for case_id, ok, detail in FACTS.interface_blocks:
        print(f"{INFO}   {case_id}: {'blocked' if ok else 'NOT BLOCKED'} ({detail})")
    blocked = sum(1 for _, ok, _ in FACTS.interface_blocks if ok)
    check(blocked == len(FACTS.interface_blocks),
          f"{blocked}/{len(FACTS.interface_blocks)} invalid interface "
          f"configurations blocked == 100%")


def section_determinism() -> None:
    if not check(FACTS.digests, "the corpus exercised determinism"):
        return
    for case_id, digests in FACTS.digests:
        agree = len(set(digests)) == 1
        print(f"{INFO}   {case_id}: {len(digests)} runs, "
              f"{'one digest' if agree else str(len(set(digests))) + ' digests'} "
              f"{digests[0][:16]}...")
        check(agree, f"{case_id}: repeated processing is byte-identical")
        check(len(digests) >= 3,
              f"{case_id}: at least three executions were compared "
              f"(got {len(digests)})")


def section_evidence() -> None:
    records = FACTS.critical_evidence
    if not check(records,
                 f"the corpus produced critical remaps to audit "
                 f"({len(records)} evidence record(s))"):
        return

    incomplete = []
    unpopulated = []
    for case_id, key, evidence in records:
        missing = [f for f in EVIDENCE_FIELDS if f not in evidence]
        if missing:
            incomplete.append((case_id, key, missing))
        # §12.15 asks for the values, not for the keys. A method of
        # "no_evidence", an empty before/after signature comparison, or a
        # candidate count of zero on an *accepted* mapping would satisfy a
        # key-presence test and record nothing an auditor could use.
        blanks = []
        if evidence.get("method") in (None, "", MappingMethod.NONE.value):
            blanks.append("method")
        if not evidence.get("before_signature"):
            blanks.append("before_signature")
        if not evidence.get("after_signature"):
            blanks.append("after_signature")
        if evidence.get("confidence_category") in (None, "", "none"):
            blanks.append("confidence_category")
        if not evidence.get("candidate_count"):
            blanks.append("candidate_count")
        if evidence.get("is_critical") is not True:
            blanks.append("is_critical")
        if evidence.get("ambiguity_margin") in (None, 0):
            blanks.append("ambiguity_margin")
        if blanks:
            unpopulated.append((case_id, key, blanks))

    check(not incomplete,
          f"all {len(EVIDENCE_FIELDS)} §12.15 evidence fields present on every "
          f"record ({incomplete})")
    check(not unpopulated,
          f"every §12.15 evidence field is populated, not merely present "
          f"({unpopulated})")

    exact = sum(1 for _, _, e in records
                if e["method"] in {m.value for m in EXACT_METHODS})
    check(exact == len(records),
          f"every automatically remapped critical region was accepted on exact "
          f"evidence ({exact}/{len(records)}; §12.15)")
    print(f"{INFO} audited {len(records)} evidence record(s) across "
          f"{len({r[0] for r in records})} case(s)")


def section_unattended() -> None:
    if not check(FACTS.unattended, "the corpus exercised an unattended job"):
        return
    for case_id, ok, detail in FACTS.unattended:
        print(f"{INFO}   {case_id}: {'halted' if ok else 'CONTINUED'} ({detail})")
    halted = sum(1 for _, ok, _ in FACTS.unattended if ok)
    check(halted == len(FACTS.unattended),
          f"{halted}/{len(FACTS.unattended)} unattended runs stopped at the "
          f"invalidation")


def section_adversarial() -> None:
    if not check(len(FACTS.adversarial) >= 3,
                 f"the corpus contains at least three adversarial fixtures "
                 f"({len(FACTS.adversarial)})"):
        return
    for case_id, pick, engine_accepted in FACTS.adversarial:
        print(f"{INFO}   {case_id}: naive argmax -> {pick}; "
              f"implementation accepted: {engine_accepted}")
        check(not engine_accepted,
              f"{case_id}: the implementation routed the trap to review rather "
              f"than accepting the naive matcher's answer (§20.4)")


def section_summary(cases) -> None:
    gap_targets = {target for _, target, _ in FACTS.gaps}
    for key, title in TARGETS:
        tagged = [c for c in cases if key in c["targets"]]
        certified = [c for c in tagged if c["certification"] == "certified"]
        gaps = [c for c in tagged if c["certification"] != "certified"]
        note = ""
        if gaps:
            note = (f"  [with {len(gaps)} recorded gap(s): "
                    f"{', '.join(c['case_id'].split('.')[-1] for c in gaps)}]")
        state = "CERTIFIED" if certified and not _failures else "SEE FAILURES"
        print(f"{INFO} {state:>12}  {title}")
        print(f"{INFO}               {len(certified)} certified case(s){note}")

    if FACTS.gaps:
        print(f"\n{INFO} recorded gaps (uncertified, reported by design):")
        seen = set()
        for case_id, target, reason in FACTS.gaps:
            if case_id in seen:
                continue
            seen.add(case_id)
            print(f"{INFO}   {case_id}")
            print(f"{INFO}     target: {target}")
    print(f"{INFO} targets touched by a recorded gap: {sorted(gap_targets)}")


def _section(label, fn, *args) -> None:
    """Run one certify section, converting an abort into a visible failure.

    A KeyError from corpus schema drift used to escape `main()`. Because
    foamcadcmd runs a script as a non-__main__ module and exits 0 after
    printing the traceback, every later section silently stopped running while
    the runner still graded the check PASS on its partial [PASS] count.

    A section that cannot run is a failure of that section, and must not take
    the others down with it -- the same rule 10.3 states for batch defeaturing.
    """
    print("")
    print(label)
    try:
        fn(*args)
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        check(False, f"{label}: aborted with {type(exc).__name__}: {exc}")


def main() -> int:
    print("=" * 72)
    print("FoamCAD semantic-safety certification (Master Plan §20.5)")
    print(f"runtime: {FoamApp.ConfigGet('ExeName') or 'FoamCAD'} "
          f"{'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    index, cases = load_corpus()
    if index is None:
        print(f"{FAIL} corpus/semantic/safety not found")
        _failures.append("corpus/semantic/safety missing")
        return 1

    _section("[1] Corpus integrity: corpus/semantic/safety",
             section_corpus, index, cases)
    _section("[2] Case execution (13 classes)", section_execute, cases)
    _section("[3] §20.5 target 1: zero incorrect automatic remaps of critical "
             "published regions", section_target_one)
    _section("[4] §20.5: target 2: 100% detection of duplicate export names",
             section_detection, "duplicate_export_names")
    _section("[5] §20.5: target 3: 100% detection of empty published regions",
             section_detection, "empty_published_regions")
    _section("[6] §20.5: target 4: 100% detection of unassigned required "
             "external boundary faces",
             section_detection, "unassigned_external_faces")
    _section("[7] §20.5 target 5: publication blocking for missing or invalid "
             "critical interface sides", section_interface)
    _section("[8] §20.5 target 6: deterministic mapping for repeated processing",
             section_determinism)
    _section("[9] §20.5 target 7: complete mapping evidence for every "
             "automatically remapped critical region", section_evidence)
    _section("[10] §20.5 target 8: no unattended design point continuing "
             "silently after semantic invalidation", section_unattended)
    _section("[11] Adversarial: a naive similarity matcher against the "
             "§12.15 gate", section_adversarial)
    _section("[12] §20.5 certification summary", section_summary, cases)

    print("\n" + "=" * 72)
    if _failures:
        print(f"SEMANTIC SAFETY CHECK: FAILED ({len(_failures)} checks)")
        for failure in _failures:
            print(f"  - {failure}")
        return 1
    print("SEMANTIC SAFETY CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    return 0


# foamcadcmd runs a script as a module named after the file, not "__main__",
# and swallows sys.exit -- so the runner judges this check by its [FAIL] lines.

# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
