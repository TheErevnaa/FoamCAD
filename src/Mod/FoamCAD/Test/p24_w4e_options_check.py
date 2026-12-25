# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-E (FoamCADCmd): feature and direct-tool options are honoured or refused with a reason.

Rows: BUG-2766 (sketch offset with position), 2827 (stand-alone Pocket/Revolve symmetric and taper),
2828 (SKETCH_REGION through_all/thickness), 2829 (DATUM context_host), 2830 (modelled thread over the full
length), 2840 (LOOP_PATCH on a closed polyline: by design), 2841 (messages name the right operation),
2911 (coincident with a pole), 2912 (CONTEXT.SKETCH edge_set), 2914 (unknown relation object), 2941 (Draft
fillet too large), 2949 (Fair advice), 2998 (Rib past the part).

    python Distribution/run_checks.py --filter p24_w4e_options_check
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from a7_env import Env, V, check, deg, finish, mm  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402


def _text(r):
    return " ".join([str(r.message or "")] + [str(w) for w in (r.warnings or ())])


def _inside(shape, *p):
    return shape.isInside(V(*p), 1e-6, True)


def bug2766():
    e = Env("W4E2766")
    r = e.run("CAD.SKETCH.CREATE", name="S", plane="XY", position=[mm(1), mm(2), mm(10)], offset=mm(5))
    base = e.obj("S").Placement.Base if r.succeeded else None
    check(base is not None and abs(base.z - 15) < 1e-9 and abs(base.x - 1) < 1e-9 and abs(base.y - 2) < 1e-9,
          f"BUG-2766: offset 5 stands the sketch off position z=10 along its normal (base {base})")
    r = e.run("CAD.SKETCH.CREATE", name="T", plane="XZ", position=[mm(0), mm(20), mm(0)], offset=mm(3))
    base, n = e.obj("T").Placement.Base, e.obj("T").Placement.Rotation.multVec(V(0, 0, 1))
    check(r.succeeded and abs((base - V(0, 20, 0)).dot(n) - 3) < 1e-9 and abs((base - V(0, 20, 0)).Length - 3) < 1e-9,
          f"BUG-2766: on XZ the offset is along the normal ({base})")


def _circle_sketch(e, name, z, r_mm=3.0, plane="XY"):
    e.run("CAD.SKETCH.CREATE", name=name, plane=plane, position=[mm(0), mm(0), mm(z)])
    e.run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="circle", center=(mm(10), mm(10)), radius=mm(r_mm))


def bug2827():
    e = Env("W4E2827")
    e.box("Blk", 20, 20, 10)
    _circle_sketch(e, "Prof", 5)
    r = e.run("CAD.POCKET", base="Blk", profile="Prof", depth=mm(4), symmetric=True)
    shape = e.last(r).Shape if r.succeeded and r.created else None
    removed = 4000 - shape.Volume if shape else -1
    check(shape is not None and abs(removed - math.pi * 9 * 4) < 1e-3 and not _inside(shape, 10, 10, 3.5)
          and not _inside(shape, 10, 10, 6.5) and _inside(shape, 10, 10, 1.5),
          f"BUG-2827: stand-alone Pocket symmetric=True cuts 2 mm each side of the sketch (removed {removed:.4f})")
    e2 = Env("W4E2827t")
    e2.box("Blk", 20, 20, 10)
    _circle_sketch(e2, "Prof", 10)
    r = e2.run("CAD.POCKET", base="Blk", profile="Prof", depth=mm(5), taper=deg(10))
    shape = e2.last(r).Shape if r.succeeded and r.created else None
    straight = math.pi * 9 * 5
    removed = 4000 - shape.Volume if shape else -1
    check(shape is not None and abs(removed - straight) > 1.0,
          f"BUG-2827: stand-alone Pocket taper=10 deg is honoured (removed {removed:.3f} vs straight {straight:.3f})")
    e3 = Env("W4E2827r")
    e3.run("CAD.SKETCH.CREATE", name="R", plane="XZ")
    e3.run("CAD.SKETCH.GEOMETRY.CREATE", sketch="R", geometry="circle", center=(mm(10), mm(5)), radius=mm(3))
    r = e3.run("CAD.REVOLVE", profile="R", axis="Z", angle=deg(90), symmetric=True)
    shape = e3.last(r).Shape if r.succeeded and r.created else None
    bb = shape.BoundBox if shape else None
    check(bb is not None and abs(bb.YMin + bb.YMax) < 1e-6 and bb.YMax > 1,
          f"BUG-2827: stand-alone Revolve symmetric=True spans both sides of the sketch ({bb})")


