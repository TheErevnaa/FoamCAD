# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2613 native check (FoamCADCmd): a sliced save-copy no longer ends its slice on every shape.

PropertyPartShape::saveDocFileStep started each shape's BREP export on a thread and returned More at once, so every
shape entry ended its slice and the session paid one inter-slice gap per shape (10k fixture: 1055 slices, ~38 s wall
for ~1.8 s of GUI work; a recovery checkpoint could no longer finish between edits). It now waits for the export
inside the slice budget. Checks, on 1000 small solids stepped like the GUI (20 ms slices, 25 ms gaps): the session
finishes, it takes far fewer slices than shapes, and its wall time is within 3x its work time plus ten gaps
(it was about 11x before the fix).
Run:  FoamCADCmd Test/bug2613_sliced_save_wall_native_check.py
"""
import os
import tempfile
import time

from _bugfix_env import check, finish  # noqa: I001  (puts the module root on sys.path)

import FoamApp  # noqa: E402
import Part  # noqa: E402

SHAPES = 1000
BUDGET_MS = 20.0
GAP_S = 0.025


def main():
    doc = FoamApp.newDocument("Bug2613")
    for i in range(SHAPES):
        doc.addObject("Part::Feature", "S%d" % i).Shape = Part.makeBox(1, 1, 1, FoamApp.Vector(2.0 * i, 0, 0))
    path = os.path.join(tempfile.mkdtemp(prefix="bug2613_"), "Bug2613.FCStd")
    doc.beginSaveCopy(path, True)
    slices, work, start = 0, 0.0, time.perf_counter()
    state = "running"
    while state == "running" and slices < SHAPES:
        t0 = time.perf_counter()
        state = doc.stepSaveCopy(BUDGET_MS)
        work += time.perf_counter() - t0
        slices += 1
        if state == "running":
            time.sleep(GAP_S)
    wall = time.perf_counter() - start
    if state == "running":
        doc.abortSaveCopy("check limit")
    ratio = wall / max(work, 1e-3)
    print(f"  {SHAPES} shapes: {slices} slices, work {1000 * work:.0f} ms, wall {1000 * wall:.0f} ms, "
          f"wall/work {ratio:.2f}", flush=True)
    check(state == "done" and os.path.isfile(path), f"the session finishes (state {state!r})")
    check(slices < SHAPES // 5, f"{slices} slices for {SHAPES} shapes (bar < {SHAPES // 5}; before: >= {2 * SHAPES})")
    check(wall < 3.0 * work + 10 * GAP_S,
          f"wall {1000 * wall:.0f} ms within 3x work {1000 * work:.0f} ms + 10 gaps (ratio {ratio:.2f})")
    FoamApp.closeDocument(doc.Name)
    finish("BUG2613")


main()
