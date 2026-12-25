# SPDX-License-Identifier: LGPL-2.1-or-later
"""D7: the sketch tools the native Sketcher lacks, as facade-backed panels.

* Offset Entities (``CAD.SKETCH.OFFSET``): distance, both sides, round caps, open chains; the distance
  has a drag handle on the first picked curve.
* Corner Trim (``CAD.SKETCH.CORNER_TRIM``): pick two lines, run the command; they meet at their corner.
* Convert Entities / Intersection Curve (``CAD.SKETCH.CONVERT``): project model faces and edges into
  the sketch, cut a solid with the sketch plane, or link the edges as external geometry.
* Edit Dimension (``CAD.SKETCH.CONSTRAINT.SET``): type a new value for a picked sketch dimension; the
  value has a drag handle on the dimension's own line, circle or angle.

Each panel goes through ``options_host.show_options`` (live preview, Esc cancels, Enter commits one undo
step) and reads the selection when it previews or applies, so the picks may change while it is open.
The sketch itself is only ever changed through the facade.
"""

from __future__ import annotations

import FoamApp
import FoamGui

from . import doc_scoped as _ds
from .sketch_fillet import picked_targets, sketch_in_edit
try:  # BUG-2459: display text follows the interface language
    from .i18n import kernel_words, tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import kernel_words, tr  # type: ignore[no-redef]

_PARAMS = "User parameter:BaseApp/Preferences/Mod/FoamCAD"
CAPS = ("none", "round")
MODES = ("project", "intersect")
_DIMENSIONS = {"Distance", "DistanceX", "DistanceY", "Radius", "Diameter", "Angle"}


def _planned(operation, **params):
    """Preview of a sketch edit: the picks and values are valid, so Enter will apply them.

    A sketch edit has no solid to ghost and the source sketch is in edit, so the card checks the
    request instead of running it; the exact outcome is what Enter commits (one undo step).
    """
    from types import SimpleNamespace

    from foamcad.facade.envelope import LifecycleState

    text = operation.rsplit(".", 1)[-1].lower()
    return SimpleNamespace(status=LifecycleState.PLANNED, succeeded=False, needs_review=False,
                           message=tr("ready: Enter applies {text} (one undo step)").format(
                                       text=text), artifacts=(), warnings=())


def _quantity(value, unit):
    from foamcad.facade import Quantity

    return value if isinstance(value, Quantity) else Quantity(float(value), unit)


def _report(text):  # pragma: no cover - GUI
    try:
        from .statusbar import user_error

        user_error(text if text.endswith("\n") else text + "\n")
    except Exception:  # noqa: BLE001 - the status line is supplementary
        FoamApp.Console.PrintWarning(text + "\n")


def default_offset(sketch) -> float:
    """Last offset used, else a tenth of the shortest curve, else 1 mm."""
    stored = FoamApp.ParamGet(_PARAMS).GetFloat("SketchOffsetDistance", 0.0)
    if stored > 0:
        return stored
    lengths = [g.length() for i, g in enumerate(getattr(sketch, "Geometry", ())) if not sketch.getConstruction(i)]
    return float(f"{0.1 * min(lengths):.2g}") if lengths and min(lengths) > 0 else 1.0


def offset_sources(sketch) -> list:
    """Geometry indices of the curves selected inside the sketch, once each."""
    _corners, edges, _points = picked_targets(sketch)
    seen, out = set(), []
    for index in edges:
        if index not in seen:
            seen.add(index)
            out.append(int(index))
    return out


def offset_params(sketch, values) -> dict:
    """The Offset Entities form's values as ``CAD.SKETCH.OFFSET`` params (every key the panel shows)."""
    sources = offset_sources(sketch)
    if not sources:
        raise ValueError(tr("pick the lines, circles or arcs to offset first (a chain picks several)"))
    distance = _quantity(values["distance"], "mm")
    if flipped(sketch, values):
        distance = _quantity(-float(distance), "mm")  # float() of a Quantity is mm
    return {"sketch": sketch.Name, "geometry": sources if len(sources) > 1 else sources[0],
            "distance": distance, "both": bool(values["both"]), "cap": values["cap"]}


def one_sided(sketch, both, cap) -> bool:
    """Whether the copy goes to one side, so Flip side says which (BUG-4840): both sides have none, and a round cap
    runs round an open curve or chain."""
    if both or cap != "round":
        return not both
    from foamcad.cad.sketch_edit import closed_outline  # noqa: PLC0415

    sources = offset_sources(sketch)
    return (not sources or type(sketch.Geometry[sources[0]]).__name__ == "Circle"
            or closed_outline(sketch, sources) is not None)


