# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: fix round 5 ribbon bugs (BUG-358..361).

    python Distribution/gui_evidence.py --script Test/ribbon_r5_gui_check.py

358  the FoamCAD preferences group has an icon (no "Cannot find icon" line)
359  Publish: one honest button that opens the dock on its controls; Ingest and
     Handoff gone from ribbon and dock; the Regions usage column removed
360  every disabled ribbon control and dropdown entry says what enables it
361  New Sketch reads enabled promptly after a document is created
"""
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.6):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    def tab(label):
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        for index in range(tabs.count()):
            if tabs.tabText(index) == label:
                tabs.setCurrentIndex(index)
        settle(0.4)

    def button(action):
        return window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + action.replace(":", "_"))

    def report_text():
        view = window.findChild(QtWidgets.QTextEdit, "Report view")
        return view.toPlainText() if view is not None else ""

    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    settle(1.0)

    # ---- BUG-358: preferences icon -----------------------------------------
    icon = FoamGui.getIcon("preferences-foamcad")
    check("the 'preferences-foamcad' icon resolves", icon is not None and not icon.isNull())
    before = report_text().count("preferences-foamcad")

    def close_dialog():
        modal = app.activeModalWidget()
        if modal is None:
            QtCore.QTimer.singleShot(100, close_dialog)
        else:
            modal.reject()

    QtCore.QTimer.singleShot(300, close_dialog)
    try:
        FoamGui.showPreferences("FoamCAD")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    settle(0.5)
    after = report_text().count("preferences-foamcad")
    check("opening FoamCAD Options adds no 'preferences-foamcad' warning to the report "
          "(%d -> %d)" % (before, after), after == before)

    # ---- BUG-360: disabled controls give a reason (no document: many are off)
    tab("Sketch")
    tab("Assembly")
    tab("Display")
    settle(1.0)
    disabled_buttons = [b for b in window.findChildren(QtWidgets.QToolButton)
                        if getattr(b, "_foamcad_action_name", "")
                        and not b._foamcad_action_name.startswith(("ui:", "wb:"))
                        and not b.isEnabled()]
    silent = [b._foamcad_action_name for b in disabled_buttons
              if "not available" not in b.toolTip() and "Unavailable" not in b.toolTip()
              and "Open a document" not in b.toolTip()  # draw styles: their own reason
              and "first" not in b.toolTip() and "open a document" not in b.toolTip().lower()]
    print("  disabled buttons: %d; without a hint: %s" % (len(disabled_buttons), silent), flush=True)
    check("every disabled ribbon button carries a reason (%d disabled)" % len(disabled_buttons),
          disabled_buttons and not silent)
    menu_actions = [a for a in window.findChildren(QtGui.QAction)
                    if a.objectName().startswith("FoamCADRibbonMenu_")
                    and not getattr(a, "_foamcad_action_name", "").startswith(("ui:", "wb:"))]
    disabled_entries = [a for a in menu_actions if not a.isEnabled()]
    silent_entries = [a.objectName() for a in disabled_entries
                      if "not available" not in a.toolTip() and "Unavailable" not in a.toolTip()
                      and "first" not in a.toolTip()]
    print("  disabled dropdown entries: %d; without a hint: %s" % (len(disabled_entries), silent_entries),
          flush=True)
    check("every disabled dropdown entry carries a reason (%d disabled)" % len(disabled_entries),
          disabled_entries and not silent_entries)
    menus = [b._foamcad_menu for b in window.findChildren(QtWidgets.QToolButton)
             if getattr(b, "_foamcad_menu", None) is not None]
    check("ribbon dropdowns show their tooltips (%d menus)" % len(menus),
          menus and all(m.toolTipsVisible() for m in menus))

    # ---- R6: a disabled control says what enables it (STALE-TOOLS section 6) ----
    reason_doc = FoamApp.newDocument("R6Reason")
    FoamApp.setActiveDocument(reason_doc.Name)
    tab("Sketch")
    tab("Display")
    settle(1.0)

    def disabled_tips(name):
        found = [(b.toolTip(), b.isEnabled()) for b in window.findChildren(QtWidgets.QToolButton)
                 if getattr(b, "_foamcad_action_name", "") == name]
        found += [(a.toolTip(), a.isEnabled()) for a in window.findChildren(QtGui.QAction)
                  if getattr(a, "_foamcad_action_name", "") == name]
        return [tip for tip, enabled in found if not enabled]

    for name, wanted in (("Sketcher_CreateCircle", "enter sketch edit first"),
                         ("Std_RandomColor", "select a body first")):
        tips = disabled_tips(name)
        print("  %s disabled tips: %s" % (name, tips), flush=True)
        check("%s is disabled with a document open and nothing selected, and says '%s'"
              % (name, wanted), bool(tips) and all(wanted in tip for tip in tips))
    FoamApp.closeDocument(reason_doc.Name)
    settle(0.5)

    # ---- BUG-361: New Sketch right after a document is created -----------------
    tab("Sketch")
    sketch = button("FoamCAD_CreateSketch")
    check("New Sketch is disabled with no document", sketch is not None and not sketch.isEnabled())
    from Gui import ribbon

    def latency(rounds, tag):
        worst = 0.0
        for round_ in range(rounds):
            document = FoamApp.newDocument("R5Refresh%s%d" % (tag, round_))
            # From the moment the document exists (creating its 3D view is
            # FoamCAD's own cost and is not what the ribbon refresh controls).
            started = time.time()
            active = FoamGui.Command.get("FoamCAD_CreateSketch").isActive()
            while not sketch.isEnabled() and time.time() - started < 3.0:
                app.processEvents()
                time.sleep(0.005)
            waited = time.time() - started
            worst = max(worst, waited)
            print("  %s round %d: command active=%s; New Sketch button enabled %.0f ms after "
                  "the document exists" % (tag, round_, active, waited * 1000), flush=True)
            FoamApp.closeDocument(document.Name)
            settle(1.0)
        return worst

    # Baseline: the signal refresh detached, i.e. the 350 ms timer alone (the
    # behaviour before BUG-361). Reported, not asserted.
    trigger = ribbon._REFRESH_TRIGGER[0]
    check("the refresh signal trigger is installed", trigger is not None)
    if trigger is not None:
        FoamGui.removeDocumentObserver(trigger)
        FoamGui.Selection.removeObserver(trigger)
        baseline = latency(3, "timer-only")
        print("  BASELINE (timer only) worst: %.0f ms" % (baseline * 1000), flush=True)
        FoamGui.addDocumentObserver(trigger)
        FoamGui.Selection.addObserver(trigger)
    worst = latency(3, "signals")
    check("New Sketch is enabled within 400 ms of document creation (worst %.0f ms)" % (worst * 1000),
          worst <= 0.4)

    # ---- BUG-359: publish labels and dock ----------------------------------
    document = FoamApp.newDocument("R5Publish")
    settle(0.8)
    tab("Publish")
    publish = button("FoamCAD_PublishPackage")
    check("Publish tab button reads 'Validate & Export Package...'",
          publish is not None and publish._foamcad_label == "Validate & Export Package...")
    check("the old FoamMesh publish button is gone", button("FoamCAD_PublishFoamMesh") is None)
    check("Ingest Mesh Mapping is gone", button("FoamCAD_IngestMapping") is None)
    check("FoamFlow Handoff is gone", button("FoamCAD_GenerateHandoff") is None)
    check("File > Publish carries no second package button",
          len(window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_PublishPackage")) == 1)
    if publish is not None:
        publish.click()
        settle(1.0)
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADValidatePublish")
        check("the button opens the Validate and Publish dock", dock is not None and dock.isVisible())
        if dock is not None:
            # W7-R-H-003: the button validates first (routed, so the answer
            # comes later) and then leaves the cursor on what is missing. An
            # empty document never passes the gate, so Publish stays disabled
            # and the cursor goes to the package directory (empty or not).
            target = dock._foamcad_directory
            end = time.time() + 20.0
            while time.time() < end and not dock._foamcad_gate.text().strip():
                settle(0.1)
            settle(0.5)
            directory = target.text().strip()
            check("the gate answered and blocks the empty model (gate %r, status %r, Publish enabled %s)"
                  % (dock._foamcad_gate.text()[:80], dock._foamcad_status.text()[:120],
                     dock._foamcad_publish.isEnabled()),
                  bool(dock._foamcad_gate.text().strip()) and not dock._foamcad_publish.isEnabled())
            if not directory:
                check("with no directory the status says to choose one (%r)" % dock._foamcad_status.text(),
                      "choose a package directory" in dock._foamcad_status.text())
            # The window's own focus widget: QApplication.focusWidget() is None
            # whenever another application's window is in front.
            focus = target.window().focusWidget()
            check("focus lands on the package directory field (directory %r; window focus: %s, app focus: %s)"
                  % (directory, type(focus).__name__, type(app.focusWidget()).__name__),
                  focus is target or target.hasFocus())
            if not (focus is target or target.hasFocus()):
                from Gui import toolmode
                print("  activation trace (BUG-3115 keeper): %s" % toolmode.ACTIVATION_TRACE[-8:], flush=True)
            labels = [b.text() for b in dock.findChildren(QtWidgets.QPushButton)]
            check("the dock's own button is 'Publish Package' (%s)" % labels, "Publish Package" in labels)
            check("the dock has no Ingest mapping / Generate handoff buttons (%s)" % labels,
                  not any(t in labels for t in ("Ingest mapping...", "Generate handoff")))
    from Gui import panel
    panel.show_named_regions_panel()
    settle(0.8)
    table = window.findChild(QtWidgets.QTableWidget, "FoamCADNamedRegionsSurfaces")
    if table is not None:
        check("Regions panel has no usage column (%d columns)" % table.columnCount(),
              table.columnCount() == 8 and not any(
                  "usage" in (table.horizontalHeaderItem(c).text().lower()) for c in range(table.columnCount())))
    else:
        print("  Regions panel not found; column check skipped", flush=True)
        check("Regions panel opens for the column check", False)
    FoamApp.closeDocument(document.Name)

    # ---- spec cleanups present in the live ribbon ------------------------------
    gone = ("Assembly_CreateJointFixed", "Assembly_SolveAssembly", "Assembly_CreateAssembly",
            "Assembly_Insert", "Assembly_CreateView", "Mesh_Evaluation", "Std_TreeViewActions",
            "Std_Measure", "Std_ToggleVisibility", "ui:sketch-mode", "ui:validate-geometry")
    check("hidden and duplicate controls are not in the ribbon (%s)"
          % [n for n in gone if button(n) is not None], all(button(n) is None for n in gone))

    print("RIBBON R5 GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "ribbon_r5_gui_check"):
    sys.exit(main())
