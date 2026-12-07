# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: the Interface Report panel (Q11) and port names in Volume Extract (Q10)
(G1 wave 2, CF-6 / CF-4 / CR-12).

Part A: a fluid, four solids (conformal plate, non-conformal block, overlapping spreader,
gapped lid) as native Part::Features, all selected, Interface Report opened from its
command. Checks the pair list and kinds, the unpaired detail, the overlap mark in the
view and Zoom, that Report is a dry run (document and revision unchanged), Done, and Esc.

Part B: the Q10 manifold (plenum, three ports, blind branch, sealed void). Volume Extract:
Detect, tick the three ports, name each, Done keeps the names as surface regions on the
extracted fluid's port faces; one Undo removes fluid and names.

Run only in the serialized GUI evidence lane::

    python Distribution/gui_evidence.py --script Test/q11_cht_gui_check.py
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
from job_wait import wait_idle  # noqa: E402

OUTPUT = Path(os.environ.get("FOAMCAD_Q11_GUI_OUT") or (
    Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-q11_cht_gui_check"))))
PASSES = []
FAILURES = []

R_PLENUM, R_PORT, R_VOID, HALF = 15.0, 4.0, 8.0, 60.0
PLENUM_VOLUME = fx.plenum_volume(R_PLENUM, R_PORT, [HALF, HALF, HALF, 40.0])
NAMES = {"Manifold:O1": "Supply West", "Manifold:O2": "Return North", "Manifold:O3": "Supply East"}


def check(condition, label):
    print("  [%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
    (PASSES if condition else FAILURES).append(label)


def screenshot(window, name):
    FoamGui.updateGui()
    path = OUTPUT / name
    check(window.grab().save(str(path)), "saved " + name)
    return str(path)


def pump(n=5):
    for _ in range(n):
        QtWidgets.QApplication.processEvents()
        FoamGui.updateGui()


def box(document, name, lo, size):
    obj = document.addObject("Part::Feature", name)
    obj.Shape = Part.makeBox(size[0], size[1], size[2], V(*lo))
    return obj


def cyl(radius, length, direction):
    return Part.makeCylinder(radius, length, V(0, 0, 0), V(*direction))


def manifold():
    block = Part.makeBox(2 * HALF, 2 * HALF, 2 * HALF, V(-HALF, -HALF, -HALF))
    return block.cut([Part.makeSphere(R_PLENUM), cyl(R_PORT, HALF + 10, (1, 0, 0)),
                      cyl(R_PORT, HALF + 10, (-1, 0, 0)), cyl(R_PORT, HALF + 10, (0, 1, 0)),
                      cyl(R_PORT, 40.0, (0, 0, 1)), Part.makeSphere(R_VOID, V(0, -35, -10))])


def select(document, names):
    FoamGui.Selection.clearSelection()
    for n in names:
        FoamGui.Selection.addSelection(document.Name, n)


def camera_position():
    cam = FoamGui.ActiveDocument.ActiveView.getCameraNode()
    return tuple(cam.position.getValue().getValue())


def row_of(panel, needle):
    for i in range(panel.pairs.count()):
        if needle in panel.pairs.item(i).text():
            return i
    return -1


def part_a(window, images):
    print("\nPART A: Interface Report")
    document = FoamApp.newDocument("InterfaceGui")
    try:
        box(document, "Fluid", (0, 0, 0), (40, 20, 10))
        box(document, "Plate", (0, 0, -5), (40, 20, 5))
        box(document, "Block", (10, 5, 10), (20, 10, 10))
        box(document, "Spreader", (30, 0, -8), (20, 20, 6))
        box(document, "Lid", (0, 0, 20.5), (40, 20, 5))
        document.recompute()
        from Gui.history_observer import install as install_history
        session(document)
        install_history().reconcile(document, "Interface fixture")
        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        view.fitAll()
        before = {o.Name: round(o.Shape.Volume, 6) for o in document.Objects}
        head = session(document).head

        select(document, ["Fluid", "Plate", "Block", "Spreader", "Lid"])
        FoamGui.runCommand("FoamCAD_InterfaceReport", 0)
        pump(10)
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        panel = getattr(dock, "_foamcad_interface_panel", None)
        check(dock is not None and dock.isVisible() and panel is not None,
              "Interface Report opens the Options card with the pair list")
        if panel is None:
            return
        for name in ("FoamCADInterfaceRun", "FoamCADInterfacePairs", "FoamCADInterfaceDetail",
                     "FoamCADInterfaceSummary", "FoamCADInterfaceZoom"):
            check(dock.findChild(QtCore.QObject, name) is not None, "widget " + name)
        check("tolerance" in dock._foamcad_fields and "max_gap" in dock._foamcad_fields,
              "tolerance and largest-gap fields are visible")
        texts = [panel.pairs.item(i).text() for i in range(panel.pairs.count())]
        check(panel.pairs.count() == 10, "10 pairs listed for 5 bodies (got %d)" % panel.pairs.count())
        for needle in ("Fluid / Plate: conformal", "Fluid / Block: non_conformal",
                       "Plate / Spreader: overlapping", "Block / Lid: gapped", "Fluid / Spreader: gapped"):
            check(any(t.startswith(needle) for t in texts), "row '%s'" % needle)
        summary = panel.summary.text()
        check("1 overlapping" in summary and "2 unpaired" in summary, "summary: " + summary.replace("\n", " "))
        check({o.Name: round(o.Shape.Volume, 6) for o in document.Objects} == before
              and session(document).head == head, "opening the panel changed neither bodies nor revision")

        row = row_of(panel, "Fluid / Block")
        panel.pairs.setCurrentRow(row)
        pump()
        detail = panel.detail.text()
        check("unpaired Fluid.Face" in detail and "25% covered" in detail and "unpaired Block.Face" in detail,
              "non-conformal detail names the unpaired faces: " + detail.replace("\n", " | "))

        row = row_of(panel, "Plate / Spreader")
        panel.pairs.setCurrentRow(row)
        pump()
        check("overlap 600" in panel.detail.text() and "owns" in panel.detail.text(),
              "overlap detail gives 600 mm3 and the ownership decision: " + panel.detail.text().replace("\n", " | "))
        check(panel.overlay.active, "the overlap is marked in the view")
        before_cam = camera_position()
        panel.zoom_button.click()
        pump()
        check(math.dist(before_cam, camera_position()) > 1e-3, "Zoom to pair moves the camera")
        images["report"] = screenshot(window, "interface-report.png")

        panel.run_button.click()
        pump()
        check(panel.pairs.count() == 10 and {o.Name for o in document.Objects} == set(before)
              and session(document).head == head, "Report again is a dry run: nothing committed")

        dock._foamcad_preview_timer.stop()
        spin = dock._foamcad_fields["tolerance"][0]
        spin.setFocus()
        QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Return)
        pump(20)
        wait_idle()  # BUG-3037: Done runs the command in a worker; the panel closes when it ends
        pump(20)
        # BUG-3039 / D9 C14: after Enter (Done) a tool may stay open and armed for the next pick ("Keep tool open"
        # starts ticked); the report is done when its overlay is gone, and the armed form is closed here.
        gone = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check(not panel.overlay.active, "the overlay is gone after Enter (Done)")
        if gone is not None and gone.isVisible() and getattr(gone, "_foamcad_close", None):
            gone._foamcad_close()
            pump(10)
        check({o.Name: round(o.Shape.Volume, 6) for o in document.Objects} == before,
              "Done recorded the report and changed no body (volumes identical)")
        check(all(len(document.getObject(n).Shape.Faces) == 6 for n in before),
              "no body was imprinted: every body still has 6 faces")

        select(document, ["Fluid", "Plate", "Block", "Spreader", "Lid"])
        FoamGui.runCommand("FoamCAD_InterfaceReport", 0)
        pump(10)
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        panel = getattr(dock, "_foamcad_interface_panel", None)
        panel.pairs.setCurrentRow(row_of(panel, "Plate / Spreader"))
        pump()
        QtTest.QTest.keyClick(panel.pairs, QtCore.Qt.Key_Escape)
        pump(10)
        gone = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check(gone is None or not gone.isVisible(), "Esc closes the panel")
        check(not panel.overlay.active, "Esc clears the overlay")
        check({o.Name for o in document.Objects} == set(before), "Esc committed nothing")

        select(document, ["Fluid"])
        FoamGui.runCommand("FoamCAD_InterfaceReport", 0)
        pump(10)
        gone = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check(gone is None or "Interface" not in gone.windowTitle(),
              "one body selected: refused, no panel opens")
    finally:
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(document.Name)


def part_b(window, images):
    print("\nPART B: port names in Volume Extract")
    document = FoamApp.newDocument("PortNamesGui")
    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance")
    original_background = prefs.GetBool("BackgroundPreview", True)
    prefs.SetBool("BackgroundPreview", False)
    try:
        wall = document.addObject("Part::Feature", "Manifold")
        wall.Shape = manifold()
        document.recompute()
        from Gui.history_observer import install as install_history
        session(document)
        install_history().reconcile(document, "Manifold fixture")
        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        view.fitAll()
        before = {o.Name for o in document.Objects}

        select(document, ["Manifold"])
        FoamGui.runCommand("FoamCAD_VolumeExtract", 0)
        pump(10)
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        panel = getattr(dock, "_foamcad_volume_panel", None)
        check(panel is not None, "Volume Extract opens")
        if panel is None:
            return
        check(dock.findChild(QtCore.QObject, "FoamCADVolumePortName") is not None, "widget FoamCADVolumePortName")
        dock._foamcad_preview_timer.stop()
        panel.detect_button.click()
        pump()
        ids = [panel.openings.item(i).data(QtCore.Qt.UserRole) for i in range(panel.openings.count())]
        check(ids == sorted(NAMES), "three ports detected: %s" % ids)
        for i, pid in enumerate(ids):
            item = panel.openings.item(i)
            item.setCheckState(QtCore.Qt.Checked)
            panel.openings.setCurrentRow(i)
            pump()
            panel.port_name.setText(NAMES[pid])
            panel.port_name.editingFinished.emit()
            pump()
        dock._foamcad_preview_timer.stop()
        check(panel.state.params().get("port_names") == NAMES, "state carries the names: %s" % panel.state.params())
        panel.openings.setCurrentRow(1)
        pump()
        check(panel.port_name.text() == NAMES["Manifold:O2"], "selecting a row shows its port name")
        panel.openings.setCurrentRow(0)
        panel.seed_from_opening.click()
        pump()
        dock._foamcad_preview_timer.stop()
        from job_wait import preview_result  # noqa: PLC0415
        planned = preview_result(dock)  # BUG-3037: the preview is scheduled; its outcome arrives later
        check(planned is not None and planned.status is LifecycleState.PLANNED,
              "Preview plans the named extraction (%s)" % getattr(planned, "message", None))
        check({o.Name for o in document.Objects} == before, "preview leaves the document unchanged")
        images["named"] = screenshot(window, "volume-port-names.png")

        spin = dock._foamcad_fields["leak_max_gap"][0]
        spin.setFocus()
        QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Return)
        pump(20)
        wait_idle()  # BUG-3037: Done runs the command in a worker; the panel closes when it ends
        pump(20)
        fluids = [o for o in document.Objects if o.Name.startswith("Fluid") and o.Name not in before]
        check(len(fluids) == 1, "Enter commits one fluid: %s" % [o.Name for o in document.Objects if o.Name not in before])
        if fluids:
            check(abs(fluids[0].Shape.Volume - PLENUM_VOLUME) / PLENUM_VOLUME < 1e-6,
                  "fluid volume %.6f matches closed form %.6f" % (fluids[0].Shape.Volume, PLENUM_VOLUME))
        facade = session(document)
        regions = {str(r.display_name) for r in facade._regions.regions_for_revision(facade.head)}
        check(set(NAMES.values()) <= regions, "the three port names are surface regions: %s" % sorted(regions))
        images["done"] = screenshot(window, "volume-port-names-done.png")
        document.undo()
        pump()
        facade = session(document)
        regions = {str(r.display_name) for r in facade._regions.regions_for_revision(facade.head)}
        check({o.Name for o in document.Objects} == before, "one Undo removes the fluid")
        check(not (set(NAMES.values()) & regions), "and the port names with it")
    finally:
        prefs.SetBool("BackgroundPreview", original_background)
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(document.Name)


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    window = FoamGui.getMainWindow()
    images = {}
    try:
        part_a(window, images)
        part_b(window, images)
    finally:
        (OUTPUT / "result.json").write_text(json.dumps({
            "passes": PASSES, "failures": FAILURES, "images": images}, indent=2) + "\n", encoding="utf-8")


try:
    main()
except Exception:
    FAILURES.append("GUI check raised")
    print("  [FAIL] GUI check raised", flush=True)
    traceback.print_exc()

print("Q11 GUI: %d pass / %d fail" % (len(PASSES), len(FAILURES)), flush=True)
