# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: solid commands with inputs in parts at different places (F-21-1).

Each command runs with its inputs loose (the control: the numbers of WANT, read before the repair), all in one moved
part (the second control) and in parts at different places; see _moved_inputs.py.

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/moved_inputs_solids_check.py      Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _moved_inputs import across, box, line, mm, run_cases  # noqa: E402

A, B = box(), box(60, 20, 10)
CASES = [
    ("Fuse", "CAD.BOOLEAN.FUSE", [("A", A), ("B", B)], dict(base="A", tool="B")),
    ("Fuse three", "CAD.BOOLEAN.FUSE", [("A", A), ("B", B), ("D", box(120, 30, 20))], dict(base="A", tools=["B", "D"])),
    ("Cut", "CAD.BOOLEAN.CUT", [("A", A), ("B", B)], dict(base="A", tool="B")),
    ("Common", "CAD.BOOLEAN.COMMON", [("A", A), ("B", B)], dict(base="A", tool="B")),
    ("Combine merge", "DIRECT.COMBINE.MERGE", [("A", A), ("B", B)], dict(base="A", tool="B")),
    ("Body merge", "CAD.BODY.MERGE", [("A", ("body", 100, 50, 40, 0, 0, 0)), ("B", ("body", 100, 50, 40, 60, 20, 10))],
     dict(base="A", tools=["B"])),
    ("Split body", "DIRECT.SPLIT.BODY", [("A", A), ("T", across(30))], dict(base="A", tool="T")),
    ("Split into solids", "DIRECT.SPLIT.BODY", [("A", A.fuse(box(150)))], dict(base="A")),
    ("Split face", "DIRECT.SPLIT.FACE", [("A", A), ("T", across(30))], dict(base="A", tool="T")),
    ("Imprint", "DIRECT.IMPRINT", [("A", A), ("T", across(30))], dict(base="A", tool="T", tool_face="Face1")),
    ("Mirror about a face", "CAD.MIRROR", [("A", A), ("T", across(130))], dict(base="A", plane="T.Face1")),
    ("Mirror about a datum plane", "CAD.MIRROR", [("A", A), ("DatumPlane", ("plane", 130))],
     dict(base="A", plane="DatumPlane")),
    ("Mirror in a Body about a datum plane", "CAD.MIRROR",
     [("A", ("body", 100, 50, 40, 10, 20, 30)), ("DatumPlane", ("plane", 80))],
     dict(base="A", plane="DatumPlane", fuse=True)),
    ("Split by a datum plane", "DIRECT.SPLIT.BODY", [("A", A), ("DatumPlane", ("plane", 30))],
     dict(base="A", tool="DatumPlane")),
    ("Linear pattern", "CAD.PATTERN.LINEAR", [("A", A), ("E", line((0, 0, 0), (0, 0, 10)))],
     dict(base="A", axis="E.Edge1", count=3, spacing=mm(60))),
    ("Circular pattern", "CAD.PATTERN.CIRCULAR", [("A", A), ("E", line((200, 0, 0), (200, 0, 10)))],
     dict(base="A", axis="E.Edge1", count=3, angle=mm(360, "deg"))),
    ("Pattern along a curve", "CAD.PATTERN.DRIVEN",
     [("A", box(0, 0, 0, 10, 10, 10)), ("C", line((0, 0, 0), (0, 200, 0)))],
     dict(base="A", driver="curve", reference="C.Edge1", count=3)),
    ("Scale about a point", "CAD.SCALE", [("A", A), ("B", B)],
     dict(target=["A"], factor=mm(2, "ratio"), about="B.Vertex1")),
]
#: (low corner, high corner, volume, area, length) of each result, read from the version before the repair
WANT = {
    "Fuse": [[0.0, 0.0, 0.0, 160.0, 70.0, 50.0, 364000.0, 37400.0, 3040.0]],
    "Fuse three": [[0.0, 0.0, 0.0, 220.0, 80.0, 60.0, 516000.0, 51400.0, 4560.0]],
    "Cut": [[0.0, 0.0, 0.0, 100.0, 50.0, 40.0, 164000.0, 22000.0, 1920.0]],
    "Common": [[60.0, 20.0, 10.0, 100.0, 50.0, 40.0, 36000.0, 6600.0, 800.0]],
    "Combine merge": [[0.0, 0.0, 0.0, 160.0, 70.0, 50.0, 364000.0, 37400.0, 3040.0]],
    "Body merge": [[0.0, 0.0, 0.0, 160.0, 70.0, 50.0, 364000.0, 37400.0, 3040.0]],
    "Split body":
        [[0.0, 0.0, 0.0, 30.0, 50.0, 40.0, 60000.0, 9400.0, 960.0],
         [30.0, 0.0, 0.0, 100.0, 50.0, 40.0, 140000.0, 16600.0, 1280.0]],
    "Split into solids":
        [[0.0, 0.0, 0.0, 100.0, 50.0, 40.0, 200000.0, 22000.0, 1520.0],
         [150.0, 0.0, 0.0, 250.0, 50.0, 40.0, 200000.0, 22000.0, 1520.0]],
    "Split face": [[0.0, 0.0, 0.0, 100.0, 50.0, 40.0, 200000.0, 22000.0, 1880.0]],
    "Imprint": [[0.0, 0.0, 0.0, 100.0, 50.0, 40.0, 200000.0, 22000.0, 1880.0]],
    "Mirror about a face": [[160.0, 0.0, 0.0, 260.0, 50.0, 40.0, 200000.0, 22000.0, 1520.0]],
    "Mirror about a datum plane": [[160.0, 0.0, 0.0, 260.0, 50.0, 40.0, 200000.0, 22000.0, 1520.0]],
    "Mirror in a Body about a datum plane": [[10.0, 20.0, 30.0, 150.0, 70.0, 70.0, 280000.0, 29200.0, 1840.0]],
    "Split by a datum plane":
        [[0.0, 0.0, 0.0, 30.0, 50.0, 40.0, 60000.0, 9400.0, 960.0],
         [30.0, 0.0, 0.0, 100.0, 50.0, 40.0, 140000.0, 16600.0, 1280.0]],
    "Linear pattern": [[0.0, 0.0, 0.0, 100.0, 50.0, 160.0, 600000.0, 66000.0, 4560.0]],
    "Circular pattern": [[0.0, -198.21, 0.0, 343.3, 173.21, 40.0, 600000.0, 66000.0, 4560.0]],
    "Pattern along a curve": [[0.0, 0.0, 0.0, 10.0, 210.0, 10.0, 3000.0, 1800.0, 720.0]],
    "Scale about a point": [[-60.0, -20.0, -50.0, 140.0, 80.0, 30.0, 1600000.0, 88000.0, 3040.0]],
}
run_cases("moved_inputs_solids_check", CASES, WANT)
