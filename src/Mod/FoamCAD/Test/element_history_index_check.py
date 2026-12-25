# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check of BUG-5082: the history of a face names its own source when the number after a shortened
name is 10 or more.

A sketch with 14 sides is extruded and cut twice; the history of every side face of the last cut ends at the sketch
edge below that face. From the tenth side on it named another edge, or one that is not there ("g52" for "g12").

    python Distribution/run_checks.py --filter element_history_index_check --no-units
"""

from __future__ import annotations

import math
import sys
import traceback

import FoamApp
import Part
from FoamApp import Vector

SIDES = 14
RESULTS, FAILED = [], []


def check(label, ok, detail=""):
    RESULTS.append(bool(ok))
    if ok:
        print(f"[PASS] BUG-5082 {label}", flush=True)
    else:  # at the end, because the evidence keeps the last lines only
        FAILED.append(f"[FAIL] BUG-5082 {label}  ({detail})")


def cut(doc, base, x):
    tool = doc.addObject("Part::Cylinder", "Tool")
    tool.Radius, tool.Height, tool.Placement.Base = 5, 100, Vector(x, 0, -20)
    made = doc.addObject("Part::Cut", "Cut")
    made.Base, made.Tool = base, tool
    return made


def main():
    doc = FoamApp.newDocument("ElementHistory")
    try:
        sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
        points = [Vector(50 * math.cos(2 * math.pi * k / SIDES), 50 * math.sin(2 * math.pi * k / SIDES), 0)
                  for k in range(SIDES)]
        sketch.Geometry = [Part.LineSegment(points[k], points[(k + 1) % SIDES]) for k in range(SIDES)]
        pad = doc.addObject("Part::Extrusion", "Pad")
        pad.Base, pad.DirMode, pad.LengthFwd, pad.Solid = sketch, "Normal", 20, True
        last = cut(doc, cut(doc, pad, 0), 20)
        doc.recompute()
        edges = {tuple(round(v, 3) for v in edge.CenterOfMass)[:2]: sketch.Shape.ElementReverseMap[f"Edge{k}"]
                 for k, edge in enumerate(sketch.Shape.Edges, 1)}
        sides, wrong = 0, []
        for k, face in enumerate(last.Shape.Faces, 1):
            below = edges.get(tuple(round(v, 3) for v in face.CenterOfMass)[:2])
            if below is None:  # top, bottom or the wall of a hole
                continue
            sides += 1
            source, name = last.getElementHistory(f"Face{k}")[-1][:2]
            if getattr(source, "Name", source) != sketch.Name or name != below:
                wrong.append((f"Face{k}", below, getattr(source, "Name", source), name))
        check(f"all {SIDES} side faces are found", sides == SIDES, sides)
        check("the history of each side face ends at the sketch edge below it", not wrong,
              f"{len(wrong)} of {sides} wrong; face, edge, source, name there: {wrong}")
    finally:
        FoamApp.closeDocument(doc.Name)


try:
    main()
except Exception:  # noqa: BLE001
    check("the check ran to the end", False, traceback.format_exc()[-600:])
print("\n".join(FAILED))
print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")
sys.stdout.flush()
