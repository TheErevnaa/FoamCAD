# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pair and patch-type edits for the FoamMesh hand-off (hand-off spec part 1: F2, F3, F5, F11, F12, F15).

SEM.SURFACE.SET_PATCH_TYPE, SEM.INTERFACE.SET_KIND / SWAP / DELETE / CHECK / FIND / FROM_REPORT and
SEM.VOLUME.SET_CAD_PICKS. Each is one Facade command, so one undo step; FIND and FROM_REPORT create
every accepted pair inside that one command (their side regions through SEM.SURFACE.CREATE and the pair
through SEM.INTERFACE.CREATE, staged), so accepting a list is one undo step too. A check never refuses:
its result is stored on the pair and a failure is a warning.

Kept apart from `handlers.py` (registered by its `register_all`), as `region_edit.py` is. Pure: the face
signatures come from `facade.dispatch.document_signatures`, which reads the document when there is one.
"""

from __future__ import annotations

from dataclasses import replace

from ..facade.dispatch import HandlerContext, member_frames
from ..facade.envelope import OperationArtifact
from ..facade.params import input_error
from ..semantic import bulk, foammesh_defaults, pair_checks, pair_search
from ..semantic.region import SemanticRole
from .handlers import (
    NamingError,
    _impact,
    _length_mm,
    _locked,
    _pair_kind,
    _refuse_missing_members,
    _region,
    _require,
    _revision,
    interface_create,
    surface_create,
)

#: Faces in regions with these roles are boundaries a person has already decided; FIND leaves them out.
_DECIDED_ROLES = frozenset({SemanticRole.INLET, SemanticRole.OUTLET, SemanticRole.FARFIELD,
                            SemanticRole.SYMMETRY, SemanticRole.GROUND})
#: Kinds whose sides coincide (their transform is always coincident).
_COINCIDENT_KINDS = ("slidingInterface", "mapped", "regionInterface")


def _interface(ctx: HandlerContext, value):
    region = _region(ctx, value)
    if not region.is_interface or region.pair is None:
        raise input_error(NamingError(f"{ctx.command.command_id}: {region.display_name!r} is not a pair"))
    return region


def _recheck(ctx: HandlerContext, region) -> dict:
    check = pair_checks.refresh_check(ctx.regions, region, _revision(ctx), frames=member_frames(ctx.document))
    if check["status"] != "passed":
        ctx.warnings.append(f"{region.display_name!r}: the {region.pair.kind} match check failed: {check['reason']}")
    return check


def _pair_artifact(ctx: HandlerContext, kind: str, region, **extra) -> None:
    ctx.artifacts.append(OperationArtifact(kind=kind, payload={
        "interface": str(region.sem_id), "kind": region.pair.kind,
        "side_a": str(region.pair.side_a), "side_b": str(region.pair.side_b),
        "check": (region.pair.check or {}).get("status"), **extra}))


# ---------------------------------------------------------------- F2


def surface_set_patch_type(ctx: HandlerContext) -> None:
    """SEM.SURFACE.SET_PATCH_TYPE: a surface's OpenFOAM patch type override; null returns it to its role's
    default. A surface typed by a pair (a pair side, or a pair-typed role) is refused: its type comes from
    the pair (F2, Q4)."""
    region = _region(ctx, _require(ctx, "region"))
    _locked(ctx, region)
    if region.sem_id.kind.value != "surfreg":
        raise input_error(NamingError(f"{ctx.command.command_id}: {region.display_name!r} is not a surface region"))
    value = ctx.command.params.get("patch_type")
    if value is not None and value not in foammesh_defaults.PATCH_TYPES:
        raise input_error(NamingError(f"{ctx.command.command_id}: unknown patch type {value!r}; expected one of "
                                      f"{list(foammesh_defaults.PATCH_TYPES)} or null"))
    if value is not None and (region.role in foammesh_defaults.PAIR_TYPED_ROLES
                              or region.sem_id in foammesh_defaults.paired_surfaces(ctx.regions)):
        raise NamingError(f"{ctx.command.command_id}: {region.display_name!r} gets its patch type from its pair "
                          f"({region.role.value}); change the pair's kind instead")
    was = region.mesh_patch_type
    region.mesh_patch_type = value
    _impact(ctx, region, "modified", f"patch type {was or 'default'} -> {value or 'default'}")
    ctx.artifacts.append(OperationArtifact(kind="surface_patch_type", payload={
        "sem_id": str(region.sem_id), "patch_type": value,
        "effective": foammesh_defaults.patch_type_for(region, ctx.regions)}))


# ---------------------------------------------------------------- F3 pair edits


def interface_set_kind(ctx: HandlerContext) -> None:
    """SEM.INTERFACE.SET_KIND: change a pair's kind and re-run its check. A coincident kind gets the
    coincident transform; a periodic kind drops a coincident one so the check finds the real one."""
    region = _interface(ctx, _require(ctx, "pair"))
    _locked(ctx, region)
    kind = _pair_kind(ctx, _require(ctx, "kind"))
    pair = region.pair
    canonical = foammesh_defaults.canonical_kind(kind)
    transform = pair.transform
    if canonical in _COINCIDENT_KINDS:
        transform = {"type": "coincident"}
    elif transform is not None and transform["type"] == "coincident":
        transform = None
    was = pair.kind
    region.pair = replace(pair, kind=kind, transform=transform,
                          sector_count=pair.sector_count if canonical.startswith("cyclic") else None)
    check = _recheck(ctx, region)
    _impact(ctx, region, "modified", f"pair kind {was} -> {kind}")
    _pair_artifact(ctx, "interface_kind", region, was=was, reason=check["reason"])


def interface_swap(ctx: HandlerContext) -> None:
    """SEM.INTERFACE.SWAP: exchange side A and side B (and their parents); the transform is inverted."""
    region = _interface(ctx, _require(ctx, "pair"))
    _locked(ctx, region)
    pair = region.pair
    region.pair = replace(pair, side_a=pair.side_b, side_b=pair.side_a, parent_a=pair.parent_b,
                          parent_b=pair.parent_a, transform=pair_checks.invert(pair.transform))
    _recheck(ctx, region)
    _impact(ctx, region, "modified", "sides swapped")
    _pair_artifact(ctx, "interface_swapped", region)


def interface_delete(ctx: HandlerContext) -> None:
    """SEM.INTERFACE.DELETE: remove a pair. Its side regions stay, unpaired."""
    region = _interface(ctx, _require(ctx, "pair"))
    _locked(ctx, region)
    ctx.regions.regions.pop(region.sem_id, None)
    for key in [k for k in ctx.regions.memberships if k[0] == region.sem_id]:
        ctx.regions.memberships.pop(key, None)
    _impact(ctx, region, "deleted", "pair deleted; its sides stay")
    ctx.artifacts.append(OperationArtifact(kind="interface_deleted", payload={
        "interface": str(region.sem_id), "side_a": str(region.pair.side_a), "side_b": str(region.pair.side_b)}))


def interface_check(ctx: HandlerContext) -> None:
    """SEM.INTERFACE.CHECK: run F5 on one pair, or on every pair, and store each result on its pair."""
    given = ctx.command.params.get("pair")
    revision = _revision(ctx)
    if given is not None:
        regions = [_interface(ctx, given)]
    else:
        regions = sorted((r for r in ctx.regions.regions.values() if r.is_interface and r.pair is not None),
                         key=lambda r: str(r.sem_id))
    rules = pair_checks.pair_rule_failures(ctx.regions, revision)
    results = []
    for region in regions:
        check = pair_checks.refresh_check(ctx.regions, region, revision, rules, member_frames(ctx.document))
        if check["status"] != "passed":
            ctx.warnings.append(f"{region.display_name!r}: {check['reason']}")
        results.append({"interface": str(region.sem_id), "name": region.display_name, **check})
    ctx.artifacts.append(OperationArtifact(kind="interface_checks", payload={
        "checked": len(results), "failed": sum(r["status"] != "passed" for r in results), "results": results}))


# ---------------------------------------------------------------- F11 / F12 shared


def _signatures(ctx: HandlerContext) -> dict:
    """{"Obj.FaceN": GeometricSignature} for the document's faces, in the world (empty without a document)."""
    from ..facade.dispatch import document_signatures  # noqa: PLC0415 - cycle

    frames = member_frames(ctx.document)
    out = {}
    for key, sig in (document_signatures(ctx.document) or {}).items():
        ref = key.split("#", 1)[-1]
        out[ref] = pair_checks.placed(sig, frames(ref.rsplit(".", 1)[0]) if frames else None)
    return out