def bug2828():
    e = Env("W4E2828")
    e.box("Blk", 20, 20, 10)
    e.run("CAD.SKETCH.CREATE", name="Top", plane="XY", position=[mm(0), mm(0), mm(10)])
    e.run("CAD.SKETCH.GEOMETRY.CREATE", sketch="Top", geometry="circle", center=(mm(10), mm(10)), radius=mm(3))
    r = e.run("DIRECT.PULL.SKETCH_REGION", base="Top", distance=mm(-2), through_all=True)
    solids = [o.Shape for o in e.doc.Objects if hasattr(o, "Shape") and o.Shape.Solids and o.Visibility]
    holed = any(abs(s.Volume - (4000 - math.pi * 9 * 10)) < 1e-3 for s in solids)
    check(r.succeeded and holed, f"BUG-2828: SKETCH_REGION through_all cuts through the body ({_text(r)[:120]}; "
                                 f"volumes {[round(s.Volume, 3) for s in solids]})")


def bug2829():
    e = Env("W4E2829")
    doc = e.doc
    parts = {}
    for name, size in (("PartA", (10, 10, 10)), ("PartB", (20, 20, 10))):
        part = doc.addObject("App::Part", name)
        box = doc.addObject("Part::Feature", "Shape" + name)
        box.Shape = Part.makeBox(*size)
        part.addObject(box)
        parts[name] = part
    asm = e.obj(e.run("CAD.ASSEMBLY.CREATE", name="Assembly").created[0])
    for key, part, at in (("LA", parts["PartA"], (0, 0, 0)), ("LB", parts["PartB"], (50, 0, 0))):
        link = e.obj(e.run("CAD.ASSEMBLY.INSERT", assembly=asm.Name, source=part.Name, name=key).created[0])
        link.Placement = FoamApp.Placement(V(*at), FoamApp.Rotation())
    doc.recompute()
    r = e.run("CAD.DATUM.CREATE", kind="plane", reference="ShapePartB.Face6", context_host="LA", assembly=asm.Name)
    check(not r.succeeded and "CAD.DATUM.CREATE" in _text(r) and "CAD.CONTEXT" in _text(r),
          f"BUG-2829: a datum on the sibling's face with context_host is refused toward CAD.CONTEXT.* ({_text(r)[:140]})")
    r = e.run("CAD.DATUM.CREATE", kind="plane", reference="ShapePartA.Face6", context_host="LA", assembly=asm.Name)
    check(r.succeeded, f"BUG-2829: a datum on the host's own face with context_host commits ({_text(r)[:120]})")
    r = e.run("CAD.DATUM.CREATE", kind="plane", reference="ShapePartA.Face6", context_host="Nope", assembly=asm.Name)
    check(not r.succeeded and "Nope" in _text(r), f"BUG-2829: an unknown context_host is refused ({_text(r)[:120]})")
    r = e.run("CAD.DATUM.CREATE", kind="plane", position=[mm(0), mm(0), mm(3)], assembly=asm.Name)
    check(not r.succeeded and "context_host" in _text(r),
          f"BUG-2829: assembly= without context_host is refused ({_text(r)[:120]})")


