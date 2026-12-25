# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 OD-4 (D-B077-3, D-B078-7): the Drafting buttons commit through the facade.

The stock Draft tools keep their own picking (clicks, snaps, typed points, the task panels); only the last step,
where a stock tool hands its Python lines to Draft's delayed commit, is replaced by the matching facade operation:
``DRAFT.DRAW`` (Line, Polyline, Rectangle, Circle, Arc, Arc by 3 Points, Polygon, Ellipse, B-spline, Bezier,
Point), ``DRAFT.MODIFY`` (Clone, Downgrade, Orthogonal Array) and ``DRAFT.EDIT`` (moving a node of a wire or
B-spline in Draft Edit). So the button and the agent route make the same object through one mutation path, with
one undo step named by the operation.

What an operation cannot express keeps the stock commit: Part primitives (the Draft "Use Part primitives"
setting), an attached support, an active group, container or IFC parent the new object would join, Draft Edit
of other object types or of a node dropped on the other end (which closes the wire).
"""

from __future__ import annotations

import math

try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

#: Stock tool class name -> DRAFT.DRAW kind.
DRAW_TOOLS = {"Line": "wire", "Wire": "wire", "Rectangle": "rectangle", "Arc": "circle", "Circle": "circle",
              "Arc_3Points": "arc",
              "Polygon": "polygon", "Ellipse": "ellipse", "BSpline": "bspline", "BezCurve": "bezier",
              "Point": "point"}


def arc_angles(first, sweep):
    """The stock Arc tool's start and end in degrees, 0 to 360, for its start angle and sweep in radians. Pure."""
    start, end = math.degrees(first), math.degrees(first + sweep)
    if end < start:
        start, end = end, start
    return start % 360, end % 360


def closed_in(lines) -> bool:
    """Whether a stock wire / B-spline / Bezier commit closes the curve (its ``closed=`` argument). Pure."""
    return any("closed=True" in str(line) for line in lines)


def _mm(value):
    from foamcad.facade import Quantity  # noqa: PLC0415

    return Quantity(float(value), "mm")


def _pt(vector):
    return [_mm(c) for c in (vector.x, vector.y, vector.z)]


def plain_layer():  # pragma: no cover - GUI
    """Where Draft.autogroup would put a new object: '' for nowhere, a Draft layer's name, or None when it would
    join a group, container or IFC parent (then the stock commit runs, as it handles those)."""
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415
    from draftutils import utils  # noqa: PLC0415

    doc = FoamApp.ActiveDocument
    bar = getattr(FoamGui, "draftToolBar", None)
    if doc is None or bar is None or not hasattr(bar, "autogroup") or bar.isConstructionMode():
        return ""
    if any(hasattr(getattr(par, "Proxy", None), "autogroup") for par in doc.findObjects(Type="App::GeometryPython")):
        return None
    view = FoamGui.ActiveDocument.ActiveView
    if any(view.getActiveObject(key) is not None for key in ("NativeIFC", "Arch", "part")):
        return None
    if bar.autogroup is None:
        return ""
    group = doc.getObject(bar.autogroup)
    if group is None:
        return ""
    return group.Name if utils.get_type(group) == "Layer" else None


def current_layer():  # pragma: no cover - GUI
    """The ``layer`` parameter that puts a new object on the Draft tray's current layer; {} when that is not a layer."""
    layer = plain_layer()
    return {"layer": layer} if layer else {}


def _plane(tool):  # pragma: no cover - GUI
    wp = getattr(tool, "wp", None)
    if wp is None:
        import WorkingPlane  # noqa: PLC0415

        wp = WorkingPlane.get_working_plane(update=False)
    return wp


