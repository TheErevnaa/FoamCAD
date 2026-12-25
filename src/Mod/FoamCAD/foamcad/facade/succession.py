# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-8-1, F-10-4: what belongs to a body, and what points at it, goes along when a result replaces it.

`follow` runs once per command in the dispatcher, after `result_names.name_results`: `read` says which bodies the
command replaced (also when the caller gave the result a name), and the takers move their share, in the command's own
undo step. `hand_back` is the way back, before a result is deleted. A taker that belongs to another part of the program
is added to TAKERS as a function (ctx, succession).

Not moved: named regions (they have their own reconcile), the build links and the record of a fluid, and a view's
hidden copy of its lines (`FoamCADKeptLinesOf`).
"""

from __future__ import annotations

from dataclasses import dataclass

from .envelope import EntityRef
from .result_names import _OUTPUT_NO_RECOMPUTE, BODY_LABEL, _named, _part_design_body, _remember, _source, command_of

_FAMILIES = ("DIRECT.", "CAD.", "PREP.")
KEPT_LINES = "FoamCADKeptLinesOf"
#: What says which part a body is; a copy is another part and starts without it.
IDENTITY = ("FoamCADPartNumber", "FoamCADRevision", "FoamCADDescription", "FoamCADFidelity", "FoamCADMassSource",
            "FoamCADCustomProperties")
#: What the material and the looks of the whole body are; a copy has them too.
MADE_OF = ("FoamCADMaterial", "FoamCADMaterialId", "FoamCADDensity", "FoamCADColor", "FoamCADTransparency",
           "FoamCADEdgeColor", "FoamCADLineWidth", "FoamCADShininess", "FoamCADPointColor")


@dataclass(frozen=True)
class Succession:
    """`results` were made from `source`. `replaces`: they stand for it from now on. `copy`: they are other parts."""

    source: object
    results: tuple
    replaces: bool
    copy: bool

    @property
    def result(self):
        """The one body the source goes on as, else None: nobody can tell which of several pieces is meant."""
        return self.results[0] if self.replaces and not self.copy and len(self.results) == 1 else None


def read(ctx, before) -> list:
    """What this command made from bodies that were there before it."""
    from ..cad import linked_edit  # noqa: PLC0415 - Contract 7
    from ..cad import relation_group as rg  # noqa: PLC0415
    from .dispatch import _consumes  # noqa: PLC0415 - dispatch imports this module

    made: dict = {}
    for ref in ctx.created:
        obj = ctx.document.getObject(ref.identifier) if ref.kind == "object" else None
        if (obj is None or obj.Name in before or KEPT_LINES in obj.PropertiesList
                or not obj.isDerivedFrom("Part::Feature") or _part_design_body(obj) is not None
                or not obj.Shape.Faces or any(_consumes(user, obj) for user in obj.InList)):
            continue
        source, replaces = _made_from(ctx, obj, before)
        if source is None or not getattr(source, "Shape", None):
            continue
        if source.isDerivedFrom("App::Link"):
            if replaces and not source.Visibility:
                linked_edit.refuse_replaced(ctx, source)
            continue
        if source.TypeId.startswith("PartDesign::"):
            source = _part_design_body(source) or source
        replaces = replaces and not getattr(source, "Visibility", True)
        together = rg.together(obj, source)
        if not (replaces or together or command_of(ctx, obj).command_id == "CAD.SCALE"):
            continue  # a sheet, a section or a body drawn on it is not the part
        made.setdefault(source.Name, []).append((obj, replaces, together))
    out = []
    for name, rows in made.items():
        out.append(Succession(ctx.document.getObject(name), tuple(obj for obj, _r, _c in rows),
                              all(r for _o, r, _c in rows), len(rows) > 1 or rows[0][2] or not rows[0][1]))
    return out


def _made_from(ctx, obj, before) -> tuple:
    """`result_names._source`, also for a new Body (its BaseFeature) and a feature that names its body otherwise."""
    source, replaces = _source(ctx, obj, before)
    if source is None:
        source = getattr(obj, "BaseFeature", None)
        if source is None or source.Name not in before:
            source = _named(ctx, obj)
        if source is None or source.Name not in before or source not in obj.OutListRecursive:
            return None, False
        replaces = not command_of(ctx, obj).params.get("copy")  # `read` asks whether it is hidden now
    return source, replaces


def shown(document, command_id: str) -> dict:
    """What is on screen before a command that may replace a body: {name: visible}."""
    if not command_id.startswith(_FAMILIES):
        return {}
    return {obj.Name: bool(getattr(obj, "Visibility", True)) for obj in getattr(document, "Objects", None) or ()}


def follow(ctx, before, was_shown) -> None:
    """Run the takers for what this command replaced or copied. `was_shown`: what `shown` said before it ran."""
    if not hasattr(ctx.document, "getObject") or not ctx.command.command_id.startswith(_FAMILIES):
        return
    gone = {ref.identifier for ref in ctx.deleted if getattr(ref, "kind", None) == "object"}
    before = before - gone if hasattr(before, "__sub__") else set(before) - gone
    for succession in read(ctx, before):
        source = succession.source
        if succession.replaces and not (succession.copy and len(succession.results) == 1):
            names = [obj.Name for obj in succession.results]
            if list(getattr(source, BODY_LABEL, None) or ())[1:] != names:
                _remember(source, source.Label, names)
        for taker in TAKERS:
            taker(ctx, succession)
        links(ctx, succession, was_shown)
        operands(ctx, succession, was_shown)
    _drawings().follow_tip(ctx, before)


def _drawings():
    from ..drawing import follow as drawing  # noqa: PLC0415 - Contract 7

    return drawing


def drawings(ctx, change) -> None:
    """Views, dimensions and notes show and measure the result."""
    _drawings().follow_change(ctx, change)


def came_from(obj):
    """The body `obj` alone stands for, or None: what `follow` recorded when `obj` replaced it."""
    from ..cad import relation_group as rg  # noqa: PLC0415

    for source in obj.OutListRecursive:
        stored = list(getattr(source, BODY_LABEL, None) or ())
        if stored[1:] == [obj.Name]:
            return None if rg.together(obj, source) else source  # a pattern is not the part
    return None


def hand_back(ctx, obj):
    """Give what points at `obj` back to the body it replaced, before `obj` is deleted. That body, or None."""
    source = came_from(obj)
    if source is None:
        return None
    for name in (*IDENTITY, *MADE_OF):  # what was typed in since belongs to the part, not to the feature
        if hasattr(obj, name):
            copy_property(obj, source, name)
    if obj.Label2:
        source.Label2 = obj.Label2
    _repaint(source)
    back = Succession(obj, (source,), True, False)
    for taker in (groups, joints, mate_references, configurations, drawings):
        taker(ctx, back)
    now = {obj.Name: bool(getattr(obj, "Visibility", True))}
    links(ctx, back, now)
    operands(ctx, back, now)
    return source


# ------------------------------------------------------------------ the takers


def copy_property(source, obj, name: str) -> None:
    if not hasattr(obj, name):
        obj.addProperty(source.getTypeIdOfProperty(name), name, source.getGroupOfProperty(name) or "FoamCAD",
                        source.getDocumentationOfProperty(name), _OUTPUT_NO_RECOMPUTE)
        if "Hidden" in source.getEditorMode(name):
            obj.setEditorMode(name, 2)
    if getattr(obj, name) != getattr(source, name):
        setattr(obj, name, getattr(source, name))


def properties(ctx, change) -> None:
    """Material, density and looks; for the part itself also its number, revision, custom properties and comment."""
    source = change.source
    for obj in change.results:
        for name in MADE_OF if change.copy else (*IDENTITY, *MADE_OF):
            if hasattr(source, name) and not hasattr(obj, name):
                copy_property(source, obj, name)
        if not change.copy and source.Label2 and not obj.Label2:
            obj.Label2 = source.Label2
        _repaint(obj)


def _repaint(obj) -> None:
    from ..cad.assembly_operations import COLOR_PROPERTY, apply_appearance  # noqa: PLC0415

    if hasattr(obj, COLOR_PROPERTY):
        apply_appearance([obj], force=True)


def protected(ctx, change) -> None:
    """The protected faces, found again in the result; one that is not there any more is named."""
    from ..prep import protect  # noqa: PLC0415

    source, obj = change.source, change.result
    entries = protect.read(source) if obj is not None else []
    if not entries:
        return
    found, lost = [], 0
    for position, number in protect.locate(source.Shape, entries).items():
        numbers = [] if number is None else follow_element(source.Shape, f"Face{number}", obj.Shape)
        entry = entries[position]
        found += [protect.signature(obj.Shape.Faces[n - 1], entry.get("source", ""), entry.get("label", ""))
                  for n in numbers]
        lost += not numbers
    if found:
        protect.write(obj, found)
    if lost:
        ctx.warnings.append(f"{obj.Label}: {lost} protected face(s) are not there any more after this step")


def follow_element(old_shape, element: str, new_shape) -> list:
    """The numbers `element` of the old shape has in the new one (cad.face_follow)."""
    from ..cad import face_follow  # noqa: PLC0415

    return face_follow.find(face_follow.name_of(old_shape, element), old_shape.getElement(element), new_shape,
                            alone=face_follow.alone(old_shape, element))


def groups(ctx, change) -> None:
    """Folder and layer hold the result in the source's place; an assembly or component holds both, for the result is
    built in its frame, and draws and counts the result (`result_names.replaced`)."""
    from ..cad import relation_group as rg  # noqa: PLC0415

    if not change.replaces:
        return
    source = change.source
    layers = [obj for obj in ctx.document.Objects if getattr(getattr(obj, "Proxy", None), "Type", "") == "Layer"]
    for parent in dict.fromkeys([*source.InList, *layers]):  # a layer's links are hidden from InList
        members = getattr(parent, "Group", None)
        if not isinstance(members, list) or source not in members or parent.TypeId == "PartDesign::Body":
            continue
        if rg.relation(parent):
            continue
        new = [obj for obj in change.results if obj not in members]
        if parent.isDerivedFrom("App::Part"):
            new = [obj for obj in new if obj.getParentGeoFeatureGroup() is None]
            if new:
                parent.Group = members + new  # not addObject: see partdesign.join_container
        else:
            place = members.index(source)
            parent.Group = members[:place] + new + members[place + 1:]
        _modified(ctx, parent)


def links(ctx, change, was_shown) -> None:
    """Linked copies show the result, whatever command made it."""
    from ..cad import linked_edit  # noqa: PLC0415

    if change.result is not None:
        linked_edit.follow_result(ctx, change.source, change.result, was_shown)
    elif change.replaces and len(change.results) > 1:
        for link in linked_edit._links_to(ctx.document, change.source):
            ctx.warnings.append(f"{link.Label} still shows {change.source.Label}, which is in "
                                f"{len(change.results)} pieces now")


def joints(ctx, change) -> None:
    """A joint of a direct member of an assembly goes on to the result (a linked copy's: linked_edit.repoint)."""
    from ..cad import joint_data  # noqa: PLC0415

    follow_source = getattr(joint_data, "follow_source", None)
    if follow_source is not None and change.result is not None:
        follow_source(change.result, change.source.Shape, change.result.Shape, ctx.warnings, replaced=change.source)


def mate_references(ctx, change) -> None:
    from ..cad import assembly_mate_refs  # noqa: PLC0415

    assembly_mate_refs.follow_body(ctx, change)


def configurations(ctx, change) -> None:
    """Saved configurations and exploded states of an assembly that holds the source name the result."""
    from ..cad import assembly_configs  # noqa: PLC0415

    if change.result is not None:
        for obj in ctx.document.Objects:
            if hasattr(obj, assembly_configs.PROPERTY):
                assembly_configs.rename_member(obj, change.source, change.result)


def operands(ctx, change, was_shown) -> None:
    """F-25-4, F-25-5: a boolean, midsurface or refinement box made of the source is made of the result from now on."""
    if change.result is None:
        return
    from ..cad import bound_inputs  # noqa: PLC0415
    from ..cad.assembly_operations import swapped_link  # noqa: PLC0415
    from ..cad.handlers import _recompute, recheck_refined  # noqa: PLC0415
    from ..cad.partdesign import bind_operand  # noqa: PLC0415

    source, result = change.source, change.result
    held = [(user, source) for user in dict.fromkeys(source.InList)]
    held += [(user, stand_in) for stand_in, _source in held if getattr(stand_in, "BoundInput", None) is source
             for user in dict.fromkeys(bound_inputs.users(stand_in))]  # F-21-1: a boolean of another part holds that
    for user, operand in held:
        if (user.TypeId not in BOOLEANS or user is result or user in result.OutListRecursive
                or any(ref.identifier == user.Name for ref in ctx.created)):
            continue
        was = {name: getattr(user, name) for name in ("Base", "Tool", "Shapes") if hasattr(user, name)}
        new = result
        try:
            if operand is not source:
                new = bind_operand(ctx, result, operand.getParentGeoFeatureGroup())
            for name, value in was.items():
                changed = swapped_link(value, operand, new)
                if changed is not value:
                    setattr(user, name, changed)
            _recompute(ctx, user)
            recheck_refined(ctx, [user])  # a refine may be sound on the old operand and not on the new one
        except Exception:  # noqa: BLE001 - it cannot be made of the result: it stays as it was, and says so
            for name, value in was.items():
                setattr(user, name, value)
            ctx.document.recompute([user])
            if hasattr(new, "BoundInput"):
                bound_inputs.drop_unused(ctx.document, new)
            ctx.warnings.append(f"{user.Label} could not be rebuilt with {result.Label} and still shows "
                                f"{source.Label}. Make it again")
            continue
        _modified(ctx, user)
        if operand is not source:
            bound_inputs.drop_unused(ctx.document, operand)
        if not was_shown.get(source.Name, True):
            result.Visibility = False
        ctx.warnings.append(f"{user.Label} is made with {result.Label} now, which replaced {source.Label}")
    from ..cfd import derived  # noqa: PLC0415

    for obj in derived.follow(ctx, source, result):
        _modified(ctx, obj)
        ctx.warnings.append(f"{obj.Label} is made with {result.Label} now, which replaced {source.Label}")


def face_values(ctx, change) -> None:
    """F-10-7: colours of single faces, and for the part itself its hidden faces, where the result still has them."""
    from ..cad.face_values import take  # noqa: PLC0415

    for obj in change.results:
        take(change.source, obj, copy=change.copy)


BOOLEANS = ("Part::Cut", "Part::Fuse", "Part::Common", "Part::Section", "Part::MultiFuse", "Part::MultiCommon")


def _modified(ctx, obj) -> None:
    ref = EntityRef("object", obj.Name)
    if ref not in ctx.created and ref not in ctx.modified:
        ctx.modified.append(ref)


TAKERS = [properties, face_values, protected, groups, joints, mate_references, configurations, drawings]
