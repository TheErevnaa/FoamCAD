# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: the Volume Extract review panel on a real selection (G1, CF-4 / CR-12).

Q10-lite manifold (spherical plenum, three ports, a blind branch) as a native
Part::Feature, selected, Volume Extract opened from its command. Drives the
panel as a user would: Detect openings (nothing pre-ticked), tick two caps, seed
at an opening, Check for leaks (the third opening is named, drawn, zoomed to),
tick the third, preview, Enter commits one undo step, Undo/Redo, and Esc on a
second open commits nothing.

Run only in the serialized GUI evidence lane::

    python Distribution/gui_evidence.py --script Test/volume_extract_gui_check.py
"""

import json
import math
import os
import tempfile
import sys
import traceback
from pathlib import Path

import FoamApp
import FoamGui
import Part
from FoamApp import Vector as V
from PySide6 import QtCore, QtTest, QtWidgets

from Gui.commands import session
from foamcad.facade import LifecycleState

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _volume_fixtures as fx  # noqa: E402

OUTPUT = Path(os.environ.get("FOAMCAD_VOLUME_GUI_OUT") or (
    Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-volume_extract_gui_check"))))
PASSES = []
FAILURES = []

R_PLENUM, R_PORT, HALF = 15.0, 4.0, 60.0


def check(condition, label):
    print("  [%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
    (PASSES if condition else FAILURES).append(label)


def screenshot(window, name):
    FoamGui.updateGui()
    path = OUTPUT / name
    check(window.grab().save(str(path)), "saved " + name)
    return str(path)


def cyl(radius, length, direction):
    return Part.makeCylinder(radius, length, V(0, 0, 0), V(*direction))


def manifold():
    block = Part.makeBox(2 * HALF, 2 * HALF, 2 * HALF, V(-HALF, -HALF, -HALF))
    return block.cut([Part.makeSphere(R_PLENUM), cyl(R_PORT, HALF + 10, (1, 0, 0)),
                      cyl(R_PORT, HALF + 10, (-1, 0, 0)), cyl(R_PORT, HALF + 10, (0, 1, 0)),
                      cyl(R_PORT, 40.0, (0, 0, 1))])


EXPECTED = fx.plenum_volume(R_PLENUM, R_PORT, [HALF, HALF, HALF, 40.0])


GAP = 0.05


def gapped_box():
    """BUG-460: an open box (top left off) whose +X wall sits GAP mm off its neighbours, so the
    opening loop is unclosed until the walls are sewn at a tolerance above GAP."""
    box = Part.makeBox(40.0, 40.0, 40.0)
    faces = []
    for face in box.Faces:
        c = face.CenterOfMass
        if abs(c.z - 40.0) < 1e-6:
            continue  # the open top
        if abs(c.x - 40.0) < 1e-6:
            face = face.copy()
            face.translate(V(GAP, 0, 0))
        faces.append(face)
    return Part.Compound(faces)


def num(q):
    """A spin box value as mm: a plain number, or a Quantity read via its string."""
    if isinstance(q, (int, float)):
        return float(q)
    return float(FoamApp.Units.Quantity(str(q)).getValueAs("mm"))


def pump(n=5):
    for _ in range(n):
        QtWidgets.QApplication.processEvents()
        FoamGui.updateGui()


def wait_until(predicate, ms=30000):
    """Pump the event loop until `predicate` holds (the preview, a commit and detection run in the
    background since PLAN-024); True when it did."""
    waited = 0
    while waited < ms:
        pump()
        try:
            if predicate():
                return True
        except RuntimeError:
            pass
        QtTest.QTest.qWait(100)
        waited += 100
    return False


def gen(document, label):
    """[diag] the document's model-change count (what makes an open tool stale), after *label*."""
    from Gui.model_state import generation
    print("  [diag] generation after %s: %s" % (label, generation(document)), flush=True)