def draw_params(tool, lines):  # pragma: no cover - GUI
    """DRAFT.DRAW params for what the stock tool *tool* is about to commit as *lines*, or None to keep the stock
    commit."""
    import DraftVecUtils  # noqa: PLC0415
    from draftutils import params as draft_params  # noqa: PLC0415

    kind = DRAW_TOOLS.get(type(tool).__name__)
    if kind is None or draft_params.get_param("UsePartPrimitives"):
        return None
    if getattr(tool, "support", None) is not None and draft_params.get_param("useSupport"):
        return None
    layer = plain_layer()
    if layer is None:
        return None
    wp = _plane(tool)
    out = {"kind": kind, "rotation": list(wp.get_placement().Rotation.Q)}
    if kind != "point":  # BUG-4797: always sent, the worker that draws reads its own copy of the settings
        out["face"] = bool(draft_params.get_param("MakeFaceMode"))
    if kind == "wire":
        out.update(points=[_pt(n) for n in tool.node], closed=closed_in(lines))
    elif kind in ("bspline", "bezier"):
        out.update(points=[_pt(n) for n in tool.node], closed=closed_in(lines))
        del out["rotation"]  # the stock curves keep world points and no plane placement
    elif kind == "circle":
        out.update(points=[_pt(tool.center)], radius=_mm(tool.rad))
        if not tool.closedCircle:
            from foamcad.facade import Quantity  # noqa: PLC0415

            start, end = arc_angles(tool.firstangle, tool.angle)
            out.update(start_angle=Quantity(start, "deg"), end_angle=Quantity(end, "deg"))
    elif kind == "arc":
        out.update(points=[_pt(p) for p in tool.points])
    elif kind == "polygon":
        out.update(points=[_pt(tool.center)], radius=_mm(tool.rad), sides=int(tool.ui.numFaces.value()))
    elif kind == "point":
        import FoamApp  # noqa: PLC0415

        out = {"kind": "point", "points": [_pt(FoamApp.Vector(*tool.point[:3]))]}
    else:  # rectangle, ellipse: the stock tools' own corner arithmetic
        p1, p3 = tool.node[0], tool.node[-1]
        diagonal = p3.sub(p1)
        p2 = p1.add(DraftVecUtils.project(diagonal, wp.v))
        p4 = p1.add(DraftVecUtils.project(diagonal, wp.u))
        if kind == "ellipse":
            centre = p1.add(diagonal.multiply(0.5))
            out.update(points=[_pt(centre)], radius=_mm(p4.sub(p1).Length / 2), radius2=_mm(p2.sub(p1).Length / 2))
        else:
            length, height, base = p4.sub(p1).Length, p2.sub(p1).Length, p1
            if abs(DraftVecUtils.angle(p4.sub(p1), wp.u, wp.axis)) > 1:
                base = base.add(p4.sub(p1))
            if abs(DraftVecUtils.angle(p2.sub(p1), wp.v, wp.axis)) > 1:
                base = base.add(p2.sub(p1))
            out.update(points=[_pt(base)], width=_mm(length), height=_mm(height))
    if layer:
        out["layer"] = layer
    from .draft_placement import _STATE, chosen  # noqa: PLC0415

    out.update(chosen(_STATE))  # BUG-4744: the panel's Name and Layer
    return out


def _report(what):  # pragma: no cover - GUI
    from .statusbar import user_error  # noqa: PLC0415

    def told(final):
        if final is not None and not final.succeeded:
            user_error(tr("[FoamCAD] %s: %s\n") % (what, kernel_words(final.message) or tr("refused")))
    return told


def _run(command_id, what, after=None, **params):  # pragma: no cover - GUI
    from .commands import invoke, when_done  # noqa: PLC0415

    report = _report(what)

    def done(final):
        report(final)
        if after is not None:
            after(final)
    when_done(invoke(command_id, **params), done)


def _route_commit(cls):  # pragma: no cover - GUI
    if getattr(cls, "_foamcad_draw_routed", False):
        return
    stock = cls.commit

    def commit(self, name, lines):
        try:
            params = draw_params(self, lines)
        except Exception as exc:  # noqa: BLE001 - a tool state this route does not know: the stock commit
            import FoamApp  # noqa: PLC0415

            FoamApp.Console.PrintLog("[FoamCAD] Draft commit kept stock: %s\n" % exc)
            params = None
        if params is None:
            return stock(self, name, lines)
        # The tool's finish() queued the removal of its temporary object. Run after it: a removal while the worker
        # draws is a newer revision, and the drawn object was refused (BUG-4739).
        from draftutils.todo import ToDo  # noqa: PLC0415

        ToDo.delayAfter(lambda: _run("DRAFT.DRAW", name, **params), None)

    cls.commit = commit
    cls._foamcad_draw_routed = True