def flipped(sketch, values) -> bool:
    """Whether the form asks for the other side of the picked curves (BUG-4840)."""
    return bool(values.get("flip")) and one_sided(sketch, values["both"], values["cap"])


def _frame_world(sketch, local_point, local_direction):
    placement = sketch.getGlobalPlacement()
    start = placement.multVec(local_point)
    direction = placement.Rotation.multVec(local_direction)
    return (start.x, start.y, start.z), (direction.x, direction.y, direction.z)


def offset_frame(sketch, flip=False):
    """Frame of the Distance handle: the first picked curve's middle, running to its left (growth for a circle,
    outward for a closed outline), or the other way with *flip*."""
    sources = offset_sources(sketch)
    if not sources:
        return None
    if flip:
        start, direction = offset_frame(sketch)
        return start, tuple(-c for c in direction)
    geometry = sketch.Geometry[sources[0]]
    vector = FoamApp.Vector
    if type(geometry).__name__ == "Circle":
        return _frame_world(sketch, geometry.Center + vector(geometry.Radius, 0, 0), vector(1, 0, 0))
    u = (geometry.FirstParameter + geometry.LastParameter) / 2.0
    mid, tangent = geometry.value(u), geometry.tangent(u)[0]
    if type(geometry).__name__ == "ArcOfCircle":
        radial = mid - geometry.Center
        radial.normalize()
    else:
        radial = vector(-tangent.y, tangent.x, 0)
    from foamcad.cad.sketch_edit import inside_outline  # noqa: PLC0415

    if inside_outline(sketch, sources, mid + radial * (1e-3 * geometry.length())):
        radial = radial * -1.0  # the copy of a closed outline moves outward whichever way its first curve runs
    return _frame_world(sketch, mid, radial)


def _take_out(entry):
    root, node = entry
    try:
        root.removeChild(node)
    except Exception:  # noqa: BLE001 - no longer in the scene
        pass


def _ghost_dropped(_name, entry):
    _take_out(entry)
    _GHOST["node"] = None


# The ghost on show: its node (read by the live checks), and by document name (scene root, node). The root
# (getSceneGraph keeps a reference) is kept rather than the view, which may close first; the entry goes with its
# document, so a closed view's scene never keeps the ghost, nor the ghost the scene (BUG-2576).
_GHOST = {"node": None}
_GHOST_SCENES = _ds.KeyedStore(_ghost_dropped)


def ghost_polylines(sketch, geometries, segments=48) -> list:
    """PLAN-021 A3-08: world-space point lists that draw sketch-local ``geometries`` (lines, circles, arcs)."""
    placement = sketch.getGlobalPlacement()
    lines = []
    for geometry in geometries:
        first, last = geometry.FirstParameter, geometry.LastParameter
        count = 1 if type(geometry).__name__ == "LineSegment" else segments
        points = [placement.multVec(geometry.value(first + (last - first) * i / count)) for i in range(count + 1)]
        lines.append([(v.x, v.y, v.z) for v in points])
    return lines


def clear_ghost():  # pragma: no cover - GUI
    _GHOST["node"] = None
    for key in _GHOST_SCENES.keys():
        _take_out(_GHOST_SCENES.pop(key))


def show_ghost(sketch, geometries):  # pragma: no cover - GUI
    """Draw ``geometries`` as a dashed, unpickable overlay in the active view (replaces the last ghost)."""
    show_polylines(ghost_polylines(sketch, geometries))


def show_polylines(polylines):  # pragma: no cover - GUI
    """The ghost of world-space point lists (sketch curves above, Draft edges for A3-24)."""
    from pivy import coin

    clear_ghost()
    gui = FoamGui.ActiveDocument
    view = gui.ActiveView if gui is not None else None
    if view is None or not hasattr(view, "getSceneGraph"):
        return
    node = coin.SoSeparator()
    pick = coin.SoPickStyle()
    pick.style = coin.SoPickStyle.UNPICKABLE
    colour = coin.SoBaseColor()
    colour.rgb = (1.0, 0.55, 0.0)
    style = coin.SoDrawStyle()
    style.lineWidth = 2
    style.linePattern = 0xF0F0
    node.addChild(pick)
    node.addChild(colour)
    node.addChild(style)
    for points in polylines:
        coords = coin.SoCoordinate3()
        coords.point.setValues(0, len(points), points)
        line = coin.SoLineSet()
        line.numVertices.setValue(len(points))
        node.addChild(coords)
        node.addChild(line)
    root = view.getSceneGraph()
    root.addChild(node)
    _GHOST_SCENES[gui.Document.Name] = (root, node)
    _GHOST["node"] = node


