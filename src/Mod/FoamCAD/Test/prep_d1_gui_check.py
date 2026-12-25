# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live-Qt evidence for D1 (prep / heal / defeature), parity-completion wave D.

Drives, through the ribbon commands and docks on real selections (faces, a body, a shell), what the
D1 brief asks to be reachable from the GUI:

  R4-B2   Stitch's "Close gaps up to" field (and its in-canvas handle), preview, Esc, Enter + undo
  R4-m16  Remove Small Features: edge path (Collapse edges shorter than) and the one Minimum feature
  R4-B7   Merge Faces: angle + distance, live preview, one face fewer
  R4-B4   Remove Holes: blind vs through filter; a picked hole face + "similar holes"
  R4-C4   Defeature dock: one size; R4-m7 candidate list, untick keeps a feature, select highlights it
  R4-m62  Check dock: row click selects and frames the finding, severity filter, Min feature field
  R4-m11/m13/m14  Fill All Holes and Fix Topology on the Repair tab
  R4-B18  Import options: Prepare after import

Run:  python Distribution/gui_evidence.py --script Test/prep_d1_gui_check.py
"""

from __future__ import annotations

from job_wait import resolve, wait_idle  # noqa: E402
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import FoamApp
import FoamGui
import Part
from FoamApp import Vector as V
from PySide6 import QtCore, QtWidgets

# BUG-4901: the test machines set FOAMCAD_MCP_INPUT=1, with which FoamCAD opens Qt's own file dialog and never calls the
# static QFileDialog functions replaced below; the check then waited in that dialog. It is read at each dialog.
os.environ.pop("FOAMCAD_MCP_INPUT", None)

PASS = "  [PASS]"
FAIL = "  [FAIL]"
_failures = []


def check(condition, description):
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return bool(condition)


def settle(seconds=0.5):
    end = time.time() + seconds
    app = QtWidgets.QApplication.instance()
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)
    wait_idle()


def window():
    return FoamGui.getMainWindow()


def dock(name):
    return window().findChild(QtWidgets.QDockWidget, name)


def select(doc, obj, *subs):
    FoamGui.Selection.clearSelection()
    if subs:
        for sub in subs:
            FoamGui.Selection.addSelection(doc.Name, obj.Name, sub)
    else:
        FoamGui.Selection.addSelection(doc.Name, obj.Name)


def add(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def new_doc(name):
    doc = FoamApp.newDocument(name)
    FoamApp.setActiveDocument(doc.Name)
    return doc


def visible(doc):
    return [o for o in doc.Objects if getattr(o, "Shape", None) is not None and o.Visibility]


def open_tool(command):
    FoamGui.runCommand(command, 0)
    settle(0.6)
    d = dock("FoamCADOptions")
    if d is not None and d._foamcad_preview_timer is not None:
        d._foamcad_preview_timer.stop()
    return d


def set_field(d, name, value):
    widget = d._foamcad_fields[name][0]
    if isinstance(widget, QtWidgets.QCheckBox):
        widget.setChecked(bool(value))
    elif isinstance(widget, QtWidgets.QComboBox):
        widget.setCurrentIndex(widget.findText(str(value)))
    elif isinstance(widget, QtWidgets.QLineEdit):
        widget.setText(str(value))
    else:
        widget.setValue(value)
    if d._foamcad_preview_timer is not None:
        d._foamcad_preview_timer.stop()
    settle(0.2)


def close_tool(d):
    if d is not None and getattr(d, "_foamcad_close", None):
        try:
            d._foamcad_close()
        except Exception:  # noqa: BLE001
            pass
    settle(0.2)


def commit(d):
    result = resolve(d._foamcad_apply())
    settle(0.4)
    return result


def ok(result):
    return result is not None and (result.succeeded or result.needs_review)


def faces_of(obj):
    return len(obj.Shape.Faces)


# ------------------------------------------------------------------ fixtures


def gap_fixture(gap):
    box = Part.makeBox(20, 20, 20)
    top = next(f for f in box.Faces if abs(f.CenterOfMass.z - 20) < 1e-6)
    top.translate(V(0, 0, gap))
    rest = [f for f in box.Faces if abs(f.CenterOfMass.z - 20) > 1e-6]
    return Part.makeCompound(rest + [top])


def holed_box():
    box = Part.makeBox(40, 40, 40)
    faces = []
    for f in box.Faces:
        c = f.CenterOfMass
        if abs(c.z - 40) < 1e-6:
            hole = Part.Wire(Part.makeCircle(2, V(20, 20, 40)))
            faces.append(Part.makeFace([f.OuterWire, hole], "Part::FaceMakerBullseye"))
        elif abs(c.x - 40) < 1e-6:
            hole = Part.Wire(Part.makeCircle(6, V(40, 20, 20), V(1, 0, 0)))
            faces.append(Part.makeFace([f.OuterWire, hole], "Part::FaceMakerBullseye"))
        else:
            faces.append(f)
    shell = Part.Shell(faces)
    shell.sewShape(1e-6)
    return shell


def plate():
    p = Part.makeBox(60, 40, 10)
    for x in (10, 25):
        p = p.cut(Part.makeCylinder(3, 10, V(x, 10, 0)))
    p = p.cut(Part.makeCylinder(3, 6, V(45, 10, 4)))
    p = p.cut(Part.makeCylinder(2, 6, V(45, 30, 4)))
    return p.removeSplitter()


def cyl_faces(shape):
    return [i for i, f in enumerate(shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder"]


# ------------------------------------------------------------------ R4-B2 Stitch


def section_stitch():
    print("\nR4-B2: Stitch - Close gaps up to")
    doc = new_doc("D1Stitch")
    obj = add(doc, "Gappy", gap_fixture(0.05))
    select(doc, obj)
    d = open_tool("FoamCAD_PrepSew")
    if not check(d is not None, "Stitch opens the options dock"):
        return
    names = set(d._foamcad_fields)
    # BUG-2777: the operation's other keys are under Advanced
    check(names == {"close_gaps", "solid", "remap", "max_deviation", "name", "policy", "tolerance"},
          "fields are the one gap width, solid, remap and the Advanced ones: %s" % sorted(names))
    check(abs(d._foamcad_fields["close_gaps"][0].value() - 0.01) < 1e-9, "default Close gaps up to is 0.01 mm")
    handle = getattr(d, "_foamcad_handle", None)
    check(handle is not None, "the Close gaps field carries an in-canvas handle")
    if handle is not None and getattr(handle, "dragger", None) is not None:
        set_field(d, "close_gaps", 0.02)
        handle.on_start(handle.dragger)
        handle.dragger.translation.setValue(0.5 / max(handle.scale, 1e-9), 0, 0)
        handle.on_motion(handle.dragger)
        moved = d._foamcad_fields["close_gaps"][0].value()
        check(abs(moved - 0.02) > 1e-9, "dragging the handle changes Close gaps up to (0.02 -> %.4f)" % moved)
        handle.on_finish(handle.dragger)
    set_field(d, "close_gaps", 0.01)
    before = len(doc.Objects)
    r = commit(d)
    check(not ok(r) and len(doc.Objects) == before, "0.01 mm refuses a 0.05 mm gap and changes nothing: %s"
          % (getattr(r, "message", "") or "")[:120])
    d = dock("FoamCADOptions") or d
    set_field(d, "close_gaps", 0.1)
    d._foamcad_preview()
    settle(0.4)
    check(len(doc.Objects) == before, "Preview with 0.1 mm commits nothing")
    d.request_cancel()
    settle(0.3)
    check(len(doc.Objects) == before, "Esc / Cancel commits nothing")
    select(doc, obj)
    d = open_tool("FoamCAD_PrepSew")
    set_field(d, "close_gaps", 0.1)
    r = commit(d)
    if check(ok(r), "Done with 0.1 mm stitches it: %s" % (getattr(r, "message", "") or "")[:100]):
        new = doc.getObject(r.created[0].identifier)
        check(len(new.Shape.Solids) == 1 and new.Shape.isValid(), "the result is a closed valid solid")
        count = len(doc.Objects)
        doc.undo()
        settle(0.2)
        check(len(doc.Objects) == count - 1, "one undo step removes it (%d -> %d)" % (count, len(doc.Objects)))
    close_tool(dock("FoamCADOptions"))
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ R4-m16 remove small


def section_small():
    print("\nR4-m16 / R4-B6 / R4-m59: Remove Small Features - edge path and one minimum feature")
    doc = new_doc("D1Small")
    notched = add(doc, "Notched", Part.makeBox(20, 20, 20).cut(Part.makeBox(0.001, 5, 5, V(10, 0, 0))))
    select(doc, notched)
    d = open_tool("FoamCAD_PrepRemoveSmall")
    if not check(d is not None, "Remove Small Features opens the options dock"):
        return
    check({"min_feature", "min_edge", "min_area", "max_deviation"} <= set(d._foamcad_fields),
          "fields: minimum feature, edge length, face area, deviation: %s" % sorted(d._foamcad_fields))
    set_field(d, "min_edge", 0.01)
    set_field(d, "min_area", 0.0)
    set_field(d, "max_deviation", 0.5)
    r = commit(d)
    if check(ok(r), "an edge-only pass (min edge 0.01 mm, no face pass): %s" % (getattr(r, "message", "") or "")[:100]):
        out = doc.getObject(r.created[0].identifier).Shape
        check(not [e for e in out.Edges if e.Length < 0.01] and out.isValid(), "no edge under 0.01 mm remains")
    close_tool(dock("FoamCADOptions"))
    bump = add(doc, "Bump", Part.makeBox(30, 30, 30).fuse(Part.makeBox(0.2, 0.2, 0.2, V(10, 10, 30))).removeSplitter())
    select(doc, bump)
    d = open_tool("FoamCAD_PrepRemoveSmall")
    set_field(d, "min_feature", 0.5)
    set_field(d, "max_deviation", 1.0)
    r = commit(d)
    if check(ok(r), "one Minimum feature number (0.5 mm): %s" % (getattr(r, "message", "") or "")[:100]):
        out = doc.getObject(r.created[0].identifier).Shape
        check(len(out.Faces) == 6, "the 0.2 mm bump is gone: %d faces" % len(out.Faces))
    close_tool(dock("FoamCADOptions"))
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ R4-B7 merge faces


def section_merge():
    print("\nR4-B7: Merge Faces - angle, distance and a preview")
    doc = new_doc("D1Merge")
    profile = Part.makePolygon([V(0, 0, 0), V(10, 0, 0), V(10, 0, 10), V(5, 0, 10.0436), V(0, 0, 10), V(0, 0, 0)])
    kinked = add(doc, "Kinked", Part.Face(profile).extrude(V(0, 10, 0)))
    before = faces_of(kinked)
    select(doc, kinked)
    d = open_tool("FoamCAD_PrepMergeFaces")
    if not check(d is not None, "Merge Faces opens an options dock"):
        return
    check({"angular_tolerance", "tolerance"} <= set(d._foamcad_fields), "fields: %s" % sorted(d._foamcad_fields))
    check(getattr(d, "_foamcad_handle", None) is None,
          "tolerance fields stay typed: the manipulator gives no handle to a tolerance (its rule)")
    set_field(d, "angular_tolerance", 2.0)
    set_field(d, "tolerance", 0.1)
    n = len(doc.Objects)
    d._foamcad_preview()
    settle(0.4)
    check(len(doc.Objects) == n, "the live preview commits nothing")
    status = d._foamcad_status.text()
    check("preview" in status.lower() or "face" in status.lower(), "the dock reports the preview: %r" % status[:100])
    r = commit(d)
    if check(ok(r), "Done merges within 2 deg / 0.1 mm: %s" % (getattr(r, "message", "") or "")[:100]):
        out = doc.getObject(r.created[0].identifier)
        check(faces_of(out) == before - 1, "one face fewer (%d -> %d)" % (before, faces_of(out)))
    close_tool(dock("FoamCADOptions"))
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ R4-B4 holes


def section_holes():
    print("\nR4-B4: Remove Holes - blind vs through, and similar holes")
    doc = new_doc("D1Holes")
    body = add(doc, "Plate", plate())
    cyl = cyl_faces(body.Shape)
    check(len(cyl) == 4, "fixture: four hole faces %s" % cyl)
    select(doc, body)
    d = open_tool("FoamCAD_PrepDefeatureHole")
    if not check(d is not None, "Remove Holes with no face picked opens the size dock"):
        return
    check("hole_type" in d._foamcad_fields, "it offers a blind / through / any choice")
    set_field(d, "hole_type", "blind")
    r = commit(d)
    if check(ok(r), "blind only: %s" % (getattr(r, "message", "") or "")[:100]):
        left = cyl_faces(doc.getObject(r.created[0].identifier).Shape)
        check(len(left) == 2, "the two through holes remain: %s" % left)
    close_tool(dock("FoamCADOptions"))
    one = next(i for i in cyl if abs(body.Shape.Faces[i - 1].Surface.Radius - 3) < 1e-6
               and body.Shape.Faces[i - 1].CenterOfMass.x < 30)
    select(doc, body, "Face%d" % one)
    d = open_tool("FoamCAD_PrepDefeatureHole")
    if check(d is not None and "similar" in d._foamcad_fields, "with a hole face picked the dock offers Also remove similar holes"):
        set_field(d, "similar", True)
        r = commit(d)
        if check(ok(r), "similar: %s" % (getattr(r, "message", "") or "")[:100]):
            left = cyl_faces(doc.getObject(r.created[0].identifier).Shape)
            check(len(left) == 2, "both d=6 through holes are gone, the blind holes remain: %s" % left)
    close_tool(dock("FoamCADOptions"))
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ R4-C4 / R4-m7 defeature dock


def section_defeature():
    print("\nR4-C4 / R4-m7: Defeature dock - one size, candidate list")
    from Gui import panel_document as pd

    doc = new_doc("D1Defeature")
    block = Part.makeBox(60, 50, 40).fuse(Part.makeCylinder(3, 2, V(40, 25, 40))).cut(
        Part.makeCylinder(2, 40, V(10, 10, 0)))
    target = add(doc, "Block", block.removeSplitter())
    select(doc, target)
    pd.show_defeature_rule_panel()
    d = dock("FoamCADDefeatureRule")
    if not check(d is not None, "the Defeature dock opens"):
        return
    names = {n: d.findChild(QtWidgets.QWidget, n) for n in
             ("FoamCADDefeatureSizeOn", "FoamCADDefeatureSize", "FoamCADDefeatureHoleType", "FoamCADDefeatureCandidates")}
    check(all(w is not None for w in names.values()), "one-size, hole-type and candidate-list controls exist")
    d._foamcad_holes_on.setChecked(False)
    names["FoamCADDefeatureSize"].setValue(6.0)
    names["FoamCADDefeatureSizeOn"].setChecked(True)
    settle(1.0)
    n_all = d._foamcad_candidates.count()
    count_all = d._foamcad_count.text()
    check(n_all >= 2, "one size of 6 mm lists %d candidate features; %s" % (n_all, count_all))
    boss_row = next((i for i in range(n_all) if d._foamcad_candidates.item(i).text().startswith("boss")), None)
    check(boss_row is not None, "the boss is one of them")
    if boss_row is None:
        return
    d._foamcad_candidates.setCurrentRow(boss_row)
    settle(0.3)
    picked = [s for sel in FoamGui.Selection.getSelectionEx() for s in sel.SubElementNames]
    check(bool(picked) and all(s.startswith("Face") for s in picked), "selecting a row highlights its faces on the body: %s" % picked)
    item = d._foamcad_candidates.item(boss_row)
    item.setCheckState(QtCore.Qt.Unchecked)
    settle(1.0)
    count_kept = d._foamcad_count.text()
    check(count_all != count_kept, "unticking the boss lowers the count: %r -> %r" % (count_all, count_kept))
    d._foamcad_candidates.setCurrentRow(-1)
    preview = next(b for b in d.findChildren(QtWidgets.QPushButton) if b.text() == "Preview")
    apply_button = next(b for b in d.findChildren(QtWidgets.QPushButton) if b.text().startswith("Apply"))
    select(doc, target)
    preview.click()
    settle(1.0)
    check(apply_button.isEnabled(), "Preview enables Apply")
    n = len(doc.Objects)
    apply_button.click()
    settle(1.2)
    check(len(doc.Objects) == n + 1, "Apply adds one result body")
    made = doc.Objects[-1].Shape
    cyls = [f for f in made.Faces if type(f.Surface).__name__ == "Cylinder"]
    check(len(cyls) == 1 and cyls[0].CenterOfMass.z > 39, "the hole is removed and the kept boss is still there")
    d.close()
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ R4-m62 / R4-B1 Check dock


def section_check():
    print("\nR4-m62 / R4-B1: Check dock - zoom, severity filter, minimum feature")
    from Gui import repair_check

    doc = new_doc("D1Check")
    box = Part.makeBox(20, 20, 20)
    chamfered = box.makeChamfer(0.003, [box.Edges[0]]).removeSplitter()
    # an open shell (one face missing) with a sliver face: several findings, free edges name edges
    unsewn = add(doc, "Unsewn", Part.makeCompound([f for i, f in enumerate(chamfered.Faces) if i != 0]))
    select(doc, unsewn)
    repair_check.show_check_panel()
    settle(0.6)
    d = dock(repair_check.DOCK_NAME)
    if not check(d is not None, "the Check dock opens"):
        return
    all_rows = d._foamcad_table.rowCount()
    check(all_rows >= 2, "%d findings listed" % all_rows)
    check(d.findChild(QtWidgets.QDoubleSpinBox, "FoamCADRepairMinFeature") is not None, "a Min feature field exists")
    combo = d._foamcad_severity
    combo.setCurrentIndex(1)  # Blocking errors
    settle(0.3)
    blocking = d._foamcad_table.rowCount()
    sev = {d._foamcad_table.item(i, 1).text() for i in range(blocking)}
    check(blocking < all_rows and sev <= {"blocking_error"}, "Blocking errors keeps %d of %d rows (%s)" % (blocking, all_rows, sev))
    combo.setCurrentIndex(0)
    settle(0.3)
    check(d._foamcad_table.rowCount() == all_rows, "All findings restores the list")
    free_row = next((i for i, r in enumerate(d._foamcad_items) if r["targets"]), None)
    if check(free_row is not None, "a finding names sub-elements (edges) to zoom to"):
        d._foamcad_table.selectRow(free_row)
        settle(0.4)
        picked = [s for sel in FoamGui.Selection.getSelectionEx() for s in sel.SubElementNames]
        want = d._foamcad_items[free_row]["targets"]
        check(sorted(picked) == sorted(want), "clicking the row selects %d sub-element(s) on the body (%s)" % (len(picked), picked[:4]))
    d.close()
    sliver = add(doc, "Sliver", Part.makeBox(20, 20, 20).cut(Part.makeBox(0.001, 5, 5, V(10, 0, 0))))
    select(doc, sliver)
    repair_check.show_check_panel()
    settle(0.6)
    d = dock(repair_check.DOCK_NAME)
    ids = {d._foamcad_table.item(i, 2).text() for i in range(d._foamcad_table.rowCount())}
    d._foamcad_min_feature.setValue(0.01)
    d._foamcad_min_feature.editingFinished.emit()
    settle(0.8)
    ids2 = {d._foamcad_table.item(i, 2).text() for i in range(d._foamcad_table.rowCount())}
    check("GEOM.SHORT_EDGES" in ids2, "Min feature 0.01 mm reports the short edges (%s -> %s)" % (sorted(ids), sorted(ids2)))
    d.close()
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ R4-m11 / m13 / m14 repair tab


def section_repair_tab():
    print("\nR4-m11 / R4-m13 / R4-m14 / R4-m10: Fill All Holes and Fix Topology")
    from Gui.ribbon_spec import RIBBON_SPEC

    repair = next(t for t in RIBBON_SPEC if t.label == "Repair")
    menu = [m.action for g in repair.groups for b in g.buttons for m in b.menu]
    check("FoamCAD_PrepFillHoles" in menu and "FoamCAD_PrepFixTopology" in menu,
          "Repair > Advanced lists Fill All Holes and Fix Topology")
    doc = new_doc("D1Repair")
    holey = add(doc, "Holey", holed_box())
    select(doc, holey)
    d = open_tool("FoamCAD_PrepFillHoles")
    if check(d is not None and "max_hole_size" in d._foamcad_fields, "Fill All Holes opens with a size limit"):
        set_field(d, "max_hole_size", 8.0)
        r = commit(d)
        if check(ok(r), "up to 8 mm: %s" % (getattr(r, "message", "") or "")[:100]):
            from foamcad.prep import diagnose
            check(len(diagnose.openings(doc.getObject(r.created[0].identifier).Shape)) == 1, "one opening remains")
    close_tool(dock("FoamCADOptions"))
    select(doc, holey)
    d = open_tool("FoamCAD_PrepFillHoles")
    set_field(d, "max_hole_size", 0.0)
    r = commit(d)
    if check(ok(r), "0 = every hole: %s" % (getattr(r, "message", "") or "")[:100]):
        out = doc.getObject(r.created[0].identifier).Shape
        check(len(out.Solids) == 1 and abs(out.Volume - 64000) < 1.0, "a closed 40 mm cube (volume %.1f)" % out.Volume)
    close_tool(dock("FoamCADOptions"))
    a = Part.makeBox(10, 10, 10)
    b = Part.makeBox(10, 10, 10, V(10, 10, 0))
    fused, _ = a.generalFuse([b])
    pinched = add(doc, "Pinched", Part.Shell([f for s in fused.Solids for f in s.Faces]))
    select(doc, pinched)
    d = open_tool("FoamCAD_PrepFixTopology")
    if check(d is not None and {"mode", "close_gaps"} <= set(d._foamcad_fields), "Fix Topology opens with a mode choice"):
        check(d._foamcad_fields["mode"][0].currentText() == "non_manifold", "the default mode is non_manifold")
        r = commit(d)
        if check(ok(r), "non-manifold split: %s" % (getattr(r, "message", "") or "")[:100]):
            out = doc.getObject(r.created[0].identifier).Shape
            check(len(out.Solids) == 2, "two manifold solids (%d)" % len(out.Solids))
    close_tool(dock("FoamCADOptions"))
    two = add(doc, "Pair", Part.makeCompound([Part.makeBox(10, 10, 10), Part.makeBox(10, 10, 10, V(10.3, 0, 0))]))
    select(doc, two)
    d = open_tool("FoamCAD_PrepFixTopology")
    set_field(d, "mode", "gap")
    set_field(d, "close_gaps", 0.5)
    r = commit(d)
    if check(ok(r), "mode gap, close gaps up to 0.5 mm: %s" % (getattr(r, "message", "") or "")[:100]):
        out = doc.getObject(r.created[0].identifier).Shape
        check(out.Solids[0].distToShape(out.Solids[1])[0] < 1e-6, "the two bodies now touch")
    close_tool(dock("FoamCADOptions"))
    FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ R4-B18 import


def section_import():
    print("\nR4-B18: Import options - Prepare after import")
    tmp = Path(tempfile.mkdtemp(prefix="d1gui_"))
    path = tmp / "sliver.step"
    box = Part.makeBox(20, 20, 20)
    box.makeChamfer(0.003, [box.Edges[0]]).removeSplitter().exportStep(str(path))
    doc = new_doc("D1Import")
    settle(1.5)  # the new document's scene is set up first; a form open before it applies a moment later, returning None
    original = QtWidgets.QFileDialog.getOpenFileName
    QtWidgets.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(path), ""))
    try:
        d = open_tool("FoamCAD_ImportStep")
    finally:
        QtWidgets.QFileDialog.getOpenFileName = original
    if not check(d is not None and "prepare" in d._foamcad_fields, "Import STEP offers Prepare after import"):
        return
    check(not d._foamcad_fields["prepare"][0].isChecked(), "it is off by default")
    set_field(d, "prepare", True)
    set_field(d, "structure", False)
    r = commit(d)
    if check(ok(r), "import with Prepare ticked: %s" % (getattr(r, "message", "") or (d._foamcad_status.text() if r is None else ""))[:100]):
        bodies = [o for o in doc.Objects if getattr(o, "Shape", None) is not None and o.Shape.Solids]
        check(bodies and len(bodies[0].Shape.Faces) == 6, "the imported body has no sliver face (%s faces)"
              % [len(b.Shape.Faces) for b in bodies])
    close_tool(dock("FoamCADOptions"))
    FoamApp.closeDocument(doc.Name)


def main():
    for section in (section_stitch, section_small, section_merge, section_holes, section_defeature,
                    section_check, section_repair_tab, section_import):
        try:
            section()
        except Exception:  # noqa: BLE001 - a crash in one section must not hide the others
            check(False, "%s raised:\n%s" % (section.__name__, traceback.format_exc()))
        for doc in list(FoamApp.listDocuments().values()):
            if doc.Name.startswith("D1"):
                FoamApp.closeDocument(doc.Name)
    print()
    if _failures:
        print("D1 GUI CHECK: FAILED (%d)" % len(_failures))
        for f in _failures:
            print("  - %s" % f)
        return 1
    print("D1 GUI CHECK: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    _code = main()
    if __name__ == "__main__":
        raise SystemExit(_code)