def _route_clone():  # pragma: no cover - GUI
    from draftguitools import gui_clone  # noqa: PLC0415

    tool = gui_clone.Clone
    if getattr(tool, "_foamcad_draw_routed", False):
        return
    stock = tool.proceed

    def proceed(self):
        import FoamApp  # noqa: PLC0415
        import FoamGui  # noqa: PLC0415

        from .draft_placement import _STATE, chosen  # noqa: PLC0415

        objs = FoamGui.Selection.getSelection()
        if not objs or any(not hasattr(o, "Shape") for o in objs) or plain_layer() is None:
            return stock(self)

        def after(final):
            doc = FoamApp.ActiveDocument
            if final is not None and final.succeeded and doc is not None:
                FoamGui.Selection.clearSelection()
                for ref in final.created:
                    made = doc.getObject(ref.identifier)
                    if made is not None:
                        FoamGui.Selection.addSelection(made)
            self.finish()  # then Draft_Move on the clones, when the stock setting asks for it
        _run("DRAFT.MODIFY", tr("Clone"), after, action="clone", objects=[o.Name for o in objs],
             **chosen(_STATE))  # BUG-4744: the panel's Name and Layer

    tool.proceed = proceed
    tool._foamcad_draw_routed = True


def _look(obj):  # pragma: no cover - GUI
    """What Draft's ``format_object`` copies from *obj*, kept for after *obj* is gone."""
    from types import SimpleNamespace  # noqa: PLC0415

    from draftutils import gui_utils  # noqa: PLC0415

    view = obj.ViewObject
    names = [p for p in view.PropertiesList if p not in ("BoundingBox", "Proxy", "RootNode", "Visibility")]
    kept = SimpleNamespace(PropertiesList=names, **{p: getattr(view, p) for p in names})
    if hasattr(view, "DiffuseColor"):
        kept.DiffuseColor = gui_utils.get_diffuse_color(obj)
    shape = getattr(obj, "Shape", None)
    return SimpleNamespace(ViewObject=kept, Shape=SimpleNamespace(Faces=[None] * len(shape.Faces if shape else ())),
                           edges=len(shape.Edges if shape else ()))


def piece_sources(pieces, edges):
    """The index of the source of each of *pieces* new objects, for sources with *edges* edges each: Downgrade makes
    everything from the first source, unless it splits several wires into their edges, one source after the other."""
    if len(edges) > 1 and pieces == sum(edges):
        return [index for index, count in enumerate(edges) for _edge in range(count)]
    return [0] * pieces


def _dress_pieces(looks, pieces):  # pragma: no cover - GUI
    """BUG-4889: the look Draft gives the pieces itself; the worker that made them has no view to copy it from."""
    from draftutils import gui_utils  # noqa: PLC0415
    from draftutils import params as draft_params  # noqa: PLC0415

    for piece, index in zip(pieces, piece_sources(len(pieces), [look.edges for look in looks])):
        gui_utils.format_object(piece, looks[index], ignore_construction=True)
    colours = getattr(looks[0].ViewObject, "DiffuseColor", None) or ()
    if len(looks) == 1 and len(pieces) == len(colours) and draft_params.get_param("preserveFaceColor"):
        for piece, colour in zip(pieces, colours):  # one object split into its faces: each keeps its own colour
            piece.ViewObject.ShapeColor = colour


def _route_downgrade():  # pragma: no cover - GUI
    from draftguitools import gui_downgrade  # noqa: PLC0415

    tool = gui_downgrade.Downgrade
    if getattr(tool, "_foamcad_draw_routed", False):
        return
    stock = tool.proceed

    def proceed(self):
        import FoamApp  # noqa: PLC0415
        import FoamGui  # noqa: PLC0415

        objs = FoamGui.Selection.getSelection()
        if not objs:
            return stock(self)
        if self.call is not None:
            self.end_callbacks(self.call)
        doc = FoamApp.ActiveDocument
        base = getattr(objs[0], "Base", None) if len(objs) == 1 and hasattr(objs[0], "PlacementList") else None
        looks = [_look(o) for o in ([base] if base is not None else objs)]  # an array: its copies look like its base

        def after(final):
            made = [doc.getObject(ref.identifier) for ref in final.created] if final is not None and final.succeeded else []
            made = [piece for piece in made if piece is not None]
            if made:
                _dress_pieces(looks, made)
        _run("DRAFT.MODIFY", tr("Downgrade"), after, action="downgrade", objects=[o.Name for o in objs], delete=True)
        self.finish()

    tool.proceed = proceed
    tool._foamcad_draw_routed = True