def _body_types(ctx: HandlerContext) -> dict:
    """{body: "fluid"|"solid"} from the volume regions whose members are whole bodies."""
    revision = _revision(ctx)
    out: dict = {}
    for region in ctx.regions.regions.values():
        kind = foammesh_defaults.region_type_for(region)
        if kind is None:
            continue
        membership = ctx.regions.memberships.get((region.sem_id, revision))
        for ref in membership.members if membership else ():
            out.setdefault(ref.object_name, kind)
    return out


def _accepted(ctx: HandlerContext, proposals: list) -> list:
    accept = ctx.command.params.get("accept")
    if accept is None:
        return []
    by_id = {p["id"]: p for p in proposals}
    ids = [accept] if isinstance(accept, str) else list(accept)
    unknown = [i for i in ids if i not in by_id]
    if unknown:
        raise input_error(NamingError(f"{ctx.command.command_id}: no proposal {', '.join(map(str, unknown))}; "
                                      f"run it as a dry run for the current list"))
    return [by_id[i] for i in dict.fromkeys(ids)]


def _dry_run(ctx: HandlerContext, accepted: list) -> bool:
    value = ctx.command.params.get("dry_run")
    return (not accepted) if value is None else bool(value)


def _existing_side(ctx: HandlerContext, refs: list):
    """A surface region whose faces are exactly `refs` and that is no pair's side yet, or None."""
    revision = _revision(ctx)
    wanted = set(refs)
    paired = foammesh_defaults.paired_surfaces(ctx.regions)
    for region in ctx.regions.regions.values():
        if region.sem_id.kind.value != "surfreg" or region.sem_id in paired:
            continue
        membership = ctx.regions.memberships.get((region.sem_id, revision))
        if membership and {f"{m.object_name}.{m.subelement}" for m in membership.members} == wanted:
            return region.sem_id
    return None


