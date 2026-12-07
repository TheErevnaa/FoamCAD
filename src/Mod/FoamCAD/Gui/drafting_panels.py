# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-6: the pure side of the Drafting tab's converter panel (no FoamCAD, no Qt): the panel's values -> the
``DRAFT.SKETCH.BRIDGE`` parameters, and the panel's option fields."""

from __future__ import annotations

import math
import re
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

#: Panel title and the facade ``direction`` of each converter.
DIRECTIONS = {"to_sketch": "Draft to Sketch", "to_draft": "Sketch to Draft"}


#: The layer choice that puts the result on no layer.
NO_LAYER = "(none)"

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class FieldRefusal(ValueError):
    """A refusal that names its field (pure stand-in for ``options_host.FieldError``, which needs the GUI): the
    panel shows *text* beside field *field*."""

    def __init__(self, field, text):
        super().__init__(str(text))
        self.field, self.text = str(field), str(text)


def name_problem(text):
    """P24 lane 3-C (D9): the reason a typed object name is refused, or None (pure). An empty name takes the
    operation's default; anything else must be letters, digits and _, not starting with a digit, so the object
    gets exactly the name typed (the document would silently change any other)."""
    name = str(text or "").strip()
    if not name or _NAME.match(name):
        return None
    return tr("'{name}' is not a usable name: use letters, digits and _, not starting with a digit").format(name=name)


def layer_choices(layers):
    """The Layer field's entries for *layers* ((object name, label) pairs): "(none)" first, then each layer's
    label, or "label (name)" where two layers share a label (pure)."""
    labels = [label for _name, label in layers]
    return (NO_LAYER,) + tuple(label if labels.count(label) == 1 else "%s (%s)" % (label, name)
                               for name, label in layers)


def layer_name(choice, layers):
    """The object name of the layer the Layer field *choice* names, None for "(none)" (pure)."""
    if choice in (None, "", NO_LAYER):
        return None
    for (name, _label), shown in zip(layers, layer_choices(layers)[1:]):
        if shown == choice:
            return name
    raise ValueError(tr("there is no layer {choice}").format(choice=choice))


def bridge_params(direction, values, selection, layers=()):
    """The ``DRAFT.SKETCH.BRIDGE`` parameters of a panel's *values* (pure; raises ``ValueError`` when unusable).
    *layers* is the document's Draft layers as (object name, label) pairs, for the Layer field."""
    if direction not in DIRECTIONS:
        raise ValueError(tr("direction must be one of {items}").format(items=", ".join(DIRECTIONS)))
    text = str(values.get("objects", "") or "")
    names = [part.strip() for part in text.split(",") if part.strip()] or list(selection)
    if not names:
        raise ValueError(tr("select %s in the tree or the view first (or type object names separated by commas)")
                         % (tr("the Draft objects to convert") if direction == "to_sketch" else tr("the sketch to convert")))
    params = {"direction": direction, "objects": names, "delete": bool(values.get("delete", False))}
    if direction == "to_sketch":
        params["autoconstraints"] = bool(values.get("autoconstraints", True))
        name = str(values.get("name", "") or "").strip()
        problem = name_problem(name)
        if problem:
            raise FieldRefusal("name", problem)
        if name:
            params["name"] = name
        layer = layer_name(values.get("layer"), layers)
        if layer:
            params["layer"] = layer
    return params


def bridge_fields(direction, selection, layers=()):
    """The option fields of a converter's panel. Name, constraints and layer belong to Draft to Sketch only:
    DRAFT.SKETCH.BRIDGE reads them for ``to_sketch``; Sketch to Draft makes one Draft object per sketch edge."""
    from .options_host import OptionField  # noqa: PLC0415

    fields = [OptionField("objects", "Objects", "text", ", ".join(selection),
                          help="Names separated by commas; the current selection is filled in")]
    if direction == "to_sketch":
        fields += [OptionField("autoconstraints", "Add constraints", "bool", True,
                               help="Coincident, horizontal and vertical constraints where the geometry allows"),
                   OptionField("name", "Sketch name", "text", "Sketch",
                               help="Letters, digits and _; empty takes Sketch"),
                   OptionField("layer", "Layer", "choice", NO_LAYER, layer_choices(layers), remember=False,
                               help="The Draft layer the new sketch goes on")]
    fields.append(OptionField("delete", "Delete the source objects", "bool", False))
    return tuple(fields)


