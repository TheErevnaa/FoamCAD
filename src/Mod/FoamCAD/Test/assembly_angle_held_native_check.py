# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check of BUG-5031: a solve that says 0 holds every joint, an Angle between nearly parallel faces too.

With the two axes nearly parallel the solver sees no way to change the angle, drops the joint and calls that solved.

    python Distribution/run_checks.py --filter assembly_angle_held_native_check --no-units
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
UP = Vector(0, 0, 1)
NOT_HELD = -7


def check(label, ok, detail=""):
    RESULTS.append(bool(ok))
    if ok:
        print(f"[PASS] BUG-5031 {label}", flush=True)
    else:  # at the end, because the evidence keeps the last lines only
        FAILED.append(f"[FAIL] BUG-5031 {label}  ({detail})")


class Bench:
    """The box A (fixed) and the box B (free, or fixed too), both with their top face up before ``start``."""

    def __init__(self, start, both_fixed=False):
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
        self.facade, self.count = None, 0
        self.native, _utils = assembly_operations._native_joint_modules()
        self.doc = doc = FoamApp.newDocument("Angle")
        self.asm = doc.addObject("Assembly::AssemblyObject", "Asm")
        self.asm.Type = "Assembly"  # as both commands that make one do
        self.group = self.asm.newObject("Assembly::JointGroup", "Joints")
        for name in "AB":
            self.asm.newObject("App::Link", name).LinkedObject = doc.addObject("Part::Box", "Src" + name)
        for part in (doc.A, doc.B)[:2 if both_fixed else 1]:
            self.native.GroundedJoint(self.group.newObject("App::FeaturePython", "Ground"), part)
        doc.B.Placement = start
        doc.recompute()

    def joint(self, kind, value=None, sub="Face6", turned=False, sub_b=""):
        joint = self.group.newObject("App::FeaturePython", kind)
        self.native.Joint(joint, self.native.JointTypes.index(kind))
        if value is not None:
            setattr(joint, kind, value)
        refs = [(self.doc.A, [sub] * 2), (self.doc.B, [sub_b or sub] * 2)]
        joint.Proxy.setJointConnectors(joint, refs[::-1] if turned else refs)
        return joint

    def run(self, operation, **params):
        if self.facade is None:
            self.graph = RevisionGraph(root_actor="user")
            self.facade = Facade(graph=self.graph, regions=RegionTable(), journal=OperationJournal(),
                                 capabilities=CapabilityRegistry.from_csv(), document=self.doc)
            register_all(self.facade)
        self.count += 1
        return self.facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API, params=params,
                                           idempotency_key=f"k{self.count}", expected_revision=self.graph.head))

    def angle(self):
        return math.degrees((self.doc.A.Placement.Rotation.inverted() * self.doc.B.Placement.Rotation).multVec(UP).getAngle(UP))


def askew(tilt, axis=Vector(1, 2, 3), at=Vector(14, 3, 13)):
    return Placement(at, Rotation(axis, tilt))


def grid_cases():
    for value in (1e-5, 0.001, 0.01, 0.1, 1.0, 20.0, 60.0, 90.0, 135.0, 179.999, 180.0):
        for tilt in (0, 0.001, 0.1, 1, 4, 30):
            for turned in (False, True):
                b = Bench(askew(tilt))
                b.joint("Angle", value, turned=turned)
                codes = [b.asm.solve()]
                pose = b.doc.B.Placement
                codes.append(b.asm.solve())
                check(f"Angle of {value:g} degrees, B {tilt:g} degrees askew{', picked the other way' if turned else ''}",
                      codes == [0, 0] and abs(b.angle() - value) < 1e-3 and b.doc.B.Placement.isSame(pose, 1e-6)
                      and b.doc.A.Placement.isSame(Placement(), 1e-9),
                      f"solve {codes}, {b.angle():.6g} degrees, A turned by {math.degrees(b.doc.A.Placement.Rotation.Angle):.4g}")


def value_cases():
    for tilt in (0, 0.001, 0.1):
        b = Bench(askew(4))
        joint = b.joint("Angle", 20.0)
        joint.Angle = 0.0
        b.doc.B.Placement = askew(tilt)
        joint.Angle = 60.0  # as the property editor sets it
        b.doc.recompute()
        check(f"a new value of 60 degrees, B {tilt:g} degrees askew", abs(b.angle() - 60) < 1e-3, f"{b.angle():.6g} degrees")


def hinge_cases():
    """B turns on an edge of A, so the angle can only change about that edge."""
    for way in ("x", "y"):
        axis = Vector(1, 0, 0) if way == "x" else Vector(0, 1, 0)
        for tilt in (0, 0.001, 0.1, 30):
            b = Bench(Placement())
            edge = next(f"Edge{i}" for i, e in enumerate(b.doc.SrcA.Shape.Edges, 1)
                        if abs(e.tangentAt(0).dot(axis)) > 0.9 and e.BoundBox.Center.dot(Vector(1, 1, 1) - axis) < 1e-9)
            b.joint("Revolute", sub=edge)
            b.doc.B.Placement = Placement(Vector(), Rotation(axis, tilt))
            b.asm.solve()
            joint = b.joint("Angle", 60.0)
            code = b.asm.solve()
            ends = [b.doc.B.Placement.multVec(p) - p for p in (Vector(), axis * 10)]
            check(f"a hinge along {way} and an Angle of 60 degrees, {tilt:g} degrees open: both hold",
                  code == 0 and abs(b.angle() - 60) < 1e-3 and max(e.Length for e in ends) < 1e-5,
                  f"solve {code}, {b.angle():.6g} degrees, off the hinge by {max(e.Length for e in ends):.4g}, {joint.Label}")


