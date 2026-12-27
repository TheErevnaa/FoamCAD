# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-1/DR-2/DR-3/DR-5: 2D drawing sheets built on stock TechDraw objects, through the facade.

Operations (all mutate only drawing objects; the model is never edited):

- ``DRAWING.NEW_SHEET``      a ``TechDraw::DrawPage`` with a stock SVG template and a first/third-angle convention;
- ``DRAWING.VIEW.BASE``      a ``TechDraw::DrawViewPart`` of one or more model objects;
- ``DRAWING.VIEW.PROJECTED`` an orthographic neighbour of a base view, placed by the sheet's projection angle;
- ``DRAWING.DIMENSION``      a ``TechDraw::DrawViewDimension`` on a model edge (length, radius or diameter);
- ``DRAWING.REFRESH``        re-check every dimension's model reference and report values / dangling state;
- ``DRAWING.EXPORT.PDF``     the sheet as a one-page PDF.

Associativity (CR-16): a dimension measures the *model* edge (``References3D``), so a model change followed
by a recompute updates the value.  FoamCAD's element names follow an edge through renumbering, and this module
checks them on every drawing operation and after every document recompute (``drawing.observer``): a
dimension whose edge no longer exists is flagged ``dangling`` -- ``FcStatus``, a ``[dangling]`` label and the
visible text ``DANGLING`` -- and is never re-attached to another edge.  When the edge is back the flag clears.

