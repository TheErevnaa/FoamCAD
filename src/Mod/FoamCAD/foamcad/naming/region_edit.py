# SPDX-License-Identifier: LGPL-2.1-or-later
"""Named Regions list edits (PLAN-021 lane 3E, audit A6-02).

SEM.REGION.DELETE, SEM.SURFACE.REMOVE_MEMBER, SEM.REGION.SET_COLOR and SEM.SURFACE.CREATE.BATCH: the
list's Delete, Remove selected faces, Color... and Create one region per face. Each is one Facade
command, so one undo step and one journaled revision; a refusal raises before anything is kept (the
Facade puts the region table back). Results carry the changed region ids so the panel can reselect them.

Kept apart from `handlers.py` (registered by its `register_all`), as `region_io.py` is. Pure: no kernel
import.
"""

from __future__ import annotations

import dataclasses

from ..facade.dispatch import HandlerContext
from ..facade.envelope import OperationArtifact
from ..semantic.ids import new_surface_region_id
from ..semantic.region import PublishIntent, SemanticRole, palette_color
from .handlers import (
    VOLUME_ROLES,
    NamingError,
    _create_region,
    _impact,
    _locked,
    _refs,
    _region,
    _require,
    _revision,
)


def _id_list(ctx: HandlerContext, key: str) -> list:
    """The regions `key` names, each once, in the order given; an unknown id refuses the command."""
    value = _require(ctx, key)
    regions = {}
    for item in value if isinstance(value, (list, tuple)) else [value]:
        region = _region(ctx, item)
        regions.setdefault(region.sem_id, region)
    if not regions:
        raise NamingError(f"{ctx.command.command_id}: {key}=[] names no region")
    return list(regions.values())


def _references(ctx: HandlerContext, doomed: set) -> dict:
    """{sem_id: [what references it]} for the regions in `doomed`, from the regions that stay.

    An interface pairs two sides (and their parent volumes, and its rotating zone); a member's signature
    records the volume it bounds. A deleted region under either would leave a reference to nothing.
    """
    held: dict = {}
    for other in ctx.regions.regions.values():
        if other.sem_id in doomed:
            continue
        if other.pair is not None:
            for label, target in (("side a", other.pair.side_a), ("side b", other.pair.side_b),
                                  ("parent a", other.pair.parent_a), ("parent b", other.pair.parent_b),
                                  ("zone", other.pair.zone)):
                if target in doomed:
                    held.setdefault(target, []).append(f"interface {other.display_name!r} ({label})")
        membership = ctx.regions.memberships.get((other.sem_id, _revision(ctx)))
        parents = {s.parent_volume for s in (membership.signatures.values() if membership else ())}
        for target in parents & doomed:
            held.setdefault(target, []).append(f"the faces of {other.display_name!r} (their parent volume)")
    return held


def _drop_references(ctx: HandlerContext, doomed: set) -> None:
    """Take the deleted regions out of the pairs and faces that stay (F-11-22): a parent volume or a zone reads as
    not recorded, which `InterfacePair` and `GeometricSignature` allow."""
    for other in ctx.regions.regions.values():
        if other.pair is not None:
            gone = {key: None for key in ("parent_a", "parent_b", "zone") if getattr(other.pair, key) in doomed}
            if gone:
                other.pair = dataclasses.replace(other.pair, **gone)
        membership = ctx.regions.memberships.get((other.sem_id, _revision(ctx)))
        for key, signature in list(membership.signatures.items()) if membership else ():
            if signature.parent_volume in doomed:
                membership.signatures[key] = dataclasses.replace(signature, parent_volume=None)


def region_delete(ctx: HandlerContext) -> None:
    """SEM.REGION.DELETE: remove regions; their faces that no other region names become unassigned.

    With force, what refers to them goes along: an interface that loses a side is deleted too, and a parent volume
    or a zone is no longer recorded (F-11-22)."""
    regions = _id_list(ctx, "regions")
    for region in regions:
        _locked(ctx, region)
    doomed = {region.sem_id for region in regions}
    held = _references(ctx, doomed)
    force = bool(ctx.command.params.get("force", False))
    if held and not force:
        what = "; ".join(f"{ctx.regions.regions[sid].display_name!r} is referenced by {', '.join(refs)}"
                         for sid, refs in held.items())
        raise NamingError(f"{ctx.command.command_id}: {what}. Delete or change what references it first, "
                          f"or pass force=true to delete it with its references.")
    for other in list(ctx.regions.regions.values()):
        if other.pair is not None and doomed & {other.pair.side_a, other.pair.side_b, other.pair.parent_a,
                                                other.pair.parent_b, other.pair.zone}:
            _locked(ctx, other)
            if other.sem_id not in doomed and doomed & set(other.pair.sides):
                regions.append(other)
    doomed = {region.sem_id for region in regions}

    revision = _revision(ctx)
    faces: list = []
    for region in regions:
        membership = ctx.regions.memberships.get((region.sem_id, revision))
        faces.extend(membership.members if membership else ())
        ctx.regions.regions.pop(region.sem_id, None)
        for key in [k for k in ctx.regions.memberships if k[0] == region.sem_id]:
            ctx.regions.memberships.pop(key, None)
        _impact(ctx, region, "deleted", "deleted from the Named Regions list")
    _drop_references(ctx, doomed)
    released = [ref for ref in dict.fromkeys(faces) if not ctx.regions.regions_containing(ref, revision)]
    for sid, refs in held.items():
        ctx.warnings.append(f"deleted with force: {', '.join(refs)} no longer refer(s) to the deleted region {sid}; "
                            f"an interface without one of its sides is deleted too.")
    ctx.artifacts.append(OperationArtifact(kind="semantic_regions_deleted", payload={
        "deleted": [str(region.sem_id) for region in regions],
        "released_faces": [str(ref) for ref in released],
    }))