def trim_request(old, new, tol=1e-9):
    """BUG-990: what a Trim/Extend drag did to an open wire, as ``(end, distance)`` for ``DRAFT.MODIFY trim_extend``.
    ``old`` and ``new`` are equal-length lists of (x, y, z). Only one end moved along its own end segment is
    expressible; anything else returns ``None`` (the stock tool then edits the wire)."""
    if len(old) != len(new) or len(old) < 2:
        return None
    moved = [i for i, (a, b) in enumerate(zip(old, new)) if max(abs(a[k] - b[k]) for k in range(3)) > tol]
    if moved not in ([0], [len(old) - 1]):
        return None
    if moved == [0]:
        old, new = old[::-1], new[::-1]
    base, tip, now = old[-2], old[-1], new[-1]
    along = [tip[k] - base[k] for k in range(3)]
    length = sum(c * c for c in along) ** 0.5
    if length < tol:
        return None
    unit = [c / length for c in along]
    step = [now[k] - tip[k] for k in range(3)]
    distance = sum(step[k] * unit[k] for k in range(3))
    off = sum((step[k] - distance * unit[k]) ** 2 for k in range(3)) ** 0.5
    if off > 1e-6 or abs(distance) < tol:
        return None
    return ("start" if moved == [0] else "end"), distance


def stretch_request(points, delta, pad=1e-3):
    """BUG-990: the facade ``region`` (two XY corners) and ``delta`` for a Stretch of the selected vertices
    ``points`` (world (x, y, z) triples), padded so a straight run of points still has area."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return ([[min(xs) - pad, min(ys) - pad], [max(xs) + pad, max(ys) + pad]], [float(c) for c in delta])


def fillet_objects(refs):
    """PLAN-021 A3-24: the two object names behind a Fillet's picked edges (``"Line.Edge1"``...); the facade
    fillet takes two objects and rounds the first edge of each (``Draft.make_fillet``). Raises ``ValueError``
    unless two different objects were picked, each on its first edge."""
    names = []
    for ref in ([refs] if isinstance(refs, str) else list(refs or ())):
        name, _, sub = str(ref).strip().partition(".")
        if sub and sub != "Edge1":
            raise ValueError(tr(
                    "the Draft fillet rounds the first edge of a line, wire or arc; %s is %s") % (name, sub))
        if name and name not in names:
            names.append(name)
    if len(names) != 2:
        raise ValueError(tr("pick an edge on each of two lines, wires or arcs that meet at a corner"))
    return names


def nearest_end(points, picked):
    """PLAN-021 A3-23: the end (``"start"``/``"end"``) of a wire's world points nearest the picked point."""
    def gap(p):
        return sum((p[k] - picked[k]) ** 2 for k in range(3))

    return "start" if gap(points[0]) < gap(points[-1]) else "end"


def nearest_boundary(base, tip, crossings, tol=1e-6):
    """PLAN-021 A3-23: the boundary a wire end trims or extends to in one click. ``crossings`` maps each other
    object's name to where the line base -> tip, carried on, meets it. The pick is the crossing ahead of
    ``base`` nearest the ``tip`` (not the tip itself): `DRAFT.MODIFY` trim_extend's own rule, so the facade,
    given that boundary, lands on the same point. Returns ``(name, point)`` or None."""
    along = [tip[k] - base[k] for k in range(3)]
    best = None
    for name, points in crossings.items():
        for p in points:
            if sum((p[k] - base[k]) * along[k] for k in range(3)) <= tol:
                continue
            d = sum((p[k] - tip[k]) ** 2 for k in range(3)) ** 0.5
            if d > tol and (best is None or d < best[0]):
                best = (d, name, tuple(p))
    return None if best is None else (best[1], best[2])


