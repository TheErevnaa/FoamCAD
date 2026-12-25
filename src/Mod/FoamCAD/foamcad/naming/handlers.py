# SPDX-License-Identifier: LGPL-2.1-or-later
"""Named Regions operations (Master Plan FC7, §12.1-§12.16).

The 16 `SEM.*` rows of artifact 1. The engine underneath them already existed
and was tested; these are the commands that let a user, a script, or an agent
reach it through the one governed mutation path (Contract A).

Two rules shape almost every handler here:

  * **§12.5 / §17.4: renaming the display name must never touch the export name
    or the ID.** A cosmetic edit that silently re-pointed a downstream mapping
    is the failure this whole subsystem exists to prevent.
  * **§20.4: incorrect automatic mapping is more dangerous than asking.** Where
    an operation could guess -- merging regions with different roles, remapping
    a critical region -- it refuses instead.

Pure: no kernel import. Only the partition checks need to know which faces
exist, and they borrow the geometry adapter lazily, as `facade/dispatch.py`
does. Everything else is the identity model, which has never needed a document.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from ..facade.dispatch import Facade, HandlerContext, member_frames
from ..facade.envelope import OperationArtifact, SemanticImpact
from ..facade.params import input_error
from ..semantic import bulk, foammesh_defaults, pair_checks
from ..semantic.ids import (
    SemanticId,
    new_interface_id,
    new_surface_region_id,
    new_volume_region_id,
)
from ..semantic.names import NameTriple
from ..semantic.region import (
    PUBLISHED_INTENTS,
    InterfacePair,
    PublishIntent,
    RegionStatus,
    ReviewState,
    SemanticRegion,
    SemanticRole,
    TopologicalEntityRef,
)
from ..semantic.validate import validate_publication


class NamingError(RuntimeError):
    """A naming operation could not be performed.

    The Facade turns this into a rollback, so the region table is left as it
    was (16.5, Gate D). That matters more here than for geometry: a
    half-applied rename leaves names that agree with nothing.
    """


#: Roles that describe a volume rather than a surface. Kept explicit because
#: `SemanticRole` holds both, and classifying an inlet as a volume -- or a
#: fluid region as a wall -- is a category error a typo can produce.
VOLUME_ROLES: frozenset[SemanticRole] = frozenset(
    {
        SemanticRole.FLUID_VOLUME,
        SemanticRole.SOLID_VOLUME,
        SemanticRole.ROTATING_VOLUME,
        SemanticRole.STATIONARY_VOLUME,
        SemanticRole.POROUS_VOLUME,
        SemanticRole.REFINEMENT_VOLUME,
        SemanticRole.OVERSET_VOLUME,
        SemanticRole.AUXILIARY_VOLUME,
        SemanticRole.EXCLUSION_VOLUME,
    }
)

#: Roles a surface region can take: every role that is not a volume's.
SURFACE_ROLES: frozenset[SemanticRole] = frozenset(set(SemanticRole) - VOLUME_ROLES)


# ------------------------------------------------------------- helpers


def _require(ctx: HandlerContext, name: str) -> Any:
    try:
        return ctx.command.params[name]
    except KeyError:
        raise input_error(NamingError(
            f"{ctx.command.command_id} requires parameter {name!r}; given: "
            f"{sorted(ctx.command.params)}"
        )) from None


def _sem_id(ctx: HandlerContext, value) -> SemanticId:
    if isinstance(value, SemanticId):
        return value
    try:
        return SemanticId.parse(str(value))
    except Exception as exc:  # noqa: BLE001 - a bad ID is a caller error
        raise input_error(NamingError(
            f"{ctx.command.command_id}: {value!r} is not a semantic ID: {exc}"
        )) from None


def _region(ctx: HandlerContext, value) -> SemanticRegion:
    sem_id = _sem_id(ctx, value)
    try:
        return ctx.regions.get_region(sem_id)
    except KeyError:
        raise NamingError(
            f"{ctx.command.command_id}: no region {sem_id}. Regions are "
            f"addressed by stable ID, never by name (§12.18)."
        ) from None


def _enum(kind, value):
    """Coerce to an enum member, accepting a member or its value.

    Not `kind(str(value))`. These are `(str, Enum)` mixins, and since Python
    3.11 `str(SemanticRole.WALL)` is "SemanticRole.WALL", not "wall" -- so
    round-tripping a member through str() raises, and a *default* expressed as
    a member would fail while a string from a caller worked. The failure is
    loud, at least: it took every test in this file down at once.
    """
    if isinstance(value, kind):
        return value
    return kind(str(value))


def _role(ctx: HandlerContext, value, *, allowed=None) -> SemanticRole:
    try:
        role = _enum(SemanticRole, value)
    except ValueError:
        raise NamingError(
            f"{ctx.command.command_id}: unknown role {value!r}; expected one "
            f"of {sorted(r.value for r in SemanticRole)}"
        ) from None
    if allowed is not None and role not in allowed:
        raise NamingError(
            f"{ctx.command.command_id}: role {role.value!r} is not valid here; "
            f"expected one of {sorted(r.value for r in allowed)}"
        )
    return role


def _refs(ctx: HandlerContext, value) -> list[TopologicalEntityRef]:
    """Parse `["Body.Face3", ...]` or ready-made refs."""
    if value is None:
        return []
    if isinstance(value, (str, TopologicalEntityRef)):
        value = [value]
    out: list[TopologicalEntityRef] = []
    document = getattr(ctx.document, "Name", "")
    for item in value:
        if isinstance(item, TopologicalEntityRef):
            out.append(item)
            continue
        text = str(item)
        rest = text
        doc = document
        if "#" in text:
            # The prefix is informational: members always belong to the bound
            # document, whatever name the text was written under (TD-L3-001).
            prefix, rest = text.split("#", 1)
            doc = document or prefix
        if not rest:
            raise NamingError(
                f"{ctx.command.command_id}: {text!r} names nothing"
            )
        if "." in rest:
            obj, sub = rest.rsplit(".", 1)
        else:
            # A whole object, subelement "". That is what a *volume* region
            # refers to: a volume is a solid, not a set of faces, and
            # `TopologicalEntityRef` spells that with an empty subelement.
            # Rejecting it here made every volume region unmemberable, and an
            # empty published region is one §12.16 blocks on.
            obj, sub = rest, ""
        out.append(TopologicalEntityRef(obj, sub, doc))
    return out


def _require_members_exist(ctx: HandlerContext, refs) -> None:
    """BUG-1901: refuse a member that names no object, or a face/edge/vertex the object lacks.

    A region that commits with a member pointing at nothing is a silent wrong association: it
    publishes as a patch with no faces, or is reconciled away on the next command. Only checked when
    there is a document to look in (the identity model itself has none).
    """
    document = ctx.document
    if document is None or not hasattr(document, "getObject"):
        return
    problems = []
    for ref in refs:
        obj = document.getObject(ref.object_name)
        if obj is None:
            problems.append(f"{ref} (no object {ref.object_name!r} in the document)")
            continue
        sub = ref.subelement
        if not sub:
            continue
        shape = getattr(obj, "Shape", None)
        for prefix, attr in (("Face", "Faces"), ("Edge", "Edges"), ("Vertex", "Vertexes")):
            if sub.startswith(prefix) and sub[len(prefix):].isdigit():
                count = len(getattr(shape, attr, ()) or ()) if shape is not None else 0
                if not 1 <= int(sub[len(prefix):]) <= count:
                    problems.append(f"{ref} ({ref.object_name!r} has {count} {attr.lower()})")
                break
    if problems:
        raise input_error(NamingError(
            f"{ctx.command.command_id}: member(s) that do not exist: {'; '.join(problems)}. "
            f"A region cannot name geometry that is not in the model, or it publishes as a patch "
            f"with no faces. Pick the faces in the 3D view or use 'Object.FaceN' with an object and "
            f"face number from the Model tree."
        ))


def _add_members(ctx: HandlerContext, membership, refs) -> list:
    """Add members, with their geometric signature attached.

    The signature is not decoration. It is rungs 5-6's only input, and a member
    stored without one is unmappable *for ever*: `Reconciler._match` reports
    "the member has no stored signature ... It predates signature capture" and
    invalidates the region. Since the Facade reconciles on the next mutation,
    a region named without signatures is destroyed by the very next command.

    Read once for the whole document rather than per face -- `all_face_info`
    walks the shape, and doing that per member is quadratic on a model with a
    thousand named faces.
    """
    from ..facade.dispatch import document_signatures  # noqa: PLC0415 - cycle

    _require_members_exist(ctx, refs)
    signatures = document_signatures(ctx.document) or {}
    membership.forget_lost()
    added = []
    for ref in refs:
        if ref in membership.members:
            continue
        # CR-03: keep the face's bbox and mapped name with the signature so a
        # later SEMANTIC.REFERENCES.CHECK can tell a split from a move.
        from .identity_handlers import enrich_signature  # noqa: PLC0415 - cycle

        membership.add(ref, enrich_signature(ctx.document, ref, signatures.get(str(ref)),
                                                  signatures.values()))
        added.append(ref)
    return added


def _locked(ctx: HandlerContext, region: SemanticRegion) -> None:
    if region.locked or region.review_state is ReviewState.LOCKED:
        raise NamingError(
            f"{ctx.command.command_id}: region {region.display_name!r} is "
            f"locked. Unlock it deliberately; a lock that any command can "
            f"step over is decoration."
        )


def _revision(ctx: HandlerContext) -> SemanticId:
    return ctx.revision.rev_id


#: Intents that keep an object out of publication entirely (§16.4): caps,
#: cutting bodies, enclosure tools, section planes -- and, after an internal
#: extraction, the wall solid the fluid was carved from. Exclusion is opt-in
#: and reviewable, never a side effect (§12.5: "set inclusion or exclusion
#: from mesher publishing").
_EXCLUDED_INTENTS: frozenset[PublishIntent] = frozenset(
    {
        PublishIntent.EXCLUDED,
        PublishIntent.CONSTRUCTION_ONLY,
        PublishIntent.INTERMEDIATE_TOOL,
        PublishIntent.SUPPRESSED,
    }
)


def _excluded_objects(ctx: HandlerContext) -> set[str]:
    """Object names the user has explicitly excluded from publication.

    An object is excluded when a volume region with an exclusion intent claims
    it (whole-object membership) in the current revision. §12.16's partition
    gate must not demand boundary names for geometry the user has said is not
    part of the published model -- an extraction's wall solid, an enclosure
    tool kept for editing -- but the exclusion has to be a recorded region,
    so it shows up in the panel and the journal rather than happening quietly.
    """
    revision = _revision(ctx)
    excluded: set[str] = set()
    for region in ctx.regions.regions.values():
        if region.intent not in _EXCLUDED_INTENTS:
            continue
        key = (region.sem_id, revision)
        membership = ctx.regions.memberships.get(key)
        if membership is None:
            continue
        for ref in membership.members:
            if not ref.subelement:
                excluded.add(ref.object_name)
    return excluded


def _external_faces(ctx: HandlerContext) -> set[TopologicalEntityRef]:
    """Every face that could need a name.

    Borrowed from the geometry adapter, lazily -- see this module's docstring.
    Outside a runtime, or with no document, this is empty and the partition
    checks say they could not look rather than reporting a clean partition.
    That distinction is the whole point of §12.16's 100% detection target: a
    check that silently examined nothing would report success.
    """
    if ctx.document is None:
        return set()

    from ..facade.dispatch import boundary_objects  # noqa: PLC0415 - cycle

    excluded = _excluded_objects(ctx)
    faces: set[TopologicalEntityRef] = set()
    # Top-level only: a boolean's consumed operands are still in the document
    # with live shapes, and counting their faces would demand a name for
    # geometry that is not part of the model any more. See top_level_objects.
    # The hidden original of a linked copy neither (boundary_objects).
    # Explicitly excluded objects (§16.4) are skipped for the same reason,
    # with the opposite provenance: the user said so, on the record.
    for obj in boundary_objects(ctx.document, ctx.regions, _revision(ctx)):
        if obj.Name in excluded:
            continue
        shape = getattr(obj, "Shape", None)
        if shape is None or getattr(shape, "isNull", lambda: True)():
            continue
        for index in range(1, len(getattr(shape, "Faces", [])) + 1):
            faces.add(
                TopologicalEntityRef(obj.Name, f"Face{index}", ctx.document.Name)
            )
    return faces


def _impact(ctx: HandlerContext, region: SemanticRegion, effect: str, note: str = ""):
    ctx.impacts.append(
        SemanticImpact(sem_id=region.sem_id, effect=effect, note=note)
    )


# ------------------------------------------------------ surface regions


def _create_region(ctx: HandlerContext, sem_id, default_role, allowed, default_intent, lockable=False,
                   members=None):
    name = str(_require(ctx, "name"))
    role = _role(ctx, ctx.command.params.get("role", default_role), allowed=allowed)
    intent = ctx.command.params.get("intent", default_intent)
    try:
        intent = _enum(PublishIntent, intent)
    except ValueError:
        raise NamingError(
            f"{ctx.command.command_id}: unknown intent {intent!r}; expected "
            f"one of {sorted(i.value for i in PublishIntent)}"
        ) from None

    triple = NameTriple.from_display(name)
    requested_export = str(ctx.command.params.get("export_name", "") or "").strip()
    if requested_export and requested_export != triple.export_name:
        try:
            triple.rename_export(requested_export, existing=ctx.regions.export_names())
        except ValueError as exc:
            raise NamingError(f"{ctx.command.command_id}: {exc}") from None
    # §12.3: export names must be unique across the model, and the check is
    # here rather than at publish time because a duplicate found at publish is
    # a duplicate found after the user stopped thinking about it.
    clash = ctx.regions.find_by_export_name(triple.export_name)
    if clash is not None:
        raise NamingError(
            f"{ctx.command.command_id}: export name {triple.export_name!r} is "
            f"already used by {clash.display_name!r}. §12.3 requires export "
            f"names to be unique; two patches with one name is a mesh that "
            f"silently merges them."
        )

    region = SemanticRegion(
        sem_id=sem_id,
        names=triple,
        role=role,
        intent=intent,
        owner=str(ctx.command.actor.value),
        description=str(ctx.command.params.get("description", "")),
    )
    ctx.regions.add_region(region)

    if members is None:
        members = _refs(ctx, ctx.command.params.get("members"))
    if members:
        added = _add_members(
            ctx, ctx.regions.membership(region.sem_id, _revision(ctx)), members
        )
        # BUG-1865: faces another published region already holds (a capped opening's auto-named end
        # face) are now claimed twice. Said at once, with the way out, not left for publish to find.
        if region.intent in PUBLISHED_INTENTS:
            held = sorted({
                other.display_name
                for ref in added
                for other in ctx.regions.regions_containing(ref, _revision(ctx))
                if other.sem_id != region.sem_id and other.intent in PUBLISHED_INTENTS
            })
            if held:
                ctx.warnings.append(
                    f"{region.display_name!r} claims face(s) that {', '.join(held)} already name; "
                    f"§12.16 blocks publication while two published regions share a face. To give "
                    f"those faces a role, SEM.SURFACE.CLASSIFY the existing region and rename it, or "
                    f"classify it to match and SEM.SURFACE.MERGE it into this one."
                )

    locked = lockable and bool(ctx.command.params.get("lock_after_review", False))
    if locked:  # 12.4: a reviewed definition; later edits need a deliberate unlock
        region.lock(str(ctx.command.actor.value))
    _impact(ctx, region, "created", f"{role.value} with {len(members)} member(s)" + (", locked" if locked else ""))
    ctx.artifacts.append(
        OperationArtifact(
            kind="semantic_region",
            payload={
                "sem_id": str(region.sem_id),
                "display_name": region.display_name,
                "export_name": region.export_name,
                "role": role.value,
                "intent": region.intent.value,
                "members": [str(r) for r in members],
                "locked": locked,
            },
        )
    )
    return region


def surface_create(ctx: HandlerContext) -> None:
    """SEM.SURFACE.CREATE (§12.1): name a set of faces."""
    # BUG-2296: a rule-based membership ("every face of these objects no other region claims").
    rule = ctx.command.params.get("remainder_of")
    objects = tuple(str(o) for o in ([rule] if isinstance(rule, str) else rule)) if rule else ()
    # BUG-2326: with no explicit members the rule names the faces now, not only after the next edit.
    derived = _remainder_members(ctx, objects) if objects and not ctx.command.params.get("members") else None
    region = _create_region(
        ctx,
        new_surface_region_id(),
        SemanticRole.WALL,
        frozenset(set(SemanticRole) - VOLUME_ROLES),
        PublishIntent.PUBLISH_AS_SURFACE,
        lockable=True,
        members=derived,
    )
    if objects:
        region.remainder_of = objects


def _remainder_members(ctx: HandlerContext, objects) -> list[TopologicalEntityRef]:
    """BUG-2326: every face of `objects` that no region claims in the current revision."""
    document = ctx.document
    if document is None or not hasattr(document, "getObject"):
        return []
    out: list[TopologicalEntityRef] = []
    for name in objects:
        obj = document.getObject(name)
        if obj is None:
            raise input_error(NamingError(
                f"{ctx.command.command_id}: remainder_of names {name!r}, which is not in the document"))
        claimed = _assigned_subelements(ctx, name)
        count = len(getattr(getattr(obj, "Shape", None), "Faces", ()) or ())
        out.extend(TopologicalEntityRef(name, f"Face{i}", document.Name)
                   for i in range(1, count + 1) if f"Face{i}" not in claimed)
    return out


def boundary_group_create(ctx: HandlerContext) -> None:
    """Create an explicit published boundary group over selected faces.

    This is intentionally its own operation rather than a GUI alias for
    ``SEM.SURFACE.CREATE``: the artifact and journal retain that the user was
    defining a boundary group, while the shared constructor keeps stable IDs,
    export-name uniqueness, signatures, and review state identical.
    """
    region = _create_region(
        ctx,
        new_surface_region_id(),
        SemanticRole.WALL,
        frozenset(set(SemanticRole) - VOLUME_ROLES),
        PublishIntent.PUBLISH_AS_SURFACE,
    )
    ctx.artifacts.append(
        OperationArtifact(
            kind="boundary_group_intent",
            payload={"sem_id": str(region.sem_id), "role": region.role.value},
        )
    )


def face_zone_intent_create(ctx: HandlerContext) -> None:
    """Create a face-zone mesh intent without guessing solver physics."""
    region = _create_region(
        ctx,
        new_surface_region_id(),
        SemanticRole.ANALYSIS_GROUP,
        frozenset(set(SemanticRole) - VOLUME_ROLES),
        PublishIntent.PUBLISH_AS_MESH_INTENT,
    )
    ctx.artifacts.append(
        OperationArtifact(
            kind="face_zone_intent",
            payload={"sem_id": str(region.sem_id), "role": region.role.value},
        )
    )


def surface_add_member(ctx: HandlerContext) -> None:
    """SEM.SURFACE.ADD_MEMBER (§12.4): extend a patch."""
    region = _region(ctx, _require(ctx, "region"))
    _locked(ctx, region)
    refs = _refs(ctx, _require(ctx, "members"))
    if not refs:
        raise NamingError(f"{ctx.command.command_id}: members=[] adds nothing")

    membership = ctx.regions.membership(region.sem_id, _revision(ctx))
    added = _add_members(ctx, membership, refs)

    # §12.9 permits a face in several analysis groups; overlap only becomes an
    # error in a *published* partition. So this reports rather than refuses.
    published = [
        other
        for ref in added
        for other in ctx.regions.regions_containing(ref, _revision(ctx))
        if other.sem_id != region.sem_id and other.intent in PUBLISHED_INTENTS
    ]
    if published and region.intent in PUBLISHED_INTENTS:
        names = sorted({other.display_name for other in published})
        ctx.warnings.append(
            f"{len(published)} face(s) now belong to more than one published "
            f"region ({', '.join(names)}). §12.16 blocks publication on an "
            f"overlapping partition; SEM.DETECT_OVERLAP lists them."
        )

    _impact(ctx, region, "modified", f"added {len(added)} member(s)")


def surface_split(ctx: HandlerContext) -> None:
    """SEM.SURFACE.SPLIT (§12.14): divide a patch in two.

    The moved faces leave the source and join a new region with a new stable
    ID. The source keeps its own ID: it is still the thing it was, with fewer
    faces -- and a downstream reference to it must not silently start meaning
    something else.
    """
    region = _region(ctx, _require(ctx, "region"))
    _locked(ctx, region)
    moving = _refs(ctx, _require(ctx, "members"))
    membership = ctx.regions.membership(region.sem_id, _revision(ctx))

    unknown = [ref for ref in moving if ref not in membership.members]
    if unknown:
        raise NamingError(
            f"{ctx.command.command_id}: {', '.join(str(r) for r in unknown)} "
            f"do not belong to {region.display_name!r}"
        )
    if len(moving) >= membership.member_count:
        raise NamingError(
            f"{ctx.command.command_id}: that moves every face, which is a "
            f"rename, not a split. Use SEM.RENAME.DISPLAY."
        )

    # BUG-2853: the faces leave the source before the new region takes them, so the new region's
    # "already named by another published region" check (BUG-1865) does not see the source holding them.
    moved = [(ref, membership.signatures.get(str(ref))) for ref in moving]
    for ref, _signature in moved:
        membership.remove(ref)
    try:
        new_region = _create_region(
            ctx,
            new_surface_region_id(),
            region.role.value,
            frozenset(set(SemanticRole) - VOLUME_ROLES),
            region.intent.value,
        )
    except Exception:
        for ref, signature in moved:
            membership.add(ref, signature)
        raise
    target = ctx.regions.membership(new_region.sem_id, _revision(ctx))
    for ref, signature in moved:
        target.add(ref, signature)

    _impact(ctx, region, "modified", f"{len(moving)} face(s) split out")


def surface_merge(ctx: HandlerContext) -> None:
    """SEM.SURFACE.MERGE (§12.14): fold one region into another.

    Refuses when the roles disagree. An inlet merged into a wall is a boundary
    condition changed by a naming command -- whichever role won, the engine
    would be asserting something about the physics that nobody told it (§20.4).
    """
    into = _region(ctx, _require(ctx, "into"))
    sources = [
        _region(ctx, value)
        for value in (
            _require(ctx, "regions")
            if isinstance(_require(ctx, "regions"), (list, tuple))
            else [_require(ctx, "regions")]
        )
    ]
    _locked(ctx, into)

    conflicting = sorted(
        {source.role.value for source in sources if source.role is not into.role}
    )
    if conflicting:
        raise NamingError(
            f"{ctx.command.command_id}: cannot merge into "
            f"{into.display_name!r} ({into.role.value}): source role(s) "
            f"{conflicting} disagree. Merging them would change a boundary "
            f"condition by renaming something (§12.14). Reclassify first, "
            f"deliberately."
        )

    revision = _revision(ctx)
    target = ctx.regions.membership(into.sem_id, revision)
    moved = 0
    for source in sources:
        if source.sem_id == into.sem_id:
            continue
        _locked(ctx, source)
        membership = ctx.regions.membership(source.sem_id, revision)
        target.lost += membership.lost
        for ref in list(membership.members):
            signature = membership.signatures.get(str(ref))
            membership.remove(ref)
            if ref not in target.members:
                target.add(ref, signature)
                moved += 1

        # The source is gone, not merely emptied -- artifact 1 says this
        # operation deletes. Leaving it behind would leave a published region
        # with no faces, which §12.16 blocks; the merge would "succeed" and
        # then block publication on the wreckage it left. Its faces live in
        # `into` now, and its ID is retired rather than pointing at nothing.
        ctx.regions.regions.pop(source.sem_id, None)
        for key in [k for k in ctx.regions.memberships if k[0] == source.sem_id]:
            ctx.regions.memberships.pop(key, None)
        _impact(ctx, source, "deleted", f"merged into {into.display_name!r}")

    _impact(ctx, into, "modified", f"absorbed {moved} face(s)")


# ------------------------------------------------------- volume regions


def volume_create(ctx: HandlerContext) -> None:
    """SEM.VOLUME.CREATE (§12.1): name a volume."""
    region = _create_region(
        ctx,
        new_volume_region_id(),
        SemanticRole.FLUID_VOLUME,
        VOLUME_ROLES,
        PublishIntent.FLUID_VOLUME,
        lockable=True,
    )
    _set_region_type(region)
    _place_rotating_zone(ctx, region)


def _set_region_type(region) -> None:
    """F4: a volume's FoamMesh region type follows its role (solid volume -> solid, else fluid)."""
    region.region_type = "solid" if region.role in foammesh_defaults.SOLID_ROLES else "fluid"


