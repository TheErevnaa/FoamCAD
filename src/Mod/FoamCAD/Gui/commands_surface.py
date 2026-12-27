# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-46: the Surface tab's curve, surface, edit and analysis tools.

Each tool reads the picks, opens one options panel and stops at
``commands.invoke`` / ``commands.preview``; ``surface_params`` decides what
the panel's values mean as op parameters, and the handler behind the Facade
decides what the geometry means. Loft, Sweep, Fill, Network and Blend Surface
are armed list tools (SM-41, `pick_list`); Sew keeps its existing command,
and Curvature, Zebra and Curvature Map theirs.
"""

from __future__ import annotations

import dataclasses
import json

import FoamApp
import FoamGui

try:
    from .commands import _FoamCADCommand, _arm_tool, invoke, preview, refuse_without_geometry, show_result_in_inspect
    from .options_host import (OptionField, name_target, shared_frame_of, show_options, _event_filter)
    from .statusbar import user_error
    from . import pick_list as pl
    from . import manipulator as mp
    from . import pole_editor as pe
    from . import surface_params as sp
    from . import surface_d5_params as p5
    from . import surface_keys_params as kp
    from . import surface_readout as ro
    from . import deviation_map as dm
    from . import follow_model
    from . import temp_display
except ImportError:  # pragma: no cover - FoamCAD flat import path
    from commands import _FoamCADCommand, _arm_tool, invoke, preview, refuse_without_geometry, show_result_in_inspect  # type: ignore
    from options_host import (OptionField, name_target, shared_frame_of, show_options, _event_filter)  # type: ignore
    from statusbar import user_error  # type: ignore
    import pick_list as pl  # type: ignore
    import manipulator as mp  # type: ignore
    import pole_editor as pe  # type: ignore
    import surface_params as sp  # type: ignore
    import surface_d5_params as p5  # type: ignore
    import surface_keys_params as kp  # type: ignore
    import surface_readout as ro  # type: ignore
    import deviation_map as dm  # type: ignore
    import follow_model  # type: ignore
    import temp_display  # type: ignore
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]


def invoke_then(command_id, then, **params):
    """`invoke` with the follow-up in `then(result)`, run once the command committed (PLAN-019 P3).

    Goes through `family_async.call` with this module's own `invoke`, so a test that replaces it still takes effect.
    """
    try:
        from .family_async import call
    except ImportError:  # pragma: no cover - flat import path
        from family_async import call  # type: ignore[no-redef]
    return call(invoke, command_id, then, **params)



def framed_payload(payload, names, points=(), vectors=(), directions=()):  # pragma: no cover - GUI (sp.in_target_frame is unit tested)
    """BUG-2494 / BUG-2495: `sp.in_target_frame` against the named targets' one frame in the active document.
    F-21-1: every number and every pick in a form of this module is the model's; the payload turns it here."""
    from foamcad.cad.partdesign import into_frame  # noqa: PLC0415

    shared = shared_frame_of(names)
    into = None if shared is None else (lambda point, direction: into_frame(shared, point, direction))
    return sp.in_target_frame(payload, into, points, vectors, directions)


def _arm_keeping_picks(command):  # pragma: no cover - GUI
    """`_arm_tool`, with the picks already made (fewer than the tool needs, M7 D-B038-5) given to the armed tool as
    picks made through it: armed on a selection, its form took that selection for its target and refused the next."""
    kept = [(entry.DocumentName, entry.ObjectName, tuple(entry.SubElementNames or ()))
            for entry in FoamGui.Selection.getSelectionEx()]
    if kept:
        FoamGui.Selection.clearSelection()
    armed = _arm_tool(command)
    for document_name, object_name, subs in kept:
        for sub in subs or ("",):
            FoamGui.Selection.addSelection(document_name, object_name, sub)
    return armed


def _picks():  # pragma: no cover - GUI
    """The selection as (object, sub-element, picked point) in pick order. BUG-3686/3687: a pick on a component whose
    part is stored in another file resolves to that file's object ("Chamfer", Face1), a name this document does not
    have; it is the component's pick here ("BodyLink", Face1), as the options form names it (`view_refs`)."""
    from .open_part import component_pick  # noqa: PLC0415

    document, raw = FoamApp.ActiveDocument, None
    out = []
    for entry in FoamGui.Selection.getSelectionEx():
        names = tuple(entry.SubElementNames or ())
        points = tuple(getattr(entry, "PickedPoints", ()) or ())
        home = entry.Object.Document.Name
        away = document is not None and home != document.Name
        if away and raw is None:
            raw = FoamGui.Selection.getSelectionEx("", 0)
        for index, sub in enumerate(names or ("",)):
            point = tuple(points[index]) if names and index < len(points) else None
            mapped = component_pick(document, home, entry.Object.Name, sub, raw) if away else None
            name, _dot, sub = mapped.partition(".") if mapped else (entry.Object.Name, "", sub)
            out.append((name, sub, point))
    return out


def _shape(ref):  # pragma: no cover - GUI
    name, _, sub = ref.partition(".")
    obj = FoamApp.ActiveDocument.getObject(name)
    return obj.Shape.getElement(sub) if sub else obj.Shape


def _ends(edge_shape):  # pragma: no cover - GUI
    edge = edge_shape.Edges[0]
    return (tuple(edge.valueAt(edge.FirstParameter)), tuple(edge.valueAt(edge.LastParameter)))


def _toggle(dock, field, rule):  # pragma: no cover - GUI
    """Show only the fields `rule(choice text)` names, now and whenever `field` changes."""
    combo = dock._foamcad_fields[field][0]

    def update(*_args):
        shown, everything = rule(combo.currentText())
        for name in everything:
            dock._foamcad_show_field(name, name in shown)

    combo.currentIndexChanged.connect(update)
    update()


def reading_wanted(asked_on, open_documents) -> bool:
    """open-190 G-N7: a read-only tool's answer is shown only while the document it was asked on is open (a late
    answer reopened the Inspect dock on the next document). BUG-2588: ``asked_on`` is the document itself, since
    a name also matched a new document of the same name opened while the tool ran."""
    return asked_on is None or any(doc is asked_on for doc in open_documents.values())


def reading_cancelled(result) -> bool:
    """open-190 G-N7: a cancelled (or superseded) reading has nothing to show. Closing a document cancels a
    reading still in its worker, and that cancel reaches the tool while the document is still listed."""
    status = getattr(result, "status", None)
    return str(getattr(status, "value", status) or "").upper() == "CANCELLED"


class _SurfaceTool(_FoamCADCommand):
    """Picks + one options panel -> one facade op (preview, Esc, one undo step on Done)."""

    #: False: the tool also works with nothing picked (Spline, Helix).
    needs_picks = True
    #: PLAN-038 F-13-4: True: the pick is a record in the tree, which has no geometry (Delete Relation).
    picks_record = False
    #: M7 D-B038-5: fewer picks than this arm the tool (its panel asks for the rest) instead of refusing
    min_picks = 0
    #: The op only reports; Done shows the result in Inspect.
    read_only = False
    #: False: the facade has no preview for the op (the tool draws its own); the panel asks for none (M7 D-B038-1).
    facade_preview = True
    pick_hint = "select the geometry first"
    prompt = ""
    instructions = ""
    #: PLAN-021 A4-03: labelled pick slots ``(name, label, kinds, limit)`` (limit 0: any number). A tool
    #: with roles opens its form on any selection: the picks fill the slots (`sp.assign_roles`), each slot
    #: can be re-picked or cleared in the form, and the payload reads the slots in role order.
    roles = ()

    def role_fields(self, picks):
        assigned = sp.assign_roles(self.roles, picks)
        return tuple(OptionField(name, label, "pick", (assigned[name][0] if assigned[name] else "")
                                 if limit == 1 else assigned[name], kinds=tuple(kinds), limit=limit)
                     for name, label, kinds, limit in self.roles)

    def fields(self, picks):
        return ()

    def targets(self, picks, values):
        """BUG-2487 item 3: the objects the op reads its point and direction numbers against (in their Shapes'
        frame): every pick, or every role slot's pick."""
        return [pick[0] for pick in (sp.role_picks(self.roles, values) if self.roles else picks)]

    def payload(self, picks, values):
        raise NotImplementedError

    def opened(self, dock, picks):
        """Hook for field wiring once the panel exists."""

    def committed(self, result):
        """Hook after Done or Enter ran the op (the panel may stay open: Keep tool open)."""

    def previewed(self, result):
        """Hook after each live preview ran (the result is passed on unchanged)."""

    def Activated(self):  # pragma: no cover - GUI
        picks = _picks()
        short = not picks or len(picks) < self.min_picks
        if self.needs_picks and short and not self.roles:  # a tool with roles picks inside its form
            if not _arm_keeping_picks(self):
                user_error("[FoamCAD] %s: %s\n" % (tr(self.menu_text), tr(self.pick_hint)))
            return None
        if self.needs_picks and not self.picks_record and refuse_without_geometry(
                self.menu_text, FoamGui.Selection.getSelection()):
            return None
        try:
            fields = self.role_fields(picks) + tuple(self.fields(picks))
        except ValueError as exc:
            user_error("[FoamCAD] %s: %s\n" % (tr(self.menu_text), exc))
            return None
        op = self.operation_id
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(op, own)  # BUG-2777: every key of the op has a control (Advanced)
        # A4-03 / lead note 7: a re-pick inside the form keeps the point where it was clicked (Trim's
        # Keep / Discard read it): the observer appends each new pick, and the newest point for a ref wins.
        known = list(picks)
        watcher = _PickPoints(known) if self.roles else None

        def params(values):
            values = dict(values)
            if not self.roles:
                return kp.with_advanced(op, self.payload(picks, values), values, own)
            return kp.with_advanced(op, self.payload(sp.role_picks(self.roles, values, known), values), values, own)

        if self.read_only:
            def apply(values):
                asked_on = FoamApp.ActiveDocument

                def done(result):
                    self.committed(result)  # first: Deviation keeps its map samples out of Inspect (A4-07)
                    if reading_cancelled(result) or not reading_wanted(asked_on, FoamApp.listDocuments()):
                        return   # open-190 G-N7: its document closed while it ran; no Inspect for nothing open
                    show_result_in_inspect(self.menu_text, result, self.tool_tip)

                self.asked = params(values)
                return invoke_then(op, done, **self.asked)
            check = None
        else:
            def apply(values):
                return invoke_then(op, self.committed, **params(values))

            def check(values):
                result = preview(op, **params(values))
                self.previewed(result)
                return result

            if not self.facade_preview:
                check = None
        dock = show_options(self.__class__.__name__, self.menu_text, fields, apply, preview=check,
                            instructions=tr(self.instructions),
                            prompt=tr(self.prompt))
        if dock is not None:
            if check is not None:  # BUG-1211: a background preview's result reaches previewed too
                dock._foamcad_preview_done = self.previewed
            if watcher is not None:
                watcher.attach(dock)
            if self.read_only:
                _live_reading(dock, apply)
            self.opened(dock, picks)
        elif watcher is not None:
            watcher.detach()
        return dock


class _PickPoints:  # pragma: no cover - GUI
    """Selection observer: every view pick while a form is open, with the point where it was clicked."""

    def __init__(self, known):
        self._known = known
        FoamGui.Selection.addObserver(self)

    def addSelection(self, _doc, obj, sub, point=None):  # noqa: N802 - FoamCAD API
        if point is not None and sub:
            self._known.append((obj, sub, tuple(point)))

    def attach(self, dock):
        dock._foamcad_pick_points = self
        dock.destroyed.connect(lambda *_: self.detach())

    def detach(self):
        try:
            FoamGui.Selection.removeObserver(self)
        except Exception:  # noqa: BLE001 - the application may be closing
            pass


#: How long a read-only analysis waits after the last edit before it reads again (ms).
_LIVE_DELAY_MS = 400


def _live_reading(dock, apply):  # pragma: no cover - GUI
    """PLAN-021 A4-07: a read-only analysis reads again whenever its picks or options change.

    The op only reports (no model change), so it runs as Done does (`invoke_then`, in a worker when
    routed) a short pause after the last edit, and once at open when the picks are complete. A refusal
    (picks incomplete) is shown in the form's status, not as an error.
    """
    from PySide import QtCore  # noqa: PLC0415

    timer = QtCore.QTimer(dock)
    timer.setSingleShot(True)
    timer.setInterval(_LIVE_DELAY_MS)

    def read():
        # BUG-2849: an edit just before the panel closed leaves a reading due; the closed panel has dropped its
        # values (options_host._retire), so the timer stops there instead of reading a closed form.
        values = getattr(dock, "_foamcad_values", None)
        if values is None or getattr(dock, "_foamcad_retired", False):
            timer.stop()
            return
        try:
            apply(values())
        except ValueError as exc:
            dock._foamcad_status.setText(kernel_words(exc))

    timer.timeout.connect(read)
    for widget, units in dock._foamcad_fields.values():
        for control in (widget, units):
            if control is None:
                continue
            for name in ("valueChanged", "currentIndexChanged", "textChanged", "toggled"):
                signal = getattr(control, name, None)
                if signal is not None:
                    signal.connect(lambda *_: timer.start())
                    break
    dock._foamcad_live_timer = timer
    timer.start()


# ------------------------------------------------------------------- curves


class CurveSpline(_SurfaceTool):
    operation_id = "CAD.CURVE.CREATE"
    menu_text = "Spline"
    tool_tip = ("A smooth spline through the picked vertices in pick order, through typed points, "
                "or fitted with poles to one picked edge")
    icon_key = "curvespline"
    kind = "spline"
    needs_picks = False
    prompt = "Click points in the view; Enter finishes."
    instructions = ("Click points in the view, one after the other; Enter finishes, Esc cancels. Points snap to the "
                    "model; a click on the first point closes the curve. Points can be typed too, or pick two or "
                    "more vertices, or one edge to fit, before starting the tool.")

    def fields(self, picks):
        out = (OptionField("closed", "Closed", "bool", False, help="Join the last point back to the first"),
               OptionField("points", "Points", "text", "",
                           help="x, y, z in mm; separate points with ';' (used when no vertices are picked)"))
        if self.kind == "spline":
            out += (OptionField("points_are", "Typed points are", "choice", sp.SPLINE_POINTS[0], sp.SPLINE_POINTS,
                                help="Through points: the spline passes through them. Poles: they are the "
                                     "control polygon of a spline of the given degree"),
                    OptionField("degree", "Pole degree", "int", 3, minimum=1, maximum=25,
                                help="Degree of a spline from typed poles"),
                    OptionField("pole_count", "Fit poles", "int", 32, minimum=4, maximum=500,
                                help="Poles of the cubic spline fitted to one picked edge"),
                    OptionField("tolerance", "Fit tolerance", default=0.0, minimum=0.0,
                                help="Refuse a fit deviating more than this (mm); 0 accepts any fit "
                                     "and reports its deviation"),
                    OptionField("start_tangent", "Start tangent", "text", "",
                                help="Through points or vertices, open: direction x, y, z the spline leaves "
                                     "its first point in; empty leaves it free"),
                    OptionField("end_tangent", "End tangent", "text", "",
                                help="Through points or vertices, open: direction x, y, z the spline arrives "
                                     "at its last point in; empty leaves it free"),
                    OptionField("weights", "Weights", "text", "", group="Advanced",
                                help="Poles only: one weight per pole, or one for all (above 1 pulls the curve "
                                     "toward its pole); empty keeps a plain B-spline"),
                    OptionField("knots", "Knots", "text", "", group="Advanced",
                                help="Poles only: strictly increasing knot values (with Multiplicities)"),
                    OptionField("mults", "Multiplicities", "text", "", group="Advanced",
                                help="Poles only: one multiplicity per knot; they sum to poles + degree + 1"))
        return out

    def payload(self, picks, values):
        return sp.spline(self.kind, picks, values)

    def opened(self, dock, picks):  # pragma: no cover - GUI
        """BUG-4658: each click in the view adds a point, unless the curve already follows picked geometry."""
        from .sketch3d_session import start_clicks  # noqa: PLC0415

        if len(sp.refs(picks, ("Vertex",), objects=False)) >= 2 or (
                self.kind == "spline" and sp.refs(picks, ("Edge",), objects=False)):
            return
        if not picks:  # M7 D-B039-2: clicked or typed points need no pick
            name_target(dock, tr("none needed, a new curve through the clicked or typed points"))
        line, closed = dock._foamcad_fields["points"][0], dock._foamcad_fields["closed"][0]

        def show(*_args):
            try:
                placed = [[float(c.value) for c in point] for point in sp.triples(line.text(), tr("Points"))]
            except ValueError:
                return  # half typed: the preview says what is wrong
            session.set_points(placed)

        def place(at):
            old = line.text().strip().rstrip(";")
            line.setText((old + "; " if old else "") + ", ".join("%.6g" % (round(c, 6) + 0.0) for c in at))
            dock._foamcad_note_edit("points")
            show()
            dock._foamcad_request_preview()

        def close():
            closed.setChecked(True)
            dock._foamcad_request_preview()

        session = start_clicks(dock, self.menu_text, place, close)
        if session is not None:
            line.textChanged.connect(show)
            show()


class CurvePolyline(CurveSpline):
    menu_text = "Polyline"
    tool_tip = "Straight segments through the picked vertices in pick order, or through typed points"
    icon_key = "curvepolyline"
    kind = "polyline"


class CurveHelix(_SurfaceTool):
    operation_id = "CAD.CURVE.CREATE"
    menu_text = "Helix"
    tool_tip = "A helix by radius, pitch and height on an axis; a picked point sets its base"
    icon_key = "curvehelix"
    needs_picks = False
    prompt = "Click in the view to set the base; Enter finishes."
    instructions = "Click in the view to set the base; it snaps to the model. Enter finishes, Esc cancels."

    def fields(self, picks):
        base = next((p[2] for p in picks if p[2] is not None), (0.0, 0.0, 0.0))
        return (OptionField("radius", "Radius", default=10.0, minimum=1e-6),
                OptionField("pitch", "Pitch", default=5.0, minimum=1e-6, help="Rise per turn"),
                OptionField("height", "Height", default=20.0, minimum=1e-6),
                OptionField("angle", "Taper", "angle", 0.0, minimum=-89.9, maximum=89.9,
                            help="Cone angle; 0 is a cylindrical helix"),
                OptionField("axis", "Axis", kind="direction", default="+Z",
                            help="An axis, or pick an edge (its tangent) or a face (its normal)"),
                OptionField("x", "Base X", default=round(base[0], 6), axis="X"),
                OptionField("y", "Base Y", default=round(base[1], 6), axis="Y"),
                OptionField("z", "Base Z", default=round(base[2], 6), axis="Z"),
                OptionField("left_handed", "Left-handed", "bool", False))

    def targets(self, picks, values):
        return ()  # BUG-2487 item 3: a new top-level helix: its axis is in the world

    def payload(self, picks, values):
        return sp.helix(values)

    def opened(self, dock, picks):  # pragma: no cover - GUI
        """BUG-4658: a click in the view sets the base; the size handles stand on it, not on the origin."""
        from . import unit_override  # noqa: PLC0415
        from .commands import primitive_frame  # noqa: PLC0415
        from .sketch3d_session import start_clicks  # noqa: PLC0415

        def place(at):
            for name, value in zip(("x", "y", "z"), at):
                widget, units = dock._foamcad_fields[name]
                shown = units.currentText() if units is not None else unit_override.BASE["length"]
                widget.setValue(unit_override.convert(value, "length", unit_override.BASE["length"], shown))
                dock._foamcad_note_edit(name)
            dock._foamcad_request_preview()

        def turn():
            axis = self.payload(picks, dock._foamcad_values())["axis"]
            if isinstance(axis, str):
                sign = -1.0 if axis.startswith("-") else 1.0
                axis = [sign * (name == axis[-1:].upper()) for name in "XYZ"]
            return FoamApp.Rotation(FoamApp.Vector(0, 0, 1), FoamApp.Vector(*axis))

        primitive_frame(dock, "cylinder", turn)
        start_clicks(dock, self.menu_text, place)


