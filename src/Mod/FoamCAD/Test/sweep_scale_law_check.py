# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: CAD.SWEEP scale laws (BUG-2470, BUG-2471, BUG-2472).

- BUG-2470: an identity ``scale`` table keeps the law feature and its Scale / ScaleS properties, so
  PARAM.BIND.PROPERTY ``Scale[1]`` binds; PARAM.SET 0.8 gives the shape the 0.8 table gives when
  created directly, back to 1 gives the plain sweep, and the binding survives save and reopen.
- BUG-2471: a 20 mm circle along a spline in binormal mode under the waist [1, 0.5, 1] builds one
  valid solid at the default tolerance; the variants (straight path, [1, 0.8, 1], tolerance 0.001,
  [1, 0.2, 1]) print stations, deviation reached and time.
- BUG-2472: a law per profile axis, rows [s, kx, ky]: an ellipse 40 x 20 along the spline with
  kx 1 -> 0.5 -> 1 and ky 1 -> 1.5 -> 1 is one valid solid whose sections, measured on the solid at
  s = 0, 0.5 and 1, are 40 kx(s) wide and 20 ky(s) high; ScaleX[1] / ScaleY[1] bind and follow
  PARAM.SET; [s, k] rows build the same shape as before; refusals are located; the change set
  carries the new properties; save and reopen keeps them.

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/sweep_scale_law_check.py      Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import math
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE / "Test"))
for _name in [n for n in sys.modules if n == "foamcad" or n.startswith("foamcad.")]:
    del sys.modules[_name]  # test-hygiene-ok: a development run swaps in this tree's foamcad

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent import persistence as history  # noqa: E402
from foamcad.cad import register_all  # noqa: E402
from foamcad.cad import sweep_laws  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.param import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.revision.persistence import load_from_document, save_to_document  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
OP = "CAD.SWEEP"
SPLINE = ((0, 0, 0), (40, 0, 10), (80, 0, 40), (100, 0, 90))
passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
    return bool(condition)


def mm(v):
    return Quantity(float(v), "mm")


def ratio(v):
    return Quantity(float(v), "ratio")


class Session:
    def __init__(self, name, doc=None, regions=None, graph=None, journal=None):
        self.doc = doc if doc is not None else FoamApp.newDocument(name)
        self.doc.UndoMode = 1
        self.regions = regions if regions is not None else RegionTable()
        self.facade = Facade(document=self.doc, graph=graph or RevisionGraph(root_actor="user"),
                             regions=self.regions, capabilities=CapabilityRegistry.from_csv(),
                             journal=journal if journal is not None else OperationJournal())
        register_all(self.facade)
        register_param(self.facade)

    def run(self, operation, **params):
        return self.facade.execute(Command(operation, Actor.USER, Source.API, self.facade.head,
                                           uuid4().hex, params))

    def profile(self, name, kind="circle"):
        r = self.run("CAD.SKETCH.CREATE", name=name, plane="YZ", position=(mm(0), mm(0), mm(0)))
        if kind == "circle":
            g = self.run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="circle", center=(mm(0), mm(0)),
                         radius=mm(10))
        else:  # the 40 x 20 ellipse: major along the sketch's X, minor along its Y
            g = self.run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="ellipse", center=(mm(0), mm(0)),
                         major_radius=mm(20), minor_radius=mm(10))
        assert r.succeeded and g.succeeded, (r.message, g.message)
        return name

    def path(self, name, points=SPLINE):
        r = self.run("CAD.CURVE.CREATE", kind="spline", name=name, closed=False,
                     points=[tuple(mm(c) for c in p) for p in points])
        assert r.succeeded, r.message
        return r.created[0].identifier

    def sweep(self, name, profile, path, **extra):
        params = dict(name=name, profile=profile, path=path, solid=True, mode="binormal", binormal=[0, 1, 0])
        params.update(extra)
        r = self.run(OP, **params)
        return r, (self.doc.getObject(r.created[0].identifier) if r.succeeded and r.created else None)

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


def summary(obj):
    if obj is None:
        return None
    s = obj.Shape
    return (bool(s.isValid()), len(s.Solids), round(s.Volume, 6), len(s.Faces))


def same(a, b):
    return a is not None and b is not None and a[:2] == (True, 1) and a[1:2] == b[1:2] and a[3] == b[3] \
        and abs(a[2] - b[2]) <= 1e-9 * max(1.0, abs(b[2])) and b[0]


def report_of(result):
    found = [a.payload for a in result.artifacts if a.kind == "sweep_laws"]
    return found[0] if found else {}


