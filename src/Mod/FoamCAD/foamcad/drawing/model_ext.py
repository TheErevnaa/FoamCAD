# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-2 / DR-3 / DR-4: the pure side of the drawing extensions (no FoamCAD import).

- cutting paths for half / offset / aligned sections, break lines, auxiliary view frames;
- the text of hole, chamfer and thread callouts;
- the vector symbols a drawing needs that TechDraw has no object for -- surface finish, GD&T frame, datum feature --
  as SVG documents for stock ``TechDraw::DrawViewSymbol`` objects, and the revision table's cells;
- the choice of what an automatic dimensioning dimensions.
"""

from __future__ import annotations

import math
from xml.sax.saxutils import escape

from . import model as M

SECTION_KINDS = ("planar", "offset", "half", "aligned")
HALVES = ("left", "right")
BREAK_AXES = ("horizontal", "vertical")
CALLOUT_KINDS = ("hole", "chamfer", "thread")
SERIES_MODES = ("baseline", "chain", "ordinate")
SERIES_AXES = ("horizontal", "vertical")
ANNOTATION_KINDS = ("note", "surface_finish", "weld", "centre_mark", "centre_line", "cosmetic_thread", "revision",
                    "gdt_frame", "datum")
FINISH_PROCESSES = ("any", "machined", "no_removal")
WELD_TYPES = ("fillet", "square", "v_groove", "bead", "plug")
WELD_SIDES = ("arrow", "other")
#: the stock TechDraw AWS weld symbols (Mod/TechDraw/Symbols/Welding/AWS)
WELD_SYMBOLS = {"fillet": "fillet", "square": "Square", "v_groove": "V", "bead": "bead", "plug": "plug"}
#: TechDraw's tile row of each side: the arrow side is drawn above the reference line, the other side below it
WELD_ROWS = {"arrow": 0, "other": -1}


def weld_symbol_file(kind, side):
    """File name of the stock symbol of weld ``kind`` on ``side``: the "Up" drawing stands on the reference line
    (the arrow-side tile, above it), the "Down" drawing hangs under it (the other-side tile)."""
    if kind == "plug":
        return "plug.svg"
    return "%s%s.svg" % (WELD_SYMBOLS[kind], "Up" if side == "arrow" else "Down")
GDT_CHARACTERISTICS = ("straightness", "flatness", "circularity", "cylindricity", "profile_line", "profile_surface",
                       "parallelism", "perpendicularity", "angularity", "position", "concentricity", "symmetry",
                       "circular_runout", "total_runout")
#: pattern name -> pattern of the stock TechDraw file PAT/FCPAT.pat
HATCH_PATTERNS = {"diagonal": "Diagonal4", "diagonal_left": "Diagonal5", "crosshatch": "Diamond2", "square": "Square",
                  "horizontal": "Horizontal5", "vertical": "Vertical5",
                  # BUG-992: the rest of the stock file (FCPAT.pat holds these 8 patterns, no more)
                  "crosshatch_fine": "Diamond", "crosshatch_wide": "Diamond4"}
HATCH_ACTIONS = ("add", "edit", "remove")
PRINT_SCALES = ("fit", "1:1", "1:2", "1:5", "1:10", "2:1")
EXPORT_SVG_MODES = ("vector",)


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def _scale(a, k):
    return tuple(x * k for x in a)


def _cross(a, b):
    return M._cross(a, b)


def _dot(a, b):
    return M._dot(a, b)


def _norm(a):
    return math.sqrt(_dot(a, a))


def _unit(a):
    n = _norm(a)
    if n < 1e-12:
        raise M.DrawingError("a zero-length direction")
    return _scale(a, 1.0 / n)


# ------------------------------------------------------------------ sections


def flatten_to_plane(points, plane_normal):
    """``points`` projected onto the plane through the first point with normal ``plane_normal``."""
    n = _unit(plane_normal)
    origin = points[0]
    out = []
    for p in points:
        rel = _sub(p, origin)
        out.append(tuple(o + r - n_c * _dot(rel, n) for o, r, n_c in zip(origin, rel, n)))
    return out


def path_normal(points, base_direction, side="+"):
    """The viewing direction of a section cut along ``points`` as seen in a base view looking along
    ``base_direction``: ``+`` looks from the left of the cutting line's first leg, ``-`` from the right."""
    if len(points) < 2:
        raise M.DrawingError("a cutting line needs at least two points")
    if side not in ("+", "-"):
        raise M.DrawingError("unknown section side %r; choose '+' or '-'" % (side,))
    n = None
    for a, b in zip(points, points[1:]):  # the first leg decides where the viewer stands
        candidate = _cross(_unit(base_direction), _sub(b, a))
        if _norm(candidate) > 1e-9:
            n = _unit(candidate)
            break
    if n is None:
        raise M.DrawingError("the cutting line has no leg with a clear direction in the base view's plane; give "
                             "points that are apart in the plane of the view")
    return n if side == "+" else _scale(n, -1.0)


