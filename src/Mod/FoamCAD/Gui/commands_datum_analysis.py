# SPDX-License-Identifier: LGPL-2.1-or-later
"""FT-15/17/18: reference datums, part compare and draft/undercut analysis in the GUI.

Datum and curve tools are `_SurfaceTool` panels (picks + one options panel -> one facade op, live
preview, Esc cancels, Done commits one undo step). The two analyses are read only: their panel runs
the op live, paints the result on the body (`analysis_overlay`) and keeps the colours on Done;
Cancel removes them. Nothing here edits a shape: every mutation is a facade op.
"""

from __future__ import annotations

import FoamApp
import FoamGui

try:
    from .commands import _FoamCADCommand, _arm_tool, invoke, refuse_without_geometry, show_result_in_inspect
    from .commands_surface import _SurfaceTool, _picks
    from .options_host import OptionField, show_options, _event_filter
    from .statusbar import user_error
    from . import analysis_overlay as overlay
    from . import follow_model
    from . import result_text
    from . import surface_params as sp
except ImportError:  # pragma: no cover - FoamCAD flat import path
    from commands import _FoamCADCommand, _arm_tool, invoke, refuse_without_geometry, show_result_in_inspect  # type: ignore
    from commands_surface import _SurfaceTool, _picks  # type: ignore
    from options_host import OptionField, show_options, _event_filter  # type: ignore
    from statusbar import user_error  # type: ignore
    import result_text  # type: ignore
    import analysis_overlay as overlay  # type: ignore
    import follow_model  # type: ignore
    import surface_params as sp  # type: ignore

from foamcad.cad.number_text import read_list
from foamcad.facade import Quantity
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]


def _deg(value):
    return Quantity(float(value), "deg")  # BUG-2427: float() of a Quantity is degrees, a rad entry included


def parse_points(text):
    """[[x, y, z], ...] from typed points: 'x y z' or 'x,y,z', one per line or separated by ';'."""
    rows = []
    for chunk in str(text or "").replace(";", "\n").splitlines():
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            point = read_list(chunk, 3)
        except ValueError:
            raise ValueError(tr("typed point %r is not three numbers") % chunk) from None
        if len(point) != 3:
            raise ValueError(tr("every typed point is three numbers (x y z); got %r") % chunk)
        rows.append(point)
    return rows


def _pick_refs(picks):
    """'Obj' / 'Obj.SubN' for every pick, without repeats, in pick order."""
    out = []
    for name, sub, _point in picks:
        ref = name + ("." + sub if sub else "")
        if ref not in out:
            out.append(ref)
    return out


# ------------------------------------------------------------------- datums


class MeanPlane(_SurfaceTool):
    operation_id = "CAD.DATUM.MEAN_PLANE"
    menu_text = "Mean Plane"
    tool_tip = "A datum plane fitted by least squares to the picked faces, edges, vertices or bodies"
    icon_key = "dfplane"
    needs_picks = False
    prompt = "Pick faces, edges, vertices or bodies, or type points below."
    instructions = ("Pick faces, edges, vertices or bodies (or type points below). The plane passes through "
                    "the centroid with the direction of least spread as its normal; the report gives the "
                    "rms and worst distance of the points to it.")

    def fields(self, picks):
        return (OptionField("deflection", "Sampling deflection", default=0.1, minimum=1e-4, maximum=100.0,
                            help="Faces are tessellated and edges discretised to this before fitting"),
                OptionField("points", "Extra points (x y z; ...)", "text", "",
                            help="Typed points added to the fit, separated by ; or new lines"),
                OptionField("name", "Name", "text", "MeanPlane"))

    def payload(self, picks, values):
        refs, points = _pick_refs(picks), parse_points(values["points"])
        if not refs and not points:
            raise ValueError(tr("pick faces, edges, vertices or a body, or type points to fit"))
        out = {"deflection": sp.mm(values["deflection"]), "name": str(values["name"]).strip() or "MeanPlane"}
        if refs:
            out["references"] = refs
        if points:
            out["points"] = [[Quantity(c, "mm") for c in row] for row in points]
        return out


