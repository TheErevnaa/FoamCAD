# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: Symmetry Cut, Periodic Sector and Midsurface (CF-7, wave B / B7).

Each tool is opened from its registered command on a real selection and driven through the
Options card on the values the panel sends BY DEFAULT (defaults are where A7's bug hid):

  * SYMMETRY   box minus a centred sphere, inlet/outlet named; Symmetry Cut at the default
               plane XZ / offset (the body centre) / keep positive. Preview is a dry run
               (nothing in the document changes); Enter commits ONE undo step; the cut face
               is a symmetry region, the named inlet follows its face; Undo removes it all.
               Esc cancels and commits nothing. An off-centre sphere is refused with the
               measured asymmetry and nothing changes.
  * PERIODIC   four posts on a ring, centred ON the 0 and 90 degree planes. Defaults (Z axis,
               90 degrees, start 0): quarter volume, two periodic_side regions of two faces
               each paired as a periodic interface, one undo step. A 3-post ring at the 90
               degree default is refused with the reason.
  * MIDSURFACE plate with a hole at defaults: one patch at mid thickness, source untouched,
               thin_wall region, one undo step. A tube is refused (curved walls).

Run only in the serialized GUI evidence lane::

    python Distribution/gui_evidence.py --script Test/cfd_cuts_gui_check.py
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended

from job_wait import preview_result, resolve, wait_idle  # noqa: E402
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

from Gui.commands import _REGISTERED_COMMANDS, invoke, session
from foamcad.facade import LifecycleState, Quantity

OUTPUT = Path(os.environ.get("FOAMCAD_B7_GUI_OUT") or (
    Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-cfd_cuts_gui_check"))))
PASSES = []
FAILURES = []


def check(condition, label):
    print("  [%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
    (PASSES if condition else FAILURES).append(label)


def pump(n=8):
    for _ in range(n):
        QtWidgets.QApplication.processEvents()
        FoamGui.updateGui()
    wait_idle()


def shot(window, name):
    pump()
    path = OUTPUT / name
    check(window.grab().save(str(path)), "saved " + name)
    return str(path)


def rel(a, b):
    return abs(a - b) / max(abs(b), 1e-12)


def feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def settle_session(doc, label):
    from Gui.history_observer import install as install_history
    session(doc)
    install_history().reconcile(doc, label)


def select(doc, *names):
    FoamGui.Selection.clearSelection()
    for n in names:
        FoamGui.Selection.addSelection(doc.Name, n)
    pump()


def open_tool(window, command):
    FoamGui.runCommand(command, 0)
    pump(10)
    dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    ok = dock is not None and dock.isVisible()
    check(ok, "%s opens the Options card" % command)
    if ok and dock._foamcad_preview_timer is not None:
        dock._foamcad_preview_timer.stop()
    return dock if ok else None


def set_field(dock, name, value):
    widget = dock._foamcad_fields[name][0]
    if isinstance(widget, QtWidgets.QCheckBox):
        widget.setChecked(bool(value))
    elif isinstance(widget, QtWidgets.QComboBox):
        widget.setCurrentIndex(widget.findText(str(value)))
    elif isinstance(widget, QtWidgets.QLineEdit):
        widget.setText(str(value))
    else:
        widget.setValue(value)
    dock._foamcad_preview_timer.stop()


def card_closed(window):
    gone = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    return gone is None or not gone.isVisible()


def press(widget, key):
    widget.setFocus()
    QtTest.QTest.keyClick(widget, key)
    pump(25)


def confirm(dock, name, window):
    """Enter twice: on an untouched form the first one only asks for a value (D5, BUG-3589), the second applies."""
    press(dock._foamcad_fields[name][0], QtCore.Qt.Key_Return)
    check(not card_closed(window), "the first Enter on an untouched form only asks for a value")
    press(dock._foamcad_fields[name][0], QtCore.Qt.Key_Return)


def first_field(dock):
    return next(iter(dock._foamcad_fields.values()))[0]


def regions_by_role(doc):
    facade = session(doc)
    out = {}
    for region in facade._regions.regions_for_revision(facade.head):
        out.setdefault(region.role.value, []).append(region)
    return facade, out


def members(facade, region):
    return list(facade._regions.membership(region.sem_id, facade.head).members)


def new_objects(doc, before):
    return [o for o in doc.Objects if o.Name not in before]


def fluid_box_sphere(doc, sphere_y):
    feature(doc, "Enclosure", Part.makeBox(100, 40, 40))
    feature(doc, "Ball", Part.makeSphere(8.0, V(50, sphere_y, 20)))
    settle_session(doc, "fixture")
    r = _settled(invoke("CFD.SUBTRACT_OBSTACLE", enclosure="Enclosure", obstacle="Ball", name="Fluid"))
    fluid = doc.getObject("Fluid")
    inlet = next(i for i, f in enumerate(fluid.Shape.Faces, 1)
                 if abs(f.BoundBox.XMin) < 1e-9 and abs(f.BoundBox.XMax) < 1e-9)
    _settled(invoke("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=["Fluid.Face%d" % inlet]))
    return r, fluid


def symmetry(window, images):
    print("\nSYMMETRY CUT")
    doc = FoamApp.newDocument("CutsSymmetry")
    try:
        r, fluid = fluid_box_sphere(doc, 20.0)
        check(r is not None and r.succeeded and fluid is not None, "fixture: box minus a centred sphere")
        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        view.fitAll()
        v_total = fluid.Shape.Volume
        command = _REGISTERED_COMMANDS["FoamCAD_SymmetryCut"]
        select(doc, "Fluid")
        check(command.IsActive(), "Symmetry Cut button is enabled on a selected solid")
        before = {o.Name for o in doc.Objects}
        head = session(doc).head
        dock = open_tool(window, "FoamCAD_SymmetryCut")
        if dock is None:
            return
        check(set(dock._foamcad_fields) == {"plane", "offset", "keep", "region_name", "name",
                                            "verify_symmetry",
                                            "plane_from", "normal_x", "normal_y", "normal_z"},  # A6-04 / Custom
              "every option is visible: %s" % sorted(dock._foamcad_fields))
        defaults = {n: dock._foamcad_values()[n] for n in dock._foamcad_fields}
        check(defaults["plane"] == "XZ" and defaults["keep"] == "positive"
              and defaults["verify_symmetry"] is True, "defaults: %s" % defaults)
        offset = defaults["offset"]
        check(abs(float(getattr(offset, "value", offset)) - 20.0) < 1e-9,
              "default offset is the body centre, 20 mm (%r)" % (offset,))
        planned = preview_result(dock)
        check(planned is not None and planned.status is LifecycleState.PLANNED,
              "Preview plans the cut (%s)" % getattr(planned, "message", None))
        check({o.Name for o in doc.Objects} == before and session(doc).head == head,
              "preview is a dry run: document and revision unchanged")
        images["symmetry"] = shot(window, "symmetry-cut-options.png")

        press(first_field(dock), QtCore.Qt.Key_Escape)
        check(card_closed(window), "Esc closes the card")
        check({o.Name for o in doc.Objects} == before and session(doc).head == head,
              "Esc committed nothing")

        select(doc, "Fluid")
        dock = open_tool(window, "FoamCAD_SymmetryCut")
        confirm(dock, "offset", window)
        check(card_closed(window), "Enter commits and closes the card")
        added = new_objects(doc, before)
        result = doc.getObject("SymmetryHalf")
        check(result is not None, "result object SymmetryHalf (new: %s)" % [o.Name for o in added])
        if result is None:
            return
        want = v_total / 2.0
        check(rel(result.Shape.Volume, want) < 1e-6 and result.Shape.isValid(),
              "half volume %.6f vs %.6f" % (result.Shape.Volume, want))
        facade, roles = regions_by_role(doc)
        sym = roles.get("symmetry", [])
        check(len(sym) == 1, "one symmetry region (%d)" % len(sym))
        faces = [result.Shape.getElement(m.subelement) for r_ in sym for m in members(facade, r_)]
        area = sum(f.Area for f in faces)
        check(bool(faces) and rel(area, 100 * 40 - math.pi * 64) < 1e-6
              and all(abs(f.BoundBox.YMin - 20) < 1e-6 and abs(f.BoundBox.YMax - 20) < 1e-6 for f in faces),
              "symmetry patch is the plane section, area %.4f" % area)
        inlet = roles.get("inlet", [])
        ifaces = [doc.getObject(m.object_name).Shape.getElement(m.subelement)
                  for r_ in inlet for m in members(facade, r_)]
        check(len(inlet) == 1 and bool(ifaces) and all(abs(f.BoundBox.XMax) < 1e-9 for f in ifaces)
              and rel(sum(f.Area for f in ifaces), 800.0) < 1e-6,
              "the named inlet followed its face to the half domain (800 mm2)")
        images["symmetry_done"] = shot(window, "symmetry-cut-done.png")
        doc.undo()
        pump()
        facade, roles = regions_by_role(doc)
        check({o.Name for o in doc.Objects} == before and "symmetry" not in roles,
              "one Undo removes the cut and its symmetry region")

        # Refusal on an asymmetric domain, through the same panel.
        doc2 = FoamApp.newDocument("CutsSymmetryOff")
        try:
            fluid_box_sphere(doc2, 25.0)
            before2 = {o.Name for o in doc2.Objects}
            select(doc2, "Fluid")
            dock = open_tool(window, "FoamCAD_SymmetryCut")
            result = resolve(dock._foamcad_apply())
            msg = (getattr(result, "message", "") or "")
            check(result is not None and not result.succeeded and "not symmetric" in msg
                  and "verify_symmetry" in msg, "asymmetric domain refused with the way out: %s" % msg[:160])
            check({o.Name for o in doc2.Objects} == before2, "the refusal changed nothing")
            set_field(dock, "verify_symmetry", False)
            result = resolve(dock._foamcad_apply())
            check(result is not None and result.succeeded,
                  "Verify off asserts the symmetry and cuts (%s)" % getattr(result, "message", None))
        finally:
            FoamGui.Selection.clearSelection()
            FoamApp.closeDocument(doc2.Name)
    finally:
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(doc.Name)


def post_ring(doc, count, step):
    ring = Part.makeCylinder(50.0, 20.0).cut(Part.makeCylinder(10.0, 20.0))
    feature(doc, "Ring", ring)
    posts = [Part.makeCylinder(3.0, 20.0, V(30 * math.cos(math.radians(step * k)),
                                            30 * math.sin(math.radians(step * k)), 0))
             for k in range(count)]
    feature(doc, "Posts", Part.Compound(posts))
    settle_session(doc, "fixture")
    return invoke("CFD.SUBTRACT_OBSTACLE", enclosure="Ring", obstacle="Posts", name="Fluid")


def periodic(window, images):
    print("\nPERIODIC SECTOR")
    doc = FoamApp.newDocument("CutsPeriodic")
    try:
        r = _settled(post_ring(doc, 4, 90.0))
        fluid = doc.getObject("Fluid")
        check(r is not None and r.succeeded and fluid is not None, "fixture: ring minus four posts")
        total = fluid.Shape.Volume
        FoamGui.activeDocument().activeView().viewAxonometric()
        FoamGui.activeDocument().activeView().fitAll()
        before = {o.Name for o in doc.Objects}
        head = session(doc).head
        select(doc, "Fluid")
        dock = open_tool(window, "FoamCAD_PeriodicSector")
        if dock is None:
            return
        expected = {"axis", "angle", "start", "region_name", "base_x", "base_y", "base_z", "name",
                    "verify_periodicity", "axis_from"}  # A6-04: axis from a picked face or edge
        check(set(dock._foamcad_fields) == expected, "every option is visible: %s" % sorted(dock._foamcad_fields))
        values = dock._foamcad_values()
        angle = values["angle"]
        check(values["axis"] == "Z" and abs(float(getattr(angle, "value", angle)) - 90.0) < 1e-9
              and values["verify_periodicity"] is True, "defaults: Z axis, 90 deg, verify on")
        planned = preview_result(dock)
        check(planned is not None and planned.status is LifecycleState.PLANNED,
              "Preview plans the sector (%s)" % getattr(planned, "message", None))
        check({o.Name for o in doc.Objects} == before and session(doc).head == head,
              "preview is a dry run")
        images["periodic"] = shot(window, "periodic-sector-options.png")
        press(first_field(dock), QtCore.Qt.Key_Escape)
        check(card_closed(window) and {o.Name for o in doc.Objects} == before, "Esc commits nothing")

        select(doc, "Fluid")
        dock = open_tool(window, "FoamCAD_PeriodicSector")
        confirm(dock, "angle", window)
        check(card_closed(window), "Enter commits and closes the card")
        sector = doc.getObject("PeriodicSector")
        check(sector is not None, "result object PeriodicSector")
        if sector is None:
            return
        check(rel(sector.Shape.Volume, total / 4.0) < 1e-6 and sector.Shape.isValid()
              and len(sector.Shape.Solids) == 1, "quarter volume %.6f vs %.6f"
              % (sector.Shape.Volume, total / 4.0))
        facade, roles = regions_by_role(doc)
        sides = roles.get("periodic_side", [])
        counts = sorted(len(members(facade, s)) for s in sides)
        check(len(sides) == 2 and counts == [2, 2], "two periodic_side regions of two faces each %s" % counts)
        pairs = [r_ for r_ in facade._regions.published_regions(facade.head) if getattr(r_, "pair", None)]
        check(len(pairs) == 1 and pairs[0].pair.kind == "cyclic", "paired as one periodic (cyclic) interface")
        images["periodic_done"] = shot(window, "periodic-sector-done.png")
        doc.undo()
        pump()
        facade, roles = regions_by_role(doc)
        check({o.Name for o in doc.Objects} == before and "periodic_side" not in roles,
              "one Undo removes the sector, the sides and the pairing")

        doc2 = FoamApp.newDocument("CutsPeriodicOff")
        try:
            _settled(post_ring(doc2, 3, 120.0))
            before2 = {o.Name for o in doc2.Objects}
            select(doc2, "Fluid")
            dock = open_tool(window, "FoamCAD_PeriodicSector")
            result = resolve(dock._foamcad_apply())
            msg = (getattr(result, "message", "") or "")
            check(result is not None and not result.succeeded and "not periodic" in msg,
                  "a 3-post ring at the 90 degree default is refused: %s" % msg[:160])
            check({o.Name for o in doc2.Objects} == before2, "the refusal changed nothing")
            set_field(dock, "angle", 120.0)
            result = resolve(dock._foamcad_apply())
            check(result is not None and result.succeeded,
                  "angle 120 is accepted (%s)" % getattr(result, "message", None))
        finally:
            FoamGui.Selection.clearSelection()
            FoamApp.closeDocument(doc2.Name)
    finally:
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(doc.Name)


def midsurface(window, images):
    print("\nMIDSURFACE")
    doc = FoamApp.newDocument("CutsMidsurface")
    try:
        plate = feature(doc, "Plate", Part.makeBox(60, 40, 2).cut(Part.makeCylinder(5.0, 2.0, V(30, 20, 0))))
        settle_session(doc, "fixture")
        FoamGui.activeDocument().activeView().viewAxonometric()
        FoamGui.activeDocument().activeView().fitAll()
        volume = plate.Shape.Volume
        before = {o.Name for o in doc.Objects}
        head = session(doc).head
        select(doc, "Plate")
        dock = open_tool(window, "FoamCAD_Midsurface")
        if dock is None:
            return
        check(set(dock._foamcad_fields) == {"max_thickness", "region_name", "name"},
              "every option is visible: %s" % sorted(dock._foamcad_fields))
        planned = preview_result(dock)
        check(planned is not None and planned.status is LifecycleState.PLANNED,
              "Preview plans the extraction (%s)" % getattr(planned, "message", None))
        check({o.Name for o in doc.Objects} == before and session(doc).head == head, "preview is a dry run")
        images["midsurface"] = shot(window, "midsurface-options.png")
        press(first_field(dock), QtCore.Qt.Key_Escape)
        check(card_closed(window) and {o.Name for o in doc.Objects} == before, "Esc commits nothing")

        select(doc, "Plate")
        dock = open_tool(window, "FoamCAD_Midsurface")
        confirm(dock, "region_name", window)
        check(card_closed(window), "Enter commits and closes the card")
        out = doc.getObject("Midsurface")
        check(out is not None, "result object Midsurface")
        if out is None:
            return
        area = 60 * 40 - math.pi * 25
        check(len(out.Shape.Faces) == 1 and rel(out.Shape.Area, area) < 1e-6
              and abs(out.Shape.BoundBox.ZMin - 1.0) < 1e-9, "one patch of area %.4f at z=1" % out.Shape.Area)
        check(rel(plate.Shape.Volume, volume) < 1e-12, "the plate is unchanged")
        facade, roles = regions_by_role(doc)
        check(len(roles.get("thin_wall", [])) == 1, "one thin_wall region")
        images["midsurface_done"] = shot(window, "midsurface-done.png")
        doc.undo()
        pump()
        facade, roles = regions_by_role(doc)
        check({o.Name for o in doc.Objects} == before and "thin_wall" not in roles,
              "one Undo removes the patches and the region")

        feature(doc, "Tube", Part.makeCylinder(10.0, 40.0).cut(Part.makeCylinder(9.0, 40.0)))
        settle_session(doc, "tube")
        before_t = {o.Name for o in doc.Objects}
        select(doc, "Tube")
        dock = open_tool(window, "FoamCAD_Midsurface")
        result = resolve(dock._foamcad_apply())
        msg = (getattr(result, "message", "") or "")
        check(result is not None and not result.succeeded and "planar" in msg,
              "a tube is refused naming the limit: %s" % msg[:160])
        check({o.Name for o in doc.Objects} == before_t, "the refusal changed nothing")
        dock._foamcad_close()
        pump()
    finally:
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(doc.Name)


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    window = FoamGui.getMainWindow()
    images = {}
    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance")
    background = prefs.GetBool("BackgroundPreview", True)
    prefs.SetBool("BackgroundPreview", False)
    try:
        symmetry(window, images)
        periodic(window, images)
        midsurface(window, images)
    finally:
        prefs.SetBool("BackgroundPreview", background)
        (OUTPUT / "result.json").write_text(json.dumps({
            "passes": PASSES, "failures": FAILURES, "images": images}, indent=2) + "\n", encoding="utf-8")


try:
    main()
except Exception:
    FAILURES.append("GUI check raised")
    print("  [FAIL] GUI check raised", flush=True)
    traceback.print_exc()

print("B7 CFD CUTS GUI: %d pass / %d fail" % (len(PASSES), len(FAILURES)), flush=True)
