# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AT, live GUI rows: each fix driven through the real window (Qt mouse and key events, the live
agent session's own query path, the recovery offer as the start runs it).

- B3769 (R208): Pavilion_Shell_vents50 outer face, ribbon Offset Face, distance 2, Done (the job runs), then Esc on
  the 3D view -> the job is cancelled: no job left in the job bar, its receipt says cancelled, the document is
  unchanged (undo count, faces) and the cancel is said ("cancelled while it was being applied").
- B4126: a copy of Pusher_Drone.foamcad, QUERY.DOCUMENT_INVENTORY through a live_gui SessionService (the MCP path)
  -> the GUI thread keeps beating (longest gap under 2 s), every solid row carries its volume.
- B4128: two documents, the session's one and another whose tab is clicked -> ui_state and input_probe leave the
  shown tab and the active document as they are; an input_pointer view click names the document it clicked.
- B4129: a hang-restart flag naming a window with no checkpoints -> no recovery dialog; one naming a window that
  has checkpoints -> the dialog lists only those.
- B4132: two edited documents with checkpoints of this window, one closed from its tab (the save prompt answered
  Discard), one by a script -> their checkpoints are retired; a crashed window's checkpoint stays; the start's own
  offer (discover_pending_recovery) lists the crashed one and neither closed one.

AT_ROWS=B4128,B4129 runs a subset. Run: python Distribution/gui_evidence.py --script Test/p27_at_rows_gui_check.py
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PAVILION = Path(r"N:\FoamCAD\Pavilion_Shell_vents50.brep")
DRONE = Path(r"N:\FoamCAD\Pusher_Drone.foamcad")
ROWS = [r for r in os.environ.get("AT_ROWS", "B4128,B4129,B4132,B3769,B4126").split(",") if r]
Q = QtCore.Qt

failed, passed = [], []


def trace(line):
    """AT_TRACE=<file>: each line also lands there, so a session that ends without its record still says where."""
    if os.environ.get("AT_TRACE"):
        with open(os.environ["AT_TRACE"], "a", encoding="utf-8") as handle:
            handle.write("%s %s\n" % (time.strftime("%H:%M:%S"), line))