def panel_widgets(cmd, bar):
    """BUG-2746: the panel forms of the running Draft tool *cmd*: Draft's shared task panel (``bar``, the
    ``draftToolBar``) while *cmd* owns it, and the ``form`` of the tool's own task panel (OrthoArray's ``ui``,
    Scale's ``task``...)."""
    widgets = []
    if bar is not None and getattr(bar, "sourceCmd", None) is cmd and getattr(bar, "isTaskOn", False):
        widgets.append(getattr(bar, "baseWidget", None))
    for name in ("ui", "task", "taskd", "taskpanel"):
        panel = getattr(cmd, name, None)
        if panel is None or panel is bar:
            continue
        form = getattr(panel, "form", None)
        widgets.extend(form if isinstance(form, (list, tuple)) else [form])
    return [w for w in widgets if w is not None]


def drop_dialog_closes(entries):
    """BUG-2746: Draft's queued steps (``todo.ToDo.itinerary``, ``(function, argument)`` pairs) without the
    ``closeDialog`` calls: a tool finished by FoamCAD must not close the dialog shown after it."""
    return [entry for entry in entries if getattr(entry[0], "__name__", "") != "closeDialog"]


class NoDialog:
    """BUG-2746: ``FoamGui.Control`` as a finishing Draft tool sees it when the dialog on screen is not its own:
    no active dialog, and closing does nothing. Everything else is the real one."""

    def __init__(self, control):
        self._control = control

    def __getattr__(self, name):
        return getattr(self._control, name)

    def activeDialog(self):  # noqa: N802 - FoamGui API
        return False

    def activeTaskDialog(self):  # noqa: N802 - FoamGui API
        return None

    def closeDialog(self):  # noqa: N802 - FoamGui API
        return None


class ClosingControl:
    """BUG-2746: ``FoamGui.Control`` whose ``closeDialog`` also runs *after_close* once the dialog is gone, so a
    Draft tool whose panel a script closed has ended when the call returns. Everything else is the real one."""

    def __init__(self, control, after_close):
        self._control, self._after_close = control, after_close

    def __getattr__(self, name):
        return getattr(self._control, name)

    def closeDialog(self):  # noqa: N802 - FoamGui API
        result = self._control.closeDialog()
        self._after_close()
        return result


def scaled_radius(remembered, lengths):
    """BUG-2774: the Fillet card's starting radius. The remembered radius while it fits the picked edges, else a
    quarter of the shortest picked edge on a 1-2-5 step (two 20 mm lines: 5 mm, not Draft's 100 mm)."""
    lengths = [float(n) for n in lengths if n and float(n) > 0]
    if not lengths or remembered < 0.5 * min(lengths):
        return remembered
    target = 0.25 * min(lengths)
    decade = 10.0 ** math.floor(math.log10(target))
    step = max(s for s in (1.0, 2.0, 5.0, 10.0) if s * decade <= target * (1 + 1e-9))
    return step * decade


#: BUG-3356 (W7-X3): the stock multi-point Draft tools whose finish() commits the points picked so far.
MULTI_POINT_TOOLS = ("Wire", "BSpline", "BezCurve", "CubicBezCurve")


def working_plane_message(aligned, axis=None, position=None):
    """BUG-3363 (W7-X7): the status line after Working Plane took the plane from the selection (*aligned*) or could
    not."""
    if not aligned:
        return tr("Working plane: the selection cannot define a plane (select 3 vertices, a planar face or one "
                  "object); nothing changed. Clear the selection to open Working Plane Setup instead.")
    text = lambda v: ", ".join("%g" % round(c, 4) for c in v)  # noqa: E731
    return tr("Working plane: aligned to the selection (normal {axis}, through {position} mm). Clear the "
              "selection to open Working Plane Setup instead.").format(axis=text(axis), position=text(position))


