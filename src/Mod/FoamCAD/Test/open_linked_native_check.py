# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4772: a stepped open of a file whose parts are in other files is handed to the synchronous open as soon as its
objects are read, before its data files (shapes): one read of the shapes, one progress pass, the same model.

An "assembly" of links to two part files, with own bodies of its own that make its data files heavy. The stages of the
stepped open are read after every slice. Run under FoamCADCmd (``Distribution/run_checks.py --filter open_linked``).
"""
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import changeset_canon as cc  # noqa: E402
from changeset_canon import finish  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

OUT = Path(tempfile.mkdtemp(prefix="openlinked"))
BODIES = 60


def check(ok, label, detail=""):
    return cc.check(ok, "%s%s" % (label, " -- %s" % (detail,) if detail else ""))


def model(doc):
    """What the file holds, linked parts included."""
    return sorted((o.Name, o.TypeId, round(Part.getShape(o).Volume, 6), len(Part.getShape(o).Faces))
                  for o in doc.Objects)


def close_all():
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)


def build():
    parts = []
    for i in range(2):
        d = FoamApp.newDocument("Part%d" % i)
        d.addObject("Part::Feature", "Body").Shape = Part.makeBox(5 + i, 5, 5)
        d.saveAs(str(OUT / ("Part%d.FCStd" % i)))
        parts.append(d)
    asm = FoamApp.newDocument("Asm")
    path = OUT / "Asm.FCStd"
    asm.saveAs(str(path))
    for i, d in enumerate(parts):
        asm.addObject("App::Link", "Link%d" % i).LinkedObject = d.getObject("Body")
    base = Part.makeBox(60, 60, 4)
    for k in range(36):
        base = base.cut(Part.makeCylinder(2, 4, FoamApp.Vector(5 + 10 * (k % 6), 5 + 10 * (k // 6), 0)))
    for i in range(BODIES):
        shape = base.copy()
        shape.translate(FoamApp.Vector(0, 0, 10 * i))
        asm.addObject("Part::Feature", "Plate%02d" % i).Shape = shape
    asm.recompute()
    asm.save()
    want = model(asm)
    close_all()
    return path, want


def main():
    path, want = build()

    t0 = time.perf_counter()
    stock = FoamApp.openDocument(str(path))
    t_stock = time.perf_counter() - t0
    check(model(stock) == want, "the stock open gives the saved model")
    close_all()

    doc = FoamApp.newDocument("Stepped")
    stages, progress = [], []
    t0 = time.perf_counter()
    doc.beginRestore(str(path))
    result = "running"
    while result == "running":
        result = doc.stepRestore(0.0)  # one step a slice, so every stage is seen
        if result == "running":
            stages.append(doc.restoreStage())
            progress.append(doc.restoreProgress())
    t_step = time.perf_counter() - t0
    check(result == "linked", "the stepped open reports the linked files", result)
    check("files" not in stages, "it does so before the data files are read",
          "%s, %d slices, progress up to %.2f" % (sorted(set(stages)), len(stages), max(progress or [0])))
    check(doc.restoreAbortReason() == "the file links other documents", "with the reason", doc.restoreAbortReason())
    FoamApp.closeDocument(doc.Name)
    check(not FoamApp.listDocuments(), "the half-open document closes", list(FoamApp.listDocuments()))

    t0 = time.perf_counter()
    again = FoamApp.openDocument(str(path))
    t_again = time.perf_counter() - t0
    check(model(again) == want, "the synchronous open after it gives the same model, links loaded")
    check(sorted(FoamApp.listDocuments()) == ["Asm", "Part0", "Part1"], "the part files are open too",
          sorted(FoamApp.listDocuments()))
    close_all()
    print("TIMES stock open %.0f ms; stepped part %.0f ms + synchronous open %.0f ms"
          % (t_stock * 1000, t_step * 1000, t_again * 1000), flush=True)

    # a file without links still opens in steps
    solo = FoamApp.newDocument("Solo")
    solo.addObject("Part::Feature", "Body").Shape = Part.makeBox(1, 2, 3)
    solo.saveAs(str(OUT / "Solo.FCStd"))
    want = model(solo)
    close_all()
    doc = FoamApp.newDocument("SoloStepped")
    doc.beginRestore(str(OUT / "Solo.FCStd"))
    result = "running"
    while result == "running":
        result = doc.stepRestore(0.0)
    check(result == "done" and model(doc) == want, "a file without links opens in steps as before", result)
    close_all()
    finish("open_linked_native_check")


main()
