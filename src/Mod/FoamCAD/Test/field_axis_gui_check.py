# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-070, every X/Y/Z length field's
in-canvas handle drags along the axis it is labelled with.

The handle axis came from a fixed name list (length/width/height/position_*,
x/y/z, pad_*); Circular Pattern's Centre X/Y/Z, Rotating Region's Base X/Y/Z
and any other axis-named field fell back to the selection normal, so the arrow
pointed along +Z while the label said X. Each tool is opened from its command
on a live selection and each field is picked in the "Dimension to drag" list.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    shots = Path(os.environ.get("FOAMCAD_FIELD_AXIS_SHOTS", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-field_axis_gui_check"))).resolve()
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def direction_of(dock, name):
        chooser = next((box for box in dock.findChildren(QtWidgets.QComboBox)
                        if box.accessibleName() == "Dimension to drag"), None)
        index = chooser.findData(name) if chooser is not None else -1
        if index < 0:
            return None
        chooser.setCurrentIndex(index)
        settle(0.3)
        handle = getattr(dock, "_foamcad_handle", None)
        vector = getattr(handle, "direction", None)
        return None if vector is None else tuple(round(v, 6) for v in (vector.x, vector.y, vector.z))

    def tool(command, expected, shot=None):
        FoamGui.runCommand(command)
        settle(1.0)
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check("%s opens the Options dock with a handle" % command,
              dock is not None and getattr(dock, "_foamcad_handle", None) is not None)
        if dock is None:
            return
        for name, axis in expected.items():
            got = direction_of(dock, name)
            check("%s: %s drags along %s (got %s)" % (command, name, axis, got), got == axis)
        normal = getattr(getattr(dock, "_foamcad_handle", None), "normal", None)
        normal = None if normal is None else tuple(round(v, 6) for v in (normal.x, normal.y, normal.z))
        # Before BUG-070 a field missing from the name list took this normal.
        print("[INFO] %s selection normal (the old fallback): %s" % (command, normal), flush=True)
        if shot:
            shots.mkdir(parents=True, exist_ok=True)
            window.grab().save(str(shots / shot))
            check("screenshot %s saved" % shot, (shots / shot).is_file())
        dock._foamcad_close()
        settle(0.5)

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    X, Y, Z = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
    doc = None
    try:
        doc = FoamApp.newDocument("FieldAxisGUI")
        FoamGui.setActiveDocument(doc.Name)
        result = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(20),
                        width=mm(20), height=mm(20)))
        block = doc.getObject(result.created[0].identifier)
        settle()
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(block)
        # BUG-070: Centre X/Y/Z had no axis and followed the selection normal.
        tool("FoamCAD_PatternCircular", {"centre_x": X, "centre_y": Y, "centre_z": Z},
             shot="bug070-circular-pattern-centre.png")
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(block)
        # Base X/Y/Z are new; Height kept its legacy +Z.
        tool("FoamCAD_RotatingRegion", {"base_x": X, "base_y": Y, "base_z": Z, "height": Z})
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        if doc is not None and FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("FIELD AXIS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "field_axis_gui_check"):
    sys.exit(main())
