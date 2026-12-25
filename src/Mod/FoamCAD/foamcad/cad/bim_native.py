# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-D (BUG-3008, lane 3-G 6b cells): the stock BIM grid and IFC buttons as facade operations.

- ``CAD.BIM.AXIS``             Axis (Arch_Axis): a set of parallel axes, ``Arch.makeAxis`` with the count, spacing
                               (or each distance), angles, length and placement the axis object's properties take
- ``CAD.BIM.AXIS_SYSTEM``      Axis System (Arch_AxisSystem): ``Arch.makeAxisSystem`` over the named axes
- ``CAD.BIM.CLASSIFICATION``   Classification (BIM_Classification): the classification code of elements, written as
                               the dialog writes it (``StandardCode``, or the ``Classification`` IFC property of a
                               native IFC object), and optionally a new label
- ``CAD.BIM.IFC_PROPERTIES``   IFC Properties (BIM_IfcProperties): add, change or remove entries of an element's
                               ``IfcProperties`` map ("name;;pset" -> "type;;value", the dialog's own encoding)
- ``CAD.BIM.IFC_ELEMENTS``     IFC Elements (BIM_IfcElements): the IFC class and material of several elements

Levels & Views (BIM_Views) is a manager dock over objects that already have typed routes (CAD.BIM.LEVEL,
CAD.OBJECT.RENAME, CAD.VISIBILITY.SET, document_inspect); it gets no operation of its own.
"""

from __future__ import annotations

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.params import input_error
from .bim_ops import _arch, _finish_unclassed, _mm, _named, _opt, _point, ifc_class
from .handlers import GeometryError, _doc, _object, _record, _require
from .units import to_deg

def ifc_value_types() -> list:
    """The IFC value types the IFC Properties dialog offers in its type column (ArchIFCSchema.IfcTypes)."""
    try:
        import ArchIFCSchema  # noqa: PLC0415

        return list(ArchIFCSchema.IfcTypes.keys())
    except (ImportError, AttributeError):  # the dialog's own fallback
        import ArchComponent  # noqa: PLC0415

        return list(ArchComponent.SimplePropertyTypes) + list(ArchComponent.MeasurePropertyTypes)


def _objects(ctx: HandlerContext, key: str = "objects") -> list:
    raw = _require(ctx, key)
    names = [raw] if isinstance(raw, str) else list(raw or ())
    if not names:
        raise input_error(GeometryError(f"{key} must name at least one object"))
    out = []
    for name in names:
        obj = _object(ctx, str(name))
        if obj not in out:
            out.append(obj)
    return out


def _angle(value) -> float:
    if isinstance(value, bool):
        raise GeometryError(f"an angle cannot be {value!r}")
    return float(value) if isinstance(value, (int, float)) else to_deg(value)


def create_axis(ctx: HandlerContext) -> None:
    """CAD.BIM.AXIS: ``count`` parallel axes ``spacing`` apart (or at ``distances``), each ``length`` long."""
    app, doc, Arch = _arch(ctx)
    params = ctx.command.params
    distances = params.get("distances")
    if distances is not None:
        steps = [_mm(v) for v in (distances if isinstance(distances, (list, tuple)) else [distances])]
        if not steps:
            raise input_error(GeometryError("distances must list at least one value"))
        if any(s < 0 for s in steps[1:]):
            raise input_error(GeometryError("distances after the first must not be negative"))
        count = len(steps)
    else:
        count = int(params.get("count", 1))
        if count < 1:
            raise input_error(GeometryError(f"count must be at least 1, got {count}"))
        spacing = _mm(params.get("spacing", 1000.0))
        if spacing <= 0 and count > 1:
            raise input_error(GeometryError("spacing must be positive"))
        steps = [0.0] + [spacing] * (count - 1)
    angles = params.get("angles")
    turns = [0.0] * count if angles is None else [_angle(a) for a in angles]
    if len(turns) != count:
        raise input_error(GeometryError(f"angles must give one angle per axis ({count}), got {len(turns)}"))
    axis = Arch.makeAxis(count, steps[1] if count > 1 else 1000.0)
    axis.Distances = steps
    axis.Angles = turns
    length = params.get("length")
    if length is not None:
        if _mm(length) <= 0:
            raise input_error(GeometryError("length must be positive"))
        axis.Length = _mm(length)
    origin = _point(_opt(ctx, "origin", [0, 0, 0]), "origin")
    axis.Placement = app.Placement(app.Vector(*origin), app.Rotation(app.Vector(0, 0, 1), _angle(params.get("yaw", 0))))
    _finish_unclassed(ctx, axis, "axis", params.get("label"), _named(ctx, "level"),
                      {"count": count, "distances_mm": steps, "angles_deg": turns, "length_mm": float(axis.Length)})


def create_axis_system(ctx: HandlerContext) -> None:
    """CAD.BIM.AXIS_SYSTEM: an axis system over ``axes`` (Arch Axis objects only, as the stock command insists)."""
    app, doc, Arch = _arch(ctx)
    axes = _objects(ctx, "axes")
    import Draft  # noqa: PLC0415 - Draft.getType names the Arch proxy type

    wrong = [a.Name for a in axes if Draft.getType(a) != "Axis"]
    if wrong:
        raise input_error(GeometryError(f"an axis system takes axes only; not axes: {', '.join(wrong)}"))
    system = Arch.makeAxisSystem(axes)
    _finish_unclassed(ctx, system, "axis_system", ctx.command.params.get("label"), _named(ctx, "level"),
                      {"axes": [a.Name for a in axes]})


def set_classification(ctx: HandlerContext) -> None:
    """CAD.BIM.CLASSIFICATION: ``code`` as the classification of ``objects`` ("" clears it), and ``label``."""
    _doc(ctx)
    params = ctx.command.params
    objects = _objects(ctx)
    code = params.get("code")
    label = params.get("label")
    if code is None and label in (None, ""):
        raise input_error(GeometryError("CAD.BIM.CLASSIFICATION: nothing to change (give code or label)"))
    if label not in (None, "") and len(objects) != 1:
        raise input_error(GeometryError("label renames one object; give a single object with it"))
    changed = []
    for obj in objects:
        props = obj.PropertiesList
        if code is not None:
            if "StandardCode" in props:
                obj.StandardCode = str(code)
            elif "IfcClass" in props:
                if "Classification" not in props:
                    obj.addProperty("App::PropertyString", "Classification", "IFC", locked=True)
                obj.Classification = str(code)
            else:
                raise input_error(GeometryError(
                    f"{obj.Name} takes no classification (it is not a BIM element: no StandardCode or IfcClass)"))
        if label not in (None, ""):
            obj.Label = str(label)
        changed.append(obj)
    _doc(ctx).recompute()
    for obj in changed:
        ctx.modified.append(EntityRef("object", obj.Name))
    ctx.artifacts.append(OperationArtifact(kind="bim_classification", payload={
        "objects": [o.Name for o in changed], "code": code,
        "codes": {o.Name: getattr(o, "StandardCode", getattr(o, "Classification", None)) for o in changed},
        "label": changed[0].Label if label not in (None, "") else None}))


def set_ifc_properties(ctx: HandlerContext) -> None:
    """CAD.BIM.IFC_PROPERTIES: ``set`` entries [{name, pset, type, value}] and ``remove`` names in the
    IfcProperties map of ``objects``, as the IFC Properties dialog writes them."""
    _doc(ctx)
    params = ctx.command.params
    objects = _objects(ctx)
    entries, removed = params.get("set") or [], params.get("remove") or []
    if isinstance(entries, dict):
        entries = [entries]
    if isinstance(removed, str):
        removed = [removed]
    if not entries and not removed:
        raise input_error(GeometryError("CAD.BIM.IFC_PROPERTIES: nothing to change (give set or remove)"))
    known = ifc_value_types() if entries else []
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("name") or not entry.get("pset"):
            raise input_error(GeometryError(f"each set entry needs name and pset; got {entry!r}"))
        if entry.get("type", "IfcLabel") not in known:
            raise input_error(GeometryError(f"type {entry.get('type')!r} is not an IFC value type the dialog offers "
                                            f"(IfcLabel, IfcReal, IfcLengthMeasure, ...)"))
        if ";;" in str(entry["name"]) + str(entry["pset"]) + str(entry.get("value", "")):
            raise input_error(GeometryError("';;' separates the stored fields and cannot be in a name, pset or value"))
    result = {}
    for obj in objects:
        if "IfcClass" in obj.PropertiesList:
            raise input_error(GeometryError(
                f"{obj.Name} is a native IFC object: its property sets live in the IFC file (edit them with "
                f"CAD.FEATURE.SET on the pset property)"))
        if "IfcProperties" not in obj.PropertiesList:
            if "IfcType" not in obj.PropertiesList:
                raise input_error(GeometryError(f"{obj.Name} is not a BIM element (it has no IFC class)"))
            # the stock dialog adds it under a misspelt name ('IfcPRoperties'); the Arch objects read IfcProperties
            obj.addProperty("App::PropertyMap", "IfcProperties", "IFC", "IFC properties of this object", locked=True)
        props = dict(obj.IfcProperties) if isinstance(obj.IfcProperties, dict) else None
        if props is None:
            raise input_error(GeometryError(f"{obj.Name} has old-style IfcProperties the dialog cannot update either"))
        for name in removed:
            keys = [k for k in props if k.split(";;")[0] == str(name)]
            if not keys:
                raise input_error(GeometryError(f"{obj.Name} has no IFC property {name!r} to remove"))
            for key in keys:
                del props[key]
        for entry in entries:
            for key in [k for k in props if k.split(";;")[0] == str(entry["name"])]:
                del props[key]
            props[f"{entry['name']};;{entry['pset']}"] = f"{entry.get('type', 'IfcLabel')};;{entry.get('value', '')}"
        obj.IfcProperties = props
        ctx.modified.append(EntityRef("object", obj.Name))
        result[obj.Name] = dict(obj.IfcProperties)
    _doc(ctx).recompute()
    ctx.artifacts.append(OperationArtifact(kind="bim_ifc_properties", payload={"properties": result}))


def set_ifc_elements(ctx: HandlerContext) -> None:
    """CAD.BIM.IFC_ELEMENTS: ``elements`` [{object, ifc_type, material}] changed together, one undo step."""
    doc = _doc(ctx)
    rows = _require(ctx, "elements")
    rows = [rows] if isinstance(rows, dict) else list(rows or ())
    if not rows:
        raise input_error(GeometryError("elements must list at least one {object, ifc_type, material}"))
    done = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("object"):
            raise input_error(GeometryError(f"each element needs object; got {row!r}"))
        obj = _object(ctx, str(row["object"]))
        ifc, material = row.get("ifc_type"), row.get("material")
        if ifc in (None, "") and material in (None, ""):
            raise input_error(GeometryError(f"{obj.Name}: give ifc_type or material"))
        change = {"object": obj.Name}
        if ifc not in (None, ""):
            role = "IfcRole" if "IfcRole" in obj.PropertiesList else "IfcType" if "IfcType" in obj.PropertiesList \
                else None
            if role is None:
                raise input_error(GeometryError(f"{obj.Name} is not a BIM element (it has no IFC class)"))
            allowed = list(obj.getEnumerationsOfProperty(role) or ())
            try:
                ifc = ifc_class(ifc, allowed, obj.Name)
            except GeometryError as exc:
                raise input_error(exc) from None
            setattr(obj, role, ifc)
            change["ifc_type"] = ifc
        if material not in (None, ""):
            if "Material" not in obj.PropertiesList:
                raise input_error(GeometryError(f"{obj.Name} takes no material"))
            mat = _object(ctx, str(material))
            import Draft  # noqa: PLC0415

            if Draft.getType(mat) not in ("Material", "MultiMaterial"):
                raise input_error(GeometryError(f"{mat.Name} is not an Arch material"))
            obj.Material = mat
            change["material"] = mat.Name
        ctx.modified.append(EntityRef("object", obj.Name))
        done.append(change)
    doc.recompute()
    ctx.artifacts.append(OperationArtifact(kind="bim_ifc_elements", payload={"elements": done}))


BIM_NATIVE_HANDLERS = {
    "CAD.BIM.AXIS": create_axis,
    "CAD.BIM.AXIS_SYSTEM": create_axis_system,
    "CAD.BIM.CLASSIFICATION": set_classification,
    "CAD.BIM.IFC_PROPERTIES": set_ifc_properties,
    "CAD.BIM.IFC_ELEMENTS": set_ifc_elements,
}
