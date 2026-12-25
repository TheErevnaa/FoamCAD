# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-1 / DR-2: one-click drawings, section kinds, broken / auxiliary / crop views and sheet management.

Operations (every one mutates drawing objects only; the model is never edited):

- ``DRAWING.MAKE``            sheet + front, top and right views + isometric in one undo step;
- ``DRAWING.VIEW.BROKEN``     a ``TechDraw::DrawBrokenView``: a span of a long part is cut out and the ends closed up;
- ``DRAWING.VIEW.AUXILIARY``  a view looking square onto an inclined edge of a base view;
- ``DRAWING.VIEW.CROP``       views shown through a ``TechDraw::DrawViewClip`` window;
- ``DRAWING.SHEET.RENAME``    a sheet's name and label (the title shown in the tab);
- ``DRAWING.TITLEBLOCK.SET``  typed values of the sheet template's editable title-block fields (PLAN-021 A5-30);
- ``DRAWING.DELETE``          sheets, views, dimensions and annotations, with everything that depends on them;
- ``DRAWING.VIEW.SECTION`` kinds ``offset`` / ``half`` / ``aligned`` (``complex_section``, called by the section
  handler) are ``TechDraw::DrawComplexSection`` cuts along a polyline made for the purpose.
"""

from __future__ import annotations

import dataclasses
import json
import math

from . import handlers as HD
from . import kept_lines as KL
from . import model as M
from . import model_ext as X
from . import view_place as VP

OP_MAKE = "DRAWING.MAKE"
OP_BROKEN = "DRAWING.VIEW.BROKEN"
OP_AUXILIARY = "DRAWING.VIEW.AUXILIARY"
OP_CROP = "DRAWING.VIEW.CROP"
OP_RENAME = "DRAWING.SHEET.RENAME"
OP_TITLEBLOCK = "DRAWING.TITLEBLOCK.SET"
OP_DELETE = "DRAWING.DELETE"

BROKEN = "TechDraw::DrawBrokenView"
CLIP = "TechDraw::DrawViewClip"
COMPLEX = "TechDraw::DrawComplexSection"


class _Shim:
    """A context whose command carries other parameters and that shares every result list with the real one."""

    def __init__(self, base, command):
        object.__setattr__(self, "_base", base)
        object.__setattr__(self, "command", command)

    def __getattr__(self, name):
        return getattr(self._base, name)


def _sub(ctx, operation, params):
    """Run another drawing handler under this operation's undo step; its results land in this context's lists."""
    from . import assembly_handlers as AH  # noqa: PLC0415

    handler = {HD.OP_SHEET: HD.new_sheet, HD.OP_BASE: HD.base_view, HD.OP_PROJECTED: HD.projected_view,
               AH.OP_SECTION: AH.section_view}[operation]
    handler(_Shim(ctx, dataclasses.replace(ctx.command, command_id=operation, params=params)))


def _last(ctx, kind):
    for item in reversed(ctx.artifacts):
        if item.kind == kind:
            return item.payload
    return {}


def _unit_vec(v):
    length = math.sqrt(sum(c * c for c in v))
    return tuple(c / length for c in v)


# ------------------------------------------------------------------ one-click drawing


def make_drawing(ctx) -> None:
    """DRAWING.MAKE: a sheet with the three standard views and an isometric view of the given objects."""
    H = HD._h()
    HD._td()
    params = ctx.command.params
    doc = H._doc(ctx)
    sources = HD._model_objects(ctx, H._require(ctx, "source"))
    name = params.get("name", "Drawing")
    sheet_params = {"name": name, "template": params.get("template", M.DEFAULT_TEMPLATE)}
    if params.get("projection"):
        sheet_params["projection"] = params["projection"]
    _sub(ctx, HD.OP_SHEET, sheet_params)
    sheet = _last(ctx, "drawing_sheet")["sheet"]
    names = [o.Name for o in sources]
    # BUG-4087: TechDraw draws nothing for an Assembly object itself; a view of an assembly draws its members
    drawn = _drawn(sources)
    base = dict(drawn, sheet=sheet, direction="front", name="%s_Front" % name,
                hidden_lines=bool(params.get("hidden_lines", False)))
    if params.get("scale") is not None:
        base["scale"] = params["scale"]
    _sub(ctx, HD.OP_BASE, base)
    front = _last(ctx, "drawing_view")
    made = [front["view"]]
    for which in ("top", "right"):
        _sub(ctx, HD.OP_PROJECTED, {"base": front["view"], "direction": which, "name": "%s_%s" % (name, which.capitalize())})
        made.append(_last(ctx, "drawing_view")["view"])
    if params.get("iso", True):
        page = doc.getObject(sheet)
        _iso_view(ctx, page, sources, front, "%s_Iso" % name, drawn)
        made.append(_last(ctx, "drawing_view")["view"])
    ctx.artifacts.append(HD._artifact("drawing_make", {
        "sheet": sheet, "views": made, "template": sheet_params["template"], "scale": front["scale"],
        "scale_text": front["scale_text"], "source": names, "projection": _last(ctx, "drawing_sheet").get("projection")}))


def _drawn(sources):
    """The DRAWING.VIEW.BASE parameters that name what a view draws: ``assembly`` for one assembly, else ``source``."""
    from ..cad import assembly_export as AE  # noqa: PLC0415

    if len(sources) == 1 and AE.is_assembly(sources[0]):
        return {"assembly": sources[0].Name}
    return {"source": [o.Name for o in sources]}


def _iso_view(ctx, page, sources, front, name, drawn=None):
    """An isometric view in the free top corner of the sheet: the base scale when it fits, else the next standard
    scale down that does."""
    from ..cad.units import Quantity  # noqa: PLC0415
    from . import assembly_handlers as AH  # noqa: PLC0415

    vec, xvec = M.BASE_VIEWS["iso"]
    box = HD._union_box(sources)
    w, h, _d = M.projected_extent(box, vec, xvec)
    sheet = HD._sheet_size(page)
    margin = M.SHEET_MARGIN_MM
    scales = [s for s in M.STANDARD_SCALES if s <= front["scale"] + 1e-9]
    for scale in scales:
        rect = (sheet[0] - margin - w * scale, sheet[1] - margin - h * scale, sheet[0] - margin, sheet[1] - margin)
        rect = AH._free(page, rect, (-1.0, 0.0))
        if rect[0] >= margin / 2.0 and rect[1] >= margin / 2.0:
            break
    else:
        scale = scales[-1]
    cx, cy = AH._centre(rect)
    if not (margin / 2.0 <= rect[0] and rect[2] <= sheet[0] and rect[3] <= sheet[1]):
        ctx.warnings.append("%s: the isometric view does not fit beside the other views; use a larger sheet or a "
                            "smaller scale" % OP_MAKE)
        cx, cy = sheet[0] - margin - w * scale / 2.0, sheet[1] - margin - h * scale / 2.0
    _sub(ctx, HD.OP_BASE, dict(drawn or {"source": [o.Name for o in sources]}, sheet=page.Name, direction="iso",
                               name=name, scale=scale, x=Quantity(cx, "mm"), y=Quantity(cy, "mm")))
    if abs(scale - front["scale"]) > 1e-9:
        ctx.warnings.append("%s: the isometric view is drawn at %s so it fits (the other views are %s)"
                            % (OP_MAKE, M.scale_text(scale), M.scale_text(front["scale"])))


# ------------------------------------------------------------------ section kinds


def complex_section(ctx, kind) -> None:
    """DRAWING.VIEW.SECTION with kind ``offset`` / ``half`` / ``aligned``: a ``DrawComplexSection``."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    from . import assembly_handlers as AH  # noqa: PLC0415
    from . import bom as BOM  # noqa: PLC0415

    H = HD._h()
    params = ctx.command.params
    doc = H._doc(ctx)
    op = AH.OP_SECTION
    base = HD._typed(ctx, H._require(ctx, "base"), HD.VIEW, "a drawing view")
    page = base.findParentPage()
    if page is None:
        raise HD._fail("%s: view %s is not on a sheet" % (op, base.Name))
    KL.refuse(ctx, KL.sources(base))
    sources = list(base.Source)
    box = HD._union_box(sources)
    base_vec, base_x = HD._vec(base.Direction), HD._vec(base.XDirection)
    try:
        if kind == "half":
            normal = BOM.section_normal(params.get("axis", "x"), params.get("side", "+"))
            offset = HD._mm(ctx, params["offset"], "offset") if params.get("offset") is not None else None
            origin = BOM.section_origin(box, params.get("axis", "x"), offset)
            points = X.half_section_path(box, base_vec, base_x, normal, origin, params.get("half", "right"))
        else:
            raw = params.get("points")
            if not raw:
                raise M.DrawingError("a %s section needs points: the model points [x, y, z] the cutting line "
                                     "bends through (two or more, in the plane of the base view)" % kind)
            points = X.flatten_to_plane([tuple(HD._mm(ctx, c, "points") for c in p) for p in raw], base_vec)
            normal = X.path_normal(points, base_vec, params.get("side", "+"))
            origin = points[0]
    except (M.DrawingError, KeyError, TypeError, ValueError) as exc:
        raise HD._fail("%s: %s" % (op, exc)) from None
    try:
        direction, xdirection = BOM.section_frame(base_vec, base_x, normal)
        which = BOM.section_neighbour(base_vec, base_x, normal)
    except M.DrawingError as exc:
        raise HD._fail("%s: %s" % (op, exc)) from None
    wire = doc.addObject("Part::Feature", "%sPath" % params.get("name", "Section"))
    wire.Shape = Part.makePolygon([FoamApp.Vector(*p) for p in points])
    wire.Label = "%s cutting line" % params.get("name", "Section")
    view = doc.addObject(COMPLEX, params.get("name", "Section"))
    page.addView(view)
    view.BaseView = base
    view.Source = sources
    view.CuttingToolWireObject = wire
    view.ProjectionStrategy = "Aligned" if kind == "aligned" else "Offset"
    view.SectionNormal = FoamApp.Vector(*normal)
    view.SectionOrigin = FoamApp.Vector(*origin)
    view.Direction = FoamApp.Vector(*direction)
    view.XDirection = FoamApp.Vector(*xdirection)
    view.ScaleType = "Custom"
    view.Scale = HD._num(base.Scale)
    view.HardHidden = bool(base.HardHidden)
    letter = AH.letter_section(doc, view)
    HD._set_prop(view, "FcRole", "section")
    HD._set_prop(view, "FcBase", base.Name)
    HD._set_prop(view, "FcSectionKind", kind)
    HD._set_prop(view, "FcPath", wire.Name)
    VP.mark(view)
    HD.follow_scale(view, base)
    AH._inherit(view, base)
    H._recompute(ctx, view)
    HD._check_view(ctx, view)
    width, height = AH._extent(view)
    b_w, b_h = AH._extent(base)
    if kind == "aligned" and not width:
        width, height = b_w, b_h
    gap = HD._mm(ctx, params["gap"], "gap") if params.get("gap") is not None else M.VIEW_GAP_MM
    dx, dy = M.neighbour_offset(HD._projection(page), which or "right", (b_w, b_h), (width, height), gap)
    rect = (HD._num(base.X) + dx - width / 2.0, HD._num(base.Y) + dy - height / 2.0,
            HD._num(base.X) + dx + width / 2.0, HD._num(base.Y) + dy + height / 2.0)
    rect = AH._free(page, rect, (1.0 if dx >= 0 else -1.0, 0.0) if abs(dx) >= abs(dy) else (0.0, 1.0 if dy >= 0 else -1.0),
                    skip=(view.Name,))
    width, height = AH.settle_section(ctx, page, base, view, rect)
    HD._record(ctx, view)
    HD._record(ctx, wire)
    ctx.artifacts.append(HD._artifact("drawing_view", {
        "view": view.Name, "sheet": page.Name, "role": "section", "kind": kind, "base": base.Name, "symbol": letter,
        "path": wire.Name, "points": [list(p) for p in points], "scale": HD._num(view.Scale),
        "x_mm": HD._num(view.X), "y_mm": HD._num(view.Y), "width_mm": width, "height_mm": height,
        "edges": HD.edge_count(view)}))


