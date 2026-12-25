# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the CLAUDE.md section 5 matrix, one row per ribbon command (R5-T6).

    FOAMCAD_S5_CHUNK=0/12 python Distribution/gui_evidence.py --script Test/section5_matrix_gui_check.py --timeout 900

Budget (BUG-3041): a full unchunked run measured 705 s on 2026-11-22; it stops at the session watchdog and leaves
the remaining actions for the next run, so it is long, not hung.

The command list is read from ``Gui.ribbon_spec.iter_buttons`` when the check runs (split-button menu entries
included, one row per distinct action), so a command another agent adds to the ribbon is in the matrix the next
time it runs. ``FOAMCAD_S5_CHUNK=k/n`` takes every n-th action starting at k, so a GUI session stays short.

Each FoamCAD command is driven the way a user does it: a fresh fixture document (a box, a cylinder, a sketch,
a PartDesign body), a real selection (a face, then a body, an edge, a sketch, two bodies, the body feature, and
finally nothing, taking the first that engages the command), and a click on the ribbon button. What happened is
classified as `panel` (the Options card opened), `dock` (another dock opened), `dialog` (a file/text/question
dialog, answered Cancel), `immediate` (the model changed with no card), `refused` (a message and no change),
`inactive` (the button stayed disabled for every selection) or `noeffect`. For a `panel` the five section 5
columns are then measured live:

  options_visible  the card lists the operation's fields (count; how many sit under a disclosure group)
  handle           an in-canvas handle exists when the card has a length/angle field, and dragging it moves
                   a field
  live_preview     the card has a preview callback and it produces the overlay / status for the defaults
  esc_cancels      Esc on a fresh card closes it with the model, undo stack and object set untouched
  enter_one_undo   Enter on a fresh card commits at most one undo step, and one native Undo restores the
                   object set

Stock FoamCAD commands (Std_/Sketcher_/Draft_/Arch_/BIM_/Spreadsheet_/Assembly_/wb: actions) are listed with
their registration and enabled state but are not driven: their UI is FoamCAD's own task panels.

Results go to FOAMCAD_S5_OUT (default waveD/D9/evidence/s5) as ``chunk-<k>of<n>.jsonl``, one line per action,
written as each finishes so a crashed session loses at most the action in flight (it is recorded as `hang`
on the next run). ``waveD/D9/s5_report.py`` merges the chunks into the matrix table.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import json
import os
import tempfile
import sys
import time
import traceback
from pathlib import Path

SKIP = {
    "FoamCAD_CheckForUpdates": "makes a network request (opt-in update check)",
    "FoamCAD_StartAgentSession": "opens a local agent endpoint for the document; covered by the MCP checks",
    "ui:mode-switch": "swaps the workbench and ribbon layout under the check; covered by the ribbon checks",
    "ui:python-console": "opens an interactive console; no operation",
}
DEFAULT_OUT = os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-section5_matrix_gui_check")
OVERLAY_WAIT = 8.0
#: BUG-3157: no new action starts later than this before the session watchdog (slowest action about 95 s, plus
#: the session start-up before main() runs).
BUDGET_MARGIN_S = 180.0
COMMIT_WAIT = 25.0


