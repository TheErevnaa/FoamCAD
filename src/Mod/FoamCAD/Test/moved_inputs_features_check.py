# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: Pull, sketch features, Loft and Sweep with references in parts at different places (F-21-1).

Each command runs with its inputs loose (the control: the numbers of WANT, read before the repair), all in one moved
part (the second control) and in parts at different places; see _moved_inputs.py.

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/moved_inputs_features_check.py      Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _moved_inputs import above, box, line, mm, run_cases, wire  # noqa: E402

A = box()
SKETCH = [(0, 0), (40, 0), (40, 30), (0, 30)]
SLANT = line((0, 0, 0), (10, 0, 30))


def loop(z, less=0):
    return wire((0, 0, z), (40 - less, 0, z), (40 - less, 30, z), (0, 30, z), (0, 0, z))


CASES = [
    ("Pull up to a face", "DIRECT.PULL.UP_TO", [("A", A), ("T", above(90))],
     dict(base="A", faces=[6], target="T", target_face=1)),
    ("Pull along an edge", "DIRECT.PULL.PLANAR", [("A", A), ("E", SLANT)],
     dict(base="A", faces=[6], distance=mm(20), direction="E.Edge1")),
    ("Pull as a new body", "DIRECT.PULL.PLANAR", [("A", A)],
     dict(base="A", faces=[6], distance=mm(30), result_policy="new_body")),
    ("Pull and join to a body", "DIRECT.PULL.PLANAR", [("B", box(0, 0, 60)), ("A", A)],
     dict(base="A", faces=[6], distance=mm(30), result_policy="join", target_body="B")),
    ("Pull along a path", "DIRECT.PULL.SWEEP", [("A", A), ("C", line((50, 25, 40), (50, 25, 90)))],
     dict(base="A", faces=[6], path="C")),
    ("Replace face", "DIRECT.REPLACE_FACE.ANALYTIC", [("A", A), ("T", above(60))],
     dict(base="A", faces=[6], target="T", target_face=1)),
    ("Move up to a face", "DIRECT.MOVE.BODY", [("A", A), ("T", above(90))],
     dict(base="A", up_to="T", up_to_sub="Face1", up_to_axis="Z")),
    ("Pad up to a face", "CAD.PAD", [("S", SKETCH), ("T", above(90))],
     dict(profile="S", end_condition="up_to_face", up_to_face="T.Face1", body=False)),
    ("Pad along an edge", "CAD.PAD", [("S", SKETCH), ("E", SLANT)],
     dict(profile="S", length=mm(20), direction="E.Edge1", body=False)),
    ("Pocket by a sketch", "CAD.POCKET", [("A", box(0, 0, -40)), ("S", SKETCH)],
     dict(base="A", profile="S", depth=mm(10), body=False)),
    ("Revolve about an edge", "CAD.REVOLVE", [("S", SKETCH), ("E", line((-20, 0, 0), (-20, 30, 0)))],
     dict(profile="S", axis="E.Edge1", angle=mm(180, "deg"), body=False)),
    ("Hole up to a face", "CAD.HOLE", [("A", A), ("T", above(15))],
     dict(base="A", face="Face6", diameter=mm(8), end_condition="up_to_surface", up_to="T.Face1")),
    ("Rib", "CAD.RIB", [("A", box().fuse(box(0, 0, 0, 10, 50, 100)).removeSplitter()),
                        ("C", line((10, 25, 80), (80, 25, 40)))],
     dict(base="A", profile="C.Edge1", thickness=mm(5))),
    ("Split line", "CAD.SPLIT_LINE", [("A", A), ("C", line((-10, 25, 60), (120, 25, 60)))],
     dict(target="A", mode="project", tool="C.Edge1", direction=[0, 0, -1])),
    ("Loft", "CAD.LOFT", [("S1", loop(0)), ("S2", loop(60, 10))], dict(sections=["S1", "S2"], solid=True)),
    ("Sweep", "CAD.SWEEP", [("S1", loop(0)), ("C", line((0, 0, 0), (0, 0, 70)))],
     dict(profile="S1", path="C", solid=True)),
    ("Boundary boss", "CAD.BOUNDARY.BOSS", [("A", A), ("S1", loop(40)), ("S2", loop(70, 10))],
     dict(target="A", mode="sections", sections=["S1", "S2"], result="boss")),
]
#: (low corner, high corner, volume, area, length) of each result, read from the version before the repair
WANT = {
    "Pull up to a face": [[0.0, 0.0, 0.0, 100.0, 50.0, 90.0, 450000.0, 37000.0, 1920.0]],
    "Pull along an edge": [[0.0, 0.0, 0.0, 106.32, 50.0, 58.97, 294868.33, 27794.73, 1880.0]],
    "Pull as a new body": [[0.0, 0.0, 40.0, 100.0, 50.0, 70.0, 150000.0, 19000.0, 1440.0]],
    "Pull and join to a body": [[0.0, 0.0, 40.0, 100.0, 50.0, 100.0, 300000.0, 28000.0, 1680.0]],
    "Pull along a path": [[0.0, 0.0, 0.0, 100.0, 50.0, 90.0, 450000.0, 37000.0, 1920.0]],
    "Replace face": [[0.0, 0.0, 0.0, 100.0, 50.0, 60.0, 300000.0, 28000.0, 1680.0]],
    "Move up to a face": [[0.0, 0.0, 90.0, 100.0, 50.0, 130.0, 200000.0, 22000.0, 1520.0]],
    "Pad up to a face":
        [[0.0, 0.0, 0.0, 40.0, 30.0, 90.0, 108000.0, 15000.0, 1280.0],
         [0.0, 0.0, 0.0, 40.0, 30.0, 90.0, 108000.0, 15000.0, 1280.0]],
    "Pad along an edge": [[0.0, 0.0, 0.0, 46.32, 30.0, 18.97, 22768.4, 5117.89, 720.0]],
    "Pocket by a sketch": [[0.0, 0.0, -40.0, 100.0, 50.0, 0.0, 188000.0, 22000.0, 1840.0]],
    "Revolve about an edge":
        [[-80.0, 0.0, -60.0, 40.0, 30.0, 0.0, 150796.45, 19992.92, 1565.31],
         [-80.0, 0.0, -60.0, 40.0, 30.0, 0.0, 150796.45, 19992.92, 1565.31]],
    "Hole up to a face": [[0.0, 0.0, 0.0, 100.0, 50.0, 40.0, 198743.36, 22628.32, 1670.53]],
    "Rib": [[0.0, 0.0, 0.0, 100.0, 50.0, 100.0, 237000.0, 31853.11, 2972.49]],
    "Split line": [[0.0, 0.0, 0.0, 100.0, 50.0, 40.0, 200000.0, 22000.0, 1720.0]],
    "Loft": [[0.0, 0.0, 0.0, 40.0, 30.0, 60.0, 63000.0, 9924.83, 1003.31]],
    "Sweep": [[0.0, 0.0, 0.0, 40.0, 30.0, 70.0, 84000.0, 12200.0, 1120.0]],
    "Boundary boss": [[0.0, 0.0, 0.0, 100.0, 50.0, 70.0, 231500.0, 25648.68, 2086.49]],
}
run_cases("moved_inputs_features_check", CASES, WANT)
