# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-028 A4 textures through the Appearance form, in the live GUI.

On a 100 mm box: choosing a gallery texture previews it in the view (nothing stored), Cancel puts the view back,
OK stores it as one undo step, the capture shows the picture (many more colours than the plain box), and the
texture is still there after save and reopen. Then the pavilion is textured through CAD.APPEARANCE.SET while the
stall monitor records the GUI thread's longest turn (heavy work runs on workers: Gui/scene_fx/offthread).

Captures go to FOAMCAD_P28_SR3_OUT.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

from job_wait import resolve, wait_idle  # noqa: E402

PAVILION = os.environ.get("FOAMCAD_BLOCK_PAVILION") or r"N:\FoamCAD\Pavilion_Handoff\Pavilion_Shell_vents50.step"


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import stall_monitor
    from Gui.commands import invoke
    from Gui.scene_fx import offthread, texture_view
    from foamcad.scene import model as m
    from foamcad.scene import textures as tx

    output = Path(os.environ.get("FOAMCAD_P28_SR3_OUT") or os.path.join(tempfile.gettempdir(), "foamcad-p28-sr3"))
    output.mkdir(parents=True, exist_ok=True)
    app = QtWidgets.QApplication.instance()
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def drain(timeout=60.0):
        """Pump until no worker is busy and the texture bridge has run."""
        end = time.time() + timeout
        while time.time() < end:
            app.processEvents()
            if not offthread.busy() and wait_idle(1.0):
                settle(0.3)
                if not offthread.busy():
                    return True
            time.sleep(0.01)
        return False

    def colours(name):
        FoamGui.updateGui()
        path = output / name
        FoamGui.activeView().saveImage(str(path), 600, 400, "Current")
        image = QtGui.QImage(str(path))
        seen = set()
        for y in range(0, image.height(), 3):
            for x in range(0, image.width(), 3):
                seen.add(image.pixel(x, y))
        return len(seen)

    def dialog_now():
        return next((w for w in _qt_live.top_level_widgets() if w.objectName() == "FoamCADAppearanceDialog"
                     and w.isVisible()), None)

    def open_form():
        FoamGui.runCommand("FoamCAD_Appearance", 0)
        end = time.time() + 10
        while time.time() < end:
            settle(0.1)
            dialog = dialog_now()
            if dialog is not None:
                return dialog
        return None

    docs = []
    try:
        doc = FoamApp.newDocument("P28Tex")
        docs.append(doc)
        box = doc.addObject("Part::Feature", "Box")
        box.Shape = Part.makeBox(100, 100, 100)
        doc.recompute()
        FoamGui.activeView().viewIsometric()
        FoamGui.SendMsgToActiveView("ViewFit")
        settle()
        plain = colours("p28-sr3-plain.png")
        gallery = m.TEXTURE_GALLERY[0]

        # ---- preview, then Cancel ------------------------------------------------
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(box)
        undo0 = doc.UndoCount
        dialog = open_form()
        check("the Appearance form opens", dialog is not None)
        rows = getattr(dialog, "_foamcad_texture", None) if dialog is not None else None
        check("the form has Texture, Tile size, Rotation, Size from the object, Default look",
              rows is not None and all(rows.get(k) is not None for k in ("combo", "tile", "rotation", "fit",
                                                                         "default_look")))
        if rows is None:
            raise RuntimeError("no texture rows")
        names = [rows["combo"].itemText(i) for i in range(rows["combo"].count())]
        check("the list offers None, the gallery and Your image… (%s)" % names,
              names[0] == m.TEXTURE_NONE and all(g in names for g in m.TEXTURE_GALLERY) and names[-1].startswith(
                  "Your image"))
        rows["combo"].setCurrentText(gallery)
        drain()
        check("the preview shows the texture in the view (%s)" % texture_view.state(box),
              texture_view.state(box)["shown"] and texture_view.state(box)["triangles"] > 0)
        check("the preview stored nothing", not tx.has_texture(box) and doc.UndoCount == undo0)
        dialog.reject()
        drain()
        check("Cancel puts the view back (%s)" % texture_view.state(box), not texture_view.state(box)["shown"])
        check("Cancel stored nothing", not tx.has_texture(box) and doc.UndoCount == undo0)

        # ---- OK: one undo step, visible, kept after save and reopen ------------------
        dialog = open_form()
        rows = dialog._foamcad_texture
        rows["combo"].setCurrentText(gallery)
        rows["tile"].setValue(40.0)
        rows["rotation"].setValue(30.0)
        drain()
        dialog.accept()
        drain()
        wait_idle()
        check("OK stores the texture (%s)" % (tx.texture_of(box) if tx.has_texture(box) else None),
              tx.has_texture(box) and abs(float(tx.texture_of(box)["scale"]) - 40.0) < 1e-6
              and abs(float(tx.texture_of(box)["rotation"]) - 30.0) < 1e-6)
        check("OK is one undo step (%d -> %d)" % (undo0, doc.UndoCount), doc.UndoCount == undo0 + 1)
        check("the view shows the stored texture (%s)" % texture_view.state(box), texture_view.state(box)["shown"])
        # Lane R: the box is still selected from the form, and a selected body is drawn in the selection colour
        # over its picture (by design); the capture is about the picture, so nothing is selected for it
        FoamGui.Selection.clearSelection()
        drain()
        textured = colours("p28-sr3-textured.png")
        check("the capture shows the picture: %d colours against %d plain" % (textured, plain), textured > 2 * plain)
        # Lane R: Undo is checked here, on the document that made the step; a reopened document starts with no
        # undo history, so an undo after the reopen could never take the texture off
        doc.undo()
        drain()
        check("Undo takes the texture off (%s)" % texture_view.state(box),
              not tx.has_texture(box) and not texture_view.state(box)["shown"])
        doc.redo()
        drain()
        check("Redo puts it back (%s)" % texture_view.state(box),
              tx.has_texture(box) and texture_view.state(box)["shown"])
        saved = Path(tempfile.mkdtemp(prefix="p28sr3-")) / "P28Tex.FCStd"
        doc.saveAs(str(saved))
        FoamApp.closeDocument(doc.Name)
        docs.remove(doc)
        reopened = FoamApp.openDocument(str(saved))
        docs.append(reopened)
        drain()
        box2 = reopened.getObject("Box")
        check("the texture is kept after save and reopen", box2 is not None and tx.has_texture(box2)
              and abs(float(tx.texture_of(box2)["scale"]) - 40.0) < 1e-6)
        check("the reopened view shows it (%s)" % texture_view.state(box2), texture_view.state(box2)["shown"])
        FoamGui.SendMsgToActiveView("ViewFit")
        again = colours("p28-sr3-reopened.png")
        check("the reopened capture shows the picture: %d colours" % again, again > 2 * plain)

        # ---- the pavilion: GUI-thread time with the stall monitor ---------------------
        if not os.path.exists(PAVILION):
            check("the model file is there: %s is missing, nothing was measured (BUG-4452)" % PAVILION, False)
        else:
            pav = FoamApp.newDocument("P28TexPavilion")
            docs.append(pav)
            shell = pav.addObject("Part::Feature", "Pavilion")
            shell.Shape = Part.read(PAVILION)
            pav.recompute()
            # Lane R: the view mesh is built in the background (PLAN-019); texturing the placeholder timed a
            # one-triangle job and captured an empty view. Wait for the real mesh first.
            end = time.time() + 180.0
            while time.time() < end and bool(getattr(shell.ViewObject, "MeshStale", False)):
                settle(0.1)
            check("the pavilion's view mesh is built", not bool(getattr(shell.ViewObject, "MeshStale", False)))
            FoamGui.SendMsgToActiveView("ViewFit")
            drain()
            started = stall_monitor.active() is None
            monitor = stall_monitor.active() or stall_monitor.start()
            events0 = len(monitor.events) if monitor else 0
            t0 = time.perf_counter()
            timings0 = len(offthread.TIMINGS)
            resolve(invoke("CAD.APPEARANCE.SET", objects=["Pavilion"], texture=gallery, texture_fit=True))
            drain(180.0)
            took = time.perf_counter() - t0
            events = [e for e in (monitor.events[events0:] if monitor else []) if e["at_s"] >= t0 - 0.05]
            worst = max((e["blocked_ms"] for e in events), default=0.0)
            work = [(k, round(w * 1000, 1), round(a * 1000, 1)) for k, w, a in offthread.TIMINGS[timings0:]]
            print("pavilion texture: %.2f s wall, GUI-thread longest turn %.1f ms over %d stall events; "
                  "worker jobs (key, worker ms, GUI apply ms): %s" % (took, worst, len(events), work), flush=True)
            check("the pavilion shows its texture (%s)" % texture_view.state(shell), texture_view.state(shell)["shown"])
            check("the texture covers the pavilion's mesh (%d triangles)" % texture_view.state(shell)["triangles"],
                  texture_view.state(shell)["triangles"] > 1000)
            check("the GUI thread never blocked over 250 ms while texturing the pavilion (%.1f ms)" % worst,
                  monitor is not None and worst < 250.0)
            colours("p28-sr3-pavilion.png")
            if started:
                stall_monitor.stop()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("the check ran to the end", False)
    finally:
        for d in docs:
            try:
                FoamApp.closeDocument(d.Name)
            except Exception:  # noqa: BLE001
                pass
    print("P28 SR-3 texture GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p28_sr3_texture_gui_check"):
    sys.exit(main())
