# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-3: callouts, dimension series, automatic dimensioning and model-items import.

Operations (every one adds drawing objects only; the model is never edited):

- ``DRAWING.DIMENSION.CALLOUT``  a hole, chamfer or thread callout: a ``TechDraw::DrawLeaderLine`` whose end carries a
  ``TechDraw::DrawRichAnno`` with the text read from the model edge.  The callout is tracked like a dimension (it
  keeps the edge's identity record and is re-read on refresh; a lost edge flags it ``dangling``, never re-attached);
- ``DRAWING.DIMENSION.SERIES``   baseline, chain or ordinate dimensions between vertices: each one is a tracked
  two-reference ``TechDraw::DrawViewDimension`` (``DRAWING.DIMENSION`` kinds horizontal / vertical), stacked;
- ``DRAWING.DIMENSION.AUTO``     the overall width and height of a view and a diameter for each distinct round hole;
- ``DRAWING.DIMENSION.IMPORT``   the driving dimensions of the sketches a drawn object was made from, as tracked
  dimensions on the edges they drive (a constraint with no matching edge is reported, never guessed).
"""

from __future__ import annotations

import dataclasses
import json
import math
import re

from . import handlers as HD
from . import model as M
from . import model_ext as X

OP_CALLOUT = "DRAWING.DIMENSION.CALLOUT"
OP_SERIES = "DRAWING.DIMENSION.SERIES"
OP_AUTO = "DRAWING.DIMENSION.AUTO"
OP_IMPORT = "DRAWING.DIMENSION.IMPORT"
DETAIL = "TechDraw::DrawViewDetail"
BROKEN = "TechDraw::DrawBrokenView"

LEADER = "TechDraw::DrawLeaderLine"
RICH = "TechDraw::DrawRichAnno"

#: where a callout label sits relative to its tip when no position is given (mm on the sheet)
LABEL_OFFSET = (22.0, 16.0)
#: gap between the part and its first dimension row, and between series rows (mm on the sheet)
NEXT_ROW_MM = 9.0
FIRST_ROW_MM = 12.0


# ------------------------------------------------------------------ shared geometry


def _sub(ctx, operation, params):
    """Run another drawing handler under this operation's undo step (its results land in this context's lists)."""
    from . import views_ext as VX  # noqa: PLC0415

    handler = {HD.OP_DIMENSION: HD.dimension}[operation]
    handler(VX._Shim(ctx, dataclasses.replace(ctx.command, command_id=operation, params=params)))


def _last(ctx, kind):
    for item in reversed(ctx.artifacts):
        if item.kind == kind:
            return item.payload
    return {}


def axes(view):
    """(direction, x direction) a view looks along. TechDraw draws a detail in those of its base view and leaves its
    own at the front view's; DRAWING.VIEW.DETAIL sets them, one made before it did needs a Refresh (BUG-4880)."""
    if getattr(view, "TypeId", "") == DETAIL and view.BaseView is not None:
        view = view.BaseView
    return HD._vec(view.Direction), HD._vec(view.XDirection)


def view_frame(view):
    return M.view_frame(*axes(view))


def view_box(view):
    return HD._union_box(list(view.Source))


def rotation(view):
    """Degrees ``view`` is turned on the sheet, counterclockwise."""
    return HD._num(getattr(view, "Rotation", 0.0))


def _whole(view, point):
    """(u, v) mm of a model point from the centre of the sources' box, along the view's axes."""
    from . import bom as BOM  # noqa: PLC0415

    return BOM.view_local(view_box(view), *axes(view), tuple(point))


def is_part_of_view(view):
    """Whether ``view`` draws its sources shifted: a detail (centred on its anchor) or a broken view (BUG-4880)."""
    return getattr(view, "TypeId", "") in (DETAIL, BROKEN)


def break_spans(view):
    """([(low, high), ...] across, the same upwards): what a broken view leaves out, in the frame of ``_whole``."""
    spans = ([], [])
    for item in getattr(view, "Breaks", None) or ():
        cuts = [[_whole(view, v.Point) for v in edge.Vertexes] for edge in item.Shape.Edges]
        for axis in (0, 1):
            if all(abs(cut[0][axis] - cut[-1][axis]) < 1e-6 for cut in cuts):
                spans[axis].append((min(c[0][axis] for c in cuts), max(c[0][axis] for c in cuts)))
    return spans


_TURN_SHIFTS = {}  # what turn_shift measured last


def turn_shift(base):
    """BUG-4929: how far the middle of the sources' box lies from where a detail of ``base`` takes it to be once
    ``base`` is turned: TechDraw turns the whole part first and centres it anew, on the box of the turned part."""
    from . import bom as BOM  # noqa: PLC0415

    if not rotation(base) or base.isDerivedFrom("TechDraw::DrawViewSection"):
        return 0.0, 0.0  # a section is centred already
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    box, look, across = view_box(base), HD._vec(base.Direction), HD._vec(base.XDirection)
    shapes = [s.Shape for s in base.Source]
    key = (box, look, across, rotation(base), tuple(s.hashCode() for s in shapes))
    if key not in _TURN_SHIFTS:
        d = FoamApp.Vector(*look)
        x = d.cross(FoamApp.Vector(0, 0, 1))  # ShapeUtils::getViewAxis: the box is measured level
        x = x if x.Length > 1e-7 else FoamApp.Vector(1, 0, 0)
        level = FoamApp.Rotation(x, d.cross(x), d, "ZXY")
        part = Part.makeCompound(shapes)
        part.Placement = FoamApp.Placement(FoamApp.Vector(), level.inverted() * FoamApp.Rotation(d, rotation(base))) \
            * part.Placement
        middle = level * part.optimalBoundingBox(True, False).Center
        zero = (0.0,) * 6
        was = BOM.turned(BOM.view_local(zero, look, across, [(box[i] + box[i + 3]) / 2.0 for i in range(3)]), rotation(base))
        now = BOM.view_local(zero, look, across, (middle.x, middle.y, middle.z))
        _TURN_SHIFTS.clear()
        _TURN_SHIFTS[key] = was[0] - now[0], was[1] - now[1]
    return _TURN_SHIFTS[key]


def anchor_at(base, at):
    """The ``AnchorPoint`` of a detail of ``base`` that shows ``at`` (of ``_whole``) in its middle."""
    from . import bom as BOM  # noqa: PLC0415

    (u, v), shift = BOM.turned(at, rotation(base)), turn_shift(base)
    return u + shift[0], v + shift[1]


def drawn_at(view):
    """The function that says where ``view`` draws a point ``(u, v)`` of ``_whole``; the inverse of ``whole_point``."""
    from . import bom as BOM  # noqa: PLC0415

    if view.TypeId == DETAIL:
        turn, shift, anchor = rotation(view.BaseView), turn_shift(view.BaseView), view.AnchorPoint
        return lambda at: tuple(a + s - c for a, s, c in zip(BOM.turned(at, turn), shift, (anchor.x, anchor.y)))
    if view.TypeId == BROKEN:
        spans, gap, centre = break_spans(view), HD._num(view.Gap), _whole(view, view.getCompressedCenter())
        return lambda at: tuple(BOM.closed_up(a, s, gap) - c for a, s, c in zip(at, spans, centre))
    return lambda at: at


def point_drawer(view):
    """``view_point`` for many points: the view is read once."""
    from . import bom as BOM  # noqa: PLC0415

    box, look, drawn = view_box(view), axes(view), drawn_at(view)
    return lambda point: drawn(BOM.view_local(box, *look, tuple(point)))


def view_point(view, point):
    """(u, v) mm at which ``view`` draws a model point: from the view's centre, unscaled, before its Rotation."""
    return point_drawer(view)(point)