class BBoxDatums(_SurfaceTool):
    operation_id = "CAD.DATUM.BBOX"
    menu_text = "Bounding Box Datums"
    tool_tip = "Datum planes and points on the world bounding box of the picked bodies"
    icon_key = "clipplanes"
    pick_hint = "select one or more bodies"
    prompt = "Choose which planes of the bounding box to create."
    instructions = ("The box is axis-aligned in the world frame. Face planes face outward; mid-planes cut "
                    "the box in half. The datums do not follow the bodies if they move later.")

    def fields(self, picks):
        from foamcad.cad import datum_analysis as da  # noqa: PLC0415

        return (OptionField("planes", "Planes", "choice", "faces", da.BBOX_PLANES,
                            help="faces: the six box faces; mid: the three mid-planes"),
                OptionField("points", "Points", "choice", "centre", da.BBOX_POINTS,
                            help="corners: the eight box corners; centre: the box centre"),
                OptionField("tight", "Tight box", "bool", True,
                            help="Off uses the guaranteed-enclosing box, which can be larger on curved bodies"),
                OptionField("name", "Name prefix", "text", "BBox"))

    def payload(self, picks, values):
        names = []
        for name, _sub, _point in picks:
            if name not in names:
                names.append(name)
        if not names:
            raise ValueError(tr("select one or more bodies"))
        return {"targets": names, "planes": str(values["planes"]), "points": str(values["points"]),
                "tight": bool(values["tight"]), "name": str(values["name"]).strip() or "BBox"}


class CompositeCurve(_SurfaceTool):
    operation_id = "CAD.CURVE.COMPOSITE"
    menu_text = "Composite Curve"
    tool_tip = "Join the picked edges and curves end to end into one wire"
    icon_key = "curveedit"
    pick_hint = "select the edges or curve objects to join"
    prompt = "Pick the edges to chain into one curve."
    instructions = ("Edges are ordered and flipped to chain; ends closer than the tolerance count as joined. "
                    "Edges that do not connect are refused with the gap. The result is a static wire.")

    def fields(self, picks):
        return (OptionField("tolerance", "Join tolerance", default=0.001, minimum=1e-6, maximum=100.0),
                OptionField("name", "Name", "text", "CompositeCurve"))

    def payload(self, picks, values):
        found = sp.refs(picks, ("Edge",))
        if not found:
            raise ValueError(tr("pick the edges or curve objects to join"))
        return {"sources": found, "tolerance": sp.mm(values["tolerance"]),
                "name": str(values["name"]).strip() or "CompositeCurve"}


class CurveFromFile(_SurfaceTool):
    operation_id = "CAD.CURVE.FROM_FILE"
    menu_text = "Curve from Points File"
    tool_tip = "A spline or polyline through the X Y Z points of a text file"
    icon_key = "importdxf"
    needs_picks = False
    prompt = "Choose the points file: one X Y Z point per line."
    instructions = ("One X Y Z point per line (comma, semicolon, tab or space; # comments and one header "
                    "line allowed). The points are copied into the curve, which stays editable.")

    def fields(self, picks):
        from foamcad.cad import datum_analysis as da  # noqa: PLC0415

        # M7 D-B038-2: a path field, so Browse... sits beside the box (it was a lone row under Done)
        return (OptionField("path", "Points file", "path", "", help="Path of the .txt / .csv / .xyz file",
                            path_mode="open", filters="Points (*.txt *.csv *.xyz *.asc *.pts);;All files (*)",
                            folder_key="points"),
                OptionField("kind", "Curve", "choice", "spline", da.CURVE_FILE_KINDS),
                OptionField("unit", "File unit", "choice", "mm", da.FILE_UNIT_NAMES),
                OptionField("closed", "Closed", "bool", False),
                OptionField("stride", "Keep every n-th point", "int", 1, minimum=1, maximum=10000,
                            group="Thin the file"),
                OptionField("name", "Name", "text", ""))

    def payload(self, picks, values):
        path = str(values["path"]).strip().strip('"')
        if not path:
            raise ValueError(tr("type or browse to the points file"))
        out = {"path": path, "kind": str(values["kind"]), "unit": str(values["unit"]),
               "closed": bool(values["closed"]), "stride": int(values["stride"])}
        if str(values["name"]).strip():
            out["name"] = str(values["name"]).strip()
        return out

    def opened(self, dock, picks):  # pragma: no cover - GUI
        from PySide import QtWidgets  # noqa: PLC0415

        dock._foamcad_browse_points = dock.findChild(QtWidgets.QToolButton, "FoamCADPathBrowse_path")


