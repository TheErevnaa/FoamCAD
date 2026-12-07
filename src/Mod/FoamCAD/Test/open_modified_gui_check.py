# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-2348, a document is not modified by opening it.

Opens a copy of FOAMCAD_OPEN_MODIFIED_FILE (default N:/FoamCAD/Pavilion_Shell.FCStd) the way File >
Open does, and reads the App touched state, the GUI document's Modified flag and the tab title: right
after the open, after the view settles (agent session, warm-up and other startup timers run), and
after opening Pull on a face and cancelling it with Esc. Names whatever is touched, so a failure
says what changed the document. The copy is closed without saving.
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
    from PySide6 import QtCore, QtTest, QtWidgets

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    def state(doc, when):
        gui = FoamGui.getDocument(doc.Name)
        touched = [o.Name for o in doc.Objects if "Touched" in o.State]
        titles = [w.windowTitle() for w in window.findChildren(QtWidgets.QMdiSubWindow)]
        try:
            from Gui.agent_session import _LIVE
            live = doc.Name in _LIVE
        except Exception:  # noqa: BLE001
            live = "?"
        print("STATE %s: doc.isTouched=%s gui.Modified=%s touched=%s undo=%s titles=%s live_session=%s" % (
            when, doc.isTouched(), gui.Modified, touched[:10], list(doc.UndoNames)[:5], titles, live), flush=True)
        return not doc.isTouched() and not gui.Modified and not touched

    def preview_while_computing(doc, face):
        """BUG-2348's open case: the owner saw the mark while the first Pull was still computing. A typed Pull
        value previews (nothing committed); the document must stay unmodified through the whole preview."""
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, face.Name, "Face1")
        FoamGui.runCommand("FoamCAD_Pull")
        settle(3)
        form = next((d for d in window.findChildren(QtWidgets.QDockWidget)
                     if d.isVisible() and "distance" in (getattr(d, "_foamcad_fields", None) or {})), None)
        check("Pull opens its form with a Distance field", form is not None)
        if form is None:
            return
        editor = form._foamcad_fields["distance"][0].lineEdit()
        QtTest.QTest.mouseClick(editor, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, editor.rect().center())
        QtTest.QTest.keyClick(editor, QtCore.Qt.Key_A, QtCore.Qt.ControlModifier)
        QtTest.QTest.keyClicks(editor, "5")
        samples, marked = 0, []
        end = time.time() + 12
        while time.time() < end:
            settle(0.2)
            gui = FoamGui.getDocument(doc.Name)
            samples += 1
            if doc.isTouched() or gui.Modified:
                marked.append(round(12 - (end - time.time()), 1))
        print("PREVIEW status %r" % form._foamcad_status.text(), flush=True)
        check("not modified at any of %d reads while the typed Pull value previews (marked at %s s)"
              % (samples, marked[:5]), not marked and state(doc, "during Pull preview"))
        for _ in range(3):  # Esc reverts the pending value, the next one closes the tool
            if not form.isVisible():
                break
            QtTest.QTest.keyClick(app.focusWidget() or window, QtCore.Qt.Key_Escape)
            settle(1)
        FoamGui.Selection.clearSelection()
        settle(1)
        check("not modified after the previewed Pull is cancelled", state(doc, "after Pull preview+Esc"))

    source = Path(os.environ.get("FOAMCAD_OPEN_MODIFIED_FILE", r"N:\FoamCAD\Pavilion_Shell.FCStd"))
    folder = Path(tempfile.mkdtemp(prefix="open_modified_"))
    target = folder / source.name
    shutil.copy2(source, target)
    doc = None
    try:
        from Gui import open_session
        key = os.path.normcase(str(target))
        # A file named on the command line (the owner's launch) goes through App openDocument;
        # FoamGui.open answers "File type 'fcstd' not supported" for a .FCStd (seen 2026-11-12).
        began = time.time()
        FoamApp.openDocument(str(target))
        while doc is None and time.time() < began + 300:  # the open is stepped over event turns
            app.processEvents()
            time.sleep(0.01)
            if open_session.active() is None:
                doc = next((d for d in FoamApp.listDocuments().values()
                            if d.FileName and os.path.normcase(os.path.abspath(d.FileName)) == key), None)
        print("OPEN took %.1f s; open documents %s" % (time.time() - began, list(FoamApp.listDocuments())),
              flush=True)
        check("not modified right after open", state(doc, "after open"))
        settle(8)
        check("not modified after the view settles (8 s)", state(doc, "settled"))
        face = next((o for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids
                     and o.ViewObject is not None and o.ViewObject.Visibility), None)
        if face is None:
            check("a visible body with faces exists for Pull", False)
        else:
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc.Name, face.Name, "Face1")
            FoamGui.runCommand("FoamCAD_Pull")
            settle(3)
            target_widget = app.focusWidget() or window
            QtTest.QTest.keyClick(target_widget, QtCore.Qt.Key_Escape)
            settle(2)
            FoamGui.Selection.clearSelection()
            settle(1)
            check("not modified after Pull opened and cancelled (%s Face1)" % face.Name,
                  state(doc, "after Pull+Esc"))
            preview_while_computing(doc, face)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("open fixture completes without exception", False)
    finally:
        if doc is not None:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        shutil.rmtree(folder, ignore_errors=True)
    print("OPEN MODIFIED: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "open_modified_gui_check"):
    sys.exit(main())
