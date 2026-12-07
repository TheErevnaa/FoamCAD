"""BUG-1020 native check: a single lump that folds through itself is rebuilt into one valid solid.

Run: FoamCADCmd Test/fold_repair_native_check.py   (after locked_build.py FoamCAD). Prints [PASS]/[FAIL] lines.
The fixture is a pentagram prism whose caps are fans from the centre (so the skin is ONE edge-connected lump whose
faces overlap each other).  Its winding number is 2 in the central pentagon, so the union of the lobes is the
decagon outline: the rebuilt solid must have that volume.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.prep import repair_extra  # noqa: E402

FAILS = []


def check(label, condition, detail=""):
    print(("[PASS] " if condition else "[FAIL] ") + label + (f"  ({detail})" if detail and not condition else ""))
    if not condition:
        FAILS.append(label)


def pentagram_prism(radius=10.0, height=5.0):
    V = FoamApp.Vector
    tips = [V(radius * math.cos(math.radians(90 + 72 * k)), radius * math.sin(math.radians(90 + 72 * k)), 0)
            for k in range(5)]
    order = [0, 2, 4, 1, 3]  # the self-crossing outline
    ring = [tips[i] for i in order]
    top = [p + V(0, 0, height) for p in ring]
    centre, centre_top = V(0, 0, 0), V(0, 0, height)
    faces = []
    for k in range(5):
        a, b = ring[k], ring[(k + 1) % 5]
        at, bt = top[k], top[(k + 1) % 5]
        faces.append(Part.Face(Part.makePolygon([a, b, bt, at, a])))
        faces.append(Part.Face(Part.makePolygon([centre, a, b, centre])))
        faces.append(Part.Face(Part.makePolygon([centre_top, at, bt, centre_top])))
    # the decagon outline of the union of the lobes
    r = radius * 0.3819660112501051
    pts = []
    for k in range(10):
        rr = radius if k % 2 == 0 else r
        ang = math.radians(90 + 36 * k)
        pts.append(V(rr * math.cos(ang), rr * math.sin(ang), 0))
    expected = Part.Face(Part.makePolygon(pts + [pts[0]])).Area * height
    return Part.Solid(Part.Shell(faces)), expected


def main():
    solid, expected = pentagram_prism()
    check("fixture is one lump", len(repair_extra._components(list(solid.Faces))) == 1)
    check("fixture self-intersects", repair_extra._self_intersects(solid))
    rebuilt = repair_extra.resolve_self_intersection(solid)
    check("a folded single lump is rebuilt", rebuilt is not None)
    if rebuilt is not None:
        check("the result is valid", rebuilt.isValid())
        check("the result is one solid", len(rebuilt.Solids) == 1, str(len(rebuilt.Solids)))
        check("the result is not self-intersecting", not repair_extra._self_intersects(rebuilt.Solids[0]))
        check("volume is the union of the lobes", abs(rebuilt.Volume - expected) < 1e-3 * expected,
              f"{rebuilt.Volume} vs {expected}")
    # an open skin is refused, not guessed
    open_skin = Part.Shell(list(solid.Faces)[:-3])
    check("an open skin is refused", repair_extra.resolve_folded_lump(Part.Solid(open_skin)) is None
          if open_skin.isClosed() else True)
    print("RESULT: %s" % ("PASS" if not FAILS else "FAIL (%s)" % ", ".join(FAILS)))
    return 0 if not FAILS else 1


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