def _clear_ghost_with(dock):  # pragma: no cover - GUI
    """Drop the ghost when the options dock hides (Done, Esc, another tool); hooked once per dock."""
    if dock is not None and not getattr(dock, "_foamcad_sketch_ghost_hook", False):
        dock.visibilityChanged.connect(lambda visible: None if visible else clear_ghost())
        dock._foamcad_sketch_ghost_hook = True


def show_offset(sketch):  # pragma: no cover - GUI
    from .commands import invoke, preview, when_done
    from .options_host import OptionField, show_options

    fields = (
        OptionField("distance", "Distance", default=default_offset(sketch), minimum=0.0001, axis="X",
                    help="How far the copy sits from the picked curves, mm. Left of a line's direction; "
                         "a circle or arc grows; a closed outline moves outward."),
        OptionField("flip", "Flip side", "bool", False, remember=False,
                    help="Put the copy on the other side: right of a line's direction, a smaller circle or arc, "
                         "inside a closed outline."),
        OptionField("both", "Both sides", "bool", False,
                    help="Also add the copy on the opposite side."),
        OptionField("cap", "End caps", "choice", "none", CAPS,
                    help="Round closes an open line, arc or chain into a slot with a half circle at each end."),
    )

    def run(call):
        def inner(values):
            try:
                params = offset_params(sketch, values)
            except ValueError as exc:
                from types import SimpleNamespace

                return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False,
                                       message=str(exc), artifacts=())
            return call("CAD.SKETCH.OFFSET", **params)

        return inner

    def ghost(values):
        """A3-08: the offset curves drawn as a ghost; the card says Enter applies them."""
        from types import SimpleNamespace

        from foamcad.cad.sketch_edit import offset_geometry
        from foamcad.cad.units import to_mm

        try:
            params = offset_params(sketch, values)
            curves = offset_geometry(sketch, offset_sources(sketch), to_mm(params["distance"]),
                                     params["both"], params["cap"])
        except Exception as exc:  # noqa: BLE001 - ValueError / GeometryError: the refusal is the card
            clear_ghost()
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False,
                                   message=str(exc), artifacts=())
        show_ghost(sketch, curves)
        return _planned("CAD.SKETCH.OFFSET", **params)

    def apply(values):
        clear_ghost()
        result = run(invoke)(values)

        def remember(done):  # BUG-2421: when the offset settles (now, or when a routed worker ends)
            if done is not None and done.succeeded:
                # BUG-2427: float() of the field's Quantity is mm (a cm entry was stored as mm before)
                FoamApp.ParamGet(_PARAMS).SetFloat("SketchOffsetDistance", float(values["distance"]))

        when_done(result, remember)
        return result

    dock = show_options(
        "SketchOffset", "Offset Entities", fields, apply, preview=ghost, follows_selection=True,
        allow_edit=True,
        instructions=tr("Pick lines, circles or arcs (several joined ones form a chain), type or drag the "
                        "distance, press Enter. Esc cancels."),
                     prompt=tr("Pick lines, circles or arcs, then type or drag the distance."))
    _clear_ghost_with(dock)
    if dock is not None:
        flip, both, cap = (dock._foamcad_fields[name][0] for name in ("flip", "both", "cap"))

        def sided():
            try:
                return one_sided(sketch, both.isChecked(), cap.currentText())
            except Exception:  # noqa: BLE001 - a pick that joins no wire: the preview says so
                return True

        dock._foamcad_frame = lambda handle, name: (offset_frame(sketch, flip.isChecked() and sided())
                                                    if name == "distance" else None)
        handle = getattr(dock, "_foamcad_handle", None)

        def turn(*_args):
            dock._foamcad_show_field("flip", sided())
            if handle is not None:
                handle.rebuild()

        for signal in (flip.toggled, both.toggled, cap.currentIndexChanged):
            signal.connect(turn)
        turn()
    return dock


def corner_trim(sketch, then):  # pragma: no cover - GUI
    """Join the two picked lines at their corner; ``then(result, text)`` once it ended (BUG-4779: in a worker when
    the sketch drives a large body)."""
    from .commands import invoke

    _corners, edges, points = picked_targets(sketch)
    if len(edges) != 2:
        then(None, tr("Corner Trim: pick exactly two lines (click each on the part to keep), then run it"))
        return
    params = {"sketch": sketch.Name, "geometry": [int(e) for e in edges],
              "points": [[_quantity(x, "mm"), _quantity(y, "mm")] for x, y in points]}
    if invoke("CAD.SKETCH.CORNER_TRIM", then=lambda result: then(
            result, tr("joined the two lines at their corner") if result.succeeded
            else tr("refused: {message}").format(message=result.message)), **params) is None:
        then(None, tr("no active document"))