# ------------------------------------------------------------------ BUG-2470


def bug2470():
    print("\n[BUG-2470] an identity scale table keeps the law feature", flush=True)
    se = Session("Law2470")
    try:
        se.profile("Pi")
        pi_path = se.path("Ppi")
        r, ident = se.sweep("Ident", "Pi", pi_path, scale=[[0, 1], [0.5, 1], [1, 1]])
        check("identity table builds (%s)" % (r.message or "ok"), ident is not None)
        props = ident is not None and list(getattr(ident, "ScaleS", [])) == [0.0, 0.5, 1.0] \
            and list(getattr(ident, "Scale", [])) == [1.0, 1.0, 1.0]
        check("the object keeps ScaleS / Scale (%s / %s)" % (
            list(getattr(ident, "ScaleS", [])) if ident else None, list(getattr(ident, "Scale", [])) if ident else None),
            props)
        se.profile("Pp")
        r, plain = se.sweep("Plain", "Pp", se.path("Pp_path"))
        se.profile("Pd")
        r, direct = se.sweep("Direct", "Pd", se.path("Pd_path"), scale=[[0, 1], [0.5, 0.8], [1, 1]])
        check("identity table gives the plain sweep (%s vs %s)" % (summary(ident), summary(plain)),
              same(summary(ident), summary(plain)))
        se.profile("Pt")
        r, tw = se.sweep("TwId", "Pt", se.path("Pt_path"), twist=[[0, Quantity(0.0, "deg")], [1, Quantity(0.0, "deg")]])
        check("identity twist table keeps TwistS / Twist (%s)" % (list(getattr(tw, "Twist", [])) if tw else r.message),
              tw is not None and list(tw.TwistS) == [0.0, 1.0] and list(tw.Twist) == [0.0, 0.0])
        r1 = se.run("PARAM.REGISTER", name="k1", dimension="scalar", value=ratio(1.0))
        r2 = se.run("PARAM.BIND.PROPERTY", parameter="k1", object="Ident", property="Scale[1]")
        check("PARAM.BIND.PROPERTY Scale[1] on the identity sweep (%s; %s)" % (r1.message or "ok", r2.message or "ok"),
              r1.succeeded and r2.succeeded)
        r3 = se.run("PARAM.SET", parameter="k1", value=ratio(0.8), rebuild=True)
        check("PARAM.SET 0.8 gives the shape of the 0.8 table created directly (%s vs %s; %s)"
              % (summary(ident), summary(direct), r3.message or "ok"),
              r3.succeeded and same(summary(ident), summary(direct)))
        r4 = se.run("PARAM.SET", parameter="k1", value=ratio(1.0), rebuild=True)
        check("PARAM.SET back to 1 gives the plain sweep (%s vs %s)" % (summary(ident), summary(plain)),
              r4.succeeded and same(summary(ident), summary(plain)))
        save_to_document(se.doc, se.regions)
        history.save_to_document(se.facade)
        path = str(Path(tempfile.mkdtemp(prefix="bug2470_")) / "law2470.FCStd")
        se.doc.saveAs(path)
        se.close()
        doc2 = FoamApp.openDocument(path)
        graph, journal = history.load_from_document(doc2)
        se2 = Session("", doc=doc2, regions=load_from_document(doc2), graph=graph, journal=journal)
        r5 = se2.run("PARAM.SET", parameter="k1", value=ratio(0.8), rebuild=True)
        ident2, direct2 = doc2.getObject("Ident"), doc2.getObject("Direct")
        check("after reopen the binding still drives the shape (%s vs %s; %s)"
              % (summary(ident2), summary(direct2), r5.message or "ok"),
              r5.succeeded and same(summary(ident2), summary(direct2)))
        se = se2
    finally:
        se.close()


# ------------------------------------------------------------------ BUG-2471


