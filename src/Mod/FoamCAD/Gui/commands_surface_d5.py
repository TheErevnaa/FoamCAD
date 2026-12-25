# SPDX-License-Identifier: LGPL-2.1-or-later
"""D5 (SF-1, SF-2, SF-3, SF-6, SF-11): Offset Curve, Trim Curve, Curve on Surface, Mesh Section, Two-Rail Sweep and
Surface from Curves on the Surface tab.

Each tool is a ``commands_surface._SurfaceTool``: picks, one options panel with defaults, a live preview,
Esc cancels, Done / Enter commits one facade op (one undo step). ``surface_d5_params`` decides what the panel
means as op parameters; the handler behind the Facade decides what the geometry means.
"""

from __future__ import annotations

import FoamApp

try:
    from .commands import _arm_tool, invoke, preview, refuse_without_geometry, show_result_in_inspect
    from .commands_surface import _SurfaceTool, _ends, _picks, _shape, _toggle, framed_payload, invoke_then
    from .options_host import OptionField, _event_filter, scaled_default, show_options
    from .statusbar import user_error
    from . import surface_d5_params as p5
    from . import surface_params as sp
except ImportError:  # pragma: no cover - FoamCAD flat import path
    from commands import _arm_tool, invoke, preview, refuse_without_geometry, show_result_in_inspect  # type: ignore
    from commands_surface import (_SurfaceTool, _ends, _picks, _shape, _toggle, framed_payload,  # type: ignore
                                  invoke_then)
    from options_host import OptionField, _event_filter, scaled_default, show_options  # type: ignore
    from statusbar import user_error  # type: ignore
    import surface_d5_params as p5  # type: ignore
    import surface_params as sp  # type: ignore
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]


def _objects(payload, keys):
    """The object names of `payload`'s reference keys ('Obj' or 'Obj.Sub')."""
    return [str(payload[key]).partition(".")[0] for key in keys if payload.get(key)]


class CurveOffset(_SurfaceTool):
    operation_id = "CAD.CURVE.OFFSET"
    menu_text = "Offset Curve"
    tool_tip = "A curve parallel to the picked one, in its plane or along the face it lies on"
    icon_key = "curveoffset"
    pick_hint = "pick the curve (and, to offset on a surface, the face it lies on)"
    prompt = "Pick the curve, then type the distance."
    instructions = ("Planar: offset in the curve's plane (best-fit plane, or the axis you pick for a straight "
                    "curve). On surface: pick the curve and the face it lies on. Positive distances go to the "
                    "left of the curve's direction.")

    def fields(self, picks):
        has_face = any(p[1].startswith("Face") for p in picks)
        # BUG-3030: 5 mm collapses a small closed curve (refused on a 20 x 5 rectangle as it opens): the opening
        # distance is at most a quarter of the picked curve's width.
        distance = scaled_default(p5.OFFSET_DISTANCE, _curve_width(picks), p5.OFFSET_FIT)
        return (OptionField("mode", "Offset", "choice", p5.OFFSET_MODES[1 if has_face else 0], p5.OFFSET_MODES),
                OptionField("distance", "Distance", default=distance, handle_scale=1.0,
                            help="Signed offset (mm); a negative value goes to the other side"),
                OptionField("normal", "Plane normal", "choice", "Auto", ("Auto",) + tuple(p5.AXIS_NORMALS),
                            help="Auto uses the curve's best-fit plane; set it for a straight curve", remember=False))

    def opened(self, dock, picks):  # pragma: no cover - GUI
        _toggle(dock, "mode", lambda label: (("normal",) if label == p5.OFFSET_MODES[0] else (), ("normal",)))
        super().opened(dock, picks)

    def payload(self, picks, values):
        # BUG-2494: a curve and a face in different containers are offset together in the world.
        payload = p5.offset_curve(picks, values)
        return framed_payload(payload, _objects(payload, ("source", "face")))


def _curve_width(picks):  # pragma: no cover - GUI
    """The width of the picked curves (p5.curve_width of their bounding box), or None when none can be read."""
    widths = []
    for name, sub, _point in picks:
        if sub.startswith("Face"):
            continue
        try:
            box = _shape("%s.%s" % (name, sub) if sub else name).BoundBox
        except Exception:  # noqa: BLE001 - a pick that is gone or has no shape: keep the nominal default
            continue
        widths.append(p5.curve_width((box.XLength, box.YLength, box.ZLength)))
    return min(widths) if widths else None