def _place_rotating_zone(ctx: HandlerContext, region) -> None:
    """F4: a rotating volume named on bodies gets its origin and axis from them, as CFD.ROTATING_REGION places
    its zone: the axis of the bodies' largest cylindrical (or conical) face, the origin their centre of mass
    moved onto that axis. Without an axis the zone's sliding interface fails its check (pair_checks). A zone
    that already has an axis keeps it."""
    if region.role is not SemanticRole.ROTATING_VOLUME or region.axis is not None:
        return
    document = ctx.document
    membership = ctx.regions.memberships.get((region.sem_id, _revision(ctx)))
    if document is None or not hasattr(document, "getObject") or membership is None:
        return
    names = dict.fromkeys(ref.object_name for ref in membership.members)
    from ..cad.partdesign import world_shape  # noqa: PLC0415

    shapes = [world_shape(obj) for obj in map(document.getObject, names) if getattr(obj, "Shape", None) is not None]
    shapes = [s for s in shapes if getattr(s, "Faces", None)]
    turned = [f for s in shapes for f in s.Faces if type(f.Surface).__name__ in ("Cylinder", "Cone")]
    largest = max(turned, key=lambda f: f.Area) if turned else None
    axis = pair_checks.zone_axis(tuple(largest.Surface.Axis)) if largest is not None else None
    if axis is None:
        if shapes:
            ctx.warnings.append(f"{region.display_name!r}: its bodies give no rotation axis (no cylindrical or "
                                f"conical face); its sliding interface cannot be checked without one")
        return
    point = tuple(largest.Surface.Center)
    from ..cad.volume import centre_of_mass  # noqa: PLC0415 - pure; a body may be a Compound

    weighted = [(float(getattr(s, "Volume", 0.0) or 0.0), centre_of_mass(s)) for s in shapes]
    total = sum(w for w, _ in weighted)
    centre = (tuple(sum(w * getattr(c, k) for w, c in weighted) / total for k in "xyz") if total > 0.0
              else point)
    along = sum((c - p) * a for c, p, a in zip(centre, point, axis))
    region.origin = tuple(round(p + along * a, 9) + 0.0 for p, a in zip(point, axis))
    region.axis = axis