class CurveIso(_SurfaceTool):
    operation_id = "CAD.CURVE.CREATE"
    menu_text = "Iso Curve"
    tool_tip = "The curve of constant U or V across the picked face"
    icon_key = "curveiso"
    pick_hint = "select one face"
    pick_kinds = ("Face",)  # M7 D-B038-6: armed with nothing picked, the tool asks for a face, not any pick

    def fields(self, picks):
        return (OptionField("direction", "Direction", "choice", "U", ("U", "V"),
                            help="U: the curve runs along U at a fixed V; V: the other way", remember=False),
                OptionField("parameter", "Position", "number", 0.5, minimum=0.0, maximum=1.0,
                            help="0..1 across the face's parameter range"))

    def payload(self, picks, values):
        return sp.iso(picks, values)


class CurveProject(_SurfaceTool):
    operation_id = "CAD.CURVE.PROJECT"
    menu_text = "Project Curve"
    tool_tip = "Project the first picked curve onto the faces or bodies picked after it"
    icon_key = "project"
    pick_hint = "select the curve, then the target faces or bodies"
    roles = (("curve", "Curve", ("Edge", "Body"), 1), ("targets", "Onto", ("Face", "Body", "Edge"), 0))
    prompt = "Pick the curve first, then the targets."
    instructions = "The first pick is the curve; everything picked after it is a target."

    def fields(self, picks):
        return (OptionField("mode", "Mode", "choice", "Direction", p5.PROJECT_MODES,
                            help="Direction: along one axis; Normal: along each target's normal; "
                                 "Curve: onto the second picked curve, each along its own direction"),
                OptionField("direction", "Direction", kind="direction", default="-Z",
                            help="An axis, or pick an edge (its tangent) or a face (its normal)"),
                OptionField("target_direction", "Target direction", kind="direction", default="+Y",
                            help="Curve mode: the direction the target curve is swept along"))

    def payload(self, picks, values):
        if values["mode"] != "Curve":
            doc = FoamApp.ActiveDocument
            sp.refuse_extra_sketches(picks, lambda name: getattr(doc.getObject(name), "TypeId", "") if doc else "")
        payload = p5.project_curve(picks, values) if values["mode"] == "Curve" else sp.project(picks, values)
        return framed_payload(payload, self.targets(picks, values), directions=("direction", "target_direction"))

    def opened(self, dock, picks):  # pragma: no cover - GUI
        every = ("direction", "target_direction")
        _toggle(dock, "mode", lambda mode: (("direction",) if mode == "Direction" else
                                            every if mode == "Curve" else (), every))


class CurveIntersect(_SurfaceTool):
    operation_id = "CAD.CURVE.INTERSECT"
    menu_text = "Curve Intersect"
    tool_tip = "The intersection curve of two picked faces or bodies"
    icon_key = "curveintersect"
    pick_hint = "select two faces or two bodies"
    roles = (("first", "First", ("Face", "Body"), 1), ("second", "Second", ("Face", "Body"), 1))

    def payload(self, picks, values):
        return sp.intersect(picks)


class CurveStations(_SurfaceTool):
    operation_id = "CAD.CURVE.INTERSECT"
    menu_text = "Stations"
    tool_tip = "Section curves of the picked body at stations along an axis"
    icon_key = "curvestations"
    pick_hint = "select one body"

    def _defaults(self, name, axis):  # pragma: no cover - GUI
        box = FoamApp.ActiveDocument.getObject(name).Shape.BoundBox
        low, high = {"X": (box.XMin, box.XMax), "Y": (box.YMin, box.YMax), "Z": (box.ZMin, box.ZMax)}[axis]
        return ", ".join("%g" % s for s in sp.default_stations(low, high))

    def fields(self, picks):
        target = picks[0][0]
        return (OptionField("axis", "Axis", "choice", "X", sp.AXES, remember=False),
                OptionField("stations", "Stations (mm)", "text", self._defaults(target, "X"),
                            help="Positions along the axis, separated by commas"))

    def payload(self, picks, values):
        return sp.stations(picks[0][0], values)

    def opened(self, dock, picks):  # pragma: no cover - GUI
        combo, text = dock._foamcad_fields["axis"][0], dock._foamcad_fields["stations"][0]
        combo.currentIndexChanged.connect(
            lambda *_a: text.setText(self._defaults(picks[0][0], combo.currentText())))


class CurveBlend(_SurfaceTool):
    operation_id = "CAD.CURVE.BLEND"
    menu_text = "Blend Curve"
    tool_tip = "A G0/G1/G2 bridge curve between the ends of two picked edges"
    icon_key = "curveblend"
    pick_hint = "select the two edges to bridge"
    min_picks = 2

    def fields(self, picks):
        edges = sp.refs(picks, ("Edge",))
        if len(edges) != 2:
            raise ValueError(tr("select exactly two edges (or two one-edge curves)"))
        start, end = sp.nearest_ends(_ends(_shape(edges[0])), _ends(_shape(edges[1])))
        ends = ("start", "end")
        level = sp.CONTINUITY
        return (OptionField("start_end", "From end of first", "choice", start, ends,
                            help="Defaults to the two closest ends", remember=False),
                OptionField("end_end", "To end of second", "choice", end, ends, remember=False),
                OptionField("start_continuity", "Continuity at first", "choice", "G2", level),
                OptionField("end_continuity", "Continuity at second", "choice", "G2", level),
                OptionField("start_tension", "Tension at first", "number", 1.0, minimum=0.01, maximum=100.0,
                            handle_scale=0.5),
                OptionField("end_tension", "Tension at second", "number", 1.0, minimum=0.01, maximum=100.0,
                            handle_scale=0.5))

    def payload(self, picks, values):
        return sp.blend_curve(picks, values)

    def opened(self, dock, picks):  # pragma: no cover - GUI
        self._doc = FoamApp.ActiveDocument.Name
        dock.destroyed.connect(lambda *_: ro.clear(self._doc, ro.CHANNEL_COMB))
        super().opened(dock, picks)
        request = getattr(dock, "_foamcad_request_preview", None)
        if request is not None:
            request()  # the comb shows as soon as the panel opens

    def previewed(self, result):  # pragma: no cover - GUI
        """D5 (R2-B4): the bridge's curvature comb, live with every preview."""
        art = next((a for a in getattr(result, "artifacts", ()) if a.kind == "curve_blend"), None)
        samples = (art.payload.get("comb") or {}).get("samples") if art is not None else None
        ro.show(self._doc, ro.CHANNEL_COMB, ro.comb_lines(samples), ro.COMB_RGB)


# ----------------------------------------------------------------- surfaces


# ---------------------------------------------------------- armed list tools
#
# SM-41: Loft, Sweep, Fill, Network and Blend Surface take ordered lists of
# picks. The panel opens with or without a selection (what is selected seeds
# the lists); picks in the canvas then land on the active list, the lists are
# reordered and pruned in the panel, and per-edge options also sit on chips in
# the canvas beside their edge.


def _signal_of(widget):  # pragma: no cover - GUI
    # textChanged: a text field (Sweep's Scale law, BUG-2472) changes which fields apply; without it typing a law
    # never showed Law tolerance
    for name in ("toggled", "currentIndexChanged", "valueChanged", "textChanged"):
        signal = getattr(widget, name, None)
        if signal is not None:
            return signal
    return None


class _ListTool(_SurfaceTool):
    """An armed surface tool: `slots` of picks + one options panel -> one facade op."""

    needs_picks = False
    slots = ()
    #: Per-row option name -> choices, or callable(ref) -> choices.
    choices = {}

    def seed(self, model, refs):
        model.seed(refs)

    def lists(self, rows, values):
        raise NotImplementedError

    def shown(self, rows, values):
        """The fields on show; None: every field."""
        return None

    def slots_shown(self, values):
        """BUG-3607: the pick lists on show; None: every list."""
        return None

    def refine(self, dock, values):
        """Hook for enabling fields once the visibility is settled."""

    def landed(self, dock, key):
        """Hook after a pick landed on list `key`."""

    def chip_specs(self, model, dock, panel):
        return ()

    def payload(self, picks, values):  # the lists replace the picks
        raise NotImplementedError

    def Activated(self):  # pragma: no cover - GUI
        from PySide import QtCore

        model = pl.PickList(self.slots)
        self.seed(model, [name + ("." + sub if sub else "") for name, sub, _point in _picks()])
        op = self.operation_id
        state = {"dock": None, "panel": None, "chips": None, "session": None, "closed": False,
                 "queued": False, "say": ""}

        def rows():
            return {key: [dict(row) for row in listed] for key, listed in model.rows.items()}

        fields = tuple(self.fields(()))
        own = tuple(field.name for field in fields)
        fields += kp.option_fields(op, own)  # BUG-2777: every key of the op has a control (Advanced)

        def lists(values):
            values = dict(values)
            return kp.with_advanced(op, self.lists(rows(), values), values, own)

        def apply(values):
            def done(result):
                status = str(getattr(getattr(result, "status", None), "value", ""))
                if status in ("COMMITTED", "REQUIRES_REVIEW"):
                    self.committed(result)
                    model.clear()  # Keep tool open: the next set starts empty
                    changed("rows")

            return invoke_then(op, done, **lists(values))

        def check(values):
            try:
                params = lists(values)
            except ValueError as exc:
                return pl.Waiting(kernel_words(exc))
            return preview(op, **params)

        def header(body):
            state["panel"] = pl.PickPanel(model, body, changed, self.choices)
            return state["panel"].widget

        def changed(_what="rows"):
            if not state["queued"]:
                state["queued"] = True
                QtCore.QTimer.singleShot(0, update)

        def visibility(*_args):
            dock = state["dock"]
            if state["closed"] or dock is None:
                return
            values = dock._foamcad_values()
            shown = self.shown(rows(), values)
            if shown is not None:
                for name in dock._foamcad_fields:
                    dock._foamcad_show_field(name, name in shown or name not in own)  # Advanced keys: always
            state["panel"].show_slots(self.slots_shown(values))
            self.refine(dock, values)

        def update():
            state["queued"] = False
            dock = state["dock"]
            if state["closed"] or dock is None:
                return
            state["panel"].refresh()
            visibility()
            if state["chips"] is not None:
                state["chips"].rebuild(self.chip_specs(model, dock, state["panel"]))
            state["session"].sync()
            if state["say"]:
                state["panel"].say(state["say"])
                state["say"] = ""
            dock._foamcad_request_preview()

        def on_pick(ref, key):
            if key is None:
                state["say"] = model.rejected(ref)
            elif key:
                self.landed(state["dock"], key)
            changed("rows")

        dock = show_options(self.__class__.__name__, self.menu_text, fields, apply,
                            preview=check, instructions=tr(self.instructions), follows_selection=True,
                            header=header,
                            prompt=tr(self.prompt))
        if dock is None:
            return None
        state["dock"] = dock
        dock._foamcad_nothing_picked = lambda: not any(model.rows.values())  # BUG-4255: Done then closes
        state["session"] = pl.PickSession(model, on_pick, dock._foamcad_enter)
        state["say"] = getattr(state["session"], "filter_note", "")  # BUG-4322: a filter set aside for these lists says so
        try:
            state["chips"] = pl.Chips(FoamGui.activeDocument().activeView())
        except Exception:  # noqa: BLE001 - a view without a viewport: the dock lists still work
            state["chips"] = None
        for widget, _units in dock._foamcad_fields.values():
            signal = _signal_of(widget)
            if signal is not None:
                signal.connect(visibility)

        def cleanup(watched, event):
            if event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide) and not state["closed"]:
                state["closed"] = True
                state["session"].close()
                if state["chips"] is not None:
                    state["chips"].close()
            return False

        def followed(text):
            """F-14-2: the lists hold the picks by their new names; `text` says what is missing."""
            state["say"] = text
            changed("rows")

        dock._foamcad_picks_followed = followed
        dock._foamcad_picks = (model, _event_filter(cleanup, dock))  # BUG-215
        dock.installEventFilter(dock._foamcad_picks[1])
        update()
        return dock


def _post_fields(what):  # pragma: no cover - GUI
    """B2: the thin-wall and merge-faces fields Loft and Sweep share (thin wall: a wall of the
    chosen thickness about each section instead of a solid)."""
    return (
        OptionField("thin", "Thin wall", "bool", False,
                    help="Make a wall instead of a solid: a closed section gives a hollow wall, an "
                         "open one a band (round-ended, or one-sided with Wall side Left / Right)", remember=False),
        OptionField("thin_wall", "Wall thickness", "length", 1.0, minimum=1e-4, maximum=1000.0,
                    help="Thickness of the thin wall", remember=False),
        OptionField("thin_side", "Wall side", "choice", "Both", sp.THIN_SIDES, group="Advanced",
                    help="Which side of the section the wall lies on. Closed section: Inside, "
                         "Outside or Both. Open section: Both (round-ended band), or Left / Right "
                         "of its travel direction for a one-sided wall (seen from the positive "
                         "side of the section plane)", remember=False),
        OptionField("merge_faces", "Merge faces", "bool", False, group="Advanced",
                    help=tr("Join coplanar or co-surface faces the %s leaves split") % what),
    )


def _end_chip(dock, end):  # pragma: no cover - GUI
    def build(chip):
        chip.mirror(end, dock._foamcad_fields[end][0])
        chip.scrub(end + "_weight", "Weight", dock._foamcad_fields[end + "_weight"][0])
    return build


def _row_combo(panel, key, index, name, choices):  # pragma: no cover - GUI
    def build(chip):
        chip.combo("%s_%d_%s" % (key, index, name), choices, panel.model.rows[key][index][name],
                   lambda text: panel.set(key, index, name, text))
    return build


class Loft(_ListTool):
    operation_id = "CAD.LOFT"
    menu_text = "Loft"
    tool_tip = "Blend through ordered sections, with optional guides and tangent or normal ends"
    icon_key = "loft"
    prompt = "Pick the sections in order."
    instructions = ("Pick the sections in order. Guides make the loft follow rails; a start or "
                    "end face makes that end leave tangent to it. A centreline sweeps the sections "
                    "along it; seam vertices (one per section) and Normal interior sections shape "
                    "the blend; a cut body has the loft removed from it.")
    slots = (pl.Slot("sections", "Sections", ("Body", "Edge"), whole=True, faces=True,
                     attrs=(("interior", "Free"),)),
             pl.Slot("guides", "Guides", ("Edge", "Body")),
             pl.Slot("guide_first_face", "Face tangent to first guide", ("Face",), limit=1),
             pl.Slot("guide_last_face", "Face tangent to last guide", ("Face",), limit=1),
             pl.Slot("start_face", "Start face", ("Face",), limit=1),
             pl.Slot("end_face", "End face", ("Face",), limit=1),
             pl.Slot("centerline", "Centreline", ("Edge", "Body"), limit=1, whole=True),
             pl.Slot("guide", "Scale guide (centreline)", ("Edge", "Body"), limit=1, whole=True),
             pl.Slot("seams", "Seam vertices", ("Vertex",)),
             pl.Slot("cut_from", "Cut from body", ("Body",), limit=1, whole=True))
    #: Per-row option name -> choices: an interior section is crossed normal to its plane.
    choices = {"interior": sp.INTERIOR_CHOICES}

    def fields(self, picks):
        from foamcad.cad.features import LOFT_MAX_DEGREE, LOFT_MIN_DEGREE

        return (
            OptionField("solid", "Solid", "bool", True,
                        help="Cap the ends; every section must be a closed wire"),
            OptionField("ruled", "Ruled", "bool", False,
                        help="Straight segments between sections instead of a smooth blend"),
            OptionField("closed", "Closed", "bool", False, help="Blend the last section back to the first"),
            # ISSUE-31: sections with many edges can need a higher degree.
            OptionField("max_degree", "Max degree", "int", 5, minimum=LOFT_MIN_DEGREE,
                        maximum=LOFT_MAX_DEGREE,
                        help="Highest B-spline degree of the smooth blend; raise it "
                             "when a loft through many-edged sections fails"),
            # SM-06: sections with different edge layouts loft slowly and twist.
            OptionField("normalize", "Normalize sections", "bool", False,
                        help="Refit every section as one B-spline edge with a shared "
                             "direction, seam and pole count; the sketches are kept"),
            OptionField("tolerance", "Normalize tolerance", "length", 0.05, minimum=1e-4, maximum=100.0,
                        help="Largest distance a normalized section may move from its sketch"),
            OptionField("start", "Start", "choice", "G0", sp.LOFT_CONDITIONS,
                        help="Normal: leave the first section square to its plane; Tangent: "
                             "leave it tangent to the start face"),
            OptionField("end", "End", "choice", "G0", sp.LOFT_CONDITIONS,
                        help="Normal: arrive square to the last section; Tangent: tangent to the end face"),
            OptionField("start_weight", "Start weight", "number", 1.0, minimum=0.01, maximum=100.0,
                        help="How far the start condition reaches into the loft", handle_scale=0.5),
            OptionField("end_weight", "End weight", "number", 1.0, minimum=0.01, maximum=100.0,
                        help="How far the end condition reaches into the loft", handle_scale=0.5),
            OptionField("samples", "Samples per section", "int", 8, minimum=2, maximum=64),
            OptionField("fit_tolerance", "Fit tolerance", "length", 0.01, minimum=1e-6, maximum=10.0,
                        help="Largest allowed distance from a section or guide to the surface"),
            OptionField("guide_weight", "Guide tangent weight", "number", 1.0, minimum=0.01, maximum=10.0,
                        help="How far a guide's tangency to its face reaches into the surface (a multiple "
                             "of the guide spacing); applies to the faces picked for the first / last guide"),
            OptionField("interior_weight", "Interior weight", "number", 1.0, minimum=0.01, maximum=100.0,
                        help="How far a Normal interior section's condition reaches (a multiple of "
                             "the loft's length)"),
            OptionField("scale", "End scale", "number", 1.0, minimum=0.01, maximum=100.0,
                        help="Centreline loft: section size at the end of the curve, linear from 1 at the start"),
            OptionField("twist", "Twist (deg)", "number", 0.0, minimum=-3600.0, maximum=3600.0,
                        help="Centreline loft: rotation of the sections about the curve from start to end"),
            OptionField("twist_turns", "Twist (turns)", "number", 0.0, minimum=-50.0, maximum=50.0,
                        help="The same twist in whole and part turns (1 = 360 deg); use one of the two"),
            *_post_fields(tr("loft")),
        )

    def lists(self, rows, values):
        return sp.loft(rows, values)

    def shown(self, rows, values):
        return sp.loft_shown(rows, values)

    def refine(self, dock, values):  # pragma: no cover - GUI
        # A ruled loft is degree 1 between sections; MaxDegree does not apply.
        dock._foamcad_fields["max_degree"][0].setEnabled(not values["ruled"])
        dock._foamcad_fields["tolerance"][0].setEnabled(bool(values["normalize"]))

    def landed(self, dock, key):  # pragma: no cover - GUI
        if key in ("start_face", "end_face"):
            dock._foamcad_fields[key[:-5]][0].setCurrentText("Tangent")

    def chip_specs(self, model, dock, panel):  # pragma: no cover - GUI
        sections = model.refs("sections")
        if len(sections) < 2 or model.rows["guides"]:
            return ()
        return (("start", "Start", pl.anchor(sections[0]), _end_chip(dock, "start")),
                ("end", "End", pl.anchor(sections[-1]), _end_chip(dock, "end")))


def sweep_seed(refs):
    """PLAN-027 B (BUG-3967): pre-selected Sweep picks as ``(profiles, path)``: the path is the last picked object
    (whole, or its edges picked in order); every pick before it is a profile, in order."""
    refs = list(refs)
    if len(refs) < 2:
        return refs, []
    last = str(refs[-1]).partition(".")[0]
    split = len(refs)
    while split > 1 and str(refs[split - 1]).partition(".")[0] == last:
        split -= 1
    return refs[:split], refs[split:]


