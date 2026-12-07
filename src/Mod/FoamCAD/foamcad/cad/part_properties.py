# SPDX-License-Identifier: LGPL-2.1-or-later
"""D6 part properties: material library, density, appearance, custom property table.

CAD.PART.PROPERTIES.SET (R1-A25, R3-B16, R1-m129): beside CAD.PART.METADATA.SET (the BOM identity of a
part), this ties the part's material to a density the mass figures use and to the colour its bodies
show, and keeps a free-form custom property table (name -> text), all on the part so every occurrence
of it reads the same values. Stored as ``FoamCADMaterial`` (the BOM column CAD.PART.METADATA.SET also
writes), ``FoamCADDensity`` (kg/m^3, 0 = unknown) and ``FoamCADCustomProperties``.

CAD.OBJECT.RENAME (R1-m78): a label and a free-text comment (the object's Label2, shown as the tree
tooltip) on any object, through the facade so it is journalled and undoable. Folders are
CAD.GROUP.ASSIGN's.
"""

from __future__ import annotations

from ..facade.dispatch import HandlerContext
from . import materials

DENSITY_PROPERTY = "FoamCADDensity"
CUSTOM_PROPERTY = "FoamCADCustomProperties"
MATERIAL_PROPERTY = "FoamCADMaterial"
_OUTPUT_NO_RECOMPUTE = 8 | 16
#: The CAD.PART.METADATA.SET fields this op also takes, so one dialog commit is one undo step.
BOM_KEYS = ("part_number", "revision", "description", "fidelity", "mass_source")


def _helpers():
    from .handlers import GeometryError, _doc, _object, _record, _require  # noqa: PLC0415

    return GeometryError, _doc, _object, _record, _require


def part_properties(part) -> dict:
    """``{material, density_kg_m3, custom, library}`` read off a part (absent values: "", 0.0, {})."""
    material = str(getattr(part, MATERIAL_PROPERTY, "") or "")
    return {"material": material,
            "density_kg_m3": float(getattr(part, DENSITY_PROPERTY, 0.0) or 0.0),
            "custom": dict(getattr(part, CUSTOM_PROPERTY, None) or {}),
            "library": materials.lookup(material) is not None}


def object_metadata(obj) -> dict:
    """BUG-2476: what CAD.PART.METADATA.SET / PROPERTIES.SET and CAD.OBJECT.RENAME's comment wrote on `obj`.

    Only the values that are set: ``comment`` (Label2), the BOM fields (``description``, ``part_number``...),
    ``density_kg_m3`` and the ``custom`` table. {} when the object carries none.
    """
    from .assembly_export import METADATA_FIELDS  # noqa: PLC0415

    out = {}
    comment = str(getattr(obj, "Label2", "") or "")
    if comment:
        out["comment"] = comment
    for field, prop in METADATA_FIELDS.items():
        value = str(getattr(obj, prop, "") or "")
        if value:
            out[field] = value
    density = float(getattr(obj, DENSITY_PROPERTY, 0.0) or 0.0)
    if density > 0.0:
        out["density_kg_m3"] = density
    custom = dict(getattr(obj, CUSTOM_PROPERTY, None) or {})
    if custom:
        out["custom"] = custom
    return out


def part_mass_kg(part):
    """Mass of a part's solids at its stored density, or None when density or volume is unknown."""
    density = float(getattr(part, DENSITY_PROPERTY, 0.0) or 0.0)
    if density <= 0.0:
        return None
    from .assembly_operations import _is_container, _shown_tree  # noqa: PLC0415

    items = [i for i in _shown_tree(part) if not _is_container(i)
             and getattr(i, "Shape", None) is not None and not i.Shape.isNull() and i.Shape.Solids]
    top = [i for i in items if not any(parent in items for parent in i.InList)]
    if not top:
        return None
    from .volume import volume as adaptive_volume  # noqa: PLC0415 - BUG-299: Shape.Volume is wrong on long B-spline edges

    return materials.mass_kg(sum(abs(adaptive_volume(i.Shape)) for i in top), density)


def _ensure(part, kind, prop, doc, group="FoamCAD BOM"):
    if not hasattr(part, prop):
        part.addProperty(kind, prop, group, doc, _OUTPUT_NO_RECOMPUTE)


def _parts(ctx, names):
    from .assembly_operations import _linked_definition, _names  # noqa: PLC0415

    GeometryError = _helpers()[0]
    out = []
    for obj in _names(ctx, names, "objects"):
        part = _linked_definition(obj) if getattr(obj, "TypeId", "") in (
            "App::Link", "Assembly::AssemblyLink") else obj
        if part is None:
            raise GeometryError(f"{ctx.command.command_id}: {obj.Name} links nothing")
        out.append(part)
    return list(dict.fromkeys(out))


def _paint(part, colour) -> list:
    from .assembly_operations import (  # noqa: PLC0415
        COLOR_PROPERTY, TRANSPARENCY_PROPERTY, _is_container, _shown_tree, apply_appearance)

    bodies = [item for item in _shown_tree(part)
              if not _is_container(item) and getattr(item, "Shape", None) is not None]
    for obj in bodies:
        if not hasattr(obj, COLOR_PROPERTY):
            vobj = getattr(obj, "ViewObject", None)
            obj.addProperty("App::PropertyColor", COLOR_PROPERTY, "FoamCAD",
                            "Display colour set by CAD.APPEARANCE.SET", _OUTPUT_NO_RECOMPUTE)
            obj.addProperty("App::PropertyPercent", TRANSPARENCY_PROPERTY, "FoamCAD",
                            "Display transparency set by CAD.APPEARANCE.SET", _OUTPUT_NO_RECOMPUTE)
            setattr(obj, TRANSPARENCY_PROPERTY, int(getattr(vobj, "Transparency", 0) or 0))
        setattr(obj, COLOR_PROPERTY, tuple(colour))
    apply_appearance(bodies, force=True)
    return [obj.Name for obj in bodies]