def cell_zone_intent_create(ctx: HandlerContext) -> None:
    """Create a volume-region mesh intent without assigning solver physics."""
    region = _create_region(
        ctx,
        new_volume_region_id(),
        SemanticRole.FLUID_VOLUME,
        VOLUME_ROLES,
        PublishIntent.PUBLISH_AS_MESH_INTENT,
    )
    ctx.artifacts.append(
        OperationArtifact(
            kind="cell_zone_intent",
            payload={"sem_id": str(region.sem_id), "role": region.role.value},
        )
    )


def volume_classify(ctx: HandlerContext) -> None:
    """SEM.VOLUME.CLASSIFY (§12.1): say what a volume is.

    Fluid, solid, rotating, porous. This is a physics statement, so changing
    it on a reviewed region drops that region back to unreviewed rather than
    carrying the old approval forward onto a new claim.
    """
    region = _region(ctx, _require(ctx, "region"))
    _locked(ctx, region)
    if region.sem_id.kind.value != "volreg":
        raise NamingError(
            f"{ctx.command.command_id}: {region.display_name!r} is not a "
            f"volume region"
        )

    role = _role(ctx, _require(ctx, "role"), allowed=VOLUME_ROLES)
    was = region.role
    region.role = role
    _set_region_type(region)
    _place_rotating_zone(ctx, region)

    if was is not role and region.review_state is ReviewState.REVIEWED_OK:
        region.review_state = ReviewState.UNREVIEWED
        ctx.warnings.append(
            f"{region.display_name!r} was reviewed as {was.value} and is now "
            f"{role.value}; the review does not carry over to a different "
            f"physical claim."
        )
    _impact(ctx, region, "modified", f"{was.value} -> {role.value}")


def surface_classify(ctx: HandlerContext) -> None:
    """SEM.SURFACE.CLASSIFY (§12.1; BUG-1863/1865): say what a surface region is.

    Inlet, outlet, wall, symmetry... The role is a boundary-condition statement, so it is set by
    the caller and never inferred from a name or a position (§20.4): extraction and capping name
    openings but leave them `unclassified`, and this is the deliberate step that classifies them
    (and that SEM.SURFACE.MERGE asks for when roles disagree). Changing the role of a reviewed
    region drops it back to unreviewed.
    """
    region = _region(ctx, _require(ctx, "region"))
    _locked(ctx, region)
    if region.sem_id.kind.value != "surfreg":
        raise input_error(NamingError(
            f"{ctx.command.command_id}: {region.display_name!r} is not a surface region. "
            f"Volumes are classified with SEM.VOLUME.CLASSIFY."
        ))

    role = _role(ctx, _require(ctx, "role"), allowed=SURFACE_ROLES)
    was = region.role
    region.role = role
    _set_region_type(region)

    if was is not role and region.review_state is ReviewState.REVIEWED_OK:
        region.review_state = ReviewState.UNREVIEWED
        ctx.warnings.append(
            f"{region.display_name!r} was reviewed as {was.value} and is now "
            f"{role.value}; the review does not carry over to a different "
            f"physical claim."
        )
    _impact(ctx, region, "modified", f"{was.value} -> {role.value}")