def convert_refs(object_name, element_names) -> list:
    """The ``CAD.SKETCH.CONVERT`` references of one picked object (pure).

    Its faces and edges; the whole object only when nothing inside it was picked. BUG-2745: a pick of vertices
    alone is passed on as it is, so the facade refuses it exactly as over MCP, instead of widening it to the whole
    body.
    """
    names = [str(n).split(".")[-1] for n in element_names if str(n)]
    if not names:
        return [object_name]
    picks = [n for n in names if n.startswith(("Face", "Edge"))] or names
    return [f"{object_name}.{n}" for n in picks]


def model_pick_ref(infos, skip) -> str:
    """BUG-3926: the front element of a view click (``getObjectsInfo`` hits, front first) on an object not in
    *skip* (the sketch), as ``"Obj.FaceN"`` with the top object, as a selection names it; "" when none."""
    for info in infos or ():
        element = str(info.get("Component") or "").rpartition(".")[2]
        name = getattr(info.get("ParentObject"), "Name", None) or info.get("Object")
        if element and name and name not in skip and info.get("Object") not in skip:
            return f"{name}.{element}"
    return ""


def convert_sources(sketch, picked=()) -> list:
    """``Obj.FaceN`` / ``Obj.EdgeN`` / ``Obj`` references of the model picks outside the sketch itself, then the
    ones clicked in the view while the sketch is in edit (*picked*, BUG-3926).

    BUG-3981: another sketch is a source like any other (its edges project or link in); only the sketch being
    edited is left out.
    """
    out = []
    for entry in FoamGui.Selection.getSelectionEx("", 1):
        obj = entry.Object
        if obj is None or obj is sketch:
            continue
        refs = convert_refs(obj.Name, entry.SubElementNames)
        out.extend(r for r in refs if r not in out)
    out.extend(r for r in picked if r not in out)
    return out


def convert_params(sketch, values, picked=()) -> dict:
    sources = convert_sources(sketch, picked)
    if not sources:
        raise ValueError(tr("pick the faces, edges or bodies to bring into the sketch first"))
    # BUG-2602: Keep linked is Project only; a remembered tick never turns an Intersect into a refusal
    link = bool(values["link"]) and values["mode"] == "project"
    return {"sketch": sketch.Name, "source": sources, "mode": values["mode"], "link": link}


def show_convert(sketch):  # pragma: no cover - GUI
    from types import SimpleNamespace

    from .commands import invoke, preview
    from .options_host import OptionField, show_options

    fields = (
        OptionField("mode", "Mode", "choice", "project", MODES,
                    help="Project drops the picked edges onto the sketch plane; Intersect cuts the picked "
                         "bodies with the sketch plane."),
        OptionField("link", "Keep linked", "bool", False,
                    help="Project only: attach the edges as external geometry that follows the model "
                         "instead of copying them."),
    )

    picked = []  # BUG-3926: model faces and edges clicked in the view while the sketch is in edit

    def run(call):
        def inner(values):
            try:
                params = convert_params(sketch, values, picked)
            except ValueError as exc:
                return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False,
                                       message=str(exc), artifacts=())
            return call("CAD.SKETCH.CONVERT", **params)

        return inner

    def ghost(values):
        """A3-08: the curves Convert brings in (linked edges are their projection), drawn as a ghost."""
        from foamcad.cad.sketch_edit import convert_geometry, convert_shapes

        def get_object(name):
            obj = sketch.Document.getObject(name)
            if obj is None:
                raise ValueError(tr("{name} is not in this document").format(name=name))
            return obj

        try:
            params = convert_params(sketch, values, picked)
            mode = "project" if params["link"] else params["mode"]
            curves, _approx = convert_geometry(sketch, convert_shapes(get_object, params["source"]), mode)
        except Exception as exc:  # noqa: BLE001 - ValueError / GeometryError: the refusal is the card
            clear_ghost()
            return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False,
                                   message=str(exc), artifacts=())
        show_ghost(sketch, curves)
        return _planned("CAD.SKETCH.CONVERT", **params)

    def apply(values):
        clear_ghost()
        return run(invoke)(values)

    dock = show_options(
        "SketchConvert", "Convert Entities", fields, apply, preview=ghost, follows_selection=True,
        allow_edit=True,
        instructions=tr("Pick faces, edges or bodies of the model, choose Project or Intersect, press Enter. "
                     "Esc cancels."),
                     prompt=tr("Pick model faces, edges or bodies, choose Project or Intersect, press Enter."))
    _clear_ghost_with(dock)
    _convert_clicks(dock, sketch, picked)
    return dock


