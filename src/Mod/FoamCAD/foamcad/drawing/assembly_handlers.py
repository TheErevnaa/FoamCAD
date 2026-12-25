# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q12 / CR-16: assembly drawings on stock TechDraw objects, through the facade.

Operations (all mutate only drawing objects; the model is never edited):

- ``DRAWING.VIEW.SECTION``  a ``TechDraw::DrawViewSection`` cut out of a base view (axis, side, offset);
- ``DRAWING.VIEW.DETAIL``   a ``TechDraw::DrawViewDetail`` magnifying a circle of a base view;
- ``DRAWING.BOM``           a bill-of-materials table (``Spreadsheet::Sheet`` + ``TechDraw::DrawViewSpreadsheet``)
                            counted from the assembly's occurrences, one row per part with its quantity;
- ``DRAWING.BALLOON``       a ``TechDraw::DrawViewBalloon`` tied to a BOM item through its *part*;
- ``DRAWING.EXPORT.DXF``    the sheet as an R12 DXF (lines, hidden lines and text including the BOM).

Associativity: ``refresh_assembly_objects`` (run by ``handlers.refresh_document``, so by the recompute observer
and DRAWING.REFRESH) re-derives, in this order, the drawn members of every assembly view (a configuration that
hides a part removes it from the drawing), the BOM rows (an occurrence added, deleted or hidden changes a
quantity) and every balloon (it shows its part's current item number; a part that left the BOM flags the
balloon ``dangling`` -- it is never re-pointed at another part).
"""

from __future__ import annotations

import json
import math
import os
import re

from . import bom as BOM
from . import dxf as DXF
from . import model as M
from . import model_ext as X
from . import handlers as HD
from . import kept_lines as KL
from . import layout as LY
from . import view_place as VP

OP_SECTION = "DRAWING.VIEW.SECTION"
OP_DETAIL = "DRAWING.VIEW.DETAIL"
OP_BOM = "DRAWING.BOM"
OP_BALLOON = "DRAWING.BALLOON"
OP_BALLOON_AUTO = "DRAWING.BALLOON.AUTO"
OP_DXF = "DRAWING.EXPORT.DXF"

SECTION = "TechDraw::DrawViewSection"
DETAIL = "TechDraw::DrawViewDetail"
SPREADSHEET_VIEW = "TechDraw::DrawViewSpreadsheet"
BALLOON = "TechDraw::DrawViewBalloon"
SHEET = "Spreadsheet::Sheet"
BALLOON_RADIUS_MM = 4.0
SHEET_EDGE_MM = 10.0


# ------------------------------------------------------------------ assemblies


def _assembly(ctx, name):
    from ..cad import assembly_export as AE  # noqa: PLC0415

    obj = HD._h()._object(ctx, str(name))
    if not AE.is_assembly(obj):
        raise HD._fail("%s: %s is not an Assembly (it is %s); give the assembly object"
                       % (ctx.command.command_id, obj.Name, obj.TypeId))
    return obj


def hidden_names(assembly):
    """Occurrence names the assembly's active configuration hides (empty without one)."""
    from ..cad import assembly_configs as C  # noqa: PLC0415

    data = C.stored(assembly)
    row = C._find(data, data.get("active")) if data.get("active") else None
    return set(row.get("hidden", ())) if row else set()


def drawn_members(assembly):
    """The occurrences a view of the assembly draws: its members minus the suppressed ones and those its active
    configuration hides."""
    from ..cad import assembly_export as AE  # noqa: PLC0415
    from ..cad.assembly_scale import is_suppressed  # noqa: PLC0415

    hidden = hidden_names(assembly)
    out = []
    for child in AE._members(assembly):
        if child.Name in hidden or is_suppressed(child):
            continue
        # BUG-2797: a member with nothing to draw (an empty sub-assembly has no Shape at all) is left out, not
        # passed on to be refused as "has no geometry to draw"
        shape = getattr(child, "Shape", None)
        if shape is None or shape.isNull() or not shape.Edges:
            continue
        out.append(child)
    return out


def bom_for(assembly):
    """BOM rows of the assembly under its active configuration."""
    from ..cad import assembly_export as AE  # noqa: PLC0415

    try:
        manifest = AE.assembly_manifest(assembly, missing=[])  # F-6-6: one missing file does not empty the table
    except ValueError:  # "no parts to export": an empty assembly has an empty BOM
        return []
    return BOM.bom_rows(manifest, hidden_names(assembly))


def _tracked(obj, role):
    return "FcRole" in obj.PropertiesList and obj.FcRole == role


def _bom_views(doc):
    return [o for o in doc.Objects if o.TypeId == SPREADSHEET_VIEW and _tracked(o, "bom")]


def _balloons(doc):
    return [o for o in doc.Objects if o.TypeId == BALLOON and _tracked(o, "balloon")]


def _assembly_views(doc):
    return [o for o in doc.Objects if o.isDerivedFrom(HD.VIEW) and "FcAssembly" in o.PropertiesList and o.FcAssembly]


# ------------------------------------------------------------------ sheet geometry


def _edges_box(view):
    box = None
    for edge in view.getVisibleEdges():
        part = edge.BoundBox
        if box is None:
            box = [part.XMin, part.YMin, part.XMax, part.YMax]
        else:
            box = [min(box[0], part.XMin), min(box[1], part.YMin), max(box[2], part.XMax), max(box[3], part.YMax)]
    return box


def _extent(view):
    """(width, height) mm on the sheet of a view's visible geometry (TechDraw's edges are already scaled, BUG-890).

    BUG-4262: a view TechDraw is still drawing on its own thread (GUI process) has no edges, or old ones, yet; its
    sources' box projected along the view direction at the view scale stands in (an upper bound for a section or a
    broken view), so layout never waits for the drawing."""
    if HD.view_state(view) == "pending":
        sources = [o for o in (getattr(view, "Source", None) or ()) if getattr(o, "Shape", None) is not None]
        if not sources:
            return (0.0, 0.0)
        scale = HD._num(view.Scale)
        w, h, _d = M.projected_extent(HD._union_box(sources), HD._vec(view.Direction), HD._vec(view.XDirection))
        return (w * scale, h * scale)
    box = _edges_box(view)
    return (box[2] - box[0], box[3] - box[1]) if box else (0.0, 0.0)


def _bom_size(view):
    """(width, height) mm of a BOM table as TechDraw draws it: the data sheet's own column widths and row heights."""
    data = getattr(view, "Source", None)
    try:
        last = int(str(view.CellEnd)[1:])
        columns = [data.getColumnWidth(c) for c in BOM.CELL_COLUMNS]
        rows = [data.getRowHeight(str(n)) for n in range(1, last + 1)]
        return LY.table_size(columns, rows)
    except Exception:  # noqa: BLE001 - no data sheet: the fallback rendition's size
        rows = BOM.rows_from_json(getattr(view, "FcBomRows", ""))
        widths, height = BOM.table_layout(rows)
        return sum(widths), height * (len(rows) + 2)