def _parent_volume(ctx: HandlerContext, side, revision):
    """The volume region a side's faces belong to, if exactly one claims them.

    12.16 asks whether "interface sides belong to the expected parent volumes",
    which only means something if the expectation was recorded when the pair
    was made. This derives it from the model rather than asking the caller,
    so an operator cannot assert a parent the geometry does not support.

    Ambiguity returns None rather than a guess: a side whose faces are claimed
    by two volumes has no single parent, and inventing one would make the
    later gate agree with a fiction. None is honest and leaves the gate to
    report the pairing as unverified.
    """
    members = set(ctx.regions.membership(side.sem_id, revision).members)
    if not members:
        return None
    owners = []
    for region in ctx.regions.regions.values():
        if region.sem_id == side.sem_id or region.role not in VOLUME_ROLES:
            continue
        claimed = set(ctx.regions.membership(region.sem_id, revision).members)
        if claimed and members <= claimed:
            owners.append(region.sem_id)
    return owners[0] if len(owners) == 1 else None


def interface_create(ctx: HandlerContext) -> None:
    """SEM.INTERFACE.CREATE (§12.10): pair two sides.

    Artifact 1 requires a geometric plausibility check. This is the honest one
    available without a kernel: the two sides must be distinct, non-empty, and
    must not share a face. A face that is its own interface partner is not a
    pair, it is a mistake that meshes.
    """
    side_a = _region(ctx, _require(ctx, "side_a"))
    side_b = _region(ctx, _require(ctx, "side_b"))

    if side_a.sem_id == side_b.sem_id:
        raise NamingError(
            f"{ctx.command.command_id}: both sides are "
            f"{side_a.display_name!r}. An interface pairs two sides."
        )

    revision = _revision(ctx)
    members_a = ctx.regions.membership(side_a.sem_id, revision).members
    members_b = ctx.regions.membership(side_b.sem_id, revision).members
    for side, members in ((side_a, members_a), (side_b, members_b)):
        if not members:
            raise NamingError(
                f"{ctx.command.command_id}: {side.display_name!r} has no faces "
                f"in this revision; an empty interface side pairs nothing "
                f"(§12.16)."
            )

    shared = sorted(str(ref) for ref in set(members_a) & set(members_b))
    if shared:
        raise NamingError(
            f"{ctx.command.command_id}: the sides share {len(shared)} face(s) "
            f"({', '.join(shared[:4])}). A face cannot be both sides of an "
            f"interface."
        )

    region = _create_region(
        ctx,
        new_interface_id(),
        SemanticRole.INTERFACE_SIDE,
        frozenset({SemanticRole.INTERFACE_SIDE, SemanticRole.PERIODIC_SIDE}),
        PublishIntent.PUBLISH_AS_INTERFACE,
    )

    # Record the pairing ON THE REGION, not only in the artifact below.
    # 12.16's gates ("all interfaces have two valid sides", "interface sides
    # belong to the expected parent volumes") run at publish time against the
    # model, and an operation artifact is a fact about one command rather than
    # part of the model -- so a pairing that lived only in the artifact left
    # both gates with nothing to check, and 12.17's published "interface
    # relationship" empty in every package.
    #
    # The parents are recorded as the expectation held AT PAIRING TIME. Without
    # a stated expectation the parent gate would pass vacuously, having nothing
    # for a later revision to disagree with.
    region.pair = InterfacePair(
        side_a=side_a.sem_id,
        side_b=side_b.sem_id,
        parent_a=_parent_volume(ctx, side_a, revision),
        parent_b=_parent_volume(ctx, side_b, revision),
        kind=_pair_kind(ctx, ctx.command.params.get("kind", "interface")),
        transform=_pair_transform(ctx, ctx.command.params.get("transform")),
        match_tolerance=_length_mm(ctx, "match_tolerance", ctx.command.params.get("match_tolerance")),
        zone=_pair_zone(ctx, ctx.command.params.get("zone")),
        sector_count=_sector_count(ctx, ctx.command.params.get("sector_count")),
    )
    # F5: check the pair as made and keep the result on it. A failed check is a warning, never a refusal:
    # the pair is saved and the publish gate is the one that stops it.
    check = pair_checks.refresh_check(ctx.regions, region, revision, frames=member_frames(ctx.document))
    if check["status"] != "passed":
        ctx.warnings.append(f"{region.display_name!r}: the {region.pair.kind} match check failed: {check['reason']}")

    ctx.artifacts.append(
        OperationArtifact(
            kind="interface_pair",
            payload={
                "interface": str(region.sem_id),
                "side_a": str(side_a.sem_id),
                "side_b": str(side_b.sem_id),
                "faces_a": len(members_a),
                "faces_b": len(members_b),
                "kind": region.pair.kind,
                "check": check["status"],
            },
        )
    )


def _pair_kind(ctx: HandlerContext, value) -> str:
    """A pair kind as given (legacy kinds are kept as written), refused when it is not a known kind (F3)."""
    kind = str(value)
    if kind not in foammesh_defaults.ALL_PAIR_KINDS:
        raise input_error(NamingError(
            f"{ctx.command.command_id}: unknown pair kind {kind!r}; expected one of "
            f"{list(foammesh_defaults.ALL_PAIR_KINDS)}"
        ))
    return kind


def _pair_transform(ctx: HandlerContext, value):
    try:
        return pair_checks.normalise_transform(value)
    except ValueError as exc:
        raise input_error(NamingError(f"{ctx.command.command_id}: transform: {exc}")) from None


def _length_mm(ctx: HandlerContext, name: str, value):
    """A length parameter in model units (mm): a Quantity, or a bare number read as mm; None stays None."""
    if value is None:
        return None
    from ..facade.envelope import Quantity  # noqa: PLC0415

    try:
        if isinstance(value, Quantity):
            from ..cad.units import to_mm  # noqa: PLC0415 - pure; cad/__init__ imports no kernel

            mm = to_mm(value)
        else:
            mm = float(value)
    except (TypeError, ValueError) as exc:
        raise input_error(NamingError(f"{ctx.command.command_id}: {name}: {exc}")) from None
    if not mm > 0:
        raise input_error(NamingError(f"{ctx.command.command_id}: {name} must be greater than zero"))
    return mm


def _pair_zone(ctx: HandlerContext, value):
    if value in (None, ""):
        return None
    zone = _region(ctx, value)
    if zone.sem_id.kind.value != "volreg":
        raise input_error(NamingError(
            f"{ctx.command.command_id}: zone {zone.display_name!r} is not a volume region"
        ))
    return zone.sem_id


def _sector_count(ctx: HandlerContext, value):
    if value is None:
        return None
    try:
        count = int(value)
    except (TypeError, ValueError):
        count = 0
    if count < 2 or count != value:
        raise input_error(NamingError(f"{ctx.command.command_id}: sector_count must be a whole number >= 2"))
    return count


# --------------------------------------------------------------- naming


def rename_display(ctx: HandlerContext) -> None:
    """SEM.RENAME.DISPLAY (§12.5): rename the label, and nothing else.

    §17.4's guarantee in one line. The export name and the ID are untouched, so
    a downstream mapping cannot break from a cosmetic edit -- which is exactly
    what would happen in any tool where the name *is* the identity.
    """
    region = _region(ctx, _require(ctx, "region"))
    _locked(ctx, region)
    was = region.display_name
    export_before = region.export_name

    region.names.rename_display(str(_require(ctx, "name")))

    if region.export_name != export_before:  # pragma: no cover - defensive
        raise NamingError(
            "renaming the display name changed the export name; that breaks "
            "§17.4 and every downstream reference"
        )
    _impact(ctx, region, "modified", f"display {was!r} -> {region.display_name!r}")


def rename_export(ctx: HandlerContext) -> None:
    """SEM.RENAME.EXPORT (§12.3): rename the downstream identifier.

    This one is not cosmetic. If the old name has already been published,
    something downstream is referring to it, and §12.3 requires a warning
    before it changes. The name triple enforces validity; only the Facade can
    see whether the name is in use, which is why the warning lives here.
    """
    region = _region(ctx, _require(ctx, "region"))
    _locked(ctx, region)
    new_name = str(_require(ctx, "name"))
    was = region.export_name

    try:
        region.names.rename_export(
            new_name, existing=ctx.regions.export_names(exclude=region.sem_id)
        )
    except ValueError as exc:
        raise NamingError(f"{ctx.command.command_id}: {exc}") from None

    if region.intent in PUBLISHED_INTENTS:
        ctx.warnings.append(
            f"export name {was!r} -> {new_name!r} on a published region. "
            f"§12.3: anything already consuming {was!r} -- a mesh mapping, "
            f"a solver case -- refers to a name that no longer exists. The "
            f"region ID has not changed, so a consumer keyed on the ID is fine."
        )
    _impact(ctx, region, "modified", f"export {was!r} -> {new_name!r}")


def bulk_rename(ctx: HandlerContext) -> None:
    """SEM.BULK_RENAME (§12.12): rename many regions at once.

    Two ways in, and they cannot be confused for each other:

    **Without `operation=`** the command behaves exactly as it always has: a
    find/replace followed by a prefix/suffix, applied to display names only.
    Export names stay out of reach on that path, because a bulk edit is
    precisely where someone re-points fifty downstream references without
    noticing, and §12.3 wants that decision made deliberately.

    **With `operation=`** it runs one of §12.12's named operations -- sequential
    numbering, generation from component and role, paired interface names,
    renaming by disconnected component, copying imported names, or generating
    export names. Two of those (`generate_export_names`, `interface_pairs`) do
    touch export names, and that is the point of asking for them by name: the
    caller has said which of the §12.2 names they mean.

    Every path plans first (`foamcad.semantic.bulk`), and the plan is reported
    in the artifact whether or not it applied. A bulk rename that says only
    "renamed 37" leaves the user to diff the panel by eye to find the two that
    were skipped.
    """
    regions = [_region(ctx, value) for value in _require(ctx, "regions")]
    for region in regions:
        # §12.4: a locked definition refuses the whole batch rather than
        # silently sitting it out. A partial bulk rename is a naming scheme
        # that is neither the old one nor the requested one.
        _locked(ctx, region)

    subjects = [_subject(ctx, region) for region in regions]
    by_key = {str(region.sem_id): region for region in regions}
    operation = ctx.command.params.get("operation")

    try:
        plans = (
            _legacy_bulk_plans(ctx, subjects)
            if operation is None
            else [_named_bulk_plan(ctx, str(operation), subjects)]
        )
    except bulk.BulkNamingError as exc:
        raise NamingError(f"{ctx.command.command_id}: {exc}") from None

    renamed: list[dict] = []
    reports: list[dict] = []
    for plan in plans:
        blocked = plan.blocked
        if blocked:
            detail = "; ".join(f"{p.key}: {p.reason}" for p in blocked[:3])
            raise NamingError(
                f"{ctx.command.command_id}: {len(blocked)} proposal(s) in the "
                f"{plan.operation} plan cannot be applied ({detail}). Nothing "
                f"was renamed."
            )
        renamed.extend(_apply_proposals(ctx, plan, by_key))
        reports.append(plan.to_dict())
        ctx.warnings.extend(plan.warnings)
        subjects = list(plan.apply(subjects))

    ctx.artifacts.append(
        OperationArtifact(
            kind="bulk_rename",
            payload={
                "renamed": renamed,
                "unchanged": len(regions) - len({r["sem_id"] for r in renamed}),
                "operation": operation or "prefix_suffix_find_replace",
                "plans": reports,
            },
        )
    )


