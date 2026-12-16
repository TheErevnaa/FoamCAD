# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-034 E1-D, the engineer's routes of BUG-4707, 4703, 4704 and 4702.

An 80 x 50 x 20 box.  Every command runs as the ribbon runs it (``Gui.commands.invoke``: a pool worker, then the
result merged into the window's document), and each picture is read right after its own command, with no later
operation to draw it.

1. BUG-4707: a Part datum plane on the box's top face with Display size 40 is a 40 mm square centred over the face
   in the 3D view (its scene-graph bounding box, in model millimetres), and one without a size covers the face.
2. BUG-4703: Surface Finish and Datum Feature add ink at their place on the sheet at once.
3. BUG-4704: Hatch on the top view's face fills the face at once; a face the view does not have is refused.
4. BUG-4702: Weld Symbol on an edge of the view is one of the sheet's views, its leader rises from the edge to a
   knee and runs level, and the fillet symbol is drawn over the level part.

The sheet is read by rendering the page's own scene (0.1 mm per unit, Y down) and counting the pixels that changed.
"""
from job_wait import wait_idle as _idle  # noqa: E402 - let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402
import sys
import traceback
from pathlib import Path

PX_PER_MM = 4.0


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from Gui import drawing_sheet_pick
    from foamcad.facade import Quantity

    passed = failed = 0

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

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    app = QtWidgets.QApplication.instance()
    doc = FoamApp.newDocument("P34E1D")
    try:
        FoamApp.setActiveDocument(doc.Name)
        box = run("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(80), width=mm(50),
                  height=mm(20)).created[0].identifier
        _idle()
        top = next("Face%d" % i for i, f in enumerate(doc.getObject(box).Shape.Faces, 1)
                   if abs(f.CenterOfMass.z - 20.0) < 1e-6 and abs(f.Area - 4000.0) < 1e-6)

        # ---------------------------------------------------------------- 1. BUG-4707
        from pivy import coin

        def drawn_box(name):
            """World bounding box of what the 3D view draws for ``name``, after a frame has been rendered."""
            pump(400)
            view3d = FoamGui.activeDocument().activeView()
            action = coin.SoGetBoundingBoxAction(view3d.getViewer().getSoRenderManager().getViewportRegion())
            action.apply(FoamGui.activeDocument().getObject(name).RootNode)
            b = action.getBoundingBox()
            return [round(v, 3) for v in b.getMin().getValue()], [round(v, 3) for v in b.getMax().getValue()]

        def near(a, b, tol=0.05):
            return all(abs(x - y) <= tol for x, y in zip(a, b))

        sized = run("CAD.DATUM.CREATE", kind="plane", reference="%s.%s" % (box, top), size=mm(40),
                    name="OnFace").created[0].identifier
        _idle()
        plane = doc.getObject(sized)
        check("BUG-4707: the plane on a face is a Part datum plane", plane.TypeId == "Part::DatumPlane", plane.TypeId)
        lo, hi = drawn_box(sized)
        check("BUG-4707: Display size 40 is drawn as a 40 mm square centred over the 80 x 50 face",
              near(lo, (20.0, 5.0, 20.0)) and near(hi, (60.0, 45.0, 20.0)), "drawn %s .. %s" % (lo, hi))
        FoamGui.activeDocument().activeView().viewAxonometric()
        FoamGui.SendMsgToActiveView("ViewFit")
        lo2, hi2 = drawn_box(sized)
        check("BUG-4707: the square keeps its size in millimetres when the view zooms", (lo2, hi2) == (lo, hi),
              "drawn %s .. %s" % (lo2, hi2))
        fitted = run("CAD.DATUM.CREATE", kind="plane", reference="%s.%s" % (box, top), offset=mm(10),
                     name="Fitted").created[0].identifier
        _idle()
        lo, hi = drawn_box(fitted)
        check("BUG-4707: without a Display size the plane covers the face with a border, 10 mm above it",
              near(lo, (-8.0, -8.0, 30.0)) and near(hi, (88.0, 58.0, 30.0)), "drawn %s .. %s" % (lo, hi))

        # ---------------------------------------------------------------- the sheet
        sheet = run("DRAWING.NEW_SHEET", name="Sheet").created[0].identifier
        view = run("DRAWING.VIEW.BASE", sheet=sheet, source=[box], direction="top").created[0].identifier
        _idle()
        FoamGui.activeDocument().getObject(sheet).doubleClicked()
        wait(lambda: bool(drawing_sheet_pick.page_views()), 5000)
        pages = drawing_sheet_pick.page_views()
        check("the sheet page is open", bool(pages))
        page = pages[0]
        v = doc.getObject(view)
        wait(lambda: bool(v.getVisibleEdges()), 15000)
        pump(800)
        scale = float(v.Scale)
        vx, vy = float(v.X), float(v.Y)

        def picture():
            """The sheet as the page draws it now (420 x 297 mm of scene, so every stock sheet fits)."""
            pump(800)
            image = QtGui.QImage(int(420 * PX_PER_MM), int(297 * PX_PER_MM), QtGui.QImage.Format_RGB32)
            image.fill(QtGui.QColor("white"))
            painter = QtGui.QPainter(image)
            page.scene().render(painter, QtCore.QRectF(0, 0, image.width(), image.height()),
                                QtCore.QRectF(0, -2970, 4200, 2970))
            painter.end()
            return image

        def changed(a, b, x0, y0, x1, y1):
            """Pixels that differ between two pictures inside a sheet rectangle (mm, Y up)."""
            count = 0
            for px in range(max(0, int(x0 * PX_PER_MM)), min(a.width(), int(x1 * PX_PER_MM))):
                for py in range(max(0, int((297 - y1) * PX_PER_MM)), min(a.height(), int((297 - y0) * PX_PER_MM))):
                    count += int(a.pixel(px, py) != b.pixel(px, py))
            return count

        # ---------------------------------------------------------------- 2. BUG-4703
        for label, name, params in (
                ("Surface Finish", "Fin", {"kind": "surface_finish", "text": "Ra 1.6", "x": mm(vx + 70), "y": mm(vy + 45)}),
                ("Datum Feature", "DatA", {"kind": "datum", "letter": "A", "x": mm(vx - 70), "y": mm(vy + 45)})):
            before = picture()
            run("DRAWING.ANNOTATE", view=view, name=name, **params)
            _idle()
            sym = doc.getObject(name)
            x, y = float(sym.X), float(sym.Y)
            ink = changed(before, picture(), x - 15, y - 15, x + 15, y + 15)
            check("BUG-4703: %s is drawn at its place right after the command" % label, ink > 40,
                  "%d changed pixels within 15 mm of (%.1f, %.1f)" % (ink, x, y))

        # ---------------------------------------------------------------- 3. BUG-4704
        before = picture()
        run("DRAWING.HATCH", action="add", view=view, face="Face0", pattern="diagonal", name="Fill")
        _idle()
        hatch = "Fill"
        half_w, half_h = 40.0 * scale, 25.0 * scale
        ink = changed(before, picture(), vx - half_w + 1, vy - half_h + 1, vx + half_w - 1, vy + half_h - 1)
        check("BUG-4704: the hatch fills the face right after the command", ink > 400,
              "%d changed pixels inside the %.0f x %.0f mm face" % (ink, 2 * half_w, 2 * half_h))
        check("BUG-4704: the hatch object is valid", "Invalid" not in doc.getObject(hatch).State,
              str(doc.getObject(hatch).State))
        count = len(doc.Objects)
        bad = _settled(invoke("DRAWING.HATCH", action="add", view=view, face="Face7", name="NoFace"))
        _idle()
        check("BUG-4704: a face the view does not have is refused by name, nothing is made",
              bad is not None and not bad.succeeded and "Face7" in (bad.message or "") and len(doc.Objects) == count,
              getattr(bad, "message", "no result"))

        # ---------------------------------------------------------------- 4. BUG-4702
        edge = next("Edge%d" % i for i, e in enumerate(doc.getObject(box).Shape.Edges, 1)
                    if abs(e.Length - 80.0) < 1e-6 and all(abs(p.Point.y - 50.0) < 1e-6 and abs(p.Point.z - 20.0) < 1e-6
                                                           for p in e.Vertexes))
        before = picture()
        run("DRAWING.ANNOTATE", kind="weld", view=view, edge="%s.%s" % (box, edge), weld_type="fillet", size="6", name="W")
        _idle()
        symbol, leader = doc.getObject("W"), doc.getObject("WLeader")
        check("BUG-4702: the weld symbol is one of the sheet's views", symbol in doc.getObject(sheet).Views)
        tiles = [o for o in doc.Objects if o.TypeId == "TechDraw::DrawTileWeld" and o.TileParent == symbol]
        arrow = [t for t in tiles if t.TileRow == 0]
        check("BUG-4702: the symbol has TechDraw's two tiles; the arrow-side one carries the fillet and the size",
              len(tiles) == 2 and len(arrow) == 1 and arrow[0].SymbolFile.replace("\\", "/").endswith("/filletUp.svg")
              and arrow[0].LeftText == "6", str([(t.Name, t.TileRow, t.SymbolFile, t.LeftText) for t in tiles]))
        way = [(float(p.x), float(p.y)) for p in leader.WayPoints] if leader is not None else []
        check("BUG-4702: the leader rises from the edge to a knee and then runs level",
              len(way) == 3 and way[1][1] < -1.0 and abs(way[2][1] - way[1][1]) < 1e-6 and way[2][0] > way[1][0] + 1.0,
              str(way))
        if len(way) == 3:
            tip = (vx + float(leader.X) * scale, vy + float(leader.Y) * scale)
            knee = (tip[0] + way[1][0], tip[1] - way[1][1])
            end = (tip[0] + way[2][0], tip[1] - way[2][1])
            after = picture()
            ink = changed(before, after, tip[0] + 2, tip[1] + 2, knee[0] - 2, knee[1] - 2)
            check("BUG-4702: the arrow line is drawn from the edge up to the knee", ink > 20,
                  "%d changed pixels between tip %s and knee %s" % (ink, tip, knee))
            ink = changed(before, after, knee[0] + 1, knee[1] + 1.0, end[0] + 4, knee[1] + 14.0)
            check("BUG-4702: the fillet symbol is drawn over the level part of the leader", ink > 20,
                  "%d changed pixels above the line from %s to %s" % (ink, knee, end))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("P34 E1D DRAWING DATUM GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p34_e1d_drawing_datum_gui_check"):
    sys.exit(main())
