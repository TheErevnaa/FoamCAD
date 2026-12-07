# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: SM-06, Loft's Normalize sections option.

Select four mixed sections (33-line polygons, one drawn clockwise, a two-edge
lens, a circle), click Loft on the ribbon: the Options dock shows Normalize
sections (off) and Normalize tolerance (0.05 mm, disabled until Normalize is
ticked). Ticking it draws the live preview; Esc cancels with nothing created
and no undo step. Reopening, ticking Normalize, typing a tolerance of 0.1 mm and
pressing Enter builds, as one undo step, a valid solid loft whose sections
are normalized one-edge B-splines at that tolerance; the sketches keep their
edges and undo removes it all.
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

    def wait_for(condition, seconds):
        end = time.time() + seconds
        while time.time() < end:
            if condition():
                return True
            app.processEvents()
            time.sleep(0.05)
        return condition()

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    def polygon(chord, clockwise=False, n=33):
        pts = [(chord * 0.5 * math.cos(2 * math.pi * k / n), chord * 0.2 * math.sin(2 * math.pi * k / n))
               for k in range(n)]
        pts = pts[::-1] if clockwise else pts
        return [dict(geometry="line", start=[mm(a[0]), mm(a[1])], end=[mm(b[0]), mm(b[1])])
                for a, b in zip(pts, pts[1:] + pts[:1])]

    def lens(chord):
        h = chord * 0.5
        return [dict(geometry="bspline", points=[[mm(-h), mm(0)], [mm(0), mm(chord * 0.2)], [mm(h), mm(0)]]),
                dict(geometry="line", start=[mm(h), mm(0)], end=[mm(-h), mm(0)])]

    layouts = [polygon(30), lens(28), polygon(26, clockwise=True),
               [dict(geometry="circle", center=[mm(0), mm(0)], radius=mm(10))]]
    doc = None
    try:
        doc = FoamApp.newDocument("LoftNormalizeGUI")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        settle()
        sections = []
        for k, items in enumerate(layouts):
            name = run("CAD.SKETCH.CREATE", plane="XY", name=f"Sec{k}",
                       position=[mm(0), mm(0), mm(12 * k)]).created[0].identifier
            for item in items:
                run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, **item)
            sections.append(name)
        edges_before = [len(doc.getObject(n).Shape.Edges) for n in sections]

        def select_sections():
            FoamGui.Selection.clearSelection()
            for name in sections:
                FoamGui.Selection.addSelection(doc.getObject(name))
            settle()

        def lofts_now():
            return [o for o in doc.Objects if o.TypeId == "Part::Loft"]

        def dock_open():
            found = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
            return found is not None and found.isVisible()

        select_sections()
        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Loft")
        check("ribbon button Loft exists and is enabled", button is not None and button.isEnabled())
        button.click()
        settle()
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        fields = getattr(dock, "_foamcad_fields", {}) if dock is not None else {}
        check("Loft opens the Options dock with %s" % sorted(fields),
              {"normalize", "tolerance"} <= set(fields))
        normalize, tolerance = fields["normalize"][0], fields["tolerance"][0]
        check("Normalize sections is a check box, off by default",
              isinstance(normalize, QtWidgets.QCheckBox) and not normalize.isChecked())
        print("     tolerance widget %s, text %r" % (type(tolerance).__name__, tolerance.text()
                                                      if hasattr(tolerance, "text") else None), flush=True)
        check("Normalize tolerance is disabled while Normalize is off", not tolerance.isEnabled())
        check("... and shows the 0.05 mm default (%r)" % tolerance.text(), "0.05" in tolerance.text())
        normalize.setChecked(True)
        settle(0.3)
        check("ticking Normalize enables the tolerance", tolerance.isEnabled())

        # Esc cancels: nothing created, no undo step, no preview left.
        # The fixture's sketch edits fill the 20-step undo stack, so compare names, not counts.
        undo_before = list(doc.UndoNames)
        dock._foamcad_request_preview()
        check("the live preview draws the normalized loft",
              wait_for(lambda: preview_module._OVERLAY[0] is not None, 60))
        check("... and the preview creates nothing (%d objects named *_Normalized)"
              % len([o for o in doc.Objects if o.Name.endswith("_Normalized")]),
              not lofts_now() and not [o for o in doc.Objects if o.Name.endswith("_Normalized")])
        normalize.setFocus()
        settle(0.3)
        QtTest.QTest.keyClick(normalize, QtCore.Qt.Key_Escape)
        settle(1.0)
        if dock_open():  # ISSUE-26: a first Esc may revert a pending typed edit
            QtTest.QTest.keyClick(normalize, QtCore.Qt.Key_Escape)
            settle(1.0)
        check("Esc closes the dock", not dock_open())
        check("... nothing is created, no undo step, no preview left",
              not lofts_now() and list(doc.UndoNames) == undo_before and preview_module._OVERLAY[0] is None)

        # Reopen, tick Normalize, type 0.1 mm, Enter commits one undo step.
        select_sections()
        button.click()
        settle()
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        normalize = dock._foamcad_fields["normalize"][0]
        tolerance = dock._foamcad_fields["tolerance"][0]
        check("reopening starts with Normalize off", not normalize.isChecked())
        normalize.setChecked(True)
        settle(0.3)
        tolerance.setFocus()
        tolerance.selectAll()
        QtTest.QTest.keyClicks(tolerance, "0.1")
        settle(0.3)
        QtTest.QTest.keyClick(tolerance, QtCore.Qt.Key_Return)
        wait_for(lambda: bool(lofts_now()), 90)
        settle(1.0)
        # BUG-3531: D9 (owner 2026-11-19) - "Keep tool open" starts ticked, so Enter commits one undo step and the
        # dock stays open for the next loft; Esc (above) is what closes it.
        open_dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        keep = bool(open_dock is not None and getattr(open_dock, "_foamcad_keep_open", lambda: False)())
        check("Enter keeps the dock open (Keep tool open ticked: %s, D9)" % keep, keep and dock_open())
        lofts = lofts_now()
        loft = lofts[-1] if lofts else None
        used = list(loft.Sections) if loft is not None else []
        check("Enter builds one valid solid loft (%d lofts)" % len(lofts),
              len(lofts) == 1 and loft.Shape.isValid() and len(loft.Shape.Solids) == 1)
        check("its sections are one-edge normalized B-splines of the sketches, in order (%s)"
              % [s.Name for s in used],
              [getattr(getattr(s, "Source", None), "Name", None) for s in used] == sections
              and all(len(s.Shape.Edges) == 1 and type(s.Shape.Edges[0].Curve).__name__ == "BSplineCurve"
                      for s in used))
        tolerances = {round(s.Tolerance.Value, 4) for s in used}
        check("the typed tolerance reached the sections (%s)" % tolerances, tolerances == {0.1})
        check("the sketches keep their edges",
              [len(doc.getObject(n).Shape.Edges) for n in sections] == edges_before)
        check("the loft adds one undo step (%r)" % (doc.UndoNames[:1],),
              list(doc.UndoNames[1:]) == undo_before[:len(doc.UndoNames) - 1])
        shots = Path(FoamApp.getUserAppDataDir()) / "evidence"
        shots.mkdir(parents=True, exist_ok=True)
        window.grab().save(str(shots / "gui-loft-normalize.png"))
        doc.undo()
        doc.recompute()
        settle()
        check("undo removes the loft and its normalized sections",
              not lofts_now() and not [o for o in doc.Objects if o.Name.endswith("_Normalized")])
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
    print("LOFT NORMALIZE GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "loft_normalize_gui_check"):
    sys.exit(main())