def _subject(ctx: HandlerContext, region: SemanticRegion) -> bulk.NamingSubject:
    """Flatten a region into the shape §12.12's tools work on.

    The component is read from the region's *membership*: a region whose faces
    all belong to one object is a region of that component, which is the same
    answer §12.8's `parent_body` predicate gives. A region spanning two bodies
    has no single component and gets none -- guessing one would put a wrong
    component name on a boundary, and `{role}_{component}` renders without it
    rather than inventing.

    `region.owner` is deliberately not used: it is the person who created or
    reviewed the region (§12.4), not the part it belongs to.

    Callers who know better can override any field per region through
    `values={sem_id: {...}}`, which is also how `{volume}` and `{surface_role}`
    get values at all -- neither is derivable from the region table alone.

    `locked` is reported as False because the handler has already refused the
    batch if anything was locked; carrying the flag further would make the plan
    skip a region the command has already promised to rename.
    """
    membership = ctx.regions.memberships.get((region.sem_id, _revision(ctx)))
    bodies = (
        {ref.object_name for ref in membership.members if ref.object_name}
        if membership
        else set()
    )
    component = bodies.pop() if len(bodies) == 1 else ""

    overrides = dict(ctx.command.params.get("values", {}).get(str(region.sem_id), {}))
    fields = {
        "key": str(region.sem_id),
        "display_name": region.display_name,
        "export_name": region.export_name,
        "role": region.role.value,
        "surface_role": region.role.value,
        "component": component,
        "body": component,
        "label": region.description,
    }
    fields.update(
        {k: v for k, v in overrides.items() if k in {f.name for f in _SUBJECT_FIELDS}}
    )
    fields["extras"] = {
        k: v for k, v in overrides.items() if k not in {f.name for f in _SUBJECT_FIELDS}
    }
    return bulk.NamingSubject(**fields)


#: The fields a caller may override through `values=`; anything else becomes a
#: template extra, so a project-specific template field works without this
#: module having to know about it.
_SUBJECT_FIELDS = tuple(dataclasses.fields(bulk.NamingSubject))


def _legacy_bulk_plans(ctx: HandlerContext, subjects) -> list:
    """The original prefix/suffix + find/replace contract, unchanged."""
    prefix = str(ctx.command.params.get("prefix", ""))
    suffix = str(ctx.command.params.get("suffix", ""))
    find = ctx.command.params.get("find")
    replace = str(ctx.command.params.get("replace", ""))

    if not (prefix or suffix or find):
        raise NamingError(
            f"{ctx.command.command_id}: give prefix=, suffix=, find=/replace=, "
            f"or operation= (one of: {', '.join(sorted(bulk.BULK_OPERATIONS))})"
        )

    plans = []
    if find:
        plans.append(bulk.find_and_replace(subjects, str(find), replace))
        subjects = list(plans[-1].apply(subjects))
    if prefix or suffix:
        plans.append(bulk.add_affixes(subjects, prefix=prefix, suffix=suffix))
    return plans


def _named_bulk_plan(ctx: HandlerContext, operation: str, subjects):
    """Dispatch one of §12.12's named operations."""
    params = ctx.command.params

    if operation == "prefix_suffix":
        return bulk.add_affixes(
            subjects,
            prefix=str(params.get("prefix", "")),
            suffix=str(params.get("suffix", "")),
        )
    if operation == "find_replace":
        return bulk.find_and_replace(
            subjects,
            str(_require(ctx, "find")),
            str(params.get("replace", "")),
            regex=bool(params.get("regex", False)),
            ignore_case=bool(params.get("ignore_case", False)),
        )
    if operation == "lower_snake_case":
        return bulk.to_lower_snake_case(subjects)
    if operation == "number_sequentially":
        return bulk.number_sequentially(
            subjects,
            template=str(params.get("template", "{name}_{index:02}")),
            start=int(params.get("start", 1)),
            step=int(params.get("step", 1)),
            group_by=params.get("group_by"),
        )
    if operation == "from_component_and_role":
        return bulk.generate_from_component_and_role(
            subjects, template=str(params.get("template", bulk.ROLE_COMPONENT))
        )
    if operation == "from_volume_and_surface_role":
        return bulk.generate_from_volume_and_surface_role(
            subjects, template=str(params.get("template", bulk.VOLUME_SURFACE_ROLE))
        )
    if operation == "by_disconnected_component":
        return bulk.rename_by_disconnected_component(
            subjects, template=str(params.get("template", "{name}_{index:02}"))
        )
    if operation == "copy_imported_names":
        return bulk.copy_imported_names(
            subjects, overwrite=bool(params.get("overwrite", False))
        )
    if operation == "generate_export_names":
        return bulk.generate_export_names(
            subjects,
            reserved=ctx.regions.export_names() - {s.export_name for s in subjects},
            template=params.get("template"),
            overwrite=bool(params.get("overwrite", True)),
        )
    if operation == "apply_template":
        return bulk.apply_template(subjects, str(_require(ctx, "template")))
    if operation == "interface_pairs":
        pairs = [
            bulk.InterfacePair(
                key_a=str(entry["region_a"]),
                key_b=str(entry["region_b"]),
                side_a=str(entry["side_a"]),
                side_b=str(entry["side_b"]),
            )
            for entry in _require(ctx, "pairs")
        ]
        return bulk.generate_interface_names(
            pairs, existing_exports=ctx.regions.export_names()
        )

    raise NamingError(
        f"{ctx.command.command_id}: unknown bulk operation {operation!r}; "
        f"§12.12 provides: {', '.join(sorted(bulk.BULK_OPERATIONS))}"
    )


def _apply_proposals(ctx: HandlerContext, plan, by_key) -> list[dict]:
    """Apply one plan's changed proposals to the regions they name."""
    applied: list[dict] = []
    for proposal in plan.changed:
        region = by_key.get(proposal.key)
        if region is None:
            # `interface_pairs` names regions the caller identified in `pairs`,
            # which need not all be in `regions=`. Silently dropping them would
            # produce a half-named interface, so this is an error.
            raise NamingError(
                f"{ctx.command.command_id}: the {plan.operation} plan renames "
                f"{proposal.key}, which is not in regions="
            )

        if proposal.name_field is bulk.NameField.DISPLAY:
            region.names.rename_display(proposal.after)
        else:
            try:
                region.names.rename_export(
                    proposal.after,
                    existing=ctx.regions.export_names(exclude=region.sem_id),
                )
            except ValueError as exc:
                raise NamingError(f"{ctx.command.command_id}: {exc}") from None
            if region.intent in PUBLISHED_INTENTS:
                ctx.warnings.append(
                    f"export name {proposal.before!r} -> {proposal.after!r} on a "
                    f"published region. §12.3: anything already consuming "
                    f"{proposal.before!r} refers to a name that no longer exists. "
                    f"The region ID has not changed."
                )

        applied.append(
            {
                "sem_id": proposal.key,
                "field": proposal.name_field.value,
                "from": proposal.before,
                "to": proposal.after,
                "reason": proposal.reason,
            }
        )
        _impact(
            ctx,
            region,
            "modified",
            f"{proposal.name_field.value} {proposal.before!r} -> {proposal.after!r}",
        )
    return applied


# ---------------------------------------------------------- inspection


def detect_overlap(ctx: HandlerContext) -> None:
    """SEM.DETECT_OVERLAP (§12.9, §12.16): faces claimed by two published regions.

    §20.5 wants 100% detection. This is a query: it reports and never repairs,
    because which region should keep the face is a question about intent.
    """
    revision = _revision(ctx)
    claims: dict[str, list[str]] = {}
    # TI-E-013 policy: every region with publish intent counts, whatever its
    # review state. A pending_review region is still headed for the mesher,
    # so its faces can still collide; `published_regions` filters on intent
    # only, never on review state, and SEM.VALIDATE uses the same set. The
    # overlap that used to vanish here was lost earlier, in reconciliation
    # (see rung 5a in foamcad/semantic/reconcile.py), not filtered out here.
    for region in ctx.regions.published_regions(revision):
        if region.sem_id.kind.value != "surfreg":
            continue
        for ref in ctx.regions.membership(region.sem_id, revision).members:
            claims.setdefault(str(ref), []).append(region.display_name)

    overlaps = {
        ref: sorted(names) for ref, names in claims.items() if len(names) > 1
    }
    ctx.artifacts.append(
        OperationArtifact(
            kind="overlap_report",
            payload={"overlaps": overlaps, "count": len(overlaps)},
        )
    )
    if overlaps:
        ctx.warnings.append(
            f"{len(overlaps)} face(s) belong to more than one published "
            f"region. §12.16 blocks publication until each is resolved."
        )