class CurveTrim(_SurfaceTool):
    operation_id = "CAD.CURVE.TRIM"
    menu_text = "Trim Curve"
    tool_tip = "Cut a curve at another curve or a face and keep the piece you choose"
    icon_key = "trim"
    pick_hint = "pick the curve to trim (click the piece to keep), then the curve or face that cuts it"
    roles = (("curve", "Curve", ("Edge", "Body"), 1), ("cutter", "Cut by", ("Edge", "Face", "Body"), 1))
    prompt = "Pick the curve to trim, then the cutting curve or face."
    instructions = ("Pick the curve to trim, then the cutting curve (or face). Start / End / Between keep a piece "
                    "of a curve cut; Inside / Outside use a face; Nearest the picked point keeps the piece you "
                    "clicked on the curve.")

    def fields(self, picks):
        has_face = any(p[1].startswith("Face") for p in picks)
        return (OptionField("keep", "Keep", "choice", p5.TRIM_KEEPS[3 if has_face else 0], p5.TRIM_KEEPS,
                            remember=False),
                OptionField("tolerance", "Cut tolerance", default=0.01, minimum=1e-6, group="Fit",
                            help="How close the cutting curve must pass to the curve"))

    def payload(self, picks, values):
        # BUG-2494: the clicked point is a world one; the op reads it in the curves' frame, or in the world
        # (frame="world") when the curve and the cutter sit in different frames.
        payload = p5.trim_curve(picks, values)
        return framed_payload(payload, _objects(payload, ("source", "boundary")), points=("point",))


class CurveOnSurface(_SurfaceTool):
    operation_id = "CAD.CURVE.ON_SURFACE"
    menu_text = "Curve on Surface"
    tool_tip = "A spline lying on a face through points you click on it or type as u, v"
    icon_key = "curveonsurf"
    pick_hint = "pick the face, then click the points on it"
    prompt = "Click the points on the face in order."
    instructions = ("With the panel open, click the points on the face in order: each click adds its u, v to the "
                    "list and the preview follows. Edit the list to move or remove a point (u, v fractions 0 to 1 "
                    "separated by ';').")

    def fields(self, picks):
        return (OptionField("uv", "UV points (u, v; ...)", "text", "",
                            help="Filled by clicking on the face; fractions 0..1 of the face's parameter range"),
                OptionField("closed", "Closed", "bool", False))

    def opened(self, dock, picks):  # pragma: no cover - GUI
        face = next(((name, sub) for name, sub, _p in picks if sub.startswith("Face")), None)
        if face is not None:
            _surface_click_session(dock, face)

    def payload(self, picks, values):
        return p5.on_surface(picks, values)


def _surface_click_session(dock, face_ref):  # pragma: no cover - GUI
    """BUG-1060: a pick session for Curve on Surface. While the panel is open every left click on the picked face
    is consumed (it never changes the selection) and appends that point's (u, v) fraction to the UV field, which
    re-runs the live preview. The callback goes when the panel closes."""
    import FoamGui  # noqa: PLC0415
    from pivy import coin  # noqa: PLC0415
    from PySide import QtCore  # noqa: PLC0415

    gui_doc = FoamGui.ActiveDocument
    view = gui_doc.ActiveView if gui_doc is not None else None
    if view is None or not hasattr(view, "addEventCallbackPivy"):
        return
    name, sub = face_ref
    obj = FoamApp.ActiveDocument.getObject(name)
    face = obj.Shape.getElement(sub)
    box = face.ParameterRange
    line = dock._foamcad_fields["uv"][0]

    def add(position):
        info = view.getObjectInfo(tuple(position))
        if not info or info.get("Object") != name or info.get("Component") != sub:
            return False
        u, v = p5.uv_fraction(face.Surface.parameter(FoamApp.Vector(info["x"], info["y"], info["z"])), box)

        def write():
            # BUG-2589: the click arrives inside Coin's event traversal; the field and the preview (scene
            # nodes) change on the next event-loop turn.
            try:
                old = line.text().strip()
                line.setText((old + "; " if old else "") + "%.4f, %.4f" % (u, v))
            except RuntimeError:  # the panel closed before this turn
                return
            if dock._foamcad_preview is not None:
                dock._foamcad_preview()

        from PySide6 import QtCore  # noqa: PLC0415

        QtCore.QTimer.singleShot(0, write)
        return True

    pressed = [False]

    def on_click(node):
        event = node.getEvent()
        if event.getButton() != coin.SoMouseButtonEvent.BUTTON1:
            return
        if event.getState() != coin.SoButtonEvent.DOWN:
            if pressed[0]:  # the release of a consumed click selects nothing either
                pressed[0] = False
                node.setHandled()
            return
        pressed[0] = add(event.getPosition().getValue())
        if pressed[0]:
            node.setHandled()

    kind = coin.SoMouseButtonEvent.getClassTypeId()
    callback = [(kind, view.addEventCallbackPivy(kind, on_click))]

    def finish():
        if callback[0] is not None:
            try:
                view.removeEventCallbackPivy(*callback[0])
            except Exception:  # noqa: BLE001 - the view closed first
                pass
            callback[0] = None

    def on_close(_watched, event):
        if event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide):
            finish()
        return False

    dock._foamcad_surface_click = add
    dock._foamcad_surface_click_finish = _event_filter(on_close, dock)
    dock.installEventFilter(dock._foamcad_surface_click_finish)


