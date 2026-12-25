# SPDX-License-Identifier: LGPL-2.1-or-later
"""Mates with a vertex, and Distance between a planar face and a cylinder or sphere (PLAN-037 d3).

BUG-4963: a mate or joint with a vertex failed with an internal error; every mate type now holds or says why not.
BUG-4965: Distance from a plane to a cylinder or sphere was refused at every value: the native joint holds the gap to
the surface, the check after the solve compared the centres. Each case is measured on the solved shapes, on its own.
Run: python Distribution/run_checks.py --filter bug4963_vertex_mate_check --no-units
"""
import json
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import FoamApp as App  # noqa: E402
import Part  # noqa: E402

import a7_env as E  # noqa: E402

V, mm = App.Vector, E.mm
FLAT, TILT = App.Rotation(V(1, 0, 0), 90), App.Rotation(V(1, 0, 0), 50)  # the cylinder's axis level, or slanted
MATES = ("Coincident", "Concentric", "Tangent", "Parallel", "Perpendicular", "Distance", "Angle", "Symmetric", "Width",
         "Lock", "Hinge", "Slider", "Ball")


def check(label, ok, detail=""):
    E.check(ok, "%s  (%s)" % (label, detail) if detail != "" else label)


def world(link, sub):
    return Part.getShape(link, sub, needSubElement=True)


