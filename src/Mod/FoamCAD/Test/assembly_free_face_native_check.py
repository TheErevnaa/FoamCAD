# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check of BUG-5023: a Distance holds when the face is on the part that moves.

The solver takes a turn for cheaper than a move. A part whose face is to come to a point, an edge or a cylinder of the
fixed part was only turned about itself, and the solve ended with -1 ("the native solver diverged").

    python Distribution/run_checks.py --filter assembly_free_face_native_check --no-units
"""

from __future__ import annotations

import math
import sys
import traceback
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
from FoamApp import Placement, Rotation, Vector  # noqa: E402

from foamcad.cad import assembly_operations, register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

RESULTS, FAILED = [], []
STARTS = {"straight above": Placement(Vector(14, 3, 13), Rotation()),
          "below, 4 degrees askew": Placement(Vector(14, 3, -20), Rotation(Vector(1, 2, 3), 4)),
          "far off, 70 degrees askew": Placement(Vector(60, -40, 80), Rotation(Vector(1, 2, 3), 70))}
KINDS = {"a vertex": ("Part::Box", "Vertex8", 0), "an edge": ("Part::Box", "Edge", 0), "a cylinder": ("Part::Cylinder", "Face1", 2)}
ALL = dict(KINDS, **{"a face": ("Part::Box", "Face6", 0)})


def check(label, ok, detail="", bug="BUG-5023"):
    RESULTS.append(bool(ok))
    if ok:
        print(f"[PASS] {bug} {label}", flush=True)
    else:  # at the end, because the evidence keeps the last lines only
        FAILED.append(f"[FAIL] {bug} {label}  ({detail})")


class Bench:
    """A (fixed) with a vertex, a vertical edge or a cylinder, and the box B (free) with its top face."""

    def __init__(self, kind, start, edge=""):
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
        self.native, self.utils = assembly_operations._native_joint_modules()
        self.doc = doc = FoamApp.newDocument("Face")
        self.asm = doc.addObject("Assembly::AssemblyObject", "Asm")
        self.group = self.asm.newObject("Assembly::JointGroup", "Joints")
        type_a, sub, self.radius = ALL[kind]
        for name, source in (("A", doc.addObject(type_a, "SrcA")), ("B", doc.addObject("Part::Box", "SrcB"))):
            self.asm.newObject("App::Link", name).LinkedObject = source
        if sub == "Edge":  # a level one, so that the box has a face that can lie along it
            doc.recompute()
            sub = edge or next(f"Edge{i}" for i, edge in enumerate(doc.SrcA.Shape.Edges, 1) if abs(edge.tangentAt(0).x) > 0.9)
        if kind == "a cylinder":
            doc.A.Placement.Rotation = Rotation(Vector(0, 1, 0), 90)  # level
        self.native.GroundedJoint(self.group.newObject("App::FeaturePython", "Ground"), doc.A)
        doc.B.Placement = start
        doc.recompute()
        self.refs = [(doc.B, ["Face6"] * 2), (doc.A, [sub] * 2)]

    def joint(self, value, turned=False, kind="Distance"):
        joint = self.group.newObject("App::FeaturePython", "Gap")
        self.native.Joint(joint, self.native.JointTypes.index(kind))
        setattr(joint, kind, value)
        joint.Proxy.setJointConnectors(joint, self.refs[::-1] if turned else self.refs)
        return joint

    def relative(self):
        """A's element seen from B's face."""
        face, other = [self.utils.getJcsGlobalPlc(self.utils.findPlacement(ref, True), ref) for ref in self.refs]
        return face.inverse() * other

    def off(self, value):
        """How far from ``value`` the distance is; an edge or a cylinder also has to lie along the face."""
        rel = self.relative()
        askew = 0 if self.refs[1][1][0].startswith("Vertex") else abs(rel.Rotation.multVec(Vector(0, 0, 1)).z)
        return abs(abs(rel.Base.z) - value - self.radius) + askew


def turn(before, after):
    angle = math.degrees((before.Rotation.inverted() * after.Rotation).Angle)
    return min(angle, 360 - angle)


def native_cases():
    for kind in KINDS:
        for start, pose in STARTS.items():
            for value in (5.0, 0.0):
                for turned in (False, True):
                    b = Bench(kind, pose)
                    b.joint(value, turned)
                    codes = [b.asm.solve(), b.asm.solve()]
                    b.doc.recompute()
                    straight = start != "straight above" or turn(pose, b.doc.B.Placement) < 1e-6
                    check(f"{kind} of the fixed part and the face of the free one, {start}, {value:g} mm{', picked the other way' if turned else ''}",
                          codes == [0, 0] and b.off(value) < 1e-5 and straight,
                          f"solve {codes}, off by {b.off(value):.5g}, turned {turn(pose, b.doc.B.Placement):.4g} deg")


def near_zero_cases():
    """BUG-5025: a pass the solver starts again has to have taken a constraint out, or it is the same one for ever.

    That end is reached at 0.001 mm from the vertex and at 1e-7, 0.1 and 1 mm from the edge; before it, the solve never
    came back (this check then ends by the time limit of its runner). Coming back is all that is asked of the Angle joint
    and of the edge at 0.1 mm and z 37: there the solver says 0 with the joint not held, as it did before."""
    for kind in KINDS:
        for at in (Vector(14, 3, 13), Vector(3, 5, 37)):
            for value in (1e-7, 1e-5, 0.001, 0.1, 1.0):
                for tilt in (0, 0.001, 0.1):
                    b = Bench(kind, Placement(at, Rotation(Vector(1, 2, 3), tilt)), edge="Edge1")
                    b.joint(value)
                    code = b.asm.solve()
                    held = b.off(value) < 1e-5 or (kind, at.z, value, tilt) == ("an edge", 37, 0.1, 0)
                    check(f"{kind}, {value:g} mm, B at z {at.z:g}, {tilt:g} degrees askew", code == 0 and held,
                          f"solve {code}, off by {b.off(value):.5g}", "BUG-5025")
    for value in (0.0, 1e-5, 0.001, 0.1, 1.0):
        for tilt in (0, 0.001, 0.1, 4):
            b = Bench("a face", Placement(Vector(14, 3, 13), Rotation(Vector(1, 2, 3), tilt)))
            b.joint(value, kind="Angle")
            code = b.asm.solve()
            check(f"Angle of {value:g} degrees between two faces, {tilt:g} degrees askew: it comes back", code in (0, -1), code, "BUG-5025")


def value_case():
    b = Bench("a vertex", STARTS["straight above"])
    joint = b.joint(5.0)
    b.asm.solve()
    joint.Distance = 80.0
    code = b.asm.solve()
    check("a new value of 80 mm", code == 0 and b.off(80.0) < 1e-5, f"solve {code}, off by {b.off(80.0):.5g}")


def held_cases():
    """The free part also has another relation: both hold, or the solve says that they cannot."""
    b = Bench("a vertex", Placement(Vector(20, 0, 0), Rotation()))
    level = b.group.newObject("App::FeaturePython", "Level")  # the bottoms of the boxes in one plane
    b.native.Joint(level, b.native.JointTypes.index("Distance"))
    level.Proxy.setJointConnectors(level, [(b.doc.A, ["Face5"] * 2), (b.doc.B, ["Face5"] * 2)])
    code = b.asm.solve()
    b.refs[0] = (b.doc.B, ["Face2"] * 2)  # x of B: it can slide there
    b.joint(5.0)
    codes = [code, b.asm.solve()]
    flat = abs(b.doc.B.Placement.Rotation.multVec(Vector(0, 0, 1)).z)
    low = b.doc.B.Placement.Base.z
    check("the part also stands on a plane: both hold", codes == [0, 0] and b.off(5.0) < 1e-5 and abs(flat - 1) < 1e-9
          and min(abs(low), abs(low - 10)) < 1e-5, f"solve {codes}, off by {b.off(5.0):.5g}, upright {flat:.6f}, z {low:.5g}")
    b = Bench("a vertex", STARTS["straight above"])
    b.native.GroundedJoint(b.group.newObject("App::FeaturePython", "Ground"), b.doc.B)
    b.joint(5.0)
    code = b.asm.solve()
    check("both parts fixed: neither moves", b.doc.B.Placement.isSame(STARTS["straight above"], 1e-9) and b.off(5.0) > 1,
          f"solve {code}, off by {b.off(5.0):.5g}")


def command_cases():
    """The commands of the Assembly tab, picked in either order."""
    for operation, kind in (("CAD.ASSEMBLY.MATE.CREATE", "mate_type"), ("CAD.ASSEMBLY.JOINT.CREATE", "joint_type")):
        for refs in (("A.Vertex8", "B.Face6"), ("B.Face6", "A.Vertex8")):
            for flip in (False, True) if kind == "mate_type" else (False,):
                b = Bench("a vertex", STARTS["straight above"])
                graph = RevisionGraph(root_actor="user")
                facade = Facade(graph=graph, regions=RegionTable(), journal=OperationJournal(),
                                capabilities=CapabilityRegistry.from_csv(), document=b.doc)
                register_all(facade)
                params = {"assembly": "Asm", kind: "Distance", "reference1": refs[0], "reference2": refs[1], "distance": Quantity(5.0, "mm")}
                if kind == "mate_type":
                    params["flip"] = flip
                made = facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API, idempotency_key="k",
                                              expected_revision=graph.head, params=params))
                below = b.relative().Base.z < 0  # as it stood, the vertex is behind the face
                check(f"{operation} {' and '.join(refs)}{', Flip' if flip else ''}", made.succeeded and b.off(5.0) < 1e-5
                      and (kind == "joint_type" or below != flip) and turn(STARTS["straight above"], b.doc.B.Placement) < 1e-6,
                      f"{made.succeeded} {made.message[:200]} {list(made.warnings)}, off by {b.off(5.0):.5g}, "
                      f"turned {turn(STARTS['straight above'], b.doc.B.Placement):.4g} deg, below {below}")


def main():
    for job in (native_cases, near_zero_cases, value_case, held_cases, command_cases):
        try:
            job()
        except Exception:  # noqa: BLE001
            check(job.__name__ + " ran to the end", False, traceback.format_exc()[-600:])
    print("\n".join(FAILED))
    print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")


try:
    main()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    print("[FAIL] the check ran to the end")
sys.stdout.flush()