def drawn_half(view):
    """(half the width, half the height) mm of what ``view`` draws, unscaled: a detail's circle, a broken view closed
    up, else the whole part (BUG-4951)."""
    if view.TypeId == DETAIL:
        return HD._num(view.Radius), HD._num(view.Radius)
    box, at = view_box(view), point_drawer(view)
    corners = [at((x, y, z)) for x in box[::3] for y in box[1::3] for z in box[2::3]]
    return tuple((max(c[i] for c in corners) - min(c[i] for c in corners)) / 2.0 for i in (0, 1))


def whole_point(view, u, v):
    """``view_point`` read back: where the drawn point ``u, v`` lies on the whole, unbroken part (``_whole``)."""
    from . import bom as BOM  # noqa: PLC0415

    if view.TypeId == DETAIL:
        shift = turn_shift(view.BaseView)
        return BOM.turned((u + view.AnchorPoint.x - shift[0], v + view.AnchorPoint.y - shift[1]), -rotation(view.BaseView))
    if view.TypeId == BROKEN:
        centre = _whole(view, view.getCompressedCenter())
        return tuple(BOM.opened_up(a + c, s, HD._num(view.Gap)) for a, s, c in zip((u, v), break_spans(view), centre))
    return u, v


def _shows(view, point):
    if view.TypeId == DETAIL:
        return math.hypot(*view_point(view, point)) <= HD._num(view.Radius)
    u, v = _whole(view, point)
    return not any(low < a < high for a, spans in zip((u, v), break_spans(view)) for low, high in spans)


def drawn_middle(view, points):
    """The first of the model ``points`` along an edge when the view draws all of them or none, else the middle of the
    longest stretch it draws: an arrow belongs on the part of the edge that is there (BUG-4880)."""
    runs = [[]]
    for point in points[1:]:
        if _shows(view, point):
            runs[-1].append(point)
        elif runs[-1]:
            runs.append([])
    longest = max(runs, key=len)
    return points[0] if len(longest) in (0, len(points) - 1) else longest[len(longest) // 2]


def to_page(view, point):
    """Sheet position (mm) of a model point drawn in ``view`` (TechDraw centres a view on its sources' box and
    turns it by its Rotation)."""
    return sheet_point(view, *view_point(view, point))


def sheet_point(view, u, v):
    """Sheet position (mm) of ``u, v`` in the view's own frame (unscaled, before its Rotation: BUG-4848)."""
    from . import bom as BOM  # noqa: PLC0415

    scale = HD._num(view.Scale)
    ox, oy = HD._view_origin(view)
    u, v = BOM.turned((u, v), rotation(view))
    return ox + u * scale, oy + v * scale


def _edge_tip(edge, kind, view, params):
    """Model-space point a callout of ``kind`` points at."""
    x, up, _d = view_frame(view)
    if kind in ("hole", "thread"):
        c = edge.Curve.Center
        r = edge.Curve.Radius
        k = math.sqrt(0.5)
        rim = (c.x + r * k * (x[0] + up[0]), c.y + r * k * (x[1] + up[1]), c.z + r * k * (x[2] + up[2]))
        if is_part_of_view(view) and not _shows(view, rim):
            return drawn_middle(view, [rim] + [(p.x, p.y, p.z) for p in edge.discretize(65)])
        return rim
    mid = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)
    mid = (mid.x, mid.y, mid.z)
    if is_part_of_view(view):
        return drawn_middle(view, [mid] + [(p.x, p.y, p.z) for p in edge.discretize(65)])
    return mid


def callout_text(source, name, kind, view, options):
    """(text, model tip) of a callout read from the model edge ``source.name``; raises DrawingError when the edge
    cannot be called out as ``kind``."""
    edge = source.Shape.getElement(name)
    geom = HD._geom_name(edge)
    if kind in ("hole", "thread"):
        if not geom.startswith("Circle") or not edge.isClosed():
            raise M.DrawingError("a %s callout needs a full circular edge (the rim of the hole), but %s is %s; pick "
                                 "the circle" % (kind, name, "an arc" if geom.startswith("Circle") else "a " + geom))
        diameter = 2.0 * edge.Curve.Radius
        if kind == "hole":
            text = X.hole_text(diameter, options.get("depth"), bool(options.get("through", False)),
                               int(options.get("count", 1) or 1))
        else:
            text = X.thread_text(options.get("size") or diameter, options.get("pitch"), options.get("depth"))
    else:
        if geom != "Line":
            raise M.DrawingError("a chamfer callout needs the straight edge the chamfer makes, but %s is a %s"
                                 % (name, geom))
        if options.get("size"):
            leg_a = float(options["size"])
            leg_b = float(options.get("size2") or leg_a)
        else:
            p = edge.valueAt(edge.FirstParameter)
            q = edge.valueAt(edge.LastParameter)
            x, up, _d = view_frame(view)
            delta = (q.x - p.x, q.y - p.y, q.z - p.z)
            leg_a = abs(sum(a * b for a, b in zip(delta, x)))
            leg_b = abs(sum(a * b for a, b in zip(delta, up)))
            if leg_a < 1e-6 or leg_b < 1e-6:
                raise M.DrawingError("the chamfer edge %s is not slanted in view %s, so its legs cannot be read from "
                                     "it; pass size (and size2) or pick a view square onto the chamfer"
                                     % (name, view.Name))
        text = X.chamfer_text(leg_a, leg_b)
    return text, _edge_tip(edge, kind, view, options)


# ------------------------------------------------------------------ leaders


def leader_points(tip, end, reference=0.0):
    """Way points of a leader from ``tip`` to ``end`` (sheet mm, +y up) as deltas from the tip with +y down.  With
    ``reference`` the line continues from ``end`` (its knee) as a horizontal reference line of that length, away
    from the tip: a weld symbol sits on it (BUG-4702)."""
    dx, dy = end[0] - tip[0], -(end[1] - tip[1])
    points = [(0.0, 0.0), (dx, dy)]
    if reference:
        points.append((dx + math.copysign(reference, dx), dy))
    return points


def make_leader(doc, page, view, tip, end, name, reference=0.0):
    """A native ``DrawLeaderLine`` from ``tip`` to ``end`` (sheet mm), owned by ``view``."""
    import FoamApp  # noqa: PLC0415

    leader = doc.addObject(LEADER, name)
    page.addView(leader)
    leader.LeaderParent = view
    set_leader(leader, view, tip, end, reference)
    return leader


def set_leader(leader, view, tip, end, reference=0.0):
    """(Re)aim a leader: its attach point is the tip (unscaled, from the view centre), its way points the deltas.
    TechDraw turns both with the view, so they are stored turned back (BUG-4848)."""
    leader.X, leader.Y = _attach_point(view, tip)
    _set_way(leader, view, leader_points(tip, end, reference), 0.0)


def _attach_point(view, tip):
    from . import bom as BOM  # noqa: PLC0415

    scale = HD._num(view.Scale)
    ox, oy = HD._view_origin(view)
    return BOM.turned(((tip[0] - ox) / scale, (tip[1] - oy) / scale), -rotation(view))


def _set_way(leader, view, points, turn):
    """Store way points (+y down) that are drawn as they should be when the view is turned by ``turn``."""
    import FoamApp  # noqa: PLC0415

    from . import bom as BOM  # noqa: PLC0415

    back = [BOM.turned((x, -y), turn - rotation(view)) for x, y in points]
    leader.AutoHorizontal = False  # BUG-4848: it laid the last leg flat, so a plain leader missed its note
    leader.WayPoints = [FoamApp.Vector(x, -y, 0.0) for x, y in back]
    HD._set_prop(leader, "FcTurn", "%.9g" % rotation(view))
    HD._set_prop(leader, "FcStop", _way_end(leader))


