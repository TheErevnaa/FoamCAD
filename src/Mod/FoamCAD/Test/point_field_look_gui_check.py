# SPDX-License-Identifier: LGPL-2.1-or-later
"""In English a panel with a point field looks as it did before the German window got a narrower one (PLAN-037).

    python Distribution/gui_evidence.py --script Test/point_field_look_gui_check.py

German stacks Pick and Clear beside a point's three boxes, where a row of both was wider than the panel. This opens a
panel with a point field with ``options_host._pick_tools`` as it is and with ``row_of_both``, the function as it was
before, and compares the two: the same picture, the same smallest width, Pick and Clear side by side.
"""
import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
FAILED = []


def check(ok, label, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, " -- %s" % (detail,) if detail else ""), flush=True)
    if not ok:
        FAILED.append(label)


def row_of_both(field, parent):
    """``options_host._pick_tools`` before the German window's change."""
    from PySide6 import QtWidgets

    from Gui.i18n import tr
    tools = QtWidgets.QWidget(parent)
    row = QtWidgets.QHBoxLayout(tools)
    row.setContentsMargins(0, 0, 0, 0)
    pick = QtWidgets.QToolButton(tools)
    pick.setObjectName("FoamCADPickButton_" + field.name)
    pick.setText(tr("Pick"))
    pick.setCheckable(True)
    clear = QtWidgets.QToolButton(tools)
    clear.setObjectName("FoamCADPickClear_" + field.name)
    clear.setText(tr("Clear"))
    row.addWidget(pick)
    row.addWidget(clear)
    tools._foamcad_pick, tools._foamcad_clear = pick, clear
    return tools


def main():
    import FoamApp as App
    import FoamGui as Gui
    from PySide6 import QtGui, QtTest, QtWidgets as W

    from Gui import i18n, options_host

    def settle(ms):
        W.QApplication.processEvents()
        Gui.updateGui()
        QtTest.QTest.qWait(ms)

    def panel(fields, tools):
        now, options_host._pick_tools = options_host._pick_tools, tools or options_host._pick_tools
        try:
            options_host.show_options("PointLook", "Point", fields, lambda _values: None)
        finally:
            options_host._pick_tools = now
        dock = Gui.getMainWindow().findChild(W.QDockWidget, "FoamCADOptions")
        for toggle, _content, _names in dock._foamcad_groups.values():
            toggle.setChecked(True)
        settle(800)
        if QtGui.QGuiApplication.focusObject() is not None:  # no blinking cursor in the picture
            QtGui.QGuiApplication.focusObject().clearFocus()
        settle(200)
        box = dock.findChild(W.QWidget, "FoamCADPoint_position")
        pick, clear = (dock.findChild(W.QToolButton, "FoamCADPick%s_position" % n) for n in ("Button", "Clear"))
        found = {"picture": dock.grab().toImage(), "panel": dock.widget().minimumSizeHint().width(),
                 "row": box.parentWidget().minimumSizeHint().width(), "size": dock.size().toTuple(),
                 "beside": pick.y() == clear.y() and pick.x() < clear.x()}
        dock._foamcad_close()
        settle(200)
        return found

    check(i18n.current_language() in ("", "en"), "the window is in English", i18n.current_language())
    Gui.activateWorkbench("FoamCADModel")
    doc = App.newDocument("Look")
    settle(500)
    Field = options_host.OptionField
    fields = (Field("diameter", "Diameter", default=6.0),
              Field("position", "Hole centre", "pick", (1.0, 2.0, 3.0), kinds=("Point",),
                    help="Click the face where the hole goes, or type the point in mm"),
              Field("face", "Face", "pick", "", kinds=("Face",), limit=1))
    before, after, again = panel(fields, row_of_both), panel(fields, None), panel(fields, row_of_both)
    folder = os.environ.get("P24_CHECK_EVIDENCE")
    if folder:
        before["picture"].save(str(Path(folder) / "point-field-before.png"))
        after["picture"].save(str(Path(folder) / "point-field-now.png"))
    check(before["picture"] == again["picture"], "the picture of the old panel is the same twice (the comparison holds)")
    check(after["beside"], "Pick and Clear are side by side")
    check(after["picture"] == before["picture"], "the panel is the same to the pixel", (before["size"], after["size"]))
    check((after["panel"], after["row"]) == (before["panel"], before["row"]), "the panel is as wide as before",
          "panel %d, row %d; before %d, %d" % (after["panel"], after["row"], before["panel"], before["row"]))

    wider = options_host.tr  # the same panel with German words on the two buttons
    options_host.tr = lambda text, *rest: {"Pick": "Wählen", "Clear": "Löschen"}.get(text) or wider(text, *rest)
    try:
        german = panel(fields, None)
    finally:
        options_host.tr = wider
    check(not german["beside"] and german["row"] < before["row"] + 1,
          "with longer words they stand one above the other, no wider than the English panel",
          "row %d, English %d" % (german["row"], before["row"]))
    App.closeDocument(doc.Name)
    settle(200)


try:
    main()
except BaseException:  # noqa: BLE001 - a crash is a FAIL row
    check(False, "the check ran to its end", traceback.format_exc())
print("SUMMARY point_field_look_gui_check: %s" % ("%d failed" % len(FAILED) if FAILED else "all passed"), flush=True)