def _stage(ctx: HandlerContext, operation_id: str, params: dict, handler) -> None:
    original = ctx.command
    try:
        ctx.command = replace(original, command_id=operation_id, params=params)
        handler(ctx)
    finally:
        ctx.command = original


def _labels(proposal) -> tuple[str, str]:
    """The side labels the name template gets: the bodies, or, within one body, its first faces."""
    a, b = proposal["bodyA"], proposal["bodyB"]
    if a != b:
        return a, b
    first = lambda refs: refs[0].replace(".", "_")  # noqa: E731
    return first(proposal["sideA"]), first(proposal["sideB"])


def _create(ctx: HandlerContext, proposal) -> str:
    """Make one proposal a pair: its side regions (an exact existing one is reused) and the pair."""
    periodic = proposal["kind"].startswith("cyclic")
    label_a, label_b = _labels(proposal)
    plan = bulk.generate_interface_names(
        [bulk.InterfacePair(key_a="a", key_b="b", side_a=label_a, side_b=label_b)],
        template="periodic_{side_a}_to_{side_b}" if periodic else bulk.INTERFACE_PAIR,
        existing_exports=ctx.regions.export_names())
    names = {(p.key, p.name_field.value): p.after for p in plan.proposals}
    sides = {}
    for key, refs in (("a", proposal["sideA"]), ("b", proposal["sideB"])):
        sem_id = _existing_side(ctx, refs)
        if sem_id is None:
            _stage(ctx, "SEM.SURFACE.CREATE", {
                "name": names[(key, "display_name")], "export_name": names[(key, "export_name")],
                "role": (SemanticRole.PERIODIC_SIDE if periodic else SemanticRole.INTERFACE_SIDE).value,
                "members": list(refs)}, surface_create)
            sem_id = [a for a in ctx.artifacts if a.kind == "semantic_region"][-1].payload["sem_id"]
        sides[key] = sem_id
    create = {"name": f"pair {names[('a', 'export_name')]}", "side_a": sides["a"], "side_b": sides["b"],
              "kind": proposal["kind"], "transform": proposal["transform"],
              "match_tolerance": proposal["matchTolerance"]}
    if proposal.get("sectorCount"):
        create["sector_count"] = proposal["sectorCount"]
    _stage(ctx, "SEM.INTERFACE.CREATE", create, interface_create)
    return [a for a in ctx.artifacts if a.kind == "interface_pair"][-1].payload["interface"]