class Sweep(_ListTool):
    operation_id = "CAD.SWEEP"
    menu_text = "Sweep"
    tool_tip = "Sweep one or more profiles along a path, with orientation, scale and twist"
    icon_key = "sweep"
    prompt = "Pick the profile, then the path."
    instructions = ("Pick the profile (or several sections, in order), then the path: one "
                    "object, or edges of one object in order. A guide curve starting on the profile "
                    "scales it along the path (two guides also shift and turn it); a cut body has the "
                    "sweep removed from it.")
    slots = (pl.Slot("profiles", "Profiles", ("Body", "Edge"), whole=True, faces=True, hand_on=1),
             pl.Slot("path", "Path", ("Edge", "Body")),
             pl.Slot("auxiliary", "Auxiliary spine", ("Body", "Edge"), limit=1, whole=True),
             pl.Slot("guide", "Guide curves (one or two)", ("Edge", "Body"), limit=2, whole=True),
             pl.Slot("cut_from", "Cut from body", ("Body",), limit=1, whole=True),
             pl.Slot("helix_axis_edge", "Helix axis edge", ("Edge", "Body"), limit=1))

    def seed(self, model, refs):
        # BUG-3967: two profiles and a path pre-selected put everything after the first into Path
        profiles, path = sweep_seed(refs)
        for ref in profiles:
            model.add_to("profiles", ref)
        if profiles:
            model.active = "path"
            model.seed(path)

    def fields(self, picks):
        from foamcad.cad.features import SWEEP_TRANSITIONS

        # BUG-3607: the panel needed scrolling; the law and helix options open on demand (a remembered value
        # opens its group, BUG-2739), the everyday ones stay in view.
        law, helix = "Scale and twist laws", "Helix"
        return (
            OptionField("solid", "Solid", "bool", True,
                        help="Cap the ends; the profile must be a closed wire"),
            OptionField("mode", "Orientation", "choice", "Corrected", sp.SWEEP_MODES,
                        help="Frenet keeps helical sweeps from twisting; Binormal holds one "
                             "direction; Auxiliary follows a second spine"),
            OptionField("binormal", "Binormal", "choice", "Z", tuple(sp.DIRECTIONS), remember=False),
            OptionField("transition", "Corner transition", "choice", SWEEP_TRANSITIONS[1],
                        SWEEP_TRANSITIONS, help="How the profile turns at sharp corners of the path"),
            OptionField("scale", "End scale", "number", 1.0, minimum=0.01, maximum=100.0,
                        help="Profile size at the end of the path, linear from 1 at the start"),
            OptionField("scale_law", "Scale law", "text", "", group=law,
                        help="Scale table along the path, rows s: k, or s: kx, ky for a law per profile axis "
                             "(kx along the profile's own X, ky along its Y, turned with any twist), separated "
                             "by ';' from s = 0 to s = 1, e.g. 0: 1, 1; 0.5: 0.5, 1.5; 1: 1, 1. Use it instead "
                             "of End scale"),
            OptionField("twist", "Twist (deg)", "number", 0.0, minimum=-3600.0, maximum=3600.0,
                        help="Rotation of the profile about the path from start to end"),
            OptionField("twist_turns", "Twist (turns)", "number", 0.0, minimum=-50.0, maximum=50.0, group=law,
                        help="The same twist in whole and part turns (1 = 360 deg); use one of the two"),
            OptionField("helix_pitch", "Helix pitch", "length", 0.0, minimum=0.0, maximum=10000.0, group=helix,
                        help="Above 0 the profile sweeps along a helix of this pitch that starts at the "
                             "profile's centre (thread, spring) and no path is picked"),
            OptionField("helix_turns", "Helix turns", "number", 1.0, minimum=0.01, maximum=1000.0, group=helix),
            OptionField("helix_axis", "Helix axis", "choice", "Z", ("X", "Y", "Z"), group=helix,
                        help="Global axis through the origin the helix winds around; a picked Helix axis "
                             "edge (a straight edge or datum line anywhere) replaces it", remember=False),
            OptionField("helix_left", "Left-handed", "bool", False, group=helix),
            OptionField("tolerance", "Law tolerance", "length", 0.01, minimum=1e-6, maximum=10.0, group=law,
                        help="Largest allowed deviation of a scaled, twisted or guided sweep"),
            OptionField("orientation", "Profile placement", "choice", sp.ORIENTATIONS[0], sp.ORIENTATIONS,
                        help="As drawn sweeps each section where it lies; Normal to path turns it so "
                             "its plane is square to the path (start / end tangency)"),
            *_post_fields(tr("sweep")),
        )

    def lists(self, rows, values):
        return sp.sweep(rows, values)

    def shown(self, rows, values):
        return sp.sweep_shown(values, rows)

    def slots_shown(self, values):
        return sp.sweep_slots_shown(values)


class SurfaceFill(_ListTool):
    operation_id = "CAD.SURFACE.FILL"
    menu_text = "Surface Fill"
    tool_tip = "Fill a hole from boundary edges, with tangent/curvature conditions, guides and points"
    icon_key = "surffill"
    prompt = "Pick the boundary edges in order around the hole."
    instructions = ("Pick the boundary edges in order around the hole (or one wire or open "
                    "body). Set G1/G2 and the support face per edge; guides and points shape the inside.")
    slots = (pl.Slot("boundaries", "Boundary", ("Edge", "Body"),
                     attrs=(("continuity", "G0"), ("support", "none"))),
             pl.Slot("guides", "Guides", ("Edge",), attrs=(("continuity", "G0"), ("support", "none"))),
             pl.Slot("points", "Points", ("Vertex",)))

    @property
    def choices(self):  # pragma: no cover - GUI
        return {"continuity": sp.CONTINUITY, "support": lambda ref: pl.support_choices(ref, "none")}

    def fields(self, picks):
        advanced = "Advanced"
        return (
            OptionField("wire", "Boundary wire", "int", 0, minimum=0, maximum=99,
                        help="Index of the closed wire to fill, when the object has several"),
            OptionField("constrained", "Coons patch (3-4 edges)", "bool", False,
                        help="Fill 3 or 4 edges with one B-spline patch, G0 or G1 per edge, instead of a "
                             "plate fit; the first and third edges face each other (U), the second and fourth (V)"),
            OptionField("swap_uv", "Swap U / V", "bool", False,
                        help="Start the Coons patch at the second edge, so U and V trade places"),
            OptionField("degree", "Degree", "int", 3, minimum=2, maximum=15, group=advanced),
            OptionField("points_on_curve", "Points on curve", "int", 15, minimum=2, maximum=200,
                        group=advanced),
            OptionField("iterations", "Iterations", "int", 2, minimum=1, maximum=20, group=advanced),
            OptionField("max_degree", "Max degree", "int", 8, minimum=2, maximum=25, group=advanced),
            OptionField("max_segments", "Max segments", "int", 9, minimum=1, maximum=100, group=advanced),
            OptionField("anisotropy", "Anisotropy", "bool", False, group=advanced),
            OptionField("tolerance_3d", "3D tolerance", "length", 0.01, minimum=1e-6, maximum=10.0,
                        group=advanced),
            OptionField("tolerance_g1", "G1 tolerance (deg)", "number", 0.573, minimum=0.001,
                        maximum=45.0, group=advanced),
            OptionField("tolerance_g2", "G2 tolerance", "number", 0.1, minimum=1e-4, maximum=10.0,
                        group=advanced),
            OptionField("tolerance_2d", "2D tolerance", "number", 1e-5, minimum=1e-9, maximum=1.0,
                        group=advanced, help="Parametric-space tolerance of the boundary curves"),
        )

    def lists(self, rows, values):
        doc = FoamApp.ActiveDocument

        def edges_of(name):  # M7 D-B040-2: whole curve objects picked in the tree are their edges
            obj = doc.getObject(name) if doc is not None else None
            return len(obj.Shape.Edges) if obj is not None and hasattr(obj, "Shape") else 0

        return sp.fill(rows, values, edges_of)

    def shown(self, rows, values):
        return sp.fill_shown(rows, values)

    def chip_specs(self, model, dock, panel):  # pragma: no cover - GUI
        specs = []
        for key in ("boundaries", "guides"):
            for index, row in enumerate(model.rows[key]):
                if "." in row["ref"]:
                    specs.append(("%s_%d" % (key, index), "%d" % (index + 1), pl.anchor(row["ref"]),
                                  _row_combo(panel, key, index, "continuity", sp.CONTINUITY)))
        return specs


class SurfaceNetwork(_ListTool):
    operation_id = "CAD.SURFACE.NETWORK"
    menu_text = "Network"
    tool_tip = "A surface from 2-4 boundary edges, or a Gordon surface through profiles and guides"
    icon_key = "surfnetwork"
    prompt = "Pick 2-4 boundary edges, or the profiles then the guides."
    instructions = ("Pick 2-4 boundary edges, or the profiles then (on Guides) the guides "
                    "for a surface through both.")
    slots = (pl.Slot("curves", "Boundary / profiles", ("Edge", "Body")),
             pl.Slot("guides", "Guides", ("Edge", "Body")),
             pl.Slot("guide_first_face", "Face tangent to first guide", ("Face",), limit=1),
             pl.Slot("guide_last_face", "Face tangent to last guide", ("Face",), limit=1))

    def seed(self, model, refs):
        if len(refs) > 4:
            half = len(refs) // 2
            for ref in refs[:half]:
                model.add_to("curves", ref)
            for ref in refs[half:]:
                model.add_to("guides", ref)
        else:
            model.seed(refs)

    def fields(self, picks):
        return (OptionField("fill_type", "Fill type", "choice", "Stretch", sp.NETWORK_FILL_TYPES,
                            help="Boundary fill: Constrained is a constrained filling; its limits are under "
                                 "Advanced"),
                OptionField("samples", "Samples per span", "int", 8, minimum=2, maximum=64),
                OptionField("tolerance", "Tolerance", default=0.01, minimum=1e-6,
                            help="Largest allowed distance from a curve to the surface"),
                OptionField("guide_weight", "Guide tangent weight", "number", 1.0, minimum=0.01, maximum=10.0,
                            help="How far a guide's tangency to its face reaches into the surface (a "
                                 "multiple of the guide spacing); applies to the faces picked for the "
                                 "first / last guide"))

    def lists(self, rows, values):
        return sp.network(rows, values)

    def shown(self, rows, values):
        return set(sp.NETWORK_FIELDS[sp.network_mode(rows)])


def _tension(dock, side, with_continuity):  # pragma: no cover - GUI
    def build(chip):
        if with_continuity:
            chip.mirror("continuity", dock._foamcad_fields["continuity"][0])
        chip.scrub(side + "_tension", "Tension", dock._foamcad_fields[side + "_tension"][0])
    return build


class SurfaceBlend(_ListTool):
    operation_id = "CAD.SURFACE.BLEND"
    menu_text = "Blend Surface"
    tool_tip = "A G1/G2 blend face between a picked edge on each of two faces"
    icon_key = "surfblend"
    prompt = "Pick one edge on each face."
    instructions = ("Pick one edge on each face. When an edge bounds two faces, choose the "
                    "support face in its row. Under Shape: a conic section, a rolling ball of a "
                    "radius, variable tension, and optional hold lines the blend starts from.")
    slots = (pl.Slot("first", "First edge", ("Edge",), limit=1, attrs=(("support", "auto"),)),
             pl.Slot("second", "Second edge", ("Edge",), limit=1, attrs=(("support", "auto"),)),
             pl.Slot("first_hold", "First hold line (optional)", ("Edge",), limit=1),
             pl.Slot("second_hold", "Second hold line (optional)", ("Edge",), limit=1))

    #: The B4 shape fields; each is shown only for the mode that reads it.
    HOLD_ONLY = ("section", "first_tension_end", "second_tension_end", "trim_support")
    CONIC_ONLY = ("rho", "rho_end")
    BALL_ONLY = ("radius", "ball_side")

    @property
    def choices(self):  # pragma: no cover - GUI
        return {"support": lambda ref: pl.support_choices(ref, "auto")}

    def shown(self, rows, values):  # pragma: no cover - GUI
        hidden = set()
        rolling = values.get("mode") == "Rolling ball"
        if rolling:
            hidden.update(self.HOLD_ONLY + self.CONIC_ONLY)
        else:
            hidden.update(self.BALL_ONLY)
            if values.get("section") != "Conic":
                hidden.update(self.CONIC_ONLY)
        return {name for name in self._field_names if name not in hidden}

    def refine(self, dock, values):  # pragma: no cover - GUI
        """Conic and rolling-ball blends are G1: pin Continuity to G1 while they are chosen."""
        combo = dock._foamcad_fields["continuity"][0]
        pinned = sp.blend_g1_only(values)
        if pinned and combo.currentText() != "G1":
            combo.setCurrentText("G1")
        combo.setEnabled(not pinned)

    def seed(self, model, refs):  # pragma: no cover - GUI
        faces = [ref for ref in refs if pl.kind_of(ref) == "Face"]
        model.seed([ref for ref in refs if ref not in faces])
        for face in faces:
            for key in ("first", "second"):
                rows = model.rows[key]
                if rows and rows[0]["support"] == "auto" and face in pl.support_choices(rows[0]["ref"]):
                    model.set(key, 0, "support", face)
                    break

    def fields(self, picks):
        return (OptionField("continuity", "Continuity", "choice", "G2", ("G1", "G2")),
                OptionField("first_tension", "Tension at first", "number", 1.0, minimum=0.05, maximum=10.0,
                            handle_scale=0.5),
                OptionField("second_tension", "Tension at second", "number", 1.0, minimum=0.05, maximum=10.0,
                            handle_scale=0.5),
                OptionField("reverse", "Reverse second edge", "choice", "Auto", ("Auto", "Yes", "No"),
                            help="Auto pairs the edges' nearest ends", remember=False),
                OptionField("mode", "Blend type", "choice", "Hermite", tuple(sp.BLEND_MODES), group="Shape",
                            help="Hermite: a Bezier section between the edges (G1 / G2, hold lines). "
                                 "Rolling ball: a circular section of the Radius, G1 to both faces"),
                OptionField("section", "Section", "choice", "Cubic", tuple(sp.BLEND_SECTIONS), group="Shape",
                            help="Cubic: G1 / G2. Conic: an exact conic section (circle, ellipse, "
                                 "parabola, hyperbola by Rho), G1 only"),
                OptionField("rho", "Rho (conic fullness)", "number", 0.5, minimum=0.05, maximum=0.95,
                            group="Shape", help="0.5 is a parabola; below it flatter, above it fuller"),
                OptionField("rho_end", "Rho at the far end", "number", 0.0, minimum=0.0, maximum=0.95,
                            group="Shape", help="0 keeps Rho constant; otherwise Rho varies along the blend"),
                OptionField("first_tension_end", "Tension at first, far end", "number", 0.0, minimum=0.0,
                            maximum=10.0, group="Shape",
                            help="0 keeps the tension constant along the blend (variable section)"),
                OptionField("second_tension_end", "Tension at second, far end", "number", 0.0, minimum=0.0,
                            maximum=10.0, group="Shape",
                            help="0 keeps the tension constant along the blend (variable section)"),
                OptionField("radius", "Radius", default=5.0, minimum=1e-6, group="Shape",
                            help="Rolling ball radius"),
                OptionField("ball_side", "Ball side", "choice", "Normal", tuple(sp.BLEND_BALL_SIDES),
                            group="Shape", help="Which side of the faces the ball rolls on", remember=False),
                OptionField("trim_support", "Trim support at hold line", "bool", False, group="Shape",
                            help="Cut a support face back to its hold line and sew it to the blend (BUG-940)"))

    @property
    def _field_names(self):
        return [f.name for f in self.fields(())]

    def lists(self, rows, values):
        return sp.blend_surface(rows, values)

    def chip_specs(self, model, dock, panel):  # pragma: no cover - GUI
        return tuple((side, side.capitalize(), pl.anchor(model.refs(side)[0]),
                      _tension(dock, side, side == "first"))
                     for side in ("first", "second") if model.rows[side])


# --------------------------------------------------------------------- edit


_MOVES = ("dx", "dy", "dz", "distance")


def _mm(value):
    from foamcad.cad.units import to_mm  # noqa: PLC0415

    return float(value) if isinstance(value, (int, float)) else to_mm(value)


class _PoleTool(_SurfaceTool):
    """Edit Curve / Edit Surface: the panel plus a canvas pole session (pole_editor)."""

    surface = False
    _session = None
    _target = None
    session_class = pe.PoleSession  # a tool with more drag modes (Style Spline) names its own

    def base(self):  # pragma: no cover - GUI
        """(poles by key, normals by key) of the target as it is now."""
        raise NotImplementedError

    def live(self):
        session = self._session
        return session if session is not None and session.filter is not None else None

    def typed(self, values):
        """(delta, distance) in mm of the panel's typed move."""
        delta = tuple(_mm(values[k]) for k in ("dx", "dy", "dz"))
        return delta, (_mm(values["distance"]) if "distance" in values else 0.0)

    def moves(self, values, move_action):
        """The session's moves with the typed fields folded in; None without a session."""
        session = self.live()
        if session is None or not move_action:
            return None
        session.set_typed(*self.typed(values))
        return session.groups()

    def opened(self, dock, picks):  # pragma: no cover - GUI
        try:
            base, normals = self.base()
            view = FoamGui.activeDocument().activeView()
            session = self.session_class(view, base, normals, status=dock._foamcad_status.setText)
        except Exception as exc:  # noqa: BLE001 - the typed fields still work
            FoamApp.Console.PrintWarning(f"[FoamCAD] {self.menu_text}: no canvas poles ({exc})\n")
            return
        self._session = pe.attach(dock, session)
        session.dock = dock
        fields = dock._foamcad_fields
        session.read_typed = lambda: self.typed(dock._foamcad_values())
        shown = [list(session.selected)]

        def zero_moves():
            for name in _MOVES:
                if name in fields:
                    fields[name][0].setValue(0.0)

        def changed():
            if session.selected != shown[0]:
                shown[0] = list(session.selected)
                fields["poles"][0].setText(pe.format_poles(session.selected))
                zero_moves()
            dock._foamcad_request_preview()

        def typed_poles(text):
            from .options_host import report_status  # noqa: PLC0415

            try:
                keys = pe.parse_poles(text, self.surface)
            except ValueError as exc:
                report_status(dock, kernel_words(exc), invalid=True)  # C2-host: explained beside the form, Done blocked
                return
            outside = [k for k in keys if k not in session.base]
            if outside:
                report_status(dock, tr("poles {format_poles} are outside the {items} grid").format(
                                        format_poles=pe.format_poles(outside),
                                        items=' x '.join(str(n) for n in session.shape)), invalid=True)
            elif getattr(dock, '_foamcad_clear_invalid', None) is not None:
                dock._foamcad_clear_invalid()
            session.pick(keys)
            if session.selected != shown[0]:
                shown[0] = list(session.selected)
                zero_moves()

        session.on_change = changed
        fields["poles"][0].textEdited.connect(typed_poles)
        fields["mode"][0].currentIndexChanged.connect(  # BUG-2459: the value, not the drawn text
            lambda *_: setattr(session, "mode", fields["mode"][0].currentText()))
        fields["action"][0].currentIndexChanged.connect(
            lambda *_: session.show(fields["action"][0].currentText() == "Move poles"))
        session.mode = fields["mode"][0].currentText()
        session.show(fields["action"][0].currentText() == "Move poles")
        session.pick(pe.parse_poles(fields["poles"][0].text(), self.surface))
        shown[0] = list(session.selected)
        self.wire(dock, session)

    def wire(self, dock, session):  # pragma: no cover - GUI
        """Fields only some tools have (locks, symmetry, zebra)."""

    def rebase(self):  # pragma: no cover - GUI
        """After a commit with Keep tool open: the session starts again on the result."""
        session = self.live()
        if session is None:
            return
        session.rebase(*self.base())
        fields = session.dock._foamcad_fields
        fields["poles"][0].setText("")
        for name in _MOVES:
            if name in fields:
                fields[name][0].setValue(0.0)


