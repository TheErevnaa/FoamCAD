# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live Qt check that every visible Move Options row has its own space."""

import os
import tempfile
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets
    from Gui.commands_direct import MoveComponent
    from Gui import options_host

    output = Path(os.environ.get("FOAMCAD_OPTIONS_GUI_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-options_move_visible_gui_check"))).resolve()
    output.mkdir(parents=True, exist_ok=True)
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += bool(condition)
        failed += not bool(condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    doc = FoamApp.newDocument("MoveOptionsVisible")
    try:
        window = FoamGui.getMainWindow()
        window.resize(1920, 1080)
        box = doc.addObject("Part::Box", "MoveTarget")
        box.Length, box.Width, box.Height = 30, 10, 10
        doc.recompute()
        FoamGui.activeDocument().activeView().viewAxonometric()
        FoamGui.activeDocument().activeView().fitAll()
        FoamGui.Selection.addSelection(doc.Name, box.Name)
        MoveComponent().Activated()
        QtTest.QTest.qWait(500)
        dock = options_host._find()
        check("Move options opens", dock is not None)
        if dock is None:
            return 1
        scroll = dock.findChild(QtWidgets.QScrollArea)
        body = scroll.widget()
        labels = {label.text(): label for label in body.findChildren(QtWidgets.QLabel)}
        field_order = ("position_x", "position_y", "position_z", "rotation",
                       "axis", "frame", "reference", "anchor_x", "anchor_y", "anchor_z")
        rows = []
        for name in field_order:
            widget, units = dock._foamcad_fields[name]
            label_text = {
                "position_x": "Position X", "position_y": "Position Y",
                "position_z": "Position Z", "rotation": "Rotate by",
                "axis": "About axis", "frame": "Frame", "reference": "Reference object",
                "anchor_x": "Anchor offset X", "anchor_y": "Anchor offset Y",
                "anchor_z": "Anchor offset Z",
            }[name]
            label = labels[label_text]
            label_rect = QtCore.QRect(label.mapTo(body, QtCore.QPoint()), label.size())
            field_rect = QtCore.QRect(widget.mapTo(body, QtCore.QPoint()), widget.size())
            if units is not None:
                field_rect = field_rect.united(QtCore.QRect(
                    units.mapTo(body, QtCore.QPoint()), units.size()))
            rows.append((name, label_rect, field_rect))
            check(name + " label and field do not overlap",
                  not label_rect.intersects(field_rect))
            check(name + " control keeps style height",
                  widget.height() >= widget.sizeHint().height())
        for (_name, _label, previous), (next_name, next_label, _field) in zip(
                rows, rows[1:]):
            check("row before " + next_name + " stays separate",
                  not previous.intersects(next_label))
        # The saved dock layout decides a docked height (a lone dock fills
        # its column), so float the dock at known heights: short, the body
        # must scroll at its full height; tall, it must fit.
        dock.setFloating(True)
        QtTest.QTest.qWait(300)
        need = body.sizeHint().height()

        def dock_height(height):
            dock.resize(dock.width(), height)
            QtTest.QTest.qWait(300)
            return scroll.viewport().height()

        def full_height():
            # The wrapped status line changes with the preview text; the rows
            # need the layout's height at the body's current width.
            fit = body.heightForWidth(body.width())
            return fit if fit > 0 else body.sizeHint().height()

        def all_rows_shown():
            return all(child.geometry().bottom() < body.height()
                       for child in body.findChildren(QtWidgets.QWidget)
                       if child.parent() is body and child.isVisible())

        short = dock_height(dock.minimumHeight())
        fit = full_height()
        check("short dock is shorter than the body (%d < %d)" % (short, fit), short < fit)
        check("Options body scrolls when it does not fit (range %d, body %d, need %d)"
              % (scroll.verticalScrollBar().maximum(), body.height(), fit),
              scroll.verticalScrollBar().maximum() > 0 and body.height() >= fit
              and all_rows_shown())
        tall = dock_height(need + dock.height() - short + 20)
        fit = full_height()
        check("tall dock holds the body (%d >= %d)" % (tall, fit), tall >= fit)
        check("Options body does not clip or scroll when it fits (range %d, body %d, need %d)"
              % (scroll.verticalScrollBar().maximum(), body.height(), fit),
              scroll.verticalScrollBar().maximum() == 0 and body.height() >= fit
              and all_rows_shown())
        dock.setFloating(False)
        image = output / "move-options-visible-rows.png"
        check("full-window screenshot saved", window.grab().save(str(image)) and image.exists())
    except Exception:
        traceback.print_exc()
        check("Move visible-row fixture completes", False)
    finally:
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("MOVE OPTIONS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "options_move_visible_gui_check"):
    sys.exit(main())
