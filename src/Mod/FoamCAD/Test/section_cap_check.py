# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (UX-8): the capped section's cross-section on real solids (FoamCADCmd)."""

import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import section_cap  # noqa: E402 - the kernel half (layering, wave E)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    # BUG-1204: the runner counts [PASS]/[FAIL] markers
    print(("[PASS] " if ok else "[FAIL] ") + name + (" -- " + detail if detail else ""))


def run():
    box = Part.makeBox(20, 20, 20)
    caps = section_cap.cap_faces(box, (0, 0, 1), 10.0)
    check("a box cut at z=10 caps with one 20x20 face", len(caps) == 1 and abs(caps[0].Area - 400) < 1e-6,
          "faces=%d area=%s" % (len(caps), [round(f.Area, 3) for f in caps]))
    tube = Part.makeCylinder(10, 30).cut(Part.makeCylinder(4, 30))
    caps = section_cap.cap_faces(tube, (0, 0, 1), 12.0)
    want = 3.141592653589793 * (100 - 16)
    check("a tube's cap keeps the bore open", len(caps) == 1 and abs(caps[0].Area - want) < 1e-3,
          "area=%s want=%s" % ([round(f.Area, 3) for f in caps], round(want, 3)))
    caps = section_cap.cap_faces(box, (1, 0, 0), 25.0)
    check("a plane outside the body gives no cap", caps == [])
    caps = section_cap.cap_faces(box, (-1, 0, 0), -5.0)
    check("a flipped normal caps at x=5 (n.x = d)", len(caps) == 1 and abs(caps[0].CenterOfMass.x - 5) < 1e-6)
    sheet = Part.makePlane(10, 10)
    check("a shell with no solid gives no cap", section_cap.cap_faces(sheet, (0, 0, 1), 0.0) == [])
    bad = False
    try:
        section_cap.cap_faces(box, (0, 0, 0), 0.0)
    except ValueError:
        bad = True
    check("a zero normal is refused", bad)
    failed = [n for n, ok, _ in RESULTS if not ok]
    print("section_cap_check: %d passed, %d failed" % (len(RESULTS) - len(failed), len(failed)))
    return not failed


run()
