# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2193 native check: GIL-free Part calls against GIL-holding code on the same document.

1. Hasher: three threads run GIL-free fuses of document shapes (names minted in the document's StringHasher) while
   the main thread holds the GIL for recomputes and element-map reads of the same objects. The hasher's own lock
   (src/App/StringHasher.cpp) is what keeps this safe: no exception, every result valid.
2. Shared TShape: a GIL-free boolean reads its arguments' TShapes, which the Python-visible shapes share
   (`detached()` copies the TopoShape, not the TShape). It must not write to them: the boolean runs non-destructive
   (FCBRepAlgoAPI_BooleanOperation: SetNonDestructive), so a fuzzy fuse that has to grow tolerances leaves the
   inputs' tolerances and BREP bytes unchanged, from three threads at once.

Run: FoamCADCmd.exe Test/gil_free_shared_shape_check.py
Expected: "[PASS] hasher: ... 0 errors", "[PASS] inputs unchanged ...", "RESULT: PASS".
"""
import hashlib
import os
import sys
import threading
import time
import traceback

import FoamApp
import Part

V = FoamApp.Vector
ITERS = int(os.environ.get("FOAMCAD_2193_ITERS") or 60)


def main():
    fails = []

    def check(ok, what):
        print(("  [PASS] " if ok else "  [FAIL] ") + what, flush=True)
        if not ok:
            fails.append(what)

    # ---- 1. hasher: GIL-free fuses vs GIL-holding recompute and element-map reads ---------------------------
    doc = FoamApp.newDocument("G2193")

    def feature(name, shape):
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = shape
        return obj

    boxes = [feature("B%d" % i, Part.makeBox(20 + i, 20, 20)) for i in range(4)]
    cyls = [feature("C%d" % i, Part.makeCylinder(4, 40, V(10 + i, 10, -5))) for i in range(4)]
    fuses = []
    for i in range(4):
        fuse = doc.addObject("Part::Fuse", "F%d" % i)
        fuse.Base, fuse.Tool = boxes[i], cyls[i]
        fuses.append(fuse)
    doc.recompute()
    errors = []

    def worker(i):
        try:
            for _ in range(ITERS):
                result = boxes[i].Shape.fuse(cyls[i].Shape)
                if not result.isValid():
                    errors.append("invalid fuse")
                result.ElementMap  # noqa: B018 - reads the names minted in the shared hasher
        except Exception:  # noqa: BLE001
            errors.append("w%d %s" % (i, traceback.format_exc()))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(3)]
    started, rounds = time.perf_counter(), 0
    for thread in threads:
        thread.start()
    try:
        while any(thread.is_alive() for thread in threads):
            for fuse in fuses:
                fuse.touch()
            doc.recompute()
            for obj in fuses + boxes:
                obj.Shape.ElementMap  # noqa: B018
            rounds += 1
    except Exception:  # noqa: BLE001
        errors.append("main " + traceback.format_exc())
    for thread in threads:
        thread.join()
    check(not errors and rounds > 0, "hasher: 3 threads x %d GIL-free fuses vs %d GIL-holding recomputes, %d errors %s"
          % (ITERS, rounds, len(errors), errors[:1]))
    check(all(f.Shape.isValid() for f in fuses), "document fuses valid after the race")

    # ---- 2. shared TShape: a GIL-free fuzzy fuse writes nothing into its arguments ----------------------------
    base = Part.makeBox(50, 50, 10)
    tool = Part.makeBox(20, 20, 20, V(10, 10, 10.0004))  # 0.4 um gap: the fuzzy fuse must join it
    stamp = [(s.getTolerance(1), hashlib.sha256(s.exportBrepToString().encode()).hexdigest()) for s in (base, tool)]
    results, errs = [], []

    def fuzzy():
        try:
            for _ in range(10):
                results.append(base.fuse([tool], 1e-3))
        except Exception:  # noqa: BLE001
            errs.append(traceback.format_exc())

    threads = [threading.Thread(target=fuzzy) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    after = [(s.getTolerance(1), hashlib.sha256(s.exportBrepToString().encode()).hexdigest()) for s in (base, tool)]
    grown = max((r.getTolerance(1) for r in results), default=0.0)
    check(not errs and len(results) == 30 and all(r.isValid() for r in results),
          "30 GIL-free fuzzy fuses from 3 threads valid (%d errors)" % len(errs))
    check(grown > stamp[0][0], "the fuzzy fuse grew tolerances in its result (%.2e > %.2e)" % (grown, stamp[0][0]))
    check(after == stamp, "inputs unchanged: tolerances %s and BREP sha256 equal before and after"
          % [round(t, 9) for t, _ in after])
    FoamApp.closeDocument(doc.Name)
    print("RESULT: %s" % ("PASS" if not fails else "FAIL (%d)" % len(fails)), flush=True)
    return 1 if fails else 0


if __name__ in ("__main__", "gil_free_shared_shape_check"):
    code = main()
    if __name__ == "__main__":
        sys.exit(code)
