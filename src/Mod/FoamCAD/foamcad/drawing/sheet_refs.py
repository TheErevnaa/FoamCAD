# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A5-20: an edge or vertex picked on the sheet, as the model reference it draws.

A pick on a drawing page names the view's own geometry (``View001.Edge3``, numbered from 0 the
way the page numbers it). Dimensions follow the model, so the pick is mapped back to the model
edge (or vertex) whose projection it is: the model elements of the view's sources are projected
into the view frame (centred on the sources' box, at the view scale) and the closest one by
midpoint and length is taken. The page may store Y downwards; both senses are tried and the
better one wins. Nothing here edits the document.
"""

from __future__ import annotations

import math
import re

_SHEET_REF = re.compile(r"([^.\s]+)\.(Edge|Vertex)([0-9]+)")

#: How far (sheet mm) a projected model midpoint may be from the picked one, plus a share of its length.
TOLERANCE_MM = 0.05
TOLERANCE_SHARE = 0.01


class SheetRefError(ValueError):
    pass


def parse_sheet_ref(text):
    """('View001', 'Edge', 3) from ``View001.Edge3``; None when *text* is not of that form."""
    match = _SHEET_REF.fullmatch(str(text or "").strip())
    return (match.group(1), match.group(2), int(match.group(3))) if match else None


def _polyline_length(points):
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def match_view_edge(target_mid, target_length, candidates, scale):
    """The model reference whose projection is the picked sheet element.

    ``target_mid`` (x, y) and ``target_length`` are the picked element on the sheet (sheet mm; length 0
    for a vertex). ``candidates`` are ``(reference, (u, v), length)`` in the view frame at scale 1. Both
    Y senses are tried. Raises SheetRefError when nothing lies within tolerance.
    """
    best = []
    for sense in (1.0, -1.0):
        for ref, (u, v), length in candidates:
            if length * scale < 1e-9 and target_length > 1e-9:
                continue  # seen end-on: not drawn as this edge
            error = math.hypot(u * scale - target_mid[0], sense * v * scale - target_mid[1]) \
                + abs(length * scale - target_length)
            best.append((error, ref))
    if not best:
        raise SheetRefError("the view draws nothing this pick can be matched to")
    best.sort(key=lambda item: item[0])
    error, ref = best[0]
    if error > TOLERANCE_MM + TOLERANCE_SHARE * max(target_length, 1.0):
        # BUG-4259: a cone or cylinder outline (silhouette) is drawn from no model edge; say so in words.
        raise SheetRefError("the picked line matches no model edge; most often it is the outline (silhouette) of a "
                            "curved face, which a dimension cannot follow. Pick model edges instead (the nearest is "
                            "%.3g mm away)" % error)
    return ref  # elements hidden behind one another project alike; the first in source order stands for them


def resolve(view, what, index):  # pragma: no cover - needs TechDraw
    """``Source.EdgeK`` / ``Source.VertexK`` drawn as element *index* of *view*."""
    from . import bom as BOM, dims_ext, handlers as HD  # noqa: PLC0415

    direction, xdirection = HD._vec(view.Direction), HD._vec(view.XDirection)
    box = dims_ext.view_box(view)

    def local(point):
        return BOM.view_local(box, direction, xdirection, (point.x, point.y, point.z))

    try:
        drawn = view.getEdgeByIndex(index) if what == "Edge" else view.getVertexByIndex(index)
    except Exception as exc:  # noqa: BLE001 - an index the view does not have
        raise SheetRefError("%s has no %s %d" % (view.Name, what.lower(), index)) from exc
    if drawn is None:
        raise SheetRefError("%s has no %s %d" % (view.Name, what.lower(), index))
    # BUG-2753: getEdgeByIndex / getVertexByIndex hand the drawn element back unscaled (and Y down), while the
    # candidates are matched at the view scale in sheet mm: scale the pick up to the sheet first.
    scale = HD._num(view.Scale)
    candidates = []
    if what == "Edge":
        points = [(p.x * scale, p.y * scale) for p in drawn.discretize(9)]
        target_mid, target_length = points[4], _polyline_length(points)
        for source in view.Source:
            shape = getattr(source, "Shape", None)
            for k, edge in enumerate(() if shape is None or shape.isNull() else shape.Edges, start=1):
                projected = [local(p) for p in edge.discretize(9)]
                candidates.append(("%s.Edge%d" % (source.Name, k), projected[4], _polyline_length(projected)))
    else:
        point = getattr(drawn, "Point", drawn)
        target_mid, target_length = (point.x * scale, point.y * scale), 0.0
        for source in view.Source:
            shape = getattr(source, "Shape", None)
            for k, vertex in enumerate(() if shape is None or shape.isNull() else shape.Vertexes, start=1):
                candidates.append(("%s.Vertex%d" % (source.Name, k), local(vertex.Point), 0.0))
    return match_view_edge(target_mid, target_length, candidates, scale)
