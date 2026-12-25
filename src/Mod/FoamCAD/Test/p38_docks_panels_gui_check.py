# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 37, live: docks, panels and texts (run in Distribution/gui_evidence.py).

F-13-1 the panels of the ribbon share the right area as tabs, the window stays inside the screen, Reset Layout heals a
stacked one; F-13-2 six commands with a sketch open; F-13-3 Camera with a drawing page in front; F-19-6 the layer
manager's OK and Cancel; F-19-8 Preferences' interface mode; F-19-9 the ribbon kept minimised; F-19-11 Quick Start's
Try it without a document; F-19-13 Find Command in German."""
import os
import threading
import time
import traceback

threading.Timer(600, lambda: os._exit(3)).start()  # a window that hangs ends itself


def main():
    import FoamApp as App
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets as W

    from Gui import commands, i18n, onboarding, preferences_page, ribbon
    from Gui.dock_style import reset_layout

    app, window = W.QApplication.instance(), FoamGui.getMainWindow()
    RIGHT = QtCore.Qt.RightDockWidgetArea

    def check(label, condition, detail=""):
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, " | %s" % (detail,) if detail != "" else ""),
              flush=True)

    def settle(seconds=0.8):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    def section(run):
        try:
            run()
        except Exception:  # noqa: BLE001 - the other parts go on
            check(run.__name__, False, traceback.format_exc()[-600:])
        for name in list(App.listDocuments()):
            gui = FoamGui.getDocument(name)
            if gui is not None and gui.getInEdit() is not None:
                gui.resetEdit()
            App.closeDocument(name)
        settle(0.5)

    def dock(name):
        return window.findChild(W.QDockWidget, name)

    def options():
        found = dock("FoamCADOptions")
        return found if found is not None and found.isVisible() else None

    def box_document(name):
        doc = App.newDocument(name)
        doc.addObject("Part::Box", "Box")
        doc.recompute()
        settle()
        return doc

    def bottom():
        bar = window.statusBar()
        return bar.mapToGlobal(QtCore.QPoint(0, bar.height())).y()

    PANELS = {"FoamCAD_SectionPanel": "FoamCADSectionEdit", "FoamCAD_FeatureBrowser": "FoamCADFeatureBrowser",
              "FoamCAD_DirectSelectByRule": "FoamCADSelectionRules", "FoamCAD_CreationPanel": "FoamCADCreationPanel"}

    def docks():
        box_document("Docks")
        screen = window.screen().availableGeometry()
        for command, name in PANELS.items():
            ribbon._trigger_menu_action(command)
            settle(1.2)
            panel = dock(name)
            check("F-13-1 %s: its panel is in front, the window inside the screen" % command,
                  panel is not None and panel.isVisible() and not panel.visibleRegion().isEmpty()
                  and bottom() <= screen.bottom() + 1, (bottom(), screen.bottom(), window.minimumSizeHint().height()))
        shown = [dock(name) for name in PANELS.values()]
        check("F-13-1 the panels are tabs of one area", all(
            window.dockWidgetArea(panel) == RIGHT and len(window.tabifiedDockWidgets(panel)) >= 3 for panel in shown),
            [len(window.tabifiedDockWidgets(panel)) for panel in shown])
        shown[1].close()
        settle(0.4)
        ribbon._trigger_menu_action("FoamCAD_FeatureBrowser")
        settle()
        check("F-13-1 a closed panel comes back as a tab, in front",
              not shown[1].visibleRegion().isEmpty() and window.tabifiedDockWidgets(shown[1]))
        window.removeDockWidget(shown[0])  # a stacked area as an earlier version left it
        for panel in shown:
            window.addDockWidget(RIGHT, panel)
            panel.show()
        settle()
        tall = window.height()
        reset_layout(window)
        settle(1.5)
        check("F-13-1 Reset Layout brings a stacked window back inside the screen",
              tall > screen.height() and bottom() <= screen.bottom() + 1, (tall, window.height(), bottom()))
        for panel in shown:
            panel.close()

    def in_sketch():
        for command in ("FoamCAD_Camera", "FoamCAD_PointSize", "FoamCAD_SceneSettings", "FoamCAD_DynamicGrid"):
            doc = box_document("Sk")
            sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
            doc.recompute()
            FoamGui.getDocument(doc.Name).setEdit(sketch.Name)
            settle(1.0)
            ribbon._trigger_menu_action(command)
            settle(1.5)
            panel = options()
            check("F-13-2 %s opens its panel while the sketch stays open" % command,
                  panel is not None and FoamGui.getDocument(doc.Name).getInEdit() is not None)
            if panel is not None and command == "FoamCAD_PointSize":
                panel._foamcad_fields["point_size"][0].setValue(7)
                panel._foamcad_apply()
                settle(1.5)
                check("F-13-2 Point Size applies in the sketch, which stays open", doc.Box.ViewObject.PointSize == 7
                      and FoamGui.getDocument(doc.Name).getInEdit() is not None, doc.Box.ViewObject.PointSize)
            FoamGui.getDocument(doc.Name).resetEdit()
            settle(1.0)
            check("F-13-2 %s closes when the sketch is left" % command, options() is None)
            ribbon._trigger_menu_action(command)
            settle(1.2)
            check("F-13-2 CONTROL %s opens outside a sketch" % command, options() is not None)
            if options() is not None:
                options()._foamcad_close()
            App.closeDocument(doc.Name)
            settle(0.4)
        for command in ("FoamCAD_CreateSketch", "FoamCAD_SketchAtStation"):
            doc = box_document("Ns")
            sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
            doc.recompute()
            FoamGui.getDocument(doc.Name).setEdit(sketch.Name)
            settle(1.0)
            ribbon._trigger_menu_action(command)
            settle(4.0)
            check("F-13-2 %s finishes the open sketch and opens its panel" % command,
                  FoamGui.getDocument(doc.Name).getInEdit() is None and options() is not None,
                  (FoamGui.getDocument(doc.Name).getInEdit() is not None, options() is not None))
            if options() is not None:
                options()._foamcad_close()
            App.closeDocument(doc.Name)
            settle(0.4)

    def camera_on_a_page():
        doc = box_document("Page")
        check("F-13-3 CONTROL Camera is on with the 3D view", ribbon.action_availability("FoamCAD_Camera")[0])
        page = doc.addObject("TechDraw::DrawPage", "Page")
        template = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
        page.Template = template
        doc.recompute()
        FoamGui.getDocument(doc.Name).getObject("Page").doubleClicked()
        settle(1.5)
        check("F-13-3 the page is in front", not hasattr(FoamGui.ActiveDocument.ActiveView, "getCamera"))
        for command in ("FoamCAD_Camera", "FoamCAD_MatchPhotoCamera"):
            enabled, why = ribbon.action_availability(command)
            check("F-13-3 %s is off and says why" % command, not enabled and "3D view" in str(why), (enabled, why))

    def layer_manager():
        box_document("Layers")
        for width in (300, 420):
            FoamGui.runCommand("Draft_LayerManager", 0)
            settle(1.5)
            panel = options()
            window.resizeDocks([panel], [width], QtCore.Qt.Horizontal)
            settle(0.6)
            wrong = [(b.objectName(), b.mapTo(panel, QtCore.QPoint(b.width(), 0)).x(), panel.width())
                     for b in panel.findChildren(W.QPushButton) if b.isVisible()
                     and b.mapTo(panel, QtCore.QPoint(b.width(), 0)).x() > panel.width()]
            check("F-19-6 every button of the layer manager is inside a panel of %d px" % panel.width(), not wrong,
                  wrong)
            rows, ok = panel.findChild(W.QAbstractItemView, "tree"), panel.findChild(W.QPushButton, "buttonOK")
            check("F-19-6 its list stays high enough for some layers, OK stays in the panel", rows.height() >= 125
                  and ok.mapTo(panel, QtCore.QPoint(0, ok.height())).y() <= panel.height(),
                  "list %d px, OK ends at %d of %d px, still hidden %d px, window %d px" % (
                      rows.height(), ok.mapTo(panel, QtCore.QPoint(0, ok.height())).y(), panel.height(),
                      panel.widget().verticalScrollBar().maximum(), window.height()))
            panel.findChild(W.QPushButton, "buttonCancel").click()
            settle(0.6)
            check("F-19-6 CONTROL Cancel closes it", options() is None)

    def preferences():
        group = App.ParamGet(preferences_page.ROOT)
        before = group.GetString("OperatingMode", "standard")
        try:
            group.SetString("OperatingMode", "developer")  # as an earlier version stored it
            page = preferences_page.PreferencesPage()
            page.loadSettings()
            combo = page.widgets["OperatingMode"][3]
            offered = [combo.itemText(i) for i in range(combo.count())]
            check("F-19-8 only modes this build can run are offered", offered == [i18n.tr("Standard"),
                                                                                 i18n.tr("Advanced")], offered)
            page.widgets["AutosaveMinutes"][3].setValue(9)
            page.saveSettings()
            check("F-19-8 OK heals the stored mode and stores the rest", group.GetString("OperatingMode") == "standard"
                  and group.GetInt("AutosaveMinutes") == 9, group.GetString("OperatingMode"))
        finally:
            group.SetString("OperatingMode", before)
            group.RemInt("AutosaveMinutes")

    def minimised():
        shell = ribbon._SHELL[0]
        tabs = shell._foamcad_tabs
        layout = App.ParamGet(ribbon.LAYOUT_PREFS)
        keys = [i18n.tab_key(tabs, i) for i in range(tabs.count())]
        try:
            tabs.setCurrentIndex(keys.index("File"))
            settle(0.3)
            ribbon.set_ribbon_minimized(shell, tabs, True)
            tabs.setTabVisible(keys.index("File"), False)  # what the Simple layout does at start
            settle(0.3)
            check("F-19-9 a tab the layout hides leaves the ribbon minimised, and the choice stored",
                  shell._foamcad_minimized and layout.GetBool("RibbonMinimized", False),
                  (shell._foamcad_minimized, layout.GetBool("RibbonMinimized", False)))
            ribbon.set_ribbon_minimized(shell, tabs, True)
            tabs.setCurrentIndex(keys.index("Sketch"))  # as entering a sketch does
            settle(0.3)
            check("F-19-9 a tab FoamCAD brings up leaves the choice stored", layout.GetBool("RibbonMinimized", False))
            ribbon.set_ribbon_minimized(shell, tabs, True)
            bar = tabs.tabBar()
            QtTest.QTest.mouseClick(bar, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                                    bar.tabRect(keys.index("Design")).center())
            settle(0.3)
            check("F-19-9 CONTROL a click on another tab opens the ribbon, and that is kept",
                  not shell._foamcad_minimized and not layout.GetBool("RibbonMinimized", True))
        finally:
            tabs.setTabVisible(keys.index("File"), True)
            ribbon.set_ribbon_minimized(shell, tabs, False)

    def quick_start():
        rows = [i for i, step in enumerate(onboarding.TOUR) if step.command == "FoamCAD_Pull"]
        seen = {}

        def drive():
            dialog = app.activeModalWidget()
            if dialog is None or dialog.objectName() != "FoamCADQuickStart":
                return
            dialog.findChild(W.QListWidget).setCurrentRow(rows[0])
            next(b for b in dialog.findChildren(W.QPushButton) if b.text() == i18n.tr("Try it")).click()
            seen["open"] = dialog.isVisible()
            seen["text"] = " ".join(label.text() for label in dialog.findChildren(W.QLabel))
            dialog.reject()

        QtCore.QTimer.singleShot(600, drive)
        onboarding.show_tour(window)
        check("F-19-11 Try it without a document stays open and says why",
              seen.get("open") and i18n.tr("open a document first") in seen.get("text", ""), seen)
        box_document("Tour")
        seen.clear()
        QtCore.QTimer.singleShot(600, drive)
        onboarding.show_tour(window)
        settle(1.0)
        check("F-19-11 CONTROL with a document it runs the tool", seen.get("open") is False and options() is not None,
              seen.get("open"))

    def german_tools():
        doc = box_document("GermanTools")
        doc.Box.Height = 20
        hole = doc.addObject("Part::Cylinder", "Hole")
        hole.Radius, hole.Height, hole.Placement.Base = 2, 40, App.Vector(5, 5, -5)
        cut = doc.addObject("Part::Cut", "Cut")
        cut.Base, cut.Tool = doc.Box, hole
        doc.recompute()
        top = max(enumerate(cut.Shape.Faces, 1), key=lambda pair: pair[1].CenterOfMass.z)[0]
        wall = next(i for i, face in enumerate(cut.Shape.Faces, 1) if face.Surface.TypeId == "Part::GeomCylinder")
        i18n.set_language("de")
        try:
            for command, english, needed in (
                    ("FoamCAD_Fill", ("could not", "cannot", "unchanged"), "Füllen konnte"),
                    ("FoamCAD_DirectSplitBody", ("Cutter",), "Schneidwerkzeug"),
                    ("FoamCAD_DirectReplaceFaceNurbs", ("a face of the body", "Object.Face"), "Fläche des Körpers"),
                    ("FoamCAD_DirectEditRelations", ("Symmetric", "planes:"), "Symmetrische Ebenen")):
                FoamGui.Selection.clearSelection()
                FoamGui.Selection.addSelection(
                    doc.Name, "Cut", "Face%d" % (wall if command == "FoamCAD_DirectEditRelations" else top))
                ribbon._trigger_menu_action(command)
                settle(3.0)
                panel = options()
                if command in ("FoamCAD_Fill", "FoamCAD_DirectReplaceFaceNurbs") and panel is not None:
                    QtTest.QTest.keyClick(panel, QtCore.Qt.Key_Return)
                    settle(3.0)
                text = "\n".join(w.text() for w in panel.findChildren(W.QWidget)
                                 if isinstance(w, (W.QLabel, W.QAbstractButton)) and w.isVisible() and w.text()) \
                    if panel is not None else ""
                check("F-2-12 %s: the panel's texts are German" % command,
                      needed in text and not any(word in text for word in english), text[:700].replace("\n", " / "))
                for _press in range(3):
                    if options() is not None:
                        QtTest.QTest.keyClick(options(), QtCore.Qt.Key_Escape)
                        settle(0.5)
        finally:
            i18n.set_language("")

    def german():
        i18n.set_language("de")
        try:
            action = ribbon._python_command_action("FoamCAD_CommandSearch", window)
            check("F-19-13 Find Command is made in German", action.text() == i18n.tr("Find Command…")
                  and action.text() != "Find Command…" and action.toolTip() == i18n.tr(
                      commands.discover_family_commands()["FoamCAD_CommandSearch"].tool_tip), action.text())
            for name in ("FoamCAD_AlignToSelection", "FoamCAD_Camera"):
                _on, why = ribbon.action_availability(name)
                check("F-19-3 %s: the reason is German" % name, "open" not in why and "first" not in why and why, why)
        finally:
            i18n.set_language("")

    window.showMaximized()
    settle(1.5)
    section(german)
    section(german_tools)
    section(quick_start)
    section(minimised)
    section(preferences)
    section(camera_on_a_page)
    section(layer_manager)
    section(in_sketch)
    section(docks)
    print("SUMMARY done", flush=True)


main()