Imports of the CAD handler helpers are lazy: ``foamcad.cad.features`` imports this module at load, and this
module is also imported (for its pure tables) under plain CPython.
"""

from __future__ import annotations

import contextlib
import math
import os
import tempfile
import re

from . import kept_lines as KL
from . import model as M
from . import pdf as P

OP_SHEET = "DRAWING.NEW_SHEET"
OP_BASE = "DRAWING.VIEW.BASE"
OP_PROJECTED = "DRAWING.VIEW.PROJECTED"
OP_DIMENSION = "DRAWING.DIMENSION"
OP_REFRESH = "DRAWING.REFRESH"
OP_RESOLVE = "DRAWING.DIMENSION.RESOLVE"
OP_PDF = "DRAWING.EXPORT.PDF"

PAGE = "TechDraw::DrawPage"
VIEW = "TechDraw::DrawViewPart"
DIMENSION = "TechDraw::DrawViewDimension"
#: Dimension annotations the module adds to a ``DrawViewDimension``.
_DIM_PROPS = ("FcSource", "FcEdge", "FcMapped", "FcGeom", "FcKind", "FcSig", "FcStatus", "FcReason", "FcLabel",
              "FcFormat", "FcArbitrary", "FcEnds", "FcIdentity", "FcCandidates", "FcRefs")


def _h():
    from ..cad import handlers  # noqa: PLC0415 - circular at import time
    return handlers


def _artifact(kind, payload):
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415
    return OperationArtifact(kind=kind, payload=payload)


def _fail(message):
    return _h().GeometryError(message)


def output_folder(op, target):
    """BUG-3394 (W7-X7): make the folder of an export *target*; a drive or folder that cannot be made is a refusal
    of the path (INVALID_INPUT, naming the folder), not a raw OS error under INVALID_GEOMETRY."""
    from ..facade.params import input_error  # noqa: PLC0415

    folder = os.path.dirname(os.path.abspath(target))
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        raise input_error(_fail("%s: path: the folder %s does not exist and cannot be made (%s); choose a folder "
                                "on an existing drive" % (op, folder, exc.strerror or exc))) from None
    return folder


def _num(value):
    """A plain float from a FoamCAD Quantity or a number."""
    return float(getattr(value, "Value", value))


def _view_origin(view):
    """Sheet position (mm) the view is drawn at: its X/Y, plus the crop window's X/Y when it is shown through one
    (DRAWING.VIEW.CROP draws a view at the window's position plus its own; BUG-3200)."""
    clip = next((o for o in getattr(view, "InList", ()) or () if o.TypeId == "TechDraw::DrawViewClip"), None)
    dx, dy = (_num(clip.X), _num(clip.Y)) if clip is not None else (0.0, 0.0)
    return _num(view.X) + dx, _num(view.Y) + dy


def _mm(ctx, value, name):
    from ..cad.units import UnitError, to_mm  # noqa: PLC0415
    try:
        return to_mm(value)
    except UnitError as exc:
        raise _fail("%s: %s: %s" % (ctx.command.command_id, name, exc)) from None


def _deferred(ctx):
    return getattr(ctx, "deferred", None) is not None


def _td():
    try:
        import TechDraw  # noqa: F401, PLC0415
    except ImportError as exc:  # pragma: no cover - a build without TechDraw
        raise _fail("drawings need the TechDraw module, which this FoamCAD does not provide (%s)" % exc) from None


def _set_prop(obj, name, value, doc=""):
    if name not in obj.PropertiesList:
        obj.addProperty("App::PropertyString", name, "FoamCAD", doc or name)
    if getattr(obj, name) != value:
        setattr(obj, name, value)


def _typed(ctx, name, type_id, what):
    obj = _h()._object(ctx, str(name))
    if not obj.isDerivedFrom(type_id):
        raise _fail("%s: %s is not %s (it is %s)" % (ctx.command.command_id, obj.Name, what, obj.TypeId))
    return obj


def _sheet_size(page):
    tpl = page.Template
    if tpl is None:
        raise _fail("sheet %s has no template" % page.Name)
    return _num(tpl.Width), _num(tpl.Height)


def _projection(page):
    text = str(getattr(page, "ProjectionType", "First angle")).lower()
    return "third" if text.startswith("third") else "first"


def _model_objects(ctx, spec):
    names = [spec] if isinstance(spec, str) else list(spec)
    if not names:
        raise _fail("%s: source needs at least one model object" % ctx.command.command_id)
    objects = []
    for name in names:
        obj = _h()._object(ctx, str(name))
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull() or not shape.Edges:
            raise _fail("%s: %s has no geometry to draw" % (ctx.command.command_id, obj.Name))
        objects.append(obj)
    return objects


def _union_box(objects):
    boxes = [o.Shape.BoundBox for o in objects]
    return (min(b.XMin for b in boxes), min(b.YMin for b in boxes), min(b.ZMin for b in boxes),
            max(b.XMax for b in boxes), max(b.YMax for b in boxes), max(b.ZMax for b in boxes))


def _vec(v):
    return (v.x, v.y, v.z)


def _record(ctx, obj):
    _h()._record(ctx, obj)


PENDING_MESSAGE = "it is still being drawn; try again when it shows on the sheet"
#: Artifact naming the views a drawing operation in the GUI process left to TechDraw's own drawing thread (BUG-4262).
PENDING_ARTIFACT = "drawing_pending"


class GeometryPending(Exception):
    """The view's hidden-line removal is still running in this (GUI) process.  Code ``GEOMETRY_PENDING``, retryable."""

    code = "GEOMETRY_PENDING"
    retryable = True


def _gui_up():
    try:
        import FoamApp  # noqa: PLC0415
    except ImportError:  # plain CPython
        return False
    return bool(getattr(FoamApp, "GuiUp", False))


#: Set by the GUI (``drawing_ready.recompute_later``): recompute a view once TechDraw is done with it.
RECOMPUTE_LATER = None


def recompute_view(view):
    """BUG-4929: recompute a view that was changed. TechDraw drops a recompute while the view is still being drawn (in
    the GUI, right after the document's own recompute), and the change would not show: then it is done later."""
    if RECOMPUTE_LATER is not None and _gui_up() and view_state(view) == "pending":
        RECOMPUTE_LATER(view)
    else:
        view.recompute()


def view_state(view, gui=None):
    """``"ready"``, ``"empty"`` or ``"pending"``: whether the view's hidden-line removal (HLR) has produced its edges.

    BUG-4262: in the GUI process TechDraw always runs HLR on its own thread and reports back through the event loop
    (drawing handlers no longer force it inline, which froze the window), so a view can still be drawing, with no
    edges or with the previous ones, when a handler or the GUI looks at it. ``waitingForResult()`` (FoamCAD's
    TechDraw binding) says so; on a build without it a GUI view with no edges counts as still drawing. A headless
    process (a pool worker, ``FoamCADCmd``) runs HLR inline, so there no edges means the view is empty. ``gui``
    overrides the process check (the GUI's own callers pass True).
    """
    edges = view.getVisibleEdges()
    if not (_gui_up() if gui is None else gui):
        return "ready" if edges else "empty"
    probe = getattr(view, "waitingForResult", None)
    waiting = None
    if callable(probe):
        try:
            waiting = bool(probe())
        except Exception:  # noqa: BLE001 - a view that cannot say is treated as one without the binding
            waiting = None
    if waiting:
        return "pending"
    if edges:
        return "ready"
    return "empty" if waiting is False else "pending"


def await_geometry(view):
    """Check that the view's hidden-line removal has finished; never waits. A view still drawing in this (GUI)
    process raises ``GeometryPending``; an empty one returns (the caller decides what empty means)."""
    if view_state(view) == "pending":
        raise GeometryPending(view.Name)


def _await_view(ctx, view):
    """``await_geometry`` for a handler that reads a view's drawn edges: a view still drawing becomes a failed
    receipt that says what to do (the scheduler holds GUI-process drawing operations until views settle)."""
    try:
        await_geometry(view)
    except GeometryPending:
        raise _fail("%s: view %s has no finished drawing yet; %s"
                    % (ctx.command.command_id, view.Name, PENDING_MESSAGE)) from None


def _note_pending(ctx, view):
    """Name ``view`` in the result's ``drawing_pending`` artifact: the GUI checks it once TechDraw has drawn it."""
    for item in ctx.artifacts:
        if item.kind == PENDING_ARTIFACT:
            if view.Name not in item.payload["views"]:
                item.payload["views"].append(view.Name)
            return
    ctx.artifacts.append(_artifact(PENDING_ARTIFACT, {"views": [view.Name]}))


EMPTY_ADVICE = "check the source objects are solids or faces"
#: BUG-4430: why a view of edges drew nothing: every source edge is a straight line along the view direction.
END_ON_ADVICE = ("from this direction every edge of its source is a straight line pointing at the viewer, which "
                 "draws as a point; choose another direction")


def _xyz(p):
    return (float(p.x), float(p.y), float(p.z))


def _source_shape(obj):
    """The source's shape where TechDraw takes it from (placed in the model, links followed)."""
    try:
        import Part  # noqa: PLC0415

        return Part.getShape(obj)
    except Exception:  # noqa: BLE001 - plain CPython, or an object Part cannot shape
        return getattr(obj, "Shape", None)


def seen_end_on(view, tol=1e-6):
    """BUG-4430: whether every edge of the view's sources is straight and parallel to the view direction, so the
    hidden-line projection has no edge to draw (a sketch line drawn straight away from the viewer, for example)."""
    try:
        d = _xyz(view.Direction)
        sources = list(view.Source)
    except Exception:  # noqa: BLE001 - not a part view
        return False
    norm = sum(c * c for c in d) ** 0.5
    if not norm or not sources:
        return False
    d = tuple(c / norm for c in d)
    seen = 0
    for source in sources:
        shape = _source_shape(source)
        if shape is None or shape.isNull():
            continue
        for edge in shape.Edges:
            points = [_xyz(p) for p in edge.discretize(5)]
            for p in points[1:]:
                v = tuple(a - b for a, b in zip(p, points[0]))
                cross = (v[1] * d[2] - v[2] * d[1], v[2] * d[0] - v[0] * d[2], v[0] * d[1] - v[1] * d[0])
                if sum(c * c for c in cross) ** 0.5 > tol:
                    return False
            seen += 1
    return seen > 0


def empty_advice(view):
    """What to tell the user about a finished view with no visible edges (BUG-4430: the cause it can name)."""
    return END_ON_ADVICE if seen_end_on(view) else EMPTY_ADVICE


def _check_view(ctx, view):
    """A view that drew nothing is a failure of the request, not a blank sheet.

    BUG-4262: a view still drawing on TechDraw's thread (GUI process) is not waited for; it is named in the
    ``drawing_pending`` artifact and the GUI reports it if it ends up with no visible edges (Gui/drawing_ready.py).
    """
    if _deferred(ctx):
        return
    if "Invalid" in (view.State or ()):
        raise _fail("%s: view %s failed to recompute (%s)" % (ctx.command.command_id, view.Name, view.State))
    state = view_state(view)
    if state == "pending":
        _note_pending(ctx, view)
        return
    if state == "empty":
        raise _fail("%s: view %s has no visible edges; %s"
                    % (ctx.command.command_id, view.Name, empty_advice(view)))


def edge_count(view):
    """The number of visible edges of a view for a result artifact; None while it is still drawing (BUG-4262)."""
    return None if view_state(view) == "pending" else len(view.getVisibleEdges())


# ------------------------------------------------------------------ sheets


def _symbol_for(path, projection):
    """BUG-5162: the stock ISO title blocks draw the first-angle symbol only. For a third-angle sheet, the template
    to use instead: a copy whose circles stand left of the cone (they change places; the cone keeps its direction)."""
    if projection != "third":
        return path
    with open(path, encoding="utf-8") as handle:
        text = handle.read()
    if 'id="first_angle_trapezoid"' not in text:
        return path
    for name, shift in (("trapezoid", 12), ("inner circle", -12), ("outer circle", -12), ("vertical", -12)):
        text = text.replace('id="first_angle_%s"' % name, 'id="first_angle_%s" transform="translate(%d,0)"' % (name, shift))
    copy = os.path.join(tempfile.mkdtemp(prefix="foamcad-sheet-"), os.path.basename(path))
    with open(copy, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)
    return copy


def new_sheet(ctx) -> None:
    """DRAWING.NEW_SHEET: a drawing page with a stock template."""
    import FoamApp  # noqa: PLC0415

    H = _h()
    _td()
    params = ctx.command.params
    doc = H._doc(ctx)
    choice = params.get("template", M.DEFAULT_TEMPLATE)
    if choice not in M.TEMPLATES:
        raise _fail("%s: unknown template %r; choose one of %s" % (OP_SHEET, choice, ", ".join(M.TEMPLATES)))
    path = os.path.join(FoamApp.getResourceDir(), "Mod", "TechDraw", "Templates", *M.TEMPLATES[choice].split("/"))
    if not os.path.isfile(path):
        raise _fail("%s: the stock TechDraw template %s is missing from this installation (%s)"
                    % (OP_SHEET, choice, path))
    projection = params.get("projection") or ("third" if M.TEMPLATES[choice].startswith("ASME") else "first")
    if projection not in M.PROJECTIONS:
        raise _fail("%s: projection must be 'first' or 'third'" % OP_SHEET)
    name = params.get("name", "Drawing")
    page = doc.addObject(PAGE, name)
    template = doc.addObject("TechDraw::DrawSVGTemplate", "%sTemplate" % page.Name)
    template.Template = _symbol_for(path, projection)
    page.Template = template
    from . import titleblock as TB  # noqa: PLC0415

    fields, changed = TB.cleared_stock(dict(getattr(template, "EditableTexts", None) or {}))
    if changed:
        template.EditableTexts = fields
    page.ProjectionType = M.PROJECTION_TEXT[projection]
    page.Label = name
    _set_prop(page, "FcTemplate", choice)
    H._recompute(ctx, page)
    width, height = _sheet_size(page)
    _record(ctx, page)
    _record(ctx, template)
    ctx.artifacts.append(_artifact("drawing_sheet", {
        "sheet": page.Name, "template_object": template.Name, "template": choice,
        "width_mm": width, "height_mm": height, "projection": projection}))


# ------------------------------------------------------------------ views


def base_view(ctx) -> None:
    """DRAWING.VIEW.BASE: a base orthographic (or isometric) view of model objects."""
    H = _h()
    _td()
    params = ctx.command.params
    doc = H._doc(ctx)
    page = _typed(ctx, H._require(ctx, "sheet"), PAGE, "a drawing sheet")
    assembly = None
    if params.get("assembly") is not None:
        from . import assembly_handlers as AH  # noqa: PLC0415

        assembly = AH._assembly(ctx, params["assembly"])
        shown = AH.drawn_members(assembly)
        if not shown:
            raise _fail("%s: assembly %s shows no parts to draw (it is empty, or its active configuration hides "
                        "all of them)" % (OP_BASE, assembly.Name))
        sources = _model_objects(ctx, [o.Name for o in shown])
    else:
        sources = _model_objects(ctx, H._require(ctx, "source"))
    KL.refuse(ctx, sources if assembly is None else [assembly])
    direction = params.get("direction", "front")
    if direction not in M.BASE_VIEWS:
        raise _fail("%s: unknown direction %r; choose one of %s" % (OP_BASE, direction, ", ".join(M.BASE_VIEWS)))
    vec, xvec = M.BASE_VIEWS[direction]
    box = _union_box(sources)
    width, height, depth = M.projected_extent(box, vec, xvec)
    sheet = _sheet_size(page)
    projection = _projection(page)
    scale = params.get("scale")
    if scale is None:
        scale = M.fit_scale((width, height, depth), sheet)
    else:
        from ..cad.units import UnitError, to_scalar  # noqa: PLC0415
        try:
            scale = float(to_scalar(scale, bare_ok=True))
        except UnitError as exc:
            raise _fail("%s: scale: %s" % (OP_BASE, exc)) from None
        if not scale > 0:
            raise _fail("%s: scale must be greater than zero" % OP_BASE)
    if params.get("x") is not None and params.get("y") is not None:
        cx, cy = _mm(ctx, params["x"], "x"), _mm(ctx, params["y"], "y")
    elif params.get("x") is not None or params.get("y") is not None:
        raise _fail("%s: give both x and y, or neither to centre the view set on the sheet" % OP_BASE)
    else:
        cx, cy = M.default_base_position(projection, (width * scale, height * scale), depth * scale, sheet)
    if not (0 <= cx <= sheet[0] and 0 <= cy <= sheet[1]):
        raise _fail("%s: position (%g, %g) mm is off the %g x %g mm sheet" % (OP_BASE, cx, cy, sheet[0], sheet[1]))
    import FoamApp  # noqa: PLC0415

    view = doc.addObject(VIEW, params.get("name", "View"))
    page.addView(view)
    view.Source = sources
    view.Direction = FoamApp.Vector(*vec)
    view.XDirection = FoamApp.Vector(*xvec)
    view.ScaleType = "Custom"
    view.Scale = scale
    view.X, view.Y = cx, cy
    view.HardHidden = bool(params.get("hidden_lines", False))
    _set_prop(view, "FcRole", "base")
    _set_prop(view, "FcDirection", direction)
    if assembly is not None:
        _set_prop(view, "FcAssembly", assembly.Name)
    H._recompute(ctx, view)
    _check_view(ctx, view)
    _record(ctx, view)
    from . import titleblock as TB  # noqa: PLC0415 - D6: the title block reads the part properties

    title_block = TB.fill_sheet(page, sources, first_only=True)
    ctx.artifacts.append(_artifact("drawing_view", {
        "view": view.Name, "sheet": page.Name, "role": "base", "direction": direction,
        "scale": scale, "scale_text": M.scale_text(scale), "x_mm": cx, "y_mm": cy,
        "width_mm": width * scale, "height_mm": height * scale, "projection": projection,
        "source": [o.Name for o in sources], "title_block": title_block}))


def follow_scale(view, base):
    """F-8-4: from now on ``view`` keeps its size against its ``base`` view when that one's scale changes; a scale typed
    on ``view`` (CAD.FEATURE.SET) ends that."""
    factor = _num(view.Scale) / _num(base.Scale)
    times = "" if abs(factor - 1.0) < 1e-9 else " * %.12g" % factor
    try:
        view.setExpression("Scale", "%s.Scale%s" % (base.Name, times))
    except RuntimeError:  # a name that is a unit or a constant (F, A, pi) is no reference: by its label
        label = base.Label.replace("\\", "\\\\").replace(">", "\\>")
        view.setExpression("Scale", "<<%s>>.Scale%s" % (label, times))


def projected_view(ctx) -> None:
    """DRAWING.VIEW.PROJECTED: a neighbour of a base view, placed by the sheet's projection angle."""
    import FoamApp  # noqa: PLC0415

    H = _h()
    _td()
    params = ctx.command.params
    doc = H._doc(ctx)
    base = _typed(ctx, H._require(ctx, "base"), VIEW, "a drawing view")
    which = H._require(ctx, "direction")
    if which not in M.PROJECTED_VIEWS:
        raise _fail("%s: unknown projected view %r; choose one of %s" % (OP_PROJECTED, which, ", ".join(M.PROJECTED_VIEWS)))
    page = base.findParentPage()
    if page is None:
        raise _fail("%s: view %s is not on a sheet" % (OP_PROJECTED, base.Name))
    for other in doc.Objects:
        if (getattr(other, "FcRole", "") == "projected" and other.FcBase == base.Name  # F-8-5: only those have a side
                and other.FcSide == which):
            raise _fail("%s: %s already has a %s view (%s); delete it first or pick another direction"
                        % (OP_PROJECTED, base.Name, which, other.Name))
    gap = _mm(ctx, params["gap"], "gap") if params.get("gap") is not None else M.VIEW_GAP_MM
    if not gap >= 0:
        raise _fail("%s: gap cannot be negative" % OP_PROJECTED)
    base_vec, base_x = _vec(base.Direction), _vec(base.XDirection)
    vec, xvec = M.projected_frame(base_vec, base_x, which)
    KL.refuse(ctx, KL.sources(base))
    sources = list(base.Source)
    box = _union_box(sources)
    scale = _num(base.Scale)
    b_w, b_h, _ = M.projected_extent(box, base_vec, base_x)
    n_w, n_h, _ = M.projected_extent(box, vec, xvec)
    dx, dy = M.neighbour_offset(_projection(page), which, (b_w * scale, b_h * scale), (n_w * scale, n_h * scale), gap)
    cx, cy = _num(base.X) + dx, _num(base.Y) + dy
    sheet = _sheet_size(page)
    if not (0 <= cx - n_w * scale / 2 and cx + n_w * scale / 2 <= sheet[0]
            and 0 <= cy - n_h * scale / 2 and cy + n_h * scale / 2 <= sheet[1]):
        ctx.warnings.append("%s: the %s view runs off the %g x %g mm sheet; use a smaller scale or a larger sheet"
                            % (OP_PROJECTED, which, sheet[0], sheet[1]))
    view = doc.addObject(VIEW, params.get("name", "%s_%s" % (base.Name, which.capitalize())))
    page.addView(view)
    view.Source = sources
    view.Direction = FoamApp.Vector(*vec)
    view.XDirection = FoamApp.Vector(*xvec)
    view.ScaleType = "Custom"
    view.Scale = scale
    follow_scale(view, base)
    view.X, view.Y = cx, cy
    view.HardHidden = bool(base.HardHidden)
    _set_prop(view, "FcRole", "projected")
    _set_prop(view, "FcBase", base.Name)
    _set_prop(view, "FcSide", which)
    if "FcAssembly" in base.PropertiesList and base.FcAssembly:
        _set_prop(view, "FcAssembly", base.FcAssembly)
    H._recompute(ctx, view)
    _check_view(ctx, view)
    _record(ctx, view)
    ctx.artifacts.append(_artifact("drawing_view", {
        "view": view.Name, "sheet": page.Name, "role": "projected", "base": base.Name, "direction": which,
        "scale": scale, "x_mm": cx, "y_mm": cy, "width_mm": n_w * scale, "height_mm": n_h * scale,
        "projection": _projection(page), "source": [o.Name for o in sources]}))


# ------------------------------------------------------------------ dimensions


def _geom_name(edge):
    return type(edge.Curve).__name__


def _edge_ends(edge, geom, shape=None):
    """JSON of what a split / merge is judged by: a line's end points, a circle's centre.

    With the ``shape`` the edge belongs to, a line also records how many collinear edges touched it (BUG-710), and
    every edge records its repeat pattern (offsets to look-alike edges, C3-identity) so a removed member of a
    pattern is never taken for its sibling.
    """
    peers = None
    if shape is not None:
        from ..semantic.identity import edge_lookalike_offsets  # noqa: PLC0415

        mine = _edge_sig(edge)
        peers = edge_lookalike_offsets(mine, [_edge_sig(e) for e in shape.Edges if not e.isSame(edge)])
    if geom == "Line":
        p0, p1 = _vec(edge.valueAt(edge.FirstParameter)), _vec(edge.valueAt(edge.LastParameter))
        count = None
        if shape is not None:
            others = [(_vec(e.valueAt(e.FirstParameter)), _vec(e.valueAt(e.LastParameter)))
                      for e in shape.Edges if _geom_name(e) == "Line"]
            count = M.collinear_neighbours(p0, p1, others)
        return M.ends_json(p0=p0, p1=p1, neighbours=count, peers=peers)
    if geom.startswith("Circle"):
        return M.ends_json(center=_vec(edge.Curve.Center), peers=peers)
    return M.ends_json(peers=peers)


def _edge_identity(shape, edge_name):
    """(mapped element name, JSON signature, geometry name, JSON ends) of ``shape.<edge_name>``."""
    edge = shape.getElement(edge_name)
    geom = _geom_name(edge)
    mapped = ""
    try:
        mapped = shape.getElementName(edge_name, 1) or ""
    except Exception:  # noqa: BLE001 - a shape without an element map has no mapped names
        pass
    if ";" not in mapped:
        mapped = ""
    mid = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)
    radius = edge.Curve.Radius if geom.startswith("Circle") else None
    return mapped, M.edge_signature(geom, _vec(mid), edge.Length, radius), geom, _edge_ends(edge, geom, shape)


