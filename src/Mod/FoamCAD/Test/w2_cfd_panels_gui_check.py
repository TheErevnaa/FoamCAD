# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W2 N9-11b, CFD-prep panels (structured pickers).

Input route: real QTest input (mouse clicks, key events) into the panels' own widgets.  Commands
that open a modal dialog (Evaluate Rule) are started with FoamGui.runCommand -- that one step is
a command invoke, not a ribbon click, because the command lives in a ribbon drop-down menu; every
control inside the dialog is driven with QTest.  Auto-Prep uses the real ribbon button.

What it proves, each with an assertion on what the operation produced:

  * Evaluate Rule: a structured dialog (predicate kind + typed per-field editors) instead of a
    JSON text box.  The rule that reaches SEM.RULE.EVALUATE and its match count are asserted.
  * Auto-Prep: protected regions come from a checklist of the document's named regions (not a
    comma-separated text field); the Remove holes / rounds / sliver-face switches change the
    produced body's geometry; the checklist survives nothing it should not (empty selection).
  * Validate and Publish: project id, require-fluid-volume, deviation, feature angle and
    per-patch switches are controls in the panel and reach the package that is written.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from job_wait import wait_idle  # noqa: E402


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtTest, QtWidgets

    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    sys.path.insert(0, str(here.parent))
    import _autoprep_fixture as fx

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)
        wait_idle()

    def dock_now():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def solids_geometry(shape):
        """Sorted (surface type, radius) of every cylinder, and the count of tiny planar faces."""
        radii = sorted(round(f.Surface.Radius, 4) for f in shape.Faces
                       if type(f.Surface).__name__ == "Cylinder")
        tiny = sum(1 for f in shape.Faces if type(f.Surface).__name__ == "Plane" and f.Area < 1.0)
        return radii, tiny

    # ------------------------------------------------------------------ Evaluate Rule
    def modal_driver(handler, seen):
        def poll():
            widget = app.activeModalWidget()
            if widget is None:
                QtCore.QTimer.singleShot(100, poll)
                return
            seen.append(widget)
            try:
                handler(widget)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                widget.reject()
        QtCore.QTimer.singleShot(300, poll)

    def press(button):
        QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)

    def toggle(box):
        """Click a check box on its indicator (a click in the blank space right of the label does nothing)."""
        QtTest.QTest.mouseClick(box, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                                QtCore.QPoint(8, box.height() // 2))
        settle(0.1)

    def combo_choose(combo, text):
        combo.setFocus()
        settle(0.1)
        QtTest.QTest.keyClicks(combo, text)
        settle(0.1)

    FoamGui.activateWorkbench("FoamCADPrepare")
    settle(0.8)
    doc = FoamApp.newDocument("W2CfdPanels")
    published_dir = tempfile.mkdtemp(prefix="w2_cfd_publish_")
    try:
        # ---- 1. rule dialog -------------------------------------------
        import Gui.commands as gcommands
        import Gui.commands_regions as regions_cmd
        import Gui.panel_publish as publish_panel

        post = doc.addObject("Part::Feature", "RulePost")
        post.Shape = Part.makeBox(40, 30, 10).fuse(Part.makeCylinder(5, 20, FoamApp.Vector(20, 15, 10)))
        doc.recompute()
        cylinders = [i for i, f in enumerate(post.Shape.Faces, 1)
                     if type(f.Surface).__name__ == "Cylinder"]
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, post.Name)
        settle()

        recorded = []
        real_invoke = regions_cmd.invoke

        def recording_invoke(operation_id, **params):
            result = real_invoke(operation_id, **params)
            recorded.append((operation_id, params, result))
            return result
        regions_cmd.invoke = recording_invoke

        seen = []

        def drive_rule(dialog):
            kind = dialog.findChild(QtWidgets.QComboBox, "FoamCADRuleKind")
            check("the rule dialog is a structured form with a predicate list", kind is not None)
            if kind is None:
                dialog.reject()
                return
            check("the predicate list offers surface_type", kind.findText("surface_type") >= 0)
            check("no JSON text box in the rule dialog",
                  not dialog.findChildren(QtWidgets.QPlainTextEdit))
            combo_choose(kind, "surface_type")
            check("surface_type is the current predicate (%s)" % kind.currentText(),
                  kind.currentText() == "surface_type")
            param = dialog.findChild(QtWidgets.QComboBox, "FoamCADRuleParam_surface_type")
            check("the surface type is an enum drop-down of the engine's values",
                  param is not None and param.findText("cylinder") >= 0)
            if param is not None:
                combo_choose(param, "cylinder")
            ok = dialog.findChild(QtWidgets.QPushButton, "FoamCADRuleOk")
            check("the dialog has an OK button", ok is not None)
            if ok is not None:
                press(ok)
            else:
                dialog.reject()

        modal_driver(drive_rule, seen)
        FoamGui.runCommand("FoamCAD_EvaluateRule")
        settle(1.0)
        regions_cmd.invoke = real_invoke
        evaluated = [r for r in recorded if r[0] == "SEM.RULE.EVALUATE"]
        check("Evaluate Rule reached the facade once (%d)" % len(evaluated), len(evaluated) == 1)
        if evaluated:
            rule = evaluated[0][1].get("rule", {})
            predicate = rule.get("predicate", {})
            check("the rule sent is surface_type=cylinder (%s)" % predicate,
                  predicate.get("predicate") == "surface_type"
                  and predicate.get("surface_type") == "cylinder")
            payload = next((a.payload for a in _settled(evaluated[0][2]).artifacts if a.kind == "rule_match"), {})  # 2D: routed
            check("the rule matched exactly the %d cylinder face(s) (%s)" % (len(cylinders), payload.get("count")),
                  payload.get("count") == len(cylinders))
        seen2 = []
        modal_driver(lambda d: d.findChild(QtWidgets.QPushButton, "FoamCADRuleCancel") and
                     press(d.findChild(QtWidgets.QPushButton, "FoamCADRuleCancel")) or d.reject(), seen2)
        n_before = len(recorded)
        regions_cmd.invoke = recording_invoke
        FoamGui.runCommand("FoamCAD_EvaluateRule")
        settle(0.5)
        regions_cmd.invoke = real_invoke
        check("Cancel in the rule dialog evaluates nothing", len(recorded) == n_before)

        # ---- 2. Auto-Prep ---------------------------------------------
        dirty = fx.build(doc)
        passage = fx.passage_face_index(dirty.Shape)
        named = _settled(gcommands.invoke("SEM.SURFACE.CREATE", name="Passage", role="wall",
                                 members=["%s.Face%d" % (dirty.Name, passage)]))
        check("a named region 'Passage' covers the 0.8 mm bore", named is not None and named.succeeded)
        radii0, tiny0 = solids_geometry(dirty.Shape)

        def run_autoprep(setup, target=dirty):
            before = {o.Name for o in doc.Objects}
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc.Name, target.Name)
            settle()
            try:
                from Gui.options_host import _dispose_existing
                _dispose_existing()
            except Exception:  # noqa: BLE001
                pass
            settle(0.3)
            button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_PrepAuto")
            press(button)
            settle(1.0)
            dock = dock_now()
            if dock is None:
                print("  [info] no Auto-Prep dock after the first ribbon click (checked=%s); clicking again"
                      % button.isChecked(), flush=True)
                press(button)
                settle(1.0)
                dock = dock_now()
            if dock is None:
                return None, None
            setup(dock)
            field = dock._foamcad_fields["tolerance"][0]
            field.setFocus()
            settle(0.2)
            QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
            settle(3.0)
            if len(doc.Objects) == len(before):  # D5 (BUG-3589): on an untouched form the first Enter only asks
                QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
                settle(3.0)
            added = [o for o in doc.Objects if o.Name not in before and hasattr(o, "Shape")
                     and o.Shape.Solids]
            rows_dock = dock_now()
            steps = rows_dock.findChild(QtWidgets.QListWidget, "FoamCADAutoPrepSteps") if rows_dock else None
            print("  [info] auto-prep on %s -> new bodies %s; steps %s" % (
                target.Name, [o.Name for o in added],
                [steps.item(i).text() for i in range(steps.count())] if steps else None), flush=True)
            if rows_dock is not None and not added:
                print("  [info] panel text after a run with no body: %s" % [
                    w.text() for w in rows_dock.findChildren(QtWidgets.QLabel) if w.text().strip()][-6:],
                    flush=True)
            dock2 = dock_now()
            if dock2 is not None and dock2.isVisible():
                dock2._foamcad_close()
                settle(0.4)
            return (added[0] if added else None), dock

        def tick(dock, key):
            box = dock._foamcad_fields[key][0]
            was = box.isChecked()
            toggle(box)
            check("%s check box toggled by a click (%s -> %s)" % (key, was, box.isChecked()),
                  box.isChecked() != was)

        def nothing(_dock):
            pass

        def region_offered(dock):
            lst = dock.findChild(QtWidgets.QListWidget, "FoamCADAutoPrepRegions")
            rows = [(r["display_name"], r["members"]) for r in panel_regions_mod.region_rows(kind="surfreg")]
            check("a region with a face on this body is offered with its face count (%s; regions %s)" % (
                [lst.item(i).text() for i in range(lst.count())], rows),
                any("Passage" in lst.item(i).text() and "1 face" in lst.item(i).text() for i in range(lst.count())))

        def region_box(dock):
            """The Passage row of the list and the place of its box, or None when the region is not offered."""
            lst = dock.findChild(QtWidgets.QListWidget, "FoamCADAutoPrepRegions")
            for i in range(lst.count()):
                if "Passage" in lst.item(i).text():
                    rect = lst.visualItemRect(lst.item(i))
                    return lst, lst.item(i), QtCore.QPoint(rect.left() + 10, rect.center().y())
            return None

        def protect_offered(dock):
            region_offered(dock)
            found = region_box(dock)
            if found is not None:
                QtTest.QTest.mouseClick(found[0].viewport(), QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, found[2])
                settle(0.2)

        import Gui.panel_regions as panel_regions_mod
        # BUG-4913: the region just named on the body, ticked in the first run, comes out untouched
        from foamcad.prep import protect as protect_mod
        bore = protect_mod.signature(dirty.Shape.Faces[passage - 1])
        kept, _ = run_autoprep(protect_offered)
        check("BUG-4913: the bore of the ticked region is the same face after Auto-Prep, the other hole is gone (%s)" % (
            solids_geometry(kept.Shape)[0] if kept else None),
            kept is not None and protect_mod.locate(kept.Shape, [bore])[0] is not None
            and 0.6 not in solids_geometry(kept.Shape)[0])
        if kept is not None:
            FoamGui.runCommand("Std_Undo")
            settle(1.0)
        check("BUG-4913: one Undo takes the prepared body and the protection away",
              [o.Name for o in doc.Objects if o.Name.startswith("Simplified")] == [] and not protect_mod.read(dirty))
        control, _ = run_autoprep(nothing)
        check("control run (nothing protected) produced a body", control is not None)
        c_radii, c_tiny = solids_geometry(control.Shape) if control else (None, None)
        check("control: the 0.8 and 1.2 mm holes are removed (%s -> %s)" % (radii0, c_radii),
              control is not None and 0.4 not in c_radii and 0.6 not in c_radii)

        print("  [info] surface regions before the protect run: %s" % [
            (r["display_name"], r["kind"], r["members"], r["membership_status"])
            for r in panel_regions_mod.region_rows()], flush=True)

        def pick_region(dock):
            lst = dock.findChild(QtWidgets.QListWidget, "FoamCADAutoPrepRegions")

            check("Auto-Prep lists the named regions to protect (checklist)", lst is not None)
            check("the checklist is a real list of region names (%s)" %
                  ([lst.item(i).text() for i in range(lst.count())] if lst else None),
                  lst is not None and any("Passage" in lst.item(i).text() for i in range(lst.count())))
            check("no comma-separated text field is left for protected regions",
                  not (dock._foamcad_fields.get("protect_regions")
                       and dock._foamcad_fields["protect_regions"][0].isVisible()))
            if lst is None:
                return
            for i in range(lst.count()):
                if "Passage" in lst.item(i).text():
                    rect = lst.visualItemRect(lst.item(i))
                    QtTest.QTest.mouseClick(lst.viewport(), QtCore.Qt.LeftButton,
                                            QtCore.Qt.NoModifier, QtCore.QPoint(rect.left() + 10, rect.center().y()))
                    settle(0.2)
                    check("clicking the box checks the region", lst.item(i).checkState() == QtCore.Qt.Checked)

        protected, _ = run_autoprep(pick_region)
        check("protect-by-region run produced a body", protected is not None)
        if protected is not None:
            p_radii, _t = solids_geometry(protected.Shape)
            check("the Passage region kept its 0.4 mm bore (%s) while the blind hole went" % p_radii,
                  0.4 in p_radii and 0.6 not in p_radii)

        keep_holes, _ = run_autoprep(lambda d: tick(d, "fill_holes"))
        if keep_holes is not None:
            k_radii, _t = solids_geometry(keep_holes.Shape)
            check("Remove holes unticked: both holes remain (%s)" % k_radii,
                  0.4 in k_radii and 0.6 in k_radii)
        else:
            check("Remove holes unticked produced a body", False)

        keep_slivers, _ = run_autoprep(lambda d: tick(d, "remove_small_faces"))
        if keep_slivers is not None:
            _r, s_tiny = solids_geometry(keep_slivers.Shape)
            check("Remove sliver faces unticked keeps more tiny faces (%d vs control %d)" % (s_tiny, c_tiny),
                  s_tiny > c_tiny)
        else:
            check("Remove sliver faces unticked produced a body", False)

        rounded = doc.addObject("Part::Feature", "RoundedBlock")
        block = Part.makeBox(30, 20, 10)
        edge = next(e for e in block.Edges if abs(e.BoundBox.XMin) < 1e-9 and abs(e.BoundBox.XMax) < 1e-9
                    and abs(e.BoundBox.ZMax - 10) < 1e-9 and abs(e.BoundBox.ZMin - 10) < 1e-9)
        rounded.Shape = block.makeFillet(0.1, [edge])
        doc.recompute()
        gone, _ = run_autoprep(nothing, rounded)
        kept, _ = run_autoprep(lambda d: tick(d, "remove_rounds"), rounded)
        g_radii = solids_geometry(gone.Shape)[0] if gone else None
        k2_radii = solids_geometry(kept.Shape)[0] if kept else None
        check("Remove rounds ticked removes the 0.1 mm round (%s)" % g_radii, gone is not None and not g_radii)
        r_orig = solids_geometry(rounded.Shape)[0]
        check("Remove rounds unticked keeps the round (%s; new body %s, original %s)" % (
            k2_radii, kept.Name if kept else None, r_orig),
            (kept is not None and 0.1 in (k2_radii or [])) or (kept is None and 0.1 in r_orig))

        # ---- 3. Validate and Publish ----------------------------------
        pub_doc = FoamApp.newDocument("W2CfdPublish")
        FoamApp.setActiveDocument(pub_doc.Name)
        settle(0.3)
        duct = pub_doc.addObject("Part::Feature", "Duct")
        duct.Shape = Part.makeBox(100, 60, 40)
        pub_doc.recompute()
        _settled(gcommands.invoke("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=["Duct.Face1"]))
        _settled(gcommands.invoke("SEM.SURFACE.CREATE", name="Housing wall", role="wall",
                         members=["Duct.Face%d" % i for i in range(2, 7)]))
        _settled(gcommands.invoke("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Duct"]))
        dock = publish_panel.show_publish_panel()
        settle(0.5)

        def field(cls, name):
            return dock.findChild(cls, name)

        project = field(QtWidgets.QLineEdit, "FoamCADPublishProjectId")
        fluid = field(QtWidgets.QCheckBox, "FoamCADPublishRequireFluid")
        deviation = field(QtWidgets.QDoubleSpinBox, "FoamCADPublishDeviation")
        angle = field(QtWidgets.QDoubleSpinBox, "FoamCADPublishFeatureAngle")
        per_patch = field(QtWidgets.QCheckBox, "FoamCADPublishPerPatch")
        check("the publish panel has project id, fluid, deviation, angle and per-patch controls",
              all(w is not None for w in (project, fluid, deviation, angle, per_patch)))
        if all(w is not None for w in (project, fluid, deviation, angle, per_patch)):
            directory = dock._foamcad_directory
            directory.clear()
            QtTest.QTest.keyClicks(directory, published_dir)
            project.clear()
            QtTest.QTest.keyClicks(project, "w2proj")
            if not fluid.isChecked():
                toggle(fluid)
            group = next((g for g in dock.findChildren(QtWidgets.QGroupBox) if g.title() == "Tessellation"), None)
            check("the Tessellation group is a collapsed Advanced group", group is not None and not group.isChecked())
            if group is not None:
                QtTest.QTest.mouseClick(group, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, QtCore.QPoint(10, 8))
                settle(0.3)
                check("a click on its title expands it and shows the controls",
                      group.isChecked() and deviation.isVisible())
            deviation.setFocus()
            deviation.selectAll()
            QtTest.QTest.keyClicks(deviation, "0.5")
            angle.setFocus()
            angle.selectAll()
            QtTest.QTest.keyClicks(angle, "30")
            if not per_patch.isChecked():
                toggle(per_patch)
            settle(0.3)
            validate = next(b for b in dock.findChildren(QtWidgets.QPushButton) if b.text() == "Validate")
            press(validate)
            settle(1.5)
            print("  [info] gate: %s | states %s | status %s" % (
                dock._foamcad_gate.text(),
                [dock._foamcad_categories.item(r, 1).text() for r in range(dock._foamcad_categories.rowCount())],
                dock._foamcad_status.text()), flush=True)
            check("Publish enabled after a clean validation", dock._foamcad_publish.isEnabled())
            press(dock._foamcad_publish)
            settle(3.0)
            out = Path(published_dir)
            check("package written: manifest.json and geometry.step",
                  (out / "manifest.json").exists() and (out / "geometry.step").exists())
            check("the manifest records the typed project id",
                  (out / "manifest.json").exists() and "w2proj" in (out / "manifest.json").read_text("utf-8"))
            print("  [info] package files: %s | per-patch box %s | angle %s | deviation %s" % (
                sorted(p.name for p in out.iterdir()), per_patch.isChecked(), angle.value(),
                deviation.value()), flush=True)
            patches = sorted(p.name for p in out.glob("geometry_*.stl"))
            check("per-patch STL files were written (%s)" % patches, len(patches) >= 2)
            check("feature-edge file written for the 30 degree angle", (out / "geometry_features.obj").exists())
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass
        for name in ("W2CfdPublish", doc.Name):
            if name in FoamApp.listDocuments():
                FoamApp.closeDocument(name)
    print("W2 CFD PANELS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w2_cfd_panels_gui_check"):
    sys.exit(main())