class CurveMeshSection(_SurfaceTool):
    operation_id = "CAD.CURVE.MESH_SECTION"
    menu_text = "Mesh Section"
    tool_tip = "Section curves of a mesh or body at stations along an axis"
    icon_key = "sectionmode"
    pick_hint = "pick the mesh or body to cut"

    def _defaults(self, picks, axis):  # pragma: no cover - GUI
        """PLAN-021 A4-19: stations inside the picked mesh or body, not a fixed 10, 20, 30 that may miss it."""
        obj = FoamApp.ActiveDocument.getObject(picks[0][0]) if picks else None
        data = getattr(obj, "Mesh", None) or getattr(obj, "Shape", None)
        box = getattr(data, "BoundBox", None)
        if box is None or not box.isValid():
            return "10, 20, 30"
        low, high = {"X": (box.XMin, box.XMax), "Y": (box.YMin, box.YMax), "Z": (box.ZMin, box.ZMax)}[axis]
        return ", ".join("%g" % s for s in sp.default_stations(low, high))

    def opened(self, dock, picks):  # pragma: no cover - GUI
        combo, text = dock._foamcad_fields["axis"][0], dock._foamcad_fields["stations"][0]
        combo.currentIndexChanged.connect(lambda *_a: text.setText(self._defaults(picks, combo.currentText())))

    def fields(self, picks):
        return (OptionField("axis", "Axis", "choice", "X", sp.AXES, help="The section planes are normal to this axis",
                            remember=False),
                OptionField("stations", "Stations (mm)", "text", self._defaults(picks, "X"),
                            help="Positions along the axis, separated by commas"),
                OptionField("smooth", "Smooth", "bool", False,
                            help="Fit a spline through each section instead of keeping the polyline"))

    def payload(self, picks, values):
        return p5.mesh_section(picks, values)


class SurfaceSweep2(_SurfaceTool):
    operation_id = "CAD.SURFACE.SWEEP2"
    menu_text = "Two-Rail Sweep"
    tool_tip = "A profile swept between two rails, scaled so its ends stay on both"
    icon_key = "sweep2"
    pick_hint = "pick the profile, then rail 1, then rail 2"
    roles = (("profile", "Profile", ("Edge", "Body"), 1), ("rail1", "Rail 1", ("Edge", "Body"), 1),
             ("rail2", "Rail 2", ("Edge", "Body"), 1))
    prompt = "Pick the profile and the two rails."
    instructions = ("The profile must start on rail 1 and end on rail 2. The surface is refused when it leaves a "
                    "rail by more than the tolerance; the measured deviation is reported.")

    def fields(self, picks):
        return (OptionField("stations", "Stations", "int", 33, minimum=3, maximum=200,
                            help="Profiles placed along the rails"),
                OptionField("tolerance", "Rail tolerance", default=0.05, minimum=1e-6,
                            help="Largest distance the surface may leave a rail"))

    def payload(self, picks, values):
        return p5.sweep2(picks, values)