def bug2471():
    print("\n[BUG-2471] the waist law builds at the default tolerance", flush=True)
    se = Session("Law2471")
    try:
        cases = (("w1 curve [1, 0.5, 1] default tol", SPLINE, [[0, 1], [0.5, 0.5], [1, 1]], None, True),
                 ("straight [1, 0.5, 1]", ((0, 0, 0), (100, 0, 0)), [[0, 1], [0.5, 0.5], [1, 1]], None, False),
                 ("curve [1, 0.8, 1]", SPLINE, [[0, 1], [0.5, 0.8], [1, 1]], None, True),
                 ("curve [1, 0.5, 1] tol 0.001", SPLINE, [[0, 1], [0.5, 0.5], [1, 1]], 0.001, True),
                 ("curve [1, 0.2, 1] sharper waist", SPLINE, [[0, 1], [0.5, 0.2], [1, 1]], None, True))
        for i, (label, points, table, tol, curved) in enumerate(cases):
            prof = se.profile("W%d" % i)
            if curved:
                pth = se.path("WP%d" % i, points)
                extra = dict(mode="binormal", binormal=[0, 1, 0])
            else:
                line = se.doc.addObject("Part::Feature", "WL%d" % i)
                line.Shape = Part.makePolygon([V(*points[0]), V(*points[1])])
                pth = line.Name
                extra = dict(mode="binormal", binormal=[0, 1, 0])
            if tol is not None:
                extra["tolerance"] = mm(tol)
            t0 = time.time()
            r, obj = se.sweep("WS%d" % i, prof, pth, scale=table, **extra)
            dt = time.time() - t0
            rep = report_of(r)
            ok = obj is not None and obj.Shape.isValid() and len(obj.Shape.Solids) == 1
            want = tol if tol is not None else sweep_laws.DEFAULT_TOLERANCE_MM
            check("%s: one valid solid, %s stations, deviation %.5f mm <= %g mm, %d rounds, %.1f s (%s)"
                  % (label, rep.get("stations"), rep.get("max_deviation_mm", -1.0), want, rep.get("rounds", -1),
                     dt, r.message or "ok"),
                  ok and rep.get("max_deviation_mm", 1e9) <= want)
    finally:
        se.close()


# ------------------------------------------------------------------ BUG-2472


def _frame_at(obj, s_target):
    """(s, R, c) of the pool station nearest s_target, from the sweep's own (stock pipe) frames."""
    inp = sweep_laws.SweepFeature.inputs(obj)
    prof = sweep_laws.profile_wire(inp["profiles"][0]) if inp["profiles"][0].Faces else \
        sweep_laws.as_wire(inp["profiles"][0])
    pool, start = sweep_laws._stations(inp["spine"], prof, inp["mode"], inp["binormal"], inp["auxiliary"])
    return min(pool, key=lambda st: abs(st[0] - s_target)), start


def section_size(obj, profile_shape, s_target):
    """(s, width along the moved local X, height along the moved local Y) of the solid's section in the plane
    of the profile carried to the station nearest s_target."""
    import numpy as np  # noqa: PLC0415

    (s, r, c), start = _frame_at(obj, s_target)
    ax, ay = sweep_laws.profile_axes(profile_shape)
    n0 = ax.cross(ay)
    p = V(*(r @ [start.x, start.y, start.z] + c))
    ux, uy, n = (V(*(r @ np.array([v.x, v.y, v.z]))) for v in (ax, ay, n0))
    wires = obj.Shape.slice(n, n.dot(p))
    if not wires:  # the plane of an end cap: the cap's own outline
        wires = [f.OuterWire for f in obj.Shape.Faces
                 if f.Surface.TypeId == "Part::GeomPlane" and f.distToShape(Part.Vertex(p))[0] < 1e-6]
    pts = [q for w in wires for q in w.discretize(Number=720)]
    if not pts:
        return s, -1.0, -1.0
    xs = [(q - p).dot(ux) for q in pts]
    ys = [(q - p).dot(uy) for q in pts]
    return s, max(xs) - min(xs), max(ys) - min(ys)