def _rect(view):
    if view.TypeId == SPREADSHEET_VIEW and getattr(view, "FcRole", "") == "revision_table":
        rows = json.loads(view.FcRevRows or "[]")
        widths, height = X.revision_layout(rows)
        w, h = sum(widths), height * (len(rows) + 1)
    elif view.TypeId == SPREADSHEET_VIEW:
        w, h = _bom_size(view)
    elif view.TypeId == DETAIL:  # the magnified circle, not the clipped geometry inside it
        w = h = 2.0 * HD._num(view.Radius) * HD._num(view.Scale)
    else:
        w, h = _extent(view)
    cx, cy = HD._num(view.X), HD._num(view.Y)
    return (cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)


def _balloon_rect(item):
    """Where a balloon's bubble sits on the sheet: its X/Y are in its source view's units, from that view's origin."""
    view = item.SourceView
    if view is None:
        return None
    scale = HD._num(view.Scale)
    return LY.around((HD._num(view.X) + HD._num(item.X) * scale, HD._num(view.Y) + HD._num(item.Y) * scale),
                     (LY.BALLOON_MM, LY.BALLOON_MM))


def _parked_rect(dim):
    """The label rectangle of a flagged (dangling / review) dimension that was moved to free paper."""
    view = next((ref[0] for ref in dim.References2D), None)
    if view is None or not getattr(dim, "FcLabelPos", ""):
        return None
    text = "DANGLING" if getattr(dim, "FcStatus", "") == M.STATUS_DANGLING else "REVIEW"
    return LY.around((HD._num(view.X) + HD._num(dim.X), HD._num(view.Y) + HD._num(dim.Y)), LY.label_size(text))


def title_block_rect(page):
    """M7 D-B075-3/4: the template's title block (its frame and editable fields), sheet mm with Y up, else None.

    Read from the template SVG: the ``title_block_frame`` rectangle and the editable texts, whose labels sit up to
    6 mm above their values."""
    from . import render_ext as RE  # noqa: PLC0415

    try:
        path = RE.template_file(page)
        height = HD._sheet_size(page)[1]
        with open(path, encoding="utf-8") as handle:
            svg = handle.read()
    except Exception:  # noqa: BLE001 - no template file: nothing to keep clear
        return None
    def attrs(tag):
        return dict(re.findall(r'([\w:-]+)="([^"]*)"', tag))
    boxes = []
    for tag in re.findall(r"<rect\b[^>]*>", svg):
        a = attrs(tag)
        if a.get("id") == "title_block_frame":
            x, y, w, h = (float(a[k]) for k in ("x", "y", "width", "height"))
            boxes.append((x, y, x + w, y + h))
    for tag in re.findall(r"<text\b[^>]*>", svg):  # the fields and their labels
        a = attrs(tag)
        if "freecad:editable" not in a and not a.get("id", "").endswith("_label"):
            continue
        try:
            x, y = float(a["x"]), float(a["y"])
        except (KeyError, ValueError):
            continue
        boxes.append((x - 1.0, y - 4.0, x + 1.0, y + 1.0))
    for tag in re.findall(r"<circle\b[^>]*>", svg):  # the projection-method symbol above the frame
        a = attrs(tag)
        if "angle" not in a.get("id", ""):
            continue
        try:
            x, y, r = float(a["cx"]), float(a["cy"]), float(a["r"])
        except (KeyError, ValueError):
            continue
        boxes.append((x - r, y - r - 1.0, x + r, y + r))
    if not boxes:
        return None
    x0, top, x1, bottom = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes),
                           max(b[3] for b in boxes))
    return (x0, height - bottom, x1, height - top)


def page_rects(page, skip=()):
    """Rectangles of everything FoamCAD places on ``page`` (views, tables, balloons, parked flags), sheet mm."""
    out = []
    for item in page.Views:
        if item.Name in skip:
            continue
        try:
            if item.TypeId == BALLOON:
                rect = _balloon_rect(item)
            elif item.isDerivedFrom(HD.DIMENSION):
                rect = _parked_rect(item)
            elif item.isDerivedFrom(HD.VIEW) or item.TypeId == SPREADSHEET_VIEW:
                rect = _rect(item)
            else:
                rect = None
        except Exception:  # noqa: BLE001 - an item that cannot be measured is not an obstacle
            rect = None
        if rect is not None:
            out.append(rect)
    return out


