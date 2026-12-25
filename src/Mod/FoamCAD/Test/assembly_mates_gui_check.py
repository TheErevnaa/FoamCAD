# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: A8 assembly GUI (mates, patterns, replace, review).

Drives the real ribbon commands and cards. The mate card must open on the inferred
mate and reach a mate in at most four clicks (two picks, the Mate command, the card's
Mate button); the other cards are driven through their widgets and the result is
measured in the document.
"""
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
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
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    output = Path(os.environ.get("FOAMCAD_A8_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-assembly_mates_gui_check"))).resolve()
    output.mkdir(parents=True, exist_ok=True)
    import faulthandler
    trace = open(output / "gui-progress.txt", "w", encoding="utf-8")
    faulthandler.dump_traceback_later(240, file=trace, exit=False)
    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        line = "[%s] %s%s" % ("PASS" if condition else "FAIL", label, ("  (%s)" % detail) if detail else "")
        print(line, flush=True)
        trace.write(line + chr(10))
        trace.flush()

    def note(text):
        trace.write("-- " + text + chr(10))
        trace.flush()

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()

    def pump(ms=60):
        end = QtCore.QDateTime.currentMSecsSinceEpoch() + ms
        while QtCore.QDateTime.currentMSecsSinceEpoch() < end:
            app.processEvents()
            QtCore.QThread.msleep(5)

    def wait(cond, timeout=4000):
        end = QtCore.QDateTime.currentMSecsSinceEpoch() + timeout
        while QtCore.QDateTime.currentMSecsSinceEpoch() < end:
            app.processEvents()
            if cond():
                return True
            QtCore.QThread.msleep(10)
        return bool(cond())

    def card(name):
        return next((d for d in window.findChildren(QtWidgets.QDialog)
                     if d.objectName() == name and d.isVisible()), None)

    def open_card(command, name):
        FoamGui.runCommand(command)
        wait(lambda: card(name) is not None)
        return card(name)

    def modal(command, name, inspect, delay=600):
        """Run a command whose card is modal: a timer inspects it, then closes it."""
        seen = {}

        def probe():
            dialog = app.activeModalWidget()
            if dialog is None or dialog.objectName() != name:
                dialog = card(name)  # PLAN-021 A5-06: the joint card is not modal any more
            if dialog is None:
                QtCore.QTimer.singleShot(150, probe)
                return
            try:
                seen["value"] = inspect(dialog)
            except Exception:
                traceback.print_exc()
                seen["error"] = traceback.format_exc()
            dialog.reject()

        QtCore.QTimer.singleShot(delay, probe)
        FoamGui.runCommand(command)
        wait(lambda: bool(seen))  # a non-modal card returns at once; the probe answers later
        pump(60)
        return seen

    def child(parent, cls, name):
        return parent.findChild(cls, name)

    def ok(dialog):
        dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
        pump(80)

    def box(name, length=10, width=10, height=10):
        return run("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(length), width=mm(width),
                   height=mm(height)).created[0].identifier

    def com(link):
        return Part.getShape(link, "", transform=True).CenterOfMass

    doc = FoamApp.newDocument("A8GUI")
    try:
        FoamApp.setActiveDocument(doc.Name)
        # ------------------------------------------------------- Mate: inferred, <= 4 clicks
        a_src, b_src = box("PartA"), box("PartB")
        asm = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        la = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=a_src, name="LA").created[0].identifier
        lb = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=b_src, name="LB").created[0].identifier
        run("CAD.ASSEMBLY.PLACE", target=lb, position=[mm(37), mm(12), mm(4)])
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target=la)
        FoamGui.activeDocument().activeView().viewAxonometric()
        FoamGui.activeDocument().activeView().fitAll()
        clicks = 0
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, la, "Face2")
        clicks += 1
        FoamGui.Selection.addSelection(doc.Name, lb, "Face1")
        clicks += 1
        from Gui import options_host as _od1
        _od1.launched(True)  # OD-1: as started by a double click, to go on
        dialog = open_card("FoamCAD_AssemblyMate", "FoamCADAssemblyMateCard")
        clicks += 1
        check("Mate command opens the mate card", dialog is not None)
        kind = child(dialog, QtWidgets.QComboBox, "FoamCADMateType")
        label = child(dialog, QtWidgets.QLabel, "FoamCADMateInferred")
        wait(lambda: "Inferred:" in label.text())
        check("card opens on the inferred mate, not Fixed/Lock", kind.currentText() == "Coincident",
              kind.currentText())
        check("card explains the inference", "Inferred: Coincident" in label.text(), label.text())
        dialog.grab().save(str(output / "mate-card.png"))
        ok(dialog)
        clicks += 1
        # PLAN-021 A5-01: the card stays open after Mate, ready for the next pair.
        status = child(dialog, QtWidgets.QLabel, "FoamCADMateStatus")
        wait(lambda: "created" in status.text())
        check("mate created in %d clicks (budget 4); the card stays for the next pair" % clicks,
              clicks <= 4 and card("FoamCADAssemblyMateCard") is not None
              and any(getattr(o, "JointType", "") == "Distance" for o in doc.Objects), str(clicks))
        dialog.reject()
        wait(lambda: card("FoamCADAssemblyMateCard") is None)
        link_a, link_b = doc.getObject(la), doc.getObject(lb)
        fa = Part.getShape(link_a, "Face2", needSubElement=True)
        fb = Part.getShape(link_b, "Face1", needSubElement=True)
        _od1.launched(False)
        gap = abs((fb.CenterOfMass - fa.CenterOfMass).x)
        check("the faces touch after the mate (gap %.2g mm)" % gap, gap < 1e-6)

        # a refusal stays in the card
        FoamGui.Selection.clearSelection()
        dialog = open_card("FoamCAD_AssemblyMate", "FoamCADAssemblyMateCard")
        kind = child(dialog, QtWidgets.QComboBox, "FoamCADMateType")
        child(dialog, QtWidgets.QLineEdit, "FoamCADMateRef1").setText(la + ".Face2")
        child(dialog, QtWidgets.QLineEdit, "FoamCADMateRef2").setText(lb + ".Face1")
        pump(300)
        kind.setCurrentText("Width")
        kind.activated.emit(kind.currentIndex())
        pump(60)
        ok(dialog)
        status = child(dialog, QtWidgets.QLabel, "FoamCADMateStatus")
        check("Width without its extra references is refused inside the card",
              card("FoamCADAssemblyMateCard") is not None and "reference" in status.text().lower(),
              status.text())
        dialog.reject()
        pump(60)

        # joint card defaults to the inferred type
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, la, "Face6")
        FoamGui.Selection.addSelection(doc.Name, lb, "Face6")
        seen = modal("FoamCAD_AssemblyJointCreate", "FoamCADAssemblyJointCard",
                     lambda d: d.findChild(QtWidgets.QComboBox).currentText())
        check("joint card defaults to the suggested type instead of Fixed",
              seen.get("value") not in (None, "Fixed"), str(seen.get("value", seen.get("error"))))

        # ------------------------------------------------------- Pattern (linear + mirror)
        before = len([o for o in doc.getObject(asm).Group if o.TypeId == "App::Link"])
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, lb)
        dialog = open_card("FoamCAD_AssemblyPattern", "FoamCADAssemblyPatternCard")
        check("pattern card lists the selected component",
              lb in child(dialog, QtWidgets.QLineEdit, "FoamCADPatternTargets").text())
        child(dialog, QtWidgets.QSpinBox, "FoamCADPatternCount").setValue(3)
        child(dialog, QtWidgets.QDoubleSpinBox, "FoamCADPatternSpacing").setValue(25.0)
        child(dialog, QtWidgets.QComboBox, "FoamCADPatternDirection").setCurrentText("Y")
        dialog.grab().save(str(output / "pattern-card.png"))
        ok(dialog)
        wait(lambda: len([o for o in doc.getObject(asm).Group if o.TypeId == "App::Link"]) == before + 2)  # a worker
        links = [o for o in doc.getObject(asm).Group if o.TypeId == "App::Link"]
        check("linear pattern adds 2 instances in one card", len(links) == before + 2, str(len(links) - before))
        new = [o for o in links if o.Name.startswith(lb + "_lin")]
        ys = sorted(round(com(o).y - com(link_b).y, 6) for o in new)
        check("instances are 25 and 50 mm along Y", ys == [25.0, 50.0], str(ys))
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, lb)
        dialog = open_card("FoamCAD_AssemblyPattern", "FoamCADAssemblyPatternCard")
        child(dialog, QtWidgets.QComboBox, "FoamCADPatternKind").setCurrentIndex(2)
        child(dialog, QtWidgets.QComboBox, "FoamCADPatternPlane").setCurrentText("YZ")
        child(dialog, QtWidgets.QDoubleSpinBox, "FoamCADPatternOffset").setValue(0.0)
        ok(dialog)
        wait(lambda: any(o.Name.startswith(lb + "_mir") for o in doc.getObject(asm).Group))
        mirrored = [o for o in doc.getObject(asm).Group if o.Name.startswith(lb + "_mir")]
        check("mirror pattern adds a mirrored link", len(mirrored) == 1
              and abs(com(mirrored[0]).x + com(link_b).x) < 1e-6)

        # ------------------------------------------------------- Replace
        wide = box("WidePart", 14, 12, 10)
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, lb)
        dialog = open_card("FoamCAD_AssemblyReplace", "FoamCADAssemblyReplaceCard")
        src = child(dialog, QtWidgets.QComboBox, "FoamCADReplaceSource")
        src.setCurrentIndex(next(i for i in range(src.count()) if src.itemData(i)[1] == wide))
        ok(dialog)
        report = child(dialog, QtWidgets.QLabel, "FoamCADReplaceReport")
        wait(lambda: "re-attached" in report.text())
        check("replace swaps the definition and reports the joints",
              link_b.LinkedObject.Name == wide and "re-attached" in report.text(), report.text())
        dialog.reject()
        pump(60)
        fa = Part.getShape(link_a, "Face2", needSubElement=True)
        fb = Part.getShape(link_b, "Face1", needSubElement=True)
        check("the mate still holds after the replace", abs((fb.CenterOfMass - fa.CenterOfMass).x) < 1e-6)

        # ------------------------------------------------------- Interference
        run("CAD.ASSEMBLY.INSERT", assembly=asm, source=a_src, name="Ovl")
        run("CAD.ASSEMBLY.PLACE", target="Ovl", position=[mm(-4), mm(2), mm(0)])
        FoamGui.Selection.clearSelection()  # PLAN-021 A5-08: a selection scopes the check (Replace left lb picked)
        dialog = open_card("FoamCAD_AssemblyInterference", "FoamCADAssemblyInterferenceCard")
        child(dialog, QtWidgets.QPushButton, "FoamCADInterferenceCheck").click()
        _idle()
        pump(200)
        summary = child(dialog, QtWidgets.QLabel, "FoamCADInterferenceSummary")
        table = child(dialog, QtWidgets.QTableWidget, "FoamCADInterferenceTable")
        check("interference card reports with broadphase statistics",
              "Broadphase" in summary.text() and table.rowCount() >= 1, summary.text())
        dialog.grab().save(str(output / "interference-card.png"))
        table.selectRow(0)
        pump(60)
        check("clicking a result selects both components", len(FoamGui.Selection.getSelection()) == 2)
        dialog.close()
        pump(60)

        # ------------------------------------------------------- BOM
        dialog = open_card("FoamCAD_AssemblyBom", "FoamCADAssemblyBomDialog")
        table = child(dialog, QtWidgets.QTableWidget, "FoamCADBomTable")
        indented = table.rowCount()
        mode = child(dialog, QtWidgets.QComboBox, "FoamCADBomMode")
        mode.setCurrentIndex(1)
        pump(100)
        check("BOM dialog lists parts, indented and flat", indented >= 1 and table.rowCount() >= 1
              and child(dialog, QtWidgets.QPushButton, "FoamCADBomExport") is not None,
              "%d indented, %d flat rows" % (indented, table.rowCount()))
        dialog.close()
        pump(60)

        # ------------------------------------------------------- Explode steps (cancel and apply)
        run("CAD.ASSEMBLY.EXPLODE", assembly=asm, name="Out", moves=[
            {"objects": [lb], "offset": [mm(0), mm(0), mm(40)]},
            {"objects": [new[0].Name], "offset": [mm(0), mm(0), mm(80)]}])
        home = com(link_b).z
        undo = doc.UndoCount
        dialog = open_card("FoamCAD_AssemblyExplodeSteps", "FoamCADAssemblyExplodeStepsCard")
        slider = child(dialog, QtWidgets.QSlider, "FoamCADExplodeProgress")
        slider.setValue(500)
        pump(80)
        label = child(dialog, QtWidgets.QLabel, "FoamCADExplodeLabel")
        check("explode player shows the step", "Step" in label.text(), label.text())
        check("scrubbing previews without changing the document", abs(com(link_b).z - home) < 1e-9
              and doc.UndoCount == undo)
        play = child(dialog, QtWidgets.QPushButton, "FoamCADExplodePlay")
        slider.setValue(0)
        play.click()
        wait(lambda: slider.value() >= 1000, 8000)
        check("Play animates to the end", slider.value() >= 1000, str(slider.value()))
        dialog.reject()
        pump(60)
        check("closing the player leaves the assembly unchanged", abs(com(link_b).z - home) < 1e-9)
        dialog = open_card("FoamCAD_AssemblyExplodeSteps", "FoamCADAssemblyExplodeStepsCard")
        child(dialog, QtWidgets.QSlider, "FoamCADExplodeProgress").setValue(500)
        child(dialog, QtWidgets.QCheckBox, "FoamCADExplodeTrails").setChecked(True)
        pump(60)
        child(dialog, QtWidgets.QPushButton, "FoamCADExplodeApply").click()
        pump(150)
        check("Apply commits step 1 (moved 40 mm)", abs(com(link_b).z - home - 40) < 1e-6,
              str(com(link_b).z - home))
        check("Apply drew the trail lines", any(o.Name.startswith("ExplodeLine_") for o in doc.Objects))
        run("CAD.ASSEMBLY.EXPLODE.STEP", assembly=asm, name="Out", step=0)

        # ------------------------------------------------------- Motion
        pin = run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="PinP", radius=mm(5),
                  height=mm(20)).created[0].identifier
        arm = box("ArmP", 40, 6, 6)
        masm = run("CAD.ASSEMBLY.CREATE", name="MotionAsm").created[0].identifier
        lpin = run("CAD.ASSEMBLY.INSERT", assembly=masm, source=pin, name="MPin").created[0].identifier
        larm = run("CAD.ASSEMBLY.INSERT", assembly=masm, source=arm, name="MArm").created[0].identifier
        run("CAD.ASSEMBLY.PLACE", target=larm, position=[mm(0), mm(0), mm(25)])
        run("CAD.ASSEMBLY.GROUND", assembly=masm, target=lpin)
        run("CAD.ASSEMBLY.JOINT.CREATE", assembly=masm, joint_type="Revolute",
            reference1=lpin + ".Face1", reference2=larm + ".Face5")
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, lpin)
        dialog = open_card("FoamCAD_AssemblyMotion", "FoamCADAssemblyMotionCard")
        check("motion card opens for an assembly with a Revolute joint", dialog is not None)
        if dialog is not None:
            child(dialog, QtWidgets.QDoubleSpinBox, "FoamCADMotionEnd").setValue(1.0)
            child(dialog, QtWidgets.QDoubleSpinBox, "FoamCADMotionStep").setValue(0.25)
            child(dialog, QtWidgets.QPushButton, "FoamCADMotionRun").click()
            _idle()
            pump(300)
            plot = child(dialog, QtWidgets.QWidget, "FoamCADMotionPlot")
            status = child(dialog, QtWidgets.QLabel, "FoamCADMotionStatus")
            check("motion plot holds the 5 simulated times (frame 0 pre-simulation pose excluded)",
                  plot is not None and len(plot.samples) == 5 and plot.samples[0]["time"] == 0.0,
                  status.text())
            angles = [abs(s["angle_deg"]) for s in plot.samples]
            check("driven angle reaches 90 degrees", angles and abs(angles[-1] - 90.0) < 1.0, str(angles))
            dialog.grab().save(str(output / "motion-card.png"))
            dialog.reject()
            pump(60)

        # ------------------------------------------------------- Duplicate: copy with mates (BUG-1052)
        note("copy with mates section")
        asked = {}
        # BUG-2866: Copy with mates is a form (with_joints, joint_references), not a modal question; its seam
        # answers Copy with mates on here (the live form is driven by bug2988_assembly_keys_p24_gui_check)
        import Gui.commands_assembly as asm_commands
        ask_duplicate = asm_commands._ask_duplicate

        def answer_yes(_assembly, _targets, mated, run):
            asked["title"], asked["mated"] = "Copy with mates", mated
            run({"with_joints": True})

        joints_before = [j.Name for j in doc.getObject(masm).Group if j.TypeId == "Assembly::JointGroup"][0]
        before_names = {o.Name for o in doc.Objects}
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, larm)
        asm_commands._ask_duplicate = answer_yes
        try:
            FoamGui.runCommand("FoamCAD_AssemblyDuplicate")
        finally:
            asm_commands._ask_duplicate = ask_duplicate
        pump(400)
        new = [doc.getObject(n) for n in {o.Name for o in doc.Objects} - before_names]
        new_joints = [o for o in new if hasattr(o, "Reference1")]
        new_links = [o for o in new if getattr(o, "LinkedObject", None) is doc.getObject(arm)]
        check("Duplicate on a mated part asks to copy its mates", asked.get("title") == "Copy with mates",
              str(asked))
        check("Yes copies the Revolute mate onto the copy (copy with mates)",
              len(new_links) == 1 and len(new_joints) == 1 and new_joints[0].JointType == "Revolute"
              and new_joints[0].Reference2[0] is new_links[0],
              "links=%s joints=%s (group %s)" % ([o.Name for o in new_links], [o.Name for o in new_joints],
                                                 joints_before))

        # ------------------------------------------------------- Insert picker: rigid toggle
        note("insert picker section")
        sub = run("CAD.ASSEMBLY.CREATE", name="SubAsm").created[0].identifier
        run("CAD.ASSEMBLY.INSERT", assembly=sub, source=a_src, name="SubPart")
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, asm)
        subname = doc.getObject(sub).Label
        report = {}

        def use_picker(picker):
            note("picker open")
            rigid = child(picker, QtWidgets.QCheckBox, "FoamCADAssemblyInsertRigid")
            report["toggle"] = rigid is not None
            sources = picker.findChild(QtWidgets.QListWidget)
            for i in range(sources.count()):
                if sources.item(i).text().startswith(subname):
                    sources.item(i).setSelected(True)
                    sources.setCurrentRow(i)
            rigid.setChecked(True)
            note("clicking Place")
            for button in picker.findChildren(QtWidgets.QPushButton):
                if "Place" in (button.text(), button.toolTip()):  # D9: the verb is the tooltip of Done
                    button.click()
            note("placed")
            pump(300)
            return True

        # PLAN-021 A5-03: the insert picker is a non-modal card; the view stays usable while it is open.
        _od1.launched(True)
        picker = open_card("FoamCAD_AssemblyInsert", "FoamCADAssemblyInsertPicker")
        check("insert picker opens non-modal", picker is not None and app.activeModalWidget() is None,
              str(app.activeModalWidget()))
        if picker is not None:
            use_picker(picker)
            wait(lambda: any(getattr(o, "LinkedObject", None) is doc.getObject(sub)
                             for o in doc.getObject(asm).Group))
            check("the picker stays open after Place for another copy", card("FoamCADAssemblyInsertPicker") is not None)
            picker.reject()
            wait(lambda: card("FoamCADAssemblyInsertPicker") is None)
        check("insert picker exposes the rigid/flexible toggle", report.get("toggle", False))
        created = [o for o in doc.getObject(asm).Group if getattr(o, "LinkedObject", None) is doc.getObject(sub)]
        check("placing with the toggle on inserts a rigid sub-assembly link",
              len(created) == 1 and bool(getattr(created[0], "Rigid", False)),
              str([(o.Name, getattr(o, "Rigid", None)) for o in created]))

        # PLAN-021 A5-17: a typed Name names the placed copy; each further copy is numbered
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, asm)
        picker = open_card("FoamCAD_AssemblyInsert", "FoamCADAssemblyInsertPicker")
        name_box = child(picker, QtWidgets.QLineEdit, "FoamCADAssemblyInsertName") if picker is not None else None
        check("the insert picker has a Name field", name_box is not None)
        if name_box is not None:
            sources = picker.findChild(QtWidgets.QListWidget)
            for i in range(sources.count()):
                if sources.item(i).text().startswith(subname):
                    sources.item(i).setSelected(True)
                    sources.setCurrentRow(i)
            name_box.setText("Housing")
            place_button = next(b for b in picker.findChildren(QtWidgets.QPushButton) if "Place" in (b.text(), b.toolTip()))
            for count in (2, 3):
                place_button.click()
                wait(lambda: len([o for o in doc.getObject(asm).Group
                                  if getattr(o, "LinkedObject", None) is doc.getObject(sub)]) >= count)
                pump(200)
            labels = sorted(o.Label for o in doc.getObject(asm).Group
                            if getattr(o, "LinkedObject", None) is doc.getObject(sub))
            check("two Places with Name 'Housing' give Housing and Housing_2 (%s)" % labels,
                  "Housing" in labels and "Housing_2" in labels)
            picker.reject()
            wait(lambda: card("FoamCADAssemblyInsertPicker") is None)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        for dialog in window.findChildren(QtWidgets.QDialog):
            if dialog.objectName().startswith("FoamCADAssembly") and dialog.isVisible():
                dialog.reject()
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("A8 ASSEMBLY GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "assembly_mates_gui_check"):
    sys.exit(main())
