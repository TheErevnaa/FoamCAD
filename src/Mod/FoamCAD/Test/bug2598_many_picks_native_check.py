# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2598 native check (FoamCADCmd): a selection of many faces never integrates their areas on the GUI thread.

Select by Colour picked the pavilion's 2172 faces; the status bar's measurement chip (measure_ext.quick_reading)
summed their areas at every selection change and held the GUI thread 1.4 s. Over measure_ext.QUICK_MANY picks the
reading now carries the count and `total_pending`, and the Measure panel asks CAD.MEASURE for the total, which runs in
a worker. Checks: three box faces still read their total at once, and CAD.MEASURE gives the same total for them; on
the pavilion, the quick reading of every face is under 50 ms with no area read, CAD.MEASURE of every face returns the
total area, equal to the sum of the face areas -- [FAIL] when the pavilion's STEP is absent.
Run:  FoamCADCmd Test/bug2598_many_picks_native_check.py
"""
import os
import time

from _bugfix_env import Env, check, finish, mm  # noqa: I001  (puts the module root on sys.path)

import Part  # noqa: E402

from foamcad.cad.measure_ext import QUICK_MANY, quick_reading  # noqa: E402

STEP = r"N:\FoamCAD\Pavilion_Handoff\Pavilion_Shell_vents50.step"
QUICK_BAR_S = 0.05


def total(result):
    payload = next((a.payload for a in result.artifacts if isinstance(a.payload, dict)), {})
    return payload.get("total_area_mm2"), payload.get("count")


def main():
    env = Env("Bug2598")
    made = env.run("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(10), width=mm(20), height=mm(30))
    faces = env.obj("Box").Shape.Faces[:3]
    reading = quick_reading(faces)
    expected = sum(f.Area for f in faces)
    check(made.succeeded and abs(reading.get("total_area_mm2", -1) - expected) < 1e-6,
          f"box: three faces read their total area at once ({reading.get('total_area_mm2')} mm2)")
    result = env.run("CAD.MEASURE", entities=["Box.Face1", "Box.Face2", "Box.Face3"], quantities=["area"])
    area, count = total(result)
    check(result.succeeded and count == 3 and abs(area - expected) < 1e-6,
          f"box: CAD.MEASURE of three faces returns the same total ({area} mm2, count {count})")

    if not os.path.exists(STEP):
        check(False, "the model file is there: %s is missing, nothing was measured (BUG-4452)" % STEP)
        finish("BUG2598")
        return
    body = env.doc.addObject("Part::Feature", "Pavilion")
    body.Shape = Part.read(STEP)
    env.doc.recompute()
    faces = body.Shape.Faces
    print(f"  pavilion: faces {len(faces)}", flush=True)
    t0 = time.perf_counter()
    reading = quick_reading(faces)
    took = time.perf_counter() - t0
    check(reading.get("total_pending") and "total_area_mm2" not in reading and reading.get("type") == "Face"
          and len(faces) > QUICK_MANY and took <= QUICK_BAR_S,
          f"pavilion: the quick reading of {len(faces)} faces in {1000 * took:.1f} ms (bar {1000 * QUICK_BAR_S:.0f}), "
          f"total pending: {sorted(reading)}")
    t0 = time.perf_counter()
    expected = sum(f.Area for f in faces)
    summed = time.perf_counter() - t0
    print(f"  pavilion: summing the face areas takes {1000 * summed:.0f} ms (the cost no longer on the GUI thread)")
    refs = ["Pavilion.Face%d" % (i + 1) for i in range(len(faces))]
    t0 = time.perf_counter()
    result = env.run("CAD.MEASURE", entities=refs, quantities=["area"])
    took = time.perf_counter() - t0
    area, count = total(result)
    check(result.succeeded and count == len(faces) and area is not None and abs(area - expected) <= 1e-6 * expected,
          f"pavilion: CAD.MEASURE of every face returns the total area {area} mm2 (sum {expected}), "
          f"count {count}, in {1000 * took:.0f} ms (the Measure panel runs it in a worker)")
    finish("BUG2598")


main()
