# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: CR-06 / PM-5 part configurations on the live panel.

The Parameters dock has a Configurations section (list, Activate / Add /
Duplicate / Edit / Delete, and one table with a column per configuration:
parameter values, suppression checkboxes, part number / description /
material). This drives it on a bolt: add through the ribbon command, edit
cells, tick the chamfer suppression, duplicate, edit through the dialog,
activate (one undo step), and watch a configuration whose chamfer cannot be
built be refused in the panel with the previous one intact.

    python Distribution/gui_evidence.py --script Test/q03_config_gui_check.py
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import math
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    commands = sys.modules.get("Gui.commands")
    if commands is None:
        import Gui.commands as commands
    from foamcad.facade import Quantity
    from Gui import panel_param

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def answer_inline(fill):
        """BUG-2877 (part 3): Add and Edit open their form inline in the Parameters panel (A6-12, BUG-2982), not as
        a modal dialog; fill it and press its OK, as a person does."""
        settle(0.5)
        dock = panel_param.show_parameters_panel()
        form = getattr(dock, "_foamcad_inline", None)
        check("the form opened inline in the Parameters panel", form is not None)
        if form is None:
            return
        fill(form)
        form.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()

    def volume(d, length, hd, hh, c, chamfered=True):
        r, rh = d / 2.0, hd / 2.0
        v = math.pi * r * r * length + math.pi * rh * rh * hh
        return v - (math.pi * c * c * (r - c / 3.0) if chamfered else 0.0)

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    doc = FoamApp.newDocument("ConfigGUI")
    try:
        FoamApp.setActiveDocument(doc.Name)
        body = doc.addObject("PartDesign::Body", "Bolt")
        shank = body.newObject("PartDesign::AdditiveCylinder", "Shank")
        shank.Radius, shank.Height = 3.0, 20.0
        head = body.newObject("PartDesign::AdditiveCylinder", "Head")
        head.Radius, head.Height = 5.0, 4.0
        head.Placement = FoamApp.Placement(FoamApp.Vector(0, 0, 0), FoamApp.Rotation(FoamApp.Vector(1, 0, 0), 180))
        doc.recompute()
        edge = next(i for i, e in enumerate(head.Shape.Edges, 1)
                    if e.Curve.__class__.__name__ == "Circle" and abs(e.Curve.Center.z - 20.0) < 1e-6)
        chamfer = body.newObject("PartDesign::Chamfer", "Chamfer")
        chamfer.Base = (head, ["Edge%d" % edge])
        chamfer.Size = 0.6
        doc.recompute()

        invoke = commands.invoke
        for name, value in (("Shank d", 6.0), ("Length", 20.0), ("Head d", 10.0), ("Head h", 4.0), ("Chamfer", 0.6)):
            invoke("PARAM.REGISTER", name=name, value=mm(value), minimum=mm(0.1))
        invoke("PARAM.REGISTER", name="Shank r", formula="shank_d / 2")
        invoke("PARAM.REGISTER", name="Head r", formula="head_d / 2")
        for pid, obj, prop in (("shank_r", "Shank", "Radius"), ("length", "Shank", "Height"),
                               ("head_r", "Head", "Radius"), ("head_h", "Head", "Height"),
                               ("chamfer", "Chamfer", "Size")):
            invoke("PARAM.BIND.PROPERTY", parameter=pid, object=obj, property=prop)
        _settled(invoke("PARAM.REGENERATE", values={}))

        dock = panel_param.show_parameters_panel()
        settle(1.0)
        window = FoamGui.getMainWindow()
        group = window.findChild(QtWidgets.QGroupBox, "FoamCADParamConfigs")
        check("Configurations section is in the Parameters dock", group is not None)
        listing = dock._foamcad_config_list
        matrix = dock._foamcad_config_table
        for name in ("activate", "add", "duplicate", "edit", "delete"):
            check("button %s present" % name, window.findChild(QtWidgets.QPushButton, "FoamCADParamConfig_" + name) is not None)
        for command in ("FoamCAD_ParamConfigActivate", "FoamCAD_ParamConfigAdd",
                        "FoamCAD_ParamConfigEdit", "FoamCAD_ParamConfigDelete"):
            check("ribbon command %s is registered" % command, FoamGui.Command.get(command) is not None)

        def names():
            return [listing.item(i).data(QtCore.Qt.UserRole) for i in range(listing.count())]

        def select(name):
            for i in range(listing.count()):
                if listing.item(i).data(QtCore.Qt.UserRole) == name:
                    listing.setCurrentRow(i)
                    return True
            return False

        def column(name):
            return dock._foamcad_config_names.index(name)

        def row_of(label_start):
            for i, spec in enumerate(dock._foamcad_config_model):
                if spec["label"].startswith(label_start):
                    return i
            raise KeyError(label_start)

        def set_cell(label_start, config, text):
            item = matrix.item(row_of(label_start), column(config))
            item.setText(text)
            settle(0.8)

        def tick(label_start, config, on):
            item = matrix.item(row_of(label_start), column(config))
            item.setCheckState(QtCore.Qt.Checked if on else QtCore.Qt.Unchecked)
            settle(0.8)

        def status():
            return dock._foamcad_status.text()

        def configs():
            return {c["name"]: c for c in panel_param.configuration_rows()}

        # -- add M6 from the current state; M8 through the ribbon command with a dialog
        panel_param.config_add(name="M6")
        settle(0.5)
        check("M6 added and active: %s" % [listing.item(i).text() for i in range(listing.count())],
              names() == ["M6"] and "(active)" in listing.item(0).text())

        def fill_name(dialog):
            dialog.findChild(QtWidgets.QLineEdit, "FoamCADParamConfigEdit_name").setText("M8")

        FoamGui.runCommand("FoamCAD_ParamConfigAdd", 0)
        answer_inline(fill_name)
        settle(1.0)
        check("M8 added through the ribbon command and a name dialog: %s" % names(), names() == ["M6", "M8"])

        # -- edit M8 in the table: values, suppression, part number
        set_cell("Shank d", "M8", "8 mm")
        set_cell("Length", "M8", "30")
        set_cell("Head d", "M8", "13")
        set_cell("Head h", "M8", "5.3")
        set_cell("Chamfer [", "M8", "0.8")
        m8 = configs()["M8"]
        check("M8 values edited in the table: %s" % {k: m8["values"][k] for k in ("shank_d", "length", "chamfer")},
              (m8["values"]["shank_d"], m8["values"]["length"], m8["values"]["chamfer"]) == (8.0, 30.0, 0.8))
        check("M6 unchanged by the M8 edits", configs()["M6"]["values"]["shank_d"] == 6.0
              and configs()["M6"]["values"]["length"] == 20.0)
        tick("Suppress Chamfer", "M8", True)
        check("M8 suppression box ticked: %s" % configs()["M8"]["suppressed"], configs()["M8"]["suppressed"] == ["Chamfer"])
        check("M6 not suppressed", configs()["M6"]["suppressed"] == [])
        set_cell("Part number", "M8", "BLT-M8x30")
        set_cell("Material", "M8", "Brass")
        check("M8 part number and material typed in the table",
              configs()["M8"]["properties"]["part_number"] == "BLT-M8x30" and configs()["M8"]["properties"]["material"] == "Brass")

        # -- duplicate, then edit through the dialog
        select("M8")
        panel_param.config_add(name="M8 copy", duplicate=True)
        settle(0.5)
        copy = configs().get("M8 copy")
        check("duplicate carries values, suppression and properties",
              copy is not None and copy["values"] == configs()["M8"]["values"] and copy["suppressed"] == ["Chamfer"]
              and copy["properties"]["part_number"] == "BLT-M8x30")
        select("M8 copy")

        def fill_edit(dialog):
            fields = {e.objectName(): e for e in dialog.findChildren(QtWidgets.QLineEdit)}
            fields["FoamCADParamConfigEdit_name"].setText("M8L")
            fields["FoamCADParamConfigEdit_part_number"].setText("BLT-M8x40")
            fields["FoamCADParamConfigEdit_material"].setText("Steel 8.8")

        FoamGui.runCommand("FoamCAD_ParamConfigEdit", 0)
        answer_inline(fill_edit)
        settle(1.0)
        c = configs()
        check("Edit dialog renamed to M8L with new part number/material: %s" % sorted(c),
              "M8L" in c and "M8 copy" not in c and c["M8L"]["properties"]["part_number"] == "BLT-M8x40"
              and c["M8L"]["properties"]["material"] == "Steel 8.8" and c["M8"]["properties"]["part_number"] == "BLT-M8x30")

        # -- activate M8 (double-click): values + suppression, one undo step
        was = (round(body.Shape.Volume, 6), chamfer.Suppressed)
        select("M8")
        item = listing.currentItem()
        listing.itemDoubleClicked.emit(item)
        settle(1.2)
        want = volume(8, 30, 13, 5.3, 0.8, chamfered=False)
        check("M8 active: volume %.4f = closed form %.4f (no chamfer)" % (body.Shape.Volume, want),
              abs(body.Shape.Volume - want) < 1e-6 * want and chamfer.Suppressed)
        now = (round(body.Shape.Volume, 6), chamfer.Suppressed)
        doc.undo()
        settle(0.5)
        back = (round(body.Shape.Volume, 6), chamfer.Suppressed)
        doc.redo()
        settle(0.5)
        check("one Undo restores the previous model %s, one Redo returns %s" % (back, now),
              back == was and (round(body.Shape.Volume, 6), chamfer.Suppressed) == now)
        check("panel marks M8 active: %s" % [listing.item(i).text() for i in range(listing.count())],
              any(listing.item(i).text() == "M8  (active)" for i in range(listing.count())))
        # activate M6 with the button: chamfer returns
        select("M6")
        window.findChild(QtWidgets.QPushButton, "FoamCADParamConfig_activate").click()
        settle(1.2)
        want = volume(6, 20, 10, 4, 0.6)
        check("M6 active via the Activate button: volume %.4f = %.4f, chamfer back" % (body.Shape.Volume, want),
              abs(body.Shape.Volume - want) < 1e-6 * want and not chamfer.Suppressed)

        # -- a configuration whose chamfer cannot be built is refused in the panel
        panel_param.config_add(name="Bad")
        settle(0.5)
        set_cell("Shank d", "Bad", "4")
        set_cell("Chamfer [", "Bad", "3")
        before = (round(body.Shape.Volume, 6), shank.Radius.Value, configs()["M6"]["active"])
        undo0 = list(doc.UndoNames)
        select("Bad")
        panel_param.config_activate("Bad")
        settle(1.0)
        text = status()
        check("Bad refused, failing feature named in the panel: %s" % text.splitlines()[0][:160],
              "Chamfer" in text and "remains active" in text)
        check("model and active configuration intact after the refusal",
              (round(body.Shape.Volume, 6), shank.Radius.Value, configs()["M6"]["active"]) == before
              and not configs()["Bad"]["active"])
        check("no undo step from the refusal", list(doc.UndoNames) == undo0)
        check("Bad's values still hold the failing numbers (edit them to repair)",
              configs()["Bad"]["values"]["chamfer"] == 3.0)

        # -- delete: the active one is refused, another goes
        select("M6")
        panel_param.config_delete()
        settle(0.6)
        check("deleting the active configuration is refused: %s" % status().splitlines()[0][:120],
              "M6" in configs() and "active" in status())
        select("M8L")
        panel_param.config_delete()
        settle(0.6)
        check("M8L deleted: %s" % sorted(configs()), "M8L" not in configs() and "M8" in configs())
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("Q03 CONFIG GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "q03_config_gui_check"):
    sys.exit(main())