# ------------------------------------------------------------------ broken, auxiliary, crop


def broken_view(ctx) -> None:
    """DRAWING.VIEW.BROKEN: cut a span out of a long part's view and close the ends up."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    from . import assembly_handlers as AH  # noqa: PLC0415

    H = HD._h()
    params = ctx.command.params
    doc = H._doc(ctx)
    base = HD._typed(ctx, H._require(ctx, "base"), HD.VIEW, "a drawing view")
    page = base.findParentPage()
    if page is None:
        raise HD._fail("%s: view %s is not on a sheet" % (OP_BROKEN, base.Name))
    KL.refuse(ctx, KL.sources(base))
    sources = list(base.Source)
    box = HD._union_box(sources)
    base_vec, base_x = HD._vec(base.Direction), HD._vec(base.XDirection)
    try:
        start = HD._mm(ctx, H._require(ctx, "start"), "start")
        end = HD._mm(ctx, H._require(ctx, "end"), "end")
        gap = HD._mm(ctx, params["gap"], "gap") if params.get("gap") is not None else 10.0
        origin, along, across, cuts = X.break_sketch(box, base_vec, base_x, params.get("axis", "horizontal"),
                                                     start, end)
        if not gap >= 0:
            raise M.DrawingError("the gap cannot be negative")
    except (M.DrawingError, KeyError) as exc:
        raise HD._fail("%s: %s" % (OP_BROKEN, exc)) from None
    # BUG-2803: the break is a sketch of the two cut lines (a single edge made every sheet redraw throw TopoDS::Edge)
    line = doc.addObject("Sketcher::SketchObject", "%sBreak" % params.get("name", "Broken"))
    normal = FoamApp.Vector(*along).cross(FoamApp.Vector(*across))
    line.Placement = FoamApp.Placement(FoamApp.Vector(*origin), FoamApp.Rotation(
        FoamApp.Vector(*along), FoamApp.Vector(*across), normal, "ZXY"))
    for u, v0, v1 in cuts:
        line.addGeometry(Part.LineSegment(FoamApp.Vector(u, v0, 0), FoamApp.Vector(u, v1, 0)), False)
    line.Visibility = False
    line.Label = "%s break" % params.get("name", "Broken")
    view = doc.addObject(BROKEN, params.get("name", "Broken"))
    page.addView(view)
    view.Source = sources
    view.Direction = FoamApp.Vector(*base_vec)
    view.XDirection = FoamApp.Vector(*base_x)
    view.ScaleType = "Custom"
    view.Scale = HD._num(base.Scale)
    view.HardHidden = bool(base.HardHidden)
    view.X, view.Y = HD._num(base.X), HD._num(base.Y)
    view.Breaks = [line]
    view.Gap = gap
    HD._set_prop(view, "FcRole", "broken")
    HD._set_prop(view, "FcBase", base.Name)
    VP.mark(view)
    HD.follow_scale(view, base)
    AH._inherit(view, base)
    H._recompute(ctx, view)
    HD._check_view(ctx, view)
    HD._record(ctx, view)
    HD._record(ctx, line)
    if params.get("hide_base", True):
        # M7 D-B072-4: the broken view replaces its base view; the base and the dimensions on it are hidden
        hidden = [base] + [o for o in page.Views if o is not base and base in
                           [r[0] for r in (getattr(o, "References2D", None) or [])]]
        for obj in hidden:
            obj.Visibility = False
        extra = " with its dimensions %s" % ", ".join(o.Name for o in hidden[1:]) if hidden[1:] else ""
        ctx.warnings.append("%s: view %s%s is hidden; the broken view replaces it (show it again from the Structure "
                            "tree)" % (OP_BROKEN, base.Name, extra))
    else:
        ctx.warnings.append("%s: the broken view is drawn over view %s at the same place; delete or move the "
                            "original" % (OP_BROKEN, base.Name))
    ctx.warnings.append("%s: dimensions on the broken view measure the model, not the shortened drawing" % OP_BROKEN)
    ctx.artifacts.append(HD._artifact("drawing_view", {
        "view": view.Name, "sheet": page.Name, "role": "broken", "base": base.Name, "break": line.Name,
        "removed_mm": abs(end - start), "gap_mm": gap, "scale": HD._num(view.Scale),
        "x_mm": HD._num(view.X), "y_mm": HD._num(view.Y), "edges": HD.edge_count(view)}))


def auxiliary_view(ctx) -> None:
    """DRAWING.VIEW.AUXILIARY: look square onto an inclined straight edge of a base view."""
    import FoamApp  # noqa: PLC0415

    from . import assembly_handlers as AH  # noqa: PLC0415

    H = HD._h()
    params = ctx.command.params
    doc = H._doc(ctx)
    base = HD._typed(ctx, H._require(ctx, "base"), HD.VIEW, "a drawing view")
    page = base.findParentPage()
    if page is None:
        raise HD._fail("%s: view %s is not on a sheet" % (OP_AUXILIARY, base.Name))
    KL.refuse(ctx, KL.sources(base))
    try:
        source_name, edge_name, index = M.parse_edge(HD._model_ref(ctx, H._require(ctx, "edge")))  # A5-22
    except M.DrawingError as exc:
        raise HD._fail("%s: %s" % (OP_AUXILIARY, exc)) from None
    source = H._object(ctx, source_name)
    if source not in list(base.Source):
        raise HD._fail("%s: %s is not drawn in view %s" % (OP_AUXILIARY, source.Name, base.Name))
    shape = getattr(source, "Shape", None)
    if shape is None or shape.isNull() or index > len(shape.Edges):
        raise HD._fail("%s: %s has no edge %s" % (OP_AUXILIARY, source.Name, edge_name))
    along = HD._line_direction(source, edge_name)
    if along is None:
        raise HD._fail("%s: %s is not a straight edge; an auxiliary view looks square onto a straight edge"
                       % (OP_AUXILIARY, edge_name))
    base_vec, base_x = HD._vec(base.Direction), HD._vec(base.XDirection)
    try:
        direction, xdirection = X.auxiliary_frame(base_vec, HD._vec(along), params.get("side", "+"))
    except M.DrawingError as exc:
        raise HD._fail("%s: %s (%s is parallel to the viewing direction of %s; pick an edge that shows as a line "
                       "in it)" % (OP_AUXILIARY, exc, edge_name, base.Name)) from None
    sources = list(base.Source)
    scale = HD._num(base.Scale)
    view = doc.addObject(HD.VIEW, params.get("name", "Auxiliary"))
    page.addView(view)
    view.Source = sources
    view.Direction = FoamApp.Vector(*direction)
    view.XDirection = FoamApp.Vector(*xdirection)
    view.ScaleType = "Custom"
    view.Scale = scale
    view.HardHidden = bool(base.HardHidden)
    HD._set_prop(view, "FcRole", "auxiliary")
    HD._set_prop(view, "FcBase", base.Name)
    HD._set_prop(view, "FcAuxEdge", "%s.%s" % (source.Name, edge_name))
    VP.mark(view)
    HD.follow_scale(view, base)
    AH._inherit(view, base)
    H._recompute(ctx, view)
    HD._check_view(ctx, view)
    width, height = AH._extent(view)
    b_w, b_h = AH._extent(base)
    gap = HD._mm(ctx, params["gap"], "gap") if params.get("gap") is not None else M.VIEW_GAP_MM
    sx, sy = X.sheet_direction(base_vec, base_x, direction, HD._projection(page) == "first")
    dx = sx * (b_w / 2.0 + width / 2.0 + gap) if abs(sx) >= abs(sy) else sx * (b_w / 2.0 + gap)
    dy = sy * (b_h / 2.0 + height / 2.0 + gap) if abs(sy) > abs(sx) else sy * (b_h / 2.0 + gap)
    rect = (HD._num(base.X) + dx - width / 2.0, HD._num(base.Y) + dy - height / 2.0,
            HD._num(base.X) + dx + width / 2.0, HD._num(base.Y) + dy + height / 2.0)
    rect = AH._free(page, rect, (math.copysign(1.0, sx) if abs(sx) >= abs(sy) else 0.0,
                                 math.copysign(1.0, sy) if abs(sy) > abs(sx) else 0.0), skip=(view.Name,))
    sheet = HD._sheet_size(page)
    if rect[0] < 0 or rect[1] < 0 or rect[2] > sheet[0] or rect[3] > sheet[1]:
        # M7 D-B072-7: off the paper in line with the base view; free paper elsewhere on the sheet is used instead
        from . import layout as LY  # noqa: PLC0415

        spot = LY.free_slot(sheet, (width, height), AH._centre(rect), AH.page_rects(page, skip=(view.Name,)))
        if spot is not None:
            rect = (spot[0] - width / 2.0, spot[1] - height / 2.0, spot[0] + width / 2.0, spot[1] + height / 2.0)
            ctx.warnings.append("%s: there is no room for the auxiliary view in line with %s; it is placed on free "
                                "paper at %.0f, %.0f mm, move it if you want it in line"
                                % (OP_AUXILIARY, base.Name, spot[0], spot[1]))
        else:
            ctx.warnings.append("%s: the auxiliary view runs off the %g x %g mm sheet; use a smaller scale or a larger "
                                "sheet" % (OP_AUXILIARY, sheet[0], sheet[1]))
    view.X, view.Y = AH._centre(rect)
    HD._record(ctx, view)
    ctx.artifacts.append(HD._artifact("drawing_view", {
        "view": view.Name, "sheet": page.Name, "role": "auxiliary", "base": base.Name,
        "edge": "%s.%s" % (source.Name, edge_name), "scale": scale, "width_mm": width, "height_mm": height,
        "x_mm": HD._num(view.X), "y_mm": HD._num(view.Y), "edges": HD.edge_count(view)}))


def crop_view(ctx) -> None:
    """DRAWING.VIEW.CROP: show views through a clip window (a ``DrawViewClip``)."""
    H = HD._h()
    params = ctx.command.params
    doc = H._doc(ctx)
    names = H._require(ctx, "views")
    names = [names] if isinstance(names, str) else list(names)
    if not names:
        raise HD._fail("%s: views needs at least one drawing view" % OP_CROP)
    views = [HD._typed(ctx, n, HD.VIEW, "a drawing view") for n in names]
    page = views[0].findParentPage()
    if page is None or any(v.findParentPage() is not page for v in views):
        raise HD._fail("%s: all the views must be on the same sheet" % OP_CROP)
    for view in views:
        for parent in view.InList:
            if parent.TypeId == CLIP:
                raise HD._fail("%s: view %s is already cropped by %s; delete that crop first" % (OP_CROP, view.Name, parent.Name))
    width = HD._mm(ctx, H._require(ctx, "width"), "width")
    height = HD._mm(ctx, H._require(ctx, "height"), "height")
    if not (width > 0 and height > 0):
        raise HD._fail("%s: the window width and height must be greater than zero" % OP_CROP)
    first = views[0]
    cx = HD._mm(ctx, params["x"], "x") if params.get("x") is not None else HD._num(first.X)
    cy = HD._mm(ctx, params["y"], "y") if params.get("y") is not None else HD._num(first.Y)
    clip = doc.addObject(CLIP, params.get("name", "Crop"))
    page.addView(clip)
    clip.Width = width
    clip.Height = height
    clip.ShowFrame = bool(params.get("frame", True))
    HD._set_prop(clip, "FcPlaces", json.dumps({v.Name: [HD._num(v.X), HD._num(v.Y)] for v in views}))
    for view in views:
        clip.addView(view)
        view.X, view.Y = 0.0, 0.0
    clip.X, clip.Y = cx, cy
    HD._set_prop(clip, "FcRole", "crop")
    H._recompute(ctx, clip)
    HD._record(ctx, clip)
    for view in views:
        HD._record(ctx, view)
    ctx.artifacts.append(HD._artifact("drawing_crop", {
        "clip": clip.Name, "sheet": page.Name, "views": [v.Name for v in views], "width_mm": width,
        "height_mm": height, "x_mm": cx, "y_mm": cy, "frame": bool(clip.ShowFrame)}))


# ------------------------------------------------------------------ sheet management


def rename_sheet(ctx) -> None:
    """DRAWING.SHEET.RENAME: change a sheet's label (its name stays what other objects refer to)."""
    H = HD._h()
    page = HD._typed(ctx, H._require(ctx, "sheet"), HD.PAGE, "a drawing sheet")
    label = str(H._require(ctx, "label")).strip()
    if not label:
        raise HD._fail("%s: the new label cannot be empty" % OP_RENAME)
    for other in H._doc(ctx).Objects:
        if other.TypeId == HD.PAGE and other is not page and other.Label == label:
            raise HD._fail("%s: another sheet is already labelled %r; choose a different label" % (OP_RENAME, label))
    page.Label = label
    HD._record(ctx, page)
    ctx.artifacts.append(HD._artifact("drawing_sheet_renamed", {"sheet": page.Name, "label": label}))