def _route_ortho_array():  # pragma: no cover - GUI
    from drafttaskpanels import task_orthoarray  # noqa: PLC0415

    panel = task_orthoarray.TaskPanelOrthoArray
    if getattr(panel, "_foamcad_draw_routed", False):
        return
    stock = panel.create_object

    def create_object(self):
        import FoamApp  # noqa: PLC0415

        layer = plain_layer()
        if layer is None or not self.selection:
            return stock(self)
        if self.linear_mode:  # the stock panel's one-axis mode: the other axes get one element
            start = FoamApp.Units.Quantity(100.0, FoamApp.Units.Length).Value
            if not self.form.radiobutton_x_axis.isChecked():
                self.n_x, self.v_x = 1, FoamApp.Vector(start, 0, 0)
            if not self.form.radiobutton_y_axis.isChecked():
                self.n_y, self.v_y = 1, FoamApp.Vector(0, start, 0)
            if not self.form.radiobutton_z_axis.isChecked():
                self.n_z, self.v_z = 1, FoamApp.Vector(0, 0, start)
        extra = {"layer": layer} if layer else {}
        _run("DRAFT.MODIFY", tr("Orthogonal Array"), action="array_ortho", objects=[self.selection[0].Name],
             delta=_pt(self.v_x), row_delta=_pt(self.v_y), z_delta=_pt(self.v_z), count=int(self.n_x),
             rows=int(self.n_y), z_count=int(self.n_z), link=bool(self.use_link), fuse=bool(self.fuse), **extra)

    panel.create_object = create_object
    panel._foamcad_draw_routed = True


def _route_edit():  # pragma: no cover - GUI
    from draftguitools import gui_edit  # noqa: PLC0415
    from draftutils import utils  # noqa: PLC0415

    tool = gui_edit.Edit
    if getattr(tool, "_foamcad_draw_routed", False):
        return
    stock = tool.update

    def update(self, obj, index, v):
        points = list(getattr(obj, "Points", []) or [])
        if utils.get_type(obj) not in ("Wire", "BSpline") or not 0 <= index < len(points):
            return stock(self, obj, index, v)
        local = self.localize_vector(obj, v)
        if any((local - p).Length < 0.001 for p in points):  # onto another node (the other end closes it)
            return stock(self, obj, index, v)
        world = obj.Placement.multVec(local)  # DRAFT.EDIT takes the point through the object's own placement

        def after(_final):
            try:
                self.resetTrackers(obj)
            except Exception:  # noqa: BLE001 - the tool ended meanwhile
                pass
        _run("DRAFT.EDIT", tr("Edit"), after, object=obj.Name, action="move", index=int(index), point=_pt(world))

    tool.update = update
    tool._foamcad_draw_routed = True


def route_draw_tools():  # pragma: no cover - GUI
    """Install the routes; idempotent. Returns whether they are in place."""
    try:
        from draftguitools import (gui_arcs, gui_beziers, gui_ellipses, gui_lines,  # noqa: PLC0415
                                   gui_points, gui_polygons, gui_rectangles, gui_splines)
    except ImportError:
        return False
    for cls in (gui_lines.Line, gui_lines.Wire, gui_rectangles.Rectangle, gui_arcs.Arc, gui_arcs.Arc_3Points,
                gui_polygons.Polygon, gui_ellipses.Ellipse, gui_splines.BSpline, gui_beziers.BezCurve,
                gui_points.Point):
        _route_commit(cls)
    _route_clone()
    _route_downgrade()
    _route_ortho_array()
    _route_edit()
    return True