def bug2830():
    for tag, mk, length in (("Rod8x20", lambda: Part.makeCylinder(4, 20), None),
                            ("Rod8x20L20", lambda: Part.makeCylinder(4, 20), 20),
                            ("Rod10x30", lambda: Part.makeCylinder(5, 30), None)):
        e = Env("W4E2830" + tag)
        o = e.doc.addObject("Part::Feature", "Rod")
        o.Shape = mk()
        e.doc.recompute()
        face = next(f"Rod.Face{j}" for j, f in enumerate(o.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder")
        kw = {} if length is None else {"length": mm(length)}
        r = e.run("CAD.THREAD", face=face, **kw)  # modelled (cosmetic=False) is the default
        rep = next((a.payload for a in r.artifacts if a.kind == "thread_report"), {}) if r.succeeded else {}
        check(r.succeeded and (rep.get("removed_volume_mm3") or 0) > 1.0,
              f"BUG-2830: modelled thread over the full length of {tag} commits ({_text(r)[:120]}; removed "
              f"{rep.get('removed_volume_mm3')})")


def bug2840():
    e = Env("W4E2840")
    loop = e.doc.addObject("Part::Feature", "Loop")
    loop.Shape = Part.makePolygon([V(0, 0, 0), V(20, 0, 0), V(20, 10, 0), V(0, 10, 0), V(0, 0, 0)])
    e.doc.recompute()
    r = e.run("DIRECT.FILL.LOOP_PATCH", base="Loop", name="Patch")
    face = e.last(r).Shape if r.succeeded and r.created else None
    check(face is not None and abs(face.Area - 200) < 1e-6,
          f"BUG-2840 (by design): LOOP_PATCH patches a closed polyline loop, its documented base ({_text(r)[:100]})")


def bug2841():
    e = Env("W4E2841")
    cyl = e.doc.addObject("Part::Feature", "Cyl")
    cyl.Shape = Part.makeCylinder(5, 10)
    e.doc.recompute()
    side = next(f"Face{j}" for j, f in enumerate(cyl.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder")
    r = e.run("DIRECT.MOVE.FACE", base="Cyl", faces=[int(side[4:])], distance=mm(2), quiet=True)
    text = _text(r)
    check(not r.succeeded and "DIRECT.PULL.PLANAR" not in text and "DIRECT.MOVE.FACE is certified" in text
          and "failed to recompute" not in text, f"BUG-2841: Move Face on a cylinder does not name DIRECT.PULL.PLANAR ({text[:160]})")
    e.box("Blk", 10, 10, 10)
    r = e.run("DIRECT.PULL.PLANAR", base="Blk", faces=[99], distance=mm(2), quiet=True)
    text = _text(r)
    check(not r.succeeded and "predates" not in text and "Face99" in text and "6-face" in text,
          f"BUG-2841: Face99 on a fresh edit says the body has 6 faces, not 'predates anchoring' ({text[:160]})")
    from foamcad.direct import stack  # noqa: PLC0415
    try:
        stack._require_planar(cyl.Shape.Faces[0] if type(cyl.Shape.Faces[0].Surface).__name__ == "Cylinder"
                              else cyl.Shape.Faces[1], side, "DIRECT.SHELL")
        said = ""
    except Exception as exc:  # noqa: BLE001
        said = str(exc)
    check("DIRECT.SHELL is certified for planar faces only" in said,
          f"BUG-2841: the planar refusal names the operation that asked ({said[:120]})")


def bug2911():
    e = Env("W4E2911")
    sk = e.doc.addObject("Sketcher::SketchObject", "Spl")
    curve = Part.BSplineCurve()
    curve.buildFromPoles([V(0, 0, 0), V(10, 20, 0), V(25, 20, 0), V(40, 0, 0)])
    sk.addGeometry(curve, False)
    sk.exposeInternalGeometry(0)
    sk.addGeometry(Part.LineSegment(V(50, 0, 0), V(60, 10, 0)), False)
    e.doc.recompute()
    line = sk.GeometryCount - 1
    pole = next(i for i, g in enumerate(sk.Geometry) if isinstance(g, Part.Circle))
    r = e.run("CAD.SKETCH.CONSTRAINT.ADD", sketch="Spl", constraint="coincident", geometry=line, point=1,
              other_geometry=pole, other_point=3)
    centre = e.obj("Spl").Geometry[pole].Center
    start = e.obj("Spl").Geometry[line].StartPoint
    check(r.succeeded and (centre - start).Length < 1e-6,
          f"BUG-2911: coincident puts a line end on a B-spline pole (point 3) ({_text(r)[:120]})")
    r = e.run("CAD.SKETCH.CONSTRAINT.ADD", sketch="Spl", constraint="tangent", geometry=line, point=2,
              other_geometry=pole, other_point=3, quiet=True)
    check(not r.succeeded and "pole" in _text(r), f"BUG-2911: tangent at a pole is refused with the reason "
                                                  f"({_text(r)[:120]})")


def bug2912():
    e = Env("W4E2912")
    for name in ("Assembly", "LA", "LB", "X"):  # names that do not exist are told first
        e.doc.addObject("Part::Box", name)
    r = e.run("CAD.CONTEXT.SKETCH", assembly="Assembly", host="LA", sibling="LB", object="X", kind="edge_set",
              subelement="Edge1", quiet=True)
    check(not r.succeeded and "edge_set" in _text(r) and "CAD.CONTEXT.REFERENCE" in _text(r),
          f"BUG-2912: CONTEXT.SKETCH kind=edge_set is refused with the reason ({_text(r)[:140]})")


def bug2914():
    e = Env("W4E2914")
    e.box("Blk", 10, 10, 10)
    r = e.run("CAD.RELATION.LIST", object="Nope", quiet=True)
    check(not r.succeeded and "Nope" in _text(r) and "CAD.RELATION.LIST" in _text(r),
          f"BUG-2914: RELATION.LIST of an unknown object is refused ({_text(r)[:120]})")
    r = e.run("CAD.RELATION.LIST", object="Blk")
    check(r.succeeded, f"BUG-2914: RELATION.LIST of a real object with no relation still answers ({_text(r)[:80]})")


def bug2941():
    import Draft  # noqa: PLC0415
    e = Env("W4E2941")
    a = Draft.make_line(V(0, 40, 0), V(20, 40, 0))
    b = Draft.make_line(V(20, 40, 0), V(20, 60, 0))
    e.doc.recompute()
    n = len(e.doc.Objects)
    r = e.run("DRAFT.MODIFY", action="fillet", objects=[a.Name, b.Name], radius=mm(500), quiet=True)
    check(not r.succeeded and "does not fit" in _text(r) and len(e.doc.Objects) == n,
          f"BUG-2941: a 500 mm Draft fillet on 20 mm lines is refused with the reason ({_text(r)[:140]})")
    r = e.run("DRAFT.MODIFY", action="fillet", objects=[a.Name, b.Name], radius=mm(5))
    check(r.succeeded, f"BUG-2941: a 5 mm fillet on the same lines still commits ({_text(r)[:100]})")


def bug2949():
    e = Env("W4E2949")
    e.run("CAD.CURVE.CREATE", kind="polyline", name="S1", points=[[mm(0), mm(0), mm(0)], [mm(10), mm(0), mm(3)],
                                                                   [mm(20), mm(0), mm(0)]])
    e.run("CAD.CURVE.CREATE", kind="polyline", name="S2", points=[[mm(0), mm(15), mm(0)], [mm(10), mm(15), mm(3)],
                                                                   [mm(20), mm(15), mm(0)]])
    surf = e.last(e.run("CAD.LOFT", sections=["S1", "S2"], solid=False, ruled=False, name="Surf"))
    for hold in ("G0", "G1", "G2"):
        r = e.run("CAD.SURFACE.FAIR", source=f"{surf.Name}.Face1", max_deviation=mm(0.1), hold=hold, quiet=True)
        text = _text(r)
        check(not r.succeeded and "Hold G" not in text and "No hold fits" in text,
              f"BUG-2949: Fair {hold} on the small loft advises no hold that is also refused ({text[:170]})")
    net = Part.BSplineSurface()
    net.buildFromPolesMultsKnots([[V(10 * i, 10 * j, (1.0 if 0 < i < 3 and 0 < j < 3 else 0.0)) for j in range(4)]
                                  for i in range(4)], [4, 4], [4, 4], [0, 1], [0, 1], False, False, 3, 3)
    face = e.doc.addObject("Part::Feature", "Net")
    face.Shape = net.toShape()
    e.doc.recompute()
    r = e.run("CAD.SURFACE.FAIR", source="Net.Face1", max_deviation=mm(0.1), hold="G1", quiet=True)
    text = _text(r)
    check(not r.succeeded and "Hold G0" in text, f"BUG-2949: G1 on a 4 x 4 net is refused and advises G0, which fits "
                                                 f"({text[:170]})")
    r = e.run("CAD.SURFACE.FAIR", source="Net.Face1", max_deviation=mm(0.1), hold="G0")
    check(r.succeeded, f"BUG-2949: and G0 on that net commits ({_text(r)[:100]})")


def bug2998():
    e = Env("W4E2998")
    e.run("CAD.PRIMITIVE.CREATE", kind="box", name="RbPlate", length=mm(40), width=mm(40), height=mm(5))
    e.run("CAD.SKETCH.CREATE", name="RbSk", plane="XZ", position=[mm(0), mm(20), mm(0)])
    e.run("CAD.SKETCH.GEOMETRY.CREATE", sketch="RbSk", geometry="line", start=[mm(6), mm(7)], end=[mm(34), mm(20)])
    r = e.run("CAD.RIB", base="RbPlate", profile="RbSk", thickness=mm(4), draft=deg(5), direction="parallel",
              side="both", extend=True, flip=False, name="Rib", quiet=True)
    vol = e.last(r).Shape.Volume if r.succeeded and r.created else None
    check(not r.succeeded and "does not close the rib" in _text(r),
          f"BUG-2998: a rib whose profile ends do not reach the plate is refused, not grown round it "
          f"(volume {vol}; {_text(r)[:140]})")
    e2 = Env("W4E2998b")
    ell = e2.doc.addObject("Part::Feature", "L")
    ell.Shape = Part.makeBox(40, 40, 5).fuse(Part.makeBox(5, 40, 20, V(35, 0, 5))).removeSplitter()
    e2.doc.recompute()
    e2.run("CAD.SKETCH.CREATE", name="RS", plane="XZ", position=[mm(0), mm(20), mm(0)])
    e2.run("CAD.SKETCH.GEOMETRY.CREATE", sketch="RS", geometry="line", start=[mm(15), mm(5)], end=[mm(35), mm(20)])
    base = "L"
    before = e2.obj(base).Shape.Volume if e2.obj(base) else 0
    r = e2.run("CAD.RIB", base=base, profile="RS", thickness=mm(4), direction="parallel", side="both")
    gain = e2.last(r).Shape.Volume - before if r.succeeded and r.created else -1
    # the gap under the diagonal is a right triangle 20 x 15 mm: 150 mm2 x 4 mm
    check(r.succeeded and abs(gain - 600.0) < 1.0, f"BUG-2998: a corner rib between plate and wall fills the "
                                                   f"triangle only (gain {gain:.3f} mm3, expected 600)")


def main():
    for case in (bug2766, bug2827, bug2828, bug2829, bug2830, bug2840, bug2841, bug2911, bug2912, bug2914,
                 bug2941, bug2949, bug2998):
        print(f"[{case.__name__}]", flush=True)
        try:
            case()
        except Exception as exc:  # noqa: BLE001 - one row's crash is that row's failure
            check(False, f"{case.__name__} raised {type(exc).__name__}: {exc}")
    finish("P24_W4E_OPTIONS")


main()
