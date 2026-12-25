# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4975: a value typed, or a handle dragged, while another program's window is the active one.

Qt then names no focus widget, and code that asks ``hasFocus()`` takes what is typed for something else. Typed here:
in the view with the value box up, in the value box, in a label of the view, in the view with no value box up, on a
list of the form, and in Sketch Fillet and Sketch Chamfer after text that was no value. Then the view is redrawn,
and Enter or a click on empty canvas applies the value. The same steps run first with FoamCAD in front.

Run: python Distribution/gui_evidence.py --script Test/bug4975_typed_behind_gui_check.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from another_program import another_program  # noqa: E402
import live_pointer_drag_check as drag  # noqa: E402
from p28_sr2_gui_common import App, Gui, box, check, finish, gl_viewport, note, settle, view_of  # noqa: E402
from PySide6 import QtCore, QtTest, QtWidgets  # noqa: E402

WINDOW = Gui.getMainWindow()
KEYS = QtTest.QTest


def form_now():
    from Gui import options_host
    return options_host._find()


def close_tool():
    form = form_now()
    if form is not None:
        form._foamcad_close()
    settle(300)


def viewer(doc):
    """The widget keys typed in the view of *doc* go to."""
    widget = gl_viewport(view_of(doc))
    while not widget.inherits("Gui::View3DInventorViewer"):
        widget = widget.parentWidget()
    return widget