# --------------------------------------------------------- read-only analyses


class _OverlayTool(_FoamCADCommand):
    """A read-only op run live in a panel, painted on the body; Done keeps the colours, Cancel removes them."""

    channel = ""
    prompt = ""
    instructions = ""
    #: what an empty selection arms the tool for (`_arm_tool`); empty: the form opens on any selection
    pick_kinds = ()

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None

    # -- subclass hooks
    def fields(self, picks):
        raise NotImplementedError

    def payload(self, picks, values):
        raise NotImplementedError

    def paint(self, document, picks, payload):
        """Show the result in the viewport; return the legend text."""
        raise NotImplementedError

    def wired(self, dock, picks):
        """Hook for field wiring once the panel exists."""

    def summary(self, legend):
        """What the Inspect panel says above the result after Done."""
        return tr(self.tool_tip)

    def Activated(self):  # pragma: no cover - GUI
        from types import SimpleNamespace  # noqa: PLC0415

        document = FoamApp.ActiveDocument
        picks = _picks()
        if not picks and self.pick_kinds and _arm_tool(self):
            return None  # BUG-4235: armed, the next pick + Enter opens the form (it printed an error and ended)
        if picks and refuse_without_geometry(self.menu_text, FoamGui.Selection.getSelection()):
            return None
        try:
            fields = tuple(self.fields(picks))
        except ValueError as exc:
            user_error("[FoamCAD] %s: %s\n" % (tr(self.menu_text), exc))
            return None
        state = {"committed": False, "dock": None, "text": ""}

        def show_legend():
            dock = state["dock"]
            if dock is None:
                return
            try:
                dock._foamcad_analysis_legend.setText(state["text"])
            except (AttributeError, RuntimeError):  # the dock has retired
                pass

        def out_of_date():
            overlay.clear(document.Name, self.channel)
            state["text"] = follow_model.out_of_date_text()
            show_legend()

        def apply(values, keep, wanted=None):
            """*wanted*: the analysis runs again after a change of the model, and is still asked for (F-10-14)."""
            try:
                params = self.payload(picks, dict(values))
            except ValueError as exc:
                return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False,
                                       message=str(exc), artifacts=())
            names = [params[role] for role in ("target", "reference") if role in params]
            read = follow_model.state(document.Name, names)

            def done(result):   # 2D.2: on the GUI thread when the analysis ends in its worker
                if wanted is not None and not wanted():
                    return
                if not getattr(result, "succeeded", False):
                    if wanted is not None:
                        follow_model.out_of_date(self.menu_text)
                    overlay.clear(document.Name, self.channel)
                    return
                payload = next((a.payload for a in result.artifacts if a.kind == self.artifact_kind), None)
                if payload is None:
                    return
                state["text"] = self.paint(document, picks, payload)
                follow_model.follow(("analysis_overlay", document.Name, self.channel), self.menu_text, document.Name,
                                    names, out_of_date, lambda again: apply(values, False, again), read)
                from PySide import QtCore  # noqa: PLC0415

                QtCore.QTimer.singleShot(0, show_legend)
                if keep:
                    state["committed"] = True
                    show_result_in_inspect(self.menu_text, result, self.summary(state["text"]))

            return invoke(self.operation_id, then=done, **params)

        dock = show_options(self.__class__.__name__, self.menu_text, fields,
                            lambda values: apply(values, True), preview=lambda values: apply(values, False),
                            instructions=tr(self.instructions),
                            prompt=tr(self.prompt))
        if dock is None:
            return None
        from PySide import QtCore, QtWidgets  # noqa: PLC0415

        legend = QtWidgets.QLabel("", dock.widget())
        legend.setWordWrap(True)
        legend.setObjectName("FoamCAD%sLegend" % self.__class__.__name__)
        layout = dock.widget().layout()
        at = layout.indexOf(dock._foamcad_status)
        layout.insertWidget(at + 1 if at >= 0 else layout.count(), legend)
        dock._foamcad_analysis_legend = legend
        state["dock"] = dock
        self.wired(dock, picks)

        def remove_on_cancel(watched, event):
            if (event.type() in (QtCore.QEvent.Close, QtCore.QEvent.Hide) and not state["committed"]):
                overlay.clear(document.Name, self.channel)
            return False

        dock._foamcad_analysis_restore = _event_filter(remove_on_cancel, dock)
        dock.installEventFilter(dock._foamcad_analysis_restore)
        return dock