def preview_outcome(dock):
    """BUG-3173: run the panel's preview and return its outcome once the background job lands."""
    landed, chained = [], getattr(dock, "_foamcad_preview_done", None)

    def done(outcome):
        landed.append(outcome)
        if chained is not None:
            chained(outcome)

    dock._foamcad_preview_done = done
    try:
        # the panel refuses a preview while an earlier one (the tick's, the leak check's) is still running: the
        # outcome that lands then is that earlier job's, so ask again once it is in
        for attempt in range(3):
            del landed[:]
            first = dock._foamcad_preview()
            if first is not None and not hasattr(first, "done"):
                landed.append(first)  # ran inline
            # a RUNNING outcome says the exact preview goes on in the background; its own outcome follows
            wait_until(lambda: any(_status(o) != "RUNNING" for o in landed), 60000)
            outcome = next((o for o in landed if _status(o) != "RUNNING"), landed[0] if landed else None)
            if _status(outcome) == "PLANNED":
                break
            status = dock.findChild(QtWidgets.QLabel, "FoamCADOptionsStatus")
            print("  [diag] preview attempt %d: outcome %r, status %r"
                  % (attempt + 1, getattr(outcome, "status", outcome), status.text() if status else None), flush=True)
    finally:
        dock._foamcad_preview_done = chained
    return next((o for o in landed if _status(o) != "RUNNING"), landed[0] if landed else None)


def _status(outcome):
    return str(getattr(getattr(outcome, "status", None), "value", ""))


def open_panel(window, wall):
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(wall.Document.Name, wall.Name)
    FoamGui.runCommand("FoamCAD_VolumeExtract", 0)
    pump()
    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    return dock, getattr(dock, "_foamcad_volume_panel", None)


def tick(panel, pid, on=True):
    for row in range(panel.openings.count()):
        item = panel.openings.item(row)
        if item.data(QtCore.Qt.UserRole) == pid:
            item.setCheckState(QtCore.Qt.Checked if on else QtCore.Qt.Unchecked)
            return item
    return None


