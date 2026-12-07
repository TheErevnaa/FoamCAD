# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-3763, Pavilion_Shell opens on its whole model, a genuine close-up is kept.

Pavilion_Shell.FCStd carries a saved camera 4 m high on a corner of the 106 m shell. L7 R-001 (PLAN-024 1-J) keeps a
saved camera that is aimed at the model, so the file opened on that patch. The open's framing now also fits a camera
that covers almost none of the model's screen box (under ``native_calls.CLOSE_UP_MIN``).

1. A copy of FOAMCAD_PAVILION_FILE (default N:/FoamCAD/Pavilion_Shell.FCStd) opened the way File > Open does
   (``open_router.open_paths``): once the display meshes are drawn, all 125 points of V1's grid over the visible
   model are inside the viewport, the framing record says "fit" with the covered share it measured, and the
   document is not marked modified.
2. The audit's genuine close-up (F1d: a 100 mm box from the top, 30 mm high, aimed at (90, 90)), saved and opened
   the same way, keeps its camera.

A 500 ms guard closes and records any modal dialog; one recorded modal fails the run.
"""
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import native_calls as N
    from Gui import onboarding, open_router, open_session

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, ("  (%s)" % detail) if detail else ""), flush=True)

    app = QtWidgets.QApplication.instance()

    def pump(seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    modals = []

    def close_modal():
        widget = QtWidgets.QApplication.activeModalWidget()
        if widget is None:
            return
        texts = [label.text() for label in widget.findChildren(QtWidgets.QLabel) if label.text()]
        modals.append("%s: %s" % (widget.windowTitle(), " | ".join(texts)[:200]))
        print("[INFO] closed an unexpected modal dialog: %s" % modals[-1], flush=True)
        if isinstance(widget, QtWidgets.QDialog):
            widget.reject()
        else:
            widget.close()

    modal_guard = QtCore.QTimer()
    modal_guard.setInterval(500)
    modal_guard.timeout.connect(close_modal)
    modal_guard.start()

    def doc_for(path):
        key = os.path.normcase(os.path.abspath(path))
        return next((d for d in FoamApp.listDocuments().values()
                     if d.FileName and os.path.normcase(os.path.abspath(d.FileName)) == key), None)

    def open_file(path, limit=300):
        began = time.time()
        open_router.open_paths([str(path)])
        doc = None
        while doc is None and time.time() < began + limit:  # the open is stepped over event turns
            pump(0.05)
            if open_session.active() is None:
                doc = doc_for(path)
        print("[INFO] opened %s in %.1f s" % (Path(path).name, time.time() - began), flush=True)
        return doc

    def drawn_and_framed(doc, limit=180):
        """Wait until every display mesh is drawn, then for the framing that follows it (the frame record)."""
        import PartGui
        idle = []
        PartGui.whenDisplayIdle(lambda: idle.append(time.time()))
        end = time.time() + limit
        while not idle and time.time() < end:
            pump(0.1)
        record, end = None, time.time() + 10.0
        while record is None and time.time() < end:
            pump(0.2)
            record = next((r for r in reversed(list(N.GUARD.ring))
                           if r.get("op") == "frame" and r.get("doc") == doc.Name), None)
        pump(1.0)  # the fit itself, if one was decided
        return bool(idle), record

    def measure(doc):
        view = FoamGui.getDocument(doc.Name).activeView()
        bounds = N.visible_bounds(doc)
        if bounds is None:
            return None
        size = tuple(view.getSize())
        pixels = [tuple(view.getPointOnViewport(FoamApp.Vector(*p))) for p in N.grid_points(bounds)]
        cam = view.getCameraNode()
        pos = cam.position.getValue()
        return {"inside": sum(1 for x, y in pixels if 0 <= x <= size[0] and 0 <= y <= size[1]),
                "covered": round(N.covered_share(pixels, size), 4), "aimed": N.aimed_at(pixels, size),
                "height": round(cam.height.getValue(), 3) if hasattr(cam, "height") else None,
                "xy": (round(pos[0], 2), round(pos[1], 2)),
                "modified": bool(FoamGui.getDocument(doc.Name).Modified)}

    folder = Path(tempfile.mkdtemp(prefix="bug3763_"))
    opened = []
    try:
        # ---- 1. the pavilion
        source = Path(os.environ.get("FOAMCAD_PAVILION_FILE", r"N:\FoamCAD\Pavilion_Shell.FCStd"))
        check("the pavilion file is there (%s)" % source, source.is_file())
        if source.is_file():
            target = folder / source.name
            shutil.copy2(source, target)
            doc = open_file(target)
            check("the pavilion copy opens", doc is not None)
            if doc is not None:
                opened.append(doc.Name)
                idle, record = drawn_and_framed(doc)
                got = measure(doc)
                print("[INFO] pavilion frame record %s; measured %s" % (record, got), flush=True)
                check("the display meshes were drawn", idle)
                check("BUG-3763: the open's framing fitted the stale close-up",
                      record is not None and record.get("phase") == "fit"
                      and record.get("covered", 1.0) < N.CLOSE_UP_MIN, record)
                check("BUG-3763: the whole pavilion is in view (125/125 grid points)",
                      got is not None and got["inside"] == 125, got)
                check("opening does not mark the document modified", got is not None and not got["modified"], got)
                name = doc.Name
                FoamApp.closeDocument(name)
                opened.remove(name)
                pump(1.0)

        # ---- 2. a genuine close-up is kept (F1d)
        d = FoamApp.newDocument("b3763_savedcam")
        getattr(onboarding, "_AWAITING_FIRST", set()).discard(d.Name)  # a saved file keeps the camera set below
        d.addObject("Part::Feature", "Cam").Shape = Part.makeBox(100, 100, 100)
        d.recompute()
        FoamGui.setActiveDocument(d.Name)
        pump(1.0)
        view = FoamGui.getDocument(d.Name).activeView()
        view.viewTop()
        pump(1.0)
        cam = view.getCameraNode()
        cam.height.setValue(30.0)
        cam.position.setValue(90.0, 90.0, cam.position.getValue()[2])
        saved = folder / "savedcam.FCStd"
        d.saveAs(str(saved))
        FoamApp.closeDocument(d.Name)
        pump(1.0)
        doc = open_file(saved)
        check("the close-up file opens", doc is not None)
        if doc is not None:
            opened.append(doc.Name)
            _idle, record = drawn_and_framed(doc, limit=60)
            got = measure(doc)
            print("[INFO] close-up frame record %s; measured %s" % (record, got), flush=True)
            check("F1d: the genuine close-up is kept (height 30 at (90, 90))",
                  got is not None and got["height"] is not None and abs(got["height"] - 30.0) < 0.5
                  and abs(got["xy"][0] - 90.0) < 0.5 and abs(got["xy"][1] - 90.0) < 0.5, got)
            check("F1d: its covered share is above the close-up floor",
                  got is not None and got["covered"] >= N.CLOSE_UP_MIN, got)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("the check ran to the end", False)
    finally:
        modal_guard.stop()
        for name in opened:
            try:
                FoamApp.closeDocument(name)
            except Exception:  # noqa: BLE001 - already closed
                pass
        shutil.rmtree(folder, ignore_errors=True)
    check("no modal dialog appeared (%d): %s" % (len(modals), modals[:2]), not modals)
    print("BUG3763 OPEN FRAMING GUI: %d passed, %d failed" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug3763_open_framing_gui_check"):
    sys.exit(main())