_PULL_CHOICES = ("+Z", "-Z", "+X", "-X", "+Y", "-Y", "Best axis", "Best direction", "Face normal", "Vector")


def _picked_face_normal(picks):  # pragma: no cover - GUI
    """Outward normal of the first picked planar face, or None."""
    document = FoamApp.ActiveDocument
    for name, sub, _point in picks:
        if not sub.startswith("Face"):
            continue
        try:
            face = document.getObject(name).Shape.getElement(sub)
            if type(face.Surface).__name__ != "Plane":
                continue
            u, v = face.Surface.parameter(face.CenterOfMass)
            n = face.normalAt(u, v)
            return [round(n.x, 9), round(n.y, 9), round(n.z, 9)]
        except Exception:  # noqa: BLE001 - not a usable face
            continue
    return None


class DraftAnalysis(_OverlayTool):
    operation_id = "CAD.ANALYZE.DRAFT"
    artifact_kind = "draft_analysis"
    channel = "draft"
    menu_text = "Draft Analysis"
    tool_tip = ("Colour each face by its draft angle against a pull direction, find undercuts and preview "
                "the parting line (analysis only)")
    icon_key = "draftanalysis"  # M7 D-B044-5: its own icon
    pick_kinds = ("Face", "Body")  # BUG-4235: a body, or a planar face whose normal is the pull
    prompt = "Pick a body, or a planar face to set the pull direction."
    instructions = ("Pick a body (or a planar face: its normal becomes the pull). Red faces are undercuts "
                    "(blocked by the part along their release direction), orange faces are crossed by the "
                    "parting plane, yellow have too little draft, green release along +pull, blue along "
                    "-pull. Magenta edges are the parting line. Done keeps the colours; Cancel removes them.")

    def summary(self, legend):
        """BUG-5164: the legend and the results stay readable after Done, with the way back to the normal look."""
        return legend + "\n" + tr("The colours stay until Draft Analysis is run again (Cancel there shows the normal look).")

    def Activated(self):  # pragma: no cover - GUI
        if FoamApp.ActiveDocument is not None:
            overlay.clear(FoamApp.ActiveDocument.Name, self.channel)  # BUG-5164: the colours an earlier Done kept
        return super().Activated()

    def fields(self, picks):
        if not picks:
            raise ValueError(tr("select the body to analyse (or one of its planar faces for the pull)"))
        normal = _picked_face_normal(picks)
        return (OptionField("pull", "Pull direction", "choice", "Face normal" if normal else "+Z", _PULL_CHOICES,
                            remember=False),
                OptionField("pull_x", "Pull X", "number", (normal or (0, 0, 1))[0], minimum=-1e3, maximum=1e3),
                OptionField("pull_y", "Pull Y", "number", (normal or (0, 0, 1))[1], minimum=-1e3, maximum=1e3),
                OptionField("pull_z", "Pull Z", "number", (normal or (0, 0, 1))[2], minimum=-1e3, maximum=1e3),
                OptionField("min_draft", "Minimum draft", "angle", 1.0, minimum=0.0, maximum=89.0),
                OptionField("target_draft", "Target draft", "angle", 3.0, minimum=0.0, maximum=89.0,
                            help="Faces between the minimum and this are marginal"),
                OptionField("undercuts", "Find undercuts", "bool", True,
                            help="Sweep every releasing face along its pull direction; an undercut "
                                 "face also names the side action (slide) that releases it"),
                OptionField("parting_line", "Parting line", "bool", True,
                            help="Draw the edges between top- and bottom-releasing faces"),
                OptionField("samples", "Samples per face side", "int", 4, minimum=1, maximum=16,
                            group="Accuracy"))

    def payload(self, picks, values):
        objects = []
        for name, _sub, _point in picks:
            if name not in objects:
                objects.append(name)
        if len(objects) != 1:
            raise ValueError(tr("select exactly one body"))
        choice = str(values["pull"])
        if choice == "Face normal":
            normal = _picked_face_normal(picks)
            if normal is None:
                raise ValueError(tr("pick a planar face for Face normal, or choose an axis"))
            pull = normal
        elif choice == "Vector":
            pull = [float(values["pull_x"]), float(values["pull_y"]), float(values["pull_z"])]
            if not any(pull):
                raise ValueError(tr("the pull vector is zero"))
        elif choice == "Best axis":
            pull = "auto"
        elif choice == "Best direction":
            pull = "best"  # BUG-962: searched over every direction, not only X, Y and Z
        else:
            pull = choice
        return {"target": objects[0], "pull_direction": pull, "min_draft": _deg(values["min_draft"]),
                "target_draft": _deg(values["target_draft"]), "undercuts": bool(values["undercuts"]),
                "parting_line": bool(values["parting_line"]), "samples": int(values["samples"])}

    def wired(self, dock, picks):  # pragma: no cover - GUI
        combo = dock._foamcad_fields["pull"][0]

        def update(*_):
            for name in ("pull_x", "pull_y", "pull_z"):
                dock._foamcad_show_field(name, combo.currentText() == "Vector")

        combo.currentIndexChanged.connect(update)
        update()

    def paint(self, document, picks, payload):  # pragma: no cover - GUI
        obj = document.getObject(payload["target"])
        shown = overlay.show_draft(document, obj, payload, parting=bool(payload["parting_edges"]))
        counts = payload["counts"]
        text = ("Draft vs pull %s: undercut %d (red), split %d (orange), insufficient %d (yellow), "
                "marginal %d, top %d (green), bottom %d (blue)"
                % (tuple(round(c, 3) for c in payload["pull"]), counts["undercut"], counts["split"],
                   counts["insufficient"], counts["marginal"], counts["ok_top"], counts["ok_bottom"]))
        if payload.get("pull_candidates"):
            text += "; best of X/Y/Z: " + ", ".join(
                "%s %d undercut" % (c["axis"], c["undercut_faces"]) for c in payload["pull_candidates"])
        sides = [s for s in payload.get("side_actions", ()) if s["release"]]
        if sides:
            text += "; side action " + ", ".join("%s %s" % (s["face"], s["release"]) for s in sides)
        if payload["parting_edges"]:
            text += "; parting line %.4g mm (magenta)" % payload["parting_length_mm"]
        elif payload.get("parting_check"):
            text += "; no parting line"
        text += "; minimum draft %g°, target %g°" % (payload["min_draft_deg"], payload["target_draft_deg"])
        if not shown.empty:
            return text
        return text + " (%s)" % _not_painted(obj)


