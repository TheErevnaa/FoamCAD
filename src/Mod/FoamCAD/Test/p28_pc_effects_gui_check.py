# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 parity lane PC: the effect rows of the lane, live. Prints [PASS]/[FAIL] per parity row id.

Run with ``Distribution/gui_evidence.py --script Test/p28_pc_effects_gui_check.py``.

- INT (scene box): a visible sketch and a datum line count in the one scene box (Gui/scene_fx/scene_box.py).
- AO10: with shadows, AO and the dynamic grid on, the grid's node is in the ambient-occlusion mirror and not in
  the shadow-caster mirror.
- SH09: shadows and AO step aside while a sketch is created, selected or in edit, and come back within about
  0.5 s after (``navigation.is_editing()`` and the passes the view draws).
- CA02: the catcher's lowest light is the upstream slope 0.25; the catcher's live check is
  ``Test/p28_sr2_catcher_gui_check.py`` (adapted to the slope by this lane).
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p28_sr2_gui_common import (add_sun, box, check, finish, fx, navigation, new_doc, rig, scene_set,  # noqa: E402
                                settle, top_view, wait_effects)

import FoamApp as App  # noqa: E402
import FoamGui as Gui  # noqa: E402
import Part  # noqa: E402

from foamcad.scene import model as m  # noqa: E402
from Gui.commands import invoke  # noqa: E402
from Gui.scene_fx import nodes, scene_box  # noqa: E402

BOTH = {"shadows", "ambient_occlusion"}


def measured_box(doc, timeout_s=15.0):
    scene_box.mark_dirty(doc)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline and (scene_box.busy() or scene_box.box(doc) is None):
        settle(50)
    return scene_box.box(doc)


def wait_editing(wanted, timeout_s=3.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline and navigation.is_editing() != wanted:
        settle(50)
    return navigation.is_editing() == wanted


def run():
    # ---- INT: sketches and datums count in the scene box -------------------------------------------
    doc = new_doc("P28PCEffects")
    box(doc, "Ground", -100, -100, -1, 200, 200, 1)
    box(doc, "Box", -15, -15, 0, 30, 30, 30)
    view = top_view(doc)
    plain = measured_box(doc)
    sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
    sketch.addGeometry(Part.LineSegment(App.Vector(300, 0, 0), App.Vector(400, 0, 0)))
    doc.recompute()
    with_sketch = measured_box(doc)
    check(plain is not None and with_sketch is not None and with_sketch[3] > 399.0 > plain[3],
          "INT a visible sketch counts in the scene box (x max %s -> %s)" % (
              plain and plain[3], with_sketch and with_sketch[3]))
    sketch.Visibility = False
    doc.recompute()
    body = doc.addObject("PartDesign::Body", "Body")
    datum = body.newObject("PartDesign::Line", "DatumLine")
    datum.MapMode = "Deactivated"
    datum.Placement = App.Placement(App.Vector(0, -500, 0), App.Rotation())
    doc.recompute()
    with_datum = measured_box(doc)
    check(with_datum is not None and with_datum[1] < -450.0,
          "INT a visible datum line counts in the scene box (y min %s)" % (with_datum and with_datum[1]))
    doc.removeObject(datum.Name)
    doc.removeObject(body.Name)
    doc.recompute()
    settle(700)  # the sketch created above paused the effects; let the 500 ms check end it

    # ---- AO10: the grid enters the AO pass only ------------------------------------------------------
    add_sun()
    scene_set(shadows=True, ambient_occlusion=True, ao_radius=0)
    invoke(m.OP_GRID_SET, dynamic=True, ground_plane=True)
    settle(300)
    check(wait_effects(view, BOTH), "AO10 shadows and AO are drawn with the grid on")
    rig.sync_view(view, doc)
    mirrors = rig._MIRRORS.get(id(view))  # noqa: SLF001 - the check reads the rig's mirrors
    ao_names = [nodes.name_of(mirrors.ao.getChild(i)) for i in range(mirrors.ao.getNumChildren())] if mirrors else []
    caster_names = [nodes.name_of(mirrors.casters.getChild(i))
                    for i in range(mirrors.casters.getNumChildren())] if mirrors else []
    check(nodes.GRID_VIEW in ao_names, "AO10 the grid node is in the AO mirror (%d nodes)" % len(ao_names))
    check(mirrors is not None and nodes.GRID_VIEW not in caster_names and len(caster_names) >= 2,
          "AO10 the shadow-caster mirror is the model only (%d nodes, grid not among them)" % len(caster_names))

    # ---- SH09: the sketch pause ----------------------------------------------------------------------
    sketch.Visibility = True
    doc.recompute()
    check(wait_editing(False) and wait_effects(view, BOTH), "SH09 the effects are on with nothing selected")
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(sketch)
    check(wait_editing(True) and wait_effects(view, set()), "SH09 selecting a sketch pauses shadows and AO")
    Gui.Selection.clearSelection()
    started = time.monotonic()
    back = wait_editing(False) and wait_effects(view, BOTH)
    check(back, "SH09 clearing the selection gives them back (%.2f s)" % (time.monotonic() - started))
    Gui.getDocument(doc.Name).setEdit(sketch.Name)
    check(wait_editing(True) and wait_effects(view, set()), "SH09 a sketch in edit pauses them")
    Gui.getDocument(doc.Name).resetEdit()
    # leaving the sketcher selects the sketch again (a selected sketch keeps the pause, as upstream), twice: the
    # stock sketcher at once, then FoamCAD's region sync when it settles (draw_session._sync_regions). Wait for the
    # selection to settle, then clear it as a click on empty space would
    changes = [0]

    class Changes:
        def addSelection(self, *_a):  # noqa: N802 - FoamCAD API
            changes[0] += 1

        def clearSelection(self, *_a):  # noqa: N802
            changes[0] += 1

    watcher = Changes()
    Gui.Selection.addObserver(watcher)
    try:
        deadline, seen, quiet_since = time.monotonic() + 5.0, -1, time.monotonic()
        while time.monotonic() < deadline:
            if changes[0] != seen:
                seen, quiet_since = changes[0], time.monotonic()
            elif sketch in Gui.Selection.getSelection() and time.monotonic() - quiet_since > 0.8:
                break
            settle(50)
    finally:
        Gui.Selection.removeObserver(watcher)
    Gui.Selection.clearSelection()
    check(wait_editing(False) and wait_effects(view, BOTH), "SH09 leaving the sketch gives them back")
    second = doc.addObject("Sketcher::SketchObject", "Sketch2")
    check(navigation.is_editing(), "SH09 creating a sketch pauses them at once")
    doc.removeObject(second.Name)
    doc.recompute()
    check(wait_editing(False), "SH09 and the pause ends on the next check")

    # ---- CA02 --------------------------------------------------------------------------------------
    grazing = (1.0, 0.0, -0.01)
    low = fx.clamp_elevation(grazing)
    unit = fx.normalized(grazing)  # upstream: the unit vector's z held at -0.25, its x and y kept
    check(abs(low[2] - fx.normalized((unit[0], unit[1], -0.25))[2]) < 1e-9 and fx.CATCHER_MIN_SLOPE == 0.25
          and abs(fx.catcher_slopes(grazing)[0] - unit[0] / 0.25) < 1e-9,
          "CA02 a grazing light is held at the upstream slope 0.25 (z %.4f); live: p28_sr2_catcher_gui_check" % low[2])
    scene_set(shadows=False, ambient_occlusion=False)


try:
    run()
except Exception as exc:  # noqa: BLE001
    check(False, "ALL raised %r" % exc)
finally:
    finish("P28 PC EFFECTS GUI CHECK")
