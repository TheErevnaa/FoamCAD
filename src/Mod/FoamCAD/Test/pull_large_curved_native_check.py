# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2181 native check: Pull of a planar door jamb on a large curved body returns in bounded time.

The pavilion door jamb (planar, ~0.21 m2) sits between two B-spline walls of a 2172-face, 106 m body. Before the
fix `follow_neighbours` ran BRepOffset_MakeOffset over both whole walls: 262 s headless, minutes and
Not Responding in the GUI, and the solid it returned was rejected anyway before the slab fallback ran.

Env: P2181_STEP   STEP/BREP of the body (default Pavilion_Handoff/Pavilion_Shell.step; the register's
                  Pavilion_Shell_vents300.step is the 2172-face case)
     P2181_DIST   pull distance in mm (default 621.5)
     P2181_MAX_S  wall-time bar for the whole compute (default 60)
Run: FoamCADCmd Test/pull_large_curved_native_check.py
"""
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import Part  # noqa: E402

from foamcad.direct import stack  # noqa: E402

failures = []


def check(label, ok, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail else ""), flush=True)
    if not ok:
        failures.append(label)


path = os.environ.get("P2181_STEP", r"N:\FoamCAD\Pavilion_Handoff\Pavilion_Shell.step")
distance = float(os.environ.get("P2181_DIST", "621.5"))
limit = float(os.environ.get("P2181_MAX_S", "60"))

shape = Part.read(path)
solids = shape.Solids
check("one solid in %s (%d faces)" % (os.path.basename(path), len(shape.Faces)), len(solids) == 1)
solid = solids[0]

started = time.perf_counter()
candidates = []
for index, face in enumerate(solid.Faces, 1):
    if type(face.Surface).__name__ != "Plane" or not (1.0e5 <= face.Area <= 5.0e5):
        continue
    kinds = [type(o.Surface).__name__ for e in face.Edges for o in solid.ancestorsOfType(e, Part.Face)
             if not o.isSame(face)]
    if sum(1 for k in kinds if k in ("BSplineSurface", "BezierSurface")) >= 2:
        candidates.append(index)
print("candidate jamb faces: %s (%.1f s to find)" % (candidates[:8], time.perf_counter() - started), flush=True)
check("a planar face between two spline walls exists", bool(candidates))
if candidates:
    target = "Face%d" % candidates[0]
    began = time.perf_counter()
    try:
        result = stack.compute_pull_planar(solid, [target], distance)
        error = ""
    except Exception as exc:  # noqa: BLE001
        result, error = None, "%s: %s" % (type(exc).__name__, exc)
    elapsed = time.perf_counter() - began
    print("compute_pull_planar(%s, %+.1f mm): %.1f s %s" % (target, distance, elapsed, error), flush=True)
    check("the compute returns or refuses within %.0f s (took %.1f s)" % (limit, elapsed), elapsed <= limit)
    if result is not None:
        check("the result is one valid solid", result.isValid() and len(result.Solids) == 1)
        check("material was added", abs(result.Volume) > abs(solid.Volume))
    else:
        check("a refusal is a readable message, not a hang (%s)" % error[:120], bool(error))
print("RESULT: %s (%d failure(s))" % ("OK" if not failures else "FAILED", len(failures)), flush=True)