def _sheet_xy(ctx):
    """(x, y) sheet mm the command gives, None without either; one alone is refused (BUG-4869: it was ignored)."""
    given = [key for key in ("x", "y") if ctx.command.params.get(key) is not None]
    if not given:
        return None
    if len(given) == 1:
        raise _fail("%s: give both x and y (sheet mm), or neither; only %s was given" % (ctx.command.command_id, given[0]))
    return tuple(_mm(ctx, ctx.command.params[key], key) for key in given)


def _model_ref(ctx, text):
    """PLAN-021 A5-20: a pick on the sheet (``View001.Edge3``) as the model reference it draws; others pass."""
    from . import sheet_refs as SR  # noqa: PLC0415

    parsed = SR.parse_sheet_ref(text)
    if parsed is None:
        return text
    obj = _h()._doc(ctx).getObject(parsed[0])
    if obj is None or not str(getattr(obj, "TypeId", "")).startswith("TechDraw::") or not hasattr(obj, "Source"):
        return text
    try:
        return SR.resolve(obj, parsed[1], parsed[2])
    except SR.SheetRefError as exc:
        raise _fail("%s: %s: %s" % (ctx.command.command_id, text, exc)) from None  # the op that asked


def _place_on_sheet(ctx, dim, view):
    """PLAN-021 A5-20: ``x``/``y`` (sheet mm) put the dimension text where the user clicked on the sheet."""
    at = _sheet_xy(ctx)
    if at is None:
        return
    ox, oy = _view_origin(view)
    dim.X, dim.Y = at[0] - ox, at[1] - oy


def _drawn_source(view, source):
    """The object of ``view`` a dimension reference on ``source`` measures: ``source`` itself, or the PartDesign Body
    whose Tip it is (W7-X22: CAD.HOLE now builds a Body by default, BUG-3023; the view draws the Body, whose shape
    is its Tip's, edge for edge, so "Drilled.Edge5" names Body's Edge5). Anything else is refused."""
    sources = list(view.Source)
    if source in sources:
        return source
    for drawn in sources:
        tip = getattr(drawn, "Tip", None) if getattr(drawn, "TypeId", "") == "PartDesign::Body" else None
        if tip is not None and tip.Name == source.Name:
            return drawn
    raise _fail("%s: %s is not drawn in view %s (its sources are %s); dimension an edge of a drawn object"
                % (OP_DIMENSION, source.Name, view.Name, ", ".join(o.Name for o in sources) or "none"))


def _ref_record(ctx, view, text, role):
    """Identity record of one dimension reference (an edge or a vertex of a model object drawn in ``view``)."""
    H = _h()
    try:
        source_name, name, what, index = M.parse_ref(_model_ref(ctx, text))
    except M.DrawingError as exc:
        raise _fail("%s: %s" % (OP_DIMENSION, exc)) from None
    source = _drawn_source(view, H._object(ctx, source_name))
    shape = getattr(source, "Shape", None)
    count = 0 if shape is None or shape.isNull() else len(shape.Edges if what == "Edge" else shape.Vertexes)
    if index > count:
        raise _fail("%s: %s has no %s %s (%s)" % (OP_DIMENSION, source.Name, what.lower(), name, role))
    return _record_of(source, shape, name, what)


def _record_of(source, shape, name, what):
    mapped = ""
    try:
        mapped = shape.getElementName(name, 1) or ""
    except Exception:  # noqa: BLE001 - a shape without an element map has no mapped names
        pass
    if ";" not in mapped:
        mapped = ""
    if what == "Vertex":
        point = shape.getElement(name).Point
        return {"source": source.Name, "name": name, "type": "Vertex", "mapped": mapped, "geom": "Vertex",
                "sig": M.vertex_signature(_vec(point)), "ends": ""}
    _mapped, signature, geom, ends = _edge_identity(shape, name)
    return {"source": source.Name, "name": name, "type": "Edge", "mapped": mapped, "geom": geom, "sig": signature,
            "ends": ends}


def _line_direction(source, name):
    edge = source.Shape.getElement(name)
    if _geom_name(edge) != "Line":
        return None
    v = edge.valueAt(edge.LastParameter) - edge.valueAt(edge.FirstParameter)
    v.normalize()
    return v


def dimension(ctx) -> None:
    """DRAWING.DIMENSION: a length, radius, diameter, horizontal, vertical, two-reference distance or angle
    dimension on model edges / vertices, shown in a view."""
    H = _h()
    _td()
    params = ctx.command.params
    doc = H._doc(ctx)
    view = _typed(ctx, H._require(ctx, "view"), VIEW, "a drawing view")
    requested = params.get("kind", "auto")
    if requested not in M.PAIR_KINDS:
        return _single_edge_dimension(ctx, view)
    kind = M.kind_for("", requested)
    first = _ref_record(ctx, view, H._require(ctx, "edge"), "edge")
    second = None
    if params.get("edge2"):
        second = _ref_record(ctx, view, params["edge2"], "edge2")
    elif kind in M.NEEDS_SECOND:
        raise _fail("%s: a %s dimension measures between two references; pass edge2 (Object.EdgeN or Object.VertexN)"
                    % (OP_DIMENSION, kind))
    elif first["type"] != "Edge":
        raise _fail("%s: a single vertex has no extent; pass edge2 for the other end or pick an edge" % OP_DIMENSION)
    records = [first] + ([second] if second else [])
    if kind == "angle":
        bad = [r for r in records if r["type"] != "Edge" or r["geom"] != "Line"]
        if bad:
            raise _fail("%s: an angle needs two straight edges; %s is not one" % (OP_DIMENSION, bad[0]["name"]))
        d1 = _line_direction(doc.getObject(first["source"]), first["name"])
        d2 = _line_direction(doc.getObject(second["source"]), second["name"])
        if d1.cross(d2).Length < 1e-9:
            raise _fail("%s: the edges %s and %s are parallel, so they make no angle; use kind distance for the "
                        "gap between them" % (OP_DIMENSION, first["name"], second["name"]))
    measure = params.get("measure") or ("true" if kind == "angle" else "projected")
    if measure not in M.MEASURES:
        raise _fail("%s: measure must be one of %s" % (OP_DIMENSION, ", ".join(M.MEASURES)))
    page = view.findParentPage()
    dim = doc.addObject(DIMENSION, params.get("name", "Dimension"))
    page.addView(dim)
    dim.Type = M.DIMENSION_TYPES[kind]
    dim.MeasureType = "True" if measure == "true" else "Projected"
    dim.References3D = [(doc.getObject(r["source"]), r["name"]) for r in records]
    dim.References2D = [(view, "")]
    if measure == "true":
        _set_prop(dim, REAL_DISTANCE, "1")
    _store_tracking(dim, kind, records)
    tolerance = _apply_tolerance(ctx, dim)
    _place_on_sheet(ctx, dim, view)
    H._recompute(ctx, dim)
    value = None
    if not _deferred(ctx):
        if "Invalid" in (dim.State or ()):
            raise _fail("%s: the dimension failed to recompute (%s); check that the references can be measured "
                        "together in this view" % (OP_DIMENSION, dim.State))
        value = _num(dim.getRawValue())
        if not value > 1e-9:
            raise _fail("%s: the %s dimension of %s measures 0 in this view; pick references that are apart in it "
                        "(a %s measures what is visible, not the 3D length)"
                        % (OP_DIMENSION, kind, ", ".join(r["name"] for r in records), kind))
    _record(ctx, dim)
    ctx.artifacts.append(_artifact("drawing_dimension", {
        "dimension": dim.Name, "view": view.Name, "sheet": page.Name, "kind": kind,
        "edge": "%s.%s" % (first["source"], first["name"]),
        "edge2": None if second is None else "%s.%s" % (second["source"], second["name"]),
        "measure": measure, "value_mm": value, "text": dim.getText() if value is not None else None,
        "persistent_name": all(bool(r["mapped"]) for r in records), "status": M.STATUS_OK,
        "tolerance": _tolerance_payload(tolerance)}))


