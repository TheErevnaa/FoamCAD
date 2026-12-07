"""Headless native check: CAD.LOFT normalize (SM-06).

Six closed sections with mixed layouts -- 33-line polygons, a two-edge lens,
a circle, a polygon drawn clockwise -- are lofted with
``normalize={"tolerance": 0.05 mm}`` and the check confirms:

- every loft section is a NormalizedSection of one B-spline edge, with one
  pole count and one knot vector (so the loft merges no knots), a reported
  deviation within the tolerance, the clockwise
  section reversed, and every seam on the same side;
- the sketches are untouched and the loft is a valid solid;
- a source edit re-normalizes; an edit the shared pole count cannot follow
  within the tolerance rolls back naming the normalized section;
- bad requests (no tolerance, open with closed) are refused;
- all-B-spline sections are kept exact (poles 0, deviation 0);
- a saved and reopened document still recomputes the normalized sections;
- ``target`` re-lofts an existing loft over its own sections in place: the
  loft keeps its name and its consumer, the consumer recomputes, and a target
  that is not a loft, extra settings, no normalize, or a second pass are refused;
  two re-lofts in one CAD.BATCH defer to one rebuild; a one-edge section keeps
  its own start (BUG-131).
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
TOL = 0.05


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def lines(pts):
    return [dict(geometry="line", start=[mm(a[0]), mm(a[1])], end=[mm(b[0]), mm(b[1])])
            for a, b in zip(pts, pts[1:] + pts[:1])]


def polygon(chord, clockwise=False, n=33):
    pts = [(chord * 0.5 * math.cos(2 * math.pi * k / n), chord * 0.2 * math.sin(2 * math.pi * k / n))
           for k in range(n)]
    return lines(pts[::-1] if clockwise else pts)


def lens(chord):
    h = chord * 0.5
    return [dict(geometry="bspline", points=[[mm(-h), mm(0)], [mm(0), mm(chord * 0.2)], [mm(h), mm(0)]]),
            dict(geometry="line", start=[mm(h), mm(0)], end=[mm(-h), mm(0)])]


def closed_spline(chord):
    pts = [(chord * 0.5 * math.cos(2 * math.pi * k / 8), chord * 0.2 * math.sin(2 * math.pi * k / 8))
           for k in range(8)]
    return [dict(geometry="bspline", closed=True, points=[[mm(x), mm(y)] for x, y in pts])]


def session(name):
    doc = FoamApp.newDocument(name)
    graph = RevisionGraph()
    facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return doc, graph, run


def sketches(run, layouts):
    names = []
    for i, items in enumerate(layouts):
        result = run("CAD.SKETCH.CREATE", name=f"Sec{i}", plane="XY", position=[mm(0), mm(0), mm(12 * i)])
        sketch = result.created[0].identifier
        for item in items:
            r = run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sketch, **item)
            if not r.succeeded:
                raise RuntimeError(r.message)
        names.append(sketch)
    return names


MIXED = [polygon(30), lens(28), polygon(26, clockwise=True), polygon(24),
         [dict(geometry="circle", center=[mm(0), mm(0)], radius=mm(10))], polygon(22)]


def main():
    doc, graph, run = session("Normalize")
    try:
        names = sketches(run, MIXED)
        edges_before = [len(doc.getObject(n).Shape.Edges) for n in names]

        refused = run("CAD.LOFT", sections=names, solid=True, normalize={"poles": 24})
        check("normalize without a tolerance is refused (%s)" % refused.message,
              not refused.succeeded and "tolerance" in refused.message)

        start = time.perf_counter()
        result = run("CAD.LOFT", sections=names, solid=True, name="Body", normalize={"tolerance": mm(TOL)})
        took = time.perf_counter() - start
        check("normalized loft commits (%s)" % (result.message or "ok"), result.succeeded)
        loft = doc.getObject(result.created[0].identifier)
        sections = list(loft.Sections)
        check("loft is a valid solid", loft.Shape.isValid() and len(loft.Shape.Solids) == 1)
        check("every loft section is a normalized section of one B-spline edge",
              all(s.TypeId == "Part::FeaturePython" and len(s.Shape.Edges) == 1
                  and type(s.Shape.Edges[0].Curve).__name__ == "BSplineCurve" for s in sections))
        check("the sources are the sketches, in order", [s.Source.Name for s in sections] == names)
        check("one pole count for every section (%s)" % {s.Poles for s in sections},
              len({s.Poles for s in sections}) == 1 and sections[0].Poles > 0)
        knots = {tuple(round(k, 9) for k in s.Shape.Edges[0].Curve.getKnots()) for s in sections}
        check("one knot vector for every section (%d distinct)" % len(knots), len(knots) == 1)
        faces = [f for f in loft.Shape.Faces if type(f.Surface).__name__ == "BSplineSurface"]
        check("the loft surface needed no knot merging (%s poles across, %d per section)"
              % ([f.Surface.NbUPoles for f in faces], sections[0].Poles),
              faces and all(f.Surface.NbUPoles <= sections[0].Poles + 3 for f in faces))
        report = [a.payload for a in result.artifacts if a.kind == "loft_normalization"]
        check("a loft_normalization report is returned", len(report) == 1)
        report = report[0] if report else {"sections": []}
        print("  report: %s" % report, flush=True)
        check("every reported deviation is within the tolerance",
              report["sections"] and all(0 <= s["max_deviation_mm"] <= TOL for s in report["sections"]))
        check("the report keeps the source edge counts", [s["edges_in"] for s in report["sections"]] == edges_before)
        # The lens runs left to right over its top: clockwise, like the reversed polygon.
        check("only the clockwise sections were reversed (%s)" % [s.Reversed for s in sections],
              [s.Reversed for s in sections] == [False, True, True, False, False, False])
        starts = [s.Shape.Edges[0].valueAt(s.Shape.Edges[0].FirstParameter) for s in sections]
        check("every seam starts on the same side (%s)" % [(round(p.x, 2), round(p.y, 2)) for p in starts],
              all(p.x > 0 and abs(p.y) < 0.5 * abs(p.x) for p in starts))
        check("the sketches are untouched",
              [len(doc.getObject(n).Shape.Edges) for n in names] == edges_before)
        print("  normalized loft: %.2fs" % took, flush=True)

        # A source edit re-normalizes.
        # the lens's two edges; its spline's poles and knots (construction, BUG-3345) sit between them
        lens_sketch = doc.getObject(names[1])
        edges = [i for i, g in enumerate(lens_sketch.Geometry)
                 if not lens_sketch.getConstruction(i) and g.TypeId != "Part::GeomPoint"]
        check("the lens sketch has its two edges (%s)" % edges, len(edges) == 2)
        result = run("CAD.SKETCH.GEOMETRY.REPLACE", sketch=names[1], geometry=edges, items=lens(20))
        check("a source edit commits (%s)" % (result.message or "ok"), result.succeeded)
        width = sections[1].Shape.BoundBox.XLength
        check("the normalized section followed the edit (width %.3f)" % width, abs(width - 20) < 0.2)
        check("loft still a valid solid after the edit", loft.Shape.isValid() and len(loft.Shape.Solids) == 1)

        # An edit the shared pole count cannot follow within the tolerance rolls back.
        head = graph.head
        square = lines([(-12, -12), (12, -12), (12, 12), (-12, 12)])
        result = run("CAD.SKETCH.GEOMETRY.REPLACE", sketch=names[3], geometry=list(range(33)), items=square)
        found = [f for a in result.artifacts if a.kind == "rollback_diagnostics" for f in a.payload["findings"]]
        check("an over-tolerance edit rolls back (%s)" % result.status.value,
              not result.succeeded and graph.head == head)
        check("the finding names the normalized section and the tolerance (%s)" % found,
              any(f["object"] == sections[3].Name and "tolerance" in f["native_error"] for f in found))
        check("the sketch is back to 33 edges", len(doc.getObject(names[3]).Shape.Edges) == 33)

        # Persistence.
        loft_name = loft.Name
        path = os.path.join(tempfile.mkdtemp(), "normalize.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        for s in doc.Objects:
            if s.Name.endswith("_Normalized"):
                s.touch()
        doc.recompute()
        reopened = [o for o in doc.Objects if o.Name.endswith("_Normalized")]
        check("reopened: the normalized sections recompute",
              len(reopened) == 6 and all("Invalid" not in o.State and len(o.Shape.Edges) == 1 for o in reopened))
        check("reopened: the loft is a valid solid",
              doc.getObject(loft_name).Shape.isValid() and len(doc.getObject(loft_name).Shape.Solids) == 1)
    finally:
        FoamApp.closeDocument(doc.Name)

    # Mixed open and closed sections are refused.
    doc, graph, run = session("OpenClosed")
    try:
        names = sketches(run, [polygon(20), [dict(geometry="line", start=[mm(-5), mm(0)], end=[mm(5), mm(0)])]])
        result = run("CAD.LOFT", sections=names, solid=False, normalize={"tolerance": mm(TOL)})
        check("open with closed sections is refused (%s)" % result.message,
              not result.succeeded and ("all closed or all open" in result.message
                                        or "mix closed and open" in result.message))  # PLAN-022 R1 pre-check wording
    finally:
        FoamApp.closeDocument(doc.Name)

    # All single B-spline sections stay exact.
    doc, graph, run = session("Exact")
    try:
        names = sketches(run, [closed_spline(30), closed_spline(26), closed_spline(22)])
        result = run("CAD.LOFT", sections=names, solid=True, normalize={"tolerance": mm(TOL)})
        check("exact normalized loft commits (%s)" % (result.message or "ok"), result.succeeded)
        report = [a.payload for a in result.artifacts if a.kind == "loft_normalization"]
        check("exact mode: poles 0, deviation 0 (%s)" % report,
              report and report[0]["mode"] == "exact"
              and all(s["max_deviation_mm"] == 0 for s in report[0]["sections"]))
        loft = doc.getObject(result.created[0].identifier) if result.succeeded else None
        check("exact loft is a valid solid", loft is not None and loft.Shape.isValid() and loft.Shape.Solids)
    finally:
        FoamApp.closeDocument(doc.Name)

    # target: re-loft an existing loft in place; what is built on it keeps its link.
    doc, graph, run = session("Reloft")
    try:
        names = sketches(run, [polygon(30), polygon(26), polygon(22)])
        loft = doc.getObject(run("CAD.LOFT", sections=names, solid=True, name="Body").created[0].identifier)
        box = run("CAD.PRIMITIVE.CREATE", kind="box", name="Notch", length=mm(10), width=mm(10),
                  height=mm(80), position=[mm(5), mm(-10), mm(-5)]).created[0].identifier
        cut = doc.getObject(run("CAD.BOOLEAN.CUT", base=loft.Name, tool=box, name="Notched").created[0].identifier)
        volume = cut.Shape.Volume
        for label, params, needle in (
                ("a target that is not a loft", dict(target=box), "must be a loft"),
                ("sections with a target", dict(target=loft.Name, sections=names), "do not apply"),
                ("a target without normalize", dict(target=loft.Name), "needs normalize")):
            if "needs" not in needle:
                params["normalize"] = {"tolerance": mm(TOL)}
            result = run("CAD.LOFT", **params)
            check("%s is refused (%s)" % (label, result.message), not result.succeeded and needle in result.message)
        result = run("CAD.LOFT", target=loft.Name, normalize={"tolerance": mm(TOL)})
        check("re-loft in place commits (%s)" % (result.message or "ok"), result.succeeded)
        check("no new loft was created", not [o for o in doc.Objects if o.TypeId == "Part::Loft" and o is not loft])
        check("the loft is now over normalized sections of the same sketches",
              [getattr(s, "Source", None) and s.Source.Name for s in loft.Sections] == names)
        check("the loft is a valid solid", loft.Shape.isValid() and len(loft.Shape.Solids) == 1)
        check("the cut still uses the loft and recomputed (volume %.0f -> %.0f mm^3)" % (volume, cut.Shape.Volume),
              cut.Base is loft and cut.Shape.isValid() and abs(cut.Shape.Volume - volume) < 0.01 * volume
              and "Touched" not in cut.State)
        report = [a.payload for a in result.artifacts if a.kind == "loft_normalization"]
        check("a loft_normalization report is returned", len(report) == 1)
        result = run("CAD.LOFT", target=loft.Name, normalize={"tolerance": mm(TOL)})
        check("a second re-loft is refused (%s)" % result.message,
              not result.succeeded and "already lofted over normalized" in result.message)

        # Two re-lofts in one batch defer to one rebuild (an outer and inner skin only fit together).
        lofts = [run("CAD.LOFT", sections=sketches(run, [polygon(r), polygon(r - 2), polygon(r - 4)]), solid=True,
                     name="Pair%d" % i).created[0].identifier for i, r in enumerate((20, 14))]
        result = run("CAD.BATCH", steps=[{"id": "r%d" % i, "operation": "CAD.LOFT",
                                          "params": {"target": name, "normalize": {"tolerance": mm(TOL)}}}
                                         for i, name in enumerate(lofts)])
        summary = [a.payload for a in result.artifacts if a.kind == "batch"]
        check("a batch of two re-lofts commits (%s)" % (result.message or "ok"), result.succeeded)
        check("both re-lofts were deferred to one rebuild",
              summary and [s.get("deferred") for s in summary[-1]["steps"]] == [True, True])
        check("both lofts are valid solids over normalized sections",
              all(doc.getObject(n).Shape.isValid() and getattr(doc.getObject(n).Sections[0], "Source", None)
                  for n in lofts))
        reports = [a.payload for a in result.artifacts if a.kind == "loft_normalization"]
        check("each re-loft returns its normalization report (%d)" % len(reports), len(reports) == 2)

        # BUG-131: a one-edge section keeps its own start and spacing (here not the seam the
        # reference would pick), so the re-loft pairs what the sketch loft paired.
        def started_spline(chord, aspect):
            pts = [(chord * 0.5 * math.cos(2 * math.pi * k / 8), chord * aspect * math.sin(2 * math.pi * k / 8))
                   for k in (1, 2, 3, 4, 5, 6, 7, 0)]
            return [dict(geometry="bspline", closed=True, points=[[mm(x), mm(y)] for x, y in pts])]
        names = sketches(run, [started_spline(30, 0.2), started_spline(26, 0.35), started_spline(22, 0.15)])
        loft = doc.getObject(run("CAD.LOFT", sections=names, solid=True, name="Started").created[0].identifier)
        volume = loft.Shape.Volume
        result = run("CAD.LOFT", target=loft.Name, normalize={"tolerance": mm(TOL), "poles": 48})
        check("a re-loft of one-edge splines commits (%s)" % (result.message or "ok"), result.succeeded)
        moved = [(s.Shape.Edges[0].valueAt(s.Shape.Edges[0].FirstParameter)
                  - s.Source.Shape.Edges[0].valueAt(s.Source.Shape.Edges[0].FirstParameter)).Length
                 for s in loft.Sections]
        check("each one-edge section keeps its own start (moved %s mm)" % [round(m, 4) for m in moved],
              all(m < 1e-6 for m in moved))
        check("the re-loft keeps the shape (volume %.1f -> %.1f mm^3)" % (volume, loft.Shape.Volume),
              loft.Shape.isValid() and abs(loft.Shape.Volume - volume) < 0.002 * volume)
    finally:
        FoamApp.closeDocument(doc.Name)

    print("LOFT NORMALIZE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
