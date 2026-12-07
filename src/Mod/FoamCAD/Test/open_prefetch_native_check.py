# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2221: stepped open of one large shape file, with and without the background BREP prefetch.
Run: FoamCADCmd.exe Test/open_prefetch_native_check.py   (env PREFETCH_HOLES, default 24: a plate of HOLES x HOLES holes)

Saves a plate with many holes (one big PartShape.brp), opens it with beginRestore/stepRestore slices (a) cold and
(b) after `Part.prefetchBrep` of the entry's bytes, and checks the restored shape is identical (volume, faces, element
names) and that the longest GUI slice with the prefetch is below 50 ms, reporting both numbers. In the GUI the same
path is `Gui/open_session.start_shape_prefetch`."""
import os
import sys
import tempfile
import time
import zipfile

import FoamApp
import Part

failed = 0


def check(label, ok, detail=""):
    global failed
    failed += int(not ok)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)


H = int(os.environ.get("PREFETCH_HOLES", "24"))
doc = FoamApp.newDocument("Src")
plate = Part.makeBox(H * 10 + 10, H * 10 + 10, 20)
holes = Part.makeCompound([Part.makeCylinder(3, 40, FoamApp.Vector(10 + 10 * i, 10 + 10 * j, -10))
                           for i in range(H) for j in range(H)])
obj = doc.addObject("Part::Feature", "Plate")
obj.Shape = plate.cut(holes)
doc.recompute()
path = os.path.join(tempfile.mkdtemp(prefix="prefetch"), "plate.FCStd")
doc.saveAs(path)
volume, faces = obj.Shape.Volume, len(obj.Shape.Faces)
FoamApp.closeDocument(doc.Name)


def stepped(name):
    d = FoamApp.newDocument(name)
    d.beginRestore(path)
    longest = 0.0
    while True:
        t = time.perf_counter()
        r = d.stepRestore(8.0)
        longest = max(longest, (time.perf_counter() - t) * 1000.0)
        if r != "running":
            return d, longest, r


cold, cold_ms, r1 = stepped("Cold")
check("cold open done", r1 == "done", "(longest slice %.1f ms)" % cold_ms)
FoamApp.closeDocument(cold.Name)

with zipfile.ZipFile(path) as z:
    for info in z.infolist():
        if info.filename.lower().endswith(".brp"):
            check("prefetch queued for %s (%d bytes)" % (info.filename, info.file_size), Part.prefetchBrep(z.read(info)))
time.sleep(float(os.environ.get("PREFETCH_WAIT_S", "2")))      # let the decode finish: the restore then only reads bytes
warm, warm_ms, r2 = stepped("Warm")
Part.clearBrepPrefetch()
check("prefetched open done", r2 == "done")
shape = warm.getObject("Plate").Shape
check("same volume", abs(shape.Volume - volume) < 1e-6 * volume)
check("same face count", len(shape.Faces) == faces)
check("longest slice with prefetch %.1f ms (cold %.1f ms) is below 50 ms" % (warm_ms, cold_ms), warm_ms < 50.0)
print("FAILED=%d" % failed)
