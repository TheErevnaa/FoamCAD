# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-034 R4b, the Material tab and FoamCAD's material library, live.

    python Distribution/gui_evidence.py --script Test/p34_r4b_material_gui_check.py

Rows (one [PASS]/[FAIL] line each):
  T   the Material tab is in the ribbon with its five groups; Appearance is the Display tab's command;
  A   Assign Material: search "steel", click the first row, Enter: the body has the name, the id metals_steel
      and 7800 kg/m³ in one undo step; the panel shows the same density with its source; Undo takes it back;
  B   the BOM row, the mass roll-up and Part Properties give the same id and density as the Material tab;
  L   Material Library lists solids and fluids and shows a fluid's values at 20 °C and 1 atm with a source;
  F   Domain Fluid: click Air, Enter: recorded in the document, one undo step, Undo and Redo follow it, and the
      FoamMesh measure block carries the id;
  O   a file saved with the earlier table's name (Steel, 7850) opens with the id, the library density, and a
      report in the Report view and the status bar;
  U   User Material saves into the user data folder (never the shipped one) and the library lists it;
  M   through the agent session the MCP server uses: CAD.MATERIAL.LIST lists, CAD.MATERIAL.SET and
      CAD.MATERIAL.FLUID.SET set.
The user material the check saves is deleted at the end.
"""
import os
import sys
import tempfile
import time
import traceback
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    from foamcad.cad import material_library as ml
    from foamcad.cad import material_names as mn
    from foamcad.cad.part_properties import part_mass_kg, part_properties
    from foamcad.facade import Quantity
    from Gui import commands
    from Gui.ribbon_spec import TAB_BY_LABEL
    from job_wait import agent_execute, resolve, wait_idle

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""),
              flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    mm = lambda value: Quantity(float(value), "mm")  # noqa: E731

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)
        wait_idle(60.0)

    def run(op, **params):
        result = resolve(commands.invoke(op, **params))
        settle(0.2)
        return result

    def payload(result, kind, operation=None):
        for artifact in getattr(result, "artifacts", ()) or ():
            if artifact.kind == kind and (operation is None or artifact.payload.get("operation") == operation):
                return artifact.payload
        return {}

    def dock():
        found = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return found if found is not None and found.isVisible() else None

    def open_tool(command, select=()):
        FoamGui.Selection.clearSelection()
        for obj in select:
            FoamGui.Selection.addSelection(obj.Document.Name, obj.Name)
        settle(0.2)
        FoamGui.runCommand(command)
        settle(0.6)
        return dock()

    def close_tool():
        panel = dock()
        if panel is not None:
            panel.close()
        settle(0.3)

    def child(panel, kind, name):
        return panel.findChild(kind, name) if panel is not None else None

    def pick(panel, text, ident):
        """Type *text* into the search box and click the row of *ident*; the row's index, or -1."""
        search = child(panel, QtWidgets.QLineEdit, "FoamCADMaterialSearch")
        rows = child(panel, QtWidgets.QListWidget, "FoamCADMaterialList")
        search.setText(text)
        settle(0.2)
        for index in range(rows.count()):
            if rows.item(index).data(QtCore.Qt.UserRole) == ident:
                rows.setCurrentRow(index)
                settle(0.2)
                return index
        return -1

    def apply(panel):
        result = resolve(panel._foamcad_apply())
        settle(0.5)
        return result

    documents, live, saved_user = [], None, None
    folder = Path(tempfile.mkdtemp(prefix="p34_r4b_"))
    reports = []
    reporter = mn.REPORTER[0]
    try:
        # ------------------------------------------------------------------ T: the tab
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        labels = [tabs.tabText(i) for i in range(tabs.count())] if tabs is not None else []
        check("T: the ribbon has a Material tab", "Material" in labels, labels)
        tab = TAB_BY_LABEL["Material"]
        check("T: its groups are Library, Assign, Appearance, Fluid, User materials",
              [g.label for g in tab.groups] == ["Library", "Assign", "Appearance", "Fluid", "User materials"])
        for command in ("FoamCAD_MaterialLibrary", "FoamCAD_MaterialAssign", "FoamCAD_MaterialFluid",
                        "FoamCAD_MaterialUser", "FoamCAD_Appearance"):
            check("T: %s is registered" % command, FoamGui.Command.get(command) is not None)
        if "Material" in labels:
            tabs.setCurrentIndex(labels.index("Material"))
            settle()
            for command in ("FoamCAD_MaterialLibrary", "FoamCAD_MaterialAssign", "FoamCAD_Appearance",
                            "FoamCAD_MaterialFluid", "FoamCAD_MaterialUser"):
                button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + command)
                check("T: the tab shows the %s button with an icon" % command,
                      button is not None and not button.icon().isNull())

        # ------------------------------------------------------------------ A: assign
        document = FoamApp.newDocument("P34Material")
        documents.append(document)
        FoamApp.setActiveDocument(document.Name)
        FoamGui.setActiveDocument(document.Name)
        settle()
        made = run("CAD.PRIMITIVE.CREATE", kind="box", name="Bracket", length=mm(100), width=mm(50), height=mm(20))
        body = document.getObject(made.created[0].identifier)
        check("fixture: a 100 x 50 x 20 mm body", body is not None and abs(body.Shape.Volume - 1.0e5) < 1e-3)
        undo_before = document.UndoCount
        panel = open_tool("FoamCAD_MaterialAssign", [body])
        check("A: Assign Material opens its panel on the selected body", panel is not None)
        index = pick(panel, "steel", "metals_steel")
        check("A: searching 'steel' lists Steel first", index == 0, index)
        field = panel._foamcad_fields["material"][0]
        detail = child(panel, QtWidgets.QLabel, "FoamCADMaterialDetail")
        check("A: clicking the row fills the id", field.text() == "metals_steel", field.text())
        check("A: the panel shows the density with its source",
              detail is not None and "7800 kg/m³" in detail.text() and "DIN EN 12524" in detail.text(),
              detail.text() if detail is not None else None)
        result = apply(panel)
        check("A: Enter assigns through CAD.MATERIAL.SET", result is not None and result.succeeded,
              getattr(result, "message", None))
        props = part_properties(body)
        check("A: the body has the name, the id and the density",
              (props["material"], props["material_id"], props["density_kg_m3"]) == ("Steel", "metals_steel", 7800.0),
              props)
        check("A: one undo step", document.UndoCount == undo_before + 1, (undo_before, document.UndoCount))
        close_tool()
        document.undo()
        settle()
        check("A: Undo takes the material back", part_properties(body)["material_id"] == "", part_properties(body))
        document.redo()
        settle()
        check("A: Redo puts it back", part_properties(body)["material_id"] == "metals_steel")

        # ------------------------------------------------------------------ B: BOM, mass, Part Properties
        mass = part_mass_kg(body)
        check("B: the body weighs volume x 7800 kg/m³", mass is not None and abs(mass - 1.0e5 * 7800.0e-9) < 1e-9,
              mass)
        assembly = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        run("CAD.ASSEMBLY.INSERT", assembly=assembly, source=body.Name, name="L_Bracket")
        rows = payload(run("CAD.ASSEMBLY.BOM", assembly=assembly, mode="flat"), "assembly_operation", "bom").get(
            "rows", [])
        check("B: the BOM row has the material, the id and the density",
              len(rows) == 1 and (rows[0].get("material"), rows[0].get("material_id"), rows[0].get("density_kg_m3"))
              == ("Steel", "metals_steel", 7800.0), rows)
        weighed = payload(run("CAD.ASSEMBLY.MASS", assembly=assembly), "assembly_mass")
        row = (weighed.get("rows") or [{}])[0]
        check("B: the mass roll-up uses the same id and density",
              row.get("material_id") == "metals_steel" and row.get("density_kg_m3") == 7800.0
              and abs((row.get("mass_kg") or 0.0) - 0.78) < 1e-6, row)
        panel = open_tool("FoamCAD_MaterialAssign", [body])
        shown = panel._foamcad_fields["material"][0].text() if panel is not None else None
        detail = child(panel, QtWidgets.QLabel, "FoamCADMaterialDetail")
        check("B: the Material tab opens on the body's id and density",
              shown == "metals_steel" and detail is not None and "7800 kg/m³" in detail.text(), shown)
        close_tool()

        # ------------------------------------------------------------------ L: the library
        panel = open_tool("FoamCAD_MaterialLibrary")
        rows_widget = child(panel, QtWidgets.QListWidget, "FoamCADMaterialList")
        count = child(panel, QtWidgets.QLabel, "FoamCADMaterialCount")
        check("L: Material Library opens with the whole library", rows_widget is not None and rows_widget.count() > 100
              and count is not None and str(len(ml.library().entries)) in count.text(),
              count.text() if count is not None else None)
        kind = panel._foamcad_fields["kind"][0]
        kind.setCurrentIndex(kind.findText("Fluids"))
        settle(0.3)
        idents = [rows_widget.item(i).data(QtCore.Qt.UserRole) for i in range(rows_widget.count())]
        check("L: Show > Fluids lists only fluids",
              idents and all(ml.library().get(i).kind == "fluid" for i in idents), len(idents))
        check("L: 'water' finds Water", pick(panel, "water", "Water") >= 0)
        detail = child(panel, QtWidgets.QLabel, "FoamCADMaterialDetail")
        text = detail.text() if detail is not None else ""
        check("L: Water shows 998.207 kg/m³ at 20 °C, 1 atm with its source",
              "998.207 kg/m³ at 20 °C, 1 atm" in text and "CoolProp" in text and "Dynamic viscosity" in text, text)
        undo_before = document.UndoCount
        result = apply(panel)
        check("L: Done reads the material and changes nothing",
              result is not None and result.succeeded and document.UndoCount == undo_before,
              getattr(result, "message", None))
        close_tool()

        # ------------------------------------------------------------------ F: the domain fluid
        undo_before = document.UndoCount
        panel = open_tool("FoamCAD_MaterialFluid")
        check("F: Domain Fluid opens", panel is not None)
        rows_widget = child(panel, QtWidgets.QListWidget, "FoamCADMaterialList")
        idents = [rows_widget.item(i).data(QtCore.Qt.UserRole) for i in range(rows_widget.count())]
        check("F: it lists only fluids", idents and all(ml.library().get(i).kind == "fluid" for i in idents))
        check("F: 'air' finds Air", pick(panel, "air", "Air") >= 0)
        detail = child(panel, QtWidgets.QLabel, "FoamCADMaterialDetail")
        check("F: Air shows 1.20458 kg/m³ at 20 °C, 1 atm",
              detail is not None and "1.20458 kg/m³ at 20 °C, 1 atm" in detail.text())
        result = apply(panel)
        check("F: Enter records it through CAD.MATERIAL.FLUID.SET", result is not None and result.succeeded,
              getattr(result, "message", None))
        check("F: the document has the fluid's id", mn.domain_fluid(document) == "Air", mn.domain_fluid(document))
        check("F: one undo step", document.UndoCount == undo_before + 1, (undo_before, document.UndoCount))
        close_tool()
        document.undo()
        settle()
        check("F: Undo clears it", mn.domain_fluid(document) == "", mn.domain_fluid(document))
        document.redo()
        settle()
        check("F: Redo records it again", mn.domain_fluid(document) == "Air")
        store = document.getObject(mn.STORE_OBJECT)
        check("F: the store object is not shown in the tree",
              store is not None and not getattr(store.ViewObject, "ShowInTree", True))
        measured = run("PUB.FOAMMESH_MEASURE", remeasure=True)
        setup = payload(measured, "foammesh_measure").get("setup_mm", {})
        check("F: the FoamMesh measure block carries the domain fluid's id",
              (setup.get("domain") or {}).get("fluid") == "Air", (getattr(measured, "message", None), setup.get("domain")))

        # ------------------------------------------------------------------ O: a file with an earlier name
        old = FoamApp.newDocument("P34OldNames")
        documents.append(old)
        FoamApp.setActiveDocument(old.Name)
        FoamGui.setActiveDocument(old.Name)
        settle()
        made = run("CAD.PRIMITIVE.CREATE", kind="box", name="OldPart", length=mm(10), width=mm(10), height=mm(10))
        part = old.getObject(made.created[0].identifier)
        # as a build before the library wrote it: the name and the table's density, no id
        part.addProperty("App::PropertyString", "FoamCADMaterial", "FoamCAD BOM", "")
        part.addProperty("App::PropertyFloat", "FoamCADDensity", "FoamCAD BOM", "")
        part.FoamCADMaterial, part.FoamCADDensity = "Steel", 7850.0
        path = str(folder / "old_names.FCStd")
        old.saveAs(path)
        name = part.Name
        FoamApp.closeDocument(old.Name)
        documents.remove(old)
        settle()

        def recording(summary, text):
            reports.append((summary, text))
            if reporter is not None:
                reporter(summary, text)

        mn.REPORTER[0] = recording
        reopened = FoamApp.openDocument(path)
        documents.append(reopened)
        settle(1.0)
        part = reopened.getObject(name)
        check("O: the part keeps its name and gets the library id",
              part is not None and part.FoamCADMaterial == "Steel"
              and getattr(part, "FoamCADMaterialId", None) == "metals_steel",
              getattr(part, "FoamCADMaterialId", None))
        check("O: its density is the library's 7800 kg/m³", part is not None and part.FoamCADDensity == 7800.0,
              getattr(part, "FoamCADDensity", None))
        check("O: the mapping is reported once, with the density change",
              len(reports) == 1 and "1 part(s)" in reports[0][0] and "changed density" in reports[0][0]
              and "7850 -> 7800" in reports[0][1] and "metals_steel" in reports[0][1], reports)
        check("O: the rows are kept for the session", len(mn.REPORTS.get(reopened.Name, ())) == 1)
        reopened.saveAs(str(folder / "mapped.FCStd"))
        FoamApp.closeDocument(reopened.Name)
        documents.remove(reopened)
        again = FoamApp.openDocument(str(folder / "mapped.FCStd"))
        documents.append(again)
        settle(1.0)
        check("O: a file saved after the mapping opens with no second report", len(reports) == 1, reports[1:])
        mn.REPORTER[0] = reporter
        FoamApp.closeDocument(again.Name)
        documents.remove(again)
        settle()

        # ------------------------------------------------------------------ U: a user material
        FoamApp.setActiveDocument(document.Name)
        FoamGui.setActiveDocument(document.Name)
        settle()
        user_folder = ml.default_user_folder()
        unique = "P34 check alloy %s" % uuid.uuid4().hex[:6]
        panel = open_tool("FoamCAD_MaterialUser")
        check("U: User Material opens", panel is not None)
        fields = panel._foamcad_fields
        fields["name"][0].setText(unique)
        fields["name"][0].textEdited.emit(unique)
        fields["density"][0].setValue(4321.0)
        fields["source"][0].setText("p34_r4b_material_gui_check")
        fields["source"][0].textEdited.emit("p34_r4b_material_gui_check")
        result = apply(panel)
        check("U: Enter saves it", result is not None and result.succeeded, getattr(result, "message", None))
        ident = "user." + ml.slug(unique)
        saved_user = Path(user_folder) / (ml.slug(unique) + ".json") if user_folder else None
        check("U: the file is in the user data folder, not the shipped one",
              saved_user is not None and saved_user.exists()
              and ml.SHIPPED_FOLDER.resolve() not in saved_user.resolve().parents, saved_user)
        entry = ml.library().get(ident)
        check("U: the library lists it with its density and source",
              entry is not None and entry.user and entry.density_kg_m3 == 4321.0
              and "p34_r4b_material_gui_check" in entry.source_text(), ident)
        close_tool()
        result = run("CAD.MATERIAL.SET", objects=[body.Name], material=ident)
        check("U: it can be assigned by its id",
              result is not None and result.succeeded and part_properties(body)["material_id"] == ident,
              getattr(result, "message", None))

        # ------------------------------------------------------------------ M: the agent session (MCP)
        from foamcad.agent.protocol import ApiRequest
        from Gui.agent_session import LiveAgentSession
        from Gui.commands import session

        live = LiveAgentSession(session(document))

        def agent(op, **params):
            response = agent_execute(live.service, ApiRequest(
                operation_id=op, params=params, expected_revision=live.service.revision,
                request_id=str(uuid.uuid4())))
            settle(0.5)
            return response

        def agent_payload(response, kind):
            return next((a.get("payload", {}) for a in response.artifacts if a.get("kind") == kind), {})

        response = agent("CAD.MATERIAL.LIST", search="aluminium 6061", kind="solid")
        listed = [m.get("id") for m in agent_payload(response, "materials").get("materials", ())]
        check("M: CAD.MATERIAL.LIST lists materials", response.ok and "aluminium_6061_t6" in listed,
              (response.status, listed[:5]))
        response = agent("CAD.MATERIAL.SET", objects=[body.Name], material="aluminium_6061_t6")
        check("M: CAD.MATERIAL.SET sets a material by id",
              response.ok and part_properties(body)["material_id"] == "aluminium_6061_t6"
              and part_properties(body)["density_kg_m3"] == 2700.0,
              (response.status, [e.get("code") for e in response.errors], part_properties(body)))
        response = agent("CAD.MATERIAL.SET", objects=[body.Name], material="Brass")
        check("M: an earlier name is still accepted", response.ok and part_properties(body)["material_id"]
              == "metals_brass" and part_properties(body)["density_kg_m3"] == 8400.0, part_properties(body))
        response = agent("CAD.MATERIAL.FLUID.SET", fluid="Water")
        check("M: CAD.MATERIAL.FLUID.SET sets the domain fluid", response.ok and mn.domain_fluid(document) == "Water",
              (response.status, [e.get("code") for e in response.errors], mn.domain_fluid(document)))
        response = agent("CAD.MATERIAL.SET", objects=[body.Name], material="Unobtainium")
        check("M: an unknown material is refused and nothing changes",
              not response.ok and part_properties(body)["material_id"] == "metals_brass", response.status)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        mn.REPORTER[0] = reporter
        try:
            close_tool()
            if live is not None:
                live.stop()
            for item in documents:
                FoamApp.closeDocument(item.Name)
        except Exception:
            traceback.print_exc()
        try:
            if saved_user is not None and saved_user.exists():
                os.remove(saved_user)
                ml.library(reload=True)
        except Exception:
            traceback.print_exc()
    print("P34 R4B MATERIAL GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p34_r4b_material_gui_check"):
    sys.exit(main())