def _way_end(leader):
    end = leader.WayPoints[-1]
    return "%.4f,%.4f" % (round(end.x, 4) + 0.0, round(end.y, 4) + 0.0)  # + 0.0: no "-0.0000"


def aims_at_text(leader, anno):
    """Whether ``leader`` is a straight line that ends where it was put for its note ``anno``: one the user bent or
    ended elsewhere stays as it is. A drawing from before BUG-4881 has no ``FcStop``; its leaders end at the middle."""
    if leader is None or leader.LeaderParent is None or len(leader.WayPoints) != 2:
        return False
    if getattr(leader, "FcStop", ""):
        return leader.FcStop == _way_end(leader)
    tip, end = leader_drawn(leader)
    return math.hypot(end[0] - tip[0] - HD._num(anno.X), end[1] - tip[1] - HD._num(anno.Y)) < 0.01


def stop_at_text(leader, anno) -> bool:
    """BUG-4881: end the leader of a note or a callout at the frame of its text, still aimed at its middle. True when
    the leader changed."""
    from . import text_size as TS  # noqa: PLC0415

    if not aims_at_text(leader, anno):
        return False
    end = TS.cut((HD._num(anno.X), HD._num(anno.Y)), TS.note_box(anno.AnnoText, anno.ShowFrame))
    tip, now = leader_drawn(leader)
    if math.hypot(now[0] - tip[0] - end[0], now[1] - tip[1] - end[1]) < 1e-3:
        return False
    _set_way(leader, leader.LeaderParent, [(0.0, 0.0), (end[0], -end[1])], 0.0)
    return True


def leader_drawn(leader):
    """Sheet points (mm) of a leader as TechDraw draws it, its arrow tip first."""
    from . import bom as BOM  # noqa: PLC0415

    view = leader.LeaderParent
    tip = sheet_point(view, HD._num(leader.X), HD._num(leader.Y))
    way = [BOM.turned((p.x, -p.y), rotation(view)) for p in leader.WayPoints]
    return [(tip[0] + x, tip[1] + y) for x, y in way] or [tip]


def follow_tip(leader, view, tip) -> bool:
    """Move a leader's arrow to ``tip`` (sheet mm) and keep its line as it is drawn, also when the view was turned
    since (``FcTurn``: the turn its way points are stored for). True when something changed."""
    want = _attach_point(view, tip)
    turn = HD._num(getattr(leader, "FcTurn", "") or 0.0)
    changed = False
    if abs(HD._num(leader.X) - want[0]) > 1e-6 or abs(HD._num(leader.Y) - want[1]) > 1e-6:
        leader.X, leader.Y = want
        changed = True
    if abs(turn - rotation(view)) > 1e-6 or leader.AutoHorizontal:  # AutoHorizontal: made by an older version
        _set_way(leader, view, [(p.x, p.y) for p in leader.WayPoints], turn)
        changed = True
    return changed


def redraw(*objects):
    """Paint changed leaders and notes: TechDraw does so when they are recomputed, not when they are changed, and a
    refresh runs after the document's recompute (BUG-4848: a leader that was put right stayed on the sheet as it was)."""
    for obj in objects:
        if obj is not None:
            obj.recompute()


def make_rich(doc, page, leader, text, name, dx, dy):
    """A ``DrawRichAnno`` carrying ``text`` at the free end of ``leader`` (offset ``dx``, ``dy`` mm, +y up)."""
    anno = doc.addObject(RICH, name)
    page.addView(anno)
    anno.AnnoParent = leader
    anno.AnnoText = rich_html(text)
    anno.X = dx
    anno.Y = dy
    return anno


MM_PER_POINT = 0.353  # as TechDraw's QGIRichAnno::convertTextSizes


def label_points(size_mm=None):
    """BUG-4261: the sheet label size (TechDraw Labels/LabelSize, default 5 mm) in whole points.

    QGIRichAnno scales only a ``font-size:<int>pt;`` to sheet units; text without one is drawn in Qt's screen
    font size read as sheet units, about a millimetre tall, so a callout showed as a tiny empty box.
    """
    if size_mm is None:
        try:
            import FoamApp  # noqa: PLC0415

            size_mm = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/TechDraw/Labels").GetFloat(
                "LabelSize", 5.0)
        except Exception:  # noqa: BLE001 - no App (plain CPython): the stock default
            size_mm = 5.0
    return max(1, int(round(float(size_mm) / MM_PER_POINT)))


def rich_html(text, size_mm=None, font=""):
    """The rich-annotation HTML of ``text``; ``font`` (a family name, BUG-4706) is written only when given."""
    from xml.sax.saxutils import escape  # noqa: PLC0415

    family = "font-family:'%s';" % font if font else ""
    return '<p style="%sfont-size:%dpt;">%s</p>' % (family, label_points(size_mm), escape(str(text)))


# ------------------------------------------------------------------ annotation text style (BUG-4706)

#: the letter height (mm) each SVG symbol of DRAWING.ANNOTATE is drawn with (model_ext); a note's is the sheet label size
SYMBOL_TEXT_MM = {"surface_finish": 3.5, "gdt_frame": 3.6, "datum": 4.0}
STYLED_KINDS = ("note",) + tuple(SYMBOL_TEXT_MM)
_SYMBOL_FONT = 'font-family="Arial, sans-serif"'


def text_style(ctx):
    """``(font, size_mm)`` asked for an annotation's text: ``""`` / ``None`` leave it as it is drawn without them."""
    params = ctx.command.params
    op = ctx.command.command_id
    font = str(params.get("font") or "").strip()
    if any(char in font for char in "\"'<>;&"):
        raise HD._fail("%s: font is a font family name (for example Arial); got %r" % (op, font))
    size = params.get("text_height")
    if size is not None:
        size = HD._mm(ctx, size, "text_height")
        if not 0.0 < size <= 1000.0:
            raise HD._fail("%s: text_height is the letter height, a positive length; got %g mm" % (op, size))
    if (font or size is not None) and params.get("kind") not in STYLED_KINDS:
        raise HD._fail("%s: font and text_height apply to the kinds %s" % (op, ", ".join(STYLED_KINDS)))
    return font, size


def style_symbol(doc, sym, kind, font, size, placed):
    """Give an SVG symbol its font and letter height. The height scales the whole symbol (its ``Scale``), as the
    standards size a symbol from its lettering; one that touches its edge keeps touching it unless it was ``placed``
    at a given position, and a frame's leader still ends on the frame's edge."""
    if font:
        sym.Symbol = sym.Symbol.replace(_SYMBOL_FONT, 'font-family="%s"' % font)
    factor = 1.0 if size is None else size / SYMBOL_TEXT_MM[kind]
    if abs(factor - 1.0) < 1e-9:
        return
    scale = HD._num(sym.Scale) * factor
    sym.ScaleType = "Custom"
    sym.Scale = scale
    if not ("FcRefs" in sym.PropertiesList and sym.FcRefs):
        return  # not tied to an edge: it stays where it is
    dx, dy = (float(v) for v in sym.FcOffset.split(","))
    x, y = HD._num(sym.X), HD._num(sym.Y)
    anchor = (x - dx, y - dy)
    if kind != "gdt_frame" and not placed:
        dx, dy = dx * factor, dy * factor
        x, y = anchor[0] + dx, anchor[1] + dy
        sym.X, sym.Y = x, y
        HD._set_prop(sym, "FcOffset", "%.6f,%.6f" % (dx, dy))
    leader = doc.getObject(sym.FcLeader) if sym.FcLeader else None
    view = doc.getObject(sym.FcView) if sym.FcView else None
    width = re.search(r'width="([0-9.]+)mm"', sym.Symbol)
    if leader is not None and view is not None and width:
        set_leader(leader, view, anchor, (x - float(width.group(1)) * factor / 2.0, y))


