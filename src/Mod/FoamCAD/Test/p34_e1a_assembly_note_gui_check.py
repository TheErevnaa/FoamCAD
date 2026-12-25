# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-034 E1-A, BUG-4708 / BUG-4709 / BUG-4706.

The engineer's route: two bodies, one inserted into an assembly, Mate. A face picked on the body the assembly
does not hold gets a short whole message and an Insert button (never the operation's own text); Insert puts it
in and the mate is made; the same two components are mated a second time. The reference fields read
"<Body label> / Face N" while the operation gets the stored reference. Make Component and Move to assembly put
a loose body into the assembly. A drawing Note takes a font and a text size from its panel.
"""
from job_wait import wait_idle as _idle  # noqa: E402 - let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - a routed command's result, once it ended
import os
import sys
import tempfile
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from Gui import options_host
    from foamcad.drawing import dims_ext
    from foamcad.facade import Quantity

    output = Path(os.environ.get("P24_CHECK_EVIDENCE") or os.path.join(tempfile.gettempdir(),
                                                                       "foamcad-p34_e1a_assembly_note_gui_check"))
    output.mkdir(parents=True, exist_ok=True)
    passed = failed = 0
    Q = QtCore.Qt

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, ("  (%s)" % (detail,)) if detail != "" else ""),
              flush=True)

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

    def card():
        return next((d for d in window.findChildren(QtWidgets.QDialog)
                     if d.objectName() == "FoamCADAssemblyMateCard" and d.isVisible()), None)

    def joints():
        return [o for o in doc.Objects if getattr(o, "JointType", None)]

    def links(source=None):
        return [o for o in doc.Objects if o.TypeId in ("App::Link", "Assembly::AssemblyLink")
                and (source is None or o.LinkedObject is source)]

    def shown(obj):
        return bool(obj.ViewObject.Visibility)

    def select(obj, sub=""):
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, obj.Name, sub)
        pump(120)

    def form(tool_id):
        wait(lambda: getattr(options_host._find(), "_foamcad_tool_id", None) == tool_id)
        dock = options_host._find()
        return dock if getattr(dock, "_foamcad_tool_id", None) == tool_id else None

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    doc = FoamApp.newDocument("E1AMate")
    try:
        FoamApp.setActiveDocument(doc.Name)
        names = [run("CAD.PRIMITIVE.CREATE", kind="box", name=n, length=mm(10), width=mm(10), height=mm(10),
                     position=[mm(x), mm(0), mm(0)]).created[0].identifier  # four bodies side by side
                 for n, x in (("PlateA", 0), ("PlateB", 30), ("PlateC", 60), ("PlateD", 90))]
        a, b, c, d = (doc.getObject(n) for n in names)
        b.Label = "Cover plate"
        asm_name = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        asm = doc.getObject(asm_name)
        _idle()

        # ---- BUG-4708 (1): Insert hides the body its occurrence stands for
        inserted = run("CAD.ASSEMBLY.INSERT", assembly=asm_name, source=a.Name, name="LA", fix_first=True)
        _idle()
        la = doc.getObject(inserted.created[0].identifier)
        check("BUG-4708: Insert Part hides the source body; its occurrence is shown",
              not shown(a) and shown(la), "source shown %s, occurrence shown %s" % (shown(a), shown(la)))
        undo = len(doc.UndoNames)

        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        view.fitAll()
        select(asm)
        count = len(joints())
        from Gui import options_host
        options_host.launched(True)  # OD-1: as started by a double click, for the two mates below (BUG-4953)
        FoamGui.runCommand("FoamCAD_AssemblyMate")
        wait(lambda: card() is not None)
        dialog = card()
        check("Mate opens its card", dialog is not None)
        refs = [dialog.findChild(QtWidgets.QLineEdit, "FoamCADMateRef%d" % i) for i in (1, 2)]
        status = dialog.findChild(QtWidgets.QLabel, "FoamCADMateStatus")
        insert = dialog.findChild(QtWidgets.QPushButton, "FoamCADMateInsertLoose")
        kind = dialog.findChild(QtWidgets.QComboBox, "FoamCADMateType")
        ok = dialog.findChild(QtWidgets.QPushButton, "FoamCADCardOk")
        check("the card has the Insert button, hidden while every reference is in the assembly",
              insert is not None and not insert.isVisible())

        # ---- BUG-4709: the field shows "<label> / Face N"; the stored reference goes to the operation
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, la.Name, "Face2")
        pump(150)
        stored = dialog._foamcad_references()
        check("BUG-4709: reference 1 reads '<component> / Face 2'", refs[0].text() == "%s / Face 2" % la.Label,
              refs[0].text())
        check("BUG-4709: the stored reference is still the element name", stored[0].endswith("%s.Face2" % la.Name),
              stored[0])

        # ---- BUG-4708 (4): a face of a body the assembly does not hold
        FoamGui.Selection.addSelection(doc.Name, b.Name, "Face1")
        pump(400)
        message = status.text()
        check("BUG-4709: reference 2 reads '<Body label> / Face 1'", refs[1].text() == "Cover plate / Face 1",
              refs[1].text())
        check("BUG-4708: the loose body gets the short message",
              message == "Cover plate is not in the assembly: insert it first.", message)
        check("BUG-4708: no operation id or internal text in the card",
              "CAD." not in message and "is not inside assembly" not in message and "Asm" not in message, message)
        check("BUG-4708: the message is shown whole (the label is as tall as its wrapped text)",
              status.isVisible() and status.height() >= status.heightForWidth(status.width()) > 0,
              "height %d, needs %d at width %d" % (status.height(), status.heightForWidth(status.width()),
                                                   status.width()))
        check("BUG-4708: an Insert button names the body", insert.isVisible() and insert.text() == "Insert Cover plate",
              insert.text())
        ok.setFocus()
        QtTest.QTest.keyClick(ok, Q.Key_Return)
        pump(400)
        check("BUG-4708: Enter on a loose reference makes no joint and keeps the short message",
              len(joints()) == count and "insert it first" in status.text() and "CAD." not in status.text(),
              status.text())
        dialog.grab().save(str(output / "mate-loose-body.png"))

        QtTest.QTest.mouseClick(insert, Q.LeftButton)
        wait(lambda: len(links(b)) == 1 and not insert.isVisible(), 15000)
        _idle()
        pump(300)
        lb = (links(b) or [None])[0]
        stored = dialog._foamcad_references()
        check("BUG-4708: Insert puts the body into the assembly and hides the original",
              lb is not None and lb in asm.Group and not shown(b), "links %s" % [o.Name for o in links(b)])
        check("BUG-4708: the picked face follows the new occurrence",
              lb is not None and stored[1].startswith(lb.Name + ".") and stored[1].endswith("Face1")
              and refs[1].text().endswith("/ Face 1"), "%r shown %r" % (stored[1], refs[1].text()))
        check("BUG-4708: the message and the Insert button are gone",
              not insert.isVisible() and "insert it first" not in status.text(), status.text())
        check("BUG-4708: the occurrence stands where the body stood",
              lb is not None and abs(lb.Placement.Base.x - 30.0) < 1e-6, str(getattr(lb, "Placement", None)))

        kind.setCurrentIndex(kind.findData("Coincident"))
        pump(500)
        ok.setFocus()
        QtTest.QTest.keyClick(ok, Q.Key_Return)
        wait(lambda: "created" in status.text(), 15000)
        _idle()
        check("the Coincident mate is made", len(joints()) == count + 1, status.text())

        # ---- the engineer's second step: mate the same two components again
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, la.Name, "Face6")
        pump(150)
        FoamGui.Selection.addSelection(doc.Name, lb.Name, "Face6")
        pump(300)
        kind.setCurrentIndex(kind.findData("Parallel"))
        pump(500)
        check("the second pair is on the components: no loose message",
              not insert.isVisible() and "insert it first" not in status.text(), status.text())
        ok.setFocus()
        QtTest.QTest.keyClick(ok, Q.Key_Return)
        wait(lambda: len(joints()) == count + 2, 15000)
        _idle()
        check("BUG-4708: mating the same components again applies the constraint",
              len(joints()) == count + 2 and "created" in status.text(), status.text())
        QtTest.QTest.keyClick(dialog, Q.Key_Escape)
        wait(lambda: card() is None)
        options_host.launched(False)

        # ---- BUG-4708 (3): Move to assembly accepts a loose body
        select(c)
        FoamGui.runCommand("FoamCAD_AssemblyReparent")
        dock = form("AssemblyReparent")
        check("BUG-4708: Move to assembly opens its form for a loose body", dock is not None)
        if dock is not None:
            _settled(dock._foamcad_apply())
            _idle()
            pump(300)
        lc = (links(c) or [None])[0]
        check("BUG-4708: the loose body is now a component of the assembly, where it stood; the original is hidden",
              lc is not None and lc in asm.Group and not shown(c) and abs(lc.Placement.Base.x - 60.0) < 1e-6,
              "links %s" % [o.Name for o in links(c)])
        QtTest.QTest.keyClick(window, Q.Key_Escape)
        pump(200)

        # ---- BUG-4708 (2): Make Component joins the assembly in use
        select(d)
        FoamGui.runCommand("FoamCAD_MakeComponent")
        dock = form("MakeComponent")
        check("Make Component opens its form", dock is not None)
        if dock is not None:
            dock._foamcad_fields["label"][0].setText("Bracket")
            _settled(dock._foamcad_apply())
            _idle()
            pump(300)
        part = next((o for o in doc.Objects if o.TypeId == "App::Part" and o.Label == "Bracket"), None)
        occurrence = (links(part) or [None])[0] if part is not None else None
        check("BUG-4708: the new component is put into the assembly",
              part is not None and occurrence is not None and occurrence in asm.Group and d in part.Group,
              "component %s, occurrence %s" % (getattr(part, "Name", None), getattr(occurrence, "Name", None)))
        QtTest.QTest.keyClick(window, Q.Key_Escape)
        pump(200)
        check("the route added undo steps (each command one)", len(doc.UndoNames) > undo,
              "%d -> %d" % (undo, len(doc.UndoNames)))

        # ---- BUG-4706: a Note with a font and a text size
        run("DRAWING.NEW_SHEET", name="E1ASheet")
        _idle()
        FoamGui.Selection.clearSelection()

        def note(text, font=None, size=None):
            before = {o.Name for o in doc.Objects if o.TypeId == "TechDraw::DrawRichAnno"}
            FoamGui.runCommand("FoamCAD_DrawingNote")
            dock = form("Drawing_annotate")
            fields = dock._foamcad_fields
            if font is None:  # asked once, on the first note: the two fields are there
                check("BUG-4706: the Note panel has Font and Text size", "font" in fields and "text_height" in fields,
                      sorted(fields))
                check("BUG-4706: Font offers the installed fonts; the default is (none)",
                      fields["font"][0].currentText() == "(none)" and fields["font"][0].findText("Arial") >= 0
                      and fields["text_height"][0].value() == 0.0,
                      "%r, %d fonts" % (fields["font"][0].currentText(), fields["font"][0].count()))
            fields["text"][0].setText(text)
            fields["font"][0].setCurrentIndex(fields["font"][0].findText(font or "(none)"))
            fields["text_height"][0].setValue(size or 0.0)
            pump(150)
            _settled(dock._foamcad_apply())
            _idle()
            pump(300)
            QtTest.QTest.keyClick(window, Q.Key_Escape)
            pump(200)
            new = [o for o in doc.Objects if o.TypeId == "TechDraw::DrawRichAnno" and o.Name not in before]
            return new[0] if new else None

        plain = note("DEBURR ALL EDGES")
        check("BUG-4706: a note with the defaults is drawn as before",
              plain is not None and plain.AnnoText == dims_ext.rich_html("DEBURR ALL EDGES"),
              getattr(plain, "AnnoText", None))
        styled = note("BREAK SHARP CORNERS", "Arial", 7.0)
        text = getattr(styled, "AnnoText", "")
        check("BUG-4706: the note carries the chosen font", "font-family:'Arial'" in text, text)
        check("BUG-4706: the note carries the chosen text size",
              "font-size:%dpt;" % dims_ext.label_points(7.0) in text
              and dims_ext.label_points(7.0) > dims_ext.label_points(None), text)
        check("BUG-4706: font and size are kept on the annotation",
              styled is not None and getattr(styled, "FcFont", None) == "Arial"
              and getattr(styled, "FcTextSize", None) == "7",
              "%r %r" % (getattr(styled, "FcFont", None), getattr(styled, "FcTextSize", None)))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        dialog = card()
        if dialog is not None:
            dialog.reject()
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("P34 E1-A ASSEMBLY NOTE GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p34_e1a_assembly_note_gui_check"):
    sys.exit(main())
