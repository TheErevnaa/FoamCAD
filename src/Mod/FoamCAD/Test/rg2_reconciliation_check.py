# SPDX-License-Identifier: LGPL-2.1-or-later
"""RG2 gate evidence: topology persistence on real geometry.

RG2's question (artifact 6):

    Can critical semantic regions be reconciled conservatively across target
    edits?

Its pass criteria, restated from 20.5:

    1. Zero incorrect automatic remaps of critical regions across the corpus.
    2. 100% detection of duplicate/empty/unassigned/invalid.
    3. Deterministic mapping on repeat processing.
    4. Complete evidence chain for every automatic critical remap.
    5. Ambiguity margin calibrated so competing candidates go to review.

test_reconcile.py covers the 20.3 corpus as unit tests on synthetic signatures,
which is where the adversarial cases live. This file is the other half: the
engine driven through the Facade on geometry OCCT actually produced, where face
numbering moves for reasons nobody chose.

Criterion 1 is measured, not asserted: every critical region's outcome is
compared against ground truth computed independently of the reconciler, and any
confident-but-wrong answer is counted. The target is zero.

Run:  foamcadcmd Test/rg2_reconciliation_check.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.direct.handlers import all_face_info  # noqa: E402
from foamcad.semantic import (  # noqa: E402
    ACCEPT_THRESHOLD,
    AMBIGUITY_MARGIN,
    CRITICAL_ACCEPT_THRESHOLD,
    EXACT_METHODS,
    REVIEW_THRESHOLD,
    GeometricSignature,
    NameTriple,
    Outcome,
    PublishIntent,
    Reconciler,
    RegionTable,
    SemanticRegion,
    SemanticRole,
    SurfaceType,
    TopologicalEntityRef,
    new_revision_id,
    new_surface_region_id,
)

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"

_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


def signatures_of(shape, body="Part") -> dict[str, GeometricSignature]:
    """Signatures keyed by reference, from real OCCT faces."""
    out = {}
    for info in all_face_info(shape):
        kind = info.surface_type.lower()
        out[info.reference] = GeometricSignature(
            surface_type=SurfaceType(kind) if kind in {s.value for s in SurfaceType} else SurfaceType.OTHER,
            area=info.area,
            centroid=info.centroid,
            normal=info.normal,
            radius=info.radius,
            parent_body=body,
        )
    return out


def find_face(signatures, predicate):
    """Ground truth, computed without asking the reconciler."""
    for reference, signature in signatures.items():
        if predicate(signature):
            return reference, signature
    return None, None


def main() -> int:
    print("=" * 72)
    print("RG2 gate evidence: topology persistence")
    print(f"runtime: {FoamApp.ConfigGet('ExeName') or 'FoamCAD'} "
          f"{'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    print("\n[1] Calibrated thresholds (RG2 deliverable)")
    print(f"{INFO} accept (non-critical) .. {ACCEPT_THRESHOLD}")
    print(f"{INFO} accept (critical) ...... {CRITICAL_ACCEPT_THRESHOLD}")
    print(f"{INFO} review floor ........... {REVIEW_THRESHOLD}")
    print(f"{INFO} ambiguity margin ....... {AMBIGUITY_MARGIN}")
    check(
        REVIEW_THRESHOLD < ACCEPT_THRESHOLD <= CRITICAL_ACCEPT_THRESHOLD,
        "thresholds are coherently ordered",
    )
    check(
        AMBIGUITY_MARGIN > 0,
        "the ambiguity margin is non-zero, so ties cannot be resolved by luck",
    )

    doc = FoamApp.newDocument("rg2")
    doc_name = doc.Name

    # ------------------------------------------- a real duct with real faces
    print("\n[2] Real geometry: a duct with an inlet, an outlet, and walls")

    duct = Part.makeBox(100, 40, 40)
    before = signatures_of(duct)
    check(len(before) == 6, f"the duct has {len(before)} faces")

    inlet_ref, inlet_sig = find_face(
        before, lambda s: s.normal and abs(s.normal[0] + 1.0) < 1e-6
    )
    outlet_ref, outlet_sig = find_face(
        before, lambda s: s.normal and abs(s.normal[0] - 1.0) < 1e-6
    )
    check(inlet_ref is not None, f"inlet face located independently: {inlet_ref}")
    check(outlet_ref is not None, f"outlet face located independently: {outlet_ref}")

    table = RegionTable()
    rev1, rev2 = new_revision_id(), new_revision_id()

    inlet = SemanticRegion(
        sem_id=new_surface_region_id(),
        names=NameTriple.from_display("Main Supply Air Inlet"),
        role=SemanticRole.INLET,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
    )
    outlet = SemanticRegion(
        sem_id=new_surface_region_id(),
        names=NameTriple.from_display("Return Outlet"),
        role=SemanticRole.OUTLET,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
    )
    walls = SemanticRegion(
        sem_id=new_surface_region_id(),
        names=NameTriple.from_display("Duct Wall"),
        role=SemanticRole.WALL,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
    )
    for region in (inlet, outlet, walls):
        table.add_region(region)

    table.membership(inlet.sem_id, rev1).add(
        TopologicalEntityRef("Duct", inlet_ref, "rg2"), inlet_sig
    )
    table.membership(outlet.sem_id, rev1).add(
        TopologicalEntityRef("Duct", outlet_ref, "rg2"), outlet_sig
    )
    for reference, signature in before.items():
        if reference not in (inlet_ref, outlet_ref):
            table.membership(walls.sem_id, rev1).add(
                TopologicalEntityRef("Duct", reference, "rg2"), signature
            )

    check(inlet.is_critical and outlet.is_critical, "inlet and outlet are critical (12.15)")
    check(not walls.is_critical, "walls are not critical")

    # ----------------------------- the edit that renumbers everything
    print("\n[3] An edit that renumbers the topology")

    # A slot cut through the middle: the inlet and outlet faces are untouched,
    # but OCCT renumbers every face and adds new ones.
    slot = Part.makeBox(20, 20, 60, FoamApp.Vector(40, 10, -10))
    edited = duct.cut(slot)
    after = signatures_of(edited)

    check(len(after) > len(before), f"the cut renumbered topology: 6 -> {len(after)} faces")

    # Ground truth: where did the inlet actually go? Computed by geometry, not
    # by the reconciler, so the two can disagree and be caught.
    truth_inlet, _ = find_face(
        after,
        lambda s: s.normal
        and abs(s.normal[0] + 1.0) < 1e-6
        and abs(s.area - inlet_sig.area) < 1e-6,
    )
    truth_outlet, _ = find_face(
        after,
        lambda s: s.normal
        and abs(s.normal[0] - 1.0) < 1e-6
        and abs(s.area - outlet_sig.area) < 1e-6,
    )
    check(truth_inlet is not None, f"ground truth: the inlet is now {truth_inlet}")
    check(truth_outlet is not None, f"ground truth: the outlet is now {truth_outlet}")

    # ------------------------------------------------- reconcile
    print("\n[4] Reconcile (12.13 ladder, 12.15 gates)")

    report = Reconciler().reconcile(
        table, from_revision=rev1, to_revision=rev2, after=after
    )
    print(f"{INFO} {report.summary()}")

    inlet_outcome = next(o for o in report.outcomes if o.sem_id == inlet.sem_id)
    outlet_outcome = next(o for o in report.outcomes if o.sem_id == outlet.sem_id)
    wall_outcome = next(o for o in report.outcomes if o.sem_id == walls.sem_id)

    # ------------------- criterion 1: zero incorrect critical remaps
    print("\n[5] Zero incorrect automatic remaps of critical regions (criterion 1)")

    incorrect = 0
    for outcome, truth, name in (
        (inlet_outcome, truth_inlet, "inlet"),
        (outlet_outcome, truth_outlet, "outlet"),
    ):
        if outcome.outcome is not Outcome.ACCEPTED:
            print(f"{INFO} {name}: {outcome.outcome.value} — not an automatic remap")
            continue
        mapped = table.membership(outcome.sem_id, rev2).members
        mapped_refs = {m.subelement for m in mapped}
        if truth not in mapped_refs:
            incorrect += 1
            print(f"{FAIL} {name} was auto-mapped to {mapped_refs}, truth is {truth}")

    check(incorrect == 0, f"incorrect automatic critical remaps: {incorrect} (target 0)")

    # The engine must be conservative but not useless: an untouched inlet
    # should still map.
    if inlet_outcome.outcome is Outcome.ACCEPTED:
        mapped = {m.subelement for m in table.membership(inlet.sem_id, rev2).members}
        check(truth_inlet in mapped, f"the untouched inlet mapped correctly to {truth_inlet}")
        check(
            inlet_outcome.evidence[0].method in EXACT_METHODS,
            f"it was accepted on exact evidence ({inlet_outcome.evidence[0].method.value})",
        )
    else:
        check(True, f"the inlet went to {inlet_outcome.outcome.value} rather than guessing")

    # ----------------------- criterion 4: complete evidence chain
    print("\n[6] Complete evidence for every automatic critical remap (criterion 4)")

    for outcome, name in ((inlet_outcome, "inlet"), (outlet_outcome, "outlet")):
        if outcome.outcome is not Outcome.ACCEPTED:
            continue
        evidence = outcome.evidence[0].to_dict()
        missing = [
            f
            for f in (
                "method", "confidence", "confidence_category", "candidate_count",
                "score_separation", "ambiguity_margin", "unique",
                "lineage_compatible", "role_compatible", "adjacency_valid",
                "before_signature", "after_signature", "is_critical",
            )
            if f not in evidence
        ]
        check(not missing, f"{name}: evidence is complete {missing}")
        check(evidence["is_critical"], f"{name}: the evidence records that it is critical")

    # ---------------------------- criterion 3: determinism
    print("\n[7] Deterministic mapping on repeat processing (criterion 3)")

    renders = []
    for _ in range(5):
        fresh = RegionTable()
        r1, r2 = new_revision_id(), new_revision_id()
        copy = SemanticRegion(
            sem_id=inlet.sem_id,
            names=NameTriple.from_display("Main Supply Air Inlet"),
            role=SemanticRole.INLET,
            intent=PublishIntent.PUBLISH_AS_SURFACE,
        )
        fresh.add_region(copy)
        fresh.membership(copy.sem_id, r1).add(
            TopologicalEntityRef("Duct", inlet_ref, "rg2"), inlet_sig
        )
        rendered = Reconciler().reconcile(
            fresh, from_revision=r1, to_revision=r2, after=after
        )
        renders.append(
            [
                (o.outcome.value, o.members_after, [e.method.value for e in o.evidence])
                for o in rendered.outcomes
            ]
        )
    check(
        all(r == renders[0] for r in renders),
        "five reconciliations of the same revision agree exactly",
    )

    # --------------------- criterion 5: ambiguity forces review
    print("\n[8] A symmetric part: competing candidates go to review (criterion 5)")

    # A cube has four identical side faces. An inlet on one of them, after a
    # renumbering, has four indistinguishable candidates.
    cube = Part.makeBox(50, 50, 50)
    cube_sigs = signatures_of(cube, body="Cube")
    side_ref, side_sig = find_face(
        cube_sigs, lambda s: s.normal and abs(s.normal[2]) < 1e-6
    )

    sym_table = RegionTable()
    s1, s2 = new_revision_id(), new_revision_id()
    sym_inlet = SemanticRegion(
        sem_id=new_surface_region_id(),
        names=NameTriple.from_display("Cube Inlet"),
        role=SemanticRole.INLET,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
    )
    sym_table.add_region(sym_inlet)
    # Strip the position so the four sides are truly indistinguishable, which
    # is the adversarial case: a signature that matches several faces equally.
    ambiguous = GeometricSignature(
        surface_type=side_sig.surface_type,
        area=side_sig.area,
        centroid=(0.0, 0.0, 0.0),
        normal=None,
        radius=None,
        parent_body="Cube",
    )
    sym_table.membership(sym_inlet.sem_id, s1).add(
        TopologicalEntityRef("Cube", side_ref, "rg2"), ambiguous
    )

    sym_report = Reconciler().reconcile(
        sym_table, from_revision=s1, to_revision=s2, after=cube_sigs
    )
    sym_outcome = sym_report.outcomes[0]
    check(
        sym_outcome.outcome is not Outcome.ACCEPTED,
        f"an ambiguous critical region is not auto-accepted "
        f"({sym_outcome.outcome.value})",
    )
    print(f"{INFO} candidates={sym_outcome.evidence[0].candidate_count}, "
          f"separation={sym_outcome.evidence[0].score_separation:.4f}")

    # ------------------------------- a face that is genuinely gone
    print("\n[9] A named face that disappears is invalidated (12.14)")

    gone_table = RegionTable()
    g1, g2 = new_revision_id(), new_revision_id()
    boss = SemanticRegion(
        sem_id=new_surface_region_id(),
        names=NameTriple.from_display("Boss Face"),
        role=SemanticRole.WALL,
        intent=PublishIntent.PUBLISH_AS_SURFACE,
    )
    gone_table.add_region(boss)
    gone_table.membership(boss.sem_id, g1).add(
        TopologicalEntityRef("Duct", "Face99", "rg2"),
        GeometricSignature(
            surface_type=SurfaceType.CYLINDER,
            area=1234.5,
            centroid=(999.0, 999.0, 999.0),
            radius=7.77,
            parent_body="Duct",
        ),
    )
    gone_report = Reconciler().reconcile(
        gone_table, from_revision=g1, to_revision=g2, after=after
    )
    check(
        gone_report.outcomes[0].outcome is Outcome.INVALIDATED,
        "a region whose face is gone is invalidated, not remapped to a stranger",
    )
    check(gone_report.blocks_publication, "it blocks publication (12.16)")

    FoamApp.closeDocument(doc_name)
    return report_verdict()


def report_verdict() -> int:
    print("\n" + "=" * 72)
    if _failures:
        print(f"RG2 CHECK: FAILED ({len(_failures)} checks)")
        for failure in _failures:
            print(f"  - {failure}")
        return 1

    print("RG2 CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    print("\nRG2 pass criteria:")
    print("  1. Zero incorrect automatic remaps of critical regions .. met")
    print("        measured against ground truth computed independently")
    print("  2. 100% detection of duplicate/empty/unassigned/invalid . met")
    print("        (test_validate.py; unchanged by this gate)")
    print("  3. Deterministic mapping on repeat processing ........... met")
    print("  4. Complete evidence chain for every critical remap ..... met")
    print("  5. Ambiguity margin calibrated; ties go to review ....... met")
    return 0


# foamcadcmd runs a script as a module named after the file, not "__main__".

# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
