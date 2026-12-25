# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-2-17: the part of a sweep's path that lies between its sections.

The kernel runs a pipe through several sections over the whole path, so a centreline that reaches past them made a
body longer than the sections (4000 mm3 instead of 1500). `span` cuts the path at the planes of the outermost
sections; `PathSpanFeature` keeps the cut path live, as the hidden Spine of a sweep or a centreline loft.
"""

from __future__ import annotations

from .handlers import GeometryError, HandlerContext, _doc, _hide_consumed, _record, _recompute, input_error

#: How close (mm) an end of the path counts as on a section's plane.
END_TOL = 1.0e-4
_SAMPLES = 100
_NOT_REACHED = ("the path does not reach the plane of section {Label}. Lengthen it until it starts and ends at the "
                "outermost sections, or passes them.")
#: Two ways round a closed path that differ by less than this share are equally long.
EQUAL_WAYS = 0.01


def _plane(section):
    """(point, unit normal) of a section; the normal is None for one that lies in no plane."""
    shape = section.Shape
    edges = shape.Edges
    length = sum(e.Length for e in edges)
    point = edges[0].CenterOfMass * 0.0
    for edge in edges:
        point += edge.CenterOfMass * (edge.Length / length)
    plane = shape.findPlane()
    return point, (plane.Axis if plane is not None else None)


def _at(edges, station):
    """The point at `station`: edge number plus the share (0..1) of its parameter range, in the path's direction."""
    index = min(int(station), len(edges) - 1)
    edge, share = edges[index], station - index
    if edge.Orientation == "Reversed":
        share = 1.0 - share
    return edge.valueAt(edge.FirstParameter + share * (edge.LastParameter - edge.FirstParameter))


def _station(edges, section):
    """Where the path passes the plane of `section`: the place nearest its middle, or None."""
    middle, normal = _plane(section)
    grid = [k / _SAMPLES for k in range(len(edges) * _SAMPLES + 1)]
    if normal is None:  # a section in space: where the path comes nearest to it
        def off(s):
            return _at(edges, s).distanceToPoint(middle)

        step, best = 1.0 / _SAMPLES, min(grid, key=off)
        while step > 1e-12:
            best = min((max(0.0, best - step), best, min(float(len(edges)), best + step)), key=off)
            step /= 2.0
        return best

    def height(s):
        return (_at(edges, s) - middle).dot(normal)

    heights = [height(s) for s in grid]
    found = [s for s, h in ((grid[0], heights[0]), (grid[-1], heights[-1])) if abs(h) <= END_TOL]
    for low, high, a, b in zip(grid, grid[1:], heights, heights[1:]):
        if a == 0.0:
            found.append(low)
        elif a * b < 0.0:
            for _ in range(60):
                mid = (low + high) / 2.0
                if a * height(mid) <= 0.0:
                    high = mid
                else:
                    low = mid
            found.append((low + high) / 2.0)
    return min(found, key=lambda s: _at(edges, s).distanceToPoint(middle)) if found else None


def _piece(edges, start, end):
    """The edges of the path from station `start` to `end`, in its direction."""
    out = []
    for index, edge in enumerate(edges):
        low, high = max(start - index, 0.0), min(end - index, 1.0)
        if high - low <= 0.0 or _at(edges, index + low).distanceToPoint(_at(edges, index + high)) <= END_TOL and (
                (high - low) * edge.Length <= 2.0 * END_TOL):
            continue
        if low <= 0.0 and high >= 1.0:
            out.append(edge)
            continue
        first, width = edge.FirstParameter, edge.LastParameter - edge.FirstParameter
        back = edge.Orientation == "Reversed"
        if back:
            low, high = 1.0 - high, 1.0 - low
        cut = edge.Curve.toShape(first + low * width, first + high * width)
        if back:
            cut.reverse()
        out.append(cut)
    return out


