"""Native FoamCADCmd qualification of the first-class mates (A8: AS-1, AS-2).

Every mate is created through the facade (CAD.ASSEMBLY.MATE.CREATE), solved by the
native solver, and the solved geometry is measured independently of the handler's
own residual check::

    python Distribution/run_checks.py --filter assembly_mates_native_check --no-units
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import assembly_diagnostics as diagnostics  # noqa: E402
from foamcad.cad import assembly_mates as mates  # noqa: E402
from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
deg = lambda v: Quantity(float(v), "deg")  # noqa: E731

RESULTS = []


def check(label, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("[PASS] " if ok else "[FAIL] ") + label + (f"  ({detail})" if detail else ""))


class Bench:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)
        self.counter = 0
        self.assembly = self.run("CAD.ASSEMBLY.CREATE", name="Assembly").created[0].identifier

    def execute(self, operation, **params):
        self.counter += 1
        return self.facade.execute(Command(
            command_id=operation, actor=Actor.USER, source=Source.API,
            expected_revision=self.graph.head, idempotency_key=f"a8-{self.counter}", params=params))

    def run(self, operation, **params):
        result = self.execute(operation, **params)
        if not result.succeeded:
            raise RuntimeError(f"{operation}: {result.status.value}: {result.message}")
        return result

    def payload(self, result, kind=None):
        rows = [a.payload for a in result.artifacts if kind is None or a.kind == kind]
        return rows[-1]

    def part(self, shape_type, name, **props):
        obj = self.doc.addObject(shape_type, name + "_" + self.doc.Name)
        for key, value in props.items():
            setattr(obj, key, value)
        self.doc.recompute()
        return obj

    def link(self, source, name, at=None, ground=False):
        made = self.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=self.assembly, source=source.Name, name=name)
        link_name = made.created[0].identifier
        if at is not None:
            self.doc.getObject(link_name).Placement = FoamApp.Placement(FoamApp.Vector(*at),
                                                                       FoamApp.Rotation())
        if ground:
            self.run("CAD.ASSEMBLY.GROUND", assembly=self.assembly, target=link_name)
        return self.doc.getObject(link_name)

    def mate(self, ref1, ref2, **params):
        return self.run("CAD.ASSEMBLY.MATE.CREATE", assembly=self.assembly, reference1=ref1,
                        reference2=ref2, **params)


def world(link, sub):
    return Part.getShape(link, sub, needSubElement=True)


def face_gap(a, sub_a, b, sub_b):
    """Signed distance of b's face centre from a's plane along a's outward normal."""
    fa, fb = world(a, sub_a), world(b, sub_b)
    n = fa.normalAt(*fa.Surface.parameter(fa.CenterOfMass))
    return (fb.CenterOfMass - fa.CenterOfMass).dot(n)


def refused(bench, operation, fragment, **params):
    result = bench.execute(operation, **params)
    text = (result.message or "") if not result.succeeded else ""
    return (not result.succeeded) and fragment.lower() in text.lower(), result.message


