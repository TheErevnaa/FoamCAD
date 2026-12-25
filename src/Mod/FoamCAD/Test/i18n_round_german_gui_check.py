# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCAD started in German: panels whose texts PLAN-037 changed show them in German, and whole.

    python Distribution/gui_evidence.py --script Test/i18n_round_german_gui_check.py

The check starts a second FoamCAD.exe with a user folder of its own, whose settings name Deutsch, and that window opens
Scale, Auto-Prep, Proximity Hints, Edit Link Array, the Mate card (Angle with a range) and the interference card.
Rows (one [PASS]/[FAIL] line each), per panel:
  T   the changed texts are there in German;
  E   nothing shown is the English source of a text the German catalogue has;
  W   no label, button, tick box or chosen list entry is wider (a wrapped one: taller) than its place, or runs
      out of the panel's side.
A picture of each panel goes to the evidence folder.
``i18n_round_german_tools_gui_check.py`` runs the second set of panels (``tools`` below) the same way.
"""
import os
import re
import subprocess
import sys
import tempfile
import time
import traceback
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
CHILD = "I18N_ROUND_CHILD"  # the folder the German window writes to
PART = "I18N_ROUND_PART"  # "tools": the second set of panels

ANGLE_SOURCES = ("Hinge axis on part 1", "Hinge axis on part 2")
PANELS = {
    "Scale": ("Bounding box centre",),
    "Auto-Prep": ("Follows the preset until switched here; a preset that keeps rounds needs the largest round to "
                  "remove.",),
    "Proximity Hints": ("Largest gap", "Cells across a gap"),
    "Edit Link Array": ("Current direction", "Change the counts, directions, spacing, angle or alignment."),
    "Mate": ANGLE_SOURCES,
    "Interference": ("comparison failed", "the kernel gave no common shape",
                     " The comparison failed for {count} pair(s)."),
    # the second set
    "Pull armed": ("Pull — pick faces to offset along their normal, or edges to round or pull into a surface",),
    "Pull edge": ("Edge round", "Edge round and Chamfer change the body; Surface sweeps the edges into a separate "
                  "surface and leaves the body as it is", "Drag or type a distance from the edge."),
    "Pull edge Surface": ("Surface", "Drag or type a distance from the edge.", "Between the faces", "Reverse direction", "The way the surface leaves the edge: "
                          "square to a face beside it or to the plane of a curved edge, or a world axis"),
    "Pull rim Surface": ("Surface", "Curve normal"),
    "Pull face": ("Planar", "New body", "Copy face"),
    # BUG-5007: a point field's Pick and Clear, choices and the helps that name them, the reason for a wrong entry
    "Hole": ("Hole centre", "Other size...", "Click the face where the hole goes, or type the point in mm",
             "Pattern of holes", "Preview — model unchanged"),
    "Hole wrong entry": ("{text}: cannot add {word_left} and {word_right}",),
    "Hole off the face": ("the hole centre is {1} mm off the selected face; pick the face the centre lies on, or type a "
                          "centre on this face",),  # BUG-5018: a refusal of the kernel
    "Boundary Boss": ("sections", "boundaries", "boss",
                      "base: a new solid; boss: fuse into the solid; cut: remove from it"),
    "Import DXF": (", off in the drawing", "Not imported: {items}", "Imports the drawing as a sketch. Closed outlines "
                   "become regions (a loop inside a loop is a hole); Done adds one undo step, Esc cancels.", "construction"),
    "Offset Entities": ("Flip side",),
    "Sketch Chamfer": (" Kept %g mm; press Enter again to use it.",),
    "Sketch Chamfer corner": ("not exactly two lines meet at this corner; pick the two lines",),
    "Sketch Fillet": (" Kept %g mm; press Enter again to use it.",),
    "FoamMesh ask": ("Choose FoamMesh.exe...",
                     "{name} is saved. Choose FoamMesh.exe to open it now; FoamCAD remembers the choice."),
    "FoamMesh not it": ("{name} is not FoamMesh.exe.",),
    "FoamMesh by hand": ("Saved as {path}. Erevnaa.AI could not be asked to open {name} ({problem}). Open it in "
                         "FoamMesh's tab with File > Import.",),
    "FoamMesh no answer": ("The model is saved as {path}, but Erevnaa.AI did not answer. To open it, go to FoamMesh's "
                           "tab and choose File > Import.",),
    "Save As": ("{name} is open in another FoamCAD tab, so it cannot be saved over. Choose another file name.",),
    "Linked files": ("Commands of {label} hold the window while they run: {why}. Save the linked files to avoid this.",
                     "'%s' has changes that are not saved"),
    "Save follows": ("Saving {label}: the newest changes are written as soon as the save under way ends",),
}


def catalogue():
    from Gui import i18n
    out = {}
    for message in ET.parse(str(Path(i18n.TRANSLATIONS) / "FoamCAD_de.ts")).getroot().iter("message"):
        german = message.find("translation")
        if german is not None and german.text and not german.get("type"):
            out[message.find("source").text] = german.text
    return out


def german_window(out):
    """Runs in the German window; one line per row to out/rows.txt."""
    import FoamApp as App
    import FoamGui as Gui
    import _qt_live
    from PySide6 import QtCore, QtTest, QtWidgets as W

    lines = open(out / "rows.txt", "w", encoding="utf-8")

    def say(text):
        lines.write(text + "\n")
        lines.flush()

    def check(ok, label, detail=""):
        say("[%s] %s%s" % ("PASS" if ok else "FAIL", label, " -- %s" % (detail,) if detail else ""))

    def settle(ms=60):
        W.QApplication.processEvents()
        Gui.updateGui()
        QtTest.QTest.qWait(ms)

    def wait(until, seconds=20.0):
        end = time.time() + seconds
        while time.time() < end:
            settle(50)
            if until():
                return True
        return False

    plain = lambda text: text.replace("&&", "\0").replace("&", "").replace("\0", "&").strip()  # noqa: E731

    def shown_widgets(root):
        return [w for w in [root] + root.findChildren(W.QWidget) if w.isVisible()]

    def texts(root):
        for w in shown_widgets(root):
            if isinstance(w, (W.QLabel, W.QAbstractButton)):
                yield w.text()
            elif isinstance(w, W.QGroupBox):
                yield w.title()
            elif isinstance(w, W.QLineEdit):
                yield w.placeholderText()
            elif isinstance(w, W.QComboBox):  # the drawn text: a panel's list answers currentText with its value
                yield from (W.QComboBox.itemText(w, i) for i in range(w.count()))
            elif isinstance(w, W.QListWidget):
                yield from (w.item(i).text() for i in range(w.count()))
            elif isinstance(w, W.QStatusBar):
                yield w.currentMessage()
            elif isinstance(w, W.QTableWidget):
                yield from (w.horizontalHeaderItem(i).text() for i in range(w.columnCount()))
                yield from (w.item(r, c).text() for r in range(w.rowCount()) for c in range(w.columnCount())
                            if w.item(r, c))
            elif isinstance(w, W.QDockWidget):
                yield w.windowTitle()
            yield w.toolTip()

    def cut(root):
        """The shown texts that do not fit their widget: (text, room needed, room there)."""
        found = []
        for w in shown_widgets(root):
            text = ""
            if isinstance(w, W.QLabel) and not w.pixmap().isNull():
                continue
            if isinstance(w, W.QLabel) and w.wordWrap():
                text, need, room = w.text(), w.heightForWidth(w.width()), w.height()
            elif isinstance(w, (W.QLabel, W.QPushButton, W.QCheckBox, W.QRadioButton)):
                text, need, room = w.text(), w.sizeHint().width(), w.width()
                if isinstance(w, W.QPushButton):  # its frame may be narrower than the style asks; the words may not
                    need = w.fontMetrics().horizontalAdvance(plain(text)) + (
                        w.iconSize().width() + 4 if not w.icon().isNull() else 0)
            elif isinstance(w, W.QToolButton) and w.toolButtonStyle() != QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly:
                text, need, room = w.text(), w.fontMetrics().horizontalAdvance(plain(w.text())), w.width()
            elif isinstance(w, W.QComboBox):
                option = W.QStyleOptionComboBox()
                w.initStyleOption(option)
                field = w.style().subControlRect(W.QStyle.ComplexControl.CC_ComboBox, option,
                                                 W.QStyle.SubControl.SC_ComboBoxEditField, w)
                text = W.QComboBox.itemText(w, w.currentIndex())
                need, room = w.fontMetrics().horizontalAdvance(text), field.width()
            elif isinstance(w, W.QStatusBar):
                text, need, room = w.currentMessage(), w.fontMetrics().horizontalAdvance(w.currentMessage()), w.width()
            if plain(text) and need > room + 1:
                found.append((plain(text)[:60], need, room))
            elif plain(text):  # whole in its widget, but the panel may be narrower than that and scroll sideways
                place, view = w.parentWidget(), None
                while place is not None and view is None:
                    view, place = place if isinstance(place, W.QAbstractScrollArea) else None, place.parentWidget()
                if view is not None and not isinstance(view, W.QAbstractItemView):
                    right = w.mapTo(view.viewport(), w.rect().topRight()).x()
                    if right > view.viewport().width() + 1:
                        found.append((plain(text)[:60], "ends at", right, "panel", view.viewport().width()))
        return found

    german = catalogue()
    values = set(german.values())

    def front():
        """Only the active window's boxes get a focus-out; a second check beside this one may hold the foreground."""
        window, end = Gui.getMainWindow(), time.time() + 30
        while W.QApplication.activeWindow() is None and time.time() < end:
            window.raise_()
            window.activateWindow()
            settle(200)
            if W.QApplication.activeWindow() is None and window.isActiveWindow():
                W.QApplication.setActiveWindow(window)

    def judge(name, root):
        root.grab().save(str(out / (name.replace(" ", "-") + ".png")))
        seen = [t for t in texts(root) if t]
        read = "\n".join(seen)
        (out / (name.replace(" ", "-") + ".txt")).write_text(  # to read beside the picture: what is no German wording
            "\n".join(sorted({t for t in map(plain, seen) if t not in values})), encoding="utf-8")
        missing = [s for s in PANELS[name]  # the parts between the filled-in values, each of them
                   if not all(part.strip() in read for part in re.split(r"\{\w+\}|%\w", german[s]))]
        check(not missing, "T %s: the changed texts are there in German" % name, missing)
        english = sorted({t for t in seen for s in (t.strip(), plain(t))
                          if s in german and plain(german[s]) != plain(s) and s not in values})
        english += sorted({t for t in seen for _head, colon, tail in [t.partition(": ")]  # "Ziehen: Factor"
                           if colon and tail in german and german[tail] != tail and tail not in values})
        check(not english, "E %s: no English text the catalogue has" % name, english)
        bad = cut(root)
        if bad and "ends at" in bad[0]:  # what makes the panel too wide
            wide = sorted((w.minimumSizeHint().width(), type(w).__name__, w.objectName()) for w in shown_widgets(root))[-9:]
            bad.insert(0, ("widest", wide))
        check(not bad, "W %s: no text is cut" % name, bad)

    def options():
        dock = Gui.getMainWindow().findChild(W.QDockWidget, "FoamCADOptions")
        return dock if dock is not None and dock.isVisible() and getattr(dock, "_foamcad_fields", None) else None

    def close():
        if options() is not None:
            options()._foamcad_close()
            settle(150)

    def form(name, start, *picks, then=None):
        close()
        Gui.Selection.clearSelection()
        for pick in picks:
            Gui.Selection.addSelection(doc.Name, *((pick,) if isinstance(pick, str) else pick))
        settle()
        start()
        if not wait(lambda: options() is not None, 10):
            check(False, "%s opens" % name)
            return
        dock = options()
        for toggle, _content, _names in dock._foamcad_groups.values():
            toggle.setChecked(True)
        settle(1200)  # the preview, and the layout of the opened groups
        judge(name, dock)
        if then is not None:
            then(dock)
        close()

    def card(name):
        def find():
            return next((w for top in _qt_live.top_level_widgets() for w in [top] + top.findChildren(W.QWidget, name)
                         if w.objectName() == name and w.isVisible()), None)
        wait(lambda: find() is not None, 10)
        return find()

    def made(command, **params):
        from Gui.commands import invoke
        landed = []
        invoke(command, then=landed.append, **params)
        wait(lambda: landed, 40)
        if not landed or not landed[0].succeeded:
            raise RuntimeError("%s: %s" % (command, landed[0].message if landed else "no result"))
        return landed[0]

    from foamcad.facade import Quantity
    from Gui import i18n

    def tools(doc):
        """The second set: Pull (armed, on an edge, a circle's rim and a face), Import DXF, the sketch tools, the
        FoamMesh boxes and the status lines of linked files and saves."""
        from PySide6.QtCore import Qt

        import dxf_corpus as C
        from Gui import dxf_import_dialog, foammesh_handover, job_host, save_driver, sketch_chamfer, sketch_fillet
        from Gui import sketch_tools, statusbar
        from Gui.i18n import tr

        window = Gui.getMainWindow()

        def pull(name, pick, surface=False):
            close()
            Gui.Selection.clearSelection()
            if pick:
                Gui.Selection.addSelection(doc.Name, *pick)
            settle()
            Gui.runCommand("FoamCAD_Pull", 0)
            if not pick:
                find = lambda: next((d for d in window.findChildren(W.QDockWidget, "FoamCADOptions")  # noqa: E731
                                     if d.isVisible()), None)
                if wait(lambda: find() is not None, 10):
                    settle(500)
                    judge(name, window.statusBar())
                    ask = german[PANELS[name][0]].partition(" — ")[2]
                    check(ask[:1].upper() + ask[1:] in "\n".join(texts(find())), "T %s: the panel asks in German" % name)
                    find().grab().save(str(out / "Pull-armed-panel.png"))
                QtTest.QTest.keyClick(window, Qt.Key.Key_Escape)
                settle(300)
                return
            if not wait(lambda: options() is not None, 10):
                check(False, "%s opens" % name)
                return
            if surface:
                mode = options()._foamcad_fields["mode"][0]
                mode.setCurrentIndex(mode.findText("Surface"))
            for toggle, _content, _names in options()._foamcad_groups.values():
                toggle.setChecked(True)
            settle(1500)
            judge(name, options())
            QtTest.QTest.keyClick(options(), Qt.Key.Key_Escape)
            close()

        # BUG-5017: the verb and the noun "Project" on the ribbon (a page is built when it is first shown)
        tabs, words = window.findChild(W.QTabWidget, "FoamCADRibbonTabs"), {}
        was = tabs.currentIndex()
        for index in range(tabs.count()):
            tabs.setCurrentIndex(index)
            settle(300)
            for action in ("FoamCAD_CurveProject", "FoamCAD_BimProject"):
                button = window.findChild(W.QToolButton, "FoamCADRibbon_" + action)
                if button is not None and button.isVisible():
                    words[action] = plain(button.text())
                    tabs.grab().save(str(out / (action + ".png")))
        tabs.setCurrentIndex(was)
        check(words.get("FoamCAD_CurveProject") == "Projizieren" and words.get("FoamCAD_BimProject") in ("Projekt", None),
              "T Ribbon: Curve > Project reads Projizieren, the BIM project Projekt", words)

        rod = doc.addObject("Part::Cylinder", "Q3")
        rod.Radius, rod.Height, rod.Placement.Base = 8, 20, App.Vector(60, 10, 0)
        doc.recompute()
        job_host.say_runs_here(doc, "'Rahmen' has changes that are not saved")
        settle(300)
        judge("Linked files", window.statusBar())
        save_driver.say_save_follows(doc)
        settle(300)
        judge("Save follows", window.statusBar())
        statusbar.say("", 0)  # it covers a tool's instructions for its five seconds (BUG-5006)
        pull("Pull armed", ())
        pull("Pull edge", ("Q1", "Edge6"))
        pull("Pull edge Surface", ("Q1", "Edge6"), True)
        rim = next(i for i, e in enumerate(rod.Shape.Edges, 1) if type(e.Curve).__name__ == "Circle")
        pull("Pull rim Surface", ("Q3", "Edge%d" % rim), True)
        pull("Pull face", ("Q1", "Face6"))

        def wrong_entry(dock):
            size = dock._foamcad_fields["depth"][0]
            size = size if isinstance(size, W.QAbstractSpinBox) else size.findChild(W.QAbstractSpinBox)
            line = size.lineEdit()
            line.setFocus()
            line.selectAll()
            QtTest.QTest.keyClicks(line, "5 mm + 3 deg")
            QtTest.QTest.keyClick(line, Qt.Key.Key_Return)
            settle(600)
            judge("Hole wrong entry", dock)

        Gui.Selection.clearSelection()
        close()
        form("Hole", lambda: Gui.runCommand("FoamCAD_Hole", 0), ("Q1", "Face6", 10, 10, 20), then=wrong_entry)

        def off_face(dock):
            boxes = dock._foamcad_fields["position"][0]._foamcad_parts  # X, Y, Z
            line = boxes[2].lineEdit()
            line.setFocus()
            line.selectAll()
            QtTest.QTest.keyClicks(line, "40")
            QtTest.QTest.keyClick(line, Qt.Key.Key_Tab)
            settle(2500)
            judge("Hole off the face", dock)

        form("Hole", lambda: Gui.runCommand("FoamCAD_Hole", 0), ("Q1", "Face6", 10, 10, 20), then=off_face)
        form("Boundary Boss", lambda: Gui.runCommand("FoamCAD_BoundaryBoss", 0), "Q1")

        drawing = out / "Blatt.dxf"
        text = C.dxf([C.rect("PLATTE", 0, 0, 40, 20), C.rect("NOTIZ", 60, 0, 80, 20), C.simple("MTEXT")],
                     layers=("PLATTE", "NOTIZ"))
        drawing.write_text(text.replace("NOTIZ\n 70\n0\n 62\n7\n", "NOTIZ\n 70\n0\n 62\n-7\n", 1), encoding="utf-8")
        form("Import DXF", lambda: dxf_import_dialog.open_dialog(str(drawing)))

        import Part
        sketch = doc.addObject("Sketcher::SketchObject", "Skizze")
        spokes = [((0, 0), (20, 0)), ((0, 0), (0, 20)), ((0, 0), (-20, -20))]  # three lines at one corner
        for a, b in spokes:
            sketch.addGeometry(Part.LineSegment(App.Vector(*a, 0), App.Vector(*b, 0)), False)
        doc.recompute()
        Gui.getDocument(doc.Name).setEdit(sketch.Name)
        settle(600)
        Gui.Selection.addSelection(doc.Name, sketch.Name, "Edge1")
        sketch_tools.show_offset(sketch)
        settle(1000)
        judge("Offset Entities", options())
        options()._foamcad_close()
        settle(200)
        for name, tool, box in (("Sketch Chamfer", sketch_chamfer, "FoamCADSketchChamferDistance"),
                                ("Sketch Fillet", sketch_fillet, "FoamCADSketchFilletRadius")):
            Gui.Selection.clearSelection()
            tool.show(sketch)
            settle(300)
            dock = window.findChild(W.QDockWidget, tool.DOCK_NAME)
            size = dock.findChild(W.QWidget, box)
            before = (W.QApplication.activeWindow(), window.isActiveWindow())
            front()
            size.setFocus()
            size.selectAll()
            QtTest.QTest.keyClicks(size, "4 kg")
            check(size.hasFocus(), "%s: the box has the keyboard while it is typed in" % name,
                  "before: active %r, in front %s; now: active %r, focus %r" % (
                      *before, W.QApplication.activeWindow(), W.QApplication.focusWidget()))
            size.clearFocus()
            settle(300)
            judge(name, dock)
            if tool is sketch_chamfer:
                Gui.Selection.addSelection(doc.Name, sketch.Name, "Vertex1", 0, 0, 0)
                settle(600)
                judge("Sketch Chamfer corner", dock)
            tool.close()
            settle(200)
        Gui.getDocument(doc.Name).resetEdit()
        settle(400)

        def box(name):
            shown = next((w for w in window.findChildren(W.QMessageBox) if w.isVisible()), None)
            settle(300)
            if shown is None:
                check(False, "%s opens" % name)
            else:
                judge(name, shown)
                shown.blockSignals(True)
                shown.close()
                settle(100)

        path = str(out / "Teil.foamcad")
        foammesh_handover._ask_for_exe({}, path, [])
        box("FoamMesh ask")
        foammesh_handover._ask_for_exe({}, path, [], tr("{name} is not FoamMesh.exe.").format(name="notepad.exe"))
        box("FoamMesh not it")
        foammesh_handover._handed_over({"launched": False, "problem": "WinError 5"}, path, [])
        box("FoamMesh by hand")
        from foamcad.publish import foammesh_handover as app
        os.environ[app.REQUESTS_ENV], limit, app.ANSWER_LIMIT_S = str(out), app.ANSWER_LIMIT_S, 0
        foammesh_handover._await_answer("keine", path, [])
        settle(500)
        box("FoamMesh no answer")
        del os.environ[app.REQUESTS_ENV]
        app.ANSWER_LIMIT_S = limit
        W.QMessageBox(W.QMessageBox.Icon.Warning, tr("Save FoamCAD Document"),  # as choose_save_as_path shows it
                      save_driver.elsewhere_text(path), W.QMessageBox.StandardButton.Ok, window).show()
        box("Save As")

    mm = lambda value: Quantity(float(value), "mm")  # noqa: E731
    check(i18n.current_language() == "de", "the window started in German", i18n.current_language())
    Gui.activateWorkbench("FoamCADModel")
    doc = App.newDocument("Runde")
    for name, x in (("Q1", 0), ("Q2", 24)):  # names that are no catalogue text
        box = doc.addObject("Part::Box", name)
        box.Length = box.Width = box.Height = 20
        box.Placement.Base = App.Vector(x, 0, 0)
    doc.recompute()
    settle(300)
    if os.environ.get(PART) == "tools":
        tools(doc)
        App.closeDocument(doc.Name)
        settle(200)
        return

    form("Scale", lambda: Gui.runCommand("FoamCAD_Scale", 0), "Q1")
    form("Auto-Prep", lambda: Gui.runCommand("FoamCAD_PrepAuto", 0), "Q1")
    form("Proximity Hints", lambda: Gui.runCommand("FoamCAD_ProximityHints", 0), "Q1", "Q2")

    from Gui.commands_link_array import open_link_array_edit
    from Gui.result_text import report_line
    result = made("CAD.PATTERN.LINK_LINEAR", base="Q1", count=3, spacing=mm(40), axis="X", name="Reihe")
    check(report_line(result) == german["%s: done"] % german["Pattern link linear"],
          "T the last command's line names the operation in German", report_line(result))
    row = doc.getObject(result.created[0].identifier)
    row.IntervalX = App.Vector(30, 40, 0)  # no world axis: the form offers the direction it has
    doc.recompute()
    form("Edit Link Array", lambda: open_link_array_edit(row))

    from Gui import commands_assembly_mates as mates
    made("CAD.ASSEMBLY.CREATE", name="Asm")
    asm = doc.findObjects("Assembly::AssemblyObject")[0]
    for part in ("Q1", "Q2"):
        made("CAD.ASSEMBLY.INSERT", assembly=asm.Name, source=part, name="L" + part)
    Gui.Selection.clearSelection()
    mates.mate_card(asm, (), lambda _params: None)
    mate = card("FoamCADAssemblyMateCard")
    if mate is None:
        check(False, "Mate opens")
    else:
        kind = mate.findChild(W.QComboBox, "FoamCADMateType")
        kind.setCurrentIndex(kind.findData("Angle"))
        kind.activated.emit(kind.currentIndex())
        for name, value in (("angle_min", "0"), ("angle_max", "90")):
            QtTest.QTest.keyClicks(mate.findChild(W.QLineEdit, "FoamCADMate_" + name), value)
        settle(800)
        judge("Mate", mate)
        mate.close()
        settle(300)

    pair = {"left": "LQ1", "right": "LQ2", "interferes": None, "common_volume_mm3": None, "contact_only": False,
            "below_threshold": False, "penetration_mm": None, "comparison_failed": "the kernel gave no common shape"}
    report = {"pairs": [pair], "interference_count": 0, "contact_count": 0, "failed_count": 1, "parts": 2,
              "pairs_bbox_candidates": 1, "pairs_total": 1, "pairs_skipped_by_bbox": 0, "elapsed_ms": 1.0,
              "misaligned_holes": 0}
    mates.interference_card(asm, [], lambda _params, shown: shown(report))
    clash = card("FoamCADAssemblyInterferenceCard")
    if clash is None:
        check(False, "Interference opens")
    else:
        clash.findChild(W.QPushButton, "FoamCADInterferenceCheck").click()
        settle(500)
        judge("Interference", clash)
        clash.close()
        settle(300)
    App.closeDocument(doc.Name)
    settle(200)