def _overlaps(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _free(page, rect, step, skip=()):
    """Shift ``rect`` along ``step`` (dx, dy) until it clears every other view on the page."""
    others = [_rect(v) for v in page.Views if (v.isDerivedFrom(HD.VIEW) or v.TypeId == SPREADSHEET_VIEW)
              and v.Name not in skip]
    for _ in range(12):
        hit = next((o for o in others if _overlaps(rect, o)), None)
        if hit is None:
            break
        rect = (rect[0] + step[0] * (hit[2] - hit[0]) / 2.0 + step[0] * (rect[2] - rect[0]) / 2.0 + step[0] * 4,
                rect[1] + step[1] * (hit[3] - hit[1]) / 2.0 + step[1] * (rect[3] - rect[1]) / 2.0 + step[1] * 4,
                rect[2] + step[0] * (hit[2] - hit[0]) / 2.0 + step[0] * (rect[2] - rect[0]) / 2.0 + step[0] * 4,
                rect[3] + step[1] * (hit[3] - hit[1]) / 2.0 + step[1] * (rect[3] - rect[1]) / 2.0 + step[1] * 4)
    return rect


def _centre(rect):
    return (rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0


def _letter(doc, type_ids, prop, first="A"):
    used = {getattr(o, prop, "") for o in doc.Objects if o.TypeId in type_ids}
    code = ord(first)
    while chr(code) in used:
        code += 1
    return chr(code)


def _inherit(view, base):
    """A view of an assembly view follows the same assembly."""
    if "FcAssembly" in base.PropertiesList and base.FcAssembly:
        HD._set_prop(view, "FcAssembly", base.FcAssembly)


# ------------------------------------------------------------------ section and detail views


def on_paper(rect, sheet, obstacles):
    """BUG-3641: ``(rect, moved)``: a view placed past the paper goes to the nearest free place, if there is one (pure)."""
    if LY.inside(rect, sheet):  # BUG-4214: inside the frame, not only the paper (a section crossed the frame line)
        return rect, False
    size = (rect[2] - rect[0], rect[3] - rect[1])
    spot = LY.free_slot(sheet, size, LY.centre_of(rect), obstacles)
    return (rect, False) if spot is None else (LY.around(spot, size), True)


def letter_section(doc, view) -> str:
    """Give a new section, of any kind, the next free letter and its caption (BUG-4854: a stepped section counted
    its own letters, so a sheet got two A-A, and had no caption)."""
    letter = _letter(doc, (SECTION, "TechDraw::DrawComplexSection"), "SectionSymbol")
    view.SectionSymbol = letter
    if "Caption" in getattr(view, "PropertiesList", ()):
        # BUG-4214: the view's label shows only while selected; the caption prints "SECTION A-A" on the sheet.
        view.Caption = "SECTION %s-%s" % (letter, letter)
    return letter


def view_title(view) -> str:
    """BUG-4893: "SECTION A-A" or "DETAIL B", with the scale where it is not the base view's."""
    detail = view.TypeId == DETAIL
    title = "DETAIL %s" % view.Reference if detail else "SECTION %s-%s" % (view.SectionSymbol, view.SectionSymbol)
    scale = HD._num(view.Scale)
    same = view.BaseView is not None and abs(scale - HD._num(view.BaseView.Scale)) < 1e-9
    return title if same else "%s  (%s)" % (title, M.scale_text(scale))


def retitle(view) -> None:
    """Keep the title FoamCAD gave a section or detail true to its letter and scale; a title the user wrote stays."""
    title = view.Caption.removesuffix(VP.FLAG)
    if re.fullmatch(r"(SECTION|DETAIL) \S+(  \(\S+\))?", title) and title != view_title(view):
        view.Caption = view_title(view) + view.Caption[len(title):]


def settle_section(ctx, page, base, view, rect):
    """Put a section view at ``rect`` or the nearest free paper, smaller when it does not fit; (width, height)."""
    H = HD._h()
    scale, width, height = HD._num(view.Scale), rect[2] - rect[0], rect[3] - rect[1]
    sheet = HD._sheet_size(page)
    obstacles = page_rects(page, skip=(view.Name,))
    rect, moved = on_paper(rect, sheet, obstacles)
    if not LY.inside(rect, sheet):
        # BUG-4236: no free place at the base view's scale (an M7 shaft section hung off the sheet): the largest
        # standard scale that fits, as a detail does (D35); the section's label shows its own scale
        want = LY.centre_of(rect)
        reduced, spot = BOM.section_fit(scale, (width, height),
                                        lambda size: LY.free_slot(sheet, size, want, obstacles))
        if spot is not None:
            ratio = reduced / scale
            view.Scale = reduced
            HD.follow_scale(view, base)
            H._recompute(ctx, view)
            rect, moved = LY.around(spot, (width * ratio, height * ratio)), False
            ctx.warnings.append("%s: section scale reduced from %s to %s, the largest standard scale that fits a free "
                                "place on the sheet" % (OP_SECTION, M.scale_text(scale), M.scale_text(reduced)))
            width, height = width * ratio, height * ratio
            retitle(view)
    view.X, view.Y = _centre(rect)
    if moved:
        ctx.warnings.append("%s: there is no room beside %s, so the section view is on the nearest free paper"
                            % (OP_SECTION, base.Name))
    if not LY.inside(rect, sheet):
        ctx.warnings.append("%s: the section view runs past the frame of the %g x %g mm sheet; use a smaller scale or "
                            "a larger sheet"
                            % (OP_SECTION, sheet[0], sheet[1]))
    return width, height


def section_view(ctx) -> None:
    """DRAWING.VIEW.SECTION: cut a base view's sources with an axis-aligned plane."""
    import FoamApp  # noqa: PLC0415

    H = HD._h()
    HD._td()
    params = ctx.command.params
    kind = params.get("kind", "planar")
    if kind != "planar":
        from . import views_ext as VE  # noqa: PLC0415 - views_ext imports this module's helpers lazily

        if kind not in X.SECTION_KINDS:
            raise HD._fail("%s: unknown section kind %r; choose one of %s" % (OP_SECTION, kind, ", ".join(X.SECTION_KINDS)))
        return VE.complex_section(ctx, kind)
    doc = H._doc(ctx)
    base = HD._typed(ctx, H._require(ctx, "base"), HD.VIEW, "a drawing view")
    page = base.findParentPage()
    if page is None:
        raise HD._fail("%s: view %s is not on a sheet" % (OP_SECTION, base.Name))
    KL.refuse(ctx, KL.sources(base))
    try:
        normal = BOM.section_normal(params.get("axis", "x"), params.get("side", "+"))
        sources = list(base.Source)
        box = HD._union_box(sources)
        offset = HD._mm(ctx, params["offset"], "offset") if params.get("offset") is not None else None
        origin = BOM.section_origin(box, params.get("axis", "x"), offset)
        base_vec, base_x = HD._vec(base.Direction), HD._vec(base.XDirection)
        direction, xdirection = BOM.section_frame(base_vec, base_x, normal)
        which = BOM.section_neighbour(base_vec, base_x, normal)
    except M.DrawingError as exc:
        raise HD._fail("%s: %s" % (OP_SECTION, exc)) from None
    scale = HD._num(base.Scale)
    view = doc.addObject(SECTION, params.get("name", "Section"))
    page.addView(view)
    view.BaseView = base
    view.Source = sources
    view.SectionNormal = FoamApp.Vector(*normal)
    view.SectionOrigin = FoamApp.Vector(*origin)
    view.Direction = FoamApp.Vector(*direction)
    view.XDirection = FoamApp.Vector(*xdirection)
    view.ScaleType = "Custom"
    view.Scale = scale
    view.HardHidden = bool(base.HardHidden)
    letter = letter_section(doc, view)
    HD._set_prop(view, "FcRole", "section")
    HD._set_prop(view, "FcBase", base.Name)
    HD._set_prop(view, "FcAxis", params.get("axis", "x"))
    HD._set_prop(view, "FcSide", params.get("side", "+"))
    HD._set_prop(view, "FcOffset", "%g" % origin["xyz".index(params.get("axis", "x"))])
    VP.mark(view)
    HD.follow_scale(view, base)
    _inherit(view, base)
    H._recompute(ctx, view)
    HD._check_view(ctx, view)
    width, height = _extent(view)
    b_w, b_h = _extent(base)
    gap = HD._mm(ctx, params["gap"], "gap") if params.get("gap") is not None else M.VIEW_GAP_MM
    dx, dy = M.neighbour_offset(HD._projection(page), which or "right", (b_w, b_h), (width, height), gap)
    rect = (HD._num(base.X) + dx - width / 2.0, HD._num(base.Y) + dy - height / 2.0,
            HD._num(base.X) + dx + width / 2.0, HD._num(base.Y) + dy + height / 2.0)
    rect = _free(page, rect, (1.0 if dx >= 0 else -1.0, 0.0) if abs(dx) >= abs(dy) else (0.0, 1.0 if dy >= 0 else -1.0),
                 skip=(view.Name,))
    width, height = settle_section(ctx, page, base, view, rect)
    HD._record(ctx, view)
    ctx.artifacts.append(HD._artifact("drawing_view", {
        "view": view.Name, "sheet": page.Name, "role": "section", "base": base.Name, "symbol": letter,
        "axis": params.get("axis", "x"), "side": params.get("side", "+"), "offset_mm": origin["xyz".index(params.get("axis", "x"))],
        "scale": HD._num(view.Scale), "x_mm": HD._num(view.X), "y_mm": HD._num(view.Y), "width_mm": width,
        "height_mm": height, "edges": HD.edge_count(view)}))


def detail_point(at, to_mm) -> tuple:
    """BUG-3849: the detail's model point in mm; a plain number is a coordinate in the document unit (mm), a
    Quantity goes through *to_mm*."""
    return tuple(float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else to_mm(v) for v in at)


def detail_view(ctx) -> None:
    """DRAWING.VIEW.DETAIL: a magnified circle of a base view."""
    import FoamApp  # noqa: PLC0415

    from . import dims_ext as DX  # noqa: PLC0415

    H = HD._h()
    HD._td()
    params = ctx.command.params
    doc = H._doc(ctx)
    base = HD._typed(ctx, H._require(ctx, "base"), HD.VIEW, "a drawing view")
    page = base.findParentPage()
    if page is None:
        raise HD._fail("%s: view %s is not on a sheet" % (OP_DETAIL, base.Name))
    at = H._require(ctx, "at")
    if not isinstance(at, (list, tuple)) or len(at) != 3:
        raise HD._fail("%s: at must be a model point [x, y, z]" % OP_DETAIL)
    point = detail_point(at, lambda v: HD._mm(ctx, v, "at"))
    radius = HD._mm(ctx, H._require(ctx, "radius"), "radius")
    KL.refuse(ctx, KL.sources(base))
    sources = list(base.Source)
    try:
        spec = BOM.detail_spec(HD._num(base.Scale), radius, params.get("magnification"))
        u, v = DX.anchor_at(base, BOM.view_local(HD._union_box(sources), HD._vec(base.Direction), HD._vec(base.XDirection),
                                                 point))
    except M.DrawingError as exc:
        raise HD._fail("%s: %s" % (OP_DETAIL, exc)) from None
    view = doc.addObject(DETAIL, params.get("name", "Detail"))
    page.addView(view)
    view.BaseView = base
    view.Source = sources
    view.Direction, view.XDirection = base.Direction, base.XDirection  # BUG-4880: it is drawn along these
    view.AnchorPoint = FoamApp.Vector(u, v, 0)
    view.Radius = radius
    sheet = HD._sheet_size(page)
    requested = spec["scale"]
    at = HD._sheet_xy(ctx)
    if at is not None:
        cx, cy = at
    else:
        # BUG-1822: beside the base view, on free paper inside the margins, not in the far corner
        # BUG-3640 (owner D35): a detail too large for any free place drops to the largest standard scale that fits
        base_rect = _rect(base)
        obstacles = page_rects(page, skip=(view.Name,))

        def place(size):
            want = (base_rect[2] + LY.GAP_MM + size / 2.0, (base_rect[1] + base_rect[3]) / 2.0)
            return LY.free_slot(sheet, (size, size), want, obstacles)

        scale, spot = BOM.detail_fit(requested, HD._num(base.Scale), radius, place)
        if spot is None:
            size = 2.0 * radius * requested
            ctx.warnings.append("%s: no free place for the %g mm detail circle inside the %g mm margin of the %g x %g mm "
                                "sheet; it is at the top right corner, move it or use a larger sheet"
                                % (OP_DETAIL, size, LY.MARGIN_MM, sheet[0], sheet[1]))
            spot = LY.centre_of((sheet[0] - SHEET_EDGE_MM - size, sheet[1] - SHEET_EDGE_MM - size,
                                 sheet[0] - SHEET_EDGE_MM, sheet[1] - SHEET_EDGE_MM))
        spec = dict(spec, scale=scale)
        cx, cy = spot
    size = 2.0 * radius * spec["scale"]
    view.ScaleType = "Custom"
    view.Scale = spec["scale"]
    view.HardHidden = bool(base.HardHidden)
    letter = _letter(doc, (DETAIL,), "Reference", "B")
    if "Reference" in view.PropertiesList:
        view.Reference = letter
        view.Caption = view_title(view)  # BUG-4893: only the printed sheet had a title
    HD._set_prop(view, "FcRole", "detail")
    HD._set_prop(view, "FcBase", base.Name)
    HD._set_prop(view, "FcAnchor", "%g,%g" % (u, v))
    HD._set_prop(view, "FcAnchorModel", json.dumps(point))
    HD._set_prop(view, "FcRadius", "%g" % radius)
    VP.mark(view)
    HD.follow_scale(view, base)
    _inherit(view, base)
    H._recompute(ctx, view)
    HD._check_view(ctx, view)
    view.X, view.Y = cx, cy
    if not (size / 2.0 <= cx <= sheet[0] - size / 2.0 and size / 2.0 <= cy <= sheet[1] - size / 2.0):
        ctx.warnings.append("%s: the detail view runs off the %g x %g mm sheet" % (OP_DETAIL, sheet[0], sheet[1]))
    reduced = abs(spec["scale"] - requested) > 1e-9
    if reduced:  # last, so it is the warning the status line shows
        ctx.warnings.append("%s: %s" % (OP_DETAIL, BOM.detail_reduced_text(requested, spec["scale"])))
    HD._record(ctx, view)
    ctx.artifacts.append(HD._artifact("drawing_view", {
        "view": view.Name, "sheet": page.Name, "role": "detail", "base": base.Name, "reference": letter,
        "scale": spec["scale"], "scale_text": M.scale_text(spec["scale"]), "radius_mm": radius,
        "x_mm": cx, "y_mm": cy, "edges": HD.edge_count(view),
        **({"requested_scale": requested} if reduced else {})}))


# ------------------------------------------------------------------ bill of materials


def _write_table(sheet, rows, previous_range=None):
    cells = BOM.table_cells(rows)
    if previous_range:  # a shrinking table must not leave old rows behind
        old_end = int(previous_range[1:])
        for number in range(1, old_end + 1):
            for col in BOM.CELL_COLUMNS:
                addr = "%s%d" % (col, number)
                if addr not in cells:
                    try:
                        sheet.clear(addr)
                    except Exception:  # noqa: BLE001 - an empty cell has nothing to clear
                        pass
    for addr, text in cells.items():
        if sheet.getContents(addr) != text:
            sheet.set(addr, text)
    _size_table(sheet, rows)


def _size_table(sheet, rows):
    """BUG-1822: give the data sheet explicit column widths and row heights.

    TechDraw draws a spreadsheet view cell for cell at the sheet's own sizes (100 x 30 units by default, 132 mm wide for
    five columns), so a table placed from the fallback rendition's size ran off the paper.  Sizing the sheet to the
    text makes the table's real size known (``_bom_size`` reads it back) and the PDF and DXF tables the same size.
    """
    widths, row_mm = BOM.table_layout(rows)
    for col, width in zip(BOM.CELL_COLUMNS, widths):
        if sheet.getColumnWidth(col) != LY.column_px(width):
            sheet.setColumnWidth(col, LY.column_px(width))
    for number in range(1, len(rows) + 3):
        if sheet.getRowHeight(str(number)) != LY.column_px(row_mm):
            sheet.setRowHeight(str(number), LY.column_px(row_mm))


def _store_rows(view, rows, status=M.STATUS_OK, reason=""):
    HD._set_prop(view, "FcBomRows", BOM.rows_to_json(rows))
    HD._set_prop(view, "FcBomTotal", str(BOM.total_quantity(rows)))
    HD._set_prop(view, "FcStatus", status)
    HD._set_prop(view, "FcReason", reason)


def bom_table(ctx) -> None:
    """DRAWING.BOM: the bill of materials of an assembly as a table on the sheet."""
    H = HD._h()
    HD._td()
    params = ctx.command.params
    doc = H._doc(ctx)
    page = HD._typed(ctx, H._require(ctx, "sheet"), HD.PAGE, "a drawing sheet")
    assembly = _assembly(ctx, H._require(ctx, "assembly"))
    rows = bom_for(assembly)
    if not rows:
        raise HD._fail("%s: assembly %s has no parts to list (no leaf occurrences, or the active configuration hides "
                       "all of them)" % (OP_BOM, assembly.Name))
    name = params.get("name", "BOM")
    data = doc.addObject(SHEET, "%sData" % name)
    data.Label = "%s data" % name
    _write_table(data, rows)
    doc.recompute()
    view = doc.addObject(SPREADSHEET_VIEW, name)
    page.addView(view)
    view.Source = data
    start, end = BOM.table_range(rows)
    view.CellStart, view.CellEnd = start, end
    HD._set_prop(view, "FcRole", "bom")
    HD._set_prop(view, "FcAssembly", assembly.Name)
    HD._set_prop(view, "FcData", data.Name)
    _store_rows(view, rows)
    sheet = HD._sheet_size(page)
    w, h = _bom_size(view)
    at = HD._sheet_xy(ctx)
    if at is not None:
        cx, cy = at
    else:
        # BUG-1822: bottom right corner, the table's real size inside the margins, clear of the views
        # M7 D-B075-3: above the title block, which it covered, else beside it on the bottom edge
        block = title_block_rect(page)
        obstacles = page_rects(page, skip=(view.Name,)) + ([block] if block else [])
        want = (sheet[0] - LY.MARGIN_MM - w / 2.0, (block[3] + LY.GAP_MM if block else LY.MARGIN_MM) + h / 2.0)
        spot = LY.free_slot(sheet, (w, h), want, obstacles)
        beside = (block[0] - LY.GAP_MM - w / 2.0, LY.MARGIN_MM + h / 2.0) if block else None
        if spot is not None and beside is not None and math.dist(spot, want) > 4.0:
            near = LY.free_slot(sheet, (w, h), beside, obstacles)
            if near is not None and math.dist(near, beside) <= 4.0:
                spot = near
        if spot is None:
            ctx.warnings.append("%s: no free place for the %.0f x %.0f mm table inside the %g mm margin of the %g x %g mm "
                                "sheet; it is at the bottom right corner, move it or use a larger sheet"
                                % (OP_BOM, w, h, LY.MARGIN_MM, sheet[0], sheet[1]))
            spot = want
        cx, cy = spot
    view.X, view.Y = cx, cy
    H._recompute(ctx, view)
    if "Invalid" in (view.State or ()):
        raise HD._fail("%s: the table failed to recompute (%s)" % (OP_BOM, view.State))
    HD._record(ctx, data)
    HD._record(ctx, view)
    ctx.artifacts.append(HD._artifact("drawing_bom", {
        "view": view.Name, "sheet": page.Name, "assembly": assembly.Name, "data": data.Name, "rows": rows,
        "total": BOM.total_quantity(rows), "x_mm": cx, "y_mm": cy, "status": M.STATUS_OK}))


def _keep_inside(view):
    """BUG-1822: a table that grew with a new row is moved back inside the sheet margins (it is centred on X, Y)."""
    page = view.findParentPage()
    if page is None:
        return
    sheet = HD._sheet_size(page)
    rect = _rect(view)
    dx = max(LY.MARGIN_MM - rect[0], 0.0) - max(rect[2] - (sheet[0] - LY.MARGIN_MM), 0.0)
    dy = max(LY.MARGIN_MM - rect[1], 0.0) - max(rect[3] - (sheet[1] - LY.MARGIN_MM), 0.0)
    if dx or dy:
        view.X, view.Y = HD._num(view.X) + dx, HD._num(view.Y) + dy


def refresh_bom(doc, view):
    """Re-derive one BOM table from its assembly; returns a status dict (``changed`` says if it was edited)."""
    assembly = doc.getObject(view.FcAssembly)
    old_rows = BOM.rows_from_json(view.FcBomRows)
    if assembly is None:
        changed = view.FcStatus != M.STATUS_DANGLING
        _store_rows(view, old_rows, M.STATUS_DANGLING, "assembly %s no longer exists; the table keeps its last rows"
                    % view.FcAssembly)
        return {"view": view.Name, "status": M.STATUS_DANGLING, "reason": view.FcReason, "rows": old_rows,
                "total": BOM.total_quantity(old_rows), "changed": changed}
    rows = bom_for(assembly)
    changed = rows != old_rows or view.FcStatus != M.STATUS_OK
    if changed:
        data = doc.getObject(view.FcData)
        if data is not None:
            _write_table(data, rows, BOM.table_range(old_rows)[1] if old_rows else None)
            data.recompute()
        start, end = BOM.table_range(rows)
        if (view.CellStart, view.CellEnd) != (start, end):
            view.CellStart, view.CellEnd = start, end
        _store_rows(view, rows)
        try:
            view.recompute()
        except Exception:  # noqa: BLE001 - the next document recompute settles it
            pass
        _keep_inside(view)
    return {"view": view.Name, "status": M.STATUS_OK, "reason": "", "rows": rows,
            "total": BOM.total_quantity(rows), "changed": changed}


# ------------------------------------------------------------------ balloons


def _part_object(doc, name):
    """The source part named ``name`` (Name, then Label)."""
    obj = doc.getObject(str(name))
    if obj is not None:
        return obj
    return next((o for o in doc.Objects if o.Label == str(name) and hasattr(o, "Shape")), None)


def _occurrence_centre(view, part_name):
    """Model-space centre of the first occurrence of ``part_name`` drawn in ``view``, or None.

    BUG-2797: a part inside a drawn sub-assembly is found too, its box taken through the sub-assembly's placement
    chain (the frame the view draws it in)."""
    from ..cad import assembly_export as AE  # noqa: PLC0415
    from ..cad.assembly_scale import is_suppressed  # noqa: PLC0415

    def centre(box):
        return ((box.XMin + box.XMax) / 2.0, (box.YMin + box.YMax) / 2.0, (box.ZMin + box.ZMax) / 2.0)

    def inside(top, owner, path):
        for child in AE._members(owner):
            if is_suppressed(child):
                continue
            source = AE.exact_source(child, getattr(child, "LinkedObject", None) or child)
            subpath = path + child.Name + "."
            if BOM.is_part(source, part_name):
                import Part  # noqa: PLC0415

                shape = Part.getShape(top, subpath)
                if not shape.isNull():
                    return centre(shape.BoundBox)
            if AE.is_assembly(child):
                found = inside(top, child, subpath)
                if found is not None:
                    return found
        return None

    for obj in KL.sources(view):
        source = AE.exact_source(obj, getattr(obj, "LinkedObject", None) or obj)
        if BOM.is_part(source, part_name):
            return centre(obj.Shape.BoundBox)
    for obj in KL.sources(view):
        if AE.is_assembly(obj):
            found = inside(obj, obj, "")
            if found is not None:
                return found
    return None


def _tip(view, part_name):
    centre = _occurrence_centre(view, part_name)
    if centre is None:
        return None
    from . import dims_ext as DX  # noqa: PLC0415

    return DX.view_point(view, centre)  # BUG-4880: also in a detail or broken view


def balloon(ctx) -> None:
    """DRAWING.BALLOON: a balloon on a part in a view, showing that part's BOM item number."""
    H = HD._h()
    HD._td()
    params = ctx.command.params
    doc = H._doc(ctx)
    view = HD._typed(ctx, H._require(ctx, "view"), HD.VIEW, "a drawing view")
    table = HD._typed(ctx, H._require(ctx, "bom"), SPREADSHEET_VIEW, "a BOM table")
    if not _tracked(table, "bom"):
        raise HD._fail("%s: %s is not a FoamCAD BOM table (create it with DRAWING.BOM)" % (OP_BALLOON, table.Name))
    page = view.findParentPage()
    rows = BOM.rows_from_json(table.FcBomRows)
    if params.get("item") is not None:
        row = next((r for r in rows if r["item"] == int(params["item"])), None)
        if row is None:
            raise HD._fail("%s: %s has no item %s (items 1 to %d)" % (OP_BALLOON, table.Name, params["item"], len(rows)))
        part_name = row["source_object"]
    else:
        part = _part_object(doc, H._require(ctx, "part"))
        part_name = part.Name if part is not None else str(params["part"])
        row = next((r for r in rows if r["source_object"] == part_name), None)
        if row is None:
            raise HD._fail("%s: part %s is not in the BOM table %s (its parts: %s)"
                           % (OP_BALLOON, part_name, table.Name, ", ".join(r["source_object"] for r in rows)))
    tip = _tip(view, part_name)
    if tip is None:
        raise HD._fail("%s: part %s is not drawn in view %s; pick a view that shows it" % (OP_BALLOON, part_name, view.Name))
    _add_balloon(ctx, H, doc, page, view, table, row, part_name, tip, HD._sheet_xy(ctx), params.get("name", "Balloon"))


def _crop_window(view):
    from . import render_ext as RE  # noqa: PLC0415

    return RE._crop_box(view, HD._num)


def _spot_in(window, anchor, taken):
    """The place for a balloon inside a crop ``window``: at least 16 mm from the point it names and clear of the
    balloons there, as near to it as that allows; None when the window has none."""
    half, step = 6.5, 2.0  # the window draws a bubble of some 6 mm radius
    best = None
    for i in range(int((window[2] - window[0] - 2 * half) / step) + 1):
        for j in range(int((window[3] - window[1] - 2 * half) / step) + 1):
            spot = (window[0] + half + i * step, window[1] + half + j * step)
            far = math.dist(spot, anchor)
            if far < 16.0 or any(LY.overlaps(LY.around(spot, (2 * half, 2 * half)), t) for t in taken):
                continue
            if best is None or (far, spot) < best:
                best = (far, spot)
    return best and best[1]


def _add_balloon(ctx, H, doc, page, view, table, row, part_name, tip, at, name):
    """One balloon on ``part_name`` (its BOM ``row``) in ``view``; ``at`` the sheet point, or None for the free
    spot nearest the part."""
    scale = HD._num(view.Scale)
    from . import dims_ext as DX  # noqa: PLC0415 - dims_ext imports this package's handlers

    ox, oy = HD._view_origin(view)
    anchor = DX.sheet_point(view, *tip)
    if at is not None:
        bx, by = at
    else:
        # BUG-1822: the free spot nearest the part, outside every view, so the leader is short and nothing is covered
        sheet = HD._sheet_size(page)
        spot = window = _crop_window(view)
        if window is not None:  # BUG-4899: a crop cuts off all that lies outside it, the view's balloons too
            spot = _spot_in(window, anchor, [_balloon_rect(b) for b in _balloons(doc) if b.SourceView == view])
        spot = spot or LY.free_slot(sheet, (LY.BALLOON_MM, LY.BALLOON_MM), anchor, page_rects(page), gap=2.0)
        bx, by = spot if spot is not None else (anchor[0] + 12.0, anchor[1] + 12.0)
    item = doc.addObject(BALLOON, name)
    page.addView(item)
    item.SourceView = view
    item.Text = str(row["item"])
    item.OriginX, item.OriginY = tip[0], tip[1]
    # TechDraw reads a balloon's X, Y in its source view's units from the view origin (BUG-1822: they were sheet mm)
    item.X, item.Y = (bx - ox) / scale, (by - oy) / scale
    HD._set_prop(item, "FcRole", "balloon")
    HD._set_prop(item, "FcBom", table.Name)
    HD._set_prop(item, "FcPart", part_name)
    HD._set_prop(item, "FcStatus", M.STATUS_OK)
    HD._set_prop(item, "FcReason", "")
    HD._set_prop(item, "FcLabel", item.Label)
    H._recompute(ctx, item)
    HD._record(ctx, item)
    ctx.artifacts.append(HD._artifact("drawing_balloon", {
        "balloon": item.Name, "view": view.Name, "sheet": page.Name, "bom": table.Name, "part": part_name,
        "item": row["item"], "quantity": row["quantity"], "x_mm": bx, "y_mm": by, "status": M.STATUS_OK}))


def auto_balloon(ctx) -> None:
    """DRAWING.BALLOON.AUTO: one balloon per BOM part drawn in a view, all in one revision (PLAN-021 A5-25)."""
    H = HD._h()
    HD._td()
    params = ctx.command.params
    doc = H._doc(ctx)
    view = HD._typed(ctx, H._require(ctx, "view"), HD.VIEW, "a drawing view")
    page = view.findParentPage()
    assembly = str(getattr(view, "FcAssembly", "") or "")
    if params.get("bom") is not None:
        table = HD._typed(ctx, params["bom"], SPREADSHEET_VIEW, "a BOM table")
        if not _tracked(table, "bom"):
            raise HD._fail("%s: %s is not a FoamCAD BOM table (create it with DRAWING.BOM)" % (OP_BALLOON_AUTO, table.Name))
    else:
        tables = [(t.Name, t.FcAssembly, getattr(t.findParentPage(), "Name", "")) for t in _bom_views(doc)]
        name = BOM.bom_for_view(assembly, getattr(page, "Name", ""), tables)
        if name is None:
            raise HD._fail("%s: view %s has no BOM source (%s); draw an assembly and add its bill of materials with "
                           "DRAWING.BOM, or give bom" % (OP_BALLOON_AUTO, view.Name,
                                                         "assembly %s has no BOM table" % assembly if assembly
                                                         else "it does not draw an assembly"))
        table = doc.getObject(name)
    rows = BOM.rows_from_json(table.FcBomRows)
    tips = {r["source_object"]: _tip(view, r["source_object"]) for r in rows}
    ballooned = {b.FcPart for b in _balloons(doc) if getattr(b, "SourceView", None) == view}
    todo = BOM.auto_balloon_rows(rows, {k for k, v in tips.items() if v is not None}, ballooned)
    if not todo:
        raise HD._fail("%s: no part of %s is left to balloon in view %s (%s)"
                       % (OP_BALLOON_AUTO, table.Name, view.Name,
                          "every drawn part has a balloon" if ballooned else "none of its parts is drawn there"))
    for row in todo:
        _add_balloon(ctx, H, doc, page, view, table, row, row["source_object"], tips[row["source_object"]], None,
                     "Balloon")


def refresh_balloon(doc, item):
    """Re-derive one balloon from its BOM table: its part's item number, or dangling."""
    table = doc.getObject(item.FcBom)
    rows = BOM.rows_from_json(table.FcBomRows) if table is not None else []
    if table is None:
        state = {"status": M.STATUS_DANGLING, "item": None, "quantity": 0,
                 "reason": "BOM table %s no longer exists" % item.FcBom}
    else:
        state = BOM.balloon_state(rows, item.FcPart)
    changed = False
    if state["status"] == M.STATUS_OK:
        text = str(state["item"])
        if item.Text != text:
            item.Text = text
            changed = True
        if item.FcStatus != M.STATUS_OK:
            item.Label = item.FcLabel or item.Label
            HD._set_prop(item, "FcStatus", M.STATUS_OK)
            HD._set_prop(item, "FcReason", "")
            changed = True
        view = item.SourceView
        tip = _tip(view, item.FcPart) if view is not None else None
        if tip is not None and (abs(HD._num(item.OriginX) - tip[0]) > 1e-9 or abs(HD._num(item.OriginY) - tip[1]) > 1e-9):
            item.OriginX, item.OriginY = tip[0], tip[1]
            changed = True
    else:
        label = "%s [dangling]" % item.FcLabel
        if item.FcStatus != M.STATUS_DANGLING:
            HD._set_prop(item, "FcLabel", item.Label)
            label = "%s [dangling]" % item.FcLabel
            HD._set_prop(item, "FcStatus", M.STATUS_DANGLING)
            changed = True
        if item.Text != "?":
            item.Text = "?"
            changed = True
        if item.Label != label:
            item.Label = label
            changed = True
        HD._set_prop(item, "FcReason", state["reason"])
    if changed:
        try:
            item.recompute()
        except Exception:  # noqa: BLE001 - the next document recompute settles it
            pass
    return {"balloon": item.Name, "part": item.FcPart, "status": item.FcStatus, "item": state["item"],
            "quantity": state["quantity"], "reason": item.FcReason, "changed": changed}


# ------------------------------------------------------------------ keeping assembly drawings honest


def stale_views(doc, page):
    """BUG-4859: names of the sheet's views that a refresh would draw again; changes nothing. F-6-21: and of those
    that show a lightweight component, which a refresh refuses."""
    return [v.Name for v in page.Views if v.isDerivedFrom(HD.VIEW) and (_sync_view(doc, v, dry=True) or KL.shows_box(v))
            or v.TypeId == DETAIL and refresh_detail_anchor(v, dry=True)]


def _sync_view(doc, view, dry=False, told=None):
    """Make an assembly view draw exactly the members its assembly shows now, and another view the bodies that replaced
    its sources (F-8-1; ``told`` receives the texts); True when it changed (``dry``: would)."""
    if not getattr(view, "FcAssembly", ""):
        from . import follow  # noqa: PLC0415 - it imports this package's handlers

        if dry:
            return bool(follow.behind(view))
        texts = follow.catch_up(view)
        if texts:
            HD.recompute_view(view)
            if told is not None:
                told.extend(texts)
        return bool(texts)
    assembly = doc.getObject(view.FcAssembly)
    if assembly is None or KL.is_kept(view):
        return False
    expected = drawn_members(assembly)
    if not expected:
        return False
    if [o.Name for o in view.Source] == [o.Name for o in expected]:
        return False
    if dry:
        return True
    view.Source = expected
    try:
        view.recompute()
    except Exception:  # noqa: BLE001
        pass
    return True


def check_drawn(doc, dim, row):
    """A dimension whose part left its view (a configuration hid it) is flagged dangling, never re-pointed.

    ``row`` is the ``refresh_dimension`` status of ``dim``; the (possibly updated) row is returned.
    """
    view = next((ref[0] for ref in dim.References2D), None)
    source = doc.getObject(dim.FcSource)
    if view is None or source is None or dim.FcStatus != M.STATUS_OK:
        return row
    if source in KL.sources(view):
        return row
    reason = ("part %s is no longer drawn in %s (hidden by the active configuration or removed from the view)"
              % (source.Name, view.Name))
    changed = HD._flag(dim, "dangling", reason, "lost", [])
    if changed:
        try:
            dim.recompute()
        except Exception:  # noqa: BLE001 - the next document recompute settles it
            pass
    return dict(row, status=dim.FcStatus, reason=dim.FcReason, identity=dim.FcIdentity, value_mm=None,
                changed=row["changed"] or changed)


def park_flag(dim):
    """BUG-1822: move the label of a dimension that was just flagged DANGLING / REVIEW to free paper.

    The label is left at the dimension's default place (X = Y = 0 puts it among the live dimensions of its view), which is
    where the DANGLING text used to overprint the live dimension.  It moves to the free spot nearest its view that is at
    least 18 mm clear of the view, so no live dimension label (they sit within a row or two of the view) is under it;
    the old position is kept in ``FcLabelPos`` and restored when the reference resolves again.
    """
    view = next((ref[0] for ref in dim.References2D), None)
    page = view.findParentPage() if view is not None else None
    if page is None:
        return False
    sheet = HD._sheet_size(page)
    text = "DANGLING" if getattr(dim, "FcStatus", "") == M.STATUS_DANGLING else "REVIEW"
    size = LY.label_size(text)
    obstacles = page_rects(page, skip=(dim.Name,))
    obstacles.append(LY.inflate(_rect(view), 18.0))
    spot = LY.free_slot(sheet, size, (HD._num(view.X), HD._num(view.Y)), obstacles)
    if spot is None:
        return False
    HD._set_prop(dim, "FcLabelPos", "%.6f,%.6f" % (HD._num(dim.X), HD._num(dim.Y)))
    dim.X, dim.Y = spot[0] - HD._num(view.X), spot[1] - HD._num(view.Y)
    return True


def refresh_detail_anchor(view, dry=False):
    """Keep the requested model point fixed when TechDraw re-centres its base."""
    import FoamApp

    from . import dims_ext as DX  # noqa: PLC0415

    if not _tracked(view, "detail") or "FcAnchorModel" not in view.PropertiesList:
        return False  # Legacy local-only anchors cannot recover their original model point.
    base = getattr(view, "BaseView", None)
    if base is None or not list(base.Source):
        return False
    try:
        stored = json.loads(view.FcAnchorModel)
        if not isinstance(stored, list) or len(stored) != 3:
            return False
        point = [float(value) for value in stored]
    except (TypeError, ValueError):
        return False
    if not all(math.isfinite(value) for value in point):
        return False
    u, v = DX.anchor_at(base, BOM.view_local(HD._union_box(list(base.Source)), HD._vec(base.Direction),
                                             HD._vec(base.XDirection), point))  # BUG-4929: turned with its base view
    if not math.isfinite(u) or not math.isfinite(v):
        return False
    old = HD._vec(view.AnchorPoint)
    changed = abs(old[0] - u) > 1e-9 or abs(old[1] - v) > 1e-9 or abs(old[2]) > 1e-9
    if changed and not dry:
        view.AnchorPoint = FoamApp.Vector(u, v, 0)
        HD._set_prop(view, "FcAnchor", "%.17g,%.17g" % (u, v))
        HD.recompute_view(view)
    return changed


def refresh_assembly_objects(doc, sheet=None, told=None):
    """Sync assembly views, BOM tables and balloons; returns ``(views, boms, balloons)`` status lists. ``told`` (a list,
    DRAWING.REFRESH): the views of a drawing saved before PLAN-038 go on to the bodies shown now too; it gets the texts."""
    views = []
    for view in [v for v in doc.Objects if v.isDerivedFrom(HD.VIEW) and not getattr(v, "FcAssembly", "")] if told is not None else ():
        if sheet is None or getattr(view.findParentPage(), "Name", None) == sheet:
            if _sync_view(doc, view, told=told):
                views.append({"view": view.Name, "assembly": "", "changed": True})
    for view in _assembly_views(doc):
        if sheet is None or getattr(view.findParentPage(), "Name", None) == sheet:
            views.append({"view": view.Name, "assembly": view.FcAssembly, "changed": _sync_view(doc, view)})
    for view in doc.Objects:  # F-8-2, F-8-3: before the details, which are placed on the sheet anew below
        if VP.is_placed(view) and (sheet is None or getattr(view.findParentPage(), "Name", None) == sheet):
            changed, reason = VP.follow(view)
            if changed:
                views.append({"view": view.Name, "assembly": "", "changed": True})
            if told is not None and not reason and not hasattr(view, VP.PLACE):
                VP.mark(view)  # an older view stays where it is and goes along from here on
            if view.FcRole == "section":
                retitle(view)
    for detail in doc.Objects:
        if getattr(detail, "TypeId", "") == DETAIL and (sheet is None or getattr(detail.findParentPage(), "Name", None) == sheet):
            changed = refresh_detail_anchor(detail)
            base = detail.BaseView
            if base is not None and (detail.Direction != base.Direction or detail.XDirection != base.XDirection):
                detail.Direction, detail.XDirection = base.Direction, base.XDirection  # BUG-4880: an older detail
                changed = True
            retitle(detail)
            views.append({"view": detail.Name, "assembly": "", "changed": changed, "detail": True})
    boms = [refresh_bom(doc, v) for v in _bom_views(doc)]
    balloons = [refresh_balloon(doc, b) for b in _balloons(doc)]
    return views, boms, balloons


# ------------------------------------------------------------------ DXF


def export_dxf(ctx) -> None:
    """DRAWING.EXPORT.DXF: the sheet as an R12 DXF (views, hidden lines, dimensions, balloons, BOM text)."""
    H = HD._h()
    HD._td()
    params = ctx.command.params
    page = HD._typed(ctx, H._require(ctx, "sheet"), HD.PAGE, "a drawing sheet")
    target = os.fspath(H._require(ctx, "path"))
    if not target.lower().endswith(".dxf"):
        raise HD._fail("%s: the output path must end in .dxf" % OP_DXF)
    if os.path.exists(target) and not params.get("overwrite", False):
        raise HD._fail("%s: %s exists; pass overwrite=true to replace it" % (OP_DXF, target))
    from .export_ext import _prepare  # noqa: PLC0415 - export_ext imports this module

    dangling = _prepare(ctx, page, OP_DXF, "dxf")  # BUG-4870: the warnings SVG and Print give
    for item in _balloons(H._doc(ctx)):
        if item.FcStatus == M.STATUS_DANGLING:
            ctx.warnings.append("%s: balloon %s is dangling and prints as ?" % (OP_DXF, item.Name))
    width, height = HD._sheet_size(page)
    lines, texts = HD.sheet_content(page)
    data = DXF.build_dxf(lines, texts, width=width, height=height)
    HD.output_folder(OP_DXF, target)
    temporary = target + ".part"
    with open(temporary, "wb") as handle:
        handle.write(data)
    os.replace(temporary, target)
    info = DXF.inspect_dxf(target)
    if not info["entities"].get("LINE"):
        raise HD._fail("%s: the written DXF has no geometry" % OP_DXF)
    ctx.artifacts.append(HD._artifact("drawing_dxf", {
        "sheet": page.Name, "path": os.path.abspath(target), "bytes": len(data), "version": info["version"],
        "entities": info["entities"], "text_count": len(info["texts"]), "dangling": dangling}))


ASSEMBLY_DRAWING_HANDLERS = {
    OP_SECTION: HD._observed(section_view),
    OP_DETAIL: HD._observed(detail_view),
    OP_BOM: HD._observed(bom_table),
    OP_BALLOON: HD._observed(balloon),
    OP_BALLOON_AUTO: HD._observed(auto_balloon),
    OP_DXF: HD._observed(export_dxf),
}