def check(label, ok, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- %s" % (detail,)) if detail else ""), flush=True)
    trace("[%s] %s" % ("PASS" if ok else "FAIL", label))
    (passed if ok else failed).append(label)
    return ok


def settle(ms=500):
    QtTest.QTest.qWait(ms)


def wait_until(done, timeout_s, step_ms=100):
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if done():
            return True
        settle(step_ms)
    return done()


def mw():
    return FoamGui.getMainWindow()


def said():
    from Gui import notices

    parts = [n.text for n in notices.NOTICES.entries()]
    for edit in mw().findChildren(QtWidgets.QTextEdit):
        if edit.objectName() == "Report view":
            parts.append(edit.toPlainText())
    return "\n".join(parts)


def area():
    return mw().findChild(QtWidgets.QMdiArea)


def current_tab():
    sub = area().currentSubWindow()
    return sub.windowTitle() if sub is not None else ""


def click_tab(doc):
    """Click the main window's tab of *doc*'s 3D view, as a person does."""
    for bar in area().findChildren(QtWidgets.QTabBar):
        for i in range(bar.count()):
            if bar.tabText(i).replace("&", "").startswith(doc.Label) and bar.isVisible():
                QtTest.QTest.mouseClick(bar, Q.LeftButton, Q.NoModifier, bar.tabRect(i).center())
                settle(600)
                return True
    return False


def close_all():
    for name in list(FoamApp.listDocuments()):
        try:
            gdoc = FoamGui.getDocument(name)
            if gdoc.getInEdit() is not None:
                gdoc.resetEdit()
        except Exception:  # noqa: BLE001
            pass
        FoamApp.closeDocument(name)
    settle(500)


def ribbon(action):
    from Gui import ribbon_spec  # noqa: PLC0415

    tabs = [tab.label for tab in ribbon_spec.RIBBON_SPEC for group in tab.groups for b in group.buttons
            if b.action == action or any(e.action == action for e in b.menu)]
    name = "FoamCADRibbon_" + action.replace(":", "_")

    def shown():
        return next((b for b in mw().findChildren(QtWidgets.QToolButton, name) if b.isVisible()), None)

    for tab in [None] + tabs:
        if shown() is not None:
            break
        for bar in mw().findChildren(QtWidgets.QTabBar):
            index = next((i for i in range(bar.count()) if bar.tabText(i).replace("&", "") == tab), -1)
            if index >= 0 and bar.isVisible():
                QtTest.QTest.mouseClick(bar, Q.LeftButton, Q.NoModifier, bar.tabRect(index).center())
                settle(500)
                break
    button = shown()
    if button is None:
        return False
    QtTest.QTest.mouseClick(button, Q.LeftButton, Q.NoModifier, QtCore.QPoint(button.width() // 2, button.height() // 3))
    settle(800)
    return True


class Heartbeat:
    def __init__(self):
        self.beats = []
        self.timer = QtCore.QTimer()
        self.timer.setInterval(20)
        self.timer.timeout.connect(lambda: self.beats.append(time.perf_counter()))

    def __enter__(self):
        self.beats = [time.perf_counter()]
        self.timer.start()
        return self

    def __exit__(self, *exc):
        self.timer.stop()
        self.beats.append(time.perf_counter())

    def max_gap_ms(self):
        return max(((b - a) * 1000.0 for a, b in zip(self.beats, self.beats[1:])), default=0.0)


# ---- rows --------------------------------------------------------------------------------------------------------
def b4128():
    from Gui import input_tools

    session_doc = FoamApp.newDocument("ATBodies")
    session_doc.addObject("Part::Box", "Box")
    session_doc.recompute()
    settle(800)
    shown = FoamApp.newDocument("ATSchenkel")
    cyl = shown.addObject("Part::Cylinder", "Cylinder")
    cyl.Radius = 20
    shown.recompute()
    settle(800)
    check("B4128: the ATBodies tab is clicked", click_tab(session_doc))
    check("B4128 fixture: ATBodies is active after its tab click", FoamApp.ActiveDocument.Name == "ATBodies",
          FoamApp.ActiveDocument.Name)
    check("B4128: the ATSchenkel tab is clicked", click_tab(shown))
    check("B4128: ATSchenkel is active after its tab click", FoamApp.ActiveDocument.Name == "ATSchenkel",
          FoamApp.ActiveDocument.Name)
    state = input_tools.apply(session_doc, "ui_state", {})
    settle(400)
    names = {k: state["document"][k] for k in ("session", "active")}
    check("B4128: ui_state names the session (ATBodies) and the active document (ATSchenkel)",
          names == {"session": "ATBodies", "active": "ATSchenkel"}, names)
    again = input_tools.apply(session_doc, "ui_state", {})
    settle(400)
    check("B4128: a second ui_state still reads ATSchenkel active (the read switched nothing)",
          again["document"]["active"] == "ATSchenkel", again["document"]["active"])
    check("B4128: the ATSchenkel tab stays in front after the reads (%s)" % current_tab(),
          FoamApp.ActiveDocument.Name == "ATSchenkel" and "ATSchenkel" in current_tab())
    input_tools.apply(session_doc, "input_probe", {"point": [50, 50]})
    settle(300)
    check("B4128: input_probe of a view point leaves ATSchenkel in front",
          FoamApp.ActiveDocument.Name == "ATSchenkel" and "ATSchenkel" in current_tab(),
          "%s / %s" % (FoamApp.ActiveDocument.Name, current_tab()))
    shot = os.path.join(tempfile.gettempdir(), "p27_at_b4128.png")
    input_tools.apply(session_doc, "ui_state", {"screenshot": shot})
    settle(300)
    check("B4128: a ui_state screenshot leaves ATSchenkel in front",
          FoamApp.ActiveDocument.Name == "ATSchenkel", FoamApp.ActiveDocument.Name)
    sequence = input_tools.apply(session_doc, "input_pointer", {"action": "click", "point": [40, 40]})
    settle(1200)
    info = sequence.info
    check("B4128: a view click says it clicked the session's ATBodies view, brought to the front",
          info.get("view_document") == "ATBodies" and info.get("raised_view") is True,
          {k: info.get(k) for k in ("view_document", "raised_view")})
    after = input_tools.apply(session_doc, "ui_state", {})
    check("B4128: after that click ui_state reports ATBodies active, as shown (%s)" % current_tab(),
          after["document"]["active"] == "ATBodies" and "ATBodies" in current_tab())
    close_all()


def b4129():
    from Gui import recovery_dialog
    from Gui.stall_monitor import restart_flag_path

    keep = FoamApp.newDocument("ATRestarted")  # a hang restart reopens the files that were open
    keep.addObject("Part::Box", "Box")
    keep.recompute()
    settle(500)
    store = recovery_dialog._store()
    hung_pid = 4100000 + os.getpid() % 1000  # the "hung" window: a pid no process has
    seed = type(store)(store.root, owner="%d:1" % hung_pid)
    seeded = seed.checkpoint(keep, reason="p27at hung window")
    out = {}
    worker = threading.Thread(target=lambda: out.update(c=store.pending()), daemon=True)
    worker.start()
    wait_until(lambda: not worker.is_alive(), 300)
    catalog = out.get("c")
    records = catalog.records if catalog is not None else ()
    owners = {}
    for record in records:
        pid = str(getattr(record, "owner", "") or "").split(":")[0]
        if pid.isdigit():
            owners[int(pid)] = owners.get(int(pid), 0) + 1
    print("  pending checkpoints %d, owners %s, seeded %s" % (len(records), owners, seeded.owner), flush=True)

    def dialogs():
        return [d for d in _qt_live.top_level_widgets()
                if d.objectName() == "FoamCADRecoveryDialog" and d.isVisible()]

    def restart_start(pid):
        with open(restart_flag_path(), "w", encoding="utf-8") as handle:
            handle.write("%s %d" % (time.time(), pid))   # what native_stacks.restart_target writes
        hung = recovery_dialog._consume_restart_flag()
        recovery_dialog.discover_pending_recovery(automatic=hung is None, hung_pid=hung or None)  # as install
        wait_until(lambda: recovery_dialog._SCAN[0] is None, 300)
        settle(1500)
        return hung

    for d in dialogs():
        d.reject()
    settle(300)
    nobody = 4000000 + os.getpid() % 1000  # a pid no checkpoint names
    hung = restart_start(nobody)
    check("B4129: the restart flag names the hung window (%s)" % hung, hung == nobody)
    shown = dialogs()
    check("B4129: a restart of a window without checkpoints shows no recovery dialog (%d pending elsewhere)"
          % len(records), not shown, [len(d.catalog.records) for d in shown])
    count = owners.get(hung_pid, 0)
    check("B4129 fixture: the hung window's checkpoint is pending (%d of %d)" % (count, len(records)), count >= 1)
    restart_start(hung_pid)
    shown = dialogs()
    listed = [len(d.catalog.records) for d in shown]
    mine = [all(str(r.owner).startswith("%d:" % hung_pid) for r in d.catalog.records) for d in shown]
    check("B4129: a restart of the window that had checkpoints shows its own %d only (%d pending)"
          % (count, len(records)), listed == [count] and all(mine), (listed, mine))
    for d in shown:
        d.reject()  # "Later"
    settle(500)
    seed.retire(keep, reason="p27at cleanup")
    FoamApp.closeDocument(keep.Name)
    settle(300)


def b3769():
    import Part
    from Gui import job_host, options_host

    folder = Path(tempfile.mkdtemp(prefix="p27at-"))
    shutil.copy2(PAVILION, folder / PAVILION.name)
    doc = FoamApp.newDocument("ATPavilion")
    obj = doc.addObject("Part::Feature", "Pavilion")
    obj.Shape = Part.read(str(folder / PAVILION.name))
    doc.recompute()
    settle(800)
    FoamGui.SendMsgToActiveView("ViewFit")
    faces = obj.Shape.Faces
    index = max(range(len(faces)), key=lambda i: faces[i].Area)
    print("  pavilion: %d faces, Face%d %.0f m2 (%s)" % (len(faces), index + 1, faces[index].Area / 1e6,
                                                      type(faces[index].Surface).__name__), flush=True)
    try:
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, obj.Name, "Face%d" % (index + 1))
        settle(400)
        check("B3769: the ribbon Offset Face is clicked", ribbon("FoamCAD_OffsetFace"))
        dock = mw().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check("B3769: the Offset Face panel is open", wait_until(lambda: dock is not None and dock.isVisible(), 10))
        spin = dock._foamcad_fields["distance"][0]
        edit = spin.lineEdit()
        QtTest.QTest.mouseDClick(edit, Q.LeftButton, Q.NoModifier, edit.rect().center())
        QtTest.QTest.keyClick(edit, Q.Key_A, Q.ControlModifier)
        QtTest.QTest.keyClicks(edit, "2")
        QtTest.QTest.keyClick(edit, Q.Key_Tab)
        ready = wait_until(lambda: options_host.lifecycle_snapshot()["preview"] in ("ready", "none"), 240, 250)
        check("B3769: the 2 mm preview is ready (%s)" % options_host.lifecycle_snapshot()["preview"], ready)
        undo0, faces0, text0 = doc.UndoCount, len(obj.Shape.Faces), len(said())
        QtTest.QTest.mouseClick(dock._foamcad_apply_button, Q.LeftButton)
        settle(3000)
        receipt = dock._foamcad_receipt()
        check("B3769: Done hands the offset to a background job, still running 3 s later (%r)" % receipt,
              receipt is not None and not receipt.done)
        jobs0 = len(job_host.host().jobs())
        check("B3769: the job bar lists the running job (%d)" % jobs0, jobs0 >= 1)
        viewport = area().currentSubWindow().findChild(QtWidgets.QGraphicsView).viewport()
        started = time.monotonic()
        QtTest.QTest.keyClick(viewport, Q.Key_Escape)
        settled = wait_until(lambda: receipt is None or receipt.done, 30, 100)
        took = time.monotonic() - started
        check("B3769: Esc ends the running job within 30 s (%.1f s, %r)" % (took, receipt), settled)
        check("B3769: the job's outcome is cancelled (%s)" % getattr(receipt, "outcome", None),
              getattr(receipt, "outcome", None) == "cancelled")
        wait_until(lambda: not job_host.host().jobs(), 10)
        check("B3769: no job is left in the job bar (%d)" % len(job_host.host().jobs()), not job_host.host().jobs())
        settle(2000)
        check("B3769: the document is unchanged (undo %d -> %d, faces %d -> %d)" % (
            undo0, doc.UndoCount, faces0, len(obj.Shape.Faces)), doc.UndoCount == undo0
            and len(obj.Shape.Faces) == faces0)
        new = said()[text0:]
        check("B3769: the cancel is said", "cancelled while it was being applied" in new, new[-300:])
        try:
            open_now = dock.isVisible()
        except RuntimeError:  # the closed panel was deleted
            open_now = False
        check("B3769: the Offset Face panel is closed", not open_now)

        # BUG-3617 kept: after Done the panel's Cancel button leaves the commit running; the job bar cancels it
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, obj.Name, "Face%d" % (index + 1))
        settle(400)
        check("B3617: the ribbon Offset Face is clicked again", ribbon("FoamCAD_OffsetFace"))
        dock = mw().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        wait_until(lambda: dock is not None and dock.isVisible(), 10)
        edit = dock._foamcad_fields["distance"][0].lineEdit()
        QtTest.QTest.mouseDClick(edit, Q.LeftButton, Q.NoModifier, edit.rect().center())
        QtTest.QTest.keyClick(edit, Q.Key_A, Q.ControlModifier)
        QtTest.QTest.keyClicks(edit, "2")
        QtTest.QTest.keyClick(edit, Q.Key_Tab)
        wait_until(lambda: options_host.lifecycle_snapshot()["preview"] in ("ready", "none"), 240, 250)
        QtTest.QTest.mouseClick(dock._foamcad_apply_button, Q.LeftButton)
        settle(3000)
        receipt = dock._foamcad_receipt()
        cancel = next((b for b in dock.findChildren(QtWidgets.QPushButton) if b.text().replace("&", "") == "Cancel"
                       and b.isVisible()), None)
        check("B3617: the panel's Cancel button is there while the commit runs (%r)" % receipt,
              cancel is not None and receipt is not None and not receipt.done)
        if cancel is not None:
            QtTest.QTest.mouseClick(cancel, Q.LeftButton)
        settle(3000)
        check("B3617: after Done, the panel's Cancel leaves the commit running (%r)" % receipt,
              receipt is not None and not receipt.done)
        bar_cancel = mw().findChild(QtWidgets.QToolButton, "FoamCADJobBarCancel")
        check("B3617: the job bar's Cancel button is shown", bar_cancel is not None and bar_cancel.isVisible())
        if bar_cancel is not None:
            QtTest.QTest.mouseClick(bar_cancel, Q.LeftButton)
        wait_until(lambda: receipt is None or receipt.done, 30)
        check("B3617: the job bar's Cancel stops it (%s), the document is unchanged (undo %d)" % (
            getattr(receipt, "outcome", None), doc.UndoCount), getattr(receipt, "outcome", None) == "cancelled"
            and doc.UndoCount == undo0 and len(obj.Shape.Faces) == faces0)
    finally:
        close_all()


def b4126():
    from foamcad.agent.session import SessionService
    from Gui.agent_session import _QtOwnerDispatcher
    from Gui.commands import session

    folder = Path(tempfile.mkdtemp(prefix="p27at-"))
    shutil.copy2(DRONE, folder / DRONE.name)
    started = time.perf_counter()
    doc = FoamApp.openDocument(str(folder / DRONE.name))
    settle(1500)
    print("  drone open %.1f s, %d objects" % (time.perf_counter() - started, len(doc.Objects)), flush=True)
    try:
        service = SessionService(session(doc), owner_mode="live_gui")
        service.set_owner_dispatcher(_QtOwnerDispatcher().call)

        def inventory():
            out = {}

            def ask():
                try:
                    out["answer"] = service.query({"query_id": "QUERY.DOCUMENT_INVENTORY"})
                except Exception as exc:  # noqa: BLE001
                    out["error"] = exc

            with Heartbeat() as beat:
                started = time.perf_counter()
                worker = threading.Thread(target=ask, daemon=True)
                worker.start()
                wait_until(lambda: not worker.is_alive(), 600, 20)
                took = time.perf_counter() - started
            answer = out.get("answer") or {}
            return answer, (answer.get("payload") or {}).get("objects") or [], took, beat.max_gap_ms(), out.get("error")

        answer, rows, took, gap, error = inventory()
        solids = [r for r in rows if (r.get("solid_count") or 0) > 0]
        unmeasured = [r["name"] for r in solids if r.get("volume_mm3") is None]
        check("B4126: the live inventory of the drone answers (%d rows, %d with solids) in %.1f s %s"
              % (len(rows), len(solids), took, error or ""), answer.get("status") == "ANSWERED")
        check("B4126: the GUI thread kept beating during the inventory (longest gap %.0f ms, budget 2000)" % gap,
              gap < 2000)
        check("B4126: every solid row carries its volume (%d without)" % len(unmeasured), not unmeasured,
              unmeasured[:5])
        _answer2, rows2, took2, gap2, _error2 = inventory()
        same = {r["name"]: r.get("volume_mm3") for r in rows2} == {r["name"]: r.get("volume_mm3") for r in rows}
        check("B4126: a second inventory gives the same volumes in %.1f s (longest gap %.0f ms)" % (took2, gap2),
              same and gap2 < 2000)
    finally:
        close_all()


def b4132():
    from Gui import recovery_dialog
    from Gui.autosave import recovery_store

    store = recovery_store()  # the store the history observer retires through
    tag = os.getpid()
    docs = {}
    for name in ("ATClosedTab", "ATClosedScript", "ATCrashed"):
        doc = FoamApp.newDocument(name)
        doc.Label = "%s%d" % (name, tag)
        doc.addObject("Part::Box", "Box")
        doc.recompute()
        docs[name] = doc
    settle(500)
    mine = [store.checkpoint(docs[n], reason="autosave") for n in ("ATClosedTab", "ATClosedScript")]
    crashed_pid = 4200000 + tag % 1000  # a window that died: a pid no process has
    crashed = type(store)(store.root, owner="%d:1" % crashed_pid).checkpoint(docs["ATCrashed"], reason="autosave")

    def pending_labels():
        out = {}
        worker = threading.Thread(target=lambda: out.update(c=store.pending()), daemon=True)
        worker.start()
        wait_until(lambda: not worker.is_alive(), 300)
        return [r.document for r in out["c"].records] if "c" in out else None

    labels = {n: docs[n].Label for n in docs}
    before = pending_labels() or []
    check("B4132 fixture: the 3 checkpoints are pending before the closes",
          all(labels[n] in before for n in labels), [labels[n] in before for n in labels])

    answered = []
    deadline = [time.time() + 10]

    def answer_discard():
        box = QtWidgets.QApplication.activeModalWidget()
        if isinstance(box, QtWidgets.QMessageBox):
            for button in box.buttons():
                if box.buttonRole(button) == QtWidgets.QMessageBox.DestructiveRole:
                    answered.append(box.text())
                    button.click()  # "Discard", as a person answers the close prompt
                    return
        if not answered and time.time() < deadline[0]:
            QtCore.QTimer.singleShot(100, answer_discard)

    shown = click_tab(docs["ATClosedTab"])
    QtCore.QTimer.singleShot(100, answer_discard)
    area().currentSubWindow().close()  # Std_CloseActiveWindow does nothing while another program is in front
    settle(800)
    check("B4132: ATClosedTab closed from its tab, the save prompt answered Discard",
          shown and bool(answered) and "ATClosedTab" not in FoamApp.listDocuments(), (shown, answered[:1]))
    FoamApp.closeDocument("ATClosedScript")
    settle(500)
    after = pending_labels() or []
    check("B4132: the closed documents' checkpoints are no longer pending (%d of this window's retired)" % len(mine),
          labels["ATClosedTab"] not in after and labels["ATClosedScript"] not in after,
          ([l for l in after if l.startswith("ATClosed")],))
    check("B4132: the crashed window's checkpoint stays pending", labels["ATCrashed"] in after)
    for record in mine:
        check("B4132: the retired payload %s stays on disk" % record.file, store.verify(record).is_file())

    def offer():
        return recovery_dialog._DIALOG[0]  # shown, or kept hidden behind "Recovery available (N)" after input

    if offer() is not None:
        offer().reject()
    settle(300)
    recovery_dialog.discover_pending_recovery(automatic=True)  # what the start runs
    wait_until(lambda: recovery_dialog._SCAN[0] is None, 300)
    settle(1500)
    # BUG-4653 (owner 2026-12-09): the start opens no dialog; the checkpoints stay on offer behind the status button
    check("B4132: the start itself opens no recovery dialog (BUG-4653)", offer() is None)
    recovery_dialog.discover_pending_recovery(automatic=False)  # what the status button and the File menu run
    wait_until(lambda: recovery_dialog._SCAN[0] is None, 300)
    settle(1500)
    offered = [r.document for r in offer().catalog.records] if offer() is not None else []
    check("B4132: the recovery offer lists the crashed checkpoint and neither closed document (%d offered)"
          % len(offered), labels["ATCrashed"] in offered and not any(l.startswith("ATClosed") for l in offered),
          ([l for l in offered if l.startswith("AT")],))
    if offer() is not None:
        offer().reject()  # "Later"
    settle(300)
    type(store)(store.root, owner="%d:1" % crashed_pid).mark_recovered(crashed)  # cleanup of the seeded record
    close_all()


ALL = {"B4128": b4128, "B4129": b4129, "B4132": b4132, "B3769": b3769, "B4126": b4126}
for row in ROWS:
    print("=== %s" % row, flush=True)
    trace("=== %s" % row)
    try:
        ALL[row]()
    except Exception:  # noqa: BLE001 - a crash in a row is a failed check
        traceback.print_exc()
        check("%s ran to its end" % row, False)
        try:
            close_all()
        except Exception:  # noqa: BLE001
            pass
print("P27AT ROWS GUI: %d pass, %d fail%s" % (len(passed), len(failed), (" -- " + "; ".join(failed)) if failed else ""),
      flush=True)