def camera_position():
    cam = FoamGui.ActiveDocument.ActiveView.getCameraNode()
    return tuple(cam.position.getValue().getValue())


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    window = FoamGui.getMainWindow()
    document = FoamApp.newDocument("VolumeGui")
    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance")
    original_background = prefs.GetBool("BackgroundPreview", True)
    prefs.SetBool("BackgroundPreview", False)
    images = {}
    try:
        wall = document.addObject("Part::Feature", "Manifold")
        wall.Shape = manifold()
        document.recompute()
        from Gui.history_observer import install as install_history
        session(document)
        install_history().reconcile(document, "Volume fixture")
        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        view.fitAll()
        before = {o.Name for o in document.Objects}
        head = session(document).head

        dock, panel = open_panel(window, wall)
        check(dock is not None and dock.isVisible() and panel is not None,
              "Volume Extract opens the Options card with the review header")
        if panel is None:
            return
        for name in ("FoamCADVolumeDetect", "FoamCADVolumeOpenings", "FoamCADVolumeSeedPick",
                     "FoamCADVolumeSeedOpening", "FoamCADVolumeLeaks", "FoamCADVolumeZoom",
                     "FoamCADVolumeCheckLeaks"):
            check(dock.findChild(QtCore.QObject, name) is not None, "widget " + name)
        dock._foamcad_preview_timer.stop()

        gen(document, "open")
        panel.detect_button.click()
        wait_until(lambda: panel.openings.count() == 3)
        gen(document, "detect")
        count = panel.openings.count()
        check(count == 3, "Detect openings lists the three ports (got %d)" % count)
        texts = [panel.openings.item(i).text() for i in range(count)]
        check(all(t.startswith("Manifold:O") for t in texts), "rows carry the opening ids: %s" % texts)
        check(all(panel.openings.item(i).checkState() == QtCore.Qt.Unchecked for i in range(count)),
              "nothing is accepted for the user")
        check(not panel.state.params(), "no caps_accepted until ticked")
        check({o.Name for o in document.Objects} == before and session(document).head == head,
              "detection changed neither the document nor the revision")
        check(panel.overlay.active, "proposal loops are drawn in the view")
        panel.openings.itemEntered.emit(panel.openings.item(0))
        pump()
        check(panel.overlay.active, "hovering a row highlights its loop")
        images["detected"] = screenshot(window, "volume-detected.png")

        tick(panel, "Manifold:O1")
        tick(panel, "Manifold:O2")
        dock._foamcad_preview_timer.stop()
        check(panel.state.params().get("caps_accepted") == ["Manifold:O1", "Manifold:O2"],
              "ticking sets caps_accepted: %s" % panel.state.params())
        panel.openings.setCurrentRow(0)
        panel.seed_from_opening.click()
        pump()
        gen(document, "seed at opening")
        values = dock._foamcad_values()
        check(values["use_seed"], "seed at opening switches the seed on")
        seed = [num(values[k])
                for k in ("seed_x", "seed_y", "seed_z")]
        check(math.hypot(*seed) < HALF, "seed lies inside the part: %s" % seed)
        check(not wall.Shape.isInside(V(*seed), 1e-6, True),
              "BUG-463: the seed is in open space, not in wall material")
        # BUG-463: a face pick puts the seed on the fluid side of the face, clear of every wall.
        sphere = next(i for i, f in enumerate(wall.Shape.Faces, 1) if type(f.Surface).__name__ == "Sphere")
        panel.picker.arm()
        panel.picker.addSelection(document.Name, wall.Name, "Face%d" % sphere, (0.0, 0.0, -R_PLENUM))
        pump()
        picked = [num(dock._foamcad_values()[k]) for k in ("seed_x", "seed_y", "seed_z")]
        check(not wall.Shape.isInside(V(*picked), 1e-6, True) and math.hypot(*picked) < R_PLENUM,
              "BUG-463: a picked plenum wall seeds inside the plenum: %s" % picked)
        gen(document, "face pick")
        panel.leak_button.click()
        pump()
        gen(document, "leak check")
        check(panel.leak_list.count() == 1, "Check for leaks lists one leak (got %d)" % panel.leak_list.count())
        text = panel.leak_list.item(0).text() if panel.leak_list.count() else ""
        check("opening Manifold:O3" in text, "the leak names the open port: %r" % text)
        panel.leak_list.setCurrentRow(0)
        pump()
        before_cam = camera_position()
        panel.zoom_button.click()
        pump()
        check(math.dist(before_cam, camera_position()) > 1e-3, "Zoom to leak moves the camera")
        images["leak"] = screenshot(window, "volume-leak.png")
        check({o.Name for o in document.Objects} == before and session(document).head == head,
              "leak check is a dry run: nothing committed")

        tick(panel, "Manifold:O3")
        pump()
        dock._foamcad_preview_timer.stop()
        panel.leak_button.click()
        pump()
        gen(document, "second leak check")
        check(panel.leak_list.count() == 0, "with all three accepted there is no leak")
        planned = preview_outcome(dock)
        check(planned is not None and planned.status is LifecycleState.PLANNED,
              "Preview plans the extraction (%s)" % getattr(planned, "message", None))
        check({o.Name for o in document.Objects} == before and session(document).head == head,
              "preview leaves the model and revision unchanged")
        images["preview"] = screenshot(window, "volume-preview.png")

        spin = dock._foamcad_fields["leak_max_gap"][0]
        spin.setFocus()
        QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Return)
        wait_until(lambda: any(o.Name.startswith("Fluid") for o in document.Objects))
        pump(20)
        new = [o for o in document.Objects if o.Name not in before]
        fluids = [o for o in new if o.Name.startswith("Fluid")]
        check(len(fluids) == 1, "Enter commits one fluid volume (new objects: %s)" % [o.Name for o in new])
        if fluids:
            v = fluids[0].Shape.Volume
            check(abs(v - EXPECTED) / EXPECTED < 1e-6,
                  "fluid volume %.6f matches closed form %.6f" % (v, EXPECTED))
        still = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        if still is not None and still.isVisible():  # D9 (C14): the tool stays open after Enter; Esc closes it
            # the re-armed tool has a fresh panel (the one read above is gone): Esc goes to the dock's focus
            QtWidgets.QApplication.setActiveWindow(window)
            QtTest.QTest.keyClick(still.focusWidget() or still, QtCore.Qt.Key_Escape)
            wait_until(lambda: window.findChild(QtWidgets.QDockWidget, "FoamCADOptions") is None
                       or not window.findChild(QtWidgets.QDockWidget, "FoamCADOptions").isVisible(), 5000)
        check(not panel.overlay.active, "the overlay is gone once the panel closes")
        images["done"] = screenshot(window, "volume-done.png")
        document.undo()
        pump()
        check({o.Name for o in document.Objects} == before, "one Undo removes the fluid")
        document.redo()
        pump()
        check(len([o for o in document.Objects if o.Name.startswith("Fluid")]) == 1, "one Redo restores it")
        document.undo()
        pump()

        dock, panel = open_panel(window, wall)
        panel.detect_button.click()
        wait_until(lambda: panel.openings.count() == 3)
        tick(panel, "Manifold:O1")
        check(panel.overlay.active, "second open: overlay drawn")
        QtTest.QTest.keyClick(panel.openings, QtCore.Qt.Key_Escape)
        pump(10)
        gone = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check(gone is None or not gone.isVisible(), "Esc closes the panel")
        check(not panel.overlay.active, "Esc clears the overlay")
        check({o.Name for o in document.Objects} == before, "Esc committed nothing")

        # BUG-460: a hairline gap leaves the opening loop unclosed; Close gaps sews it and re-detects.
        gapped = document.addObject("Part::Feature", "Gapped")
        gapped.Shape = gapped_box()
        document.recompute()
        dock, panel = open_panel(window, gapped)
        check(dock is not None and panel is not None, "BUG-460: panel opens on the gapped shell")
        if panel is not None:
            check(dock.findChild(QtCore.QObject, "FoamCADVolumeCloseGaps") is not None
                  and "tolerance" in dock._foamcad_fields,
                  "BUG-460: Close gaps button and Sew tolerance field exist")
            # A6-22: the panel detects when it opens, so Close gaps follows that first detect: it is on
            # only when a loop has a measured gap (BUG-460 r2: the hairline gap now has one).
            from foamcad.cfd import volume_review as vr  # noqa: PLC0415

            wait_until(lambda: panel.openings.count() or panel.close_gaps_button.isEnabled())
            check(panel.close_gaps_button.isEnabled()
                  == (vr.recommended_sew_tolerance(panel.state.proposals) is not None),
                  "BUG-460: Close gaps follows the open-time detect (on only with a measured gap)")
            panel.detect_button.click()
            wait_until(lambda: panel.close_gaps_button.isEnabled() or panel.openings.count())
            check(panel.close_gaps_button.isEnabled(),
                  "BUG-460: Detect finds an unclosed loop and enables Close gaps")
            panel.close_gaps_button.click()
            wait_until(lambda: not panel.close_gaps_button.isEnabled())
            tol = num(dock._foamcad_values().get("tolerance", 0))
            check(tol >= GAP, "BUG-460: Close gaps sets the Sew tolerance to >= the gap (%s)" % tol)
            check(panel.openings.count() >= 1 and not panel.close_gaps_button.isEnabled(),
                  "BUG-460: re-detect at that tolerance lists a closed opening (%d rows)" % panel.openings.count())
            QtTest.QTest.keyClick(panel.openings, QtCore.Qt.Key_Escape)
            pump(10)
    finally:
        prefs.SetBool("BackgroundPreview", original_background)
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(document.Name)
        (OUTPUT / "result.json").write_text(json.dumps({
            "passes": PASSES, "failures": FAILURES, "images": images}, indent=2) + "\n", encoding="utf-8")


try:
    main()
except Exception:
    FAILURES.append("GUI check raised")
    print("  [FAIL] GUI check raised", flush=True)
    traceback.print_exc()

print("VOLUME GUI: %d pass / %d fail" % (len(PASSES), len(FAILURES)), flush=True)
