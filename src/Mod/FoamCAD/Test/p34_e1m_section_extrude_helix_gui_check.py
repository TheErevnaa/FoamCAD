# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-034 E1 lane M: BUG-4710, BUG-4711 and BUG-4712 in the live GUI.

Run with ``Distribution/gui_evidence.py --script Test/p34_e1m_section_extrude_helix_gui_check.py``.

- BUG-4710: a box-minus-cylinder enclosure with a sun, cut by the Section View panel's plane, drawn with shadows,
  with ambient occlusion and with both. Where the section changed the picture, the frame must be the frame drawn
  with the effects off: the hidden half is not drawn, and it leaves no dark lines. Shadows step aside while the
  view has a section (said in the status bar) and come back when it is cleared; the ambient-occlusion pass draws
  the section's caps ahead of the model.
  Measured on ERE-3 (Radeon, 1.1.4 before the fix, 275344 px changed by the section): shadows 265538 px wrong,
  ambient occlusion 6687.
- BUG-4711: right after Leave Sketch, and right after the Tasks panel's Close, the face of the sketch's surface is
  what is selected; Extrude Region is live on it and its Done makes the solid in one undo step.
- BUG-4712: Helix chosen while a sketch is open finishes the sketch and opens; in a 900 px wide window no
  notification bubble lies over the panel's Done (the hand-over's warning raised one there, and a press on it only
  closed it), and the first click on Done makes the helix.