def _convert_clicks(dock, sketch, picked):  # pragma: no cover - GUI
    """BUG-3926: in sketch edit the viewer's selection is off (ViewProviderSketch::setEdit) and a click on empty
    sketch space clears it, so model faces and edges could not be picked for Convert. While the form is open a
    click on the model adds its face or edge to *picked* (a second click takes it out) and previews."""
    gui = FoamGui.ActiveDocument
    view = gui.ActiveView if gui is not None else None
    if dock is None or sketch_in_edit() is not sketch or not hasattr(view, "addEventCallbackPivy"):
        return
    from pivy import coin
    from PySide6 import QtCore

    def on_click(node):
        event = node.getEvent()
        if event.getButton() != coin.SoMouseButtonEvent.BUTTON1 or event.getState() != coin.SoButtonEvent.DOWN:
            return
        try:
            ref = model_pick_ref(view.getObjectsInfo(tuple(event.getPosition().getValue())), (sketch.Name,))
        except Exception:  # noqa: BLE001 - a closing view picks nothing
            return
        if not ref:
            return
        node.setHandled()
        if ref in picked:
            picked.remove(ref)
        else:
            picked.append(ref)
        preview = getattr(dock, "_foamcad_preview", None)
        if preview is not None:  # BUG-2589: not inside Coin's event traversal
            QtCore.QTimer.singleShot(0, preview)

    kind = coin.SoMouseButtonEvent.getClassTypeId()
    callback = [(kind, view.addEventCallbackPivy(kind, on_click))]

    def finish(visible):
        if not visible and callback[0] is not None:
            try:
                view.removeEventCallbackPivy(*callback[0])
            except Exception:  # noqa: BLE001 - the view closed first
                pass
            callback[0] = None

    dock.visibilityChanged.connect(finish)


def picked_dimension(sketch):
    """0-based index of the selected dimensional constraint, else the only driving one, else None."""
    for entry in FoamGui.Selection.getSelectionEx("", 1):
        for name in entry.SubElementNames:
            element = name.split(".")[-1]
            if element.startswith("Constraint") and (entry.Object is sketch or sketch.Name in name):
                index = int(element[10:]) - 1
                if 0 <= index < sketch.ConstraintCount and sketch.Constraints[index].Type in _DIMENSIONS:
                    return index
    found = [i for i, c in enumerate(sketch.Constraints) if c.Type in _DIMENSIONS and c.Driving]
    return found[0] if len(found) == 1 else None


def dimension_frame(sketch, index):
    """Frame of the value handle: along a line's own length, from a circle's centre, else None (stock handle)."""
    constraint = sketch.Constraints[index]
    vector = FoamApp.Vector
    try:
        geometry = sketch.Geometry[constraint.First]
    except (IndexError, TypeError):
        return None
    kind = type(geometry).__name__
    if constraint.Type in ("Radius", "Diameter") and kind in ("Circle", "ArcOfCircle"):
        return _frame_world(sketch, geometry.Center, vector(1, 0, 0))
    if constraint.Type == "Distance" and kind == "LineSegment" and constraint.Second < -1000:
        along = geometry.EndPoint - geometry.StartPoint
        along.normalize()
        return _frame_world(sketch, geometry.StartPoint, along)
    if constraint.Type == "DistanceX" and constraint.Second < -1000 and kind == "LineSegment":
        return _frame_world(sketch, geometry.StartPoint, vector(1, 0, 0))
    if constraint.Type == "DistanceY" and constraint.Second < -1000 and kind == "LineSegment":
        return _frame_world(sketch, geometry.StartPoint, vector(0, 1, 0))
    return None


#: BUG-2735: the dimensions whose value carries a direction (the Sketcher stores DistanceX/DistanceY signed).
SIGNED_DIMENSIONS = {"DistanceX", "DistanceY"}


def dimension_minimum(kind) -> float:
    """The smallest value the Edit Dimension field takes for a constraint of type *kind* (pure)."""
    if kind == "Angle":
        return -3600.0
    return -1.0e6 if kind in SIGNED_DIMENSIONS else 0.0001


def dimension_value(sketch, index) -> float:
    """The value Edit Dimension shows and CAD.SKETCH.CONSTRAINT.SET takes: degrees for an angle, the radius of an
    ellipse axis (the Sketcher stores the full axis, BUG-2280), else the stored length with its sign."""
    import math

    from foamcad.cad.sketch_datum import datum_scale

    constraint = sketch.Constraints[index]
    if constraint.Type == "Angle":
        return math.degrees(constraint.Value)
    return float(constraint.Value) / datum_scale(sketch, index)


