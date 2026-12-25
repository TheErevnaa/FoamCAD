# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: sketch, Body, wrap, curve and surface-set commands with inputs in parts at different places
(F-21-1): what moved_inputs_solids, _features and _surfaces leave out. See _moved_inputs.py for the ways.

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/moved_inputs_more_check.py      Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _moved_inputs import V, above, across, box, face, line, mm, run_cases, wire  # noqa: E402

import Part  # noqa: E402

SKETCH = [(10, 10), (130, 10), (130, 30), (10, 30)]
SMALL = [(10, 10), (30, 10), (30, 30), (10, 30)]
BODY = ("body", 100, 50, 40, 0, 0, 0)
NURBS = box().toNurbs()
TOP = next(i for i, f in enumerate(NURBS.Faces, 1) if abs(f.CenterOfMass.z - 40) < 1e-6)
LEFT = face((0, 0, 0), (20, 0, 0), (20, 10, 0), (0, 10, 0))
RIGHT = face((0, 10, 0), (0, 20, 0), (20, 20, 0), (20, 10, 0))
SLOPE = line((0, 0, 0), (10, 5, 0))
TUBE = [(-5, 10), (5, 10), (5, 30), (-5, 30)]

CASES = [
    ("Replace with a free-form face", "DIRECT.REPLACE_FACE.NURBS", [("A", NURBS), ("T", NURBS.Faces[TOP - 1].copy())],
     dict(base="A", face=TOP, replacement="T", max_deviation=mm(1))),
    ("Fill a loop", "DIRECT.FILL.LOOP_PATCH",
     [("E1", line((0, 0, 0), (50, 0, 0))), ("E2", line((50, 0, 0), (50, 50, 0))), ("E3", line((50, 50, 0), (0, 0, 0)))],
     dict(boundaries=["E1.Edge1", "E2.Edge1", "E3.Edge1"], method="filling")),
    ("Fill with a guide", "CAD.SURFACE.FILL",
     [("E1", wire((0, 0, 0), (50, 0, 0), (50, 50, 0), (0, 0, 0))), ("G", line((20, 5, 3), (40, 20, 3)))],
     dict(boundaries=["E1.Edge1", "E1.Edge2", "E1.Edge3"], guides=["G.Edge1"], method="filling")),
    ("Fillet with a hold line", "CAD.FILLET", [("A", box()), ("H", line((0, 10, 40), (100, 10, 40)))],
     dict(base="A", edges=[10], hold_line="H.Edge1")),
    ("Wrap", "CAD.WRAP", [("A", Part.makeCylinder(20, 60, V(0, 0, 0), V(0, 1, 0))), ("S", TUBE)],
     dict(base="A", face="A.Face1", sketch="S", mode="emboss", depth=mm(2))),
    ("Turn two faces over", "CAD.SURFACE.ORIENT", [("A", LEFT), ("B", RIGHT)], dict(source=["A", "B"], action="flip")),
    ("Symmetric halves", "CAD.SURFACE.SYMMETRIC",
     [("A", LEFT), ("B", face((0, 0, 0), (0, 0, 10), (20, 0, 10), (20, 0, 0)))],
     dict(half=["A", "B"], plane="YZ", continuity="G0"), "loose", "mixed"),
    ("Move two sets", "CAD.SURFACE.TRANSFORM", [("A", box()), ("B", box(200))],
     dict(source=["A", "B"], mode="move", offset=[mm(0), mm(5), mm(0)], copy=True, frame="world")),
    ("Twist two solids", "CAD.SURFACE.DEFORM", [("A", box(0, 0, 0, 50, 10, 10)), ("B", box(50, 0, 0, 50, 10, 10))],
     dict(source=["A", "B"], mode="twist", angle=mm(20, "deg"), axis=[1, 0, 0], length=mm(100),
          center=[mm(0), mm(0), mm(0)], frame="world")),
    ("Merge sketches", "CAD.SKETCH.MERGE", [("S", SMALL), ("Q", [(5, 5), (9, 5), (9, 9)])], dict(sketches=["S", "Q"])),
    ("Mirror a sketch", "CAD.SKETCH.MIRROR_SKETCH", [("S", SMALL)], dict(sketch="S", about="y_axis")),
    ("Convert an edge", "CAD.SKETCH.CONVERT", [("S", SMALL), ("E", line((0, 0, 0), (-50, 10, 0)))],
     dict(sketch="S", source=["E.Edge1"])),
    ("Convert a linked edge", "CAD.SKETCH.CONVERT", [("S", SMALL), ("E", line((0, 0, 0), (-50, 10, 0)))],
     dict(sketch="S", source=["E.Edge1"], link=True)),
    ("Pocket in a Body", "CAD.POCKET", [("A", BODY), ("S", SMALL)],
     dict(profile="S", base="A", depth=mm(10), reversed=True)),
    ("Pad in a Body", "CAD.PAD", [("A", BODY), ("S", SKETCH)], dict(profile="S", body="A", length=mm(60))),
    ("Pad in a Body up to a face", "CAD.PAD", [("A", BODY), ("S", SMALL), ("T", above(90, 5))],
     dict(profile="S", body="A", end_condition="up_to_face", up_to_face="T.Face1")),
    ("Pad in a Body up to a body", "CAD.PAD", [("A", BODY), ("S", SMALL), ("T", box(0, 0, 90))],
     dict(profile="S", body="A", end_condition="up_to_body", up_to_body="T")),
    ("Pad in a Body up to a vertex", "CAD.PAD", [("A", BODY), ("S", SMALL), ("T", box(0, 0, 70))],
     dict(profile="S", body="A", end_condition="up_to_vertex", up_to_vertex="T.Vertex2")),
    ("Pad in a Body along an edge", "CAD.PAD", [("A", BODY), ("S", SMALL), ("E", line((0, 0, 0), (10, 0, 30)))],
     dict(profile="S", body="A", length=mm(60), direction="E.Edge1")),
    ("Revolve in a Body", "CAD.REVOLVE", [("S", SMALL), ("E", line((-20, 0, 0), (-20, 30, 0)))],
     dict(profile="S", body=True, axis="E.Edge1", angle=mm(180, "deg"))),
    ("Pad of a solid", "CAD.PAD", [("A", box()), ("S", SKETCH)], dict(profile="S", base="A", length=mm(60))),
    ("Fuse two Bodies", "CAD.BOOLEAN.FUSE", [("A", BODY), ("B", ("body", 100, 50, 40, 60, 20, 10))],
     dict(base="A", tool="B")),
    ("Rib on a Body", "CAD.RIB", [("A", BODY), ("C", wire((10, 25, 40), (50, 25, 70), (90, 25, 40)))],
     dict(base="A", profile="C", thickness=mm(4))),
    ("Pattern of a Body along an edge", "CAD.PATTERN.LINEAR", [("A", ("body", 20, 20, 20, 0, 0, 0)), ("E", SLOPE)],
     dict(base="A", axis="E.Edge1", count=3, spacing=mm(40))),
    ("Pattern of a Body about an edge", "CAD.PATTERN.CIRCULAR",
     [("A", ("body", 20, 20, 20, 0, 0, 0)), ("E", line((100, 0, 0), (100, 0, 10)))],
     dict(base="A", axis="E.Edge1", count=3, angle=mm(360, "deg"))),
    ("Mirror of a Body about a face", "CAD.MIRROR", [("A", BODY), ("T", across(130))], dict(base="A", plane="T.Face1")),
    ("Hole in a Body up to a face", "CAD.HOLE", [("A", BODY), ("T", above(15))],
     dict(base="A", face="Face6", diameter=mm(8), end_condition="up_to_surface", up_to="T.Face1")),
]
#: (low corner, high corner, volume, area, length) of each result, read from the version before the repair
WANT = {
    "Symmetric halves": [[-20.0, 0.0, 0.0, 20.0, 10.0, 10.0, 0.0, 800.0, 240.0]],
    "Rib on a Body": [[0.0, 0.0, 0.0, 100.0, 50.0, 70.0, 204800.0, 24480.0, 2264.0]],
    "Replace with a free-form face": [[0.0, 0.0, 0.0, 100.0, 50.0, 40.0, 200000.0, 22000.0, 1520.0]],
    "Fill a loop": [[0.0, 0.0, 0.0, 50.0, 50.0, 0.0, 0.0, 1250.0, 170.71]],
    "Fill with a guide": [[0.0, 0.0, 0.0, 50.0, 50.0, 3.8, 0.0, 1315.86, 170.71]],
    "Fillet with a hold line": [[0.0, 0.0, 0.0, 100.0, 50.0, 40.0, 197853.98, 21527.88, 1702.83]],
    "Wrap": [[-20.0, 0.0, -20.0, 20.0, 60.0, 22.0, 75818.22, 10195.1, 842.65]],
    "Turn two faces over": [[0.0, 0.0, 0.0, 20.0, 20.0, 0.0, 0.0, 400.0, 120.0]],
    "Move two sets": [[0.0, 5.0, 0.0, 300.0, 55.0, 40.0, 400000.0, 44000.0, 3040.0]],
    "Twist two solids": [[0.0, -3.42, 0.0, 100.0, 10.0, 12.82, 0.0, 4399.17, 1120.49]],
    "Merge sketches": [[5.0, 5.0, 0.0, 30.0, 30.0, 0.0, 0.0, 0.0, 93.66]],
    "Mirror a sketch": [[-30.0, 10.0, 0.0, -10.0, 30.0, 0.0, 0.0, 0.0, 80.0]],
    "Convert an edge": [[-50.0, 0.0, 0.0, 30.0, 30.0, 0.0, 0.0, 0.0, 130.99]],
    "Convert a linked edge": [[10.0, 10.0, 0.0, 30.0, 30.0, 0.0, 0.0, 0.0, 80.0]],
    "Pocket in a Body": [[0.0, 0.0, 0.0, 100.0, 50.0, 40.0, 196000.0, 22800.0, 1920.0]],
    "Pad in a Body": [[0.0, 0.0, 0.0, 130.0, 50.0, 60.0, 272000.0, 31200.0, 3040.0]],
    "Pad in a Body up to a face": [[0.0, 0.0, 0.0, 100.0, 50.0, 91.6, 220560.0, 26112.08, 2251.22]],
    "Pad in a Body up to a body": [[0.0, 0.0, 0.0, 100.0, 50.0, 90.0, 220000.0, 26000.0, 2240.0]],
    "Pad in a Body up to a vertex": [[0.0, 0.0, 0.0, 100.0, 50.0, 70.0, 212000.0, 24400.0, 2080.0]],
    "Pad in a Body along an edge": [[0.0, 0.0, 0.0, 100.0, 50.0, 56.92, 206768.4, 23390.29, 1982.69]],
    "Revolve in a Body":
        [[-70.0, 10.0, -50.0, 30.0, 30.0, 0.0, 50265.48, 10853.1, 1325.31],
         [-70.0, 10.0, -50.0, 30.0, 30.0, 0.0, 50265.48, 10853.1, 1325.31]],
    "Pad of a solid":
        [[0.0, 0.0, 0.0, 130.0, 50.0, 60.0, 272000.0, 31200.0, 3040.0],
         [0.0, 0.0, 0.0, 130.0, 50.0, 60.0, 272000.0, 31200.0, 3040.0]],
    "Fuse two Bodies": [[0.0, 0.0, 0.0, 160.0, 70.0, 50.0, 364000.0, 37400.0, 3040.0]],
    "Pattern of a Body along an edge": [[0.0, 0.0, 0.0, 91.55, 55.78, 20.0, 24000.0, 7200.0, 1440.0]],
    "Pattern of a Body about an edge": [[0.0, -96.6, 0.0, 167.32, 86.6, 20.0, 24000.0, 7200.0, 1440.0]],
    "Mirror of a Body about a face": [[160.0, 0.0, 0.0, 260.0, 50.0, 40.0, 200000.0, 22000.0, 1520.0]],
    "Hole in a Body up to a face": [[0.0, 0.0, 0.0, 100.0, 50.0, 40.0, 198743.36, 22628.32, 1670.53]],
}
run_cases("moved_inputs_more_check", CASES, WANT)
