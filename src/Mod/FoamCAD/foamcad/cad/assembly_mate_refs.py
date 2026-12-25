# SPDX-License-Identifier: LGPL-2.1-or-later
"""Mate references: named connectors stored on a part, re-found by geometry, mated on insert (BUG-1052).

A *mate reference* is a name for a face, edge or vertex of a part ("shaft", "seat", "hole-1") stored on the part
itself. Two parts that carry a reference of the same name mate to each other on that pair when one is inserted
(``CAD.ASSEMBLY.INSERT`` with ``mate_references``) or on demand (``CAD.ASSEMBLY.MATEREF.APPLY``): the SolidWorks
Mate Reference / SmartMate idea, realised as ordinary native joints through ``CAD.ASSEMBLY.MATE.CREATE``.

The reason the earlier attempt stopped at "element names renumber" is solved here. A reference stores the element
name *and* a geometric descriptor of what it pointed at (surface kind, origin, direction, radius, in the part's
own frame). Before use it is resolved against the part's current shape:

1. the stored element still has the stored geometry -> ``ok``;
2. otherwise the elements that lie on the *same surface* (same kind and radius, same plane offset or axis) are
   ranked by how close they are to the stored origin; a single best one -> ``moved`` (the reference follows the
   geometry to its new name); no candidate -> ``lost``; a tie -> ``ambiguous``. A lost or ambiguous reference is
   never guessed: the caller is told, and nothing is mated to the wrong face.

The matching is pure (dict descriptors from ``assembly_mates.describe_kind``), so it is unit-tested without a
document; the handlers import FoamCAD lazily. The store is one hidden string property per part
(``FoamCADMateRefs``, JSON), which travels with the file and with the part into any assembly that links it.
"""

from __future__ import annotations

import json
import math

from . import assembly_mates as AM
from ..facade.dispatch import HandlerContext
from ..facade.envelope import Command, OperationArtifact

PROPERTY = "FoamCADMateRefs"
ROLES = ("primary", "secondary", "tertiary")
#: kinds whose descriptor is a surface/curve the element lies on (versus a lone point)
AXIS_KINDS = ("cylinder", "cone", "line", "circle")
POS_TOL = 1.0e-3          # mm, same surface
ANGLE_TOL = 1.0e-3        # rad
TIE_TOL = 1.0e-3          # mm: two candidates closer than this to the stored origin are a tie


# -- pure matching -------------------------------------------------------------------------------------------


def _vec(value):
    return None if value is None else tuple(float(v) for v in value)


def pack(desc: dict) -> dict:
    """A descriptor as stored (lists, no tuples), keeping only what resolution compares."""
    return {"kind": desc["kind"], "origin": list(desc["origin"]) if desc.get("origin") is not None else None,
            "dir": list(desc["dir"]) if desc.get("dir") is not None else None,
            "radius": desc.get("radius"), "concave": bool(desc.get("concave", False))}


def same_surface(stored: dict, cand: dict, tol: float = POS_TOL) -> bool:
    """Whether ``cand`` lies on the same plane / axis / sphere as ``stored`` (same kind, size and orientation)."""
    if stored["kind"] != cand["kind"]:
        return False
    kind = stored["kind"]
    if stored.get("radius") is not None or cand.get("radius") is not None:
        if stored.get("radius") is None or cand.get("radius") is None:
            return False
        if abs(stored["radius"] - cand["radius"]) > max(tol, 1e-6 * abs(stored["radius"])):
            return False
    if kind == "point":
        return AM._norm(AM._sub(_vec(stored["origin"]), _vec(cand["origin"]))) <= tol
    if kind == "sphere":
        return AM._norm(AM._sub(_vec(stored["origin"]), _vec(cand["origin"]))) <= tol
    s_dir, c_dir = _vec(stored["dir"]), _vec(cand["dir"])
    if s_dir is None or c_dir is None:
        return False
    directed = kind == "plane"
    theta = AM.angle_between(s_dir, c_dir, directed=directed)
    if theta > ANGLE_TOL:
        return False
    s_o, c_o = _vec(stored["origin"]), _vec(cand["origin"])
    if kind == "plane":
        return abs(AM.point_to_plane(c_o, s_o, s_dir)) <= tol
    if kind in AXIS_KINDS:
        if stored.get("concave") != cand.get("concave"):
            return False
        return AM.point_to_axis(c_o, s_o, s_dir) <= tol
    return False