def styled(annotate):
    """BUG-4706: DRAWING.ANNOTATE with ``font`` / ``text_height``. The annotation is made as before, then its text
    gets the font and letter height: a note in its ``AnnoText``, a symbol in its ``Symbol`` and ``Scale``; both
    are also kept on the object (``FcFont``, ``FcTextSize``, mm). Without either parameter nothing changes."""
    def run(ctx):
        font, size = text_style(ctx)  # refused before anything is made
        annotate(ctx)
        if not font and size is None:
            return
        H = HD._h()
        doc = H._doc(ctx)
        payload = ctx.artifacts[-1].payload
        obj = doc.getObject(payload["object"])
        kind = payload["kind"]
        if kind == "note":
            obj.AnnoText = rich_html(payload["text"], size, font)
            stop_at_text(doc.getObject(obj.FcLeader) if obj.FcLeader else None, obj)
        else:
            params = ctx.command.params
            style_symbol(doc, obj, kind, font, size, params.get("x") is not None and params.get("y") is not None)
        HD._set_prop(obj, "FcFont", font)
        HD._set_prop(obj, "FcTextSize", "" if size is None else "%g" % size)
        H._recompute(ctx, obj)
        payload.update(font=font or None, text_height_mm=size)

    run.__name__ = annotate.__name__
    run.__doc__ = annotate.__doc__
    return run


# ------------------------------------------------------------------ callout


def callout(ctx) -> None:
    """DRAWING.DIMENSION.CALLOUT: a hole, chamfer or thread callout tied to a model edge."""
    H = HD._h()
    HD._td()
    params = ctx.command.params
    doc = H._doc(ctx)
    view = HD._typed(ctx, H._require(ctx, "view"), HD.VIEW, "a drawing view")
    kind = params.get("kind", "hole")
    if kind not in X.CALLOUT_KINDS:
        raise HD._fail("%s: kind must be one of %s" % (OP_CALLOUT, ", ".join(X.CALLOUT_KINDS)))
    record = HD._ref_record(ctx, view, H._require(ctx, "edge"), "edge")
    if record["type"] != "Edge":
        raise HD._fail("%s: a callout points at an edge; %s is a vertex" % (OP_CALLOUT, record["name"]))
    source = doc.getObject(record["source"])
    options = {k: params.get(k) for k in ("depth", "through", "count", "pitch", "size", "size2")}
    options = _lengths(ctx, options)
    try:
        text, tip3 = callout_text(source, record["name"], kind, view, options)
    except M.DrawingError as exc:
        raise HD._fail("%s: %s" % (OP_CALLOUT, exc)) from None
    page = view.findParentPage()
    tip = to_page(view, tip3)
    end = HD._sheet_xy(ctx)
    if end is None:
        end = (tip[0] + LABEL_OFFSET[0], tip[1] + LABEL_OFFSET[1])
    name = params.get("name", "Callout")
    leader = make_leader(doc, page, view, tip, end, "%sLeader" % name)
    anno = make_rich(doc, page, leader, text, name, end[0] - tip[0], end[1] - tip[1])
    stop_at_text(leader, anno)
    for obj, role in ((leader, "callout_leader"), (anno, "callout")):
        HD._set_prop(obj, "FcRole", role)
    for key, value in (("FcKind", kind), ("FcSource", record["source"]), ("FcEdge", record["name"]),
                       ("FcMapped", record["mapped"]), ("FcGeom", record["geom"]), ("FcSig", record["sig"]),
                       ("FcEnds", record["ends"]), ("FcRefs", json.dumps([record])), ("FcStatus", M.STATUS_OK),
                       ("FcReason", ""), ("FcText", text), ("FcLeader", leader.Name), ("FcView", view.Name),
                       ("FcParams", json.dumps({k: v for k, v in options.items() if v is not None})),
                       ("FcIdentity", "same"), ("FcCandidates", "")):
        HD._set_prop(anno, key, value)
    H._recompute(ctx, anno)
    HD._record(ctx, leader)
    HD._record(ctx, anno)
    ctx.artifacts.append(HD._artifact("drawing_callout", {
        "callout": anno.Name, "leader": leader.Name, "view": view.Name, "sheet": page.Name, "kind": kind,
        "text": text, "edge": "%s.%s" % (record["source"], record["name"]), "tip_mm": list(tip), "label_mm": list(end),
        "persistent_name": bool(record["mapped"]), "status": M.STATUS_OK}))


def _lengths(ctx, options):
    """Plain millimetre floats from the length-valued callout options."""
    out = dict(options)
    for key in ("depth", "pitch", "size", "size2"):
        if out.get(key) is not None:
            out[key] = HD._mm(ctx, out[key], key)
    if out.get("count") is not None:
        out["count"] = int(out["count"])
    return out


def is_callout(obj):
    return obj.isDerivedFrom(RICH) and "FcRole" in obj.PropertiesList and obj.FcRole == "callout"


def callouts(doc, sheet=None):
    page = doc.getObject(sheet) if isinstance(sheet, str) else sheet
    found = [o for o in doc.Objects if is_callout(o)]
    if page is not None:
        members = {v.Name for v in page.Views}
        found = [o for o in found if o.Name in members]
    return found


def refresh_callout(doc, anno):
    """Re-read one callout from its model edge: the text and the tip follow the edge; a lost edge flags it."""
    records = HD._records(anno)
    info = HD._resolve_record(doc, records[0])
    leader = doc.getObject(anno.FcLeader)
    view = doc.getObject(anno.FcView)
    changed = False
    text = anno.FcText
    if info["state"] != "ok" or leader is None or view is None:
        state = info["state"] if info["state"] != "ok" else M.STATUS_DANGLING
        reason = info["reason"] or "the leader or its view no longer exists"
        if anno.FcStatus != state or anno.FcReason != reason:
            HD._set_prop(anno, "FcStatus", state)
            HD._set_prop(anno, "FcReason", reason)
            HD._set_prop(anno, "FcCandidates", json.dumps(info["candidates"]))
            anno.AnnoText = rich_html("DANGLING" if state == M.STATUS_DANGLING else "REVIEW")
            changed = True
    else:
        record = records[0]
        if info["follow"] or info["edge"] != record["name"]:
            source = doc.getObject(record["source"])
            record = HD._record_of(source, source.Shape, info["edge"], "Edge")
            HD._set_prop(anno, "FcRefs", json.dumps([record]))
            HD._set_prop(anno, "FcEdge", record["name"])
            HD._set_prop(anno, "FcMapped", record["mapped"])
            HD._set_prop(anno, "FcSig", record["sig"])
            HD._set_prop(anno, "FcEnds", record["ends"])
        source = doc.getObject(record["source"])
        options = json.loads(anno.FcParams) if anno.FcParams else {}
        try:
            text, tip3 = callout_text(source, record["name"], anno.FcKind, view, options)
        except M.DrawingError as exc:
            HD._set_prop(anno, "FcStatus", M.STATUS_DANGLING)
            HD._set_prop(anno, "FcReason", str(exc))
            anno.AnnoText = rich_html("DANGLING")
            stop_at_text(leader, anno)
            redraw(leader, anno)
            return {"callout": anno.Name, "status": M.STATUS_DANGLING, "reason": str(exc), "text": None, "changed": True}
        if follow_tip(leader, view, to_page(view, tip3)):
            changed = True
        if anno.FcStatus != M.STATUS_OK or text != anno.FcText:
            HD._set_prop(anno, "FcStatus", M.STATUS_OK)
            HD._set_prop(anno, "FcReason", "")
            HD._set_prop(anno, "FcCandidates", "")
            HD._set_prop(anno, "FcText", text)
            anno.AnnoText = rich_html(text)
            changed = True
    if stop_at_text(leader, anno) or changed:
        changed = True
        redraw(leader, anno)
    flagged = anno.FcStatus != M.STATUS_OK
    return {"callout": anno.Name, "status": anno.FcStatus, "reason": anno.FcReason,
            "text": None if flagged else text, "changed": changed}


