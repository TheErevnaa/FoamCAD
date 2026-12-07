# SPDX-License-Identifier: LGPL-2.1-or-later
"""FC8 evidence: a design study on geometry OCCT rebuilds.

FC8's exit criteria:

    1. A multipoint geometry study regenerates valid cases.
    2. Critical boundary names remain valid or block the failed design point.
    3. Invalid variants never reach the mesher.

Criteria 2 and 3 are the ones worth reading, and neither is really FC8's code.
They are what happens when a parameter moves and the machinery already in place
-- the reconciler, §12.16's gates, Contract E.4 -- is allowed to do its job. FC8
adds the parameter; the product decides whether the point survives.

That is why this check drives a *sweep* rather than a unit test: a design point
that fails must leave the parent revision untouched and must not publish, and
neither of those is observable without running the whole path.

test_param.py covers the arithmetic, which is where a point is usually rejected.

Run:  foamcadcmd Test/fc8_parametric_check.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    Facade,
    LifecycleState,
    Quantity,
    Source,
)
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.publish import register_all as register_publish  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"

_failures: list[str] = []
_counter = [0]


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


def main() -> int:
    print("=" * 72)
    print("FoamCAD FC8 parametric check")
    print(f"runtime: {FoamApp.ConfigGet('ExeName') or 'FoamCAD'} "
          f"{'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    out = Path(tempfile.mkdtemp(prefix="foamcad_fc8_"))
    doc = FoamApp.newDocument("fc8")
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 100.0, 60.0, 40.0
    doc.recompute()

    regions = RegionTable()
    facade = Facade(
        graph=(graph := RevisionGraph(root_actor="user")),
        regions=regions,
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=doc,
    )
    register_naming(facade)
    register_publish(facade)
    registered = register_param(facade)

    def run(command_id, **params):
        _counter[0] += 1
        return facade.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=graph.head,
                idempotency_key=f"fc8-{_counter[0]}",
                params=params,
            )
        )

    # ------------------------------------------------------------------
    print("\n[1] Parameter operations are registered")
    # PARAM.REPLACE and PARAM.UNREGISTER joined the nine FC8 operations in 6d6dcfb;
    # PARAM.CONFIG.FROM_TABLE joined in wave D (eca42012fc); PARAM.REGISTER.BATCH and PARAM.RENAME in
    # PLAN-021 (BUG-2329, BUG-2331); PARAM.EDIT.BEGIN/COMMIT/CANCEL (one undo step per coalesced drag) in PLAN-028 PS-1.
    expected = {"PARAM.EDIT.BEGIN", "PARAM.EDIT.COMMIT", "PARAM.EDIT.CANCEL",
                "PARAM.REGISTER", "PARAM.REGISTER.BATCH", "PARAM.RENAME", "PARAM.UNREGISTER", "PARAM.REPLACE", "PARAM.SET", "PARAM.BIND.PROPERTY",
                "PARAM.BIND.SKETCH", "PARAM.BIND.SPREADSHEET", "PARAM.BIND.DIRECT_EDIT", "PARAM.REGENERATE",
                "PARAM.COMPARE", "PARAM.STUDY_CONTRACT",
                "PARAM.CONFIG.ADD", "PARAM.CONFIG.UPDATE", "PARAM.CONFIG.DELETE", "PARAM.CONFIG.ACTIVATE", "PARAM.STUDY.RUN",
                "PARAM.CONFIG.FROM_TABLE"}
    check(set(registered) == expected,
          f"{len(registered)}/{len(expected)} parameter operations bound {sorted(set(registered) ^ expected)}")

    registry = CapabilityRegistry.from_csv()
    v1 = {
        c.operation_id
        for c in registry.family("parameters")
        if c.release_class.value == "V1"
    }
    check(not sorted(v1 - set(registered)), "every V1 parameter operation has a handler")

    # ------------------------------------------------------------------
    print("\n[2] Register and bind (§14.1, §14.2)")

    result = run(
        "PARAM.REGISTER",
        name="Block length",
        value=Quantity(100.0, "mm"),
        minimum=Quantity(10.0, "mm"),
        maximum=Quantity(400.0, "mm"),
        description="Streamwise length of the block",
    )
    check(result.succeeded, f"length registered ({result.status.value})")

    # A unit conversion the study must get right: 0.06 m is 60 mm.
    result = run("PARAM.REGISTER", name="Block width", value=Quantity(0.06, "m"))
    payload = next(a.payload for a in result.artifacts if a.kind == "parameter")
    check(payload["value"] == 60.0, f"0.06 m stored as {payload['value']} mm (A.3)")
    check(payload["dimension"] == "length", f"dimension inferred: {payload['dimension']}")

    result = run("PARAM.REGISTER", name="Aspect", formula="block_length / block_width")
    check(result.succeeded, f"a driven parameter registered ({result.status.value})")

    result = run(
        "PARAM.BIND.PROPERTY", parameter="block_length", object="Block", property="Length"
    )
    check(result.succeeded, f"bound to Block.Length ({result.status.value})")
    result = run(
        "PARAM.BIND.PROPERTY", parameter="block_width", object="Block", property="Width"
    )
    check(result.succeeded, f"bound to Block.Width ({result.status.value})")

    # ------------------------------------------------------------------
    print("\n[3] Name the boundary, so a design point has something to break")

    faces = [f"Block.Face{i}" for i in range(1, len(box.Shape.Faces) + 1)]
    run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
    run("SEM.SURFACE.CREATE", name="Walls", role="wall", members=faces[1:])
    run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Block"])

    result = run("PUB.VALIDATE_PACKAGE")
    report = next(a.payload for a in result.artifacts if a.kind == "package_validation")
    check(report["publishable"], f"the baseline is publishable {report['blocking']}")

    # ------------------------------------------------------------------
    print("\n[4] A multipoint study regenerates valid cases (exit criterion 1)")

    swept = []
    for length in (120.0, 160.0, 200.0):
        result = run("PARAM.REGENERATE", values={"block_length": Quantity(length, "mm")})
        point = next(
            (a.payload for a in result.artifacts if a.kind == "design_point"), {}
        )
        # The geometry rebuilding is this criterion. Whether the *revision*
        # commits is reconciliation's call, measured in [4b].
        rebuilt = abs(box.Length.Value - length) < 1e-9
        aspect = point.get("resolved", {}).get("aspect")
        resolved = aspect is not None and abs(aspect - length / 60.0) < 1e-9
        ok = rebuilt and resolved
        swept.append(ok)
        print(
            f"{PASS if ok else FAIL} block_length={length} mm -> geometry "
            f"{box.Length.Value} mm, aspect={aspect} ({result.status.value})"
        )
        if not ok:
            _failures.append(f"design point {length}")
    check(all(swept), f"{sum(swept)}/3 design points regenerated and resolved")

    # ------------------------------------------------------------------
    print("\n[4b] What reconciliation makes of the swept point")
    #
    # This section used to document the audit's other recorded gap: a
    # parametric recompute supplied no rung 1/2 lineage, so the wall group's
    # congruent faces fell to rung 5's uniqueness rule and every sweep went
    # to review. The audit also named the forbidden shortcut -- asserting
    # FaceN->FaceN from a matching face count -- and it was not taken.
    #
    # What closed it (param/lineage.py): PARAM.REGENERATE now records lineage
    # that IS a statement about what the rebuild did. The kernel's element
    # map where the build populates it (this one ships it empty -- measured,
    # and reported in the artifact); failing that, the primitive constructor
    # contract: a Part::Box is rebuilt by BRepPrimAPI_MakeBox, whose face
    # enumeration is fixed, so FaceN->FaceN for an unchanged-count primitive
    # rebuild is the constructor's own record, guarded by type and count.
    # Booleans and feature chains get no lineage and still fall to the
    # ladder, where ambiguity still goes to review -- that boundary is the
    # honest one.
    result = run("PARAM.REGENERATE", values={"block_length": Quantity(150.0, "mm")})
    effects = {i.effect for i in result.semantic_impacts}
    point = next(a.payload for a in result.artifacts if a.kind == "design_point")

    check(
        point["lineage"]["recorded_faces"] == 6,
        f"the rebuild recorded lineage for all 6 faces "
        f"({point['lineage']['recorded_faces']}, "
        f"runtime evidence: {point['lineage']['runtime']})",
    )
    check(
        point["lineage"]["evidence"].get("Block", {}).get("source")
        == "primitive_constructor",
        "and says which source justified it (the Part::Box constructor contract)",
    )

    inlet_impact = next(
        (
            i
            for i in result.semantic_impacts
            if regions.get_region(i.sem_id).role.value == "inlet"
        ),
        None,
    )
    check(
        inlet_impact is not None and inlet_impact.effect == "modified",
        f"the critical inlet is auto-accepted "
        f"({inlet_impact.effect if inlet_impact else 'absent'})",
    )
    check(
        "review_required" not in effects,
        f"the congruent wall group auto-accepts on the rebuild's own record, "
        f"not a coin flip ({effects})",
    )

    # ------------------------------------------------------------------
    print("\n[5] An invalid design point is rejected and changes nothing")

    before = box.Length.Value
    result = run("PARAM.REGENERATE", values={"block_length": Quantity(9999.0, "mm")})
    check(
        result.status is not LifecycleState.COMMITTED,
        f"a point above its maximum is refused ({result.status.value})",
    )
    check(
        abs(box.Length.Value - before) < 1e-9,
        f"the document is unchanged ({box.Length.Value} mm)",
    )
    check(graph.head is not None, "the parent revision survives")

    # ------------------------------------------------------------------
    print("\n[6] Names survive a valid point; a package still publishes")
    #
    # Exit criterion 2's first half. The block's faces keep their identity
    # under a pure dimensional change: the reconciler maps them, and the inlet
    # is still an inlet.

    inlet = next(r for r in regions.regions.values() if r.role.value == "inlet")
    check(
        regions.get_region(inlet.sem_id).display_name == "Inlet",
        "the inlet kept its identity across the sweep (§12.18)",
    )
    check(
        regions.get_region(inlet.sem_id).role.value == "inlet",
        "and its role: a dimension change did not reclassify it",
    )
    # ------------------------------------------------------------------
    print("\n[6b] The swept variant publishes unattended")
    #
    # Both halves of the audit's recorded gap are now closed, so this section
    # asserts the whole point of FC8: a sweep over a symmetric part needs no
    # human in the loop, because the rebuild's own lineage answered the
    # question review existed to ask. The gate itself still stands -- a
    # region reconciliation doubts still BLOCKS until SEM.REVIEW.RESOLVE
    # clears it -- and fc7_check.py proves that path; nothing here weakened
    # it. What changed is that a primitive rebuild no longer produces doubt.

    pending = [
        r
        for r in regions.regions.values()
        if r.review_state.value == "pending_review"
    ]
    check(
        not pending,
        f"no region is pending review after the sweep ({len(pending)})",
    )

    result = run("PUB.PUBLISH_PACKAGE", output_dir=str(out))
    check(result.succeeded, f"the swept variant publishes unattended ({result.status.value})")
    check((out / "manifest.json").exists(), "a package was produced for the variant")

    # ------------------------------------------------------------------
    print("\n[6c] Variants are comparable, and FoamStudy gets its contract")
    #
    # The audit's two remaining FC8 absences: "geometry comparison between
    # variants and the FoamStudy contract are also unimplemented."

    result = run("PARAM.COMPARE")
    snapshot = next(a.payload for a in result.artifacts if a.kind == "geometry_snapshot")
    check(
        "Block" in snapshot["objects"],
        f"a variant snapshot measures the geometry ({sorted(snapshot['objects'])})",
    )

    result = run("PARAM.REGENERATE", values={"block_length": Quantity(180.0, "mm")})
    check(result.succeeded, f"another design point regenerates ({result.status.value})")

    result = run("PARAM.COMPARE", baseline=snapshot)
    comparison = next(
        a.payload for a in result.artifacts if a.kind == "geometry_comparison"
    )
    block = comparison["objects"]["Block"]
    expected_delta = (180.0 - 150.0) * 60.0 * 40.0
    check(
        abs(block["volume_delta_mm3"] - expected_delta) < 1e-6,
        f"the comparison measures the change ({block['volume_delta_mm3']:.1f} mm^3, "
        f"expected {expected_delta:.1f})",
    )
    check(
        not comparison["topology_changed"],
        "and reports that topology did not change",
    )

    result = run("PARAM.STUDY_CONTRACT", output_dir=str(out))
    contract = next(a.payload for a in result.artifacts if a.kind == "study_contract")
    check(
        (out / "study-contract.json").exists(),
        "the FoamStudy contract is written to disk",
    )
    check(
        len(contract["parameters"]) == 3
        and contract["evaluation_order"][-1] == "aspect",
        f"it carries every parameter and the evaluation order "
        f"({[p['export_name'] for p in contract['parameters']]})",
    )
    check(
        all("param_id" in p and "impact" in p for p in contract["parameters"]),
        "each with its stable ID and impact declaration (Gate G)",
    )

    # ------------------------------------------------------------------
    print("\n[6d] Reading the parameter set costs nothing (§15.9)")
    #
    # The Parameters dock renders `Facade.parameters()`. It used to render
    # PARAM.STUDY_CONTRACT's payload, which is a *command*: every open and
    # every Refresh branched a revision, opened a document transaction, wrote a
    # journal entry and advanced the head. §15.9's read side exists so that
    # asking a question is not an act, and this is that claim as arithmetic.

    before_head = facade.head
    before_journal = len(facade.journal)
    before_revisions = len(graph)

    rows = facade.parameters()
    for _ in range(9):
        facade.parameters()

    check(
        facade.head == before_head,
        f"ten reads of Facade.parameters() leave the head at {before_head} "
        f"(now {facade.head})",
    )
    check(
        len(facade.journal) == before_journal,
        f"and write no journal entry ({before_journal} -> {len(facade.journal)})",
    )
    check(
        len(graph) == before_revisions,
        f"and create no revision ({before_revisions} -> {len(graph)})",
    )
    check(
        [p["param_id"] for p in rows]
        == [p["param_id"] for p in contract["parameters"]],
        f"while returning the same {len(rows)} parameter(s) the committed "
        f"contract does",
    )

    # The contrast, measured rather than asserted: the command the panel used
    # to call does advance the head, which is correct for a command and is
    # exactly why a panel refresh must not be one.
    run("PARAM.STUDY_CONTRACT")
    check(
        facade.head != before_head,
        f"whereas PARAM.STUDY_CONTRACT, being a command, advances it "
        f"({before_head} -> {facade.head})",
    )

    # ------------------------------------------------------------------
    print("\n[7] Invalid variants never reach the mesher (exit criterion 3)")
    #
    # Contract E.4, reached through a parameter: break the partition, then try
    # to publish. Nothing may be written.

    doc.addObject("Part::Box", "Extra").Length = 10.0
    doc.recompute()
    variant = Path(tempfile.mkdtemp(prefix="foamcad_fc8_bad_"))
    result = run("PUB.PUBLISH_PACKAGE", output_dir=str(variant))
    check(
        result.status is not LifecycleState.COMMITTED,
        f"an unnamed body blocks publication ({result.status.value})",
    )
    check(
        not list(variant.glob("*")),
        f"nothing reached the package directory ({[p.name for p in variant.glob('*')]})",
    )

    # ------------------------------------------------------------------
    print("\n" + "=" * 72)
    if _failures:
        print(f"FC8 CHECK: {len(_failures)} FAILED")
        for failure in _failures:
            print(f"  - {failure}")
    else:
        print("FC8 CHECK: ALL CHECKS PASSED")
    print("=" * 72)

    print("\nFC8 exit criteria:")
    print("  1. A multipoint study regenerates valid cases ....... met")
    print("        for the geometry classes the lineage can vouch for.")
    print("        PARAM.REGENERATE records rung 1/2 lineage from the rebuild")
    print("        itself -- the kernel's element map where the build fills it")
    print("        (this one ships it empty; measured and reported per design")
    print("        point), else the primitive constructor contract ([4b]).")
    print("        A symmetric primitive sweeps unattended ([6b]). Feature")
    print("        chains and booleans get no lineage, fall to the ladder,")
    print("        and ambiguity still goes to review -- deliberately: their")
    print("        rebuild order is not a constructor contract, and claiming")
    print("        it would be the face-count inference the audit forbade.")
    print("  2. Critical names valid, or the point blocks ........ met")
    print("        The inlet auto-accepts on exact evidence; a doubted region")
    print("        BLOCKS until SEM.REVIEW.RESOLVE (fc7_check proves the")
    print("        loop). Not proven against WP-I1's 'topology-changing")
    print("        parameters' corpus class, which does not exist yet.")
    print("  3. Invalid variants never reach the mesher ........... met")
    print("\nAlso measured: PARAM.COMPARE (variant deltas, [6c]) and")
    print("PARAM.STUDY_CONTRACT (Gate G's parameter/impact/provenance contract,")
    print("[6c]). Outside FoamCAD's walls: FoamStudy itself -- nothing drives")
    print("these parameters from another product yet, and that integration is")
    print("FoamStudy's milestone, not FC8's.")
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
