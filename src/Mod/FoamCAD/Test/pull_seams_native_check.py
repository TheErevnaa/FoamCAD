# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2242: Pull's coplanar-seam scan on the 906-face plate. Run: FoamCADCmd.exe Test/pull_seams_native_check.py

Checks the one-pass edge->faces scan returns exactly the edges the old per-edge `ancestorsOfType` rule returns, and
that it costs well under a second (the per-edge walk cost 8.7 s there). Prints [PASS]/[FAIL] lines."""
import os
import sys
import time

import FoamApp
import Part

SRC = os.environ.get("SEAMS_SRC", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, SRC)
from foamcad.direct import stack  # noqa: E402

failed = 0


def check(label, ok, detail=""):
    global failed
    failed += int(not ok)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)


base = Part.makeBox(1200, 1200, 20)
cyl = Part.makeCompound([Part.makeCylinder(4, 40, FoamApp.Vector(20 + 38 * i, 20 + 38 * j, -10))
                         for i in range(30) for j in range(30)])
plate = base.cut(cyl)
check("fixture has about 900 holes", len(plate.Faces) > 900, "(%d faces)" % len(plate.Faces))


def per_edge(shape):                     # the pre-fix rule, verbatim
    seams = []
    for edge in shape.Edges:
        faces = []
        for face in shape.ancestorsOfType(edge, Part.Face):
            if not any(face.isSame(other) for other in faces):
                faces.append(face)
        if len(faces) != 2 or any(type(f.Surface).__name__ != "Plane" for f in faces):
            continue
        first, second = faces
        normal = stack.outward_normal(first)
        if normal.getAngle(stack.outward_normal(second)) > 1e-6:
            continue
        if abs((second.Surface.Position - first.Surface.Position).dot(normal)) > 1e-7:
            continue
        seams.append(edge)
    return seams


# a plate with a coplanar imprint, so the result is not trivially empty
split = plate.cut(Part.makeBox(1, 1, 1)).fuse(Part.makeBox(5, 5, 20, FoamApp.Vector(1190, 1190, 0)))
for label, shape in (("plate", plate), ("plate + imprint", split)):
    t = time.perf_counter()
    new = stack._coplanar_seams(shape)
    new_s = time.perf_counter() - t
    old = per_edge(shape)
    same = [shape.findSubShape(e)[1] for e in new] == [shape.findSubShape(e)[1] for e in old]
    check("%s: same seam edges as the per-edge rule" % label, same, "(%d vs %d)" % (len(new), len(old)))
    check("%s: scan under 1 s" % label, new_s < 1.0, "(%.3f s)" % new_s)
print("FAILED=%d" % failed)