def strict_match(stored: dict, cand: dict, tol: float = POS_TOL) -> bool:
    """Same surface and the same place on it (the element has not moved or changed)."""
    if not same_surface(stored, cand, tol):
        return False
    return AM._norm(AM._sub(_vec(stored["origin"]), _vec(cand["origin"]))) <= max(tol, 1e-6)


def resolve(record: dict, candidates: dict, tol: float = POS_TOL) -> dict:
    """Find the element a stored reference points at now.

    ``candidates`` maps element name -> descriptor for every element of the right type in the part's shape.
    Returns ``{status, element, distance, tied}``: status ok | moved | lost | ambiguous.
    """
    stored = record["descriptor"]
    name = record["element"]
    here = candidates.get(name)
    if here is not None and strict_match(stored, here, tol):
        return {"status": "ok", "element": name, "distance": 0.0, "tied": []}
    ranked = []
    for element, cand in candidates.items():
        if element.rstrip("0123456789") != name.rstrip("0123456789"):
            continue  # a Face never stands in for an Edge
        if same_surface(stored, cand, tol):
            gap = AM._norm(AM._sub(_vec(stored["origin"]), _vec(cand["origin"])))
            ranked.append((gap, element))
    ranked.sort()
    if not ranked:
        return {"status": "lost", "element": None, "distance": None, "tied": []}
    if len(ranked) > 1 and ranked[1][0] - ranked[0][0] <= TIE_TOL:
        tied = [e for g, e in ranked if g - ranked[0][0] <= TIE_TOL]
        # a stored name that is still among the equally good candidates keeps its name
        if name in tied:
            return {"status": "ok", "element": name, "distance": 0.0, "tied": []}
        return {"status": "ambiguous", "element": None, "distance": ranked[0][0], "tied": tied}
    gap, element = ranked[0]
    return {"status": "moved" if element != name else "ok", "element": element, "distance": gap, "tied": []}


def pair_connectors(refs_a: dict, refs_b: dict, only=None) -> tuple[list, list, list]:
    """Pair the references of two parts by name (case-insensitive).

    Returns ``(pairs, only_a, only_b)``; a pair is ``(name_a, name_b)`` ordered primary, secondary, tertiary and
    then by name, so the mate that fixes most is made first. ``only`` limits it to those names.
    """
    key_a = {n.strip().lower(): n for n in refs_a}
    key_b = {n.strip().lower(): n for n in refs_b}
    wanted = None if only is None else {n.strip().lower() for n in only}
    shared = [k for k in key_a if k in key_b and (wanted is None or k in wanted)]

    def order(k):
        role = refs_a[key_a[k]].get("role", "primary")
        return (ROLES.index(role) if role in ROLES else 0, k)

    shared.sort(key=order)
    pairs = [(key_a[k], key_b[k]) for k in shared]
    return (pairs, sorted(n for k, n in key_a.items() if k not in key_b),
            sorted(n for k, n in key_b.items() if k not in key_a))


def check_name(name) -> str:
    text = str(name or "").strip()
    if not text or len(text) > 64 or any(ch in text for ch in ".\n\r"):
        raise ValueError("a mate reference name is 1-64 characters without '.' or line breaks")
    return text


def load(raw) -> dict:
    """{name: record}; damaged data reads as empty."""
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, dict) and "element" in v and "descriptor" in v}


def dump(records: dict) -> str:
    return json.dumps(records, sort_keys=True)


# -- document side ---------------------------------------------------------------------------------------------


def _helpers():
    from .handlers import GeometryError, _doc, _object, _record, _recompute
    return GeometryError, _doc, _object, _record, _recompute


def _part(obj):
    """The part that carries the references: a link's definition, else the object itself."""
    from .assembly_scale import definition  # noqa: PLC0415 - imports the operations

    return definition(obj) or obj


