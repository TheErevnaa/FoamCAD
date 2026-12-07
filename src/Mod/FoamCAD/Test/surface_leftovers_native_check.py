# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native check: BUG-931 (whole-boundary strips), BUG-932 (untrim margin), BUG-933 (opposite-side offsets),
BUG-962 (best pull). Run (after locked_build.py FoamCAD):
  python Distribution/run_checks.py --filter surface_leftovers_native_check --no-units --skip-build-check
Tolerances declared first: junction gap <= 1e-3 mm, unbounded untrim extent = face range + 2*margin (1e-6),
best pull no worse than Z/X/Y by penalty."""
import math

import FreeCAD as App
import Part

from foamcad.cad import analysis_math, surface_rework, surface_utils
from foamcad.cad.surface_create import extend_strips_whole

failures = []


def check(label, ok, detail=""):
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- %s" % detail) if detail else ""))
    if not ok:
        failures.append(label)


# BUG-932: a plane's natural boundary is bounded by the margin, not refused
plane = Part.makePlane(20, 10).Faces[0]
out, rep = surface_rework.untrim(plane, "all", margin=5.0)
box = out.BoundBox
check("932 untrim plane grows by margin", abs(box.XLength - 30) < 1e-6 and abs(box.YLength - 20) < 1e-6,
      str((box.XLength, box.YLength, rep)))
check("932 default margin reported", "bounded_by_margin_mm" in surface_rework.untrim(plane, "all")[1])

# BUG-931: whole-boundary G1 / G2 strips on a curved patch, corners closed
cyl = Part.makeCylinder(10, 20, App.Vector(0, 0, 0), App.Vector(0, 0, 1), 60).Faces[0]
for order in (1, 2):
    shape, rpt = extend_strips_whole(cyl, 2.0, order)
    check("931 order %d strips sewn and valid" % order, shape.isValid() and rpt["edges"] >= 3,
          str({k: rpt[k] for k in ("edges", "corners_patched", "corners_skipped", "joined", "junction_gap_mm")}))
    check("931 order %d junction gap" % order, rpt["junction_gap_mm"] <= 1e-3, str(rpt["junction_gap_mm"]))
shape, rpt = surface_utils.extend_whole_any(cyl, 2.0, "tangent")
check("931 whole_boundary tangent via extend_whole_any", rpt.get("mode") == "tangent", str(rpt.get("mode")))

# BUG-933: offsets of opposite sign on adjacent faces come back as one valid skin when bridged
shell = Part.makeBox(10, 10, 10)
faces = [shell.Faces[0], shell.Faces[2]]
try:
    skin, info = surface_utils.offset_per_face(faces, [1.0, -1.0], 1e-3)
    check("933 opposite-side offset yields a valid shape", skin.isValid(), str(info))
except Exception as exc:  # noqa: BLE001
    check("933 opposite-side offset", False, str(exc))

# BUG-962: best pull for a tilted prism wall set beats the three axes
tilt = (math.sin(0.5), 0.0, math.cos(0.5))
samples = [(math.cos(a), math.sin(a), 0.0) for a in [i * math.pi / 8 for i in range(16)]]
samples = [(tuple(c for c in (s[0] * math.cos(0.5) - 0.0, s[1], -s[0] * math.sin(0.5))), 1.0) for s in samples]
best = analysis_math.best_pull(samples, 1.0, 3.0)
axes = [analysis_math.pull_penalty(samples, a, 1.0, 3.0) for a in ((0, 0, 1), (1, 0, 0), (0, 1, 0))]
check("962 best pull no worse than any axis", best["penalty"] <= min(axes) + 1e-9, str((best, axes)))

print("surface_leftovers failures:", failures)
assert not failures, failures
