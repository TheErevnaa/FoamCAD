# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-021 A5-20 / A5-21, drawing by picks and clicks on the sheet.

A click on empty sheet with the Base View panel open places the new view's centre there.

A box is drawn on a sheet. The Drawing Dimension panel takes an edge picked on the sheet
(``View.EdgeN``, the page's own selection), maps it to the model edge, and a click on empty sheet
places the dimension there and commits one undo step; the panel stays armed with the edge cleared.
The Projected View panel opens on the view selected on the sheet.
"""
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402
import sys
import traceback
from pathlib import Path


def close_dock(dock):
    """Close an options dock; a plain dock has no _foamcad_close, and a commit may have deleted it already."""
    import shiboken6
    if dock is not None and shiboken6.isValid(dock):
        getattr(dock, "_foamcad_close", dock.close)()


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from Gui import drawing_panels, drawing_sheet_pick
    from foamcad.facade import Quantity

    passed = failed = 0
    Q = QtCore.Qt

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, ("  (%s)" % detail) if detail else ""), flush=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    def pump(ms=60):
        end = QtCore.QDateTime.currentMSecsSinceEpoch() + ms
        while QtCore.QDateTime.currentMSecsSinceEpoch() < end:
            app.processEvents()
            QtCore.QThread.msleep(5)

    def wait(cond, timeout=8000):
        end = QtCore.QDateTime.currentMSecsSinceEpoch() + timeout
        while QtCore.QDateTime.currentMSecsSinceEpoch() < end:
            app.processEvents()
            if cond():
                return True
            QtCore.QThread.msleep(10)
        return bool(cond())

    def dims():
        return [o for o in doc.Objects if o.TypeId == "TechDraw::DrawViewDimension"]

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    doc = FoamApp.newDocument("A5Drawing")
    try:
        FoamApp.setActiveDocument(doc.Name)
        box = run("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(100), width=mm(40),
                  height=mm(30)).created[0].identifier
        sheet = run("DRAWING.NEW_SHEET", name="Sheet").created[0].identifier
        view = run("DRAWING.VIEW.BASE", sheet=sheet, source=[box], direction="front").created[0].identifier
        _idle()
        FoamGui.activeDocument().getObject(sheet).doubleClicked()
        wait(lambda: bool(drawing_sheet_pick.page_views()), 5000)
        pages = drawing_sheet_pick.page_views()
        check("the sheet page is open", bool(pages))
        before = len(dims())

        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, view, "Edge0")  # the page's own pick of a drawn edge
        dock = drawing_panels.open_dimension()
        pump(200)
        values = dock._foamcad_values() if dock is not None else {}
        check("A5-20: the panel opens on the sheet pick", values.get("edge") == view + ".Edge0", str(values))
        check("A5-20: the edge is a pick field", dock.findChild(QtWidgets.QAbstractButton, "FoamCADPickButton_edge")
              is not None)
        page = pages[0]
        empty = QtCore.QPoint(page.viewport().width() - 40, 40)  # a corner of the sheet, away from the view
        clicked_scene = page.mapToScene(empty)  # read at the click: the page may scroll when the dock changes
        QtTest.QTest.mouseClick(page.viewport(), Q.LeftButton, Q.NoModifier, empty)
        wait(lambda: len(dims()) == before + 1)
        _idle()
        made = dims()[before:]
        check("A5-20: a click on empty sheet places and commits one dimension", len(made) == 1, str(len(dims())))
        if made:
            dim = made[0]
            check("the sheet pick was mapped to a model edge", str(getattr(dim, "FcSource", "")) == box,
                  str(getattr(dim, "FcSource", "")))
            # LIVE-UNKNOWNS U2: the drawn edge is the projection of the mapped model edge. PLAN-024 BUG-2753:
            # getEdgeByIndex hands the drawn edge back unscaled (Y down), so its length is the model edge's.
            drawn = doc.getObject(view).getEdgeByIndex(0)
            model_edge = doc.getObject(box).Shape.getElement(str(dim.FcEdge))
            scale = float(doc.getObject(view).Scale)
            mid = drawn.discretize(9)[4]
            check("the mapped model edge is the one drawn as Edge0 (unscaled length)",
                  abs(drawn.Length - model_edge.Length) < 1e-3,
                  "drawn %.4f / scale %.4g vs %s %.4f; drawn mid (%.3f, %.3f)"
                  % (drawn.Length, scale, dim.FcEdge, model_edge.Length, mid.x, mid.y))
            # LIVE-UNKNOWNS U3: the page scene is 0.1 mm per unit with Y down; the clicked scene point, read back
            # through the page's own mapping, must equal the dimension's sheet position.
            scene = clicked_scene
            sheet_xy = drawing_sheet_pick.scene_to_sheet(scene.x(), scene.y())
            v = doc.getObject(view)
            want = drawing_sheet_pick.dimension_offset(sheet_xy, (float(v.X), float(v.Y)))
            got = (float(dim.X), float(dim.Y))
            check("the dimension sits where the sheet was clicked (within 1 mm)",
                  abs(got[0] - want[0]) < 1.0 and abs(got[1] - want[1]) < 1.0,
                  "dim=%s want=%s scene=(%.1f, %.1f)" % (got, want, scene.x(), scene.y()))
        dock = next((d for d in window.findChildren(QtWidgets.QDockWidget)
                     if getattr(d, "_foamcad_tool_id", "") == "DrawingDimension" and d.isVisible()), None)
        check("the tool stays armed with the edge cleared", dock is not None
              and not dock._foamcad_values().get("edge"))
        # BUG-3123: with Keep tool open off the commit closes the panel; a sheet click still leaves the tool armed,
        # and the edge it just dimensioned (still selected on the sheet) is not its next edge
        close_dock(dock)  # a fresh panel: the first commit's re-arm has finished with it
        _idle()
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, view, "Edge1")
        dock = drawing_panels.open_dimension()
        pump(200)
        keep = next((b for b in dock.findChildren(QtWidgets.QCheckBox) if b.text() == "Keep tool open"), None)
        if keep is not None:
            keep.setChecked(False)  # not clicked: the remembered preference stays as it is
        before = len(dims())
        # away from the first dimension's text, which sits at `empty` (a click there selects that dimension)
        QtTest.QTest.mouseClick(page.viewport(), Q.LeftButton, Q.NoModifier, empty - QtCore.QPoint(150, -40))
        wait(lambda: len(dims()) == before + 1)
        _idle()
        pump(200)
        again = next((d for d in window.findChildren(QtWidgets.QDockWidget)
                      if getattr(d, "_foamcad_tool_id", "") == "DrawingDimension" and d.isVisible()), None)
        check("BUG-3123: Keep tool open off: one more dimension, and the tool is armed again with no edge",
              keep is not None and len(dims()) == before + 1 and again is not None
              and not again._foamcad_values().get("edge"),
              "keep box %s; %d -> %d; values %s; status %r" % (
                  keep is not None, before, len(dims()), again._foamcad_values() if again is not None else None,
                  again._foamcad_status.text() if again is not None else None) + "; selection %s" % [
                  (r.ObjectName, tuple(r.SubElementNames)) for r in FoamGui.Selection.getSelectionEx("", 0)])
        close_dock(again)
        close_dock(dock)

        # A5-22: the extended drawing panels take their references as picks too (here a sheet edge).
        from Gui import drawing_panels_ext
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, view, "Edge0")
        dock = drawing_panels_ext.open_panel("callout")
        pump(200)
        check("A5-22: the callout's edge is a pick field filled by the sheet pick",
              dock is not None and dock.findChild(QtWidgets.QAbstractButton, "FoamCADPickButton_edge") is not None
              and dock._foamcad_values().get("edge") == view + ".Edge0",
              str(dock._foamcad_values() if dock is not None else None))
        close_dock(dock)

        # A5-21: Base View is placed by a click on empty sheet; a click on an existing view is a pick, not a place.
        def views():
            return [o for o in doc.Objects if o.TypeId == "TechDraw::DrawViewPart"]

        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, box)
        dock = drawing_panels.open_base_view()
        pump(200)
        count = len(views())

        def show(scene_point):  # the scene point under the middle of the page viewport, and in it
            page.centerOn(scene_point)
            pump(100)
            at = page.mapFromScene(scene_point)
            check("the sheet point (%.0f, %.0f) is on the page viewport" % (scene_point.x(), scene_point.y()),
                  page.viewport().rect().contains(at), "at %s in %s" % ((at.x(), at.y()), page.viewport().rect()))

        ghost = getattr(dock, "_foamcad_ghost", None)  # A5-23: a dashed outline follows the cursor on the sheet
        # PLAN-024 W4-F: the sheet point the pointer goes to must be on the page's viewport (the page scrolls)
        show(QtCore.QPointF(600.0, -500.0))
        seen = []

        class _Seen(QtCore.QObject):  # what the page viewport receives (A5-23 detail)
            def eventFilter(self, _w, e):  # noqa: N802
                if e.type() in (QtCore.QEvent.MouseMove, QtCore.QEvent.Enter, QtCore.QEvent.Leave):
                    seen.append((e.type().name, getattr(ghost, "cursor", None)))
                return False
        recorder = _Seen()
        page.viewport().installEventFilter(recorder)
        # QTest.mouseMove on a widget moves the system cursor and the move arrives only when this window is the one
        # under it (no events at all in 3 of 4 runs on a shared desktop); the page viewport gets the move directly
        at = QtCore.QPointF(page.mapFromScene(QtCore.QPointF(600.0, -500.0)))
        app.sendEvent(page.viewport(), QtGui.QMouseEvent(QtCore.QEvent.MouseMove, at, QtCore.QPointF(
            page.viewport().mapToGlobal(at)), Q.NoButton, Q.NoButton, Q.NoModifier))
        # read at once: the move is handled inside sendEvent, and a Leave from the real pointer may follow
        rects = [item.sceneBoundingRect() for _v, item in (ghost.items if ghost else ()) if item.isVisible()]
        page.viewport().removeEventFilter(recorder)
        check("A5-23: the base view ghost is on the sheet, centred under the cursor (60, 50) mm, nothing added",
              bool(rects) and abs(rects[0].center().x() - 600.0) < 10.0 and abs(rects[0].center().y() + 500.0) < 10.0
              and len(views()) == count, "%s; cursor %s; events %s" % (
                  [(r.center().x(), r.center().y(), r.width(), r.height()) for r in rects],
                  getattr(ghost, "cursor", None), seen[-8:]))
        v = doc.getObject(view)
        show(QtCore.QPointF(float(v.X) * 10.0, -float(v.Y) * 10.0))
        on_view = page.mapFromScene(QtCore.QPointF(float(v.X) * 10.0, -float(v.Y) * 10.0))
        QtTest.QTest.mouseClick(page.viewport(), Q.LeftButton, Q.NoModifier, on_view)
        pump(600)
        _idle()
        check("A5-21: a click on an existing view places no new view", len(views()) == count,
              "%d -> %d" % (count, len(views())))
        show(QtCore.QPointF(60.0 * 10.0, -50.0 * 10.0))
        target = page.mapFromScene(QtCore.QPointF(60.0 * 10.0, -50.0 * 10.0))  # sheet (60, 50) mm, left of the view
        target_scene = page.mapToScene(target)
        QtTest.QTest.mouseClick(page.viewport(), Q.LeftButton, Q.NoModifier, target)
        wait(lambda: len(views()) == count + 1)
        _idle()
        placed = views()[count:]
        check("A5-21: a click on empty sheet places and commits one base view", len(placed) == 1,
              "%d -> %d; click at %s" % (count, len(views()), (target.x(), target.y())))
        if placed:
            scene = target_scene
            want = drawing_sheet_pick.scene_to_sheet(scene.x(), scene.y())
            got = (float(placed[0].X), float(placed[0].Y))
            check("A5-21: the base view is centred where the sheet was clicked (within 1 mm)",
                  abs(got[0] - want[0]) < 1.0 and abs(got[1] - want[1]) < 1.0, "view=%s want=%s" % (got, want))
        close_dock(dock)

        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, view)
        dock = drawing_panels.open_projected_view()
        pump(150)
        check("A5-21: the projected view's parent is the view selected on the sheet",
              dock is not None and dock._foamcad_values().get("base") == view)
        close_dock(dock)

        # A5-27: Fix Feature on a placed view opens its edit form (registered when the drawing commands load).
        if placed:
            from Gui.feature_edit import open_feature_edit
            edit = open_feature_edit(placed[0])
            pump(150)
            values = edit._foamcad_values() if edit is not None else {}
            check("A5-27: a placed view re-opens in an edit form with its X / Y", {"X", "Y"} <= set(values),
                  str(values))
            if edit is not None:
                edit._foamcad_close()

        # A5-28: Delete pressed in the page view removes the selected view through DRAWING.DELETE (2B routes the key).
        if placed:
            gone = placed[0].Name
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc.Name, gone)
            page.viewport().setFocus()
            QtTest.QTest.keyClick(page.viewport(), Q.Key_Delete)
            check("A5-28: Delete in the page view removes the selected view", wait(lambda: doc.getObject(gone) is None),
                  "still there: %s" % gone)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("A5 DRAWING SHEET PICK GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "drawing_sheet_pick_gui_check"):
    sys.exit(main())
