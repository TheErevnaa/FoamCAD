# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: curvature maps, combs and the CAD.CURVATURE grid (SM-32).

Every expected value is closed-form, not read back from the kernel:

- sphere R = 10: mean and both principal curvatures +0.1 /mm, Gaussian 0.01,
  tightest radius 10, on the grid and at every tessellation vertex;
- the same sphere as a rational B-spline face (`toNurbs`): the same values
  through the B-spline projection path;
- a spherical cavity R = 10 in a box (a reversed face): -0.1 /mm, concave;
- torus R = 20, r = 5: max principal 1/r = 0.2 everywhere; Gaussian
  cos v / (r (R + r cos v)) from +1/125 outboard to -1/75 inboard;
- `samples` outside 1..50 is refused;
- ellipse a = 20, b = 10: comb peak a/b^2 = 0.2 at the major-axis ends, the
  tooth pointing outward; least b/a^2 = 0.025;
- a line running tangentially into an arc R = 10 (G1, not G2): the comb steps
  from 0 to 0.1 at the joint, with the arc's teeth all 0.1;
- the analysis reshapes nothing and adds no object or Undo entry.

Run (FoamCADCmd does not fire __main__ by itself):
  FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import curvature_map as cm  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""),
          flush=True)


doc = FoamApp.newDocument("CurvatureMap")
doc.UndoMode = 1
facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                capabilities=CapabilityRegistry.from_csv())
register_all(facade)