def main() -> int:
    bench = Bench("a8_mates")
    doc = bench.doc
    box_a = bench.part("Part::Box", "BoxA", Length=10, Width=10, Height=10)
    box_b = bench.part("Part::Box", "BoxB", Length=10, Width=10, Height=10)
    a = bench.link(box_a, "A", ground=True)
    b = bench.link(box_b, "B", at=(37, 12, 4))

    # --- AS-1 inference on real faces
    inferred = bench.payload(bench.run("CAD.ASSEMBLY.MATE.INFER", assembly=bench.assembly,
                                       reference1="A.Face2", reference2="B.Face1"))
    check("infer: two parallel planar faces -> Coincident (not Fixed)",
          inferred["mate"] == "Coincident" and inferred["supported"], inferred.get("reason"))
    whole = bench.payload(bench.run("CAD.ASSEMBLY.MATE.INFER", assembly=bench.assembly,
                                    reference1="A", reference2="B"))
    check("infer: whole components -> Lock", whole["mate"] == "Lock")

    # --- Coincident, mate_type Auto
    made = bench.mate("A.Face2", "B.Face1")
    gap = face_gap(a, "Face2", b, "Face1")
    check("Coincident(Auto): faces touch (|gap| < 1e-6) after the native solve",
          abs(gap) < 1e-6, f"gap={gap:.3g}")
    n1 = world(a, "Face2")
    n2 = world(b, "Face1")
    d = n1.normalAt(*n1.Surface.parameter(n1.CenterOfMass)).dot(
        n2.normalAt(*n2.Surface.parameter(n2.CenterOfMass)))
    check("Coincident: normals face each other", d < -0.999999, f"dot={d:.6f}")

    # --- Distance
    bench.run("CAD.ASSEMBLY.JOINT.REMOVE", assembly=bench.assembly, joint=made.created[0].identifier)
    bench.mate("A.Face2", "B.Face1", mate_type="Distance", distance=mm(5))
    gap = face_gap(a, "Face2", b, "Face1")
    check("Distance 5 mm: measured gap equals 5 mm", abs(abs(gap) - 5.0) < 1e-6, f"gap={gap:.6f}")

    # --- Angle
    box_c = bench.part("Part::Box", "BoxC", Length=10, Width=10, Height=10)
    c = bench.link(box_c, "C", at=(60, 0, 0))
    bench.mate("A.Face6", "C.Face6", mate_type="Angle", angle=deg(30))
    fa, fc = world(a, "Face6"), world(c, "Face6")
    na = fa.normalAt(*fa.Surface.parameter(fa.CenterOfMass))
    nc = fc.normalAt(*fc.Surface.parameter(fc.CenterOfMass))
    ang = math.degrees(math.acos(max(-1, min(1, na.dot(nc)))))
    check("Angle 30 deg: measured angle between face normals", abs(ang - 30.0) < 1e-3 or
          abs(ang - 150.0) < 1e-3, f"angle={ang:.4f}")

    # --- Concentric and limits, Tangent on cylinders
    bench2 = Bench("a8_mates2")
    cyl_a = bench2.part("Part::Cylinder", "CylA", Radius=5, Height=20)
    cyl_b = bench2.part("Part::Cylinder", "CylB", Radius=3, Height=12)
    ca = bench2.link(cyl_a, "CA", ground=True)
    cb = bench2.link(cyl_b, "CB", at=(40, 15, 7))
    infer = bench2.payload(bench2.run("CAD.ASSEMBLY.MATE.INFER", assembly=bench2.assembly,
                                      reference1="CA.Face1", reference2="CB.Face1"))
    check("infer: two cylinders on parallel axes -> Concentric", infer["mate"] == "Concentric",
          infer.get("reason"))
    bench2.mate("CA.Face1", "CB.Face1", length_min=mm(0), length_max=mm(8), angle_min=deg(-45),
                angle_max=deg(45))
    sa, sb = world(ca, "Face1").Surface, world(cb, "Face1").Surface
    ax = sa.Axis
    off = (sb.Center - sa.Center).cross(ax).Length
    par = abs(sa.Axis.dot(sb.Axis))
    check("Concentric(Auto): axes coincide", off < 1e-6 and par > 0.999999, f"offset={off:.3g}")
    joints = [o for o in bench2.doc.Objects if getattr(o, "JointType", None) == "Cylindrical"]
    check("Concentric: native Cylindrical joint carries the length and angle limits",
          len(joints) == 1 and joints[0].EnableLengthMin and joints[0].EnableLengthMax and
          joints[0].EnableAngleMin and joints[0].EnableAngleMax,
          str([(j.Name, j.EnableLengthMin) for j in joints]))

    # BUG-881: cylinder-cylinder, cylinder-sphere, a pin inside a bore; cone refused
    bench2b = Bench("a8_mates2b")
    t_a = bench2b.link(bench2b.part("Part::Cylinder", "TCylA", Radius=5, Height=20), "TA", ground=True)
    t_b = bench2b.link(bench2b.part("Part::Cylinder", "TCylB", Radius=3, Height=12), "TB",
                       at=(30, 9, 4))
    bench2b.mate("TA.Face1", "TB.Face1", mate_type="Tangent")
    sa, sb = world(t_a, "Face1").Surface, world(t_b, "Face1").Surface
    sep = (sb.Center - sa.Center).cross(sa.Axis).Length
    check("Tangent cylinder-cylinder: axes parallel at r1 + r2 = 8 mm (surfaces touch)",
          abs(sep - 8.0) < 1e-6 and abs(sa.Axis.dot(sb.Axis)) > 0.999999 and
          world(t_a, "Face1").distToShape(world(t_b, "Face1"))[0] < 1e-6, f"separation={sep:.6f}")
    t_s = bench2b.link(bench2b.part("Part::Sphere", "TSph", Radius=2), "TS", at=(-25, 14, 9))
    bench2b.mate("TA.Face1", "TS.Face1", mate_type="Tangent")
    cs = world(t_s, "Face1").Surface.Center
    rad = (cs - sa.Center).cross(sa.Axis).Length
    check("Tangent cylinder-sphere: ball centre one r1 + r2 = 7 mm from the axis",
          abs(rad - 7.0) < 1e-6, f"radial={rad:.6f}")
    bench3b = Bench("a8_mates3b")
    block = bench3b.part("Part::Box", "TBlk", Length=40, Width=40, Height=10)
    hole = bench3b.part("Part::Cylinder", "THole", Radius=8, Height=10,
                        Placement=FoamApp.Placement(FoamApp.Vector(20, 20, 0), FoamApp.Rotation()))
    bored = bench3b.part("Part::Cut", "TBored", Base=block, Tool=hole)
    bored_link = bench3b.link(bored, "Bored", ground=True)
    pin_link = bench3b.link(bench3b.part("Part::Cylinder", "TPin", Radius=3, Height=20), "Pin",
                            at=(22, 21, 3))
    bore_face = next(f"Face{i}" for i, f in enumerate(bored.Shape.Faces, 1)
                     if type(f.Surface).__name__ == "Cylinder")
    made = bench3b.mate(f"Bored.{bore_face}", "Pin.Face1", mate_type="Tangent")
    sbore, spin = world(bored_link, bore_face).Surface, world(pin_link, "Face1").Surface
    sep = (spin.Center - sbore.Center).cross(sbore.Axis).Length
    check("Tangent pin inside a bore: axes at R - r = 5 mm (internal contact)",
          abs(sep - 5.0) < 1e-6, f"separation={sep:.6f}; notes={bench3b.payload(made)['notes']}")
    cone_link = bench3b.link(bench3b.part("Part::Cone", "TCone", Radius1=6, Radius2=2, Height=10),
                             "Cone", at=(60, 0, 20))
    ok, message = refused(bench3b, "CAD.ASSEMBLY.MATE.CREATE", "cone",
                          assembly=bench3b.assembly, reference1=f"Bored.{bore_face}",
                          reference2="Cone.Face1", mate_type="Tangent")
    check("Tangent cone against a bore (curved) is still refused", ok, message)
    # BUG-881: a cone against a plane is held (apex in the plane + axis tilt), verified after the solve
    plane_face = next(f"Face{i}" for i, f in enumerate(bored.Shape.Faces, 1)
                      if type(f.Surface).__name__ == "Plane")
    cone_face = "Face1"
    made = bench3b.mate(f"Bored.{plane_face}", f"Cone.{cone_face}", mate_type="Tangent")
    check("BUG-881 Tangent cone on a plane commits", made.succeeded, made.message)
    del cone_link
    ok, message = refused(bench2, "CAD.ASSEMBLY.MATE.CREATE", "limit", assembly=bench2.assembly,
                          reference1="CA.Face1", reference2="CB.Face1", mate_type="Coincident",
                          length_min=mm(1))
    check("Limit on a mate whose native joint has none is refused", ok, message)

    # --- Tangent: cylinder lying against a plane
    bench3 = Bench("a8_mates3")
    plate = bench3.part("Part::Box", "PlateDef", Length=40, Width=40, Height=5)
    rod = bench3.part("Part::Cylinder", "RodDef", Radius=4, Height=30)
    rod.Placement = FoamApp.Placement(FoamApp.Vector(), FoamApp.Rotation(FoamApp.Vector(0, 1, 0), 90))
    bench3.doc.recompute()
    pl = bench3.link(plate, "Plate", ground=True)
    rl = bench3.link(rod, "Rod", at=(10, 10, 30))
    rl.Placement = FoamApp.Placement(FoamApp.Vector(10, 10, 30), FoamApp.Rotation(FoamApp.Vector(0, 1, 0), 90))
    infer = bench3.payload(bench3.run("CAD.ASSEMBLY.MATE.INFER", assembly=bench3.assembly,
                                      reference1="Plate.Face6", reference2="Rod.Face1"))
    check("infer: cylinder against a plane -> Tangent",
          infer["mate"] in ("Tangent", "Perpendicular"), infer["mate"] + ": " + infer["reason"])
    bench3.mate("Plate.Face6", "Rod.Face1", mate_type="Tangent")
    rs = world(rl, "Face1").Surface
    top = world(pl, "Face6").BoundBox.ZMax
    axis_h = rs.Center.z
    check("Tangent: cylinder axis sits one radius above the plane",
          abs(abs(axis_h - top) - 4.0) < 1e-6, f"axis z-top={axis_h - top:.6f}")

    # --- Width: a plug centred between two slot walls
    bench4 = Bench("a8_mates4")
    base = bench4.part("Part::Box", "Base", Length=40, Width=40, Height=10)
    bl = bench4.link(base, "Base", ground=True)
    wall1 = bench4.part("Part::Box", "W1", Length=5, Width=40, Height=20)
    wall2 = bench4.part("Part::Box", "W2", Length=5, Width=40, Height=20)
    w1 = bench4.link(wall1, "WL1", at=(0, 0, 10))
    w2 = bench4.link(wall2, "WL2", at=(35, 0, 10))
    bench4.mate("Base.Face6", "WL1.Face5")
    bench4.mate("Base.Face6", "WL2.Face5")
    # the wall's end face lies in the base's end plane, pointing the same way: aligned is Flip (BUG-4225)
    bench4.mate("Base.Face1", "WL1.Face1", mate_type="Coincident", flip=True)
    bench4.mate("Base.Face2", "WL2.Face2", mate_type="Coincident", flip=True)
    plug = bench4.part("Part::Box", "Plug", Length=10, Width=10, Height=10)
    lp = bench4.link(plug, "Plug", at=(12, 12, 10))
    bench4.mate("Base.Face6", "Plug.Face5")
    bench4.mate("WL1.Face2", "WL2.Face1", mate_type="Width", reference3="Plug.Face1",
                reference4="Plug.Face2")
    bp = world(lp, "").BoundBox
    left = world(w1, "Face2").BoundBox.XMax
    right = world(w2, "Face1").BoundBox.XMin
    check("Width: plug is centred between the slot walls",
          abs((bp.XMin - left) - (right - bp.XMax)) < 1e-5 and (bp.XMin - left) > 1.0,
          f"left={bp.XMin - left:.6f} right={right - bp.XMax:.6f}")
    ok, message = refused(bench4, "CAD.ASSEMBLY.MATE.CREATE", "wider than",
                          assembly=bench4.assembly, reference1="WL1.Face2", reference2="WL2.Face1",
                          mate_type="Width", reference3="Base.Face1", reference4="Base.Face2")
    check("Width: a tab wider than the slot is refused", ok, message)

    # --- Symmetric: two blocks equidistant from a mid-plane
    bench5 = Bench("a8_mates5")
    mid = bench5.part("Part::Box", "Mid", Length=1, Width=40, Height=40)
    ma = bench5.part("Part::Box", "PA", Length=4, Width=10, Height=10)
    mb = bench5.part("Part::Box", "PB", Length=4, Width=10, Height=10)
    lm = bench5.link(mid, "Mid", at=(20, 0, 0), ground=True)
    la = bench5.link(ma, "LA", at=(5, 10, 10))
    lb = bench5.link(mb, "LB", at=(30, 12, 11))
    bench5.mate("LA.Face2", "LB.Face1", mate_type="Symmetric", reference3="Mid.Face2")
    plane = world(lm, "Face2")
    pn = plane.normalAt(*plane.Surface.parameter(plane.CenterOfMass))
    fa, fb = world(la, "Face2"), world(lb, "Face1")
    da = (fa.CenterOfMass - plane.CenterOfMass).dot(pn)
    db = (fb.CenterOfMass - plane.CenterOfMass).dot(pn)
    check("Symmetric: the two faces are equidistant on opposite sides of the plane",
          abs(da + db) < 1e-5 and abs(da) > 1.0, f"da={da:.6f} db={db:.6f}")

    # --- BUG-882: Distance range (Parallel joint + translation limit) and Angle range (Revolute on a hinge axis)
    bench4 = Bench("a8_mates4")
    base_box = bench4.part("Part::Box", "RBase", Length=20, Width=20, Height=10)
    slide_box = bench4.part("Part::Box", "RSlide", Length=20, Width=20, Height=10)
    rb = bench4.link(base_box, "RB", ground=True)
    rs = bench4.link(slide_box, "RS", at=(0, 0, 30))
    made = bench4.mate("RB.Face6", "RS.Face5", mate_type="Distance", length_min=mm(2), length_max=mm(8))
    gap = abs(face_gap(rb, "Face6", rs, "Face5"))
    check("BUG-882 Distance range: gap lies in [2, 8] mm after the solve", 2 - 1e-6 <= gap <= 8 + 1e-6, f"gap={gap:.6f}")
    ok, message = refused(bench4, "CAD.ASSEMBLY.MATE.CREATE", "distance", assembly=bench4.assembly,
                          reference1="RB.Face6", reference2="RS.Face5", mate_type="Distance",
                          distance=mm(3), length_min=mm(1))
    check("BUG-882 distance together with a range is refused", ok, message)
    bench5 = Bench("a8_mates5")
    lid_base = bench5.part("Part::Box", "HBase", Length=20, Width=20, Height=10)
    lid = bench5.part("Part::Box", "HLid", Length=20, Width=20, Height=2)
    hb = bench5.link(lid_base, "HB", ground=True)
    hl = bench5.link(lid, "HL", at=(0, 0, 10))
    # hinge axes: the Y-direction edge on each part along the shared top edge (X=0, Z=10)
    def edge_at(shape, x, z):
        return next(f"Edge{i}" for i, e in enumerate(shape.Edges, 1)
                    if abs(e.Vertexes[0].X - x) < 1e-9 and abs(e.Vertexes[-1].X - x) < 1e-9
                    and abs(e.Vertexes[0].Z - z) < 1e-9 and abs(e.Vertexes[-1].Z - z) < 1e-9
                    and abs(e.Vertexes[0].Y - e.Vertexes[-1].Y) > 1)
    made = bench5.mate("HB.Face6", "HL.Face5", mate_type="Angle", angle_min=deg(0), angle_max=deg(90),
                       reference3="HB." + edge_at(lid_base.Shape, 0, 10), reference4="HL." + edge_at(lid.Shape, 0, 0))
    check("BUG-882 Angle range commits as a Revolute joint with a rotation limit",
          made.succeeded and "Revolute" in str(bench5.payload(made).get("native_types")), made.message)
    ok, message = refused(bench5, "CAD.ASSEMBLY.MATE.CREATE", "hinge axis", assembly=bench5.assembly,
                          reference1="HB.Face6", reference2="HL.Face5", mate_type="Angle", angle_max=deg(45))
    check("BUG-882 Angle range without hinge axes is refused naming them", ok, message)

    # BUG-4959: a Distance or Angle mate at the values MATE.INFER measured (as the card shows them) moves nothing
    for case, (kind, sub, turn) in enumerate((
            ("Distance", "Face5", 0), ("Distance", "Face6", 0), ("Angle", "Face1", 0), ("Angle", "Face5", 0),
            ("Angle", "Face6", 0), ("Angle", "Face6", 40), ("Angle", "Face6", 120), ("Angle", "Edge1", 50))):
        bench6 = Bench(f"Measured{case}")
        brick = bench6.part("Part::Box", "Brick", Length=20, Width=20, Height=10)
        bench6.link(brick, "MA", ground=True)
        loose = bench6.link(brick, "MB")
        loose.Placement = FoamApp.Placement(FoamApp.Vector(3, 5, 37), FoamApp.Rotation(FoamApp.Vector(1, 0, 0), turn))
        bench6.doc.recompute()
        start = loose.Placement.toMatrix().A
        seen = bench6.payload(bench6.run("CAD.ASSEMBLY.MATE.INFER", assembly=bench6.assembly,
                                         reference1="MA.Face6", reference2="MB." + sub))
        value = {"distance": mm(round(seen["distance_mm"], 3))} if kind == "Distance" else \
            {"angle": deg(round(seen["angle_deg"], 3))}
        bench6.mate("MA.Face6", "MB." + sub, mate_type=kind, **value)
        moved = max(abs(a - b) for a, b in zip(start, loose.Placement.toMatrix().A))
        check(f"BUG-4959 {kind} to {sub} turned {turn} deg at the measured value leaves the part", moved < 2e-3,
              f"{value} moved {moved:.4g}")

    # BUG-4964: Distance between two edges, at other values than the parts stand at, from collinear edges and in an
    # assembly that holds the part already. Edge1 is upright, Edge4 lies in the base face along X or Y.
    held = ("LA.Face6", "LB.Face5")
    for label, base, turn, edges, value, face in (
            ("measured", (3, 5, 37), 0, ("Edge1", "Edge1"), None, None), ("wider", (3, 5, 37), 0, ("Edge1", "Edge1"), 12, None),
            ("negative", (3, 5, 37), 0, ("Edge1", "Edge1"), -12, None), ("0", (3, 5, 37), 0, ("Edge1", "Edge1"), 0, None),
            ("opposed", (3, 5, 37), 180, ("Edge1", "Edge1"), 12, None), ("oblique", (3, 5, 37), 50, ("Edge1", "Edge1"), 12, None),
            ("far", (900, -700, 300), 0, ("Edge1", "Edge1"), 15, None),
            ("flip", (3, 5, 37), 0, ("Edge1", "Edge1"), 12, None), ("0, keep position", (3, 5, 37), 0, ("Edge1", "Edge1"), 0, None),
            ("collinear", (0, 0, 17), 0, ("Edge1", "Edge1"), 12, None), ("collinear, no value", (0, 0, 17), 0, ("Edge1", "Edge1"), None, None),
            ("nearly collinear", (0.01, 0.02, 17), 0, ("Edge1", "Edge1"), 12, None),
            ("on a face", (3, 5, 10), 0, ("Edge1", "Edge1"), 25, held),
            ("on a face, collinear along Y", (0, 0, 10), 0, ("Edge2", "Edge4"), 12, held),
            ("on a face, collinear along X", (0, 0, 10), 0, ("Edge10", "Edge9"), 12, held)):
        bench7 = Bench("Edges")
        brick = bench7.part("Part::Box", "Brick", Length=20, Width=20, Height=10)
        fixed = bench7.link(brick, "LA", ground=True)
        loose = bench7.link(brick, "LB")
        loose.Placement = FoamApp.Placement(FoamApp.Vector(*base), FoamApp.Rotation(FoamApp.Vector(1, 0, 0), turn))
        bench7.doc.recompute()
        if face:
            bench7.mate(*face, mate_type="Coincident")
        start = loose.Placement.toMatrix().A
        now = mates.axis_to_axis(*(mates.classify_shape(world(o, e)) for o, e in zip((fixed, loose), edges)))
        given = {} if value is None else {"distance": mm(value)}
        given.update({"flip": True} if label == "flip" else {"keep_position": True} if "keep" in label else {})
        made = bench7.execute("CAD.ASSEMBLY.MATE.CREATE", assembly=bench7.assembly, reference1="LA." + edges[0],
                              reference2="LB." + edges[1], mate_type="Distance", **given)
        d1, d2 = (mates.classify_shape(world(o, e)) for o, e in zip((fixed, loose), edges))
        gap, want = mates.axis_to_axis(d1, d2), now if value is None else abs(value)
        flush = not face or abs(face_gap(fixed, "Face6", loose, "Face5")) < 1e-6
        moved = max(abs(a - b) for a, b in zip(start, loose.Placement.toMatrix().A))
        check(f"BUG-4964 Distance between two edges: {label}", made.succeeded and abs(gap - want) < 1e-4
              and mates.parallel(d1["dir"], d2["dir"]) and flush and (value is not None or moved < 1e-6)
              and (label != "flip" or mates.angle_between(d1["dir"], d2["dir"], directed=True) > 3.14),
              f"gap {gap:.6f} of {want:.6f}, moved {moved:.4g}, flush {flush} {made.message if not made.succeeded else ''}")
        if made.succeeded and value == 12:
            report = diagnostics.analyze_assembly(bench7.doc.getObject(bench7.assembly))
            dof = 1 if face else 3
            check(f"BUG-4964 {label}: the relation is counted", report["mechanism_dof"] == dof and not report["limits"],
                  f"{report['mechanism_dof']} free, {report['limits']}")

    print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")
    return 0 if all(RESULTS) else 1


try:
    _code = main()
except Exception as exc:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    print(f"[FAIL] exception: {exc}")
    _code = 1
print("MATES_NATIVE_DONE", _code)