def child(out):
    from PySide6 import QtCore

    import FoamGui

    def start():
        try:
            german_window(out)
        except BaseException:  # noqa: BLE001 - a crash is a FAIL row
            with open(out / "rows.txt", "a", encoding="utf-8") as rows:
                rows.write("[FAIL] the German window ran to its end -- %s\n" % traceback.format_exc())
        (out / "DONE").write_text("done")
        QtCore.QTimer.singleShot(0, FoamGui.getMainWindow().close)

    QtCore.QTimer.singleShot(2000, start)


def main():
    import FoamApp
    from PySide6 import QtWidgets

    from Gui import i18n

    root = os.environ.get("P24_CHECK_EVIDENCE")
    out = Path(root) / "i18n_round" if root else Path(tempfile.mkdtemp(prefix="i18n_round"))
    home = Path(tempfile.mkdtemp(prefix="i18n_round_home"))
    out.mkdir(parents=True, exist_ok=True)
    for old in ("DONE", "rows.txt"):
        (out / old).unlink(missing_ok=True)
    node = tree = ET.Element("FCParameters")
    for name in ["Root"] + i18n.PREF.partition(":")[2].split("/"):
        node = ET.SubElement(node, "FCParamGroup", Name=name)
    ET.SubElement(node, "FCText", Name=i18n.PREF_KEY).text = "de"
    ET.ElementTree(tree).write(home / "user.cfg", encoding="utf-8", xml_declaration=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("FOAMCAD_GUI_")}
    env.update({CHILD: str(out), "FOAMCAD_USER_HOME": str(home)})
    with open(out / "window.log", "w", encoding="utf-8") as log:
        exe = Path(FoamApp.getHomePath()) / "bin" / "FoamCAD.exe"
        process = subprocess.Popen([str(exe), os.path.abspath(__file__)], stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=log, env=env, cwd=str(out))
        end = time.time() + 300
        while process.poll() is None and time.time() < end:
            QtWidgets.QApplication.processEvents()
            time.sleep(0.05)
    rows = (out / "rows.txt").read_text(encoding="utf-8").splitlines() if (out / "rows.txt").exists() else []
    rows.append("[%s] the German window ran to its end and closed -- exit %s" % (
        "PASS" if (out / "DONE").exists() and process.poll() == 0 else "FAIL", process.poll()))
    for row in rows:
        print(row, flush=True)
    failed = sum(row.startswith("[FAIL]") for row in rows)
    print("SUMMARY i18n_round_german_%sgui_check: %d passed, %d failed" % (
        "tools_" if os.environ.get(PART) else "", sum(row.startswith("[PASS]") for row in rows), failed), flush=True)


if os.environ.get(CHILD):
    child(Path(os.environ[CHILD]))
else:
    main()
