"""Live GUI check, PLAN-027 fix lane AF: the rows that failed their GUI replay on 1cdc81ad5e.

- BUG-4091 (R829): Pull on an edge, Action Chamfer, Done, Pull on an edge again: the Action reads Edge round.
- BUG-3687 / BUG-3863 (R845): Clearance with a component picked in the view (its part stored in another file) lists
  the component, not the part file's feature, and gives a reading; pre-selected, armed and unarmed picks.
- BUG-4090 / 3729 / 3723 (R820): the Scale panel with a body and a datum LCS selected, Scale about = Coordinate
  system and Centroid, factors 2, 1, 1: a solid of twice the volume, all faces Plane, no B-spline warning.
- BUG-3650 / BUG-3628 (R825): the units chip names the unit system in force and follows Preferences; a click opens
  Preferences on General with the unit-system combo focused.

Run under Distribution/gui_evidence.py (the session record is the result).
"""
import os
import sys
import tempfile

PASS = FAIL = 0


def check(condition, label, detail=""):
    global PASS, FAIL
    PASS += int(bool(condition))
    FAIL += int(not condition)
    print("[%s] %s %s" % ("PASS" if condition else "FAIL", label, detail))
    sys.stdout.flush()


def main():
    import FoamApp
    import FoamGui as Gui
    import Part
    from PySide6 import QtWidgets
    from job_wait import resolve, wait_idle

    app = QtWidgets.QApplication.instance()
    window = Gui.getMainWindow()
    V = FoamApp.Vector

    def settle(n=20):
        for _ in range(n):
            app.processEvents()

    status = []
    window.statusBar().messageChanged.connect(lambda m: status.append(m) if m else None)

    def options():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock if dock is not None and dock.isVisible() and hasattr(dock, "_foamcad_fields") else None

    def close_tool():
        dock = options()
        if dock is not None:
            dock._foamcad_close()
        Gui.Selection.clearSelection()
        settle()

    # ---- BUG-4091: edge Pull opens at Edge round after a Chamfer ----
    doc = FoamApp.newDocument("AF4091")
    box = doc.addObject("Part::Feature", "Box")
    box.Shape = Part.makeBox(40, 30, 20)
    doc.recompute()
    Gui.updateGui()

    def open_edge_pull(edge):
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, "Box", "Edge%d" % edge)
        settle()
        dock = options()
        if dock is None or dock._foamcad_tool_id != "Pull":  # an armed Pull opens on the pick by itself
            Gui.runCommand("FoamCAD_Pull")
            settle(30)
            dock = options()
        return dock

    dock = open_edge_pull(1)
    check(dock is not None and "mode" in dock._foamcad_fields, "edge Pull opens its panel")
    if dock is not None:
        action = dock._foamcad_fields["mode"][0]
        check(action.currentText() == "Edge round", "edge Pull opens at Edge round", action.currentText())
        keep = [b for b in dock.findChildren(QtWidgets.QCheckBox) if b.text() == "Keep tool open"]
        if keep:
            keep[0].setChecked(True)  # the replay's state: Pull applies on leaving and stays open
        action.setCurrentIndex(action.findText("Chamfer"))
        dock._foamcad_fields["distance"][0].setValue(2.0)
        settle()
        volume = box.Shape.Volume
        resolve(dock._foamcad_apply())
        wait_idle()
        settle(60)
        chamfered = [o for o in doc.Objects if o.isDerivedFrom("Part::Feature") and o.Visibility and o.Name != "Box"]
        check(bool(chamfered) and chamfered[-1].Shape.Volume < volume - 1.0, "Chamfer applied",
              "%s" % [(o.Name, round(o.Shape.Volume, 1)) for o in chamfered])
        after = options()
        print("after Done: %s" % (after._foamcad_tool_id if after is not None else "no options form"))
        check(after is None or "mode" not in after._foamcad_fields
              or after._foamcad_fields["mode"][0].currentText() == "Edge round",
              "after Done no form holds the Chamfer Action")
        target = chamfered[-1] if chamfered else box
        close_tool()
        Gui.Selection.addSelection(doc.Name, target.Name, "Edge%d" % len(target.Shape.Edges))
        settle()
        dock = options()
        if dock is None or dock._foamcad_tool_id != "Pull":
            Gui.runCommand("FoamCAD_Pull")
            settle(30)
            dock = options()
        mode = dock._foamcad_fields["mode"][0].currentText() if dock is not None and "mode" in dock._foamcad_fields \
            else None
        check(mode == "Edge round", "reopened edge Pull reads Edge round (not Chamfer)", str(mode))
        close_tool()
    FoamApp.closeDocument(doc.Name)
    settle()

    # ---- BUG-3687 / BUG-3863: Clearance on a component picked in the view ----
    folder = tempfile.mkdtemp(prefix="af3863-")
    part_doc = FoamApp.newDocument("AFPart")
    part_body = part_doc.addObject("App::Part", "Body")  # the replay's part: a body whose tip is Chamfer
    chamfer = part_doc.addObject("Part::Feature", "Chamfer")
    chamfer.Shape = Part.makeBox(10, 10, 10)
    part_body.addObject(chamfer)
    part_doc.recompute()
    part_doc.saveAs(os.path.join(folder, "AFPart.foamcad"))
    asm = FoamApp.newDocument("AFAsm")
    asm.saveAs(os.path.join(folder, "AFAsm.foamcad"))  # a link to another file needs its owner saved
    container = asm.addObject("App::Part", "Asm")
    hinge = asm.addObject("App::Link", "Hinge")
    hinge.LinkedObject = part_body
    container.addObject(hinge)
    housing = asm.addObject("Part::Feature", "Housing")
    housing.Shape = Part.makeBox(10, 10, 10, V(30, 0, 0))
    asm.recompute()
    asm.saveAs(os.path.join(folder, "AFAsm.foamcad"))
    FoamApp.setActiveDocument(asm.Name)
    Gui.getDocument(asm.Name).activeView()
    Gui.setActiveDocument(asm.Name)
    settle()

    def view_pick_component():
        Gui.Selection.addSelection(asm.Name, "Asm", "Hinge.Chamfer.Face3")

    Gui.Selection.clearSelection()
    view_pick_component()
    settle()
    resolved = [(e.DocumentName, e.ObjectName) for e in Gui.Selection.getSelectionEx()]
    print("resolved view pick: %s" % resolved)
    check(any(d == part_doc.Name for d, _ in resolved), "fixture: the view pick resolves into the part's file",
          str(resolved))

    def bodies(dock):
        return [r.strip() for r in dock._foamcad_fields["bodies"][0].text().split(",") if r.strip()]

    def clearance(case):
        dock = options()
        if dock is None:
            check(False, "%s: Clearance opened its panel" % case)
            return
        listed = bodies(dock)
        check(sorted(listed) == ["Housing", "Hinge"] or sorted(listed) == ["Hinge", "Housing"],
              "%s: Bodies lists the component and Housing" % case, str(listed))
        before = len(status)
        result = resolve(dock._foamcad_apply())
        wait_idle()
        settle(30)
        said = " | ".join(status[before:])
        report = [a.payload for a in getattr(result, "artifacts", ()) if a.kind == "clearance_report"]
        minimum = report[0]["minimum_clearance_mm"] if report else None
        check(bool(getattr(result, "succeeded", False)) and minimum is not None and abs(minimum - 20.0) < 1e-6,
              "%s: Clearance gives a reading of 20 mm" % case, "%s; %s; %r; %s" % (
                  minimum, said[:300], result, getattr(dock, "_foamcad_status", None) and dock._foamcad_status.text()))
        check("no object named" not in said, "%s: no unresolved reference" % case)
        close_tool()

    # pre-selected in the view, then Clearance
    Gui.Selection.clearSelection()
    view_pick_component()
    Gui.Selection.addSelection(asm.Name, "Housing", "Face1")
    settle()
    Gui.runCommand("FoamCAD_Clearance")
    settle(30)
    clearance("pre-selected")

    # Clearance open, its Bodies box armed, both picked in the view
    Gui.Selection.clearSelection()
    settle()
    Gui.runCommand("FoamCAD_Clearance")
    settle(30)
    dock = options()
    if dock is not None:
        pick = dock._foamcad_fields["bodies"][1]._foamcad_pick
        if not pick.isChecked():  # an empty Bodies box opens armed
            pick.click()
        settle()
        view_pick_component()
        settle()
        Gui.Selection.addSelection(asm.Name, "Housing", "Face1")
        settle(30)
    clearance("armed pick")

    # Clearance open, nothing armed: the empty Bodies box takes the view pick (BUG-2448 route)
    Gui.Selection.clearSelection()
    settle()
    Gui.runCommand("FoamCAD_Clearance")
    settle(30)
    dock = options()
    if dock is not None:
        view_pick_component()
        settle(30)
        listed = bodies(dock)
        check("Hinge" in listed and "Chamfer" not in listed, "unarmed pick: Bodies lists the component", str(listed))
    close_tool()
    FoamApp.closeDocument(asm.Name)
    FoamApp.closeDocument(part_doc.Name)
    settle()

    # ---- BUG-4090 / 3729 / 3723: the Scale panel with a body and a datum LCS ----
    from Gui import commands

    fixture = os.path.join(os.environ.get("FOAMCAD_PLAN_ROOT", r"N:\FoamCAD\Plan"), "artifacts",
                           "plan-026-20261123", "fixtures", "bodies.foamcad")

    def scale_doc(label):
        """The replay's K01_box in a fresh document (a copy of the fixture when it is here) and a 45 deg LCS."""
        if os.path.exists(fixture):
            import shutil
            path = os.path.join(tempfile.mkdtemp(prefix="af4090-"), "bodies.foamcad")
            shutil.copy2(fixture, path)
            sdoc = FoamApp.openDocument(path)
        else:
            sdoc = FoamApp.newDocument("AF4090" + label)
            sdoc.addObject("Part::Box", "K01_box").Label = "K01_box"
            sdoc.recompute()
        FoamApp.setActiveDocument(sdoc.Name)
        Gui.setActiveDocument(sdoc.Name)
        settle()
        sbox = next(o for o in sdoc.Objects if o.Label == "K01_box")
        commands.session(sdoc)
        from foamcad.facade import Quantity
        made = resolve(commands.invoke("CAD.DATUM.CREATE", kind="lcs", position=[Quantity(0.0, "mm")] * 3, axis="Z",
                                       rotation="45 deg", name="LCS45"))
        wait_idle()
        settle()
        lcs = sdoc.getObject(made.created[0].identifier) if getattr(made, "created", None) else None
        return sdoc, sbox, lcs

    # the LCS picked in the tree (the object) and in the view (one of its axes: BUG-4090)
    for about, picked in (("Coordinate system", "tree"), ("Coordinate system", "view"), ("Centroid", "view")):
        about = "%s, LCS picked in the %s" % (about, picked)
        sdoc, sbox, lcs = scale_doc(picked)
        check(lcs is not None, "%s: fixture LCS made" % about)
        volume = sbox.Shape.Volume
        names = {o.Name for o in sdoc.Objects}
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(sdoc.Name, sbox.Name)
        if lcs is not None:
            axis = next((o.Name for o in lcs.OutList if o.TypeId == "App::Line"), "")
            Gui.Selection.addSelection(sdoc.Name, lcs.Name, axis + "." if picked == "view" else "")
        settle()
        before = len(status)
        Gui.runCommand("FoamCAD_Scale")
        settle(30)
        dock = options()
        check(dock is not None and dock._foamcad_tool_id == "Scale", "%s: Scale opens its panel" % about)
        if dock is not None:
            fields = dock._foamcad_fields
            fields["factors"][0].setText("2, 1, 1")
            choice = fields["about"][0]
            choice.setCurrentIndex(choice.findText(about.split(",")[0]))
            if about.startswith("Coordinate") and lcs is not None:
                check(fields["frame"][0].text() == lcs.Name, "%s: the Coordinate system box holds the LCS" % about,
                      fields["frame"][0].text())
            settle(30)
            wait_idle()
            settle(30)
            result = resolve(dock._foamcad_apply())
            wait_idle()
            settle(60)
            said = " | ".join(status[before:])
            print("%s: %s; %s" % (about, getattr(result, "status", None), getattr(result, "message", "")))
            new = [o for o in sdoc.Objects if o.Name not in names and getattr(o, "Shape", None) is not None
                   and o.Shape.Solids]
            types = sorted({type(f.Surface).__name__ for f in new[0].Shape.Faces}) if new else []
            ratio = new[0].Shape.Volume / volume if new else 0.0
            check(bool(getattr(result, "succeeded", False)) and len(new) == 1 and abs(ratio - 2.0) < 1e-4,
                  "%s: Scale 2, 1, 1 gives a solid of twice the volume" % about,
                  "ratio %.6f, new %s; %s" % (ratio, [o.Name for o in new], said[:300]))
            check(types == ["Plane"], "%s: every face of the result is a Plane" % about, str(types))
            text = (said + " " + str(getattr(result, "message", "")) + " "
                    + " ".join(getattr(result, "warnings", ()) or ())).lower()
            check("b-spline" not in text and "ncollection" not in text,
                  "%s: no B-spline warning, no OCCT error" % about, text[:300])
        close_tool()
        FoamApp.closeDocument(sdoc.Name)
        settle()

    # ---- BUG-3650 / BUG-3628: the units chip ----
    from PySide6 import QtCore

    units = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Units")
    saved = units.GetInt("UserSchema", 0), units.GetBool("IgnoreProjectSchema", False)
    udoc = FoamApp.newDocument("AF3650")
    FoamApp.setActiveDocument(udoc.Name)
    Gui.setActiveDocument(udoc.Name)
    settle()
    chip = window.findChild(QtWidgets.QPushButton, "FoamCADUnitsChip")
    check(chip is not None, "the status bar has the units chip")
    seen = {}

    def in_dialog(action):
        def run():
            dialog = QtWidgets.QApplication.activeModalWidget()
            if dialog is None:
                seen.setdefault("tries", 0)
                seen["tries"] += 1
                if seen["tries"] < 50:
                    QtCore.QTimer.singleShot(100, run)
                return
            QtCore.QTimer.singleShot(500, lambda: action(dialog))  # the chip's own focus step has run by then
        QtCore.QTimer.singleShot(300, run)

    def choose(index):
        def act(dialog):
            box = dialog.findChild(QtWidgets.QComboBox, "comboBox_UnitSystem")
            seen["combo"] = box is not None
            focus = QtWidgets.QApplication.focusWidget()
            seen["focus"] = focus.objectName() if focus is not None else None
            seen["shown"] = box is not None and box.isVisible()
            if index is not None and box is not None:
                box.setCurrentIndex(index)
                dialog.accept()
            else:
                dialog.reject()
        return act

    if chip is not None:
        start = units.GetInt("UserSchema", 0)
        target = 3 if start != 3 else 0  # Imperial decimal (in/lb), else Standard
        units.SetBool("IgnoreProjectSchema", False)  # the replay's state: a document's own unit system is honoured
        # the chip opens Preferences on General with the unit-system combo focused (BUG-3628)
        seen.clear()
        in_dialog(choose(None))
        chip.click()
        settle(30)
        check(seen.get("combo") and seen.get("shown"), "chip click opens Preferences on General", str(seen))
        check(seen.get("focus") == "comboBox_UnitSystem", "the unit-system combo has the focus", str(seen))
        # a unit system chosen there reaches the open document and the chip (BUG-3650)
        seen.clear()
        in_dialog(choose(target))
        chip.click()
        settle(60)
        Gui.updateGui()
        from Gui import statusbar
        want = statusbar.units_label(target)
        check(FoamApp.Units.getSchema() == target, "the chosen unit system is in force with a document open",
              "schema %s, want %s, document %s" % (FoamApp.Units.getSchema(), target, udoc.UnitSystem))
        for _ in range(40):  # the chip refreshes on the status-bar tick
            if chip.text() == want:
                break
            QtCore.QThread.msleep(50)
            settle(5)
        check(chip.text() == want, "the chip names the chosen unit system", "%r, want %r" % (chip.text(), want))
        seen.clear()
        in_dialog(choose(start))
        chip.click()
        settle(60)
        for _ in range(40):
            if chip.text() == statusbar.units_label(start):
                break
            QtCore.QThread.msleep(50)
            settle(5)
        check(chip.text() == statusbar.units_label(start), "the chip follows back to the first unit system",
              chip.text())
    units.SetInt("UserSchema", saved[0])
    units.SetBool("IgnoreProjectSchema", saved[1])
    FoamApp.closeDocument(udoc.Name)
    settle()

    print("RESULT %d passed, %d failed" % (PASS, FAIL))


main()