def dimension_untouched(current, value) -> bool:
    """BUG-2735: whether *value* is the value the field opened with (within the field's shown precision)."""
    try:
        from .options_host import decimals_for
    except ImportError:  # pragma: no cover - FoamCAD's flat module path
        from options_host import decimals_for  # type: ignore[no-redef]
    return abs(float(value) - float(current)) <= 0.51 * 10.0 ** -decimals_for(current)


def _unchanged(label):
    """The result of an Enter on an untouched dimension: nothing to do, no command, no undo step."""
    from types import SimpleNamespace

    from foamcad.facade.envelope import LifecycleState

    return SimpleNamespace(status=LifecycleState.COMMITTED, succeeded=True, needs_review=False,
                           message=tr("{label} unchanged").format(label=label), artifacts=(), warnings=(),
                           created=(), modified=(), deleted=())


#: M7 D-B023-5: (sketch, constraint index, dock) of the open Edit Dimension form; an undo or redo reopens it
_DIMENSION_FORM = [None]
_DIMENSION_WATCH = []


class _DimensionFollowsUndo:  # pragma: no cover - GUI
    """M7 D-B023-5: Ctrl+Z / redo with Edit Dimension open loads the dimension as it is now (the form showed the
    undone value and asked to reopen the tool)."""

    def _changed(self, doc):
        form = _DIMENSION_FORM[0]
        if form is None or form[0].Document is not doc:
            return
        from PySide import QtCore

        QtCore.QTimer.singleShot(0, _reload_dimension)

    slotUndoDocument = slotRedoDocument = _changed  # noqa: N815 - FoamCAD API


def _reload_dimension():  # pragma: no cover - GUI
    form = _DIMENSION_FORM[0]
    if form is None:
        return
    sketch, index, dock = form
    try:
        alive = dock.isVisible()
    except RuntimeError:  # the form was closed and deleted
        alive = False
    if not alive or sketch_in_edit() is not sketch or index >= sketch.ConstraintCount:
        _DIMENSION_FORM[0] = None
        return
    show_dimension(sketch, index)


def show_dimension(sketch, index=None):  # pragma: no cover - GUI
    from .commands import invoke, preview
    from .options_host import OptionField, show_options

    if index is None or index >= sketch.ConstraintCount or sketch.Constraints[index].Type not in _DIMENSIONS:
        index = picked_dimension(sketch)
    if index is None:
        _report(tr("[FoamCAD] Edit Dimension: pick a sketch dimension first (click its label), "
                "or leave a sketch with exactly one"))
        return None
    constraint = sketch.Constraints[index]
    if not constraint.Driving:
        _report(tr("[FoamCAD] Edit Dimension: that dimension is a reference (it measures); switch it to "
                "driving first"))
        return None
    from foamcad.cad.handlers import GeometryError
    from foamcad.cad.sketch_edit import refuse_other_driver
    from .commands import session
    try:
        refuse_other_driver(session(sketch.Document)._regions, sketch, index)
    except GeometryError as exc:  # PLAN-038 F-4-1: said before a value is typed
        _report("[FoamCAD] " + kernel_words(exc))
        return None
    angle = constraint.Type == "Angle"
    current = dimension_value(sketch, index)
    label = constraint.Name or f"{tr(constraint.Type)} {index + 1}"
    fields = (
        # BUG-2735: a signed dimension keeps its sign; the value is this sketch's, never a remembered one
        OptionField("value", label, "angle" if angle else "length", current,
                    minimum=dimension_minimum(constraint.Type), axis="" if angle else "X", remember=False,
                    help="The dimension's value; the sketch geometry follows it."),
    )

    def params(values):
        return {"sketch": sketch.Name, "constraint": index,
                "value": _quantity(values["value"], "deg" if angle else "mm")}

    def apply(values):
        if dimension_untouched(current, values["value"]):
            return _unchanged(label)  # BUG-2735: Enter on the value as it was changes nothing
        return invoke("CAD.SKETCH.CONSTRAINT.SET", **params(values))

    def ghost(values):
        if dimension_untouched(current, values["value"]):
            return _planned("CAD.SKETCH.CONSTRAINT.SET", **params(values))
        # BUG-2768: the sketch as the new value solves it, drawn from a private copy of the document
        return preview("CAD.SKETCH.CONSTRAINT.SET", **params(values))

    dock = show_options(
        "SketchDimension", "Edit Dimension", fields, apply,
        preview=ghost,
        allow_edit=True,
        instructions=tr("{label} is {value}. Type a new value or drag the "
                        "arrow, press Enter. Esc cancels.").format(
                            label=label, value=f"{current:g}{' deg' if angle else ' mm'}"),
                     prompt=tr("Type a new value or drag the arrow, then press Enter."))
    if dock is not None and not angle:
        frame = dimension_frame(sketch, index)
        if frame is not None:
            dock._foamcad_frame = lambda handle, name: frame if name == "value" else None
            handle = getattr(dock, "_foamcad_handle", None)
            if handle is not None:
                handle.rebuild()
    if dock is not None:
        _DIMENSION_FORM[0] = (sketch, index, dock)
        if not _DIMENSION_WATCH:
            _DIMENSION_WATCH.append(_DimensionFollowsUndo())
            FoamApp.addDocumentObserver(_DIMENSION_WATCH[0])
    return dock