def set_title_block(ctx) -> None:
    """DRAWING.TITLEBLOCK.SET: write typed values into the sheet template's editable fields (drawn by, date, sheet
    number...). Field names the template does not have are refused. The sheet counts as filled afterwards, so a later
    base view does not overwrite what was typed; Refresh Drawing still writes the part-linked fields."""
    from . import titleblock as TB  # noqa: PLC0415

    H = HD._h()
    page = HD._typed(ctx, H._require(ctx, "sheet"), HD.PAGE, "a drawing sheet")
    wanted = H._require(ctx, "fields")
    if not isinstance(wanted, dict) or not wanted:
        raise HD._fail("%s: fields must name at least one title-block field and its text" % OP_TITLEBLOCK)
    template = getattr(page, "Template", None)
    current = dict(getattr(template, "EditableTexts", None) or {})
    if not current:
        raise HD._fail("%s: the template of %s has no editable title-block fields; choose a *_titleblock template"
                       % (OP_TITLEBLOCK, page.Label))
    merged, changed, unknown = TB.typed_fields(current, wanted)
    if unknown:
        raise HD._fail("%s: the template has no field %s; its fields are %s"
                       % (OP_TITLEBLOCK, ", ".join(unknown), ", ".join(sorted(current))))
    if changed:
        template.EditableTexts = merged
        HD._record(ctx, template)
    if not getattr(page, "FcTitleBlock", ""):
        if "FcTitleBlock" not in page.PropertiesList:
            page.addProperty("App::PropertyString", "FcTitleBlock", "FoamCAD", "Title block filled from part properties")
        page.FcTitleBlock = "filled"
    HD._record(ctx, page)
    ctx.artifacts.append(HD._artifact("drawing_title_block", {"sheet": page.Name, "changed": changed}))


