# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: ISSUE-31, Loft's Max degree option.

Select eight circle sections, click Loft on the ribbon: the Options dock shows
Max degree (default 5, range 2-25), disabled while Ruled is ticked. Setting 8
draws the live preview; Esc cancels with nothing created and no undo step.
Reopening, setting 8 and pressing Enter builds, as one undo step, a Part::Loft
with MaxDegree 8 whose blend is degree 7
in V (the default gives 3). The Feature Browser path (CAD.FEATURE.SET) then
edits MaxDegree back to 2 as one undoable step.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import math
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import preview as preview_module
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.8):  # > the ribbon's 350 ms state timer
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    doc = None
    try:
        doc = FoamApp.newDocument("LoftMaxDegreeGUI")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        settle()
        sections = []
        for k in range(8):
            name = run("CAD.SKETCH.CREATE", plane="XY", name=f"Sec{k}",
                       position=[mm(0), mm(0), mm(15 * k)]).created[0].identifier
            run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="circle",
                center=[mm(0), mm(0)], radius=mm(10 + 4 * math.sin(k)))
            sections.append(name)
        FoamGui.Selection.clearSelection()
        for name in sections:
            FoamGui.Selection.addSelection(doc.getObject(name))
        settle()

        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Loft")
        check("ribbon button Loft exists and is enabled", button is not None and button.isEnabled())
        button.click()
        settle()
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        fields = getattr(dock, "_foamcad_fields", {}) if dock is not None else {}
        check("Loft opens the Options dock with %s" % sorted(fields),
              {"solid", "ruled", "closed", "max_degree"} <= set(fields))
        degree = fields["max_degree"][0]
        ruled = fields["ruled"][0]
        check("Max degree is a spin box, default 5, range %d-%d"
              % (degree.minimum(), degree.maximum()),
              isinstance(degree, QtWidgets.QSpinBox) and degree.value() == 5
              and (degree.minimum(), degree.maximum()) == (2, 25))
        check("Max degree is enabled for a smooth loft", degree.isEnabled())
        ruled.setChecked(True)
        settle(0.3)
        check("ticking Ruled disables Max degree", not degree.isEnabled())
        ruled.setChecked(False)
        settle(0.3)
        check("unticking Ruled enables it again", degree.isEnabled())

        def lofts_now():
            return [o for o in doc.Objects if o.TypeId == "Part::Loft"]

        def wait_for(condition, seconds):
            end = time.time() + seconds
            while time.time() < end:
                if condition():
                    return True
                app.processEvents()
                time.sleep(0.05)
            return condition()

        # Esc cancels: nothing created, no undo step, no preview left.
        undo_before = len(doc.UndoNames)
        degree.setValue(8)
        dock._foamcad_request_preview()
        check("the live preview draws the loft at Max degree 8",
              wait_for(lambda: preview_module._OVERLAY[0] is not None, 60))
        check("... and the preview creates nothing (%d lofts)" % len(lofts_now()), not lofts_now())
        degree.setFocus()
        settle(0.3)
        focus = QtWidgets.QApplication.focusWidget()
        print("     focus before Esc: %s" % (focus.objectName() or type(focus).__name__ if focus else None),
              flush=True)
        QtTest.QTest.keyClick(degree, QtCore.Qt.Key_Escape)
        settle(1.0)
        def dock_open():
            found = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
            return found is not None and found.isVisible()

        if dock_open():
            # ISSUE-26: Esc first reverts a pending typed edit, a second Esc cancels.
            print("     first Esc kept the dock open; Max degree now %d" % degree.value(), flush=True)
            QtTest.QTest.keyClick(degree, QtCore.Qt.Key_Escape)
            settle(1.0)
        check("Esc closes the dock", not dock_open())
        check("... nothing is created (%d lofts), no undo step (%d -> %d), no preview left"
              % (len(lofts_now()), undo_before, len(doc.UndoNames)),
              not lofts_now() and len(doc.UndoNames) == undo_before
              and preview_module._OVERLAY[0] is None)

        # Reopen, set 8, Enter commits one undo step.
        FoamGui.Selection.clearSelection()
        for name in sections:
            FoamGui.Selection.addSelection(doc.getObject(name))
        settle()
        button.click()
        settle()
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        degree = dock._foamcad_fields["max_degree"][0]
        check("reopening starts from the default 5 (%d)" % degree.value(), degree.value() == 5)
        degree.setValue(8)
        degree.setFocus()
        settle(0.3)
        QtTest.QTest.keyClick(degree, QtCore.Qt.Key_Return)
        wait_for(lambda: bool(lofts_now()), 60)
        settle(1.0)
        # BUG-3531: D9 (owner 2026-11-19) - "Keep tool open" starts ticked, so Enter commits one undo step and the
        # dock stays open for the next loft; Esc (above) is what closes it.
        open_dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        keep = bool(open_dock is not None and getattr(open_dock, "_foamcad_keep_open", lambda: False)())
        check("Enter keeps the dock open (Keep tool open ticked: %s, D9)" % keep, keep and dock_open())
        lofts = lofts_now()
        loft = lofts[-1] if lofts else None
        v_degree = loft.Shape.Faces[0].Surface.VDegree if loft is not None else None
        check("Enter builds one loft with MaxDegree %s, V degree %s, valid %s"
              % (loft and loft.MaxDegree, v_degree, loft and loft.Shape.isValid()),
              len(lofts) == 1 and loft.MaxDegree == 8 and v_degree == 7 and loft.Shape.isValid())
        check("the loft is one undo step (%d -> %d)" % (undo_before, len(doc.UndoNames)),
              len(doc.UndoNames) == undo_before + 1)
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        if dock is not None and dock.isVisible() and hasattr(dock, "_foamcad_close"):
            dock._foamcad_close()
            settle()

        if loft is not None:
            from Gui.panel import edit_feature_parameter
            from foamcad.cad.browser import build

            node = build(doc).get(loft.Name)
            parameter = next((p for p in (node.parameters if node else [])
                              if p.name == "MaxDegree"), None)
            check("the Feature Browser lists MaxDegree (%s)"
                  % (parameter and parameter.type_id), parameter is not None)
            if parameter is not None:
                _settled(edit_feature_parameter(loft.Name, parameter, 2.0, invoke))
                settle()
                check("editing MaxDegree to 2 in the browser rebuilds to V degree %s"
                      % loft.Shape.Faces[0].Surface.VDegree,
                      loft.MaxDegree == 2 and loft.Shape.Faces[0].Surface.VDegree == 2)
                doc.undo()
                doc.recompute()
                settle()
                check("undo restores MaxDegree 8 (%s)" % loft.MaxDegree, loft.MaxDegree == 8)
        shots = Path(FoamApp.getUserAppDataDir()) / "evidence"
        shots.mkdir(parents=True, exist_ok=True)
        window.grab().save(str(shots / "gui-loft-max-degree.png"))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
            if dock is not None and hasattr(dock, "_foamcad_close"):
                dock._foamcad_close()
        except Exception:  # noqa: BLE001 - already closed
            pass
        try:
            if doc is not None and FoamApp.getDocument(doc.Name):
                FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001 - already closed
            pass
    print("LOFT MAX DEGREE GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "loft_max_degree_gui_check"):
    sys.exit(main())
