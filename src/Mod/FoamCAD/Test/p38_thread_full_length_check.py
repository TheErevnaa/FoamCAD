# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-3-2: a thread over the whole length of a shank or hole is cut, takes the volume of its groove and
leaves the head or shoulder beside it alone."""
import math
import sys
import time
from pathlib import Path

import Part

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, finish, mm  # noqa: E402

from foamcad.cad import thread_feature as thread  # noqa: E402


def groove(radius, pitch, length, external):
    """Volume of the 60 degree groove (Pappus over 400 strips of its section)."""
    depth = (thread.EXTERNAL_DEPTH if external else thread.INTERNAL_DEPTH) * pitch
    slope, total = 2 * math.tan(math.radians(30)), 0.0
    for i in range(400):
        y = (i + 0.5) / 400 * depth
        width = (1 - thread.CREST_FLAT) * pitch - y * slope if external else thread.CREST_FLAT * pitch + (depth - y) * slope
        total += width * 2 * math.pi * (radius - y if external else radius + y) * depth / 400
    return total * length / pitch


def cut(label, body, radius, pitch, turned, external, share=1.0, tol=0.02, **params):
    env = Env("FullThread")
    part = env.doc.addObject("Part::Feature", "Part")
    part.Shape = body
    env.doc.recompute()
    face = next(f"Part.Face{i}" for i, f in enumerate(part.Shape.Faces, 1)
                if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - radius) < 1e-6)
    start = time.perf_counter()
    r = env.run("CAD.THREAD", quiet=True, face=face, **params)
    spent = time.perf_counter() - start
    want = share * groove(radius, pitch, turned, external)
    if not r.succeeded:
        check(False, f"{label}: refused: {r.message[:140]}")
        return
    shape = env.last(r).Shape
    taken = body.Volume - shape.Volume
    # 2 %: the run-out at the ends is a fraction of a turn; the wrong cuts are off by 3 % and more
    check(shape.isValid() and len(shape.Solids) == 1 and abs(taken - want) < tol * want,
          f"{label}: takes {want:.1f} mm3, got {taken:.1f} ({spent:.1f} s)")


def rod(radius, length, z=0.0):
    return Part.makeCylinder(radius, length, V(0, 0, z))


def plate(radius, length, floor=0.0):
    return Part.makeBox(30, 30, length + floor, V(-15, -15, -floor)).cut(rod(radius, length))


env = Env("PartThread")
env.doc.addObject("Part::Feature", "Part").Shape = rod(5, 30)
env.doc.recompute()
r = env.run("CAD.THREAD", face="Part.Face1", length=mm(15))
check(r.succeeded and env.last(r).Shape.isValid() and 0.4 * 419.5 < rod(5, 30).Volume - env.last(r).Shape.Volume < 0.6 * 419.5,
      "control: a thread over half the rod is cut")
env = Env("RunOut")
env.doc.addObject("Part::Feature", "Part").Shape = rod(5, 30)
env.doc.recompute()
r = env.run("CAD.THREAD", face="Part.Face1", runout=mm(6))
taken = rod(5, 30).Volume - env.last(r).Shape.Volume if r.succeeded else 0
check(groove(5, 1.5, 24, True) < taken < groove(5, 1.5, 30, True),
      f"a run-out of 6 mm takes between {groove(5, 1.5, 24, True):.0f} and {groove(5, 1.5, 30, True):.0f} mm3, got {taken:.1f}")
cut("rod 10 x 30", rod(5, 30), 5, 1.5, 30, True)
cut("rod 6 x 20", rod(3, 20), 3, 1.0, 20, True)
cut("bolt 10 x 30, thread from the head", rod(5, 30).fuse(rod(10, 7, -7)), 5, 1.5, 30, True)
cut("bolt 10 x 30, thread from the tip", rod(5, 30).fuse(rod(10, 7, -7)), 5, 1.5, 30, True, from_end="end")
cut("shank 10 x 30 between two shoulders", rod(5, 30).fuse(rod(10, 5, -5)).fuse(rod(8, 5, 30)), 5, 1.5, 30, True)
cut("through hole M8 x 25", plate(6.647 / 2, 25), 6.647 / 2, 1.25, 25, False, size="M8")
cut("rod 24 x 60, M24", rod(12, 60), 12, 3.0, 60, True)
cut("rod 30 x 40, M30x2", rod(15, 40), 15, 2.0, 40, True, size="M30x2")
cut("rod 36 x 72, M36", rod(18, 72), 18, 4.0, 72, True)
cut("rod 10 x 30, M10x1", rod(5, 30), 5, 1.0, 30, True, size="M10x1")
cut("rod 12 x 40, M12x1.25, left hand", rod(6, 40), 6, 1.25, 40, True, size="M12x1.25", hand="left")
cut("rod 6 x 20, M6x0.5", rod(3, 20), 3, 0.5, 20, True, size="M6x0.5")
cut("control: thread over 20 of a rod 10 x 30", rod(5, 30), 5, 1.5, 20, True, length=mm(20))
# a flat 3 mm from the axis takes the arc of 2 acos(0.6) away; at the groove's depth a little more or less
cut("rod 10 x 30 with a flat", rod(5, 30).cut(Part.makeBox(20, 20, 40, V(3, -10, -5))), 5, 1.5, 30, True,
    share=1 - math.acos(0.6) / math.pi, tol=0.1)
cut("blind hole M10 x 20", plate(4.188, 20, 5), 4.188, 1.5, 20, False, size="M10")

finish("P38 THREAD FULL LENGTH CHECK")