def half_section_path(box, base_direction, base_xdirection, normal, origin, half="right"):
    """Cutting line of a half section: along the cut plane for one half of the part, then out towards the viewer.

    The cut plane passes ``origin``; ``normal`` is where the viewer stands.  Returns three model points.  The
    section view's screen-x axis must lie in the base view's plane, i.e. the base view shows the cut line (cut a
    front-facing half section from the top view).
    """
    from . import bom as BOM  # noqa: PLC0415

    if half not in HALVES:
        raise M.DrawingError("half must be 'left' or 'right'; got %r" % (half,))
    d = _unit(base_direction)
    if abs(_dot(d, _unit(normal))) > 1e-6:
        raise M.DrawingError("a half section is cut in the plane of the base view: look along an axis the base view "
                             "shows (the normal must not be the base view's own direction)")
    _dir, xs = BOM.section_frame(base_direction, base_xdirection, normal)
    if abs(_dot(d, xs)) > 1e-6:
        raise M.DrawingError("this half section would have to bend out of the base view's plane; make it from a view "
                             "whose plane contains both the cut line and the section's horizontal axis (for a "
                             "front-facing half section, use the top view)")
    reach = 2.0 * _norm((box[3] - box[0], box[4] - box[1], box[5] - box[2])) + 10.0
    sign = 1.0 if half == "right" else -1.0
    n = _unit(normal)
    xs = _unit(xs)
    start = _add(origin, _scale(n, reach))
    end = _add(origin, _scale(xs, sign * reach))
    return [start, tuple(origin), end]


# ------------------------------------------------------------------ broken and auxiliary views


def break_points(box, direction, xdirection, axis, start, end):
    """The two model points of a break line: ``start`` and ``end`` are distances from the view's left (horizontal) or
    bottom (vertical) edge to the two cut lines; the line runs through the middle of the view."""
    if axis not in BREAK_AXES:
        raise M.DrawingError("break axis must be 'horizontal' or 'vertical'; got %r" % (axis,))
    x, up, _d = M.view_frame(direction, xdirection)
    width, height, _depth = M.projected_extent(box, direction, xdirection)
    length = width if axis == "horizontal" else height
    start, end = float(start), float(end)
    if not (0.0 < start < end < length):
        raise M.DrawingError("the break must lie inside the part: 0 < start < end < %g (the view is %g long), got "
                             "start=%g end=%g" % (length, length, start, end))
    centre = tuple((box[i] + box[i + 3]) / 2.0 for i in range(3))
    vec = x if axis == "horizontal" else up
    p0 = _add(centre, _scale(vec, start - length / 2.0))
    p1 = _add(centre, _scale(vec, end - length / 2.0))
    return p0, p1


def break_sketch(box, direction, xdirection, axis, start, end):
    """BUG-2803: the break of a broken view as a sketch: (origin, sketch x, sketch y, [(x, y0, y1), ...]).

    The sketch lies in the view plane through the part's centre; its x runs along the break, so the two cut lines
    are the segments x = s from y0 to y1 (a little longer than the part is wide across the break). TechDraw draws a
    sketch break from two parallel lines; a single model edge as the break made it project the edge onto the paper
    and cast the resulting compound to an edge, which threw "TopoDS::Edge" on every redraw of the sheet."""
    p0, p1 = break_points(box, direction, xdirection, axis, start, end)
    x, up, _d = M.view_frame(direction, xdirection)
    width, height, _depth = M.projected_extent(box, direction, xdirection)
    along, across = (x, up) if axis == "horizontal" else (up, _scale(x, -1.0))
    span = (height if axis == "horizontal" else width) * 0.55
    centre = tuple((box[i] + box[i + 3]) / 2.0 for i in range(3))
    lines = [(_dot(_sub(p, centre), along), -span, span) for p in (p0, p1)]
    return centre, along, across, lines


def auxiliary_frame(base_direction, along, side="+"):
    """(direction, xdirection) of a view looking square onto an edge running along ``along`` as seen in the base view."""
    if side not in ("+", "-"):
        raise M.DrawingError("unknown side %r; choose '+' or '-'" % (side,))
    d = _unit(base_direction)
    n = _cross(d, _unit(along))
    if _norm(n) < 1e-9:
        raise M.DrawingError("the edge is parallel to the base view's viewing direction")
    n = _unit(n)
    if side == "-":
        n = _scale(n, -1.0)
    return n, _unit(_cross(d, n))


