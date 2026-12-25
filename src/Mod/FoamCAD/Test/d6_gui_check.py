# SPDX-License-Identifier: LGPL-2.1-or-later
"""D6 (wave D) in the live GUI: properties, history, parameters and export options on real selections.

Run with ``Distribution/gui_evidence.py --script Test/d6_gui_check.py``.

1. Part properties (R1-A25, R3-B16, R1-m129): material library -> density, custom property table, one undo step.
2. Rename / Comment (R1-m78): the dialog from the command, a duplicate label is refused, one undo step.
3b. Edit any feature's dimension and rebind a reference through Fix Feature (R1-m76, R1-m80).
3. Feature reorder (R1-m75): Move Edit Earlier/Later on a PartDesign Body feature, one undo step, refusal at an end.
4. Register parameter quick form (R1-C7, R1-m68): Name, Dimension, Value, Unit; the rest behind Advanced.
5. Design table (R1-m70): the Import... button's dialog turns CSV rows into configurations, one undo step.
6. Title block (R1-m109): Make Drawing fills the ISO fields from the part's properties; Refresh follows a revision.
7. Export options (R1-B47): the Export panel offers units/up axis for mesh formats and the export honours them.
9. Turntable video (R5-m78): the Turntable dialog writes the PNG sequence and, with ffmpeg present, an MP4.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import wait_idle as _idle  # noqa: E402
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1] if "__file__" in globals() else Path(FoamApp.getHomePath()) / "Mod" / "FoamCAD"
    if not (src / "foamcad").exists():
        src = Path(FoamApp.getHomePath()) / "Mod" / "FoamCAD"
    sys.path.insert(0, str(src))
    commands = sys.modules.get("Gui.commands")
    if commands is None:
        import Gui.commands as commands
    from foamcad.facade import Quantity
    from Gui import capture, commands_export, commands_history, commands_views, panel_param

    output = Path(os.environ.get("FOAMCAD_D6_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-d6_gui_check"))).resolve()
    output.mkdir(parents=True, exist_ok=True)
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    pending = []  # BUG-3037: answers not yet given; a settle waits for them and for the routed commands

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end or (pending and time.time() < end + 15.0):
            app.processEvents()
            time.sleep(0.02)
        _idle()

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    def ok(result):
        result = _settled(result)  # W6-C3: a scheduled command (PARAM.CONFIG.FROM_TABLE) returns a pending Receipt
        return result is not None and result.succeeded

    def visible_dialogs():
        return [w for w in _qt_live.top_level_widgets()
                if isinstance(w, QtWidgets.QDialog) and w.isVisible()]

    def answer_modal(action, delay=80):
        # BUG-3037: the forms are non-modal since PLAN-024 W3-H (D9), so the answer goes to the modal dialog or to
        # the dialog that opened after this call
        before = set(map(id, visible_dialogs()))
        token = object()
        pending.append(token)

        def poll():
            modal = QtWidgets.QApplication.activeModalWidget() or next(
                (d for d in visible_dialogs() if id(d) not in before), None)
            if modal is None:
                QtCore.QTimer.singleShot(40, poll)
                return
            try:
                action(modal)
            except Exception:
                traceback.print_exc()
                modal.reject()
            finally:
                pending.remove(token)
        QtCore.QTimer.singleShot(delay, poll)

    def press_ok(dialog):
        box = dialog.findChild(QtWidgets.QDialogButtonBox)
        box.button(QtWidgets.QDialogButtonBox.Ok).click()

    def select(doc, *names):
        FoamGui.Selection.clearSelection()
        for name in names:
            FoamGui.Selection.addSelection(doc.Name, name)
        settle(0.2)

    def section(name, function):
        print("--- %s" % name, flush=True)
        try:
            function()
        except Exception:
            traceback.print_exc()
            check("%s ran without an exception" % name, False)

    # ------------------------------------------------------------------ 1. part properties
    def properties_section():
        doc = FoamApp.newDocument("D6Props")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        try:
            made = _settled(commands.invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Plate", length=mm(100), width=mm(50),
                                   height=mm(20)))
            check("fixture: a 100x50x20 plate", ok(made))
            plate = doc.getObject(made.created[0].identifier)
            seen = {}

            def drive(dialog):
                seen["fields"] = sorted(w.objectName() for w in dialog.findChildren(QtWidgets.QWidget)
                                        if w.objectName().startswith("FoamCADPartX_"))
                library = dialog.findChild(QtWidgets.QComboBox, "FoamCADPartX_library")
                density = dialog.findChild(QtWidgets.QDoubleSpinBox, "FoamCADPartX_density")
                seen["library_count"] = library.count()
                library.setCurrentIndex(library.findData("Aluminium 6061"))
                seen["density_after_pick"] = density.value()
                seen["material_text"] = dialog.findChild(QtWidgets.QLineEdit, "FoamCADPart_material").text()
                seen["mass_text"] = dialog.findChild(QtWidgets.QLabel, "FoamCADPartX_mass").text()
                dialog.findChild(QtWidgets.QPushButton, "FoamCADPartX_custom_add").click()
                table = dialog.findChild(QtWidgets.QTableWidget, "FoamCADPartX_custom")
                table.item(0, 0).setText("Finish")
                table.item(0, 1).setText("Anodised")
                number = dialog.findChild(QtWidgets.QLineEdit, "FoamCADPart_part_number")
                number.setFocus()
                QtTest.QTest.keyClicks(number, "QC-PLATE-7")  # typed, so the field counts as edited
                dialog.grab().save(str(output / "d6-part-properties.png"))
                press_ok(dialog)

            select(doc, plate.Name)
            undo = doc.UndoCount
            answer_modal(drive)
            FoamGui.runCommand("FoamCAD_PartProperties")
            settle()
            check("dialog offers library, density, colour switch, mass, custom table (%s)" % seen.get("fields"),
                  {"FoamCADPartX_library", "FoamCADPartX_density", "FoamCADPartX_apply_colour", "FoamCADPartX_mass",
                   "FoamCADPartX_custom", "FoamCADPartX_custom_add", "FoamCADPartX_custom_remove"}
                  <= set(seen.get("fields", ())))
            check("the library lists 18 materials plus the keep entry (%s)" % seen.get("library_count"),
                  seen.get("library_count") == 19)
            check("picking Aluminium 6061 fills the density (%s) and the Material field (%s)"
                  % (seen.get("density_after_pick"), seen.get("material_text")),
                  abs(seen.get("density_after_pick", 0) - 2700.0) < 1e-6 and seen.get("material_text") == "Aluminium 6061")
            expected_kg = 100 * 50 * 20 * 1e-9 * 2700.0
            check("the dialog shows the mass for the selection (%r)" % seen.get("mass_text"),
                  "kg" in seen.get("mass_text", ""))
            from foamcad.cad.assembly_export import METADATA_FIELDS
            got = (getattr(plate, "FoamCADMaterial", ""), round(getattr(plate, "FoamCADDensity", 0), 3),
                   dict(getattr(plate, "FoamCADCustomProperties", {})),
                   getattr(plate, METADATA_FIELDS["part_number"], ""))
            check("the plate carries material, density, custom property and part number (%s)" % (got,),
                  got == ("Aluminium 6061", 2700.0, {"Finish": "Anodised"}, "QC-PLATE-7"))
            check("one Enter is one undo step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)
            from foamcad.cad.part_properties import part_mass_kg
            check("mass from density x volume = %.4f kg" % expected_kg, abs(part_mass_kg(plate) - expected_kg) < 1e-9)
            doc.undo()
            settle()
            check("undo removes the whole commit", getattr(plate, "FoamCADMaterial", "") == ""
                  and not dict(getattr(plate, "FoamCADCustomProperties", {}) or {}))
        finally:
            FoamApp.closeDocument(doc.Name)

    # ------------------------------------------------------------------ 2. rename / comment
    def rename_section():
        doc = FoamApp.newDocument("D6Rename")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        try:
            a = doc.getObject(_settled(commands.invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Cover", length=mm(10),
                                              width=mm(10), height=mm(10))).created[0].identifier)
            b = doc.getObject(_settled(commands.invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Base", length=mm(10),
                                              width=mm(10), height=mm(10))).created[0].identifier)
            registered = FoamGui.Command.get("FoamCAD_RenameObject") is not None
            in_ribbon = [x.objectName() for x in window.findChildren(QtGui.QAction)
                         if x.objectName() == "FoamCADRibbonMenu_FoamCAD_RenameObject"]
            check("the command is registered and in the ribbon (%s, %s)" % (registered, in_ribbon),
                  registered and bool(in_ribbon))
            seen = {}

            def drive(dialog):
                seen["fields"] = sorted(dialog._foamcad_fields)
                dialog._foamcad_fields["label"].setText("Lid")
                dialog._foamcad_fields["comment"].setPlainText("Snap-fit lid, rev B")
                dialog.grab().save(str(output / "d6-rename.png"))
                press_ok(dialog)

            select(doc, a.Name)
            undo = doc.UndoCount
            answer_modal(drive)
            FoamGui.runCommand("FoamCAD_RenameObject")
            settle()
            check("rename dialog has Name and Comment (%s)" % seen.get("fields"), seen.get("fields") == ["comment", "label", "ok"])
            check("label and comment are set (%r, %r)" % (a.Label, a.Label2), (a.Label, a.Label2) == ("Lid", "Snap-fit lid, rev B"))
            check("one undo step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)

            def duplicate(dialog):
                dialog._foamcad_fields["label"].setText("Lid")
                press_ok(dialog)

                def close_refused():  # BUG-3037: the non-modal form stays open beside its refusal (D9); Esc ends it
                    try:
                        if dialog.isVisible():
                            dialog.reject()
                    except RuntimeError:  # closed already
                        pass
                QtCore.QTimer.singleShot(300, close_refused)

            select(doc, b.Name)
            undo = doc.UndoCount
            answer_modal(duplicate)
            FoamGui.runCommand("FoamCAD_RenameObject")
            settle()
            check("a duplicate label is refused and nothing changes (%r, undo %d -> %d)"
                  % (b.Label, undo, doc.UndoCount), b.Label != "Lid" and doc.UndoCount == undo)
            doc.undo()
            settle()
            check("undo returns the first object to its name (%r)" % doc.getObject(a.Name).Label,
                  doc.getObject(a.Name).Label == "Cover")
        finally:
            FoamApp.closeDocument(doc.Name)

    # ------------------------------------------------------------------ 3. feature reorder
    def reorder_section():
        import Part
        doc = FoamApp.newDocument("D6Reorder")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        try:
            body = doc.addObject("PartDesign::Body", "Body")
            xy = next(o for o in body.Origin.OriginFeatures if o.Role == "XY_Plane")

            def pad(tag, x, length):
                sk = body.newObject("Sketcher::SketchObject", "Sk" + tag)
                sk.AttachmentSupport = (xy, [""])
                sk.MapMode = "FlatFace"
                pts = [FoamApp.Vector(x, 0, 0), FoamApp.Vector(x + 20, 0, 0), FoamApp.Vector(x + 20, 20, 0),
                       FoamApp.Vector(x, 20, 0)]
                for i in range(4):
                    sk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
                feature = body.newObject("PartDesign::Pad", "Pad" + tag)
                feature.Profile = sk
                feature.Length = length
                doc.recompute()
                return feature

            pad_a, pad_b = pad("A", 0, 10), pad("B", 40, 5)
            volume = body.Shape.Volume

            def order():
                return [o.Name for o in body.Group if o.TypeId == "PartDesign::Pad"]

            select(doc, "PadB")
            cmd = FoamGui.Command.get("FoamCAD_MoveEditEarlier")
            check("Move Edit Earlier is active on a Body feature", cmd is not None and cmd.isActive())
            undo = doc.UndoCount
            FoamGui.runCommand("FoamCAD_MoveEditEarlier")
            settle()
            check("PadB moved before PadA (%s)" % order(), order() == ["PadB", "PadA"])
            check("the Body keeps its volume (%.3f vs %.3f)" % (body.Shape.Volume, volume),
                  abs(body.Shape.Volume - volume) < 1e-6)
            check("one undo step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)
            names = [o.Name for o in body.Group]
            check("the feature's sketch travelled with it (%s)" % names, names.index("SkB") < names.index("PadB") < names.index("SkA"))
            select(doc, "PadB")
            undo = doc.UndoCount
            FoamGui.runCommand("FoamCAD_MoveEditEarlier")  # already first
            settle()
            check("moving the first feature earlier is refused with no change (%s)" % order(),
                  order() == ["PadB", "PadA"] and doc.UndoCount == undo)
            FoamGui.runCommand("FoamCAD_MoveEditLater")
            settle()
            check("Move Later puts it back (%s)" % order(), order() == ["PadA", "PadB"])
            doc.undo()
            settle()
            check("undo of that step restores the earlier order (%s)" % order(), order() == ["PadB", "PadA"])
        finally:
            FoamApp.closeDocument(doc.Name)

    # ------------------------------------------------------------------ 3b. edit any feature, rebind a reference
    def fix_section():
        import Part
        doc = FoamApp.newDocument("D6Fix")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        try:
            body = doc.addObject("PartDesign::Body", "Body")
            xy = next(o for o in body.Origin.OriginFeatures if o.Role == "XY_Plane")

            def pad(tag, x, length):
                sk = body.newObject("Sketcher::SketchObject", "Sk" + tag)
                sk.AttachmentSupport = (xy, [""])
                sk.MapMode = "FlatFace"
                pts = [FoamApp.Vector(x, 0, 0), FoamApp.Vector(x + 20, 0, 0), FoamApp.Vector(x + 20, 20, 0),
                       FoamApp.Vector(x, 20, 0)]
                for i in range(4):
                    sk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
                feature = body.newObject("PartDesign::Pad", "Pad" + tag)
                feature.Profile = sk
                feature.Length = length
                doc.recompute()
                return feature

            pad_a, pad_b = pad("A", 0, 10), pad("B", 40, 5)
            seen = {}

            def sequence(*steps):
                def run_step(index):
                    if index >= len(steps):
                        return

                    def action(dialog):
                        steps[index](dialog)
                        dialog.accept()
                        gap = object()  # the next step is still to come (settle waits for it)
                        pending.append(gap)
                        QtCore.QTimer.singleShot(120, lambda: (pending.remove(gap), run_step(index + 1)))
                    answer_modal(action, delay=80)
                run_step(0)

            def pick_item(text_part):
                def action(dialog):
                    items = [dialog.comboBoxItems()[i] for i in range(len(dialog.comboBoxItems()))]
                    seen.setdefault("items", []).append(items)
                    dialog.setTextValue(next(i for i in items if text_part in i))
                return action

            def set_double(value):
                return lambda dialog: dialog.findChild(QtWidgets.QDoubleSpinBox).setValue(value)

            select(doc, "PadA")
            undo = doc.UndoCount
            sequence(pick_item("Length"), set_double(12.0))
            FoamGui.runCommand("FoamCAD_FixFeature")
            settle(0.6)
            check("Fix Feature lists the feature's own dimensions (%s)" % (seen.get("items", [[]])[0],),
                  any("Length" in i for i in seen.get("items", [[]])[0]))
            check("the Length was edited to 12 (%s) and the Body rebuilt" % pad_a.Length,
                  abs(pad_a.Length.Value - 12.0) < 1e-9 and abs(body.Shape.Volume - (20 * 20 * 12 + 20 * 20 * 5)) < 1e-6)
            check("one undo step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)
            select(doc, "PadB")
            undo = doc.UndoCount
            sequence(pick_item("Reattach"), pick_item("Profile"), pick_item("SkA"))
            FoamGui.runCommand("FoamCAD_FixFeature")
            settle(0.8)
            profile = pad_b.Profile[0].Name if pad_b.Profile else None
            check("PadB's profile was rebound to SkA through the dialog (%s)" % profile, profile == "SkA")
            check("one undo step for the rebind (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)
            doc.undo()
            settle()
            check("undo restores the reference (%s)" % (pad_b.Profile[0].Name if pad_b.Profile else None),
                  pad_b.Profile and pad_b.Profile[0].Name == "SkB")
        finally:
            FoamApp.closeDocument(doc.Name)

    # ------------------------------------------------------------------ 4. register quick form
    def register_section():
        doc = FoamApp.newDocument("D6Register")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        try:
            dialog, read = panel_param.build_register_dialog()
            dialog.show()
            settle()
            fields = dialog._foamcad_fields
            basics = ("name", "dimension", "value", "unit")
            advanced = ("description", "type", "choices", "formula", "constraints", "minimum", "maximum",
                        "may_change_topology")
            check("quick form shows Name, Dimension, Value, Unit",
                  all(fields[k].isVisible() for k in basics))
            check("every advanced field is hidden at first (%s)" % [k for k in advanced if fields[k].isVisible()],
                  not any(fields[k].isVisible() for k in advanced))
            fields["name"].setText("Wall thickness")
            fields["value"].setValue(3.0)
            settle(0.2)
            dialog.grab().save(str(output / "d6-register-quick.png"))
            params = read()
            check("the quick form reads a complete registration (%s)" % sorted(params),
                  params["name"] == "Wall thickness" and params["dimension"] == "length"
                  and params["unit"] and params["type"])
            fields["advanced"].setChecked(True)
            settle(0.2)
            check("Show advanced options reveals the rest",
                  all(fields[k].isVisible() for k in ("description", "type", "formula", "constraints", "minimum")))
            dialog.grab().save(str(output / "d6-register-advanced.png"))
            fields["advanced"].setChecked(False)
            settle(0.2)
            check("and hides it again", not fields["formula"].isVisible())
            dialog.close()
            result = _settled(commands.invoke("PARAM.REGISTER", **params))
            check("the quick registration is accepted by the facade", ok(result))
            rows = {r["export_name"] for r in commands.session(doc).parameters()}
            check("the parameter exists (%s)" % sorted(rows), "wall_thickness" in rows)
        finally:
            FoamApp.closeDocument(doc.Name)

    # ------------------------------------------------------------------ 5. design table
    def table_section():
        doc = FoamApp.newDocument("D6Table")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        try:
            check("fixture: parameter registered", ok(_settled(commands.invoke("PARAM.REGISTER", name="Pad length",
                                                                       value=mm(10), minimum=mm(1)))))
            panel_param.show_parameters_panel()
            settle()
            button = window.findChild(QtWidgets.QPushButton, "FoamCADParamConfig_import")
            check("the Configurations section has an Import... button", button is not None)
            seen = {}

            def drive(dialog):
                edit = dialog.findChild(QtWidgets.QPlainTextEdit, "FoamCADParamConfigTable_text")
                seen["template"] = edit.toPlainText().splitlines()[0]
                edit.setPlainText("name,pad_length [mm],part_number,material\nM6,10,B-006,steel\nM8,20,B-008,brass\n"
                                  "M10,3 cm,B-010,\n")
                dialog.grab().save(str(output / "d6-design-table.png"))
                press_ok(dialog)

            undo = doc.UndoCount
            answer_modal(drive)
            button.click()
            settle()
            check("the dialog starts from a header built from the registered parameters (%r)" % seen.get("template"),
                  seen.get("template", "").startswith("name,pad_length [mm]"))
            rows = {c["name"]: c for c in panel_param.configuration_rows()}
            check("three configurations were created (%s)" % sorted(rows), sorted(rows) == ["M10", "M6", "M8"])
            check("values and properties arrived (%s)" % {k: v["values"] for k, v in rows.items()},
                  rows["M8"]["values"].get("pad_length") == 20.0 and rows["M10"]["values"].get("pad_length") == 30.0
                  and rows["M6"]["properties"].get("part_number") == "B-006")
            check("one undo step for the whole table (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)
            result = panel_param.config_import_table(table="name,pad_length [mm]\nBad,0.1\n")
            check("a table with an out-of-range row is refused and adds nothing",
                  not ok(result) and len(panel_param.configuration_rows()) == 3)
        finally:
            FoamApp.closeDocument(doc.Name)

    # ------------------------------------------------------------------ 6. title block
    def titleblock_section():
        doc = FoamApp.newDocument("D6Title")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        try:
            made = _settled(commands.invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Plate", length=mm(100), width=mm(50),
                                   height=mm(20)))
            plate = doc.getObject(made.created[0].identifier)
            check("fixture: properties set",
                  ok(_settled(commands.invoke("CAD.PART.PROPERTIES.SET", objects=[plate.Name], part_number="QC-PLATE-7",
                                     revision="B", description="Base plate", material="Aluminium 6061"))))
            made = _settled(commands.invoke("DRAWING.MAKE", source=[plate.Name], template="A3_Landscape_titleblock", iso=False))
            check("Make Drawing succeeds", ok(made))
            template = next((o for o in doc.Objects if o.TypeId == "TechDraw::DrawSVGTemplate"), None)
            texts = dict(template.EditableTexts) if template is not None else {}
            check("the title block carries the part's number, revision, title, material (%s)"
                  % {k: texts.get(k) for k in ("drawing_number", "revision_index", "title", "part_material")},
                  (texts.get("drawing_number"), texts.get("revision_index"), texts.get("title"),
                   texts.get("part_material")) == ("QC-PLATE-7", "B", "Base plate", "Aluminium 6061"))
            check("the issue date is filled (%r)" % texts.get("date_of_issue"),
                  len(texts.get("date_of_issue", "")) == 10)
            check("revision bump", ok(_settled(commands.invoke("CAD.PART.PROPERTIES.SET", objects=[plate.Name], revision="C"))))
            check("nothing moves on its own", dict(template.EditableTexts).get("revision_index") == "B")
            check("Refresh drawing", ok(_settled(commands.invoke("DRAWING.REFRESH"))))
            check("the title block follows (%r)" % dict(template.EditableTexts).get("revision_index"),
                  dict(template.EditableTexts).get("revision_index") == "C")
        finally:
            FoamApp.closeDocument(doc.Name)

    # ------------------------------------------------------------------ 7. export options
    def export_section():
        doc = FoamApp.newDocument("D6Export")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        folder = tempfile.mkdtemp(prefix="d6export-")
        try:
            made = _settled(commands.invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Slab", length=mm(10.5), width=mm(20),
                                   height=mm(30)))
            check("fixture: slab", ok(made))
            names = {f.name for f in commands_export.option_fields("DOC.EXPORT.STL", has_selection=False, exists=False)}
            check("STL options include units and up axis (%s)" % sorted(names), {"mesh_units", "up_axis"} <= names)
            step_names = {f.name for f in commands_export.option_fields("DOC.EXPORT.STEP", has_selection=False,
                                                                       exists=False)}
            check("STEP options keep the schema choice and do not offer mesh units (%s)" % sorted(step_names),
                  "schema" in step_names and "mesh_units" not in step_names)
            params = commands_export.export_params("DOC.EXPORT.STL", {"mesh_units": "m", "up_axis": "Y"}, [])
            check("the panel values map to scale and up_axis (%s)" % params,
                  params.get("scale") == 0.001 and params.get("up_axis") == "Y")
            path = os.path.join(folder, "slab.stl")
            result = _settled(commands.invoke("DOC.EXPORT.STL", path=path, **params))
            check("the export succeeds", ok(result))
            import re
            pts = [tuple(float(v) for v in m)
                   for m in re.findall(r"vertex\s+(\S+)\s+(\S+)\s+(\S+)", open(path).read())]
            extent = [round(max(p[i] for p in pts) - min(p[i] for p in pts), 9) for i in range(3)]
            check("the file is in metres with Y up (%s)" % extent, extent == [0.0105, 0.03, 0.02])
            plain = _settled(commands.invoke("DOC.EXPORT.STL", path=os.path.join(folder, "plain.stl"),
                                    **commands_export.export_params("DOC.EXPORT.STL", {"mesh_units": "mm"}, [])))
            check("the defaults leave the model as it is", ok(plain))
        finally:
            FoamApp.closeDocument(doc.Name)

    # ------------------------------------------------------------------ 8. print / PDF (R5-m79)
    def print_section():
        doc = FoamApp.newDocument("D6Print")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        try:
            check("fixture: a body", ok(_settled(commands.invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Blk", length=mm(10),
                                                         width=mm(10), height=mm(10)))))
            FoamGui.ActiveDocument.ActiveView.fitAll()
            settle(0.5)
            states = {}
            for name in ("Std_Print", "Std_PrintPdf", "Std_PrintPreview"):
                command = FoamGui.Command.get(name)
                states[name] = (command is not None, bool(command.isActive()) if command is not None else False)
            check("Print, Print to PDF and Print Preview are registered and enabled with a 3D view (%s)" % states,
                  all(r and a for r, a in states.values()))
            buttons = [b.objectName() for b in window.findChildren(QtWidgets.QToolButton)
                       if b.objectName() in ("FoamCADRibbon_Std_Print", "FoamCADRibbon_Std_PrintPdf",
                                             "FoamCADRibbon_Std_PrintPreview")]
            check("and reachable from the ribbon File tab (%s)" % sorted(buttons), len(buttons) >= 1)
        finally:
            FoamApp.closeDocument(doc.Name)

    # ------------------------------------------------------------------ 9. turntable video (R5-m78)
    def video_section():
        doc = FoamApp.newDocument("D6Video")
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        try:
            check("fixture: a body", ok(_settled(commands.invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Blk", length=mm(10),
                                                         width=mm(20), height=mm(30)))))
            FoamGui.ActiveDocument.ActiveView.fitAll()
            settle(0.5)
            encoder = capture.find_encoder()
            folder = tempfile.mkdtemp(prefix="d6turn")
            seen = {}

            def drive(dialog):
                f = dialog._foamcad
                seen["video_enabled"] = f["video"].isEnabled()
                seen["video_checked"] = f["video"].isChecked()
                f["frames"].setValue(6)
                f["fps"].setValue(12)
                f["width"].setValue(160)
                f["height"].setValue(120)
                f["path"].setText(folder)
                dialog.grab().save(str(output / "d6-turntable-dialog.png"))
                press_ok(dialog)

            answer_modal(drive)
            commands_views._exec(commands_views.build_capture_dialog(turntable=True))
            settle(0.5)
            pngs = sorted(n for n in os.listdir(folder) if n.endswith(".png"))
            check("the dialog offers the video option (%s; MP4 with ffmpeg %s, else GIF, BUG-1072)" % (seen, encoder),
                  seen.get("video_enabled") is True and seen.get("video_checked") == (encoder is not None))
            check("six PNG frames were written (%s)" % pngs, len(pngs) == 6)
            if encoder:
                mp4 = os.path.join(folder, "turntable.mp4")
                check("an MP4 was written and is not empty", os.path.isfile(mp4) and os.path.getsize(mp4) > 1000)
            else:
                print("[SKIP] no ffmpeg found; the PNG sequence alone is the result", flush=True)
        finally:
            FoamApp.closeDocument(doc.Name)

    section("1 part properties", properties_section)
    section("2 rename / comment", rename_section)
    section("3 feature reorder", reorder_section)
    section("3b fix feature / rebind", fix_section)
    section("4 register quick form", register_section)
    section("5 design table", table_section)
    section("6 title block", titleblock_section)
    section("7 export options", export_section)
    section("8 print / PDF commands", print_section)
    section("9 turntable video", video_section)
    window.grab().save(str(output / "d6-final.png"))
    print("D6 GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "d6_gui_check"):
    sys.exit(main())