def find_unassigned(ctx: HandlerContext) -> None:
    """SEM.FIND_UNASSIGNED (§12.16): external faces with no published name.

    §20.5 wants 100% detection, which makes "I could not look" a different
    answer from "there are none". With no document this reports that it could
    not enumerate faces rather than reporting a clean partition -- a check that
    silently examined nothing is worse than no check.
    """
    revision = _revision(ctx)
    faces = _external_faces(ctx)
    if not faces:
        ctx.warnings.append(
            "no geometry was readable, so unassigned faces could not be "
            "enumerated. This is not a clean partition; it is no answer."
        )
        ctx.artifacts.append(
            OperationArtifact(kind="unassigned_report", payload={"checked": False})
        )
        return

    findings = validate_publication(
        ctx.regions,
        revision,
        required_external_faces=faces,
        require_fluid_volume=False,
        frames=member_frames(ctx.document),
    )
    unassigned = [
        finding.entity
        for finding in findings.findings
        if finding.finding_id == "PARTITION.UNASSIGNED_FACE"
    ]
    ctx.artifacts.append(
        OperationArtifact(
            kind="unassigned_report",
            payload={
                "checked": True,
                "faces_examined": len(faces),
                "unassigned": sorted(unassigned),
                "count": len(unassigned),
            },
        )
    )
    if unassigned:
        ctx.warnings.append(
            f"{len(unassigned)} external face(s) belong to no published patch. "
            f"§12.16 blocks publication; §12.16 permits collecting them into "
            f"default_wall, but only as an explicit reviewed action."
        )


#: SEM.VALIDATE stages and SEM.REVIEW.RESOLVE decisions (the spec's enums read these).
VALIDATION_STAGES = ("authoring", "publication")
REVIEW_DECISIONS = ("accept", "reject")


def validate(ctx: HandlerContext) -> None:
    """SEM.VALIDATE (§12.16): every publication gate, as a query.

    Contract E.4: the Publication Service refuses unless this is publishable.
    Running it early is the point -- a blocker found at publish time is one
    found after the user stopped thinking about the model.
    """
    revision = _revision(ctx)
    faces = _external_faces(ctx)

    # `stage` decides whether the COMPLETENESS gates block or merely warn, and
    # it is the difference between this operation being usable on a part and
    # not.
    #
    # It was hardcoded to publication, so validating a plain CAD model reported
    # PARTITION.UNASSIGNED_FACE for every face nobody had named -- correct for
    # something about to be published to a mesher, and meaningless for a
    # bracket. §3.4 makes that a strategic failure, not a nuisance: "a user who
    # only wants to model a part must never be forced through the CFD
    # workflow", and being unable to validate without declaring CFD boundaries
    # is exactly being forced through it.
    #
    # `validate_publication` has taken `stage="authoring"` all along -- the
    # Facade already runs it that way after every command -- and no command
    # surfaced it. Publication stays the default, because the gate that blocks
    # a bad publish must never be the one you have to ask for.
    stage = str(ctx.command.params.get("stage", "publication"))
    if stage not in VALIDATION_STAGES:
        raise NamingError(
            f"{ctx.command.command_id}: stage must be 'authoring' or "
            f"'publication', got {stage!r}"
        )

    report = validate_publication(
        ctx.regions,
        revision,
        required_external_faces=faces or None,
        require_fluid_volume=bool(ctx.command.params.get("require_fluid_volume", True)),
        stage=stage,
        frames=member_frames(ctx.document),
    )

    ctx.artifacts.append(
        OperationArtifact(
            kind="validation_report",
            payload={
                # Which gate set ran is part of the answer, not context. A
                # report that says "publishable" without saying which stage
                # judged it invites an authoring pass to be read as a
                # publication clearance.
                "stage": stage,
                "publishable": report.is_publishable,
                "summary": report.summary(),
                "faces_examined": len(faces),
                "findings": [
                    {
                        "id": finding.finding_id,
                        "severity": finding.severity.value,
                        "entity": finding.entity,
                        "explanation": finding.explanation,
                        "suggested_action": finding.suggested_action,
                    }
                    for finding in report.findings
                ],
            },
        )
    )
    if not faces:
        ctx.warnings.append(
            "no geometry was readable, so the boundary partition was not "
            "checked. The remaining gates ran."
        )
    for finding in report.blocking:
        ctx.warnings.append(f"blocking: {finding.explanation}")


def remap(ctx: HandlerContext) -> None:
    """SEM.REMAP (§12.13-§12.15): reconcile names across a geometry change.

    RG2's engine, reached as a command. The Facade already runs reconciliation
    on every mutation (Contract A.2 rule 2); this exists for the case where a
    user wants to re-run it against an explicit revision pair and read the
    evidence.

    Conservative by policy, and not overridable here: `force` is refused rather
    than accepted, because "accept everything" is precisely the button that
    makes §20.5's zero-incorrect-remaps target meaningless.
    """
    if ctx.command.params.get("force"):
        raise NamingError(
            f"{ctx.command.command_id}: force= is not supported. §12.15's "
            f"acceptance rule is a conjunction of invariants, not a "
            f"suggestion; a flag that skips it would make the zero-incorrect-"
            f"remap target unmeasurable. Review the regions instead."
        )

    from ..semantic.reconcile import Reconciler  # noqa: PLC0415 - avoids a cycle

    from_revision = _sem_id(ctx, _require(ctx, "from_revision"))
    after = ctx.command.params.get("after")
    if after is None:
        # BUG-2628: absent, it is the document's own face signatures, read here (in the worker for a routed
        # command), not by the GUI before it submits: 3.3 s on the GUI thread for 2172 faces.
        from ..facade.dispatch import document_signatures  # noqa: PLC0415

        after = document_signatures(ctx.document)
        if not after:
            raise NamingError(
                f"{ctx.command.command_id}: no readable face geometry in this document, so there is nothing "
                f"to reconcile against (this is not 'everything mapped')"
            )
    if not isinstance(after, dict):
        raise NamingError(
            f"{ctx.command.command_id}: after={{reference: GeometricSignature}} "
            f"is required; it is the new revision's geometry"
        )

    before = _region_states(ctx.regions, _revision(ctx))
    report = Reconciler(
        lineage=ctx.command.params.get("lineage") or {},
        rule_matches=ctx.command.params.get("rule_matches") or {},
    ).reconcile(
        ctx.regions,
        from_revision=from_revision,
        to_revision=_revision(ctx),
        after=after,
    )
    after_states = _region_states(ctx.regions, _revision(ctx))

    ctx.artifacts.append(
        OperationArtifact(kind="reconciliation_report", payload=report.to_dict())
    )
    # BUG-2854: only a region the reconcile changed is an impact; a Remap that changes nothing is a read
    # (SEM.REMAP is in READ_ONLY_OPERATIONS), so it leaves no Undo step.
    changed = {sem_id for sem_id in set(before) | set(after_states) if before.get(sem_id) != after_states.get(sem_id)}
    if report.outcomes and not changed:
        ctx.warnings.append("nothing to remap: every region already names the current faces")
    for outcome in report.outcomes:
        if outcome.sem_id not in changed:
            continue
        ctx.impacts.append(
            SemanticImpact(
                sem_id=outcome.sem_id,
                effect={
                    "accepted_automatic": "modified",
                    "requires_review": "review_required",
                    "invalidated": "unmapped",
                }.get(outcome.outcome.value, "modified"),
                note=outcome.outcome.value,
            )
        )
    if report.blocks_publication:
        ctx.warnings.append(
            f"{len(report.review)} region(s) need review and "
            f"{len(report.invalidated)} could not be mapped. §12.16 blocks "
            f"publication until resolved."
        )


def _region_states(table, revision) -> dict:
    """``{sem_id: (members, signatures, status, review_state)}`` of every region in *revision* (BUG-2854).

    Read with ``has_membership`` so that taking the snapshot creates no membership row.
    """
    states = {}
    for sem_id, region in table.regions.items():
        membership = table.memberships.get((sem_id, revision)) if table.has_membership(sem_id, revision) else None
        states[sem_id] = (
            tuple(str(m) for m in membership.members) if membership is not None else None,
            dict(membership.signatures) if membership is not None else None,
            getattr(membership, "status", None),
            getattr(region, "review_state", None),
        )
    return states


# ------------------------------------------------------- review queue


#: The states a reviewer resolves. INVALIDATED appears twice in this file with
#: two meanings kept deliberately distinct: as an *input* here it is "a
#: reviewer already rejected this" (resolvable again after reassignment); as
#: reconciliation's output it is "no member could be mapped at all", which
#: empties the membership and blocks as an empty region instead.
_RESOLVABLE: frozenset[ReviewState] = frozenset(
    {ReviewState.PENDING_REVIEW, ReviewState.INVALIDATED}
)


def review_list(ctx: HandlerContext) -> None:
    """SEM.REVIEW.LIST (§12.15, WP-E4): what is waiting for a human.

    A query. Returns every region whose mapping is unresolved, with the
    context a reviewer needs to decide: role, criticality, member count, and
    membership status for the current revision. §12.15 requires review status
    to be visible; a queue nobody can enumerate is not a queue.
    """
    revision = _revision(ctx)
    state_filter = ctx.command.params.get("state")
    if state_filter is not None:
        try:
            wanted = {_enum(ReviewState, state_filter)}
        except ValueError:
            raise NamingError(
                f"{ctx.command.command_id}: unknown state {state_filter!r}; "
                f"expected one of {sorted(s.value for s in ReviewState)}"
            ) from None
    else:
        wanted = _RESOLVABLE

    entries = []
    for region in ctx.regions.regions.values():
        if region.review_state not in wanted:
            continue
        key = (region.sem_id, revision)
        membership = ctx.regions.memberships.get(key)
        entries.append(
            {
                "sem_id": str(region.sem_id),
                "display_name": region.display_name,
                "export_name": region.export_name,
                "role": region.role.value,
                "critical": region.is_critical,
                "published": region.is_published,
                "review_state": region.review_state.value,
                "member_count": membership.member_count if membership else 0,
                "membership_status": membership.status.value if membership else "absent",
            }
        )

    entries.sort(key=lambda e: (not e["critical"], e["display_name"]))
    ctx.artifacts.append(
        OperationArtifact(
            kind="review_queue",
            payload={"entries": entries, "count": len(entries)},
        )
    )
    if entries:
        critical = sum(1 for e in entries if e["critical"])
        ctx.warnings.append(
            f"{len(entries)} region(s) await review ({critical} critical). "
            f"§12.16 blocks publication until each is resolved."
        )