def _not_painted(obj):  # pragma: no cover - GUI
    """M7 D-B044-6: why the colours are not seen, and what to pick instead. A hidden body (a Cut's base, a feature
    inside a Body) was analysed: name the shown body that uses it."""
    if getattr(getattr(obj, "ViewObject", None), "Visibility", True):
        return "the body has no face display to paint"
    seen, users = set(), list(getattr(obj, "InList", ()))
    while users:
        user = users.pop(0)
        if user.Name in seen:
            continue
        seen.add(user.Name)
        if getattr(getattr(user, "ViewObject", None), "Visibility", False) and hasattr(user, "Shape"):
            return "%s is hidden, so nothing is coloured; select the shown body %s instead" % (obj.Label, user.Label)
        users.extend(getattr(user, "InList", ()))
    return "%s is hidden, so nothing is coloured; show it or select a shown body" % obj.Label


class CompareBodies(_OverlayTool):
    operation_id = "CAD.COMPARE.BODIES"
    artifact_kind = "part_comparison"
    channel = "compare"
    menu_text = "Compare Bodies"
    tool_tip = "Volume and face differences between a new body and a reference body, coloured in the viewport"
    icon_key = "comparerev"
    prompt = "Pick the new body first, then the reference body."
    instructions = ("Pick the new body first, then the reference (old) body. Green faces exist only in the "
                    "new body, red faces only in the reference, amber faces are partly different. Done "
                    "keeps the colours; Cancel removes them.")

    #: PLAN-021 A4-03: labelled, re-pickable slots; the form opens on any selection.
    roles = (("new", "New body", ("Body", "Face", "Edge", "Vertex"), 1),
             ("reference", "Reference body", ("Body", "Face", "Edge", "Vertex"), 1))

    def fields(self, picks):
        names = [(n, "", None) for n in dict.fromkeys(p[0] for p in picks)]  # a sub-pick names its body
        assigned = sp.assign_roles(self.roles, names)
        return tuple(OptionField(name, label, "pick", assigned[name][0] if assigned[name] else "",
                                 kinds=kinds, limit=limit) for name, label, kinds, limit in self.roles) + (
            OptionField("tolerance", "Tolerance", default=0.001, minimum=1e-6, maximum=100.0,
                        help="A sampled point this close to the other body counts as unchanged"),
            OptionField("samples", "Samples per face side", "int", 4, minimum=1, maximum=16))

    def payload(self, picks, values):
        names = [str(values.get(role) or "").partition(".")[0] for role in ("new", "reference")]
        if not all(names) or names[0] == names[1]:
            raise ValueError(tr("pick the new body, then the reference body"))
        return {"target": names[0], "reference": names[1], "tolerance": sp.mm(values["tolerance"]),
                "samples": int(values["samples"])}

    def paint(self, document, picks, payload):  # pragma: no cover - GUI
        reference = document.getObject(payload["reference"])
        overlay.show_compare(document, document.getObject(payload["target"]), reference, payload)
        if payload["identical"]:
            return "The bodies are identical within %s." % result_text.identical_within(payload["tolerance_mm"])
        hidden = not getattr(getattr(reference, "ViewObject", None), "Visibility", True)
        return ("Added %s (green), removed %s (red), common %s; target faces %s, "
                "reference faces %s%s" % (*result_text.comparison_volumes(payload["volume"]),
                                          payload["status_counts"]["target"], payload["status_counts"]["reference"],
                                          "; the red faces are on %s, which is hidden (Space shows it)"
                                          % reference.Label if hidden else ""))


