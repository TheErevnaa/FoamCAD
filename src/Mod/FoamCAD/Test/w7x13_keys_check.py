# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X13 BUG-3422: keys the W7 R/J ledger saw as "identical result", read out property by property.

Run on a runtime: python Distribution/gui_slot.py <lane> --cmd --runtime <lane> Test/w7x13_keys_check.py
(FoamCADCmd runs this as a module, not __main__). The facade is built in process, as Test/p3_l4_mirror_check.py
does, and every command goes through ``Facade.execute``. Prints one [PASS]/[FAIL] line per readout and a final
``W7X13 KEYS: n PASS, m FAIL`` line.
"""
import sys
from pathlib import Path
from uuid import uuid4

import FoamApp

MODULE = Path(FoamApp.getHomePath()) / "Mod" / "FoamCAD"
for name in tuple(sys.modules):
    if name == "foamcad" or name.startswith("foamcad."):
        del sys.modules[name]
sys.path.insert(0, str(MODULE))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.sched import state_mirror  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

RESULTS = []


def check(ok, what):
    RESULTS.append((bool(ok), what))
    print(("  [PASS] " if ok else "  [FAIL] ") + what, flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def deg(v):
    return Quantity(float(v), "deg")


def facade(tag):
    doc = FoamApp.newDocument("X13K_%s_%s" % (tag, uuid4().hex[:5]))
    f = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
               capabilities=CapabilityRegistry.from_csv())
    for family in state_mirror.families():
        family.register_all(f)
    return doc, f


def run(f, op, **params):
    return f.execute(Command(op, Actor.USER, Source.GUI, f.head, uuid4().hex, params))


def created(doc, result):
    names = [r.identifier for r in result.created if r.kind == "object"]
    return doc.getObject(names[0]) if names else None


def payload(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def sketch_with(doc, f, name, lines):
    run(f, "CAD.SKETCH.CREATE", name=name, plane="XY")
    sk = doc.getObject(name) or doc.Objects[-1]
    for (a, b) in lines:
        run(f, "CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="line", start=[mm(a[0]), mm(a[1])],
            end=[mm(b[0]), mm(b[1])])
    return sk


def bim_axis():
    doc, f = facade("axis")
    base = created(doc, run(f, "CAD.BIM.AXIS"))
    moved = created(doc, run(f, "CAD.BIM.AXIS", origin=[mm(5), mm(0), mm(0)], yaw=deg(10)))
    check(base is not None and moved is not None and (moved.Placement.Base - base.Placement.Base).Length > 4.9,
          "CAD.BIM.AXIS origin moves the axis set (Placement.Base %s -> %s)"
          % (getattr(base, "Placement", None) and base.Placement.Base,
             getattr(moved, "Placement", None) and moved.Placement.Base))
    check(moved is not None and abs(moved.Placement.Rotation.Angle * 57.29577951308232 - 10) < 1e-6,
          "CAD.BIM.AXIS yaw turns the axis set (10 deg)")
    pair = created(doc, run(f, "CAD.BIM.AXIS", count=2, spacing=mm(250)))
    check(pair is not None and [round(d, 6) for d in pair.Distances][-1] == 250.0,
          "CAD.BIM.AXIS spacing sets the distance between axes when there are two (%s)"
          % (pair is not None and list(pair.Distances)))
    # BUG-4996: none of these has an IFC class, so the key is not theirs; before, they offered it and refused it
    from foamcad.facade.params import DECLARED

    for op, params in (("AXIS", {}), ("AXIS_SYSTEM", {"axes": [base.Name]}), ("GRID", {"x_count": 1}),
                       ("SECTION_PLANE", {})):
        check("ifc_type" not in DECLARED["CAD.BIM." + op], "CAD.BIM.%s does not offer ifc_type" % op)
        count = len(doc.Objects)
        refused = run(f, "CAD.BIM." + op, ifc_type="Grid", **params)
        check(not refused.succeeded and refused.error_code == "INVALID_INPUT" and "ifc_type" in refused.message
              and "AttributeError" not in refused.message and "FeaturePython" not in refused.message
              and len(doc.Objects) == count,
              "CAD.BIM.%s ifc_type is refused in words: %s / %s" % (op, refused.error_code, refused.message[:200]))
        made = run(f, "CAD.BIM." + op, **params)
        check(made.succeeded, "CAD.BIM.%s without it works: %s" % (op, made.message[:140]))
    FoamApp.closeDocument(doc.Name)


def sketch_keys():
    doc, f = facade("sk")
    sk = sketch_with(doc, f, "SkJ", [((0, 0), (10, 0)), ((10, 0), (10, 10))])
    g1 = run(f, "CAD.SKETCH.JOIN", sketch=sk.Name, geometry=[0, 1], continuity="g1")
    check(not g1.succeeded and "Tangent constraint" in g1.message,
          "CAD.SKETCH.JOIN g1 at a corner says why: %s" % g1.message[:200])
    g0 = run(f, "CAD.SKETCH.JOIN", sketch=sk.Name, geometry=[0, 1], continuity="g0")
    curves = [g.TypeId for g in sk.Geometry if "LineSegment" in g.TypeId or "BSpline" in g.TypeId]
    check(g0.succeeded and curves == ["Part::GeomBSplineCurve"],
          "CAD.SKETCH.JOIN g0 joins the two lines into one B-spline (%s)"
          % [g.TypeId for g in sk.Geometry])

    sp = sketch_with(doc, f, "SkS", [((0, 0), (10, 0))])
    end = run(f, "CAD.SKETCH.SPLIT", sketch=sp.Name, geometry=0, point=[mm(10), mm(0)])
    check(not end.succeeded and "end of geometry 0" in end.message and "U1 == U2" not in end.message,
          "CAD.SKETCH.SPLIT at an end says why: %s" % end.message[:200])
    mid = run(f, "CAD.SKETCH.SPLIT", sketch=sp.Name, geometry=0, point=[mm(4), mm(0)])
    check(mid.succeeded and len(sp.Geometry) == 2, "CAD.SKETCH.SPLIT between the ends makes two pieces (%d)"
          % len(sp.Geometry))

    line_through = run(f, "CAD.SKETCH.GEOMETRY.CREATE", sketch=sp.Name, geometry="line", start=[mm(0), mm(5)],
                       end=[mm(5), mm(5)], through=[[mm(0), mm(0)], [mm(1), mm(1)], [mm(2), mm(0)]])
    check(not line_through.succeeded and "circle or an arc" in line_through.message,
          "CAD.SKETCH.GEOMETRY.CREATE through on a line is refused: %s" % line_through.message[:160])
    before = len(sp.Geometry)
    circle = run(f, "CAD.SKETCH.GEOMETRY.CREATE", sketch=sp.Name, geometry="circle",
                 through=[[mm(0), mm(20)], [mm(10), mm(30)], [mm(20), mm(20)]])
    check(circle.succeeded and len(sp.Geometry) == before + 1 and abs(sp.Geometry[-1].Radius - 10) < 1e-6,
          "CAD.SKETCH.GEOMETRY.CREATE through makes the 3-point circle (r %s)"
          % (circle.succeeded and sp.Geometry[-1].Radius))

    loose = sketch_with(doc, f, "SkA", [])
    mode_only = run(f, "CAD.SKETCH.ATTACH", sketch=loose.Name, mode="ObjectXY")
    check(not mode_only.succeeded and "give support" in mode_only.message,
          "CAD.SKETCH.ATTACH mode with no support is refused: %s" % mode_only.message[:160])
    detach = run(f, "CAD.SKETCH.ATTACH", sketch=loose.Name, mode="Deactivated")
    check(detach.succeeded and loose.MapMode == "Deactivated", "CAD.SKETCH.ATTACH mode Deactivated detaches")

    slot_a = created(doc, run(f, "CAD.SKETCH.CREATE", name="SkSlot", plane="XY")) or doc.getObject("SkSlot")
    common = dict(radius=mm(20), width=mm(4), start_angle=deg(0), end_angle=deg(90))
    run(f, "CAD.SKETCH.ARC_SLOT", sketch=slot_a.Name, center=[mm(0), mm(0)], **common)
    first = slot_a.Shape.BoundBox
    run(f, "CAD.SKETCH.ARC_SLOT", sketch=slot_a.Name, center=[mm(100), mm(0)], **common)
    xs = sorted(round(e.BoundBox.Center.x) for e in slot_a.Shape.Edges)
    check(xs[0] < 30 and xs[-1] > 90, "CAD.SKETCH.ARC_SLOT center places the slot (first bbox x %.1f..%.1f, "
          "edge centres x %s..%s)" % (first.XMin, first.XMax, xs[0], xs[-1]))
    FoamApp.closeDocument(doc.Name)


def direct_and_draft():
    doc, f = facade("dd")
    box = created(doc, run(f, "CAD.PRIMITIVE.CREATE", kind="box", length=mm(20), width=mm(10), height=mm(5)))
    run(f, "CAD.FILLET", base=box.Name, edges=[1], radius=mm(1))
    target = doc.Objects[-1]
    faces = run(f, "DIRECT.SELECT", target=target.Name)
    chains = [run(f, "DIRECT.SELECT", target=target.Name, seed_edge=i)
              for i in range(1, len(target.Shape.Edges) + 1)]
    longest = max(chains, key=lambda r: (payload(r, "selection") or {}).get("count", 0))
    p = payload(longest, "selection") or {}
    check(all(r.succeeded for r in chains) and p.get("count", 0) > 1 and "faces" not in p
          and p != payload(faces, "selection"),
          "DIRECT.SELECT seed_edge answers the tangent edge chain: %s"
          % {k: p.get(k) for k in ("seed", "count", "edges")})
    bad = run(f, "DIRECT.SELECT", target=target.Name, seed_edge=999)
    check(not bad.succeeded and "seed edge 999" in bad.message, "DIRECT.SELECT seed_edge out of range is refused")

    layer = created(doc, run(f, "DRAFT.LAYER", name="Hidden", visible=False))
    check(layer is not None and layer.Visibility is False, "DRAFT.LAYER visible=false makes a hidden layer")
    shown = created(doc, run(f, "DRAFT.LAYER", name="Shown", visible=True))
    check(shown is not None and shown.Visibility is True, "DRAFT.LAYER visible=true makes a shown layer")

    wire = created(doc, run(f, "DRAFT.DRAW", kind="wire", points=[[mm(0), mm(0)], [mm(10), mm(0)], [mm(10), mm(10)]]))
    if wire is None:
        check(False, "DRAFT.DRAW wire fixture")
    else:
        moved = run(f, "DRAFT.EDIT", object=wire.Name, index=1, action="move", point=[mm(12), mm(3)])
        node = wire.Points[1]
        check(moved.succeeded and abs(node.x - 12) < 1e-6 and abs(node.y - 3) < 1e-6,
              "DRAFT.EDIT point moves the node (%s)" % node)
    FoamApp.closeDocument(doc.Name)


for part in (bim_axis, sketch_keys, direct_and_draft):
    try:
        part()
    except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line, not a silent stop
        import traceback
        traceback.print_exc()
        check(False, "%s crashed: %r" % (part.__name__, exc))

passed = sum(1 for ok, _ in RESULTS if ok)
print("W7X13 KEYS: %d PASS, %d FAIL" % (passed, len(RESULTS) - passed), flush=True)
if passed != len(RESULTS):
    raise SystemExit(1)