def main():
    session_start = time.time()
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.ribbon_spec import iter_buttons
    from Gui.commands import invoke, session
    from Gui.history_observer import install as install_history
    from Gui import number_box, preview as preview_module
    from foamcad.facade import Quantity

    chunk, _, total = (os.environ.get("FOAMCAD_S5_CHUNK") or "0/1").partition("/")
    chunk, total = int(chunk), int(total or 1)
    only = [part for part in (os.environ.get("FOAMCAD_S5_ONLY") or "").split(",") if part]
    out = Path(os.environ.get("FOAMCAD_S5_OUT") or DEFAULT_OUT)
    out.mkdir(parents=True, exist_ok=True)
    results = out / ("chunk-%dof%d.jsonl" % (chunk, total))
    current = out / ("current-%dof%d.txt" % (chunk, total))

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def settle(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    # ---- the command list, from the ribbon spec at run time ----------------------------------------
    rows = {}
    for tab, group, button in iter_buttons():
        row = rows.setdefault(button.action, {
            "action": button.action, "label": button.label, "tab": tab.label, "group": group.label,
            "status": button.status, "facade": button.facade, "places": []})
        row["places"].append("%s > %s > %s" % (tab.label, group.label, button.label))
    actions = list(rows.values())
    mine = [row for index, row in enumerate(actions) if index % total == chunk]
    if only:
        mine = [row for row in mine if any(part in row["action"] for part in only)]
    print("section5: %d distinct ribbon actions, chunk %d/%d takes %d" % (len(actions), chunk, total, len(mine)),
          flush=True)

    done = set()
    if results.exists():
        for line in results.read_text(encoding="utf-8").splitlines():
            if line.strip():
                done.add(json.loads(line)["action"])
    if current.exists():
        hung = current.read_text(encoding="utf-8").strip()
        current.unlink()
        if hung and hung not in done:
            row = dict(rows.get(hung, {"action": hung}))
            row.update(outcome="hang", detail="the session ended while this command was running "
                       "(crash, modal that could not be answered, or watchdog)", stock=False)
            with results.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")
            done.add(hung)
            check("%s: a previous session died in this command (recorded as hang)" % hung, False)

    # ---- dialogs: answer Cancel, record the kind ------------------------------------------------------
    dialogs = []

    def patch(owner, name, value):
        original = getattr(owner, name)

        def wrapper(*args, **kwargs):
            title = ""
            for arg in args[1:3]:
                if isinstance(arg, str):
                    title = arg
                    break
            dialogs.append("%s.%s %s" % (owner.__name__, name, title))
            return value(args) if callable(value) else value
        setattr(owner, name, staticmethod(wrapper))
        return owner, name, original

    patched = [
        patch(QtWidgets.QFileDialog, "getOpenFileName", ("", "")),
        patch(QtWidgets.QFileDialog, "getOpenFileNames", ([], "")),
        patch(QtWidgets.QFileDialog, "getSaveFileName", ("", "")),
        patch(QtWidgets.QFileDialog, "getExistingDirectory", ""),
        patch(QtWidgets.QInputDialog, "getText", ("", False)),
        patch(QtWidgets.QInputDialog, "getDouble", (0.0, False)),
        patch(number_box, "ask_number", (0.0, False)),
        patch(QtWidgets.QInputDialog, "getInt", (0, False)),
        patch(QtWidgets.QInputDialog, "getItem", ("", False)),
        patch(QtWidgets.QMessageBox, "question", QtWidgets.QMessageBox.No),
        patch(QtWidgets.QMessageBox, "information", QtWidgets.QMessageBox.Ok),
        patch(QtWidgets.QMessageBox, "warning", QtWidgets.QMessageBox.Ok),
        patch(QtWidgets.QMessageBox, "critical", QtWidgets.QMessageBox.Ok),
    ]

    def answer_modal():
        popup = app.activePopupWidget()
        if popup is not None:  # a context/split menu the command exec()s: dismiss without choosing
            dialogs.append("popup menu %s" % (popup.objectName() or type(popup).__name__))
            popup.close()
            return
        modal = app.activeModalWidget()
        if modal is None:
            return
        text = ""
        if isinstance(modal, QtWidgets.QMessageBox):
            text = modal.text()[:120]
        dialogs.append("%s %r %s" % (type(modal).__name__, modal.windowTitle(), text))
        if isinstance(modal, QtWidgets.QMessageBox):
            for kind in (QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.Cancel, QtWidgets.QMessageBox.Close,
                         QtWidgets.QMessageBox.Ok):
                button = modal.button(kind)
                if button is not None:
                    button.click()
                    return
        modal.reject()

    ticker = QtCore.QTimer()
    ticker.setInterval(150)
    ticker.timeout.connect(answer_modal)
    ticker.start()

    # ---- fixture -----------------------------------------------------------------------------------------
    def mm(value):
        return Quantity(float(value), "mm")

    def close_options():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        if dock is not None and getattr(dock, "_foamcad_close", None):
            try:
                dock._foamcad_close()
            except Exception:  # noqa: BLE001
                pass
        settle(0.1)

    def fixture(tag):
        close_options()
        for name in list(FoamApp.listDocuments()):
            try:
                FoamApp.closeDocument(name)
            except Exception:  # noqa: BLE001
                pass
        doc = FoamApp.newDocument("S5")
        FoamApp.setActiveDocument(doc.Name)
        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        box = doc.addObject("Part::Box", "Box")
        box.Length = box.Width = box.Height = 20
        cyl = doc.addObject("Part::Cylinder", "Cyl")
        cyl.Radius, cyl.Height = 5, 20
        cyl.Placement.Base = FoamApp.Vector(40, 0, 0)
        doc.recompute()
        session(doc)
        install_history().reconcile(doc, "fixture")
        sketch = pad_body = None
        try:
            sketch = _settled(invoke("CAD.SKETCH.CONSTRAIN", name="Sk", width=mm(12), height=mm(8), plane="XY",
                            position=(mm(0), mm(60), mm(0)))).created[0].identifier
            plate = _settled(invoke("CAD.SKETCH.CONSTRAIN", name="PlateSk", width=mm(30), height=mm(20), plane="XY",
                           position=(mm(0), mm(-60), mm(0)))).created[0].identifier
            _settled(invoke("CAD.PAD", profile=plate, length=mm(10), name="Plate", body=True))
            pad_body = next((o.Name for o in doc.Objects if o.TypeId == "PartDesign::Body"), None)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        doc.recompute()
        settle(0.3)
        return doc, {"face": ["Box.Face6"], "body": ["Box"], "edge": ["Box.Edge1"],
                     "sketch": [sketch] if sketch else [], "two bodies": ["Box", "Cyl"],
                     "body feature": [pad_body] if pad_body else [], "nothing": []}

    def select(doc, items):
        FoamGui.Selection.clearSelection()
        for item in items:
            name, _, sub = item.partition(".")
            if sub:
                FoamGui.Selection.addSelection(doc.Name, name, sub)
            else:
                FoamGui.Selection.addSelection(doc.Name, name)
        settle(0.35)

    # ---- observation -------------------------------------------------------------------------------------
    def report_text():
        view = window.findChild(QtWidgets.QTextEdit, "Report view")
        return view.toPlainText() if view is not None else ""

    def visible_docks():
        return {d.objectName() for d in window.findChildren(QtWidgets.QDockWidget) if d.isVisible()}

    def snap():
        doc = FoamApp.ActiveDocument
        return {"doc": doc.Name if doc else None, "docs": sorted(FoamApp.listDocuments()),
                "objects": sorted(o.Name for o in doc.Objects) if doc else [],
                "undo": doc.UndoCount if doc else 0, "docks": visible_docks(), "report": len(report_text())}

    def model_changed(before, after):
        return (before["docs"] != after["docs"] or before["objects"] != after["objects"]
                or before["undo"] != after["undo"])

    def options_dock():
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        return dock if dock is not None and dock.isVisible() else None

    def ribbon_button(action):
        name = "FoamCADRibbon_" + action.replace(":", "_")
        return window.findChild(QtWidgets.QToolButton, name)

    def launch(action):
        """Click the ribbon button (the command itself for a menu entry); returns (how, enabled, tooltip)."""
        button = ribbon_button(action)
        if button is not None:
            if not button.isEnabled():
                return "button", False, button.toolTip()
            button.click()
            return "button", True, ""
        if action.startswith("ui:"):
            return "missing", False, "no ribbon button for this ui: action"
        command = FoamGui.Command.get(action)
        if command is None:
            return "missing", False, "command not registered"
        if not command.isActive():
            return "command", False, ""
        FoamGui.runCommand(action, 0)
        return "command", True, ""

    def wait_for(predicate, seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            if predicate():
                return True
            time.sleep(0.05)
        return False

    def engage(row, doc, selection):
        """Run the command once on a selection; returns (outcome, details, before, after)."""
        select(doc, selection)
        before = snap()
        del dialogs[:]
        how, enabled, tip = launch(row["action"])
        if not enabled:
            return "inactive", {"how": how, "tooltip": tip}, before, before
        settle(0.5)
        wait_for(lambda: options_dock() is not None or bool(dialogs), 1.2)
        after = snap()
        details = {"how": how}
        if options_dock() is not None:
            return "panel", details, before, after
        if dialogs:
            details["dialog"] = dialogs[0]
            return "dialog", details, before, after
        new_docks = sorted(after["docks"] - before["docks"])
        if new_docks:
            details["dock"] = new_docks[0]
            return "dock", details, before, after
        if model_changed(before, after):
            details["undo_delta"] = after["undo"] - before["undo"]
            return "immediate", details, before, after
        added = report_text()[before["report"]:]
        if added.strip():
            details["message"] = " ".join(added.split())[:700]
            return "refused", details, before, after
        return "noeffect", details, before, after

    # ---- panel measurements ------------------------------------------------------------------------------
    def fields_of(dock):
        """The card's fields: a tool form's ``_foamcad_fields``; for a hosted panel (A3-13, options_host.host_widget:
        Create Sketch, Sketch at Station, Export DXF) its editable widgets, which carry no such table."""
        fields = getattr(dock, "_foamcad_fields", None)
        if fields is not None:
            return fields
        found = {}
        root = dock.widget()
        kinds = (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox, QtWidgets.QComboBox, QtWidgets.QCheckBox,
                 QtWidgets.QPlainTextEdit)
        for n, widget in enumerate(root.findChildren(QtWidgets.QWidget) if root is not None else ()):
            if isinstance(widget, kinds) and widget.isVisibleTo(dock):
                found[widget.objectName() or "%s%d" % (type(widget).__name__, n)] = (widget, None)
        return found

    def status_text(dock):
        status = getattr(dock, "_foamcad_status", None)  # a hosted panel has no tool-form status line
        return status.text() if status is not None else ""

    def field_summary(dock):
        fields = fields_of(dock)
        grouped = 0
        for name, (widget, units) in fields.items():
            parent = widget.parentWidget()
            while parent is not None and parent is not dock:
                if parent.isHidden():
                    grouped += 1
                    break
                parent = parent.parentWidget()
        dims = [name for name, (widget, units) in fields.items() if units is not None]
        return len(fields), grouped, dims

    def numbers(dock):
        values = {}
        for name, (widget, units) in fields_of(dock).items():
            getter = getattr(widget, "value", None)
            if callable(getter):
                try:
                    values[name] = float(getter())
                except Exception:  # noqa: BLE001
                    pass
        return values

    def measure_first_open(dock):
        record = {}
        count, grouped, dims = field_summary(dock)
        record["fields"] = count
        record["fields_in_groups"] = grouped
        record["dimension_fields"] = dims
        record["title"] = dock.windowTitle()
        record["tool_id"] = getattr(dock, "_foamcad_tool_id", "")
        record["hosted_panel"] = getattr(dock, "_foamcad_hosted", None) is not None
        record["summary_card"] = bool(getattr(dock, "_foamcad_context_summary", False))
        has_preview = getattr(dock, "_foamcad_preview", None) is not None
        record["preview_callback"] = has_preview
        handle = getattr(dock, "_foamcad_handle", None)
        record["handle"] = type(handle).__name__ if handle is not None else ""
        # live preview: the defaults must produce an overlay or a status line
        if has_preview:
            pending_status = dock._foamcad_status.text()
            preview_module.clear()
            try:
                dock._foamcad_request_preview()
            except Exception as exc:  # noqa: BLE001
                record["preview_error"] = str(exc)[:160]
            appeared = wait_for(lambda: preview_module._OVERLAY[0] is not None
                                or dock._foamcad_status.text() != pending_status, OVERLAY_WAIT)
            record["preview_overlay"] = preview_module._OVERLAY[0] is not None
            record["preview_status"] = dock._foamcad_status.text()[:160]
            record["preview_appeared"] = bool(preview_module._OVERLAY[0] is not None
                                              or dock._foamcad_status.text().strip())
        # the handle: drag it and see a field move
        if handle is not None and getattr(handle, "dragger", None) is not None and dims:
            before_values = numbers(dock)
            try:
                handle.on_start(handle.dragger)
                if hasattr(handle.dragger, "rotation") and not hasattr(handle.dragger, "translation"):
                    from pivy import coin
                    handle.dragger.rotation.setValue(coin.SbRotation(coin.SbVec3f(0, 0, 1), 0.3))
                else:
                    handle.dragger.translation.setValue(8.0 / max(getattr(handle, "scale", 1.0), 1e-9), 0, 0)
                handle.on_motion(handle.dragger)
                after_values = numbers(dock)
                handle.on_finish(handle.dragger)
                moved = [n for n in after_values if abs(after_values[n] - before_values.get(n, after_values[n])) > 1e-9]
                record["handle_drag_moved"] = moved
            except Exception as exc:  # noqa: BLE001
                record["handle_drag_error"] = str(exc)[:160]
        return record

    def first_widget(dock):
        for name, (widget, units) in fields_of(dock).items():
            if widget.isEnabled():
                return widget
        return None

    def key(widget, which):
        widget.setFocus()
        QtTest.QTest.keyClick(widget, which)

    def esc_test(row, doc, selection):
        close_options()
        select(doc, selection)
        before = snap()
        launch(row["action"])
        settle(0.8)
        dock = options_dock()
        if dock is None:
            return {"ok": False, "why": "the card did not reopen"}
        widget = first_widget(dock)
        if widget is None:
            dock._foamcad_close()
            return {"ok": None, "why": "no editable field to press Esc in"}
        key(widget, QtCore.Qt.Key_Escape)
        closed = wait_for(lambda: options_dock() is None, 2.0)
        after = snap()
        clean = (after["objects"] == before["objects"] and after["undo"] == before["undo"])
        if not closed:
            close_options()
        return {"ok": bool(closed and clean), "closed": closed, "model_untouched": clean}

    def enter_test(row, doc, selection):
        close_options()
        select(doc, selection)
        before = snap()
        launch(row["action"])
        settle(0.8)
        dock = options_dock()
        if dock is None:
            return {"ok": False, "why": "the card did not reopen"}
        widget = first_widget(dock)
        if widget is None:
            dock._foamcad_close()
            return {"ok": None, "why": "no editable field to press Enter in"}
        status_before = status_text(dock)
        key(widget, QtCore.Qt.Key_Return)
        wait_for(lambda: options_dock() is None or snap()["undo"] != before["undo"]
                 or status_text(dock) != status_before, COMMIT_WAIT)
        settle(0.8)
        after = snap()
        record = {"undo_delta": after["undo"] - before["undo"], "card_closed": options_dock() is None,
                  "objects_added": sorted(set(after["objects"]) - set(before["objects"]))[:6]}
        if options_dock() is not None:
            record["status"] = status_text(options_dock())[:200]
        if record["undo_delta"] >= 1:
            doc.undo()
            settle(0.4)
            restored = sorted(o.Name for o in doc.Objects)
            record["undo_restores_objects"] = restored == before["objects"]
        close_options()
        record["ok"] = record["undo_delta"] <= 1
        return record

    def stock_record(row):
        command = FoamGui.Command.get(row["action"])
        return {"registered": command is not None}

    # ---- the loop ----------------------------------------------------------------------------------------
    def classify_stock(row):
        action = row["action"]
        return not action.startswith("FoamCAD_") and not action.startswith("ui:")

    # BUG-3157: stop starting actions before gui_evidence's watchdog ends the session. The watchdog used to fire
    # inside whichever action was running (FoamCAD_FocusFaces at 870 s, FoamCAD_ShowStack, ...), and the next run
    # recorded that action as a hang. The slowest action takes about 95 s (FoamCAD_CompareBodies).
    watchdog_s = int(os.environ.get("FOAMCAD_GUI_WATCHDOG_MS") or 0) / 1000.0
    deadline = session_start + watchdog_s - BUDGET_MARGIN_S if watchdog_s else None
    left = [row["action"] for row in mine if row["action"] not in done]
    try:
        for row in mine:
            action = row["action"]
            if action in done:
                continue
            if deadline is not None and time.time() > deadline:
                print("[INFO] session budget reached (watchdog %.0f s): %d action(s) left for the next run of this "
                      "chunk, starting with %s" % (watchdog_s, len(left), action), flush=True)
                break
            left.remove(action)
            record = dict(row)
            record["stock"] = classify_stock(row)
            started = time.time()
            current.write_text(action, encoding="utf-8")
            try:
                if record["stock"]:
                    record["outcome"] = "stock"
                    record.update(stock_record(row))
                    record["detail"] = ("stock FoamCAD command: its own task panel/mode, not driven here")
                elif action in SKIP:
                    record["outcome"] = "skipped"
                    record["detail"] = SKIP[action]
                else:
                    doc, selections = fixture(action)
                    outcome, details, chosen = None, {}, None
                    seen = []
                    for label in ("face", "body", "edge", "sketch", "two bodies", "body feature", "nothing"):
                        items = selections[label]
                        if not items and label != "nothing":
                            continue
                        try:
                            outcome, details, before, after = engage(row, doc, items)
                        except Exception as exc:  # noqa: BLE001
                            outcome, details = "exception", {"error": "%s: %s" % (type(exc).__name__, exc)}
                            before = after = snap()
                        seen.append("%s:%s" % (label, outcome))
                        chosen = label
                        if outcome in ("panel", "dialog", "dock", "immediate", "exception"):
                            break
                        # leave nothing open before the next selection
                        close_options()
                        if FoamApp.ActiveDocument is None or FoamApp.ActiveDocument.Name != doc.Name:
                            doc, selections = fixture(action)
                    record["outcome"] = outcome
                    record["selection"] = chosen
                    record["attempts"] = seen
                    record.update(details)
                    if outcome == "panel":
                        dock = options_dock()
                        record.update(measure_first_open(dock))
                        items = selections[chosen]
                        record["esc"] = esc_test(row, doc, items)
                        record["enter"] = enter_test(row, doc, items)
                        record["enter"]["selection"] = chosen
                        # defaults on this pick may legitimately commit nothing (a face for a sketch
                        # tool); look for a real selection the tool does commit on
                        if record["enter"].get("undo_delta") == 0:
                            tried = 0
                            for label in ("body", "face", "sketch", "edge", "body feature", "two bodies"):
                                if label == chosen or not selections[label] or tried >= 2:
                                    continue
                                tried += 1
                                retry = enter_test(row, doc, selections[label])
                                if retry.get("undo_delta") == 1:
                                    retry["selection"] = label
                                    record["enter"] = retry
                                    break
                    elif outcome == "immediate":
                        record["enter"] = {"undo_delta": details.get("undo_delta"),
                                           "ok": (details.get("undo_delta") or 0) <= 1}
                    elif outcome == "exception":
                        check("%s: no exception (%s)" % (action, details.get("error")), False)
                    text = report_text()
                    if "Traceback" in text[-4000:] and "Traceback" not in record.get("detail", ""):
                        record["traceback_in_report"] = True
                    close_options()
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                record["outcome"] = "exception"
                record["error"] = "%s: %s" % (type(exc).__name__, exc)
                check("%s: driven without exception (%s)" % (action, exc), False)
            record["ms"] = int((time.time() - started) * 1000)
            with results.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, default=str) + "\n")
            current.unlink()
            print("  %-34s %-9s %s" % (action, record.get("outcome"), record.get("selection", "")), flush=True)
            check("%s: classified (%s)" % (action, record.get("outcome")),
                  record.get("outcome") not in ("exception", "hang"))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("matrix loop completes without exception", False)
    finally:
        ticker.stop()
        for owner, name, original in patched:
            setattr(owner, name, original)
        close_options()
        for name in list(FoamApp.listDocuments()):
            try:
                FoamApp.closeDocument(name)
            except Exception:  # noqa: BLE001
                pass
    print("SECTION5 MATRIX chunk %d/%d: %d pass, %d fail" % (chunk, total, passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "section5_matrix_gui_check"):
    sys.exit(main())