def _finish(ctx: HandlerContext, kind: str, proposals: list, accepted: list, **extra) -> None:
    dry = _dry_run(ctx, accepted)
    created = []
    if not dry:
        for proposal in accepted:
            if proposal["check"]["status"] != "passed":
                raise NamingError(f"{ctx.command.command_id}: proposal {proposal['id']} failed its match check "
                                  f"({proposal['check']['reason']}); it cannot be created")
            created.append({"id": proposal["id"], "interface": _create(ctx, proposal)})
    ctx.artifacts.append(OperationArtifact(kind=kind, payload={
        "dry_run": dry, "proposals": proposals, "created": created, **extra}))


# ---------------------------------------------------------------- F11


def _axis(ctx: HandlerContext):
    raw = ctx.command.params.get("axis")
    if raw is None:
        return None
    from ..cad.units import to_mm  # noqa: PLC0415 - pure; cad/__init__ imports no kernel
    from ..facade.envelope import Quantity  # noqa: PLC0415

    try:
        point = [to_mm(v) if isinstance(v, Quantity) else float(v) for v in raw.get("point", (0.0, 0.0, 0.0))]
        direction = [float(v) for v in raw["direction"]]
        if len(point) != 3 or len(direction) != 3 or not any(direction):
            raise ValueError("point and direction are three numbers each, direction not zero")
    except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError) as exc:
        raise input_error(NamingError(f"{ctx.command.command_id}: axis must be {{point, direction}}: {exc}")) from None
    return tuple(point), tuple(direction)


def interface_find(ctx: HandlerContext) -> None:
    """SEM.INTERFACE.FIND (F11): propose every pair the model's unpaired faces prove (dry run by default);
    `accept=[ids]` creates those proposals, all in this one command."""
    revision = _revision(ctx)
    taken = set()
    for region in ctx.regions.regions.values():
        if region.sem_id.kind.value != "surfreg":
            continue
        if region.role in _DECIDED_ROLES or region.sem_id in foammesh_defaults.paired_surfaces(ctx.regions):
            membership = ctx.regions.memberships.get((region.sem_id, revision))
            taken.update(f"{m.object_name}.{m.subelement}" for m in (membership.members if membership else ()))
    bodies = ctx.command.params.get("bodies")
    bodies = None if bodies is None else {str(b) for b in ([bodies] if isinstance(bodies, str) else bodies)}
    candidates = []
    for ref, sig in sorted(_signatures(ctx).items()):
        body = ref.rsplit(".", 1)[0]
        if ref in taken or (bodies is not None and body not in bodies):
            continue
        candidates.append(pair_search.Candidate(ref=ref, body=body, sig=sig))
    proposals = pair_search.find_pairs(candidates, axis=_axis(ctx), body_types=_body_types(ctx))
    _finish(ctx, "interface_proposals", proposals, _accepted(ctx, proposals), candidates=len(candidates))


# ---------------------------------------------------------------- F12


def _report_proposal(row, sigs: dict, body_types: dict):
    """The proposal one conformal / non-conformal report row makes."""
    body_a, body_b = str(row["a"]), str(row["b"])
    faces_a = [f"{body_a}.{p['a']}" for p in row.get("paired") or ()]
    faces_b = [f"{body_b}.{p['b']}" for p in row.get("paired") or ()]
    if row["kind"] == "non_conformal":
        for item in row.get("unpaired") or ():
            (faces_a if item.get("side") == "a" else faces_b).append(
                f"{body_a if item.get('side') == 'a' else body_b}.{item['face']}")
        kind = "mapped"
    else:
        kind = "mapped" if body_types.get(body_a, "fluid") != body_types.get(body_b, "fluid") else "regionInterface"
    faces_a, faces_b = sorted(dict.fromkeys(faces_a)), sorted(dict.fromkeys(faces_b))
    sigs_a = [sigs[f] for f in faces_a if f in sigs]
    sigs_b = [sigs[f] for f in faces_b if f in sigs]
    tol = pair_checks.default_tolerance(sigs_a) or None
    check, transform = pair_checks.check_pair(kind, sigs_a, sigs_b, transform={"type": "coincident"}, tolerance=tol)
    return {
        "id": pair_search._proposal_id(kind, faces_a, faces_b),  # noqa: SLF001 - one id rule for F11 and F12
        "kind": kind, "sideA": faces_a, "sideB": faces_b, "bodyA": body_a, "bodyB": body_b,
        "transform": transform, "matchTolerance": check["tolerance"] or None, "sectorCount": None,
        "check": check, "warnings": [], "reportKind": row["kind"],
    }