def _children(page):
    return [o for o in (page.Views or [])]


def delete_drawing_objects(ctx) -> None:
    """DRAWING.DELETE: remove sheets, views, dimensions or annotations and everything that cannot live without them."""
    from ..facade.envelope import EntityRef  # noqa: PLC0415

    H = HD._h()
    doc = H._doc(ctx)
    names = H._require(ctx, "objects")
    names = [names] if isinstance(names, str) else list(names)
    targets = []
    for name in names:
        obj = H._object(ctx, str(name))
        if not str(obj.TypeId).startswith("TechDraw::"):
            raise HD._fail("%s: %s is %s, not a drawing object; use CAD.DELETE for model objects"
                           % (OP_DELETE, obj.Name, obj.TypeId))
        targets.append(obj)
    doomed = []

    def add(obj):
        if obj not in doomed:
            doomed.append(obj)

    for obj in targets:
        if obj.TypeId == HD.PAGE:
            for child in _children(obj):
                for item in HD._drawing_dependents(child):
                    add(item)
            if obj.Template is not None:
                add(obj.Template)
            add(obj)
        else:
            for item in HD._drawing_dependents(obj):
                add(item)
    # data the doomed views own: BOM sheets, break lines and cutting lines made for them
    extra = []
    for obj in doomed:
        for prop in ("Source",):
            if obj.TypeId == "TechDraw::DrawViewSpreadsheet" and prop in obj.PropertiesList and obj.Source is not None:
                extra.append(obj.Source)
        for prop in ("FcPath",):
            if prop in obj.PropertiesList and getattr(obj, prop):
                helper = doc.getObject(getattr(obj, prop))
                if helper is not None:
                    extra.append(helper)
        # BUG-4867: the leader line drawn for a note, a frame or a weld symbol
        leader = doc.getObject(obj.FcLeader) if getattr(obj, "FcLeader", "") else None
        if leader is not None:
            extra.append(leader)
        if obj.TypeId == BROKEN:
            extra.extend(list(obj.Breaks or []))
    for helper in extra:
        if helper not in doomed and all(user in doomed or user.TypeId == HD.PAGE for user in helper.InList):
            doomed.append(helper)
    for clip in [o for o in doomed if o.TypeId == CLIP]:  # BUG-4853: the views stayed at the window's 0, 0
        places = json.loads(getattr(clip, "FcPlaces", "") or "{}")
        for view in [v for v in clip.Views if v not in doomed]:
            place = places.get(view.Name) or HD._view_origin(view)
            clip.removeView(view)
            view.X, view.Y = place
            ctx.modified.append(HD._ref(view.Name))
    HD.let_go(doomed)
    requested = [t.Name for t in targets]  # M7 D-B072-3: read before removal; a removed object's handle has no Name
    removed = []
    for name in [obj.Name for obj in doomed]:  # names first: removing an object invalidates its dependents' handles
        if doc.getObject(name) is not None:
            doc.removeObject(name)
            ctx.deleted.append(EntityRef("object", name))
            removed.append(name)
    ctx.artifacts.append(HD._artifact("drawing_deleted", {"requested": requested, "removed": removed}))
    extras = [n for n in removed if n not in requested]
    if extras:
        ctx.warnings.append("%s: also removed what depends on them: %s" % (OP_DELETE, ", ".join(extras)))


