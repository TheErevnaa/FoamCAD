# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 1-G, BUG-2743 root: ``feature_common.plane_normal`` on non-sketch profiles (FoamCADCmd).

The open-wire branch sampled ``wire.valueAt``, which a Part.Wire does not have, so every open curve that is not a
sketch (CAD.CURVE polyline, Part::Polygon, Draft wire) failed with a raw AttributeError in CAD.RIB, CAD.SPLIT_LINE
project (default direction) and CAD.WRAP. Cases: a polyline wire, an arc + line wire, a single closed edge, and a
straight one-segment wire (a refusal that names the reason, never a crash).
Run: python Distribution/run_checks.py --filter p24_plane_normal_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import V, check, finish  # noqa: E402

import Part  # noqa: E402

from foamcad.cad.feature_common import plane_normal  # noqa: E402


def normal_of(tag, wire):
    try:
        n = plane_normal(object(), [wire])
    except Exception as exc:  # noqa: BLE001 - the case decides whether a refusal is right
        print(f"    [{tag}] -> {type(exc).__name__}: {exc}")
        return exc
    print(f"    [{tag}] -> ({n.x:.6f}, {n.y:.6f}, {n.z:.6f})")
    return n


def parallel(n, axis):
    return not isinstance(n, Exception) and abs(abs(n.dot(axis)) - 1.0) < 1e-9


poly = Part.makePolygon([V(0, 10, 30), V(10, 10, 25), V(20, 10, 30)])
check(parallel(normal_of("polyline", poly), V(0, 1, 0)), "an open polyline in y=10 has the normal +-Y")

arc = Part.Arc(V(0, 0, 5), V(5, 0, 10), V(10, 0, 5)).toShape()
line = Part.makeLine(V(10, 0, 5), V(20, 0, 5))
check(parallel(normal_of("arc+line", Part.Wire([arc, line])), V(0, 1, 0)), "an arc + line wire in y=0 has the normal +-Y")

circle = Part.Wire([Part.makeCircle(4.0, V(1, 2, 3), V(1, 0, 0))])
check(parallel(normal_of("closed edge", circle), V(1, 0, 0)), "a single closed circle edge has its axis as the normal")

straight = normal_of("straight", Part.makePolygon([V(0, 10, 30), V(20, 10, 30)]))
check(isinstance(straight, Exception) and not isinstance(straight, AttributeError)
      and "no plane" in str(straight) and getattr(straight, "error_code", "") == "INVALID_INPUT",
      "a straight one-segment wire is refused as INVALID_INPUT with the reason (no plane), not a crash")

collinear = normal_of("collinear 3 points", Part.makePolygon([V(0, 0, 0), V(5, 0, 0), V(12, 0, 0)]))
check(isinstance(collinear, Exception) and "no plane" in str(collinear),
      "a collinear multi-segment polyline is refused with the same reason")
finish("p24_plane_normal_check")