def span(spine, sections):
    """The wire `spine` between the outermost `sections` (document objects); `spine` itself when it ends there.

    On a closed path that is the way round past every section in between; two sections alone take the shorter way,
    and are refused when neither is (`EQUAL_WAYS`)."""
    import Part  # noqa: PLC0415

    edges = spine.OrderedEdges
    stations = []
    for section in sections:
        at = _station(edges, section)
        if at is None:
            raise ValueError(_NOT_REACHED.format(Label=section.Label))
        stations.append(at)
    count = float(len(edges))
    if spine.isClosed():
        first, last = stations[0], stations[-1]
        if min(abs(first - last), count - abs(first - last)) < 1e-9:
            return spine  # it comes back to where it began: all the way round

        def ways(a, b):
            """The path from station a on to b, across its seam where b comes first."""
            return _piece(edges, a, b) if a < b else _piece(edges, a, count) + _piece(edges, 0.0, b)

        def passes(a, b):
            return sum((s - a) % count <= (b - a) % count for s in stations[1:-1])

        there, back = ways(first, last), ways(last, first)
        score = [(passes(a, b), -sum(e.Length for e in way)) for a, b, way in ((first, last, there),
                                                                              (last, first, back))]
        if score[0][0] == score[1][0] and abs(score[0][1] - score[1][1]) <= -EQUAL_WAYS * max(score[0][1], score[1][1]):
            raise ValueError("both ways round the closed path are equally long. Add a third section to choose the way.")
        return Part.Wire(there if score[0] > score[1] else back)
    low, high = min(stations), max(stations)
    piece = _piece(edges, low, high)
    if not piece:
        raise ValueError("its sections all lie at one place of the path")
    return spine if len(piece) == len(edges) and all(a.isSame(b) for a, b in zip(piece, edges)) else Part.Wire(piece)


class PathSpanFeature:
    """FeaturePython: the path of a sweep, cut at the planes of its outermost sections."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, path, subs, sections):
        obj.addProperty("App::PropertyLinkSub", "Path", "Sweep", "The path as drawn, and its edges")
        obj.addProperty("App::PropertyLinkList", "Sections", "Sweep", "The sections it runs between")
        obj.Path = (path, subs)
        obj.Sections = list(sections)
        PathSpanFeature(obj)

    def execute(self, obj):
        from .sweep_laws import spine_wire  # noqa: PLC0415

        obj.Shape = span(spine_wire(obj.Path[0].Shape, list(obj.Path[1] or [])), obj.Sections)

    def onDocumentRestored(self, obj):
        obj.Proxy = self

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


def is_span(obj) -> bool:
    return type(getattr(obj, "Proxy", None)).__name__ == "PathSpanFeature"


def helpers(sweep) -> list:
    """The hidden objects a sweep or a loft made for itself alone, the cut path first: `PathSpanFeature` and the
    sections turned normal to the path. They go when it is deleted."""
    found = []
    for obj in sorted(getattr(sweep, "OutList", ()) or (), key=lambda o: not is_span(o)):
        if (is_span(obj) or type(getattr(obj, "Proxy", None)).__name__ == "OrientedProfileFeature") and (
                not obj.Visibility and all(user is sweep or user in found for user in obj.InList)):
            found.append(obj)
    return found


def between(ctx: HandlerContext, sections, path, subs) -> tuple:
    """(path, edges) a sweep through `sections` runs along: a hidden PathSpanFeature for two or more of them."""
    if len(sections) < 2 or is_span(path):
        return path, subs
    from .sweep_laws import spine_wire  # noqa: PLC0415

    try:
        spine = spine_wire(path.Shape, subs)
        cut = span(spine, sections)
    except ValueError as exc:
        raise input_error(GeometryError(f"{ctx.command.command_id}: {exc}")) from None
    if len(sections) == 2 and spine.isClosed() and cut is not spine:
        ctx.warnings.append(f"{path.Label} is closed: the body goes the shorter way round. Add a third section to "
                            f"choose the way.")
    obj = _doc(ctx).addObject("Part::FeaturePython", f"{path.Name}Span")
    PathSpanFeature.setup(obj, path, subs, sections)
    if getattr(obj, "ViewObject", None) is not None:
        obj.ViewObject.Proxy = 0
    _recompute(ctx, obj)
    obj.Visibility = False
    _record(ctx, obj)
    ctx.modified.append(ctx.created.pop())  # a helper: the one object the command says it made is the sweep
    _hide_consumed(ctx, path)
    return obj, []


def longer_than_sections(obj) -> bool:
    """Whether the sweep `obj` through several sections, made before F-2-17 was cured, runs past or short of them."""
    from .sweep_laws import spine_wire  # noqa: PLC0415

    try:
        path, subs = obj.Spine
        if len(obj.Sections) < 2 or is_span(path):
            return False
        spine = spine_wire(path.Shape, list(subs or []))
        return span(spine, obj.Sections) is not spine
    except ValueError:
        return True
    except Exception:  # noqa: BLE001 - not a sweep this reader knows
        return False