def stored(part) -> dict:
    return load(getattr(part, PROPERTY, ""))


def _store(part, records: dict) -> None:
    if PROPERTY not in part.PropertiesList:
        part.addProperty("App::PropertyString", PROPERTY, "FoamCAD", "Named mate references (JSON)")
        try:
            part.setEditorMode(PROPERTY, 2)  # hidden: edited through CAD.ASSEMBLY.MATEREF.*
        except Exception:  # noqa: BLE001 - a headless object has no editor modes
            pass
    setattr(part, PROPERTY, dump(records))


def candidates_of(part, element: str) -> dict:
    """Descriptors of every face/edge/vertex of ``part`` of the same type as ``element`` (part frame)."""
    shape = part.Shape
    kind = "Face" if element.startswith("Face") else "Edge" if element.startswith("Edge") else "Vertex"
    items = {"Face": shape.Faces, "Edge": shape.Edges, "Vertex": shape.Vertexes}[kind]
    return {f"{kind}{i}": AM.classify_shape(item) for i, item in enumerate(items, 1)}


def describe_element(part, element: str) -> dict:
    return AM.classify_shape(part.Shape.getElement(element))


def resolve_all(part) -> dict:
    """{name: resolve() result + record} for every reference stored on ``part``."""
    out = {}
    for name, record in stored(part).items():
        result = resolve(record, candidates_of(part, record["element"]))
        out[name] = {**result, "record": record}
    return out


def follow_body(ctx: HandlerContext, change) -> None:
    """The references of a body go to the one that replaced it, each on its element there (PLAN-038 F-6-22). One whose
    element is gone stays behind and is named; ``change``: a ``facade.succession.Succession``."""
    from .joint_data import element_now  # noqa: PLC0415

    source, obj = change.source, change.result
    records = stored(source) if obj is not None else {}
    if not records:
        return
    found, gone = {}, []
    for name, info in resolve_all(source).items():
        element = element_now(info["element"] or "", source.Shape, obj.Shape)
        if element:
            found[name] = {**records[name], "element": element, "descriptor": pack(describe_element(obj, element))}
        else:
            gone.append(name)
    _store(obj, {**stored(obj), **found})  # a body that comes back still has its own
    lost = [name for name in gone if name not in stored(obj)]
    if lost:
        ctx.warnings.append(f"{obj.Label}: the face or edge of the mate reference {', '.join(lost)} is not there any "
                            "more after this step. Set the mate reference again")


def _sub_command(ctx: HandlerContext, operation: str, params: dict) -> HandlerContext:
    command = Command(operation, ctx.command.actor, ctx.command.source, ctx.command.expected_revision,
                      ctx.command.idempotency_key + "/" + operation, params)
    return HandlerContext(command=command, revision=ctx.revision, regions=ctx.regions, policy=ctx.policy,
                          document=ctx.document, dry_run=ctx.dry_run)


def _merge(ctx: HandlerContext, sub: HandlerContext) -> None:
    for attr in ("created", "modified", "deleted", "impacts", "artifacts", "warnings"):
        getattr(ctx, attr).extend(getattr(sub, attr))


