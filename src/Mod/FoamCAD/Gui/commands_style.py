# SPDX-License-Identifier: LGPL-2.1-or-later
"""SK-7 / SF-1 / SF-2: the 3D Sketch, Edit 3D Sketch and Style Spline tools (Surface tab, Curves group).

Each tool is one options panel over one facade op (``CAD.SKETCH3D.CREATE`` / ``CAD.SKETCH3D.EDIT`` /
``CAD.CURVE.STYLE``): live preview through the op's dry run, Esc cancels, Done is one undo step. The
panels' values become op parameters in ``sketch3d_session`` and ``style_session``; the canvas parts
(click-to-place with snapping; the CV polygon with tangent and curvature handles and a live comb) are
the sessions there.
"""

from __future__ import annotations

import FoamApp
import FoamGui

try:
    from .commands_surface import _PoleTool, _SurfaceTool, _toggle
    from .options_host import OptionField
    from . import pole_editor as pe
    from . import sketch3d_session as s3
    from . import style_session as ss
    from . import surface_params as sp
except ImportError:  # pragma: no cover - FoamCAD flat import path
    from commands_surface import _PoleTool, _SurfaceTool, _toggle  # type: ignore
    from options_host import OptionField  # type: ignore
    import pole_editor as pe  # type: ignore
    import sketch3d_session as s3  # type: ignore
    import style_session as ss  # type: ignore
    import surface_params as sp  # type: ignore


# ---------------------------------------------------------------- 3D sketch


class _Sketch3DTool(_SurfaceTool):
    """Shared panel part: kind / closed / points, plus the click-to-place session."""

    needs_picks = False
    _session = None
    #: M7 D-B038-1 / D-B041-3: the facade has no preview for 3D sketches; the session draws the points itself
    facade_preview = False
    #: The panel field a click writes to; "points" appends, "to" replaces, None: a click places no point.
    click_field = "points"

    def element_fields(self):
        return (OptionField("kind", "Kind", "choice", "Polyline", tuple(s3.KIND_LABELS),
                            help="Line: 2 points. Polyline: straight segments. Spline: smooth through the "
                                 "points. Point: one point"),
                OptionField("closed", "Closed", "bool", False, help="Join the last point back to the first"),
                OptionField("points", "Points", "text", "",
                            help="x, y, z in mm; ';' between points. Snaps: Obj.VertexN, Obj.EdgeN@t, "
                                 "Obj.FaceN@x, y, z, plane:Name@x, y, z. Clicks in the view add them."))

    def place_fields(self):
        return (OptionField("place", "Click to place", "bool", True,
                            help="A click in the view adds the point under the cursor, snapped to a model "
                                 "vertex, edge, face or datum plane; a drag still rotates the view"),
                OptionField("click_plane", "Click plane", "choice", "Work plane", tuple(s3.PLANE_LABELS),
                            help="Where a click that snaps to nothing lands: the Draft work plane, the plane "
                                 "facing the view, or a global plane", remember=False))

    def positions(self, text):
        """The 3D positions the points text resolves to now (those that do not parse are skipped)."""
        from foamcad.cad import sketch3d as k  # noqa: PLC0415

        out = []
        for entry in [p for p in str(text).split(";") if p.strip()]:
            try:
                doc = FoamApp.ActiveDocument
                p = k.resolve_point(doc, k.freeze_point(doc, k.parse_point(s3.parse_point_text(entry)))[0])
            except Exception:  # noqa: BLE001 - the panel's preview reports what is wrong
                continue
            out.append((p.x, p.y, p.z))
        return out

    def live(self):
        session = self._session
        return session if session is not None and session.filter is not None else None

    def start_session(self, dock):  # pragma: no cover - GUI
        fields = dock._foamcad_fields
        try:
            view = FoamGui.activeDocument().activeView()
        except Exception as exc:  # noqa: BLE001 - the typed fields still work
            FoamApp.Console.PrintWarning(f"[FoamCAD] {self.menu_text}: no canvas ({exc})\n")
            return

        def clicked(text):
            field = fields[self.click_field][0]
            old = field.text().strip()
            field.setText(text if self.click_field != "points" or not old else f"{old}; {text}")
            dock._foamcad_note_edit(self.click_field)
            show()
            dock._foamcad_request_preview()

        def say(text):
            from .options_host import report_status  # noqa: PLC0415

            # C2-host: a refused placement is explained beside the form; any other text is plain status
            report_status(dock, text, invalid="cannot place" in text)

        session = s3.Sketch3DSession(view, clicked, status=say)
        self._session = pe.attach(dock, session)
        session.dock = dock
        dock._foamcad_places_clicks = lambda: session.filter is not None and fields["place"][0].isChecked()

        def show(*_args):
            field = self.click_field
            session.set_points(self.positions(fields[field][0].text()) if field else [])
            session.show(bool(field) and fields["place"][0].isChecked())

        for name in ("points", "to", "action"):  # BUG-4838: whichever of them the action shows
            if name in fields:
                widget = fields[name][0]
                (widget.currentIndexChanged if name == "action" else widget.textEdited).connect(show)
        fields["place"][0].toggled.connect(show)

        def plane(label):
            session.plane = s3.PLANE_LABELS[label]

        fields["click_plane"][0].currentIndexChanged.connect(  # BUG-2459: the value, not the drawn text
            lambda *_: plane(fields["click_plane"][0].currentText()))
        plane(fields["click_plane"][0].currentText())
        show()