class EditCurve(_PoleTool):
    operation_id = "CAD.CURVE.EDIT"
    menu_text = "Edit Curve"
    tool_tip = "Move poles, insert or remove a knot, or raise the degree of a spline"
    icon_key = "curveedit"
    pick_hint = "select a spline made with Spline"
    prompt = "Drag a pole in the view, or list poles and type a move."
    instructions = ("Drag a pole in the view (Shift-click adds poles), or list poles and type a move. "
                    "Every move of the session is one step on Done.")

    def fields(self, picks):
        self._session, self._target = None, picks[0][0]
        obj = FoamApp.ActiveDocument.getObject(picks[0][0])
        degree = int(getattr(obj, "Degree", 3) or 3)
        ends = ("none", "G0", "G1", "G2")
        return (OptionField("action", "Action", "choice", "Move poles", tuple(sp.EDIT_ACTIONS)),
                OptionField("mode", "Drag", "choice", pe.MODES[0], pe.MODES[:-1],
                            help="How a drag in the view moves the picked poles"),
                OptionField("poles", "Poles", "text", "1", help="1-based pole numbers, e.g. 2, 3"),
                OptionField("dx", "Move X", axis="X"), OptionField("dy", "Move Y", axis="Y"),
                OptionField("dz", "Move Z", axis="Z"),
                OptionField("preserve_start", "Keep start", "choice", "none", ends,
                            help="Continuity the start must keep with its neighbour"),
                OptionField("preserve_end", "Keep end", "choice", "none", ends),
                OptionField("parameter", "At", "number", 0.5, minimum=0.0, maximum=1.0,
                            help="0..1 along the curve"),
                OptionField("multiplicity", "Multiplicity", "int", 1, minimum=1, maximum=max(1, degree)),
                OptionField("weights", "Weights", "text", "",
                            help="Set weights: one number for every listed pole, or one per listed pole; above 1 "
                                 "pulls the curve toward the pole, below 1 pushes it away"),
                OptionField("knot", "Knot", "int", 2, minimum=1, maximum=1000, help="1-based interior knot"),
                OptionField("tolerance", "Tolerance", default=0.01, minimum=1e-6,
                            help="Largest allowed shape change"),
                OptionField("degree", "Degree", "int", min(25, degree + 1), minimum=1, maximum=25))

    def base(self):  # pragma: no cover - GUI
        return pe.curve_base(FoamApp.ActiveDocument.getObject(self._target).Shape.Edges[0]), {}

    def payload(self, picks, values):
        move = sp.EDIT_ACTIONS[values["action"]] == "move_poles"
        return sp.edit_curve(self._target or picks[0][0], values, self.moves(values, move))

    def opened(self, dock, picks):  # pragma: no cover - GUI
        every = tuple(name for names in sp.EDIT_FIELDS.values() for name in names)
        _toggle(dock, "action", lambda label: (sp.EDIT_FIELDS[sp.EDIT_ACTIONS[label]], every))
        super().opened(dock, picks)

    def committed(self, result):  # pragma: no cover - GUI
        if result is not None and result.succeeded:
            self.rebase()


class EditSurface(_PoleTool):
    operation_id = "CAD.SURFACE.EDIT"
    menu_text = "Edit Surface"
    tool_tip = ("Move the poles of a B-spline patch with boundary locks and symmetry, insert a knot or "
                "raise its degree")
    icon_key = "surfedit"
    pick_hint = "select an untrimmed face (a loft, network or blend patch)"
    surface = True
    prompt = "Drag a pole in the view, or list poles and type a move."
    instructions = ("Drag a pole in the view (Shift-click adds poles), or list i,j poles and type a move. "
                    "Locks keep a side's position (G0), tangency (G1) or curvature (G2). "
                    "Every move of the session is one step on Done.")

    def fields(self, picks):
        name, sub, _point = picks[0]
        self._session = None
        self._target = f"{name}.{sub}" if sub.startswith("Face") else name
        face = self.face()
        pe.surface_base(face)  # a trimmed or non-B-spline face is refused before the panel opens
        surface = getattr(face, "Surface", None)
        degree = (surface.UDegree, surface.VDegree) if hasattr(surface, "UDegree") else (3, 3)
        self._degree = degree
        levels = ("none",) + sp.CONTINUITY
        return (OptionField("action", "Action", "choice", "Move poles", tuple(sp.SURFACE_EDIT_ACTIONS)),
                OptionField("mode", "Drag", "choice", pe.MODES[0], pe.MODES,
                            help="How a drag in the view moves the picked poles; Normal moves each "
                                 "along the surface normal at it"),
                OptionField("poles", "Poles", "text", "",
                            help="1-based i,j pairs separated by ';', e.g. 2,3; 3,3; or 'row N' / 'col N' "
                                 "for a whole row or column of the control net"),
                OptionField("dx", "Move X", axis="X"), OptionField("dy", "Move Y", axis="Y"),
                OptionField("dz", "Move Z", axis="Z"),
                OptionField("distance", "Along normal", help="Moves each picked pole along its normal"),
                OptionField("weights", "Weights", "text", "",
                            help="Set weights: one number for every listed pole, or one per listed pole"),
                OptionField("lock_u0", "Lock u start", "choice", "none", levels, group="Locks"),
                OptionField("lock_u1", "Lock u end", "choice", "none", levels, group="Locks"),
                OptionField("lock_v0", "Lock v start", "choice", "none", levels, group="Locks"),
                OptionField("lock_v1", "Lock v end", "choice", "none", levels, group="Locks"),
                OptionField("symmetry", "Symmetry", "choice", "none", ("none", "XY", "XZ", "YZ"),
                            help="A pole's mirror partner across this plane follows it", remember=False),
                OptionField("zebra", "Zebra stripes", "bool", False,
                            help="Reflection stripes on the patch and its preview"),
                OptionField("direction", "Direction", "choice", "u", ("u", "v"), remember=False),
                OptionField("parameter", "At", "number", 0.5, minimum=0.0, maximum=1.0,
                            help="0..1 across the patch"),
                OptionField("multiplicity", "Multiplicity", "int", 1, minimum=1, maximum=max(degree)),
                OptionField("u_degree", "u degree", "int", degree[0], minimum=1, maximum=25),
                OptionField("v_degree", "v degree", "int", degree[1], minimum=1, maximum=25),
                OptionField("knot", "Knot", "int", 2, minimum=2, maximum=1000,
                            help="Remove knot: the interior knot index in Direction (2 is the first)"),
                OptionField("tolerance", "Tolerance", default=0.01, minimum=1e-6,
                            help="Remove knot / Reduce degree: refused when the surface moves more"))

    def face(self):  # pragma: no cover - GUI
        name, _, sub = self._target.partition(".")
        shape = FoamApp.ActiveDocument.getObject(name).Shape
        if sub:
            return shape.getElement(sub)
        if len(shape.Faces) != 1:
            raise ValueError(tr("{name} has {count} faces; pick one face").format(name=name, count=len(shape.Faces)))
        return shape.Faces[0]

    def base(self):  # pragma: no cover - GUI
        return pe.surface_base(self.face())

    def payload(self, picks, values):
        move = sp.SURFACE_EDIT_ACTIONS[values["action"]] == "move_poles"
        surface = getattr(self.face(), "Surface", None)
        grid = (surface.NbUPoles, surface.NbVPoles) if hasattr(surface, "NbUPoles") else None
        return sp.edit_surface(self._target, values, self.moves(values, move), grid=grid)

    def opened(self, dock, picks):  # pragma: no cover - GUI
        every = tuple(name for names in sp.SURFACE_EDIT_FIELDS.values() for name in names)
        _toggle(dock, "action",
                lambda label: (sp.SURFACE_EDIT_FIELDS[sp.SURFACE_EDIT_ACTIONS[label]], every))
        action = dock._foamcad_fields["action"][0]

        def degrees(*_args):
            """M7 D-B041-8: Raise / Reduce degree open one step above / below the patch's degree (as Edit Curve's
            Degree does); the current degree was refused as no change."""
            step = {"raise_degree": 1, "reduce_degree": -1}.get(sp.SURFACE_EDIT_ACTIONS.get(action.currentText()))
            if step is None:
                return
            for name, now in zip(("u_degree", "v_degree"), self._degree):
                dock._foamcad_fields[name][0].setValue(min(25, max(1, now + step)))

        action.currentIndexChanged.connect(degrees)
        degrees()
        super().opened(dock, picks)

    def wire(self, dock, session):  # pragma: no cover - GUI
        from foamcad.cad import surface_edit as se  # noqa: PLC0415

        fields = dock._foamcad_fields

        def locks(*_args):
            try:
                parsed = se.parse_locks(sp.surface_locks(dock._foamcad_values()))
            except Exception as exc:  # noqa: BLE001 - the op refuses it too
                dock._foamcad_status.setText(kernel_words(exc))
                return
            session.set_locks(se.locked_rows(parsed, *session.shape))

        def symmetry(*_args):
            text = fields["symmetry"][0].currentText()
            session.set_symmetry(None if text == "none" else text)

        def zebra(on):
            name = self._target.partition(".")[0]
            session.set_zebra(FoamApp.ActiveDocument.getObject(name) if on else None)

        for side in sp.LOCK_SIDES:
            fields["lock_" + side][0].currentIndexChanged.connect(locks)  # BUG-2459: reads the values itself
        fields["symmetry"][0].currentIndexChanged.connect(symmetry)
        fields["zebra"][0].toggled.connect(zebra)

        def resync():
            locks()
            symmetry()
            zebra(fields["zebra"][0].isChecked())

        session.resync = resync
        resync()

    def committed(self, result):  # pragma: no cover - GUI
        if result is None or not result.succeeded:
            return
        report = next((a.payload for a in result.artifacts if a.kind == "surface_edit"), None)
        if report:
            self._target = report["feature"]  # Keep tool open: the next edit is a step of it
        self.rebase()
        session = self.live()
        if session is not None:
            session.resync()


class SurfaceExtend(_SurfaceTool):
    operation_id = "CAD.SURFACE.EXTEND"
    menu_text = "Extend Surface"
    tool_tip = "Extend a face across the picked boundary edge by a length"
    icon_key = "surfextend"
    pick_hint = "select a boundary edge of the face"
    prompt = "Pick one boundary edge (one face for Whole boundary), then set how far it extends."  # M7 D-B041-7
    instructions = ("Pick one boundary edge. Natural continues the surface itself; Tangent and Curvature "
                    "add a strip that meets the face with G1 / G2 continuity. Extend by a length, up to a "
                    "second picked face, or to a point; Whole boundary extends every edge of one picked face, in any Continuity.")

    def fields(self, picks):
        return (OptionField("length", "Length", default=10.0, minimum=1e-6),
                OptionField("mode", "Continuity", "choice", sp.EXTEND_MODES[0], sp.EXTEND_MODES,
                            help="Natural: the surface continued. Tangent / Curvature: a G1 / G2 strip "
                                 "(works on trimmed edges too). Auto: natural, else a curvature strip"),
                OptionField("until", "Extend", "choice", sp.EXTEND_UNTIL[0], sp.EXTEND_UNTIL,
                            help="By Length, until a second picked face is reached, or to the typed Point"),
                OptionField("to_point", "Point", "pick", (0.0, 0.0, 0.0), kinds=("Point",),
                            help="Extend: Point -- pick a vertex or a point on the model, or type x, y, z"),
                OptionField("whole_boundary", "Whole boundary", "bool", False,
                            help="Extend across every outer edge of the one picked face by Length, with the "
                                 "chosen Continuity (Tangent / Curvature: a strip per edge, corners filled)"))

    def targets(self, picks, values):
        """The extended face's object: the edge pick's (to_point is read against it), else the face pick's."""
        refs = sp.refs(picks, ("Edge",), objects=False) or sp.refs(picks, ("Face",), objects=False)
        return [refs[0].partition(".")[0]] if refs else []

    def payload(self, picks, values):
        return framed_payload(sp.extend(picks, values), self.targets(picks, values), points=("to_point",))


class SurfaceTrim(_SurfaceTool):
    operation_id = "CAD.SURFACE.TRIM"
    menu_text = "Trim Surface"
    tool_tip = "Split the first picked faces by the tool picked after them; keep or discard a piece"
    icon_key = "surftrim"
    pick_hint = "select the faces to trim, then the trimming tool"
    roles = (("target", "Trim", ("Face", "Body"), 0), ("tool", "With", ("Face", "Edge", "Body"), 0))
    prompt = "Pick the body to trim first, then the cutters."
    instructions = ("The first picked body (or its faces) is trimmed by the picks after it. "
                    "Keep / Discard use the points where you picked the target, one piece per pick, "
                    "the point picked under Piece and any points typed under More pieces.")

    def fields(self, picks):
        return (OptionField("mode", "Result", "choice", "Split",
                            ("Split", "Keep picked piece", "Discard picked piece")),
                # BUG-4203: a piece can be clicked after With is set (a click on the canvas filled With)
                OptionField("piece", "Piece", "pick", (0.0, 0.0, 0.0), kinds=("Point",),
                            help="Keep / Discard: click in this box, then click the piece on the model"),
                OptionField("points", "More pieces", "text", "",
                            help="Keep / Discard: a point on each further piece, x, y, z; x, y, z"),
                OptionField("mutual", "Mutual trim", "bool", False,
                            help="Cut the tool faces by the target as well; Keep / Discard then also "
                                 "use the points where you picked the tool"),
                OptionField("project", "Project edges", "bool", False,
                            help="Only for an edge or curve tool: project it along Direction"),
                OptionField("direction", "Direction", kind="direction", default="-Z",
                            help="An axis, or pick an edge (its tangent) or a face (its normal)"))

    def opened(self, dock, picks):  # pragma: no cover - GUI
        self._doc = FoamApp.ActiveDocument.Name
        dock.destroyed.connect(lambda *_: ro.clear(self._doc, ro.CHANNEL_TRIM))
        super().opened(dock, picks)
        box = dock._foamcad_fields["project"][0]
        box.toggled.connect(lambda on: dock._foamcad_show_field("direction", on))
        dock._foamcad_show_field("direction", box.isChecked())

    def previewed(self, result):  # pragma: no cover - GUI
        """BUG-3899: a Split piece looks like the face it came from, so the preview also draws the cuts."""
        ro.show(getattr(self, "_doc", ""), ro.CHANNEL_TRIM, ro.trim_cut_lines(result), ro.CUT_RGB, 3.0)

    def payload(self, picks, values):
        values = dict(values, direction=values["direction"] if values.get("project") else "Normal")
        # BUG-2491 / F-21-1: Keep / Discard take the picked and the typed points, all of them the model's
        return framed_payload(sp.trim(picks, values), self.targets(picks, values), points=("keep", "discard"),
                              directions=("direction",))


def _picks_of(rows, key):
    """The rows of list `key` as the (object, sub-element, point) picks the payload builders read."""
    out = []
    for row in rows.get(key) or ():
        name, _dot, sub = row["ref"].partition(".")
        out.append((name, sub, None))
    return out


class SurfaceOffset(_ListTool):
    """Armed (N9-14d, section 8.1): ribbon first then pick equals pick then ribbon."""

    operation_id = "CAD.SURFACE.OFFSET"
    menu_text = "Offset Surface"
    tool_tip = "An offset skin of the picked faces at a signed distance"
    icon_key = "offset"
    pick_hint = "select faces or surface bodies"
    prompt = "Pick the faces or surface bodies, then set the distance."
    instructions = "Pick the faces or surface bodies to offset, then set the distance (negative offsets the other way)."
    slots = (pl.Slot("faces", "Faces", ("Face", "Body")),)

    def lists(self, rows, values):
        return self.payload(_picks_of(rows, "faces"), values)

    def fields(self, picks):
        return (OptionField("distance", "Distance", default=1.0, help="Negative offsets the other way"),
                OptionField("tolerance", "Tolerance", default=0.01, minimum=1e-6),
                OptionField("face_distances", "Per-face distances", "text", "", group="Per face",
                            help="Faces with their own distance: Obj.FaceN=distance; ... (the others use "
                                 "Distance). Distances on one side join into one skin (step walls where "
                                 "neighbours differ); distances on both sides give separate skins"))

    def payload(self, picks, values):
        return sp.offset(picks, values)


