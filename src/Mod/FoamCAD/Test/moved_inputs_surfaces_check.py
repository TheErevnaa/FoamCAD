# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: surface and curve commands with inputs in parts at different places (F-5-5, F-21-1).

Each command runs with its inputs loose (the control: the numbers of WANT, read before the repair), all in one moved
part (the second control) and in parts at different places; see _moved_inputs.py.

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/moved_inputs_surfaces_check.py      Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _moved_inputs import across, box, face, line, mm, run_cases  # noqa: E402

LOW, NEXT = face((0, 0, 0), (20, 0, 0), (20, 10, 0), (0, 10, 0)), face((0, 10, 0), (20, 10, 0), (20, 20, 0), (0, 20, 0))
HIGH = face((0, 30, 10), (20, 30, 10), (20, 40, 10), (0, 40, 10))
E1, E2 = line((0, 0, 0), (50, 0, 0)), line((0, 40, 10), (50, 40, 10))
SIDE = line((50, 0, 0), (50, 50, 10))
SQUARE = [("E1", E1), ("E2", line((50, 0, 0), (50, 50, 0))), ("E3", line((50, 50, 0), (0, 50, 0))),
          ("E4", line((0, 50, 0), (0, 0, 0)))]
EDGES = ["E1.Edge1", "E2.Edge1", "E3.Edge1", "E4.Edge1"]
CASES = [
    ("Sew", "CAD.SURFACE.SEW", [("A", LOW), ("B", NEXT)], dict(sources=["A", "B"])),
    ("To NURBS", "CAD.SURFACE.TO_NURBS", [("A", LOW), ("B", NEXT)], dict(source=["A", "B"])),
    ("Blend curve", "CAD.CURVE.BLEND", [("E1", E1), ("E2", line((80, 30, 0), (120, 30, 10)))],
     dict(start="E1.Edge1", start_end="end", end="E2.Edge1", end_end="start")),
    ("Composite curve", "CAD.CURVE.COMPOSITE", [("E1", E1), ("E2", SIDE)], dict(sources=["E1", "E2"])),
    ("Boundary surface", "CAD.SURFACE.BOUNDARY", [("E1", E1), ("E2", E2)], dict(boundary=["E1.Edge1", "E2.Edge1"])),
    ("Ruled", "CAD.SURFACE.RULED", [("E1", E1), ("E2", E2)], dict(curves=["E1", "E2"])),
    ("Fill", "CAD.SURFACE.FILL", SQUARE, dict(boundaries=EDGES, method="filling")),
    ("Planar surface", "CAD.SURFACE.PLANAR", SQUARE, dict(boundary=EDGES)),
    ("Blend surface", "CAD.SURFACE.BLEND", [("A", LOW), ("B", HIGH)],
     dict(first_edge="A.Edge3", second_edge="B.Edge1", continuity="G1")),
    ("Network", "CAD.SURFACE.NETWORK",
     [("E1", E1), ("E2", line((0, 40, 0), (50, 40, 0))), ("E3", line((0, 0, 0), (0, 40, 0))),
      ("E4", line((50, 0, 0), (50, 40, 0)))], dict(profiles=["E1", "E2"], guides=["E3", "E4"])),
    ("Sweep on two rails", "CAD.SURFACE.SWEEP2",
     [("S", line((0, 0, 0), (0, 40, 0))), ("E1", E1), ("E2", line((0, 40, 0), (50, 60, 0)))],
     dict(profile="S", rail1="E1", rail2="E2")),
    ("Profile along a path", "CAD.SURFACE.PROFILE",
     [("E1", line((0, 0, 0), (0, 30, 0))), ("C", line((0, 0, 0), (60, 0, 10)))],
     dict(profile=["E1"], kind="sweep", path="C")),
    ("Match", "CAD.SURFACE.MATCH", [("B", face((0, 10, .5), (20, 10, .5), (20, 20, .5), (0, 20, .5))), ("A", LOW)],
     dict(target="B", reference="A", continuity="G0", max_deformation=mm(50))),
    ("Trim", "CAD.SURFACE.TRIM", [("A", LOW), ("T", across(12))], dict(target=["A"], tool=["T"])),
    ("Extend to a face", "CAD.SURFACE.EXTEND",
     [("A", LOW), ("T", face((-50, 40, -50), (70, 40, -50), (70, 40, 50), (-50, 40, 50)))],
     dict(edge="A.Edge3", to_face="T.Face1")),
    ("Intersection curve", "CAD.CURVE.INTERSECT", [("A", box()), ("B", box(60, 20, 10))], dict(a="A", b="B")),
    ("Curve project", "CAD.CURVE.PROJECT", [("E1", line((10, 10, 80), (90, 30, 80))), ("A", box())],
     dict(source="E1.Edge1", targets=["A.Face6"], direction=[0, 0, -1])),
    ("Curve trim", "CAD.CURVE.TRIM", [("E1", E1), ("E2", line((20, -20, 0), (20, 20, 0)))],
     dict(source="E1.Edge1", boundary="E2.Edge1", keep="start")),
    ("Curve offset on a face", "CAD.CURVE.OFFSET", [("E1", line((0, 10, 40), (100, 10, 40))), ("A", box())],
     dict(source="E1.Edge1", mode="surface", face="A.Face6", distance=mm(5))),
    ("Curve through points", "CAD.CURVE.CREATE", [("E1", E1), ("E2", line((80, 30, 0), (120, 30, 10)))],
     dict(kind="spline", vertices=["E1.Vertex1", "E1.Vertex2", "E2.Vertex1"])),
    ("Offset surface, one input", "CAD.SURFACE.OFFSET", [("A", LOW)], dict(source=["A"], distance=mm(3))),
]
#: (low corner, high corner, volume, area, length) of each result, read from the version before the repair
WANT = {
    "Sew": [[0.0, 0.0, 0.0, 20.0, 20.0, 0.0, 0.0, 400.0, 120.0]],
    "To NURBS": [[0.0, 0.0, 0.0, 20.0, 20.0, 0.0, 0.0, 400.0, 120.0]],
    "Blend curve": [[50.0, 0.0, -2.03, 80.0, 30.0, 0.0, 0.0, 0.0, 47.07]],
    "Composite curve": [[0.0, 0.0, 0.0, 50.0, 50.0, 10.0, 0.0, 0.0, 100.99]],
    "Boundary surface": [[0.0, 0.0, 0.0, 50.0, 40.0, 10.0, 0.0, 2061.55, 182.46]],
    "Ruled": [[0.0, 0.0, 0.0, 50.0, 40.0, 10.0, 0.0, 2061.55, 182.46]],
    "Fill": [[0.0, 0.0, 0.0, 50.0, 50.0, 0.0, 0.0, 2500.0, 200.0]],
    "Planar surface": [[0.0, 0.0, 0.0, 50.0, 50.0, 0.0, 0.0, 2500.0, 200.0]],
    "Blend surface": [[0.0, 10.0, 0.0, 20.0, 30.0, 10.0, 0.0, 456.25, 85.63]],
    "Network": [[0.0, 0.0, 0.0, 50.0, 40.0, 0.0, 0.0, 2000.0, 180.0]],
    "Sweep on two rails": [[0.0, 0.0, 0.0, 50.0, 60.0, 0.0, 0.0, 2500.0, 203.85]],
    "Profile along a path": [[0.0, 0.0, 0.0, 60.0, 30.0, 10.0, 0.0, 1824.83, 181.66]],
    "Match": [[0.0, 10.0, 0.0, 20.0, 20.0, 0.5, 0.0, 200.46, 60.05]],
    "Trim": [[0.0, 0.0, 0.0, 20.0, 10.0, 0.0, 0.0, 200.0, 80.0]],
    "Extend to a face": [[0.0, 0.0, 0.0, 20.0, 40.0, 0.0, 0.0, 800.0, 120.0]],
    "Intersection curve": [[60.0, 20.0, 10.0, 100.0, 50.0, 40.0, 0.0, 0.0, 200.0]],
    "Curve project": [[10.0, 10.0, 40.0, 90.0, 30.0, 40.0, 0.0, 0.0, 82.46]],
    "Curve trim": [[0.0, 0.0, 0.0, 20.0, 0.0, 0.0, 0.0, 0.0, 20.0]],
    "Curve offset on a face": [[0.0, 15.0, 40.0, 100.0, 15.0, 40.0, 0.0, 0.0, 100.0]],
    "Curve through points": [[0.0, -4.78, 0.0, 80.0, 30.0, 0.0, 0.0, 0.0, 94.38]],
    "Offset surface, one input": [[0.0, 0.0, 3.0, 20.0, 10.0, 3.0, 0.0, 200.0, 60.0]],
}
run_cases("moved_inputs_surfaces_check", CASES, WANT)