def review_resolve(ctx: HandlerContext) -> None:
    """SEM.REVIEW.RESOLVE (§12.15, WP-E4): the human decision itself.

    The operation the FC8 audit recorded as missing: "this matrix has no
    operation to review or approve a region -- nothing can move a region out of
    PENDING_REVIEW". This is that operation, and validate.py's gate hardened to
    BLOCKING in the same change, because blocking on a state that only this
    command can clear is now a queue rather than a dead end.

    `accept` records that the reviewer looked at the mapping evidence and the
    mapping is right: the region returns to REVIEWED_OK and its membership is
    CURRENT. `reject` records that it is wrong -- and a wrong mapping's members
    are not kept "for reference": the membership is cleared and marked
    UNMAPPED, so the region blocks as empty until someone reassigns the
    geometry deliberately (§12.16). Keeping the members while calling the
    mapping wrong would publish exactly the faces the reviewer just refused.

    Automation cannot reach this handler: the matrix row says `human_decision`
    and `is_permitted` refuses every non-human actor before the lifecycle
    starts. §12.15 wants reviewer identity recorded; the journal entry carries
    the actor, and the artifact repeats it so the decision is legible in the
    operation record too (§3.8).
    """
    region = _region(ctx, _require(ctx, "region"))
    decision = str(_require(ctx, "decision")).strip().lower()
    if decision not in REVIEW_DECISIONS:
        raise NamingError(
            f"{ctx.command.command_id}: decision must be 'accept' or 'reject', "
            f"got {decision!r}. There is no third option; 'defer' is spelled "
            f"by not calling this."
        )

    if region.review_state not in _RESOLVABLE:
        raise NamingError(
            f"{ctx.command.command_id}: {region.display_name!r} is "
            f"{region.review_state.value}, not awaiting review. Resolving a "
            f"region nobody doubted would counterfeit a review record."
        )

    revision = _revision(ctx)
    membership = ctx.regions.membership(region.sem_id, revision)
    was = region.review_state.value
    membership.forget_lost()

    if decision == "accept":
        if membership.is_empty and not region.is_interface:
            raise NamingError(
                f"{ctx.command.command_id}: {region.display_name!r} has no faces or bodies to accept. Add "
                f"them first (Named Regions > Add Selected Faces) or delete it"
            )
        region.review_state = ReviewState.REVIEWED_OK
        membership.status = RegionStatus.CURRENT
        _impact(ctx, region, "modified", f"review {was} -> accepted")
    else:
        cleared = membership.member_count
        for ref in list(membership.members):
            membership.remove(ref)
        membership.status = RegionStatus.UNMAPPED
        region.review_state = ReviewState.INVALIDATED
        _impact(ctx, region, "modified", f"review {was} -> rejected")
        if region.is_published:
            ctx.warnings.append(
                f"{region.display_name!r}: mapping rejected; {cleared} member(s) "
                f"cleared. The region now blocks publication as empty (§12.16) "
                f"until its geometry is reassigned (SEM.SURFACE.ADD_MEMBER) and "
                f"the region re-accepted."
            )

    ctx.artifacts.append(
        OperationArtifact(
            kind="review_decision",
            payload={
                "sem_id": str(region.sem_id),
                "display_name": region.display_name,
                "decision": decision,
                "from_state": was,
                "to_state": region.review_state.value,
                "reviewer": str(ctx.command.actor.value),
                "note": str(ctx.command.params.get("note", "")),
            },
        )
    )


# --------------------------------------------- rules, selections, advice
#
# Three commands that reach the 12.7/12.8/12.11 engines through the governed
# path. The engines were already built and unit-tested; without these they
# were unreachable by a script, a GUI or an agent, which is the same as not
# shipping them.


def _rule_entities(ctx: HandlerContext, target):
    """Face entities for a target object, or none when there is no kernel.

    The naming package deliberately imports no kernel, so the geometry adapter
    is borrowed lazily here exactly as the partition checks and
    `facade/dispatch.py` do it. Without a shape these commands still answer --
    they answer about nothing, and say so through `evaluated`.
    """
    shape = getattr(target, "Shape", None)
    if shape is None:
        return []
    try:
        from ..direct.handlers import all_face_info  # noqa: PLC0415 - lazy adapter
        from ..semantic.rules import entity_from_face_info  # noqa: PLC0415

        return [
            entity_from_face_info(face) for face in all_face_info(shape, target)
        ]
    except Exception:  # noqa: BLE001 - a shapeless stub is not an error here
        return []


def _rule_target(ctx: HandlerContext):
    name = ctx.command.params.get("target")
    if name is None:
        return None, ""
    getter = getattr(ctx.document, "getObject", None)
    target = getter(str(name)) if callable(getter) else None
    if target is None:
        raise NamingError(
            f"{ctx.command.command_id}: no object {name!r} in this document"
        )
    return target, str(name)


def _definition(ctx: HandlerContext, value):
    from ..semantic.rules import SelectionRuleDefinition  # noqa: PLC0415

    if isinstance(value, SelectionRuleDefinition):
        return value
    try:
        return SelectionRuleDefinition.from_dict(value)
    except KeyError as exc:
        raise NamingError(
            f"{ctx.command.command_id}: the rule is missing the field {exc.args[0]!r}"
        ) from None
    except Exception as exc:  # noqa: BLE001 - a malformed rule is a caller error
        raise NamingError(f"{ctx.command.command_id}: {exc}") from None


def rule_evaluate(ctx: HandlerContext) -> None:
    """SEM.RULE.EVALUATE (12.8): evaluate a selection rule. Read-only.

    12.8 requires rules to "be previewable and must report how many entities
    they match", and this is that on the semantics side rather than through
    DIRECT.SELECT.RULE. A rule is a naming instrument first: it exists to
    decide which faces a named region should hold, so an agent must be able to
    look before it names. Nothing is created and no membership moves.
    """
    from ..semantic.rules import RuleContext  # noqa: PLC0415

    rule = _definition(ctx, _require(ctx, "rule"))
    target, target_name = _rule_target(ctx)
    entities = _rule_entities(ctx, target) if target is not None else []

    context = RuleContext.from_entities(entities)
    match = rule.preview(entities, context)

    payload = {
        "rule": rule.to_dict(),
        "description": rule.describe(),
        "target": target_name,
        "entities": list(match.references),
        "count": match.count,
        "evaluated": match.evaluated,
        "statistics": dict(match.statistics),
    }
    previous = ctx.command.params.get("previous")
    if previous is not None:
        # 6.1: reinvoking a saved selection after a geometry change. The churn
        # is the point -- a rule that quietly gained three faces has quietly
        # changed a boundary.
        payload["diff"] = match.diff([str(ref) for ref in previous]).to_dict()
    if ctx.command.params.get("explain"):
        payload["explain"] = rule.explain(entities, context)

    ctx.artifacts.append(OperationArtifact(kind="rule_match", payload=payload))


def _refuse_missing_members(ctx: HandlerContext, members) -> None:
    """BUG-2957: an 'Object.FaceN' member must name an object of this document and a sub-element it has.

    A plain word must name an object, a region or a saved selection (F-16-5). Other member forms (semantic IDs, the bare
    'Face7' DIRECT.SELECT.RULE answers with for a topology it was given) are left to the selection's own resolution.
    """
    import re  # noqa: PLC0415

    document = ctx.document
    if document is None:
        return
    table = getattr(ctx, "regions", None)
    known = None
    if hasattr(table, "regions"):
        known = {str(word) for sem_id, region in table.regions.items() for word in (sem_id, region.display_name)}
        known |= set(getattr(getattr(table, "selections", None), "selections", None) or ())
    missing = []
    for member in members:
        found = re.fullmatch(r"([^.]+)\.((Face|Edge|Vertex)(\d+))", member)
        if not found:
            if known is not None and re.fullmatch(r"(?!\w+_[0-9A-Z]{26}$|(Face|Edge|Vertex)\d+$)\w+", member) and member not in known \
                    and document.getObject(member) is None:
                missing.append(member)
            continue
        obj = document.getObject(found.group(1))
        shape = getattr(obj, "Shape", None) if obj is not None else None
        count = len(getattr(shape, found.group(3) + "es" if found.group(3) == "Vertex" else found.group(3) + "s", ()))
        if obj is None or not 1 <= int(found.group(4)) <= count:
            missing.append(member)
    if missing:
        raise input_error(NamingError(
            f"{ctx.command.command_id}: no such entity {', '.join(repr(m) for m in missing)} in this document; "
            f"members must name an existing object and one of its faces, edges or vertices"), "MISSING_REFERENCE")


def selection_save(ctx: HandlerContext) -> None:
    """SEM.SELECTION.SAVE (12.7): persist a named selection.

    12.7 allows static, rule-based, history-based and hybrid selections. A
    static one records the entities it names; a rule-based one records the rule
    and is recomputed on demand, which is what lets it survive a geometry
    change (6.1). Given both, the selection is hybrid: the members are what it
    resolved to, and the rule is how it can be checked again later.
    """
    from ..semantic.rules import (  # noqa: PLC0415
        NamedSelection,
        RuleLibrary,
        SelectionMode,
    )

    name = str(_require(ctx, "name")).strip()
    if not name:
        raise NamingError(f"{ctx.command.command_id}: a selection needs a name")

    members = tuple(str(item) for item in (ctx.command.params.get("members") or ()))
    _refuse_missing_members(ctx, members)
    given = ctx.command.params.get("rule")
    rule = _definition(ctx, given) if given is not None else None

    if not members and rule is None:
        raise NamingError(
            f"{ctx.command.command_id}: a saved selection needs members or a "
            f"rule; one holding neither names nothing and would resolve empty "
            f"for ever"
        )

    if rule is None:
        mode = SelectionMode.STATIC
    elif members:
        mode = SelectionMode.HYBRID
    else:
        mode = SelectionMode.RULE

    library = getattr(ctx.regions, "selections", None)
    if not isinstance(library, RuleLibrary):
        library = RuleLibrary()
        try:
            ctx.regions.selections = library
        except Exception:  # noqa: BLE001 - table need not accept attributes
            pass

    # 12.7 identity is the selection_id, not the name -- that is the whole
    # reason the ID exists, so that renaming a group does not break whatever
    # points at it. Constructing `NamedSelection(...)` directly leaves
    # `selection_id` at its None default and nothing downstream ever assigns
    # one, so every saved group used to report `selection_id: ""` and there was
    # no identity to point at. `create` is the constructor that mints one.
    previous = library.selections.get(name)
    fields = dict(
        mode=mode,
        members=members,
        rule=rule,
        description=str(ctx.command.params.get("description", "")),
    )
    if previous is not None and previous.selection_id is not None:
        # Re-saving under an existing name is how 6.1's "convert a saved
        # selection into a dynamic rule" is expressed: the same group, widened.
        # Minting a fresh ID there would break every pointer at the moment the
        # user converted it -- exactly the failure the ID is meant to prevent.
        selection = NamedSelection(
            name=name, selection_id=previous.selection_id, **fields
        )
    else:
        selection = NamedSelection.create(name, **fields)
    try:
        replacing = previous is not None
        stored = (
            library.replace_selection(selection)
            if replacing
            else library.add(selection)
        )
    except Exception as exc:  # noqa: BLE001 - surfaced to the caller as a rollback
        raise NamingError(f"{ctx.command.command_id}: {exc}") from None

    ctx.artifacts.append(
        OperationArtifact(
            kind="named_selection",
            payload={
                "name": stored.name,
                "mode": stored.mode.value,
                "members": list(stored.members),
                "member_count": len(stored.members),
                "rule": stored.rule.to_dict() if stored.rule else None,
                "replaced": replacing,
                "selection_id": str(stored.selection_id or ""),
            },
        )
    )