class ThickenDirectionArrow:  # pragma: no cover - GUI
    """CATIA-style direction arrow for Surface > Thicken (T1, G8).

    A Coin translate dragger drawn as an arrow beside the first picked face's
    centre, along its normal, pointing to the side the First Offset goes
    (Normal: along the normal, Reverse: against it; Symmetric: both ways,
    dimmed). Pressing it calls ``on_flip``; it is never dragged (the dragger is
    put back each motion). It stays a constant size on screen (T2: a timer
    follows the camera), and a click on it also selects whatever face lies
    behind it (BUG-297). Built from the stock Coin primitives the SM-45 handle
    uses; no asset files.
    """

    COLOR = (0.95, 0.55, 0.10)
    BOTH = (0.62, 0.50, 0.30)
    #: Distance of the arrow from the face point, along the face, in arrow scales: it stands
    #: clear of the skin handles, which sit on that point.
    ASIDE = 2.6
    #: Relative camera change that rescales the arrow.
    RESCALE = 0.01

    def __init__(self, dock, picks, side, on_flip):
        from pivy import coin
        self.coin, self.dock, self.on_flip, self.side = coin, dock, on_flip, side
        self.closed = False
        self.group = None
        self.dragger = None
        self.transform = None
        self.timer = None
        self.bound = []
        self._grab = None
        self.view = FoamGui.activeDocument().activeView()
        self.root = self.view.getSceneGraph()
        self.anchor, self.normal = self._anchor(picks)
        self.targets = {name for name, _sub, _point in picks}
        self.aside = self._aside(self.normal)
        self.scale = self._view_scale()
        self.position = self.anchor + self.aside * (self.scale * self.ASIDE)
        mp.track_pointer()
        self._build()
        self._follow_zoom()

    def _view_scale(self):
        """The arrow's world size now: a fixed fraction of the view height at the arrow."""
        import math
        camera = self.view.getCameraNode()
        if hasattr(camera, "height"):
            span = float(camera.height.getValue())
        else:
            eye = FoamApp.Vector(*camera.position.getValue())
            span = 2 * (eye - self.anchor).Length * math.tan(float(camera.heightAngle.getValue()) / 2)
        return max(1e-3, span * 0.045)

    @staticmethod
    def _aside(normal):
        """A unit vector in the face plane."""
        up = FoamApp.Vector(0, 0, 1) if abs(normal.z) < 0.9 else FoamApp.Vector(1, 0, 0)
        out = up.cross(normal)
        out.normalize()
        return out

    @staticmethod
    def _anchor(picks):
        from foamcad.cad.pick_anchor import face_normal_at, pick_anchor
        for name, sub, _point in picks:
            obj = FoamApp.ActiveDocument.getObject(name)
            shape = getattr(obj, "Shape", None)
            if shape is None or shape.isNull() or not shape.Faces:
                continue
            if sub and not sub.startswith("Face"):
                continue
            position, face = pick_anchor(shape, sub or "Face1", None)
            if face is None or face.ShapeType != "Face":
                continue
            normal = face_normal_at(face, position)
            parent = mp.world_placement(obj).multiply(mp.own_placement(obj).inverse())
            position, normal = parent.multVec(position), parent.Rotation.multVec(normal)
            if normal.Length < 1e-9:
                normal = FoamApp.Vector(0, 0, 1)
            normal.normalize()
            return position, normal
        raise ValueError(tr("no face to put the direction arrow on"))

    def _part(self, side):
        """The dragger's translator geometry: arrow(s) along +X, the face normal."""
        import math
        c = self.coin
        part = c.SoSeparator()
        signs = (1, -1) if side == "Symmetric" else ((-1,) if side == "Reverse" else (1,))
        rgb = self.BOTH if side == "Symmetric" else self.COLOR
        for sign in signs:
            arrow = c.SoSeparator()
            material = c.SoMaterial()
            material.diffuseColor.setValue(*rgb)
            material.emissiveColor.setValue(*(k * .4 for k in rgb))
            arrow.addChild(material)
            turn = c.SoRotationXYZ()
            turn.axis = c.SoRotationXYZ.Z
            turn.angle = -sign * math.pi / 2  # the cylinder and cone stand on +Y
            arrow.addChild(turn)
            shift = c.SoTranslation()
            shift.translation = (0, 0.7, 0)
            arrow.addChild(shift)
            shaft = c.SoCylinder()
            shaft.radius, shaft.height = 0.16, 1.4
            arrow.addChild(shaft)
            tip_shift = c.SoTranslation()
            tip_shift.translation = (0, 1.1, 0)
            arrow.addChild(tip_shift)
            tip = c.SoCone()
            tip.bottomRadius, tip.height = 0.45, 0.8
            arrow.addChild(tip)
            part.addChild(arrow)
        return part

    def _build(self):
        c = self.coin
        self.group = c.SoSeparator()
        annotation = c.SoAnnotation()  # over the model, like the SM-45 handle
        model = c.SoLightModel()
        model.model = c.SoLightModel.BASE_COLOR
        annotation.addChild(model)
        self.transform = transform = c.SoTransform()
        transform.translation = (self.position.x, self.position.y, self.position.z)
        transform.scaleFactor = (self.scale, self.scale, self.scale)
        transform.rotation = c.SbRotation(c.SbVec3f(1, 0, 0),
                                          c.SbVec3f(self.normal.x, self.normal.y, self.normal.z))
        annotation.addChild(transform)
        # G-THICKEN-FULL: drawn over the model, so picked over it too; a vertex in front took the click (BUG-2608)
        annotation.addChild(mp.on_top_pick_style(c))
        self.dragger = c.SoTranslate1Dragger()
        annotation.addChild(self.dragger)
        self.group.addChild(annotation)
        self.root.addChild(self.group)
        self._draw_side()  # built outside any Coin callback: draw now
        pairs = (("addStartCallback", self.on_start), ("addMotionCallback", self.on_motion),
                 ("addFinishCallback", self.on_finish))
        add = getattr(self.view, "addDraggerCallback", None)
        if add is not None:  # takes the interpreter lock Coin's C++ callbacks do not (LIVE-001)
            for kind, method in pairs:
                add(self.dragger, kind, method)
                self.bound.append((kind, method))
        else:  # BUG-2631: a callback put straight on the dragger runs without the lock and faults on release
            FoamApp.Console.PrintLog("[FoamCAD] Thicken arrow not draggable: the view has no addDraggerCallback\n")

    def _follow_zoom(self):
        """Keep the arrow one size on screen: a timer polls the camera (the Coin sensor callbacks
        run without the interpreter lock, LIVE-001)."""
        from PySide6 import QtCore
        self.timer = QtCore.QTimer(self.dock)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.rescale)
        self.timer.start()

    def rescale(self):
        if self.closed or self.dragger is None:
            return
        try:
            scale = self._view_scale()
        except Exception:  # noqa: BLE001 - the view is going away
            return
        if abs(scale / self.scale - 1.0) < self.RESCALE:
            return
        self.scale = scale
        self.position = self.anchor + self.aside * (scale * self.ASIDE)
        self.transform.translation = (self.position.x, self.position.y, self.position.z)
        self.transform.scaleFactor = (scale, scale, scale)

    def refresh(self, side):
        """Redraw for the side now chosen, on the next event-loop turn (BUG-2589).

        The offsets' valueChanged reaches here from a handle's motion/finish callback, inside Coin's
        traversal; ``setPart`` swaps scene nodes, so it is deferred. One pending redraw covers a burst
        of drag steps and draws the latest side.
        """
        if self.closed or self.dragger is None:
            return
        self.side = side
        if getattr(self, "_redraw_pending", False):
            return
        self._redraw_pending = True
        from PySide6 import QtCore

        def redraw():
            self._redraw_pending = False
            try:
                self._draw_side()
            except RuntimeError:  # the view is going away
                pass

        QtCore.QTimer.singleShot(0, redraw)

    def _draw_side(self):
        if self.closed or self.dragger is None:
            return
        if self.dragger.isActive.getValue():
            # BUG-4714: the press that flipped is still down. Turned now, the arrow leaves the pointer, the release
            # lands on the model (the selection takes it) and the dragger stays active: it grabs the view's events
            # and left a dangling grab when the panel closed. Turn it once the release has reached it (on_finish).
            self._redraw_after_release = True
            return
        self.dragger.setPart("translator", self._part(self.side))
        self.dragger.setPart("translatorActive", self._part(self.side))
        self.drawn_side = self.side

    def click_point(self):
        """A world point on the arrow head (what a click must hit)."""
        sign = -1 if self.side == "Reverse" else 1
        return self.position + self.normal * (sign * self.scale * 1.5)

    def on_start(self, dragger):
        if self.closed:
            return
        try:
            self._grab = mp._selection_with_picks(FoamGui.Selection.getSelectionEx())
        except Exception:  # noqa: BLE001 - no selection to keep
            self._grab = None
        if self.side != "Symmetric":
            # BUG-2589: the start callback runs inside Coin's event traversal; the flip swaps this dragger's
            # parts and rebuilds the skin handles (scene nodes), so it runs on the next event-loop turn.
            from PySide6 import QtCore

            QtCore.QTimer.singleShot(0, self.on_flip)

    def on_motion(self, dragger):
        if not self.closed and self.dragger is not None:
            self.dragger.translation = (0, 0, 0)  # a click, never a drag

    def on_finish(self, dragger):
        if self.closed or self.dragger is None:
            return
        self.dragger.translation = (0, 0, 0)
        if getattr(self, "_redraw_after_release", False):  # BUG-4714: the turn held back while pressed
            self._redraw_after_release = False
            self.refresh(self.side)  # deferred: this runs inside Coin's traversal (BUG-2589)
        captured, self._grab = self._grab, None
        if captured is None:
            return
        # BUG-297: the click is also a pick of what is behind, on the bodies being thickened only: another
        # body's vertex beside the arrow became the selection and held the tool off its target (G-THICKEN-FULL)
        # BUG-4714: the face behind, never its edge or vertex: Thicken picks faces, and an edge as the selection held
        # every later preview off ("Still targeting ...")
        if mp.pass_click_through(self.view, only=self.targets, element="Face"):
            return
        from PySide6 import QtCore

        def restore():
            # Coin's dragger can clear the selection on release; the tool owns it.
            if self.closed:
                return
            if mp._selection_with_picks(FoamGui.Selection.getSelectionEx()) == captured:
                return
            FoamGui.Selection.clearSelection()
            for document_name, object_name, subelements, points in captured:
                for index, subelement in enumerate(subelements or ("",)):
                    point = points[index] if index < len(points) else None
                    if point is None:
                        FoamGui.Selection.addSelection(document_name, object_name, subelement)
                    else:
                        FoamGui.Selection.addSelection(document_name, object_name, subelement, *point)

        QtCore.QTimer.singleShot(0, restore)

    def close(self):
        if self.closed:
            return
        self.closed = True
        mp.untrack_pointer()
        if self.timer is not None:
            self.timer.stop()
            self.timer = None
        remove = getattr(self.view, "removeDraggerCallback", None)
        for kind, method in self.bound:
            try:
                remove(self.dragger, kind, method)
            except Exception:  # noqa: BLE001 - the view may be gone
                pass
        self.bound = []
        mp.release_grab(self.view, (self.dragger,))  # BUG-4714: never leave the view grabbed by a freed dragger
        try:
            self.root.removeChild(self.group)
        except Exception:  # noqa: BLE001 - the scene graph may be gone
            pass
        self.group = self.dragger = None


def _body_text(obj):  # pragma: no cover - GUI
    return obj.Label if obj.Label == obj.Name else "%s (%s)" % (obj.Label, obj.Name)


def _solid_bodies(exclude=(), include=None):  # pragma: no cover - GUI
    """'Label (Name)' of the visible solid objects (the candidates for Thicken's Target), minus `exclude`.

    `include` is a body listed although hidden: the Target of the result being re-edited, consumed by it."""
    doc = FoamApp.ActiveDocument
    out = []
    for obj in (doc.Objects if doc is not None else ()):
        shape = getattr(obj, "Shape", None)
        if obj.Name in exclude or shape is None or shape.isNull() or not shape.Solids:
            continue
        if obj is not include and not getattr(getattr(obj, "ViewObject", None), "Visibility", False):
            continue  # hidden: an operand already consumed by another feature
        out.append(_body_text(obj))
    return tuple(out)


def thicken_tool_of(obj):  # pragma: no cover - GUI
    """(tool, result) for a Thicken or for the add / cut result built on one; (None, None) for anything else."""
    if type(getattr(obj, "Proxy", None)).__name__ == "SurfaceThickenFeature":
        return obj, None
    if "Result" in getattr(obj, "PropertiesList", ()) and "Target" in obj.PropertiesList:
        operands = [obj.Tool] if hasattr(obj, "Tool") else list(getattr(obj, "Shapes", ()) or ())
        for operand in operands:
            if type(getattr(operand, "Proxy", None)).__name__ == "SurfaceThickenFeature":
                return operand, obj
    return None, None


