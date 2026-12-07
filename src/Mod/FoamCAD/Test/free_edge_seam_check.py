"""A closed solid has no free edges, seams and poles included (9.1).

`PREP.ANALYZE` counted an edge as free when exactly one face listed it. A
periodic face -- every cylinder, sphere, torus, bore and fillet -- is closed by
a SEAM edge that belongs to one face and is traversed twice by that face's
wire, once per direction. `face.Edges` lists it once, so every seam read as
free: cylinder 1, sphere 3, torus 2, three-bore plate 3, all with isClosed()
True. 9.1 treats a free edge as "the shell is open somewhere", so the
diagnostic reported a hole in essentially every real CFD model.

This guards the five shapes that would have failed. Run under foamcadcmd:
  foamcadcmd Test/free_edge_seam_check.py
"""
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.prep import diagnose  # noqa: E402

plate = Part.makeBox(60, 40, 10)
for x, y in ((15, 20), (30, 20), (45, 20)):
    bore = Part.makeCylinder(4, 10, FoamApp.Vector(x, y, 0))
    plate = plate.cut(bore)

cases = [
    ("drilled plate (closed)", plate, 0),
    ("plain box (closed)", Part.makeBox(10, 10, 10), 0),
    ("cylinder (closed)", Part.makeCylinder(5, 10), 0),
    ("sphere (closed)", Part.makeSphere(5), 0),
    ("torus (closed)", Part.makeTorus(10, 3), 0),
]

results = []
for label, shape, expected in cases:
    reported = len(diagnose._free_edges(shape))
    # OCCT's own answer, which is not a reimplementation of ours.
    occt = len(shape.getFreeEdges().Edges) if hasattr(shape, "getFreeEdges") else -1
    ok = reported == expected
    results.append(ok)
    print("  [%s] %-24s diagnose=%d  occt=%d  closed=%s  expected=%d"
          % ("PASS" if ok else "FAIL", label, reported, occt, shape.isClosed(), expected))

print("")
print("FREE EDGE SEAM CHECK: %s" % ("ALL CHECKS PASSED" if all(results) else "FAILED"))

# This check is a top-level script with no main(), so it had no exit path at
# all: it printed FAILED and still exited 0. The verdict above and the exit
# status must be the same statement, or the suite scores a failure as a pass.
raise SystemExit(0 if all(results) else 1)
