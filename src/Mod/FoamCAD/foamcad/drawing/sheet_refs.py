# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A5-20: an edge or vertex picked on the sheet, as the model reference it draws.

A pick on a drawing page names the view's own geometry (``View001.Edge3``, numbered from 0 the
way the page numbers it). Dimensions follow the model, so the pick is mapped back to the model
edge (or vertex) whose projection it is: the model elements of the view's sources are projected
into the view frame (centred on the sources' box, turned with the view, at the view scale, Y up
as the view hands its geometry out) and the closest one by midpoint and length is taken. Nothing
here edits the document.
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
    for a vertex). ``candidates`` are ``(reference, (u, v), length)`` in the view frame at scale 1, both Y up
    (BUG-4849: the mirrored sense was tried too and took an outline for the edge opposite). Raises SheetRefError
    when nothing lies within tolerance.
    """
    best = []
    for ref, (u, v), length in candidates:
        if length * scale < 1e-9 and target_length > 1e-9:
            continue  # seen end-on: not drawn as this edge
        error = math.hypot(u * scale - target_mid[0], v * scale - target_mid[1]) + abs(length * scale - target_length)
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


def _off_line(point, line):
    """Distance of (x, y) from the polyline ``line``."""
    best = math.inf
    for (ax, ay), (bx, by) in zip(line, line[1:]):
        dx, dy = bx - ax, by - ay
        along = ((point[0] - ax) * dx + (point[1] - ay) * dy) / ((dx * dx + dy * dy) or 1.0)
        along = min(1.0, max(0.0, along))
        best = min(best, math.hypot(point[0] - ax - along * dx, point[1] - ay - along * dy))
    return best


def match_piece(piece, candidates, scale):
    """BUG-4880: the edge the picked ``piece`` [(u, v), ...] is a stretch of, or None.  A detail, a break and a body in
    front leave only a part of an edge on the sheet.  ``candidates`` are ``(reference, coarse line, fine)`` at scale 1,
    ``fine()`` giving the exact enough line; of several the shortest is the closest to what is drawn."""
    found = []
    for ref, coarse, fine in candidates:
        length = _polyline_length(coarse)
        reach = 0.2 * length + TOLERANCE_MM / scale
        if length * scale < 1e-9 or not all(
                min(p[k] for p in coarse) - reach <= at[k] <= max(p[k] for p in coarse) + reach
                for at in (piece[0], piece[-1]) for k in (0, 1)):
            continue
        line = fine()
        if all(_off_line(at, line) * scale <= TOLERANCE_MM for at in piece):
            found.append((length, ref))
    return min(found, key=lambda item: item[0])[1] if found else None


def _why_not(view, points, what):
    """What a picked element of a detail or broken view is when it is drawn from no model element, else None.
    ``points`` are where it lies on the whole part."""
    from . import dims_ext  # noqa: PLC0415

    if view.TypeId == dims_ext.DETAIL:
        a, radius = view.AnchorPoint, float(getattr(view.Radius, "Value", view.Radius))
        around = [(abs(u - a.x) / radius, abs(v - a.y) / radius)
                  for u, v in (dims_ext.anchor_at(view.BaseView, p) for p in points)]
        # TechDraw cuts the part a hundredth outside the radius, along a circle or (matting style) a square
        if all(0.999 < math.hypot(*r) < 1.02 for r in around) or all(0.999 < max(r) < 1.02 for r in around):
            return ("the picked line is the circle that bounds the detail, not a line of the part" if what == "Edge" else
                    "the picked point is where the detail's circle cuts a line, not a corner of the part")
    if view.TypeId == dims_ext.BROKEN:
        for axis, spans in enumerate(dims_ext.break_spans(view)):
            for cut in (c for span in spans for c in span):
                if all(abs(p[axis] - cut) < 1e-4 for p in points):
                    return ("the picked line is where the view is broken, not a line of the part" if what == "Edge" else
                            "the picked point is where the view is broken, not a corner of the part")
    return None


def _check_frame(view):
    """Refuse a view that TechDraw draws in a frame the pick cannot be read back from."""
    from . import dims_ext, handlers as HD  # noqa: PLC0415

    if view.TypeId == dims_ext.BROKEN and max(abs(c) for c in HD._vec(view.XDirection)) < 1.0 - 1e-6:
        raise SheetRefError("%s breaks a part seen at an angle, and what is left out of it is not a strip of the view, so "
                            "its lines cannot be read back. Pick in a view square to the part" % view.Name)


def resolve(view, what, index):  # pragma: no cover - needs TechDraw
    """``Source.EdgeK`` / ``Source.VertexK`` drawn as element *index* of *view*."""
    from . import bom as BOM, dims_ext, handlers as HD, kept_lines  # noqa: PLC0415

    if kept_lines.is_kept(view):
        raise SheetRefError(f"{view.Name} is out of date, because it shows lightweight parts. Restore their exact shape "
                            "(Lightweight, Show as Exact shape) before picking in it")
    part = dims_ext.is_part_of_view(view)  # BUG-4880: a detail or broken view shows a piece, elsewhere
    if part:
        _check_frame(view)
    direction, xdirection = dims_ext.axes(view)
    box, turn = dims_ext.view_box(view), dims_ext.rotation(view)  # BUG-4848: drawn elements come turned with the view

    def local(point):
        return BOM.turned(BOM.view_local(box, direction, xdirection, (point.x, point.y, point.z)), turn)

    try:
        drawn = view.getEdgeByIndex(index) if what == "Edge" else view.getVertexByIndex(index)
    except Exception as exc:  # noqa: BLE001 - an index the view does not have
        raise SheetRefError("%s has no %s %d" % (view.Name, what.lower(), index)) from exc
    if drawn is None:
        raise SheetRefError("%s has no %s %d" % (view.Name, what.lower(), index))
    # BUG-2753: getEdgeByIndex / getVertexByIndex hand the drawn element back unscaled, while the candidates are
    # matched at the view scale in sheet mm: scale the pick up to the sheet first.
    scale = HD._num(view.Scale)
    candidates = []

    def picked(points):
        """The drawn points, as if the view drew the whole part."""
        if not part:
            return [(p.x, p.y) for p in points]
        return [BOM.turned(dims_ext.whole_point(view, *BOM.turned((p.x, p.y), -turn)), turn) for p in points]

    if what == "Edge":
        piece = picked(drawn.discretize(9))
        points = [(x * scale, y * scale) for x, y in piece]
        target_mid, target_length = points[4], _polyline_length(points)
        lines = []
        for source in view.Source:
            shape = getattr(source, "Shape", None)
            for k, edge in enumerate(() if shape is None or shape.isNull() else shape.Edges, start=1):
                projected = [local(p) for p in edge.discretize(9)]
                candidates.append(("%s.Edge%d" % (source.Name, k), projected[4], _polyline_length(projected)))
                lines.append((candidates[-1][0], projected, lambda e=edge: [local(p) for p in e.discretize(257)]))
    else:
        piece = picked([getattr(drawn, "Point", drawn)])
        target_mid, target_length = (piece[0][0] * scale, piece[0][1] * scale), 0.0
        for source in view.Source:
            shape = getattr(source, "Shape", None)
            for k, vertex in enumerate(() if shape is None or shape.isNull() else shape.Vertexes, start=1):
                candidates.append(("%s.Vertex%d" % (source.Name, k), local(vertex.Point), 0.0))
    try:
        return match_view_edge(target_mid, target_length, candidates, scale)
    except SheetRefError:
        ref = match_piece(piece, lines, scale) if what == "Edge" else None
        if ref is not None:
            return ref
        why = _why_not(view, [BOM.turned(p, -turn) for p in piece], what) if part else None
        if why is None:
            raise
        raise SheetRefError("%s; pick one of the part's own lines or corners" % why) from None