def refresh_callouts(doc, sheet=None):
    return [refresh_callout(doc, a) for a in callouts(doc, sheet)]


# ------------------------------------------------------------------ series


def _vertex_ref(ctx, view, text, role):
    record = HD._ref_record(ctx, view, text, role)
    if record["type"] != "Vertex":
        raise HD._fail("%s: %s is an edge; a series is measured between vertices (Object.VertexN)"
                       % (OP_SERIES, record["name"]))
    return record


def apply_ordinate_style(dim, mode) -> bool:
    """BUG-892: an ordinate dimension prints its value at the feature with no arrowheads (the stock view provider's
    per-dimension ArrowStyle = None). False when there is no view provider (headless) or the series is not ordinate."""
    vp = getattr(dim, "ViewObject", None)
    if mode != "ordinate" or vp is None:
        return False
    vp.ArrowStyle = "None"
    return True


def series(ctx) -> None:
    """DRAWING.DIMENSION.SERIES: baseline, chain or ordinate dimensions between vertices of a view."""
    H = HD._h()
    HD._td()
    params = ctx.command.params
    doc = H._doc(ctx)
    view = HD._typed(ctx, H._require(ctx, "view"), HD.VIEW, "a drawing view")
    mode = params.get("mode", "chain")
    axis = params.get("axis", "horizontal")
    for value, allowed, what in ((mode, X.SERIES_MODES, "mode"), (axis, X.SERIES_AXES, "axis")):
        if value not in allowed:
            raise HD._fail("%s: %s must be one of %s" % (OP_SERIES, what, ", ".join(allowed)))
    points = H._require(ctx, "points")
    if isinstance(points, str) or len(points) < 2:
        raise HD._fail("%s: a series needs at least two vertices (Object.VertexN) in points" % OP_SERIES)
    spacing = HD._mm(ctx, params["spacing"], "spacing") if params.get("spacing") is not None else 8.0
    if not spacing > 0:
        raise HD._fail("%s: spacing must be greater than zero" % OP_SERIES)
    side = params.get("side") or "-"
    records = [_vertex_ref(ctx, view, text, "points[%d]" % i) for i, text in enumerate(points)]
    at = point_drawer(view)
    coords = []
    for record in records:
        p = doc.getObject(record["source"]).Shape.getElement(record["name"]).Point
        coords.append(at((p.x, p.y, p.z)))
    index = 0 if axis == "horizontal" else 1
    if mode == "chain":
        order = sorted(range(len(records)), key=lambda i: coords[i][index])
        pairs = [(order[i], order[i + 1]) for i in range(len(order) - 1)]
    else:
        pairs = [(0, i) for i in range(1, len(records))]
    kind = "horizontal" if axis == "horizontal" else "vertical"
    half_w, half_h = drawn_half(view)
    scale = HD._num(view.Scale)
    sign = -1.0 if side == "-" else 1.0
    offsets = X.series_offsets(len(pairs), spacing, "baseline" if mode == "baseline" else mode)
    made = []
    name = params.get("name", "Series")
    for number, ((a, b), extra) in enumerate(zip(pairs, offsets), start=1):
        if abs(coords[a][index] - coords[b][index]) < 1e-6:
            ctx.warnings.append("%s: vertices %s and %s are at the same %s position in this view; skipped"
                                % (OP_SERIES, records[a]["name"], records[b]["name"], axis))
            continue
        _sub(ctx, HD.OP_DIMENSION, {"view": view.Name, "edge": "%s.%s" % (records[a]["source"], records[a]["name"]),
                                    "edge2": "%s.%s" % (records[b]["source"], records[b]["name"]), "kind": kind,
                                    "name": "%s%d" % (name, number)})
        dim = doc.getObject(_last(ctx, "drawing_dimension")["dimension"])
        if axis == "horizontal":
            text_u = coords[b][0] if mode == "ordinate" else (coords[a][0] + coords[b][0]) / 2.0
            row = sign * (half_h * scale + FIRST_ROW_MM + extra)
            dim.X = text_u * scale
            dim.Y = row  # M7 D-B073-3: '-' below the part, '+' above, as the option says (it was the other way)
        else:
            text_v = coords[b][1] if mode == "ordinate" else (coords[a][1] + coords[b][1]) / 2.0
            col = sign * (half_w * scale + FIRST_ROW_MM + extra)
            dim.X = col
            dim.Y = text_v * scale  # BUG-4852: up on the sheet, as the view
        HD._set_prop(dim, "FcSeries", mode)
        apply_ordinate_style(dim, mode)
        made.append(dim.Name)
    if not made:
        raise HD._fail("%s: no pair of the given vertices is apart along the %s axis in %s" % (OP_SERIES, axis, view.Name))
    ctx.artifacts.append(HD._artifact("drawing_series", {
        "view": view.Name, "mode": mode, "axis": axis, "dimensions": made,
        "values_mm": [] if HD._deferred(ctx) else [HD._num(doc.getObject(n).getRawValue()) for n in made]}))


# ------------------------------------------------------------------ automatic dimensioning


def _model_features(view):
    """(vertices [(ref, u, v)], circles [(ref, diameter, depth)] seen face-on, profiles of the curved edges for
    ``X.auto_pick``) of the objects drawn in ``view``; of a detail only what lies whole inside its circle (BUG-4951)."""
    at = point_drawer(view)
    x, up, d = view_frame(view)
    radius = HD._num(view.Radius) if view.TypeId == DETAIL else None
    vertices, circles, profiles = [], [], []
    for source in view.Source:
        shape = getattr(source, "Shape", None)
        if shape is None or shape.isNull():
            continue
        for number, vertex in enumerate(shape.Vertexes, start=1):
            p = vertex.Point
            u, v = at((p.x, p.y, p.z))
            if radius is not None and math.hypot(u, v) > radius:
                continue
            vertices.append(("%s.Vertex%d" % (source.Name, number), u, v))
        for number, edge in enumerate(shape.Edges, start=1):
            name = HD._geom_name(edge)
            if name == "Line" or edge.Degenerated:
                continue
            if radius is not None and any(math.hypot(*at((p.x, p.y, p.z))) > radius for p in edge.discretize(33)):
                continue
            if not name.startswith("Circle") or not edge.isClosed():
                points = [at((p.x, p.y, p.z)) for p in edge.discretize(33)]
                ends = [(min(p[i] for p in points), max(p[i] for p in points)) for i in (0, 1)]
                profiles.append({"name": "%s.Edge%d" % (source.Name, number), "diameter": None,
                                 "centre": tuple((a + b) / 2.0 for a, b in ends),
                                 "half": tuple((b - a) / 2.0 for a, b in ends)})
                continue
            axis = edge.Curve.Axis
            centre = edge.Curve.Center
            profiles.append({
                "name": "%s.Edge%d" % (source.Name, number), "diameter": 2.0 * edge.Curve.Radius,
                "centre": at((centre.x, centre.y, centre.z)),
                "half": tuple(edge.Curve.Radius * max(0.0, 1.0 - (axis.x * w[0] + axis.y * w[1] + axis.z * w[2]) ** 2)
                              ** 0.5 for w in (x, up))})
            if abs(abs(axis.x * d[0] + axis.y * d[1] + axis.z * d[2]) - 1.0) > 1e-6:
                continue
            c = edge.Curve.Center
            depth = c.x * d[0] + c.y * d[1] + c.z * d[2]
            circles.append(("%s.Edge%d" % (source.Name, number), 2.0 * edge.Curve.Radius, depth))
    return vertices, circles, profiles


