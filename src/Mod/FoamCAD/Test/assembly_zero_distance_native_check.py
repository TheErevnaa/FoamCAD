# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check of BUG-4977: a native Distance joint whose value lays two axes, or an axis and a point, on
each other.

The solver ran into a caught access violation there ("Solve failed: unhandled exception"). An older file can hold such
a joint and the property editor sets the value directly, so no FoamCAD operation is used on the joint here.

    python Distribution/run_checks.py --filter assembly_zero_distance_native_check --no-units
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import assembly_operations  # noqa: E402

RESULTS, FAILED = [], []


def check(label, ok, detail=""):
    RESULTS.append(bool(ok))
    if not ok:
        FAILED.append(label)
    print(("[PASS] " if ok else "[FAIL] ") + label + (f"  ({detail})" if detail else ""), flush=True)


def box(doc, name):
    obj = doc.addObject("Part::Box", name)
    obj.Length = obj.Width = 20
    return obj


def rod(radius):
    def make(doc, name):
        obj = doc.addObject("Part::Cylinder", name)
        obj.Radius = radius
        return obj
    return make


def bored(doc, name):
    """A block with an R8 bore on the Z axis."""
    cut = doc.addObject("Part::Cut", name)
    cut.Base, cut.Tool = doc.addObject("Part::Box", name + "Block"), rod(8)(doc, name + "Tool")
    cut.Base.Length = cut.Base.Width = 40
    cut.Base.Placement.Base = FoamApp.Vector(-20, -20, 0)
    return cut


def ball(radius):
    def make(doc, name):
        obj = doc.addObject("Part::Sphere", name)
        obj.Radius = radius
        return obj
    return make


def ring(doc, name):
    obj = doc.addObject("Part::Torus", name)
    obj.Radius1, obj.Radius2 = 10, 2
    return obj


def element(shape, kind):
    """Name of the first Vertex, or the first edge or face on a curve or surface of that kind."""
    if kind == "Vertex":
        return "Vertex1"
    word, items, on = ("Edge", shape.Edges, "Curve") if kind in ("Line", "Circle") else ("Face", shape.Faces, "Surface")
    return next(f"{word}{i}" for i, item in enumerate(items, 1) if type(getattr(item, on)).__name__ == kind)


def place(link, name):
    """(a point, the direction or None) of an element, measured in the document."""
    item = Part.getShape(link, name, needSubElement=True)
    if item.ShapeType == "Vertex":
        return item.Point, None
    on = item.Curve if item.ShapeType == "Edge" else item.Surface
    kind = type(on).__name__
    if kind in ("Sphere", "Toroid"):
        return on.Center, on.Axis if kind == "Toroid" else None
    if kind == "Line":
        return on.Location, on.Direction
    return on.Center, on.Axis


class Bench:
    """A (grounded) and B in an assembly."""

    def __init__(self, make_a, kind_a, make_b, kind_b):
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
        self.doc = FoamApp.newDocument("Zero")
        self.asm = self.doc.addObject("Assembly::AssemblyObject", "Asm")
        self.group = self.asm.newObject("Assembly::JointGroup", "Joints")
        sources = [make_a(self.doc, "SrcA"), make_b(self.doc, "SrcB")]
        self.doc.recompute()
        self.names = [element(s.Shape, k) for s, k in zip(sources, (kind_a, kind_b))]
        for name, source in zip("AB", sources):
            self.asm.newObject("App::Link", name).LinkedObject = source
        self.native = assembly_operations._native_joint_modules()[0]
        ground = self.group.newObject("App::FeaturePython", "Ground")
        self.native.GroundedJoint(ground, self.doc.A)
        self.doc.B.Placement.Base = FoamApp.Vector(40, 9, 4)
        self.doc.recompute()

    def connect(self, distance, names=None, apart=True):
        """The native Distance joint. ``apart``: it starts from where B stands, as in a file; otherwise it is made
        the native way, which first lays the connectors on each other."""
        joint = self.group.newObject("App::FeaturePython", "Joint")
        self.native.Joint(joint, self.native.JointTypes.index("Cylindrical" if apart else "Distance"))
        joint.Distance = distance
        names = names or self.names
        refs = [(self.doc.getObject(part), [name, name]) for part, name in zip("AB", names)]
        if apart:
            joint.Reference1, joint.Reference2 = refs
            joint.Proxy.updateJCSPlacements(joint)
            joint.JointType = "Distance"
        else:
            joint.Proxy.setJointConnectors(joint, refs)
        return joint

    def gap(self):
        """Between the two axes, the axis and the point, or the two points."""
        (p, u), (q, v) = (place(self.doc.getObject(part), name) for part, name in zip("AB", self.names))
        if u is not None and v is not None and u.cross(v).Length > 1e-6:
            return 1000.0
        line = u or v
        return (q - p).cross(line).Length / line.Length if line else (q - p).Length


