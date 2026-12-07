# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2210: dragging the end of a chain of fixed-radius coincident arcs. Run: FoamCADCmd.exe Test/sketch_arc_chain_native_check.py

The drag solve used to stop at DogLeg (about 1e-4 short of the target, 105 ms/step at n=30). It now retries
LevenbergMarquardt then BFGS from where DogLeg stopped (`Sketch::internalSolve`, `Sketch::getSolveTrail`). The check
reports the miss and the step time for n = 5, 10, 20, 30 with and without the Radius constraints (without, the target is
always reachable: the miss must be below 1e-6) and requires the radius chain to finish every step without an exception
and not to be worse than before (miss no larger than 1e-3). Env ARC_OUT: json path."""
import json
import math
import os
import time

import FoamApp
import Part
import Sketcher
from FoamApp import Vector as V

failed = 0
rows = []


def check(label, ok, detail=""):
    global failed
    failed += int(not ok)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)


def build(doc, n, radius):
    sk = doc.addObject("Sketcher::SketchObject", "A%d%s" % (n, "r" if radius else "f"))
    for i in range(n):
        c = V(7.0710678 * i + 3.5355339, 3.5355339, 0)
        sk.addGeometry(Part.ArcOfCircle(Part.Circle(c, V(0, 0, 1), 5.0), 1.25 * math.pi, 1.75 * math.pi), False)
    cons = [Sketcher.Constraint("Coincident", i - 1, 2, i, 1) for i in range(1, n)]
    if radius:
        cons += [Sketcher.Constraint("Radius", i, 5.0) for i in range(n)]
    cons.append(Sketcher.Constraint("Coincident", 0, 1, -1, 1))
    sk.addConstraint(cons)
    return sk


doc = FoamApp.newDocument("ArcChain")
for radius in (True, False):
    for n in (5, 10, 20, 30):
        sk = build(doc, n, radius)
        sk.solve()
        p = sk.getPoint(n - 1, 2)
        miss, ms = [], []
        try:
            for k in range(1, 7):
                tgt = V(p.x + 0.6 * k, p.y + 0.5 * math.sin(k), 0)
                t = time.perf_counter()
                sk.moveGeometry(n - 1, 2, tgt, False)
                ms.append((time.perf_counter() - t) * 1000.0)
                q = sk.getPoint(n - 1, 2)
                miss.append(math.hypot(q.x - tgt.x, q.y - tgt.y))
            ok = True
        except Exception as exc:  # noqa: BLE001
            ok = False
            print("exception", exc)
        rows.append({"radius": radius, "n": n, "miss": miss, "ms": ms})
        limit = 1e-3 if radius else 1e-6
        check("n=%d radius=%s: drag completes, worst miss %.1e (limit %.0e), worst step %.0f ms" % (
            n, radius, max(miss or [9]), limit, max(ms or [0])), ok and max(miss or [9]) <= limit)
out = os.environ.get("ARC_OUT")
if out:
    with open(out, "w", encoding="utf-8") as handle:
        json.dump(rows, handle, indent=1)
print("FAILED=%d" % failed)