def _store_tracking(dim, kind, records):
    import json  # noqa: PLC0415

    first = records[0]
    for key, value in (("FcSource", first["source"]), ("FcEdge", first["name"]), ("FcMapped", first["mapped"]),
                       ("FcGeom", first["geom"]), ("FcKind", kind), ("FcSig", first["sig"]), ("FcStatus", M.STATUS_OK),
                       ("FcReason", ""), ("FcLabel", ""), ("FcFormat", ""), ("FcArbitrary", ""),
                       ("FcEnds", first["ends"]), ("FcIdentity", "same"), ("FcCandidates", "")):
        _set_prop(dim, key, value)
    if kind in M.PAIR_KINDS:
        _set_prop(dim, "FcRefs", json.dumps(records))


def _apply_tolerance(ctx, dim):
    params = ctx.command.params
    if params.get("tol_plus") is None and params.get("tol_minus") is None:
        return None
    from . import bom as BOM  # noqa: PLC0415

    try:
        # BUG-2800: a one-sided tolerance leaves the other side out; it is 0 mm, not a bare int 0 for to_mm
        over, under, equal = BOM.tolerance_pair(*(
            0.0 if params.get(key) is None else _mm(ctx, params[key], key) for key in ("tol_plus", "tol_minus")))
    except M.DrawingError as exc:
        raise _fail("%s: %s" % (OP_DIMENSION, exc)) from None
    dim.EqualTolerance = equal
    dim.OverTolerance = over
    if not equal:
        dim.UnderTolerance = under
    _set_prop(dim, "FcTolerance", "%g,%g" % (over, under))
    return over, under, equal


def _tolerance_payload(tolerance):
    return None if tolerance is None else {"plus_mm": tolerance[0], "minus_mm": tolerance[1], "symmetric": tolerance[2]}


def _single_edge_dimension(ctx, view) -> None:
    """The original one-edge dimension (length, radius, diameter)."""
    H = _h()
    params = ctx.command.params
    doc = H._doc(ctx)
    try:
        source_name, edge_name, index = M.parse_edge(_model_ref(ctx, H._require(ctx, "edge")))
    except M.DrawingError as exc:
        raise _fail("%s: %s" % (OP_DIMENSION, exc)) from None
    source = _drawn_source(view, H._object(ctx, source_name))
    shape = getattr(source, "Shape", None)
    if shape is None or shape.isNull() or index > len(shape.Edges):
        raise _fail("%s: %s has no edge %s" % (OP_DIMENSION, source.Name, edge_name))
    mapped, signature, geom, ends = _edge_identity(shape, edge_name)
    try:
        kind = M.kind_for(geom, params.get("kind", "auto"))
    except M.DrawingError as exc:
        raise _fail("%s: %s" % (OP_DIMENSION, exc)) from None
    page = view.findParentPage()
    dim = doc.addObject(DIMENSION, params.get("name", "Dimension"))
    page.addView(dim)
    dim.Type = M.DIMENSION_TYPES[kind]
    dim.MeasureType = "True"
    dim.References3D = [(source, edge_name)]
    dim.References2D = [(view, "")]
    _store_tracking(dim, kind, [{"source": source.Name, "name": edge_name, "type": "Edge", "mapped": mapped,
                                 "geom": geom, "sig": signature, "ends": ends}])
    tolerance = _apply_tolerance(ctx, dim)
    _place_on_sheet(ctx, dim, view)
    H._recompute(ctx, dim)
    value = None
    if not _deferred(ctx):
        if "Invalid" in (dim.State or ()):
            raise _fail("%s: the dimension failed to recompute (%s)" % (OP_DIMENSION, dim.State))
        value = _num(dim.getRawValue())
        if not value > 1e-9:
            raise _fail("%s: a %s dimension of %s.%s measures 0 in this view" % (OP_DIMENSION, kind, source.Name, edge_name))
    _record(ctx, dim)
    ctx.artifacts.append(_artifact("drawing_dimension", {
        "dimension": dim.Name, "view": view.Name, "sheet": page.Name, "kind": kind, "edge": "%s.%s" % (source.Name, edge_name),
        "value_mm": value, "text": dim.getText() if value is not None else None,
        "persistent_name": bool(mapped), "status": M.STATUS_OK, "tolerance": _tolerance_payload(tolerance)}))


def is_tracked_dimension(obj):
    return getattr(obj, "TypeId", "") == DIMENSION and "FcSource" in obj.PropertiesList


def has_tracked(objects):
    """True when any of ``objects`` is something ``refresh_document`` keeps honest (dimensions, assembly drawings)."""
    for obj in objects:
        if is_tracked_dimension(obj):
            return True
        names = getattr(obj, "PropertiesList", ())
        if "FcRole" in names and obj.FcRole in ("bom", "balloon", "detail", "hatch"):
            return True
        if "FcAssembly" in names and obj.FcAssembly:
            return True
        if "FcPlace" in names:
            return True  # F-8-2: a section, break, detail or auxiliary view goes along with its part
        if ("FcRefs" in names and obj.FcRefs) or ("FcMarks" in names and obj.FcMarks):
            return True  # BUG-4881: a sheet with only notes, callouts, symbols or centre marks was never brought up to date
    return False


def tracked_dimensions(doc, sheet=None):
    found = [o for o in doc.Objects if is_tracked_dimension(o)]
    if sheet is not None:
        found = [o for o in found if sheet in [v.Name for v in _parents(o)]]
    return found


def _parents(obj):
    return [p for p in (getattr(obj, "InList", None) or []) if p.TypeId == PAGE]


def _edge_sig(edge):
    """``EdgeSig`` of a live model edge."""
    from ..semantic.identity import EdgeSig  # noqa: PLC0415

    geom = _geom_name(edge)
    first, last = edge.FirstParameter, edge.LastParameter
    round_ = geom.startswith("Circle")
    return EdgeSig(geom=geom, mid=_vec(edge.valueAt((first + last) / 2.0)), length=float(edge.Length),
                   radius=float(edge.Curve.Radius) if round_ else None,
                   p0=_vec(edge.valueAt(first)) if geom == "Line" else None,
                   p1=_vec(edge.valueAt(last)) if geom == "Line" else None,
                   center=_vec(edge.Curve.Center) if round_ else None)


def _lost(reason):
    return {"state": "dangling", "edge": None, "reason": reason, "identity": "lost", "candidates": [], "follow": False}


def resolve_identity(doc, dim):
    """Decide what a tracked dimension's edge is now.

    ``state`` is ``ok`` (``edge`` is the edge to measure), ``review`` (split / merged / several look-alikes:
    ``candidates`` lists the edges, none is picked) or ``dangling``.  The classification is the edge twin of
    ``foamcad.semantic.identity.classify_references``: only SAME and MOVED are applied by themselves.
    """
    from ..semantic.identity import RefStatus, _edge_same, classify_edge_reference  # noqa: PLC0415

    source = doc.getObject(dim.FcSource)
    if source is None:
        return _lost("model object %s no longer exists" % dim.FcSource)
    shape = getattr(source, "Shape", None)
    if shape is None or shape.isNull():
        return _lost("%s has no shape" % source.Name)
    edges = shape.Edges
    old = M.edge_sig_from_text(dim.FcSig, getattr(dim, "FcEnds", ""))
    mapped = dim.FcMapped
    trusted = None
    mapped_gone = False
    if mapped:
        try:
            found = shape.getElementName(mapped)
        except Exception:  # noqa: BLE001 - an unresolvable name is simply gone
            found = ""
        if re.fullmatch(r"Edge[0-9]+", found or "") and int(found[4:]) <= len(edges):
            trusted = found
        else:
            mapped_gone = True
    if trusted is not None and old is not None and _edge_same(old, _edge_sig(edges[int(trusted[4:]) - 1])):
        return {"state": "ok", "edge": trusted, "reason": "", "identity": "same", "candidates": [], "follow": False}
    if old is None:  # unreadable signature: only the persistent name can speak
        if trusted is None:
            return _lost("the edge %s of %s was removed by a model change" % (dim.FcEdge, source.Name))
        resolution = None
    else:
        live = {"Edge%d" % i: _edge_sig(e) for i, e in enumerate(edges, start=1)}
        resolution = classify_edge_reference(old, live)

    if trusted is not None:
        # The persistent name still resolves, so parametric edits (a longer edge, a moved edge) keep being
        # followed.  Only a split overrides it: the name then covers one piece of several.
        if resolution is None or resolution.status is not RefStatus.SPLIT:
            if _geom_name(edges[int(trusted[4:]) - 1]) != dim.FcGeom:
                return _lost("the edge %s of %s is now a different kind of curve" % (trusted, source.Name))
            return {"state": "ok", "edge": trusted, "reason": "", "identity": "same", "candidates": [], "follow": True}
    elif mapped_gone and resolution.status in (RefStatus.LOST, RefStatus.MOVED):
        # a persistent name says the edge is gone: a look-alike of the same size is not evidence enough
        return _lost("the edge %s of %s was removed by a model change" % (dim.FcEdge, source.Name))
    if resolution.status in (RefStatus.SAME, RefStatus.MOVED):
        name = resolution.candidates[0].key
        if _geom_name(edges[int(name[4:]) - 1]) != dim.FcGeom:
            return _lost("the edge %s of %s is now a different kind of curve" % (name, source.Name))
        return {"state": "ok", "edge": name, "reason": "", "identity": resolution.status.value, "candidates": [],
                "follow": resolution.status is RefStatus.MOVED}
    if resolution.status is RefStatus.LOST:
        return _lost("no edge of %s matches the dimensioned geometry any more" % source.Name)
    names = [c.key for c in resolution.candidates]
    return {"state": "review", "edge": None, "identity": resolution.status.value, "candidates": names, "follow": False,
            "reason": "%s: %s Candidates: %s. Nothing was re-attached; pick the edge to dimension again."
                      % (resolution.status.value.upper(), "; ".join(resolution.reasons), ", ".join(names))}


def resolve_reference(doc, dim):
    """(edge name, '') while the dimension's model edge is known, else (None, why) -- dangling or under review."""
    info = resolve_identity(doc, dim)
    return (info["edge"], "") if info["state"] == "ok" else (None, info["reason"])


