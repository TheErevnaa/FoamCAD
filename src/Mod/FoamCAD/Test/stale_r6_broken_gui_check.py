# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: fix round 6, STALE-TOOLS 11.A rows 6, 13, 14, 15, 49, 51, 53.

    python Distribution/gui_evidence.py --script Test/stale_r6_broken_gui_check.py

6   Copy / Select All report how many objects they touched; Copy still feeds Paste
6b  BUG-2596: Select All with the Split form open (cutter empty) leaves every body selected, by the ribbon,
    Edit > Select All, Ctrl+A in the 3D view and Ctrl+A in the model tree; in sketch edit Ctrl+A is the
    Sketcher's own select-all (every edge and vertex of the sketch), the spec there
13  Bounding Box is a real toggle: first click turns it on (the box's ViewObject.BoundingBox + viewport pixels), second off
14  Dependency Graph without Graphviz is disabled with a reason and opens no view
15  Report View brings the Report tab forward; with the tab missing, the stock Report dock
49  Generate Variant / Set Parameter are disabled until a parameter is registered
51  the Mode & History button reads Feature Browser and opens its dock; Model Workflow is on the arrow (A2-31)
53  Pocket and Split Face with one object selected say what to select
"""
import contextlib
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    @contextlib.contextmanager
    def section(label):
        """A row whose code raises is a red row; the rows after it still run."""
        try:
            yield
        except Exception:
            traceback.print_exc()
            check("%s runs to its end without an exception" % label, False)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    skipped = 0

    def active(label):
        """Raise FoamCAD and wait up to 2 s for an active window; without it the row is a SKIP (rerun it), never a
        PASS or a FAIL -- the desktop is shared with other sessions."""
        nonlocal skipped
        window.raise_()
        window.activateWindow()
        end = time.time() + 2.0
        while QtWidgets.QApplication.activeWindow() is None and time.time() < end:
            settle(0.05)
        if QtWidgets.QApplication.activeWindow() is not None:
            return True
        skipped += 1
        print("[SKIP] window not active: %s; rerun" % label, flush=True)
        return False

    def settle(seconds=0.6):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def tab(label):
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        for index in range(tabs.count()):
            if tabs.tabText(index) == label:
                tabs.setCurrentIndex(index)
        settle(0.5)

    def button(action):
        return window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + action.replace(":", "_"))

    def f1_text(action):
        """PLAN-034 D16 a: the hover tip is the tool's purpose line; the longer text is what F1 over the button
        shows (the same box, opened and closed here)."""
        from Gui import command_help
        box = command_help.show_help(action, window)
        text = box.text() if box is not None else ""
        if box is not None:
            box.close()
        return text

    def report_text():
        view = window.findChild(QtWidgets.QTextEdit, "Report view")
        return view.toPlainText() if view is not None else ""

    def click(action):
        widget = button(action)
        before = len(report_text())
        if widget is not None and widget.isEnabled():
            widget.click()
        settle(0.8)
        return widget, report_text()[before:]

    def pref():
        return FoamApp.ParamGet("User parameter:BaseApp/Preferences/View").GetBool(
            "ShowSelectionBoundingBox", False)

    def snapshot():
        view = FoamGui.ActiveDocument.ActiveView
        path = str(Path(tempfile.gettempdir()) / "r6_bbox.png")
        view.saveImage(path, 640, 480, "Current")
        image = QtGui.QImage(path)
        return bytes(image.constBits()) if not image.isNull() else b""

    def nudge_commands():
        """FoamCAD refreshes its command actions on selection changes; force one."""
        FoamGui.Selection.clearSelection()
        settle(0.4)
        objs = FoamApp.ActiveDocument.Objects
        if objs:
            FoamGui.Selection.addSelection(objs[0])
        settle(0.4)
        FoamGui.Selection.clearSelection()
        settle(1.0)

    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    settle(1.0)

    # ---- empty document: Parameters state (row 49) --------------------------
    doc = FoamApp.newDocument("R6Broken")
    FoamApp.setActiveDocument(doc.Name)
    settle(1.0)
    try:
        tab("Parameters")
        settle(1.0)
        for action in ("FoamCAD_ParamRegenerate", "FoamCAD_ParamSet"):
            widget = button(action)
            tip = widget.toolTip() if widget is not None else ""
            print("  %s enabled=%s tip=%r" % (action, widget is not None and widget.isEnabled(), tip), flush=True)
            check("%s is disabled with no registered parameter" % action,
                  widget is not None and not widget.isEnabled())
            check("%s says to register a parameter first" % action, "Register a parameter first" in tip)
        from Gui import commands

        from foamcad.facade import Quantity
        from job_wait import resolve  # A-D5: a scheduled command returns a pending Receipt; settle it before reading
        result = resolve(commands.invoke("PARAM.REGISTER", name="Span", type="continuous", dimension="length",
                                 unit="mm", value=Quantity(40.0, "mm"), minimum=Quantity(5.0, "mm")))
        check("fixture: Span registered", result is not None and result.succeeded)
        # FoamCAD refreshes command actions on selection / document events, not on a
        # timer; any click does it for a user, so the harness forces one.
        settle(1.2)
        nudge_commands()
        for action in ("FoamCAD_ParamRegenerate", "FoamCAD_ParamSet"):
            widget = button(action)
            check("%s is enabled once a parameter is registered" % action,
                  widget is not None and widget.isEnabled())
        widget, new = click("FoamCAD_ParamRegenerate")
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADParameters")
        table = getattr(dock, "_foamcad_table", None) if dock is not None else None
        if table is not None:
            guard = getattr(dock, "_foamcad_edit_guard", None)
            print("  [INFO] Generate Variant: rows %d, state %s, current %s, focus %s, status %r, "
                  "guard deferred %s delivered %s" % (
                      table.rowCount(), str(table.state()), (table.currentRow(), table.currentColumn()),
                      type(app.focusWidget()).__name__, dock._foamcad_status.text(),
                      getattr(guard, "deferred", None), getattr(guard, "delivered", None)), flush=True)
        check("Generate Variant opens the Parameters dock and puts the value cell in edit",
              dock is not None and dock.isVisible() and table is not None
              and table.state() == QtWidgets.QAbstractItemView.EditingState)
        if table is not None:
            table.closePersistentEditor(table.currentItem())
            FoamGui.Selection.clearSelection()

        # ---- row 53: selection hints -----------------------------------------
        box = doc.addObject("Part::Box", "Box")
        doc.recompute()
        settle(0.8)
        tab("Design")
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(box)
        settle(0.5)
        _, text = click("FoamCAD_Pocket")
        print("  Pocket report: %r" % text.strip()[-200:], flush=True)
        check("Pocket with one object says 'the solid, then the sketch profile (1 selected)'",
              "select the solid, then the sketch profile (1 selected)" in text)
        for action, hint in (("FoamCAD_DirectSplitFace", "the body to split, then the tool body (1 selected)"),
                             ("FoamCAD_DirectSplitBody", "the body to split, then the tool body (1 selected)"),
                             ("FoamCAD_DirectImprint", "the body to imprint, then the tool body (1 selected)"),
                             ("FoamCAD_DirectCombineMerge", "the base body, then the tool body (1 selected)")):
            with section("row 53, %s" % action):
                widget = button(action)
                if widget is None:  # dropdown entries have no button of their own
                    menu_action = window.findChild(QtGui.QAction, "FoamCADRibbonMenu_" + action)
                    before = len(report_text())
                    if menu_action is not None and menu_action.isEnabled():
                        menu_action.trigger()
                    settle(0.8)
                    text = report_text()[before:]
                else:
                    _, text = click(action)
                if action == "FoamCAD_DirectCombineMerge":
                    check("%s with one object says '%s'" % (action, hint), hint in text)
                    continue
                # A2-06 (PLAN-021 2A): one picked body opens the form with the body filled and the cutter box to pick.
                form = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
                base = form.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_base") if form is not None else None
                check("%s with one object opens its form with the body filled (%r)" % (
                    action, base.text() if base is not None else None),
                    form is not None and form.isVisible() and base is not None and base.text() == "Box")
                for _layer in range(4):
                    form = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")  # Esc may have deleted it
                    if form is None or not form.isVisible():
                        break
                    QtTest.QTest.keyClick(form, QtCore.Qt.Key_Escape)
                    settle(0.3)
                FoamGui.Selection.clearSelection()
                FoamGui.Selection.addSelection(box)
                settle(0.4)

        # ---- row 6: Copy / Select All ----------------------------------------
        with section("row 6"):
            if active("row 6 Copy / Select All"):
                tab("Design")
                FoamGui.Selection.clearSelection()
                settle(0.4)
                _, text = click("FoamCAD_Copy")
                check("Copy with nothing selected warns 'select what to copy first'",
                      "select what to copy first" in text)
                FoamGui.Selection.addSelection(box)
                settle(0.4)
                count_before = len(doc.Objects)
                _, text = click("FoamCAD_Copy")
                check("Copy reports 'Copied 1 object(s)'", "Copied 1 object(s)" in text)
                FoamGui.runCommand("Std_Paste")
                settle(0.8)
                check("Copy then Paste still duplicates the object (%d -> %d objects)"
                      % (count_before, len(doc.Objects)), len(doc.Objects) > count_before)
                _, text = click("FoamCAD_SelectAll")
                total = len(FoamGui.Selection.getSelection())
                print("  Select All report: %r (selection now %d)" % (text.strip()[-120:], total), flush=True)
                check("Select All reports 'Selected %d object(s)'" % total,
                      total > 0 and ("Selected %d object(s)" % total) in text)

        # ---- row 6b (BUG-2596): Select All is the user's intent, an open tool keeps it ----------
        def edit_select_all():
            """Edit > Select All: the Std_SelectAll QAction the Edit menu shows (its toolbar and shortcut too)."""
            actions = FoamGui.Command.get("Std_SelectAll").getAction()
            edit_menu = next((a.menu() for a in window.menuBar().actions()
                              if a.menu() is not None and a.text().replace("&", "") == "Edit"), None)
            listed = edit_menu is not None and any(a in edit_menu.actions() for a in actions)
            before = len(report_text())
            if listed:
                next(a for a in actions if a in edit_menu.actions()).trigger()
            settle(0.8)
            return listed, report_text()[before:]

        def view_ctrl_a():
            """Ctrl+A with the 3D view focused."""
            def in_viewer(widget):
                parent = widget.parentWidget()
                while parent is not None and not parent.inherits("Gui::View3DInventorViewer"):
                    parent = parent.parentWidget()
                return parent is not None

            canvas = next((w for w in window.findChildren(QtWidgets.QWidget)
                           if w.isVisible() and w.inherits("QOpenGLWidget") and in_viewer(w)), None)
            before = len(report_text())
            if canvas is not None:
                canvas.setFocus(QtCore.Qt.OtherFocusReason)
                settle(0.2)
                QtTest.QTest.keyClick(canvas, QtCore.Qt.Key_A, QtCore.Qt.ControlModifier)
            settle(0.8)
            return canvas is not None, report_text()[before:]

        def tree_ctrl_a():
            """Ctrl+A with the model tree focused (its own select-all would select tree items, not bodies)."""
            tree = next((w for w in window.findChildren(QtWidgets.QTreeWidget)
                         if w.isVisible() and w.inherits("Gui::TreeWidget")), None)
            before = len(report_text())
            if tree is not None:
                tree.setFocus(QtCore.Qt.OtherFocusReason)
                settle(0.2)
                QtTest.QTest.keyClick(tree, QtCore.Qt.Key_A, QtCore.Qt.ControlModifier)
            settle(0.8)
            return tree is not None, report_text()[before:]

        def form_open(form):
            try:
                return form is not None and form.isVisible()
            except RuntimeError:  # the form was retired and deleted: it is closed
                return False

        def cutter_text(cutter):
            try:
                return cutter.text() if cutter is not None else None
            except RuntimeError:  # deleted with its form
                return None

        def open_split():
            """Split Body started on what is selected: (its form, its cutter pick box)."""
            menu_action = window.findChild(QtGui.QAction, "FoamCADRibbonMenu_FoamCAD_DirectSplitBody")
            if button("FoamCAD_DirectSplitBody") is not None:
                click("FoamCAD_DirectSplitBody")
            elif menu_action is not None and menu_action.isEnabled():
                menu_action.trigger()
                settle(0.8)
            form = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
            return form, form.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_tool") if form is not None else None

        def close_split(form):
            for _layer in range(4):
                if not form_open(form):
                    break
                QtTest.QTest.keyClick(form, QtCore.Qt.Key_Escape)
                settle(0.3)

        def ribbon_select_all():
            widget, text = click("FoamCAD_SelectAll")
            return widget is not None, text

        routes = (("the ribbon", ribbon_select_all, True), ("Edit > Select All", edit_select_all, False),
                  ("Ctrl+A in the 3D view", view_ctrl_a, True), ("Ctrl+A in the model tree", tree_ctrl_a, True))
        for route, run_route, reports in routes:
            with section("row 6b, %s" % route):
                if not active("row 6b Select All (%s) with a tool open" % route):
                    continue
                tab("Design")
                if len([o for o in doc.Objects if o.isDerivedFrom("Part::Feature")]) < 2:
                    other = doc.addObject("Part::Box", "Box6b")  # a body that is not the tool's target
                    other.Placement.Base = FoamApp.Vector(40, 0, 0)
                    doc.recompute()
                FoamGui.Selection.clearSelection()
                FoamGui.Selection.addSelection(box)
                settle(0.4)
                form, cutter = open_split()
                check("6b %s: fixture: Split Body is open on the box with its cutter empty" % route,
                      form_open(form) and cutter_text(cutter) == "")
                bodies = sorted(o.Name for o in doc.Objects if o.isDerivedFrom("Part::Feature"))
                reached, text = run_route()
                settle(1.0)  # the form checks the selection every 200 ms
                chosen = sorted({e.ObjectName for e in FoamGui.Selection.getSelectionEx()})
                # opened again for the larger selection
                form = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
                cutter = form.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_tool") if form is not None else None
                print("  6b %s: reached %s, bodies %r, selected %r, cutter %r, report %r" % (
                    route, reached, bodies, chosen, cutter_text(cutter),
                    text.strip()[-120:]), flush=True)
                check("6b %s: the route is there" % route, bool(reached))
                check("6b %s with Split open leaves every body selected (%d of %d)" % (
                    route, len(set(bodies) & set(chosen)), len(bodies)),
                    len(bodies) >= 2 and set(bodies) <= set(chosen))
                if reports:
                    check("6b %s: the selection is still what Select All reported (%d)" % (route, len(chosen)),
                          ("Selected %d object(s)" % len(chosen)) in text)
                held = cutter_text(cutter)
                close_split(form)
                check("6b %s: Esc closes the Split form" % route, not form_open(form))
                # Owner 2026-11-22: a larger selection opens the tool again on all of it. So the form reads as Split
                # started on these bodies does; until then this row asked for an empty cutter (BUG-2596, 2026-11-16).
                FoamGui.Selection.clearSelection()
                for name in bodies:
                    FoamGui.Selection.addSelection(doc.Name, name)
                settle(0.4)
                form, cutter = open_split()
                started = cutter_text(cutter)
                close_split(form)
                check("6b %s: the form opens on the selected bodies, as Split started on them (cutter %r, %r)" % (
                    route, held, started), bool(started) and held == started)

        # BUG-5039: with no tool open every route selects the model, not the scene nor the record of the region names
        for route, run_route, _reports in routes:
            with section("Select All, %s" % route):
                if not active("Select All (%s)" % route):
                    continue
                FoamGui.Selection.clearSelection()
                settle(0.4)
                run_route()
                bodies = {o.Name for o in doc.Objects if o.isDerivedFrom("Part::Feature")}
                chosen = {e.ObjectName for e in FoamGui.Selection.getSelectionEx()}
                check("Select All, %s: the bodies and nothing else are selected (%s, of %s)" % (
                    route, sorted(chosen), sorted(o.Name for o in doc.Objects)), len(bodies) >= 2 and chosen == bodies)

        # 6b sketch edit: the spec is the Sketcher's own select-all (Std_SelectAll -> the sketch's selectAll)
        with section("row 6b, sketch edit"):
            if active("row 6b Ctrl+A in sketch edit"):
                import Part
                sketch = doc.addObject("Sketcher::SketchObject", "Sketch6b")
                sketch.addGeometry(Part.LineSegment(FoamApp.Vector(0, 0, 0), FoamApp.Vector(10, 0, 0)), False)
                sketch.addGeometry(Part.LineSegment(FoamApp.Vector(10, 0, 0), FoamApp.Vector(10, 10, 0)), False)
                doc.recompute()
                FoamGui.Selection.clearSelection()
                FoamGui.ActiveDocument.setEdit(sketch.Name)
                settle(1.5)
                editing = FoamGui.ActiveDocument.getInEdit() is not None
                reached, text = view_ctrl_a()
                settle(0.5)
                subs = sorted(sub.split(".")[-1] for sel in FoamGui.Selection.getSelectionEx()
                              for sub in sel.SubElementNames)
                print("  6b sketch edit: editing %s, reached %s, selected %r, report %r" % (
                    editing, reached, subs, text.strip()[-120:]), flush=True)
                check("6b sketch edit: fixture: the sketch is in edit and the 3D view is there",
                      editing and bool(reached))
                check("6b Ctrl+A in sketch edit selects every element of the sketch (Edge1, Edge2 and their vertices)",
                      {"Edge1", "Edge2"} <= set(subs) and len([n for n in subs if n.startswith("Vertex")]) >= 3)
                check("6b Ctrl+A in sketch edit is the Sketcher's select-all, not FoamCAD's (no body selected whole)",
                      "Selected" not in text and all(sel.SubElementNames for sel in FoamGui.Selection.getSelectionEx()))
                FoamGui.ActiveDocument.resetEdit()
                settle(0.8)
                FoamGui.Selection.clearSelection()
                doc.removeObject(sketch.Name)
                doc.recompute()
                settle(0.4)

        # ---- row 13: Bounding Box -------------------------------------------------
        tab("Display")
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(box)
        FoamGui.runCommand("Std_SelBoundingBox", 0)  # known start: off
        FoamGui.SendMsgToActiveView("ViewFit")
        settle(1.0)
        widget = button("FoamCAD_BoundingBox")
        check("the Bounding Box button is the FoamCAD toggle", widget is not None and widget.isCheckable())
        off_pixels = snapshot()
        check("the preference starts off and the button reads unchecked",
              not pref() and widget is not None and not widget.isChecked())
        _, text = click("FoamCAD_BoundingBox")
        on_pixels = snapshot()
        check("first click: the box shows its bounding box (ViewObject.BoundingBox, as MCP view_overlay; BUG-3471)",
              box.ViewObject.BoundingBox is True)
        check("first click: the button shows checked", widget.isChecked())
        check("first click: viewport pixels change", on_pixels != off_pixels and bool(on_pixels))
        check("first click: report says 'Bounding Box: on'", "Bounding Box: on" in text)
        _, text = click("FoamCAD_BoundingBox")
        again = snapshot()
        check("second click: the box is hidden again and the preference stays off",
              box.ViewObject.BoundingBox is False and not pref())
        check("second click: the button shows unchecked", not widget.isChecked())
        check("second click: viewport pixels return to the off picture", again == off_pixels)
        FoamGui.Selection.clearSelection()
        settle(0.4)
        _, text = click("FoamCAD_BoundingBox")
        check("on with nothing selected says 'select an object to see its box'",
              "select an object to see its box" in text)
        click("FoamCAD_BoundingBox")  # leave it off
        check("left off", not pref() and box.ViewObject.BoundingBox is False)

        # ---- row 15: Report View -------------------------------------------------
        tab("Display")
        from Gui import panel
        panel.show_named_regions_panel()
        settle(0.8)
        report_button = button("ui:report-view")
        check("Report View tooltip says what it does and points to F1",
              report_button is not None and "Report" in report_button.toolTip()
              and "F1" in report_button.toolTip())
        check("Report View's F1 text names the Named Regions panel",
              "Report tab in the Named Regions panel" in f1_text("ui:report-view"))
        regions = window.findChild(QtWidgets.QDockWidget, "FoamCADNamedRegions")
        tabs = getattr(regions, "_foamcad_tabs", None)
        if tabs is not None:
            tabs.setCurrentIndex(1)
        if report_button is not None:
            report_button.click()
        settle(0.8)
        report_widget = getattr(regions, "_foamcad_report", None)
        check("Report View click makes the Report tab current",
              regions is not None and report_widget is not None and tabs.currentWidget() is report_widget)
        check("the Named Regions dock and the stock dock objectNames are kept",
              regions is not None and regions.objectName() == "FoamCADNamedRegions")
        # Force the tab missing: detach it and ask again.
        regions._foamcad_report = None
        before = len(report_text())
        result = panel.show_report_tab()
        settle(0.6)
        stock_text = report_text()[before:]
        print("  fallback result=%r report=%r" % (result, stock_text.strip()[-160:]), flush=True)
        check("with the tab missing the stock Report dock is shown",
              result is not None and result.isVisible())
        check("the fallback is said in the report", "showing the stock Report dock instead" in stock_text)
        regions._foamcad_report = report_widget

        # ---- row 51 (revised by A2-31): Feature Browser face, Model Workflow on the arrow ----
        tab("Design")
        workflow = button("FoamCAD_FeatureBrowser")
        check("the Mode & History button reads 'Feature Browser'",
              workflow is not None and workflow._foamcad_label == "Feature Browser")
        check("its tooltip says what it opens and points to F1",
              workflow is not None and "lists the features" in workflow.toolTip()
              and "F1" in workflow.toolTip())
        workflow_help = f1_text("FoamCAD_FeatureBrowser")
        check("its F1 text describes the arrow",
              all(w in workflow_help for w in ("Model Workflow", "Edit Stack", "Suppress")))
        if workflow is not None:
            workflow.click()
            settle(1.0)
            docks = [d for d in window.findChildren(QtWidgets.QDockWidget)
                     if d.isVisible() and d.objectName() == "FoamCADFeatureBrowser"]
            print("  feature browser docks: %s" % [d.windowTitle() for d in docks], flush=True)
            check("the click opens the Feature Browser dock", bool(docks))

        # ---- row 14: Dependency Graph ---------------------------------------------
        tab("Advanced")
        graph = button("FoamCAD_DependencyGraph")
        has_dot = shutil.which("dot") is not None
        print("  graphviz dot on PATH: %s" % has_dot, flush=True)
        check("the Dependency Graph button is the FoamCAD wrapper", graph is not None)
        from Gui import commands_display as display

        real_which = shutil.which
        if has_dot:  # this machine has Graphviz: simulate its absence for the missing case
            display.shutil.which = lambda *_a, **_k: None
            display._graphviz_cache.clear()
            nudge_commands()
        print("  after simulating: graphviz_available=%s isActive=%s button enabled=%s tip=%r"
              % (display.graphviz_available(), FoamGui.Command.get("FoamCAD_DependencyGraph").isActive(),
                 graph is not None and graph.isEnabled(), graph.toolTip()[-120:] if graph else ""),
              flush=True)
        if graph is not None:
            check("Dependency Graph is disabled without Graphviz", not graph.isEnabled())
            check("its tooltip says Graphviz is missing", "was not found" in graph.toolTip() and "Graphviz" in graph.toolTip())
            windows_before = len(window.findChildren(QtWidgets.QMdiSubWindow))
            before = len(report_text())
            display.DependencyGraph().Activated()  # runCommand refuses a disabled command; this is the shortcut path
            settle(0.8)
            text = report_text()[before:]
            check("running it anyway reports the missing Graphviz", "Graphviz 'dot' was not found" in text)
            check("and opens no new view",
                  len(window.findChildren(QtWidgets.QMdiSubWindow)) == windows_before)
        display.shutil.which = real_which
        display._graphviz_cache.clear()
        nudge_commands()
        if graph is not None and has_dot:
            check("Dependency Graph is enabled again with Graphviz present", graph.isEnabled())
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        FoamGui.runCommand("Std_SelBoundingBox", 0)
        FoamApp.closeDocument(doc.Name)
    print("STALE R6 BROKEN GUI: %d pass, %d fail, %d skipped (window not active; rerun)" % (passed, failed, skipped),
          flush=True)
    return 1 if failed else 0  # a skipped row asked for a rerun: gui_evidence makes the session INCONCLUSIVE


if __name__ in ("__main__", "stale_r6_broken_gui_check"):
    sys.exit(main())
