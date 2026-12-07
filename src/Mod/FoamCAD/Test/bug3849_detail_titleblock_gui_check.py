# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-3849, drafting names and numbers in the live GUI session.

1. DRAWING.VIEW.DETAIL ``at`` as plain numbers ([50, 0, 15], mm, the document unit) commits a Detail in the GUI
   process, one undo step, drawn on the open sheet, centred on the same model point as the Quantity form
   (["50 mm", "0 mm", "15 mm"]). A two-number point and a non-number are still refused with a plain message.
2. DRAWING.TITLEBLOCK.SET takes the everyday field names (approved_by, drawn_by, owner, revision, and the other
   common spellings: designer, company, rev, dwg_no, sheet) and writes the template's own fields.

Both run through ``Gui.commands.invoke``, the path the MCP ``session_execute`` and the ribbon forms use. A 500 ms
guard closes and records any modal dialog; one recorded modal fails the run.
"""
from job_wait import wait_idle as _idle  # noqa: E402
from job_wait import resolve as _settled  # noqa: E402
import json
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

    def submit(operation, **params):
        return _settled(invoke(operation, **params))

    def run(operation, **params):
        result = submit(operation, **params)
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    app = QtWidgets.QApplication.instance()

    def pump(ms=300):
        end = QtCore.QDateTime.currentMSecsSinceEpoch() + ms
        while QtCore.QDateTime.currentMSecsSinceEpoch() < end:
            app.processEvents()
            QtCore.QThread.msleep(5)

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

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    doc = FoamApp.newDocument("BUG3849")
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        box = run("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(100), width=mm(40),
                  height=mm(30)).created[0].identifier
        sheet = run("DRAWING.NEW_SHEET", name="Sheet").created[0].identifier
        run("DRAWING.VIEW.BASE", sheet=sheet, source=[box], direction="front")
        _idle()
        base = next(o.Name for o in doc.Objects if o.TypeId == "TechDraw::DrawViewPart")
        FoamGui.activeDocument().getObject(sheet).doubleClicked()
        pump(1500)
        pages = drawing_sheet_pick.page_views()
        check("the sheet page is open", bool(pages))
        items0 = len(pages[0].scene().items()) if pages else 0

        # ---- 1. DETAIL at as plain numbers
        details_before = [o.Name for o in doc.Objects if o.TypeId == "TechDraw::DrawViewDetail"]
        undo0 = doc.UndoCount
        plain = submit("DRAWING.VIEW.DETAIL", base=base, at=[50, 0, 15], radius=mm(10), name="DetailPlain")
        _idle()
        pump(800)
        check("BUG-3849: DETAIL at=[50, 0, 15] (plain numbers) commits",
              plain is not None and plain.succeeded, getattr(plain, "message", "no result"))
        made = [o for o in doc.Objects if o.TypeId == "TechDraw::DrawViewDetail" and o.Name not in details_before]
        check("a Detail view is in the document", len(made) == 1, [o.Name for o in made])
        check("one undo step", doc.UndoCount == undo0 + 1, "%d -> %d" % (undo0, doc.UndoCount))
        anchor_plain = json.loads(getattr(made[0], "FcAnchorModel", "null")) if made else None
        check("the detail is centred on the model point [50, 0, 15] mm", anchor_plain == [50.0, 0.0, 15.0],
              anchor_plain)
        page = (drawing_sheet_pick.page_views() or [None])[0]
        items1 = len(page.scene().items()) if page is not None else 0
        check("the detail is drawn on the open sheet (scene items %d -> %d)" % (items0, items1), items1 > items0)

        quantity = submit("DRAWING.VIEW.DETAIL", base=base, at=["50 mm", "0 mm", "15 mm"], radius=mm(10),
                          name="DetailQty")
        _idle()
        both = [o for o in doc.Objects if o.TypeId == "TechDraw::DrawViewDetail" and o.Name not in details_before]
        anchors = sorted(getattr(o, "FcAnchor", "") for o in both)
        check("the Quantity form still commits", quantity is not None and quantity.succeeded,
              getattr(quantity, "message", "no result"))
        check("plain numbers and Quantities give the same anchor on the base view",
              len(both) == 2 and anchors[0] == anchors[1], anchors)

        for bad, why in (([50, 0], "two numbers"), ([50, 0, "ten"], "a word")):
            undo = doc.UndoCount
            result = submit("DRAWING.VIEW.DETAIL", base=base, at=bad, radius=mm(10))
            message = getattr(result, "message", "") or ""
            check("a bad point (%s) is still refused with a plain message, no undo step" % why,
                  result is not None and not result.succeeded and "at must be" in message
                  and doc.UndoCount == undo, message[:160])

        # ---- 2. title-block field names
        template = doc.getObject(sheet).Template
        run("DRAWING.TITLEBLOCK.SET", sheet=sheet, fields={
            "drawn_by": "K. S.", "approved_by": "QA", "owner": "Foam Ltd", "revision": "B"})
        _idle()
        texts = dict(template.EditableTexts)
        check("BUG-3849: drawn_by, approved_by, owner and revision fill the template's fields",
              (texts.get("creator"), texts.get("approval_person"), texts.get("legal_owner_1"),
               texts.get("revision_index")) == ("K. S.", "QA", "Foam Ltd", "B"),
              {k: texts.get(k) for k in ("creator", "approval_person", "legal_owner_1", "revision_index")})
        run("DRAWING.TITLEBLOCK.SET", sheet=sheet, fields={
            "designer": "A. B.", "company": "Foam GmbH", "rev": "C", "dwg_no": "FC-3849", "sheet": "1 / 2"})
        _idle()
        texts = dict(template.EditableTexts)
        check("the other common spellings fill the same fields",
              (texts.get("creator"), texts.get("legal_owner_1"), texts.get("revision_index"),
               texts.get("drawing_number"), texts.get("sheet_number")) == ("A. B.", "Foam GmbH", "C", "FC-3849",
                                                                           "1 / 2"),
              {k: texts.get(k) for k in ("creator", "legal_owner_1", "revision_index", "drawing_number",
                                         "sheet_number")})
        unknown = submit("DRAWING.TITLEBLOCK.SET", sheet=sheet, fields={"colour": "red"})
        check("a field the template does not have is still refused",
              unknown is not None and not unknown.succeeded, getattr(unknown, "message", "")[:160])
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("the check ran to the end", False)
    finally:
        _idle()
        modal_guard.stop()
        FoamApp.closeDocument(doc.Name)
    check("no modal dialog appeared (%d): %s" % (len(modals), modals[:2]), not modals)
    print("BUG3849 GUI: %d passed, %d failed" % (passed, failed), flush=True)


main()
