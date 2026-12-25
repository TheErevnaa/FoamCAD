# SPDX-License-Identifier: LGPL-2.1-or-later
"""Per-occurrence part configuration (PLAN-015 W4 H-7, BUG-1614).

A part document has one *active* configuration (PM-5): its parameter values, feature suppression and BOM
properties. Every ``App::Link`` occurrence of that part shows the active one, so two occurrences cannot show
two configurations. ``CAD.ASSEMBLY.OCCURRENCE.CONFIGURE`` lets an occurrence pin a named configuration of its
part instead:

* the configuration is evaluated on a disposable copy of the part document (``PARAM.CONFIG.ACTIVATE`` through
  that copy's own facade), so the part document itself is never touched and its active configuration stays;
* the evaluated solid is stored as a hidden ``Part::Feature`` *variant* in the assembly document, carrying the
  configuration's part number, description and material as the ``FoamCAD*`` BOM properties and an
  ``App::PropertyXLink`` back to the part (so Pack and Go and the BOM still see the part file);
* the occurrence is re-linked to the variant, its joints are re-attached by the same rules as Replace
  Component, and it records ``FoamCADConfiguration``. Occurrences that pin the same configuration share one
  variant; the BOM, mass, interference, drawings and STEP export read the variant like any other part.

A variant is a snapshot of the part as it was configured. Running the operation again with ``refresh`` (the
card's "Update from part") re-evaluates it. ``configuration=""`` re-links the occurrence to the part itself.
"""

from __future__ import annotations

from typing import Any

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact

CONFIG_PROPERTY = "FoamCADConfiguration"  # on the occurrence and on its variant: the configuration name
SOURCE_PROPERTY = "FoamCADConfigSource"  # on the variant: XLink to the part object
OPERATION_ID = "CAD.ASSEMBLY.OCCURRENCE.CONFIGURE"
_OUTPUT_NO_RECOMPUTE = 8 | 16


def _helpers():
    from .handlers import GeometryError, _doc, _record, _recompute, _require
    return GeometryError, _doc, _record, _recompute, _require


def is_variant(obj) -> bool:
    return (obj is not None and getattr(obj, "TypeId", "") == "Part::Feature"
            and SOURCE_PROPERTY in (getattr(obj, "PropertiesList", None) or ()))


def part_of(definition):
    """The part a (possibly variant) definition stands for."""
    if is_variant(definition):
        source = getattr(definition, SOURCE_PROPERTY, None)
        if source is not None:
            return source
    return definition


def configuration_of(occurrence) -> str:
    """The configuration an occurrence pins, '' when it follows its part's active one."""
    from .assembly_scale import definition as shown  # noqa: PLC0415 - imports this module

    definition = shown(occurrence, load=False)
    if is_variant(definition):
        return str(getattr(definition, CONFIG_PROPERTY, "") or "")
    return ""


def registry_of_document(document, regions=None):
    """The parameter registry persisted in *document* (None when it never registered a parameter).

    BUG-2985: *regions* is the running facade's region table when the part is in the document the command runs on:
    its registry is the live one, while the document's saved copy can lag (a routed command runs on a replica of
    the document whose metadata predates PARAM.CONFIG.ADD; a registry with no parameter is not saved at all)."""
    from ..param.registry import registry_of
    from ..revision.persistence import load_from_document as load_regions

    if registry_of_live(regions):
        return registry_of(regions)
    return registry_of(load_regions(document))


def registry_of_live(regions) -> bool:
    from ..param.registry import registry_of
    return regions is not None and registry_of(regions) is not None


def configurations_of(part, regions=None) -> dict:
    """{'active': name, 'configurations': [{name, properties, suppressed}]} for a part object's document
    (*regions*: the running facade's table when the part is in its document; see `registry_of_document`)."""
    registry = registry_of_document(part.Document, regions)
    if registry is None:
        return {"active": "", "configurations": []}
    return {"active": registry.active_configuration,
            "configurations": [{"name": row["name"], "properties": dict(row["properties"]),
                                "suppressed": list(row["suppressed"])} for row in registry.configurations]}