def _existing(doc, view):
    """{(kind, tuple of 'Object.Name')} of the tracked dimensions already on ``view``."""
    found = set()
    page = view.findParentPage()
    for dim in HD.tracked_dimensions(doc, page.Name):
        if not any(r[0].Name == view.Name for r in dim.References2D):
            continue
        refs = tuple("%s.%s" % (r["source"], r["name"]) for r in HD._records(dim))
        found.add((dim.FcKind, refs))
    return found


#: BUG-4086: the drawing views that can carry a diameter (not sections or details, whose cut changes what is seen)
ROUND_VIEW_TYPES = (HD.VIEW, "TechDraw::DrawProjGroupItem")


def _nearest_pick(circles, vertices, profiles, limit):
    """``X.auto_pick`` over the nearest circle of each diameter (the rim facing the viewer)."""
    nearest = {}
    for ref, diameter, depth in circles:
        key = round(diameter, 6)
        if key not in nearest or depth > nearest[key][2]:
            nearest[key] = (ref, diameter, depth)
    return X.auto_pick([(ref, u, v) for ref, u, v in vertices], [(ref, dia) for ref, dia, _z in nearest.values()],
                       limit_circles=limit, profiles=profiles)


def _sibling_views(view):
    """BUG-4086: the other part views on ``view``'s sheet that draw one of its objects, in sheet order."""
    names = {o.Name for o in view.Source}
    return [v for v in view.findParentPage().Views
            if v.Name != view.Name and getattr(v, "TypeId", "") in ROUND_VIEW_TYPES
            and any(o.Name in names for o in getattr(v, "Source", ()) or ())]


def auto_dimension(ctx) -> None:
    """DRAWING.DIMENSION.AUTO: overall width and height, and a diameter per distinct round hole, of a view.

    BUG-4086: a diameter goes on a view its circle faces. A round outline seen edge-on (the flange of a turned part
    in its side view) and the holes of a view that none faces are dimensioned on the sheet's view where they are
    round, when there is one; each diameter label sits just outside the part, level with its circle."""
    H = HD._h()
    HD._td()
    params = ctx.command.params
    doc = H._doc(ctx)
    view = HD._typed(ctx, H._require(ctx, "view"), HD.VIEW, "a drawing view")
    if not list(view.Source):
        raise HD._fail("%s: view %s shows no model object" % (OP_AUTO, view.Name))
    limit = int(params.get("max_holes", 8))
    features = {view.Name: _model_features(view)}

    def seen(target):
        if target.Name not in features:
            features[target.Name] = _model_features(target)
        return features[target.Name]

    def facing(target):
        return {ref for ref, _d, _z in seen(target)[1]}

    vertices, circles, profiles = features[view.Name]
    pick = _nearest_pick(circles, vertices, profiles, limit)
    diameters = {p["name"]: p["diameter"] for p in profiles if p["diameter"] is not None}
    name = params.get("name", "Auto")
    wanted, overall = [], {}   # wanted: (view, kind, a, b); overall: {circle: the axis its diameter measures}
    if params.get("overall", True):
        if pick["horizontal"]:
            wanted.append((view, "horizontal", pick["horizontal"][0], pick["horizontal"][1]))
        if pick["vertical"]:
            wanted.append((view, "vertical", pick["vertical"][0], pick["vertical"][1]))
        for axis, ref in pick["diameters"].items():
            overall.setdefault(ref, axis)
        for ref, axis in overall.items():
            target = view
            if ref not in facing(view):
                target = next((v for v in _sibling_views(view) if ref in facing(v)), view)
                if target is not view:
                    ctx.warnings.append("%s: the overall %s size of %s is the round outline %s, seen edge-on; its "
                                        "diameter was added on %s, where it is round" % (OP_AUTO, axis, view.Name, ref,
                                                                                         target.Name))
            wanted.append((target, "diameter", ref, None))
        for axis, size in pick["short"]:
            ctx.warnings.append("%s: the overall %s size of %s (about %.4g mm) ends on a curve, not on a vertex or a full "
                                "circle; it is not dimensioned" % (OP_AUTO, axis, view.Name, size))
    if params.get("holes", True):
        target, holes = view, pick["circles"]
        if not holes:
            for other in _sibling_views(view):
                o_vertices, o_circles, o_profiles = seen(other)
                if o_circles:
                    target, holes = other, _nearest_pick(o_circles, o_vertices, o_profiles, limit)["circles"]
                    break
        sizes = {round(diameters[ref], 6) for t, kind, ref, _b in wanted
                 if kind == "diameter" and t is target and ref in diameters}
        wanted += [(target, "diameter", ref, None) for ref, dia in holes if round(dia, 6) not in sizes]
        if not holes:
            ctx.warnings.append("%s: no round hole faces %s or another view of it on the sheet, so no hole diameter "
                                "was added" % (OP_AUTO, view.Name))
        elif target is not view:
            ctx.warnings.append("%s: no round hole faces %s; the hole diameters were added on %s, which they face"
                                % (OP_AUTO, view.Name, target.Name))
    if not wanted:
        raise HD._fail("%s: nothing to dimension in %s: no vertices apart in this view and no round hole facing it; "
                       "add dimensions yourself with DRAWING.DIMENSION" % (OP_AUTO, view.Name))
    done, made, skipped = {}, [], []
    for number, (target, kind, a, b) in enumerate(wanted, start=1):
        if target.Name not in done:
            done[target.Name] = _existing(doc, target)
        key = (kind, (a,) if b is None else (a, b))
        if key in done[target.Name]:
            skipped.append({"kind": kind, "refs": list(key[1]), "reason": "already dimensioned", "view": target.Name})
            continue
        arguments = {"view": target.Name, "edge": a, "kind": kind, "name": "%s%d" % (name, number)}
        if b is not None:
            arguments["edge2"] = b
        _sub(ctx, HD.OP_DIMENSION, arguments)
        made.append((target, _last(ctx, "drawing_dimension")))
    _place_auto(doc, made, overall, facing)
    if not made:
        ctx.warnings.append("%s: every automatic dimension of %s already exists" % (OP_AUTO, view.Name))
    ctx.artifacts.append(HD._artifact("drawing_auto_dimension", {
        "view": view.Name, "created": [m["dimension"] for _t, m in made], "kinds": [m["kind"] for _t, m in made],
        "views": [t.Name for t, _m in made], "values_mm": [m["value_mm"] for _t, m in made], "skipped": skipped}))


