# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2560 native check (FoamCADCmd): Select by Size measured every face Area on the GUI thread on each preview
and again on Done (about 2 s each on the pavilion's 2172 faces). The panel now gathers each body's measure once,
in slices: every slice must stay within the GUI block bar (500 ms), the gathered measure must equal
selection_tools.measures, and a second gather must cost nothing. [FAIL] when the pavilion's STEP is absent.
Run:  FoamCADCmd Test/bug2560_select_similar_native_check.py
"""
import os
import time

from _bugfix_env import check, finish  # noqa: I001  (puts the module root on sys.path)

import FoamApp  # noqa: E402
import Part  # noqa: E402

from Gui import commands_selecttools as cst  # noqa: E402
from Gui import selection_tools as st  # noqa: E402

STEP = r"N:\FoamCAD\Pavilion_Handoff\Pavilion_Shell_vents50.step"
BAR_S = 0.5


def sliced(label, obj, criterion):
    cache = cst.MeasureCache()
    slices, worst = 0, 0.0
    while True:
        t0 = time.perf_counter()
        complete = cache.gather([obj], criterion, cst._SLICE_S)
        worst = max(worst, time.perf_counter() - t0)
        slices += 1
        if complete or slices > 10000:
            break
    check(complete, f"{label} {criterion}: the measure completes ({slices} slices)")
    check(worst <= BAR_S, f"{label} {criterion}: the longest slice took {1000 * worst:.0f} ms (bar {1000 * BAR_S:.0f})")
    check(cache.measure(obj, criterion) == st.measures(obj, criterion),
          f"{label} {criterion}: the gathered measure equals selection_tools.measures")
    t0 = time.perf_counter()
    again = cache.gather([obj], criterion, cst._SLICE_S)
    check(again and time.perf_counter() - t0 < 0.01, f"{label} {criterion}: a second gather costs nothing")
    return cache


def main():
    doc = FoamApp.newDocument("bug2560")
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 10, 20, 30  # Face1 and Face2 (x = 0, x = 10) are the only 20 x 30 faces
    plate = doc.addObject("Part::Feature", "Plate")
    plate.Shape = Part.makeBox(40, 40, 10).cut(Part.makeCylinder(5, 10, FoamApp.Vector(20, 20, 0)))
    doc.recompute()
    for obj in (box, plate):
        for criterion in ("Area", "Length"):
            sliced(obj.Name, obj, criterion)
    cache = cst.MeasureCache()
    found = cst.find_matches(doc, box, "Face", [1], "Area", 5.0, "This body", cache)
    check(found == {box: [1, 2]}, f"box: Face1's area matches Face1 and Face2 ({ {o.Name: v for o, v in found.items()} })")
    found = cst.find_matches(doc, box, "Face", [1], "Area", 5.0, "All visible bodies", cache)
    check(box in found, "box: the all-bodies scope still finds the seed body's matches")

    if not os.path.exists(STEP):
        check(False, "the model file is there: %s is missing, nothing was measured (BUG-4452)" % STEP)
        finish("BUG2560")
        return
    pav = doc.addObject("Part::Feature", "Pavilion")
    pav.Shape = Part.read(STEP)
    doc.recompute()
    print(f"  pavilion: faces {len(pav.Shape.Faces)}", flush=True)
    cache = sliced("pavilion", pav, "Area")
    t0 = time.perf_counter()
    found = cst.find_matches(doc, pav, "Face", [1], "Area", 5.0, "This body", cache)
    dt = time.perf_counter() - t0
    check(dt <= BAR_S and pav in found, f"pavilion: matching on the gathered measure took {1000 * dt:.0f} ms "
          f"({len(found.get(pav, []))} faces match Face1)")
    finish("BUG2560")


main()
