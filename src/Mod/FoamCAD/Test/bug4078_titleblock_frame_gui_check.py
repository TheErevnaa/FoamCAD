# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-4078, the sheet frame and title block stay drawn after Title Block Done
and Refresh.

Both operations run in a worker and come back to the GUI document as a change set. The template restores while the
set is applied and its SVG is empty until then, so redrawing it there (on EditableTexts) blanked the frame and title
block; nothing drew it again. The template is now drawn once the set is applied (ViewProviderTemplate::finishRestoring).

Read on the open page: the drawn size of the template's SVG item and the number of editable text handles.

BUG-3658 (same cause): right after Make Drawing the sheet showed the template's stock "Stainless steel Mat.No. 1.4301"
while the model's part material was already empty. The page as drawn after Make Drawing must equal the page drawn
again from the model (a local rewrite of the same texts redraws it outside any change set).
"""
from job_wait import wait_idle as _idle  # noqa: E402
from job_wait import resolve as _settled  # noqa: E402
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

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

    app = QtWidgets.QApplication.instance()

    def pump(ms=300):
        end = QtCore.QDateTime.currentMSecsSinceEpoch() + ms
        while QtCore.QDateTime.currentMSecsSinceEpoch() < end:
            app.processEvents()
            QtCore.QThread.msleep(5)

    # The scene hands its C++ items back as plain QGraphicsItem wrappers (the SVG item and the title block's
    # text handles are not QtSvgWidgets / Python classes to isinstance), so they are told apart by type().
    SVG_TYPE = 13                                     # QGraphicsSvgItem::Type
    TEXT_FIELD_TYPE = QtWidgets.QGraphicsItem.UserType + 48  # TechDrawGui::UserType::TemplateTextField

    def svg_items(page):
        return [i for i in page.scene().items() if i.type() == SVG_TYPE]

    def drawn(page):
        """(largest SVG item width in scene units, editable text handles) on the page."""
        items = page.scene().items()
        widths = [i.sceneBoundingRect().width() for i in svg_items(page)]
        handles = [i for i in items if i.type() == TEXT_FIELD_TYPE]
        return (max(widths) if widths else 0.0), len(handles)

    def picture(page):
        """The sheet as drawn over the template's SVG item (the frame and title block with their texts)."""
        from PySide6 import QtGui
        svg = svg_items(page)
        if not svg:
            return None
        rect = svg[0].sceneBoundingRect()
        image = QtGui.QImage(int(rect.width()) or 1, int(rect.height()) or 1, QtGui.QImage.Format_ARGB32)
        image.fill(0)
        painter = QtGui.QPainter(image)
        page.scene().render(painter, QtCore.QRectF(image.rect()), rect)
        painter.end()
        return image

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    doc = FoamApp.newDocument("BUG4078")
    try:
        FoamApp.setActiveDocument(doc.Name)
        box = run("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(100), width=mm(40),
                  height=mm(30)).created[0].identifier
        sheet = run("DRAWING.NEW_SHEET", name="Sheet").created[0].identifier
        run("DRAWING.VIEW.BASE", sheet=sheet, source=[box], direction="front")
        _idle()
        FoamGui.activeDocument().getObject(sheet).doubleClicked()
        pump(1500)
        pages = drawing_sheet_pick.page_views()
        check("the sheet page is open", bool(pages))
        page = pages[0]
        width0, handles0 = drawn(page)
        check("the frame and title block are drawn on a new sheet", width0 > 1000.0 and handles0 > 0,
              "svg width %.0f, %d handles" % (width0, handles0))

        template = doc.getObject(sheet).Template
        key = sorted(dict(template.EditableTexts))[0]
        run("DRAWING.TITLEBLOCK.SET", sheet=sheet, fields={key: "P7 Flange Plate"})  # what Title Block Done sends
        _idle()
        pump(800)
        width1, handles1 = drawn(page)
        check("after Title Block Done the frame and title block are still drawn",
              width1 > 1000.0 and handles1 == handles0, "svg width %.0f, %d handles" % (width1, handles1))
        check("and the typed text is in the model", dict(template.EditableTexts).get(key) == "P7 Flange Plate")

        run("DRAWING.REFRESH", sheet=sheet)
        _idle()
        pump(800)
        width2, handles2 = drawn(page)
        check("BUG-4078: after Refresh the frame and title block are still drawn",
              width2 > 1000.0 and handles2 == handles0, "svg width %.0f, %d handles" % (width2, handles2))

        # BUG-3658: Make Drawing (sheet, views and the title block's first fill come back from the worker)
        made = run("DRAWING.MAKE", source=[box], name="Made")
        made_sheet = next(a.payload["sheet"] for a in made.artifacts if a.kind == "drawing_make")
        _idle()
        FoamGui.activeDocument().getObject(made_sheet).doubleClicked()
        pump(1500)
        made_pages = drawing_sheet_pick.page_views(doc.getObject(made_sheet).Label)
        check("the Make Drawing sheet is open", bool(made_pages))
        made_page = made_pages[0]
        made_tpl = doc.getObject(made_sheet).Template
        material = dict(made_tpl.EditableTexts).get("part_material")
        check("BUG-3658: the model's part material is empty after Make Drawing", material == "", repr(material))
        as_made = picture(made_page)
        texts = dict(made_tpl.EditableTexts)
        made_tpl.EditableTexts = dict(texts, part_material="x")  # a local write redraws from the model
        made_tpl.EditableTexts = texts
        pump(500)
        from_model = picture(made_page)
        check("BUG-3658: the sheet as drawn after Make Drawing is the sheet the model gives (no stock text)",
              as_made is not None and from_model is not None and as_made == from_model)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("the check ran to the end", False)
    finally:
        _idle()
        FoamApp.closeDocument(doc.Name)
    print("BUG4078 GUI: %d passed, %d failed" % (passed, failed), flush=True)


main()