class Sketch3D(_Sketch3DTool):
    operation_id = "CAD.SKETCH3D.CREATE"
    menu_text = "3D Sketch"
    tool_tip = ("Free 3D lines, polylines, splines and points, snapped to model vertices, edges, faces and "
                "datum planes; usable as a sweep path or a boundary curve")
    icon_key = "sketch3d"
    instructions = ("Click in the view to add points (they snap to vertices, edges, faces and datum planes), "
                    "or type them. Done makes the 3D sketch; Esc cancels.")

    def fields(self, picks):
        return (OptionField("name", "Name", "text", "Sketch3D"),) + self.element_fields() + self.place_fields()

    def payload(self, picks, values):
        return s3.create_payload(values)

    def opened(self, dock, picks):  # pragma: no cover - GUI
        self.start_session(dock)


class Sketch3DEdit(_Sketch3DTool):
    operation_id = "CAD.SKETCH3D.EDIT"
    menu_text = "Edit 3D Sketch"
    tool_tip = ("Add an element to a 3D sketch, move one of its points, delete an element, or add/remove a "
                "solved constraint (coincident, fix, length, axis, parallel, perpendicular, angle)")
    icon_key = "sketch3d"
    pick_hint = "select a 3D sketch"
    needs_picks = True
    instructions = ("Pick the 3D sketch and choose the action. Pick a point, an element or (for a constraint) "
                    "two points or segments in the view, or type their numbers; then click or type the new point.")

    def fields(self, picks):
        self._session = None
        return ((OptionField("action", "Action", "choice", "Add element", tuple(s3.EDIT_LABELS)),)
                + self.element_fields()
                + (OptionField("element", "Element", "int", 1, minimum=1, maximum=1000,
                                help="1-based element number, or pick the element in the view"),
                   OptionField("point", "Point", "int", 1, minimum=1, maximum=1000,
                               help="1-based point number within the element, or pick the point in the view"),
                   OptionField("to", "To", "text", "", help="The new position: x, y, z or a snap"),
                   OptionField("constraint", "Constraint", "choice", "Length", tuple(s3.CONSTRAINT_LABELS),
                               help="Points (coincident, fix) or straight segments (the rest) as element.n"),
                   OptionField("first", "First", "text", "1.1",
                               help="element.n: point n (coincident, fix) or segment n; or pick it in the view"),
                   OptionField("second", "Second", "text", "1.2",
                               help="element.n of the other point/segment; the next pick in the view fills it"),
                   OptionField("value", "Value", "number", 10.0, minimum=0.0, maximum=1e6,
                               help="Length in mm, or the angle in degrees"),
                   OptionField("axis", "Axis", "choice", "x", ("x", "y", "z"), remember=False),
                   OptionField("number", "Constraint no.", "int", 1, minimum=1, maximum=1000,
                               help="1-based constraint number to remove"))
                + self.place_fields())

    def payload(self, picks, values):
        return s3.edit_payload(picks[0][0], values)

    def opened(self, dock, picks):  # pragma: no cover - GUI
        every = tuple(n for names in s3.EDIT_FIELDS.values() for n in names)
        _toggle(dock, "action", lambda label: (s3.EDIT_FIELDS[s3.EDIT_LABELS[label]], every))
        action = dock._foamcad_fields["action"][0]

        def retarget(*_args):  # BUG-4861: the other actions' picks are no points; BUG-2459: the value
            self.click_field = {"add": "points", "move_point": "to"}.get(s3.EDIT_LABELS[action.currentText()])

        action.currentIndexChanged.connect(retarget)
        retarget()  # BUG-4838: the command outlives its panel, which opens on its own action
        self.start_session(dock)
        if picks:
            _SketchPicks(dock, picks[0][0]).attach()


