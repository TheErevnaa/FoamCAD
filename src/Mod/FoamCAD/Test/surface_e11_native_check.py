# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check for wave E11 (surfaces): the kernel side of the E11 register rows.

Through the Facade, on real FoamCAD geometry (seams judged by SM-30: G0 0.01 mm, G1 0.5 deg, G2 1e-5 / 1 %):

- BUG-932: ``CAD.SURFACE.REBUILD`` and ``CAD.SURFACE.EDIT`` remove_knot / reduce_degree keep the continuity
  of a locked side to the neighbour across it (without locks the seam drops to G0);
- BUG-940: ``CAD.SURFACE.BLEND`` trim_support cuts the support back to its hold line and sews it to the blend;
- BUG-941: ``CAD.SURFACE.MATCH`` matches a chain of reference faces along a seam inside them (not on their
  boundary edges);
- BUG-1210: ``CAD.SURFACE.SYMMETRIC`` of a solid half closes as one valid solid.
"""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import match as mt  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
V = FoamApp.Vector


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def bind(doc):
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return facade, run


def artifact(result, kind):
    for a in getattr(result, "artifacts", ()) or ():
        if getattr(a, "kind", None) == kind:
            return a.payload
    return {}


def feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def seam(doc, name, neighbour):
    obj = doc.getObject(name)
    if obj is None or not obj.Shape.Faces:
        return {"achieved": None, "max_angle_deg": None}
    return mt.judge(obj.Shape.Faces[0], neighbour)


def wavy_halves():
    """One wavy deg-3 surface split at u = 0.5 into S | T: the source seam is G2."""
    s = Part.BSplineSurface()
    poles = [[V(10 * i, 10 * j, 3.0 * ((i * 7 + j * 3) % 5) / 4.0 + 0.4 * i * j) for j in range(8)] for i in range(8)]
    knots = [0, .2, .4, .6, .8, 1]
    s.buildFromPolesMultsKnots(poles, [4, 1, 1, 1, 1, 4], [4, 1, 1, 1, 1, 4], knots, knots, False, False, 3, 3)
    a, b = s.copy(), s.copy()
    a.segment(0.0, 0.5, 0.0, 1.0)
    b.segment(0.5, 1.0, 0.0, 1.0)
    return a.toShape(), b.toShape()


def lock_checks(doc, run):
    s_face, t_face = wavy_halves()
    feature(doc, "S", s_face)
    feature(doc, "T", t_face)
    doc.recompute()
    j = mt.judge(s_face, t_face)
    check("the fixture seam S | T is G2 (%s)" % j["achieved"], j["achieved"] == "G2")

    cases = [("CAD.SURFACE.REBUILD", dict(source="S.Face1", u_poles=5, v_poles=8), "rebuild 5x8"),
             ("CAD.SURFACE.EDIT", dict(target="S.Face1", action="remove_knot", direction="u", knot=3,
                                       tolerance=mm(2)), "remove_knot u 3"),
             ("CAD.SURFACE.EDIT", dict(target="S.Face1", action="reduce_degree", u_degree=2, v_degree=3,
                                       tolerance=mm(20)), "reduce_degree to 2/3")]
    for k, (op, params, what) in enumerate(cases):
        plain = run(op, name="Plain%d" % k, **params)
        jp = seam(doc, "Plain%d" % k, t_face)
        check("%s without locks drops the seam to the neighbour below G1 (%s, %s deg) -- %s"
              % (what, jp["achieved"], jp["max_angle_deg"], plain.message or "ok"),
              plain.succeeded and jp["achieved"] == "G0")
        for level in ("G1", "G2"):
            name = "Lock%d%s" % (k, level)
            r = run(op, name=name, locks={"u1": level}, **params)
            jl = seam(doc, name, t_face)
            rep = artifact(r, "rebuild_report") or artifact(r, "surface_edit")
            check("%s with locks u1:%s keeps %s to the neighbour (%s, %s deg; report %s) -- %s"
                  % (what, level, level, jl["achieved"], jl["max_angle_deg"], rep.get("locks"), r.message or "ok"),
                  r.succeeded and jl["achieved"] in (("G1", "G2") if level == "G1" else ("G2",)))
    obj = doc.getObject("Lock0G2")
    if obj is not None:
        obj.touch()
        doc.recompute()
        jr = seam(doc, "Lock0G2", t_face)
        check("the locked rebuild recomputes and still keeps G2 (%s, Locks %s)"
              % (jr["achieved"], list(getattr(obj, "Locks", []))),
              "Invalid" not in obj.State and jr["achieved"] == "G2")
    r = run("CAD.SURFACE.REBUILD", name="TooFew", source="S.Face1", u_poles=6, v_poles=7, locks={"u1": "G2"})
    check("a rebuild with too few along-poles to carry the locked side is refused (%s)" % r.message,
          not r.succeeded and doc.getObject("TooFew") is None)
    r = run("CAD.SURFACE.REBUILD", name="BadLock", source="S.Face1", u_poles=5, v_poles=8, locks={"w9": "G1"})
    check("an unknown lock side is refused (%s)" % r.message, not r.succeeded)


def blend_trim_checks(doc, run):
    plate = Part.makePlane(20, 20, V(0, 0, 0))
    pobj = feature(doc, "Plate", Part.Compound([plate, Part.makeLine(V(0, 12, 0), V(20, 12, 0)),
                                                Part.makeLine(V(5, 6, 0), V(15, 6, 0))]))
    feature(doc, "Wall", Part.makePlane(20, 20, V(0, 40, 10), V(0, -1, 0)))
    doc.recompute()
    sh, wall = pobj.Shape, doc.getObject("Wall").Shape

    def edge(shape, test):
        for i, e in enumerate(shape.Edges, 1):
            if all(test(e.valueAt(t)) for t in (e.FirstParameter, e.LastParameter)):
                return i
        return 0

    face = "Plate.Face1"
    pe = "Plate.Edge%d" % edge(sh, lambda p: abs(p.y - 20) < 1e-6 and abs(p.z) < 1e-6)
    hold = "Plate.Edge%d" % edge(sh, lambda p: abs(p.y - 12) < 1e-6)
    short = "Plate.Edge%d" % edge(sh, lambda p: abs(p.y - 6) < 1e-6)
    we = "Wall.Edge%d" % edge(wall, lambda p: abs(p.z - 10) < 1e-6)
    common = dict(first_edge=pe, first_face=face, second_edge=we)
    r = run("CAD.SURFACE.BLEND", name="Trimmed", first_hold=hold, trim_support=True, **common)
    rep = artifact(r, "blend_report")
    obj = doc.getObject("Trimmed")
    shape = obj.Shape if obj is not None else Part.Shape()
    kept = [f for f in shape.Faces if abs(f.BoundBox.ZMax) < 1e-6]
    check("trim_support: the blend is sewn to the plate cut back to the hold line (%s; faces %d, shells %d, "
          "kept plate area %.4g, YMax %.4g; report %s)"
          % (r.message or "ok", len(shape.Faces), len(shape.Shells), kept[0].Area if kept else 0,
             kept[0].BoundBox.YMax if kept else 0, rep.get("trimmed_supports")),
          r.succeeded and len(shape.Shells) == 1 and len(shape.Faces) == 2 and len(kept) == 1
          and abs(kept[0].Area - 240.0) < 0.01 and abs(kept[0].BoundBox.YMax - 12.0) < 1e-6)
    seams = [s["achieved"] for s in rep.get("seams", [])]
    check("trim_support: the seams stay G2 (%s)" % seams, seams == ["G2", "G2"])
    if len(shape.Faces) == 2:
        j = mt.judge(*shape.Faces)
        check("trim_support: the blend meets its trimmed plate at G2 (%s, gap %s mm)"
              % (j["achieved"], j["max_gap_mm"]), j["achieved"] == "G2")
    check("trim_support: the plate is hidden behind its trimmed copy",
          getattr(pobj, "ViewObject", None) is None or not pobj.ViewObject.Visibility)
    if obj is not None:
        obj.touch()
        doc.recompute()
        check("trim_support: the blend recomputes still trimmed (%d faces, TrimSupport %s)"
              % (len(obj.Shape.Faces), getattr(obj, "TrimSupport", None)),
              "Invalid" not in obj.State and len(obj.Shape.Faces) == 2 and obj.TrimSupport is True)
    n = len(doc.Objects)
    r = run("CAD.SURFACE.BLEND", name="NoHoldTrim", trim_support=True, **common)
    check("trim_support without a hold line is refused (%s)" % r.message,
          not r.succeeded and "hold" in (r.message or "") and len(doc.Objects) == n)
    r = run("CAD.SURFACE.BLEND", name="ShortTrim", first_hold=short, trim_support=True, **common)
    check("trim_support on a hold line that does not cross the face is refused (%s)" % r.message,
          not r.succeeded and "cut its support face in two" in (r.message or "") and len(doc.Objects) == n)
    r = run("CAD.SURFACE.BLEND", name="Untrimmed", first_hold=hold, **common)
    u = doc.getObject("Untrimmed")
    check("without trim_support the blend stays one face (%s)" % (len(u.Shape.Faces) if u else r.message),
          u is not None and len(u.Shape.Faces) == 1)


def chain_interior_checks(doc, run):
    w = Part.BSplineSurface()
    w.buildFromPolesMultsKnots([[V(5 * i, 5 * j + 200, 1.5 * ((i + 2 * j) % 3) / 2.0) for j in range(5)]
                                for i in range(5)], [5, 5], [5, 5], [0, 1], [0, 1], False, False, 4, 4)
    cut = Part.Geom2d.Line2dSegment(FoamApp.Base.Vector2d(0.5, 0.0), FoamApp.Base.Vector2d(0.5, 1.0)).toShape(w)
    pieces = sorted(w.toShape().generalFuse([cut], 1e-7)[0].Faces, key=lambda f: f.CenterOfMass.x)
    rows = []
    for i in range(6):
        u = 0.15 + 0.7 * i / 5
        base, n = w.value(u, 0.4), w.normal(u, 0.4)
        rows.append([base + V(0, 3.0 * j, 0) + n * (2.0 * j) for j in range(4)])
    t = Part.BSplineSurface()
    t.buildFromPolesMultsKnots(rows, [4, 2, 4], [4, 4], [0, 0.5, 1], [0, 1], False, False, 3, 3)
    feature(doc, "RefA", pieces[0])
    feature(doc, "RefB", pieces[1])
    feature(doc, "Tgt", t.toShape())
    doc.recompute()
    for level in ("G1", "G2"):
        r = run("CAD.SURFACE.MATCH", name="Chain" + level, target="Tgt.Face1", reference=["RefA.Face1", "RefB.Face1"],
                side="v0", continuity=level)
        rep = artifact(r, "match_report")
        runs = [(c.get("reference"), c["after"]["achieved"]) for c in rep.get("chain", [])]
        good = ("G1", "G2") if level == "G1" else ("G2",)
        check("match %s on a seam inside a chain of two references (%s; interior %s, runs %s)"
              % (level, r.message or "ok", rep.get("interior_seam"), runs),
              r.succeeded and len(runs) == 2 and all(a in good for _, a in runs))
        obj = doc.getObject("Chain" + level)
        if obj is not None and r.succeeded:
            obj.touch()
            doc.recompute()
            check("the interior chain match recomputes (%s)" % obj.Achieved,
                  "Invalid" not in obj.State and obj.Achieved in good)


def symmetric_checks(doc, run):
    half = feature(doc, "Half", Part.makeBox(10, 20, 5, V(0, 300, 0)))
    doc.recompute()
    r = run("CAD.SURFACE.SYMMETRIC", name="Whole", half=["Half"], plane="YZ")
    obj = doc.getObject("Whole")
    shape = obj.Shape if obj is not None else Part.Shape()
    check("symmetric of a solid half is one valid solid (%s; %d solid(s), volume %.5g)"
          % (r.message or "ok", len(shape.Solids), shape.Volume if shape.Solids else 0),
          r.succeeded and len(shape.Solids) == 1 and shape.isValid() and abs(shape.Volume - 2000.0) < 0.01)
    del half


def main():
    doc = FoamApp.newDocument("E11Native")
    _, run = bind(doc)
    try:
        lock_checks(doc, run)
        blend_trim_checks(doc, run)
        chain_interior_checks(doc, run)
        symmetric_checks(doc, run)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("SURFACE E11 NATIVE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