def run(operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


#: object name -> shape hash right after the fixture was made.
_MADE = {}


def add(name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    _MADE[obj.Name] = obj.Shape.hashCode()
    return obj


def grid_of(obj, face, samples=8):
    result = run("CAD.CURVATURE", target=obj.Name, faces=[face], samples=samples)
    if not result.succeeded:
        return None, result.message
    payload = next(a.payload for a in result.artifacts if a.kind == "curvature_report")
    return payload["faces"][0]["grid"], payload


def near(a, b, tol):
    return a is not None and abs(a - b) <= tol


def face_index(shape, kind):
    return next(i for i, f in enumerate(shape.Faces, 1) if type(f.Surface).__name__ == kind)


def vertex_check(label, shape, index, expect, tol=1e-6):
    points = shape.Faces[index - 1].tessellate(0.2)[0]
    got = cm.vertex_values(shape, {index: points}, "mean")[index]
    known = [v for v in got if v is not None]
    worst = max(abs(v - expect) for v in known) if known else None
    # Every vertex, poles included (BUG: they were left grey; OCC has no curvature there).
    check(label, len(known) == len(points) and worst is not None and worst <= tol,
          "%d/%d vertices, worst |mean - %.3g| = %s" % (len(known), len(points), expect, worst))


def check_surfaces():
    sphere = add("Sphere", Part.makeSphere(10))
    grid, _payload = grid_of(sphere, 1)
    check("sphere grid: mean +0.1 /mm (convex positive)",
          grid and near(grid["ranges_per_mm"]["mean"][0], 0.1, 1e-9) and near(grid["ranges_per_mm"]["mean"][1], 0.1, 1e-9),
          str(grid and grid["ranges_per_mm"]))
    check("sphere grid: Gaussian 0.01, tightest radius 10",
          grid and near(grid["ranges_per_mm"]["gaussian"][1], 0.01, 1e-9) and near(grid["min_radius_mm"], 10.0, 1e-6),
          str(grid and (grid["ranges_per_mm"]["gaussian"], grid["min_radius_mm"])))
    check("sphere grid: 64 samples on 8 x 8", grid and (grid["samples_per_side"], grid["samples"]) == (8, 64),
          str(grid and grid["samples"]))
    vertex_check("sphere map: every vertex mean +0.1", sphere.Shape, 1, 0.1)

    nurbs = sphere.Shape.Faces[0].toNurbs()
    vertex_check("B-spline sphere map: every vertex mean +0.1", nurbs, 1, 0.1, tol=1e-5)
    check("B-spline sphere is a B-spline", type(nurbs.Faces[0].Surface).__name__ == "BSplineSurface",
          type(nurbs.Faces[0].Surface).__name__)

    cavity = add("Cavity", Part.makeBox(40, 40, 40, V(-20, -20, -20)).cut(Part.makeSphere(10)))
    index = face_index(cavity.Shape, "Sphere")
    grid, _payload = grid_of(cavity, index)
    check("cavity grid: mean -0.1 /mm (concave, reversed face)",
          grid and near(grid["ranges_per_mm"]["mean"][1], -0.1, 1e-9),
          "orientation %s, %s" % (cavity.Shape.Faces[index - 1].Orientation, grid and grid["ranges_per_mm"]["mean"]))
    vertex_check("cavity map: every vertex mean -0.1", cavity.Shape, index, -0.1)

    torus = add("Torus", Part.makeTorus(20, 5))
    grid, _payload = grid_of(torus, 1, samples=50)
    gauss = grid and grid["ranges_per_mm"]["gaussian"]
    check("torus grid: max principal 1/r = 0.2 everywhere",
          grid and near(grid["ranges_per_mm"]["max"][0], 0.2, 1e-9) and near(grid["ranges_per_mm"]["max"][1], 0.2, 1e-9),
          str(grid and grid["ranges_per_mm"]["max"]))
    check("torus grid: Gaussian +1/125 outboard .. -1/75 inboard (within 1%)",
          gauss and near(gauss[1], 1 / 125, 0.01 / 125) and near(gauss[0], -1 / 75, 0.01 / 75), str(gauss))
    check("torus grid: tightest radius r = 5", grid and near(grid["min_radius_mm"], 5.0, 1e-6),
          str(grid and grid["min_radius_mm"]))

    for bad in (0, 51, 2.5):
        result = run("CAD.CURVATURE", target=sphere.Name, faces=[1], samples=bad)
        check("samples=%r refused" % (bad,), not result.succeeded and "samples" in result.message,
              result.message[:100])

    values = cm.vertex_values(sphere.Shape, {1: sphere.Shape.Faces[0].tessellate(0.5)[0]}, "mean")[1]
    low, high = cm.auto_range(values)
    check("constant curvature gets a non-empty range around it", low < 0.1 < high, "[%g, %g]" % (low, high))


def check_combs():
    ellipse = Part.Ellipse(V(0, 0, 0), 20, 10).toShape()
    drawn = cm.combs([ellipse], 401)
    check("ellipse comb peak a/b^2 = 0.2", near(drawn["max_curvature"], 0.2, 1e-6), str(drawn["max_curvature"]))
    teeth = cm.edge_teeth(ellipse, 401)
    end = min(teeth, key=lambda t: (t[0] - V(20, 0, 0)).Length)
    check("tooth at the major-axis end points outward", end[2] is not None and end[2].x > 0.99,
          str(end[2]))
    check("ellipse least curvature b/a^2 = 0.025", near(min(t[1] for t in teeth), 0.025, 1e-6),
          str(min(t[1] for t in teeth)))
    scale = drawn["scale"]
    longest = max((tip - base).Length for base, tip in drawn["edges"][0])
    check("auto scale: longest tooth is %.2f of the extent" % cm.COMB_SHARE,
          near(longest, cm.COMB_SHARE * ellipse.BoundBox.DiagonalLength, 1e-6),
          "%g mm at scale %g" % (longest, scale))

    line = Part.LineSegment(V(-30, 10, 0), V(0, 10, 0)).toShape()
    arc = Part.ArcOfCircle(Part.Circle(V(0, 0, 0), V(0, 0, 1), 10), math.pi / 2, math.pi).toShape()
    tangent = abs(line.tangentAt(line.LastParameter).dot(arc.tangentAt(arc.FirstParameter)))
    joined = (line.Vertexes[1].Point - arc.Vertexes[0].Point).Length
    check("fixture: line meets arc tangentially (G1)", joined < 1e-9 and abs(tangent - 1) < 1e-9,
          "gap %g, |cos| %g" % (joined, tangent))
    line_teeth, arc_teeth = cm.edge_teeth(line, 20), cm.edge_teeth(arc, 20)
    check("G1-not-G2 joint: comb steps 0 -> 0.1 /mm",
          line_teeth[-1][1] == 0.0 and near(arc_teeth[0][1], 0.1, 1e-9),
          "%g -> %g" % (line_teeth[-1][1], arc_teeth[0][1]))
    check("arc teeth all 1/R", all(near(k, 0.1, 1e-9) for _p, k, _d in arc_teeth))
    outward = all((p - V(0, 0, 0)).dot(d) > 0 for p, _k, d in arc_teeth)
    check("arc teeth point away from the centre", outward)


def main():
    undo_before = doc.UndoCount
    for step in (check_surfaces, check_combs):
        try:
            step()
        except Exception as exc:  # noqa: BLE001
            import traceback  # noqa: PLC0415
            traceback.print_exc()
            check("%s raised" % step.__name__, False, repr(exc))
    check("read-only: no object added beyond the fixtures", sorted(o.Name for o in doc.Objects) == sorted(_MADE),
          str([o.Name for o in doc.Objects]))
    check("read-only: no fixture reshaped",
          all(doc.getObject(name).Shape.hashCode() == made for name, made in _MADE.items()))
    check("read-only: no Undo entry added", doc.UndoCount == undo_before, "%d -> %d" % (undo_before, doc.UndoCount))
    print("\n%d passed, %d failed" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