def mate_occurrences(ctx: HandlerContext, assembly, target, other, only=None) -> list[dict]:
    """Mate ``target`` to ``other`` on every shared, resolvable reference. Returns one report row per name."""
    GeometryError = _helpers()[0]
    part_t, part_o = _part(target), _part(other)
    refs_t, refs_o = stored(part_t), stored(part_o)
    pairs, only_t, only_o = pair_connectors(refs_t, refs_o, only)
    rows = []
    res_t, res_o = resolve_all(part_t), resolve_all(part_o)
    for name_t, name_o in pairs:
        row = {"name": name_t, "target": target.Name, "other": other.Name}
        bad = [(side, r) for side, r in (("target", res_t[name_t]), ("other", res_o[name_o]))
               if r["status"] in ("lost", "ambiguous")]
        if bad:
            side, r = bad[0]
            raise GeometryError(
                f"CAD.ASSEMBLY.MATEREF.APPLY: reference {name_t!r} on {side} part is {r['status']}"
                + (f" (equally close: {', '.join(r['tied'])})" if r["tied"] else "")
                + "; re-define it with CAD.ASSEMBLY.MATEREF.SET")
        el_t, el_o = res_t[name_t]["element"], res_o[name_o]["element"]
        mate = refs_t[name_t].get("mate_type") or "Auto"
        sub = _sub_command(ctx, "CAD.ASSEMBLY.MATE.CREATE", {
            "assembly": assembly.Name, "mate_type": mate,
            "reference1": f"{target.Name}.{el_t}", "reference2": f"{other.Name}.{el_o}",
            "name": f"{name_t}_{target.Name}_{other.Name}"})
        # looked up by operation id: the sub-command carries its own keys, which CAD.ASSEMBLY.MATE.CREATE declares
        AM.HANDLERS[sub.command.command_id](sub)
        _merge(ctx, sub)
        row.update(target_element=el_t, other_element=el_o, mate=mate,
                   moved=[s for s, r in (("target", res_t[name_t]), ("other", res_o[name_o]))
                          if r["status"] == "moved"])
        rows.append(row)
    return rows


def apply_to_new(ctx: HandlerContext, assembly, new_links, others=None) -> list[dict]:
    """Mate each new link to the first other occurrence that shares a reference name with it."""
    rows = []
    pool = others if others is not None else [
        o for o in assembly.Group if getattr(o, "TypeId", "") in ("App::Link", "Assembly::AssemblyLink")
        and o not in new_links]
    for link in new_links:
        refs = stored(_part(link))
        if not refs:
            continue
        for other in pool:
            if other is link:
                continue
            pairs = pair_connectors(refs, stored(_part(other)))[0]
            if pairs:
                rows.extend(mate_occurrences(ctx, assembly, link, other))
                break
    return rows


# -- handlers --------------------------------------------------------------------------------------------------


def _target_part(ctx: HandlerContext):
    GeometryError, _doc, _object, _record, _recompute = _helpers()
    name = ctx.command.params.get("part")
    if not name:
        raise GeometryError(f"{ctx.command.command_id} requires part=")
    obj = _object(ctx, str(name))
    part = _part(obj)
    if not hasattr(part, "Shape"):
        raise GeometryError(f"{ctx.command.command_id}: {obj.Name} has no shape to hold references")
    return part


