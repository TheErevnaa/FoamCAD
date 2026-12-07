# SPDX-License-Identifier: LGPL-2.1-or-later
"""DXF corpus for P2.1 / IO-1 / Q01: ASCII DXF text written by code, closed-form expectations.

Every case returns (DXF text, expectations); `write_all(dir)` writes them as files (the unit test, the
headless check and the live GUI check all read the same text). Expected numbers are derived by hand here,
never read back from the importer.
"""

from __future__ import annotations

import math
from pathlib import Path

# ------------------------------------------------------------------ writer


def _pairs(*items):
    out = []
    for code, value in items:
        out.append("%3d" % code)
        out.append(str(value))
    return out


def dxf(entities, insunits=4, blocks=(), layers=("0",), version="AC1027"):
    """A complete ASCII DXF. ``insunits=None`` omits $INSUNITS; entities are lists of lines."""
    lines = _pairs((0, "SECTION"), (2, "HEADER"), (9, "$ACADVER"), (1, version))
    if insunits is not None:
        lines += _pairs((9, "$INSUNITS"), (70, insunits))
    lines += _pairs((0, "ENDSEC"), (0, "SECTION"), (2, "TABLES"), (0, "TABLE"), (2, "LAYER"), (70, len(layers)))
    for name in layers:
        lines += _pairs((0, "LAYER"), (2, name), (70, 0), (62, 7), (6, "CONTINUOUS"))
    lines += _pairs((0, "ENDTAB"), (0, "ENDSEC"), (0, "SECTION"), (2, "BLOCKS"))
    for item in blocks:
        lines += item
    lines += _pairs((0, "ENDSEC"), (0, "SECTION"), (2, "ENTITIES"))
    for entity in entities:
        lines += entity
    lines += _pairs((0, "ENDSEC"), (0, "EOF"))
    return "\n".join(lines) + "\n"


def block(name, entities, base=(0.0, 0.0)):
    lines = _pairs((0, "BLOCK"), (8, "0"), (2, name), (70, 0), (10, base[0]), (20, base[1]), (30, 0.0), (3, name))
    for entity in entities:
        lines += entity
    return lines + _pairs((0, "ENDBLK"), (8, "0"))


def line(layer, x0, y0, x1, y1):
    return _pairs((0, "LINE"), (8, layer), (10, x0), (20, y0), (30, 0.0), (11, x1), (21, y1), (31, 0.0))


def circle(layer, cx, cy, r, normal=None):
    items = [(0, "CIRCLE"), (8, layer), (10, cx), (20, cy), (30, 0.0), (40, r)]
    if normal:
        items += [(210, normal[0]), (220, normal[1]), (230, normal[2])]
    return _pairs(*items)


def arc(layer, cx, cy, r, a0, a1):
    return _pairs((0, "ARC"), (8, layer), (10, cx), (20, cy), (30, 0.0), (40, r), (50, a0), (51, a1))


def ellipse(layer, cx, cy, mx, my, ratio, t0=0.0, t1=2 * math.pi):
    return _pairs((0, "ELLIPSE"), (8, layer), (10, cx), (20, cy), (30, 0.0), (11, mx), (21, my), (31, 0.0),
                  (210, 0.0), (220, 0.0), (230, 1.0), (40, ratio), (41, t0), (42, t1))


def lwpoly(layer, vertices, closed=True):
    """vertices: (x, y) or (x, y, bulge)."""
    items = [(0, "LWPOLYLINE"), (8, layer), (90, len(vertices)), (70, 1 if closed else 0)]
    for v in vertices:
        items += [(10, v[0]), (20, v[1])]
        if len(v) > 2 and v[2]:
            items.append((42, v[2]))
    return _pairs(*items)


def polyline(layer, vertices, closed=True):
    """Old-style POLYLINE / VERTEX / SEQEND."""
    lines = _pairs((0, "POLYLINE"), (8, layer), (66, 1), (70, 1 if closed else 0))
    for v in vertices:
        items = [(0, "VERTEX"), (8, layer), (10, v[0]), (20, v[1]), (30, 0.0)]
        if len(v) > 2 and v[2]:
            items.append((42, v[2]))
        lines += _pairs(*items)
    return lines + _pairs((0, "SEQEND"), (8, layer))


