# SPDX-License-Identifier: LGPL-2.1-or-later
"""Material operations: ``CAD.MATERIAL.SET``, ``CAD.MATERIAL.LIST``, ``CAD.MATERIAL.FLUID.SET`` and
``CAD.MATERIAL.USER.SET``.

PLAN-034 R4b (D8): FoamCAD's material library (``material_library``) is the one source of material data.
``CAD.MATERIAL.SET`` with a library id, or one of the 18 names of FoamCAD's earlier table, gives the parts
that material: name, id and density on the part, as CAD.PART.PROPERTIES.SET stores them, so the BOM, the
mass figures and the hand-off read the same id and density. ``CAD.MATERIAL.LIST`` searches the library
(read only). ``CAD.MATERIAL.FLUID.SET`` records the domain fluid's id on the document for the FoamMesh /
FoamFlow hand-off.
``CAD.MATERIAL.USER.SET`` adds or changes a material in the user's own folder (BUG-4719).

PLAN-024 4-D (BUG-3186), kept for appearance: any other ``material`` names a stock material card, by its
UUID or its name (a name several cards share is refused with their UUIDs), which becomes the
``ShapeMaterial`` of every object, as the stock Material task panel writes it
(``DlgMaterialImp::onMaterialSelected``). Objects without ``ShapeMaterial`` are refused there, as the panel
leaves them unchanged. A name that is no card either is tried as a library name only one material has.
"""

from __future__ import annotations

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.params import input_error
from . import material_library
from .handlers import GeometryError, _object, _require
from .material_names import DOMAIN_FLUID_NAME_PROPERTY, DOMAIN_FLUID_PROPERTY, STORE_OBJECT, domain_fluid
from .units import to_scalar
LIST_LIMIT = 50


def _manager():
    try:
        import Materials  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - only without the Material module
        raise GeometryError("the Material module is missing from this installation") from exc
    return Materials.MaterialManager()


def _card(manager, wanted: str):
    """The material card *wanted* names: a UUID, else a unique name (case-insensitive)."""
    cards = manager.Materials
    if wanted in cards:
        return manager.getMaterial(wanted)
    key = wanted.strip().lower()
    hits = [m for m in cards.values() if (m.Name or "").lower() == key]
    if len(hits) == 1:
        return manager.getMaterial(hits[0].UUID)
    if hits:
        raise input_error(GeometryError(
            f"{len(hits)} material cards are named {wanted!r}; give the UUID of one: "
            + ", ".join(f"{m.UUID} ({m.LibraryName})" for m in hits)))
    found = material_library.library().candidates(wanted)  # PLAN-034 R4b: a library name, when no card has it
    if len(found) == 1:
        return found[0]
    if found:
        raise input_error(GeometryError(
            f"{len(found)} library materials are named {wanted!r}; give the id of one: "
            + ", ".join(f"{e.id} ({e.category})" for e in found)))
    near = sorted(m.Name for m in cards.values() if m.Name and key[:4] in m.Name.lower())[:12]
    raise input_error(GeometryError(f"no library material or material card {wanted!r}"
                                    + (f"; similar cards: {', '.join(near)}" if near else "")
                                    # D-B091-4: the ribbon tool by name, the operation for an agent
                                    + "; CAD.MATERIAL.LIST (the Material tab) searches the library"))


def _names(ctx) -> list:
    raw = _require(ctx, "objects")
    names = [raw] if isinstance(raw, str) else list(raw or ())
    if not names:
        raise input_error(GeometryError("objects must name at least one object"))
    return [str(name) for name in names]


def library_entry(wanted: str):
    """The library material CAD.MATERIAL.SET takes before any stock card: an id, or an earlier FoamCAD name."""
    library = material_library.library()
    return library.get(wanted) or library.get(library.old_name_id(wanted) or "")