def sheet_direction(base_direction, base_xdirection, direction, first_angle=True):
    """(sx, sy): which way on the sheet a view looking along ``direction`` (towards the viewer) sits from the base.

    A viewer on the base view's right sees the object from the right: third angle draws that view to the right of the
    base, first angle to the left.
    """
    x, up, _d = M.view_frame(base_direction, base_xdirection)
    sx, sy = _dot(direction, x), _dot(direction, up)
    sign = -1.0 if first_angle else 1.0
    return sign * sx, sign * sy


# ------------------------------------------------------------------ callout text


def number(value):
    """``10`` / ``10.5`` / ``0.25``: a length as printed on a drawing."""
    text = "%.3f" % value
    return text.rstrip("0").rstrip(".") if "." in text else text


def hole_text(diameter, depth=None, through=False, count=1):
    """``2X Ø10 THRU`` / ``Ø8 ⌄15`` style callout of a hole."""
    prefix = "%dX " % count if count > 1 else ""
    text = "%sØ%s" % (prefix, number(diameter))
    if through:
        return text + " THRU"
    if depth is not None:
        return "%s x %s DEEP" % (text, number(depth))
    return text


def chamfer_text(leg_a, leg_b, tol=1e-6):
    """``C2`` for an equal-leg 45 degree chamfer, else ``2 x 30°`` (the first leg and the angle at it)."""
    if abs(leg_a - leg_b) <= tol * max(1.0, leg_a):
        return "C%s" % number(leg_a)
    angle = math.degrees(math.atan2(leg_b, leg_a))
    return "%s x %s°" % (number(leg_a), number(angle))


def thread_text(major, pitch=None, depth=None):
    """``M10`` / ``M10x1.5`` / ``M10 x 15 DEEP``: a metric thread callout."""
    text = "M%s" % number(major)
    if pitch:
        text += "x%s" % number(pitch)
    if depth:
        text += " x %s DEEP" % number(depth)
    return text


# ------------------------------------------------------------------ SVG symbols

_STROKE = 'fill="none" stroke="#000000" stroke-width="0.35" stroke-linecap="round" stroke-linejoin="round"'


def _svg(width, height, body, x0=0.0, y0=0.0):
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="%smm" height="%smm" viewBox="%s %s %s %s">%s</svg>'
            % (number(width), number(height), number(x0), number(y0), number(width), number(height), body))


def _text(x, y, string, size=3.5, anchor="start"):
    return ('<text x="%s" y="%s" font-family="Arial, sans-serif" font-size="%s" text-anchor="%s" fill="#000000">%s</text>'
            % (number(x), number(y), number(size), anchor, escape(str(string))))


def surface_finish_svg(roughness="Ra 1.6", process="any"):
    """The ISO 1302 surface texture symbol with its roughness value (``process``: any / machined / no_removal)."""
    if process not in FINISH_PROCESSES:
        raise M.DrawingError("process must be one of %s" % ", ".join(FINISH_PROCESSES))
    text = str(roughness).strip()
    width = max(14.0, 11.0 + 2.0 * len(text))
    parts = ['<path d="M0,6 L3,12 L9,0 L%s,0" %s/>' % (number(width), _STROKE)]
    if process == "machined":
        parts.append('<path d="M0,6 L6,6" %s/>' % _STROKE)
    elif process == "no_removal":
        parts.append('<circle cx="4.5" cy="6.2" r="2.1" %s/>' % _STROKE)
    if text:
        parts.append(_text(10.5, -1.0, text))
    return _svg(width, 17.0, "".join(parts), 0.0, -5.0)