#: BUG-2744: the Sized Rectangle form's "new sketch" target and its station choices.
NEW_SKETCH = "(new sketch)"
STATIONS = ("none", "X", "Y", "Z")
PLANES = ("XY", "XZ", "YZ")


def _support_parts(values):
    """(object, face index or None) the Sized Rectangle support fields name, or None (pure)."""
    picked = str(values.get("support") or "").strip()
    typed = str(values.get("support_ref") or "").strip()
    ref = picked or typed
    if not ref:
        return None
    name, _, sub = ref.partition(".")
    face = int(values.get("support_face") or 0)
    if not face and sub.startswith("Face") and sub[4:].isdigit():
        face = int(sub[4:])
    return name, (face or None)


def sized_rectangle_problem(values):
    """BUG-3104: ``(field, reason)`` when the Sized Rectangle size cannot make a rectangle, else None (pure).

    A size that is not more than 0 mm is refused; nothing is created. A box left holding text that is not a number
    reads as its minimum (-1e6 mm, the OptionField default) once focus leaves it, so that value is named as such."""
    for key, label in (("width", tr("Width")), ("height", tr("Height"))):
        try:
            size = float(values.get(key))
        except (TypeError, ValueError):
            size = None
        if size is None or size <= -1.0e6:
            return key, tr("{label} is not a length: type a size in mm").format(label=label)
        if not size > 0.0:
            return key, tr("{label} must be more than 0 mm (it is {size:g} mm)").format(label=label, size=size)
    return None


def sized_rectangle_params(values, document_name) -> dict:
    """The Sized Rectangle form's values as ``CAD.SKETCH.CONSTRAIN`` params (pure).

    Where the rectangle goes, first match wins: an existing empty sketch (``target``), a station on an axis, a
    support face or datum plane (``support`` picked, or ``support_ref`` typed; ``support_face`` overrides the face
    number), else a datum plane with ``offset`` and ``position``. Only the keys of that one placement are sent, so
    the facade never sees two placements it would refuse together.
    """
    params = {"width": _quantity(values["width"], "mm"), "height": _quantity(values["height"], "mm")}
    target = str(values.get("target") or "")
    if target and target != NEW_SKETCH:
        params["target"] = target
        return params
    name = str(values.get("name") or "").strip()
    if name:
        params["name"] = name
    offset = float(values.get("offset") or 0.0)
    station = str(values.get("station") or "none")
    if station != "none":
        params["station"] = {"axis": station, "offset": _quantity(offset, "mm")}
        return params
    support = _support_parts(values)
    if support is not None:
        obj, face = support
        params["support"] = obj
        if face is not None:
            params["support_face"] = face
        params["support_ref"] = {"schema": "foamcad.support-reference.v1", "document": document_name,
                                 "object": obj, "subelement": f"Face{face}" if face is not None else ""}
        if offset:
            params["offset"] = _quantity(offset, "mm")
        return params
    params["plane"] = str(values.get("plane") or "XY")
    if offset:
        params["offset"] = _quantity(offset, "mm")
    position = values.get("position")
    if position and any(abs(float(c)) > 1e-12 for c in position):
        params["position"] = [_quantity(c, "mm") for c in position]
    return params


def empty_sketches(document) -> list:
    """Names of the sketches of *document* with no geometry: the targets Sized Rectangle can fill."""
    return [o.Name for o in getattr(document, "Objects", ()) or ()
            if str(getattr(o, "TypeId", "")).startswith("Sketcher::") and not getattr(o, "GeometryCount", 0)]