def said_cases():
    """What cannot hold is not called solved, and what held before stays as it is."""
    b = Bench(askew(4), both_fixed=True)
    b.joint("Angle", 60.0)
    b.doc.B.Placement = askew(4)
    code = b.asm.solve()
    check("both parts fixed: the solve says that the angle does not hold, and nothing moves",
          code in (-1, NOT_HELD) and b.doc.B.Placement.isSame(askew(4), 1e-6) and b.doc.A.Placement.isSame(Placement(), 1e-6), f"solve {code}, {b.angle():.6g} degrees")
    b = Bench(askew(0.1))
    joint = b.joint("Angle", 60.0)
    b.native.GroundedJoint(b.group.newObject("App::FeaturePython", "Ground"), b.doc.B)
    b.doc.recompute()
    pose = b.doc.B.Placement
    joint.Angle = 30.0  # the solver turned the fixed A by 37 degrees and called that solved
    code = b.asm.solve()
    check("B fixed at 60 degrees, then 30 asked: the solve says that it does not hold, and nothing moves",
          code in (-1, NOT_HELD) and b.doc.B.Placement.isSame(pose, 1e-6) and b.doc.A.Placement.isSame(Placement(), 1e-6),
          f"solve {code}, {b.angle():.6g} degrees, A turned by {math.degrees(b.doc.A.Placement.Rotation.Angle):.4g}")
    b = Bench(askew(0))
    b.joint("Parallel")
    b.asm.solve()
    b.joint("Angle", 60.0)
    code = b.asm.solve()
    check("Parallel and an Angle of 60 degrees between the same faces: the solve says that one does not hold",
          code in (-1, NOT_HELD), f"solve {code}, {b.angle():.6g} degrees")
    b = Bench(askew(0))
    for value in (5.0, 8.0):
        b.joint("Distance", value)
    code = b.asm.solve()
    check("two different distances between the same faces: the solve says that one does not hold", code in (-1, NOT_HELD), f"solve {code}")
    b = Bench(askew(0))
    for _ in range(2):
        b.joint("Distance", 5.0)
    code = b.asm.solve()
    check("the same distance twice: both hold", code == 0, f"solve {code}")


def command_cases():
    for tilt in (0, 0.001, 0.1):
        for operation, kind in (("CAD.ASSEMBLY.JOINT.CREATE", "joint_type"), ("CAD.ASSEMBLY.MATE.CREATE", "mate_type")):
            b = Bench(askew(tilt))
            made = b.run(operation, **{"assembly": "Asm", kind: "Angle", "reference1": "A.Face6", "reference2": "B.Face6",
                                       "angle": Quantity(60.0, "deg")})
            check(f"{operation} with an Angle of 60 degrees, B {tilt:g} degrees askew", made.succeeded and abs(b.angle() - 60) < 1e-3,
                  f"{made.succeeded} {made.message[:200]} {list(made.warnings)}, {b.angle():.6g} degrees")


def beside_cases():
    """A joint that does not hold stops no command that works on another part of the assembly."""
    b = Bench(askew(0))
    b.doc.UndoMode = 1
    link = b.asm.newObject("App::Link", "C")
    link.LinkedObject = b.doc.addObject("Part::Box", "SrcC")
    link.Placement = Placement(Vector(40, 0, 13), Rotation())
    b.doc.recompute()
    made = b.run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type="Distance", reference1="A.Face6", reference2="C.Face5",
                 distance=Quantity(5.0, "mm"))
    check("beside: the fixture is made", made.succeeded, made.message[:300])
    mine = next(j for j in b.doc.Objects if hasattr(j, "JointType"))
    for value in (5.0, 8.0):
        b.joint("Distance", value)
    b.doc.recompute()
    code = b.asm.solve()
    check("beside: B has two distances that do not agree", code == NOT_HELD, f"solve {code}")
    at = link.Placement.Base
    done = b.run("CAD.ASSEMBLY.DRAG", assembly="Asm", target="C", translation=[Quantity(v, "mm") for v in (7.0, 0.0, 0.0)],
                 commit=True, collision=False)
    check("beside: C is dragged by 7 mm", done.succeeded and abs(link.Placement.Base.x - at.x - 7) < 1e-3,
          f"{done.message[:300]} {link.Placement.Base - at}")
    setattr(mine, "Reference2" if mine.Reference2[0] is link else "Reference1", None)
    done = b.run("CAD.ASSEMBLY.JOINT.REPAIR", assembly="Asm", joint=mine.Name)
    check("beside: the joint of C is repaired", done.succeeded, done.message[:300])
    other = b.doc.addObject("Assembly::AssemblyObject", "Other")
    other.Type = "Assembly"
    group = other.newObject("Assembly::JointGroup", "Joints")
    part = other.newObject("App::Link", "D")
    part.LinkedObject = b.doc.SrcC
    b.native.GroundedJoint(group.newObject("App::FeaturePython", "Ground"), part)
    b.doc.recompute()
    done = b.run("CAD.ASSEMBLY.REPARENT", assembly="Other", target="D", destination="Asm")
    check("beside: a fixed part moves in from another assembly", done.succeeded and part in b.asm.Group, done.message[:300])


def main():
    for job in (grid_cases, value_cases, hinge_cases, said_cases, command_cases, beside_cases):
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