def _set_library_material(ctx: HandlerContext, names, entry, wanted: str) -> None:
    from .part_properties import (  # noqa: PLC0415 - part_properties imports this family's helpers
        MATERIAL_PROPERTY, _paint, _parts, part_mass_kg, part_properties, write_material)
    from .handlers import _record  # noqa: PLC0415

    parts = _parts(ctx, names)
    paint = bool(ctx.command.params.get("apply_appearance"))
    if paint and entry.colour is None:
        raise input_error(GeometryError(
            f"CAD.MATERIAL.SET: the library has no colour for {entry.id} ({entry.name}); set the colour with "
            "CAD.APPEARANCE.SET"))
    # the name the part shows: what was typed when that is a name of the material, else its label
    typed = wanted.strip()
    named = typed.casefold() != entry.id.casefold() and (
        entry.answers_to(typed) or material_library.library().old_name_id(typed) == entry.id)
    text = typed if named else entry.label
    previous, rows, painted = {}, [], []
    for part in parts:
        before = part_properties(part)
        previous[part.Name] = str(getattr(part, MATERIAL_PROPERTY, "") or "")
        write_material(part, text, entry)
        if paint:
            painted += _paint(part, entry.colour)
        if part_properties(part) != before:
            _record(ctx, part, created=False)
        rows.append({"part": part.Name, **part_properties(part), "mass_kg": part_mass_kg(part)})
    if entry.density_kg_m3 is None:
        ctx.warnings.append(f"CAD.MATERIAL.SET: {entry.id} has no density in the library "
                            f"({entry.note or 'not in its source'}), so the parts have no mass")
    ctx.artifacts.append(OperationArtifact(kind="material", payload={
        "material": text, "id": entry.id, "library": material_library.SCHEMA,
        "objects": [p.Name for p in parts], "previous": previous, "density": entry.density_kg_m3,
        "density_text": entry.density_text(), "record": entry.record(), "parts": rows, "painted": painted}))


def set_material(ctx: HandlerContext) -> None:
    """CAD.MATERIAL.SET: ``material`` on every object in ``objects``.

    A library id or an earlier FoamCAD name: the part's material, id and density (the library route). Anything
    else: a stock card (UUID or name), which becomes the ``ShapeMaterial``; then a library name one material has.
    """
    names = _names(ctx)
    wanted = str(_require(ctx, "material"))
    entry = library_entry(wanted)
    if entry is not None:
        _set_library_material(ctx, names, entry, wanted)
        return
    if ctx.command.params.get("apply_appearance"):
        raise input_error(GeometryError("CAD.MATERIAL.SET: apply_appearance is for a library material (its "
                                        "library colour); a stock card already is the appearance"))
    card = _card(_manager(), wanted)
    if isinstance(card, material_library.Entry):
        _set_library_material(ctx, names, card, wanted)
        return
    objects = []
    for name in names:
        obj = _object(ctx, name)
        if "ShapeMaterial" not in obj.PropertiesList:
            raise input_error(GeometryError(f"{obj.Name} ({obj.TypeId}) has no ShapeMaterial; the Material panel "
                                            "cannot set it either"))
        if obj not in objects:
            objects.append(obj)
    previous = {}
    for obj in objects:
        previous[obj.Name] = obj.ShapeMaterial.Name
        obj.ShapeMaterial = card
        ctx.modified.append(EntityRef("object", obj.Name))
    ctx.artifacts.append(OperationArtifact(kind="material", payload={
        "material": card.Name, "uuid": card.UUID, "library": card.LibraryName,
        "objects": [o.Name for o in objects], "previous": previous,
        "density": card.PhysicalProperties.get("Density")}))