def spline(layer, degree, knots, poles, weights=None, flags=8):
    items = [(0, "SPLINE"), (8, layer), (210, 0.0), (220, 0.0), (230, 1.0), (70, flags | (4 if weights else 0)),
             (71, degree), (72, len(knots)), (73, len(poles)), (74, 0)]
    items += [(40, k) for k in knots]
    if weights:
        items += [(41, w) for w in weights]
    for x, y in poles:
        items += [(10, x), (20, y), (30, 0.0)]
    return _pairs(*items)


def insert(layer, name, x, y, sx=1.0, sy=1.0, rotation=0.0, columns=1, rows=1, dx=0.0, dy=0.0):
    items = [(0, "INSERT"), (8, layer), (2, name), (10, x), (20, y), (30, 0.0), (41, sx), (42, sy), (43, 1.0),
             (50, rotation)]
    if columns > 1 or rows > 1:
        items += [(70, columns), (71, rows), (44, dx), (45, dy)]
    return _pairs(*items)


def text(layer, x, y, value="NOTE"):
    return _pairs((0, "TEXT"), (8, layer), (10, x), (20, y), (30, 0.0), (40, 2.5), (1, value))


def simple(kind, layer="0"):
    return _pairs((0, kind), (8, layer))


def rect(layer, x0, y0, x1, y1):
    return (line(layer, x0, y0, x1, y0) + line(layer, x1, y0, x1, y1)
            + line(layer, x1, y1, x0, y1) + line(layer, x0, y1, x0, y0))


# ------------------------------------------------------------------ cases

THICKNESS = 5.0
R_Q = 20.0
Q_AREA = math.pi * R_Q * R_Q / 4.0


def case_plate_hole():
    """100 x 60 mm plate with a 10 mm radius hole. 1 region, 1 hole."""
    ents = [rect("0", 0, 0, 100, 60), circle("0", 50, 30, 10)]
    area = 100 * 60 - math.pi * 100
    return dxf(ents), {"regions": 1, "holes": 1, "open": 0, "area": area, "bbox": (0, 0, 100, 60)}


def case_bulges():
    """LWPOLYLINE with two semicircular bulges: 40 x 20 rectangle plus a full disc of radius 10."""
    ents = [lwpoly("0", [(0, 0, 0), (40, 0, 1), (40, 20, 0), (0, 20, 1)], True)]
    return dxf(ents), {"regions": 1, "holes": 0, "open": 0, "area": 800 + math.pi * 100, "bbox": (-10, 0, 50, 20)}


def case_old_polyline():
    """The same shape as old-style POLYLINE / VERTEX records."""
    ents = [polyline("0", [(0, 0, 0), (40, 0, 1), (40, 20, 0), (0, 20, 1)], True)]
    return dxf(ents, version="AC1009"), {"regions": 1, "holes": 0, "open": 0, "area": 800 + math.pi * 100,
                                         "bbox": (-10, 0, 50, 20)}


def case_spline():
    """Quarter disc: rational quadratic NURBS (exact circle arc, r=20) closed by two radii."""
    w = math.sqrt(0.5)
    ents = [spline("0", 2, [0, 0, 0, 1, 1, 1], [(R_Q, 0), (R_Q, R_Q), (0, R_Q)], [1.0, w, 1.0]),
            line("0", 0, R_Q, 0, 0), line("0", 0, 0, R_Q, 0)]
    return dxf(ents), {"regions": 1, "holes": 0, "open": 0, "area": Q_AREA, "bbox": (0, 0, R_Q, R_Q)}


def case_nested():
    """Squares 100, 60 and 20 centred on the origin: ring + island = 2 regions, 1 hole (the gap ring)."""
    ents = [rect("0", -50, -50, 50, 50), rect("0", -30, -30, 30, 30), rect("0", -10, -10, 10, 10)]
    area = (100 * 100 - 60 * 60) + 20 * 20
    return dxf(ents), {"regions": 2, "holes": 1, "open": 0, "area": area, "bbox": (-50, -50, 50, 50)}


def case_inch():
    """2 x 1 inch rectangle, $INSUNITS = 1: 50.8 x 25.4 mm."""
    return dxf([rect("0", 0, 0, 2, 1)], insunits=1), {"regions": 1, "holes": 0, "open": 0, "area": 50.8 * 25.4,
                                                       "bbox": (0, 0, 50.8, 25.4), "factor": 25.4}