_GDT_GLYPHS = {
    "straightness": '<path d="M-3,0 L3,0"/>',
    "flatness": '<path d="M-3,1.6 L-1.4,-1.6 L3,-1.6 L1.4,1.6 Z"/>',
    "circularity": '<circle cx="0" cy="0" r="2.6"/>',
    "cylindricity": '<circle cx="0" cy="0" r="2.1"/><path d="M-4.2,2.4 L-1.4,-2.4 M1.4,2.4 L4.2,-2.4"/>',
    "profile_line": '<path d="M-3,1.8 A3.2,3.2 0 0 1 3,1.8"/>',
    "profile_surface": '<path d="M-3,1.8 A3.2,3.2 0 0 1 3,1.8 Z"/>',
    "parallelism": '<path d="M-2.6,2.6 L-0.2,-2.6 M0.6,2.6 L3,-2.6"/>',
    "perpendicularity": '<path d="M-3,2.6 L3,2.6 M0,2.6 L0,-2.6"/>',
    "angularity": '<path d="M-3,2.6 L3,2.6 M-3,2.6 L1.8,-2.6"/>',
    "position": '<circle cx="0" cy="0" r="2.6"/><path d="M-4,0 L4,0 M0,-4 L0,4"/>',
    "concentricity": '<circle cx="0" cy="0" r="1.2"/><circle cx="0" cy="0" r="2.7"/>',
    "symmetry": '<path d="M-3,-2 L3,-2 M-3,0 L3,0 M-3,2 L3,2"/>',
    "circular_runout": '<path d="M-2.6,2.6 L2.6,-2.6 M2.6,-2.6 L0.4,-2.4 M2.6,-2.6 L2.4,-0.4"/>',
    "total_runout": '<path d="M-3.4,2.6 L1.2,-2 M1.2,-2 L-0.9,-1.9 M1.2,-2 L1.1,0.1 M-0.8,2.6 L3.8,-2 M3.8,-2 L1.7,-1.9 M3.8,-2 L3.7,0.1"/>',
}


def gdt_frame_svg(characteristic, tolerance, datums=()):
    """A feature control frame: characteristic symbol | tolerance | datum references (``datums`` like ``["A", "B"]``)."""
    if characteristic not in _GDT_GLYPHS:
        raise M.DrawingError("unknown characteristic %r; choose one of %s" % (characteristic, ", ".join(GDT_CHARACTERISTICS)))
    tol = str(tolerance).strip()
    if not tol:
        raise M.DrawingError("a feature control frame needs a tolerance value (for example 0.05 or Ø0.1)")
    height = 8.0
    cells = [8.0, 3.2 * len(tol) + 4.0] + [7.0 for _ in datums]
    xs = [0.0]
    for width in cells:
        xs.append(xs[-1] + width)
    total = xs[-1]
    body = ['<rect x="0" y="0" width="%s" height="%s" %s/>' % (number(total), number(height), _STROKE)]
    for x in xs[1:-1]:
        body.append('<path d="M%s,0 L%s,%s" %s/>' % (number(x), number(x), number(height), _STROKE))
    body.append('<g transform="translate(4,4)" %s>%s</g>' % (_STROKE, _GDT_GLYPHS[characteristic]))
    body.append(_text(xs[1] + cells[1] / 2.0, 5.4, tol, 3.6, "middle"))
    for index, datum in enumerate(datums):
        body.append(_text(xs[2 + index] + 3.5, 5.4, str(datum).upper(), 3.6, "middle"))
    return _svg(total, height, "".join(body))


def datum_svg(letter):
    """A datum feature symbol: a lettered box on a stem ending in a filled triangle (the tip is the bottom centre)."""
    letter = str(letter).strip().upper()
    if not letter or len(letter) > 2:
        raise M.DrawingError("a datum is named by one or two letters, got %r" % (letter,))
    body = ['<rect x="0" y="0" width="7" height="7" %s/>' % _STROKE,
            _text(3.5, 5.2, letter, 4.0, "middle"),
            '<path d="M3.5,7 L3.5,10.5" %s/>' % _STROKE,
            '<path d="M1.2,14 L5.8,14 L3.5,10.5 Z" fill="#000000" stroke="#000000" stroke-width="0.2"/>']
    return _svg(7.0, 14.0, "".join(body))


# ------------------------------------------------------------------ revision table

REVISION_COLUMNS = (("rev", "REV"), ("description", "DESCRIPTION"), ("date", "DATE"), ("by", "BY"))
REVISION_CELLS = "ABCD"


def revision_cells(rows):
    """{'A1': 'REV', ...}: the header and one line per revision (newest last)."""
    cells = {"%s1" % c: head for c, (_k, head) in zip(REVISION_CELLS, REVISION_COLUMNS)}
    for number_, row in enumerate(rows, start=2):
        for c, (key, _h) in zip(REVISION_CELLS, REVISION_COLUMNS):
            cells["%s%d" % (c, number_)] = str(row.get(key, ""))
    return cells


def revision_range(rows):
    return "A1", "%s%d" % (REVISION_CELLS[-1], len(rows) + 1)


def revision_layout(rows):
    """(column widths mm, row height mm) of the fallback rendition of the revision table."""
    cells = revision_cells(rows)
    widths = [max(len(t) for a, t in cells.items() if a[0] == c) * 2.0 + 4.0 for c in REVISION_CELLS]
    return widths, 6.0


# ------------------------------------------------------------------ automatic dimensioning