def _part_facade(document, regions=None):
    """A facade over *document* as it was saved (or with a copy of *regions*, the running facade's table, when the
    part is in its document): only used to clone it, never to execute on it."""
    from ..agent.persistence import load_from_document as load_history
    from ..capability import CapabilityRegistry
    from ..facade import Facade
    from ..revision import OperationJournal, RevisionGraph
    from ..revision.persistence import load_from_document as load_regions
    from importlib import import_module

    graph, journal = load_history(document)
    if regions is not None:  # a copy: activating the configuration on the clone must not touch the live table
        from ..param.registry import REGISTRY_ATTRIBUTE, ParameterRegistry, registry_of
        from ..revision.persistence import from_json, to_json
        live = registry_of(regions)
        regions = from_json(to_json(regions))
        setattr(regions, REGISTRY_ATTRIBUTE, ParameterRegistry.from_dict(live.to_dict()))  # also a config-only one
    facade = Facade(graph=graph or RevisionGraph(root_actor="user"),
                    regions=regions if regions is not None else load_regions(document),
                    capabilities=CapabilityRegistry.from_csv(), journal=journal or OperationJournal(),
                    document=document)
    # Resolved by name so the handlers' parameter audit does not read every operation's keys as this one's.
    import_module("..cad", __package__).register_all(facade)
    import_module("..param", __package__).register_all(facade)
    return facade


def evaluate(part, configuration: str, regions=None) -> dict:
    """Evaluate *configuration* of *part* on a disposable copy of its document.

    Returns {shape, placement, label, metadata, volume}. Raises ``ValueError`` with the reason (the copy's own
    refusal text) when the configuration does not exist or does not rebuild.
    """
    from ..facade import Actor, Command, Source
    from ..facade.dispatch import HandlerContext
    from ..facade.preview import isolated_facade
    from .assembly_export import METADATA_FIELDS

    info = configurations_of(part, regions)
    names = [row["name"] for row in info["configurations"]]
    if configuration not in names:
        raise ValueError(f"{part.Label or part.Name} has no configuration {configuration!r} "
                         f"(defined: {', '.join(repr(n) for n in names) or 'none'}); define it in the part's "
                         f"Parameters panel first")
    facade = _part_facade(part.Document, regions if registry_of_live(regions) else None)
    with isolated_facade(facade) as clone:
        # The handler runs directly on the copy, not through ``clone.execute``: the Facade opens an application-level
        # transaction, which would close the open transaction of the assembly command that is calling us.
        command = Command("PARAM.CONFIG.ACTIVATE", Actor.USER, Source.API, clone.head, "occurrence-config",
                          {"name": configuration})
        ctx = HandlerContext(command=command, revision=None, regions=clone._regions, policy=clone._policy,
                             document=clone.document)
        try:
            clone._handlers["PARAM.CONFIG.ACTIVATE"](ctx)
        except Exception as exc:  # noqa: BLE001 - the copy's own refusal text is the reason
            raise ValueError(f"configuration {configuration!r} of {part.Label or part.Name} does not rebuild: "
                             f"{exc}") from None
        copy = clone.document.getObject(part.Name)
        if copy is None or not hasattr(copy, "Shape") or copy.Shape.isNull():
            raise ValueError(f"{part.Label or part.Name} has no solid to configure (only parts with a shape can "
                             f"pin a configuration)")
        shape = copy.Shape.copy()
        return {"shape": shape, "placement": copy.Placement.copy() if hasattr(copy, "Placement") else None,
                "label": str(part.Label or part.Name),
                "metadata": {prop: str(getattr(copy, prop, "") or "") for prop in METADATA_FIELDS.values()
                             if hasattr(copy, prop)},
                "volume": float(shape.Volume)}


def _find_variant(document, part, configuration: str):
    for obj in document.Objects:
        if is_variant(obj) and getattr(obj, SOURCE_PROPERTY, None) is part \
                and str(getattr(obj, CONFIG_PROPERTY, "")) == configuration:
            return obj
    return None


def _write_variant(variant, evaluated: dict) -> None:
    variant.Shape = evaluated["shape"]
    for prop, value in evaluated["metadata"].items():
        if not hasattr(variant, prop):
            variant.addProperty("App::PropertyString", prop, "FoamCAD BOM", "BOM identity of this configuration",
                                _OUTPUT_NO_RECOMPUTE)
        setattr(variant, prop, value)


