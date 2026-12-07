# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD.WALL_THICKNESS finds walls thinner than its sample grid (ISSUE-26).

Drives the facade, headless. The minimum was taken over a 5 x 5 parameter
grid per face, so a thin web that only one short stretch of a face runs along
-- a hole drilled close to a wall, the rib left between two holes -- was
reported at the thickness of the nearest grid point instead. Checked here:

  * analytic walls keep their exact answers: box 10 x 20 x 30 (10),
    cylinder d20 x 30 (20, not the height), sphere d10 (10), torus tube d4 (4);
  * a hole 0.2 mm from a wall, the 0.2 mm rib between two holes and a 0.2 mm
    rib standing on a plate all report 0.2;
  * a free-form plate (B-spline top with a wide and a narrow dip) reports
    the exact minimum (BRepExtrema between the narrow dip and the bottom,
    +-1e-6), not the sampled upper bound, and not the 1e-4 mm lead-in stub
    the inward ray used to keep on a free-form face;
  * runtime on the large corpus assemblies (`corpus/perf/large`) stays
    bounded; the timings are printed.

Run:  foamcadcmd Test/wall_thickness_check.py
"""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

_failures: list[str] = []
_n = [0]
CORPUS = Path(__file__).resolve().parents[4] / "corpus" / "perf" / "large"
#: Upper bound for one CAD.WALL_THICKNESS on the largest corpus assembly.
BUDGET_S = 240.0


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))
    if not ok:
        _failures.append(name)


def measure(shape, label: str):
    _n[0] += 1
    doc = FoamApp.newDocument(f"wallthk{_n[0]}")
    graph = RevisionGraph(root_actor="user")
    f = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
               journal=OperationJournal(), document=doc)
    register_cad(f)
    obj = doc.addObject("Part::Feature", label)
    obj.Shape = shape
    doc.recompute()
    start = time.perf_counter()
    r = f.execute(Command(command_id="CAD.WALL_THICKNESS", actor=Actor.USER, source=Source.GUI,
                          expected_revision=graph.head, mode=ExecutionMode.EXECUTE,
                          idempotency_key=f"wallthk-{_n[0]}", params={"target": obj.Name}))
    elapsed = time.perf_counter() - start
    FoamApp.closeDocument(doc.Name)
    report = next((a.payload for a in r.artifacts if a.kind == "wall_thickness_report"), {})
    return r, report, elapsed


def expect(label: str, shape, want: float, tol: float) -> None:
    print(f"\n{label}")
    r, report, elapsed = measure(shape, label.split()[0])
    got = report.get("minimum_thickness_mm")
    check("committed", r.succeeded, r.message[:200])
    check(f"minimum {want} mm (+-{tol})", got is not None and abs(got - want) <= tol,
          f"{got} in {elapsed:.2f} s, pair {report.get('minimum_pair')}")


def analytic() -> None:
    expect("Box 10 x 20 x 30", Part.makeBox(10, 20, 30), 10.0, 1e-6)
    expect("Cylinder d20 x 30", Part.makeCylinder(10, 30), 20.0, 1e-6)
    expect("Sphere d10", Part.makeSphere(5), 10.0, 1e-6)
    expect("Torus tube d4", Part.makeTorus(10, 2), 4.0, 1e-6)


def thin_features() -> None:
    hole = Part.makeBox(20, 20, 10).cut(Part.makeCylinder(4, 10, V(11, 4.2, 0)))
    expect("HoleNearWall 0.2 mm web", hole, 0.2, 2e-3)
    holes = Part.makeBox(20, 30, 10).cut(Part.makeCylinder(4, 10, V(10, 5, 0))).cut(
        Part.makeCylinder(4, 10, V(10, 13.2, 0)))
    expect("TwoHoles 0.2 mm rib between them", holes, 0.2, 2e-3)
    rib = Part.makeBox(40, 40, 5).fuse(Part.makeBox(0.2, 40, 6, V(20, 0, 5))).removeSplitter()
    expect("RibOnPlate 0.2 mm rib", rib, 0.2, 2e-3)


def _dipped_plate():
    """A 40 x 20 plate, 2.9 thick, whose top dips twice: wide to ~1.0 mm, and
    narrow (sigma ~0.9 mm) to ~0.77 mm -- a minimum no 5 x 5 grid lands on."""
    rows = []
    for i in range(41):
        rows.append([V(float(i), float(j), 3.0
                       - 2.0 * math.exp(-((i - 8) ** 2 + (j - 10) ** 2) / 8.0)
                       - 2.4 * math.exp(-((i - 27.3) ** 2 + (j - 10.6) ** 2) / 1.5))
                     for j in range(21)])
    surface = Part.BSplineSurface()
    surface.interpolate(rows)
    return Part.makeBox(40, 20, 2.9).common(surface.toShape().extrude(V(0, 0, -10)))


def free_form() -> None:
    plate = _dipped_plate()
    bottom = next(f for f in plate.Faces
                  if type(f.Surface).__name__ == "Plane" and abs(f.BoundBox.ZMax) < 1e-9)
    want = min(f.distToShape(bottom)[0] for f in plate.Faces
               if type(f.Surface).__name__ == "BSplineSurface")
    expect(f"FreeFormPlate exact minimum {want:.9f}", plate, want, 1e-6)


def large_models() -> None:
    for name in ("grid_50", "grid_200"):
        path = CORPUS / name / "input" / "assembly.step"
        print(f"\ncorpus/perf/large/{name} ({path.name})")
        if not path.exists():
            check("corpus model present", False, str(path))
            continue
        shape = Part.read(str(path))
        r, report, elapsed = measure(shape, name)
        check("committed", r.succeeded, r.message[:200])
        check(f"runtime within {BUDGET_S:.0f} s", elapsed <= BUDGET_S,
              f"{elapsed:.2f} s for {len(shape.Solids)} solids / {len(shape.Faces)} faces, "
              f"minimum {report.get('minimum_thickness_mm')} mm, method: {report.get('method')}")


def main() -> int:
    for step in (analytic, thin_features, free_form, large_models):
        try:
            step()
        except Exception as exc:  # noqa: BLE001
            check(f"{step.__name__} raised", False, repr(exc))
    print(f"\n{'FAIL' if _failures else 'PASS'}: {len(_failures)} failure(s)")
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
