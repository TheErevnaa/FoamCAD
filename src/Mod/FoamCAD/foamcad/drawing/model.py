# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-1/DR-2/DR-3: the pure side of the drawing package (no FoamCAD import).

Everything here is arithmetic and tables so the unit tests run under plain CPython:

- the stock TechDraw template catalogue (``TEMPLATES``) and the page projection convention;
- view frames: a view is a direction ``d`` (towards the viewer, TechDraw's ``Direction``) and a screen-x
  axis ``x``; screen-up is ``d x x``.  A projected view derives its frame from the base view's;
- sheet layout: extents of a bounding box in a frame, a standard scale that fits a base view with its
  projected neighbours, and where a first-angle / third-angle neighbour sits;
- dimension kinds and the model-edge reference syntax (``Object.Edge3``);
- the fallback edge signature used for shapes with no persistent element names.
"""

from __future__ import annotations

import json
import math
import re

#: Template catalogue: choice -> path under ``Mod/TechDraw/Templates`` (stock files, none added).
TEMPLATES = {
    "A4_Landscape": "ISO/A4_Landscape_blank.svg",
    "A4_Portrait": "ISO/A4_Portrait_blank.svg",
    "A3_Landscape": "ISO/A3_Landscape_blank.svg",
    "A2_Landscape": "ISO/A2_Landscape_blank.svg",
    "A1_Landscape": "ISO/A1_Landscape_blank.svg",
    "A0_Landscape": "ISO/A0_Landscape_blank.svg",
    "A4_Landscape_titleblock": "ISO/A4_Landscape_ISO5457_minimal.svg",
    "A3_Landscape_titleblock": "ISO/A3_Landscape_ISO5457_minimal.svg",
    "Letter_Landscape": "ASME/USLetter_Landscape_blank.svg",
    "ANSI_A_Landscape": "ASME/ANSIA_Landscape_blank.svg",
    "ANSI_B_Landscape": "ASME/ANSIB_Landscape_blank.svg",
}
#: BUG-2990: one default for the operations (DRAWING.NEW_SHEET / MAKE) and the sheet forms: the A3 sheet with a
#: title block (PLAN-021 A5-29), so a sheet made either way takes DRAWING.TITLEBLOCK.SET.
DEFAULT_TEMPLATE = "A3_Landscape_titleblock"
#: What the sheet forms offer first. BY_TEMPLATE leaves the projection to the template (third angle for ASME,
#: else first).
FORM_TEMPLATE = DEFAULT_TEMPLATE
BY_TEMPLATE = "by template"
PROJECTIONS = ("first", "third")
#: TechDraw's enumeration text for the page ``ProjectionType`` property.
PROJECTION_TEXT = {"first": "First angle", "third": "Third angle"}

#: View direction (towards the viewer) and screen-x axis, TechDraw's own base-view conventions.
BASE_VIEWS = {
    "front": ((0.0, -1.0, 0.0), (1.0, 0.0, 0.0)),
    "back": ((0.0, 1.0, 0.0), (-1.0, 0.0, 0.0)),
    "top": ((0.0, 0.0, 1.0), (1.0, 0.0, 0.0)),
    "bottom": ((0.0, 0.0, -1.0), (1.0, 0.0, 0.0)),
    "right": ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)),
    "left": ((-1.0, 0.0, 0.0), (0.0, -1.0, 0.0)),
    "iso": ((1.0, -1.0, 1.0), (math.sqrt(0.5), math.sqrt(0.5), 0.0)),
}
#: Neighbours of a base view, named by where the viewer stands relative to it.
PROJECTED_VIEWS = ("right", "left", "top", "bottom", "back")

STANDARD_SCALES = (10.0, 5.0, 2.0, 1.0, 1 / 2, 1 / 5, 1 / 10, 1 / 20, 1 / 50, 1 / 100, 1 / 200, 1 / 500, 1 / 1000)
SHEET_MARGIN_MM = 20.0
VIEW_GAP_MM = 20.0

#: ``horizontal`` / ``vertical`` / ``distance`` measure the *projected* geometry (TechDraw ``MeasureType`` "Projected"
#: with 3D references): with "True" TechDraw returns the 3D length for DistanceX/DistanceY too (checked on 1.1.1).
#: ``angle`` measures the true angle of two intersecting straight edges.
DIMENSION_KINDS = ("auto", "length", "radius", "diameter", "horizontal", "vertical", "distance", "angle")
#: TechDraw ``Type`` per kind.
DIMENSION_TYPES = {"length": "Distance", "radius": "Radius", "diameter": "Diameter", "horizontal": "DistanceX",
                   "vertical": "DistanceY", "distance": "Distance", "angle": "Angle"}
LINEAR_KINDS = ("length",)
ROUND_KINDS = ("radius", "diameter")
#: Kinds that may take a second reference (``edge2``); ``distance`` and ``angle`` need one.
PAIR_KINDS = ("horizontal", "vertical", "distance", "angle")
NEEDS_SECOND = ("distance", "angle")
MEASURES = ("projected", "true")
STATUS_OK = "ok"
STATUS_DANGLING = "dangling"
#: The edge was split / merged / has several look-alikes: a person decides which one the dimension measures.
STATUS_REVIEW = "review"


class DrawingError(ValueError):
    """A drawing request that cannot be honoured; the message says what to change."""


# ------------------------------------------------------------------ vectors


def _unit(v):
    n = math.sqrt(sum(c * c for c in v))
    if n < 1e-12:
        raise DrawingError("a view direction cannot be the zero vector")
    return tuple(c / n for c in v)


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _neg(v):
    return tuple(-c for c in v)


def view_frame(direction, xdirection):
    """(x, up, d) unit vectors of a view; screen-up is ``d x x``."""
    d, x = _unit(direction), _unit(xdirection)
    if abs(_dot(d, x)) > 1e-6:
        raise DrawingError("the view's screen-x axis must be perpendicular to its direction")
    return x, _cross(d, x), d


def base_frame(name):
    if name not in BASE_VIEWS:
        raise DrawingError("unknown base view %r; choose one of %s" % (name, ", ".join(BASE_VIEWS)))
    direction, xdirection = BASE_VIEWS[name]
    return view_frame(direction, xdirection)


def projected_frame(base_direction, base_xdirection, which):
    """(direction, xdirection) of the neighbour a viewer at ``which`` of the base view sees.

    Right: the viewer stands on the base's +x side looking back (direction = x, screen-x = -d); top looks
    down the base's up axis; the others follow.  For the base ``front`` this gives TechDraw's own
    right/left/top/bottom/rear view frames.
    """
    x, up, d = view_frame(base_direction, base_xdirection)
    table = {"right": (x, _neg(d)), "left": (_neg(x), d), "top": (up, x), "bottom": (_neg(up), x),
             "back": (_neg(d), _neg(x))}
    if which not in table:
        raise DrawingError("unknown projected view %r; choose one of %s" % (which, ", ".join(PROJECTED_VIEWS)))
    return table[which]


# ------------------------------------------------------------------ extents and layout


def bbox_corners(box):
    """The 8 corners of (xmin, ymin, zmin, xmax, ymax, zmax)."""
    x0, y0, z0, x1, y1, z1 = box
    return [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]


def projected_extent(box, direction, xdirection):
    """(width, height, depth) of the box seen along ``direction`` (model units, scale 1)."""
    x, up, d = view_frame(direction, xdirection)
    pts = bbox_corners(box)
    out = []
    for axis in (x, up, d):
        vals = [_dot(p, axis) for p in pts]
        out.append(max(vals) - min(vals))
    return tuple(out)


def fit_scale(base_extent, sheet, margin=SHEET_MARGIN_MM, gap=VIEW_GAP_MM):
    """Largest standard scale at which the base view and one neighbour on each axis fit the sheet.

    ``base_extent`` is (width, height, depth).  The neighbours are as wide/tall as the base plus the depth,
    so the arrangement is (w + depth) x (h + depth) at scale 1.
    """
    w, h, depth = base_extent
    avail_w = sheet[0] - 2 * margin - gap
    avail_h = sheet[1] - 2 * margin - gap
    if avail_w <= 0 or avail_h <= 0:
        raise DrawingError("the sheet is too small for margins of %g mm" % margin)
    need_w, need_h = max(w + depth, 1e-9), max(h + depth, 1e-9)
    for scale in STANDARD_SCALES:
        if need_w * scale <= avail_w and need_h * scale <= avail_h:
            return scale
    return STANDARD_SCALES[-1]


def scale_text(scale):
    """``1:2`` / ``2:1`` / ``1:1`` for a scale factor."""
    if scale >= 1:
        return "%g:1" % scale if abs(scale - round(scale)) < 1e-9 else "%.3g:1" % scale
    inv = 1.0 / scale
    return "1:%g" % round(inv) if abs(inv - round(inv)) < 1e-6 else "1:%.3g" % inv


def neighbour_offset(projection, which, base_size, new_size, gap=VIEW_GAP_MM):
    """Sheet offset (dx, dy), mm, of a neighbour view from the base view's centre.

    Sizes are on-sheet (already scaled) (width, height).  First angle: the object sits between viewer and
    plane, so the right view lies to the LEFT of the base and the top view BELOW it; third angle puts each
    on the side the viewer stands.  The rear view sits beyond the right view.
    """
    if projection not in PROJECTIONS:
        raise DrawingError("projection must be 'first' or 'third'")
    sign = -1.0 if projection == "first" else 1.0
    step_x = (base_size[0] + new_size[0]) / 2.0 + gap
    step_y = (base_size[1] + new_size[1]) / 2.0 + gap
    table = {"right": (sign * step_x, 0.0), "left": (-sign * step_x, 0.0),
             "top": (0.0, sign * step_y), "bottom": (0.0, -sign * step_y),
             "back": (sign * (step_x + new_size[0] + gap), 0.0)}
    if which not in table:
        raise DrawingError("unknown projected view %r" % (which,))
    return table[which]


def default_base_position(projection, base_size, depth_size, sheet, gap=VIEW_GAP_MM):
    """Centre of a base view so base + right neighbour + top neighbour sit centred on the sheet.

    ``base_size`` is the on-sheet (w, h) of the base, ``depth_size`` the on-sheet depth (the neighbours'
    extra width/height).
    """
    total_w = base_size[0] + gap + depth_size
    total_h = base_size[1] + gap + depth_size
    left, bottom = (sheet[0] - total_w) / 2.0, (sheet[1] - total_h) / 2.0
    if projection == "third":  # right neighbour on the right, top neighbour above
        return left + base_size[0] / 2.0, bottom + base_size[1] / 2.0
    return left + depth_size + gap + base_size[0] / 2.0, bottom + depth_size + gap + base_size[1] / 2.0


# ------------------------------------------------------------------ dimensions


def parse_edge(text):
    """('Object', 'Edge3', 3) from ``Object.Edge3``."""
    match = re.fullmatch(r"([^.\s]+)\.(Edge([0-9]+))", str(text or "").strip())
    if not match or int(match.group(3)) < 1:
        raise DrawingError("%r is not a model edge reference; use Object.EdgeN (for example Body.Edge3)" % (text,))
    return match.group(1), match.group(2), int(match.group(3))


def parse_ref(text):
    """('Object', 'Edge3' | 'Vertex2', 'Edge' | 'Vertex', 3) from ``Object.Edge3`` / ``Object.Vertex2``."""
    match = re.fullmatch(r"([^.\s]+)\.((Edge|Vertex)([0-9]+))", str(text or "").strip())
    if not match or int(match.group(4)) < 1:
        raise DrawingError("%r is not a model edge or vertex reference; use Object.EdgeN or Object.VertexN "
                           "(for example Body.Edge3)" % (text,))
    return match.group(1), match.group(2), match.group(3), int(match.group(4))


def vertex_signature(point):
    """JSON text identifying a vertex by its position."""
    return json.dumps({"p": [round(float(v), 6) for v in point]})


def vertex_point(text):
    """The point of a ``vertex_signature`` text, or None when unreadable."""
    try:
        return tuple(float(c) for c in json.loads(text)["p"])
    except (TypeError, ValueError, KeyError):
        return None


def kind_for(geom, requested="auto"):
    """The dimension kind for an edge of curve type ``geom`` (``Line``, ``Circle``...)."""
    if requested not in DIMENSION_KINDS:
        raise DrawingError("unknown dimension kind %r; choose one of %s" % (requested, ", ".join(DIMENSION_KINDS)))
    round_geom = geom.startswith("Circle")
    if requested in PAIR_KINDS:
        return requested
    if requested == "auto":
        return "diameter" if round_geom else "length"
    if requested in ROUND_KINDS and not round_geom:
        raise DrawingError("%s needs a circular edge, but the edge is a %s; pick a circle or use kind length"
                           % (requested, geom))
    if requested in LINEAR_KINDS and geom != "Line":
        raise DrawingError("%s needs a straight edge, but the edge is a %s; use radius or diameter for circles"
                           % (requested, geom))
    return requested


def edge_signature(geom, mid, length, radius=None):
    """JSON text identifying an edge by geometry alone (shapes without persistent element names)."""
    return json.dumps({"geom": geom, "mid": [round(float(v), 6) for v in mid], "len": round(float(length), 6),
                       "r": None if radius is None else round(float(radius), 6)}, sort_keys=True)


def ends_json(p0=None, p1=None, center=None, neighbours=None, peers=None):
    """JSON text of a line's end points and a circle's centre (what a split or merge is judged by).

    ``neighbours`` is how many other edges lay on the line and touched an end (BUG-710); omitted when unknown.
    ``peers`` are the midpoint offsets to every look-alike edge when the edge was remembered (C3-identity repeat
    pattern, so a removed pattern member is not taken for its sibling); omitted when unknown, ``[]`` when unique.
    """
    def pt(v):
        return None if v is None else [round(float(c), 6) for c in v]
    out = {"p0": pt(p0), "p1": pt(p1), "c": pt(center)}
    if neighbours is not None:
        out["n"] = int(neighbours)
    if peers is not None:
        out["pe"] = [[round(float(c), 6) for c in off] for off in peers]
    return json.dumps(out, sort_keys=True)


def collinear_neighbours(p0, p1, others, tol=1e-6):
    """How many of ``others`` ((q0, q1) end-point pairs) lie on the line p0-p1 and touch one of its ends."""
    axis = tuple(b - a for a, b in zip(p0, p1))
    length = math.sqrt(sum(c * c for c in axis))
    if length <= 0.0:
        return 0
    axis = tuple(c / length for c in axis)
    tol = tol * max(1.0, length)

    def off_line(q):
        rel = tuple(c - o for c, o in zip(q, p0))
        t = _dot(rel, axis)
        return math.sqrt(max(_dot(rel, rel) - t * t, 0.0))

    def near(a, b):
        return math.dist(a, b) <= tol

    count = 0
    for q0, q1 in others:
        if off_line(q0) > tol or off_line(q1) > tol:
            continue
        same = (near(q0, p0) and near(q1, p1)) or (near(q0, p1) and near(q1, p0))
        if same:
            continue  # the edge itself
        if any(near(a, b) for a in (q0, q1) for b in (p0, p1)):
            count += 1
    return count


def edge_sig_from_text(sig_text, ends_text=""):
    """The remembered edge as ``foamcad.semantic.identity.EdgeSig``, or None when the text is unreadable."""
    from ..semantic.identity import EdgeSig  # noqa: PLC0415 - pure module, deferred to keep this file import-light

    try:
        sig = json.loads(sig_text)
        ends = json.loads(ends_text) if ends_text else {}
    except (TypeError, ValueError):
        return None

    def pt(v):
        return None if v is None else tuple(float(c) for c in v)

    peers = ends.get("pe")
    return EdgeSig(geom=sig["geom"], mid=tuple(float(c) for c in sig["mid"]), length=float(sig["len"]),
                   radius=None if sig.get("r") is None else float(sig["r"]),
                   p0=pt(ends.get("p0")), p1=pt(ends.get("p1")), center=pt(ends.get("c")),
                   collinear_neighbours=ends.get("n"),
                   peers=None if peers is None else tuple(sorted(tuple(float(c) for c in off) for off in peers)))


def signature_matches(stored, geom, mid, length, radius=None, tol=1e-6):
    """True when an edge is exactly the one ``stored`` describes (same type, place, size)."""
    try:
        sig = json.loads(stored)
    except (TypeError, ValueError):
        return False
    if sig.get("geom") != geom:
        return False
    if any(abs(a - float(b)) > tol for a, b in zip(sig["mid"], mid)):
        return False
    if abs(sig["len"] - float(length)) > tol:
        return False
    if (sig.get("r") is None) != (radius is None):
        return False
    return radius is None or abs(sig["r"] - float(radius)) <= tol
