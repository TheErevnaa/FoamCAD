# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: the CFD solver-prep panels (wave D2: CF-4, CF-6, CF-8).

Each tool is opened from its registered command on a real selection (objects and picked faces) and
driven through the Options card:

  * every option the operation supports is a field of the card, with its default;
  * Preview is the facade dry run (the document and the revision do not change);
  * Esc closes the card and commits nothing;
  * Enter commits one command: ONE undo step takes the whole result (objects and regions) away.
    D5 (BUG-4187/4221): in a card showing a value field, an Enter after choices only asks once (card open, nothing
    committed, the first value field focused, "press Enter again"); the second Enter commits. A typed value + one
    Enter commits at once (Enclosure, Baffle, Select touching).

Tools: Cap All Openings (with extension), Create Enclosure (tagged faces), Refinement Volume
(presets), Define Baffle (one-sided), Rotating Region (axis from a shaft face), CHT Contact (close
gap), Share Topology (blank bodies, estimated tolerance, overlap owner), Subtract Obstacle (wall
regions), Fan Surface, Porous Jump, Select Touching Faces, Size Hint, Proximity Hints, Export for Solver.

Run only in the serialized GUI evidence lane::

    python Distribution/gui_evidence.py --script Test/cfd_solver_prep_gui_check.py
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended

from job_wait import preview_result, resolve, wait_idle  # noqa: E402
import json
import math
import os
import tempfile
import traceback
from pathlib import Path

import FoamApp
import FoamGui
import Part
from FoamApp import Vector as V
from PySide6 import QtCore, QtTest, QtWidgets

from Gui.commands import _REGISTERED_COMMANDS, invoke, session
from foamcad.facade import LifecycleState