def _overall(index, vertices, profiles):
    """BUG-3638: the overall size of the view along one axis (0 across, 1 up).

    Returns ``("pair", low, high)`` between the extreme vertices when they reach both ends, ``("diameter", name)`` of a
    full circle that spans it (a turned part has vertices on its seam only), ``("none", size)`` when neither does, or
    None when there is nothing to measure.
    """
    spans = [(t[1 + index], t[1 + index]) for t in vertices]
    spans += [(p["centre"][index] - p["half"][index], p["centre"][index] + p["half"][index]) for p in profiles]
    if not spans:
        return None
    low, high = min(s[0] for s in spans), max(s[1] for s in spans)
    tolerance = max(1e-6, 1e-3 * (high - low))   # arcs and splines are sampled
    if high - low <= 1e-6:
        return None
    if len(vertices) >= 2:
        other = 2 - index
        first = min(vertices, key=lambda t: (t[1 + index], t[other]))
        last = max(vertices, key=lambda t: (t[1 + index], -t[other]))
        if first[1 + index] - low <= tolerance and high - last[1 + index] <= tolerance:
            return ("pair", first[0], last[0])
    for p in profiles:
        if p["diameter"] is not None and abs(p["diameter"] - (high - low)) <= 1e-6 and abs(
                p["centre"][index] - (high + low) / 2.0) <= 1e-6:
            return ("diameter", p["name"])
    return ("none", high - low)


def auto_pick(vertices, circles, limit_circles=8, profiles=()):
    """What an automatic dimensioning dimensions in one view.

    ``vertices`` is ``[(name, u, v), ...]`` (view coordinates), ``circles`` ``[(name, diameter), ...]`` for full circles
    seen face-on.  Returns ``{"horizontal": (left, right) | None, "vertical": (bottom, top) | None, "circles": [...]}``:
    the overall width and height between the extreme vertices, and one diameter per distinct size.  ``profiles`` are the
    curved edges, ``{"name", "diameter" (a full circle, else None), "centre": (u, v), "half": (u, v)}``: where they
    reach past the vertices the overall size is the ``"diameters"`` entry of a full circle instead, or is left out and
    named in ``"short"`` (BUG-3638: a pair of seam vertices gave 115 for a 120 flange).
    """
    out = {"horizontal": None, "vertical": None, "circles": [], "diameters": {}, "short": []}
    for index, kind in enumerate(("horizontal", "vertical")):
        found = _overall(index, vertices, profiles)
        if found is None:
            continue
        if found[0] == "pair":
            out[kind] = found[1:]
        elif found[0] == "diameter":
            out["diameters"][kind] = found[1]
        else:
            out["short"].append((kind, found[1]))
    seen = []
    for name, diameter in circles:
        if any(abs(diameter - s) < 1e-6 for s in seen):
            continue
        seen.append(diameter)
        out["circles"].append((name, diameter))
        if len(out["circles"]) >= limit_circles:
            break
    return out


def round_label_spots(centres, reach, step, clear=20.0):
    """BUG-4086: sheet offsets (x, y) from the view centre of the labels of diameter dimensions on circles centred at
    ``centres`` (sheet mm from the view centre, +y up).

    Each label sits ``reach`` mm out on the ray from the view centre through its circle, so the leader runs out of the
    part instead of across it; the ray keeps ``clear`` degrees off the axes, where the overall width and height sit,
    and a label whose ray is within 25 degrees of an earlier one steps ``step`` mm further out. A circle on the view
    centre takes the free diagonals in turn.
    """
    spots, angles, centred = [], [], 0
    for cu, cv in centres:
        if math.hypot(cu, cv) < 1e-6:
            angle = 45.0 + 90.0 * (centred % 4)
            centred += 1
        else:
            angle = math.degrees(math.atan2(cv, cu)) % 360.0
            within = angle % 90.0
            if within < clear:
                angle += clear - within
            elif within > 90.0 - clear:
                angle -= within - (90.0 - clear)
        near = sum(1 for a in angles if abs((a - angle + 180.0) % 360.0 - 180.0) < 25.0)
        angles.append(angle)
        r = reach + step * near
        spots.append((r * math.cos(math.radians(angle)), r * math.sin(math.radians(angle))))
    return spots


def series_offsets(count, spacing, mode):
    """Perpendicular stacking offsets (mm on the sheet) of ``count`` dimensions of a series: a chain sits in one row,
    baseline dimensions step outwards from the datum, ordinate dimensions all sit on the datum's row."""
    if mode == "chain" or mode == "ordinate":
        return [0.0] * count
    return [spacing * (i + 1) for i in range(count)]
