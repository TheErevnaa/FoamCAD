# SPDX-License-Identifier: LGPL-2.1-or-later
"""FC7 evidence: the named-regions and boundary-readiness system.

FC7's exit criteria:

    1. No required boundary can be published unnamed.
    2. Duplicate and invalid export names are blocked.
    3. Boundary overlaps and missing faces are visible.
    4. Surface and volume names survive the approved reference edits at the
       defined confidence thresholds.

Criterion 4's full corpus treatment is RG2's (`rg2_reconciliation_check.py`);
here it is exercised through the workflow a user actually runs: a native edit,
the reconciler's verdict, the review queue, and the gate that verdict now
raises. The queue is WP-E4, recorded missing by the FC8 audit and closed with
SEM.REVIEW.LIST / SEM.REVIEW.RESOLVE plus the hardened 12.16 gate.

Run:  foamcadcmd Test/fc7_check.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    Facade,
    LifecycleState,
    Source,
)
from foamcad.naming import register_all as register_naming  # noqa: E402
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
    print("FoamCAD FC7 named-regions check")
    print(f"runtime: {FoamApp.ConfigGet('ExeName') or 'FoamCAD'} "
          f"{'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    doc = FoamApp.newDocument("fc7")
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
    bound = register_naming(facade)
    register_publish(facade)

    def run(command_id, **params):
        _counter[0] += 1
        return facade.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=graph.head,
                idempotency_key=f"fc7-{_counter[0]}",
                params=params,
            )
        )

    def artifact(result, kind):
        return next((a.payload for a in result.artifacts if a.kind == kind), None)

    def publishable():
        return artifact(run("PUB.VALIDATE_PACKAGE"), "package_validation")

    # ------------------------------------------------------------------
    print("\n[1] Every V1 semantics operation has a handler")

    registry = CapabilityRegistry.from_csv()
    v1 = {
        c.operation_id
        for c in registry.family("semantics")
        if c.release_class.value == "V1"
    }
    # Derived, not hard-coded: this asserted 16 and broke when the 12.7/12.8/
    # 12.11 commands (SEM.RULE.EVALUATE, SEM.SELECTION.SAVE,
    # SEM.SUGGEST_NAMES) were bound. A literal count tests the count; what
    # matters is that every V1 semantics row has a handler, which the next
    # check states directly.
    check(
        len(bound) >= len(v1),
        f"{len(bound)} semantics operations bound, covering {len(v1)} V1 rows",
    )
    check(not sorted(v1 - set(bound)), "no V1 semantics row lacks a handler")
    check(
        "SEM.REVIEW.LIST" in bound and "SEM.REVIEW.RESOLVE" in bound,
        "the WP-E4 review queue operations exist (the FC8 audit's missing row)",
    )

    # ------------------------------------------------------------------
    print("\n[2] No required boundary publishes unnamed (exit criterion 1)")

    faces = [f"Block.Face{i}" for i in range(1, len(box.Shape.Faces) + 1)]
    run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=[faces[0]])
    run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Block"])

    report = publishable()
    check(not report["publishable"], "five unnamed faces block the package")
    check(
        any(f["id"] == "PARTITION.UNASSIGNED_FACE" for f in report["blocking"]),
        "and the finding names the gate (PARTITION.UNASSIGNED_FACE)",
    )

    out = Path(tempfile.mkdtemp(prefix="foamcad_fc7_"))
    result = run("PUB.PUBLISH_PACKAGE", output_dir=str(out))
    check(
        result.status is not LifecycleState.COMMITTED,
        f"a publish attempt is refused outright ({result.status.value})",
    )
    check(not list(out.glob("*")), "and nothing reached the package directory")

    unassigned = artifact(run("SEM.FIND_UNASSIGNED"), "unassigned_report")
    check(
        unassigned["checked"] and unassigned["count"] == 5,
        f"SEM.FIND_UNASSIGNED shows the missing faces ({unassigned['count']}/5)",
    )

    result = run("SEM.SURFACE.CREATE", name="Walls", role="wall", members=faces[1:])
    walls_id = next(
        a.payload["sem_id"] for a in result.artifacts if a.kind == "semantic_region"
    )
    report = publishable()
    check(report["publishable"], f"fully named, the package validates {report['blocking']}")

    # ------------------------------------------------------------------
    print("\n[3] Duplicate and invalid export names are blocked (exit criterion 2)")

    before = len(regions.regions)
    result = run("SEM.SURFACE.CREATE", name="Walls", members=[faces[1]])
    check(
        result.status is not LifecycleState.COMMITTED,
        f"a second 'Walls' is refused at creation ({result.status.value})",
    )
    check(len(regions.regions) == before, "and the region table is unchanged (16.5)")

    result = run("SEM.RENAME.EXPORT", region=walls_id, name="9 not a name!")
    check(
        result.status is not LifecycleState.COMMITTED,
        f"an invalid export name is refused ({result.status.value})",
    )

    # ------------------------------------------------------------------
    print("\n[4] Overlaps are visible, block, and can be repaired (exit criterion 3)")

    result = run("SEM.SURFACE.CREATE", name="Probe", members=[faces[1]])
    probe_id = next(
        a.payload["sem_id"] for a in result.artifacts if a.kind == "semantic_region"
    )
    check(
        result.status is LifecycleState.REQUIRES_REVIEW,
        f"claiming an already-published face commits into review, not silently "
        f"({result.status.value})",
    )

    overlap = artifact(run("SEM.DETECT_OVERLAP"), "overlap_report")
    check(overlap["count"] == 1, f"SEM.DETECT_OVERLAP shows it ({overlap['count']})")
    report = publishable()
    check(
        any(f["id"] == "PARTITION.OVERLAP" for f in report["blocking"]),
        "and the package is blocked (PARTITION.OVERLAP)",
    )

    result = run("SEM.SURFACE.MERGE", into=walls_id, regions=[probe_id])
    check(
        result.status is not LifecycleState.FAILED
        and result.status is not LifecycleState.ROLLED_BACK,
        f"merging the probe into the walls repairs the partition "
        f"({result.status.value})",
    )
    overlap = artifact(run("SEM.DETECT_OVERLAP"), "overlap_report")
    check(overlap["count"] == 0, "no overlap remains")
    check(publishable()["publishable"], "and the package validates again")

    # ------------------------------------------------------------------
    print("\n[5] Names survive an edit; doubt blocks until a human resolves it")
    #
    # Exit criterion 4, through the front door. A native resize keeps every
    # name on its own face (PLAN-038). A slot through the inlet leaves it on
    # two faces: a critical name must not go on over a split unseen. The
    # doubted variant must not publish until the reviewer answers -- that is
    # the FC7 hardening -- and must publish once they do.

    inlet = next(r for r in regions.regions.values() if r.role.value == "inlet")
    inlet_sem_id = str(inlet.sem_id)

    box.Length = 150.0
    doc.recompute()
    slot = doc.addObject("Part::Box", "Slot")
    slot.Length, slot.Width, slot.Height = 20.0, 10.0, 60.0
    slot.Placement.Base = FoamApp.Vector(-10.0, 25.0, -10.0)
    cut = doc.addObject("Part::Cut", "Slotted")
    cut.Base, cut.Tool = box, slot
    doc.recompute()
    facade.follow_names()  # what the window does after every native change
    # Any semantically active command reconciles the change (Contract A.2).
    result = run("SEM.VOLUME.CLASSIFY", region=next(
        str(r.sem_id) for r in regions.regions.values() if r.sem_id.kind.value == "volreg"
    ), role="fluid_volume")

    check(
        str(inlet.sem_id) == inlet_sem_id and inlet.role.value == "inlet",
        "the inlet kept its stable ID and role across the edit (12.18)",
    )
    pending = [
        r for r in regions.regions.values()
        if r.review_state.value == "pending_review"
    ]
    check(bool(pending), f"{len(pending)} ambiguous region(s) went to review, not a guess")

    report = publishable()
    check(
        any(f["id"] == "SEMANTIC.UNRESOLVED_REVIEW" for f in report["blocking"]),
        "the doubted mapping blocks publication (12.16, hardened in FC7)",
    )

    queue = artifact(run("SEM.REVIEW.LIST"), "review_queue")
    check(
        queue["count"] == len(pending),
        f"SEM.REVIEW.LIST shows the queue ({queue['count']} entries)",
    )

    for region in pending:
        result = run(
            "SEM.REVIEW.RESOLVE",
            region=str(region.sem_id),
            decision="accept",
            note="fc7 check: wall faces verified by inspection",
        )
        check(
            region.review_state.value == "reviewed_ok",
            f"reviewer accepts {region.display_name!r}",
        )

    held = {str(m).rsplit("#", 1)[-1] for (_sem, revision), table in regions.memberships.items()
            if revision == graph.head for m in table.members}
    free = [f for f in (f"Slotted.Face{i}" for i in range(1, len(cut.Shape.Faces) + 1)) if f not in held]
    check(len(free) == 3, f"only the slot's own three faces have no name ({free}; named {sorted(held)})")
    result = run("SEM.SURFACE.CREATE", name="Slot walls", role="wall", members=free)
    check(result.succeeded, f"the slot's own faces are named ({result.message})")

    report = publishable()
    check(report["publishable"], f"resolved, the package validates {report['blocking']}")

    result = run("PUB.PUBLISH_PACKAGE", output_dir=str(out))
    check(result.succeeded, f"and publishes ({result.status.value})")
    check((out / "manifest.json").exists(), "a manifest was written")

    # ------------------------------------------------------------------
    print("\n" + "=" * 72)
    if _failures:
        print(f"FC7 CHECK: {len(_failures)} FAILED")
        for failure in _failures:
            print(f"  - {failure}")
    else:
        print("FC7 CHECK: ALL CHECKS PASSED")
    print("=" * 72)

    print("\nFC7 exit criteria:")
    print("  1. No required boundary publishes unnamed ........... met")
    print("  2. Duplicate and invalid export names blocked ....... met")
    print("  3. Overlaps and missing faces visible ............... met")
    print("  4. Names survive reference edits at thresholds ...... PARTIAL")
    print("        Met for the edits above and RG2's ladder corpus. The full")
    print("        20.5 semantic-safety targets need the certified corpus")
    print("        (artifact 5), which stands at 2 of 15 classes; the")
    print("        thresholds cannot be measured against models that do not")
    print("        exist. What is new since the FC8 audit: a region in review")
    print("        BLOCKS publication, and SEM.REVIEW.RESOLVE (human only,")
    print("        journaled) is the operation that clears it.")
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