def _sync_flag_rendering(dim, status):
    """A dangling caption must not point to stale measured geometry."""
    view = getattr(dim, "ViewObject", None)
    if view is None or not hasattr(view, "RenderingExtent"):
        return False  # Headless vector export already emits captions without stale leaders.
    saved = getattr(dim, "FcFlagRenderingExtent", "")
    if status == M.STATUS_DANGLING:
        if not saved:
            _set_prop(dim, "FcFlagRenderingExtent", str(view.RenderingExtent))
        if str(view.RenderingExtent) != "None":
            view.RenderingExtent = "None"  # TechDraw retains text, clears dimension lines/arrows.
            return True
    elif saved:
        view.RenderingExtent = saved
        _set_prop(dim, "FcFlagRenderingExtent", "")
        return True
    return False


def _flag(dim, state, reason, identity, candidates):
    """Mark a dimension dangling / under review, keeping what it looked like (restored when it resolves again)."""
    import json  # noqa: PLC0415

    status = M.STATUS_REVIEW if state == "review" else M.STATUS_DANGLING
    changed = False
    entering = dim.FcStatus == M.STATUS_OK
    if dim.FcStatus == M.STATUS_OK:
        _set_prop(dim, "FcLabel", dim.Label)
        _set_prop(dim, "FcFormat", dim.FormatSpec)
        _set_prop(dim, "FcArbitrary", "1" if dim.Arbitrary else "")
        dim.Arbitrary = True
        changed = True
    if dim.FcStatus != status:
        _set_prop(dim, "FcStatus", status)
        changed = True
    text = "REVIEW" if status == M.STATUS_REVIEW else "DANGLING"
    label = "%s [%s]" % (dim.FcLabel, status)
    if dim.FormatSpec != text:
        dim.FormatSpec = text
        changed = True
    if dim.Label != label:
        dim.Label = label
        changed = True
    _set_prop(dim, "FcReason", reason)
    _set_prop(dim, "FcIdentity", identity)
    _set_prop(dim, "FcCandidates", json.dumps(candidates))
    if entering:
        _park_flag(dim)
    return _sync_flag_rendering(dim, status) or changed


def _park_flag(dim):
    """BUG-1822: a flagged label is printed on free paper, not on top of the live dimensions it used to sit among."""
    try:
        from . import assembly_handlers as AH  # noqa: PLC0415

        AH.park_flag(dim)
    except Exception:  # noqa: BLE001 - the label stays where it was; the flag text is still printed
        pass


def _unpark_flag(dim):
    """Put the label of a dimension that resolves again back where it was before it was flagged."""
    _sync_flag_rendering(dim, M.STATUS_OK)
    pos = getattr(dim, "FcLabelPos", "")
    if pos:
        try:
            x, y = (float(v) for v in pos.split(","))
            dim.X, dim.Y = x, y
        except (ValueError, TypeError):
            pass
        _set_prop(dim, "FcLabelPos", "")


def _remember(dim, source, name):
    """The dimension followed its edge: keep the edge's new geometry as what it measures."""
    edge = source.Shape.Edges[int(name[4:]) - 1]
    geom = _geom_name(edge)
    mid = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)
    radius = edge.Curve.Radius if geom.startswith("Circle") else None
    _set_prop(dim, "FcSig", M.edge_signature(geom, _vec(mid), edge.Length, radius))
    _set_prop(dim, "FcEnds", _edge_ends(edge, geom, source.Shape))


def _records(dim):
    """The tracked references of a dimension: the ``FcRefs`` list, or the one edge of a classic dimension."""
    import json  # noqa: PLC0415

    text = getattr(dim, "FcRefs", "")
    if text:
        try:
            return json.loads(text)
        except ValueError:
            return []
    return [{"source": dim.FcSource, "name": dim.FcEdge, "type": "Edge", "mapped": dim.FcMapped, "geom": dim.FcGeom,
             "sig": dim.FcSig, "ends": getattr(dim, "FcEnds", "")}]


def _resolve_vertex(doc, rec):
    """Like ``resolve_identity`` for a vertex: a persistent name is followed; otherwise only the one vertex still at
    the remembered position counts -- never a guess."""
    source = doc.getObject(rec["source"])
    if source is None:
        return _lost("model object %s no longer exists" % rec["source"])
    shape = getattr(source, "Shape", None)
    if shape is None or shape.isNull():
        return _lost("%s has no shape" % source.Name)
    old = M.vertex_point(rec["sig"])
    verts = shape.Vertexes

    def at(i):
        p = verts[i - 1].Point
        return (p.x, p.y, p.z)

    def same(i):
        return old is not None and all(abs(a - b) <= 1e-6 for a, b in zip(at(i), old))

    if rec.get("mapped"):
        try:
            found = shape.getElementName(rec["mapped"])
        except Exception:  # noqa: BLE001 - an unresolvable name is simply gone
            found = ""
        if re.fullmatch(r"Vertex[0-9]+", found or "") and int(found[6:]) <= len(verts):
            i = int(found[6:])
            return {"state": "ok", "edge": found, "reason": "", "identity": "same" if same(i) else "moved",
                    "candidates": [], "follow": not same(i)}
        # BUG-3846: an edit taken back renames the vertex; one at the very same point is it, as for an unchanged edge
    hits = [i for i in range(1, len(verts) + 1) if same(i)]
    if len(hits) == 1:
        return {"state": "ok", "edge": "Vertex%d" % hits[0], "reason": "", "identity": "same", "candidates": [],
                "follow": bool(rec.get("mapped"))}   # the record takes the new persistent name
    if rec.get("mapped"):
        return _lost("the vertex %s of %s was removed by a model change" % (rec["name"], source.Name))
    return _lost("no vertex of %s is at the dimensioned position any more" % source.Name)


def _resolve_record(doc, rec):
    if rec.get("type") == "Vertex":
        return _resolve_vertex(doc, rec)
    from types import SimpleNamespace  # noqa: PLC0415

    return resolve_identity(doc, SimpleNamespace(FcSource=rec["source"], FcSig=rec["sig"], FcEnds=rec.get("ends", ""),
                                                 FcMapped=rec.get("mapped", ""), FcEdge=rec["name"],
                                                 FcGeom=rec["geom"]))


def _restore_ok(dim):
    """Undo the dangling / review disguise of a dimension whose references resolve again."""
    if dim.FcStatus == M.STATUS_OK:
        return False
    dim.Arbitrary = bool(dim.FcArbitrary)
    dim.FormatSpec = dim.FcFormat
    dim.Label = dim.FcLabel or dim.Label
    _set_prop(dim, "FcStatus", M.STATUS_OK)
    _set_prop(dim, "FcReason", "")
    _set_prop(dim, "FcCandidates", "")
    _unpark_flag(dim)
    return True


def _refresh_multi(doc, dim):
    """``refresh_dimension`` for a dimension with several tracked references (``FcRefs``)."""
    import json  # noqa: PLC0415

    records = _records(dim)
    infos = [_resolve_record(doc, rec) for rec in records]
    bad = [(rec, info) for rec, info in zip(records, infos) if info["state"] != "ok"]
    changed = False
    value = None
    if bad:
        worst = next((b for b in bad if b[1]["state"] == "dangling"), bad[0])
        reason = "; ".join("%s: %s" % (rec["name"], info["reason"]) for rec, info in bad)
        candidates = next((info["candidates"] for _rec, info in bad if info["state"] == "review"), [])
        state = "dangling" if any(i["state"] == "dangling" for _r, i in bad) else "review"
        changed = _flag(dim, state, reason, worst[1]["identity"], candidates)
        name = None
    else:
        name = infos[0]["edge"]
        refs = []
        for rec, info in zip(records, infos):
            if info["follow"] or info["edge"] != rec["name"]:
                source = doc.getObject(rec["source"])
                rec.clear()
                rec.update(_record_of(source, source.Shape, info["edge"], "Vertex" if info["edge"].startswith("Vertex") else "Edge"))
            refs.append((doc.getObject(rec["source"]), rec["name"]))
        current = [(o.Name, sub) for o, subs in dim.References3D for sub in subs]
        # Rebinding the same names must also rebuild TechDraw's cached 3D measurement.
        if current != [(o.Name, n) for o, n in refs] or dim.FcStatus != M.STATUS_OK:
            dim.References3D = refs
            changed = True
        if json.dumps(records) != getattr(dim, "FcRefs", ""):
            _set_prop(dim, "FcRefs", json.dumps(records))
            _set_prop(dim, "FcEdge", records[0]["name"])
            _set_prop(dim, "FcMapped", records[0]["mapped"])
            _set_prop(dim, "FcSig", records[0]["sig"])
            _set_prop(dim, "FcEnds", records[0]["ends"])
        changed = _restore_ok(dim) or changed
        _set_prop(dim, "FcIdentity", "moved" if any(i["identity"] == "moved" for i in infos) else "same")
        try:
            value = _num(dim.getRawValue())
        except Exception:  # noqa: BLE001 - not computed yet
            value = None
    if changed:
        try:
            dim.recompute()
        except Exception:  # noqa: BLE001 - the next document recompute settles it
            pass
        if name is not None:
            try:
                value = _num(dim.getRawValue())
            except Exception:  # noqa: BLE001
                pass
    flagged = dim.FcStatus != M.STATUS_OK
    cands = [] if name is not None else (json.loads(dim.FcCandidates) if dim.FcCandidates else [])
    return {"dimension": dim.Name, "status": dim.FcStatus, "reason": dim.FcReason, "edge": name,
            "identity": dim.FcIdentity, "candidates": cands, "value_mm": None if flagged else value,
            "changed": changed}


def resolve_dimension(ctx) -> None:
    """DRAWING.DIMENSION.RESOLVE: a person picks which edge a dimension under review measures (BUG-660)."""
    import json  # noqa: PLC0415

    H = _h()
    _td()
    doc = H._doc(ctx)
    dim = _typed(ctx, H._require(ctx, "dimension"), DIMENSION, "a drawing dimension")
    if not is_tracked_dimension(dim):
        raise _fail("%s: %s is not a FoamCAD model dimension; create it with DRAWING.DIMENSION" % (OP_RESOLVE, dim.Name))
    if dim.FcStatus != M.STATUS_REVIEW:
        raise _fail("%s: dimension %s is %s, not under review; only a dimension whose edge was split, merged or "
                    "matched several look-alikes can be resolved (a dangling one needs a new DRAWING.DIMENSION)"
                    % (OP_RESOLVE, dim.Name, dim.FcStatus))
    text = str(_model_ref(ctx, H._require(ctx, "edge")))  # A5-22: a sheet pick names the model edge it draws
    pick = text.split(".")[-1]
    if not re.fullmatch(r"Edge[0-9]+", pick):
        raise _fail("%s: %r is not an edge; pick one of the candidates (EdgeN or Object.EdgeN)" % (OP_RESOLVE, text))
    records = _records(dim)
    infos = [_resolve_record(doc, rec) for rec in records]
    index = ctx.command.params.get("reference")
    if index is None:
        index = next((i for i, info in enumerate(infos) if info["state"] == "review"), None)
    if index is None or not 0 <= int(index) < len(records):
        raise _fail("%s: no reference of %s is under review" % (OP_RESOLVE, dim.Name))
    index = int(index)
    candidates = infos[index]["candidates"]
    if pick not in candidates:
        raise _fail("%s: %s is not a candidate for %s; choose one of %s"
                    % (OP_RESOLVE, pick, records[index]["name"], ", ".join(candidates) or "none"))
    source = doc.getObject(records[index]["source"])
    records[index] = _record_of(source, source.Shape, pick, "Edge")
    first = records[0]
    _set_prop(dim, "FcEdge", first["name"])
    _set_prop(dim, "FcMapped", first["mapped"])
    _set_prop(dim, "FcSig", first["sig"])
    _set_prop(dim, "FcEnds", first["ends"])
    _set_prop(dim, "FcGeom", first["geom"])
    if getattr(dim, "FcRefs", ""):
        _set_prop(dim, "FcRefs", json.dumps(records))
    row = refresh_dimension(doc, dim)
    if row["status"] != M.STATUS_OK:
        raise _fail("%s: %s was chosen but dimension %s is still %s (%s)" % (OP_RESOLVE, pick, dim.Name, row["status"], row["reason"]))
    ctx.modified.append(_ref(dim.Name))
    ctx.artifacts.append(_artifact("drawing_dimension_resolved", {
        "dimension": dim.Name, "edge": "%s.%s" % (source.Name, pick), "value_mm": row["value_mm"],
        "status": row["status"]}))