class SurfaceThicken(_SurfaceTool):
    operation_id = "CAD.SURFACE.THICKEN"
    menu_text = "Thicken"
    tool_tip = "Thick Surface: a solid from surfaces, with a First and a Second Offset (CATIA)"
    icon_key = "part_thickness"
    pick_hint = "select faces or surface bodies"
    prompt = "Drag the two handles or type the offsets; the arrow flips the side."
    instructions = ("First Offset goes along the first face's normal (the orange arrow), Second Offset "
                    "to the other side. Drag the two handles, type in place, or pick a preset. "
                    "Click the arrow, or Reverse Direction, to flip.")

    #: A committed Thicken being re-edited (BUG-294); set on a private instance, never on the command.
    edit = None
    #: The add / cut result built on the Thicken being re-edited (T5); it is hidden while the panel is open.
    edit_result = None
    #: The picks (faces) of the Thicken being re-edited, for rebuilding it when Result / Target change.
    edit_picks = ()
    arrow = None
    flipped_label = None
    reverse_button = None
    preset_combo = None
    reverse_box = None
    #: The wall-plane normal taken with Pick Direction (T4), as [x, y, z]; None until picked.
    wall_vector = None
    #: The Thicken faces table (T6): {ref: (first, second)} in mm of the rows typed away from the panel's offsets.
    face_cells = None
    face_rows = ()
    _syncing = False

    # ------------------------------------------------------------- stored values

    def stored(self):
        """(offset1, offset2, reverse, tolerance) of the edited feature, in mm."""
        obj = self.edit
        if hasattr(obj, "Offset1"):
            return (float(obj.Offset1.Value), float(obj.Offset2.Value), bool(obj.Reverse),
                    float(obj.Tolerance.Value))
        first, second, reverse = sp.thicken_legacy_offsets(float(obj.Thickness.Value), obj.Side)
        return first, second, reverse, float(obj.Tolerance.Value)

    def fields(self, picks):
        first, second, reverse, tolerance = self.stored() if self.edit is not None else (1.0, 0.0, False, 0.01)
        walls, wall_axis = self.stored_walls()
        return (OptionField("preset", "Preset", "choice", sp.thicken_preset_of(first, second),
                            sp.THICKEN_PRESETS + ("Custom",),
                            help="One side: all the thickness as First Offset. Symmetric: half on each side. "
                                 "Fills the two offsets; Custom is any other split"),
                OptionField("offset1", "First Offset", default=first,
                            help="Along the first face's normal (the arrow); negative goes the other way"),
                OptionField("offset2", "Second Offset", default=second,
                            help="The opposite side of the face; 0 keeps the material on one side"),
                OptionField("reverse", "Reverse direction", "bool", reverse),
                OptionField("walls", "Walls", "choice", walls, ("Normal", "Direction"),
                            help="Normal: the free boundary's walls run along the surface normals. Direction: "
                                 "flush walls in the plane whose normal you give, for every boundary edge "
                                 "lying in such a plane (a half model's symmetry plane)"),
                OptionField("wall_direction", "Wall Plane Normal", "choice", wall_axis,
                            ("X", "Y", "Z", "Picked"),
                            help="The normal of the wall plane. Picked uses the plane, planar face or "
                                 "straight edge you took with Pick Direction", remember=False),
                OptionField("tolerance", "Tolerance", default=tolerance, minimum=1e-6),
                *self.result_fields(picks))

    def result_fields(self, picks):
        """Result (new / add / cut) and the Target body (T5). A committed Thicken shows its own, and changing
        them rebuilds the feature through the facade (`edit_restructure`)."""
        stored, target = self.stored_result()
        exclude = {p[0] for p in picks}
        if self.edit is not None:
            exclude |= {self.edit.Name, getattr(self.edit_result, "Name", "")}
        bodies = _solid_bodies(exclude, target)
        chosen = _body_text(target) if target is not None else (bodies[0] if bodies else "")
        return (OptionField("result", "Result", "choice", stored, sp.THICKEN_RESULTS,
                            help="New solid: a separate body. Add to body: fuse into the Target. "
                                 "Cut from body: cut out of the Target. One feature, one undo step"),
                OptionField("target", "Target body", "choice", chosen, bodies or ("",),
                            help="The solid body that Add to body / Cut from body works on", remember=False))

    def stored_result(self):
        """(Result label, Target object or None) of the feature being re-edited; New solid, no target otherwise."""
        result = self.edit_result
        if result is None:
            return sp.THICKEN_RESULTS[0], None
        label = {v: k for k, v in sp.THICKEN_RESULT_KEYS.items()}[str(result.Result)]
        return label, result.Target

    def stored_walls(self):
        """(walls, axis choice) of the edited feature, or the defaults; sets wall_vector from a stored direction."""
        obj = self.edit
        if obj is None or "Walls" not in obj.PropertiesList:
            if obj is None:
                self.wall_vector = None
            return "Normal", "Z"
        v = obj.WallDirection
        axes = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}
        for name, axis in axes.items():
            if max(abs(abs(v.x) - axis[0]), abs(abs(v.y) - axis[1]), abs(abs(v.z) - axis[2])) < 1e-9:
                return str(obj.Walls).capitalize(), name
        # BUG-2491: wall_vector is a world vector (as Pick Direction takes it); the stored one is turned out of the
        # faces' Shape frame
        shared = shared_frame_of([o.Name for o, _subs in obj.Source])
        if shared is not None:
            v = shared.Rotation.multVec(v)
        self.wall_vector = (v.x, v.y, v.z)
        return str(obj.Walls).capitalize(), "Picked"

    def payload(self, picks, values):
        import time  # noqa: PLC0415

        self._t0 = time.monotonic()
        values = dict(values)
        names = [pick[0] for pick in picks]
        if str(values.get("walls", "Normal")).lower() == "direction":
            values["wall_direction"] = self.wall_axis_value(values.get("wall_direction"))
            shared = shared_frame_of(names)
            if isinstance(values["wall_direction"], list) and shared is not None:
                # BUG-2491: a picked normal is a world vector; the op reads it in the faces' Shape frame (the faces
                # form one shell, so they share one frame)
                from foamcad.cad.partdesign import into_frame  # noqa: PLC0415

                values["wall_direction"] = list(into_frame(shared, None, values["wall_direction"])[1])
        overrides = self.face_overrides()
        if overrides:
            values["face_offsets"] = overrides
        return sp.thicken(picks, values)

    def result_changed(self, values):
        """Whether Result or Target now differs from what the edited feature has."""
        label, target = self.stored_result()
        if values.get("result", label) != label:
            return True
        return label != sp.THICKEN_RESULTS[0] and sp.target_name(values.get("target", "")) != target.Name

    def face_overrides(self):
        """{ref: (first, second)} in mm of the table rows that differ from First / Second Offset (T6)."""
        if not self.face_cells:
            return {}
        return sp.thicken_face_overrides(self.face_rows, self.face_cells, self._mm("offset1"), self._mm("offset2"))

    def wall_axis_value(self, choice):
        """'X' / 'Y' / 'Z', or the vector taken with Pick Direction."""
        if choice != "Picked":
            return choice
        if self.wall_vector is None:
            raise ValueError(tr("take the wall plane with Pick Direction (a plane, planar face or "
                             "straight edge), or choose X, Y or Z"))
        return list(self.wall_vector)

    # ------------------------------------------------------------------ panel

    def _mm(self, name):
        widget, units = self.dock._foamcad_fields[name]
        return float(widget.value()) * mp.SCALES.get(units.currentText() if units else "mm", 1.0)

    def _set_mm(self, name, value):
        widget, units = self.dock._foamcad_fields[name]
        widget.setValue(value / mp.SCALES.get(units.currentText() if units else "mm", 1.0))

    def current_side(self):
        """What the arrow shows: Symmetric, else the side the First Offset goes."""
        if self.preset_combo.currentText() == "Symmetric":
            return "Symmetric"
        return "Reverse" if self.reverse_box.isChecked() else "Normal"

    def reverse(self, *_args):  # pragma: no cover - GUI
        """Flip the first face's normal (the arrow click and the button); not in Symmetric."""
        try:
            if self.preset_combo.currentText() != "Symmetric":
                self.reverse_box.setChecked(not self.reverse_box.isChecked())
                # W7-X32 (BUG-3509): the flip is the user's edit, so the form holds it (BUG-296: an agent's change
                # is refused under it) and a click on empty canvas commits it (D9), as a typed offset
                note = getattr(self.dock, "_foamcad_note_edit", None)
                if note is not None:
                    note("reverse")
        except RuntimeError:  # the panel was closed under a late click
            pass

    def frame(self, handle, name):  # pragma: no cover - GUI
        """Where each skin's handle stands and which way it drags: one per skin."""
        sign = -1 if self.reverse_box.isChecked() else 1
        normal = handle.normal * sign
        if name == "offset1":
            return tuple(handle.position), tuple(normal)
        if name == "offset2":
            return tuple(handle.position), tuple(-normal)
        return None

    def opened(self, dock, picks):  # pragma: no cover - GUI
        from PySide6 import QtWidgets

        self.dock = dock
        dock._foamcad_preview_done = self.previewed  # a background preview's result arrives here too
        if self.edit is None:  # BUG-4942: Done after the model changed opens the form again and applies it (BUG-4705)
            dock._foamcad_reread = "FoamCAD_SurfaceThicken"
        combo = self.preset_combo = dock._foamcad_fields["preset"][0]
        box = self.reverse_box = dock._foamcad_fields["reverse"][0]
        parent = box.parentWidget()
        button = self.reverse_button = QtWidgets.QPushButton(tr("Reverse Direction"), parent)
        button.setObjectName("FoamCADThickenReverse")
        button.setToolTip(tr("Put the First Offset on the other side of the first face "
                          "(or click the arrow in the view)"))
        label = self.flipped_label = QtWidgets.QLabel("", parent)
        label.setObjectName("FoamCADThickenFlipped")
        label.setWordWrap(True)
        label.setVisible(False)
        combo.setObjectName("FoamCADThickenPreset")
        dock._foamcad_fields["offset1"][0].setObjectName("FoamCADThickenOffset1")
        dock._foamcad_fields["offset2"][0].setObjectName("FoamCADThickenOffset2")
        form = None
        layout = parent.layout()
        for index in range(layout.count()):
            item = layout.itemAt(index).layout()
            if isinstance(item, QtWidgets.QFormLayout) and item.getWidgetPosition(box)[0] >= 0:
                form = item
        if form is not None:
            row = form.getWidgetPosition(box)[0]
            form.insertRow(row + 1, "", button)
            form.insertRow(row + 2, "", label)
        else:
            layout.addWidget(button)
            layout.addWidget(label)
        dock._foamcad_show_field("reverse", False)  # the button and the arrow are its controls
        self.open_walls(dock, form)
        self.open_faces(dock, form, picks)
        button.clicked.connect(self.reverse)
        try:
            self.arrow = ThickenDirectionArrow(dock, picks, self.current_side(), self.reverse)
        except Exception as exc:  # noqa: BLE001 - the panel and its offsets still work
            self.arrow = None
            FoamApp.Console.PrintWarning("[FoamCAD] Thicken direction arrow unavailable: %s\n" % exc)

        def show_side():
            try:
                button.setEnabled(combo.currentText() != "Symmetric")
                if self.arrow is not None:
                    self.arrow.refresh(self.current_side())
            except RuntimeError:
                pass

        def preset_changed(*_args):
            if self._syncing or combo.currentText() == "Custom":
                show_side()
                return
            self._syncing = True
            try:
                first, second = sp.thicken_preset_offsets(combo.currentText(), self._mm("offset1"),
                                                          self._mm("offset2"))
                self._set_mm("offset1", first)
                self._set_mm("offset2", second)
            finally:
                self._syncing = False
            show_side()

        def offsets_changed(*_args):
            if self._syncing:
                return
            self._syncing = True
            try:
                combo.setCurrentText(sp.thicken_preset_of(self._mm("offset1"), self._mm("offset2"), 1e-6))
            finally:
                self._syncing = False
            show_side()

        def reverse_changed(*_args):
            show_side()
            handle = getattr(dock, "_foamcad_handle", None)
            if handle is not None:  # the skin handles follow the flipped normal
                handle.rebuild()

        if "result" in dock._foamcad_fields:  # T5: the Target row follows the Result dropdown
            result_box = dock._foamcad_fields["result"][0]
            result_box.setObjectName("FoamCADThickenResult")
            dock._foamcad_fields["target"][0].setObjectName("FoamCADThickenTarget")

            def result_changed(*_args):
                try:
                    dock._foamcad_show_field("target", result_box.currentText() != sp.THICKEN_RESULTS[0])
                except RuntimeError:
                    pass

            result_box.currentIndexChanged.connect(result_changed)
            result_changed()
        combo.currentIndexChanged.connect(preset_changed)
        for name in ("offset1", "offset2"):
            dock._foamcad_fields[name][0].valueChanged.connect(offsets_changed)
        box.toggled.connect(reverse_changed)
        show_side()
        # One handle per skin: the main handle drags First Offset, a companion Second Offset.
        dock._foamcad_frame = self.frame
        handle = getattr(dock, "_foamcad_handle", None)
        if handle is not None:
            handle.rebuild()

        arrow = self.arrow
        edited = self.edit_result or self.edit

        def lifetime(_watched, event):
            from PySide6 import QtCore
            if event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide):
                if arrow is not None:
                    arrow.close()
                if edited is not None:
                    _show_feature(edited, True)
            return False

        dock._foamcad_thicken_filter = _event_filter(lifetime, dock)
        dock.installEventFilter(dock._foamcad_thicken_filter)

    @staticmethod
    def direction_from_selection():  # pragma: no cover - GUI
        """([x, y, z], description) from the newest selected planar face, straight edge or datum plane."""
        for entry in reversed(list(FoamGui.Selection.getSelectionEx())):
            names = tuple(entry.SubElementNames or ())
            for sub, shape in reversed(list(zip(names, entry.SubObjects))):
                if sub.startswith("Face") and shape.Faces and shape.Surface.TypeId == "Part::GeomPlane":
                    u0, u1, v0, v1 = shape.ParameterRange
                    n = shape.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
                    return [n.x, n.y, n.z], tr("%s.%s (plane normal)") % (entry.Object.Name, sub)
                if sub.startswith("Edge") and shape.Edges and shape.Curve.TypeId == "Part::GeomLine":
                    t = shape.tangentAt(shape.FirstParameter)
                    return [t.x, t.y, t.z], tr("%s.%s (edge direction)") % (entry.Object.Name, sub)
            if not names and entry.Object.TypeId in ("App::Plane", "PartDesign::Plane", "Part::Datum"):
                n = entry.Object.getGlobalPlacement().Rotation.multVec(FoamApp.Vector(0, 0, 1))
                return [n.x, n.y, n.z], tr("%s (plane normal)") % entry.Object.Name
        return None, ""

    def open_faces(self, dock, form, picks):  # pragma: no cover - GUI
        """T6: a table of the picked faces with an editable First and Second Offset each (mm).

        A row follows the panel's First / Second Offset until its cell is edited; a row typed back to the
        panel's values follows them again. The edited pairs go to the op as ``face_offsets``."""
        from PySide6 import QtCore, QtWidgets

        def count(name):
            obj = FoamApp.ActiveDocument.getObject(name) if FoamApp.ActiveDocument else None
            return len(obj.Shape.Faces) if obj is not None and hasattr(obj, "Shape") else 0

        rows = self.face_rows = tuple(sp.thicken_face_rows(picks, count))
        self.face_cells = dict(self.stored_face_cells()) if self.edit is not None else {}
        if len(rows) < 2:
            return
        parent = dock._foamcad_fields["offset2"][0].parentWidget()
        table = QtWidgets.QTableWidget(len(rows), 3, parent)
        table.setObjectName("FoamCADThickenFaces")
        table.setHorizontalHeaderLabels([tr("Face"), tr("First (mm)"), tr("Second (mm)")])
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setStretchLastSection(True)
        table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        table.setMinimumHeight(min(200, 40 + 26 * len(rows)))
        table.setToolTip(tr("One First / Second Offset per picked face. A row follows the First / Second Offset above "
                         "until you edit it; where two faces differ the solid steps at their shared edge"))
        table.setToolTipDuration(8000)

        def fill():
            self._syncing_faces = True
            try:
                first, second = self._mm("offset1"), self._mm("offset2")
                for index, ref in enumerate(rows):
                    pair = self.face_cells.get(ref, (first, second))
                    item = table.item(index, 0)
                    if item is None:
                        item = QtWidgets.QTableWidgetItem(ref)
                        item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEditable)
                        table.setItem(index, 0, item)
                    for column in (1, 2):
                        cell = table.item(index, column)
                        if cell is None:
                            cell = QtWidgets.QTableWidgetItem()
                            table.setItem(index, column, cell)
                        cell.setText("%.6g" % pair[column - 1])
            finally:
                self._syncing_faces = False

        def edited(item):
            if getattr(self, "_syncing_faces", False) or item.column() == 0:
                return
            index = item.row()
            ref = rows[index]
            try:
                pair = (float(table.item(index, 1).text()), float(table.item(index, 2).text()))
            except (TypeError, ValueError):
                fill()  # not a number: back to the stored value
                return
            if (abs(pair[0] - self._mm("offset1")) <= 1e-9 and abs(pair[1] - self._mm("offset2")) <= 1e-9):
                self.face_cells.pop(ref, None)
            else:
                self.face_cells[ref] = pair
            if self.edit is None:  # BUG-4942: the new form would not have these offsets, so Done says to open again
                dock._foamcad_reread = "" if self.face_cells else "FoamCAD_SurfaceThicken"
            request = getattr(dock, "_foamcad_request_preview", None)
            if request is not None:
                request()

        def offsets_moved(*_args):
            try:
                fill()
            except RuntimeError:  # the panel was closed
                pass

        fill()
        table.itemChanged.connect(edited)
        for name in ("offset1", "offset2"):
            dock._foamcad_fields[name][0].valueChanged.connect(offsets_moved)
        if form is not None and form.getWidgetPosition(dock._foamcad_fields["offset2"][0])[0] >= 0:
            form.insertRow(form.getWidgetPosition(dock._foamcad_fields["offset2"][0])[0] + 1, table)
        else:
            parent.layout().addWidget(table)
        self.faces_table = table

    def stored_face_cells(self):
        """{ref: (first, second)} in mm of the edited feature's FaceOffsets (empty before T6)."""
        obj = self.edit
        text = str(obj.FaceOffsets) if obj is not None and "FaceOffsets" in obj.PropertiesList else ""
        return {k: (float(v[0]), float(v[1])) for k, v in json.loads(text).items()} if text.strip() else {}

    def open_walls(self, dock, form):  # pragma: no cover - GUI
        """T4: the Walls and Wall Plane Normal controls, the Pick Direction button and its read-out."""
        from PySide6 import QtWidgets

        walls = dock._foamcad_fields["walls"][0]
        axis = dock._foamcad_fields["wall_direction"][0]
        walls.setObjectName("FoamCADThickenWalls")
        axis.setObjectName("FoamCADThickenWallDirection")
        parent = axis.parentWidget()
        button = QtWidgets.QPushButton(tr("Pick Direction"), parent)
        button.setObjectName("FoamCADThickenPickDirection")
        button.setToolTip(tr("Select a plane, a planar face or a straight edge in the view, then click: its "
                          "normal (an edge's direction) becomes the wall plane's normal"))
        note = QtWidgets.QLabel("", parent)
        note.setObjectName("FoamCADThickenWallDirectionLabel")
        note.setWordWrap(True)
        if form is not None and form.getWidgetPosition(axis)[0] >= 0:
            row = form.getWidgetPosition(axis)[0]
            form.insertRow(row + 1, "", button)
            form.insertRow(row + 2, "", note)
        else:
            parent.layout().addWidget(button)
            parent.layout().addWidget(note)

        def show():
            try:
                on = walls.currentText() == "Direction"
                dock._foamcad_show_field("wall_direction", on)
                button.setVisible(on)
                note.setVisible(on)
                if self.wall_vector is not None and axis.currentText() == "Picked":
                    note.setText(tr("Normal (%.4g, %.4g, %.4g)") % tuple(self.wall_vector))
                else:
                    note.setText("")
            except RuntimeError:
                pass

        def pick(*_args):
            vector, text = self.direction_from_selection()
            if vector is None:
                note.setText(tr("Select a planar face, a datum plane or a straight edge first"))
                return
            self.wall_vector = vector
            FoamGui.Selection.clearSelection()  # the panel keeps its faces; a stray selection blocks Done
            axis.setCurrentText("Picked")
            show()
            note.setText("%s: (%.4g, %.4g, %.4g)" % ((text,) + tuple(vector)))
            request = getattr(dock, "_foamcad_request_preview", None)
            if request is not None:
                request()

        button.clicked.connect(pick)
        walls.currentIndexChanged.connect(show)
        axis.currentIndexChanged.connect(show)
        show()

    def previewed(self, result):  # pragma: no cover - GUI
        label = self.flipped_label
        text = sp.flipped_text(sp.flipped_faces(result))
        took = getattr(self, "_t0", None)
        if took is not None:  # D5 (R2-C5): the preview's cost against the kernel's time budget
            import time  # noqa: PLC0415
            from foamcad.cad.thicken_robust import TIME_BUDGET_S  # noqa: PLC0415

            budget = ro.budget_text(time.monotonic() - took, TIME_BUDGET_S)
            text = (text + "\n" if text else "") + budget
        try:
            if label is not None:
                label.setText(text)
                label.setVisible(bool(text))
        except RuntimeError:
            pass

    # ------------------------------------------------------------ re-edit (BUG-294)

    def edit_changes(self, values):
        """[(property, value)] the committed feature must take, only those that differ."""
        from foamcad.facade import Quantity

        obj = self.edit
        # BUG-5150: offsets below zero thicken the other side here too, as in the preview and in a new Thicken
        taken = sp.other_side({"offset1": self._mm("offset1"), "offset2": self._mm("offset2"),
                               "reverse": bool(values["reverse"]), "face_offsets": self.face_overrides()})
        first, second, reverse, tolerance = taken["offset1"], taken["offset2"], taken["reverse"], self._mm("tolerance")
        old = dict(zip(("first", "second", "reverse", "tolerance"), self.stored()))
        changes = []
        if hasattr(obj, "Offset1"):
            wanted = (("Offset1", first, old["first"]), ("Offset2", second, old["second"]),
                      ("Tolerance", tolerance, old["tolerance"]))
            # the growing offset first: one step may not leave the two together below the tolerance
            wanted = sorted(wanted, key=lambda row: row[2] - row[1])
            changes = [(prop, Quantity(value, "mm")) for prop, value, was in wanted if abs(value - was) > 1e-9]
            if reverse != old["reverse"]:
                changes.append(("Reverse", reverse))
            return changes + self.walls_changes(values) + self.face_offset_changes(taken["face_offsets"])
        legacy = sp.thicken_legacy_properties(first, second, reverse)
        if legacy is None:
            raise ValueError(tr("this Thicken was made before First / Second Offset and can only hold one side "
                             "or a symmetric thickness; recreate it to use other offsets"))
        thickness, side = legacy
        if abs(thickness - float(obj.Thickness.Value)) > 1e-9:
            changes.append(("Thickness", Quantity(thickness, "mm")))
        if side != str(obj.Side).lower():
            changes.append(("Side", side))
        if abs(tolerance - old["tolerance"]) > 1e-9:
            changes.append(("Tolerance", Quantity(tolerance, "mm")))
        return changes

    def face_offset_changes(self, overrides):
        """[('FaceOffsets', JSON)] when the faces table differs from the stored per-face offsets (T6)."""
        if self.face_cells is None:
            return []
        wanted = {ref: list(pair) for ref, pair in overrides.items()}
        now = {ref: list(pair) for ref, pair in self.stored_face_cells().items()}
        if wanted == now:
            return []
        return [("FaceOffsets", json.dumps(wanted) if wanted else "")]

    def walls_changes(self, values):
        """[(property, value)] for the Walls and WallDirection edits (WallDirection first: Walls recomputes)."""
        obj = self.edit
        walls = str(values.get("walls", "Normal")).lower()
        if "Walls" not in obj.PropertiesList:
            if walls == "normal":
                return []
            raise ValueError(tr("this Thicken was made before boundary walls and cannot take Walls; recreate it"))
        changes = []
        if walls == "direction":
            direction = self.wall_axis_value(values.get("wall_direction"))
            vec = {"X": [1, 0, 0], "Y": [0, 1, 0], "Z": [0, 0, 1]}.get(str(direction).upper(), direction)
            now = obj.WallDirection
            if max(abs(vec[0] - now.x), abs(vec[1] - now.y), abs(vec[2] - now.z)) > 1e-9:
                changes.append(("WallDirection", list(vec)))
        if walls != str(obj.Walls):
            changes.append(("Walls", walls))
        return changes

    def edit_apply(self, values):
        """Commit the edit as one CAD.BATCH of CAD.FEATURE.SET steps: one facade command, one undo step."""
        if self.result_changed(values):
            return self.edit_restructure(values)
        changes = self.edit_changes(values)
        if not changes:
            from PySide6 import QtCore
            QtCore.QTimer.singleShot(0, self.dock._foamcad_close)
            return None
        steps = [{"id": "set%d" % index, "operation": "CAD.FEATURE.SET",
                  "params": {"object": self.edit.Name, "property": prop, "value": value}}
                 for index, (prop, value) in enumerate(changes)]
        return invoke_then("CAD.BATCH", self.committed, steps=steps)  # Receipt rule: the result reaches the panel

    def edit_restructure(self, values):
        """Result or Target changed: one CAD.SURFACE.THICKEN with `replace` rebuilds the feature from the same
        faces with the panel's values under the same name, removing the old tool and add / cut and showing the
        old Target again. One facade command, one undo step; a feature something else is built on refuses it."""
        edited = self.edit_result or self.edit
        params = self.payload(self.edit_picks, dict(values))
        params["name"] = edited.Name
        params["replace"] = edited.Name
        # The panel hid the feature while it stood in for it; the command removes it, and an undo brings back
        # what was removed as it was, so it is shown first (NEW-W2-2: an undo must not restore it hidden).
        _show_feature(edited, True)
        def refused(result):
            if result is None or not result.succeeded:  # refused: the panel stays open and the preview stands in
                _show_feature(edited, False)

        return invoke_then(self.operation_id, refused, **params)

    def Activated(self):  # pragma: no cover - GUI
        if self.edit is None:
            return super().Activated()
        obj = self.edit
        sources = list(getattr(obj, "Source", ()) or ())
        if not sources:
            user_error(tr("[FoamCAD] Thicken: %s has no source faces to edit\n") % obj.Name)
            return None
        FoamGui.Selection.clearSelection()
        for source, subs in sources:
            for sub in (subs or [""]):
                FoamGui.Selection.addSelection(source.Document.Name, source.Name, sub)
        picks = self.edit_picks = _picks()
        fields = edit_fields(self.fields(picks))

        def check(values):
            result = preview(self.operation_id, **self.payload(picks, dict(values)))
            self.previewed(result)
            return result

        shown = self.edit_result or obj
        _show_feature(shown, False)  # the preview stands in for the committed solid while editing
        dock = show_options(self.__class__.__name__, tr("Edit {Label}").format(Label=obj.Label), fields,
                            lambda values: self.edit_apply(dict(values)), preview=check,
                            instructions=tr(self.instructions),
                            prompt=tr(self.prompt))
        if dock is None:
            _show_feature(shown, True)
            return None
        self.opened(dock, picks)
        return dock


def edit_fields(fields):
    """A re-edit panel's fields: none recalls or remembers a value (BUG-3182 r2). The panel opens on what the edited
    feature stores; a value remembered from another apply (an earlier re-edit's Cut offsets) must not replace it
    unseen and be committed with the next change."""
    return tuple(dataclasses.replace(field, remember=False) for field in fields)


def _show_feature(obj, visible):  # pragma: no cover - GUI
    """Show or hide a feature in the 3D view only (no document change); a file gets a hidden one as it was (F-20-3)."""
    try:
        if obj.ViewObject is not None:
            temp_display.show("feature_edit", obj.ViewObject, visible, temporary=not visible)
    except Exception:  # noqa: BLE001 - the object may be gone
        pass


class ThickenViewProvider:  # pragma: no cover - GUI
    """Double-click (or Edit) on a committed Thicken reopens the Thicken panel (BUG-294).

    Attached by ``surface_utils._finish`` through ``VIEW_PROVIDERS`` (foamcad/ never imports Gui/).
    """

    def __init__(self, view_object):
        view_object.Proxy = self

    def attach(self, view_object):
        self.ViewObject = view_object
        self.Object = view_object.Object

    def setEdit(self, view_object, mode=0):
        # The native edit session is reset first; the panel is a transient options session.
        from PySide6 import QtCore

        obj, document = view_object.Object, view_object.Object.Document

        def show():
            if FoamApp.ActiveDocument is not document:
                return
            gui = FoamGui.activeDocument()
            if gui is not None:
                gui.resetEdit()
            open_thicken_edit(obj)

        QtCore.QTimer.singleShot(0, show)
        return True

    def doubleClicked(self, view_object):
        open_thicken_edit(view_object.Object)
        return True

    def unsetEdit(self, view_object, mode=0):
        return True

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        return None


def open_thicken_edit(obj):  # pragma: no cover - GUI
    """The Thicken panel on a committed Thicken, with its stored values."""
    tool = SurfaceThicken()
    tool.edit, tool.edit_result = thicken_tool_of(obj)  # a Thicken, or the add / cut built on one (T5)
    if tool.edit is None:
        return None
    return tool.Activated()


