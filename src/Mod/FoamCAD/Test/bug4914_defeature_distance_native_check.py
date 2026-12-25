"""BUG-4914: a repair's deviation is found without measuring every sample point, and is the same number.

Bodies: the plate of the report (81 holes, 54 filled), a blind and a skew bore, a round and a boss removed, and a
wall moved by a merge. For each, and for a merge within an angle and a distance (BUG-4934), `review.farthest` against the distance of every sample point, and how many exact
distances the review of the plate now takes. Run under FoamCADCmd (Distribution/run_checks.py).
"""
import math
import os
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp as App  # noqa: E402
import Part  # noqa: E402

from foamcad.prep import handlers, repair_extra, review  # noqa: E402

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s %s" % ("PASS" if condition else "FAIL", label, detail), flush=True)


def every_point(points, reference, _on_reference=None):
    return max([reference.distToShape(Part.Vertex(p))[0] for p in points] or [0.0])


def bodies():
    box = Part.makeBox(40, 30, 10)
    yield "blind bore", box.cut(Part.makeCylinder(3, 6, App.Vector(12, 12, 4))), box
    yield "skew bore", box.cut(Part.makeCylinder(2, 60, App.Vector(20, 15, -20), App.Vector(0.3, 0.2, 1))), box
    round_ = box.makeFillet(4, [box.Edges[0]])
    yield "round", round_, box
    yield "boss", box.fuse(Part.makeCylinder(4, 5, App.Vector(20, 15, 10))), box
    yield "moved wall", box, Part.makeBox(40, 30, 10.4)
    ball = box.cut(Part.makeSphere(4, App.Vector(20, 15, 10)))
    yield "spherical dent", ball, box


def kinked(n, holes):
    """A block whose top is *n* roofs of 1 degree, with *holes* through it."""
    points = [App.Vector(0, 0, 0), App.Vector(10 * n, 0, 0)]
    for i in reversed(range(n)):
        points += [App.Vector(10 * i + 10, 0, 10), App.Vector(10 * i + 5, 0, 10.0436)]
    points += [App.Vector(0, 0, 10), App.Vector(0, 0, 0)]
    block = Part.Face(Part.makePolygon(points)).extrude(App.Vector(0, 10 * n, 0))
    drills = [Part.makeCylinder(1, 20, App.Vector(5 + 10 * (i % n), 5 + 10 * (i // n), -1)) for i in range(holes)]
    return block.cut(Part.Compound(drills)) if drills else block


def merges():
    """Merge Faces' own distance (BUG-4934): the bodies above, and merges within 2 degrees and 0.1 mm."""
    yield from bodies()
    for label, block in (("merged kink", kinked(1, 0)), ("merged roofs with holes", kinked(3, 9))):
        yield label, block, repair_extra.unify_same_domain(block, math.radians(2), 0.1)


def main():
    fast = review.farthest
    for label, before, after in bodies():
        got = handlers._material_deviation(before, after), review.change_regions(before, after)
        review.farthest = every_point
        try:
            want = handlers._material_deviation(before, after), review.change_regions(before, after)
        finally:
            review.farthest = fast
        check("%s: the same deviation and the same pieces" % label, got == want and got[0] > 0.0,
              (got, want) if got != want else got[0])

    for label, before, after in merges():
        got = handlers._surface_deviation(before, after)
        review.farthest = every_point
        try:
            want = handlers._surface_deviation(before, after)
        finally:
            review.farthest = fast
        check("%s: the same distance between the faces" % label, got == want and got > 0.0, (got, want))

    cut = [Part.makeCylinder(1 + (i % 3), 5, App.Vector(6 + 11 * (i % 9), 6 + 11 * (i // 9), 0)) for i in range(81)]
    plate = Part.makeBox(100, 100, 5).cut(Part.Compound(cut))
    filled = Part.makeBox(100, 100, 5).cut(Part.Compound([c for i, c in enumerate(cut) if i % 3 == 2]))
    start = time.perf_counter()
    deviation, pieces = handlers._material_deviation(plate, filled), review.change_regions(plate, filled)
    took = time.perf_counter() - start
    check("plate: 54 filled holes, 2 mm", deviation == 2.0 and len(pieces) == 54
          and sorted({p["deviation_mm"] for p in pieces}) == [1.0, 2.0], (deviation, len(pieces)))
    # about 2.5 minutes before; the machine is shared, so the limit is wide
    check("plate: measured in well under half a minute", took < 30.0, "%.1f s" % took)


try:
    main()
except BaseException:  # noqa: BLE001
    failed += 1
    traceback.print_exc()
print("bug4914_defeature_distance_native_check: %d passed, %d failed" % (passed, failed), flush=True)
sys.stdout.flush()
os._exit(1 if failed else 0)