def _make_variant(document, part, configuration: str, evaluated: dict):
    variant = document.addObject("Part::Feature", f"{part.Name}_{_safe(configuration)}")
    variant.Label = f"{evaluated['label']} [{configuration}]"
    variant.addProperty("App::PropertyString", CONFIG_PROPERTY, "FoamCAD BOM", "Configuration of the part this shows",
                        _OUTPUT_NO_RECOMPUTE)
    variant.addProperty("App::PropertyXLink", SOURCE_PROPERTY, "FoamCAD BOM", "The part this is a configuration of")
    setattr(variant, CONFIG_PROPERTY, configuration)
    setattr(variant, SOURCE_PROPERTY, part)
    _write_variant(variant, evaluated)
    if hasattr(variant, "Visibility"):
        variant.Visibility = False
    return variant


def _safe(text: str) -> str:
    cleaned = "".join(c if c.isalnum() else "_" for c in text).strip("_")
    return cleaned or "cfg"


def _mark(occurrence, configuration: str) -> None:
    if CONFIG_PROPERTY not in occurrence.PropertiesList:
        if not configuration:
            return
        occurrence.addProperty("App::PropertyString", CONFIG_PROPERTY, "FoamCAD BOM",
                               "Configuration of the part this occurrence shows ('' follows the part)",
                               _OUTPUT_NO_RECOMPUTE)
    if str(getattr(occurrence, CONFIG_PROPERTY)) != configuration:
        setattr(occurrence, CONFIG_PROPERTY, configuration)


def _drop_unused(ctx, document, variants) -> list[str]:
    """Remove variants no occurrence links any more."""
    from .assembly_scale import definition  # noqa: PLC0415 - imports this module

    gone = []
    for variant in variants:
        if variant is None or document.getObject(variant.Name) is None:
            continue
        if not any(definition(o, load=False) is variant for o in document.Objects  # a box stands for it too
                   if getattr(o, "TypeId", "") in ("App::Link", "Assembly::AssemblyLink")):
            gone.append(variant.Name)
            document.removeObject(variant.Name)
            ctx.deleted.append(EntityRef("object", variant.Name))
    return gone


def _keep_transaction(document, command_id: str) -> None:
    """Evaluating a configuration activates a temporary document, which in the GUI closes the transaction the
    Facade opened for this command; open it again so the changes below are one undo step and roll back as one."""
    try:
        if not getattr(document, "HasPendingTransaction", True):
            from ..facade.dispatch import undo_label

            document.openTransaction(undo_label(command_id))
    except Exception:  # noqa: BLE001 - bookkeeping; the operation itself is unaffected
        pass