class SurfaceMatch(_SurfaceTool):
    operation_id = "CAD.SURFACE.MATCH"
    menu_text = "Match"
    tool_tip = "Re-fit the first picked face's seam to meet the second at G0, G1 or G2"
    icon_key = "surfmatch"
    pick_hint = "select the face to change, then the face to match (or a chain of faces)"
    roles = (("face", "Change", ("Face",), 1), ("reference", "Match to", ("Face",), 0))
    prompt = "Pick the face to change, then the face to match."
    instructions = ("Pick the face to change, then the face to match. Pick several reference faces to "
                    "match along a chain: the seam follows them face by face. Curvature scale below 1 "
                    "relaxes the curvature at the seam (G1 then).")

    def opened(self, dock, picks):  # pragma: no cover - GUI
        """A slider beside the Curvature scale spin box, so the seam curvature can be scrubbed."""
        self._dock = dock
        _doc = FoamApp.ActiveDocument.Name
        dock.destroyed.connect(lambda *_: ro.clear(_doc, ro.CHANNEL_SEAM))
        try:
            from PySide import QtCore, QtWidgets  # noqa: PLC0415

            spin = dock._foamcad_fields["curvature_scale"][0]
            slider = QtWidgets.QSlider(QtCore.Qt.Horizontal, spin.parentWidget())
            slider.setObjectName("foamcad_curvature_scale_slider")
            slider.setRange(0, 200)
            slider.setValue(int(round(spin.value() * 100)))
            slider.valueChanged.connect(lambda v: spin.setValue(v / 100.0))
            spin.valueChanged.connect(lambda v: slider.setValue(int(round(v * 100))))
            layout = spin.parentWidget().layout()
            if hasattr(layout, "getWidgetPosition"):
                row, _role = layout.getWidgetPosition(spin)
                if row >= 0:
                    layout.insertRow(row + 1, "", slider)
                    dock._foamcad_curvature_slider = slider
                    return
            layout.addWidget(slider)
            dock._foamcad_curvature_slider = slider
        except Exception:  # noqa: BLE001 - the spin box alone still sets the scale
            pass

    def fields(self, picks):
        locks = tuple(OptionField("lock_" + s, tr("Lock %s") % s, "bool", False, group="Locked sides")
                      for s in sp.MATCH_SIDES)
        return (OptionField("side", "Side", "choice", "auto", ("auto",) + sp.MATCH_SIDES,
                            help="The target's seam side; auto finds the one on the reference", remember=False),
                OptionField("continuity", "Continuity", "choice", "G2", sp.CONTINUITY),
                OptionField("curvature_scale", "Curvature scale", "number", 1.0, minimum=0.0, maximum=2.0,
                            handle_scale=0.25,  # D7 (BUG-941): an in-canvas handle drags it
                            help="Scales the curvature the seam takes from the reference: 1 matches it, "
                                 "below 1 relaxes it (G1), up to 2 tightens")) + locks + (
                OptionField("max_deformation", "Max deformation", default=0.0, minimum=0.0,
                            help="0 places no limit"),)

    def payload(self, picks, values):
        return sp.match(picks, values)

    def committed(self, result):  # pragma: no cover - GUI
        """D5 (R2-C2): the achieved continuity, gap and angle, and the seam's curvature comb."""
        art = next((a for a in getattr(result, "artifacts", ()) if a.kind == "match_report"), None)
        if art is None:
            return
        doc = FoamApp.ActiveDocument.Name
        text = ro.match_text(art.payload)
        FoamApp.Console.PrintMessage("[FoamCAD] Match: %s\n" % text)
        comb = art.payload.get("seam_comb") or {}
        ro.show(doc, ro.CHANNEL_SEAM, ro.comb_lines(comb.get("samples")), ro.COMB_RGB)
        dock = getattr(self, "_dock", None)
        try:
            if dock is not None:
                dock._foamcad_status.setText(text)
        except RuntimeError:
            pass

    def previewed(self, result):  # pragma: no cover - GUI
        art = next((a for a in getattr(result, "artifacts", ()) if a.kind == "match_report"), None)
        if art is not None:
            comb = art.payload.get("seam_comb") or {}
            ro.show(FoamApp.ActiveDocument.Name, ro.CHANNEL_SEAM, ro.comb_lines(comb.get("samples")), ro.COMB_RGB)


class SurfaceSymmetric(_SurfaceTool):
    operation_id = "CAD.SURFACE.SYMMETRIC"
    menu_text = "Symmetric"
    tool_tip = "Mirror a half model about XY, XZ or YZ with its centreline faces made G0, G1 or G2"
    icon_key = "mirror"
    pick_hint = "select the faces or bodies of the half model"

    def fields(self, picks):
        locks = tuple(OptionField("lock_" + s, tr("Lock %s") % s, "choice", "none", ("none",) + sp.CONTINUITY,
                                  group="Locked sides") for s in sp.MATCH_SIDES)
        return (OptionField("plane", "Mirror plane", "choice", "XZ", sp.SYMMETRY_PLANES, remember=False),
                OptionField("plane2", "Second plane", "choice", "none", ("none",) + sp.SYMMETRY_PLANES,
                            help="A quarter model: the mirrored half is mirrored again about this plane",
                            remember=False),
                OptionField("continuity", "Centreline", "choice", "G2", sp.CONTINUITY),
                OptionField("solid", "Make solid", "bool", False),
                OptionField("tolerance", "Sew tolerance", default=0.001, minimum=1e-6),) + locks + (
                OptionField("max_deformation", "Max deformation", default=0.0, minimum=0.0,
                            help="0 places no limit"),)

    def payload(self, picks, values):
        return sp.symmetric(picks, values)


# --------------------------------------------------- B4: SF-9 surface body tools


class SurfaceTransform(_SurfaceTool):
    operation_id = "CAD.SURFACE.TRANSFORM"
    menu_text = "Move / Rotate / Scale"
    tool_tip = "Move, rotate or scale surface bodies, or place a transformed copy"
    icon_key = "move"
    pick_hint = "select the surface bodies or faces to transform"
    prompt = "Pick surface bodies, then choose Move, Rotate or Scale."
    instructions = ("Pick surface bodies, then choose Move (distances), Rotate (angle about an axis through "
                    "the centre) or Scale (uniform, or per axis under More). Copy keeps the source.")

    def fields(self, picks):
        return (OptionField("mode", "Transform", "choice", "Move", sp.TRANSFORM_MODES),
                OptionField("dx", "Move X", default=0.0, axis="X"),
                OptionField("dy", "Move Y", default=0.0, axis="Y"),
                OptionField("dz", "Move Z", default=0.0, axis="Z"),
                OptionField("angle", "Angle", "angle", 45.0, minimum=-360.0, maximum=360.0),
                OptionField("axis", "Axis", kind="direction", default="+Z",
                            help="An axis, or pick an edge (its tangent) or a face (its normal)"),
                OptionField("factor", "Scale", "number", 1.0, minimum=1e-6, maximum=1000.0),
                OptionField("copy", "Copy", "bool", False, help="Keep the source and add a transformed copy"),
                OptionField("scale_x", "Scale X (0 = Scale)", "number", 0.0, minimum=0.0, maximum=1000.0,
                            group="More"),
                OptionField("scale_y", "Scale Y (0 = Scale)", "number", 0.0, minimum=0.0, maximum=1000.0,
                            group="More"),
                OptionField("scale_z", "Scale Z (0 = Scale)", "number", 0.0, minimum=0.0, maximum=1000.0,
                            group="More"),
                OptionField("center_at", "Centre at a point", "bool", False, group="More",
                            help="Rotate and Scale about the point below; off: the bounding box centre"),
                OptionField("center", "Centre", "pick", (0.0, 0.0, 0.0), kinds=("Point",), group="More",
                            help="Pick a vertex or a point on the model, or type x, y, z"))

    def opened(self, dock, picks):  # pragma: no cover - GUI
        shown = {"move": ("dx", "dy", "dz"), "rotate": ("angle", "axis"),
                 "scale": ("factor", "scale_x", "scale_y", "scale_z")}
        every = [name for names in shown.values() for name in names]
        _toggle(dock, "mode", lambda text: (shown[text.lower()], every))

    def payload(self, picks, values):
        # BUG-2495: Move X / Y / Z drag along the world axes the view shows, so the move is turned into the
        # targets' one frame (a moved, rotated App::Part); targets in different frames get frame="world".
        # A Rotate axis ("+Z", or an edge / face picked in the view) and the centre are the model's too.
        return framed_payload(sp.surface_transform(picks, values), self.targets(picks, values), points=("center",),
                              vectors=("offset",), directions=("axis",))


class SurfaceFair(_SurfaceTool):
    operation_id = "CAD.SURFACE.FAIR"
    menu_text = "Fair Surface"
    tool_tip = "Smooth a surface's pole net within a deviation bound, keeping the boundary continuity"
    icon_key = "surffair"
    pick_hint = "select the surface faces to fair"
    prompt = "Set Max deviation and what to hold at the boundary."
    instructions = ("Fairing minimises the surface's bending energy without moving it further than Max "
                    "deviation. Hold keeps the outer rows (G0 position, G1 tangent, G2 curvature) fixed.")

    def fields(self, picks):
        return (OptionField("max_deviation", "Max deviation", default=0.1, minimum=1e-6,
                            help="The surface stays within this distance of the original"),
                OptionField("hold", "Hold boundary", "choice", "G1", sp.CONTINUITY,
                            help="G0 frees all but the boundary row; G2 holds three rows"))

    def payload(self, picks, values):
        return sp.surface_fair(picks, values)


class SurfaceDeform(_SurfaceTool):
    operation_id = "CAD.SURFACE.DEFORM"
    menu_text = "Bend / Twist / Lattice"
    tool_tip = "Bend, twist or lattice-deform surface bodies within a tolerance"
    icon_key = "surfdeform"
    pick_hint = "select the surface bodies or faces to deform"
    prompt = "Choose Bend, Twist or Lattice, then set its values."
    instructions = ("Bend or Twist: an angle over a length about an axis through the centre. Lattice: a "
                    "grid of control points; pick one with Point i, j, k and drag its X / Y / Z handles (or type the "
                    "Shift). More handles takes further points as text. Poles are added until "
                    "the result is within Tolerance of the exact map.")

    def fields(self, picks):
        return (OptionField("mode", "Deform", "choice", "Bend", sp.DEFORM_MODES),
                OptionField("angle", "Angle", "angle", 30.0, minimum=-360.0, maximum=360.0),
                OptionField("length", "Over length", default=100.0, minimum=1e-6,
                            help="The length the Angle acts over"),
                OptionField("axis", "Axis", kind="direction", default="+Z",
                            help="An axis, or pick an edge (its tangent) or a face (its normal)"),
                OptionField("direction", "Bend direction", kind="direction", default="+X"),
                OptionField("lattice", "Lattice counts", "text", "3, 3, 3", group="More",
                            help="nx, ny, nz control points (2 to 8)"),
                # D7 (BUG-944): the active control point is dragged in the canvas, one axis per handle.
                OptionField("point_i", "Point i", "int", 1, minimum=0, maximum=7,
                            help="Active control point, 0-based index along the lattice X"),
                OptionField("point_j", "Point j", "int", 1, minimum=0, maximum=7,
                            help="Active control point, 0-based index along the lattice Y"),
                OptionField("point_k", "Point k", "int", 1, minimum=0, maximum=7,
                            help="Active control point, 0-based index along the lattice Z"),
                OptionField("shift_x", "Shift X", default=0.0, axis="X",
                            help="Move the active control point along X (drag the handle or type)"),
                OptionField("shift_y", "Shift Y", default=0.0, axis="Y",
                            help="Move the active control point along Y"),
                OptionField("shift_z", "Shift Z", default=0.0, axis="Z",
                            help="Move the active control point along Z"),
                OptionField("handles", "More handles", "text", "", group="More",
                            help="Other points: i, j, k: dx, dy, dz in mm; separated by ';' (0-based indices)"),
                OptionField("tolerance", "Tolerance", default=0.01, minimum=1e-6, group="More",
                            help="Largest allowed distance to the exact map; refused when not reached"),
                OptionField("center_at", "Centre at a point", "bool", False, group="More",
                            help="Deform about the point below; off: the bounding box centre"),
                OptionField("center", "Centre", "pick", (0.0, 0.0, 0.0), kinds=("Point",), group="More",
                            help="Pick a vertex or a point on the model, or type x, y, z"))

    def opened(self, dock, picks):  # pragma: no cover - GUI
        shown = {"bend": ("angle", "length", "axis", "direction"), "twist": ("angle", "length", "axis"),
                 "lattice": ("lattice", "handles", "point_i", "point_j", "point_k",
                             "shift_x", "shift_y", "shift_z")}
        every = sorted({name for names in shown.values() for name in names})
        _toggle(dock, "mode", lambda text: (shown[text.lower()], every))
        self._lattice_frames(dock, picks)

    def _lattice_frames(self, dock, picks):  # pragma: no cover - GUI
        """D7 (BUG-944): the Shift handles sit on the active control point of the lattice, one per axis."""
        from foamcad.cad.partdesign import into_frame, world_shape  # noqa: PLC0415

        # F-21-1: the lattice stands along the axes of the targets' one frame, or of the model
        shared, box = shared_frame_of([pick[0] for pick in picks]), None
        for name, sub, _point in picks:
            try:
                obj = FoamApp.ActiveDocument.getObject(name)
                shape = obj.Shape if shared is not None else world_shape(obj)
                shape = shape.getElement(sub) if sub else shape
                box = shape.BoundBox if box is None else box.add(shape.BoundBox) or box
            except Exception:  # noqa: BLE001 - a pick without a shape adds nothing to the box
                continue
        if box is None:
            return
        low = (box.XMin, box.YMin, box.ZMin)
        size = (box.XLength, box.YLength, box.ZLength)
        axes = {"shift_x": (1.0, 0.0, 0.0), "shift_y": (0.0, 1.0, 0.0), "shift_z": (0.0, 0.0, 1.0)}
        fields = dock._foamcad_fields

        def frame(handle, name):
            if name not in axes or fields["mode"][0].currentText() != "Lattice":
                return None
            try:
                counts = [int(round(c)) for c in sp.numbers(fields["lattice"][0].text(), tr("Lattice"))]
                index = [fields[k][0].value() for k in ("point_i", "point_j", "point_k")]
                base = sp.lattice_point(low, size, counts if len(counts) == 3 else (3, 3, 3), index)
                if shared is not None:
                    base = into_frame(shared.inverse(), base)[0]
            except Exception:  # noqa: BLE001 - a half-typed count keeps the last place
                return None
            others = [fields[k][0].value() * (0.0 if k == name else 1.0) for k in axes]
            return (tuple(b + o for b, o in zip(base, others)), axes[name])

        dock._foamcad_frame = frame
        handle = getattr(dock, "_foamcad_handle", None)
        if handle is None:
            return

        def moved(*_args):
            try:
                handle.rebuild()
            except RuntimeError:
                pass

        for key in ("point_i", "point_j", "point_k"):
            fields[key][0].valueChanged.connect(moved)
        fields["lattice"][0].editingFinished.connect(moved)
        fields["mode"][0].currentIndexChanged.connect(moved)
        handle.rebuild()

    def payload(self, picks, values):
        return framed_payload(sp.surface_deform(picks, values), self.targets(picks, values), points=("center",),
                              vectors=("handles",), directions=("axis", "direction"))


class SurfaceFlatten(_SurfaceTool):
    operation_id = "CAD.SURFACE.FLATTEN"
    menu_text = "Flatten Surface"
    tool_tip = "Unroll one face into the plane; exact when developable, with a distortion report otherwise"
    icon_key = "surfflatten"
    pick_hint = "select the one face to flatten (and, optionally, edges to cut as seams)"
    prompt = "Pick the face to flatten; pick edges beside it to cut seams."
    instructions = ("Planes, cylinders and cones unroll exactly. Other faces are flattened as rigidly as "
                    "possible and refused when the largest edge strain exceeds Max distortion. Pick edges "
                    "beside the face to cut seams it opens along, or set Auto seams.")

    def fields(self, picks):
        return (OptionField("max_distortion", "Max distortion (%)", "number", 1.0, minimum=0.01,
                            maximum=100.0, help="The largest edge strain accepted; the result reports it"),
                OptionField("auto_seams", "Auto seams", "int", 0, minimum=0, maximum=24,
                            help="Number of seams cut automatically, from the most strained point to the boundary"),
                OptionField("tolerance", "Tolerance", default=0.05, minimum=1e-6, group="More",
                            help="Geometric tolerance of the flat face"))

    def payload(self, picks, values):
        return sp.surface_flatten(picks, values)


# ------------------------------------------------------------------ analyse


class CurveAnalysis(_SurfaceTool):
    operation_id = "CAD.CURVE.ANALYZE"
    menu_text = "Curve Analysis"
    tool_tip = "Minimum radius, inflections and join continuity of the picked curves"
    icon_key = "curveanalysis"
    pick_hint = "select a curve, its edges, or a body"
    read_only = True

    def fields(self, picks):
        from foamcad.cad import curves  # noqa: PLC0415

        return (OptionField("samples", "Samples", "int", 64, minimum=8, maximum=4096),
                OptionField("tolerance", "Join gap (G0)", default=curves.GAP_TOLERANCE_MM, minimum=1e-6,
                            group="Join thresholds"),
                OptionField("angle_tolerance", "Join angle (G1)", "angle", curves.ANGLE_TOLERANCE_DEG,
                            minimum=1e-6, maximum=45.0, group="Join thresholds"),
                OptionField("curvature_tolerance", "Join curvature (G2, relative)", "number",
                            curves.CURVATURE_TOLERANCE, minimum=1e-6, maximum=10.0, group="Join thresholds"))

    def payload(self, picks, values):
        return sp.curve_analysis(picks, values)


class SurfaceContinuity(_SurfaceTool):
    operation_id = "CAD.SURFACE.CONTINUITY"
    menu_text = "Continuity"
    tool_tip = "G0/G1/G2 report along the picked seam edge, or between two picked faces"
    icon_key = "continuity"
    pick_hint = "select the seam edge, or the two faces"
    read_only = True

    def fields(self, picks):
        """PLAN-021 A4-21: the Quality Report's own threshold fields (one table, `commands_quality.seam_fields`)."""
        try:
            from .commands_quality import seam_fields  # noqa: PLC0415
        except ImportError:  # pragma: no cover - flat import path
            from commands_quality import seam_fields  # type: ignore  # noqa: PLC0415
        return seam_fields()

    def payload(self, picks, values):
        return sp.continuity(picks, values)

    def committed(self, result):  # pragma: no cover - GUI
        """D5 (R2-B17): a graphic on the seam: green ticks where G0 / G1 hold, red where they fail."""
        art = next((a for a in getattr(result, "artifacts", ()) if a.kind == "surface_continuity_report"), None)
        if art is None:
            return
        doc = FoamApp.ActiveDocument.Name
        report = art.payload
        limits = report.get("thresholds") or {}
        g0, g1 = float(limits.get("g0_mm", 0.01)), float(limits.get("g1_deg", 1.0))
        good, bad = ro.station_lines(report.get("station_detail"), g0, g1)
        ro.show_points(doc, ro.CHANNEL_CONTINUITY, bad, ro.BAD_RGB, size=2)
        if good:
            ro.show_points(doc, ro.CHANNEL_CONTINUITY + "_ok", good, ro.GOOD_RGB, size=1)