def interface_from_report(ctx: HandlerContext) -> None:
    """SEM.INTERFACE.FROM_REPORT (F12): pairs from CFD.INTERFACE_REPORT rows. conformal -> a region interface
    (mapped between fluid and solid); non_conformal -> mapped, from the matched plus partly covered faces;
    overlapping is refused with the report's reason; edge contact, gapped and separate rows pair nothing."""
    rows = ctx.command.params.get("rows")
    if not rows:
        raise input_error(NamingError(f"{ctx.command.command_id}: rows=[...] from CFD.INTERFACE_REPORT is "
                                      f"required; run the report on the bodies first"))
    for row in rows:
        if row.get("kind") == "overlapping":
            raise NamingError(f"{ctx.command.command_id}: {row.get('a')} and {row.get('b')} overlap: "
                              f"{row.get('action') or 'decide which body owns the overlap first'}")
    sigs, body_types = _signatures(ctx), _body_types(ctx)
    proposals, skipped = [], []
    for row in rows:
        if row.get("kind") in ("conformal", "non_conformal") and (row.get("paired") or row.get("unpaired")):
            proposals.append(_report_proposal(row, sigs, body_types))
        else:
            skipped.append({"a": row.get("a"), "b": row.get("b"), "kind": row.get("kind"),
                            "reason": "no face to pair"})
    if not proposals:  # F-16-18
        ctx.no_change = (f"{ctx.command.command_id}: No change: the rows hold no faces to pair, so nothing was "
                         f"committed.")
    _finish(ctx, "interface_proposals", proposals, _accepted(ctx, proposals), skipped=skipped)


# ---------------------------------------------------------------- F15


def volume_set_cad_picks(ctx: HandlerContext) -> None:
    """SEM.VOLUME.SET_CAD_PICKS (F15): store the person's picks a measurement cannot recover on a volume
    region (rotor bodies, the axis source face or joint). Both absent or null clears the record."""
    region = _region(ctx, _require(ctx, "region"))
    _locked(ctx, region)
    if region.sem_id.kind.value != "volreg":
        raise input_error(NamingError(f"{ctx.command.command_id}: {region.display_name!r} is not a volume region"))
    picks = {}
    rotor = ctx.command.params.get("rotor_bodies")
    if rotor is not None:
        rotor = [rotor] if isinstance(rotor, str) else list(rotor)
        if not all(isinstance(b, str) and b for b in rotor):
            raise input_error(NamingError(f"{ctx.command.command_id}: rotor_bodies are object names"))
        picks["rotor_bodies"] = sorted(dict.fromkeys(rotor))
    source = ctx.command.params.get("axis_source")
    if source is not None:
        if not isinstance(source, str) or not source:
            raise input_error(NamingError(f"{ctx.command.command_id}: axis_source is a face or joint name"))
        if "." in source:
            _refuse_missing_members(ctx, [source])  # F-20-6: a face its object does not have
        picks["axis_source"] = source
    region.cad = picks or None
    _impact(ctx, region, "modified", "cad picks " + (", ".join(sorted(picks)) if picks else "cleared"))
    ctx.artifacts.append(OperationArtifact(kind="volume_cad_picks", payload={"sem_id": str(region.sem_id),
                                                                             "cad": region.cad}))


HANDLERS = {
    "SEM.SURFACE.SET_PATCH_TYPE": surface_set_patch_type,
    "SEM.INTERFACE.SET_KIND": interface_set_kind,
    "SEM.INTERFACE.SWAP": interface_swap,
    "SEM.INTERFACE.DELETE": interface_delete,
    "SEM.INTERFACE.CHECK": interface_check,
    "SEM.INTERFACE.FIND": interface_find,
    "SEM.INTERFACE.FROM_REPORT": interface_from_report,
    "SEM.VOLUME.SET_CAD_PICKS": volume_set_cad_picks,
}