VIEW_EXT_HANDLERS = {
    OP_MAKE: make_drawing,
    OP_BROKEN: broken_view,
    OP_AUXILIARY: auxiliary_view,
    OP_CROP: crop_view,
    OP_RENAME: rename_sheet,
    OP_TITLEBLOCK: set_title_block,
    OP_DELETE: delete_drawing_objects,
}


def cut_faces(view, num):
    """BUG-4923: the outlines (loops in view coordinates, already scaled) of each face a section view cuts in the
    model; None for a view that is no section, or cut out of a view whose own picture is not the whole model.

    The view's edges do not say which of the areas between them is cut and which is seen behind the cut, and TechDraw
    does not give its cut faces to Python, so the bodies are cut here the way TechDraw does it."""
    if not view.isDerivedFrom("TechDraw::DrawViewSection") or \
            view.BaseView.TypeId in ("TechDraw::DrawBrokenView", "TechDraw::DrawViewDetail"):
        return None
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    from . import bom as BOM, dims_ext as DX  # noqa: PLC0415
    from .handlers import _source_shape  # noqa: PLC0415
    from .render_ext import wire_points  # noqa: PLC0415

    V = FoamApp.Vector
    x, up, look = (V(*a) for a in DX.view_frame(view))
    # everything below is in the view's own axes: x right, y up, z to the viewer
    turn = FoamApp.Matrix(x.x, x.y, x.z, 0, up.x, up.y, up.z, 0, look.x, look.y, look.z, 0, 0, 0, 0, 1)
    solids = [s.transformed(turn) for o in view.Source for s in getattr(_source_shape(o), "Solids", ())]
    if not solids:
        return []
    size = 2.0 * Part.Compound(solids).BoundBox.DiagonalLength + 10.0
    wire = getattr(view, "CuttingToolWireObject", None)
    if wire is None:
        axis, at = V(0, 1, 0), turn.multVec(view.SectionOrigin)
        path = [at - V(size, 0, 0), at + V(size, 0, 0)]
    else:
        axis = turn.multVec(view.BaseView.Direction).normalize()
        path = [turn.multVec(v.Point) for v in Part.Wire(_source_shape(wire).Edges).OrderedVertexes]
    if getattr(view, "ProjectionStrategy", "") == "Aligned":
        faces, centre = _aligned_faces(solids, path, axis, size)
        # TechDraw lays the pieces side by side; where the picture as a whole stands is read from its edges
        seen = [BOM.turned((p.x, p.y), -DX.rotation(view)) for e in view.getVisibleEdges(True)
                for p in e.discretize(Deflection=0.02)]
        for i in (0, 1):
            ends = [p[i] / num(view.Scale) for p in seen] or [0.0]
            centre[i] -= (min(ends) + max(ends)) / 2.0
    else:
        faces, centre = _stepped_faces(solids, path, axis, size)
    scale, angle = num(view.Scale), DX.rotation(view)
    return [[[BOM.turned(((px - centre[0]) * scale, (py - centre[1]) * scale), angle)
              for px, py in wire_points(w, 0.05 / scale)] for w in face.Wires] for face in faces]


