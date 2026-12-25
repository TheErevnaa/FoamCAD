# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-034 step E2, the small requests of the engineer's test (items 17, 4,
14 and 11), each on the engineer's route.

1. Item 17: Prepare > Enclosure's menu starts with "Box (Rectangular) Enclosure"; it opens the Create Enclosure
   panel with Shape = Box, as the button itself does.
2. Item 4: the Keyboard shortcuts dialog's Conflicts line writes keys pressed in turn as "G then A".
3. Item 14: Sketch > Modify > Mirror, greyed with nothing selected, says what to select; armed, the status line asks
   for the mirror line; another sketch tool keeps the general line.
4. Item 11: the Drafting Text panel has Font and Size, opening on what a new text gets; a text made with both changed
   has them (one undo step), and one made with neither touched keeps the defaults.
5. Item 11: the Drawing Dimension panel has Font and Text size, opening on what a new dimension gets; a dimension
   made with both changed has them in its view properties.

The greyed Mirror tooltip (first check of part 3) needs ``e2s-pending.patch`` applied to ``Gui/ribbon.py``.
"""
from job_wait import wait_idle as _idle  # noqa: E402 - let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from Gui import drawing_panels, drawing_sheet_pick, ribbon, shortcuts, sketch_tool_settings, statusbar
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, ("  (%s)" % (detail,)) if detail != "" else ""),
              flush=True)
        return bool(condition)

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

    def part(label, body):
        """One item; a failure inside it is that item's, and the next item still runs."""
        try:
            body()
        except Exception:
            traceback.print_exc()
            check("%s completes without exception" % label, False)

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def options():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock if dock is not None and dock.isVisible() else None

    def close_options():
        dock = options()
        if dock is not None:
            dock._foamcad_close()
            pump(300)

    doc = FoamApp.newDocument("P34E2S")
    FoamApp.setActiveDocument(doc.Name)
    box = run("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(80), width=mm(50),
              height=mm(20)).created[0].identifier
    _idle()

    # ---------------------------------------------------------------- 1. item 17
    def enclosure_menu():
        buttons = [b for b in window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_EnclosureBox")
                   if getattr(b, "_foamcad_menu", None) is not None]
        if not check("item 17: the Enclosure button has its menu", len(buttons) >= 1, len(buttons)):
            return
        menu = buttons[0]._foamcad_menu
        names = [(a.objectName(), a.text()) for a in menu.actions()]
        check("item 17: the menu starts with Box (Rectangular) Enclosure, then the other three",
              names[:1] == [("FoamCADRibbonMenu_FoamCAD_EnclosureBox", "Box (Rectangular) Enclosure")]
              and [n for n, _t in names[1:]] == ["FoamCADRibbonMenu_FoamCAD_Enclosure" + k
                                                 for k in ("Cylinder", "Sphere", "Custom")], names)
        check("item 17: the entry has the button's own icon (one tool, one icon)",
              menu.actions()[0].icon().cacheKey() == buttons[0].icon().cacheKey()
              or menu.actions()[0].icon().pixmap(16, 16).toImage() == buttons[0].icon().pixmap(16, 16).toImage())

        def panel_state():
            dock = options()
            shape = dock._foamcad_fields["shape"][0].currentText() if dock is not None else None
            return (getattr(dock, "_foamcad_tool_id", None), dock.windowTitle() if dock is not None else None, shape)

        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, box)
        pump(400)
        menu.aboutToShow.emit()
        pump(100)
        check("item 17: the entry is enabled with a body selected", menu.actions()[0].isEnabled())
        menu.actions()[0].trigger()
        wait(lambda: options() is not None, 5000)
        from_menu = panel_state()
        check("item 17: the entry opens the Create Enclosure panel with Shape = Box",
              from_menu[0] == "Enclosure" and "Create Enclosure" in str(from_menu[1]) and from_menu[2] == "Box",
              from_menu)
        close_options()
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, box)
        pump(400)
        buttons[0].click()
        wait(lambda: options() is not None, 5000)
        check("item 17: the button itself still opens the same panel with Shape = Box", panel_state() == from_menu,
              panel_state())
        close_options()
        FoamGui.Selection.clearSelection()

    part("item 17", enclosure_menu)

    # ---------------------------------------------------------------- 2. item 4
    def conflicts_line():
        real_rows = shortcuts.rows
        clashes = shortcuts.find_conflicts(real_rows())
        in_turn = [keys for keys in clashes if shortcuts.spoken(keys) != keys]
        print("  conflicts in this build: %d, of them keys pressed in turn: %s" % (len(clashes), in_turn), flush=True)
        if not in_turn:
            # A session on the default tab set has no such conflict of its own (none at all on ERE-3, 2026-12-15),
            # so the dialog is given one: two made commands on "G, A" added to the rows it reads.
            made = [("Check", "G, A", "First made command", "P34E2S_MadeOne"),
                    ("Check", "G, A", "Second made command", "P34E2S_MadeTwo")]
            shortcuts.rows = lambda: real_rows() + made
            clashes = shortcuts.find_conflicts(shortcuts.rows())
            in_turn = [keys for keys in clashes if shortcuts.spoken(keys) != keys]
            print("  with the made pair: %d, in turn: %s" % (len(clashes), in_turn), flush=True)
        bound = shortcuts.rows()
        seen = {}

        def read():
            dialog = window.findChild(QtWidgets.QDialog, "FoamCADKeyboardShortcuts")
            if dialog is None:
                return
            label = dialog.findChild(QtWidgets.QLabel, "FoamCADShortcutConflicts")
            seen["text"] = label.text() if label is not None else None
            dialog.reject()

        QtCore.QTimer.singleShot(800, read)
        try:
            shortcuts.show_dialog(window)  # modal; `read` closes it
        finally:
            shortcuts.rows = real_rows
        text = seen.get("text")
        check("item 4: the dialog showed its Conflicts line", bool(text), text)
        text = text or ""
        check("item 4: the line is the one conflicts_text gives for this build's shortcuts",
              text == shortcuts.conflicts_text(clashes, shortcuts.taken_sequences(bound)), text[:200])
        check("item 4: there is a conflict between keys pressed in turn to show (the build's own or the made pair)",
              bool(in_turn), in_turn)
        check("item 4: every such conflict reads \"G then A\", none \"G, A\"",
              all(shortcuts.spoken(keys) + " = " in text and keys + " = " not in text for keys in in_turn),
              [shortcuts.spoken(keys) for keys in in_turn][:6])

    part("item 4", conflicts_line)

    # ---------------------------------------------------------------- 3. item 14
    def mirror_prompt():
        import Part
        import SketcherGui

        sketch = doc.addObject("Sketcher::SketchObject", "MirrorSketch")
        corners = [FoamApp.Vector(10, 10, 0), FoamApp.Vector(30, 10, 0), FoamApp.Vector(30, 25, 0),
                   FoamApp.Vector(10, 25, 0)]
        for i in range(4):
            sketch.addGeometry(Part.LineSegment(corners[i], corners[(i + 1) % 4]), False)
        doc.recompute()
        gui = FoamGui.getDocument(doc.Name)
        gui.setEdit(sketch.Name)
        pump(1200)
        try:
            FoamGui.Selection.clearSelection()
            pump(600)
            reason = ribbon._unavailable_reason("Sketcher_Symmetry")
            check("item 14 (needs e2s-pending.patch): greyed Mirror says to select sketch geometry to mirror",
                  "select sketch geometry to mirror" in reason, reason)
            buttons = window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_Sketcher_Symmetry")
            print("  Mirror button(s): %s" % [(b.isEnabled(), b.toolTip()[-120:]) for b in buttons], flush=True)
            FoamGui.Selection.addSelection(doc.Name, sketch.Name, "Edge1")
            pump(600)
            FoamGui.runCommand("Sketcher_Symmetry", 0)
            wait(lambda: SketcherGui.activeTool() == "DSH_Symmetry"
                 and statusbar._TOOL_CONTEXT[0] == sketch_tool_settings.TOOL_ID, 5000)
            check("item 14: Mirror arms with one edge selected", SketcherGui.activeTool() == "DSH_Symmetry",
                  SketcherGui.activeTool())
            context = list(statusbar._TOOL_CONTEXT)
            check("item 14: the armed tool's status line asks for the mirror line",
                  context == [sketch_tool_settings.TOOL_ID, "Mirror: pick the mirror line, axis or point."], context)
            zone = window.statusBar().findChild(QtWidgets.QLabel, "FoamCADPromptZone")
            shown = (getattr(zone, "_full_text", "") or zone.text()) if zone is not None else None
            check("item 14: the status bar shows that line", "mirror line" in str(shown), shown)
            FoamGui.Selection.clearSelection()
            FoamGui.runCommand("Sketcher_CreateRectangle", 0)
            wait(lambda: SketcherGui.activeTool() not in ("", "DSH_Symmetry")
                 and statusbar._TOOL_CONTEXT[0] == sketch_tool_settings.TOOL_ID, 5000)
            pump(400)
            context = list(statusbar._TOOL_CONTEXT)
            check("item 14: another sketch tool (Rectangle) keeps the general line",
                  context[0] == sketch_tool_settings.TOOL_ID and context[1].startswith("Sketch tool: type values"),
                  (SketcherGui.activeTool(), context))
        finally:
            gui.resetEdit()
            pump(600)

    part("item 14", mirror_prompt)

    # ---------------------------------------------------------------- 4. item 11, Drafting Text
    def draft_text():
        pump(2500)  # the ribbon imports the Draft tools about a second after the first document
        if "Draft_Text" not in FoamGui.listCommands():
            import DraftTools  # noqa: F401
        import DraftGui  # noqa: F401 - the toolbar the Draft commands use
        import WorkingPlane
        from draftutils import params

        default_font, default_size = str(params.get_param("textfont")), float(params.get_param("textheight"))
        WorkingPlane.get_working_plane().set_to_top()

        def make_text(words, font=None, size=None):
            """Text, point 10,10, the words, Create Text; returns (new objects, panel state read before typing)."""
            before = {o.Name for o in doc.Objects}
            FoamGui.runCommand("Draft_Text", 0)
            pump(900)
            toolbar = FoamGui.draftToolBar
            font_box = toolbar.baseWidget.findChild(QtWidgets.QFontComboBox, "FoamCADDraftPlacement_font")
            size_box = toolbar.baseWidget.findChild(QtWidgets.QDoubleSpinBox, "FoamCADDraftPlacement_size")
            state = None if font_box is None or size_box is None else (
                font_box.currentFont().family(), size_box.value(), font_box.isVisible() and size_box.isVisible())
            if font is not None and font_box is not None:
                font_box.setCurrentFont(QtGui.QFont(font))
            if size is not None and size_box is not None:
                size_box.setValue(size)
            pump(100)
            point = toolbar.xValue
            point.setFocus()
            point.selectAll()
            QtTest.QTest.keyClicks(point, "10,10")
            pump(100)
            QtTest.QTest.keyClick(point, QtCore.Qt.Key_Return)
            pump(500)
            toolbar.textValue.setPlainText(words)
            pump(100)
            toolbar.textOkButton.click()
            pump(900)
            return [o for o in doc.Objects if o.Name not in before], state

        try:
            other = next(f for f in ("Consolas", "Courier New", "Times New Roman", "Verdana")
                         if f != default_font and f in QtGui.QFontDatabase.families())
            undo = doc.UndoCount
            made, state = make_text("Hello", font=other, size=7.0)
            check("item 11: the Text panel shows Font and Size", state is not None and state[2], state)
            check("item 11: they open on what a new text gets (%s, %.2f mm)" % (default_font, default_size),
                  state is not None and abs(state[1] - default_size) < 1e-6
                  and state[0] in (default_font, QtGui.QFontInfo(QtGui.QFont(default_font)).family()), state)
            texts = [o for o in made if hasattr(getattr(o, "ViewObject", None), "FontName")]
            got = [(o.Name, o.ViewObject.FontName, float(o.ViewObject.FontSize)) for o in texts]
            check("item 11: the text made with Font and Size changed has them",
                  len(texts) == 1 and got[0][1:] == (other, 7.0), got)
            check("item 11: making that text is one undo step", doc.UndoCount == undo + 1,
                  "%d -> %d" % (undo, doc.UndoCount))
            made, _state = make_text("Plain")
            got = [(o.Name, o.ViewObject.FontName, float(o.ViewObject.FontSize)) for o in made
                   if hasattr(getattr(o, "ViewObject", None), "FontName")]
            check("item 11: a text made with neither touched keeps the defaults",
                  len(got) == 1 and got[0][1] == default_font and abs(got[0][2] - default_size) < 1e-6, got)
        finally:
            try:
                FoamGui.draftToolBar.escape()
            except Exception:  # noqa: BLE001 - no tool was left running
                pass
            FoamGui.Control.closeDialog()
            pump(400)

    part("item 11 (Drafting Text)", draft_text)

    # ---------------------------------------------------------------- 5. item 11, Drawing Dimension
    def drawing_dimension():
        sheet = run("DRAWING.NEW_SHEET", name="Sheet").created[0].identifier
        view = run("DRAWING.VIEW.BASE", sheet=sheet, source=[box], direction="top").created[0].identifier
        _idle()
        FoamGui.activeDocument().getObject(sheet).doubleClicked()
        wait(lambda: bool(drawing_sheet_pick.page_views()), 5000)
        wait(lambda: bool(doc.getObject(view).getVisibleEdges()), 15000)
        pump(800)
        edge = next("Edge%d" % i for i, e in enumerate(doc.getObject(box).Shape.Edges, 1)
                    if abs(e.Length - 80.0) < 1e-6 and all(abs(p.Point.y - 50.0) < 1e-6 and abs(p.Point.z - 20.0) < 1e-6
                                                           for p in e.Vertexes))
        default_font, default_size = drawing_panels._dimension_font_defaults()
        FoamGui.Selection.clearSelection()
        dock = drawing_panels.open_dimension()
        pump(600)
        dock = dock or options()
        try:
            fields = dock._foamcad_fields
            if not check("item 11: the Drawing Dimension panel has Font and Text size",
                         "font" in fields and "font_size" in fields, sorted(fields)):
                return
            font_box, size_box = fields["font"][0], fields["font_size"][0]
            check("item 11: they open on what a new dimension gets (%s, %.2f mm)" % (default_font, default_size),
                  font_box.currentText() == default_font and abs(size_box.value() - default_size) < 1e-6,
                  (font_box.currentText(), size_box.value()))
            other = next(font_box.itemText(i) for i in range(font_box.count())
                         if font_box.itemText(i) in ("Arial", "Consolas", "Courier New", "Verdana")
                         and font_box.itemText(i) != default_font)
            font_box.setCurrentIndex(font_box.findText(other))
            size_box.setValue(3.5)
            if hasattr(fields["view"][0], "setCurrentText"):
                fields["view"][0].setCurrentText(view)
            fields["edge"][0].setText("%s.%s" % (box, edge))
            pump(200)
            undo = doc.UndoCount
            dock._foamcad_apply_button.click()
            wait(lambda: any(o.TypeId == "TechDraw::DrawViewDimension" for o in doc.Objects), 30000)
            _idle()
            pump(800)
            dims = [o for o in doc.Objects if o.TypeId == "TechDraw::DrawViewDimension"]
            got = [(d.Name, d.ViewObject.Font, float(d.ViewObject.Fontsize)) for d in dims]
            check("item 11: the dimension made with Font and Text size changed has them in its view properties",
                  len(dims) == 1 and got[0][1:] == (other, 3.5), got)
            check("item 11: making that dimension is one undo step", doc.UndoCount == undo + 1,
                  "%d -> %d" % (undo, doc.UndoCount))
            check("item 11: the dimension reads 80", bool(dims) and abs(dims[0].getRawValue() - 80.0) < 1e-6,
                  dims[0].getRawValue() if dims else None)
        finally:
            close_options()

    part("item 11 (Drawing Dimension)", drawing_dimension)

    if FoamApp.getDocument(doc.Name):
        FoamApp.closeDocument(doc.Name)
    print("P34 E2S SMALL REQUESTS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p34_e2s_small_requests_gui_check"):
    sys.exit(main())
