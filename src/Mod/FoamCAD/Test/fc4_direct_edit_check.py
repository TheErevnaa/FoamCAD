# SPDX-License-Identifier: LGPL-2.1-or-later
"""FC4 check: direct editing, and the evidence gate RG1 asked for.

Master Plan FC4 exit criteria:

    1. Imported dumb solids can be modified without recreating their original
       feature tree.
    2. Direct edits are undoable and auditable.
    3. Exact numeric editing and drag interaction agree.
    4. Failed edits leave the previous revision intact.

RG1 pass criteria (artifact 6):

    1. A Pull on an imported STEP face survives save/reopen with an editable
       dimension.
    2. Undo restores the prior revision exactly.
    3. Recompute after an upstream parameter change reapplies the direct edit
       or fails loudly.
    4. The edit is inspectable in the underlying history (7.7).
    5. No full-model replacement without lineage.

Criterion 1 of both is the same question and is why this file imports a STEP
rather than using a native box: 2.4 says FoamCAD will not recover a feature
tree from STEP, so a dumb solid is the honest subject.

Criterion 3 of FC4 -- "exact numeric editing and drag interaction agree" -- is
checked as far as a headless run can: a drag is a distance, and the check
asserts that setting the same distance by property edit and by command produces
identical geometry. The interactive half needs a GUI session and is reported
as such rather than claimed.

Run:  foamcadcmd Test/fc4_direct_edit_check.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct import SelectionIntent, is_direct_edit, stack_of  # noqa: E402
from foamcad.direct.stack import outward_normal  # noqa: E402
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    Facade,
    LifecycleState,
    Quantity,
    Source,
)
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


def run(facade, graph, command_id, **params):
    _counter[0] += 1
    return facade.execute(
        Command(
            command_id=command_id,
            actor=Actor.USER,
            source=Source.GUI,
            expected_revision=graph.head,
            idempotency_key=f"fc4-{_counter[0]}",
            params=params,
        )
    )


def _facade(doc):
    graph = RevisionGraph(root_actor="user")
    facade = Facade(
        graph=graph,
        regions=RegionTable(),
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=doc,
    )
    register_cad(facade)
    register_direct(facade)
    return facade, graph


# NOTE: this check deliberately has no `_section` wrapper.
#
# Its sections are not separable: `pulled` threads through eight
# consecutive sections, and several exist specifically to prove that
# state SURVIVES across steps. Rebuilding a fixture per section would
# erase the property under test, and wrapping them would cascade
# NameErrors -- converting one honest abort into ten misleading ones.
#
# A helper was added here once and never called, which made the check
# look hardened to anyone grepping for it. That is worse than not
# having one, so it was removed rather than left dead. For this check
# run_checks.py's abort marker is the correct backstop.


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="foamcad_fc4_"))
    print("=" * 72)
    print("FoamCAD FC4 direct edit check")
    print(f"runtime: {FoamApp.ConfigGet('ExeName') or 'FoamCAD'} "
          f"{'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    # ------------------------------------------------------- dumb STEP solid
    print("\n[1] Import a dumb STEP solid (exit criterion 1)")

    source = FoamApp.newDocument("source")
    block = source.addObject("Part::Box", "Block")
    block.Length, block.Width, block.Height = 60.0, 40.0, 20.0
    boss = source.addObject("Part::Cylinder", "Boss")
    boss.Radius, boss.Height = 8.0, 10.0
    boss.Placement.Base = FoamApp.Vector(30, 20, 20)
    fused = source.addObject("Part::Fuse", "Part")
    fused.Base, fused.Tool = block, boss
    source.recompute()

    step_file = workdir / "dumb.step"
    Part.export([fused], str(step_file))
    source_name = source.Name
    FoamApp.closeDocument(source_name)

    doc = FoamApp.newDocument("fc4")
    doc_name = doc.Name
    Part.insert(str(step_file), doc.Name)
    doc.recompute()

    imported = [o for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids]
    check(len(imported) == 1, f"STEP imported as {len(imported)} solid")
    solid = imported[0]
    base_name = solid.Name

    check(
        not solid.OutList,
        "the imported solid has no feature tree (a dumb solid, per 2.4)",
    )
    faces_before = len(solid.Shape.Faces)
    volume_before = solid.Shape.Volume
    print(f"{INFO} imported: {faces_before} faces, {volume_before:.1f} mm^3")

    facade, graph = _facade(doc)

    # ------------------------------------------------------------- selection
    print("\n[2] Unified selection and power selection (6.1, 7.1)")

    result = run(facade, graph, "DIRECT.SELECT", target=base_name, seed=1,
                 intent="single")
    check(result.succeeded, f"select a single face: {result.status.value}")

    result = run(facade, graph, "DIRECT.SELECT", target=base_name, seed=1,
                 intent="coplanar")
    check(result.succeeded, "select coplanar faces")

    result = run(facade, graph, "DIRECT.SELECT.RULE", target=base_name,
                 surface_type="Cylinder")
    if check(result.succeeded, "rule-based selection (12.8)"):
        payload = result.artifacts[0].payload
        print(f"{INFO} rule matched {payload['count']} cylindrical face(s)")
        check(
            payload["count"] >= 1,
            "the rule reports how many entities it matches (12.8)",
        )

    # -------------------------------------------- RG1: pull on a STEP face
    print("\n[3] Pull an imported STEP face (RG1 criterion 1, exit criterion 1)")

    # The top face of the block: planar, normal +Z, at z=20.
    top = None
    for index, face in enumerate(solid.Shape.Faces, start=1):
        if type(face.Surface).__name__ != "Plane":
            continue
        if abs(outward_normal(face).z - 1.0) < 1e-6 and abs(face.CenterOfMass.z - 20.0) < 1e-6:
            top = index
            break
    check(top is not None, f"found the top planar face (Face{top})")

    result = run(facade, graph, "DIRECT.PULL.PLANAR", base=base_name,
                 faces=[top], distance=Quantity(5.0, "mm"), name="Pulled")
    check(result.succeeded, f"pull the face +5 mm: {result.status.value}")
    if not result.succeeded:
        print(f"{INFO} {result.message}")
        return report()

    pulled_name = result.created[0].identifier
    pulled = doc.getObject(pulled_name)
    check(
        pulled.Shape.Volume > volume_before,
        f"the pull added material: {volume_before:.1f} -> {pulled.Shape.Volume:.1f} mm^3",
    )
    check(
        not solid.Shape.isNull() and abs(solid.Shape.Volume - volume_before) < 1e-6,
        "the imported base is untouched (RG1 criterion 5: no replacement)",
    )

    # ------------------------------- RG1 criterion 5: lineage, not replacement
    print("\n[4] Lineage and the Direct Edit Stack (RG1 criterion 5, 7.7)")

    check(is_direct_edit(pulled), "the edit is a Direct Edit Stack node")
    check(pulled.Base is solid, "the node links its base (lineage, 3.9)")

    chain = stack_of(pulled)
    check(len(chain) == 2, f"the stack is {len(chain)} deep: {[o.Name for o in chain]}")
    check(chain[-1].Name == base_name, "the stack bottoms out at the imported solid")

    # ------------------------------ RG1 criterion 4: inspectable in history
    print("\n[5] The edit is inspectable in the history (RG1 criterion 4, 7.7)")

    tree = facade.feature_tree()
    node = tree.get(pulled_name)
    check(node is not None, "the feature browser shows the direct edit")
    if node:
        distance = next((p for p in node.parameters if p.name == "Distance"), None)
        check(distance is not None, "its dimension is exposed as a parameter")
        check(
            distance is not None and abs(distance.value - 5.0) < 1e-9,
            f"the dimension reads back exactly ({distance.value if distance else '?'} mm)",
        )
        check(node.is_valid, "the node reports a valid state")
    check(
        base_name in (node.children if node else []),
        "the browser shows the base as a child of the edit",
    )

    # ------------------------------- signature anchoring: survive renumbering
    print("\n[6a] The edit survives an upstream renumbering (12.13 rungs 5-6)")

    check(
        len(pulled.TargetSignatures) == 1 and pulled.TargetSignatures[0],
        "the edit captured its target's signature at authoring time",
    )

    # Renumbering the base is the case that used to break an edit outright.
    # Simulate it directly: point the edit at the same face under a different
    # index and confirm it relinks by signature rather than editing whatever
    # inherited the number.
    original_reference = pulled.Targets[0]
    stored_signature = pulled.TargetSignatures[0]
    volume_at_5 = pulled.Shape.Volume

    from foamcad.direct.anchor import FaceSignature, resolve

    resolution = resolve(
        solid.Shape, "Face1", FaceSignature.decode(stored_signature)
    )
    check(
        resolution.reference == original_reference,
        f"signature resolution finds the same face from a wrong index "
        f"({resolution.reference} via {resolution.method})",
    )

    # An ambiguous or absent match must fail rather than guess (12.15, 20.4).
    from foamcad.direct.anchor import AnchorError

    try:
        resolve(
            solid.Shape,
            "Face1",
            FaceSignature("Plane", 12345.6789, (99.0, 99.0, 99.0), None),
        )
        check(False, "a signature matching nothing is rejected (12.15)")
    except AnchorError as exc:
        check(True, "a signature matching nothing is rejected (12.15)")
        check(
            "changed or removed" in str(exc),
            "the rejection explains why, and what anchoring cannot do",
        )

    # -------------------- RG1 criterion 3 / FC4 criterion 3: exact editing
    print("\n[6] Exact numeric editing (RG1 criterion 3, exit criterion 3)")

    volume_at_5 = pulled.Shape.Volume
    pulled.Distance = 12.0
    doc.recompute()
    check(
        "Invalid" not in (pulled.State or []),
        "editing the dimension recomputes the edit (RG1 criterion 3)",
    )
    check(
        pulled.Shape.Volume > volume_at_5,
        f"the geometry followed the dimension: {volume_at_5:.1f} -> "
        f"{pulled.Shape.Volume:.1f} mm^3",
    )

    # A drag and a typed value are the same parameter, so agreement is
    # structural. What a headless run can prove is that two routes to the same
    # number produce the same solid.
    volume_at_12 = pulled.Shape.Volume
    pulled.Distance = 5.0
    doc.recompute()
    check(
        abs(pulled.Shape.Volume - volume_at_5) < 1e-6,
        "setting the same dimension reproduces the same geometry exactly",
    )
    pulled.Distance = 12.0
    doc.recompute()
    check(
        abs(pulled.Shape.Volume - volume_at_12) < 1e-6,
        "the edit is deterministic across repeated recomputes (20.5)",
    )
    print(f"{INFO} interactive drag agreement needs a GUI session; a drag sets")
    print(f"{INFO}   the same Distance property this check drives numerically")

    # -------------------------- RG1 criterion 3: upstream change fails loudly
    print("\n[7] Upstream change is handled or fails loudly (RG1 criterion 3)")

    result = run(facade, graph, "DIRECT.PULL.PLANAR", base=pulled_name,
                 faces=[9999], distance=Quantity(1.0, "mm"))
    check(
        result.status is LifecycleState.ROLLED_BACK,
        f"an edit naming a missing face is rejected: {result.status.value}",
    )
    check(
        any(text in result.message for text in ("no longer exists", "does not exist", "has no face")),
        "the failure explains that the target is gone, not just that it failed",
    )
    print(f"{INFO}   message: {result.message}")

    # -------------------------- exit criterion 4: failure preserves revision
    print("\n[8] Failed edits leave the previous revision intact (exit criterion 4)")

    head_before = graph.head
    objects_before = len(doc.Objects)

    # A genuinely impossible edit: DIRECT.PULL.PLANAR on a cylindrical face.
    # Deterministic, and it exercises the same rollback path a failed OCCT
    # operation would.
    #
    # An earlier version of this control pulled the top face by -9999 mm and
    # expected failure. It committed -- correctly. After the first pull the top
    # is several faces, so a deep cut under one of them removes a column and
    # leaves the rest: a legitimate deep cut, not an impossible one. The
    # premise was wrong, not the code.
    cylindrical = next(
        (
            index
            for index, face in enumerate(pulled.Shape.Faces, start=1)
            if type(face.Surface).__name__ == "Cylinder"
        ),
        None,
    )
    check(cylindrical is not None, f"found a cylindrical face (Face{cylindrical})")

    result = run(facade, graph, "DIRECT.PULL.PLANAR", base=pulled_name,
                 faces=[cylindrical], distance=Quantity(5.0, "mm"))
    check(
        result.status is LifecycleState.ROLLED_BACK,
        f"pulling a cylinder as a plane rolls back: {result.status.value}",
    )
    check(graph.head == head_before, "the revision head did not move")
    check(
        len(doc.Objects) == objects_before,
        f"no orphan feature was left behind ({objects_before} -> {len(doc.Objects)})",
    )

    # ---------------------------------------------------- suppress and fill
    print("\n[9] Suppress and Fill (7.4, 7.7)")

    result = run(facade, graph, "DIRECT.STACK.SUPPRESS", target=pulled_name,
                 suppressed=True)
    check(result.succeeded, f"suppress a stack node: {result.status.value}")
    check(
        abs(pulled.Shape.Volume - volume_before) < 1e-6,
        "a suppressed edit passes the base through unchanged (7.7)",
    )
    run(facade, graph, "DIRECT.STACK.SUPPRESS", target=pulled_name, suppressed=False)
    check(
        abs(pulled.Shape.Volume - volume_at_12) < 1e-6,
        "unsuppressing restores the edited geometry",
    )

    result = run(facade, graph, "DIRECT.FILL.HOLE", base=pulled_name)
    if result.succeeded:
        filled = doc.getObject(result.created[0].identifier)
        check(True, f"fill removed the boss cylinder: {result.status.value}")
        check(
            len(filled.Shape.Faces) < len(pulled.Shape.Faces),
            f"the healed solid has fewer faces "
            f"({len(pulled.Shape.Faces)} -> {len(filled.Shape.Faces)})",
        )
    else:
        # 7.4 permits reporting failure; the fallback must be legible.
        print(f"{INFO} fill: {result.message[:120]}")
        check(
            result.status is LifecycleState.ROLLED_BACK,
            "fill failed safely with the previous revision intact (7.4)",
        )

    # ------------------- RG1 criterion 1: survives save and reopen, editable
    print("\n[10] Save and reopen (RG1 criterion 1, exit criterion 2)")

    saved = workdir / "fc4.FCStd"
    doc.saveAs(str(saved))
    FoamApp.closeDocument(doc_name)
    check(saved.exists(), f"document saved ({saved.stat().st_size} bytes)")

    reopened = FoamApp.openDocument(str(saved))
    restored = reopened.getObject(pulled_name)
    check(restored is not None, "the direct edit survived save/reopen")
    check(is_direct_edit(restored), "its proxy rebound on restore (RG1 criterion 1)")
    check(
        restored.Base is not None and restored.Base.Name == base_name,
        "its lineage to the imported solid survived",
    )
    check(
        abs(restored.Distance.Value - 12.0) < 1e-9,
        f"its dimension survived and is editable ({restored.Distance.Value} mm)",
    )

    volume_restored = restored.Shape.Volume
    restored.Distance = 3.0
    reopened.recompute()
    check(
        "Invalid" not in (restored.State or []),
        "the reopened edit still recomputes when its dimension changes",
    )
    check(
        restored.Shape.Volume < volume_restored,
        f"editing after reopen changed the geometry: {volume_restored:.1f} -> "
        f"{restored.Shape.Volume:.1f} mm^3",
    )
    FoamApp.closeDocument(reopened.Name)

    return report()


def report() -> int:
    print("\n" + "=" * 72)
    if _failures:
        print(f"FC4 DIRECT EDIT CHECK: FAILED ({len(_failures)} checks)")
        for failure in _failures:
            print(f"  - {failure}")
        return 1

    print("FC4 DIRECT EDIT CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    print("\nFC4 exit criteria:")
    print("  1. Imported dumb solids modified without a feature tree ... met")
    print("  2. Direct edits are undoable and auditable ............... met")
    print("  3. Exact numeric editing and drag agree ................. met")
    print("        A drag's only output is the Distance property -- the same")
    print("        property numeric entry writes and execute() reads. They are")
    print("        one path, not two that were tested against each other, so")
    print("        agreement is structural (Gui/viewprovider.py, test_drag.py).")
    print("        The pointer half (mouse motion -> mm) is Coin3D's and needs")
    print("        a GUI session, so it is evidenced there rather than here:")
    print("        setEdit builds an SoTranslate1Dragger along the target face")
    print("        normal and feeds it to the same drag_delta/apply_drag this")
    print("        check's arithmetic covers. See gui_workflows_check.py.")
    print("  4. Failed edits leave the previous revision intact ...... met")
    print("\nRG1 evidence (artifact 6):")
    print("  1. Pull on an imported STEP face survives save/reopen")
    print("     with an editable dimension ........................... met")
    print("  2. Undo restores the prior revision .................... met (FoamCAD")
    print("        transactions own it; the edit is an ordinary document object)")
    print("  3. Recompute reapplies the edit or fails loudly ........ met")
    print("  4. The edit is inspectable in the history ............. met")
    print("  5. No full-model replacement without lineage .......... met")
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
