"""Headless native check: assembly configurations and the exploded state.

Proves on a real solved Assembly that CAD.ASSEMBLY.CONFIG.* stores and restores
visibility, that CAD.ASSEMBLY.EXPLODE stores exploded placements without moving
anything, that applying it and then a display-only configuration restores the
exact assembled placements (1e-9 on multVec probes), that joints are untouched
and still solve, that everything survives undo/redo and save/reopen, and that
unknown names are refused. BUG-067: an applied exploded state survives
re-solving recomputes, unrelated edits and their undo; PLACE/SOLVE while
exploded collapse first in the same undo step.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad import assembly_configs, register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def same(a, b, tol=1e-9):
    probe = (FoamApp.Vector(1, 2, 3), FoamApp.Vector(-4, 0.5, 7), FoamApp.Vector(0, 0, 0))
    return all((a.multVec(p) - b.multVec(p)).Length < tol for p in probe)


def poses(objects):
    return {obj.Name: FoamApp.Placement(obj.Placement) for obj in objects}


def all_same(objects, reference, tol=1e-9):
    return all(same(obj.Placement, reference[obj.Name], tol) for obj in objects)


_JOINT_PROPS = ("JointType", "Reference1", "Reference2", "Placement1", "Placement2",
                "Offset1", "Offset2", "Activated", "Angle", "Distance", "Distance2")


def joint_state(assembly):
    group = next((o for o in assembly.Group if o.TypeId == "Assembly::JointGroup"), None)
    state = {}
    for joint in getattr(group, "Group", ()):
        state[joint.Name] = {p: repr(getattr(joint, p)) for p in _JOINT_PROPS if hasattr(joint, p)}
    return state


def session(doc):
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_all(facade)
    counter = [0]

    def run(operation, ok=True, **params):
        counter[0] += 1
        result = facade.execute(Command(
            command_id=operation, actor=Actor.USER, source=Source.API,
            expected_revision=graph.head,
            idempotency_key=f"cfg-{doc.Name}-{counter[0]}", params=params))
        if ok:
            assert result.succeeded, f"{operation}: {result.status.value}: {result.message}"
        return result

    run.graph = graph
    return run


def main():
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    deg = lambda v: Quantity(float(v), "deg")  # noqa: E731
    path = os.path.join(tempfile.mkdtemp(prefix="foamcad-cfg-"), "configs.FCStd")
    doc = FoamApp.newDocument("AssemblyConfigs")
    doc.UndoMode = 1
    reopened = None
    try:
        run = session(doc)
        for name, kind, size in (("Base", "box", dict(length=mm(20), width=mm(20), height=mm(5))),
                                 ("Arm", "box", dict(length=mm(30), width=mm(4), height=mm(2))),
                                 ("Rotor", "cylinder", dict(radius=mm(3), height=mm(12)))):
            run("CAD.PRIMITIVE.CREATE", kind=kind, name=name, **size)
        asm = doc.getObject(run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier)
        links = [doc.getObject(c.identifier) for c in run(
            "CAD.ASSEMBLY.INSERT", fix_first=False, assembly=asm.Name,
            sources=[{"object": "Base", "name": "L_Base"}, {"object": "Arm", "name": "L_Arm"},
                     {"object": "Rotor", "name": "L_Rotor"}]).created]
        base, arm, rotor = links
        run("CAD.ASSEMBLY.PLACE", target=arm.Name, position=[mm(20), mm(8), mm(5)])
        run("CAD.ASSEMBLY.PLACE", target=rotor.Name, position=[mm(45), mm(10), mm(7)],
            rotation=deg(30), axis="Z")
        run("CAD.ASSEMBLY.GROUND", assembly=asm.Name, target=base.Name)
        run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm.Name, joint_type="Fixed",
            reference1=base.Name, reference2=arm.Name, name="J_fix", keep_position=True)
        run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm.Name, joint_type="Revolute",
            reference1=arm.Name, reference2=f"{rotor.Name}.Face2", name="J_rev",
            keep_position=True)
        check("fixture assembly solves", run("CAD.ASSEMBLY.SOLVE", assembly=asm.Name).succeeded)
        assembled = poses(links)
        joints = joint_state(asm)
        check("fixture has three joints to guard (%s)" % sorted(joints),
              sorted(joints) == ["GroundedJoint", "J_fix", "J_rev"])

        # --- display states ------------------------------------------------
        run("CAD.ASSEMBLY.CONFIG.SAVE", assembly=asm.Name, name="All",
            description="everything shown")
        run("CAD.ASSEMBLY.CONFIG.SAVE", assembly=asm.Name, name="Rotor only",
            visible=[rotor.Name],
            metadata={"rotors": [{"object": rotor.Name, "axis": [0, 0, 1],
                                  "origin": [45, 10, 7], "sign": -1}]})
        applied = run("CAD.ASSEMBLY.CONFIG.APPLY", assembly=asm.Name, name="Rotor only")
        check("Rotor only: rotor shown, base and arm hidden",
              rotor.Visibility and not base.Visibility and not arm.Visibility)
        payload = [a.payload for a in applied.artifacts if a.kind == "assembly_operation"][-1]
        check("apply reports the stored metadata (rotor axis/origin/sign)",
              payload["metadata"]["rotors"][0]["sign"] == -1)
        run("CAD.ASSEMBLY.CONFIG.APPLY", assembly=asm.Name, name="All")
        check("All: every occurrence shown again",
              rotor.Visibility and base.Visibility and arm.Visibility)
        check("display-only configurations never move anything", all_same(links, assembled))

        # --- explode ----------------------------------------------------------
        run("CAD.ASSEMBLY.EXPLODE", assembly=asm.Name, name="Exploded",
        factor=Quantity(1.0, "ratio"))
        check("EXPLODE stores the state and leaves the model assembled",
              all_same(links, assembled))
        row = [r for r in assembly_configs.stored(asm)["configurations"] if r["name"] == "Exploded"]
        check("EXPLODE saved a configuration with placements",
              bool(row) and len(row[0]["placements"]) == 3)
        run("CAD.ASSEMBLY.CONFIG.APPLY", assembly=asm.Name, name="Exploded")
        check("applying Exploded moves the occurrences apart",
              not same(rotor.Placement, assembled[rotor.Name], 1e-3)
              and not same(arm.Placement, assembled[arm.Name], 1e-3))
        exploded = poses(links)
        doc.recompute()
        check("a document recompute does not re-solve the exploded pose",
              all_same(links, exploded, 1e-6))
        check("joints untouched by explode/apply", joint_state(asm) == joints)

        doc.undo()
        check("undo of the apply restores the assembled placements",
              all_same(links, assembled))
        doc.redo()
        check("redo re-applies the exploded placements", all_same(links, exploded, 1e-6))

        run("CAD.ASSEMBLY.CONFIG.APPLY", assembly=asm.Name, name="All")
        check("a placement-free configuration restores the exact assembled placements (1e-9)",
              all_same(links, assembled))
        check("the assembled snapshot is cleared after restore",
              assembly_configs.stored(asm)["assembled"] is None)
        check("joints untouched after restore", joint_state(asm) == joints)
        solve = run("CAD.ASSEMBLY.SOLVE", assembly=asm.Name)
        check("assembly solves after restore (%s)" % solve.status.value, solve.succeeded)
        check("solve after restore keeps the assembled pose", all_same(links, assembled, 1e-6))

        refused = run("CAD.ASSEMBLY.CONFIG.APPLY", ok=False, assembly=asm.Name, name="Nope")
        check("unknown configuration refused, naming the stored ones",
              not refused.succeeded and "Nope" in refused.message
              and "'Exploded'" in refused.message)
        refused = run("CAD.ASSEMBLY.CONFIG.DELETE", ok=False, assembly=asm.Name, name="Nope")
        check("unknown configuration refused by DELETE", not refused.succeeded)

        # Offset explode, shown now, then saved and reopened while exploded.
        run("CAD.ASSEMBLY.EXPLODE", assembly=asm.Name, name="Rotor up", apply=True,
            moves=[{"objects": [rotor.Name], "offset": [mm(0), mm(0), mm(40)]}])
        moved = rotor.Placement.Base - assembled[rotor.Name].Base
        check("offset explode with apply=true moves only the rotor by +40 Z",
              abs(moved.z - 40) < 1e-9 and abs(moved.x) < 1e-9
              and all_same([base, arm], assembled))
        # --- BUG-067: the exploded state survives re-solves until collapsed --
        lifted = poses(links)
        asm.touch()
        doc.recompute()  # Assembly execute() re-solves (SolveOnRecompute)
        check("BUG-067: touching the assembly and recomputing (a re-solve) keeps the "
              "exploded pose", all_same(links, lifted, 1e-6))
        run("CAD.FEATURE.SET", object="Base", property="Length", value=mm(22))
        check("BUG-067: an unrelated facade edit (Base length) + its recompute keeps the "
              "exploded pose", all_same(links, lifted, 1e-6)
              and abs(doc.getObject("Base").Length.Value - 22) < 1e-9)
        doc.undo()
        check("BUG-067: one undo reverts that edit and the pose stays exploded",
              abs(doc.getObject("Base").Length.Value - 20) < 1e-9
              and all_same(links, lifted, 1e-6))
        doc.recompute()
        check("BUG-067: recompute after the undo keeps the exploded pose",
              all_same(links, lifted, 1e-6))
        doc.openTransaction("property editor")
        doc.getObject("Arm").Height = 3
        doc.commitTransaction()
        doc.recompute()
        check("BUG-067: a non-facade property write + recompute keeps the exploded pose",
              all_same(links, lifted, 1e-6))
        doc.undo()
        doc.recompute()
        check("BUG-067: still exploded after undoing the property write",
              all_same(links, lifted, 1e-6) and assembly_configs.exploded_target(asm))
        place = run("CAD.ASSEMBLY.PLACE", target=rotor.Name,
                    position=[mm(45), mm(10), mm(7)], rotation=deg(30), axis="Z")
        collapsed = [a.payload for a in place.artifacts if a.kind == "assembly_operation"
                     and a.payload.get("operation") == "collapse"]
        check("BUG-067: a pose edit (PLACE) while exploded collapses first and reports it",
              collapsed and collapsed[0]["reason"] == "CAD.ASSEMBLY.PLACE"
              and assembly_configs.exploded_target(asm) is None
              and all_same(links, assembled, 1e-6))
        doc.undo()
        check("BUG-067: one undo of that PLACE brings back the exploded state",
              all_same(links, lifted, 1e-6) and assembly_configs.exploded_target(asm))
        doc.recompute()
        check("BUG-067: ...and a recompute keeps it", all_same(links, lifted, 1e-6))
        solved = run("CAD.ASSEMBLY.SOLVE", assembly=asm.Name)
        check("BUG-067: SOLVE while exploded collapses to the exact assembled pose, then "
              "solves", solved.succeeded and all_same(links, assembled, 1e-6)
              and assembly_configs.stored(asm)["assembled"] is None
              and any(a.payload.get("operation") == "collapse" for a in solved.artifacts
                      if a.kind == "assembly_operation"))
        doc.undo()
        check("BUG-067: undo of that SOLVE is one step back to exploded",
              all_same(links, lifted, 1e-6) and assembly_configs.exploded_target(asm))

        head = run.graph.head
        listed = run("CAD.ASSEMBLY.CONFIG.LIST", assembly=asm.Name)
        check("LIST is read-only: no revision", run.graph.head == head)
        report = [a.payload for a in listed.artifacts if a.kind == "assembly_configurations"][0]
        check("LIST reports four configurations, active and exploded",
              [r["name"] for r in report["configurations"]]
              == ["All", "Rotor only", "Exploded", "Rotor up"]
              and report["active"] == "Rotor up" and report["exploded"])
        run("CAD.ASSEMBLY.CONFIG.DELETE", assembly=asm.Name, name="Exploded")
        check("DELETE forgets one configuration",
              assembly_configs.configuration_names(asm) == ["All", "Rotor only", "Rotor up"])
        up = poses(links)
        asm_name = asm.Name
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = None

        reopened = FoamApp.openDocument(path)
        asm2 = reopened.getObject(asm_name)
        links2 = [reopened.getObject(o) for o in ("L_Base", "L_Arm", "L_Rotor")]
        data = json.loads(getattr(asm2, assembly_configs.PROPERTY))
        check("configurations persist across save/reopen",
              [r["name"] for r in data["configurations"]] == ["All", "Rotor only", "Rotor up"]
              and data["configurations"][1]["metadata"]["rotors"][0]["axis"] == [0, 0, 1])
        check("reopened exploded pose is still exploded", all_same(links2, up, 1e-6))
        asm2.touch()
        reopened.recompute()
        check("BUG-067: reopened exploded assembly survives a re-solving recompute",
              all_same(links2, up, 1e-6))
        run2 = session(reopened)
        run2("CAD.ASSEMBLY.CONFIG.APPLY", assembly=asm2.Name)
        check("name-less apply after reopen restores exact assembled placements",
              all_same(links2, assembled))
        solve = run2("CAD.ASSEMBLY.SOLVE", assembly=asm2.Name)
        check("reopened assembly solves after restore",
              solve.succeeded and all_same(links2, assembled, 1e-6))
        refused = run2("CAD.ASSEMBLY.CONFIG.APPLY", ok=False, assembly=asm2.Name)
        check("name-less apply refused when already assembled", not refused.succeeded)
    finally:
        for document in (doc, reopened):
            if document is not None:
                FoamApp.closeDocument(document.Name)
    print("ASSEMBLY CONFIG: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
