# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4836: deleting an aligned section, or closing its document, while it is being cut must not end the program.

Live (the cut and the turning of the pieces run on worker threads). Each run builds a throwaway document with a plate
with a grid of holes, a page, a base view and an aligned section of it, starts the cut with a recompute, serves events for a while
(another time every run, so that the delete falls into the cut and the aligned pieces) and then
deletes the section, or closes the document. A crash ends the session with no record; a thread that still works for the
deleted section (it reads freed memory, most often without a crash) shows as processor time after the delete. The
hidden-line step does not use the section and runs on by design (BUG-4406), so the deletes come before it: the path has
many legs, whose pieces take most of the time.

Run through ``Distribution/gui_evidence.py --script``. Env: BUG4836_HOLES (default 144).
"""
import os
import time

import FoamApp as App

DELETES, CLOSES = 10, 10
LEGS = 24
HOLES = int(os.environ.get("BUG4836_HOLES", "144"))


def check(ok, label, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail != "" else ""), flush=True)
    return ok


def pump(seconds):
    from PySide6 import QtWidgets
    end = time.monotonic() + seconds
    while True:
        QtWidgets.QApplication.processEvents()
        if time.monotonic() >= end:
            return
        time.sleep(0.002)


def plate():
    import Part
    n = int(round(HOLES ** 0.5))
    size = 10.0 * n
    # one solid: the cut takes it once, the aligned pieces take it again for every leg of the path, so that this work
    # is still running when the cut has ended
    tools = [Part.makeCylinder(3, 10, App.Vector(10 * (i % n) + 5, 10 * (i // n) + 5, 0)) for i in range(n * n)]
    return Part.makeBox(size, size, 10).cut(Part.makeCompound(tools)), size


def busy(seconds=0.5):
    """Processor seconds the other threads of the program use while this one sleeps."""
    start = time.process_time()
    time.sleep(seconds)
    return time.process_time() - start


def drawn(view):
    try:
        return len(view.getVisibleEdges()) > 0
    except Exception:  # noqa: BLE001 - no geometry yet
        return False


def build(tag, shape, size):
    import Part
    import TechDraw  # noqa: F401 - registers the drawing types

    doc = App.newDocument("BUG4836_%s" % tag)
    solid = doc.addObject("Part::Feature", "Plate_%s" % tag)
    solid.Shape = shape
    page = doc.addObject("TechDraw::DrawPage", "Sheet_%s" % tag)
    template = doc.addObject("TechDraw::DrawSVGTemplate", "Template_%s" % tag)
    folder = os.path.join(App.getResourceDir(), "Mod", "TechDraw", "Templates")
    template.Template = next(os.path.join(d, f) for d, _, files in sorted(os.walk(folder)) for f in sorted(files)
                             if f.endswith(".svg"))
    page.Template = template
    base = doc.addObject("TechDraw::DrawViewPart", "Base_%s" % tag)
    base.Source = [solid]
    base.Direction, base.XDirection = App.Vector(0, 0, 1), App.Vector(1, 0, 0)
    base.ScaleType, base.Scale = "Custom", 0.5
    page.addView(base)
    doc.recompute()
    end = time.monotonic() + 60
    while not drawn(base) and time.monotonic() < end:
        pump(0.05)
    path = doc.addObject("Part::Feature", "Path_%s" % tag)
    mid = size / 2.0
    points = [App.Vector(-5 + k * (size + 10) / LEGS, mid + 0.4 * size * (k / LEGS) ** 2, 0) for k in range(LEGS + 1)]
    path.Shape = Part.makePolygon(points)
    along = (points[-1] - points[0]).normalize()
    normal = App.Vector(along.y, -along.x, 0)
    view = doc.addObject("TechDraw::DrawComplexSection", "Aligned_%s" % tag)
    page.addView(view)
    view.BaseView, view.Source, view.CuttingToolWireObject = base, [solid], path
    view.ProjectionStrategy = "Aligned"
    view.SectionNormal, view.SectionOrigin = normal, points[0]
    view.Direction, view.XDirection = normal, along
    view.ScaleType, view.Scale = "Custom", 0.5
    return doc, view


def main():
    from Gui import native_calls

    shape, size = plate()
    whole = 6.0
    for k in range(2):  # the first section of a session is slower than the later ones
        doc, view = build("whole%d" % k, shape, size)
        t0 = time.monotonic()
        doc.recompute()
        while not drawn(view) and time.monotonic() - t0 < 60:
            pump(0.01)
        whole = min(whole, time.monotonic() - t0)
        if not check(drawn(view), "an aligned section of a plate with %d holes is drawn" % HOLES, "%.2f s" % whole):
            raise RuntimeError("no section to delete")
        native_calls.close_document(doc.Name)
        pump(0.2)
    whole *= 0.6  # the last part is the hidden-line step
    for what, runs in (("delete", DELETES), ("close", CLOSES)):
        clean = during = 0
        left = []
        for k in range(runs):
            doc, view = build("%s%d" % (what, k), shape, size)
            name, section = doc.Name, view.Name
            print("[INFO] %s %d" % (what, k + 1), flush=True)
            # what the document before and the base view still compute is not work for this section
            end = time.monotonic() + 30
            while busy(0.2) > 0.05 and time.monotonic() < end:
                pump(0.05)
            doc.recompute()  # starts the cut on its worker thread
            pump(whole * k / runs)
            during += int(not drawn(view))
            view = None
            t1 = time.monotonic()
            if what == "delete":
                doc.removeObject(section)
                waited, after = time.monotonic() - t1, busy()
                pump(0.3)
                clean += int(doc.getObject(section) is None)
                native_calls.close_document(name)
            else:
                native_calls.close_document(name)
                waited, after = time.monotonic() - t1, busy()
            pump(0.2)
            clean += int(name not in App.listDocuments()) if what == "close" else 0
            left.append(after)
            print("[INFO]   after %.2f s, took %.2f s, then %.2f s of work" % (whole * k / runs, waited, after), flush=True)
        check(clean == runs and during >= runs // 2, "%s: %d of %d runs clean, %d while the section was not drawn yet"
              % (what, clean, runs, during))
        check(max(left) < 0.2, "%s: no thread still works for the section when it is gone" % what,
              " ".join("%.2f" % s for s in left))
    print("SUMMARY bug4836_aligned_section_close_gui_check: ended", flush=True)


if __name__ in ("__main__", "bug4836_aligned_section_close_gui_check"):
    main()
