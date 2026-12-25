# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5114: the window tab in front is known also while Qt names none.

``QMdiArea.currentSubWindow()`` is None when FoamCAD is Qt's active window but no tab is: the keyboard was on the ribbon
or in a panel, another program came in front, and FoamCAD was made active again (an agent's click does that). Print to
PDF on a spreadsheet then said "There is no window to write."; an agent's click on a drawing sheet went to the 3D view;
Drawing Dimension forgot the sheet it was placed on; an agent's tool left the 3D view in front of the person's sheet.

Run: python Distribution/gui_evidence.py --script Test/bug5114_tab_behind_gui_check.py
"""
import os
import sys
import tempfile
import traceback
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtTest, QtWidgets

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from another_program import another_program  # noqa: E402
from Gui import agent_session, commands_views, drawing_panels, input_tools, manipulator, options_host  # noqa: E402
from Gui.view_tools import _Active  # noqa: E402

WINDOW = Gui.getMainWindow()
AREA = WINDOW.findChild(QtWidgets.QMdiArea)
settle = QtTest.QTest.qWait
failed, passed = [], [0]


def check(ok, label, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail else ""), flush=True)
    if ok:
        passed[0] += 1
    else:
        failed.append(label)
    return bool(ok)


def tab_named(name):
    return next(tab for tab in AREA.subWindowList() if tab.windowTitle().startswith(name))


def no_tab_named(name, forward, field):
    """The tab *name* is shown, the keyboard is in *field*, and Qt names no current tab."""
    for _ in range(5):
        QtWidgets.QApplication.setActiveWindow(WINDOW)
        AREA.setActiveSubWindow(tab_named(name))
        field.setFocus()
        settle(300)
        for _again in range(2):  # another program in front, then FoamCAD is Qt's active window again
            forward()
            QtWidgets.QApplication.setActiveWindow(WINDOW)
            if AREA.currentSubWindow() is None:
                return check(QtWidgets.QApplication.focusWidget() is field, "set-up: Qt names no tab, %s is shown" % name)
    return check(False, "set-up: Qt names no tab, %s is shown" % name, AREA.currentSubWindow())


def front_tabs():
    return [info["title"] for _tab, info in input_tools._tabs(WINDOW) if info["front"]]


def main():
    doc = App.newDocument("Behind")
    box = doc.addObject("Part::Box", "Box")
    sheet = doc.addObject("Spreadsheet::Sheet", "Cells")
    sheet.set("A1", "Length")
    page = doc.addObject("TechDraw::DrawPage", "Page")
    template = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
    template.Template = os.path.join(App.getResourceDir(), "Mod", "TechDraw", "Templates", "ISO",
                                     "A4_Landscape_blank.svg")
    page.Template = template
    shown = doc.addObject("TechDraw::DrawViewPart", "Front")
    page.addView(shown)
    shown.Source = [box]
    doc.recompute()
    for obj in (sheet, page):
        obj.ViewObject.doubleClicked()
        settle(1000)
    canvas = Gui.getDocument(doc.Name).mdiViewsOfType("Gui::View3DInventor")[0].graphicsView()
    field = QtWidgets.QLineEdit(WINDOW.statusBar())  # stands for a field of a panel, outside the tabs
    WINDOW.statusBar().addWidget(field)
    field.show()
    folder = tempfile.mkdtemp(prefix="foamcad_bug5114_")

    with another_program(check, settle) as forward:
        no_tab_named("Cells", forward, field)
        out = os.path.join(folder, "sheet.pdf")
        view, widget = commands_views._active_window()
        try:
            commands_views.write_window_pdf(commands_views.pdf_kind(view), view, widget, out)
            said = "%d bytes" % os.path.getsize(out)
        except ValueError as exc:
            said = str(exc)
        check(os.path.isfile(out), "Print to PDF writes the spreadsheet", said)
        check(front_tabs() == ["Cells"], "ui_state names the spreadsheet as the tab in front", front_tabs())
        agent_session._keeping_active_document(lambda: None)
        check(QtWidgets.QApplication.focusWidget() is field, "an agent's tool that switches nothing leaves the keyboard")

        def to_the_model():
            with _Active(doc, restore=False):
                pass
        agent_session._keeping_active_document(to_the_model)
        check(AREA.currentSubWindow() is tab_named("Cells"), "an agent's tool gives the spreadsheet back",
              AREA.currentSubWindow())

        no_tab_named("Page", forward, field)
        found = input_tools.front_page(doc)
        check(found is not None and tab_named("Page").isAncestorOf(found), "an agent's click finds the drawing sheet")
        check(not input_tools._in_front(canvas.viewport()), "the 3D view behind the sheet is not in front")
        check(drawing_panels._sheet_window() is tab_named("Page"), "Drawing Dimension knows its sheet")

        no_tab_named("Behind", forward, field)
        check(input_tools._in_front(canvas.viewport()), "the 3D view shown is in front")
        check(manipulator._view_widget() is canvas.viewport(), "the pointer is followed in the 3D view")
        check(options_host._view_widget(WINDOW) is tab_named("Behind").widget(), "a tool's form knows the 3D view")
        check(commands_views._active_window()[1] is tab_named("Behind").widget(),
              "the widget is that of the view in front")

    # as a person comes back: the keyboard in a panel, the other program closed, FoamCAD clicked
    WINDOW.raise_()
    WINDOW.activateWindow()
    settle(1000)
    print("   back in FoamCAD: active %s, tab %s" % (WINDOW.isActiveWindow(), AREA.currentSubWindow()), flush=True)
    field.deleteLater()


try:
    main()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    check(False, "the check runs to its end")
for name in list(App.listDocuments()):
    App.closeDocument(name)
print("BUG-5114: %d passed, %d failed" % (passed[0], len(failed)), flush=True)
if failed:
    raise RuntimeError("; ".join(failed))