def suggest_names(ctx: HandlerContext) -> None:
    """SEM.SUGGEST_NAMES (12.11): advisory naming assistance. Read-only.

    12.11 states that automatic naming "is advisory" and that the UI "must show
    the reason and confidence". So every suggestion carries both, and there is
    no parameter that applies one. A command able to apply its own guess would
    be an automatic renamer with a confirmation dialog -- which is exactly what
    12.11 declines to be, and 11.1 forbids suggestions from silently
    overwriting an existing name.
    """
    from ..semantic.suggest import (  # noqa: PLC0415
        NamingAdvisor,
        SuggestionContext,
        categorise,
    )

    target, target_name = _rule_target(ctx)
    entities = _rule_entities(ctx, target) if target is not None else []

    flow = ctx.command.params.get("flow_direction")
    # D-B034-1: the inlet/outlet suggestion needs the model bounds to find the faces at the ends of the flow; without
    # them the extreme-face test was always false and the flow direction did nothing. Given only with a flow
    # direction, so the suggestions made without one stay as they were.
    from ..semantic.rules import RuleContext  # noqa: PLC0415
    context = SuggestionContext(
        flow_direction=tuple(float(v) for v in flow) if flow else None,
        rules=RuleContext.from_entities(entities) if flow else RuleContext(),
    )
    advisor = NamingAdvisor()
    limit = max(1, int(ctx.command.params.get("limit", 5) or 5))

    suggestions = []
    named = _assigned_subelements(ctx, target_name) if target_name else frozenset()
    for entity in entities:
        if str(entity.reference).rsplit(".", 1)[-1] in named:
            continue  # D-B034-10: a face a region already holds keeps its name (11.1)
        best = advisor.best(entity, context)
        if best is None:
            continue
        suggestions.append(
            {
                "entity": entity.reference,
                "display_name": best.display_name,
                "export_name": best.export_name,
                "role": best.role.value,
                "confidence": round(float(best.confidence), 4),
                "confidence_category": categorise(best.confidence).value,
                "source": best.source.value,
                "reason": best.reason,
                "advisory": True,
            }
        )

    suggestions.sort(key=lambda item: (-item["confidence"], item["entity"]))
    unique_suggested_names(suggestions)
    ctx.artifacts.append(
        OperationArtifact(
            kind="name_suggestions",
            payload={
                "target": target_name,
                "evaluated": len(entities),
                "count": len(suggestions),
                "advisory": True,
                "applied": False,
                "suggestions": suggestions[:limit],
            },
        )
    )


def unique_suggested_names(suggestions: list) -> list:
    """D-B034-2: suggestions that share a name are numbered in order (wall_Duct, wall_Duct_2, ...), display and export
    name alike, so a batch that accepts several of them is not refused for a repeated export name."""
    seen: dict[str, int] = {}
    for item in suggestions:
        key = str(item.get("export_name") or item.get("display_name") or "").lower()
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            item["display_name"] = "%s_%d" % (item["display_name"], seen[key])
            item["export_name"] = "%s_%d" % (item["export_name"], seen[key])
    return suggestions


def _assigned_subelements(ctx: HandlerContext, object_name: str) -> frozenset[str]:
    """Subelements of *object_name* that some region already claims (§11.1).

    Read from the current revision's memberships rather than from the regions,
    because membership is per-revision (§12.18): a face named two revisions ago
    and released since is not assigned now, and proposing it is correct.
    """
    revision = _revision(ctx)
    claimed: set[str] = set()
    for region in ctx.regions.regions.values():
        membership = ctx.regions.memberships.get((region.sem_id, revision))
        if membership is None:
            continue
        for ref in membership.members:
            if ref.object_name == object_name and ref.subelement:
                claimed.add(ref.subelement)
    return frozenset(claimed)


def auto_group(ctx: HandlerContext) -> None:
    """SEM.AUTO_GROUP (§12.11, §3.10): advisory grouping. Proposes only.

    The sibling of SEM.SUGGEST_NAMES one level up: that command proposes what a
    face should be called, this proposes which faces are one thing. §12.11's
    "automatic naming is advisory" governs both, so this handler creates no
    region, renames nothing, and joins nothing -- there is no `apply` parameter,
    because a command able to commit its own guess would be an automatic
    grouper with a confirmation dialog.

    Two consequences are written into the payload rather than left implied.
    `applied`/`committed` are False on the record itself, so a proposal that
    crossed into a GUI or an agent cannot arrive looking like a decision
    (§3.10). And every candidate declares `proposed_review_state: unreviewed`
    -- the state it would land in if a human accepted it. §12.15's
    ACCEPTED_AUTOMATIC is not reachable from here; inventing a review
    acceptance is the counterfeit SEM.REVIEW.RESOLVE already refuses.

    The matrix row is `human_review_required`, so `is_permitted` refuses every
    non-human actor before the lifecycle starts (§15.5), and a user's own run
    lands in REQUIRES_REVIEW rather than COMMITTED. Both are the point: a
    suggestion that committed as publishable would be a settled fact.

    Faces that already belong to a region are excluded before any signal runs.
    A user accepting a plausible-looking group must not silently re-home
    geometry they had already named (§11.1).

    §30 wants naming present from the start rather than postponed to export,
    and this is the authoring-time half of that: it runs on whatever is
    modelled now, proposes structure while the model is still being built, and
    reports how much of it nobody has named yet -- so the partition §12.16
    gates on is something a user grows, not something they assemble at publish
    time. It does not shortcut that work; it points at it.
    """
    from ..semantic.grouping import (  # noqa: PLC0415
        GroupingContext,
        RegionGrouper,
    )

    target, target_name = _rule_target(ctx)
    entities = _rule_entities(ctx, target) if target is not None else []

    context = GroupingContext(
        assigned=_assigned_subelements(ctx, target_name) if target_name else frozenset()
    )
    grouper = RegionGrouper()
    considered = grouper.considered(entities, context)
    groups = grouper.propose(entities, context)
    limit = max(1, int(ctx.command.params.get("limit", 20) or 20))

    ctx.artifacts.append(
        OperationArtifact(
            kind="group_candidates",
            payload={
                "target": target_name,
                "evaluated": len(entities),
                "considered": len(considered),
                "count": len(groups),
                "advisory": True,
                "applied": False,
                "committed": False,
                "regions_created": 0,
                "groups": [group.to_dict() for group in groups[:limit]],
            },
        )
    )
    ctx.warnings.append(
        f"{len(groups)} candidate grouping(s) proposed for {len(considered)} "
        f"unnamed face(s). These are suggestions with a confidence, not "
        f"regions: nothing was created or renamed (§12.11). Accept one by "
        f"naming its members with SEM.SURFACE.CREATE."
    )


HANDLERS = {
    "SEM.SURFACE.CREATE": surface_create,
    "SEM.BOUNDARY_GROUP.CREATE": boundary_group_create,
    "SEM.FACE_ZONE_INTENT.CREATE": face_zone_intent_create,
    "SEM.SURFACE.ADD_MEMBER": surface_add_member,
    "SEM.SURFACE.SPLIT": surface_split,
    "SEM.SURFACE.MERGE": surface_merge,
    "SEM.VOLUME.CREATE": volume_create,
    "SEM.CELL_ZONE_INTENT.CREATE": cell_zone_intent_create,
    "SEM.SURFACE.CLASSIFY": surface_classify,
    "SEM.VOLUME.CLASSIFY": volume_classify,
    "SEM.INTERFACE.CREATE": interface_create,
    "SEM.RENAME.DISPLAY": rename_display,
    "SEM.RENAME.EXPORT": rename_export,
    "SEM.BULK_RENAME": bulk_rename,
    "SEM.RULE.EVALUATE": rule_evaluate,
    "SEM.SELECTION.SAVE": selection_save,
    "SEM.SUGGEST_NAMES": suggest_names,
    "SEM.AUTO_GROUP": auto_group,
    "SEM.DETECT_OVERLAP": detect_overlap,
    "SEM.FIND_UNASSIGNED": find_unassigned,
    "SEM.VALIDATE": validate,
    "SEM.REMAP": remap,
    "SEM.REVIEW.LIST": review_list,
    "SEM.REVIEW.RESOLVE": review_resolve,
}


def register_all(facade: Facade) -> list[str]:
    """Register every FC7 naming handler. Returns the operation IDs bound."""
    from .identity_handlers import HANDLERS as identity_handlers  # noqa: PLC0415 - CR-03, imports this module

    from .region_io import HANDLERS as region_io_handlers  # noqa: PLC0415 - CF-6, imports this module

    from .region_edit import HANDLERS as region_edit_handlers  # noqa: PLC0415 - A6-02, imports this module

    from .interface_ops import HANDLERS as interface_handlers  # noqa: PLC0415 - FoamMesh F2-F15, imports this module

    handlers = {**HANDLERS, **identity_handlers, **region_io_handlers, **region_edit_handlers, **interface_handlers}
    for operation_id, handler in handlers.items():
        facade.register(operation_id, handler)
    return sorted(handlers)
