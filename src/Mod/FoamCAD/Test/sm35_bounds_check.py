# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-35 native check: CAD.MEASURE and document_inspect report the loose and
the tight bounding box, and on spline bodies they differ.

Run with FoamCADCmd (headless). `P911` optionally names a saved 911 benchmark
document whose BODY_OML_Lower box is compared, loose against tight.
"""
from __future__ import annotations

import math
import os
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.inspection import inspect_document  # noqa: E402
from foamcad.cad import register_all  # noqa: E402
from foamcad.cad.handlers import optimal_bounds, world_bounds  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_BENCHMARK = Path(r"N:\FoamCAD\Plan\artifacts\porsche911-benchmark-20260930\output")
_failures: list[str] = []
_passes = [0]
_counter = [0]


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if condition:
        _passes[0] += 1
    else:
        _failures.append(description)
    return condition


def _run_measure(facade, graph, **params):
    _counter[0] += 1
    return facade.execute(Command(command_id="CAD.MEASURE", actor=Actor.USER, source=Source.GUI,
                                  expected_revision=graph.head, idempotency_key=f"sm35-{_counter[0]}",
                                  params=params))


def _payload(result):
    return result.artifacts[0].payload if result.succeeded and result.artifacts else None


def _six(b):
    """(xmin, ymin, zmin, xmax, ymax, zmax) of a FoamCAD BoundBox, an inspect bbox or a MEASURE box."""
    if isinstance(b, dict) and "min" in b:
        return list(b["min"]) + list(b["max"])
    if isinstance(b, dict):
        return [b["xmin"], b["ymin"], b["zmin"], b["xmax"], b["ymax"], b["zmax"]]
    return [b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax]


def _diff(a, b):
    return max(abs(x - y) for x, y in zip(a, b))


def _gap(loose, tight):
    """Largest amount by which the loose box sticks out past the tight one (mm)."""
    return max(max(t - l for l, t in zip(loose[:3], tight[:3])), max(l - t for l, t in zip(loose[3:], tight[3:])))


def _inside(loose, tight):
    """Largest amount by which a side of the loose box lies inside the tight one (mm)."""
    return max(max(l - t for l, t in zip(loose[:3], tight[:3])), max(t - l for l, t in zip(loose[3:], tight[3:])))


def _edge_reference(shape, n=4000):
    """Box of points sampled densely along every edge -- exact for an extruded
    profile, whose extreme points all lie on its edges."""
    pts = [p for edge in shape.Edges for p in edge.discretize(n)]
    return [min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts),
            max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)]


def _body_checks(facade, graph, doc, name, expected, label, tol, differ=True):
    props = _payload(_run_measure(facade, graph, target=name))
    if not check(props is not None, f"{label}: CAD.MEASURE succeeds"):
        return
    tight, loose = _six(props["bounding_box_mm"]), _six(props["bounding_box_loose_mm"])
    print(f"     -> tight     {[round(v, 4) for v in tight]}")
    print(f"     -> loose     {[round(v, 4) for v in loose]}  (sticks out {_gap(loose, tight):.4f} mm)")
    print(f"     -> reference {[round(v, 4) for v in expected]}")
    check(props["bounding_box_kind"] == "tight", f"{label}: bounding_box_kind is 'tight'")
    check(_diff(tight, expected) <= tol, f"{label}: tight box matches the reference within {tol} mm")
    # Every side, not the largest stick-out: BUG-191's meshed box passed that
    # with xmin 0.005 mm inside the tight one.
    check(_inside(loose, tight) <= 1e-6, f"{label}: loose box encloses the tight one ({_inside(loose, tight):.6f} mm inside)")
    if differ:
        check(_gap(loose, tight) > 0.1, f"{label}: loose and tight differ measurably (> 0.1 mm)")
    else:
        print(f"     -> analytic surface: OCCT's loose box is already exact here ({_gap(loose, tight):.6f} mm)")
    geometry = next(o for o in inspect_document(doc)["objects"] if o["id"] == name)["geometry"]
    check(_diff(_six(geometry["bbox_tight"]), tight) < 1e-5,
          f"{label}: document_inspect bbox_tight equals CAD.MEASURE's tight box")
    check(_diff(_six(geometry["bbox"]), loose) < 1e-5, f"{label}: document_inspect bbox (unchanged key) is the loose box")
    # BUG-4268: the camera box reads a mesh the shape carries (grown by its deflection), not the exact box: it
    # encloses the tight box and sticks out past it by at most 1% of its diagonal
    framed = world_bounds(doc, [name])
    diagonal = sum((tight[3 + i] - tight[i]) ** 2 for i in range(3)) ** 0.5
    check(_inside(framed, tight) <= 1e-6 and _gap(framed, tight) <= 0.01 * diagonal,
          f"{label}: view_capture fit_target box frames the tight box ({_gap(framed, tight):.4f} mm out)")


def _car(path):
    if not os.path.exists(path):
        check(False, "the model file is there: %s is missing, nothing was measured (BUG-4452)" % path)
        return
    print(f"     -> {path}")
    car = FoamApp.openDocument(path)
    try:
        objs = [o for o in car.Objects if o.Name == "BODY_OML_Lower" or o.Label == "BODY_OML_Lower"]
        if not check(bool(objs), "BODY_OML_Lower exists"):
            return
        shape = objs[0].Shape
        loose, tight = shape.BoundBox, shape.optimalBoundingBox(False, False)
        show = lambda b: [round(v, 3) for v in _six(b)]  # noqa: E731
        print(f"     -> loose {show(loose)} X length {loose.XLength:.3f}")
        print(f"     -> tight {show(tight)} X length {tight.XLength:.3f}")
        shape.tessellate(1.0)  # what a GUI display mesh gives the pre-BUG-040 default
        print(f"     -> default optimalBoundingBox() over a 1 mm display mesh: {show(shape.optimalBoundingBox())}")
    finally:
        FoamApp.closeDocument(car.Name)


def main() -> int:
    print("=" * 72)
    print("SM-35 loose vs tight bounding boxes")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)
    doc = FoamApp.newDocument("sm35")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_all(facade)

    radius, height, angle = 10.0, 50.0, math.radians(30)
    axis = (0.0, -math.sin(angle), math.cos(angle))
    expected = [min(0, height * a) - radius * math.sqrt(1 - a * a) for a in axis] + \
               [max(0, height * a) + radius * math.sqrt(1 - a * a) for a in axis]
    placement = FoamApp.Placement(FoamApp.Vector(), FoamApp.Rotation(FoamApp.Vector(1, 0, 0), 30))

    print("[1] Analytic cylinder r=10 h=50 rotated 30 deg about X")
    cylinder = doc.addObject("Part::Feature", "Cyl")
    cylinder.Shape = Part.makeCylinder(radius, height)
    cylinder.Placement = placement
    doc.recompute()
    _body_checks(facade, graph, doc, "Cyl", expected, "rotated cylinder", 1e-3, differ=False)

    print("[2] The same rotated cylinder as a B-spline (NURBS) body")
    nurbs = doc.addObject("Part::Feature", "CylNurbs")
    nurbs.Shape = Part.makeCylinder(radius, height).toNurbs()
    nurbs.Placement = placement
    doc.recompute()
    _body_checks(facade, graph, doc, "CylNurbs", expected, "rotated NURBS cylinder", 1e-3)

    print("[3] B-spline body: periodic interpolated profile, extruded along (5, 3, 40)")
    points = [FoamApp.Vector(60 * math.cos(t) + 18 * math.cos(3 * t), 35 * math.sin(t) + 12 * math.sin(4 * t), 0)
              for t in (2 * math.pi * k / 9 for k in range(9))]
    curve = Part.BSplineCurve()
    curve.interpolate(points, PeriodicFlag=True)
    spline = doc.addObject("Part::Feature", "Spline")
    spline.Shape = Part.Face(Part.Wire(curve.toShape())).extrude(FoamApp.Vector(5, 3, 40))
    doc.recompute()
    _body_checks(facade, graph, doc, "Spline", _edge_reference(spline.Shape), "B-spline body", 0.01)

    print("[3b] BUG-191: the same body after a display mesh is put on its faces")
    spline.Shape.tessellate(0.5)  # what the GUI view provider does; the faces are shared
    _body_checks(facade, graph, doc, "Spline", _edge_reference(spline.Shape), "meshed B-spline body", 0.01)

    print("[4] CAD.MEASURE without distance drops all three box keys")
    result = _run_measure(facade, graph, target="Spline", quantities=["area"])
    props = _payload(result) or {}
    print(f"     -> succeeded={result.succeeded} keys={sorted(props)}")
    check(result.succeeded and not {"bounding_box_mm", "bounding_box_kind", "bounding_box_loose_mm"} & set(props),
          "an area-only measure carries no box keys")

    print("[5] document_inspect cost with 60 links to the spline body (tight box per link)")
    for k in range(60):
        link = doc.addObject("App::Link", f"L{k}")
        link.LinkedObject = spline
        link.Placement = FoamApp.Placement(FoamApp.Vector(150 * k, 0, 0),
                                           FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 7 * k))
    doc.recompute()
    started = time.perf_counter()
    report = inspect_document(doc)
    first = time.perf_counter() - started
    started = time.perf_counter()
    inspect_document(doc)
    again = time.perf_counter() - started
    print(f"     -> first inspect {first * 1000:.0f} ms, repeat {again * 1000:.0f} ms")
    reported = _six(next(o for o in report["objects"] if o["id"] == "L5")["geometry"]["bbox_tight"])
    own = _six(optimal_bounds(doc.getObject("L5").Shape))
    print(f"     -> L5 bbox_tight {[round(v, 3) for v in reported]}; its own shape {[round(v, 3) for v in own]}")
    check(_diff(reported, own) < 1e-5, "a moved, rotated link reports its own tight box")
    check(first < 10.0, "first inspect with 60 links stays under 10 s")

    print("[6] 911 benchmark BODY_OML_Lower: loose vs tight")
    paths = [os.environ["P911"]] if "P911" in os.environ else [
        str(_BENCHMARK / "P911_prestyle.FCStd"), str(_BENCHMARK / "P911.FCStd")]
    for path in paths:
        _car(path)

    FoamApp.closeDocument(doc.Name)
    print("=" * 72)
    print(f"{_passes[0]} passed, {len(_failures)} failed")
    for failure in _failures:
        print(f"  FAILED: {failure}")
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