def list_materials(ctx: HandlerContext) -> None:
    """CAD.MATERIAL.LIST: search FoamCAD's material library (read only).

    ``id`` gives one material; else ``search`` (words of the id, name, aliases or class; empty lists all) and
    ``kind`` ("solid" or "fluid") filter it, best match first, ``limit`` rows (default 50). Each row has the
    density with its source; a fluid's values are at the library's state (20 °C, 1 atm).
    """
    params = ctx.command.params
    library = material_library.library()
    kind = params.get("kind")
    if kind is not None and kind not in material_library.KINDS:
        raise input_error(GeometryError("CAD.MATERIAL.LIST: kind must be 'solid' or 'fluid'"))
    limit = params.get("limit")
    limit = LIST_LIMIT if limit is None else int(limit)
    if limit < 1:
        raise input_error(GeometryError("CAD.MATERIAL.LIST: limit must be 1 or more"))
    if params.get("id") is not None:
        found = library.get(str(params["id"]))
        if found is None:
            raise input_error(GeometryError(f"CAD.MATERIAL.LIST: no library material with id {params['id']!r}"))
        hits = [found]
    else:
        hits = library.search(str(params.get("search") or ""), kind)
    ctx.artifacts.append(OperationArtifact(kind="materials", payload={
        "count": len(hits), "materials": [e.record() for e in hits[:limit]],
        "library": {"schema": material_library.SCHEMA, "state": dict(library.state),
                    "foamflow_version": library.foamflow_version, "materials": len(library.entries),
                    "user_folder": str(library.user_folder) if library.user_folder else "",
                    "notes": list(library.notes)},
        "domain_fluid": domain_fluid(ctx.document)}))


def _fluid_store(document):
    """The hidden object that holds the domain fluid, made on first use (as the camera store, BUG-3070)."""
    store = document.getObject(STORE_OBJECT)
    if store is None:
        store = document.addObject("App::FeaturePython", STORE_OBJECT)
        store.Label = "FoamCAD materials"
        try:
            store.Visibility = False
        except Exception:  # noqa: BLE001 - a stand-in object
            pass
        view = getattr(store, "ViewObject", None)
        if view is not None:
            try:
                view.ShowInTree = False
            except Exception:  # noqa: BLE001 - cosmetic only
                pass
    for prop, what in ((DOMAIN_FLUID_PROPERTY, "Library id"), (DOMAIN_FLUID_NAME_PROPERTY, "Name")):
        if prop in (getattr(store, "PropertiesList", None) or ()):
            continue
        store.addProperty("App::PropertyString", prop, "FoamCAD",
                          what + " of the domain fluid (CAD.MATERIAL.FLUID.SET; do not edit)")
        try:
            store.setPropertyStatus(prop, "Hidden")
        except Exception:  # noqa: BLE001 - cosmetic only
            pass
    return store


def set_domain_fluid(ctx: HandlerContext) -> None:
    """CAD.MATERIAL.FLUID.SET: record the domain fluid (``fluid``: a library id or name; "" or "none" clears it).

    The id is kept in the document (a hidden object, so the change is one undo step and is saved with the
    file) and written into the FoamMesh hand-off, where a fluid region with no material of its own reads it.
    """
    wanted = str(_require(ctx, "fluid")).strip()
    document = ctx.document
    if document is None:
        raise GeometryError("CAD.MATERIAL.FLUID.SET: no document is open")
    previous = domain_fluid(document)
    entry = None
    if wanted and wanted.casefold() != "none":
        library = material_library.library()
        found = [e for e in library.candidates(wanted) if e.kind == "fluid"] or library.candidates(wanted)
        if len(found) > 1:
            raise input_error(GeometryError(
                f"CAD.MATERIAL.FLUID.SET: {len(found)} library materials are named {wanted!r}; give the id of "
                "one: " + ", ".join(f"{e.id} ({e.category})" for e in found)))
        if not found:
            raise input_error(GeometryError(f"CAD.MATERIAL.FLUID.SET: no library material {wanted!r}; "
                                            "CAD.MATERIAL.LIST kind='fluid' searches the fluids"))
        entry = found[0]
        if entry.kind != "fluid":
            raise input_error(GeometryError(f"CAD.MATERIAL.FLUID.SET: {entry.id} ({entry.name}) is a solid; the "
                                            "domain fluid is a fluid of the library"))
    ident = entry.id if entry is not None else ""
    name = entry.name if entry is not None else ""
    if previous != ident or name != str(getattr(document.getObject(STORE_OBJECT), DOMAIN_FLUID_NAME_PROPERTY, "") or ""):
        store = _fluid_store(document)
        setattr(store, DOMAIN_FLUID_PROPERTY, ident)
        setattr(store, DOMAIN_FLUID_NAME_PROPERTY, name)
        try:
            store.purgeTouched()  # nothing recomputes from the store
        except Exception:  # noqa: BLE001
            pass
    if entry is not None and entry.density_kg_m3 is None:
        ctx.warnings.append(f"CAD.MATERIAL.FLUID.SET: {entry.id} has no values at {entry.state} "
                            f"({entry.note or 'not in its source'})")
    ctx.artifacts.append(OperationArtifact(kind="domain_fluid", payload={
        "fluid": ident, "previous": previous, "changed": previous != ident,
        "record": entry.record() if entry is not None else None,
        "density_text": entry.density_text() if entry is not None else ""}))


