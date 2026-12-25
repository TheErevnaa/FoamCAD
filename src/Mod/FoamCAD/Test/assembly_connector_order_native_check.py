# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check of BUG-5000: a joint holds the same place in whichever order its two connectors are picked.

The native solver wants a face before a vertex, a straight edge before a vertex, a plane before a cylinder, ... and
turns the joint's connectors round when they were picked the other way. The attachment offset and the detached state
of a connector go with it.

    python Distribution/run_checks.py --filter assembly_connector_order_native_check --no-units
"""

from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
from FoamApp import Placement, Rotation, Vector  # noqa: E402

from foamcad.cad import assembly_operations  # noqa: E402

RESULTS, FAILED = [], []
VALUE = 5.0
OFFSETS = {"face": Placement(Vector(2, 1, 3), Rotation(Vector(0, 1, 0), 5)), "other": Placement(Vector(3, -2, 1), Rotation())}


def check(label, ok, detail=""):
    RESULTS.append(bool(ok))
    if ok:
        print("[PASS] BUG-5000 " + label, flush=True)
    else:  # at the end, because the evidence keeps the last lines only
        FAILED.append(f"[FAIL] BUG-5000 {label}  ({detail})")


def element(shape, kind):
    if kind == "Vertex":
        return "Vertex8"
    word, items, on = ("Edge", shape.Edges, "Curve") if kind in ("Line", "Circle") else ("Face", shape.Faces, "Surface")
    return next(f"{word}{i}" for i, item in enumerate(items, 1) if type(getattr(item, on)).__name__ == kind)


class Bench:
    """A box A (grounded) and B in an assembly. A has the element the solver wants first ("face"), B the other one."""

    def __init__(self, kind_a, type_b, kind_b, turned):
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
        self.native, self.utils = assembly_operations._native_joint_modules()
        self.doc = doc = FoamApp.newDocument("Order")
        self.asm = doc.addObject("Assembly::AssemblyObject", "Asm")
        group = self.asm.newObject("Assembly::JointGroup", "Joints")
        sources = [doc.addObject("Part::Box", "SrcA"), doc.addObject(type_b, "SrcB")]
        doc.recompute()
        self.refs = []
        for name, source, kind in zip("AB", sources, (kind_a, kind_b)):
            link = self.asm.newObject("App::Link", name)
            link.LinkedObject = source
            self.refs.append((link, [element(source.Shape, kind)] * 2))
        self.native.GroundedJoint(group.newObject("App::FeaturePython", "Ground"), doc.A)
        doc.B.Placement = Placement(Vector(14, 3, 3), Rotation(Vector(1, 2, 3), 4))
        doc.recompute()
        self.joint = group.newObject("App::FeaturePython", "Joint")
        self.native.Joint(self.joint, self.native.JointTypes.index("Distance"))
        self.joint.Distance = VALUE
        self.picked = self.refs[::-1] if turned else self.refs

    def connect(self):
        self.joint.Proxy.setJointConnectors(self.joint, self.picked)

    def number(self, name):
        """1 or 2: which connector of the joint is on that part now (as picked while the joint has none)."""
        for number in (1, 2):
            ref = getattr(self.joint, f"Reference{number}")
            if ref and ref[0].Name == name:
                return number
        return 1 + [ref[0].Name for ref in self.picked].index(name)

    def relative(self, offsets):
        """B's connector seen from A's, both worked out here: the element's own place and the offset meant for it."""
        ends = [self.utils.getJcsGlobalPlc(self.utils.findPlacement(ref, True) * offsets.get(side, Placement()), ref)
                for side, ref in zip(("face", "other"), self.refs)]
        return ends[0].inverse() * ends[1]

    def reopen(self):
        path = str(Path(tempfile.mkdtemp(prefix="order")) / "order.foamcad")
        self.doc.saveAs(path)
        FoamApp.closeDocument(self.doc.Name)
        self.doc = FoamApp.openDocument(path)
        self.asm, self.joint = self.doc.Asm, self.doc.Joint
        self.refs = [(self.doc.getObject(name), ref[1]) for name, ref in zip("AB", self.refs)]


def from_plane(rel):
    return abs(rel.Base.z)


def from_axis(rel):
    return math.hypot(rel.Base.x, rel.Base.y)


CASES = (
    ("plane and vertex", "Plane", "Part::Box", "Vertex", from_plane, 0),
    ("plane and cylinder", "Plane", "Part::Cylinder", "Cylinder", from_plane, 2),
    ("plane and line", "Plane", "Part::Box", "Line", from_plane, 0),
    ("line and vertex", "Line", "Part::Box", "Vertex", from_axis, 0),
)


