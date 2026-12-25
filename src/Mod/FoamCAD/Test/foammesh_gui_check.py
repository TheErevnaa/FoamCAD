# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the FoamMesh hand-off GUI (lane C: F8, F12, F13, F14, F24; 2026-12-06).

    python Distribution/gui_evidence.py --script Test/foammesh_gui_check.py

Every control is the real one (ribbon buttons by objectName, panel buttons by objectName). Dialogs are answered by
replacing ``foammesh_handover.show_message`` and ``interface_report_panel.confirm_pairs``; what they were asked is
recorded and checked. ``PUB.FOAMMESH_HANDOVER`` would start FoamMesh.exe, so the hand-over step is intercepted and
only its path is checked, unless FOAMCAD_CHECK_LAUNCH_FOAMMESH=1 is set. The last F8 step runs the real hand-over against a
stub FoamMesh.exe (Test/foammesh_stub.py) first on PATH and checks the stub started with ``--import <saved>``.

An operation lanes A/B have not registered yet must leave its control disabled with a tooltip naming it; such a
step is checked for exactly that and its behaviour is reported as SKIP (counted, never as a pass).

  * F8   Publish to FoamMesh: the button carries FoamMesh's icon; a blocking finding shows the findings, hands
         nothing over and does not save (FC-5); a clean model is saved, then handed over with the saved path.
  * F14  Pairs panel: one row per pair with seven columns; selecting a row draws the two sides and the transform;
         Re-check / Swap act on the row; Find Pairs opens a list with unticked boxes and Accept disabled.
  * F12  Interface Report: Create Pair / Create All Pairs gate on SEM.INTERFACE.FROM_REPORT and the row kind.
  * F13  Create Interface: the Find Partner button is in the form.
  * F24  CFD Data: the tree has the five groups; Re-measure refills it; a row draws marks in the 3D view.