"""
import sys
import time
from pathlib import Path

import numpy
import Part
import Sketcher
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _qt_live  # noqa: E402 - BUG-4533
from job_wait import wait_idle  # noqa: E402
from p28_sr2_gui_common import (App, Gui, OUT, add_sun, check, finish, frame, new_doc, note, rig,  # noqa: E402
                                scene_set, settle, view_of, wait_effects)
from Gui import view_tools  # noqa: E402
from Gui.scene_fx import nodes  # noqa: E402

V = App.Vector
#: grey levels: above the frame-to-frame noise of one view, below any drawn edge or shaded face on the background
DIFFERENT = 24
BUBBLE = "NotificationBox_label"


def grey(image):
    """The frame as a (height, width) array of grey levels."""
    image = image.convertToFormat(QtGui.QImage.Format.Format_Grayscale8)
    rows = numpy.frombuffer(image.constBits(), dtype=numpy.uint8).reshape(image.height(), image.bytesPerLine())
    return rows[:, :image.width()].astype(numpy.int16)


def wait_for(condition, seconds=10.0):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        settle(50)
    return bool(condition())


def options_dock():
    dock = Gui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    try:
        return dock if dock is not None and dock.isVisible() and hasattr(dock, "_foamcad_apply_button") else None
    except RuntimeError:  # deleted when its tool closed
        return None


def ribbon_button(tab, command):
    window = Gui.getMainWindow()
    tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    for i in range(tabs.count() if tabs is not None else 0):
        if tabs.tabText(i) == tab:
            tabs.setCurrentIndex(i)
    settle(300)
    return window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + command)


# ------------------------------------------------------------------ BUG-4710
def section(doc, view, on):
    args = {"enabled": True, "point": [0.0, 0.0, 30.0], "normal": [0.0, -1.0, 0.0], "cap": True}
    view_tools._view_section(doc, view, args if on else {"enabled": False})  # drives the Section View panel
    settle(600)


def section_view():
    doc = new_doc("P34Section")
    shape = Part.makeBox(120, 80, 60, V(-60, -40, 0)).cut(Part.makeCylinder(20, 100, V(0, -50, 30), V(0, 1, 0)))
    enclosure = doc.addObject("Part::Feature", "Enclosure")
    enclosure.Shape = shape
    doc.recompute()
    view = view_of(doc)
    view.setAnimationEnabled(False)
    view.setCameraType("Orthographic")
    view.viewIsometric()
    section(doc, view, True)   # the Section View panel docks: the view has its size for every frame below
    section(doc, view, False)
    view.fitAll()
    settle(300)
    add_sun(azimuth=200.0, elevation=50.0)
    scene_set(shadows=False, shadow_catcher=False, ambient_occlusion=False)
    check(wait_effects(view, set()), "section: the view starts with no effect")

    whole = grey(frame(view))
    section(doc, view, True)
    plain_image = frame(view)
    plain_image.save(str(OUT / "p34_e1m_section_plain.png"))
    plain = grey(plain_image)
    changed = numpy.abs(whole - plain) > DIFFERENT   # where the hidden half was drawn, and the cut face is now
    area = int(changed.sum())
    check(area > 0.02 * changed.size, "section: the plane hides the near half (%d px changed)" % area)

    def drawn_over(label, expected, **effects):
        scene_set(**{"shadows": False, "ambient_occlusion": False, **effects})
        check(wait_effects(view, expected), "section, %s: the view draws %s" % (label, sorted(expected) or "no effect"))
        image = frame(view)
        image.save(str(OUT / ("p34_e1m_section_%s.png" % label.replace(" ", "_"))))
        wrong = int(((numpy.abs(grey(image) - plain) > DIFFERENT) & changed).sum())
        note("section, %s: %d of the %d px the section changed differ from the plain section" % (label, wrong, area))
        check(wrong <= 0.005 * max(area, 1),
              "section, %s: the cut is clean, nothing of the hidden half is drawn (%d px)" % (label, wrong))

    drawn_over("shadows", set(), shadows=True)
    check("section-shadows" in rig._WARNED, "section: the status bar says shadows are off while the section is on")
    drawn_over("ambient occlusion", {"ambient_occlusion"}, ambient_occlusion=True)
    drawn_over("shadows and ambient occlusion", {"ambient_occlusion"}, shadows=True, ambient_occlusion=True)

    mirrors = rig._MIRRORS.get(id(view))
    caps = [nodes.name_of(mirrors.caps.getChild(i)) for i in range(mirrors.caps.getNumChildren())]
    step = mirrors.cut_step.translation.getValue().getValue()
    check(caps == [nodes.SECTION_CAP] and nodes.same_node(mirrors.ao.getChild(0), mirrors.cut)
          and step[1] > 0.0 and step[0] == step[2] == 0.0,
          "section: the ambient-occlusion pass draws the cap ahead of the model, a step inside the kept half "
          "(caps %s, step %s)" % (caps, tuple(step)))

    section(doc, view, False)
    check(wait_effects(view, {"shadows", "ambient_occlusion"}),
          "section cleared: shadows are back beside ambient occlusion (%s)" % rig.effects_in(view))
    check(mirrors.caps.getNumChildren() == 0 and mirrors.ao.getNumChildren() >= 1
          and not nodes.same_node(mirrors.ao.getChild(0), mirrors.cut),
          "section cleared: the ambient-occlusion pass holds the model alone")
    scene_set(shadows=False, ambient_occlusion=False)
    check(wait_effects(view, set()), "section: the effects go off")
    after = int((numpy.abs(grey(frame(view)) - whole) > DIFFERENT).sum())
    check(after <= 0.002 * whole.size, "section cleared, effects off: the view is as it was (%d px differ)" % after)


# ------------------------------------------------------------------ BUG-4711 / BUG-4712
def sketch_in_edit(doc, name, x0):
    sketch = doc.addObject("Sketcher::SketchObject", name)
    corners = [V(x0, 0, 0), V(x0 + 30, 0, 0), V(x0 + 30, 20, 0), V(x0, 20, 0)]
    for i in range(4):
        sketch.addGeometry(Part.LineSegment(corners[i], corners[(i + 1) % 4]), False)
    for i in range(4):
        sketch.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
    doc.recompute()
    Gui.Selection.clearSelection()
    Gui.getDocument(doc.Name).setEdit(sketch.Name)
    settle(800)
    return sketch


def region_selected(doc, sketch):
    """Out of the edit, with the face of ``sketch``'s surface selected (what Leave Sketch and Close leave)."""
    if Gui.getDocument(doc.Name).getInEdit() is not None:
        return False
    picked = Gui.Selection.getSelectionEx()
    return (len(picked) == 1 and getattr(picked[0].Object, "SourceSketch", None) is sketch
            and any(name.startswith("Face") for name in picked[0].SubElementNames))


def click_close():
    for button in Gui.getMainWindow().findChildren(QtWidgets.QPushButton):
        if button.isVisible() and button.text().replace("&", "") == "Close":
            button.click()
            return True
    return False