def bug2472():
    print("\n[BUG-2472] a scale law per profile axis", flush=True)
    se = Session("Law2472")
    try:
        table = [[0, 1, 1], [0.5, 0.5, 1.5], [1, 1, 1]]
        se.profile("E1", "ellipse")
        t0 = time.time()
        r, obj = se.sweep("Axes", "E1", se.path("EP1"), scale=table)
        rep = report_of(r)
        ok = obj is not None and obj.Shape.isValid() and len(obj.Shape.Solids) == 1
        check("ellipse 40 x 20, kx 1-0.5-1, ky 1-1.5-1: one valid solid, %s stations, deviation %.5f mm, %.1f s (%s)"
              % (rep.get("stations"), rep.get("max_deviation_mm", -1.0), time.time() - t0, r.message or "ok"), ok)
        if not ok:
            return
        check("stored as ScaleS %s, ScaleX %s, ScaleY %s, Scale %s" % (
            list(obj.ScaleS), list(obj.ScaleX), list(obj.ScaleY), list(obj.Scale)),
            list(obj.ScaleS) == [0.0, 0.5, 1.0] and list(obj.ScaleX) == [1.0, 0.5, 1.0]
            and list(obj.ScaleY) == [1.0, 1.5, 1.0] and list(obj.Scale) == [])
        prof = se.doc.getObject("E1").Shape
        tol = sweep_laws.DEFAULT_TOLERANCE_MM
        xs = [(a, b) for a, b, _ in table]
        ys = [(a, c) for a, _, c in table]

        def sizes(label, xtab, ytab):
            for st in (0.0, 0.5, 1.0):
                s, w, h = section_size(obj, prof, st)
                ew, eh = 40.0 * sweep_laws.evaluate(xtab, s), 20.0 * sweep_laws.evaluate(ytab, s)
                check("%s s=%.4f: width %.4f (law %.4f), height %.4f (law %.4f), within %g mm"
                      % (label, s, w, ew, h, eh, 2 * tol),
                      abs(w - ew) <= 2 * tol and abs(h - eh) <= 2 * tol)

        sizes("axes", xs, ys)
        rx = se.run("PARAM.REGISTER", name="kx1", dimension="scalar", value=ratio(0.5))
        ry = se.run("PARAM.REGISTER", name="ky1", dimension="scalar", value=ratio(1.5))
        bx = se.run("PARAM.BIND.PROPERTY", parameter="kx1", object="Axes", property="ScaleX[1]")
        by = se.run("PARAM.BIND.PROPERTY", parameter="ky1", object="Axes", property="ScaleY[1]")
        check("ScaleX[1] and ScaleY[1] bind (%s; %s)" % (bx.message or "ok", by.message or "ok"),
              rx.succeeded and ry.succeeded and bx.succeeded and by.succeeded)
        s1 = se.run("PARAM.SET", parameter="kx1", value=ratio(0.7), rebuild=True)
        s2 = se.run("PARAM.SET", parameter="ky1", value=ratio(1.2), rebuild=True)
        check("PARAM.SET kx1 0.7, ky1 1.2 rebuild (%s; %s); ScaleX %s ScaleY %s"
              % (s1.message or "ok", s2.message or "ok", list(obj.ScaleX), list(obj.ScaleY)),
              s1.succeeded and s2.succeeded and list(obj.ScaleX) == [1.0, 0.7, 1.0]
              and list(obj.ScaleY) == [1.0, 1.2, 1.0] and obj.Shape.isValid())
        sizes("after PARAM.SET", [(0, 1), (0.5, 0.7), (1, 1)], [(0, 1), (0.5, 1.2), (1, 1)])

        # [s, k] rows: the uniform law is the per-axis law with kx = ky (and the code path is unchanged)
        se.profile("E2", "ellipse")
        r_u, uni = se.sweep("Uni", "E2", se.path("EP2"), scale=[[0, 1], [0.5, 0.6], [1, 1]])
        se.profile("E3", "ellipse")
        r_a, both = se.sweep("Both", "E3", se.path("EP3"), scale=[[0, 1, 1], [0.5, 0.6, 0.6], [1, 1, 1]])
        check("[s, k] and [s, k, k] give the same solid (%s vs %s)" % (summary(uni), summary(both)),
              summary(uni) is not None and summary(both) is not None and summary(uni)[:2] == (True, 1)
              and summary(uni)[3] == summary(both)[3] and abs(summary(uni)[2] - summary(both)[2]) <= 1e-6 * summary(uni)[2])
        check("[s, k] rows store Scale only (ScaleX %s, ScaleY %s)" % (list(uni.ScaleX), list(uni.ScaleY)),
              uni is not None and list(uni.Scale) == [1.0, 0.6, 1.0] and list(uni.ScaleX) == [] and list(uni.ScaleY) == [])

        for bad, want in (([[0, 1, 1], [1, 1]], "same number"), ([[0, 1, 1], [1, 0, 1]], "positive"),
                          ([[0, 1, 1, 1], [1, 1, 1, 1]], "lists of 3 numbers")):
            se.profile("Eb", "ellipse") if se.doc.getObject("Eb") is None else None
            before = len(se.doc.Objects)
            rb = se.run(OP, name="Bad", profile="Eb", path="EP1", mode="binormal", binormal=[0, 1, 0], scale=bad)
            check("refused %r: %s" % (bad, rb.message), not rb.succeeded and want in (rb.message or "")
                  and len(se.doc.Objects) == before)
        rt = se.run(OP, name="BadTwist", profile="Eb", path="EP1", mode="binormal", binormal=[0, 1, 0],
                    twist=[[0, 0, 0], [1, 10, 10]])
        check("a twist table keeps [s, angle] rows: %s" % rt.message, not rt.succeeded and "twist" in (rt.message or ""))

        # the twist turns the profile's axes: stretched in the profile's own frame, then turned
        se.profile("E5", "ellipse")
        line = se.doc.addObject("Part::Feature", "Line5")
        line.Shape = Part.makePolygon([V(0, 0, 0), V(100, 0, 0)])
        r5, tw5 = se.sweep("AxesTwist", "E5", "Line5", scale=[[0, 1, 1], [1, 0.5, 2]],
                           twist=Quantity(90.0, "deg"))
        ok5 = tw5 is not None and tw5.Shape.isValid() and len(tw5.Shape.Solids) == 1
        if ok5:
            ax, ay = sweep_laws.profile_axes(se.doc.getObject("E5").Shape)
            turn = FoamApp.Rotation(V(1, 0, 0), 90.0)
            ux, uy = turn.multVec(ax), turn.multVec(ay)
            cap = [f for f in tw5.Shape.Faces if f.Surface.TypeId == "Part::GeomPlane"
                   and abs(f.CenterOfMass.x - 100.0) < 1e-6][0]
            pts = cap.OuterWire.discretize(Number=720)
            w = max(q.dot(ux) for q in pts) - min(q.dot(ux) for q in pts)
            h = max(q.dot(uy) for q in pts) - min(q.dot(uy) for q in pts)
        check("kx 0.5, ky 2 with a 90 deg twist on a straight path: the end section is 20 along the turned X "
              "and 40 along the turned Y (%s; %s)" % ("%.4f x %.4f" % (w, h) if ok5 else "-", r5.message or "ok"),
              ok5 and abs(w - 20.0) <= 2 * tol and abs(h - 40.0) <= 2 * tol)

        # the change set carries the new properties (2D's BUG-2458 gate)
        try:
            from changeset_canon import WriteWatch  # noqa: PLC0415
        except Exception as exc:  # noqa: BLE001
            check("change-set watch available (%s)" % exc, False)
        else:
            se.profile("E4", "ellipse")
            pth = se.path("EP4")
            with WriteWatch(se.doc) as watch:
                r4, axes4 = se.sweep("Axes4", "E4", pth, scale=table)
                axes4.ScaleX = [1.0, 0.6, 1.0]
                axes4.ScaleY = list(axes4.ScaleY)
            dropped = [d for d in watch.dropped() if d.startswith("Axes4.")]
            check("every Axes4 property written reaches the change set (dropped: %s)" % (dropped or "none"),
                  r4.succeeded and not dropped)

        path = str(Path(tempfile.mkdtemp(prefix="bug2472_")) / "law2472.FCStd")
        save_to_document(se.doc, se.regions)
        history.save_to_document(se.facade)
        se.doc.saveAs(path)
        vol = obj.Shape.Volume
        se.close()
        doc2 = FoamApp.openDocument(path)
        graph, journal = history.load_from_document(doc2)
        se = Session("", doc=doc2, regions=load_from_document(doc2), graph=graph, journal=journal)
        o2 = doc2.getObject("Axes")
        o2.touch()
        doc2.recompute()
        check("after reopen ScaleX %s ScaleY %s, recompute gives the same volume (%.4f vs %.4f)"
              % (list(o2.ScaleX), list(o2.ScaleY), o2.Shape.Volume, vol),
              list(o2.ScaleX) == [1.0, 0.7, 1.0] and list(o2.ScaleY) == [1.0, 1.2, 1.0]
              and abs(o2.Shape.Volume - vol) <= 1e-9 * vol)
        s3 = se.run("PARAM.SET", parameter="ky1", value=ratio(1.5), rebuild=True)
        check("after reopen ky1 still drives ScaleY[1] (%s; ScaleY %s)" % (s3.message or "ok", list(o2.ScaleY)),
              s3.succeeded and list(o2.ScaleY) == [1.0, 1.5, 1.0])
    finally:
        se.close()


_start = time.time()
for _part in (bug2470, bug2471, bug2472):
    try:
        _part()
    except Exception as _exc:  # noqa: BLE001 - one part failing must not hide the others
        import traceback

        traceback.print_exc()
        check("%s ran without exception (%s: %s)" % (_part.__name__, type(_exc).__name__, _exc), False)
print("sweep_scale_law_check: %d pass / %d fail (%.1f s)" % (passed, failed, time.time() - _start), flush=True)