def set_part_properties(ctx: HandlerContext) -> None:
    """CAD.PART.PROPERTIES.SET: material (library or typed), density, appearance, custom table."""
    from .assembly_operations import _emit  # noqa: PLC0415

    GeometryError, _doc, _object, _record, _require = _helpers()
    params = ctx.command.params
    if not any(params.get(k) is not None for k in (*BOM_KEYS, "material", "density", "custom", "apply_appearance")):
        raise GeometryError("CAD.PART.PROPERTIES.SET: give material, density, custom, apply_appearance "
                            "or a BOM field (" + ", ".join(BOM_KEYS) + ")")
    density = params.get("density")
    if density is not None:
        if isinstance(density, bool) or not isinstance(density, (int, float)) or density < 0:
            raise GeometryError("CAD.PART.PROPERTIES.SET: density must be a number of kg/m^3, 0 or more "
                                "(0 clears it)")
        density = float(density)
    material = None if params.get("material") is None else str(params["material"]).strip()
    custom = None
    if params.get("custom") is not None:
        try:
            custom = dict(params["custom"])
            materials.merge_custom({}, custom)  # validates the keys
        except (TypeError, ValueError) as exc:
            raise GeometryError(f"CAD.PART.PROPERTIES.SET: custom must be {{name: text}} ({exc})") from exc
    found = materials.lookup(material) if material else None
    parts = _parts(ctx, _require(ctx, "objects"))
    if params.get("apply_appearance"):
        for part in parts:
            if (found if material is not None else materials.lookup(getattr(part, MATERIAL_PROPERTY, ""))) is None:
                raise GeometryError(
                    f"CAD.PART.PROPERTIES.SET: apply_appearance needs a library material on {part.Name}; "
                    "known: " + ", ".join(materials.names()))
    if any(params.get(k) is not None for k in BOM_KEYS):
        from .assembly_operations import set_part_metadata  # noqa: PLC0415

        set_part_metadata(ctx)  # the same keys, the same transaction
    painted, results = [], []
    for part in parts:
        before = part_properties(part)
        if material is not None:
            _ensure(part, "App::PropertyString", MATERIAL_PROPERTY,
                    "BOM material set by CAD.PART.METADATA.SET")
            setattr(part, MATERIAL_PROPERTY, material)
        if material is not None or density is not None:
            _ensure(part, "App::PropertyFloat", DENSITY_PROPERTY,
                    "Density in kg/m^3 of the part's material (0 = unknown)")
        if material is not None and density is None:
            setattr(part, DENSITY_PROPERTY, found.density_kg_m3 if found else 0.0)
            if material and found is None:
                ctx.warnings.append(
                    f"CAD.PART.PROPERTIES.SET: {material!r} is not in the material library, so "
                    f"{part.Name} has no density; give density to set one")
        if density is not None:
            setattr(part, DENSITY_PROPERTY, density)
        if custom is not None:
            _ensure(part, "App::PropertyMap", CUSTOM_PROPERTY, "Custom property table (name -> text)")
            setattr(part, CUSTOM_PROPERTY, materials.merge_custom(getattr(part, CUSTOM_PROPERTY, None), custom))
        if params.get("apply_appearance"):
            painted += _paint(part, materials.lookup(getattr(part, MATERIAL_PROPERTY, "")).colour)
        if part_properties(part) != before:
            _record(ctx, part, created=False)
        results.append({"part": part.Name, **part_properties(part), "mass_kg": part_mass_kg(part)})
    _emit(ctx, "part_properties", parts=results, painted=painted)


def rename_object(ctx: HandlerContext) -> None:
    """CAD.OBJECT.RENAME: relabel an object and/or set its comment (Label2)."""
    from .assembly_operations import _emit  # noqa: PLC0415

    GeometryError, _doc, _object, _record, _require = _helpers()
    params = ctx.command.params
    obj = _object(ctx, str(_require(ctx, "object")))
    if params.get("label") is None and params.get("comment") is None:
        raise GeometryError("CAD.OBJECT.RENAME: give a label, a comment or both")
    changed = {}
    if params.get("label") is not None:
        label = str(params["label"]).strip()
        if not label:
            raise GeometryError("CAD.OBJECT.RENAME: label cannot be empty")
        taken = [o for o in _doc(ctx).Objects if o is not obj and o.Label == label]
        if taken:
            raise GeometryError(f"CAD.OBJECT.RENAME: label {label!r} is already used by {taken[0].Name}; "
                                "labels are unique in a document")
        if obj.Label != label:
            obj.Label = label
            changed["label"] = label
    if params.get("comment") is not None:
        comment = str(params["comment"])
        if obj.Label2 != comment:
            obj.Label2 = comment
            changed["comment"] = comment
    if changed:
        _record(ctx, obj, created=False)
    _emit(ctx, "object_rename", object=obj.Name, label=obj.Label, comment=obj.Label2, changed=changed)


PART_PROPERTY_HANDLERS = {
    "CAD.PART.PROPERTIES.SET": set_part_properties,
    "CAD.OBJECT.RENAME": rename_object,
}