def offset_case(case, turned, side, late):
    label, kind_a, type_b, kind_b, measure, radius = case
    bench = Bench(kind_a, type_b, kind_b, turned)
    what = f"{label}, {'other order' if turned else 'solver order'}, offset on the {side} {'after' if late else 'before'}"
    offsets = {side: OFFSETS[side]}
    name = "A" if side == "face" else "B"

    def give():
        setattr(bench.joint, f"Offset{bench.number(name)}", OFFSETS[side])

    if not late:
        give()
    bench.connect()
    if late:
        give()
    seen = []

    def note(step, code):
        gap = measure(bench.relative(offsets))
        there = Placement(getattr(bench.joint, f"Offset{bench.number(name)}"))
        seen.append((step, code == 0 and abs(gap - VALUE - radius) < 1e-5 and there.isSame(OFFSETS[side], 1e-9), code, round(gap, 4)))

    note("solved", bench.asm.solve())
    bench.joint.recompute()
    note("recomputed, solved", bench.asm.solve())
    bench.joint.Proxy.setJointConnectors(bench.joint, bench.picked)  # as the task panel does at each change
    note("connected again", bench.asm.solve())
    bench.reopen()
    bench.doc.recompute()
    note("opened", 0)
    bench.joint.recompute()
    note("opened, solved", bench.asm.solve())
    check(what, all(row[1] for row in seen), f"{[(step, code, gap) for step, ok, code, gap in seen if not ok]} of {VALUE + radius}")


def detached_case(case, turned):
    """B's connector is detached and stands where the user put it."""
    label, kind_a, type_b, kind_b, measure, radius = case
    bench = Bench(kind_a, type_b, kind_b, turned)
    own = Placement(Vector(1, 2, 13), Rotation())
    joint = bench.joint
    joint.JointType = "Cylindrical"  # a reference set on this type does not solve
    joint.Reference1, joint.Reference2 = bench.picked
    number = bench.number("B")
    setattr(joint, f"Detach{number}", True)
    setattr(joint, f"Placement{number}", own)
    joint.JointType = "Distance"
    codes = [bench.asm.solve()]
    joint.recompute()
    codes.append(bench.asm.solve())
    number = bench.number("B")
    kept = getattr(joint, f"Placement{number}").isSame(own, 1e-9)
    ends = [bench.utils.getJcsGlobalPlc(bench.utils.findPlacement(bench.refs[0], True), bench.refs[0]),
            bench.utils.getJcsGlobalPlc(own, bench.refs[1])]
    gap = measure(ends[0].inverse() * ends[1])
    flags = [getattr(joint, f"Detach{n}") for n in (number, 3 - number)]
    check(f"{label}, {'other order' if turned else 'solver order'}, detached", codes == [0, 0] and kept
          and flags == [True, False] and abs(gap - VALUE) < 1e-5 + (radius and 1e9),
          f"solve {codes}, stays {kept}, flags {flags}, {gap:.4f}")


def formula_case(turned):
    """The offset of B's connector follows a formula."""
    bench = Bench("Plane", "Part::Box", "Vertex", turned)
    number = bench.number("B")
    bench.joint.setExpression(f"Offset{number}.Base.z", "2 mm + 1 mm")
    bench.doc.recompute()
    bench.connect()
    codes = [bench.asm.solve()]
    bench.doc.recompute()
    codes.append(bench.asm.solve())
    number = bench.number("B")
    gap = from_plane(bench.relative({"other": Placement(Vector(0, 0, 3), Rotation())}))
    paths = [path.lstrip(".") for path, _formula in bench.joint.ExpressionEngine]
    zs = [getattr(bench.joint, f"Offset{n}").Base.z for n in (number, 3 - number)]
    check(f"plane and vertex, {'other order' if turned else 'solver order'}, offset by formula", codes == [0, 0]
          and paths == [f"Offset{number}.Base.z"] and zs == [3, 0] and abs(gap - VALUE) < 1e-5,
          f"solve {codes}, {paths}, {zs}, {gap:.4f} of {VALUE}")


def main():
    for turned in (False, True):
        formula_case(turned)
    for case in CASES:
        for turned in (False, True):
            for side in ("face", "other"):
                for late in (False, True):
                    offset_case(case, turned, side, late)
            detached_case(case, turned)
    print("\n".join(FAILED))
    print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")
    return 0 if all(RESULTS) else 1


try:
    _code = main()
except Exception:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    print("[FAIL] the check ran to the end")
    _code = 1
sys.stdout.flush()
