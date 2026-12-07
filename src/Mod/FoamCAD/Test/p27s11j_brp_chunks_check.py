# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4498 (STEP 11 lane J run 2): a stepped open read each shape file in one slice: the airliner's 2.2-2.8 MB .brp
files took 43-80 ms each in the GUI. The bytes were inflated and copied one at a time (istreambuf_iterator) inside
that slice. The session now inflates a file in chunks over the slices and the shape copies its bytes in blocks; with
the shape decoded ahead (the open's prefetch, BUG-2221) no slice may be over 50 ms. Build 676a93ecbc (before the
fix), headless: a 9.7 MB file, prefetched, took 87.8 ms in one slice (a 2.5 MB file 16 ms).
Run: FoamCADCmd.exe Test/p27s11j_brp_chunks_check.py"""
import os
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


doc = FoamApp.newDocument("BrpChunks")
boxes = [Part.makeBox(1, 1, 1, FoamApp.Vector(2 * (i % 40), 2 * (i // 40), 0)) for i in range(int(os.environ.get("BOXES", "3000")))]
obj = doc.addObject("Part::Feature", "Many")
obj.Shape = Part.makeCompound(boxes)
faces = len(obj.Shape.Faces)
path = os.path.join(tempfile.mkdtemp(prefix="bug4498"), "brp_chunks.FCStd")
doc.saveAs(path)
FoamApp.closeDocument(doc.Name)

with zipfile.ZipFile(path) as z:
    entries = {i.filename: i.file_size for i in z.infolist() if i.filename.lower().endswith(".brp")}
    for name, size in entries.items():
        if size >= 256 * 1024:
            Part.prefetchBrep(z.read(name))  # as open_session.start_shape_prefetch does
biggest = max(entries.values()) if entries else 0
check("the shape file is large enough to matter", biggest >= 8 * 1024 * 1024, "(%d bytes)" % biggest)
time.sleep(3.0)  # the native workers decode it meanwhile; this check times the read, not the decode

d = FoamApp.newDocument("Stepped")
d.beginRestore(path)
longest, slow = 0.0, ""
while True:
    t = time.perf_counter()
    r = d.stepRestore(8.0)
    ms = (time.perf_counter() - t) * 1000.0
    if ms > longest:
        longest, slow = ms, d.restoreSlowestItem() if hasattr(d, "restoreSlowestItem") else ""
    if r != "running":
        break
Part.clearBrepPrefetch()
check("stepped open done", r == "done", r)
check("the shape is whole", len(d.getObject("Many").Shape.Faces) == faces, "(%d faces)" % faces)
check("BUG-4498: no stepped slice over 50 ms", longest < 50.0, "(%.1f ms, %s)" % (longest, slow))
FoamApp.closeDocument(d.Name)
print("FAILED=%d" % failed)
