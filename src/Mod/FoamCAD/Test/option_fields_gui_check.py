# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: facade options reachable from the GUI.

Each tool is opened from its command on a real fixture, the new option fields
are set in the Options card (or the Feature Browser's edit dialog), the tool
is committed, and the model is checked for what those fields asked for:

  * Feature Browser edits a Part::Thickness wall (PropertyQuantity, BUG-011);
  * Share Topology (PREP.SHARE_TOPOLOGY) with an editable body list, tolerance and name_interfaces;
  * CHT Contact passes its contact tolerance;
  * Datum placed at Position X/Y/Z (BUG-026); a World plane also shows Offset (BUG-3440);
  * Rotating Region names its halves and regions (BUG-029);
  * Define Baffle takes faces and a name (BUG-025);
  * Linear Pattern takes a name (BUG-013); Circular Pattern a centre (BUG-050);
  * Bind offers Placement.Base.x and a bound parameter moves the body (BUG-037).

Screenshots of the new option panels go to FOAMCAD_OPTION_FIELDS_OUT
(default Plan/artifacts/quadcopter-benchmark-20260930/shots).
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import resolve  # noqa: E402
import os
import tempfile
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke, session
    from foamcad.facade import Quantity

    output = Path(os.environ.get("FOAMCAD_OPTION_FIELDS_OUT") or (
        Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-option_fields_gui_check"))))
    output.mkdir(parents=True, exist_ok=True)
    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def mm(v):
        return Quantity(float(v), "mm")

    def settle():
        for _ in range(20):
            app.processEvents()

    def new_doc(name):
        doc = FoamApp.newDocument(name)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.activeDocument().activeView().viewAxonometric()
        return doc

    def feature(doc, name, shape):
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = shape
        doc.recompute()
        from Gui.history_observer import install as install_history
        session(doc)
        install_history().reconcile(doc, "fixture " + name)
        return obj

    def select(doc, *items):
        FoamGui.Selection.clearSelection()
        for item in items:
            name, _, sub = item.partition(".")
            if sub:
                FoamGui.Selection.addSelection(doc.Name, name, sub)
            else:
                FoamGui.Selection.addSelection(doc.Name, name)
        settle()

    def open_tool(command, direct=False):
        if direct:
            # The command is disabled by its capability row; drive the
            # registered instance so the panel itself is still exercised.
            from Gui.commands import _REGISTERED_COMMANDS
            _REGISTERED_COMMANDS[command].Activated()
        else:
            FoamGui.runCommand(command, 0)
        settle()
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        ok = dock is not None and dock.isVisible()
        check("%s opens the Options card" % command, ok)
        if ok and dock._foamcad_preview_timer is not None:
            dock._foamcad_preview_timer.stop()
        return dock if ok else None

    def set_field(dock, name, value):
        widget = dock._foamcad_fields[name][0]
        if isinstance(widget, QtWidgets.QCheckBox):
            widget.setChecked(bool(value))
        elif isinstance(widget, QtWidgets.QComboBox):
            widget.setCurrentIndex(widget.findText(str(value)))
        elif isinstance(widget, QtWidgets.QLineEdit):
            widget.setText(str(value))
        else:
            widget.setValue(value)
        dock._foamcad_preview_timer.stop()

    def shot(dock, name):
        FoamGui.updateGui()
        for group in getattr(dock, "_foamcad_groups", {}).values() or ():
            try:
                group.setChecked(True)  # expand disclosures for the picture
            except Exception:  # noqa: BLE001 - a group may not be checkable
                pass
        settle()
        path = output / name
        check("saved " + name, dock.grab().save(str(path)))

    def commit(dock, label):
        result = resolve(dock._foamcad_apply())
        ok = result is not None and (result.succeeded or result.needs_review)
        check("%s commits (%s)" % (label, getattr(result, "message", None) or
                                    getattr(getattr(result, "status", None), "value", None)), ok)
        settle()
        return result if ok else None

    def artifact(result, kind):
        return [a.payload for a in (result.artifacts if result else ()) if a.kind == kind]

    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance")
    background = prefs.GetBool("BackgroundPreview", True)
    prefs.SetBool("BackgroundPreview", False)
    docs = []
    try:
        # ---- 1. Feature Browser edits a shell wall (BUG-011)
        doc = new_doc("OptionFieldsShell")
        docs.append(doc)
        box = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", length=mm(40), width=mm(40),
                     height=mm(40))).created[0].identifier
        r = _settled(invoke("CAD.SHELL", base=box, faces=[6], thickness=mm(2), name="Shell"))
        shell = doc.getObject("Shell")
        check("fixture: shell with a 2 mm wall", r.succeeded and shell is not None
              and abs(abs(shell.Value.Value) - 2.0) < 1e-9)
        volume_before = shell.Shape.Volume
        from Gui import panel
        dock = panel.show_feature_browser_panel()
        settle()
        tree = dock._foamcad_tree
        target = None
        for i in range(tree.topLevelItemCount()):
            top = tree.topLevelItem(i)
            if top.data(0, QtCore.Qt.UserRole) == "Shell":
                for j in range(top.childCount()):
                    if top.child(j).text(0) == "Value":
                        target = top.child(j)
        check("Feature Browser lists the shell's Value as a primary dimension (unit %r)"
              % (target.text(3) if target else None), target is not None and target.text(3) == "mm")
        if target is not None:
            tree.setCurrentItem(target)
            seen = {}

            def answer():
                dialog = next((w for w in _qt_live.top_level_widgets()
                               if w.windowTitle() == "Edit dimension" and w.isVisible()), None)
                if dialog is None:
                    QtCore.QTimer.singleShot(100, answer)
                    return
                seen["label"] = dialog.findChild(QtWidgets.QLabel).text()  # number_box.ask_number
                dialog.findChild(QtWidgets.QAbstractSpinBox).setValue(-3.5)
                dialog.accept()

            QtCore.QTimer.singleShot(100, answer)
            panel._edit_feature(dock)
            _idle()
            settle()
            check("edit dialog offered the wall in mm (%r)" % seen.get("label"),
                  seen.get("label") == "Value (mm)")
            check("wall edited to 3.5 mm through the facade (Value=%s, status=%r)"
                  % (shell.Value, dock._foamcad_status.text()),
                  abs(shell.Value.Value + 3.5) < 1e-9 and shell.Shape.Volume > volume_before)
            check("shell recomputed valid", shell.isValid() and shell.Shape.isValid())
            window.grab().save(str(output / "gui-options-feature-browser-thickness.png"))
        dock.close()

        # ---- 2. Share Topology (PREP.SHARE_TOPOLOGY)
        doc = new_doc("OptionFieldsShare")
        docs.append(doc)
        feature(doc, "BlockA", Part.makeBox(10, 10, 10))
        feature(doc, "BlockB", Part.makeBox(10, 10, 10, FoamApp.Vector(10.005, 0, 0)))
        select(doc, "BlockA", "BlockB")
        from Gui.commands import _REGISTERED_COMMANDS
        share = _REGISTERED_COMMANDS["FoamCAD_ShareTopology"]
        check("Share Topology button is enabled (capability gui column; "
              "IsActive=%s)" % share.IsActive(), share.IsActive())
        dock = open_tool("FoamCAD_ShareTopology", direct=not share.IsActive())
        if dock is not None:
            # W7-X35: auto_tolerance and overlap_owner were added since (R4); the three fields must still be offered
            check("Share Topology offers bodies, tolerance and name_interfaces (%s)" % sorted(dock._foamcad_fields),
                  {"bodies", "tolerance", "name_interfaces"} <= set(dock._foamcad_fields))
            check("the body list is prefilled from the selection (%s)"
                  % dock._foamcad_fields["bodies"][0].text(),
                  dock._foamcad_fields["bodies"][0].text() == "BlockA, BlockB")
            set_field(dock, "tolerance", 0.01)
            set_field(dock, "name_interfaces", False)
            shot(dock, "gui-options-share-topology.png")
            r = commit(dock, "Share Topology")
            payload = artifact(r, "shared_topology")
            check("shared topology created at the 0.01 mm tolerance across a 0.005 mm gap (%s)"
                  % (payload[0].get("tolerance_mm") if payload else None),
                  bool(payload) and abs(payload[0]["tolerance_mm"] - 0.01) < 1e-12
                  and any(o.Name.startswith("SharedTopology") for o in doc.Objects))
            check("name_interfaces unticked created no interface pair",
                  r is not None and not artifact(r, "interface_pair"))

        # ---- 3. CHT Contact tolerance
        doc = new_doc("OptionFieldsCht")
        docs.append(doc)
        feature(doc, "Fluid", Part.makeBox(20, 20, 20))
        feature(doc, "Chip", Part.makeBox(5, 5, 5, FoamApp.Vector(20, 5, 5)))
        select(doc, "Fluid", "Chip")
        dock = open_tool("FoamCAD_ChtSplit")
        if dock is not None:
            check("CHT Contact offers the contact tolerance", "tolerance" in dock._foamcad_fields)
            set_field(dock, "tolerance", 0.05)
            shot(dock, "gui-options-cht-tolerance.png")
            r = commit(dock, "CHT Contact")
            payload = artifact(r, "cht_contact")
            check("CHT ran at the 0.05 mm tolerance from the panel (%s)"
                  % (payload[0].get("tolerance_mm") if payload else None),
                  bool(payload) and abs(payload[0]["tolerance_mm"] - 0.05) < 1e-12)

        # ---- 4. Datum at a position
        doc = new_doc("OptionFieldsDatum")
        docs.append(doc)
        FoamGui.Selection.clearSelection()
        dock = open_tool("FoamCAD_CreateDatum")
        if dock is not None:
            set_field(dock, "reference", "World")
            settle()
            check("World datum shows Position X/Y/Z and the plane Offset (BUG-3440)",
                  dock._foamcad_fields["position_x"][0].isVisibleTo(dock)
                  and dock._foamcad_fields["offset"][0].isVisibleTo(dock))
            set_field(dock, "position_x", 10.0)
            set_field(dock, "position_y", 20.0)
            set_field(dock, "position_z", 30.0)
            set_field(dock, "plane", "XZ")
            shot(dock, "gui-options-datum-position.png")
            r = commit(dock, "Datum")
            plane = doc.getObject(r.created[0].identifier) if r and r.created else None
            base = plane.Placement.Base if plane is not None else None
            check("datum plane placed at (10, 20, 30) (got %s)" % (base,),
                  base is not None and (base - FoamApp.Vector(10, 20, 30)).Length < 1e-9)

        # ---- 5. Rotating Region names
        doc = new_doc("OptionFieldsRotating")
        docs.append(doc)
        feature(doc, "Domain", Part.makeBox(100, 100, 100))
        _settled(invoke("SEM.VOLUME.CREATE", members=["Domain"], name="Air", role="fluid_volume"))
        select(doc, "Domain")
        dock = open_tool("FoamCAD_RotatingRegion")
        if dock is not None:
            set_field(dock, "name", "Rotor")
            set_field(dock, "region_name", "Rotor zone")
            set_field(dock, "outside_name", "FarField")
            set_field(dock, "outside_region_name", "Far field")
            shot(dock, "gui-options-rotating-names.png")
            commit(dock, "Rotating Region")
            names = {row["display_name"] for row in session(doc).named_regions()}
            check("halves named Rotor / FarField (%s)" % sorted(o.Name for o in doc.Objects),
                  doc.getObject("Rotor") is not None and doc.getObject("FarField") is not None)
            check("regions named Rotor zone / Far field (%s)" % sorted(names),
                  {"Rotor zone", "Far field"} <= names)

        # ---- 6. Define Baffle faces and name
        doc = new_doc("OptionFieldsBaffle")
        docs.append(doc)
        sheet = Part.Shell([Part.makePlane(10, 10), Part.makePlane(10, 10, FoamApp.Vector(10, 0, 0))])
        feature(doc, "Screen", sheet)
        select(doc, "Screen.Face2")
        dock = open_tool("FoamCAD_BaffleDefine")
        if dock is not None:
            check("Define Baffle pre-fills the picked face (%r)"
                  % dock._foamcad_fields["faces"][0].text(),
                  # W7-X35: A6-04 made faces a pick list of picked refs ("Screen.Face2"), not a typed number
                  dock._foamcad_fields["faces"][0].text() in ("Screen.Face2", "2"))
            set_field(dock, "name", "Mesh screen")
            shot(dock, "gui-options-baffle.png")
            commit(dock, "Baffle/Membrane")
            rows = [row for row in session(doc).named_regions()
                    if row["display_name"] == "Mesh screen"]
            check("baffle region 'Mesh screen' holds only Face2 (%s)"
                  % (rows[0]["members"] if rows else None),
                  len(rows) == 1 and len(rows[0]["members"]) == 1
                  and rows[0]["members"][0].endswith("Face2"))

        # ---- 7. Linear Pattern name
        doc = new_doc("OptionFieldsPattern")
        docs.append(doc)
        feature(doc, "Peg", Part.makeBox(5, 5, 5))
        select(doc, "Peg")
        dock = open_tool("FoamCAD_PatternLinear")
        if dock is not None:
            set_field(dock, "name", "PegRow")
            commit(dock, "Linear Pattern")
            check("pattern named PegRow", doc.getObject("PegRow") is not None)

        # ---- 7b. Circular Pattern turns about a typed centre (BUG-050)
        feature(doc, "Hub", Part.makeBox(5, 5, 5))
        select(doc, "Hub")
        dock = open_tool("FoamCAD_PatternCircular")
        if dock is not None:
            check("Circular Pattern shows Centre X/Y/Z",
                  {"centre_x", "centre_y", "centre_z"} <= set(dock._foamcad_fields))
            set_field(dock, "count", 2)
            set_field(dock, "centre_x", 20.0)
            set_field(dock, "name", "HubPair")
            shot(dock, "gui-options-circular-centre.png")
            commit(dock, "Circular Pattern")
            pair = doc.getObject("HubPair")
            xmax = pair.Shape.BoundBox.XMax if pair is not None else None
            check("the copy turns about x=20 (XMax %s, expected 40)" % xmax,
                  xmax is not None and abs(xmax - 40.0) < 1e-6)

        # ---- 8. Bind target list offers placement coordinates
        doc = new_doc("OptionFieldsBind")
        docs.append(doc)
        name = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", length=mm(10), width=mm(10),
                      height=mm(10))).created[0].identifier
        from Gui import panel_param
        targets = panel_param._targets_for("property", doc.getObject(name))
        check("Bind offers Placement.Base.x/y/z (%s)" % targets[-3:],
              {"Placement.Base.x", "Placement.Base.y", "Placement.Base.z"} <= set(targets))
        r1 = invoke("PARAM.REGISTER", name="Block x", value=mm(0))
        r2 = invoke("PARAM.BIND.PROPERTY", parameter="block_x", object=name,
                    property="Placement.Base.x")
        # SET stores the value; REGENERATE (the panel's Regenerate) applies it.
        r3 = _settled(invoke("PARAM.REGENERATE", values={"block_x": mm(15)}))
        x = doc.getObject(name).Placement.Base.x
        check("a parameter bound to Placement.Base.x moves the box (x=%s; %s)"
              % (x, [getattr(r, "message", None) for r in (r1, r2, r3)]),
              all(r is not None and r.succeeded for r in (r1, r2, r3)) and abs(x - 15) < 1e-9)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        prefs.SetBool("BackgroundPreview", background)
        options = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        if options is not None and getattr(options, "_foamcad_close", None):
            try:
                options._foamcad_close()
            except Exception:  # noqa: BLE001
                pass
        for doc in docs:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("OPTION FIELDS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "option_fields_gui_check"):
    sys.exit(main())
