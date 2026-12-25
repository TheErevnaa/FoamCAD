# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-3-3, F-3-10 in the window: the Length of a pad that ends at a body cannot be typed in the property editor,
the Pad panel or the Feature Browser, which say why; Size2, UpToOffset and FollowBody are edited there, with Undo."""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
import _qt_live  # noqa: E402

REASON = "its length follows from that body"


ANSWERS = []  # what the next value box gets; a box nobody expects is cancelled
OPENED = []  # (title, whether it was answered) of each box


def own_end():
    """End this window's process when the scenario hangs, so that no window is left behind."""
    time.sleep(420)
    print("[FAIL] watchdog: the check did not end within 420 s", flush=True)
    os._exit(9)


def respond():
    """Answer the modal box from a timer: while it is open the driver's own calls wait."""
    from PySide import QtCore, QtWidgets
    dialog = QtWidgets.QApplication.activeModalWidget()
    if dialog is not None:
        OPENED.append((dialog.windowTitle(), bool(ANSWERS)))
        if ANSWERS:
            value = ANSWERS.pop()
            if isinstance(value, bool):
                dialog.findChild(QtWidgets.QComboBox).setCurrentText(str(value))
            else:
                dialog.findChild(QtWidgets.QDoubleSpinBox).setValue(value)
            dialog.accept()
        else:
            dialog.reject()
    QtCore.QTimer.singleShot(100, respond)


def show_editor(_doc):
    from Gui import ribbon
    from PySide import QtCore
    ribbon.show_property_view()
    QtCore.QTimer.singleShot(0, respond)


def build(doc):
    import FoamApp
    import Part
    for name, x in (("Profile", 20), ("Other", 45)):
        sketch = doc.addObject("Sketcher::SketchObject", name)
        sketch.addGeometry(Part.Circle(FoamApp.Vector(x, 20, 0), FoamApp.Vector(0, 0, 1), 5), False)
    doc.recompute()


def views():
    import FoamGui
    from PySide import QtWidgets
    return [v for v in FoamGui.getMainWindow().findChildren(QtWidgets.QTreeView)
            if v.objectName() == "propertyEditorData"]


def length_row(view):
    from PySide import QtCore
    model = _qt_live.view_model(view)

    def walk(parent):
        for row in range(model.rowCount(parent)):
            index = model.index(row, 0, parent)
            if "Name: Length" in str(index.data(QtCore.Qt.ToolTipRole) or "").splitlines():
                return index
            found = walk(index)
            if found is not None:
                return found
        return None
    return walk(QtCore.QModelIndex())


def editor(_doc):
    """(whether Length opens for typing, the tooltip a pointer resting on it gets) in the property editor."""
    from PySide import QtCore, QtGui, QtWidgets
    for view in views():
        index = length_row(view)
        if index is None:
            continue
        value = index.sibling(index.row(), 1)
        view.scrollTo(value)
        place = view.visualRect(value).center()
        QtWidgets.QToolTip.hideText()
        event = QtGui.QHelpEvent(QtCore.QEvent.ToolTip, place, view.viewport().mapToGlobal(place))
        QtWidgets.QApplication.sendEvent(view.viewport(), event)
        return bool(_qt_live.view_model(view).flags(value) & QtCore.Qt.ItemIsEditable), QtWidgets.QToolTip.text()
    return None


def panel(_doc):
    """(read-only, tooltip, value, value after 50 is forced on it) of the Length box of the open stock panel."""
    import FoamGui
    from PySide import QtWidgets
    for box in FoamGui.getMainWindow().findChildren(QtWidgets.QAbstractSpinBox, "lengthEdit"):
        was = box.property("rawValue")
        box.setProperty("rawValue", 50.0)
        return box.isReadOnly(), box.toolTip(), round(was, 6), round(box.property("rawValue"), 6)
    return None


def edit(name):
    def go(doc):
        import FoamGui
        FoamGui.getDocument(doc.Name).setEdit(doc.getObject(name))
    return go


def leave(doc):
    import FoamGui
    FoamGui.Control.closeDialog()
    FoamGui.getDocument(doc.Name).resetEdit()


def dock():
    import FoamGui
    from PySide import QtWidgets
    return FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADFeatureBrowser")


def rows(_doc):
    tree = dock()._foamcad_tree
    found = {}
    for i in range(tree.topLevelItemCount()):
        top = tree.topLevelItem(i)
        for k in range(top.childCount()):
            row = top.child(k)
            found[(row.data(1, 0x0100), row.text(0))] = row
    return found


def shown(doc):
    return {f"{owner}.{name}": row.text(2) for (owner, name), row in rows(doc).items()}


def press_edit(owner, name):
    def go(doc):
        from PySide import QtCore, QtWidgets
        dock()._foamcad_status.setText("")
        dock()._foamcad_tree.setCurrentItem(rows(doc)[(owner, name)])
        button = next(b for b in dock().findChildren(QtWidgets.QPushButton) if b.text() == "Edit dimension")
        QtCore.QTimer.singleShot(0, button.click)
    return go


def status(_doc):
    return dock()._foamcad_status.text()


def until(live, read, good, seconds=20):
    end = time.monotonic() + seconds
    while True:
        value = live.gui(read)
        if good(value) or time.monotonic() > end:
            return value
        time.sleep(0.4)


def reopen(doc):
    import FoamApp
    path = os.path.join(tempfile.mkdtemp(), "limit.FCStd")
    doc.saveCopy(path)
    FoamApp.openDocument(path)
    return doc.Name


