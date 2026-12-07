# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2720: closing a document while a TechDraw detail cut runs must not crash the application.

Live (GUI up: the detail cut runs on a worker thread only then). Each run builds a throwaway document with a
solid (a compound of spheres), a page, a base view (left to finish its projection) and a detail of it, then
recomputes (the detail cut starts on its thread) and at once closes the document through the host close call
(``Gui/native_calls.close_document``). The detail's destructor writes "<label> is waiting for detail cut to
finish" to the Report view when the close met a running cut; each run must show that line, so the record proves
the close fell inside the cut.

Before the fix the thread read its own name (null once the close had started) and the base view (freed when
objects are deleted in name-hash order); the exception came back through QFuture::waitForFinished in
~DrawViewDetail and ended the application (std::terminate, 0xC0000409). The session record is the result: a
crash ends the session with no record.

Env: BUG2720_RUNS (default 10), BUG2720_SPHERES (default 150), BUG2720_CLOSE_MS (default 0: the close runs in the same GUI turn
that started the cut, before the event loop can deliver the cut's finish).
Run: python <gui_slot.py> p24-od-b --runtime c --timeout 900 --script Test/bug2720_detail_close_gui_check.py --json <out.json>
"""
import os
import time

import FoamApp as App

RUNS = int(os.environ.get("BUG2720_RUNS", "10"))
SPHERES = int(os.environ.get("BUG2720_SPHERES", "150"))
CLOSE_MS = float(os.environ.get("BUG2720_CLOSE_MS", "0"))


def check(ok, label, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail != "" else ""), flush=True)
    return ok


def pump(seconds):
    from PySide6 import QtWidgets
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.005)


def edges(view):
    try:
        return len(view.getVisibleEdges())
    except Exception:  # noqa: BLE001 - no geometry yet
        return 0


def report_text():
    """The Report view's text (read only): the detail's destructor writes "<label> is waiting for detail cut to
    finish" there when the close met a cut still running, which is what proves the close fell inside the cut."""
    import FoamGui
    from PySide6 import QtWidgets
    view = FoamGui.getMainWindow().findChild(QtWidgets.QTextEdit, "Report view")
    return view.toPlainText() if view is not None else ""


WAITING = "is waiting for detail cut to finish"


def build(tag):
    import Part
    import TechDraw  # noqa: F401 - registers the drawing types

    doc = App.newDocument("BUG2720_%s" % tag)
    n = int(round(SPHERES ** 0.5))
    balls = [Part.makeSphere(4.0, App.Vector(10.0 * (i % n), 10.0 * (i // n), 0.0)) for i in range(SPHERES)]
    solid = doc.addObject("Part::Feature", "Balls_%s" % tag)
    solid.Shape = Part.makeCompound(balls)
    page = doc.addObject("TechDraw::DrawPage", "Sheet_%s" % tag)
    template = doc.addObject("TechDraw::DrawSVGTemplate", "Template_%s" % tag)
    folder = os.path.join(App.getResourceDir(), "Mod", "TechDraw", "Templates")
    template.Template = next(os.path.join(d, f) for d, _, files in sorted(os.walk(folder)) for f in sorted(files)
                             if f.endswith(".svg"))
    page.Template = template
    base = doc.addObject("TechDraw::DrawViewPart", "Base_%s" % tag)
    base.Source = [solid]
    base.ScaleType = "Custom"
    base.Scale = 0.5
    page.addView(base)
    doc.recompute()
    end = time.monotonic() + 60
    while edges(base) == 0 and time.monotonic() < end:
        pump(0.1)
    detail = doc.addObject("TechDraw::DrawViewDetail", "Detail_%s" % tag)
    detail.BaseView = base
    detail.AnchorPoint = App.Vector(0, 0, 0)
    detail.Radius = 10.0 * n
    page.addView(detail)
    return doc, base, detail


def main():
    from Gui import native_calls

    closed = during = 0
    for k in range(RUNS):
        doc, base, detail = build("r%d" % k)
        name = doc.Name
        seen = report_text().count(WAITING)
        t0 = time.monotonic()
        doc.recompute()  # the detail cut starts on its worker thread
        recompute_ms = (time.monotonic() - t0) * 1000
        if CLOSE_MS > 0:
            pump(CLOSE_MS / 1000.0)
        t1 = time.monotonic()
        ok = native_calls.close_document(name)
        t2 = time.monotonic()
        pump(0.3)
        alive = name not in App.listDocuments()
        inside = report_text().count(WAITING) > seen
        during += int(inside)
        closed += int(bool(ok) and alive and inside)
        check(bool(ok) and alive and inside, "run %d: document closed with the detail cut still running, application "
              "alive" % (k + 1), "recompute %.0f ms, close %.0f ms (waited for the cut), cut running at the close: %s"
              % (recompute_ms, (t2 - t1) * 1000, inside))
    check(closed == RUNS, "%d of %d close-during-cut runs clean (%d closes met a running cut)" % (closed, RUNS, during))


if __name__ in ("__main__", "bug2720_detail_close_gui_check"):
    main()