class _SketchPicks:  # pragma: no cover - GUI
    """PLAN-021 A4-18: a pick on the edited 3D sketch fills the numbers the panel used to need typed.

    Move point / Delete element: a picked vertex or edge gives the element (and the point).
    Add constraint: a pick fills First, the next Second (points for coincident / fix, segments otherwise).
    The click that picks the point to move is not also its destination: its own "To" text is cleared.
    """

    def __init__(self, dock, target):
        self.dock, self.target, self.second = dock, target, False

    def attach(self):
        FoamGui.Selection.addObserver(self)
        self.dock.destroyed.connect(lambda *_: self.detach())

    def detach(self):
        try:
            FoamGui.Selection.removeObserver(self)
        except Exception:  # noqa: BLE001 - the application may be closing
            pass

    def _elements(self):
        from foamcad.cad.sketch3d import solved_points  # noqa: PLC0415

        doc = FoamApp.ActiveDocument
        return solved_points(doc, doc.getObject(self.target))

    def addSelection(self, _doc, obj, sub, point=None):  # noqa: N802 - FoamCAD API
        # a pick on the edited sketch, or a click that places a point, is no new target: the form opened again on it
        # and dropped the numbers just picked
        session = getattr(self.dock, "_foamcad_pole_session", None)
        self.dock._foamcad_own_target = obj == self.target or bool(session is not None and session.enabled)
        if obj != self.target or not sub.startswith(("Vertex", "Edge")):
            return
        try:
            fields = self.dock._foamcad_fields
            action = s3.EDIT_LABELS[fields["action"][0].currentText()]
            sketch = FoamApp.ActiveDocument.getObject(obj)
            if sub.startswith("Vertex"):
                from foamcad.cad.partdesign import container_frame  # noqa: PLC0415

                p = container_frame(sketch).multVec(sketch.Shape.getElement(sub).Point)
                at = (p.x, p.y, p.z)
            elif point is not None:
                at = tuple(point)
            else:
                return
            elements = self._elements()
        except Exception:  # noqa: BLE001 - the dock retired or the sketch does not resolve; typing still works
            return
        if action in ("move_point", "delete"):
            ref = s3.nearest_point_ref(elements, at)
            if ref is None:
                return
            element, n = ref.split(".")
            fields["element"][0].setValue(int(element))
            if action == "move_point":
                fields["point"][0].setValue(int(n))
                to = fields["to"][0]
                own = "%s.%s" % (obj, sub)
                from PySide import QtCore  # noqa: PLC0415

                # after the click-to-place session has written this same click as the destination
                QtCore.QTimer.singleShot(0, lambda: to.text().strip() == own and to.clear())
        elif action == "constrain":
            kind = s3.CONSTRAINT_LABELS[fields["constraint"][0].currentText()][0]
            ref = (s3.nearest_point_ref if kind in ("coincident", "fix") else s3.nearest_segment_ref)(elements, at)
            if ref is None:
                return
            fields["second" if self.second else "first"][0].setText(ref)
            self.second = not self.second and s3.CONSTRAINT_LABELS[fields["constraint"][0].currentText()][1]


# ------------------------------------------------------------- style spline


def _mmf(value):
    return float(sp.mm(value).value)