def configure(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.OCCURRENCE.CONFIGURE: pin a named configuration of the part on occurrences."""
    from . import assembly_joint_repair as joint_repair
    from . import assembly_mates as mates
    from . import assembly_operations as AO
    from .assembly_scale import definition as shown, part_file_text, restore_exact
    from .assembly_tools import (_gather_connectors, _remap_connectors, apply_unmapped_joints, hold_joints,
                                 release_joints)

    GeometryError, _doc, _record, _recompute, _require = _helpers()
    params = ctx.command.params
    assembly = AO._assembly(ctx)
    targets = AO._occurrences(ctx, assembly)
    if "configuration" not in params:
        raise GeometryError(f"{OPERATION_ID}: configuration= is required ('' returns the occurrence to its part)")
    configuration = str(params["configuration"] or "").strip()
    refresh = bool(params.get("refresh", False))
    on_unmapped = params.get("unmapped", "suspend")
    if on_unmapped not in ("suspend", "remove", "refuse"):
        raise GeometryError(f"{OPERATION_ID}: unmapped must be suspend, remove or refuse")
    document = _doc(ctx)

    plan = []
    for occ in targets:
        definition = shown(occ)
        if definition is None:
            raise GeometryError(f"{OPERATION_ID}: {part_file_text(occ)}")
        if AO._is_assembly(definition):
            raise GeometryError(f"{OPERATION_ID}: {occ.Name} is a sub-assembly; configurations belong to parts "
                                f"(configure the occurrences inside it)")
        part = part_of(definition)
        if is_variant(definition) and part is definition:
            raise GeometryError(f"{OPERATION_ID}: the part {definition.Label} behind {occ.Name} is not available "
                                f"(its document is closed or moved); open it, then try again")
        plan.append((occ, definition, part))

    evaluated: dict = {}
    for _occ, _definition, part in plan:
        key = (part.Document.Name, part.Name)
        if configuration and key not in evaluated and not (
                _find_variant(document, part, configuration) and not refresh):
            try:
                evaluated[key] = evaluate(part, configuration,
                                          ctx.regions if part.Document is document else None)
            except ValueError as exc:
                raise GeometryError(f"{OPERATION_ID}: {exc}") from None

    _keep_transaction(document, ctx.command.command_id)
    restore_exact(ctx, assembly, [o for o, _d, _p in plan])
    tolerance = 0.01
    work, local_before = _gather_connectors(assembly, [o for o, _d, _p in plan], mates)
    rows, old_variants, kept, remapped, unmapped, ambiguous = [], [], [], [], [], []
    old_definitions = {}
    held = hold_joints(work)
    for occ, definition, part in plan:
        old_definitions[occ.Name] = definition
        target = part
        variant = None
        if configuration:
            variant = _find_variant(document, part, configuration)
            data = evaluated.get((part.Document.Name, part.Name))
            if variant is None:
                variant = _make_variant(document, part, configuration, data)
                _record(ctx, variant)
            elif data is not None:
                _write_variant(variant, data)
                _record(ctx, variant, created=False)
            target = variant
        if definition is not target:
            if is_variant(definition):
                old_variants.append(definition)
            occ.LinkedObject = target
        _mark(occ, configuration)
        rows.append({"occurrence": occ.Name, "part": part.Name, "part_document": part.Document.Name,
                     "configuration": configuration, "variant": variant.Name if variant is not None else None,
                     "volume_mm3": round(float(target.Shape.Volume), 6) if hasattr(target, "Shape") else None})
    _recompute(ctx, assembly)
    if any(old_definitions[o.Name] is not o.LinkedObject for o, _d, _p in plan):
        kept, remapped, unmapped, ambiguous = _remap_connectors(
            ctx, assembly, work, local_before, old_definitions, tolerance, mates, joint_repair)
        doomed = sorted({row["joint"] for row in unmapped})
        release_joints(held, doomed)
        if doomed:
            if on_unmapped == "refuse":
                for occ, definition, _part in plan:
                    occ.LinkedObject = definition
                raise GeometryError(f"{OPERATION_ID}: these joints have no matching face on the configured part: "
                                    + ", ".join(doomed) + "; use unmapped='suspend' to keep them suppressed, or "
                                    "'remove' to delete them")
            apply_unmapped_joints(ctx, doomed, on_unmapped)
        _recompute(ctx, assembly)
    else:
        release_joints(held, [])
    for occ, _d, _p in plan:
        _record(ctx, occ, created=False)
    removed = _drop_unused(ctx, document, old_variants)
    ctx.artifacts.append(OperationArtifact(kind="assembly_operation", payload={
        "operation": "occurrence_configure", "assembly": assembly.Name, "configuration": configuration,
        "occurrences": rows, "kept": kept, "remapped": remapped, "unmapped": unmapped, "ambiguous": ambiguous,
        "removed_variants": removed}))
    if unmapped:
        ctx.warnings.append(f"{OPERATION_ID}: {len(unmapped)} joint connector(s) have no matching face on the "
                            f"configured part and are {on_unmapped}ed; see the unmapped list")


def configurations_report(assembly) -> list[dict]:
    """Read model for the card: each occurrence, its part, the configuration it pins and the choices."""
    from . import assembly_operations as AO
    from .assembly_scale import definition as shown

    out = []
    for occ in getattr(assembly, "Group", ()):
        if getattr(occ, "TypeId", "") not in ("App::Link", "Assembly::AssemblyLink"):
            continue
        definition = shown(occ)
        if definition is None or AO._is_assembly(definition):
            continue
        part = part_of(definition)
        if part is definition and is_variant(definition):
            continue
        info = configurations_of(part)
        out.append({"occurrence": occ.Name, "label": str(occ.Label), "part": part.Name,
                    "part_label": str(part.Label), "pinned": configuration_of(occ), "active": info["active"],
                    "configurations": [row["name"] for row in info["configurations"]]})
    return out


HANDLERS = {OPERATION_ID: configure}