def _place_auto(doc, made, overall, facing):
    """Park the new dimensions outside the part: the width above it, the height to its right, a diameter of a
    circle the view faces just beyond the left edge (or the bottom), level with the circle
    (``X.round_label_spots``), and a round outline seen edge-on beyond the overall size at its own height, so its
    diameter line runs along the outline (BUG-4086: it was put on the height's spot, where its leader crossed the
    part and its text sat on the height's)."""
    by_view = {}
    for target, item in made:
        by_view.setdefault(target.Name, (target, []))[1].append(item)
    for target, items in by_view.values():
        scale = HD._num(target.Scale)
        half = tuple(size * scale for size in drawn_half(target))
        round_dims, centres = [], []
        for item in items:
            dim = doc.getObject(item["dimension"])
            if item["kind"] == "horizontal":
                dim.X, dim.Y = 0.0, half[1] + FIRST_ROW_MM
            elif item["kind"] == "vertical":
                dim.X, dim.Y = half[0] + FIRST_ROW_MM, 0.0
            elif item["kind"] == "diameter":
                centre = _edge_centre(doc, target, item["edge"])
                if item["edge"] in facing(target) or centre is None:
                    round_dims.append(dim)
                    centres.append((0.0, 0.0) if centre is None else (centre[0] * scale, centre[1] * scale))
                elif overall.get(item["edge"]) == "vertical":
                    dim.X, dim.Y = centre[0] * scale, half[1] + 2.5 * FIRST_ROW_MM
                else:
                    dim.X, dim.Y = half[0] + 2.5 * FIRST_ROW_MM, centre[1] * scale
        for dim, (x, y) in zip(round_dims, X.round_label_spots(centres, half, FIRST_ROW_MM, FIRST_ROW_MM)):
            dim.X, dim.Y = x, y


def _edge_centre(doc, view, ref):
    """(u, v) mm in ``view`` of the centre of the circle ``ref`` ('Object.EdgeN'), or None."""
    source, _dot, edge = ref.partition(".")
    obj = doc.getObject(source)
    try:
        c = obj.Shape.getElement(edge).Curve.Center
    except Exception:  # noqa: BLE001 - not a circle any more: the caller keeps the default spot
        return None
    return view_point(view, (c.x, c.y, c.z))


# ------------------------------------------------------------------ model-items import


def _sketches(source):
    seen = []
    for obj in [source] + list(source.OutListRecursive):
        if obj.isDerivedFrom("Sketcher::SketchObject") and obj not in seen:
            seen.append(obj)
    return seen


def _global_points(sketch, geo):
    """(start, end) model-space points of a line segment of ``sketch`` (None for other geometry)."""
    placement = sketch.getGlobalPlacement() if hasattr(sketch, "getGlobalPlacement") else sketch.Placement
    if type(geo).__name__ != "LineSegment":
        return None
    return placement.multVec(geo.StartPoint), placement.multVec(geo.EndPoint)


def _same(p, q, tol=1e-6):
    return max(abs(p.x - q.x), abs(p.y - q.y), abs(p.z - q.z)) <= tol


def _find_line(shape, a, b):
    for number, edge in enumerate(shape.Edges, start=1):
        if HD._geom_name(edge) != "Line":
            continue
        p, q = edge.valueAt(edge.FirstParameter), edge.valueAt(edge.LastParameter)
        if (_same(p, a) and _same(q, b)) or (_same(p, b) and _same(q, a)):
            return "Edge%d" % number
    return None


def _find_circle(shape, centre, radius):
    for number, edge in enumerate(shape.Edges, start=1):
        if not HD._geom_name(edge).startswith("Circle") or not edge.isClosed():
            continue
        if _same(edge.Curve.Center, centre) and abs(edge.Curve.Radius - radius) <= 1e-6:
            return "Edge%d" % number
    return None


def _find_vertex(shape, point):
    for number, vertex in enumerate(shape.Vertexes, start=1):
        if _same(vertex.Point, point):
            return "Vertex%d" % number
    return None


def _vertex_of(sketch, geo_index, pos):
    """Model-space point of a sketch geometry's end point (pos 1 start, 2 end, 3 centre), or None."""
    import FoamApp  # noqa: PLC0415

    placement = sketch.getGlobalPlacement() if hasattr(sketch, "getGlobalPlacement") else sketch.Placement
    if geo_index == -1 and pos == 1:
        return placement.multVec(FoamApp.Vector(0, 0, 0))  # the sketch's origin
    geo = sketch.Geometry[geo_index] if geo_index >= 0 else None
    if geo is None:
        return None
    name = type(geo).__name__
    if name == "LineSegment" and pos in (1, 2):
        return placement.multVec(geo.StartPoint if pos == 1 else geo.EndPoint)
    if name in ("Circle", "ArcOfCircle") and pos == 3:
        return placement.multVec(geo.Center)
    return None


def _drawn_kind(view, axis, a, b, aligned):
    """(kind, why) of a sketch's DistanceX / DistanceY from ``a`` to ``b`` in ``view``.  It is measured along the
    sketch's own ``axis``, which is the sheet's horizontal or vertical only when the sketch is not turned in the view
    (BUG-4860); a turned one is drawn ``aligned`` with its line, and refused when the line is not along the axis."""
    def parallel(p, q):
        return abs(sum(i * j for i, j in zip(p, q))) > (1.0 - 1e-9) * math.hypot(*p) * math.hypot(*q)

    x, up, _d = view_frame(view)
    axis = (axis.x, axis.y, axis.z)
    if parallel(axis, x):
        return "horizontal", None
    if parallel(axis, up):
        return "vertical", None
    if parallel(axis, (b.x - a.x, b.y - a.y, b.z - a.z)):
        return aligned, None
    return aligned, "it is measured along an axis of its sketch that is turned in this view"


def model_items(source, sketch, view):
    """What each driving dimension of ``sketch`` asks of the drawing: ``[(label, kind, ref_a, ref_b | None, why)]``.

    ``ref`` is ``Edge`` / ``Vertex`` names found in ``source``'s shape; an item the shape has no match for has its
    reference ``None`` and the reason in ``why``.
    """
    import FoamApp  # noqa: PLC0415

    shape = source.Shape
    items = []
    placement = sketch.getGlobalPlacement() if hasattr(sketch, "getGlobalPlacement") else sketch.Placement
    for number, c in enumerate(sketch.Constraints):
        if not c.Driving or c.Type not in ("Distance", "DistanceX", "DistanceY", "Radius", "Diameter"):
            continue
        label = c.Name or "%s.Constraint%d" % (sketch.Name, number + 1)
        if c.Type in ("Radius", "Diameter"):
            geo = sketch.Geometry[c.First] if 0 <= c.First < len(sketch.Geometry) else None
            if geo is None or type(geo).__name__ != "Circle":
                items.append((label, "diameter", None, None, "only full circles are imported (an arc radius is not a hole)"))
                continue
            edge = _find_circle(shape, placement.multVec(geo.Center), geo.Radius)
            kind = "diameter" if c.Type == "Diameter" else "radius"
            items.append((label, kind, edge, None, None if edge else "no circle of %s sits at that centre and radius" % source.Name))
            continue
        kind = {"Distance": "length", "DistanceX": "horizontal", "DistanceY": "vertical"}[c.Type]
        axis = None if c.Type == "Distance" else placement.Rotation.multVec(
            FoamApp.Vector(1, 0, 0) if c.Type == "DistanceX" else FoamApp.Vector(0, 1, 0))
        alone = c.Second is None or c.Second < -1000
        if alone and not (axis is not None and c.FirstPos):
            geo = sketch.Geometry[c.First] if 0 <= c.First < len(sketch.Geometry) else None
            ends = _global_points(sketch, geo) if geo is not None else None
            if ends is None:
                items.append((label, kind, None, None, "it dimensions something other than a straight line"))
                continue
            edge = _find_line(shape, *ends)
            why = None if edge else "no straight edge of %s lies on that line" % source.Name
            if edge and axis is not None:
                kind, why = _drawn_kind(view, axis, *ends, "length")
            items.append((label, kind, None if why else edge, None, why))
        else:
            # one point alone is dimensioned from the sketch's origin (BUG-4860: its whole line was measured)
            pa = _vertex_of(sketch, c.First, c.FirstPos)
            pb = _vertex_of(sketch, -1, 1) if alone else _vertex_of(sketch, c.Second, c.SecondPos)
            if pa is None or pb is None:
                items.append((label, kind, None, None, "it dimensions points the model has no vertex for"))
                continue
            va, vb = _find_vertex(shape, pa), _find_vertex(shape, pb)
            if va is None or vb is None:
                items.append((label, kind if kind != "length" else "distance", None, None,
                              "no vertex of %s lies at one of its points" % source.Name))
            else:
                kind, why = ("distance", None) if axis is None else _drawn_kind(view, axis, pa, pb, "distance")
                items.append((label, kind, None if why else va, None if why else vb, why))
    return items