def surface_remove_member(ctx: HandlerContext) -> None:
    """SEM.SURFACE.REMOVE_MEMBER: the inverse of SEM.SURFACE.ADD_MEMBER; the faces become unassigned
    unless another region names them."""
    region = _region(ctx, _require(ctx, "region"))
    _locked(ctx, region)
    refs = list(dict.fromkeys(_refs(ctx, _require(ctx, "members"))))
    if not refs:
        raise NamingError(f"{ctx.command.command_id}: members=[] removes nothing")
    revision = _revision(ctx)
    membership = ctx.regions.memberships.get((region.sem_id, revision))
    members = membership.members if membership else []
    strangers = [ref for ref in refs if ref not in members]
    if strangers:
        raise NamingError(f"{ctx.command.command_id}: {', '.join(str(r) for r in strangers)} "
                          f"{'is' if len(strangers) == 1 else 'are'} not a member of {region.display_name!r}")
    if len(refs) >= len(members):
        raise NamingError(f"{ctx.command.command_id}: that removes every face of {region.display_name!r}; "
                          f"a region with no faces blocks publication. Delete the region instead "
                          f"(SEM.REGION.DELETE).")
    for ref in refs:
        membership.remove(ref)
    _impact(ctx, region, "modified", f"removed {len(refs)} member(s)")
    ctx.artifacts.append(OperationArtifact(kind="semantic_members_removed", payload={
        "region": str(region.sem_id),
        "removed": [str(ref) for ref in refs],
        "remaining": membership.member_count,
    }))


def region_set_color(ctx: HandlerContext) -> None:
    """SEM.REGION.SET_COLOR: the colour a region is drawn in (Color by Region, the list's swatch).

    Display metadata only: not published, and the review state and the lock do not depend on it.
    No colour (omitted or null) puts back the region's default palette colour, the one it was given
    when it was added; a region always has a colour (`RegionTable.add_region`).
    """
    regions = _id_list(ctx, "regions")
    color = ctx.command.params.get("color")
    order = list(ctx.regions.regions)
    for region in regions:
        region.color = (tuple(float(c) for c in color) if color is not None
                        else palette_color(order.index(region.sem_id)))
    ctx.artifacts.append(OperationArtifact(kind="semantic_region_color", payload={
        "regions": [str(region.sem_id) for region in regions],
        "color": None if color is None else list(regions[0].color),
    }))


def surface_create_batch(ctx: HandlerContext) -> None:
    """SEM.SURFACE.CREATE.BATCH: several SEM.SURFACE.CREATE in one command, all or nothing."""
    entries = list(_require(ctx, "regions"))
    if not entries:
        raise NamingError(f"{ctx.command.command_id}: regions=[] creates nothing")
    claimed: dict = {}
    for index, entry in enumerate(entries):
        refs = _refs(ctx, entry.get("members"))
        if not refs:
            raise NamingError(f"{ctx.command.command_id}: entry {index} ({entry.get('name')!r}) has an empty "
                              f"member list; a region with no faces blocks publication")
        for ref in refs:
            if claimed.get(ref, index) != index:
                raise NamingError(f"{ctx.command.command_id}: entry {index} ({entry.get('name')!r}) claims "
                                  f"{ref}, which entry {claimed[ref]} already claims")
            claimed[ref] = index
    command, created = ctx.command, []
    try:
        for index, entry in enumerate(entries):
            ctx.command = dataclasses.replace(command, params=dict(entry))
            try:
                region = _create_region(ctx, new_surface_region_id(), SemanticRole.WALL,
                                        frozenset(set(SemanticRole) - VOLUME_ROLES),
                                        PublishIntent.PUBLISH_AS_SURFACE)
            except Exception as exc:  # noqa: BLE001 - the cause, with the entry it belongs to
                cause = str(exc).removeprefix(f"{command.command_id}: ")
                exc.args = (f"{command.command_id}: entry {index} ({entry.get('name')!r}): {cause}",)
                raise
            created.append(str(region.sem_id))
    finally:
        ctx.command = command
    ctx.artifacts.append(OperationArtifact(kind="semantic_regions_created", payload={"created": created}))


HANDLERS = {
    "SEM.REGION.DELETE": region_delete,
    "SEM.SURFACE.REMOVE_MEMBER": surface_remove_member,
    "SEM.REGION.SET_COLOR": region_set_color,
    "SEM.SURFACE.CREATE.BATCH": surface_create_batch,
}