def set_reference(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.MATEREF.SET: name a face, edge or vertex of a part as a mate reference."""
    GeometryError, _doc, _object, _record, _recompute = _helpers()
    params = ctx.command.params
    from .assembly_scale import refuse_lightweight  # noqa: PLC0415 - imports the operations

    refuse_lightweight(ctx, [_object(ctx, str(params.get("part")))] if params.get("part") else [], "refer")
    part = _target_part(ctx)
    try:
        name = check_name(params.get("name"))
    except ValueError as exc:
        raise GeometryError(f"CAD.ASSEMBLY.MATEREF.SET: {exc}") from exc
    element = str(params.get("element") or "")
    if element.startswith(part.Name + "."):
        element = element[len(part.Name) + 1:]
    if not element or not (element.startswith(("Face", "Edge", "Vertex"))):
        raise GeometryError("CAD.ASSEMBLY.MATEREF.SET requires element= such as 'Face3', 'Edge7' or 'Vertex2'")
    try:
        desc = describe_element(part, element)
    except Exception as exc:  # noqa: BLE001 - OCCT raises for a missing element
        raise GeometryError(f"CAD.ASSEMBLY.MATEREF.SET: {part.Name} has no {element}") from exc
    if desc["kind"] in ("other", "component"):
        raise GeometryError(f"CAD.ASSEMBLY.MATEREF.SET: {element} is not a plane, cylinder, cone, sphere, line, "
                            "circle or point, so no mate can hold to it")
    role = str(params.get("role", "primary")).lower()
    if role not in ROLES:
        raise GeometryError(f"CAD.ASSEMBLY.MATEREF.SET: role must be one of {list(ROLES)}")
    mate = str(params.get("mate_type", "Auto"))
    if mate != "Auto" and mate not in AM.MATE_TYPES:
        raise GeometryError(f"CAD.ASSEMBLY.MATEREF.SET: mate_type must be Auto or one of {list(AM.MATE_TYPES)}")
    records = stored(part)
    replaced = name in records
    records[name] = {"element": element, "descriptor": pack(desc), "role": role, "mate_type": mate}
    _store(part, records)
    _record(ctx, part, created=False)
    ctx.artifacts.append(OperationArtifact(kind="mate_reference", payload={
        "operation": "matereg.set", "part": part.Name, "name": name, "element": element, "kind": desc["kind"],
        "role": role, "mate_type": mate, "replaced": replaced, "references": sorted(records)}))


def delete_reference(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.MATEREF.DELETE: remove a named mate reference from a part."""
    GeometryError, _doc, _object, _record, _recompute = _helpers()
    part = _target_part(ctx)
    name = str(ctx.command.params.get("name") or "")
    records = stored(part)
    if name not in records:
        raise GeometryError(f"CAD.ASSEMBLY.MATEREF.DELETE: {part.Name} has no mate reference {name!r}; "
                            f"it has {sorted(records) or 'none'}")
    del records[name]
    _store(part, records)
    _record(ctx, part, created=False)
    ctx.artifacts.append(OperationArtifact(kind="mate_reference", payload={
        "operation": "matereg.delete", "part": part.Name, "name": name, "references": sorted(records)}))


def list_references(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.MATEREF.LIST: the references of a part, each re-resolved against its current shape."""
    part = _target_part(ctx)
    rows = []
    for name, info in sorted(resolve_all(part).items()):
        rows.append({"name": name, "stored_element": info["record"]["element"], "status": info["status"],
                     "element": info["element"], "kind": info["record"]["descriptor"]["kind"],
                     "role": info["record"].get("role", "primary"), "mate_type": info["record"].get("mate_type"),
                     "tied": info["tied"]})
    ctx.artifacts.append(OperationArtifact(kind="mate_reference", payload={
        "operation": "matereg.list", "part": part.Name, "references": rows,
        "broken": [r["name"] for r in rows if r["status"] in ("lost", "ambiguous")]}))


def apply_references(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.MATEREF.APPLY: mate occurrences on the mate references they share."""
    GeometryError, _doc, _object, _record, _recompute = _helpers()
    from . import assembly_operations as AO
    params = ctx.command.params
    assembly = AO._assembly(ctx)
    targets = AO._occurrences(ctx, assembly)
    others = [AO._component(ctx, assembly, n) for n in params["others"]] if params.get("others") else None
    only = params.get("names")
    if isinstance(only, str):
        only = [only]
    pool = others if others is not None else [
        o for o in assembly.Group if getattr(o, "TypeId", "") in ("App::Link", "Assembly::AssemblyLink")]
    rows = []
    for target in targets:
        mated = False
        for other in pool:
            if other is target or any(r["other"] == target.Name and r["target"] == other.Name for r in rows):
                continue
            if pair_connectors(stored(_part(target)), stored(_part(other)), only)[0]:
                rows.extend(mate_occurrences(ctx, assembly, target, other, only))
                mated = True
                if not params.get("all_matches", False):
                    break
        if not mated:
            ctx.warnings.append(f"CAD.ASSEMBLY.MATEREF.APPLY: {target.Name} shares no mate reference name with "
                                "any other occurrence; nothing was mated")
    if not rows:
        raise GeometryError("CAD.ASSEMBLY.MATEREF.APPLY: no occurrence shares a mate reference name with the "
                            "target; name the same reference on both parts with CAD.ASSEMBLY.MATEREF.SET")
    _recompute(ctx, assembly)
    ctx.artifacts.append(OperationArtifact(kind="mate_reference", payload={
        "operation": "matereg.apply", "assembly": assembly.Name, "mates": rows}))


HANDLERS = {
    "CAD.ASSEMBLY.MATEREF.SET": set_reference,
    "CAD.ASSEMBLY.MATEREF.DELETE": delete_reference,
    "CAD.ASSEMBLY.MATEREF.LIST": list_references,
    "CAD.ASSEMBLY.MATEREF.APPLY": apply_references,
}
