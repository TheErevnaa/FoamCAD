# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-029 lane C1b (live), BUG-4034: Merge Sketches carries the expressions of driving dimensions.

SketchObject::addCopyOfConstraints read the constraint count after setValues, so its expression-copy loop
never ran and a merged sketch lost every expression (introduced upstream in 2020, "use move semantics").
Fixture on the GUI thread: sketch MxA (a line, Distance "w" driven by the expression 2 * 3 mm) and sketch MxB
(a circle). Both selected, Sketcher_MergeSketches; the new sketch must hold the expression on its copy of "w".
Run: python <gui_slot.py> <token> --runtime b --script Test/bug4034_merge_expressions_p29_gui_check.py --json <out>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def fixture(doc):
    import FoamApp
    import Part
    import Sketcher
    a = doc.addObject("Sketcher::SketchObject", "MxA")
    a.addGeometry(Part.LineSegment(FoamApp.Vector(0, 0, 0), FoamApp.Vector(5, 0, 0)))
    a.renameConstraint(a.addConstraint(Sketcher.Constraint("Distance", 0, 5.0)), "w")
    a.setExpression("Constraints.w", "2 * 3 mm")
    b = doc.addObject("Sketcher::SketchObject", "MxB")
    b.addGeometry(Part.Circle(FoamApp.Vector(10, 0, 0), FoamApp.Vector(0, 0, 1), 2))
    doc.recompute()
    return [e for _p, e in a.ExpressionEngine]


def merge(doc):
    import FoamGui
    before = {o.Name for o in doc.Objects}
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, "MxA")
    FoamGui.Selection.addSelection(doc.Name, "MxB")
    FoamGui.runCommand("Sketcher_MergeSketches", 0)
    doc.recompute()
    made = [o for o in doc.Objects if o.Name not in before]
    if len(made) != 1:
        return {"made": [o.Name for o in made]}
    sk = made[0]
    return {"made": [sk.Name], "expressions": [e for _p, e in sk.ExpressionEngine],
            "w": [c.Value for c in sk.Constraints if c.Name == "w"],
            "malformed": list(sk.MalformedConstraints)}


def scenario(live, lane):
    source = live.gui(fixture)
    if not lane.check(any("2 * 3" in e for e in source), "fixture: MxA holds Distance w = 2 * 3 mm", source):
        return
    got = live.gui(merge)
    lane.check(len(got.get("made", [])) == 1, "Merge Sketches makes one new sketch", got)
    lane.check(any("2 * 3" in e for e in got.get("expressions", [])) and got.get("malformed") == [],
               "BUG-4034: the merged sketch keeps the expression on its copy of w", got)
    lane.check(got.get("w") and abs(got["w"][0] - 6.0) < 1e-9, "the merged w evaluates to 6 mm", got)


L.run(scenario, "bug4034_merge_expressions_p29_gui_check")