def import_dimensions(ctx) -> None:
    """DRAWING.DIMENSION.IMPORT: the driving dimensions of the sketches behind a drawn object, as tracked dimensions."""
    H = HD._h()
    HD._td()
    params = ctx.command.params
    doc = H._doc(ctx)
    view = HD._typed(ctx, H._require(ctx, "view"), HD.VIEW, "a drawing view")
    sources = list(view.Source)
    if params.get("source"):
        wanted = H._object(ctx, str(params["source"]))
        if wanted not in sources:
            raise HD._fail("%s: %s is not drawn in view %s (it shows %s)"
                           % (OP_IMPORT, wanted.Name, view.Name, ", ".join(o.Name for o in sources) or "nothing"))
        sources = [wanted]
    candidates = [(src, sk) for src in sources if getattr(src, "Shape", None) is not None and not src.Shape.isNull()
                  for sk in _sketches(src)]
    if not candidates:
        raise HD._fail("%s: no sketch lies behind the objects drawn in %s; model-items import reads the driving "
                       "dimensions of sketches (use DRAWING.DIMENSION.AUTO for a solid without one)" % (OP_IMPORT, view.Name))
    done = _existing(doc, view)
    created, skipped, placing = [], [], []
    box = view_box(view)
    name = params.get("name", "Imported")
    count = 0
    for source, sketch in candidates:
        for label, kind, ref_a, ref_b, why in model_items(source, sketch, view):
            refs = [r for r in (ref_a, ref_b) if r]
            entry = {"item": label, "kind": kind, "sketch": sketch.Name}
            if why:
                skipped.append(dict(entry, reason=why))
                ctx.warnings.append("%s: %s was not imported: %s" % (OP_IMPORT, label, why))
                continue
            key = (kind, tuple("%s.%s" % (source.Name, r) for r in refs))
            if key in done:
                skipped.append(dict(entry, reason="already dimensioned"))
                continue
            count += 1
            before = {o.Name for o in doc.Objects}
            arguments = {"view": view.Name, "edge": key[1][0], "kind": kind, "name": "%s%d" % (name, count)}
            if len(key[1]) > 1:
                arguments["edge2"] = key[1][1]
            try:
                _sub(ctx, HD.OP_DIMENSION, arguments)
            except Exception as exc:  # noqa: BLE001 - a dimension that cannot be made here is reported, not fatal
                for extra in [o for o in doc.Objects if o.Name not in before]:
                    doc.removeObject(extra.Name)
                skipped.append(dict(entry, reason=str(exc)[:200]))
                ctx.warnings.append("%s: %s was not imported: %s" % (OP_IMPORT, label, str(exc)[:200]))
                continue
            item = _last(ctx, "drawing_dimension")
            dim = doc.getObject(item["dimension"])
            if not label.startswith(sketch.Name + "."):
                dim.Label = label
                HD._set_prop(dim, "FcLabel", dim.Label)
            HD._set_prop(dim, "FcImported", "%s:%s" % (sketch.Name, label))
            created.append(dict(entry, dimension=dim.Name, value_mm=item["value_mm"]))
            placing.append((dim, kind, source, refs))
            done.add(key)
    if not created and not skipped:
        raise HD._fail("%s: the sketches behind %s carry no driving dimensions; dimension the sketch (Distance, "
                       "Radius, Diameter constraints) or use DRAWING.DIMENSION.AUTO" % (OP_IMPORT, view.Name))
    if not created:
        raise HD._fail("%s: no sketch dimension could be imported into %s (%s)"
                       % (OP_IMPORT, view.Name, "; ".join("%s: %s" % (s["item"], s["reason"]) for s in skipped)[:400]))
    _place_imported(doc, view, placing)
    ctx.artifacts.append(HD._artifact("drawing_import", {
        "view": view.Name, "created": [c["dimension"] for c in created], "items": created, "skipped": skipped}))


def _lanes(spans):
    """(row number, span) for spans ``(length, dim, middle)``: shortest nearest the part; spans that do not overlap
    share a row, as a chain of dimensions does."""
    lanes = []
    for span in sorted(spans, key=lambda item: item[0]):
        low, high = span[2] - span[0] / 2.0, span[2] + span[0] / 2.0
        for number, used in enumerate(lanes):
            if all(high <= a + 1e-6 or low >= b - 1e-6 for a, b in used):
                break
        else:
            number = len(lanes)
            lanes.append([])
        lanes[number].append((low, high))
        yield number, span


def _place_imported(doc, view, placing):
    """BUG-5179: the imported dimensions stand in rows above the part and columns to its right, none over another
    (the shortest nearest), a radius or diameter beside its circle. They all stood on the middle of the view."""
    scale = HD._num(view.Scale)
    half = tuple(size * scale for size in drawn_half(view))
    new = {dim.Name for dim, *_rest in placing}
    old = [d for d in HD.tracked_dimensions(doc, view.findParentPage().Name)
           if d.Name not in new and any(r[0].Name == view.Name for r in d.References2D)]
    taken = [max([half[axis]] + [HD._num(d.Y if axis else d.X) for d in old]) for axis in (0, 1)]
    rows, columns, round_dims, centres = [], [], [], []
    for dim, kind, source, refs in placing:
        if kind in ("radius", "diameter"):
            centre = _edge_centre(doc, view, "%s.%s" % (source.Name, refs[0]))
            round_dims.append(dim)
            centres.append((0.0, 0.0) if centre is None else (centre[0] * scale, centre[1] * scale))
            continue
        points = []
        for ref in refs:
            vertices = source.Shape.getElement(ref).Vertexes
            points += [view_point(view, (v.Point.x, v.Point.y, v.Point.z)) for v in vertices]
        us, vs = [p[0] * scale for p in points], [p[1] * scale for p in points]
        du, dv = max(us) - min(us), max(vs) - min(vs)
        if kind == "horizontal" or (kind != "vertical" and du >= dv):
            rows.append((du, dim, (max(us) + min(us)) / 2.0))
        else:
            columns.append((dv, dim, (max(vs) + min(vs)) / 2.0))
    for number, (_length, dim, u) in _lanes(rows):
        dim.X, dim.Y = u, taken[1] + FIRST_ROW_MM + number * NEXT_ROW_MM
    for number, (_length, dim, v) in _lanes(columns):
        dim.X, dim.Y = taken[0] + FIRST_ROW_MM + number * NEXT_ROW_MM, v
    for dim, (x, y) in zip(round_dims, X.round_label_spots(centres, half, FIRST_ROW_MM, FIRST_ROW_MM)):
        dim.X, dim.Y = x, y


DIMS_EXT_HANDLERS = {
    OP_CALLOUT: callout,
    OP_SERIES: series,
    OP_AUTO: auto_dimension,
    OP_IMPORT: import_dimensions,
}