class StyleSpline(_PoleTool):
    operation_id = "CAD.CURVE.STYLE"
    menu_text = "Style Spline"
    tool_tip = ("Shape a spline by its control polygon with tangent and curvature handles at the ends, change "
                "its degree, and match an end to an edge (G0/G1/G2), with a curvature comb")
    icon_key = "stylespline"
    pick_hint = "select a spline made with Spline (poles)"
    session_class = ss.StyleSession
    prompt = "Drag a pole, or choose an Action and set its values."  # M7 D-B042-4: the instructions are the tip
    instructions = ("Drag a pole (Shift-click adds poles). Drag mode Tangent moves pole 2 or the last-but-one "
                    "along the end tangent; Curvature moves pole 3 or the last-but-two along the end's normal. "
                    "The comb shows curvature live. Done is one undo step.")

    def fields(self, picks):
        self._session, self._target = None, picks[0][0]
        obj = FoamApp.ActiveDocument.getObject(picks[0][0])
        degree = int(getattr(obj, "Degree", 3) or 3)
        ends = ("none", "G0", "G1", "G2")
        return (OptionField("action", "Action", "choice", "Move poles", tuple(ss.STYLE_LABELS)),
                OptionField("mode", "Drag", "choice", ss.DRAG_MODES[0], ss.DRAG_MODES,
                            help="How a drag in the view moves the picked poles"),
                OptionField("poles", "Poles", "text", "1", help="1-based pole numbers, e.g. 2, 3"),
                OptionField("dx", "Move X", axis="X"), OptionField("dy", "Move Y", axis="Y"),
                OptionField("dz", "Move Z", axis="Z"),
                OptionField("preserve_start", "Keep start", "choice", "none", ends,
                            help="Continuity the start must keep with its neighbour"),
                OptionField("preserve_end", "Keep end", "choice", "none", ends),
                OptionField("end", "End", "choice", "start", ("start", "end"), remember=False),
                OptionField("tangent_length", "Tangent length", default=0.0, minimum=0.0,
                            help="Distance of pole 2 from the end (mm); 0 keeps it"),
                OptionField("tangent_dir", "Tangent direction", "text", "",
                            help="x, y, z; blank keeps the direction"),
                OptionField("curvature", "End curvature", "number", 0.0, minimum=0.0,
                            help="1/mm at the end; 0 makes it straight"),
                OptionField("normal", "Curve towards", "text", "",
                            help="x, y, z, the side the end curves to (needed when it is straight now)"),
                OptionField("degree", "Degree", "int", min(25, degree + 1), minimum=1, maximum=25),
                OptionField("tolerance", "Tolerance", default=0.01, minimum=1e-6,
                            help="Largest shape change allowed when lowering the degree"),
                OptionField("hold", "Keep at ends", "choice", "G1", ("G0", "G1", "G2"),
                            help="Lowering the degree keeps the end points (G0), also the end tangents (G1) "
                                 "or also the end curvatures (G2) exactly"),
                OptionField("edge", "Match edge", "text", "", help="Obj.EdgeN; Ctrl-click an edge to fill it in"),
                OptionField("edge_end", "Edge end", "choice", ss.EDGE_ENDS[0], ss.EDGE_ENDS, remember=False),
                OptionField("continuity", "Continuity", "choice", "G1", ("G0", "G1", "G2")),
                OptionField("tension_length", "Handle length", default=0.0, minimum=0.0,
                            help="Pole 2's distance from the end (mm); 0 keeps the current"),
                OptionField("linked", "Keep linked", "bool", False,
                            help="Re-match this end whenever the edge changes (Unlink end stops it)"),
                OptionField("comb", "Curvature comb", "bool", True),
                OptionField("comb_scale", "Comb scale", "number", 0.0, minimum=0.0,
                            help="Tooth length per 1/mm of curvature; 0 is automatic"),
                OptionField("comb_samples", "Comb teeth", "int", 40, minimum=5, maximum=400))

    def base(self):  # pragma: no cover - GUI
        return pe.curve_base(FoamApp.ActiveDocument.getObject(self._target).Shape.Edges[0]), {}

    def spline_data(self):  # pragma: no cover - GUI
        """(degree, knots, multiplicities) of the target as it is now, for the live comb."""
        edge = FoamApp.ActiveDocument.getObject(self._target).Shape.Edges[0]
        curve = edge.Curve if edge.Curve.TypeId == "Part::GeomBSplineCurve" else edge.toNurbs().Edges[0].Curve
        return curve.Degree, curve.getKnots(), curve.getMultiplicities()

    def values_for_payload(self, values):
        out = dict(values)
        for name in ("tangent_length", "tension_length", "tolerance"):
            if name in out:
                out[name] = _mmf(out[name])
        return out

    def payload(self, picks, values):
        move = ss.STYLE_LABELS[values["action"]] == "move_poles"
        return ss.style_payload(self._target or picks[0][0], self.values_for_payload(values),
                                self.moves(values, move))

    def previewed(self, result):  # pragma: no cover - GUI
        session = self.live()
        if session is None:
            return
        for artifact in getattr(result, "artifacts", ()):
            if artifact.kind == "style_spline":
                session.set_preview_comb((artifact.payload.get("comb") or {}).get("samples"),
                                         artifact.payload.get("polygon"))

    def opened(self, dock, picks):  # pragma: no cover - GUI
        every = tuple(n for names in ss.STYLE_FIELDS.values() for n in names)
        _toggle(dock, "action", lambda label: (ss.STYLE_FIELDS[ss.STYLE_LABELS[label]], every))
        super().opened(dock, picks)
        session = self.live()
        if session is None:
            return
        fields = dock._foamcad_fields
        session.configure(*self.spline_data())

        def comb():
            session.set_comb(fields["comb"][0].isChecked(), fields["comb_scale"][0].value())

        fields["comb"][0].toggled.connect(lambda _on: comb())
        fields["comb_scale"][0].valueChanged.connect(lambda _v: comb())
        comb()

    def rebase(self):  # pragma: no cover - GUI
        super().rebase()
        session = self.live()
        if session is not None:
            session.configure(*self.spline_data())


COMMANDS = {
    "FoamCAD_Sketch3D": Sketch3D,
    "FoamCAD_Sketch3DEdit": Sketch3DEdit,
    "FoamCAD_StyleSpline": StyleSpline,
}