def _number(value):
    return None if value is None else float(to_scalar(value, bare_ok=True))


def set_user_material(ctx: HandlerContext) -> None:
    """CAD.MATERIAL.USER.SET: add or change a material of the user's own folder (never the shipped library).

    ``name``, ``density`` (kg/m³) and ``kind`` ("solid", the default, or "fluid") make the record. Its id is
    made from the name (``material_library.user_material_slot``: never the id or the file of another material), and
    the same name again changes that material; ``id`` names the one to change, which may give it a new name. ``source`` says where the values come
    from; a fluid may give ``viscosity`` (Pa·s), ``specific_heat`` (J/(kg·K)) and ``conductivity`` (W/(m·K)).
    The file is user data outside the model: no undo step, and a dry run writes nothing.
    """
    params = ctx.command.params
    kind = params.get("kind") or "solid"
    fluid = {"mu": _number(params.get("viscosity")), "cp": _number(params.get("specific_heat")),
             "kappa": _number(params.get("conductivity"))}
    folder = material_library.default_user_folder()
    try:
        record = material_library.user_material_record(
            _require(ctx, "name"), kind, _number(_require(ctx, "density")), params.get("source") or "",
            fluid=fluid if kind == "fluid" else None)
        ident = params.get("id")
        old = None
        if folder is not None:
            record["id"], _file, old = material_library.user_material_slot(folder, record["name"], ident)
        path = None if ctx.dry_run else material_library.save_user_material(folder, record, ident)
    except material_library.MaterialError as exc:
        raise input_error(GeometryError(f"CAD.MATERIAL.USER.SET: {exc}")) from exc
    except OSError as exc:
        raise GeometryError(f"CAD.MATERIAL.USER.SET: the material file could not be written: {exc}") from exc
    entry = material_library.library().get(record["id"]) if path is not None else None
    if entry is not None and old is not None and old.name != entry.name:
        ctx.warnings.append(f"CAD.MATERIAL.USER.SET: your material '{old.name}' ({old.id}) was changed; its name is "
                            f"now '{entry.name}'")
    note = material_library.name_note(entry)
    if note:
        ctx.warnings.append(note)
    # D-B091-3: the written file is the artifact's path, so the panel says where it was saved (D-B036-6's
    # written-file line) instead of "No change"
    ctx.artifacts.append(OperationArtifact(kind="user_material", path=str(path) if path is not None else "", payload={
        "id": record["id"], "path": str(path) if path is not None else "",
        "folder": str(folder) if folder else "", "replaced": old is not None, "saved": path is not None,
        "record": entry.record() if entry is not None else None,
        "density_text": entry.density_text() if entry is not None else ""}))


MATERIAL_HANDLERS = {"CAD.MATERIAL.SET": set_material, "CAD.MATERIAL.LIST": list_materials,
                     "CAD.MATERIAL.FLUID.SET": set_domain_fluid, "CAD.MATERIAL.USER.SET": set_user_material}
