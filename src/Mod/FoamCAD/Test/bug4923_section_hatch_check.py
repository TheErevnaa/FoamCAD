# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4923, headless: print, DXF and DWG hatch the material a section cuts, and nothing else.

Two bodies side by side: a 100 x 40 x 30 block with a through hole (d 10) and a blind hole (d 8, 12 deep), and a
20 x 40 x 30 block. Plain, offset and half sections of them, one also turned and at 1:2. The hatch lines are read from
the exported DXF; their length times their spacing is the hatched area, compared with the cut area worked out by hand,
and every piece of them has to lie in the cut material.
Run: python Distribution/run_checks.py --only bug4923_section_hatch_check.py --no-units
"""

from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

import FoamApp
import Part

sys.modules["__main__"].App = FoamApp  # TechDraw's own scripts run there

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
WORK = Path(tempfile.mkdtemp(prefix="bug4923_"))
SPACING = 3.0  # mm between the default hatch's lines
#: the cut material in the model's (x, z), as (x0, z0, x1, z1)
OTHER = (120, 0, 140, 30)
OFFSET = [(0, 0, 20, 30), (30, 0, 71, 30), (71, 0, 79, 18), (79, 0, 100, 30), OTHER]
PLAIN = [(0, 0, 20, 30), (30, 0, 100, 30), OTHER]
HALF = [(70, 0, 100, 30), OTHER]
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s -- %s" % ("PASS" if condition else "FAIL", label, detail), flush=True)


def mm(value):
    return Quantity(float(value), "mm")


def dxf_lines(path):
    """((x0, y0), (x1, y1)) of every LINE of a DXF, read tag by tag here (not with the product's reader)."""
    tags = Path(path).read_text(encoding="cp1252").splitlines()
    entities = []
    for code, value in zip(tags[::2], tags[1::2]):
        if int(code) == 0:
            entities.append({0: value})
        elif entities:
            entities[-1][int(code)] = value
    return [((float(e[10]), float(e[20])), (float(e[11]), float(e[21]))) for e in entities if e[0] == "LINE"]


def main():
    doc = FoamApp.newDocument("Hatch4923")
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)

    def do(operation, **params):
        result = facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))
        if not result.succeeded:
            raise RuntimeError("%s: %s" % (operation, result.message))

    block = Part.makeBox(100, 40, 30).cut(Part.makeCylinder(5, 30, V(25, 10, 0)))
    doc.addObject("Part::Feature", "Block").Shape = block.cut(Part.makeCylinder(4, 12, V(75, 30, 18)))
    doc.addObject("Part::Feature", "Other").Shape = Part.makeBox(20, 40, 30, V(120, 0, 0))
    doc.recompute()

    bends = [[mm(x), mm(y), mm(0)] for x, y in ((-5, 10), (50, 10), (50, 30), (150, 30))]
    cases = (("Plain", 1.0, 0.0, PLAIN, dict(axis="y", offset=mm(10))),
             ("Offset", 1.0, 0.0, OFFSET, dict(kind="offset", points=bends)),
             ("Half", 1.0, 0.0, HALF, dict(kind="half", half="right", axis="y", offset=mm(10))),
             ("Turned", 0.5, 30.0, OFFSET, dict(kind="offset", points=bends)))
    for name, scale, turn, cut, how in cases:
        do("DRAWING.NEW_SHEET", name=name)
        do("DRAWING.VIEW.BASE", name=name + "Top", sheet=name, direction="top", source=["Block", "Other"], scale=scale,
           x=mm(150), y=mm(200))
        do("DRAWING.VIEW.SECTION", name=name + "Cut", base=name + "Top", side="-", gap=mm(20), **how)
        view = doc.getObject(name + "Cut")
        if turn:
            view.Rotation = turn
            doc.recompute()
        if view.XDirection.x < 0.99:
            raise RuntimeError("%s is not seen with x to the right: %s" % (name, view.XDirection))
        path = WORK / (name + ".dxf")
        do("DRAWING.EXPORT.DXF", sheet=name, path=str(path))
        c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))

        def model(p, view=view, c=c, s=s, scale=scale):
            u, v = p[0] - float(view.X), p[1] - float(view.Y)
            return 70 + (u * c + v * s) / scale, 15 + (v * c - u * s) / scale

        total = outside = 0.0
        for p, q in dxf_lines(path):
            if abs(math.degrees(math.atan2(q[1] - p[1], q[0] - p[0])) % 180.0 - 45.0) > 0.1:
                continue
            length = math.dist(p, q)
            total += length
            steps = max(1, int(length / 0.2))
            for k in range(steps):
                t = (k + 0.5) / steps
                x, z = model((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
                if not any(x0 - 0.1 <= x <= x1 + 0.1 and z0 - 0.1 <= z <= z1 + 0.1 for x0, z0, x1, z1 in cut):
                    outside += length / steps
        area = sum((x1 - x0) * (z1 - z0) for x0, z0, x1, z1 in cut)
        hatched = total * SPACING / scale ** 2
        check("%s: the hatched area is the cut area" % name, abs(hatched - area) < 0.04 * area,
              "%.0f of %.0f mm2" % (hatched, area))
        check("%s: no hatch outside the cut material" % name, outside < 0.01 * max(total, 1.0),
              "%.1f of %.1f mm of hatch line" % (outside, total))
    print("RESULT: %d passed, %d failed" % (passed, failed), flush=True)
    if failed or not passed:
        raise SystemExit(1)


main()