def drop_unfinished(cmd):
    """BUG-3356 (W7-X3): Esc cancels a Polyline, B-spline or Bezier being drawn: its picked points are dropped so
    the finish() that Esc runs commits nothing (stock made the object from them, one undo step; D9: Esc leaves 0).
    Finish, Close and the last click still make it. Returns whether points were dropped."""
    names = {klass.__name__ for klass in type(cmd).__mro__}
    if not names.intersection(MULTI_POINT_TOOLS) or not getattr(cmd, "node", None):
        return False
    cmd.node = []
    return True


def fillet_picks(selection):
    """BUG-3355 (W7-X3): the Fillet card's starting edge picks from *selection* ((object name, sub-element names,
    has edges) per selected object): each picked edge as "Name.EdgeN", a whole object with edges as its first
    edge "Name.Edge1" (the edge Draft's fillet rounds); two at most."""
    picks = []
    for name, subs, has_edges in selection:
        edges = ["%s.%s" % (name, sub) for sub in subs if sub.startswith("Edge")]
        picks.extend(edges if edges or subs else (["%s.Edge1" % name] if has_edges else []))
    return picks[:2]


def fillet_params(values):
    """PLAN-021 A3-24: the Fillet card's values as ``DRAFT.MODIFY`` fillet parameters, the radius in mm (the
    caller makes it a Quantity). Raises ``ValueError`` when unusable."""
    radius = values.get("radius", 0.0)
    if hasattr(radius, "unit"):
        from foamcad.cad.units import to_mm  # noqa: PLC0415

        radius = to_mm(radius)
    radius = float(radius or 0.0)
    if radius <= 0.0:
        raise ValueError(tr("the radius must be more than zero"))
    return {"action": "fillet", "objects": fillet_objects(values.get("edges", ())), "radius": radius,
            "chamfer": bool(values.get("chamfer", False)), "delete": bool(values.get("delete", False))}


#: BUG-3365: the New Layer card's colour choices ([r, g, b], each 0 to 1); "Default" leaves Draft's preference.
LAYER_COLOURS = {"Default": None, "Black": (0.0, 0.0, 0.0), "Grey": (0.5, 0.5, 0.5), "White": (1.0, 1.0, 1.0),
                 "Red": (0.8, 0.0, 0.0), "Orange": (1.0, 0.5, 0.0), "Yellow": (0.9, 0.8, 0.0),
                 "Green": (0.0, 0.6, 0.0), "Cyan": (0.0, 0.7, 0.8), "Blue": (0.0, 0.2, 0.9),
                 "Magenta": (0.8, 0.0, 0.8)}


def new_layer_params(values):
    """PLAN-021 A3-22: the New Layer card's values as ``DRAFT.LAYER`` create parameters. Raises ``FieldRefusal``
    (beside its field, BUG-3365) on an empty name or a line width that is not positive. A colour other than
    "Default" is passed as ``line_color`` / ``shape_color``."""
    name = str(values.get("name", "") or "").strip()
    if not name:
        raise FieldRefusal("name", tr("type a name for the layer"))
    width = float(values.get("line_width", 2.0) or 0.0)
    if width <= 0.0:
        raise FieldRefusal("line_width", tr("the line width must be more than zero"))
    params = {"action": "create", "name": name, "line_width": width}
    for field, key in (("line_colour", "line_color"), ("face_colour", "shape_color")):
        colour = LAYER_COLOURS.get(str(values.get(field) or "Default"))
        if colour is not None:
            params[key] = list(colour)
    return params


def layer_at(names, row):
    """A3-22: the object name of the Layer Manager row ``row`` (``names`` are the rows' name-column tooltips,
    empty for a row not created yet); "" when there is none."""
    return names[row] if 0 <= row < len(names) and names[row] else ""


def layer_lock_states(objects):
    """PLAN-021 layer lock: {object name: pickable} for the children of every Draft layer that has a lock state
    (``DRAFT.LAYER`` lock / unlock added its ``Locked``); layers never locked are left out."""
    states = {}
    for layer in objects:
        if hasattr(getattr(layer, "Proxy", None), "addObject") and "Locked" in getattr(layer, "PropertiesList", ()):
            for child in getattr(layer, "Group", ()) or ():
                states[child.Name] = states.get(child.Name, True) and not layer.Locked
    return states