# ---------------------------------------------------------------- relations (BUG-2498)

_RELATION_FIELDS = {"concentric": (), "equal": ("sizes",), "symmetric": ("plane",),
                    "tangent": ("end", "direction")}
_ALONG = "along the second pick"


class FeatureRelation(_SurfaceTool):
    """CAD.RELATION.CREATE: a lasting concentric / equal / symmetric / tangent relation between features."""

    operation_id = "CAD.RELATION.CREATE"
    menu_text = "Relation"
    tool_tip = "Keep two features concentric, two sizes equal, a feature symmetric, or a path end tangent"
    icon_key = "frelation"
    needs_picks = False
    prompt = "Choose the relation, then pick the features it ties."
    instructions = ("Concentric: pick the master revolve / extrude / loft, then the others. Symmetric: pick the "
                    "feature. Tangent: pick the spline (then a feature to follow its axis). Equal: type the sizes. "
                    "The relation drives the others' inputs from then on; List / Delete Relation are in this menu.")

    def fields(self, picks):
        from foamcad.cad import feature_relations as fr  # noqa: PLC0415

        return (OptionField("kind", "Relation", "choice", "concentric", fr.KINDS),
                OptionField("sizes", "Sizes (master first)", "text", "",
                            help="Object.property, comma separated, e.g. PadA.LengthFwd, PadB.LengthFwd"),
                OptionField("plane", "Plane", "choice", "XY", tuple(fr.PLANES), remember=False),
                OptionField("end", "End", "choice", "end", tuple(fr.TANGENT_PROPERTY)),
                OptionField("direction", "Direction", "choice", "+x", tuple(fr.DIRECTIONS) + (_ALONG,),
                            remember=False),
                OptionField("name", "Name", "text", ""))

    def opened(self, dock, picks):  # pragma: no cover - GUI
        try:
            from .commands_surface import _toggle
        except ImportError:  # pragma: no cover - flat import path
            from commands_surface import _toggle  # type: ignore
        every = ("sizes", "plane", "end", "direction")
        _toggle(dock, "kind", lambda kind: (_RELATION_FIELDS.get(kind, ()), every))

    def payload(self, picks, values):
        names = list(dict.fromkeys(p[0] for p in picks))
        kind = str(values["kind"])
        out = {"kind": kind}
        if str(values.get("name") or "").strip():
            out["name"] = str(values["name"]).strip()
        if kind == "concentric":
            if len(names) < 2:
                raise ValueError(tr("pick the master feature, then one or more features to put on its axis"))
            out["features"] = names
        elif kind == "equal":
            sizes = [s.strip() for s in str(values["sizes"]).split(",") if s.strip()]
            if len(sizes) < 2:
                raise ValueError(tr("type two or more sizes, e.g. PadA.LengthFwd, PadB.LengthFwd"))
            out["sizes"] = sizes
        elif kind == "symmetric":
            if not names:
                raise ValueError(tr("pick the feature to make symmetric"))
            out.update(feature=names[0], plane=str(values["plane"]))
        else:
            if not names:
                raise ValueError(tr("pick the spline"))
            out.update(curve=names[0], end=str(values["end"]))
            if values["direction"] == _ALONG:
                if len(names) < 2:
                    raise ValueError(tr("pick the spline, then the feature whose axis it follows"))
                out["along"] = names[1]
            else:
                out["direction"] = str(values["direction"])
        return out


