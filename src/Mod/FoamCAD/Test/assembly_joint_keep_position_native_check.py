"""Headless native check: a joint created with keep_position locks parts where they stand.

Also BUG-089: joint labels survive JointType changes and CAD.ASSEMBLY.RENAME
relabels a joint.

Without it the native Fixed joint snaps a pre-placed part onto the other
part's origin (flipped when the connectors face apart), so an assembly that
places its parts first and then fixes them loses every pose.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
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


def same(a, b, tol=1e-6):
    probe = (FoamApp.Vector(1, 2, 3), FoamApp.Vector(-4, 0.5, 7))
    return all((a.multVec(p) - b.multVec(p)).Length < tol for p in probe)


def main():
    doc = FoamApp.newDocument("JointKeepPosition")
    try:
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
                idempotency_key=f"keep-{counter[0]}", params=params))
            if ok:
                assert result.succeeded, f"{operation}: {result.status.value}: {result.message}"
            return result

        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
        deg = lambda v: Quantity(float(v), "deg")  # noqa: E731
        for name, kind, size in (("Base", "box", dict(length=mm(20), width=mm(20), height=mm(5))),
                                 ("Tilted", "box", dict(length=mm(10), width=mm(4), height=mm(2))),
                                 ("Rotor", "cylinder", dict(radius=mm(3), height=mm(12)))):
            run("CAD.PRIMITIVE.CREATE", kind=kind, name=name, **size)
        asm = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        links = [c.identifier for c in run(
            "CAD.ASSEMBLY.INSERT", fix_first=False, assembly=asm,
            sources=[{"object": "Base", "name": "L_Base"}, {"object": "Tilted", "name": "L_Tilted"},
                     {"object": "Rotor", "name": "L_Rotor"}]).created]
        base, tilted, rotor = (doc.getObject(n) for n in links)
        run("CAD.ASSEMBLY.PLACE", target=tilted.Name, position=[mm(30), mm(5), mm(7)],
            rotation=deg(-90), axis="Y")
        run("CAD.ASSEMBLY.PLACE", target=tilted.Name, rotation=deg(-45), axis="X",
            relative_rotation=True)
        run("CAD.ASSEMBLY.PLACE", target=rotor.Name, position=[mm(-40), mm(12), mm(9)],
            rotation=deg(-90), axis="Y")
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target=base.Name)
        pose_t, pose_r = FoamApp.Placement(tilted.Placement), FoamApp.Placement(rotor.Placement)

        run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, joint_type="Fixed",
            reference1=base.Name, reference2=tilted.Name, name="J_BearingBall", keep_position=True)
        run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, joint_type="Revolute",
            reference1=base.Name, reference2=f"{rotor.Name}.Face2", name="J_rev",
            keep_position=True)
        check("a joint name containing a joint-type word keeps its label (BUG-089)",
              [o.Label for o in doc.Objects if o.Label.startswith("J_Bearing")] == ["J_BearingBall"])
        solve = run("CAD.ASSEMBLY.SOLVE", assembly=asm)
        check("assembly solves after keep_position joints (%s)" % solve.status.value,
              solve.succeeded)
        check("Fixed keep_position leaves the tilted part where it was placed",
              same(tilted.Placement, pose_t))
        check("Revolute keep_position leaves the rotor where it was placed",
              same(rotor.Placement, pose_r))

        run("CAD.ASSEMBLY.JOINT.EDIT", assembly=asm, joint="J_rev", rotation=deg(40))
        run("CAD.ASSEMBLY.SOLVE", assembly=asm)
        axis_world = pose_r.Rotation.multVec(FoamApp.Vector(0, 0, 1))
        centre = pose_r.multVec(FoamApp.Vector(0, 0, 12))
        turned = rotor.Placement
        check("rotation drive turns the rotor (not left in place)", not same(turned, pose_r))
        check("rotation drive keeps the rotor on its own axis",
              (turned.multVec(FoamApp.Vector(0, 0, 12)) - centre).Length < 1e-6
              and (turned.Rotation.multVec(FoamApp.Vector(0, 0, 1)) - axis_world).Length < 1e-6)
        check("rotation drive leaves the fixed part alone", same(tilted.Placement, pose_t))

        # Parts inside the assembly can be filed into folders there (the
        # quadcopter's Motor_Static / Motor_Rotating tree) without moving or
        # breaking the joints.
        run("CAD.GROUP.ASSIGN", group="Rotating", objects=[rotor.Name])
        run("CAD.GROUP.ASSIGN", group="Static", objects=[tilted.Name], parent="Rotating")
        folder = doc.getObjectsByLabel("Rotating")[0]
        check("a folder for assembly parts is created inside the assembly",
              folder.getParentGeoFeatureGroup() is doc.getObject(asm)
              and rotor.getParentGeoFeatureGroup() is doc.getObject(asm))
        before = FoamApp.Placement(rotor.Placement)
        run("CAD.ASSEMBLY.SOLVE", assembly=asm)
        check("filing parts into folders leaves the solved poses alone",
              same(rotor.Placement, before) and same(tilted.Placement, pose_t))
        run("CAD.ASSEMBLY.JOINT.EDIT", assembly=asm, joint="J_rev", rotation=deg(80))
        run("CAD.ASSEMBLY.SOLVE", assembly=asm)
        check("the revolute still drives a part filed in a folder",
              not same(rotor.Placement, before) and same(tilted.Placement, pose_t))

        refused = run("CAD.ASSEMBLY.JOINT.CREATE", ok=False, assembly=asm,
                      joint_type="Distance", reference1=base.Name, reference2=rotor.Name,
                      keep_position=True)
        check("keep_position is refused on a joint type without a connector lock",
              not refused.succeeded and "keep_position" in refused.message)

        # BUG-060: a sub-assembly is a joint reference (a rigid component);
        # a face on the sub-assembly itself is refused with a part-link hint.
        sub = run("CAD.ASSEMBLY.CREATE", name="Sub", parent=asm).created[0].identifier
        made = run("CAD.ASSEMBLY.JOINT.CREATE", ok=False, assembly=asm,
                   joint_type="Fixed", reference1=base.Name, reference2=sub,
                   keep_position=True)
        check("a sub-assembly is accepted as a joint reference (%s)" % made.message,
              made.succeeded)
        refused = run("CAD.ASSEMBLY.JOINT.CREATE", ok=False, assembly=asm,
                      joint_type="Fixed", reference1=base.Name, reference2=sub + ".Face1")
        check("a face on a sub-assembly is refused with a part-link hint",
              not refused.succeeded and "sub-assembly" in refused.message
              and "part link" in refused.message)

        # BUG-089: a JointType change from the property editor or the native task
        # panel keeps a chosen name; only a stock default label follows the type.
        doc.UndoMode = 1
        name = "J_M1_MOT_BearingBall_01"
        joint = doc.getObject(run("CAD.ASSEMBLY.JOINT.CREATE", assembly=asm, joint_type="Fixed",
                                  reference1=base.Name, reference2=rotor.Name, name=name,
                                  keep_position=True).created[0].identifier)
        joint.JointType = "Revolute"  # property editor
        check("BUG-089: a property-editor JointType change keeps the chosen label (%s)" % joint.Label,
              joint.Label == name)
        joint.Proxy.setJointType(joint, "Slider")  # task panel onJointTypeChanged
        check("BUG-089: a task-panel JointType change keeps the chosen label (%s)" % joint.Label,
              joint.Label == name)
        joint.JointType = "Fixed"
        joint.Label = "J_M1_MOT_BearingFixed_01"  # a label damaged before the fix
        revisions, undos = len(graph), doc.UndoCount
        run("CAD.ASSEMBLY.RENAME", assembly=asm, target=joint.Name, label=name)
        check("BUG-089: CAD.ASSEMBLY.RENAME repairs a joint label in one revision and one undo "
              "step (revisions +%d, undo +%d)" % (len(graph) - revisions, doc.UndoCount - undos),
              joint.Label == name and len(graph) == revisions + 1 and doc.UndoCount == undos + 1)
        doc.undo()
        check("BUG-089: one undo restores the previous joint label",
              joint.Label == "J_M1_MOT_BearingFixed_01")
        run("CAD.ASSEMBLY.RENAME", assembly=asm, target=joint.Name, label=name)
        taken = run("CAD.ASSEMBLY.RENAME", ok=False, assembly=asm, target=joint.Name,
                    label=base.Label)
        empty = run("CAD.ASSEMBLY.RENAME", ok=False, assembly=asm, target=joint.Name, label=" ")
        check("BUG-089: a taken or empty joint label is refused and the label kept",
              not taken.succeeded and "taken" in taken.message
              and not empty.succeeded and "empty" in empty.message and joint.Label == name)
        run("CAD.ASSEMBLY.RENAME", assembly=asm, target=joint.Name, label="Fixed042")
        joint.JointType = "Ball"
        check("BUG-089: a stock default label still follows the type (%s)" % joint.Label,
              joint.Label == "Ball042")
    finally:
        FoamApp.closeDocument(doc.Name)
    print("JOINT KEEP POSITION: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