def refresh_dimension(doc, dim):
    """Re-check one tracked dimension; returns a status dict (``changed`` says if it was edited)."""
    if getattr(dim, "FcRefs", ""):
        return _refresh_multi(doc, dim)
    info = resolve_identity(doc, dim)
    name = info["edge"]
    changed = False
    if info["state"] != "ok":
        changed = _flag(dim, info["state"], info["reason"], info["identity"], info["candidates"])
        value = None
    else:
        source = doc.getObject(dim.FcSource)
        current = [sub for _obj, subs in dim.References3D for sub in subs]
        # Rebinding the same names must also rebuild TechDraw's cached 3D measurement.
        if current != [name] or dim.FcStatus != M.STATUS_OK:
            dim.References3D = [(source, name)]
            _set_prop(dim, "FcEdge", name)
            changed = True
        if dim.FcStatus != M.STATUS_OK:
            dim.Arbitrary = bool(dim.FcArbitrary)
            dim.FormatSpec = dim.FcFormat
            dim.Label = dim.FcLabel or dim.Label
            _set_prop(dim, "FcStatus", M.STATUS_OK)
            _set_prop(dim, "FcReason", "")
            _set_prop(dim, "FcCandidates", "")
            _unpark_flag(dim)
            changed = True
        elif dim.FcEdge != name:
            _set_prop(dim, "FcEdge", name)
        _set_prop(dim, "FcIdentity", info["identity"])
        if info["follow"]:
            _remember(dim, source, name)
        try:
            value = _num(dim.getRawValue())
        except Exception:  # noqa: BLE001 - not computed yet
            value = None
    if changed:
        try:
            dim.recompute()
        except Exception:  # noqa: BLE001 - the next document recompute settles it
            pass
        if name is not None:
            try:
                value = _num(dim.getRawValue())
            except Exception:  # noqa: BLE001
                pass
    flagged = dim.FcStatus != M.STATUS_OK
    return {"dimension": dim.Name, "status": dim.FcStatus, "reason": dim.FcReason, "edge": name,
            "identity": dim.FcIdentity, "candidates": info["candidates"],
            "value_mm": None if flagged else value, "changed": changed}


def refresh_document(doc, sheet=None, extra=None, told=None):
    """Refresh every tracked dimension of the document (or of one sheet).

    Assembly drawings (``assembly_handlers``) are brought up to date first -- views draw the members their
    assembly shows, BOM tables and balloons are re-derived -- so a dimension is judged against the views as
    they are now.  ``extra`` (a dict) receives their status lists under ``views`` / ``boms`` / ``balloons``.  ``told``:
    see ``refresh_assembly_objects``.
    """
    from . import assembly_handlers as AH  # noqa: PLC0415 - assembly_handlers imports this module

    from . import notes as NT  # noqa: PLC0415

    views, boms, balloons = AH.refresh_assembly_objects(doc, sheet, told)
    annotated = NT.refresh_all(doc, sheet)
    if extra is not None:
        extra.update(views=views, boms=boms, balloons=balloons, **annotated)
    return [AH.check_drawn(doc, dim, refresh_dimension(doc, dim)) for dim in tracked_dimensions(doc, sheet)]


def _refresh_named(ctx, doc, sheet=None, moved=(), told=None):
    """``refresh_document`` with everything it changed named in the result; (dimension rows, extra).  ``moved``: views
    whose parts were moved, drawn again too."""
    extra = {}
    rows = refresh_document(doc, sheet, extra, told)
    # BUG-4859: a worker's result carries no edges; the window draws again only the views named here
    names = [row["view"] for row in extra["views"] if row["changed"]]
    names = list(dict.fromkeys([*names, *moved]))
    names += [o.Name for o in doc.Objects if getattr(getattr(o, "BaseView", None), "Name", None) in names
              and o.Name not in names]
    names += [row["dimension"] for row in rows if row["changed"]]
    for key, label in (("boms", "view"), ("balloons", "balloon"), ("callouts", "callout"), ("annotations", "annotation"),
                       ("marks", "view")):
        names += [row[label] for row in extra[key] if row["changed"]]
    ctx.modified.extend(_ref(name) for name in names)
    return rows, extra


def redraw_assembly(ctx, assembly, moved=False):
    """BUG-4900: bring the drawings up to date after ``assembly`` showed, hid or (``moved``) moved members."""
    from . import assembly_handlers as AH  # noqa: PLC0415 - assembly_handlers imports this module

    doc = _h()._doc(ctx)
    views = [v for v in AH._assembly_views(doc) if v.FcAssembly == assembly.Name]
    if not views:
        return
    if moved:
        for view in views + [o for o in doc.Objects if getattr(o, "BaseView", None) in views]:
            view.touch()
            view.recompute()
    _refresh_named(ctx, doc, moved=[v.Name for v in views] if moved else ())


def refresh(ctx) -> None:
    """DRAWING.REFRESH: re-check dimension references and report each dimension's value or dangling state."""
    H = _h()
    _td()
    sheet = ctx.command.params.get("sheet")
    if sheet is not None:
        _typed(ctx, sheet, PAGE, "a drawing sheet")
    doc = H._doc(ctx)
    KL.give_back(ctx)
    KL.refuse(ctx, [o for page in ([doc.getObject(sheet)] if sheet is not None else
                                   [o for o in doc.Objects if o.TypeId == PAGE])
                    for view in page.Views if view.isDerivedFrom(VIEW) for o in KL.sources(view)])
    from . import follow  # noqa: PLC0415 - it imports this module

    told = []
    rows, extra = _refresh_named(ctx, doc, sheet, told=told)
    ctx.warnings.extend(told)
    ctx.warnings.extend(follow.pieces_texts(doc, sheet))
    for row in extra["boms"]:
        if row["status"] == M.STATUS_DANGLING:
            ctx.warnings.append("%s: BOM table %s is dangling: %s" % (OP_REFRESH, row["view"], row["reason"]))
    for row in extra["balloons"]:
        if row["status"] == M.STATUS_DANGLING:
            ctx.warnings.append("%s: balloon %s is dangling: %s" % (OP_REFRESH, row["balloon"], row["reason"]))
    for key, label in (("callouts", "callout"), ("annotations", "annotation"), ("marks", "mark")):
        for row in extra[key]:
            if row["status"] != M.STATUS_OK:
                ctx.warnings.append("%s: %s %s is %s: %s" % (OP_REFRESH, label, row[label], row["status"], row["reason"]))
    from . import titleblock as TB  # noqa: PLC0415 - D6: a revision bump reaches the title block

    title_block = {}
    pages = [doc.getObject(sheet)] if sheet is not None else [o for o in doc.Objects if o.TypeId == PAGE]
    warn_misplaced(ctx, OP_REFRESH, pages)
    for dim in warn_real_distances(ctx, OP_REFRESH, pages):
        _set_prop(dim, REAL_DISTANCE, "1")  # said for the last time
        ctx.modified.append(_ref(dim.Name))
    for page in pages:
        filled = TB.fill_sheet(page, TB.sheet_sources(page), first_only=False)
        if filled:
            title_block[page.Name] = filled
            ctx.modified.append(_ref(page.Template.Name))
    if not ctx.modified:  # F-16-18
        ctx.no_change = "%s: No change: the drawings are up to date, so nothing was committed." % OP_REFRESH
    dangling = [r for r in rows if r["status"] == M.STATUS_DANGLING]
    review = [r for r in rows if r["status"] == M.STATUS_REVIEW]
    for row in dangling:
        ctx.warnings.append("%s: dimension %s is dangling: %s" % (OP_REFRESH, row["dimension"], row["reason"]))
    for row in review:
        ctx.warnings.append("%s: dimension %s needs review: %s" % (OP_REFRESH, row["dimension"], row["reason"]))
    ctx.artifacts.append(_artifact("drawing_refresh", {
        "sheet": sheet, "dimensions": rows, "dangling": [r["dimension"] for r in dangling],
        "review": [r["dimension"] for r in review], "views": extra["views"], "boms": extra["boms"],
        "balloons": extra["balloons"],
        "dangling_balloons": [r["balloon"] for r in extra["balloons"] if r["status"] == M.STATUS_DANGLING],
        "callouts": extra["callouts"], "annotations": extra["annotations"], "marks": extra["marks"],
        "title_block": title_block}))


def _ref(name):
    from ..facade.envelope import EntityRef  # noqa: PLC0415
    return EntityRef("object", name)


# ------------------------------------------------------------------ PDF