def close_other(name):
    def go(_doc):
        import FoamApp
        FoamApp.closeDocument(next(d.Name for d in FoamApp.listDocuments().values() if d.FileName.endswith("limit.FCStd")))
        FoamApp.setActiveDocument(name)
    return go


def pick_in_copy(_doc):
    import FoamApp
    import FoamGui
    copy = next(d for d in FoamApp.listDocuments().values() if d.FileName.endswith("limit.FCStd"))
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(copy.Name, "Pad")


def scenario(live, lane):
    mm = live.mm

    def ex(operation, **params):
        done, reply = live.ex(operation, **params)
        lane.check(done, f"control: {operation}", "" if done else reply)

    ex("CAD.PRIMITIVE.CREATE", kind="box", name="Lid", length=mm(60), width=mm(40), height=mm(10),
            position=[mm(0), mm(0), mm(30)])
    live.gui(build)
    live.gui(show_editor)
    ex("CAD.PAD", profile="Profile", end_condition="up_to_body", up_to_body="Lid", up_to_offset=mm(-2))
    ex("CAD.PAD", profile="Other", length=mm(15), name="Free")
    pads = live.gui(lambda d: {o.Name: round(o.Length.Value, 6) for o in d.Objects if o.TypeId == "PartDesign::Pad"})
    lane.check(pads == {"Pad": 28, "Free": 15}, "control: a pad up to the lid of 28 mm and one of 15 mm", pads)
    length = lambda d: round(d.Pad.Length.Value, 6)  # noqa: E731

    live.select("Free")
    got = until(live, editor, lambda v: v and v[0])
    lane.check(got and got[0] and REASON not in got[1], "control: property editor, an ordinary pad: Length can be typed", got)
    live.select("Pad")
    got = until(live, editor, lambda v: v and not v[0] and REASON in v[1])
    lane.check(got and not got[0] and REASON in got[1], "property editor, the pad up to a body: read-only, with the reason", got)

    live.gui(edit("Free"))
    got = until(live, panel, bool)
    lane.check(got and not got[0] and got[2:] == (15, 50), "control: Pad panel, an ordinary pad: Length can be typed", got)
    live.gui(leave)
    until(live, panel, lambda v: v is None)
    live.gui(lambda d: (setattr(d.Free, "Length", 15), d.recompute()) and None)
    live.gui(edit("Pad"))
    got = until(live, panel, lambda v: v and v[0])
    lane.check(got and got[0] and REASON in got[1] and got[2:] == (28, 28), "Pad panel: Length is held, with the reason", got)
    live.gui(leave)
    until(live, panel, lambda v: v is None)
    lane.check(live.gui(length) == 28, "the pad still ends at the lid", live.gui(length))

    name = live.gui(reopen)
    time.sleep(2)
    live.gui(pick_in_copy)
    got = until(live, editor, lambda v: v and not v[0])
    lane.check(got and not got[0] and REASON in got[1], "saved and opened again: read-only, with the reason", got)
    live.gui(close_other(name))

    ex("CAD.CHAMFER", base="Lid", edges=[1], mode="two_distances", distance=mm(2), distance2=mm(4))
    live.open_tool("FoamCAD_FeatureBrowser")
    got = until(live, shown, lambda v: "Pad.UpToOffset" in v and "Chamfer.Size2" in v)
    lane.check(got.get("Pad.UpToOffset") == "-2.0" and got.get("Pad.FollowBody") == "True" and got.get("Chamfer.Size2") == "4.0",
               "Feature Browser: UpToOffset, FollowBody and Size2 are listed", got)
    live.gui(press_edit("Pad", "Length"))
    got = until(live, status, lambda v: REASON in v, 5)
    lane.check(REASON in got and not OPENED, "Feature Browser, Length: no box opens, the reason is said", (got, OPENED))

    sizes = lambda d: [(round(a, 6), round(b, 6)) for _, a, b in d.Chamfer.Edges]  # noqa: E731
    follows = lambda d: d.Pad.FoamUpToBody  # noqa: E731
    for owner, field, value, read, want in (("Chamfer", "Size2", 5.0, sizes, [(2, 5)]), ("Pad", "UpToOffset", 3.0, length, 33),
                                            ("Pad", "FollowBody", False, follows, "")):
        was, steps = live.gui(read), live.undo()
        OPENED.clear()
        ANSWERS.append(value)
        live.gui(press_edit(owner, field))
        got = until(live, read, lambda v: v == want)  # noqa: B023
        lane.check([o[1] for o in OPENED] == [True] and got == want and live.undo() == steps + 1,
                   f"{field} {value}: done in one undo step", (got, live.undo() - steps, OPENED))
        if field == "FollowBody":
            live.select("Pad")
            free = until(live, editor, lambda v: v and v[0])
            lane.check(free and free[0] and REASON not in free[1], "FollowBody false: the property editor lets Length be typed", free)
        live.gui(lambda d: d.undo())
        got = until(live, read, lambda v: v == was)  # noqa: B023
        lane.check(got == was, f"{field}: Undo brings {was} back", got)
    got = until(live, editor, lambda v: v and not v[0])
    lane.check(got and not got[0] and REASON in got[1], "after Undo of FollowBody: read-only again", got)
    live.gui(lambda d: d.redo())
    got = until(live, editor, lambda v: v and v[0])
    lane.check(got and got[0], "after Redo: Length can be typed", got)


threading.Thread(target=own_end, daemon=True).start()
L.run(scenario, "p38_body_length_gui_check")