class FeatureRelationList(_SurfaceTool):
    operation_id = "CAD.RELATION.LIST"
    menu_text = "List Relations"
    tool_tip = "The document's feature relations and whether each holds now"
    icon_key = "frelationlist"
    needs_picks = False
    read_only = True
    prompt = "Pick a feature to see its relations; nothing picked lists them all."
    instructions = "Pick a feature to see only its relations; nothing picked lists them all."

    def payload(self, picks, values):
        return {"object": picks[0][0]} if picks else {}


class FeatureRelationDelete(_SurfaceTool):
    operation_id = "CAD.RELATION.DELETE"
    menu_text = "Delete Relation"
    tool_tip = "Remove a relation; the inputs it drove keep their values and become free"
    icon_key = "frelationdelete"
    pick_hint = "select the relation in the tree"
    picks_record = True

    def payload(self, picks, values):
        return {"relation": picks[0][0]}


class CheckGeometry(_FoamCADCommand):
    """D22 (BUG-3666 / BUG-3983): the whole-body face-crossing check, run as a background job (the job bar shows
    it working and its Cancel stops the worker); edits check only the faces they touch."""

    operation_id = "CAD.CHECK.GEOMETRY"
    menu_text = "Check Self-Intersection"
    tool_tip = "Check whether the selected body's faces cross each other, and at which step it starts (background job)"
    icon_key = "overlap"

    def Activated(self):  # pragma: no cover - GUI
        picks = _picks()
        if not picks:
            user_error("[FoamCAD] %s: %s\n" % (tr(self.menu_text), tr("select the body first")))
            return None

        def done(result):
            show_result_in_inspect(self.menu_text, result, tr(self.tool_tip))

        return invoke(self.operation_id, then=done, target=picks[0][0])


COMMANDS = {
    "FoamCAD_MeanPlane": MeanPlane,
    "FoamCAD_BBoxDatums": BBoxDatums,
    "FoamCAD_CompositeCurve": CompositeCurve,
    "FoamCAD_CurveFromFile": CurveFromFile,
    "FoamCAD_DraftAnalysis": DraftAnalysis,
    "FoamCAD_CompareBodies": CompareBodies,
    "FoamCAD_FeatureRelation": FeatureRelation,
    "FoamCAD_FeatureRelationList": FeatureRelationList,
    "FoamCAD_FeatureRelationDelete": FeatureRelationDelete,
    "FoamCAD_CheckGeometry": CheckGeometry,
}