def sheet_content(page):
    """(lines, texts) of a sheet in millimetres, from the TechDraw objects (the headless PDF route)."""
    width, height = _sheet_size(page)
    lines = [([(8, 8), (width - 8, 8), (width - 8, height - 8), (8, height - 8), (8, 8)], "thin")]
    texts = [(12, 10, "%s  |  %s  |  %s angle" % (page.Label, getattr(page, "FcTemplate", ""), _projection(page)), 3.0)]
    from . import render_ext as RE  # noqa: PLC0415

    sheet_lines, sheet_texts = lines, texts
    for view in filter(RE.shown, page.Views):  # BUG-4833: what the window hides is not printed
        lines, texts = [], []
        if view.TypeId == "TechDraw::DrawViewClip":
            lines += RE.crop_frame(view, _num)
        elif view.TypeId in ("TechDraw::DrawViewSpreadsheet", "TechDraw::DrawViewBalloon"):
            _assembly_content(view, lines, texts)
        elif view.isDerivedFrom(VIEW):
            cx, cy = _view_origin(view)

            def place(point, cx=cx, cy=cy):
                # TechDraw's edges are already scaled (BUG-890): scaling them again drew a 1:2 view a quarter the size
                return (cx + point.x, cy + point.y)

            # BUG-4831: True asks for y up, as the sheet; TechDraw's default is y down
            for edges, style in ((view.getVisibleEdges(True), "solid"),
                                 (view.getHiddenEdges(True) if view.HardHidden else [], "hidden")):
                for edge in edges:
                    points = [place(p) for p in edge.discretize(Deflection=0.02)]
                    lines.append((points, style))
            _view_label(view, lines, texts)
            marks = RE.view_marks(view, page, _num)
            lines += marks[0]
            texts += marks[1]
        elif is_tracked_dimension(view) or view.isDerivedFrom(DIMENSION):
            parent = None
            for ref in view.References2D:
                parent = ref[0]
            if parent is None:
                continue
            cx, cy = _view_origin(parent)
            flag = {M.STATUS_DANGLING: "DANGLING", M.STATUS_REVIEW: "REVIEW"}.get(getattr(view, "FcStatus", ""))
            text, tolerances = flag or _dimension_text(view), ()
            if not flag and getattr(view, "FcTolerance", ""):
                from . import bom as BOM  # noqa: PLC0415

                over, under = (float(v) for v in view.FcTolerance.split(","))
                prefix = {"diameter": "⌀", "radius": "R"}.get(getattr(view, "FcKind", ""), "")
                text = prefix + BOM.tolerance_label(_num(view.getRawValue()), over, under, bool(view.EqualTolerance))
                if not view.EqualTolerance:  # BUG-4894: the window writes them small, one above the other
                    text, *tolerances = text.split(" ")
            if flag:
                if getattr(view, "FcLabelPos", ""):  # BUG-1822: the flag sits where it was moved to, off the live dimensions
                    texts.append((cx + _num(view.X) - 8.0, cy + _num(view.Y) - 1.5, flag, 3.0))
                else:
                    texts.append((cx, cy - 2, flag + ": " + str(view.FcReason)[:60], 3.0))
                RE.add_seen(view, _num, sheet_lines, sheet_texts, lines, texts)
                continue
            _dimension_content(view, cx, cy, text, lines, texts, tolerances)
        RE.add_seen(view, _num, sheet_lines, sheet_texts, lines, texts)
    RE.extra_content(page, _num, sheet_lines, sheet_texts)
    return sheet_lines, sheet_texts


def _dimension_text(dim):
    """The number as the window's label shows it (BUG-4835): ``getText`` writes the value with the document's decimals
    and unit ("100.00 mm"); the window writes a ``%.2w`` format without its last zeros and, unless TechDraw's
    preference says so, without the unit ("100")."""
    text = dim.getText()
    spec = re.fullmatch(r"([^%]*)%\.?\d*[wW]([^%]*)", dim.FormatSpec)
    if spec is None or dim.Arbitrary or not (text.startswith(spec.group(1)) and text.endswith(spec.group(2))):
        return text
    before, after = spec.groups()
    value = re.fullmatch(r"(-?\d+)(?:([.,])(\d*?)0*)?(\s*[^\d\s]*)", text[len(before):len(text) - len(after)])
    if value is None:  # feet and inches, a tolerance
        return text
    whole, point, decimals, unit = value.groups()
    if dim.Type.startswith("Angle"):
        unit = "°"
    elif not _dimension_preference("GetBool", "ShowUnits", False):
        unit = ""
    return before + whole + (point + decimals if decimals else "") + unit + after