class SurfaceDeviation(_SurfaceTool):
    operation_id = "CAD.SURFACE.DEVIATION"
    menu_text = "Deviation"
    tool_tip = "Sampled distance from the first picked surface to the second (face, body or mesh)"
    icon_key = "deviation"
    pick_hint = "select the surface to check, then the reference"
    prompt = "Pick the surface, then the reference; Done keeps the map, Cancel removes it."
    roles = (("target", "Check", ("Face", "Body"), 1), ("reference", "Against", ("Face", "Body"), 1))
    read_only = True

    def fields(self, picks):
        from foamcad.cad import surface_analysis as sa  # noqa: PLC0415

        return (OptionField("samples", "Samples per face side", "int", sa.DEFAULT_DEVIATION_SAMPLES,
                            minimum=2, maximum=200),
                OptionField("worst", "Worst points listed", "int", sa.DEFAULT_WORST, minimum=1, maximum=100),
                OptionField("tolerance", "Tolerance", default=0.0, minimum=0.0,
                            help="0 reports distances without a pass/fail"),
                OptionField("best_fit", "Align (best fit)", "bool", False,
                            help="Also report the rigid move that best aligns the surface to the reference; "
                                 "nothing is moved"),
                OptionField("show_map", "Show colour map", "bool", True,
                            help="Colour the checked faces by distance; the legend is under the options"))

    def payload(self, picks, values):
        self._show_map = bool(values.get("show_map", True))
        out = sp.deviation(picks, values)
        self._read = follow_model.state(FoamApp.ActiveDocument.Name, self._bodies(out))
        return out

    @staticmethod
    def _bodies(asked):
        return [asked[role].partition(".")[0] for role in ("target", "reference")]

    def opened(self, dock, picks):  # pragma: no cover - GUI
        """A4-07: the legend under the status. M7 D-B044-7: as Curvature Map, Zebra and Draft Analysis, the map
        stays after Done until Deviation runs again; closing the panel any other way (Esc, Cancel, a tool
        switch) removes it."""
        from PySide import QtWidgets  # noqa: PLC0415

        self._doc =FoamApp.ActiveDocument.Name
        dm.clear(self._doc)  # the map an earlier Done kept
        legend = QtWidgets.QLabel("", dock.widget())
        legend.setWordWrap(True)
        legend.setObjectName("FoamCADSurfaceDeviationLegend")
        layout = dock.widget().layout()
        at = layout.indexOf(dock._foamcad_status)
        layout.insertWidget(at + 1 if at >= 0 else layout.count(), legend)
        self._legend = legend
        doc = self._doc
        kept = [False]

        def closed(visible):
            if not visible and not kept[0]:
                kept[0] = bool(getattr(dock, "_foamcad_done", False))
                if not kept[0]:
                    dm.clear(doc)

        self._kept = kept
        dock.destroyed.connect(lambda *_: kept[0] or dm.clear(doc))
        dock.visibilityChanged.connect(closed)
        super().opened(dock, picks)

    def committed(self, result):  # pragma: no cover - GUI
        """A4-07: the colour map on the checked faces and its legend, from the report."""
        from foamcad.cad import deviation_map as data  # noqa: PLC0415

        art = next((a for a in getattr(result, "artifacts", ()) if a.kind == "surface_deviation_report"), None)
        doc = FoamApp.getDocument(self._doc) if getattr(self, "_doc", None) else None
        if art is None or doc is None:
            return
        report = art.payload
        text = data.legend_text(data.legend(report))
        if getattr(self, "_show_map", True):
            if dm.show(doc, report):
                self._follow(doc)
            elif data.evidence(report) != "not measured":
                text += tr("\nThe map could not be drawn on %s (no display mesh).") % report.get("target")
        else:
            dm.clear(doc.Name)
            text += tr("\nColour map hidden.")
        try:
            self._legend.setText(text)
        except (AttributeError, RuntimeError):  # the panel closed meanwhile: Done's reading stays, others go
            if not getattr(self, "_kept", [False])[0]:
                dm.clear(doc.Name)
        (report.get("colour_map") or {}).pop("samples", None)  # drawn; Inspect lists the numbers only

    def _follow(self, doc):  # pragma: no cover - GUI
        """F-10-14: after an edit the map is that of the new shapes, or gone."""
        asked = self.asked

        def clear():
            dm.clear(doc.Name)
            try:
                self._legend.setText(follow_model.out_of_date_text())
            except RuntimeError:  # the panel is closed
                pass

        def again(wanted):
            read = follow_model.state(doc.Name, self._bodies(asked))

            def landed(result):
                if not wanted():
                    return
                self._doc, self.asked, self._read = doc.Name, asked, read
                self.committed(result)
                if not dm.shown(doc.Name):
                    follow_model.out_of_date(self.menu_text)

            invoke_then(self.operation_id, landed, **asked)

        follow_model.follow(("deviation_map", doc.Name), self.menu_text, doc.Name, self._bodies(asked), clear, again,
                            self._read)


COMMANDS = {
    "FoamCAD_CurveSpline": CurveSpline,
    "FoamCAD_CurvePolyline": CurvePolyline,
    "FoamCAD_CurveHelix": CurveHelix,
    "FoamCAD_CurveIso": CurveIso,
    "FoamCAD_CurveProject": CurveProject,
    "FoamCAD_CurveIntersect": CurveIntersect,
    "FoamCAD_CurveStations": CurveStations,
    "FoamCAD_CurveBlend": CurveBlend,
    "FoamCAD_Loft": Loft,
    "FoamCAD_Sweep": Sweep,
    "FoamCAD_SurfaceFill": SurfaceFill,
    "FoamCAD_SurfaceNetwork": SurfaceNetwork,
    "FoamCAD_SurfaceBlend": SurfaceBlend,
    "FoamCAD_EditCurve": EditCurve,
    "FoamCAD_EditSurface": EditSurface,
    "FoamCAD_SurfaceExtend": SurfaceExtend,
    "FoamCAD_SurfaceTrim": SurfaceTrim,
    "FoamCAD_SurfaceOffset": SurfaceOffset,
    "FoamCAD_SurfaceThicken": SurfaceThicken,
    "FoamCAD_SurfaceMatch": SurfaceMatch,
    "FoamCAD_SurfaceSymmetric": SurfaceSymmetric,
    "FoamCAD_SurfaceTransform": SurfaceTransform,
    "FoamCAD_SurfaceFair": SurfaceFair,
    "FoamCAD_SurfaceDeform": SurfaceDeform,
    "FoamCAD_SurfaceFlatten": SurfaceFlatten,
    "FoamCAD_CurveAnalysis": CurveAnalysis,
    "FoamCAD_SurfaceContinuity": SurfaceContinuity,
    "FoamCAD_SurfaceDeviation": SurfaceDeviation,
}


def attach_thicken_providers(document):  # pragma: no cover - GUI
    """Give every Thicken in the document the double-click panel (a file opened, or made before this build)."""
    try:
        objects = list(document.Objects)
    except Exception:  # noqa: BLE001 - closed
        return 0
    attached = 0
    for obj in objects:
        try:
            view = getattr(obj, "ViewObject", None)
            if (view is None or type(getattr(obj, "Proxy", None)).__name__ != "SurfaceThickenFeature"
                    or isinstance(getattr(view, "Proxy", None), ThickenViewProvider)):
                continue
            ThickenViewProvider(view)
            attached += 1
        except Exception:  # noqa: BLE001 - cosmetic; the stock edit stays
            continue
    return attached


class _ThickenOpenObserver:  # pragma: no cover - GUI
    """Attach the provider once a document's restore has finished.

    Python document observers never get ``slotFinishRestoreDocument`` (BUG-262 / NEW-1), so the check is
    deferred to the event loop and repeated while the document is still ``Restoring``
    (the pattern of ``save_recovery._OpenObserver``).
    """

    RETRY_MS = 100
    MAX_TRIES = 600

    def slotCreatedDocument(self, document):  # noqa: N802 - FoamCAD API
        self.later(0, document, 1)

    def later(self, ms, document, tries):
        from PySide6 import QtCore

        QtCore.QTimer.singleShot(ms, lambda: self.check(document, tries))

    def check(self, document, tries):
        try:
            restoring = document.Restoring
        except Exception:  # noqa: BLE001 - closed before the event loop ran
            return
        if restoring:
            if tries < self.MAX_TRIES:
                self.later(self.RETRY_MS, document, tries + 1)
            return
        attach_thicken_providers(document)


_THICKEN_OBSERVER = []


def install_thicken_providers():  # pragma: no cover - GUI
    """Observe document opens, and cover the documents already open."""
    if not _THICKEN_OBSERVER:
        _THICKEN_OBSERVER.append(_ThickenOpenObserver())
        FoamApp.addDocumentObserver(_THICKEN_OBSERVER[0])
    for document in FoamApp.listDocuments().values():
        _THICKEN_OBSERVER[0].later(0, document, 1)
    install_result_doubleclick()


_RESULT_TREES = []
_VIEW_FILTER_MARK = "_foamcad_thicken_filter"  # BUG-2533: a Qt property on the viewport, gone with it
_RESULT_OPENED = {}
#: BUG-3182: the two routes of one double-click (the mouse event and the item signal) land within one event
#: dispatch; a window this short drops the duplicate but never a user's next double-click (close, click, re-open).
_SAME_DOUBLE_CLICK_SECONDS = 0.25


def _open_result_later(obj):  # pragma: no cover - GUI
    """Open the Thicken panel on an add / cut result once the stock double-click handling has finished.

    The stock handler may have started a Part edit session on the boolean (a call that cannot be vetoed from
    Python), so it is reset first; two routes to the same double-click (the mouse event and the item signal)
    open one panel."""
    import time

    from PySide6 import QtCore

    now = time.monotonic()
    key = (obj.Document.Name, obj.Name)
    if now - _RESULT_OPENED.get(key, -10.0) < _SAME_DOUBLE_CLICK_SECONDS:
        return
    _RESULT_OPENED[key] = now

    def show():
        try:
            gui = FoamGui.getDocument(obj.Document.Name)
            if gui is not None and gui.getInEdit() is not None:
                gui.resetEdit()
            if thicken_tool_of(obj)[1] is not None:
                open_thicken_edit(obj)
            else:  # PLAN-021 3A: a recorded result re-opens in its registered editor
                _feature_edit().open_feature_edit(obj)
        except Exception as exc:  # noqa: BLE001 - a deleted object, a closed document
            FoamApp.Console.PrintWarning("[FoamCAD] Edit: could not open the panel: %s\n" % exc)

    QtCore.QTimer.singleShot(0, show)


def _feature_edit():
    try:
        from . import feature_edit as fe  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat path
        import feature_edit as fe  # type: ignore
    return fe


def _double_click_result(obj):
    """True when a double-click on ``obj`` opens a FoamCAD panel here: a Thicken add / cut result, or (PLAN-021
    3A, A2-07, BUG-2418) an object with a registered editor (``feature_edit.opens_on_double_click``)."""
    return thicken_tool_of(obj)[1] is not None or _feature_edit().opens_on_double_click(obj)


def _tree_result(index):  # pragma: no cover - GUI
    """The add / cut Thicken result a stock tree row (a QModelIndex) stands for, or None.

    The row is read from the index, not from the selection: a double-click that was not preceded by a press
    (a scripted one, a touch screen) has selected nothing yet. The model is used rather than the item
    because the stock tree's items are C++ subclasses PySide does not keep alive."""
    if index is None or not index.isValid():
        return None
    top = index
    while top.parent().isValid():
        top = top.parent()
    docs = [d for d in FoamApp.listDocuments().values() if d.Label == top.data()]
    if not docs and FoamApp.ActiveDocument is not None:
        docs = [FoamApp.ActiveDocument]
    for doc in docs:
        for obj in doc.getObjectsByLabel(index.data()):
            if _double_click_result(obj):
                return obj
    return None


def _view_result(viewport, point):  # pragma: no cover - GUI
    """The add / cut Thicken result under a double-click in the 3D view, or None."""
    view = FoamGui.activeView()
    if view is None or not hasattr(view, "getObjectInfo"):
        return None
    ratio = float(viewport.devicePixelRatioF()) if hasattr(viewport, "devicePixelRatioF") else 1.0
    # Coin's pick origin is the bottom-left of the viewport, Qt's the top-left: flip y (as pass_click_through does)
    info = view.getObjectInfo((round(point.x() * ratio), round((viewport.height() - point.y()) * ratio - 1)))
    doc = FoamApp.listDocuments().get((info or {}).get("Document", ""))
    obj = doc.getObject(info["Object"]) if doc is not None and info.get("Object") else None
    return obj if obj is not None and _double_click_result(obj) else None


def _unwatched_viewports():  # pragma: no cover - GUI
    """The viewports of the open 3D views without the double-click filter yet.

    BUG-2533: found through each view's own graphicsView(), not window.findChildren(): PySide keeps every
    wrapper findChildren returns as a child of the window's wrapper, so each closed view stayed alive.
    """
    found = []
    for name in FoamApp.listDocuments():
        try:
            views = FoamGui.getDocument(name).mdiViewsOfType("Gui::View3DInventor")
        except (AttributeError, RuntimeError, NameError):
            continue
        for view in views:
            graphics = view.graphicsView() if hasattr(view, "graphicsView") else None
            viewport = graphics.viewport() if graphics is not None else None
            if viewport is not None and not viewport.property(_VIEW_FILTER_MARK):
                found.append(viewport)
    return found


def install_result_doubleclick(tries=0):  # pragma: no cover - GUI
    """T5: a double-click on an add / cut Thicken result opens the Thicken panel of its tool.

    The result is a stock Part boolean (no Python view provider), so the stock tree and the 3D viewports
    are watched instead; the tree's item signal is covered too (a programmatic double-click).
    The widgets may not exist yet when the module loads, so this retries on the event loop for a while.
    """
    from PySide6 import QtCore, QtWidgets

    window = FoamGui.getMainWindow()
    trees = [t for t in (window.findChildren(QtWidgets.QTreeWidget) if window is not None else ())
             if t not in _RESULT_TREES and t.metaObject().className().startswith("Gui::")]  # the stock tree only
    viewports = _unwatched_viewports()
    if not trees and not _RESULT_TREES and tries < 100:
        QtCore.QTimer.singleShot(500, lambda: install_result_doubleclick(tries + 1))
        return

    def tree_filter(tree):
        def on_event(_watched, event):
            if event.type() != QtCore.QEvent.MouseButtonDblClick:
                return False
            obj = _tree_result(tree.indexAt(event.position().toPoint()))
            if obj is None:
                return False
            _open_result_later(obj)
            return True
        return on_event

    def on_view_event(viewport, event):  # holds no viewport: the filter dies with it (BUG-2533)
        if event.type() != QtCore.QEvent.MouseButtonDblClick:
            return False
        obj = _view_result(viewport, event.position().toPoint())
        if obj is None:
            return False
        _open_result_later(obj)
        return True

    def item_signal(tree):
        def on_signal(item, _column):
            try:
                obj = _tree_result(tree.indexFromItem(item))
            except RuntimeError:
                return
            if obj is not None:
                _open_result_later(obj)
        return on_signal

    for tree in trees:
        _RESULT_TREES.append(tree)
        tree.viewport().installEventFilter(_event_filter(tree_filter(tree), tree))
        tree.itemDoubleClicked.connect(item_signal(tree))
    for viewport in viewports:
        viewport.setProperty(_VIEW_FILTER_MARK, True)
        viewport.installEventFilter(_event_filter(on_view_event, viewport))
    area = window.findChild(QtWidgets.QMdiArea) if window is not None else None
    if area is not None and not getattr(area, "_foamcad_thicken_views", False):
        area._foamcad_thicken_views = True  # a view opened later gets its filter when it is first activated
        area.subWindowActivated.connect(lambda *_a: QtCore.QTimer.singleShot(0, install_result_doubleclick))


try:  # the Thicken feature gets its panel back on double-click (BUG-294); foamcad/ cannot import Gui/
    from foamcad.cad import surface_utils as _surface_utils
    _surface_utils.VIEW_PROVIDERS["CAD.SURFACE.THICKEN"] = ThickenViewProvider
except Exception:  # noqa: BLE001 - headless without FoamCAD: no view providers
    pass



# ------------------------------------------------------------- re-edit (PLAN-021 A2-07 / A4-11)


def open_surface_edit(obj, stored=None):  # pragma: no cover - GUI
    """Re-open a recorded Surface result (1CD's ``Operation`` + ``Params``) with its stored values.

    Lane 3A's feature editor calls this (`feature_edit.register_editor`, 3A/RE-EDIT-CONTRACT.md). References
    are re-pickable pick boxes, directions and points their 2B fields; Done re-runs the operation in one
    ``CAD.BATCH`` that deletes the old result first (one undo step); Esc keeps it.
    """
    try:
        from . import feature_edit as fe  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat path
        import feature_edit as fe  # type: ignore
    from foamcad.cad.partdesign import into_frame  # noqa: PLC0415
    from foamcad.facade import params as declared  # noqa: PLC0415

    operation, raw = fe.creating_record(obj)
    record = {key: fe.decode_stored(value) for key, value in raw.items()}
    references = sp.reference_params(declared.SPEC.get(operation, {}))
    # BUG-2487 item 3: the points and directions are read against the op's references (Extend: its edge or
    # face only), in their Shapes' frame; a Helix has none: the world
    against = [name for name, kind, _default, _limit in sp.edit_plan(record, references) if kind == "pick"
               and (operation != "CAD.SURFACE.EXTEND" or name in ("edge", "face"))]

    def targets(values):
        values = dict(values or {})
        for name in against:
            values.setdefault(name, record.get(name))
        refs = [ref for name in against
                for ref in ((values[name],) if isinstance(values[name], str) else tuple(values[name] or ()))]
        return [str(ref).partition(".")[0] for ref in refs if ref]

    # F-21-1: the form shows and takes the model's numbers. None: the record is read in the world already
    # (BUG-2491), or its targets stand in different frames and it has no one frame to turn out of
    opened = None if str(record.get("frame", "target")).strip().lower() == "world" else shared_frame_of(targets(None))
    shown = record if opened is None else sp.edit_in_model(
        record, lambda point, direction: into_frame(opened.inverse(), point, direction))
    plan = sp.edit_plan(shown, references)

    fields = []
    for name, kind, default, limit in plan:
        label = name.replace("_", " ").capitalize()
        if kind == "pick":
            fields.append(OptionField(name, label, "pick", default, limit=limit))
        elif kind == "point":
            fields.append(OptionField(name, label, "pick", default, kinds=("Point",)))
        elif kind in ("int", "number", "length", "angle"):
            fields.append(OptionField(name, label, kind, default, minimum=-1.0e6, maximum=1.0e6))
        else:
            fields.append(OptionField(name, label, kind, default))

    def request(values):
        params = sp.edit_params(plan, shown, dict(values))
        if opened is not None:
            now = shared_frame_of(targets(values))
            into = None if now is None else (lambda point, direction: into_frame(now, point, direction))
            params = sp.edit_out_of_model(plan, record, params, into, now is not None and now.isSame(opened, 1e-9))
            if "frame" not in declared.DECLARED[operation]:
                params.pop("frame", None)
        return fe.rerun_request(obj, operation, record, params)

    return fe.open_rerun_form(obj, operation, tuple(fields), request)


def register_surface_editors():
    """Register every recorded Surface-tab operation with the feature editor; returns the operation ids."""
    try:
        from . import feature_edit as fe  # noqa: PLC0415
        from .ribbon_spec import TAB_BY_LABEL, iter_buttons  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat path
        import feature_edit as fe  # type: ignore
        from ribbon_spec import TAB_BY_LABEL, iter_buttons  # type: ignore
    from foamcad.cad.replay_feature import RECORDED_OPERATIONS  # noqa: PLC0415
    from foamcad.facade import params as declared  # noqa: PLC0415

    surface = [b.facade for tab, _group, b in iter_buttons() if tab is TAB_BY_LABEL["Surface"]]
    ops = sp.surface_edit_ops(surface, RECORDED_OPERATIONS)
    for op in ops:
        names = tuple(declared.SPEC[op])
        fe.register_editor(op, names, sp.reference_params(declared.SPEC[op]), open_surface_edit)
    return ops


try:  # A2-07: recorded Surface results re-open in their stored values
    register_surface_editors()
except Exception:  # noqa: BLE001 - headless without FoamCAD: no editor to register with
    pass


__all__ = ["COMMANDS"]

try:
    install_thicken_providers()  # files opened later, and documents already open
except Exception:  # noqa: BLE001 - headless without a GUI event loop
    pass
