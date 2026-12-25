# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-FQ (live), BUG-3214: Pull on a sketch region opens at its starting length, so Enter commits.

Before: Pull Sketch Region opened at Distance 0 ('At starting face - no change'), so Enter or Done right after
opening committed nothing. Now the Distance opens at PullSketchRegion.default_length (10 mm): Enter with nothing
typed makes one solid 10 mm tall in one undo step; Esc still closes in one press with no undo step.
Driven only by the MCP input tools; the fixture is a 20 x 10 rectangle sketch built on the GUI thread (lane 3-A FU).
Run: python <gui_slot.py> <token> --runtime b --script Test/bug3214_sketch_pull_start_gui_check.py --json <out>
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)  # the 3-A check's module runs its scenario at import: not here
try:
    import p24_w3a_route_gui_check as R  # noqa: E402
finally:
    L.run = _run
import FoamApp as App  # noqa: E402

ACTION = "FoamCAD_DirectPullSketchRegion"
SKETCH = ("Sketch", "")


def fx_sketch(doc):
    import Part
    sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
    pts = [App.Vector(0, 0, 0), App.Vector(20, 0, 0), App.Vector(20, 10, 0), App.Vector(0, 10, 0)]
    for a, b in zip(pts, pts[1:] + pts[:1]):
        sketch.addGeometry(Part.LineSegment(a, b))


def solids(_doc):
    import FoamApp
    doc = FoamApp.ActiveDocument
    return [(o.Name, round(o.Shape.BoundBox.ZLength, 3)) for o in doc.Objects
            if o.TypeId != "Sketcher::SketchObject" and hasattr(o, "Shape") and o.Shape.Solids]


def scenario(live, lane):
    run = R.Run(live, lane)
    try:
        if run.open("Sketch pull opens", fx_sketch, [SKETCH], ACTION):
            run.settle()
            field = live.field("distance") or {}
            number = re.search(r"-?\d+(?:[.,]\d+)?", str(field.get("value", "")))
            lane.check(number is not None and abs(float(number.group(0).replace(",", ".")) - 10.0) < 1e-6,
                       "Pull Sketch Region opens at Distance 10 mm (not 0)", field.get("value"))
            undo0 = run.undo()
            live.keys("Return", wait_ms=500)  # D5 (owner 2026-11-24): the first Enter asks once about untouched values
            live.keys("Return", wait_ms=1500)
            undo1 = run.wait_undo(undo0)
            made = live.gui(solids)
            lane.check(undo1 - undo0 == 1, "Enter, Enter right after opening commits one undo step", [undo0, undo1])
            lane.check(any(abs(z - 10.0) < 1e-3 for _n, z in made), "the solid is 10 mm tall", made)
            lane.check(not live.active().get("options_tool"), "OD-1: opened by a single click, it ends after Enter",
                       live.active())
            live.esc_to_idle()
        if run.open("Sketch pull Esc", fx_sketch, [SKETCH], ACTION):
            run.settle()
            undo0 = run.undo()
            presses = live.esc_to_idle()
            lane.check(presses == 1 and run.undo() == undo0 and not live.gui(solids),
                       "Esc closes in one press, no undo step, nothing made", [presses, undo0, run.undo()])
    finally:
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass


L.run(scenario, "bug3214_sketch_pull_start_gui_check", timeout=600)
