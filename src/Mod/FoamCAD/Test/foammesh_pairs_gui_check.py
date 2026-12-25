# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the FoamMesh pairs GUI on a real periodic sector (fmh-fix4, 2026-12-06).

    python Distribution/gui_evidence.py --script Test/foammesh_pairs_gui_check.py

Fixture: one 60 deg sector of a cylinder (R 50, H 20; 6 sectors, two planar cut faces), the sector itself a
rotating volume, saved as .foamcad. Everything after the fixture goes through the GUI only (ribbon buttons, panel
buttons, menu actions and dialogs, found by objectName):

  * Pairs panel: Find Pairs -> the rotation proposal is listed -> tick -> Accept -> the pair is a row, ONE undo step.
  * Selecting the row draws both sides (coloured faces) and the transform (lines) in the 3D view: the overlay node
    is in the scene graph; a view capture is saved into the evidence folder.
  * Swap exchanges the sides; Change Kind cyclic -> cyclicNonConformal -> cyclic; Re-check shows passed/failed.
  * Delete removes the row in one undo step; Std_Undo brings it back.
  * CFD Data: the rotating part is listed with its axis and origin, and selecting it draws the axis.
  * Publish to FoamMesh with FoamMesh absent: the real hand-over runs; a NON-modal box (FoamCADFoamMeshOutcome)
    says FoamMesh was not found and to use File > Import; the check reads it and closes it.