def main():
    line, circle, cylinder, sphere, torus = "Line", "Circle", "Cylinder", "Sphere", "Toroid"
    cases = (
        ("line, line", box, line, box, line, 0),
        ("line, circle", box, line, rod(3), circle, 3),
        ("circle, line", rod(3), circle, box, line, 3),
        ("circle, circle", rod(5), circle, rod(3), circle, 8),
        ("cylinder, cylinder", rod(5), cylinder, rod(3), cylinder, 8),
        ("cylinder, sphere", rod(5), cylinder, ball(3), sphere, 8),
        ("cylinder, torus", rod(5), cylinder, ring, torus, 5),
        ("torus, sphere", ring, torus, ball(3), sphere, 3),
        ("sphere, sphere", ball(5), sphere, ball(3), sphere, 8),
        ("vertex, line", box, "Vertex", box, line, 0),
        ("vertex, cylinder", box, "Vertex", rod(3), cylinder, 3),
        ("vertex, sphere", box, "Vertex", ball(3), sphere, 3),
        ("vertex, vertex", box, "Vertex", box, "Vertex", 0),
    )
    for label, make_a, kind_a, make_b, kind_b, radii in cases:
        bench = Bench(make_a, kind_a, make_b, kind_b)
        joint = bench.connect(5)
        for step, value in (("5", 5), ("on each other", -radii), ("solved again", None), ("5 again", 5)):
            if value is not None:
                joint.Distance = value
            code, want = bench.asm.solve(), float(joint.Distance) + radii
            check(f"BUG-4977 {label}, {step}: held", code == 0 and abs(bench.gap() - want) < 1e-5
                  and bench.doc.A.Placement.isIdentity(), f"solve {code}, {bench.gap():.6f} of {want}")

        bench = Bench(make_a, kind_a, make_b, kind_b)
        bench.connect(5, apart=False)
        code = bench.asm.solve()
        check(f"BUG-4977 {label}, made natively at 5", code == 0 and abs(bench.gap() - 5 - radii) < 1e-5,
              f"solve {code}, {bench.gap():.6f} of {5 + radii}")

    # B also stands on a face of A, which leaves it one direction to part in
    for wall in ("Face1", "Face3"):  # x = 0, y = 0
        bench = Bench(box, line, box, line)
        bench.connect(0, (wall, wall))
        joint = bench.connect(0)
        for value in (0, 5, 0):
            joint.Distance = value
            code, at = bench.asm.solve(), bench.doc.B.Placement.Base
            check(f"BUG-4977 line, line with {wall} on {wall}, {value}: both held", code == 0
                  and abs(bench.gap() - value) < 1e-5 and abs(at.x if wall == "Face1" else at.y) < 1e-5,
                  f"solve {code}, {bench.gap():.6f}, B at {tuple(round(c, 5) for c in at)}")

    # a pin exactly as wide as its bore lies on the bore's axis (Tangent used to make such a joint; BUG-4979: it refuses now)
    bench = Bench(bored, cylinder, rod(8), cylinder)
    bench.connect(-16)
    code = bench.asm.solve()
    check("BUG-4977 a pin as wide as its bore holds", code == 0 and bench.gap() < 1e-5, f"solve {code}, {bench.gap():.6f}")

    # an older file
    bench = Bench(rod(5), cylinder, rod(3), cylinder)
    bench.connect(-8)
    path = str(Path(tempfile.mkdtemp(prefix="zerodist")) / "zero.foamcad")
    bench.doc.saveAs(path)
    FoamApp.closeDocument(bench.doc.Name)
    bench.doc = FoamApp.openDocument(path)
    code = bench.doc.Asm.solve()
    check("BUG-4977 a file with such a joint solves", code == 0 and bench.gap() < 1e-5, f"solve {code}, {bench.gap():.6f}")

    print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")
    print("failed:", FAILED)
    return 0 if all(RESULTS) else 1


try:
    _code = main()
except Exception as exc:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    print(f"[FAIL] exception: {exc}")
    _code = 1
print("ZERO_DISTANCE_DONE", _code)
