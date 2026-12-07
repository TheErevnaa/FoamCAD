# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI check, PLAN-027 step 6 lane AY.

- BUG-3762: on VentSmall (2172 faces) Pull typed 0.1 on the vent triangle Face56, Enter: DIRECT.OFFSET.FACE commits
  within 10 s of Enter (was 46 s), one undo step, and the body is the one the slow commit made (2176 faces, volume
  886896.782126 mm3, valid).
- BUG-4134: Measure, a wall of K08_shell picked, then Alt+clicks on the same spot about 0.6 s apart, two of them with
  the pointer already moved off when the press is read: every Alt+click steps to the next face under the press
  ("Face 2 of 4", "Face 3 of 4", ...) and keeps the picked wall.
- BUG-4135: Sketcher Horizontal on a line that carries Horizontal: the status bar's prompt zone shows the whole
  refusal, constraint number included, one second later; no constraint is added.

Fixtures are copies: AY_VSMALL (the BUG-3762 vents copy), the replay suite's `bodies` fixture.
Run: python Distribution/gui_evidence.py --script Test/p27_ay_rows_gui_check.py (the session record is the result).
"""
import os
import shutil
import sys
import tempfile
import time
import traceback

PASS = FAIL = 0
REPLAYS = os.environ.get("AY_REPLAYS", r"N:\FoamCAD\Plan\artifacts\plan-027-20261124\replays")
VSMALL = os.environ.get("AY_VSMALL", r"N:\FoamCAD\Plan\artifacts\plan-026-20261123\sessions\w3-M4\vsmall.FCStd")
SECTIONS = os.environ.get("AY_SECTIONS", "Offset,Behind,Refusal").split(",")
COMMIT_LIMIT_S = 10.0


def check(condition, label, detail=""):
    global PASS, FAIL
    PASS += int(bool(condition))
    FAIL += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""))
    sys.stdout.flush()


def offset_row(RC, AV):
    """BUG-3762."""
    import FoamApp
    import FoamGui
    from job_wait import jobs_idle, wait_idle

    folder = tempfile.mkdtemp(prefix="p27ay_")
    path = os.path.join(folder, "vsmall.FCStd")
    shutil.copy2(VSMALL, path)
    doc = FoamApp.openDocument(path)
    RC.pump(3000)
    vent = doc.getObject("VentSmall")
    check(len(vent.Shape.Faces) == 2172, "3762: VentSmall has 2172 faces", "%d" % len(vent.Shape.Faces))
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, vent.Name, "Face56")
    RC.pump(500)
    FoamGui.runCommand("FoamCAD_Pull")
    RC.pump(1000)
    dock = AV._dock("", 5000)
    undo0 = RC.undo_count(doc)
    with AV.OpLog() as log:
        AV._type_into(doc, RC.field(dock, "distance"), "0.1")
        RC.wait_for(lambda: not jobs_idle(), 1500, 50)
        wait_idle(300.0)
        RC.pump(500)
        cpu0, wall0 = time.process_time(), time.time()
        AV._enter(doc)
        AV._wait_commit(log, "DIRECT", 0, 300000)
        wall, cpu = time.time() - wall0, time.process_time() - cpu0
        done = [(d["op"], d["status"], d["line"][:160]) for d in log.done]
        wait_idle(120.0)
    RC.pump(1000)
    committed = [d for d in done if d[0] == "DIRECT.OFFSET.FACE" and d[1] == "COMMITTED"]
    check(bool(committed), "3762: Pull 0.1 on Face56 commits DIRECT.OFFSET.FACE", str(done))
    check(wall <= COMMIT_LIMIT_S, "3762: the commit lands within %g s of Enter" % COMMIT_LIMIT_S,
          "wall %.1f s, GUI-process CPU %.1f s" % (wall, cpu))
    result = next((o for o in doc.Objects if o.TypeId == "Part::FeaturePython" and o.Name.startswith("OffsetFace")),
                  None)
    shape = getattr(result, "Shape", None)
    faces = len(shape.Faces) if shape is not None else -1
    volume = shape.Volume if shape is not None and shape.Solids else 0.0
    check(faces == 2176 and abs(volume - 886896.782126) <= 1e-4,
          "3762: the result is the slow commit's body (2176 faces, 886896.782126 mm3)",
          "%d faces, %.6f mm3" % (faces, volume))
    check(shape is not None and shape.isValid(), "3762: the result is valid")
    check(RC.undo_count(doc) == undo0 + 1, "3762: one undo step", "%d -> %d" % (undo0, RC.undo_count(doc)))
    FoamApp.closeDocument(doc.Name)
    RC.pump(500)


def behind_row(RC, AV):
    """BUG-4134."""
    import FoamApp
    import FoamGui

    rep = RC.Replay("ay")
    doc = rep.open_fixture("bodies")
    shell = rep.by_label(doc, "K08_shell")
    centre = shell.Shape.BoundBox.Center
    outer = None
    for i, f in enumerate(shell.Shape.Faces, 1):
        if type(f.Surface).__name__ != "Plane":
            continue
        n = f.normalAt(0, 0)
        if abs(n.z) > 1e-6:
            continue
        if (f.CenterOfMass - centre).dot(n) > 0 and (outer is None or f.Area > outer[1]):
            outer = ("Face%d" % i, f.Area)
    FoamGui.runCommand("FoamCAD_Measure")
    RC.pump(1200)
    FoamGui.Selection.clearSelection()
    RC.pump(500)
    first = RC.view_pick(doc, shell, outer[0])
    point = first["point"]
    picked = (shell.Name, outer[0])
    RC.pump(1000)
    from PySide6 import QtCore, QtGui
    from Gui import input_tools

    _view, viewport = input_tools._view_widgets(doc)
    statuses, selections, parked = [], [], []
    for i in range(4):  # about 0.6 s apart; the 2nd and 4th press arrive with the pointer gone elsewhere
        RC.cursor_to(doc, point)
        if i % 2:
            QtGui.QCursor.setPos(viewport.mapToGlobal(QtCore.QPoint(8, 8)))
            RC.pump(50)
            view = FoamGui.getDocument(doc.Name).ActiveView
            parked.append([info.get("Component") for info in view.getObjectsInfo(view.getCursorPos()) or ()])
        RC.pointer(doc, {"action": "click", "point": point, "modifiers": ["alt"]})
        RC.pump(150)
        statuses.append(AV._status_bar()[:40])
        selections.append(RC.selection(doc))
    steps = [s.split(" (")[0] for s in statuses]
    count = steps[0].split(" of ")[-1] if " of " in steps[0] else "?"
    expected = ["Face %d of %s" % (2 + i, count) for i in range(3)]
    check(len(parked) == 2 and not any(parked), "4134: the moved pointer is off the body (what the cursor-read pick saw)",
          "faces under the parked cursor %s" % parked)
    check(steps[:3] == expected, "4134: fast Alt+clicks step Face 2, 3, 4 of the faces under the press",
          "statuses %s" % statuses)
    check(all(picked in [tuple(item) for item in sel] and len(sel) == 2 for sel in selections[:3]),
          "4134: each step keeps the picked wall and holds one face behind it", "selections %s" % selections)
    FoamGui.Control.closeDialog()
    RC.pump(500)
    FoamApp.closeDocument(doc.Name)
    RC.pump(500)


def refusal_row(RC, AV):
    """BUG-4135."""
    import FoamApp
    import FoamGui
    import Part
    import Sketcher

    doc = FoamApp.newDocument("AyRefusal")
    sk = doc.addObject("Sketcher::SketchObject", "HonH")
    sk.addGeometry(Part.LineSegment(FoamApp.Vector(0, 0, 0), FoamApp.Vector(20, 0, 0)), False)
    sk.addConstraint(Sketcher.Constraint("Horizontal", 0))
    doc.recompute()
    count0 = len(sk.Constraints)
    FoamGui.getDocument(doc.Name).setEdit(sk.Name)
    RC.pump(800)
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, sk.Name, "Edge1")
    RC.pump(200)
    with AV.ModalWatch() as watch:
        FoamGui.runCommand("Sketcher_ConstrainHorizontal")
        RC.pump(1000)
    from PySide6 import QtWidgets
    prompt = FoamGui.getMainWindow().statusBar().findChild(QtWidgets.QLabel, "FoamCADPromptZone")
    shown = prompt.text() if prompt is not None else ""
    full = getattr(prompt, "_full_text", "")
    bar = FoamGui.getMainWindow().statusBar()
    widths = [(w.objectName() or type(w).__name__, w.width(), (w.text()[:30] if hasattr(w, "text") else ""))
              for w in bar.findChildren(QtWidgets.QWidget) if w.isVisible() and w.parent() in (bar, prompt.parent())]
    print("status bar widgets: bar %d px %s" % (bar.width(), widths))
    wanted = "already horizontal (constraint 1)"
    check(prompt is not None and prompt.isVisible() and wanted in shown and "delete that constraint first" in shown,
          "4135: one second later the status bar shows the whole refusal with its constraint number",
          "prompt zone %r (full %r, %d px); status line %r; dialogs %s" % (
              shown, full, prompt.width() if prompt is not None else -1, AV._status_bar(), watch.texts()[:2]))
    check(len(sk.Constraints) == count0, "4135: no constraint added", "%d -> %d" % (count0, len(sk.Constraints)))
    FoamGui.getDocument(doc.Name).resetEdit()
    RC.pump(300)
    FoamApp.closeDocument(doc.Name)
    RC.pump(300)


def main():
    sys.path.insert(0, REPLAYS)
    import replay_common as RC
    import replay_av_rows as AV

    for name, row in (("Offset", offset_row), ("Behind", behind_row), ("Refusal", refusal_row)):
        if name not in SECTIONS:
            continue
        try:
            row(RC, AV)
        except Exception:  # noqa: BLE001 - one row's fault is that row's failure
            check(False, "%s: the row ran" % name, traceback.format_exc()[-1500:])
    print("RESULT: %d passed, %d failed" % (PASS, FAIL))
    sys.stdout.flush()


main()