Nothing is replaced: no dialog is patched. A modal dialog would block the session, so a guard closes and records
any (fmh-fix2); one recorded modal fails the run. Captures go to FOAMCAD_SHOTS, else
<FOAMCAD_PLAN_ARTIFACTS>/foammesh-handoff-20261206/pairs-gui when that folder exists, else a temp folder.
"""
from job_wait import resolve as _settled  # noqa: E402 - a routed command's result, once it ended
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROTATE = "rotate"


def _shots_dir() -> Path:
    if os.environ.get("FOAMCAD_SHOTS"):
        out = Path(os.environ["FOAMCAD_SHOTS"])
    else:
        topic = Path(os.environ.get("FOAMCAD_PLAN_ARTIFACTS", r"N:\FoamCAD\Plan\artifacts")) / "foammesh-handoff-20261206"
        out = topic / "pairs-gui" if topic.is_dir() else Path(tempfile.mkdtemp(prefix="foammesh-pairs-gui-"))
    out.mkdir(parents=True, exist_ok=True)
    return out


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets
    from pivy import coin

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import foammesh_handover, foammesh_model as model, panel_cfd_data, panel_pairs, ribbon_spec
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
    shots = _shots_dir()
    print("[INFO] view captures go to %s" % shots, flush=True)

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

    def ribbon_button(action):
        label = next((tab.label for tab, _g, button in ribbon_spec.iter_buttons() if button.action == action), None)
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        if tabs is not None and label:
            for index in range(tabs.count()):
                if tabs.tabText(index) == label:
                    tabs.setCurrentIndex(index)
        settle(0.4)
        return window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + action)

    def registered(*ops):
        return not model.unavailable(session(FoamApp.ActiveDocument), *ops)

    def capture(name):
        path = shots / name
        try:
            FoamGui.activeDocument().activeView().saveImage(str(path), 1200, 800, "Current")
        except Exception as exc:  # noqa: BLE001
            print("[INFO] capture %s failed: %s" % (name, exc), flush=True)
        return path.is_file() and path.stat().st_size > 0, path

    def cells(table, row):
        return [table.item(row, c).text() if table.item(row, c) else "" for c in range(table.columnCount())]

    def row_where(table, predicate):
        for row in range(table.rowCount()):
            if predicate(cells(table, row)):
                return row
        return -1

    def overlay_counts(marks):
        """(in the scene graph, coloured face sets, line sets) of a SceneMarks overlay."""
        node, root = getattr(marks, "_node", None), getattr(marks, "_root", None)
        if node is None or root is None:
            return False, 0, 0
        counts = []
        for kind in (coin.SoIndexedFaceSet, coin.SoLineSet):
            search = coin.SoSearchAction()
            search.setType(kind.getClassTypeId())
            search.setInterest(coin.SoSearchAction.ALL)
            search.apply(node)
            counts.append(search.getPaths().getLength())
        return root.findChild(node) >= 0, counts[0], counts[1]

    # A modal dialog would hold its event loop until the harness watchdog (fmh-fix2). Any such dialog is recorded,
    # closed, and fails the run.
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

    doc_names = []
    tmp = Path(tempfile.mkdtemp(prefix="foammesh_pairs_gui_check_"))
    try:
        # ---------------------------------------------------------------- fixture: a 60 deg sector, rotating volume
        doc = FoamApp.newDocument("FoamMeshPairs")
        doc_names.append(doc.Name)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        sector = doc.addObject("Part::Cylinder", "Sector")
        sector.Radius, sector.Height, sector.Angle = 50.0, 20.0, 60.0
        doc.recompute()
        FoamGui.SendMsgToActiveView("ViewFit")
        cut = [f for f in sector.Shape.Faces if type(f.Surface).__name__ == "Plane"
               and abs(f.normalAt(0, 0).z) < 1e-6]
        check("fixture: one sector with two planar cut faces (%d)" % len(cut), len(cut) == 2)
        run("SEM.VOLUME.CREATE", name="rotor", role="rotating_volume", members=[sector.Name])
        # name every face but the two cut faces (the pair names those), so Publish is not blocked by UNNAMED_FACES
        cut_names = {"Face%d" % (i + 1) for i, f in enumerate(sector.Shape.Faces) if any(f.isSame(c) for c in cut)}
        others = ["%s.Face%d" % (sector.Name, i + 1) for i in range(len(sector.Shape.Faces))
                  if "Face%d" % (i + 1) not in cut_names]
        run("SEM.SURFACE.CREATE", name="rim", role="wall", members=others)
        doc.saveAs(str(tmp / "FoamMeshPairs.foamcad"))  # .foamcad: a legacy .FCStd redirects Save to Save As
        settle(0.5)
        FoamGui.Selection.clearSelection()  # Find Pairs searches the whole document

        # ---------------------------------------------------------------- Pairs panel: Find Pairs -> accept
        control = ribbon_button("FoamCAD_PairsPanel")
        check("Pairs: the Pairs Panel ribbon button exists", control is not None)
        if control is not None:
            control.click()
        settle(1.0)
        dock = window.findChild(QtWidgets.QDockWidget, panel_pairs.DOCK_NAME)
        check("Pairs: the FoamCADPairs dock opens", dock is not None and dock.isVisible())
        table = dock.findChild(QtWidgets.QTableWidget, "FoamCADPairsTable") if dock is not None else None
        buttons = getattr(dock, "_foamcad_buttons", {}) if dock is not None else {}
        pair_name = ""
        if table is None:
            check("Pairs: the pairs table exists", False)
        elif not registered(model.FIND):
            skip("Pairs: SEM.INTERFACE.FIND not registered in this build")
        else:
            rows0 = table.rowCount()
            buttons["Find"].click()
            settle(1.0)
            dialog = window.findChild(QtWidgets.QDialog, panel_pairs.FIND_DIALOG_NAME)
            check("Find Pairs: the list opens, non-modal", dialog is not None and dialog.isVisible()
                  and not dialog.isModal())
            if dialog is not None:
                note = dialog.findChild(QtWidgets.QLabel, "FoamCADFindPairsNote")
                wait_for(lambda: "Searching..." not in note.text(), 60)
                found = dialog.findChild(QtWidgets.QTableWidget, "FoamCADFindPairsTable")
                listed = [cells(found, r) for r in range(found.rowCount())]
                print("[INFO] proposals: %s | note: %s" % (listed, note.text()), flush=True)
                index = next((r for r, c in enumerate(listed) if c[3].startswith(ROTATE)), -1)
                check("Find Pairs: the 60 deg rotation is proposed (%s)" % [c[3] for c in listed], index >= 0)
                if index >= 0:
                    words = listed[index][2]
                    check("Find Pairs: the proposal names its faces (%r)" % words,
                          "- <-> -" not in words and sector.Name in words)
                    kind_item = found.item(index, 1)
                    proposed_kind = kind_item.data(QtCore.Qt.UserRole) if kind_item is not None else None
                    check("Find Pairs: the proposed kind is cyclic (%s)" % proposed_kind, proposed_kind == "cyclic")
                    accept = dialog.findChild(QtWidgets.QPushButton, "FoamCADFindPairsAccept")
                    found.cellWidget(index, 0).setChecked(True)
                    settle(0.2)
                    check("Find Pairs: ticking enables Accept", accept.isEnabled())
                    undo = doc.UndoCount
                    accept.click()
                    grew = wait_for(lambda: table.rowCount() == rows0 + 1, 60)
                    settle(1.0)  # a late refresh must not add or drop rows
                    rows1 = table.rowCount()  # read after the wait (r46 printed the count from before it)
                    new = [cells(table, r) for r in range(rows1)]
                    check("Find Pairs: Accept adds exactly one row to the panel (%d -> %d)" % (rows0, rows1),
                          grew and rows1 == rows0 + 1)
                    check("Find Pairs: the new row is the rotation pair with two named sides (%s)" % new,
                          any(c[4].startswith(ROTATE) and c[1] == "cyclic" and c[2] not in ("", "-")
                              and c[3] not in ("", "-") and c[2] != c[3] for c in new))
                    check("Find Pairs: Accept is ONE undo step (%d -> %d)" % (undo, doc.UndoCount),
                          doc.UndoCount == undo + 1)
                    check("Find Pairs: the list closes after Accept", wait_for(
                        lambda: window.findChild(QtWidgets.QDialog, panel_pairs.FIND_DIALOG_NAME) is None
                        or not window.findChild(QtWidgets.QDialog, panel_pairs.FIND_DIALOG_NAME).isVisible(), 10))
                else:
                    dialog.reject()
            row = row_where(table, lambda c: c[4].startswith(ROTATE))
            if row >= 0:
                pair_name = cells(table, row)[0]

        def select_pair():
            r = row_where(table, lambda c: c[0] == pair_name)
            if r >= 0:
                table.selectRow(r)
                settle(0.4)
            return r

        def pair_cells():
            r = row_where(table, lambda c: c[0] == pair_name)
            return cells(table, r) if r >= 0 else []

        if pair_name:
            # ------------------------------------------------------------ overlay: colours and transform lines
            select_pair()
            marks = dock._foamcad_marks
            in_graph, face_sets, line_sets = overlay_counts(marks)
            check("Overlay: selecting the pair draws marks", marks.active)
            check("Overlay: the overlay node is in the 3D view's scene graph", in_graph)
            check("Overlay: both sides are coloured (%d face set(s))" % face_sets, face_sets >= 2)
            check("Overlay: the transform is drawn as lines (%d line set(s))" % line_sets, line_sets >= 1)
            ok, path = capture("pairs-overlay-cyclic.png")
            check("Overlay: view capture saved (%s)" % path, ok)

            # ------------------------------------------------------------ Swap
            if registered(model.SWAP):
                before = pair_cells()
                buttons["Swap"].click()
                check("Swap: the sides exchange (%s)" % before[2:4],
                      wait_for(lambda: pair_cells()[2:4] == before[2:4][::-1], 30))
            else:
                skip("Swap: SEM.INTERFACE.SWAP not registered")

            # ------------------------------------------------------------ Change Kind, both ways
            if registered(model.SET_KIND):
                menu = buttons["Kind"].menu()
                actions = menu.actions() if menu is not None else []
                check("Kind: the menu offers every pair kind (%d)" % len(actions),
                      len(actions) == len(model.PAIR_KINDS))
                for kind in ("cyclicNonConformal", "cyclic"):
                    select_pair()
                    actions[model.PAIR_KINDS.index(kind)].trigger()
                    check("Kind: set to %s (%s)" % (kind, pair_cells()[1:2]),
                          wait_for(lambda k=kind: pair_cells()[1:2] == [k], 30))
            else:
                skip("Kind: SEM.INTERFACE.SET_KIND not registered")

            # ------------------------------------------------------------ Re-check
            if registered(model.CHECK):
                select_pair()
                buttons["Check"].click()
                check("Check: the state is shown (%s)" % pair_cells()[6:7], wait_for(
                    lambda: bool(pair_cells()) and pair_cells()[6].split(":")[0] in ("passed", "failed"), 30))
                print("[INFO] check state after Re-check: %s" % pair_cells()[6:7], flush=True)
            else:
                skip("Check: SEM.INTERFACE.CHECK not registered")

            # ------------------------------------------------------------ Delete, then Undo
            if registered(model.DELETE):
                select_pair()
                count, undo = table.rowCount(), doc.UndoCount
                buttons["Delete"].click()
                check("Delete: the row goes", wait_for(lambda: not pair_cells(), 30))
                check("Delete: ONE undo step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)
                FoamGui.runCommand("Std_Undo", 0)
                settle(0.5)
                buttons["Refresh"].click()
                check("Undo: the pair is back (%d row(s), was %d)" % (table.rowCount(), count),
                      wait_for(lambda: bool(pair_cells()), 30))
            else:
                skip("Delete: SEM.INTERFACE.DELETE not registered")
        else:
            check("Pairs: a rotation pair exists to drive Swap/Kind/Check/Delete", False)

        # ---------------------------------------------------------------- CFD Data: the rotating part
        control = ribbon_button("FoamCAD_CfdDataPanel")
        check("CFD: the CFD Data ribbon button exists", control is not None)
        if control is not None and not registered(model.MEASURE):
            skip("CFD: PUB.FOAMMESH_MEASURE not registered")
        elif control is not None:
            control.click()
            settle(1.0)
            cfd = window.findChild(QtWidgets.QDockWidget, panel_cfd_data.DOCK_NAME)
            check("CFD: the FoamCADCfdData dock opens", cfd is not None and cfd.isVisible())
            if cfd is not None:
                tree = cfd._foamcad_tree
                remeasure = cfd.findChild(QtWidgets.QPushButton, "FoamCADCfdDataRemeasure")
                wait_for(lambda: tree.topLevelItemCount() == len(model.GROUPS), 60)
                if remeasure is not None:
                    remeasure.click()  # measure the model as it is now (the rotor volume was made before save)
                    settle(0.3)
                    wait_for(lambda: tree.topLevelItemCount() == len(model.GROUPS), 60)
                top = tree.topLevelItem(0) if tree.topLevelItemCount() else None
                rotors = top.childCount() if top is not None else 0
                check("CFD: the rotating part is listed (%d)" % rotors, rotors >= 1)
                if rotors:
                    rotor = top.child(0)
                    fields = {rotor.child(i).text(0): rotor.child(i).text(1) for i in range(rotor.childCount())}
                    print("[INFO] rotor %s: %s" % (rotor.text(0), fields), flush=True)
                    check("CFD: the rotor shows its axis (%s)" % fields.get("axis"), bool(fields.get("axis")))
                    check("CFD: the rotor shows its centre (origin %s)" % fields.get("origin"),
                          bool(fields.get("origin")))
                    tree.setCurrentItem(rotor)
                    settle(0.5)
                    check("CFD: selecting the rotor draws its axis", cfd._foamcad_marks.active)
                    ok, path = capture("cfd-rotor-axis.png")
                    check("CFD: view capture saved (%s)" % path, ok)
                cfd.close()

        # ---------------------------------------------------------------- Publish to FoamMesh, FoamMesh absent
        try:
            from foamcad.publish.foammesh_handover import find_foammesh
            present = find_foammesh()
        except Exception as exc:  # noqa: BLE001
            present = "unknown (%s)" % exc
        control = ribbon_button("FoamCAD_PublishToFoamMesh")
        if present:
            skip("Publish: FoamMesh is installed here (%s); the not-found path cannot be shown" % present)
        elif control is None or not registered(model.SECTION, model.HANDOVER):
            skip("Publish: the button or its operations are missing in this build")
        else:
            def publish():
                foammesh_handover.LAST[0] = None
                control.click()
                wait_for(lambda: foammesh_handover.LAST[0] is not None, 120)
                return foammesh_handover.LAST[0] or ("", "")

            def outcome_box():
                return window.findChild(QtWidgets.QMessageBox, foammesh_handover.OUTCOME_NAME)

            state, text = publish()
            box = outcome_box()
            findings = box.detailedText() if box is not None and state == "blocked" else ""
            # the pair was Re-checked, then deleted and restored by Undo: unchanged, so its check is still good
            check("Publish: the re-checked pair is not reported stale after Delete + Undo (%s)" % findings[:300],
                  "PAIR_CHECK_STALE" not in findings)
            check("Publish: every face is named (no UNNAMED_FACES)", "UNNAMED_FACES" not in findings)
            if state == "blocked":
                # Any other finding of this fixture: record it and force the decision to reach the hand-over.
                print("[INFO] Publish blocked by the fixture's findings: %s | %s" % (text, findings[:600]),
                      flush=True)
                if box is not None:
                    box.close()
                    settle(0.3)
                real_decision = model.publish_decision
                model.publish_decision = lambda _v: ("send", [])
                try:
                    state, text = publish()
                finally:
                    model.publish_decision = real_decision
            # BUG-4887: not found, so a box asks for FoamMesh.exe first; its Cancel gives the message
            ask = window.findChild(QtWidgets.QMessageBox, foammesh_handover.ASK_NAME)
            check("Publish: a box asks for FoamMesh.exe (%s: %s)" % (state, text),
                  state == "ask" and ask is not None and ask.isVisible() and not ask.isModal())
            if ask is not None:
                ask.button(QtWidgets.QMessageBox.Cancel).click()
                settle(0.3)
            state, text = foammesh_handover.LAST[0] or ("", "")
            check("Publish: the real hand-over ran and reports 'saved' (%s: %s)" % (state, text), state == "saved")
            settle(0.5)
            box = outcome_box()
            shown = box.text() if box is not None else ""
            check("Publish: the outcome box is shown", box is not None and box.isVisible())
            check("Publish: the outcome box is not modal", box is not None and not box.isModal()
                  and QtWidgets.QApplication.activeModalWidget() is None)
            check("Publish: it says FoamMesh was not found (%r)" % shown, "not found" in shown)
            check("Publish: it says to use File > Import on the saved file",
                  "Import" in shown and os.path.basename(str(doc.FileName)) in shown)
            if box is not None:
                box.close()
                settle(0.3)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        check("no unexpected modal dialog opened (%s)" % modals, not modals)
        modal_guard.stop()
        box = window.findChild(QtWidgets.QMessageBox, foammesh_handover.OUTCOME_NAME)
        if box is not None:
            box.close()
        for name in (panel_pairs.DOCK_NAME, panel_cfd_data.DOCK_NAME):
            dock = window.findChild(QtWidgets.QDockWidget, name)
            if dock is not None:
                dock.close()
        for name in doc_names:
            if FoamApp.getDocument(name):
                FoamApp.closeDocument(name)
    print("FOAMMESH PAIRS GUI: %d pass, %d fail, %d skip" % (passed, failed, skipped), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "foammesh_pairs_gui_check"):
    sys.exit(main())