def _strip(a, b, axis, size):
    """The face the cutting line's segment ``a``-``b`` sweeps along ``axis``."""
    import Part  # noqa: PLC0415

    up = axis * size
    return Part.Face(Part.makePolygon([a - up, b - up, b + up, a + up, a - up]))


def _in_strip(shape, a, normal, strip):
    """The parts of ``shape``'s faces that lie in ``strip``, the plane through ``a``."""
    import Part  # noqa: PLC0415

    return [f for face in shape.Faces if isinstance(face.Surface, Part.Plane)
            and abs(face.Surface.Axis.dot(normal)) > 1.0 - 1e-9
            and abs((face.Surface.Position - a).dot(normal)) < 1e-5 for f in face.common(strip).Faces]


def _stepped_faces(solids, path, axis, size):
    """(cut faces, centre of what is left) of ``solids`` cut along ``path``, all that is before it taken away."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    # TechDraw lengthens the first and last segment, so nothing beside the line is left standing
    first, last = path[0] + (path[0] - path[1]).normalize() * size, path[-1] + (path[-1] - path[-2]).normalize() * size
    front = max(p.z for p in (first, last, *path)) + size
    corners = [first, *path[1:-1], last, FoamApp.Vector(last.x, last.y, front), FoamApp.Vector(first.x, first.y, front)]
    tool = Part.Face(Part.makePolygon([p - axis * size for p in (*corners, first)])).extrude(axis * 2.0 * size)
    left = [s.cut(tool) for s in solids]
    faces = []
    for a, b in zip(path, path[1:]):
        normal = (b - a).cross(axis).normalize()
        if abs(normal.z) > 1e-6:  # a segment along the line of sight shows no face
            strip = _strip(a, b, axis, size)
            faces += [f for shape in left for f in _in_strip(shape, a, normal, strip)]
    box = Part.Compound(left).optimalBoundingBox(False)
    return faces, [box.Center.x, box.Center.y]


def _aligned_faces(solids, path, axis, size):
    """(cut faces, centre) of an aligned section: what is behind each segment, turned to the viewer and laid side by
    side in the order of the cutting line."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    V = FoamApp.Vector
    whole, body = path[-1] - path[0], Part.Compound(solids)
    level = abs(whole.x) > abs(whole.y)
    if (whole.x if level else whole.y) < 0:
        path = path[::-1]
    faces, pieces, cursor = [], [], 0.0
    for a, b in zip(path, path[1:]):
        along = (b - a).normalize()
        side, height = (along, V(0, 1, 0)) if level else (V(1, 0, 0), along)
        normal = side.cross(height)
        strip = _strip(a, b, axis, size)
        piece = body.common(strip.extrude(normal * -size))
        turn = FoamApp.Matrix(side.x, side.y, side.z, 0, height.x, height.y, height.z, 0,
                              normal.x, normal.y, normal.z, 0, 0, 0, 0, 1)
        flat = piece.transformed(turn)
        if not flat.Vertexes:
            continue
        box = flat.optimalBoundingBox(False)
        move = V(cursor - box.XMin, 0, 0) if level else V(0, cursor - box.YMin, 0)
        cursor += box.XLength if level else box.YLength
        pieces.append(flat.translated(move))
        faces += [f.transformed(turn).translated(move) for f in _in_strip(piece, a, normal, strip)]
    box = Part.Compound(pieces).optimalBoundingBox(False)
    return faces, [box.Center.x, box.Center.y]
