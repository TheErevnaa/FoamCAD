# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-028 parity lane PC, the SpaceMouse rows, through Display > Orient >
Lock SpaceMouse Rotation and its menu. Prints [PASS]/[FAIL] per parity row id.

No device is needed: the switches are the Spaceball Motion parameters the built-in SpaceMouse support reads at
every motion event (SM01-SM03); Rotate Around Selection sets "Window center", slides the view onto a selected
box and switches the pan axes off while it is selected (SM04); with "No rotation while editing a sketch" on, a
sketch in edit locks the rotation and gives it back on leaving (SM05). Every parameter is put back at the end.
"""
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import preferences_page
    from Gui import spacemouse_services as sm

    app = QtWidgets.QApplication.instance()
    passed = failed = 0

    def check(row, label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s %s" % ("PASS" if condition else "FAIL", row, label), flush=True)

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    motion = FoamApp.ParamGet(sm.MOTION_GROUP)
    prefs = FoamApp.ParamGet(sm.PREFS)
    view_prefs = FoamApp.ParamGet(sm.VIEW_PREFS)
    keep_motion = {k: motion.GetBool(k, True) for k in (sm.ROTATIONS, sm.TRANSLATIONS, sm.ROLL, *sm.ALL_AXES)}
    keep_prefs = {k: prefs.GetBool(k, d) for k, d in ((sm.ORBIT_PARAM, False), (sm.CENTER_PARAM, True),
                                                      (sm.LOCK_PAN_PARAM, True), (sm.SKETCH_PARAM, False))}
    keep_mode = view_prefs.GetInt("RotationMode", 0)
    doc = None
    try:
        # ---- SM01-SM03: the locks ---------------------------------------------------------
        for row, command, parameter in (("SM01", "FoamCAD_SpaceMouseLockRotation", sm.ROTATIONS),
                                        ("SM02", "FoamCAD_SpaceMouseLockTranslation", sm.TRANSLATIONS),
                                        ("SM03", "FoamCAD_SpaceMouseLockHorizon", sm.ROLL)):
            motion.SetBool(parameter, True)
            FoamGui.runCommand(command, 0)
            settle(0.2)
            locked = not motion.GetBool(parameter, True)
            FoamGui.runCommand(command, 0)
            settle(0.2)
            check(row, "%s sets Spaceball Motion %s off and back on" % (command, parameter),
                  locked and motion.GetBool(parameter, True))

        # ---- SM04: rotate around the selection --------------------------------------------
        doc = FoamApp.newDocument("P28PCSpaceMouse")
        box = doc.addObject("Part::Feature", "Box")
        box.Shape = Part.makeBox(20, 20, 20)
        box.Placement.Base = FoamApp.Vector(200, 0, 0)
        other = doc.addObject("Part::Feature", "Other")
        other.Shape = Part.makeBox(20, 20, 20)
        doc.recompute()
        FoamGui.activeView().viewIsometric()
        FoamGui.SendMsgToActiveView("ViewFit")
        settle()
        view_prefs.SetInt("RotationMode", 1)
        prefs.SetBool(sm.CENTER_PARAM, True)
        prefs.SetBool(sm.LOCK_PAN_PARAM, True)
        FoamGui.runCommand("FoamCAD_SpaceMouseOrbitSelection", 0)
        settle()
        state = sm.state()
        check("SM04", "Rotate Around Selection runs with Window center (%s)" % state,
              state["orbit_selection"] and state["service"] and state["rotation_mode"] == sm.WINDOW_CENTER)
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(box)
        settle(1.0)
        camera = FoamGui.activeView().getCameraNode()
        from pivy import coin

        direction = camera.orientation.getValue().multVec(coin.SbVec3f(0, 0, -1))
        focal = camera.position.getValue() + direction * camera.focalDistance.getValue()
        centre = coin.SbVec3f(210, 10, 10)
        miss = (focal - centre).length()
        check("SM04", "selecting slides the view onto the selection (focal point %.2f mm from it)" % miss, miss < 1.0)
        check("SM04", "the pan axes are off while it is selected (%s)" % [
            motion.GetBool(k, True) for k in ("PanLREnable", "PanUDEnable")],
            not motion.GetBool("PanLREnable", True) and not motion.GetBool("PanUDEnable", True))
        FoamGui.Selection.clearSelection()
        settle(0.5)
        check("SM04", "nothing selected gives the pan axes back", motion.GetBool("PanLREnable", True))
        FoamGui.runCommand("FoamCAD_SpaceMouseOrbitSelection", 0)
        settle()
        state = sm.state()
        check("SM04", "switching it off stops it and gives the rotation mode back (%s)" % state,
              not state["orbit_selection"] and not state["service"] and state["rotation_mode"] == 1)

        # ---- SM05: no rotation in a sketch, and the preference rows ---------------------------
        page = preferences_page.PreferencesPage()
        boxes = [page.form.findChild(QtWidgets.QCheckBox, "FoamCADPref_" + k)
                 for k in (sm.ORBIT_PARAM, sm.CENTER_PARAM, sm.LOCK_PAN_PARAM, sm.SKETCH_PARAM)]
        check("SM05", "the preferences carry the four SpaceMouse options", all(b is not None for b in boxes))
        page.form.deleteLater()
        prefs.SetBool(sm.SKETCH_PARAM, True)
        motion.SetBool(sm.ROTATIONS, True)
        sm.apply_all()
        sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
        doc.recompute()
        FoamGui.ActiveDocument.setEdit(sketch.Name)
        settle(1.0)
        inside = not motion.GetBool(sm.ROTATIONS, True)
        FoamGui.ActiveDocument.resetEdit()
        settle(1.0)
        check("SM05", "a sketch in edit locks the rotation and leaving gives it back (%s -> %s)" % (
            inside, not motion.GetBool(sm.ROTATIONS, True)), inside and motion.GetBool(sm.ROTATIONS, True))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("ALL", "the check ran to the end", False)
    finally:
        for key, value in keep_prefs.items():
            prefs.SetBool(key, value)
        sm.apply_all()
        for key, value in keep_motion.items():
            motion.SetBool(key, value)
        view_prefs.SetInt("RotationMode", keep_mode)
        if doc is not None:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("P28 PC SpaceMouse GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p28_pc_spacemouse_gui_check"):
    sys.exit(main())