class Bench(E.Env):
    def __init__(self, name):
        super().__init__(name)
        self.assembly = self.must("CAD.ASSEMBLY.CREATE", name="Assembly").created[0].identifier

    def must(self, operation, **params):
        result = self.run(operation, quiet=True, **params)
        if not result.succeeded:
            raise RuntimeError("%s: %s" % (operation, result.message))
        return result

    def part(self, kind, name, **props):
        obj = self.doc.addObject(kind, name)
        for key, value in props.items():
            setattr(obj, key, value)
        self.doc.recompute()
        return obj

    def link(self, source, name, ground=False):
        made = self.must("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=self.assembly, source=source.Name, name=name)
        if ground:
            self.must("CAD.ASSEMBLY.GROUND", assembly=self.assembly, target=made.created[0].identifier)
        return self.doc.getObject(made.created[0].identifier)


def bench(kind, at, rot=App.Rotation(), ground="box"):
    """A fixed box 20 x 20 x 10 (LA; or a sphere R3) and a free part of *kind* (LB) at the given pose."""
    b = Bench("B%d" % len(App.listDocuments()))
    make = {"box": lambda n: b.part("Part::Box", n, Length=20, Width=20, Height=10),
            "cyl": lambda n: b.part("Part::Cylinder", n, Radius=4, Height=20),
            "ball": lambda n: b.part("Part::Sphere", n, Radius=3 if n == "PA" else 5)}

    def bore(name):
        block = b.part("Part::Box", name + "Block", Length=30, Width=30, Height=20)
        block.Placement.Base = V(-15, -15, 0)
        return b.part("Part::Cut", name, Base=block, Tool=b.part("Part::Cylinder", name + "Tool", Radius=6, Height=20))
    make["bore"] = bore
    b.a = b.link(make[ground]("PA"), "LA", ground=True)
    b.b = b.link(make[kind]("PB"), "LB")
    b.b.Placement = App.Placement(V(*at), rot)
    b.doc.recompute()
    return b


def curved(link):
    """'FaceN' of the cylinder or sphere of a link."""
    return next("Face%d" % i for i, f in enumerate(link.Shape.Faces, 1) if type(f.Surface).__name__ in ("Cylinder", "Sphere"))


def gap(b, sub):
    """Height of the point *sub*, or of the nearest line or point of the round face, over the box's top face (z 10)."""
    shape = world(b.b, sub)
    if shape.ShapeType == "Vertex":
        return shape.Point.z - 10
    surface, z = shape.Surface, shape.Surface.Center.z - 10
    if type(surface).__name__ == "Cylinder" and abs(surface.Axis.z) > 1e-6:
        return float("nan")  # the axis is not level
    return (abs(z) - surface.Radius) * (1 if z > 0 else -1)


def create(b, mate, ref1, ref2, **params):
    """(succeeded, message, how far LB moved, the internal error if any)."""
    before = b.b.Placement.toMatrix().A
    undo = b.doc.UndoCount
    result = b.run("CAD.ASSEMBLY.MATE.CREATE", assembly=b.assembly, mate_type=mate, reference1=ref1, reference2=ref2, **params)
    moved = max(abs(x - y) for x, y in zip(before, b.b.Placement.toMatrix().A))
    inside = [a.payload.get("internal") for a in result.artifacts if a.kind == "failure_detail"]
    b.steps = b.doc.UndoCount - undo
    return result.succeeded, "" if result.succeeded else str(result.message), moved, inside[0] if inside else ""


def plain(message, inside):
    return bool(message) and not inside and "internal error" not in message


def vertex_mates():
    """Every mate type with a vertex against each kind of reference, both ways round."""
    works = {("Coincident", "Vertex1"), ("Coincident", "Face6"), ("Distance", "Vertex1"), ("Distance", "Face6")} | {
        (m, o) for m in ("Lock", "Hinge", "Slider", "Ball") for o in ("Vertex1", "Face6", "Edge1")}
    for other in ("Vertex1", "Face6", "Edge1"):
        for turned in (False, True):
            for mate in MATES:
                b = bench("box", (3, 5, 37))
                refs = ["LA." + other, "LB.Vertex1"][::-1 if turned else 1]
                extra = {"Symmetric": {"reference3": "LA.Face6"}, "Width": {"reference3": "LB.Face1", "reference4": "LB.Face2"}}
                ok, message, moved, inside = create(b, mate, *refs, **extra.get(mate, {}))
                want = (mate, other) in works
                if ok and (mate in MATES[-4:] or mate == "Coincident" and other == "Vertex1"):  # the connectors meet
                    target = world(b.a, other)
                    target = target.Point if other == "Vertex1" else target.CenterOfMass
                    ok = (target - world(b.b, "Vertex1").Point).Length < 1e-6
                check("%s, %s and %s: %s" % (mate, *refs, "holds" if want else "refused in plain words"),
                      ok if want else not ok and plain(message, inside), message[:150] or inside or "moved %.4g" % moved)
                App.closeDocument(b.doc.Name)
    for mate in ("Coincident", "Distance", "Ball", "Auto"):
        for kind, name in (("cyl", "a cylinder"), ("ball", "a sphere")):
            b = bench(kind, (3, 5, 37))
            ok, message, _moved, inside = create(b, mate, "LA.Vertex1", "LB." + curved(b.b))
            check("%s, a vertex and %s: %s" % (mate, name, "holds" if mate == "Ball" else "refused in plain words"),
                  ok if mate == "Ball" else not ok and plain(message, inside), message[:150] or inside)
            App.closeDocument(b.doc.Name)


def vertex_distance():
    for refs in (("LA.Face6", "LB.Vertex1"), ("LB.Vertex1", "LA.Face6")):
        for z, side in ((37, "above"), (-30, "below")):
            here = z  # Vertex1 of the box is at its height, 10 over the part's origin
            for label, params, want in (("no value", {}, abs(here)), ("the measured value", {"distance": mm(abs(here))}, abs(here)),
                                        ("5 mm", {"distance": mm(5)}, 5), ("0 mm", {"distance": mm(0)}, 0)):
                b = bench("box", (3, 5, z))
                x, y = b.b.Placement.Base.x, b.b.Placement.Base.y
                ok, message, moved, inside = create(b, "Distance", *refs, **params)
                now, base = gap(b, "Vertex1"), b.b.Placement.Base
                stays = abs(base.x - x) + abs(base.y - y) < 1e-6 and moved <= abs(abs(here) - want) + 1e-6
                check("Distance %s to %s, vertex %s, %s: held, moved only along the normal" % (*refs, side, label),
                      ok and abs(now - want * (1 if here > 0 else -1)) < 1e-4 and stays,
                      message[:150] or inside or "gap %.5g, moved %.4g" % (now, moved))
                if ok and label == "5 mm":
                    steps = b.steps
                    b.doc.undo()
                    check("  one Undo puts the part back and takes the mate away",
                          steps == 1 and abs(gap(b, "Vertex1") - here) < 1e-6
                          and not [o for o in b.doc.Objects if hasattr(o, "JointType")], (steps, gap(b, "Vertex1")))
                App.closeDocument(b.doc.Name)
    here = V(3, 5, 37).Length
    for label, params, want in (("no value", {}, here), ("the measured value", {"distance": mm(round(here, 3))}, here),
                                ("12 mm", {"distance": mm(12)}, 12), ("0 mm", {"distance": mm(0)}, 0)):
        b = bench("box", (3, 5, 37))
        ok, message, moved, inside = create(b, "Distance", "LA.Vertex2", "LB.Vertex2", **params)
        now = (world(b.a, "Vertex2").Point - world(b.b, "Vertex2").Point).Length
        check("Distance vertex to vertex, %s: held" % label, ok and abs(now - want) < 1e-3 and (want != here or moved < 2e-3),
              message[:150] or inside or "%.5g apart, moved %.4g" % (now, moved))
        App.closeDocument(b.doc.Name)


def round_distance():
    for kind, radius, rot in (("cyl", 4, FLAT), ("ball", 5, App.Rotation()), ("bore", 6, FLAT)):
        for z, side in ((37, "above"), (-30, "below"), (12, "sunk in")):
            here = abs(z - 10) - radius
            cases = [("no value", {}, here), ("the measured value", {"distance": mm(round(here, 3))}, here)]
            cases += [("5 mm", {"distance": mm(5)}, 5), ("0 mm", {"distance": mm(0)}, 0)]
            for label, params, want in cases:
                for turned in (False, True):
                    b = bench(kind, (3, 5, z), rot)
                    face = curved(b.b)
                    refs = ("LA.Face6", "LB." + face)[::-1 if turned else 1]
                    x, y = b.b.Placement.Base.x, b.b.Placement.Base.y
                    seen = b.must("CAD.ASSEMBLY.MATE.INFER", assembly=b.assembly, reference1=refs[0], reference2=refs[1]).artifacts[-1].payload
                    ok, message, moved, inside = create(b, "Distance", *refs, **params)
                    now, base = gap(b, face), b.b.Placement.Base
                    stays = abs(base.x - x) + abs(base.y - y) < 1e-6 and moved <= abs(want - here) + 1e-6
                    check("Distance plane to %s %s, %s%s: held, moved only along the normal" % (kind, side, label, ", picked the other way round" if turned else ""),
                          ok and abs(now - want * (1 if z > 10 else -1)) < 1e-4 and stays and abs(seen["distance_mm"] - here) < 1e-6,
                          "%s offered %.5g, gap %.5g, moved %.4g" % (message[:150] or inside, seen["distance_mm"], now, moved))
                    App.closeDocument(b.doc.Name)
    for label, rot in (("upright", App.Rotation()), ("slanted", TILT)):  # the slanted one is turned level
        for params in ({}, {"distance": mm(5)}):
            b = bench("cyl", (3, 5, 37), rot)
            face = curved(b.b)
            ok, message, moved, inside = create(b, "Distance", "LA.Face6", "LB." + face, **params)
            check("Distance plane to an %s cylinder %s" % (label, params),
                  ok and gap(b, face) > 0 if label == "slanted" else "square to the face" in message,
                  "%s %s gap %.5g moved %.4g" % (ok, message or inside, gap(b, face), moved))
            App.closeDocument(b.doc.Name)
    for kind, sub, radius in (("box", "Vertex1", 0), ("cyl", "", 4), ("ball", "Face1", 5)):
        for z in (37, -30):
            b = bench(kind, (3, 5, z), FLAT if kind == "cyl" else App.Rotation())
            ok, message, moved, inside = create(b, "Distance", "LA.Face6", "LB." + (sub or curved(b.b)), distance=mm(5), flip=True)
            base = b.b.Placement.Base
            now = gap(b, sub) if kind == "box" else base.z - 10
            check("Distance 5 mm with Flip, %s at z %d: on the other side" % (kind, z),
                  ok and abs(now + (5 + radius) * (1 if z > 10 else -1)) < 1e-4 and abs(base.x - 3) + abs(base.y - 5) < 1e-6,
                  message[:150] or inside or "at %.5g" % now)
            App.closeDocument(b.doc.Name)
    for label, params in (("no value", {}), ("20 mm", {"distance": mm(20)}), ("6 mm", {"distance": mm(6)}), ("0 mm", {"distance": mm(0)})):
        b = bench("ball", (3, 5, 37), ground="ball")
        here = b.b.Placement.Base.Length - 8  # between the surfaces: R3 and R5
        want = params["distance"].value if params else here
        seen = b.must("CAD.ASSEMBLY.MATE.INFER", assembly=b.assembly, reference1="LA.Face1", reference2="LB.Face1").artifacts[-1].payload
        ok, message, moved, inside = create(b, "Distance", "LA.Face1", "LB.Face1", **params)
        now = b.b.Placement.Base.Length - 8
        check("Distance sphere to sphere, %s: held" % label, ok and abs(now - want) < 1e-4 and abs(seen["distance_mm"] - here) < 1e-6,
              "%s offered %.5g, %.5g apart, moved %.4g" % (message[:150] or inside, seen["distance_mm"], now, moved))
        App.closeDocument(b.doc.Name)


def joints():
    """The same connector through the joint and mate reference operations, and after an edit of the part."""
    for kind in ("Fixed", "Ball", "Distance"):
        b = bench("box", (3, 5, 37))
        result = b.run("CAD.ASSEMBLY.JOINT.CREATE", assembly=b.assembly, joint_type=kind, reference1="LA.Vertex2", reference2="LB.Vertex1")
        check("JOINT.CREATE %s with two vertices" % kind, result.succeeded, result.message)
        if result.succeeded:
            joint = b.doc.getObject(result.created[-1].identifier)
            lost = json.loads(joint.FoamCADConnector1)
            lost["subelements"] = ["Vertex999", "Vertex999"]
            joint.Reference1, joint.FoamCADConnector1 = None, json.dumps(lost)
            repair = b.run("CAD.ASSEMBLY.JOINT.REPAIR", assembly=b.assembly, joint=joint.Name)
            check("  JOINT.REPAIR finds the lost vertex again", repair.succeeded and joint.Reference1[1][0].endswith("Vertex2"),
                  (repair.message, joint.Reference1))
        App.closeDocument(b.doc.Name)
    b = bench("box", (3, 5, 37))
    for part, element in (("PA", "Vertex1"), ("PB", "Vertex1")):
        b.must("CAD.ASSEMBLY.MATEREF.SET", part=part, name="corner", element=element)
    result = b.run("CAD.ASSEMBLY.MATEREF.APPLY", assembly=b.assembly, targets=["LB"])
    apart = (world(b.a, "Vertex1").Point - world(b.b, "Vertex1").Point).Length
    check("MATEREF.APPLY on two vertices brings them together", result.succeeded and apart < 1e-6, (result.message, apart))
    box = b.doc.getObject("PA")
    box.Height = 14
    b.doc.recompute()
    b.run("CAD.ASSEMBLY.SOLVE", assembly=b.assembly)
    apart, height = (world(b.a, "Vertex1").Point - world(b.b, "Vertex1").Point).Length, world(b.a, "Vertex1").Point.z
    check("the mate follows the vertex when its part is edited", apart < 1e-6 and height == 14, (apart, height))


for group in (vertex_mates, vertex_distance, round_distance, joints):
    group()
E.finish("bug4963_vertex_mate_check")