def click_empty(doc):
    canvas = gl_viewport(view_of(doc))
    KEYS.mouseClick(canvas, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                    QtCore.QPoint(canvas.width() // 10, canvas.height() // 2))
    settle(2500)


def redraw(doc):
    """A camera move: every box and label in the view is laid out again."""
    view_of(doc).zoomOut()
    settle(700)


def tallest(doc):
    return max(o.Shape.BoundBox.ZLength for o in doc.Objects if hasattr(o, "Shape"))


def new_document(name):
    doc = App.newDocument(name)
    box(doc, "Box", 0, 0, 0, 20, 20, 20)
    doc.recompute()
    view = view_of(doc)
    view.setAnimationEnabled(False)
    view.viewIsometric()
    view.fitAll()
    settle(500)
    return doc


def start(doc, command, sub=None):
    from Gui import options_host
    close_tool()
    Gui.Selection.clearSelection()
    if sub:
        Gui.Selection.addSelection(doc.Name, "Box", sub)
    settle(150)
    Gui.runCommand(command)
    settle(1000)
    form = options_host._find()
    if form is None or not form.isVisible():
        raise RuntimeError("%s did not open its form" % command)
    return form


def pill_of(form):
    pill = getattr(getattr(form, "_foamcad_handle", None), "pill", None)
    return pill if pill is not None and pill.widget is not None and pill.widget.isVisible() else None


def undone(doc, count):
    while doc.UndoCount > count:
        doc.undo()
    settle(400)


def in_the_view(doc, forward):
    was, form = doc.UndoCount, start(doc, "FoamCAD_Pull", "Face6")
    forward()
    viewer(doc).setFocus()
    KEYS.keyClicks(viewer(doc), "12")
    settle(300)
    note("box reads %r" % pill_of(form).line_edit.text())
    redraw(doc)
    click_empty(doc)
    check(doc.UndoCount == was + 1 and abs(tallest(doc) - 32) < 1e-6,
          "12 typed in the view, then an empty click: applied once (height %g)" % tallest(doc))
    close_tool()
    undone(doc, was)


def in_the_box(doc, forward):
    was, form = doc.UndoCount, start(doc, "FoamCAD_Pull", "Face6")
    forward()
    pill = pill_of(form)
    pill.line_edit.setFocus()
    pill.line_edit.selectAll()
    KEYS.keyClicks(pill.line_edit, "12")
    settle(300)
    redraw(doc)
    note("the field reads %g before Enter" % form._foamcad_fields["distance"][0].value())
    form._foamcad_handle.rebuild()  # as after any change of the form's other fields
    settle(500)
    check(pill.line_edit.text() == "12", "12 typed in the value box is still there after a redraw (%r)"
          % pill.line_edit.text())
    KEYS.keyClick(pill.line_edit, QtCore.Qt.Key_Return)
    settle(2500)
    check(doc.UndoCount == was + 1 and abs(tallest(doc) - 32) < 1e-6,
          "Enter in the value box applies it once (height %g)" % tallest(doc))
    close_tool()
    undone(doc, was)


def with_a_unit(doc, forward):
    """The box sets the unit list too, which counts as the user's edit only while the box drives."""
    was, form = doc.UndoCount, start(doc, "FoamCAD_Pull", "Face6")
    forward()
    pill = pill_of(form)
    pill.line_edit.setFocus()
    pill.line_edit.selectAll()
    KEYS.keyClicks(pill.line_edit, "1 in")
    KEYS.keyClick(pill.line_edit, QtCore.Qt.Key_Return)
    settle(2500)
    check(doc.UndoCount == was + 1 and abs(tallest(doc) - 45.4) < 1e-6,
          "1 in and Enter in the value box is an inch (height %g)" % tallest(doc))
    close_tool()
    undone(doc, was)


def in_a_label(doc, forward):
    form = start(doc, "FoamCAD_CreateBox")
    frames = [w for w in WINDOW.findChildren(QtWidgets.QFrame) if w.isVisible()
              and w.objectName().startswith("FoamCADCanvasLabel_") and w.findChild(QtWidgets.QLineEdit)]
    if not check(bool(frames), "set-up: a label in the view"):
        return
    name = frames[0].objectName().split("_", 1)[1]
    forward()
    edit, field = frames[0].findChild(QtWidgets.QLineEdit), form._foamcad_fields[name][0]
    edit.setFocus()
    edit.selectAll()
    KEYS.keyClicks(edit, "13")
    settle(300)
    redraw(doc)
    form._foamcad_handle.layer.refresh()  # as after any change of another value
    check(edit.text() == "13", "13 typed in the label %s is still there after a redraw (%r)" % (name, edit.text()))
    KEYS.keyClick(edit, QtCore.Qt.Key_Tab)
    settle(500)
    check(abs(field.value() - 13) < 1e-9, "Tab takes it into the field (%g)" % field.value())
    close_tool()


def without_a_box(doc, forward):
    """A form with no value box: the value keys of the view go to its first value field."""
    from Gui import options_host
    close_tool()
    Gui.Selection.clearSelection()
    form = options_host.show_options("TypedBehindProbe", "Probe", (
        options_host.OptionField("size", "Size", "length", 7.0),), lambda _values: None)
    settle(800)
    if not check(form is not None and pill_of(form) is None, "set-up: a form with a value field and no value box"):
        return
    forward()
    canvas = gl_viewport(view_of(doc))  # has the keyboard after a click in the view
    canvas.setFocus()
    KEYS.keyClicks(canvas, "12")
    settle(500)
    field = form._foamcad_fields["size"][0]
    check(abs(field.value() - 12) < 1e-9, "12 typed in the view reads 12 in the field (%g)" % field.value())
    close_tool()


def on_a_list(doc, forward):
    form = start(doc, "FoamCAD_Pull", "Face6")
    forward()
    field = form._foamcad_fields["distance"][0]
    combo = next(c for c in form.findChildren(QtWidgets.QComboBox)
                 if c.isVisible() and c.isEnabled() and c is not form._foamcad_fields["distance"][1])
    was = combo.currentText()
    combo.setFocus()
    KEYS.keyClicks(combo, "1")
    KEYS.keyClicks(WINDOW.focusWidget(), "2")  # as a person's next key: to the widget the first one moved it to
    settle(500)
    check(abs(field.value() - 12) < 1e-9 and combo.currentText() == was,
          "12 typed on the list %r goes to the value field (%g)" % (was, field.value()))
    close_tool()


def dragged(doc, forward):
    was, form = doc.UndoCount, start(doc, "FoamCAD_Pull", "Face6")
    forward()
    field = form._foamcad_fields["distance"][0]
    view_of(doc).fitAll()
    settle(800)
    canvas = gl_viewport(view_of(doc))
    note("window active %s, handle at %s" % (WINDOW.isActiveWindow(), form._foamcad_handle.handle_point()))
    moved, before, after, error = drag.drag_once(view_of(doc), canvas, form._foamcad_handle, field, 60)
    settle(800)
    check(moved and before != after and field.value() == after,
          "a dragged handle keeps its value (%s -> %s, field %s, %s)" % (before, after, field.value(), error))
    redraw(doc)
    click_empty(doc)
    check(doc.UndoCount == was + 1 and abs(tallest(doc) - 20 - after) < 1e-6,
          "an empty click applies the dragged value once (height %g)" % tallest(doc))
    close_tool()
    undone(doc, was)


def in_a_sketch(doc, forward, command, widget, bad):
    import Part
    sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
    sketch.addGeometry(Part.LineSegment(App.Vector(0, 0, 0), App.Vector(40, 0, 0)), False)
    sketch.addGeometry(Part.LineSegment(App.Vector(40, 0, 0), App.Vector(40, 40, 0)), False)
    import Sketcher
    sketch.addConstraint(Sketcher.Constraint("Coincident", 0, 2, 1, 1))
    doc.recompute()
    Gui.activeDocument().setEdit("Sketch")
    settle(700)
    Gui.runCommand(command)
    settle(900)
    try:
        spin = next(w for w in WINDOW.findChildren(QtWidgets.QDoubleSpinBox, widget) if w.isVisible())
        WINDOW.activateWindow()
        settle(400)
        kept = spin.value()
        in_front = QtWidgets.QApplication.activeWindow() is not None
        if bad:  # typed with the window active; the other program then takes the keyboard
            spin.setFocus()
            spin.selectAll()
            KEYS.keyClicks(spin, bad)
        forward()
        spin.setFocus()
        spin.selectAll()
        KEYS.keyClicks(spin, "0" if not bad else "4")
        settle(300)
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, "Sketch", "Vertex2")
        settle(300)
        KEYS.keyClick(spin, QtCore.Qt.Key_Return)
        settle(2500)
        lines = len(sketch.Geometry)
        status = [w.text() for w in WINDOW.findChildren(QtWidgets.QLabel, widget.replace("Radius", "Status")
                                                        .replace("Distance", "Status"))]
        if bad:
            size = [round(g.Radius if hasattr(g, "Radius") else g.length(), 4) for g in sketch.Geometry[2:]]
            want = 4 if "Fillet" in command else round(4 * 2 ** 0.5, 4)
            check(lines == 3 and want in size, "%s: %r left behind, then 4 and one Enter: applied (%s; %s; window "
                  "active for the first text %s)" % (command, bad, size, status, in_front))
        else:
            check(lines == 2, "%s: 0 and Enter is refused, the kept %g is not used (%d curves, %s)"
                  % (command, kept, lines, status))
    finally:
        for name in ("FoamCADSketchFillet", "FoamCADSketchChamfer"):
            for dock in WINDOW.findChildren(QtWidgets.QDockWidget, name):
                dock._foamcad_close()
        Gui.getDocument(doc.Name).resetEdit()
        settle(300)
        doc.removeObject("Sketch")
        settle(300)


def main():
    WINDOW.showMaximized()
    ribbon = WINDOW.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    tab = ribbon.currentIndex()
    doc = new_document("Behind")
    radius, distance = "FoamCADSketchFilletRadius", "FoamCADSketchChamferDistance"
    parts = [in_the_view, in_the_box, with_a_unit, in_a_label, without_a_box, on_a_list, dragged]
    for command, widget in (("FoamCAD_SketchFillet", radius), ("FoamCAD_SketchChamfer", distance)):
        for bad in ("", "3 furlongs"):
            parts.append(lambda d, f, c=command, w=widget, b=bad: in_a_sketch(d, f, c, w, b))
    WINDOW.activateWindow()
    settle(400)
    check(WINDOW.isActiveWindow(), "set-up: FoamCAD in front")  # the same steps first with no other program
    for part in parts:
        try:
            part(doc, lambda: None)
        except Exception as exc:  # noqa: BLE001 - the record names it, the next part still runs
            check(False, "in front, a part ran to its end (%s)" % exc)
    for part in parts:
        try:
            with another_program(check, settle) as put_in_front:
                def forward(put=put_in_front):  # opening a tool can make FoamCAD's window the active one again
                    put()
                    check(QtWidgets.QApplication.focusWidget() is None, "set-up: behind, no widget has the keyboard")
                part(doc, forward)
        except Exception as exc:  # noqa: BLE001 - the record names it, the next part still runs
            import traceback
            traceback.print_exc()
            check(False, "a part ran to its end (%s)" % exc)
    close_tool()
    App.closeDocument(doc.Name)
    settle(300)
    ribbon.setCurrentIndex(tab)


main()
finish("bug4975_typed_behind_gui_check")
