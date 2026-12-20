# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-D (BUG-2765 Draft half): typed operations for the Drafting tab's stock tools that had no MCP route.

- ``DRAFT.EDIT``             Draft Edit (Draft_Edit): move, insert or delete one node of a Draft wire, B-spline or
                             Bezier curve, the edit the stock tool makes by dragging a node or by its Add / Delete
                             point entries. A point is given in world coordinates, as the stock tool picks it.
- ``DRAFT.ANNOTATION_STYLE`` Annotation Styles (Draft_AnnotationStyleEditor): create, change, rename or delete a
                             named style in the document's Meta (``Draft_Style_<name>``, the JSON the editor writes),
                             or apply one to annotations (their AnnotationStyle view property, so a GUI session only).

Select Plane (Draft_SelectPlane) is DRAFT.DRAW's ``plane`` (``draft_2d.working_plane``): the working plane only
decides where the next object is drawn, so the typed route draws on it.
"""

from __future__ import annotations

import json

from ..facade.dispatch import HandlerContext
from ..facade.params import input_error
from .draft_2d import _draft, _vec, locked_layer
from .handlers import GeometryError, _doc, _foamcad, _object, _recompute

EDIT_ACTIONS = ("move", "insert", "delete")
#: Draft types whose nodes are their ``Points`` (what Draft Edit drags on these).
_NODE_TYPES = ("Wire", "BSpline", "BezCurve")
STYLE_ACTIONS = ("create", "update", "rename", "delete", "apply")
#: Draft's arrow types (draftutils.utils.ARROW_TYPES), in the editor's order.
ARROW_TYPES = ("Dot", "Circle", "Arrow", "Tick", "Tick-2", "None")
_META = "Draft_Style_"
#: Typed key -> (Draft style key, kind). The keys are draftutils.utils.get_default_annotation_style()'s.
STYLE_KEYS = {
    "arrow_size_start": ("ArrowSizeStart", "length"), "arrow_size_end": ("ArrowSizeEnd", "length"),
    "arrow_type_start": ("ArrowTypeStart", "arrow"), "arrow_type_end": ("ArrowTypeEnd", "arrow"),
    "decimals": ("Decimals", "int"), "dim_overshoot": ("DimOvershoot", "length"),
    "ext_lines": ("ExtLines", "length"), "ext_overshoot": ("ExtOvershoot", "length"),
    "font_name": ("FontName", "str"), "font_size": ("FontSize", "length"),
    "line_color": ("LineColor", "color"), "line_spacing": ("LineSpacing", "float"),
    "line_width": ("LineWidth", "int"), "scale_multiplier": ("ScaleMultiplier", "float"),
    "show_line": ("ShowLine", "bool"), "show_unit": ("ShowUnit", "bool"),
    "text_color": ("TextColor", "color"), "text_spacing": ("TextSpacing", "length"),
    "unit_override": ("UnitOverride", "str"),
    # M7 OD-5 (D-B080-5): FoamCAD's additions, kept in the same style JSON (Draft's editor ignores them); applied to
    # the annotations' FontName (Coin's "Family:Bold Italic") and the texts' Justification.
    "bold": ("FontBold", "bool"), "italic": ("FontItalic", "bool"), "justification": ("Justification", "justify"),
}
#: Text alignment (Draft Text's Justification).
JUSTIFICATIONS = ("Left", "Center", "Right")


def _params(ctx):
    return ctx.command.params


# ------------------------------------------------------------------ DRAFT.EDIT


def edit(ctx: HandlerContext) -> None:
    """DRAFT.EDIT: move node ``index`` of a Draft wire / B-spline / Bezier curve to ``point`` (world coordinates),
    insert ``point`` before node ``index``, or delete node ``index``. Circles, rectangles and the other parametric
    Draft objects keep their sizes as properties: CAD.FEATURE.SET changes those."""
    FoamApp = _foamcad()
    Draft = _draft()
    _doc(ctx)
    params = _params(ctx)
    name = params.get("object")
    if not name:
        raise input_error(GeometryError("DRAFT.EDIT requires parameter 'object'"))
    obj = _object(ctx, str(name))
    kind = Draft.get_type(obj)
    if kind not in _NODE_TYPES:
        raise GeometryError(f"DRAFT.EDIT: {obj.Name} is a Draft {kind or obj.TypeId}; its nodes are not points. "
                            "Draft Edit moves the nodes of a wire, B-spline or Bezier curve; change a parametric "
                            "object's sizes with CAD.FEATURE.SET")
    layer = locked_layer(obj)
    if layer is not None:
        raise GeometryError(f"DRAFT.EDIT: {obj.Name} is on locked layer {layer.Label}; unlock the layer first")
    action = params.get("action", "move")
    if action not in EDIT_ACTIONS:
        raise input_error(GeometryError(f"DRAFT.EDIT: action must be one of {', '.join(EDIT_ACTIONS)}"))
    points = list(obj.Points)
    index = params.get("index")
    if isinstance(index, bool) or not isinstance(index, int):
        raise input_error(GeometryError("DRAFT.EDIT requires an integer node index 'index'"))
    top = len(points) if action == "insert" else len(points) - 1
    if not 0 <= index <= top:
        raise input_error(GeometryError(f"DRAFT.EDIT: index must be 0 to {top} for {action} on {obj.Name} "
                                        f"({len(points)} nodes)"))
    closed = bool(getattr(obj, "Closed", False))
    if action == "delete":
        least = 3 if closed else 2
        if len(points) <= least:
            raise GeometryError(f"DRAFT.EDIT: {obj.Name} keeps at least {least} nodes; delete the object instead")
        del points[index]
    else:
        raw = params.get("point")
        if raw is None:
            raise input_error(GeometryError(f"DRAFT.EDIT: {action} needs 'point'"))
        local = obj.Placement.inverse().multVec(_vec(raw, "point", FoamApp))
        if action == "move":
            points[index] = local
        else:
            points.insert(index, local)
    for a, b in zip(points, points[1:] + ([points[0]] if closed else [])):
        if (b - a).Length < 1e-9 and kind == "Wire":
            raise GeometryError(f"DRAFT.EDIT: that {action} puts two nodes of {obj.Name} on the same point")
    obj.Points = points
    _recompute(ctx, obj)
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull() or not shape.isValid():
        raise GeometryError(f"DRAFT.EDIT: {obj.Name} cannot be built with that node {action}; nothing was changed")
    world = [obj.Placement.multVec(p) for p in obj.Points]
    # Not draft_2d._finish: it names and layers created objects, and an edit creates none.
    from ..facade.envelope import EntityRef, OperationArtifact  # noqa: PLC0415
    ctx.modified.append(EntityRef("object", obj.Name))
    ctx.artifacts.append(OperationArtifact(kind="draft_edit", payload={
        "objects": [obj.Name], "deleted": [], "action": action, "index": index, "nodes": len(world),
        "points_mm": [[round(c, 9) for c in p] for p in world]}))


# ------------------------------------------------------------------ DRAFT.ANNOTATION_STYLE


def _styles(doc) -> dict:
    meta = dict(getattr(doc, "Meta", {}) or {})
    return {key[len(_META):]: value for key, value in meta.items() if key.startswith(_META)}


def _default_style() -> dict:
    _draft()
    from draftutils import utils  # noqa: PLC0415 - Draft's own defaults (the editor's "new style" values)

    return {key: value[1] for key, value in utils.get_default_annotation_style().items()}


def _style_value(key, kind, value):
    from .units import to_mm  # noqa: PLC0415

    if kind == "length":
        return float(to_mm(value))
    if kind == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise input_error(GeometryError(f"{key} must be a number"))
        return float(value)
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise input_error(GeometryError(f"{key} must be a whole number of at least 0"))
        return int(value)
    if kind == "bool":
        if not isinstance(value, bool):
            raise input_error(GeometryError(f"{key} must be true or false"))
        return value
    if kind == "str":
        return str(value)
    if kind == "justify":
        if value not in JUSTIFICATIONS:
            raise input_error(GeometryError(f"{key} must be one of {', '.join(JUSTIFICATIONS)}"))
        return value
    if kind == "arrow":
        if value not in ARROW_TYPES:
            raise input_error(GeometryError(f"{key} must be one of {', '.join(ARROW_TYPES)}"))
        return ARROW_TYPES.index(value)
    # colour [r, g, b] 0..1 -> the packed RGBA integer the editor stores
    if not isinstance(value, (list, tuple)) or len(value) != 3 or \
            not all(isinstance(c, (int, float)) and not isinstance(c, bool) and 0 <= c <= 1 for c in value):
        raise input_error(GeometryError(f"{key} must be [r, g, b], each 0 to 1"))
    r, g, b = (int(round(c * 255)) for c in value)
    return (r << 24) | (g << 16) | (b << 8) | 0xFF


def font_face(name, bold=False, italic=False) -> str:
    """M7 OD-5: the font name Coin draws with: "Arial:Bold Italic", or the plain family when neither (a font
    without that face draws its regular one). Pure."""
    family = str(name or "").split(":")[0]
    face = " ".join(word for word, on in (("Bold", bold), ("Italic", italic)) if on)
    return f"{family}:{face}" if face else family


def _style_extras(vobj, style) -> None:
    """M7 OD-5: what Draft's own style propagation leaves out: bold / italic and a text's alignment."""
    props = getattr(vobj, "PropertiesList", ())
    if ("FontBold" in style or "FontItalic" in style) and "FontName" in props:
        vobj.FontName = font_face(style.get("FontName", vobj.FontName), style.get("FontBold"), style.get("FontItalic"))
    if "Justification" in style and "Justification" in props:
        vobj.Justification = style["Justification"]


def _annotations(doc, names=None):
    out = []
    for obj in doc.Objects:
        vobj = getattr(obj, "ViewObject", None)
        if vobj is not None and "AnnotationStyle" in getattr(vobj, "PropertiesList", ()):
            if names is None or obj.Name in names:
                out.append(obj)
    return out


def annotation_style(ctx: HandlerContext) -> None:
    """DRAFT.ANNOTATION_STYLE: the Annotation Styles editor as one operation.

    ``create`` a style from Draft's defaults plus the given keys, ``update`` keys of one, ``rename`` it
    (``new_name``; annotations that use it follow), ``delete`` it (annotations that use it fall back to no style),
    or ``apply`` it to ``objects`` (annotations: dimensions, texts, labels). The styles live in the document's Meta
    as the editor writes them, so they are saved with the document and the editor lists them."""
    doc = _doc(ctx)
    params = _params(ctx)
    action = params.get("action", "create")
    if action not in STYLE_ACTIONS:
        raise input_error(GeometryError(f"DRAFT.ANNOTATION_STYLE: action must be one of {', '.join(STYLE_ACTIONS)}"))
    name = str(params.get("name") or "").strip()
    if not name:
        raise input_error(GeometryError("DRAFT.ANNOTATION_STYLE requires a style 'name'"))
    styles = _styles(doc)
    given = {key: params[key] for key in STYLE_KEYS if params.get(key) is not None}
    if action != "rename" and params.get("new_name") is not None:
        raise input_error(GeometryError("new_name is for action 'rename'"))
    if action in ("rename", "delete", "apply") and given:
        raise input_error(GeometryError(f"style keys ({', '.join(sorted(given))}) are for create and update"))
    if action == "create" and name in styles:
        raise GeometryError(f"annotation style {name!r} already exists; use action 'update' to change it")
    if action != "create" and name not in styles:
        raise GeometryError(f"no annotation style {name!r} in {doc.Label}"
                            f"{' (it has: ' + ', '.join(sorted(styles)) + ')' if styles else ''}")
    if action == "update" and not given:
        raise input_error(GeometryError("update needs at least one style key to change"))
    meta = dict(doc.Meta or {})
    users = [o for o in _annotations(doc) if getattr(o.ViewObject, "AnnotationStyle", "") == name]
    payload = {"action": action, "style": name}
    if action in ("create", "update") and params.get("objects"):  # M7 OD-5: make or change it and apply, one step
        extra = _targets(ctx, doc, params.get("objects"))
        users += [o for o in extra if o not in users]
    if action in ("create", "update"):
        style = _default_style() if action == "create" else json.loads(styles[name])
        for key, value in given.items():
            draft_key, kind = STYLE_KEYS[key]
            style[draft_key] = _style_value(key, kind, value)
        meta[_META + name] = json.dumps(style)
        payload["values"] = style
    elif action == "rename":
        new = str(params.get("new_name") or "").strip()
        if not new:
            raise input_error(GeometryError("rename needs 'new_name'"))
        if new in styles:
            raise GeometryError(f"annotation style {new!r} already exists")
        meta[_META + new] = meta.pop(_META + name)
        payload["new_name"] = new
    elif action == "delete":
        del meta[_META + name]
    else:  # apply
        if not params.get("objects"):
            raise input_error(GeometryError("apply needs 'objects' (annotations)"))
        users = _targets(ctx, doc, params.get("objects"))
    if action != "apply":
        doc.Meta = meta
    choices = [""] + sorted(_styles(doc))
    for obj in users:  # the editor's propagation: the style list, then the style (or none once deleted)
        vobj = obj.ViewObject
        target = {"rename": payload.get("new_name"), "delete": ""}.get(action, name)
        vobj.AnnotationStyle = choices
        vobj.AnnotationStyle = target
        if target:
            _style_extras(vobj, json.loads((doc.Meta or {}).get(_META + target, "{}")))
    payload["objects"] = [o.Name for o in users]
    from ..facade.envelope import EntityRef, OperationArtifact  # noqa: PLC0415

    for obj in users:
        ctx.modified.append(EntityRef("object", obj.Name))
    ctx.artifacts.append(OperationArtifact(kind="draft_annotation_style", payload=payload))


def _targets(ctx, doc, names):
    names = [names] if isinstance(names, str) else list(names or ())
    from .display_properties import view_provider  # noqa: PLC0415

    targets = [_object(ctx, str(n)) for n in names]
    missing = [why for why in (view_provider(o)[1] for o in targets) if why]
    if missing:
        raise GeometryError("an annotation style is a display property of the annotation (its view object): "
                            "apply works in a GUI session only; create, update, rename and delete work headless"
                            f" ({missing[0]})")
    wrong = [o.Name for o in targets if o not in _annotations(doc, set(names))]
    if wrong:
        raise GeometryError(f"not annotations (no AnnotationStyle): {', '.join(wrong)}")
    return targets


DRAFT_NATIVE_HANDLERS = {
    "DRAFT.EDIT": edit,
    "DRAFT.ANNOTATION_STYLE": annotation_style,
}