def extrude_region(doc, label, name, x0, leave):
    sketch = sketch_in_edit(doc, name, x0)
    check(leave(), "%s: the control is there" % label)
    check(wait_for(lambda: region_selected(doc, sketch)),
          "%s: the sketch is left with the face of its surface selected (%s)"
          % (label, [(s.ObjectName, s.SubElementNames) for s in Gui.Selection.getSelectionEx()]))
    wait_idle(30.0)
    button = ribbon_button("Sketch", "FoamCAD_SketchExtrudeRegion")
    live = button is not None and wait_for(button.isEnabled, 5.0)
    check(live, "%s: Extrude Region is live on that selection" % label)
    if not live:
        return
    solids, undo = sum(len(o.Shape.Solids) for o in doc.Objects if hasattr(o, "Shape")), doc.UndoCount
    button.click()
    check(wait_for(lambda: options_dock() is not None and "distance" in options_dock()._foamcad_fields),
          "%s: Pull opens with its distance" % label)
    dock = options_dock()
    if dock is None:
        return
    dock._foamcad_fields["distance"][0].setValue(10.0)
    settle(300)
    wait_idle(60.0)
    dock._foamcad_apply_button.click()
    made = wait_for(lambda: sum(len(o.Shape.Solids) for o in doc.Objects if hasattr(o, "Shape")) == solids + 1, 30.0)
    wait_idle(30.0)
    settle(300)
    volumes = [round(s.Volume, 3) for o in doc.Objects if hasattr(o, "Shape") for s in o.Shape.Solids]
    check(made and abs(volumes[-1] - 6000.0) < 1e-3 and doc.UndoCount == undo + 1,
          "%s: Done extrudes that region, one undo step (solids %s, undo %d -> %d)"
          % (label, volumes, undo, doc.UndoCount))
    dock = options_dock()
    if dock is not None and hasattr(dock, "_foamcad_close"):
        dock._foamcad_close()
        settle(300)


def extrude_after_leaving():
    doc = new_doc("P34Extrude")
    leave = ribbon_button("Sketch", "Sketcher_LeaveSketch")

    def leave_sketch():
        button = ribbon_button("Sketch", "Sketcher_LeaveSketch") or leave
        if button is not None:
            button.click()
        return button is not None

    extrude_region(doc, "Leave Sketch", "SkLeave", 0.0, leave_sketch)
    extrude_region(doc, "Close", "SkClose", 60.0, click_close)


def helix_from_a_sketch():
    window = Gui.getMainWindow()
    geometry, state = window.geometry(), window.windowState()
    window.showNormal()
    window.setGeometry(0, 30, 900, 1035)  # narrow: a notification bubble (800 px) reaches over the panel's Done
    settle(500)

    def bubbles():
        return [w for w in _qt_live.top_level_widgets() if w.isVisible() and w.objectName() == BUBBLE]

    try:
        doc = new_doc("P34Helix")
        check(wait_for(lambda: not bubbles(), 40.0), "helix: no earlier notification is still up")
        sketch_in_edit(doc, "SkHelix", 0.0)
        button = ribbon_button("Surface", "FoamCAD_CurveHelix")
        check(button is not None and button.isEnabled(), "helix: the Surface tab's Helix is live over an open sketch")
        if button is None:
            return
        button.click()
        opened = wait_for(lambda: options_dock() is not None and Gui.getDocument(doc.Name).getInEdit() is None
                          and "Helix" in options_dock().windowTitle(), 25.0)
        check(opened, "helix: the sketch is finished and the Helix panel opens")
        if not opened:
            return
        settle(1500)  # the notice of the hand-over is up
        dock = options_dock()
        done = dock._foamcad_apply_button
        at = done.mapToGlobal(done.rect().center())
        over = [w.geometry().getRect() for w in bubbles() if w.geometry().contains(at)]
        check(not over, "helix: no notification bubble lies over the panel's Done at %s (%s)" % (at.toTuple(), over))
        names, undo = {o.Name for o in doc.Objects}, doc.UndoCount
        QtTest.QTest.mouseClick(done, QtCore.Qt.MouseButton.LeftButton)
        made = wait_for(lambda: any(o.Name not in names for o in doc.Objects), 15.0)
        wait_idle(30.0)
        settle(300)
        new = [o.Name for o in doc.Objects if o.Name not in names]
        check(made and len(new) == 1 and doc.UndoCount == undo + 1,
              "helix: the first Done makes the helix, one undo step (new %s, undo %d -> %d)"
              % (new, undo, doc.UndoCount))
        dock = options_dock()
        if dock is not None and hasattr(dock, "_foamcad_close"):
            dock._foamcad_close()
            settle(300)
    finally:
        window.setGeometry(geometry)
        window.setWindowState(state)
        settle(300)


try:
    for part in (section_view, extrude_after_leaving, helix_from_a_sketch):
        try:
            part()
        except Exception as exc:  # noqa: BLE001 - a part that raises is a failed check; the others still run
            check(False, "%s raised %r" % (part.__name__, exc))
finally:
    finish("p34_e1m_section_extrude_helix_gui_check")