def case_mm():
    return dxf([rect("0", 0, 0, 2, 1)], insunits=4), {"regions": 1, "holes": 0, "open": 0, "area": 2.0,
                                                       "bbox": (0, 0, 2, 1), "factor": 1.0}


def case_unitless():
    """$INSUNITS = 0 (unitless): refused without an explicit unit."""
    return dxf([rect("0", 0, 0, 2, 1)], insunits=0), {"refused": True}


def case_no_units():
    return dxf([rect("0", 0, 0, 2, 1)], insunits=None), {"refused": True}


def case_layers():
    """OUTLINE rectangle + HOLES circle + NOTES text."""
    ents = [rect("OUTLINE", 0, 0, 80, 40), circle("HOLES", 40, 20, 5), text("NOTES", 5, 5)]
    return dxf(ents, layers=("0", "OUTLINE", "HOLES", "NOTES")), {"regions": 1, "holes": 1, "open": 0,
                                                                   "area": 3200 - math.pi * 25}


def case_gap():
    """80 x 40 rectangle with a 1 mm gap in the top side (x 39.5 .. 40.5)."""
    ents = [line("0", 0, 0, 80, 0) + line("0", 80, 0, 80, 40) + line("0", 80, 40, 40.5, 40)
            + line("0", 39.5, 40, 0, 40) + line("0", 0, 40, 0, 0)]
    return dxf(ents), {"gap": 1.0, "area": 3200.0}


def case_block():
    """100 x 60 plate; block HOLE = circle r 2; four inserts at the corners (one scaled x2 -> r 4)."""
    hole = block("HOLE", [circle("0", 0, 0, 2)])
    ents = [rect("0", 0, 0, 100, 60), insert("0", "HOLE", 10, 10), insert("0", "HOLE", 90, 10),
            insert("0", "HOLE", 90, 50), insert("0", "HOLE", 10, 50, sx=2.0, sy=2.0)]
    area = 6000 - math.pi * (3 * 4 + 16)
    return dxf(ents, blocks=[hole]), {"regions": 1, "holes": 4, "open": 0, "area": area}


def case_block_rotated():
    """Block SLOT = 10 x 2 rectangle at the origin, inserted rotated 90 degrees at (50, 30) in a plate."""
    slot = block("SLOT", [rect("0", 0, 0, 10, 2)])
    ents = [rect("0", 0, 0, 100, 60), insert("0", "SLOT", 50, 30, rotation=90.0)]
    return dxf(ents, blocks=[slot]), {"regions": 1, "holes": 1, "open": 0, "area": 6000 - 20.0,
                                      "hole_bbox": (48, 30, 50, 40)}


def case_unsupported():
    ents = [rect("0", 0, 0, 10, 10), text("0", 1, 1), simple("DIMENSION"), simple("HATCH"), simple("3DSOLID"),
            simple("ACAD_PROXY_ENTITY"), simple("MTEXT")]
    return dxf(ents), {"regions": 1, "unsupported": {"TEXT": 1, "DIMENSION": 1, "HATCH": 1, "3DSOLID": 1,
                                                      "ACAD_PROXY_ENTITY": 1, "MTEXT": 1}}


def case_ocs():
    """A circle drawn with extrusion (0, 0, -1) at OCS x = 10: lands at WCS x = -10."""
    return dxf([circle("0", 10, 5, 3, normal=(0, 0, -1))]), {"center": (-10.0, 5.0), "radius": 3.0}


def case_ellipse():
    """Ellipse a=20, b=10 inside a 60 x 40 plate: 1 region, 1 hole."""
    ents = [rect("0", -30, -20, 30, 20), ellipse("0", 0, 0, 20, 0, 0.5)]
    return dxf(ents), {"regions": 1, "holes": 1, "area": 2400 - math.pi * 200}


CASES = {name[5:]: fn for name, fn in sorted(globals().items()) if name.startswith("case_")}


def write_all(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name, fn in CASES.items():
        path = directory / ("%s.dxf" % name)
        path.write_text(fn()[0], encoding="ascii")
        paths[name] = str(path)
    return paths