"""
from job_wait import resolve as _settled  # noqa: E402 - a routed command's result, once it ended
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import foammesh_handover, foammesh_model as model, interface_report_panel, ribbon_spec
    from Gui import panel_cfd_data, panel_pairs
    from Gui.commands import invoke, session

    passed = failed = skipped = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def skip(label):
        nonlocal skipped
        skipped += 1
        print("[SKIP] %s" % label, flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def wait_for(predicate, seconds=20.0):
        end = time.time() + seconds
        while time.time() < end:
            if predicate():
                return True
            settle(0.1)
        return bool(predicate())

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not (result.succeeded or result.needs_review):
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    def tab_of(action):
        for tab, _group, button in ribbon_spec.iter_buttons():
            if button.action == action:
                return tab.label
        return None

    def ribbon_button(action):
        label = tab_of(action)
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        if tabs is not None and label:
            for index in range(tabs.count()):
                if tabs.tabText(index) == label:
                    tabs.setCurrentIndex(index)
        settle(0.4)
        return window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + action)

    def registered(*ops):
        return not model.unavailable(session(FoamApp.ActiveDocument), *ops)

    def gated(control, ops, label):
        """A control whose operation is missing: disabled and its tooltip names the operation."""
        missing = [op for op in ops if model.unavailable(session(FoamApp.ActiveDocument), op)]
        tip = control.toolTip() if control is not None else ""
        check("%s is disabled while %s is not registered (tooltip %r)" % (label, missing[0], tip[-120:]),
              control is not None and not control.isEnabled() and missing[0] in tip)
        skip("%s behaviour: %s not registered in this build" % (label, ", ".join(missing)))

    # A modal dialog the check did not replace would hold its event loop until the harness watchdog (r43: the
    # legacy-.FCStd "Save under a new name" question). Any such dialog is recorded, closed, and fails the run.
    modals = []

    def close_modal():
        widget = QtWidgets.QApplication.activeModalWidget()
        if widget is None:
            return
        texts = [label.text() for label in widget.findChildren(QtWidgets.QLabel) if label.text()]
        modals.append("%s: %s" % (widget.windowTitle(), " | ".join(texts)[:200]))
        print("[INFO] closed an unexpected modal dialog: %s" % modals[-1], flush=True)
        if isinstance(widget, QtWidgets.QDialog):
            widget.reject()
        else:
            widget.close()

    modal_guard = QtCore.QTimer()
    modal_guard.setInterval(500)
    modal_guard.timeout.connect(close_modal)
    modal_guard.start()

    shown = []
    real_show = foammesh_handover.show_message
    foammesh_handover.show_message = lambda kind, text, detail="": shown.append((kind, text, detail))
    confirms = []
    real_confirm = interface_report_panel.confirm_pairs
    interface_report_panel.confirm_pairs = lambda text, detail: confirms.append((text, detail)) or True
    handed = []
    real_handover = foammesh_handover._handover
    if os.environ.get("FOAMCAD_CHECK_LAUNCH_FOAMMESH") != "1":
        foammesh_handover._handover = lambda path, warnings: (
            handed.append(path), foammesh_handover._finish("sent", "info", "intercepted: " + path))

    doc_names = []
    tmp = Path(tempfile.mkdtemp(prefix="foammesh_gui_check_"))
    try:
        # ---------------------------------------------------------------- fixture: two touching boxes, one pair
        doc = FoamApp.newDocument("FoamMeshGui")
        doc_names.append(doc.Name)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        a = doc.addObject("Part::Box", "BoxA")
        b = doc.addObject("Part::Box", "BoxB")
        b.Placement.Base = FoamApp.Vector(10, 0, 0)
        doc.recompute()
        FoamGui.SendMsgToActiveView("ViewFit")
        run("SEM.SURFACE.CREATE", name="a right", role="wall", members=["%s.Face2" % a.Name])
        run("SEM.SURFACE.CREATE", name="b left", role="wall", members=["%s.Face1" % b.Name])
        facade = session(doc)
        rows = {row["display_name"]: row for row in facade.named_regions()}
        run("SEM.INTERFACE.CREATE", side_a=rows["a right"]["sem_id"], side_b=rows["b left"]["sem_id"],
            name="ab pair", kind="interface")
        doc.saveAs(str(tmp / "FoamMeshGui.foamcad"))  # FoamCAD's format: a legacy .FCStd redirects Save to Save As
        settle(0.5)

        # ---------------------------------------------------------------- F8 Publish to FoamMesh
        control = ribbon_button("FoamCAD_PublishToFoamMesh")
        check("F8: the Publish to FoamMesh ribbon button exists", control is not None)
        check("F8: it shows FoamMesh's icon (not empty)", control is not None and not control.icon().isNull())
        if control is not None and not registered(model.SECTION, model.HANDOVER):
            gated(control, (model.SECTION, model.HANDOVER), "F8: Publish to FoamMesh")
        elif control is not None:
            doc.getObject(a.Name).Length = 10.0  # a change: the button must save it first
            doc.recompute()
            shown.clear()
            foammesh_handover.LAST[0] = None
            control.click()
            check("F8: an outcome is reported", wait_for(lambda: foammesh_handover.LAST[0] is not None, 60))
            gui_doc = FoamGui.getDocument(doc.Name)
            state, text = foammesh_handover.LAST[0] or ("", "")
            if state == "blocked":  # FC-5: a blocked Publish leaves the file on disk as it was
                check("F8: a blocked Publish does not save (modified)", getattr(gui_doc, "Modified", False))
            else:
                check("F8: the document was saved first (not modified)", not getattr(gui_doc, "Modified", True))
            check("F8: the outcome is blocked, sent or saved (%s: %s)" % (state, text),
                  state in ("blocked", "sent", "saved"))
            check("F8: one message was shown (%s)" % shown, len(shown) == 1)
            if state == "blocked":
                check("F8: a block hands nothing over", not handed)
            else:
                check("F8: the hand-over got the saved path (%s)" % handed,
                      handed == [str(doc.FileName)] or os.environ.get("FOAMCAD_CHECK_LAUNCH_FOAMMESH") == "1")

            # A blocking finding (forced) stops before the hand-over and before any save.
            real_decision = model.publish_decision
            model.publish_decision = lambda _v: ("block", ["PAIR_STALE: forced by the check (ifc)"])
            try:
                handed.clear()
                shown.clear()
                foammesh_handover.LAST[0] = None
                control.click()
                wait_for(lambda: foammesh_handover.LAST[0] is not None, 60)
                state, text = foammesh_handover.LAST[0] or ("", "")
                check("F8: a blocking finding blocks (%s)" % state, state == "blocked")
                check("F8: and nothing is handed over", not handed)
                check("F8: the finding is in the message detail",
                      bool(shown) and "PAIR_STALE" in shown[-1][2])
            finally:
                model.publish_decision = real_decision

            # The hand-over itself from the button, with a stub FoamMesh.exe first on PATH (mcp-live-fix1, r49: the
            # scheduler routed PUB.FOAMMESH_HANDOVER to a headless worker with no launcher, so it said launched:false
            # and FoamMesh never started). The real _handover runs; the Qt launcher is wrapped to record its call.
            from _interpreter import python_interpreter
            from foammesh_stub import make_stub, read_record
            from foamcad.publish import foammesh_handover as app_handover
            from foamcad.sched.scheduler import GUI_PROCESS
            check("F8: PUB.FOAMMESH_HANDOVER runs in the GUI process (pinned)", model.HANDOVER in GUI_PROCESS)
            record = tmp / "foammesh-stub-record.json"
            stub = make_stub(tmp / "stubbin", python_interpreter(), record)
            original = app_handover.LAUNCHER
            launcher_name = "%s.%s" % (getattr(original, "__module__", ""), getattr(original, "__qualname__", ""))
            check("F8: the registered launcher is the GUI's Qt start_detached (%s)" % launcher_name,
                  launcher_name.endswith("foammesh_handover.start_detached") and not launcher_name.startswith("foamcad."))
            calls = []

            def recorder(args, cwd):
                calls.append((list(args), cwd))
                return original(args, cwd)

            kept_path = os.environ.get("PATH", "")
            os.environ["PATH"] = str(stub.parent) + os.pathsep + kept_path  # test-hygiene-ok: restored below
            app_handover.LAUNCHER = recorder
            kept_handover, foammesh_handover._handover = foammesh_handover._handover, real_handover
            model.publish_decision = lambda _v: ("send", [])  # i18n-ok: decision token; the fixture's findings vary
            try:
                found = app_handover.find_foammesh()
                check("F8: find_foammesh finds the stub (%s)" % found,
                      bool(found) and os.path.normcase(found) == os.path.normcase(str(stub)))
                shown.clear()
                foammesh_handover.LAST[0] = None
                control.click()
                wait_for(lambda: foammesh_handover.LAST[0] is not None, 60)
                state, text = foammesh_handover.LAST[0] or ("", "")
                saved = os.path.abspath(str(doc.FileName))
                check("F8: the button reports sent (%s: %s)" % (state, text), state == "sent")
                check("F8: the Qt launcher was called once with FoamMesh.exe --import <saved> (%s)" % calls,
                      len(calls) == 1 and calls[0][0][1:] == ["--import", saved])
                ran = read_record(record, 30, pump=lambda: settle(0.25))
                check("F8: the stub FoamMesh.exe ran with --import <saved> (%s)" % ran.get("argv"),
                      (ran.get("argv") or [])[-2:] == ["--import", saved])
                check("F8: the stub ran as its own process", ran.get("pid") not in (None, os.getpid()))
            finally:
                model.publish_decision = real_decision
                foammesh_handover._handover = kept_handover
                app_handover.LAUNCHER = original
                os.environ["PATH"] = kept_path  # test-hygiene-ok: puts back the PATH changed above

        # ---------------------------------------------------------------- F14 pairs panel
        control = ribbon_button("FoamCAD_PairsPanel")
        check("F14: the Pairs Panel ribbon button exists", control is not None)
        if control is not None:
            control.click()
        settle(1.0)
        dock = window.findChild(QtWidgets.QDockWidget, panel_pairs.DOCK_NAME)
        check("F14: the pairs dock opens", dock is not None and dock.isVisible())
        if dock is not None:
            table = dock.findChild(QtWidgets.QTableWidget, "FoamCADPairsTable")
            check("F14: seven columns", table is not None and table.columnCount() == len(model.COLUMNS))
            check("F14: the pair is listed (%d row(s))" % (table.rowCount() if table else -1),
                  table is not None and table.rowCount() >= 1)
            if table is not None and table.rowCount():
                table.selectRow(0)
                settle(0.5)
                check("F14: selecting a row draws its sides in the 3D view", dock._foamcad_marks.active)
                names = [table.item(0, c).text() if table.item(0, c) else "" for c in range(table.columnCount())]
                check("F14: the row names both sides (%s)" % names, "a right" in names and "b left" in names)
                for key, op in (("Check", model.CHECK), ("Swap", model.SWAP)):
                    button = dock.findChild(QtWidgets.QPushButton, "FoamCADPairs" + key)
                    if not registered(op):
                        gated(button, (op,), "F14: " + key)
                        continue
                    check("F14: %s is enabled with a row selected" % key, button is not None and button.isEnabled())
                    before = list(names)
                    button.click()
                    settle(2.0)
                    table.selectRow(0)
                    after = [table.item(0, c).text() if table.item(0, c) else "" for c in range(table.columnCount())]
                    if key == "Swap":
                        check("F14: Swap exchanges the sides (%s -> %s)" % (before[2:4], after[2:4]),
                              after[2:4] == before[2:4][::-1])
                    else:
                        check("F14: Re-check fills the check column (%s)" % after[6], after[6] != "not checked")
                    names = after
            find = dock.findChild(QtWidgets.QPushButton, "FoamCADPairsFind")
            if not registered(model.FIND):
                gated(find, (model.FIND,), "F14: Find Pairs")
            elif find is not None:
                find.click()
                settle(1.5)
                dialog = window.findChild(QtWidgets.QDialog, panel_pairs.FIND_DIALOG_NAME)
                check("F14: Find Pairs opens its list", dialog is not None and dialog.isVisible())
                if dialog is not None:
                    wait_for(lambda: "Searching..." not in dialog.findChild(QtWidgets.QLabel,
                                                                           "FoamCADFindPairsNote").text(), 30)
                    accept = dialog.findChild(QtWidgets.QPushButton, "FoamCADFindPairsAccept")
                    boxes = dialog.findChildren(QtWidgets.QCheckBox)
                    check("F14: proposals start unticked and Accept disabled",
                          not any(box.isChecked() for box in boxes) and accept is not None and not accept.isEnabled())
                    dialog.reject()
                    settle(0.3)

        # ---------------------------------------------------------------- F12 interface report
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, a.Name)
        FoamGui.Selection.addSelection(doc.Name, b.Name)
        FoamGui.runCommand("FoamCAD_InterfaceReport")
        settle(1.0)
        options = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        panel = getattr(options, "_foamcad_interface_panel", None)
        check("F12: the Interface Report opens", panel is not None)
        if panel is not None:
            wait_for(lambda: bool(panel.rows), 30)
            one = options.findChild(QtWidgets.QPushButton, "FoamCADInterfaceCreatePair")
            every = options.findChild(QtWidgets.QPushButton, "FoamCADInterfaceCreateAll")
            check("F12: Create Pair and Create All Pairs are in the report", one is not None and every is not None)
            if one is not None and not registered(model.FROM_REPORT):
                gated(one, (model.FROM_REPORT,), "F12: Create Pair")
            elif one is not None:
                pairable = model.report_rows_for(panel.rows)
                check("F12: Create All Pairs is enabled exactly when a row is pairable (%d)" % len(pairable),
                      every.isEnabled() == bool(pairable))
                if pairable:
                    before = len(panel_pairs.current_rows())
                    every.click()
                    wait_for(lambda: confirms, 30)
                    settle(2.0)
                    check("F12: the proposals were confirmed once (%d)" % len(confirms), len(confirms) == 1)
                    check("F12: the pairs list grew or the existing pair was reported",
                          len(panel_pairs.current_rows()) >= before)
            try:
                from Gui.options_host import _dispose_existing
                _dispose_existing()
            except Exception:  # noqa: BLE001
                pass
            settle(0.3)

        # ---------------------------------------------------------------- F13 find partner
        FoamGui.Selection.clearSelection()
        FoamGui.runCommand("FoamCAD_CreateInterface")
        settle(1.0)
        options = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        partner = options.findChild(QtWidgets.QPushButton, "FoamCADCreateInterfaceFindPartner") if options else None
        check("F13: Create Interface has a Find Partner button", partner is not None)
        kinds = options._foamcad_fields.get("kind") if options is not None else None
        check("F13: the form keeps its kind list", kinds is not None)
        if partner is not None and not partner.isEnabled():
            check("F13: a disabled Find Partner says why (%r)" % partner.toolTip()[-100:],
                  "not available" in partner.toolTip())
            skip("F13 behaviour: the transform-match selection is not in this build")
        elif partner is not None:
            FoamGui.Selection.addSelection(doc.Name, a.Name, "Face2")
            partner.click()
            settle(2.0)
            status = options._foamcad_status.text()
            check("F13: Find Partner reports a partner or why not (%r)" % status, bool(status))
        try:
            from Gui.options_host import _dispose_existing
            _dispose_existing()
        except Exception:  # noqa: BLE001
            pass

        # ---------------------------------------------------------------- F24 CFD data
        control = ribbon_button("FoamCAD_CfdDataPanel")
        check("F24: the CFD Data ribbon button exists", control is not None)
        if control is not None and not registered(model.MEASURE):
            gated(control, (model.MEASURE,), "F24: CFD Data")
        elif control is not None:
            control.click()
            settle(1.0)
            cfd = window.findChild(QtWidgets.QDockWidget, panel_cfd_data.DOCK_NAME)
            check("F24: the CFD data dock opens", cfd is not None and cfd.isVisible())
            if cfd is not None:
                tree = cfd._foamcad_tree
                wait_for(lambda: tree.topLevelItemCount() == len(model.GROUPS), 60)
                groups = [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())]
                check("F24: the five groups are listed (%s)" % groups, len(groups) == len(model.GROUPS))
                remeasure = cfd.findChild(QtWidgets.QPushButton, "FoamCADCfdDataRemeasure")
                if remeasure is not None:
                    remeasure.click()
                    check("F24: Re-measure refills the tree",
                          wait_for(lambda: tree.topLevelItemCount() == len(model.GROUPS), 60))
                drawn = False
                for i in range(tree.topLevelItemCount()):
                    top = tree.topLevelItem(i)
                    for j in range(top.childCount()):
                        tree.setCurrentItem(top.child(j))
                        settle(0.2)
                        drawn = drawn or cfd._foamcad_marks.active
                if any(tree.topLevelItem(i).childCount() for i in range(tree.topLevelItemCount())):
                    check("F24: selecting a row draws it in the 3D view", drawn)
                else:
                    skip("F24 3D marks: the measurement of this fixture has no rows")
    except Exception as exc:  # noqa: BLE001 - the record names it
        traceback.print_exc()
        check("GUI fixture completes without exception (%s)" % exc, False)
    finally:
        check("no unexpected modal dialog opened (%s)" % modals, not modals)
        modal_guard.stop()
        foammesh_handover.show_message = real_show
        foammesh_handover._handover = real_handover
        interface_report_panel.confirm_pairs = real_confirm
        for name in (panel_pairs.DOCK_NAME, panel_cfd_data.DOCK_NAME):
            dock = window.findChild(QtWidgets.QDockWidget, name)
            if dock is not None:
                dock.close()
        for name in doc_names:
            if FoamApp.getDocument(name):
                FoamApp.closeDocument(name)
    print("FOAMMESH GUI: %d pass, %d fail, %d skip" % (passed, failed, skipped), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "foammesh_gui_check"):
    sys.exit(main())