def show_sized_rectangle():  # pragma: no cover - GUI
    """BUG-2744: Sized Rectangle (``CAD.SKETCH.CONSTRAIN``) in the options host, every key of the operation, with a
    live preview of the rectangle; Enter or Done commits one undo step, Esc closes it and creates nothing."""
    from .commands import invoke, preview
    from .options_host import OptionField, show_options

    document = FoamApp.ActiveDocument
    if document is None:
        _report(tr("[FoamCAD] Sized Rectangle: open or create a document first"))
        return None
    editing = sketch_in_edit()
    targets = [NEW_SKETCH] + empty_sketches(document)
    target = editing.Name if editing is not None and editing.Name in targets else NEW_SKETCH
    advanced = "Advanced"
    # BUG-3104: no positive minimum on the boxes. A box clamps what is out of its range (and text that is not a
    # number) to its minimum on Tab, which made a 0.0001 mm sketch; the size is refused beside its field instead
    fields = (
        OptionField("width", "Width", default=20.0, axis="X",
                    help="Rectangle width along the sketch's X axis, mm."),
        OptionField("height", "Height", default=10.0, axis="Y",
                    help="Rectangle height along the sketch's Y axis, mm."),
        OptionField("plane", "Plane", "choice", "XY", PLANES, remember=False,
                    help="The datum plane of a new sketch (not used with a support, a station or a target)."),
        OptionField("offset", "Offset", default=0.0, remember=False,
                    help="Stand the sketch off its plane or support face along its normal; with a station, the "
                         "distance along the station axis."),
        OptionField("support", "Support face", "pick", "", kinds=("Face", "Body"), limit=1, remember=False,
                    takes_unarmed_pick=False,
                    help="A flat face or a datum plane to sketch on; the sketch stays attached to it."),
        OptionField("name", "Name", "text", "Sketch", remember=False, help="Name of the new sketch."),
        OptionField("target", "Target sketch", "choice", target, tuple(targets), remember=False,
                    help="Fill an existing empty sketch instead of making a new one."),
        OptionField("position", "Position", "pick", (0.0, 0.0, 0.0), kinds=("Point",), group=advanced,
                    remember=False, help="Where the new sketch's origin sits, mm (datum plane only)."),
        OptionField("support_face", "Support face number", "int", 0, minimum=0, maximum=100000,
                    group=advanced, remember=False,
                    help="The face number on the support object; 0 takes the picked face."),
        OptionField("support_ref", "Support reference", "text", "", group=advanced, remember=False,
                    help="The support typed instead of picked: Object.FaceN, or a datum plane's name."),
        OptionField("station", "Station axis", "choice", "none", STATIONS, group=advanced, remember=False,
                    help="Sketch square to an axis at Offset along it, instead of on a plane."),
    )

    def params(values):
        problem = sized_rectangle_problem(values)
        if problem is not None:
            from .options_host import FieldError
            raise FieldError(*problem)  # beside the field; the preview and the commit both stop here
        return sized_rectangle_params(values, document.Name)

    return show_options(
        "SketchSizedRectangle", "Sized Rectangle", fields,
        lambda values: invoke("CAD.SKETCH.CONSTRAIN", **params(values)),
        preview=lambda values: preview("CAD.SKETCH.CONSTRAIN", **params(values)),
        allow_edit=editing is not None,  # in a sketch it lives while the sketch is in edit, outside it as any tool
        instructions=tr("Type the width and height (pick a face to sketch on it), press Enter. Esc cancels."),
        prompt=tr("Type the width and height, then press Enter."))


def takes_geometry_picks(action: str) -> bool:
    """BUG-3815: the stock constraint and dimension tools read only geometry picks."""
    return action == "Sketcher_Dimension" or action.startswith("Sketcher_Constrain")


def constraint_picks(selection) -> list:
    """(document, object, element) of every constraint picked from the Constraints list."""
    return [(sel.DocumentName, sel.ObjectName, sub) for sel in selection
            for sub in (getattr(sel, "SubElementNames", ()) or ()) if sub.startswith("Constraint")]


def drop_constraint_picks(action: str) -> int:  # pragma: no cover - GUI
    """BUG-3815: a constraint left selected in the list made every stock constraint/dimension tool answer
    "Wrong selection" until the selection was cleared. Those tools take no constraint, so the list picks are
    dropped first: the geometry picks stay, and with none the tool starts and waits for picks."""
    if not takes_geometry_picks(action):
        return 0
    picks = constraint_picks(FoamGui.Selection.getSelectionEx())
    for document, name, element in picks:
        FoamGui.Selection.removeSelection(document, name, element)
    return len(picks)


__all__ = ["CAPS", "MODES", "constraint_picks", "convert_params", "convert_refs", "convert_sources", "corner_trim",
           "default_offset", "drop_constraint_picks", "takes_geometry_picks",
           "dimension_minimum", "dimension_untouched", "dimension_value", "empty_sketches", "model_pick_ref",
           "show_sized_rectangle", "sized_rectangle_params", "sized_rectangle_problem",
           "dimension_frame", "offset_frame", "offset_params", "offset_sources", "picked_dimension",
           "show_convert", "show_dimension", "show_offset", "sketch_in_edit"]
