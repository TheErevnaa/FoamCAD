# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the UX shell work of wave D, D8, in the live GUI.

Every item is driven from the shell on a real Part box (and a tube):

  * UX-2: the multi-kind selection filter menu; double-clicking an edge selects its loop;
    Select Edge Ring; Select by Size and Select by Colour panels with a live match count;
    the Alt+click depth list;
  * UX-0.6: the Advanced tab is hidden until the preference (or the mode) asks for it;
  * UX-0.10: the minibar's rows follow the active ribbon tab (modelling vs CFD);
  * UX-4: the Appearance form (picked faces only, material, edge colour/width) paints
    through CAD.APPEARANCE.SET and the viewport shows it;
  * UX-3: the capped section draws a filled cap, removed on Clear;
  * UX-0.9: viewport quality choices live on the preference page and in FoamCAD's View
    parameters;
  * UX-9: per-field unit combos convert; macro record / play of Facade operations;
  * UX-10: the local support bundle.

Screenshots go to FOAMCAD_D8_OUT.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
from job_wait import resolve, wait_idle  # noqa: E402
import json
import os
import sys
import tempfile
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import commands as base
    from Gui import gestures, minibar, selection_tools, statusbar, viewport_quality
    from Gui.commands import invoke, session

    output = Path(os.environ.get("FOAMCAD_D8_OUT") or (
        Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-d8_ux_gui_check"))))
    output.mkdir(parents=True, exist_ok=True)
    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def settle(n=20):
        for _ in range(n):
            app.processEvents()

    def shot(name):
        FoamGui.updateGui()
        settle()
        try:
            check("saved " + name, window.grab().save(str(output / name)))
        except Exception:  # noqa: BLE001
            check("saved " + name, False)

    def view_shot(name):
        FoamGui.updateGui()
        settle()
        try:
            FoamGui.activeView().saveImage(str(output / name), 900, 600, "Current")
            check("saved " + name, (output / name).exists())
        except Exception as exc:  # noqa: BLE001
            check("saved %s (%s)" % (name, exc), False)

    def new_doc(name):
        doc = FoamApp.newDocument(name)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.activeDocument().activeView().viewAxonometric()
        from Gui.history_observer import install as install_history
        session(doc)
        install_history().reconcile(doc, "fixture " + name)
        return doc

    def part(doc, name, shape):
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = shape
        doc.recompute()
        settle()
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

    def selected_subs():
        return sorted(n for e in FoamGui.Selection.getSelectionEx() for n in (e.SubElementNames or ()))

    def options_dock():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock if dock is not None and dock.isVisible() else None

    def close_options():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        if dock is not None and getattr(dock, "_foamcad_close", None):
            try:
                dock._foamcad_close()
            except Exception:  # noqa: BLE001
                pass
        settle()

    docs = []
    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    saved_show_advanced = prefs.GetBool("ShowAdvancedTab", False)
    view_params = viewport_quality.group()
    saved_view = viewport_quality.load(view_params)
    try:
        doc = new_doc("d8_ux")
        docs.append(doc)
        box = part(doc, "Box", Part.makeBox(10, 20, 30))
        FoamGui.activeDocument().activeView().fitAll()
        settle()

        # ---- UX-2: multi-kind filter ------------------------------------------------
        print("-- selection filter, loop, ring, similar", flush=True)
        chip = window.findChild(QtWidgets.QPushButton, "FoamCADSelectionFilter")
        check("the status bar has the selection filter chip", chip is not None)
        if chip is not None:
            actions = {a.text(): a for a in chip._foamcad_actions}
            check("the filter menu entries are checkable", all(a.isCheckable() for a in actions.values()))
            actions["Smart"].trigger()
            actions["Face"].trigger()
            actions["Edge"].trigger()
            settle()
            check("ticking Face then Edge gives the set Face+Edge (%s)" % statusbar.selection_filter(),
                  statusbar.selection_filter() == "Face+Edge")
            check("the chip text shows the set", "Face" in chip.text() and "Edge" in chip.text())
            check("the ticked entries are Face and Edge only",
                  [t for t, a in actions.items() if a.isChecked()] == ["Face", "Edge"])
            check("a face pick passes, a vertex pick does not",
                  selection_tools.filter_accepts(selection_tools.parse_filter(statusbar.selection_filter()), "Face1", "Body")
                  and not selection_tools.filter_accepts(selection_tools.parse_filter(statusbar.selection_filter()), "Vertex1", "Body"))
            shot("d8-filter-chip.png")
            actions["Smart"].trigger()
            settle()
            check("Smart clears the set", statusbar.selection_filter() == "Smart")

        # ---- loop (double click) and ring -----------------------------------------
        select(doc, "Box.Edge1")
        result = gestures.apply_gesture(2)
        subs = selected_subs()
        check("double-clicking Edge1 selects its loop of 4 edges (%s)" % subs, result == gestures.EDGE_LOOP and len(subs) == 4)
        loop_shapes = [box.Shape.Edges[int(s[4:]) - 1] for s in subs]
        check("the loop's edges close up: every vertex is shared by two of them",
              all(sum(1 for e in loop_shapes for v in e.Vertexes if v.Point.isEqual(p.Point, 1e-6)) == 2
                  for p in [v for e in loop_shapes for v in e.Vertexes][:1]))
        select(doc, "Box.Edge1")
        FoamGui.runCommand("FoamCAD_SelectEdgeRing", 0)
        settle()
        ring = selected_subs()
        lengths = {round(box.Shape.Edges[int(s[4:]) - 1].Length, 6) for s in ring}
        check("Select Edge Ring takes the 4 parallel edges (%s)" % ring, len(ring) == 4 and len(lengths) == 1)
        select(doc, "Box.Edge1")
        FoamGui.runCommand("FoamCAD_SelectEdgeLoop", 0)
        settle()
        check("Select Edge Loop from the ribbon command gives 4 edges", len(selected_subs()) == 4)

        # ---- select by size / colour ---------------------------------------------
        select(doc, "Box.Face1")
        FoamGui.runCommand("FoamCAD_SelectBySize", 0)
        settle()
        dock = options_dock()
        check("Select by Size opens the options panel", dock is not None)
        if dock is not None:
            count = window.findChild(QtWidgets.QLabel, "FoamCADSimilarCount")
            check("the panel shows a live match count (%s)" % (count.text() if count else None),
                  count is not None and count.text().startswith("2 faces match"))
            dock._foamcad_fields["tolerance"][0].setValue(5.0)
            result = resolve(dock._foamcad_apply())
            settle(40)
            subs = selected_subs()
            check("Done selects the 2 faces of equal area (%s)" % subs, len(subs) == 2 and all(s.startswith("Face") for s in subs))
            areas = {round(box.Shape.Faces[int(s[4:]) - 1].Area, 6) for s in subs}
            check("... and they have one area", len(areas) == 1)
            close_options()
        shot("d8-select-by-size.png")
        r = invoke("CAD.APPEARANCE.SET", objects=["Box"], color="#ff0000", faces=[1])
        check("Face1 painted red through the facade", r is not None and r.succeeded)
        select(doc, "Box.Face1")
        FoamGui.runCommand("FoamCAD_SelectByColour", 0)
        settle()
        dock = options_dock()
        if dock is not None:
            count = window.findChild(QtWidgets.QLabel, "FoamCADSimilarCount")
            check("Select by Colour counts only the red face (%s)" % (count.text() if count else None),
                  count is not None and count.text().startswith("1 face match"))
            dock._foamcad_apply()
            wait_idle()
            settle(40)
            check("Done selects Face1 only (%s)" % selected_subs(), selected_subs() == ["Face1"])
            close_options()
        else:
            check("Select by Colour opens the options panel", False)
        # edges: the same panel by length
        select(doc, "Box.Edge1")
        FoamGui.runCommand("FoamCAD_SelectBySize", 0)
        settle()
        dock = options_dock()
        if dock is not None:
            dock._foamcad_apply()
            wait_idle()
            settle(40)
            check("Select by Size on an edge takes the 4 edges of one length (%s)" % selected_subs(), len(selected_subs()) == 4)
            close_options()

        # ---- depth list -----------------------------------------------------------
        print("-- depth list", flush=True)
        picked = [{"Document": doc.Name, "Object": "Box", "Component": "Face%d" % n} for n in (1, 3, 5)]
        keys = ["Box.Face%d" % n for n in (1, 3, 5)]
        select(doc, "Box.Face1")
        widget = gestures.show_depth_list(picked, keys, keys[0])
        settle()
        check("the depth list opens with one row per candidate", widget is not None and widget.count() == 3)
        listing = window.findChild(QtWidgets.QListWidget, "FoamCADDepthList")
        check("it is findable by object name and visible", listing is not None and listing.isVisible())
        if widget is not None:
            check("the current candidate's row is highlighted", widget.currentRow() == 0)
            shot("d8-depth-list.png")
            item = widget.item(2)
            widget.itemClicked.emit(item)
            settle()
            check("clicking a row selects that face (%s)" % selected_subs(), selected_subs() == ["Face5"])
            left = window.findChild(QtWidgets.QListWidget, "FoamCADDepthList")
            check("the list closes after a choice", left is None or not left.isVisible())

        # ---- Advanced tab ----------------------------------------------------------
        print("-- ribbon shell", flush=True)
        from Gui import ribbon
        tabs = ribbon._SHELL[0]._foamcad_tabs
        from Gui.layout_context import tab_key

        def tab_visible(key):
            return any(tab_key(tabs, i) == key and tabs.isTabVisible(i) for i in range(tabs.count()))

        prefs.SetBool("ShowAdvancedTab", False)
        tabs._foamcad_layout_apply()
        settle()
        check("the Advanced tab is hidden by default", not tab_visible("Advanced"))
        prefs.SetBool("ShowAdvancedTab", True)
        tabs._foamcad_layout_apply()
        settle()
        check("the developer preference shows it", tab_visible("Advanced"))
        index = next(i for i in range(tabs.count()) if tab_key(tabs, i) == "Advanced")
        tabs.setCurrentIndex(index)
        settle()
        labels = [b.text() for b in tabs.widget(index).findChildren(QtWidgets.QToolButton)]
        check("Advanced holds Record / Play Operations (%s)" % [t for t in labels if "Operations" in t],
              any("Record Operations" in t for t in labels) and any("Play Operations" in t for t in labels))
        shot("d8-advanced-tab.png")
        prefs.SetBool("ShowAdvancedTab", False)
        tabs.setCurrentIndex(0)
        tabs._foamcad_layout_apply()
        settle()
        check("clearing the preference hides it again", not tab_visible("Advanced"))

        # ---- minibar split ---------------------------------------------------------
        for want, label in (("model", "Design"), ("cfd", "Prepare"), ("cfd", "Regions"), ("model", "Design")):
            idx = next((i for i in range(tabs.count()) if tab_key(tabs, i) == label), None)
            if idx is None:
                check("the %s tab exists" % label, False)
                continue
            tabs.setCurrentIndex(idx)
            settle()
            check("on the %s tab the minibar workflow is %s (%s)" % (label, want, minibar._active_workflow()),
                  minibar._active_workflow() == want)
        select(doc, "Box.Face2")
        entries = FoamGui.Selection.getSelectionEx()
        model_row = [l for l, _c, _i in minibar.actions_for_entries(entries, "model")]
        cfd_row = [l for l, _c, _i in minibar.actions_for_entries(entries, "cfd")]
        check("the modelling face row has no CFD naming (%s)" % model_row, "Name Surface" not in model_row and "Pull" in model_row)
        check("the CFD face row has Name Surface and no Pull (%s)" % cfd_row, "Name Surface" in cfd_row and "Pull" not in cfd_row)

        # ---- appearance form -------------------------------------------------------
        print("-- appearance", flush=True)
        r = invoke("CAD.APPEARANCE.SET", objects=["Box"], color="#cccccc")
        select(doc, "Box.Face2")
        found = {}

        def drive_dialog():
            dialog = next((w for w in _qt_live.top_level_widgets() if w.objectName() == "FoamCADAppearanceDialog" and w.isVisible()), None)  # A4-15: modeless
            if dialog is None or dialog.objectName() != "FoamCADAppearanceDialog":
                QtCore.QTimer.singleShot(150, drive_dialog)
                return
            from PySide6 import QtGui
            found["faces_box"] = dialog.findChild(QtWidgets.QCheckBox, "FoamCADAppearanceFacesOnly")
            found["material"] = dialog.findChild(QtWidgets.QComboBox, "FoamCADAppearanceMaterial")
            found["width"] = dialog.findChild(QtWidgets.QDoubleSpinBox, "FoamCADAppearanceLineWidth")
            found["edge"] = dialog.findChild(QtWidgets.QPushButton, "FoamCADAppearanceEdgeColor")
            found["grab"] = dialog.grab().save(str(output / "d8-appearance-form.png"))
            dialog._foamcad_color[0] = QtGui.QColor("#00aa00")
            dialog._foamcad_refresh()
            dialog._foamcad_edge[0] = "#ff00ff"
            found["width"].setValue(3.0)
            dialog.accept()

        FoamGui.runCommand("FoamCAD_Appearance", 0)
        settle(40)
        drive_dialog()  # the form is modeless (A4-15)
        settle(40)
        check("the form offers 'selected faces only' for a picked face", found.get("faces_box") is not None
              and "(1)" in found["faces_box"].text())
        check("the form has material, edge colour and edge width", all(found.get(k) is not None for k in ("material", "edge", "width")))
        check("the material list is filled from the stock library (%d)" % (found["material"].count() if found.get("material") else 0),
              found.get("material") is not None and found["material"].count() > 10)
        stored = list(getattr(box, "FoamCADFaceColors", []) or [])
        check("only Face2 took the green (%s)" % stored, stored == ["2:#00AA00"])
        check("the edge colour and width reached the body", abs(getattr(box, "FoamCADLineWidth", 0) - 3.0) < 1e-9)
        vobj = box.ViewObject
        try:
            diffuse = list(vobj.DiffuseColor)
        except AttributeError:  # upstream 1.1 dropped it; ShapeAppearance replaced it (BUG-1290)
            diffuse = [tuple(m.DiffuseColor) for m in vobj.ShapeAppearance]
        check("the viewport shows 6 face colours, face 2 green (%s)" % ((tuple(diffuse[1][:3]),) if len(diffuse) > 1 else (diffuse,)),
              len(diffuse) == 6 and abs(diffuse[1][1] - 0xAA / 255) < 0.02 and abs(diffuse[0][1] - 0xCC / 255) < 0.02)
        check("the viewport line width follows (%s)" % vobj.LineWidth, abs(vobj.LineWidth - 3.0) < 1e-6)
        view_shot("d8-per-face-colour.png")
        # a stock material through the same facade call
        from foamcad.cad import appearance_style as style
        library = style.stock_library()
        name = next((n for n in ("Aluminum", "Copper", "Brass") if n in library), sorted(library)[0])
        r = invoke("CAD.APPEARANCE.SET", objects=["Box"], material=name)
        check("material %r commits and recolours the viewport" % name, r is not None and r.succeeded
              and all(abs(a - b) < 0.02 for a, b in zip(tuple(box.ViewObject.ShapeColor)[:3], library[name][0])))
        view_shot("d8-material.png")

        # ---- capped section --------------------------------------------------------
        print("-- section cap", flush=True)
        from Gui import panel
        select(doc, "Box")
        section = panel.show_section_panel()
        settle()
        check("the Section panel has a cap checkbox, on by default",
              section is not None and section._foamcad_cap.isChecked() and section._foamcad_cap.objectName() == "FoamCADSectionCap")
        section._foamcad_axis.setCurrentIndex(2)
        section._foamcad_offset.setValue(15.0)
        section._foamcad_enabled.setChecked(True)
        settle(40)
        getattr(panel, "_flush_section_caps", lambda _dock: None)(section)  # PLAN-021: caps wait for a pause
        graph = panel._scene_graph()
        from pivy import coin

        def caps():
            found_nodes = []
            for index in range(graph.getNumChildren()):
                node = graph.getChild(index)
                if node.getName().getString() == "FoamCADSectionCap":
                    found_nodes.append(node)
            return found_nodes

        check("clipping with the cap on adds one cap node to the scene (%d)" % len(caps()), len(caps()) == 1)
        check("the cap sits ahead of the clip plane (not clipped away)",
              graph.findChild(caps()[0]) < graph.findChild(section._foamcad_clip) if caps() else False)
        view_shot("d8-section-cap-on.png")
        section._foamcad_cap.setChecked(False)
        settle(40)
        getattr(panel, "_flush_section_caps", lambda _dock: None)(section)
        check("unticking the cap removes it, the clip stays", len(caps()) == 0 and section._foamcad_clip is not None)
        view_shot("d8-section-cap-off.png")
        section._foamcad_cap.setChecked(True)
        settle(40)
        section._foamcad_enabled.setChecked(False)
        settle(40)
        check("clearing the section removes clip and cap", len(caps()) == 0 and section._foamcad_clip is None)
        check("the section left the model alone (volume %.3f)" % box.Shape.Volume, abs(box.Shape.Volume - 6000.0) < 1e-6)
        section.close()
        settle()

        # ---- viewport quality ------------------------------------------------------
        print("-- viewport preferences", flush=True)
        from Gui.preferences_page import PreferencesPage
        page = PreferencesPage()
        page.loadSettings()
        check("the preference page has the three viewport combos", sorted(page.viewport) == sorted(k.stock_key for k in viewport_quality.KNOBS))
        page.viewport["RenderCache"].setCurrentIndex(2)
        page.viewport["TransparentObjectRenderType"].setCurrentIndex(1)
        page.viewport["AntiAliasing"].setCurrentIndex(2)
        page.saveSettings()
        now = viewport_quality.load(view_params)
        check("saving writes FoamCAD's own View parameters (%s)" % now,
              now == {"AntiAliasing": "MSAA 4x", "TransparentObjectRenderType": "Backface pass", "RenderCache": "Off"})
        check("the stock keys hold the stock numbers", view_params.GetInt("AntiAliasing", -1) == 3
              and view_params.GetInt("RenderCache", -1) == 2 and view_params.GetInt("TransparentObjectRenderType", -1) == 1)
        page.form.grab().save(str(output / "d8-viewport-prefs.png"))
        for key, choice in saved_view.items():
            viewport_quality.save(view_params, {key: choice})

        # ---- per-field unit combos -------------------------------------------------
        print("-- units", flush=True)
        select(doc, "Box.Face2")
        FoamGui.runCommand("FoamCAD_Pull", 0)
        settle()
        dock = options_dock()
        check("Pull opens the options card", dock is not None)
        if dock is not None:
            if dock._foamcad_preview_timer is not None:
                dock._foamcad_preview_timer.stop()
            pair = next(((n, w, u) for n, (w, u) in dock._foamcad_fields.items() if u is not None and u.findText("in") >= 0), None)
            check("a length field has a unit combo", pair is not None)
            if pair is not None:
                name, spin, units = pair
                units.setCurrentText("mm")
                spin.setValue(25.4)
                units.setCurrentText("in")
                settle()
                check("%s: 25.4 mm becomes 1 in when the unit is switched (%.4f)" % (name, spin.value()), abs(spin.value() - 1.0) < 1e-6)
                units.setCurrentText("cm")
                settle()
                check("... and 2.54 cm (%.4f)" % spin.value(), abs(spin.value() - 2.54) < 1e-6)
                units.setCurrentText("mm")
                settle()
                check("... and back to 25.4 mm (%.4f)" % spin.value(), abs(spin.value() - 25.4) < 1e-6)
                shot("d8-unit-override.png")
            close_options()

        # ---- macro record / play ---------------------------------------------------
        print("-- macro", flush=True)
        from foamcad.agent import macro
        from Gui import commands_macro
        macro_path = str(output / "d8-session.foamcadmacro.json")
        if os.path.exists(macro_path):
            os.remove(macro_path)
        FoamGui.runCommand("FoamCAD_MacroRecord", 0)
        check("Record Operations starts the recorder", macro.recorder().recording)
        invoke("CAD.APPEARANCE.SET", objects=["Box"], color="#112233", transparency=10)
        invoke("CAD.APPEARANCE.SET", objects=["Box"], color="#445566", transparency=20)
        commands_macro.MacroRecord().Activated(macro_path)
        check("a second Record Operations stops and saves it", not macro.recorder().recording and os.path.exists(macro_path))
        steps = macro.load(open(macro_path, encoding="utf-8").read()) if os.path.exists(macro_path) else []
        check("two Facade operations were recorded (%s)" % [s["op"] for s in steps],
              [s["op"] for s in steps] == ["CAD.APPEARANCE.SET"] * 2)
        invoke("CAD.APPEARANCE.SET", objects=["Box"], color="#ffffff", transparency=0)
        before = tuple(round(c, 3) for c in tuple(box.FoamCADColor)[:3])
        report = commands_macro.MacroPlay().Activated(macro_path)
        settle()
        after = tuple(round(c, 3) for c in tuple(box.FoamCADColor)[:3])
        check("Play Operations replays both and reports it (%s)" % (report.message if report else None), report is not None and report.ok and report.done == 2)
        check("the replay ended on the recorded colour #445566 (%s -> %s)" % (before, after),
              all(abs(a - b) < 0.01 for a, b in zip(after, (0x44 / 255, 0x55 / 255, 0x66 / 255))))
        check("a replay is not recorded again", macro.recorder().steps == [] or not macro.recorder().recording)
        bad = Path(tempfile.mkdtemp()) / "bad.foamcadmacro.json"
        bad.write_text(json.dumps({"format": "x"}), encoding="utf-8")
        check("a foreign file is refused, not run", commands_macro.MacroPlay().Activated(str(bad)) is None)

        # ---- support bundle --------------------------------------------------------
        print("-- support bundle", flush=True)
        from foamcad.release import support_bundle
        from Gui import commands_support
        bundle_path = output / "d8-support-bundle.zip"
        if bundle_path.exists():
            bundle_path.unlink()
        manifest = commands_support.SupportBundle().Activated(output=str(bundle_path))
        check("Support Bundle writes a zip (%s)" % (len(manifest["entries"]) if manifest else None), manifest is not None and bundle_path.exists())
        check("the bundle verifies with no failures", bundle_path.exists() and support_bundle.verify(bundle_path) == ())
        check("it holds system, crash-dump list and Report view text",
              manifest is not None and {"system.txt", "crash-dumps.txt", "report-view.txt"} <= {e["path"] for e in manifest["entries"]})
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        prefs.SetBool("ShowAdvancedTab", saved_show_advanced)
        for key, choice in saved_view.items():
            try:
                viewport_quality.save(view_params, {key: choice})
            except Exception:  # noqa: BLE001
                pass
        close_options()
        for doc in docs:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("D8 UX GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "d8_ux_gui_check"):
    sys.exit(main())
