# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-4: notes, surface finish, weld symbols, centre marks and lines, cosmetic threads, revision table, GD&T frames and
datums, and hatch editing -- all on stock TechDraw objects.

Operations (drawing objects only; the model is never edited):

- ``DRAWING.ANNOTATE``  ``kind`` note (``DrawRichAnno``, with a ``DrawLeaderLine`` when it points at an edge),
  surface_finish / gdt_frame / datum (``DrawViewSymbol`` carrying an SVG symbol), weld (``DrawWeldSymbol`` +
  ``DrawTileWeld`` on a leader), centre_mark / centre_line / cosmetic_thread (TechDraw cosmetic edges of the view)
  and revision (a ``Spreadsheet::Sheet`` shown by a ``DrawViewSpreadsheet``, one row added per call).
- ``DRAWING.HATCH``     a ``TechDraw::DrawGeomHatch`` on a face of a view: add, edit (pattern, scale, rotation) or remove.

Associativity: an annotation that points at a model edge keeps that edge's identity record (``FcRefs``).  On refresh
it follows the edge (its leader tip, symbol or cosmetic geometry is re-derived); a lost edge flags it ``dangling`` and
a look-alike match ``review`` -- it is never re-attached on a guess.
"""

from __future__ import annotations

import datetime
import json
import math
import os
import uuid

from . import dims_ext as DX
from . import handlers as HD
from . import model as M
from . import model_ext as X

OP_ANNOTATE = "DRAWING.ANNOTATE"
OP_HATCH = "DRAWING.HATCH"

SYMBOL = "TechDraw::DrawViewSymbol"
WELD = "TechDraw::DrawWeldSymbol"
TILE = "TechDraw::DrawTileWeld"
GEOM_HATCH = "TechDraw::DrawGeomHatch"
SPREADSHEET = "Spreadsheet::Sheet"
SPREADSHEET_VIEW = "TechDraw::DrawViewSpreadsheet"

VIEW_KINDS = ("weld", "centre_mark", "centre_line", "cosmetic_thread")
LEADER_ROLES = ("note", "weld")
SYMBOL_ROLES = ("surface_finish", "gdt_frame", "datum")
SYMBOL_OFFSET = {"surface_finish": (0.0, 9.0), "gdt_frame": (26.0, 12.0), "datum": (0.0, 9.0)}
CENTRE_EXTENSION_MM = 3.0
THREAD_RATIO = 0.85
WELD_REFERENCE_MM = 24.0  # the horizontal reference line a weld symbol sits on, after the leader's knee
SHEET_EDGE_MM = 12.0


def _mm(ctx, key, default=None):
    value = ctx.command.params.get(key)
    return default if value is None else HD._mm(ctx, value, key)


def _text(ctx, key, what, default=None):
    value = ctx.command.params.get(key)
    if value is None or not str(value).strip():
        if default is not None:
            return default
        raise HD._fail("%s: %s is required for %s" % (OP_ANNOTATE, key, what))
    return str(value).strip()


# ------------------------------------------------------------------ anchors


def anchor_point(source, record, view):
    """Model-space point an annotation attaches to: a vertex, a circle's rim (up and right) or an edge's midpoint."""
    elem = source.Shape.getElement(record["name"])
    if record["type"] == "Vertex":
        p = elem.Point
        return (p.x, p.y, p.z)
    return DX._edge_tip(elem, "hole" if HD._geom_name(elem).startswith("Circle") else "note", view, {})


def _anchor(ctx, view, key="edge"):
    """(record, model point, sheet point) of the ``edge`` parameter, or ``(None, None, None)`` without one."""
    text = ctx.command.params.get(key)
    if not text:
        return None, None, None
    if view is None:
        raise HD._fail("%s: %s needs the drawing view that shows it (pass view)" % (OP_ANNOTATE, key))
    record = HD._ref_record(ctx, view, text, key)
    source = HD._h()._doc(ctx).getObject(record["source"])
    point = anchor_point(source, record, view)
    return record, point, DX.to_page(view, point)


def _track(obj, role, kind, record, view, offset, leader=None):
    HD._set_prop(obj, "FcRole", role)
    HD._set_prop(obj, "FcKind", kind)
    HD._set_prop(obj, "FcView", view.Name if view is not None else "")
    HD._set_prop(obj, "FcStatus", M.STATUS_OK)
    HD._set_prop(obj, "FcReason", "")
    HD._set_prop(obj, "FcOffset", "%.6f,%.6f" % tuple(offset))
    HD._set_prop(obj, "FcLeader", leader.Name if leader is not None else "")
    if record is not None:
        HD._set_prop(obj, "FcSource", record["source"])
        HD._set_prop(obj, "FcEdge", record["name"])
        HD._set_prop(obj, "FcMapped", record["mapped"])
        HD._set_prop(obj, "FcGeom", record["geom"])
        HD._set_prop(obj, "FcSig", record["sig"])
        HD._set_prop(obj, "FcEnds", record["ends"])
        HD._set_prop(obj, "FcRefs", json.dumps([record]))
        HD._set_prop(obj, "FcIdentity", "same")
        HD._set_prop(obj, "FcCandidates", "")


# ------------------------------------------------------------------ the annotation kinds


def _picked_view(ctx):
    """BUG-4702: the view whose drawn edge was picked on the sheet (``edge`` = ``View.EdgeN``), else None.  The pick
    says which view the annotation belongs to; the panel's "In view" opens on the newest view, and a leader in that
    one pointed at an edge it did not show."""
    from . import sheet_refs as SR  # noqa: PLC0415

    parsed = SR.parse_sheet_ref(ctx.command.params.get("edge"))
    obj = HD._h()._doc(ctx).getObject(parsed[0]) if parsed else None
    return obj if obj is not None and obj.isDerivedFrom(HD.VIEW) else None


def _page_and_view(ctx, kind):
    H = HD._h()
    params = ctx.command.params
    view = _picked_view(ctx)
    if view is None and params.get("view"):
        view = HD._typed(ctx, params["view"], HD.VIEW, "a drawing view")
    if kind in VIEW_KINDS and view is None:
        raise HD._fail("%s: a %s annotation belongs to a view; pass view" % (OP_ANNOTATE, kind.replace("_", " ")))
    if view is not None:
        return view.findParentPage(), view
    if not params.get("sheet"):
        raise HD._fail("%s: pass sheet (or view) to say where the %s goes" % (OP_ANNOTATE, kind.replace("_", " ")))
    return HD._typed(ctx, params["sheet"], HD.PAGE, "a drawing sheet"), None


def _place(ctx, page, view, anchor_page, default_offset):
    """Sheet position (mm) of an annotation: ``x``/``y``, else the anchor plus the default offset, else the view's
    top-right, else the sheet centre."""
    at = HD._sheet_xy(ctx)
    if at is not None:
        return at
    if anchor_page is not None:
        return anchor_page[0] + default_offset[0], anchor_page[1] + default_offset[1]
    if view is not None:
        ox, oy = HD._view_origin(view)
        return ox + 30.0, oy + 30.0
    width, height = HD._sheet_size(page)
    return width / 2.0, height / 2.0


def note(ctx, page, view):
    H = HD._h()
    doc = H._doc(ctx)
    text = _text(ctx, "text", "a note")
    record, point, tip = _anchor(ctx, view)
    name = ctx.command.params.get("name", "Note")
    if record is None:
        x, y = _place(ctx, page, view, None, (0.0, 0.0))
        anno = doc.addObject(DX.RICH, name)
        page.addView(anno)
        anno.AnnoText = DX.rich_html(text)
        anno.X, anno.Y = x, y
        _track(anno, "note", "note", None, view, (0.0, 0.0))
        H._recompute(ctx, anno)
        HD._record(ctx, anno)
        return {"object": anno.Name, "kind": "note", "text": text, "x_mm": x, "y_mm": y, "leader": None}
    end = _place(ctx, page, view, tip, DX.LABEL_OFFSET)
    leader = DX.make_leader(doc, page, view, tip, end, "%sLeader" % name)
    anno = DX.make_rich(doc, page, leader, text, name, end[0] - tip[0], end[1] - tip[1])
    DX.stop_at_text(leader, anno)
    HD._set_prop(leader, "FcRole", "note_leader")
    _track(anno, "note", "note", record, view, (end[0] - tip[0], end[1] - tip[1]), leader)
    H._recompute(ctx, anno)
    HD._record(ctx, leader)
    HD._record(ctx, anno)
    return {"object": anno.Name, "kind": "note", "text": text, "x_mm": end[0], "y_mm": end[1], "leader": leader.Name,
            "edge": "%s.%s" % (record["source"], record["name"])}


def _symbol(ctx, page, view, kind, svg, width, height, tip_offset):
    """A ``DrawViewSymbol`` whose tip touches the anchor (or that sits at x, y when there is no anchor)."""
    H = HD._h()
    doc = H._doc(ctx)
    record, point, anchor = _anchor(ctx, view)
    name = ctx.command.params.get("name", {"surface_finish": "Finish", "gdt_frame": "Frame", "datum": "Datum"}[kind])
    sym = doc.addObject(SYMBOL, name)
    page.addView(sym)
    sym.Symbol = svg
    at = HD._sheet_xy(ctx)
    if at is not None:
        x, y = at
    elif anchor is not None:
        x, y = anchor[0] + tip_offset[0], anchor[1] + tip_offset[1]
    elif view is not None:
        ox, oy = HD._view_origin(view)
        x, y = ox + 40.0, oy + 40.0
    else:
        w, h = HD._sheet_size(page)
        x, y = w / 2.0, h / 2.0
    sym.X, sym.Y = x, y
    leader = None
    if record is not None and kind == "gdt_frame":
        edge_x = x - width / 2.0
        leader = DX.make_leader(doc, page, view, anchor, (edge_x, y), "%sLeader" % name)
        HD._set_prop(leader, "FcRole", "frame_leader")
    offset = (x - anchor[0], y - anchor[1]) if anchor is not None else (0.0, 0.0)
    _track(sym, kind, kind, record, view, offset, leader)
    H._recompute(ctx, sym)
    HD._record(ctx, sym)
    if leader is not None:
        HD._record(ctx, leader)
    return sym, record, leader, (x, y)


def surface_finish(ctx, page, view):
    roughness = _text(ctx, "text", "a surface finish", "Ra 1.6")
    process = ctx.command.params.get("process", "any")
    try:
        svg = X.surface_finish_svg(roughness, process)
    except M.DrawingError as exc:
        raise HD._fail("%s: %s" % (OP_ANNOTATE, exc)) from None
    width = max(14.0, 11.0 + 2.0 * len(roughness))
    sym, record, leader, pos = _symbol(ctx, page, view, "surface_finish", svg, width, 17.0,
                                       (width / 2.0 - 3.0, 8.5))
    return {"object": sym.Name, "kind": "surface_finish", "text": roughness, "process": process, "x_mm": pos[0],
            "y_mm": pos[1], "edge": None if record is None else "%s.%s" % (record["source"], record["name"])}


def gdt_frame(ctx, page, view):
    characteristic = ctx.command.params.get("characteristic")
    if not characteristic:
        raise HD._fail("%s: a feature control frame needs characteristic (%s)"
                       % (OP_ANNOTATE, ", ".join(X.GDT_CHARACTERISTICS)))
    tolerance = _text(ctx, "tolerance", "a feature control frame")
    datums = list(ctx.command.params.get("datums") or [])
    try:
        svg = X.gdt_frame_svg(characteristic, tolerance, datums)
    except M.DrawingError as exc:
        raise HD._fail("%s: %s" % (OP_ANNOTATE, exc)) from None
    width = 8.0 + 3.2 * len(tolerance) + 4.0 + 7.0 * len(datums)
    sym, record, leader, pos = _symbol(ctx, page, view, "gdt_frame", svg, width, 8.0, SYMBOL_OFFSET["gdt_frame"])
    return {"object": sym.Name, "kind": "gdt_frame", "characteristic": characteristic, "tolerance": tolerance,
            "datums": datums, "x_mm": pos[0], "y_mm": pos[1], "leader": None if leader is None else leader.Name,
            "edge": None if record is None else "%s.%s" % (record["source"], record["name"])}


#: the stock picture of a weld tile that shows nothing (TechDraw's default for a new tile)
BLANK_TILE = "blankTile.svg"


def _tile_shows(tile) -> bool:
    """Whether a weld tile carries a picture (not empty, not TechDraw's blank tile)."""
    path = str(tile.SymbolFile or "").replace("\\", "/")
    return bool(path) and path.rpartition("/")[2] != BLANK_TILE


def weld_values(symbol) -> dict:
    """What a placed weld symbol shows, as DRAWING.ANNOTATE parameters (its edit form opens on these): the side
    is the tile that carries the picture, the type is the one it was made or last edited with."""
    tiles = sorted((t for t in symbol.InList if t.TypeId == TILE), key=lambda t: -int(t.TileRow))
    tile = next((t for t in tiles if _tile_shows(t)), tiles[0] if tiles else None)
    rows = {row: side for side, row in X.WELD_ROWS.items()}
    kind = str(getattr(symbol, "FcKind", "") or "")
    return {"weld_type": kind if kind in X.WELD_TYPES else X.WELD_TYPES[0],
            "side": rows.get(int(tile.TileRow), X.WELD_SIDES[0]) if tile is not None else X.WELD_SIDES[0],
            "size": str(tile.LeftText or "") if tile is not None else "",
            "text": str(symbol.TailText or ""), "all_around": bool(symbol.AllAround), "field": bool(symbol.FieldWeld)}


def weld_edit(ctx):
    """DRAWING.ANNOTATE ``kind='weld'`` with ``edit``: change a placed weld symbol where it stands (BUG-4702
    follow-up). Only the parameters given change (weld_type, side, size, text, all_around, field); its leader, edge
    and place stay. Returns ``(symbol, payload)``."""
    H = HD._h()
    import FoamApp  # noqa: PLC0415

    params = ctx.command.params
    if params.get("kind") != "weld":
        raise HD._fail("%s: edit changes a placed weld symbol; pass kind='weld'" % OP_ANNOTATE)
    symbol = HD._typed(ctx, params["edit"], WELD, "a weld symbol")
    now = weld_values(symbol)
    kind = params.get("weld_type") or now["weld_type"]
    if kind not in X.WELD_TYPES:
        raise HD._fail("%s: weld_type must be one of %s" % (OP_ANNOTATE, ", ".join(X.WELD_TYPES)))
    side = params.get("side") or now["side"]
    if side not in X.WELD_SIDES:
        raise HD._fail("%s: side must be 'arrow' or 'other'" % OP_ANNOTATE)
    path = os.path.join(FoamApp.getResourceDir(), "Mod", "TechDraw", "Symbols", "Welding", "AWS",
                        X.weld_symbol_file(kind, side))
    if not os.path.isfile(path):
        raise HD._fail("%s: the stock weld symbol file %s is missing from this installation" % (OP_ANNOTATE, path))
    tiles = [t for t in symbol.InList if t.TypeId == TILE]
    tile = next((t for t in tiles if int(t.TileRow) == X.WELD_ROWS[side]), None)
    if tile is None:
        raise HD._fail("%s: %s has no tile on the %s side" % (OP_ANNOTATE, symbol.Name, side))
    size = now["size"] if params.get("size") is None else str(params["size"])
    blank = os.path.join(FoamApp.getResourceDir(), "Mod", "TechDraw", "Symbols", "Welding", BLANK_TILE)
    for other in tiles:
        if other is not tile and (_tile_shows(other) or other.LeftText):
            other.SymbolFile = blank  # the picture moves to the other side of the reference line
            other.LeftText = ""
    tile.SymbolFile = path
    tile.LeftText = size
    if params.get("all_around") is not None:
        symbol.AllAround = bool(params["all_around"])
    if params.get("field") is not None:
        symbol.FieldWeld = bool(params["field"])
    if params.get("text") is not None:
        symbol.TailText = str(params["text"])
    HD._set_prop(symbol, "FcKind", kind)
    H._recompute(ctx, symbol)
    for obj in (symbol, *tiles):
        ctx.modified.append(HD._ref(obj.Name))
    return symbol, {"object": symbol.Name, "kind": "weld", "edited": True, "weld_type": kind, "side": side,
                    "leader": symbol.Leader.Name if symbol.Leader is not None else None, "tile": tile.Name,
                    "size": size, "text": str(symbol.TailText or ""), "all_around": bool(symbol.AllAround),
                    "field": bool(symbol.FieldWeld)}


def datum(ctx, page, view):
    letter = _text(ctx, "letter", "a datum feature").upper()
    try:
        svg = X.datum_svg(letter)
    except M.DrawingError as exc:
        raise HD._fail("%s: %s" % (OP_ANNOTATE, exc)) from None
    sym, record, leader, pos = _symbol(ctx, page, view, "datum", svg, 7.0, 14.0, (0.0, 7.0))
    return {"object": sym.Name, "kind": "datum", "letter": letter, "x_mm": pos[0], "y_mm": pos[1],
            "edge": None if record is None else "%s.%s" % (record["source"], record["name"])}


def weld(ctx, page, view):
    H = HD._h()
    import FoamApp  # noqa: PLC0415

    doc = H._doc(ctx)
    params = ctx.command.params
    record, point, tip = _anchor(ctx, view)
    if record is None:
        raise HD._fail("%s: a weld symbol points at the joint; pass edge (Object.EdgeN of the weld seam)" % OP_ANNOTATE)
    kind = params.get("weld_type", "fillet")
    if kind not in X.WELD_TYPES:
        raise HD._fail("%s: weld_type must be one of %s" % (OP_ANNOTATE, ", ".join(X.WELD_TYPES)))
    side = params.get("side", "arrow")
    if side not in X.WELD_SIDES:
        raise HD._fail("%s: side must be 'arrow' or 'other'" % OP_ANNOTATE)
    path = os.path.join(FoamApp.getResourceDir(), "Mod", "TechDraw", "Symbols", "Welding", "AWS",
                        X.weld_symbol_file(kind, side))
    if not os.path.isfile(path):
        raise HD._fail("%s: the stock weld symbol file %s is missing from this installation" % (OP_ANNOTATE, path))
    end = _place(ctx, page, view, tip, (30.0, 16.0))
    name = params.get("name", "Weld")
    leader = DX.make_leader(doc, page, view, tip, end, "%sLeader" % name, WELD_REFERENCE_MM)
    symbol = doc.addObject(WELD, name)
    symbol.Leader = leader
    page.addView(symbol)  # BUG-4702: a symbol that is not one of the page's views is never drawn
    symbol.AllAround = bool(params.get("all_around", False))
    symbol.FieldWeld = bool(params.get("field", False))
    symbol.TailText = str(params.get("text", "") or "")
    # BUG-4702: TechDraw gives a weld symbol its two tiles (row 0 above the reference line: the arrow side; row -1
    # below it: the other side) and draws only those, so a third tile made here was never shown
    tile = next(t for t in symbol.InList if t.TypeId == TILE and int(t.TileRow) == X.WELD_ROWS[side])
    tile.SymbolFile = path
    tile.LeftText = str(params.get("size", "") or "")
    HD._set_prop(leader, "FcRole", "weld_leader")
    _track(symbol, "weld", kind, record, view, (end[0] - tip[0], end[1] - tip[1]), leader)
    H._recompute(ctx, symbol)
    HD._record(ctx, leader)
    HD._record(ctx, symbol)
    HD._record(ctx, tile)
    return {"object": symbol.Name, "kind": "weld", "weld_type": kind, "side": side, "leader": leader.Name,
            "tile": tile.Name, "all_around": symbol.AllAround, "field": symbol.FieldWeld, "x_mm": end[0], "y_mm": end[1],
            "edge": "%s.%s" % (record["source"], record["name"])}


# ------------------------------------------------------------------ cosmetic geometry (centre marks, lines, threads)


def _circle_info(source, record):
    edge = source.Shape.getElement(record["name"])
    if record["type"] != "Edge" or not HD._geom_name(edge).startswith("Circle") or not edge.isClosed():
        return None
    c = edge.Curve.Center
    return (c.x, c.y, c.z), edge.Curve.Radius


def _line_info(source, record):
    edge = source.Shape.getElement(record["name"])
    if record["type"] != "Edge" or HD._geom_name(edge) != "Line":
        return None
    p, q = edge.valueAt(edge.FirstParameter), edge.valueAt(edge.LastParameter)
    return (p.x, p.y, p.z), (q.x, q.y, q.z)


def _add(a, b, k=1.0):
    return tuple(a[i] + k * b[i] for i in range(3))


def mark_geometry(doc, kind, records, view, ext):
    """The cosmetic items of a mark -- ``("line", p, q)`` / ``("arc", centre, radius, start, end)`` -- computed from the
    current model; raises DrawingError when the references cannot make this mark."""
    x, up, _d = DX.view_frame(view)
    objs = [doc.getObject(r["source"]) for r in records]
    if kind == "centre_mark" or kind == "cosmetic_thread":
        info = _circle_info(objs[0], records[0])
        if info is None:
            raise M.DrawingError("a %s needs the full circular edge of a hole or boss; %s is not one"
                                 % (kind.replace("_", " "), records[0]["name"]))
        centre, radius = info
        if kind == "cosmetic_thread":
            return [("arc", centre, radius * THREAD_RATIO, 0.0, 270.0)]
        reach = radius + ext
        return [("line", _add(centre, x, -reach), _add(centre, x, reach)),
                ("line", _add(centre, up, -reach), _add(centre, up, reach))]
    # centre line
    if len(records) != 2:
        raise M.DrawingError("a centre line needs two references (edge and edge2): two parallel straight edges, or "
                             "two circles")
    lines = [_line_info(o, r) for o, r in zip(objs, records)]
    if all(lines):
        (a0, a1), (b0, b1) = lines
        da = tuple(a1[i] - a0[i] for i in range(3))
        db = tuple(b1[i] - b0[i] for i in range(3))
        la = math.sqrt(sum(c * c for c in da))
        lb = math.sqrt(sum(c * c for c in db))
        cross = (da[1] * db[2] - da[2] * db[1], da[2] * db[0] - da[0] * db[2], da[0] * db[1] - da[1] * db[0])
        if math.sqrt(sum(c * c for c in cross)) > 1e-6 * la * lb:
            raise M.DrawingError("the edges %s and %s are not parallel; a centre line lies between two parallel edges"
                                 % (records[0]["name"], records[1]["name"]))
        if sum(a * b for a, b in zip(da, db)) < 0:
            b0, b1 = b1, b0
        unit = tuple(c / la for c in da)
        p = tuple((a0[i] + b0[i]) / 2.0 for i in range(3))
        q = tuple((a1[i] + b1[i]) / 2.0 for i in range(3))
        return [("line", _add(p, unit, -ext), _add(q, unit, ext))]
    circles = [_circle_info(o, r) for o, r in zip(objs, records)]
    if all(circles):
        (c0, r0), (c1, r1) = circles
        d = tuple(c1[i] - c0[i] for i in range(3))
        length = math.sqrt(sum(c * c for c in d))
        if length < 1e-9:
            raise M.DrawingError("the two circles share a centre, so there is no line between them")
        unit = tuple(c / length for c in d)
        return [("line", _add(c0, unit, -(r0 + ext)), _add(c1, unit, r1 + ext))]
    raise M.DrawingError("a centre line needs two parallel straight edges or two circles; %s and %s are neither"
                         % (records[0]["name"], records[1]["name"]))


def _cosmetics(view):
    return {c.Tag: c for c in view.CosmeticEdges}


def _edge_sig(edge):
    """Where a cosmetic edge lies on the view (F-B074-1): TechDraw does not save a cosmetic edge's tag, so after the
    document is saved and opened again, or moved between the worker and the GUI process, the edge has a new tag;
    its start and end points survive and find it again."""
    try:
        return [float(v) for p in (edge.Start, edge.End) for v in (p.x, p.y, p.z)]
    except Exception:  # noqa: BLE001 - an edge without end points cannot be matched
        return None


def _sig_match(a, b):
    return a is not None and b is not None and len(a) == len(b) and all(
        abs(x - y) <= 1e-3 + 1e-5 * abs(x) for x, y in zip(a, b))


def _sigs(view, tags):
    present = _cosmetics(view)
    return [_edge_sig(present[t]) if t in present else None for t in tags]


def _adopt(entry, present, claimed):
    """New tags for a mark whose saved tags are all gone but whose edges are still on the view, else None."""
    sigs = entry.get("sigs") or []
    if len(sigs) != len(entry["tags"]) or None in sigs:
        return None
    found = []
    for sig in sigs:
        tag = next((t for t, e in present.items() if t not in claimed and t not in found
                    and _sig_match(sig, _edge_sig(e))), None)
        if tag is None:
            return None
        found.append(tag)
    return found


def make_cosmetics(view, items, kind):
    """Create the items on ``view``; returns the TechDraw tags."""
    import FoamApp  # noqa: PLC0415

    tags = []
    part = DX.is_part_of_view(view)  # BUG-4880: the 3D calls know neither a detail's anchor nor a break
    at = lambda point: FoamApp.Vector(*DX.view_point(view, point), 0.0)  # noqa: E731
    for item in items:
        if part and item[0] == "line":
            tag = view.makeCosmeticLine(at(item[1]), at(item[2]))
        elif part:
            tag = view.makeCosmeticCircleArc(at(item[1]), item[2], item[3], item[4])
        elif item[0] == "line":
            tag = view.makeCosmeticLine3D(FoamApp.Vector(*item[1]), FoamApp.Vector(*item[2]))
        else:
            tag = view.makeCosmeticCircleArc3d(FoamApp.Vector(*item[1]), item[2], item[3], item[4])
        tags.append(tag)
        edge = _cosmetics(view).get(tag)
        if edge is not None:
            try:  # centre lines: chain-dotted thin; threads: thin continuous
                edge.Format = (4 if kind != "cosmetic_thread" else 1, 0.15, (0.0, 0.0, 0.0, 1.0), True)
            except Exception:  # noqa: BLE001 - an older TechDraw lacks the writable format; the geometry is what matters
                pass
    return tags


def _marks(view):
    text = getattr(view, "FcMarks", "")
    return json.loads(text) if text else []


#: App::Prop_Output | Prop_NoRecompute: the record of the marks is bookkeeping; writing it never touches the view, so a
#: refresh inside an export does not recompute the view (F-B074-1: that recompute crashed TechDraw's redraw of a hatch).
_RECORD_ONLY = 8 | 16


def _store_marks(view, marks):
    if "FcMarks" not in view.PropertiesList:
        view.addProperty("App::PropertyString", "FcMarks", "FoamCAD", "FcMarks", _RECORD_ONLY)
    else:
        try:  # a view marked before F-B074-1 has a plain property
            view.setPropertyStatus("FcMarks", ["Output", "NoRecompute"])
        except Exception:  # noqa: BLE001 - an older FoamApp without setPropertyStatus: the write still lands
            pass
    text = json.dumps(marks)
    if view.FcMarks != text:
        view.FcMarks = text


def _round_items(items):
    return json.loads(json.dumps(items, default=lambda v: v))


def mark(ctx, page, view, kind):
    H = HD._h()
    doc = H._doc(ctx)
    params = ctx.command.params
    ext = _mm(ctx, "extension", CENTRE_EXTENSION_MM)
    if ext < 0:
        raise HD._fail("%s: extension must not be negative" % OP_ANNOTATE)
    texts = [H._require(ctx, "edge")] + ([params["edge2"]] if params.get("edge2") else [])
    records = [HD._ref_record(ctx, view, t, "edge" if i == 0 else "edge2") for i, t in enumerate(texts)]
    try:
        items = mark_geometry(doc, kind, records, view, ext)
    except M.DrawingError as exc:
        raise HD._fail("%s: %s" % (OP_ANNOTATE, exc)) from None
    tags = make_cosmetics(view, items, kind)
    entry = {"id": "m%s" % uuid.uuid4().hex[:8], "kind": kind, "refs": records, "ext": ext, "tags": tags,
             "sigs": _sigs(view, tags), "geo": _round_items(items), "status": M.STATUS_OK, "reason": ""}
    marks = _marks(view)
    marks.append(entry)
    _store_marks(view, marks)
    H._recompute(ctx, view)
    ctx.modified.append(HD._ref(view.Name))
    return {"object": view.Name, "mark": entry["id"], "kind": kind, "items": len(items), "tags": tags,
            "edge": "%s.%s" % (records[0]["source"], records[0]["name"]),
            "edge2": None if len(records) < 2 else "%s.%s" % (records[1]["source"], records[1]["name"])}


def refresh_marks(doc, view):
    """Re-derive every cosmetic mark of ``view`` from its model references; returns status rows."""
    rows = []
    present = _cosmetics(view)
    marks = []
    changed_any = False  # FcMarks must be stored again
    redraw = False  # cosmetic edges were made or removed: the view is recomputed
    entries = _marks(view)
    claimed = {t for e in entries for t in e["tags"] if t in present}
    for entry in entries:
        if entry["tags"] and not any(tag in present for tag in entry["tags"]):
            adopted = _adopt(entry, present, claimed)
            if adopted is not None:
                # F-B074-1: the edges are there under new tags (the document was saved and opened, or came from the
                # worker process); the mark keeps them.  Only the record changes, so the view is not recomputed.
                entry["tags"] = adopted
                claimed.update(adopted)
                changed_any = True
            else:
                # BUG-892: every edge of the mark was deleted on the sheet (TechDraw's own cosmetic delete): the
                # mark is gone for good, so it is forgotten and never redrawn.
                rows.append({"view": view.Name, "mark": entry["id"], "status": "removed",
                             "reason": "its cosmetic edges were deleted from the view", "changed": True})
                changed_any = True
                continue
        marks.append(entry)
    for entry in marks:
        infos = [HD._resolve_record(doc, r) for r in entry["refs"]]
        bad = [i for i in infos if i["state"] != "ok"]
        changed = False
        if bad:
            state = M.STATUS_DANGLING if any(i["state"] == M.STATUS_DANGLING for i in bad) else M.STATUS_REVIEW
            reason = "; ".join(i["reason"] for i in bad)
            if entry["status"] != state or entry["reason"] != reason:
                entry["status"], entry["reason"] = state, reason
                changed = True
        else:
            refs = []
            for record, info in zip(entry["refs"], infos):
                if info["follow"] or info["edge"] != record["name"]:
                    source = doc.getObject(record["source"])
                    record = HD._record_of(source, source.Shape, info["edge"], "Edge")
                    changed = True
                refs.append(record)
            entry["refs"] = refs
            try:
                items = mark_geometry(doc, entry["kind"], refs, view, entry["ext"])
            except M.DrawingError as exc:
                entry["status"], entry["reason"] = M.STATUS_DANGLING, str(exc)
                rows.append({"view": view.Name, "mark": entry["id"], "status": entry["status"],
                             "reason": entry["reason"], "changed": True})
                changed_any = True
                continue
            fresh = _round_items(items)
            if not _same_items(fresh, entry["geo"]) or entry["status"] != M.STATUS_OK:
                for tag in entry["tags"]:
                    try:
                        view.removeCosmeticEdge(tag)
                    except Exception:  # noqa: BLE001 - already gone
                        pass
                entry["tags"] = make_cosmetics(view, items, entry["kind"])
                entry["sigs"] = _sigs(view, entry["tags"])
                entry["geo"] = fresh
                entry["status"], entry["reason"] = M.STATUS_OK, ""
                changed = True
                redraw = True
        changed_any = changed_any or changed
        rows.append({"view": view.Name, "mark": entry["id"], "status": entry["status"], "reason": entry["reason"],
                     "changed": changed})
    if changed_any:
        _store_marks(view, marks)
    if redraw:
        try:
            view.recompute()
        except Exception:  # noqa: BLE001 - the next document recompute settles it
            pass
    return rows


def _same_items(a, b, tol=1e-6):
    def flat(items):
        out = []
        for item in items:
            out.append(item[0])
            for part in item[1:]:
                out.extend(part if isinstance(part, (list, tuple)) else [part])
        return out

    fa, fb = flat(a), flat(b)
    if len(fa) != len(fb):
        return False
    return all((x == y) if isinstance(x, str) else abs(x - y) <= tol for x, y in zip(fa, fb))


# ------------------------------------------------------------------ revision table


def _place_text(x, y):
    return "%.4f,%.4f" % (x, y)


def _revision_place(page, table, rows):
    """Centre (sheet mm) a revision table with ``rows`` gets when the user gives none."""
    from . import assembly_handlers as AH, layout as LY  # noqa: PLC0415

    widths, row_h = X.revision_layout(rows)
    w, h = sum(widths), row_h * (len(rows) + 1)
    width, height = HD._sheet_size(page)
    block = AH.title_block_rect(page)
    if block is not None:  # M7 D-B075-4: above the title block, clear of the views, as standard drawings do
        obstacles = AH.page_rects(page, skip=(table.Name,)) + [block]
        spot = LY.free_slot((width, height), (w, h), (width - LY.MARGIN_MM - w / 2.0, block[3] + LY.GAP_MM + h / 2.0),
                            obstacles)
        if spot is not None:
            return spot
    return width - SHEET_EDGE_MM - w / 2.0, height - SHEET_EDGE_MM - h / 2.0


def revision(ctx, page, view):
    from . import assembly_handlers as AH  # noqa: PLC0415

    H = HD._h()
    doc = H._doc(ctx)
    params = ctx.command.params
    table = next((v for v in page.Views if v.TypeId == SPREADSHEET_VIEW and getattr(v, "FcRole", "") == "revision_table"),
                 None)
    rows = json.loads(table.FcRevRows) if table is not None else []
    label = str(params.get("rev") or chr(ord("A") + len(rows)))
    if any(r["rev"] == label for r in rows):
        raise HD._fail("%s: revision %s is already in the table of %s; give a new rev letter"
                       % (OP_ANNOTATE, label, page.Name))
    description = _text(ctx, "text", "a revision (the description of the change)")
    rows.append({"rev": label, "description": description,
                 "date": str(params.get("date") or datetime.date.today().isoformat()), "by": str(params.get("by") or "")})
    cells = X.revision_cells(rows)
    if table is None:
        data = doc.addObject(SPREADSHEET, "%sRevData" % page.Name)
        data.Label = "%s revisions" % page.Label
        table = doc.addObject(SPREADSHEET_VIEW, params.get("name", "RevisionTable"))
        page.addView(table)
        table.Source = data
        HD._set_prop(table, "FcRole", "revision_table")
        HD._set_prop(table, "FcData", data.Name)
    else:
        data = doc.getObject(table.FcData)
    for addr, text in cells.items():
        if data.getContents(addr) != text:
            data.set(addr, text)
    # M7 D-B075-4: size the cells to the text (as the BOM does, BUG-1822); at the default 100-unit columns the drawn
    # table was about 106 mm wide against the 70 mm it was placed for, and ran past the sheet border
    from . import layout as LY  # noqa: PLC0415

    widths, row_mm = X.revision_layout(rows)
    for col, width in zip(X.REVISION_CELLS, widths):
        if data.getColumnWidth(col) != LY.column_px(width):
            data.setColumnWidth(col, LY.column_px(width))
    for number in range(1, len(rows) + 2):
        if data.getRowHeight(str(number)) != LY.column_px(row_mm):
            data.setRowHeight(str(number), LY.column_px(row_mm))
    doc.recompute()
    start, end = X.revision_range(rows)
    table.CellStart, table.CellEnd = start, end
    HD._set_prop(table, "FcRevRows", json.dumps(rows))
    widths, row_h = X.revision_layout(rows)
    w, h = sum(widths), row_h * (len(rows) + 1)
    at = HD._sheet_xy(ctx)
    moved = len(rows) > 1 and _place_text(HD._num(table.X), HD._num(table.Y)) != (
        getattr(table, "FcAutoPlace", "") or _place_text(*_revision_place(page, table, rows[:-1])))
    if at is not None:
        cx, cy = at
    elif moved:  # BUG-4868: the user put it there; the new row goes below, the top left corner stays
        old_widths, _h = X.revision_layout(rows[:-1])
        cx, cy = HD._num(table.X) + (w - sum(old_widths)) / 2.0, HD._num(table.Y) - row_h / 2.0
    else:
        cx, cy = _revision_place(page, table, rows)
        HD._set_prop(table, "FcAutoPlace", _place_text(cx, cy))
    table.X, table.Y = cx, cy
    if moved and at is None:
        AH._keep_inside(table)
        cx, cy = HD._num(table.X), HD._num(table.Y)
    H._recompute(ctx, table)
    HD._record(ctx, data)
    HD._record(ctx, table)
    return {"object": table.Name, "kind": "revision", "rev": label, "rows": len(rows), "data": data.Name,
            "x_mm": cx, "y_mm": cy}


# ------------------------------------------------------------------ the operation


ANNOTATE_KINDS = {"note": note, "surface_finish": surface_finish, "gdt_frame": gdt_frame, "datum": datum,
                  "weld": weld, "revision": revision}


def annotate(ctx) -> None:
    """DRAWING.ANNOTATE: a note, surface finish, weld symbol, centre mark / line, cosmetic thread, revision row, GD&T
    frame or datum."""
    HD._h()
    HD._td()
    kind = ctx.command.params.get("kind")
    if kind not in X.ANNOTATION_KINDS:
        raise HD._fail("%s: kind must be one of %s" % (OP_ANNOTATE, ", ".join(X.ANNOTATION_KINDS)))
    if ctx.command.params.get("edit"):
        symbol, payload = weld_edit(ctx)
        page = symbol.findParentPage()
        payload.update(sheet=None if page is None else page.Name, view=str(getattr(symbol, "FcView", "") or "") or None,
                       status=M.STATUS_OK)
        ctx.artifacts.append(HD._artifact("drawing_annotation", payload))
        return
    page, view = _page_and_view(ctx, kind)
    if kind in ("centre_mark", "centre_line", "cosmetic_thread"):
        payload = mark(ctx, page, view, kind)
    else:
        payload = ANNOTATE_KINDS[kind](ctx, page, view)
    payload.update(sheet=page.Name, view=None if view is None else view.Name, status=M.STATUS_OK)
    ctx.artifacts.append(HD._artifact("drawing_annotation", payload))


# ------------------------------------------------------------------ refresh of anchored annotations


def anchored(doc, sheet=None):
    page = doc.getObject(sheet) if isinstance(sheet, str) else sheet
    members = None if page is None else {v.Name for v in page.Views}
    found = []
    for obj in doc.Objects:
        if "FcRole" in obj.PropertiesList and obj.FcRole in LEADER_ROLES + SYMBOL_ROLES and "FcRefs" in obj.PropertiesList \
                and obj.FcRefs and (members is None or obj.Name in members):
            found.append(obj)
    return found


def refresh_anchored(doc, obj):
    """Move one anchored annotation with its model edge; flag it when the edge is lost."""
    records = HD._records(obj)
    info = HD._resolve_record(doc, records[0])
    view = doc.getObject(obj.FcView)
    leader = doc.getObject(obj.FcLeader) if obj.FcLeader else None
    changed = False
    if info["state"] != "ok" or view is None:
        state = info["state"] if info["state"] != "ok" else M.STATUS_DANGLING
        reason = info["reason"] or "the view %s no longer exists" % obj.FcView
        if obj.FcStatus != state or obj.FcReason != reason:
            HD._set_prop(obj, "FcStatus", state)
            HD._set_prop(obj, "FcReason", reason)
            HD._set_prop(obj, "FcCandidates", json.dumps(info["candidates"]))
            changed = True
    else:
        record = records[0]
        if info["follow"] or info["edge"] != record["name"]:
            source = doc.getObject(record["source"])
            record = HD._record_of(source, source.Shape, info["edge"], "Edge" if info["edge"].startswith("Edge") else "Vertex")
            for key, value in (("FcRefs", json.dumps([record])), ("FcEdge", record["name"]),
                               ("FcMapped", record["mapped"]), ("FcSig", record["sig"]), ("FcEnds", record["ends"])):
                HD._set_prop(obj, key, value)
            changed = True
        source = doc.getObject(record["source"])
        tip = DX.to_page(view, anchor_point(source, record, view))
        dx, dy = (float(v) for v in obj.FcOffset.split(","))
        if obj.FcRole in SYMBOL_ROLES:
            want = (tip[0] + dx, tip[1] + dy)
            if abs(HD._num(obj.X) - want[0]) > 1e-4 or abs(HD._num(obj.Y) - want[1]) > 1e-4:
                obj.X, obj.Y = want
                changed = True
        if leader is not None:
            if DX.follow_tip(leader, view, tip):
                if obj.FcRole == "gdt_frame":
                    DX.set_leader(leader, view, tip, (HD._num(obj.X) - _symbol_width(obj) / 2.0, HD._num(obj.Y)))
                changed = True
        if obj.FcStatus != M.STATUS_OK:
            HD._set_prop(obj, "FcStatus", M.STATUS_OK)
            HD._set_prop(obj, "FcReason", "")
            HD._set_prop(obj, "FcCandidates", "")
            changed = True
        if obj.FcRole == "note" and DX.stop_at_text(leader, obj):
            changed = True
        if changed:
            DX.redraw(leader, obj)
    return {"annotation": obj.Name, "role": obj.FcRole, "status": obj.FcStatus, "reason": obj.FcReason,
            "changed": changed}


def _symbol_width(sym):
    import re  # noqa: PLC0415

    match = re.search(r'width="([0-9.]+)mm"', sym.Symbol)
    # BUG-4706: a symbol given a text height is drawn at its own Scale (dims_ext.style_symbol)
    scale = HD._num(sym.Scale) if getattr(sym, "ScaleType", "") == "Custom" else 1.0
    return float(match.group(1)) * scale if match else 0.0


def refresh_all(doc, sheet=None):
    """Refresh callouts, anchored annotations and cosmetic marks; returns ``{"callouts", "annotations", "marks"}``."""
    page = doc.getObject(sheet) if isinstance(sheet, str) else sheet
    callouts = DX.refresh_callouts(doc, page)
    annotations = [refresh_anchored(doc, o) for o in anchored(doc, page)]
    marks = []
    for view in doc.Objects:
        if view.isDerivedFrom(HD.VIEW) and "FcMarks" in view.PropertiesList and view.FcMarks:
            if page is None or view.Name in {v.Name for v in page.Views}:
                marks += refresh_marks(doc, view)
    for obj in doc.Objects:
        if obj.TypeId == GEOM_HATCH and getattr(obj, "FcRole", "") == "hatch" and obj.Source:
            if page is None or obj.Source[0].Name in {v.Name for v in page.Views}:
                annotations.append(refresh_hatch(obj))
    return {"callouts": callouts, "annotations": annotations, "marks": marks}


# ------------------------------------------------------------------ hatch


def _pat_path():
    import FoamApp  # noqa: PLC0415

    return os.path.join(FoamApp.getResourceDir(), "Mod", "TechDraw", "PAT", "FCPAT.pat")


#: what a hatch whose area is gone is put on: no view has it, so nothing is filled until the area is back
LOST_FACE = "Face9999"


def hatch_areas(view):
    """``[u, v, area]`` of each FaceN of a view: its centre in the model's own coordinates along the view's axes and
    its size in mm2. TechDraw numbers the faces by size, so a new hole renumbers them; these say which is which."""
    from . import bom as BOM, render_ext as RX  # noqa: PLC0415

    x, up, _d = DX.view_frame(view)
    box, scale = DX.view_box(view), HD._num(view.Scale)
    centre = [(box[i] + box[i + 3]) / 2.0 for i in range(3)]
    found = []
    for loop in RX.face_loops(RX.view_loops(view)):
        area, cx, cy = RX.loop_area(loop), 0.0, 0.0
        for (x0, y0), (x1, y1) in zip(loop, loop[1:] + loop[:1]):
            cross = x0 * y1 - x1 * y0
            cx, cy = cx + (x0 + x1) * cross, cy + (y0 + y1) * cross
        u, v = DX.whole_point(view, *BOM.turned((cx / (6.0 * area * scale), cy / (6.0 * area * scale)), -DX.rotation(view)))
        found.append([round(u + sum(a * b for a, b in zip(centre, x)), 4),
                      round(v + sum(a * b for a, b in zip(centre, up)), 4), round(abs(area) / scale ** 2, 4)])
    return found


def follow_area(old, picked, now):
    """Which area of ``now`` is area ``picked`` of ``old`` (lists of ``hatch_areas``); None when it is gone (pure).
    The outline stays the outline; another area is the one still there, else the one that changed size about the same
    centre, else the only new one of the same size (it moved)."""
    if picked == 0 or picked >= len(old):
        return picked if picked < len(now) else None

    def centred(a, b):
        return math.dist(a[:2], b[:2]) < 0.05

    def sized(a, b):
        return abs(a[2] - b[2]) <= 0.01 * max(a[2], b[2])

    was = old[picked]
    same = [k for k, a in enumerate(now) if centred(a, was) and sized(a, was)]
    if same:
        return same[0]
    others = [a for k, a in enumerate(old) if k != picked]
    new = [k for k, a in enumerate(now) if k and not any(centred(a, o) and sized(a, o) for o in others)]
    resized = [k for k in new if centred(now[k], was)]
    if resized:
        return min(resized, key=lambda k: abs(now[k][2] - was[2]))
    moved = [k for k in new if sized(now[k], was)]
    return moved[0] if len(moved) == 1 else None


def _remember_areas(obj, areas):
    HD._set_prop(obj, "FcAreas", json.dumps({"faces": list(obj.Source[1]), "areas": areas}))
    HD._set_prop(obj, "FcStatus", M.STATUS_OK)
    HD._set_prop(obj, "FcReason", "")


def refresh_hatch(obj):
    """BUG-4858: keep a hatch on the area it was put on when the model changes; flag it when that area is gone."""
    view, names = obj.Source[0], list(obj.Source[1])
    before = names, getattr(obj, "FcStatus", "")
    if HD.view_state(view) == "ready":
        now = hatch_areas(view)
        kept = json.loads(getattr(obj, "FcAreas", "") or "null")
        if kept is None or (LOST_FACE not in names and names != kept["faces"]):
            _remember_areas(obj, now)  # made by an older version, or put on another face since
        else:
            faces = [follow_area(kept["areas"], int(n[4:]), now) for n in kept["faces"]]
            names = [LOST_FACE if k is None else "Face%d" % k for k in faces]
            if names != before[0]:
                obj.Source = (view, names)
            if LOST_FACE not in names:
                _remember_areas(obj, now)
            else:
                HD._set_prop(obj, "FcStatus", M.STATUS_DANGLING)
                HD._set_prop(obj, "FcReason", "the area this hatch filled in %s is gone; give the hatch another face or "
                                              "remove it" % view.Name)
    status = getattr(obj, "FcStatus", "") or M.STATUS_OK
    return {"annotation": obj.Name, "role": "hatch", "status": status, "reason": getattr(obj, "FcReason", ""),
            "changed": names != before[0] or (before[1] not in ("", status))}


def show_hatch(obj) -> None:
    """BUG-4897: the window paints the faces inside an outline over the outline's hatch; let them show it."""
    shows = getattr(obj.Source[0], "ViewObject", None) if obj.Source else None
    if shows is not None and shows.FaceTransparency != 100:
        shows.FaceTransparency = 100


def hatch(ctx) -> None:
    """DRAWING.HATCH: add, edit or remove the hatching of a face of a view."""
    from ..facade.envelope import EntityRef  # noqa: PLC0415

    H = HD._h()
    HD._td()
    params = ctx.command.params
    doc = H._doc(ctx)
    action = params.get("action", "add")
    if action not in X.HATCH_ACTIONS:
        raise HD._fail("%s: action must be one of %s" % (OP_HATCH, ", ".join(X.HATCH_ACTIONS)))
    pattern = params.get("pattern")
    if pattern is not None and pattern not in X.HATCH_PATTERNS:
        raise HD._fail("%s: pattern must be one of %s" % (OP_HATCH, ", ".join(X.HATCH_PATTERNS)))
    from ..cad.units import UnitError, to_deg, to_scalar  # noqa: PLC0415

    try:
        scale = None if params.get("scale") is None else float(to_scalar(params["scale"], bare_ok=True))
        rotation = None if params.get("rotation") is None else float(to_deg(params["rotation"]))
    except UnitError as exc:
        raise HD._fail("%s: %s" % (OP_HATCH, exc)) from None
    if scale is not None and not scale > 0:
        raise HD._fail("%s: scale must be greater than zero" % OP_HATCH)
    if action == "add":
        view = HD._typed(ctx, H._require(ctx, "view"), HD.VIEW, "a drawing view")
        faces = _view_faces(ctx, view, params.get("face", "Face0"))
        if not os.path.isfile(_pat_path()):
            raise HD._fail("%s: the stock TechDraw pattern file %s is missing from this installation"
                           % (OP_HATCH, _pat_path()))
        obj = doc.addObject(GEOM_HATCH, params.get("name", "Hatch"))
        obj.Source = (view, faces)
        obj.FilePattern = _pat_path()
        obj.NamePattern = X.HATCH_PATTERNS[pattern or "diagonal"]
        obj.ScalePattern = float(scale if scale is not None else 1.0)
        obj.PatternRotation = rotation or 0.0
        HD._set_prop(obj, "FcRole", "hatch")
        HD._set_prop(obj, "FcPattern", pattern or "diagonal")
        if HD.view_state(view) == "ready":
            _remember_areas(obj, hatch_areas(view))
        H._recompute(ctx, obj)
        HD._record(ctx, obj)
        what = obj
    else:
        obj = HD._typed(ctx, H._require(ctx, "hatch"), GEOM_HATCH, "a hatch")
        if action == "remove":
            name = obj.Name
            doc.removeObject(name)
            ctx.deleted.append(EntityRef("object", name))
            ctx.artifacts.append(HD._artifact("drawing_hatch", {"hatch": name, "action": "remove"}))
            return
        if pattern is not None:
            obj.NamePattern = X.HATCH_PATTERNS[pattern]
            HD._set_prop(obj, "FcPattern", pattern)
        if scale is not None:
            obj.ScalePattern = scale
        if rotation is not None:
            obj.PatternRotation = rotation
        if params.get("face") is not None:
            obj.Source = (obj.Source[0], _view_faces(ctx, obj.Source[0], params["face"]))
            if HD.view_state(obj.Source[0]) == "ready":
                _remember_areas(obj, hatch_areas(obj.Source[0]))
        H._recompute(ctx, obj)
        ctx.modified.append(HD._ref(obj.Name))
        what = obj
    show_hatch(what)
    view, faces = what.Source
    ctx.artifacts.append(HD._artifact("drawing_hatch", {
        "hatch": what.Name, "action": action, "view": view.Name, "faces": list(faces),
        "pattern": what.FcPattern, "pattern_name": what.NamePattern, "scale": float(what.ScalePattern),
        "rotation": float(what.PatternRotation)}))


def _faces(ctx, text):
    import re  # noqa: PLC0415

    names = [t.strip() for t in str(text).split(",") if t.strip()]
    if not names or any(not re.fullmatch(r"Face[0-9]+", n) for n in names):
        raise HD._fail("%s: face must be FaceN (the view's own face numbering, from Face0), or several separated by "
                       "commas; got %r" % (OP_HATCH, text))
    return names


def _view_faces(ctx, view, text):
    """``_faces`` checked against the view (BUG-4704): a hatch on a face the view does not have draws nothing, so it
    is refused by name instead of reported done.  A view that is still drawing cannot be counted and is let through."""
    from . import render_ext as RX  # noqa: PLC0415

    names = _faces(ctx, text)
    if HD.view_state(view) == "ready":
        count = len(RX.face_loops(RX.view_loops(view)))
        missing = [n for n in names if int(n[4:]) >= count]
        if missing:
            have = "has no closed outline to hatch" if not count else "has only Face0" if count == 1 else \
                "has %d faces (Face0 to Face%d)" % (count, count - 1)
            raise HD._fail("%s: view %s %s; %s cannot be hatched" % (OP_HATCH, view.Name, have, ", ".join(missing)))
    return names


NOTES_HANDLERS = {
    OP_ANNOTATE: annotate,
    OP_HATCH: hatch,
}