OUTPUT = Path(os.environ.get("FOAMCAD_D2_GUI_OUT") or (
    Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-cfd_solver_prep_gui_check"))))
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


def feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def settle(doc, label="fixture"):
    from Gui.history_observer import install as install_history
    session(doc)
    install_history().reconcile(doc, label)


def select(doc, *picks):
    """Pick objects ("Name") and faces ("Name.Face3") the way the user does."""
    FoamGui.Selection.clearSelection()
    for pick in picks:
        name, _, sub = pick.partition(".")
        FoamGui.Selection.addSelection(doc.Name, name, sub)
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
    if dock._foamcad_preview_timer is not None:
        dock._foamcad_preview_timer.stop()


def card_closed(window):
    gone = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    return gone is None or not gone.isVisible()


def press(widget, key):
    widget.setFocus()
    QtTest.QTest.keyClick(widget, key)
    pump(25)


def close_card(window, dock):
    if card_closed(window) or not hasattr(dock, "_foamcad_fields"):
        return
    press(first_field(dock), QtCore.Qt.Key_Escape)


def first_field(dock):
    """A text/number field for key presses (a combo box keeps Esc for its popup)."""
    widgets = [w[0] for w in dock._foamcad_fields.values()]
    plain = [w for w in widgets
             if not isinstance(w, (QtWidgets.QComboBox, QtWidgets.QCheckBox, QtWidgets.QLineEdit))]
    lines = [w for w in widgets if isinstance(w, QtWidgets.QLineEdit)]
    return (plain or lines or widgets)[0]


def regions(doc):
    facade = session(doc)
    return facade, list(facade._regions.regions_for_revision(facade.head))


def by_role(doc, role):
    facade, rows = regions(doc)
    return [r for r in rows if r.role.value == role]


def names(doc):
    return {o.Name for o in doc.Objects}


def esc_commits_nothing(window, doc, dock, label):
    before, head = names(doc), session(doc).head
    # PLAN-021 2B: one Esc closes one layer (the typed edit, the pending value, then the tool).
    for _layer in range(3):
        if card_closed(window) or not hasattr(dock, "_foamcad_fields"):
            break
        press(first_field(dock), QtCore.Qt.Key_Escape)
    check(card_closed(window) and names(doc) == before and session(doc).head == head,
          "%s: Esc closes the card and commits nothing" % label)


def dry_run(doc, dock, label):
    before, head = names(doc), session(doc).head
    planned = preview_result(dock)
    check(planned is not None and planned.status is LifecycleState.PLANNED,
          "%s: Preview plans it (%s)" % (label, getattr(planned, "message", None)))
    check(names(doc) == before and session(doc).head == head, "%s: preview is a dry run" % label)


def one_undo(doc, before_names, label, role=None):
    doc.undo()
    pump()
    gone = names(doc) == before_names and (role is None or not by_role(doc, role))
    check(gone, "%s: one Undo takes the whole result away" % label)


def commit(window, dock, label):
    press(first_field(dock), QtCore.Qt.Key_Return)
    check(card_closed(window), "%s: Enter commits and closes the card" % label)


def first_value_field(dock):
    """D5 (prompt_field): the first value field the card shows; the first untouched Enter focuses it."""
    return next((name for name, (w, _u) in dock._foamcad_fields.items()
                 if isinstance(w, QtWidgets.QAbstractSpinBox) and w.isEnabled() and w.isVisibleTo(dock)), None)


def enter_asks(window, dock, doc, label):
    """D5 / BUG-4187 / BUG-4221: in a card showing a value field, an Enter after choices only (or nothing) asks once:
    the card stays open, nothing is committed, the first value field takes the focus and the hint says Enter again."""
    undo, head, before = doc.UndoCount, session(doc).head, names(doc)
    press(first_field(dock), QtCore.Qt.Key_Return)
    still_open = not card_closed(window)
    check(still_open and doc.UndoCount == undo and session(doc).head == head and names(doc) == before,
          "%s: the first Enter (choices only) keeps the card open and commits nothing (undo %d -> %d)"
          % (label, undo, doc.UndoCount))
    if not still_open:
        return
    expected = first_value_field(dock)
    focus = QtWidgets.QApplication.focusWidget()
    box = dock._foamcad_fields[expected][0] if expected else None
    check(box is not None and focus is not None and (focus is box or box.isAncestorOf(focus)),
          "%s: the first Enter focuses the first value field (%s; the keyboard is on %s, active window %s)"
          % (label, expected, focus and "%s/%s" % (focus.metaObject().className(), focus.objectName()),
             QtWidgets.QApplication.activeWindow()))
    target = dock.findChild(QtWidgets.QLabel, "FoamCADOptionsTarget")
    hint = target.text() if target is not None else ""
    check("press Enter again" in hint, "%s: the card says to press Enter again (%r)" % (label, hint[:160]))


def enter_again(window, dock, doc, label, undo_steps=1):
    """D5: the second Enter applies the values shown: the card closes, *undo_steps* undo steps are added."""
    undo = doc.UndoCount
    if not card_closed(window):
        press(QtWidgets.QApplication.focusWidget() or first_field(dock), QtCore.Qt.Key_Return)
    check(card_closed(window) and doc.UndoCount == undo + undo_steps,
          "%s: the second Enter commits %d undo step(s) and closes the card (undo %d -> %d)"
          % (label, undo_steps, undo, doc.UndoCount))


def type_value(dock, name, text):
    """Types *text* into field *name* with real key clicks, as the user does (the text replaces the value)."""
    box = dock._foamcad_fields[name][0]
    box.setFocus(QtCore.Qt.MouseFocusReason)
    pump(3)
    QtTest.QTest.keyClick(box, QtCore.Qt.Key_A, QtCore.Qt.ControlModifier)
    QtTest.QTest.keyClicks(box, text)
    pump(5)
    return box


def typed_enter(window, dock, doc, name, text, label, undo_steps=1):
    """A typed value + ONE Enter commits at once (D5: a typed value is the edit)."""
    undo = doc.UndoCount
    press(type_value(dock, name, text), QtCore.Qt.Key_Return)
    check(card_closed(window) and doc.UndoCount == undo + undo_steps,
          "%s: %s typed + one Enter commits %d undo step(s) and closes the card (undo %d -> %d)"
          % (label, name, undo_steps, undo, doc.UndoCount))


def fields_are(dock, expected, label):
    have = set(dock._foamcad_fields)
    check(expected <= have, "%s: options visible %s" % (label, sorted(expected - have) or "all of " + str(sorted(expected))))


# ------------------------------------------------------------------ the scenarios


def cap_all(window, images):
    print("\nCAP ALL OPENINGS")
    doc = FoamApp.newDocument("D2Cap")
    try:
        feature(doc, "Skin", Part.makeCylinder(5, 40, V(0, 0, 0), V(0, 0, 1)).Faces[0])
        settle(doc)
        FoamGui.activeDocument().activeView().fitAll()
        select(doc, "Skin")
        check(_REGISTERED_COMMANDS["FoamCAD_CapAllOpenings"].IsActive(), "button enabled on a selected duct wall")
        before = names(doc)
        dock = open_tool(window, "FoamCAD_CapAllOpenings")
        if dock is None:
            return
        fields_are(dock, {"extension", "name_caps", "name", "region_name"}, "cap all")
        set_field(dock, "extension", 10.0)
        set_field(dock, "name", "Air")
        images["cap_all"] = shot(window, "cap-all-options.png")
        esc_commits_nothing(window, doc, dock, "cap all")
        select(doc, "Skin")
        dock = open_tool(window, "FoamCAD_CapAllOpenings")
        set_field(dock, "extension", 10.0)
        set_field(dock, "name", "Air")
        commit(window, dock, "cap all")
        air = doc.getObject("Air")
        check(air is not None and abs(air.Shape.BoundBox.ZLength - 60.0) < 1e-6,
              "fluid extended 10 mm out of each end: 60 mm long")
        ends = [r for r in regions(doc)[1] if r.display_name.startswith("Air Opening")]
        check(len(ends) == 2, "both opening ends named (%d)" % len(ends))
        images["cap_all_done"] = shot(window, "cap-all-done.png")
        one_undo(doc, before, "cap all")
    finally:
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(doc.Name)


def enclosure(window, images):
    print("\nENCLOSURE WITH TAGGED FACES")
    doc = FoamApp.newDocument("D2Enclosure")
    try:
        feature(doc, "Car", Part.makeBox(40, 20, 10))
        settle(doc)
        FoamGui.activeDocument().activeView().fitAll()
        select(doc, "Car")
        before = names(doc)
        dock = open_tool(window, "FoamCAD_EnclosureBox")
        if dock is None:
            return
        fields_are(dock, {"tag_ground", "tag_symmetry", "tag_flow_ends", "tag_rest"}, "enclosure")
        defaults = {n: dock._foamcad_values()[n] for n in ("tag_ground", "tag_symmetry", "tag_flow_ends", "tag_rest")}
        check(defaults == {"tag_ground": "None", "tag_symmetry": "None", "tag_flow_ends": False, "tag_rest": "None"},
              "default names no faces (today's behaviour): %s" % defaults)
        set_field(dock, "tag_ground", "-z")
        set_field(dock, "tag_flow_ends", True)
        set_field(dock, "tag_rest", "Farfield")
        dry_run(doc, dock, "enclosure")
        images["enclosure"] = shot(window, "enclosure-tags-options.png")
        esc_commits_nothing(window, doc, dock, "enclosure")
        select(doc, "Car")
        dock = open_tool(window, "FoamCAD_EnclosureBox")
        set_field(dock, "tag_ground", "-z")
        set_field(dock, "tag_flow_ends", True)
        set_field(dock, "tag_rest", "Farfield")
        enter_asks(window, dock, doc, "enclosure")
        enter_again(window, dock, doc, "enclosure")
        counts = {role: len(by_role(doc, role)) for role in ("ground", "inlet", "outlet", "farfield")}
        check(counts == {"ground": 1, "inlet": 1, "outlet": 1, "farfield": 1}, "regions named in one step: %s" % counts)
        images["enclosure_done"] = shot(window, "enclosure-tags-done.png")
        one_undo(doc, before, "enclosure", role="ground")

        select(doc, "Car")
        dock = open_tool(window, "FoamCAD_EnclosureBox")
        set_field(dock, "tag_ground", "-z")
        set_field(dock, "tag_rest", "Farfield")
        typed_enter(window, dock, doc, "upstream", "3", "enclosure")
        box = next((doc.getObject(n) for n in names(doc) - before
                    if getattr(doc.getObject(n), "Shape", None) is not None and doc.getObject(n).Shape.Solids), None)
        check(box is not None and abs(box.Shape.BoundBox.XMin + 3.0) < 1e-6,
              "the typed upstream clearance is used: box starts at x %s (-3)" % (
                  None if box is None else round(box.Shape.BoundBox.XMin, 3)))
        check(len(by_role(doc, "ground")) == 1, "enclosure typed: the ground face is named in the same step")
        one_undo(doc, before, "enclosure typed", role="ground")

        select(doc, "Car")
        dock = open_tool(window, "FoamCAD_EnclosureBox")
        type_value(dock, "upstream", "3")
        esc_commits_nothing(window, doc, dock, "enclosure typed")
    finally:
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(doc.Name)


def refinement(window, images):
    print("\nREFINEMENT VOLUME PRESETS")
    doc = FoamApp.newDocument("D2Refine")
    try:
        feature(doc, "Body", Part.makeBox(100, 20, 20))
        settle(doc)
        select(doc, "Body")
        before = names(doc)
        dock = open_tool(window, "FoamCAD_RefinementVolume")
        if dock is None:
            return
        fields_are(dock, {"preset", "margin", "flow_axis", "level"}, "refinement")
        check(dock._foamcad_values()["preset"] == "None", "default preset is None (hand-entered margin)")
        set_field(dock, "preset", "wake")
        set_field(dock, "flow_axis", "+x")
        dry_run(doc, dock, "refinement wake")
        images["refinement"] = shot(window, "refinement-preset-options.png")
        esc_commits_nothing(window, doc, dock, "refinement")
        select(doc, "Body")
        dock = open_tool(window, "FoamCAD_RefinementVolume")
        set_field(dock, "preset", "wake")
        set_field(dock, "flow_axis", "+x")
        commit(window, dock, "refinement wake")
        box = next((doc.getObject(n) for n in names(doc) - before if doc.getObject(n).Shape.Solids), None)
        # L = 100: the wake runs 0.35 L ahead and 3.1 L behind the body
        check(box is not None and abs(box.Shape.BoundBox.XMin + 35.0) < 1e-6 and abs(box.Shape.BoundBox.XMax - 410.0) < 1e-6,
              "wake box spans x %s..%s" % (None if box is None else round(box.Shape.BoundBox.XMin, 3),
                                           None if box is None else round(box.Shape.BoundBox.XMax, 3)))
        one_undo(doc, before, "refinement")
        select(doc, "Body")
        dock = open_tool(window, "FoamCAD_RefinementVolume")
        set_field(dock, "preset", "wake")
        result = resolve(dock._foamcad_apply())
        msg = getattr(result, "message", "") or ""
        check(result is not None and not result.succeeded and "flow" in msg,
              "wake with no flow direction is refused naming the flow: %s" % msg[:120])
        close_card(window, dock)
        pump()
    finally:
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(doc.Name)


def baffle(window, images):
    print("\nBAFFLE ONE-SIDED / FAN / POROUS JUMP")
    doc = FoamApp.newDocument("D2Baffle")
    try:
        feature(doc, "Sheet", Part.makePlane(20, 20))
        feature(doc, "Disk", Part.Face(Part.Wire(Part.makeCircle(10, V(0, 0, 30), V(0, 0, 1)))))
        feature(doc, "Screen", Part.makePlane(20, 20, V(0, 0, 60)))
        settle(doc)
        select(doc, "Sheet")
        before = names(doc)
        dock = open_tool(window, "FoamCAD_BaffleDefine")
        if dock is None:
            return
        fields_are(dock, {"faces", "name", "sides", "thickness"}, "baffle")
        check(dock._foamcad_values()["sides"] == "Two-sided", "default is two-sided")
        set_field(dock, "sides", "One-sided")
        esc_commits_nothing(window, doc, dock, "baffle")
        select(doc, "Sheet")
        dock = open_tool(window, "FoamCAD_BaffleDefine")
        set_field(dock, "sides", "One-sided")
        enter_asks(window, dock, doc, "baffle")
        enter_again(window, dock, doc, "baffle")
        _facade, rows = regions(doc)
        one = next((r for r in rows if r.display_name == "Baffle"), None)
        check(one is not None and one.downstream_interpretation == "internal_wall",
              "one-sided baffle is an internal wall (%s; rows %s)" % (
                  getattr(one, "downstream_interpretation", None),
                  [(r.display_name, r.downstream_interpretation) for r in rows]))
        one_undo(doc, before, "baffle")
        check(not regions(doc)[1], "baffle: the Undo leaves no baffle region")

        select(doc, "Sheet")
        dock = open_tool(window, "FoamCAD_BaffleDefine")
        typed_enter(window, dock, doc, "thickness", "0.5", "baffle")
        rows = regions(doc)[1]
        thick = next((r for r in rows if r.display_name == "Baffle"), None)
        check(thick is not None and thick.downstream_interpretation == "thickened_solid" and "0.5" in thick.description,
              "the typed thickness is used: a 0.5 mm thin solid (%s)" % [
                  (r.display_name, r.downstream_interpretation, r.description[:60]) for r in rows])
        one_undo(doc, before, "baffle typed")
        check(not regions(doc)[1], "baffle typed: the Undo leaves no baffle region")

        select(doc, "Sheet")
        dock = open_tool(window, "FoamCAD_BaffleDefine")
        type_value(dock, "thickness", "0.5")
        esc_commits_nothing(window, doc, dock, "baffle typed")

        select(doc, "Disk")
        dock = open_tool(window, "FoamCAD_FanSurface")
        fields_are(dock, {"direction", "pressure_rise_pa", "name"}, "fan")
        set_field(dock, "direction", "reverse")
        set_field(dock, "pressure_rise_pa", 120.0)
        esc_commits_nothing(window, doc, dock, "fan")
        select(doc, "Disk")
        dock = open_tool(window, "FoamCAD_FanSurface")
        set_field(dock, "direction", "reverse")
        set_field(dock, "pressure_rise_pa", 120.0)
        commit(window, dock, "fan")
        fan = by_role(doc, "fan_disk")
        check(len(fan) == 1 and "against" in fan[0].description and "120" in fan[0].description,
              "fan region carries direction and rise as intent text")
        one_undo(doc, before, "fan", role="fan_disk")

        select(doc, "Screen")
        dock = open_tool(window, "FoamCAD_PorousJump")
        fields_are(dock, {"loss_coefficient", "name"}, "porous jump")
        set_field(dock, "loss_coefficient", 2.5)
        commit(window, dock, "porous jump")
        jump = by_role(doc, "porous_jump")
        check(len(jump) == 1 and "2.5" in jump[0].description, "porous jump region carries K as intent text")
        images["jump_done"] = shot(window, "fan-jump-done.png")
        one_undo(doc, before, "porous jump", role="porous_jump")
    finally:
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(doc.Name)


def rotating(window, images):
    print("\nROTATING REGION FROM A SHAFT FACE")
    doc = FoamApp.newDocument("D2Rotating")
    try:
        feature(doc, "Air", Part.makeBox(100, 100, 100, V(-50, -50, -50)))
        feature(doc, "Shaft", Part.makeCylinder(10, 30, V(5, 5, 0), V(0, 1, 0)))
        settle(doc)
        FoamGui.activeDocument().activeView().fitAll()
        select(doc, "Air", "Shaft.Face1")
        before = names(doc)
        dock = open_tool(window, "FoamCAD_RotatingRegion")
        if dock is None:
            return
        fields_are(dock, {"radius", "height", "axis", "axis_from", "zone_margin"}, "rotating")
        check(dock._foamcad_values()["axis_from"] == "Shaft.Face1", "the picked shaft face pre-fills Axis from face")
        set_field(dock, "zone_margin", 2.0)
        set_field(dock, "name", "Rotor")
        dry_run(doc, dock, "rotating")
        images["rotating"] = shot(window, "rotating-axis-from-options.png")
        esc_commits_nothing(window, doc, dock, "rotating")
        select(doc, "Air", "Shaft.Face1")
        dock = open_tool(window, "FoamCAD_RotatingRegion")
        set_field(dock, "zone_margin", 2.0)
        set_field(dock, "name", "Rotor")
        commit(window, dock, "rotating")
        rotor = doc.getObject("Rotor")
        bb = None if rotor is None else rotor.Shape.BoundBox
        check(bb is not None and abs(bb.YLength - 34) < 1e-6 and abs(bb.XLength - 24) < 0.5 and abs(bb.YMin - 3) < 1e-6,
              "zone follows the shaft: Y axis, radius 12, length 34 (%s)" % (
                  None if bb is None else str((round(bb.XLength, 3), round(bb.YLength, 3), round(bb.ZLength, 3), round(bb.YMin, 3)))))
        one_undo(doc, before, "rotating")
    finally:
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(doc.Name)


def cht_share_subtract(window, images):
    print("\nCHT CLOSE GAP / SHARE TOPOLOGY / SUBTRACT WALLS")
    doc = FoamApp.newDocument("D2Cht")
    try:
        feature(doc, "Fluid", Part.makeBox(20, 20, 10))
        feature(doc, "Chip", Part.makeBox(10, 10, 5, V(5, 5, 10.3)))
        settle(doc)
        select(doc, "Fluid", "Chip")
        before = names(doc)
        dock = open_tool(window, "FoamCAD_ChtSplit")
        if dock is None:
            return
        fields_are(dock, {"tolerance", "close_gap"}, "cht")
        result = resolve(dock._foamcad_apply())
        check(result is not None and not result.succeeded, "a 0.3 mm gap is refused with Close gaps at 0")
        set_field(dock, "close_gap", 0.5)
        result = resolve(dock._foamcad_apply())
        check(result is not None and result.succeeded and any("closed" in w for w in result.warnings),
              "Close gaps up to 0.5 mm pairs it and discloses the closed gap (%s)" % getattr(result, "message", None))
        close_card(window, dock)
        pump()
        doc.undo()
        pump()
    finally:
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(doc.Name)

    doc = FoamApp.newDocument("D2Share")
    try:
        feature(doc, "A", Part.makeBox(10, 10, 10))
        feature(doc, "B", Part.makeBox(10, 10, 10, V(10.02, 0, 0)))
        settle(doc)
        select(doc, "A", "B")
        before = names(doc)
        dock = open_tool(window, "FoamCAD_ShareTopology")
        if dock is None:
            return
        fields_are(dock, {"bodies", "tolerance", "auto_tolerance", "overlap_owner", "name_interfaces"}, "share")
        set_field(dock, "bodies", "")
        set_field(dock, "auto_tolerance", True)
        esc_commits_nothing(window, doc, dock, "share")
        select(doc, "A", "B")
        dock = open_tool(window, "FoamCAD_ShareTopology")
        set_field(dock, "bodies", "")
        set_field(dock, "auto_tolerance", True)
        result = resolve(dock._foamcad_apply())
        check(result is not None and result.succeeded and any("tolerance estimated" in w for w in result.warnings),
              "blank bodies + estimated tolerance close a 0.02 mm joint gap (%s)" % getattr(result, "message", None))
        pump()
        doc.undo()
        pump()
        check(names(doc) == before, "share: one Undo takes it away")
    finally:
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(doc.Name)

    doc = FoamApp.newDocument("D2Subtract")
    try:
        feature(doc, "Domain", Part.makeBox(100, 50, 50))
        feature(doc, "Ob1", Part.makeBox(10, 10, 10, V(20, 20, 20)))
        settle(doc)
        select(doc, "Domain", "Ob1")
        before = names(doc)
        dock = open_tool(window, "FoamCAD_SubtractObstacle")
        if dock is None:
            return
        fields_are(dock, {"name_walls", "wall_prefix"}, "subtract")
        set_field(dock, "name_walls", "Combined")
        dry_run(doc, dock, "subtract")
        esc_commits_nothing(window, doc, dock, "subtract")
        select(doc, "Domain", "Ob1")
        dock = open_tool(window, "FoamCAD_SubtractObstacle")
        set_field(dock, "name_walls", "Combined")
        commit(window, dock, "subtract")
        walls = by_role(doc, "wall")
        check(len(walls) == 1, "one wall region named with the cut (%d)" % len(walls))
        one_undo(doc, before, "subtract", role="wall")
    finally:
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(doc.Name)


def adjacency_and_hints(window, images):
    print("\nSELECT TOUCHING / SIZE HINT / PROXIMITY")
    doc = FoamApp.newDocument("D2Hints")
    try:
        feature(doc, "P", Part.makeBox(10, 10, 10))
        feature(doc, "Q", Part.makeBox(10, 10, 10, V(10.6, 0, 0)))
        settle(doc)
        _settled(invoke("SEM.SURFACE.CREATE", name="PTop", role="wall", members=["P.Face6"]))
        select(doc, "P.Face1")
        dock = open_tool(window, "FoamCAD_SelectAdjacent")
        if dock is None:
            return
        fields_are(dock, {"rings", "save_as"}, "select touching")
        model = names(doc)
        enter_asks(window, dock, doc, "select touching")
        enter_again(window, dock, doc, "select touching", undo_steps=0)  # a selection: no model change
        QtTest.QTest.qWait(300)
        pump()
        picked = {"%s.%s" % (e.ObjectName, s) for e in FoamGui.Selection.getSelectionEx() for s in e.SubElementNames}
        check(picked == {"P.Face3", "P.Face4", "P.Face5", "P.Face6"},
              "the four faces touching Face1 are selected: %s" % sorted(picked))
        check(names(doc) == model, "select touching adds no object to the model")

        select(doc, "P.Face1")
        dock = open_tool(window, "FoamCAD_SelectAdjacent")
        typed_enter(window, dock, doc, "rings", "2", "select touching", undo_steps=0)
        QtTest.QTest.qWait(300)
        pump()
        picked = {"%s.%s" % (e.ObjectName, s) for e in FoamGui.Selection.getSelectionEx() for s in e.SubElementNames}
        check(picked == {"P.Face2", "P.Face3", "P.Face4", "P.Face5", "P.Face6"},
              "the typed 2 rings reach the opposite face: %s" % sorted(picked))

        select(doc, "P.Face1")
        dock = open_tool(window, "FoamCAD_SelectAdjacent")
        type_value(dock, "rings", "2")
        esc_commits_nothing(window, doc, dock, "select touching typed")
        pump()
        picked = {"%s.%s" % (e.ObjectName, s) for e in FoamGui.Selection.getSelectionEx() for s in e.SubElementNames}
        check(picked <= {"P.Face1"}, "select touching: Esc selects no touching face: %s" % sorted(picked))

        select(doc, "P.Face6")
        before = names(doc)
        dock = open_tool(window, "FoamCAD_SizeHint")
        if dock is None:
            return
        fields_are(dock, {"region", "target_size", "curvature_points", "clear"}, "size hint")
        check("PTop" in dock._foamcad_values()["region"], "the region holding the picked face is the default")
        set_field(dock, "target_size", 0.5)
        set_field(dock, "curvature_points", 24)
        esc_commits_nothing(window, doc, dock, "size hint")
        select(doc, "P.Face6")
        dock = open_tool(window, "FoamCAD_SizeHint")
        set_field(dock, "target_size", 0.5)
        set_field(dock, "curvature_points", 24)
        commit(window, dock, "size hint")
        tags = [t for r in regions(doc)[1] if r.display_name == "PTop" for t in r.tags]
        check(any(t.startswith("size_hint_mm:") for t in tags) and any(t.startswith("curvature_points:") for t in tags),
              "the region carries the size and curvature hints")
        doc.undo()
        pump()
        tags = [t for r in regions(doc)[1] if r.display_name == "PTop" for t in r.tags]
        check(not any(t.startswith("size_hint_mm:") for t in tags), "size hint: one Undo removes the hint")

        select(doc, "P", "Q")
        dock = open_tool(window, "FoamCAD_ProximityHints")
        if dock is None:
            return
        fields_are(dock, {"max_gap", "cells_across", "apply"}, "proximity")
        set_field(dock, "max_gap", 2.0)
        result = resolve(dock._foamcad_apply())
        check(result is not None and result.succeeded, "proximity hints run (%s)" % getattr(result, "message", None))
        tags = [t for r in regions(doc)[1] if r.display_name == "PTop" for t in r.tags]
        hint = [float(t.split(":")[1]) for t in tags if t.startswith("size_hint_mm:")]
        check(bool(hint) and abs(hint[0] - 0.2) < 1e-6, "0.6 mm gap at 3 cells asks 0.2 mm of the mesher (%s)" % hint)
        images["hints"] = shot(window, "proximity-hints-done.png")
        close_card(window, dock)
        pump()
    finally:
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(doc.Name)


def export(window, images):
    print("\nEXPORT FOR SOLVER")
    doc = FoamApp.newDocument("D2Export")
    try:
        feature(doc, "Duct", Part.makeBox(40, 10, 10))
        settle(doc)
        _settled(invoke("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=["Duct.Face1"]))
        _settled(invoke("SEM.SURFACE.CREATE", name="Outlet", role="outlet", members=["Duct.Face2"]))
        _settled(invoke("SEM.SURFACE.CREATE", name="Walls", role="wall", members=["Duct.Face%d" % i for i in (3, 4, 5, 6)]))
        _settled(invoke("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Duct"]))
        folder = tempfile.mkdtemp(prefix="d2_gui_export_")
        before, head = names(doc), session(doc).head
        dock = open_tool(window, "FoamCAD_ExportForSolver")
        if dock is None:
            return
        fields_are(dock, {"folder", "preset", "package", "require_fluid_volume"}, "export")
        set_field(dock, "folder", folder)
        set_field(dock, "package", False)
        images["export"] = shot(window, "export-for-solver-options.png")
        commit(window, dock, "export")
        stls = [f for _r, _d, fs in os.walk(folder) for f in fs if f.endswith(".stl")]
        check(os.path.isfile(os.path.join(folder, "export_for_solver.json")) and len(stls) >= 3,
              "geometry set and summary written (%d STL)" % len(stls))
        check(names(doc) == before, "export changes nothing in the model")

        dock = open_tool(window, "FoamCAD_ExportForSolver")
        set_field(dock, "folder", "  ")
        result = resolve(dock._foamcad_apply())
        check(result is None, "a blank folder is refused by the panel before the kernel")
        close_card(window, dock)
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
        for scenario in (cap_all, enclosure, refinement, baffle, rotating, cht_share_subtract,
                         adjacency_and_hints, export):
            try:
                scenario(window, images)
            except Exception:
                FAILURES.append("%s raised" % scenario.__name__)
                print("  [FAIL] %s raised" % scenario.__name__, flush=True)
                traceback.print_exc()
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

print("D2 CFD SOLVER PREP GUI: %d pass / %d fail" % (len(PASSES), len(FAILURES)), flush=True)