def _dimension_preference(getter, name, default, group="Dimensions"):
    import FoamApp  # noqa: PLC0415

    return getattr(FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/TechDraw/" + group), getter)(name, default)


def _dimension_content(dim, cx, cy, text, lines, texts, tolerances=()):
    """BUG-4835: a dimension's own lines and text, where and as the window draws them; ``cx, cy`` is its view.
    ``tolerances``: the upper and the lower one, written small behind the text."""
    from . import render_ext as RE  # noqa: PLC0415

    shows = getattr(dim, "ViewObject", None)  # None in a headless session: TechDraw's own settings
    size = 1.34 * (_num(shows.Fontsize) if shows else _dimension_preference("GetFloat", "FontSize", 5.0))
    arrow = _num(shows.Arrowsize) if shows else _dimension_preference("GetFloat", "ArrowSize", 3.5)
    bare = shows.ArrowStyle == "None" if shows else getattr(dim, "FcSeries", "") == "ordinate"

    def place(point):  # TechDraw's dimension points are scaled, y down
        return (cx + point.x, cy - point.y)

    radius = 0.0
    if dim.Type in ("Radius", "Diameter"):
        kind = dim.Type.lower()
        radius = _num(dim.getRawValue()) * _num(dim.References2D[-1][0].Scale) / (2.0 if kind == "diameter" else 1.0)
        points = [place(p) for p in dim.getArcPoints()]
        points = points[:1] + points[3:]  # centre, ends and middle of an arc (a full circle has no ends)
        if any(abs(math.dist(points[0], p) - radius) > 0.01 * radius for p in points[1:]):
            points = points[:1]
    elif dim.Type.startswith("Angle"):
        kind, points = "angle", [place(p) for p in dim.getAnglePoints()]
    else:
        kind = {"DistanceX": "horizontal", "DistanceY": "vertical"}.get(dim.Type, "aligned")
        points = [place(p) for p in dim.getLinearPoints()]
    label = (cx + _num(dim.X), cy + _num(dim.Y))
    small = size * _dimension_preference("GetFloat", "TolSizeAdjust", 0.5)
    value = RE.text_width(text, size) * (1.12 if tolerances else 1.0)  # digits are wider than the estimate
    width = value + max([RE.text_width(t, small) for t in tolerances], default=0.0)
    drawn, turn = RE.dimension_lines(kind, points, label, width, 1.2 * size, arrow, radius)
    lines += [line for line in drawn if not bare or line[1] != "solid"]  # without heads the line still ends as with them
    ux, uy = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    texts.append((label[0] - ux * width / 2.0 + uy * 0.35 * size, label[1] - uy * width / 2.0 - ux * 0.35 * size,
                  text, size, turn))
    for k, tolerance in enumerate(tolerances):
        right, up = value - width / 2.0, (0.2 - 1.15 * k) * small
        texts.append((label[0] + right * ux - up * uy, label[1] + right * uy + up * ux, tolerance, small, turn))


def _view_label(view, lines, texts):
    """Section and detail titles (and the detail's circle) of the vector rendition, and the mark of a place to review."""
    from .view_place import FLAG  # noqa: PLC0415 - it imports this module

    role = getattr(view, "FcRole", "")
    if role not in ("section", "detail") and not view.Caption.endswith(FLAG):
        return
    (cx, cy), s = _view_origin(view), _num(view.Scale)
    box = None
    for edge in view.getVisibleEdges(True):
        b = edge.BoundBox
        box = [b.XMin, b.YMin, b.XMax, b.YMax] if box is None else [
            min(box[0], b.XMin), min(box[1], b.YMin), max(box[2], b.XMax), max(box[3], b.YMax)]
    from . import assembly_handlers as AH, render_ext as RE  # noqa: PLC0415 - assembly_handlers imports this module

    # BUG-4893: the window's own title (Caption), centred under the view; a detail made before it had one gets it here
    title = view.Caption or (AH.view_title(view) if role == "detail" else "")
    if role == "detail":
        r = float(view.FcRadius) * s
        lines.append(([(cx + r * math.cos(a * math.pi / 18), cy + r * math.sin(a * math.pi / 18)) for a in range(37)],
                      "thin"))
        box = [-r, -r - 1.3, r, r]  # the window paints a mat of that width round it
    if title and box:
        em = RE.TEXT_EM * RE._preference("Labels", "GetFloat", "LabelSize", 5.0)
        texts.append(RE.centred_text(title, cx + (box[0] + box[2]) / 2.0, cy + box[1] - 5.4 - 0.6 * em, em))


def _assembly_content(view, lines, texts):
    """BOM table grid and text, and balloons, of the vector rendition."""
    from . import bom as BOM  # noqa: PLC0415

    if view.TypeId == "TechDraw::DrawViewSpreadsheet":
        rows = BOM.rows_from_json(getattr(view, "FcBomRows", ""))
        if not rows:
            return
        cells = BOM.table_cells(rows)
        widths, row_h = BOM.table_layout(rows)
        count = len(rows) + 2
        left, top = _num(view.X) - sum(widths) / 2.0, _num(view.Y) + row_h * count / 2.0
        xs = [left]
        for w in widths:
            xs.append(xs[-1] + w)
        for r in range(count + 1):
            y = top - r * row_h
            lines.append(([(xs[0], y), (xs[-1], y)], "solid" if r in (0, 1, count) else "thin"))
        for x in xs:
            lines.append(([(x, top), (x, top - count * row_h)], "solid" if x in (xs[0], xs[-1]) else "thin"))
        for addr, text in cells.items():
            col, row = BOM.CELL_COLUMNS.index(addr[0]), int(addr[1:])
            texts.append((xs[col] + BOM.PAD_MM, top - row * row_h + 1.8, text, 3.5))
        return
    parent = view.SourceView
    if parent is None:
        return
    from . import render_ext as RE  # noqa: PLC0415

    # BUG-4899: bubble, line and arrow as large and as placed as in the window
    em = RE.TEXT_EM * _num(RE._setting(view, "Fontsize", "Dimensions", "GetFloat", "FontSize", 5.0))
    r = math.hypot(0.84 * em, RE.text_width(view.Text, em) / 2.0 + 0.4) * _num(view.ShapeScale)
    # a balloon's X, Y are in its source view's units from that view's origin (BUG-1822)
    px, py = _view_origin(parent)
    cx = px + _num(view.X) * _num(parent.Scale)
    cy = py + _num(view.Y) * _num(parent.Scale)
    lines.append(([(cx + r * math.cos(a * math.pi / 12), cy + r * math.sin(a * math.pi / 12)) for a in range(25)], "solid"))
    from . import dims_ext as DX  # noqa: PLC0415

    tip = DX.sheet_point(parent, _num(view.OriginX), _num(view.OriginY))  # BUG-4848: turned with its view
    side = 1.0 if cx < tip[0] else -1.0
    kink = (cx + side * (r + _num(view.KinkLength)), cy)
    lines.append(([(cx + side * r, cy), kink, tip], "thin"))
    lines += RE._arrow(tip, kink, _num(view.EndTypeScale) * RE._preference("Dimensions", "GetFloat", "ArrowSize", 3.5))
    texts.append(RE.centred_text(view.Text, cx, cy, em))


@contextlib.contextmanager
def _outside_undo(app, document):
    """BUG-4212: TechDraw's own PDF export redraws the page (`PagePrinter::printPdf` -> `DrawPage::redrawCommand`
    recomputes every view), and those writes came while the facade's transaction name was active, so the document
    opened its transaction for them, and opening one clears the redo list (`Document::_openTransaction`). The export
    is a read: rolled back, it left no undo step, but the steps the user had undone could no longer be redone. While
    nothing of this command is in the document's transaction yet, the export runs with no transaction active (its
    redraw is not an edit, as a recompute is not) and the facade's name is opened again afterwards."""
    active = None
    try:
        if not getattr(document, "HasPendingTransaction", True):
            active = app.getActiveTransaction()
            if active:
                app.closeActiveTransaction(False)
    except Exception:  # noqa: BLE001 - an older binding: export as before
        active = None
    try:
        yield
    finally:
        if active:
            try:
                document.openTransaction(active[0])
            except Exception:  # noqa: BLE001 - never fail an export over bookkeeping
                pass


def _parents_views(page):
    return [v for v in page.Views if v.TypeId == VIEW]


def warn_lost_characters(ctx, op, texts):
    lost = P.lost_characters(texts)
    if lost:
        ctx.warnings.append("%s: %d characters are not in the PDF font and were written as ?" % (op, lost))


#: Set on a "True" dimension between two edges whose value was made, or told by Refresh Drawing, as their real distance.
REAL_DISTANCE = "FcRealDistance"


def real_distance_reason(dim) -> str:
    """F-8-7: what an older drawing showed for a "True" distance between two edges: the sum of their lengths, or 0.
    "" for any other dimension and once Refresh Drawing has said it; changes nothing."""
    if (dim.TypeId != DIMENSION or dim.MeasureType != "True" or not dim.Type.startswith("Distance") or dim.Arbitrary
            or getattr(dim, REAL_DISTANCE, "")):
        return ""
    refs = [(obj, sub) for obj, subs in dim.References3D for sub in subs]
    if len(refs) != 2 or any(not sub.startswith("Edge") or int(sub[4:]) > len(obj.Shape.Edges) for obj, sub in refs):
        return ""
    along = [_line_direction(obj, sub) for obj, sub in refs]
    parallel = None not in along and along[0].cross(along[1]).Length < 1e-7
    from .view_place import _shape  # noqa: PLC0415 - it imports this module

    one, two = (_shape(obj).getElement(sub) for obj, sub in refs)
    was = 0.0 if parallel else one.Length + two.Length
    now = one.distToShape(two)[0]  # measured here: a dimension has no value while its document is being opened
    if abs(was - now) < 0.005:
        return ""
    return "shows the real distance of its two edges, %g mm; an earlier version showed %g mm" % (round(now, 2), round(was, 2))


def warn_real_distances(ctx, op, pages):
    """Name each dimension ``real_distance_reason`` has something to say about; returns them."""
    named = []
    for page in pages:
        for view in page.Views:
            reason = real_distance_reason(view)
            if reason:
                ctx.warnings.append("%s: %s: %s" % (op, view.Label, reason))
                named.append(view)
    return named


def warn_misplaced(ctx, op, pages):
    """F-8-2, F-8-3: name each view whose cutting plane, break or detail no longer fits its part."""
    from . import view_place as VP  # noqa: PLC0415 - it imports this module

    for page in pages:
        for view in page.Views:
            reason = VP.follow_reason(view)
            if reason:
                ctx.warnings.append("%s: %s: %s" % (op, view.Label, reason))


def export_pdf(ctx) -> None:
    """DRAWING.EXPORT.PDF: the sheet as a one-page PDF."""
    import FoamApp  # noqa: PLC0415

    H = _h()
    _td()
    params = ctx.command.params
    page = _typed(ctx, H._require(ctx, "sheet"), PAGE, "a drawing sheet")
    target = os.fspath(H._require(ctx, "path"))
    if not target.lower().endswith(".pdf"):
        raise _fail("%s: the output path must end in .pdf" % OP_PDF)
    if os.path.exists(target) and not params.get("overwrite", False):
        raise _fail("%s: %s exists; pass overwrite=true to replace it" % (OP_PDF, target))
    from .export_ext import _prepare  # noqa: PLC0415 - export_ext imports this module

    dangling = _prepare(ctx, page, OP_PDF, "pdf")  # BUG-4870: the warnings SVG and Print give
    folder = output_folder(OP_PDF, target)
    engine = None
    text_layer = 0
    if FoamApp.GuiUp:
        try:
            import TechDrawGui  # noqa: PLC0415

            with _outside_undo(FoamApp, H._doc(ctx)):  # BUG-4212: keeps the redo list
                TechDrawGui.exportPageAsPdf(page, target)
            info = P.inspect_pdf(target)
            if info["bytes"] > 0 and info["header"].startswith("%PDF") and info["page_count"] in (1, None):
                engine = "techdraw_gui"
                # BUG-1821: when TechDraw drew its labels as real, embedded text the PDF is searchable as it is;
                # only a PDF with outlines alone gets the invisible text layer.
                try:
                    text_layer = len(P.visible_texts(target))
                    if not text_layer:
                        text_layer = P.add_text_layer(target, sheet_content(page)[1], _sheet_size(page))
                        info["bytes"] = os.path.getsize(target)  # an incremental update: page_count stays
                except Exception as exc:  # noqa: BLE001 - the PDF is still the TechDraw one
                    ctx.warnings.append("%s: the searchable text layer could not be added (%s); the PDF has outlines only"
                                        % (OP_PDF, exc))
                else:
                    if not text_layer:
                        ctx.warnings.append("%s: the searchable text layer was not added (unrecognised TechDraw PDF "
                                            "layout); the PDF has outlines only" % OP_PDF)
        except Exception as exc:  # noqa: BLE001 - fall back, and say so
            ctx.warnings.append("%s: TechDraw's own PDF export failed (%s); wrote the FoamCAD vector rendition instead"
                                % (OP_PDF, exc))
    if engine is None:
        width, height = _sheet_size(page)
        lines, texts = sheet_content(page)
        data = P.build_pdf(width, height, lines, texts, title=str(page.Label))
        warn_lost_characters(ctx, OP_PDF, texts)
        temporary = target + ".part"
        with open(temporary, "wb") as handle:
            handle.write(data)
        os.replace(temporary, target)
        engine = "foamcad_vector"
        text_layer = len([t for t in texts if str(t[2]).strip()])
        info = P.inspect_pdf(target)
    if info["bytes"] <= 0 or not info["header"].startswith("%PDF") or info["page_count"] not in (1, None):
        raise _fail("%s: the written file is not a one-page PDF (header %r, pages %r)"
                    % (OP_PDF, info["header"], info["page_count"]))
    ctx.artifacts.append(_artifact("drawing_pdf", {
        "sheet": page.Name, "path": os.path.abspath(target), "engine": engine, "bytes": info["bytes"],
        "page_count": info["page_count"], "dangling": dangling, "text_strings": text_layer}))


# ------------------------------------------------------------------ deleting a drawn model object (BUG-594, BUG-714)


def drawn_users(obj):
    """Names of the TechDraw objects (views, dimensions) that draw or dimension ``obj``."""
    return [p.Name for p in (getattr(obj, "InList", None) or []) if str(getattr(p, "TypeId", "")).startswith("TechDraw::")]


def _scale_only(view, base):
    """A broken or auxiliary view needs its base view for the scale alone and stays when that one is deleted."""
    return getattr(view, "FcRole", "") in ("broken", "auxiliary") and view.FcBase == base.Name


def let_go(doomed):
    """The views that stay when ``doomed`` are deleted keep the scale they have."""
    for base in doomed:
        for view in getattr(base, "InList", None) or []:
            if _scale_only(view, base) and view not in doomed:
                view.setExpression("Scale", None)


def _drawing_dependents(view):
    """``view`` and every TechDraw object that cannot live without it (sections, details, dimensions, balloons...)."""
    found, queue = [], [view]
    while queue:
        item = queue.pop()
        if item in found:
            continue
        found.append(item)
        for parent in getattr(item, "InList", None) or []:
            if (str(getattr(parent, "TypeId", "")).startswith("TechDraw::") and parent.TypeId != PAGE
                    and not _scale_only(parent, item)):
                queue.append(parent)
    return found


def release_from_drawings(ctx, targets):
    """CAD.DELETE ``remove_from_drawings``: take ``targets`` out of every drawing before they are deleted.

    A view that draws other objects too keeps them (its source list shrinks); a view left with nothing to draw is
    removed together with what depends on it.  A dimension on a target is kept and flagged dangling (its model
    reference is cleared; it is never re-attached).  Returns the names removed from the drawings.
    """
    from ..facade.envelope import EntityRef  # noqa: PLC0415

    H = _h()
    doc = H._doc(ctx)
    gone = set(t.Name for t in targets)
    removed = []
    emptied = []
    for obj in list(doc.Objects):
        if obj.TypeId == DIMENSION:
            refs = [(o, tuple(subs)) for o, subs in obj.References3D]
            if any(o.Name in gone for o, _subs in refs):
                obj.References3D = [(o, subs) for o, subs in refs if o.Name not in gone]
                if "FcStatus" in obj.PropertiesList:
                    ctx.modified.append(EntityRef("object", obj.Name))
        elif obj.isDerivedFrom(VIEW):
            sources = KL.sources(obj)
            if any(o.Name in gone for o in sources):
                left = [o for o in sources if o.Name not in gone]
                if left:
                    if not KL.is_kept(obj) or not KL.stand_ins_in(left):  # F-6-21: never the boxes of the others
                        obj.Source = left
                    ctx.modified.append(EntityRef("object", obj.Name))
                else:
                    emptied.append(obj)
    emptied_names = [v.Name for v in emptied]
    doomed = []
    for view in emptied:
        for item in _drawing_dependents(view):
            if item not in doomed:
                doomed.append(item)
    let_go(doomed)
    doomed_names = [item.Name for item in doomed]
    for name in doomed_names:
        if doc.getObject(name) is not None:
            doc.removeObject(name)
            ctx.deleted.append(EntityRef("object", name))
            removed.append(name)
    for name in emptied_names:
        others = [n for n in removed if n != name]
        ctx.warnings.append("CAD.DELETE: view %s drew only the deleted object, so it was removed from the drawing%s"
                            % (name, (" together with " + ", ".join(others)) if others and name == emptied_names[0] else ""))
    KL.give_back(ctx)
    # No recompute here: the recompute observer would re-bind a cleared dimension to the body that is still in the
    # document; delete_resolved recomputes after the body is gone and the dimension is then flagged dangling.
    return removed


def _observed(handler):
    """Install the recompute observer the first time a drawing operation runs (never at import, BUG-526)."""
    def run(ctx):
        from .observer import install  # noqa: PLC0415

        install()
        result = handler(ctx)
        from . import follow  # noqa: PLC0415 - it imports this module

        follow.mark_earlier(ctx)
        return result

    run.__name__ = handler.__name__
    run.__doc__ = handler.__doc__
    return run


DRAWING_HANDLERS = {
    OP_SHEET: _observed(new_sheet),
    OP_BASE: _observed(base_view),
    OP_PROJECTED: _observed(projected_view),
    OP_DIMENSION: _observed(dimension),
    OP_REFRESH: _observed(refresh),
    OP_RESOLVE: _observed(resolve_dimension),
    OP_PDF: _observed(export_pdf),
}