class SurfaceFromCurves(_SurfaceTool):
    @property
    def operation_id(self):
        """Not one op: Auto picks CAD.LOFT / SWEEP / SURFACE.SWEEP2 / FILL / NETWORK (see ``from_curves``)."""
        return "CAD.LOFT"

    menu_text = "Surface from Curves"
    tool_tip = "Pick curves; the build (Loft, Sweep, Two-rail sweep, Fill or Network) is chosen for you"
    icon_key = "fromcurves"
    pick_hint = "pick the curves"
    pick_kinds = ("Edge",)
    required_selection = 2
    selection_hint = "the curves, then Enter"
    prompt = "Pick the curves; Auto chooses how the surface is built."
    instructions = ("Auto reads how the curves meet: closed curves loft; a profile touching two curves is a "
                    "two-rail sweep; a ring of curves is a network; separate open curves loft. Set Build to "
                    "override.")

    def facts(self, picks):  # pragma: no cover - GUI
        out = []
        for ref in sp.refs(picks, ("Edge",)):
            shape = _shape(ref)
            edge = shape.Edges[0]
            out.append({"ref": ref, "closed": bool(edge.isClosed()) or len(shape.Edges) > 1 and bool(shape.isClosed()),
                        "ends": _ends(shape)})
        return out

    def fields(self, picks):  # pragma: no cover - GUI
        why = ""
        try:
            mode, why = p5.detect_mode(self.facts(picks))
            why = "%s: %s" % (mode, why)
        except ValueError as exc:
            why = kernel_words(exc)
        return (OptionField("build", "Build", "choice", p5.BUILD_MODES[0], p5.BUILD_MODES),
                OptionField("detected", "Detected", "text", why, help="What Auto chose, and why (information only)"),
                OptionField("ruled", "Ruled", "bool", False, group="Loft", help="Straight between sections"),
                OptionField("stations", "Stations", "int", 33, minimum=3, maximum=200, group="Two-rail sweep"),
                OptionField("tolerance", "Rail tolerance", default=0.05, minimum=1e-6, group="Two-rail sweep"),
                # BUG-3376: the Network build's boundary fill (CAD.SURFACE.NETWORK fill_type)
                OptionField("fill_type", "Fill type", "choice", "Stretch", sp.NETWORK_FILL_TYPES, group="Network",
                            help="How a Network build fills its boundary curves"),
                # BUG-3491: CAD.SURFACE.NETWORK max_degree, read by the Constrained fill only
                OptionField("max_degree", "Max degree (Constrained)", "int", 8, minimum=2, maximum=25,
                            group="Network", help="Fill type Constrained: the largest degree of the boundary fill"))

    def payload(self, picks, values):  # pragma: no cover - GUI
        return p5.from_curves(picks, values, self.facts(picks))[1]

    def Activated(self):  # pragma: no cover - GUI
        import FoamGui  # noqa: PLC0415

        picks = _picks()
        if not picks:
            if not _arm_tool(self):  # PLAN-021 A4-02: arm and wait for the curves rather than refuse
                user_error("[FoamCAD] %s: %s\n" % (tr(self.menu_text), tr(self.pick_hint)))
            return None
        if refuse_without_geometry(self.menu_text, FoamGui.Selection.getSelection()):
            return None
        try:
            fields = tuple(self.fields(picks))
            facts = self.facts(picks)
        except ValueError as exc:
            user_error("[FoamCAD] %s: %s\n" % (tr(self.menu_text), exc))
            return None

        def request(values):
            op, payload, _mode = p5.from_curves(picks, dict(values), facts)
            return op, payload

        def apply(values):
            op, payload = request(values)
            return invoke_then(op, self.committed, **payload)  # Receipt rule: a refusal reaches the panel

        def check(values):
            op, payload = request(values)
            return preview(op, **payload)

        dock = show_options(self.__class__.__name__, self.menu_text, fields, apply, preview=check,
                            instructions=tr(self.instructions),
                            prompt=tr(self.prompt))
        return dock


class SurfaceTolerance(_SurfaceTool):
    operation_id = "CAD.SURFACE.TOLERANCE"
    menu_text = "Edge Tolerances"
    tool_tip = ("Report the tolerance stored on every edge of a body or face and the measured gaps: the worst "
                "edges, open seams between free edges and histograms")
    icon_key = "edgetolerance"  # M7 D-B044-5: its own icon
    pick_hint = "pick the body or face to report"
    read_only = True
    prompt = "Read only: lists the edge tolerances of the picked surface."
    instructions = ("Read only. Run Prep > Heal (unchanged) to tighten a sewn surface, then report again to see "
                    "the difference.")

    def fields(self, picks):
        return (OptionField("limit", "Limit", default=0.01, minimum=1e-9,
                            help="Edges with a tolerance above this are counted as over the limit"),
                OptionField("worst", "Worst edges listed", "int", 10, minimum=1, maximum=500))

    def payload(self, picks, values):
        return p5.tolerance(picks, values)


COMMANDS = {
    "FoamCAD_SurfaceTolerance": SurfaceTolerance,
    "FoamCAD_CurveOffset": CurveOffset,
    "FoamCAD_CurveTrim": CurveTrim,
    "FoamCAD_CurveOnSurface": CurveOnSurface,
    "FoamCAD_CurveMeshSection": CurveMeshSection,
    "FoamCAD_SurfaceSweep2": SurfaceSweep2,
    "FoamCAD_SurfaceFromCurves": SurfaceFromCurves,
}
