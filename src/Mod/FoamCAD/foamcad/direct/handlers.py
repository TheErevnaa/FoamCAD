# SPDX-License-Identifier: LGPL-2.1-or-later
"""Direct edit handlers (Master Plan 7, FC4).

The SpaceClaim-like tools of 5.2 and 7.1-7.6, behind the Facade like everything
else (3.5). 2.4 is worth restating here since this is the module that most
invites the comparison:

    SpaceClaim is an interaction benchmark, not a compatibility or parity
    claim.

Geometry maths lives in `stack` as pure functions; this module binds those to
the Facade and to the document. Every edit that changes a shape becomes a
Direct Edit Stack node -- never an in-place shape swap -- so 3.9's "auditable
document features ... rather than irreversibly replacing the entire model
without lineage" holds by construction.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from ..facade.dispatch import Facade, HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact, Quantity
from ..facade.params import input_error
from ..facade.result_names import next_label
from ..cad.handlers import GeometryError, _doc, _foamcad, _object, _record, _recompute, _require
from ..cad.handlers import crossing_step, _self_intersecting  # noqa: F401 - BUG-3906 (tests reach them here)
from ..cad.partdesign import stand_beside
from ..cad.units import to_deg, to_mm, to_mm2
from ..semantic.ids import IdKind
from ..semantic.rules import (
    RuleContext,
    RuleError,
    SelectionRuleDefinition,
    entity_from_face_info,
    predicate_from_dict,
)
from . import relations as rel
from . import stack
from .selection import FaceInfo, SelectionIntent, blend_chain, tangent


def free_edge_hashes(shape, faces=None) -> frozenset:
    """Hashes of the edges of *shape* that border no second face (§9.1, §12.8).

    Computed once for the whole shape because it cannot be answered face by
    face: "this edge borders nothing on its far side" is a statement about the
    shape, and asking it per candidate would be quadratic on exactly the large
    imported shells §9.1 wants it for.

    Two corrections separate this from the obvious tally over `face.Edges`,
    and both were found by running it on closed solids that must report zero:

      * **Count wire uses, not face uses.** A periodic face -- every cylinder,
        cone, sphere and torus -- carries a *seam* edge, which belongs to that
        one face and would tally as free. `face.Edges` lists it once;
        `wire.OrderedEdges` lists it twice, once in each direction, which is
        what a seam topologically is. Tallied naively, every through-bore in a
        perfectly closed plate reported an opening.
      * **Skip degenerate edges.** A sphere's poles are zero-length edges used
        once. They bound nothing and are not holes.

    Keyed by `hashCode()`, the same edge identity `FaceInfo.edge_hashes` and
    the `connected` predicate already use, so a face cannot be adjacent by one
    measure and free by the other.
    """
    counts: dict = {}
    for face in shape.Faces if faces is None else faces:  # BUG-2390: the caller's list, not a rebuilt one
        for wire in face.Wires:
            for edge in wire.OrderedEdges:
                key = edge.hashCode()
                counts[key] = (counts[key][0] + 1, edge) if key in counts else (1, edge)
    # BUG-4131: judged on the wires' own edges; an edge of `shape.Edges` in no wire has no use and was never free,
    # and that list (one call, 23-75 ms with the GIL held on a pavilion shell) kept the window waiting
    return frozenset(
        key for key, (uses, edge) in counts.items() if uses == 1 and not getattr(edge, "Degenerated", False)
    )


def _owner_names(owner) -> tuple[str, str]:
    """(object name, assembly component) for the object a shape belongs to.

    §12.8 asks for "parent body or component" and §8.3 for preserved component
    names, which are two different things: the body is the document object,
    and the component is the container it sits in. FoamCAD models the latter
    as a geometric feature group -- an `App::Part` -- so that is what is read.

    An object in no container yields "", which is absence and not a guess. A
    plain document group is deliberately not treated as a component: it is a
    tree convenience with no placement of its own, and reporting one as an
    assembly container would put a container name on a face that has none.
    """
    if owner is None:
        return "", ""
    name = str(getattr(owner, "Name", "") or "")
    component = ""
    getter = getattr(owner, "getParentGeoFeatureGroup", None)
    if callable(getter):
        try:
            parent = getter()
        except Exception:  # noqa: BLE001 - a stub object need not have a tree
            parent = None
        if parent is not None:
            component = str(getattr(parent, "Name", "") or "")
    return name, component


def smooth_edge_hashes(faces) -> frozenset:
    """BUG-3630: hashes of the edges two faces share where they meet smoothly: their normals agree at the edge's
    middle (the test `stack._band_offset` uses to refuse a face alone from a tangent chain)."""
    owners: dict = {}
    for face in faces:
        for edge in face.Edges:
            owners.setdefault(edge.hashCode(), (edge, []))[1].append(face)
    smooth = set()
    for key, (edge, pair) in owners.items():
        if len(pair) != 2:
            continue
        try:
            if pair[0].isSame(pair[1]):  # a seam: one face on both sides
                continue
            middle = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2)
            first, second = (face.normalAt(*face.Surface.parameter(middle)) for face in pair)
        except Exception:  # noqa: BLE001 - a degenerate edge has no middle to judge by
            continue
        if abs(first.dot(second)) > 1.0 - 1e-6:
            smooth.add(key)
    return frozenset(smooth)


def face_info(shape, index: int, *, owner=None, free_edges=None, face=None, smooth=None) -> FaceInfo:
    """Extract selection data for one face (1-based index).

    Read once, matched many times: the selection predicates are pure functions
    of this record, so rule evaluation never calls back into the kernel.

    `owner` is the document object the shape belongs to, and `free_edges` the
    shape's free-edge hashes. Both are optional and both default to *absent*
    rather than to a plausible value: a caller that reads one face without
    them gets a record whose provenance and free-edge status are None, which
    the §12.8 predicates decline. `all_face_info` supplies both, so the
    governed path never produces such a record.
    """
    if face is None:  # `shape.Faces` rebuilds the whole list on every read
        face = shape.Faces[index - 1]
    surface = face.Surface
    surface_type = type(surface).__name__

    centre = face.CenterOfMass
    normal = None
    plane_offset = None
    radius = None
    axis = None

    try:
        vector = stack.outward_normal(face)
        normal = (round(vector.x, 9), round(vector.y, 9), round(vector.z, 9))
    except Exception:  # noqa: BLE001 - some surfaces have no single normal
        normal = None

    if surface_type == "Plane" and normal is not None:
        point = face.valueAt(*face.ParameterRange[:2])
        plane_offset = round(
            point.x * normal[0] + point.y * normal[1] + point.z * normal[2], 9
        )

    if hasattr(surface, "Radius"):
        radius = round(float(surface.Radius), 9)
    if hasattr(surface, "Axis"):
        a = surface.Axis
        axis = (round(a.x, 9), round(a.y, 9), round(a.z, 9))

    free_edge_count = None
    is_opening = None
    edge_keys = [e.hashCode() for e in face.Edges]  # BUG-2390: `face.Edges` read once (it rebuilds the list)
    if free_edges is not None:
        # §12.8 "opening/free-edge status": a face carrying free edges bounds
        # an opening. On a closed solid this is zero for every face -- a
        # measurement that happens to agree with what the old fabricated
        # default asserted, which is exactly why taking it matters: the same
        # zero now means something.
        free_edge_count = sum(1 for key in edge_keys if key in free_edges)
        is_opening = free_edge_count > 0

    box = face.BoundBox
    object_name, component = _owner_names(owner)

    return FaceInfo(
        reference=f"Face{index}",
        surface_type=surface_type,
        area=round(face.Area, 9),
        centroid=(round(centre.x, 9), round(centre.y, 9), round(centre.z, 9)),
        normal=normal,
        radius=radius,
        axis=axis,
        is_internal=stack._is_internal(face) if surface_type == "Cylinder" else False,
        edge_hashes=frozenset(edge_keys),
        plane_offset=plane_offset,
        # A face's boundary wires. More than one means the face has a hole in
        # it, which is what §12.8's loop-count predicate is asked for.
        loop_count=len(face.Wires),
        free_edge_count=free_edge_count,
        is_opening=is_opening,
        bounds=(
            round(box.XMin, 9), round(box.YMin, 9), round(box.ZMin, 9),
            round(box.XMax, 9), round(box.YMax, 9), round(box.ZMax, 9),
        ),
        object_name=object_name,
        component=component,
        smooth_edges=None if smooth is None else frozenset(key for key in edge_keys if key in smooth),
    )


def part_hashes(shape):
    """`hashCode`, apart from the place: a compound by its parts, a moved shape as the unmoved one and its place.

    BUG-4779: a link or an assembly puts its shape together at every read of `Shape`, with a new compound or a new
    location, and OCCT hashes those by address. So its own hash never matched, and every command in a document with
    named regions read all its faces again, twice (300 faces 0.7 s, 2000 faces 7 s, ERE-3).
    """
    if getattr(shape, "ShapeType", "") == "Compound":
        return tuple(part_hashes(part) for part in shape.SubShapes)
    place = getattr(shape, "Placement", None)
    if place is None or place.isIdentity():
        return shape.hashCode()
    import Part  # noqa: PLC0415

    unmoved = Part.Shape(shape)
    unmoved.Placement = type(place)()
    return unmoved.hashCode(), tuple(place.toMatrix().A)


def all_face_info(shape, owner=None, faces=None, smooth_edges=True) -> list[FaceInfo]:
    """Every face of *shape* as a selection record.

    The free-edge set is computed once here and shared, for the reason
    `free_edge_hashes` documents: it is a property of a face *within its
    shape*, and a per-face extraction that rebuilt it would be quadratic.
    With ``smooth_edges=False`` the records' `smooth_edges` stay None (not measured): a caller that never reads
    them, such as the document signature walk, skips `smooth_edge_hashes` (a quarter of that walk, RG6).
    """
    if faces is None:  # BUG-2390: `shape.Faces` rebuilds the list; a caller that has it passes it
        faces = shape.Faces
    free_edges = free_edge_hashes(shape, faces)
    smooth = smooth_edge_hashes(faces) if smooth_edges else None  # BUG-3630
    return [
        face_info(shape, i, owner=owner, free_edges=free_edges, face=face, smooth=smooth)
        for i, face in enumerate(faces, start=1)
    ]


def _targets(ctx: HandlerContext, base) -> list[str]:
    """Resolve the faces an edit applies to.

    Accepts explicit `faces`, or a `seed` plus an `intent` -- 7.1's selection
    intent, so a user picks one face and gets the tangent chain or the coplanar
    set without listing them.
    """
    explicit = ctx.command.params.get("faces")
    if explicit:
        return [f"Face{int(i)}" for i in explicit]

    seed_index = ctx.command.params.get("seed")
    if seed_index is None:
        raise input_error(GeometryError(
            f"{ctx.command.command_id}: pass faces=[n, ...] or seed=n with an "
            f"optional intent"
        ))

    shape = base.Shape
    seed_index = int(seed_index)
    if not 1 <= seed_index <= len(shape.Faces):
        raise GeometryError(
            f"{ctx.command.command_id}: seed face {seed_index} does not exist; "
            f"{base.Name} has {len(shape.Faces)} faces"
        )

    intent = SelectionIntent(str(ctx.command.params.get("intent") or "single"))
    if intent is SelectionIntent.CHAMFER_CHAIN:
        return chamfer_chain_faces(shape, seed_index)
    candidates = all_face_info(shape)
    return stack_expand(candidates[seed_index - 1], candidates, intent)


def stack_expand(seed, candidates, intent):
    from .selection import expand  # noqa: PLC0415

    return expand(seed, candidates, intent)


def chamfer_chain_faces(shape, seed_index: int) -> list[str]:
    """BUG-4275: the chamfer chain through Face`seed_index` (["FaceN", ...]); the seed alone when it is no chamfer."""
    from ..prep.defeature_rules import chamfer_chain  # noqa: PLC0415

    return [f"Face{i}" for i in chamfer_chain(shape, seed_index)]


def _option_summary(options: dict | None) -> dict:
    """Render an edit's kind-specific options for the operation record.

    A document object (the sweep path) becomes its Name: the record is written
    to the journal and has to stay serialisable, and a name is what a reader
    can act on anyway.
    """
    summary = {}
    for key, value in (options or {}).items():
        if hasattr(value, "Name") and hasattr(value, "TypeId"):
            summary[key] = value.Name
        elif isinstance(value, (str, bool, int, float)):
            summary[key] = value
        elif isinstance(value, (tuple, list)):
            summary[key] = [float(v) for v in value]
        else:  # pragma: no cover - no such option today
            summary[key] = repr(value)
    return summary


#: Kinds that move a face as a straight slab along its normal.
_SLAB_KINDS = frozenset({stack.KIND_PULL_PLANAR, stack.KIND_MOVE_FACE, stack.KIND_MOVE_FACE_ALONG,
                         stack.KIND_OFFSET_FACE})


def _shaped_neighbours(shape, targets: list[str], distance_mm: float | None = None) -> list[str]:
    """Faces next to the targets that a slab edit will not extend: rounds and
    drafted walls (IA-A-02), by `stack.shaped_neighbours`. With the distance
    of a plain normal pull, none when the pull follows them instead (IA-A-01
    stage 2, `stack.follow_neighbours`)."""
    moved = stack._resolve_faces(shape, targets)
    if stack.extends_planar_neighbours(shape, moved) and (
            distance_mm is None or abs(distance_mm) <= 1e-9 or stack.follows(shape, moved, distance_mm)):
        return []  # IA-A-01 stage 1: the drafted walls are extended, not left behind
    shaped = stack.shaped_neighbours(shape, moved)
    if shaped and distance_mm is not None and abs(distance_mm) > 1e-9 \
            and stack.follows(shape, moved, distance_mm):
        return []
    # by face number: the order the edges were walked differs between a body and its healed copy (worker)
    return [f"Face{n}" for n in sorted(next(i for i, f in enumerate(shape.Faces, 1) if f.isSame(other))
                                       for other in shaped)]


def warn_shaped_neighbours(ctx: HandlerContext, base, targets: list[str],
                           distance_mm: float | None = None, known: list[str] | None = None) -> None:
    """Warn when a slab-style pull leaves drafted or rounded neighbours behind; `known`: the worker's answer for
    this base and pull (offload_compute), so the owner thread does not scan them again."""
    shaped = _shaped_neighbours(base.Shape, targets, distance_mm) if known is None else known
    if shaped:
        ctx.warnings.append(
            f"{ctx.command.command_id}: neighbouring face(s) {', '.join(shaped)} of "
            f"{base.Name} are drafted or rounded. This edit moves the face as a "
            f"straight slab and does not extend or re-apply them, so the result "
            f"may have a step or a thin rim there; check it."
        )


def _attested_shape(pre, obj) -> bool:
    """The node holds the shape the worker attested (its payload says valid).

    By TShape (`isPartner`): `_assign` gives the node's shape the node's Placement as its Location, so `isSame`
    (which also compares the Location) never held (PLAN-021 2A); validity and volume do not depend on a rigid
    Location."""
    try:
        return bool(pre.payload.get("valid")) and obj.Shape.isPartner(pre.shape) is True
    except Exception:  # noqa: BLE001 - not comparable: validate it in-process
        return False


def _attested_material(pre) -> tuple[float, float] | None:
    """PLAN-021 2A worker attest (item 4): the worker's (material before, material after) for an attested node.

    Only when the worker read the base from binary BREP (exact: the same numbers the host would measure; the
    staged digest is already checked) -- a text fallback leaves the host measuring. The caller has checked that
    the node holds the attested shape (`_attested_shape`)."""
    material = pre.payload.get("material") if pre is not None else None
    if not isinstance(material, dict) or material.get("base_format") != "binary":
        return None
    try:
        return float(material["before"]), float(material["after"])
    except (KeyError, TypeError, ValueError):
        return None


def enclosed_voids(before, after) -> int:
    """How many more inner shells (shells beyond one per solid) `after` has than `before`: each is a cavity sealed
    inside the material. A result that only split into more solids has none."""
    try:
        return (max(0, len(after.Shells) - len(after.Solids) - max(0, len(before.Shells) - len(before.Solids)))
                if after.Solids else 0)
    except Exception:  # noqa: BLE001 - cannot tell
        return 0


def warn_enclosed_void(ctx: HandlerContext, before, after) -> None:
    """BUG-3597/3599: an edit that seals a void inside the body (a keyway buried by a cylinder Pull, a Pocket wholly
    inside the material) is invisible from outside; say so."""
    count = enclosed_voids(before, after)
    if count:
        ctx.warnings.append(
            f"{ctx.command.command_id}: the result encloses {count} void{'s' if count > 1 else ''} inside the "
            f"material, not visible from outside (for example a keyway or pocket sealed off). Undo if that was not "
            f"intended.")


def _pull_refusal(ctx: HandlerContext, base, targets: list[str], exc) -> GeometryError:
    """``exc`` as the GeometryError of this command. BUG-3986: a pull refused for its material (`check_pull_material`)
    on a body whose faces already cross each other names that cause and its route, not a wrong kernel body: the
    verdicts stored on the body and its steps (D22), else the check of the picked faces and their neighbours."""
    text = str(exc)
    if not text.startswith("the kernel returned a wrong body"):
        return GeometryError(f"{ctx.command.command_id}: {text}")
    from ..cad import crossing  # noqa: PLC0415

    where = None
    try:
        where = crossing_step(base, then="pull", full=False)
        if where is None and crossing.stored(base) is None and crossing.local_crossing(
                base.Shape, [stack._face_index(t) for t in targets], _self_intersecting):
            where = (f"They cross next to {', '.join(targets)}. Surface > Analyse > Check Self-Intersection names "
                     f"the step that made the crossing: change or remove that step, or repair the body, then pull "
                     f"again.")
    except Exception:  # noqa: BLE001 - the check could not run: the material refusal as it was
        where = None
    if where is None:
        return GeometryError(f"{ctx.command.command_id}: {text}")
    return GeometryError(
        f"{ctx.command.command_id}: {base.Label}'s faces cross each other (it fails the self-intersection check), "
        f"so the pull could not make a sound body and was refused. {where} The previous revision is kept.",
        diagnostics=[{"kind": "pull_refused", "object": base.Name, "self_intersecting": True, "kernel": text}])


def _push(
    ctx: HandlerContext,
    base,
    kind: str,
    targets: list[str],
    distance_mm: float,
    label: str,
    options: dict | None = None,
):
    """Push a Direct Edit Stack node and recompute it.

    3.9: the base is retained as a child, not consumed. 7.7: the user can roll
    back to it.

    Every operation routed through here moves material, so the record says how
    much (3.8: no silent geometry modification). The comparison is between
    *magnitudes*: `Shape.Volume` is a signed integral, and a boolean that flips
    a solid's orientation returns the same material as a negative number.
    Differencing the signed values reads that flip as a change of twice the
    part, which buries every real deviation under a false one.
    """
    doc = _doc(ctx)

    # Resolve the targets before touching the document. FoamCAD catches
    # exceptions raised inside a feature's execute() and simply marks the
    # object Invalid, so a precise message ("Face9999 no longer exists; the
    # base has 8 faces") would be swallowed and the user would see only
    # "failed to recompute". Validating here keeps the diagnosis, and means a
    # doomed edit never creates a node at all.
    try:
        stack._resolve_faces(base.Shape, targets)
        # Same reasoning, one step further: everything a kind can refuse from
        # its base shape and its parameters alone is refused here, so the
        # diagnosis survives instead of being flattened into "Invalid".
        pre = getattr(ctx, "precomputed", None)
        faces = [stack._face_index(t) for t in targets]
        if (kind == stack.KIND_PULL_PLANAR and not options and pre is not None and pre.shape is not None
                and pre.matches_pull(base, faces, distance_mm)):
            # BUG-2181: the worker already computed this pull (and attested it); only the checks that are
            # decidable from the base shape remain, and the node's first execute takes the worker's shape.
            stack.check_reach(base.Shape, distance_mm)
            stack.seed_prechecked(base.Shape, targets, distance_mm, pre.shape)
            if pre.payload.get("valid") is True:
                # the worker validated this very result (digest-checked BREP): the node's recompute check
                # (cad.handlers._checked_valid) reads the mark instead of isValid on the owner (13.7 s, vents50)
                stack.mark_valid(pre.shape)
        else:
            pre = None
            checked = dict(options or {})
            if checked.get("from_face"):  # the path as seen from the body, which may stand in another component
                checked["path_shape"] = stack.shape_seen_from(base, checked["path_shape"])
            stack.precheck(kind, base.Shape, targets, distance_mm, checked)
    except stack.DirectEditError as exc:
        raise _pull_refusal(ctx, base, targets, exc) from exc

    try:
        obj = stack.create(
            doc, base, kind, targets, distance_mm,
            ctx.command.params.get("name", label), options,
        )
    except stack.DirectEditError as exc:
        raise GeometryError(f"{ctx.command.command_id}: {exc}") from exc
    try:
        with stack.capture_refusal(obj) as capture:
            _recompute(ctx, obj)
    except GeometryError:
        # A failed edit must not leave a half-built node in the document; the
        # Facade rolls the revision back, but the object is FoamCAD's.
        doc.removeObject(obj.Name)
        raise
    except stack.DirectEditError as exc:
        doc.removeObject(obj.Name)
        raise GeometryError(str(exc)) from exc
    if capture.refusal is not None:
        # BUG-346: a Fill that cannot be healed is a refusal of the selection: typed, and not raised through
        # execute() (FoamCAD prints that as a traceback). The message is the stack's own.
        doc.removeObject(obj.Name)
        raise input_error(GeometryError(
            f"{ctx.command.command_id}: {capture.refusal} The previous revision is preserved."))

    attested = None
    if pre is not None and _attested_shape(pre, obj):
        pre.installed = obj.Name  # the worker attested validity; isValid on a large shell is seconds
        attested = _attested_material(pre)
        fields = pre.signature_fields()
        if "bbox" in fields and "volume" in fields:
            # the commit re-signs every body (refresh_body_inventory): the worker measured this one (0.7 s, vents50)
            from ..cad import shape_memo  # noqa: PLC0415

            shape_memo.remember(doc, obj.Shape, fields["bbox"], fields["volume"],
                                frame_volume=bool(fields.get("frame_volume")))
    elif not stack.known_valid(obj.Shape):  # the compute's own check, once
        from ..cad.tolerance_health import valid_in_own_frame  # noqa: PLC0415

        if not valid_in_own_frame(obj.Shape):  # BUG-2497: in the body's own frame
            doc.removeObject(obj.Name)
            raise GeometryError(
                f"{ctx.command.command_id}: the edit produced an invalid shape. "
                f"The previous revision is preserved."
            )
        stack.mark_valid(obj.Shape)  # BUG-2403: the Pull preview reads this instead of a second isValid

    if attested is not None:
        # the same comparison below, on the worker's numbers for these exact shapes; kept for later readers
        material_before, material_after = attested
        stack.seed_volume(base.Shape, material_before)
        stack.seed_volume(obj.Shape, material_after)
    else:
        material_before = stack.material_volume(base.Shape) if base.Shape and not base.Shape.isNull() else 0.0
        material_after = stack.material_volume(obj.Shape)
    if kind == stack.KIND_PULL_PLANAR:
        # PLAN-021 2A.0 (BUG-2345): the commit tests the material itself, whatever computed the node's shape
        # (the worker, the precheck or execute), so a wrong body is never committed with the base hidden.
        try:
            material_before, material_after = stack.check_pull_shapes(
                base.Shape, obj.Shape, material_before, material_after,
                stack._resolve_faces(base.Shape, targets), distance_mm)
        except stack.DirectEditError as exc:
            doc.removeObject(obj.Name)
            raise _pull_refusal(ctx, base, targets, exc) from exc

    if kind != stack.KIND_SHELL:  # a closed shell's cavity is what was asked for
        warn_enclosed_void(ctx, base.Shape, obj.Shape)
    base.Visibility = False
    _record(ctx, obj)
    ctx.modified.append(EntityRef("object", base.Name))
    if kind in _SLAB_KINDS and not (kind == stack.KIND_OFFSET_FACE and any(
            type(f.Surface).__name__ != "Plane" for f in stack._resolve_faces(base.Shape, targets))):
        # BUG-2442: a curved offset extends its neighbours (its compute checked them), so none is left behind
        known = pre.payload.get("shaped_neighbours") if pre is not None and pre.installed == obj.Name else None
        warn_shaped_neighbours(ctx, base, targets, distance_mm, known)

    ctx.artifacts.append(
        OperationArtifact(
            kind="direct_edit",
            payload={
                "feature": obj.Name,
                "base": base.Name,
                "kind": kind,
                "targets": targets,
                "distance_mm": distance_mm,
                "options": _option_summary(options),
                "stack_depth": len(stack.stack_of(obj)),
                # 3.8: the deviation this edit introduced, stated rather than
                # left for the user to notice. Magnitudes, never signed volumes.
                "material_before_mm3": round(material_before, 9),
                "material_after_mm3": round(material_after, 9),
                "material_delta_mm3": round(material_after - material_before, 9),
            },
        )
    )
    return obj


# ----------------------------------------------------- CR-05: relations kept


class _Scope:
    """The design intent of `base` for one edit: its relations, which of them
    the caller wants kept, and the model they were read from."""

    def __init__(self, model, enabled):
        self.model = model
        self.enabled = enabled


def _relation_scope(ctx: HandlerContext, base, geoms=None) -> _Scope | None:
    """Infer the relations of `base`, or None when `maintain_relations` is off.

    `relations` (optional) lists the relation ids to keep; everything else the
    inference found is knowingly released by the caller. Absent, the defaults
    (`rel.default_enabled`) are kept.
    """
    params = ctx.command.params
    if not params.get("maintain_relations", True):
        return None
    shape = getattr(base, "Shape", None)
    if shape is None or shape.isNull() or not shape.Solids:
        return None
    model = rel.model_of_shape(shape, geoms=geoms)
    if model.skipped:
        ctx.warnings.append(f"{ctx.command.command_id}: relations not maintained: {model.skipped}.")
        return None
    given = params.get("relations")
    if given is None:
        enabled = rel.default_enabled(model)
    else:
        known = {r.id for r in model.relations}
        unknown = [str(i) for i in given if str(i) not in known]
        if unknown:
            raise input_error(GeometryError(
                f"{ctx.command.command_id}: unknown relation id(s) {', '.join(unknown)}; "
                f"{base.Name} has: {', '.join(sorted(known)) or 'none'}"))
        enabled = [str(i) for i in given]
    return _Scope(model, enabled)


def _refuse(ctx: HandlerContext, text: str):
    raise input_error(GeometryError(f"{ctx.command.command_id}: {text}"))


def _publish_report(ctx: HandlerContext, base, obj, report) -> None:
    """Refuse a result that breaks a kept relation; otherwise state what held."""
    if report.conflicts:
        _refuse(ctx, report.refusal(ctx.command.command_id))
    payload = report.as_payload()
    payload.update({"base": base.Name, "feature": obj.Name})
    ctx.artifacts.append(OperationArtifact(kind="direct_relations", payload=payload))
    if report.overridden:
        ctx.warnings.append(
            f"{ctx.command.command_id}: {len(report.overridden)} relation(s) released by request "
            f"are now broken: " + "; ".join(o.relation.label for o in report.overridden) + ".")
    ctx.warnings.extend(
        f"{ctx.command.command_id}: {o.relation.label}: {o.reason}."
        for o in report.outcomes if o.status == rel.UNVERIFIED)


def _check_result(ctx, base, obj, scope: _Scope, predicted, plan=None, unverified=(),
                  soft=(), geoms=None):
    """Judge the built result against the relations, refuse or report.

    Returns the model of the result (a copy edit lists the relations it adds)."""
    actual = rel.model_of_shape(obj.Shape, geoms=geoms)
    report = rel.verify(scope.model, predicted, actual, enabled=scope.enabled,
                        unverified_faces=unverified, soft_faces=soft,
                        consumed=_consumed_test(base.Shape, obj.Shape, unverified))
    report.plan = plan
    _publish_report(ctx, base, obj, report)
    return actual


def _consumed_test(before, after, edited=()):
    """face index -> whether that face of ``before`` no longer bounds ``after``: a point inside it lies off every
    face of the result (BUG-3792). Faces the edit itself moves (``edited``) are never called consumed. The face is
    sampled on a grid, so a face the edit covers only in part (M8's tube +1 over a branch bore's saddle end) counts."""
    skip = {int(str(f).replace("Face", "")) for f in edited if str(f).replace("Face", "").isdigit()}
    tolerance = max(1e-4, 1e-6 * before.BoundBox.DiagonalLength)

    def consumed(index: int) -> bool:
        if index in skip or not 1 <= index <= len(before.Faces):
            return False
        face = before.Faces[index - 1]
        try:
            u0, u1, v0, v1 = face.ParameterRange
            points = [face.valueAt(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b)
                      for a in (0.5, 0.125, 0.375, 0.625, 0.875) for b in (0.5, 0.1, 0.3, 0.7, 0.9)]
            points = [p for p in points if face.isInside(p, tolerance, True)]
            if not points:
                return False
            import Part  # noqa: PLC0415
            bounds = Part.Compound(after.Faces)
            return any(bounds.distToShape(Part.Vertex(p))[0] > 10.0 * tolerance for p in points)
        except Exception:  # noqa: BLE001 - unreadable: the relation stays LOST
            return False
    return consumed


def _grown(model, faces: list) -> list:
    """`faces` plus every face bounded only by their edges (a floor, a step)."""
    cluster = set(faces)
    edges = set()
    for f in cluster:
        edges |= model.geoms[f].edges
    grown = True
    while grown:
        grown = False
        for g in model.geoms.values():
            if g.index not in cluster and g.edges and g.edges <= edges:
                cluster.add(g.index)
                edges |= g.edges
                grown = True
    return sorted(cluster)


def _related_move(ctx: HandlerContext, base, scope: _Scope, seeds: dict, name: str) -> None:
    """Move holes/bosses `seeds` {Cyl id: vector} with everything their kept
    relations pull along, as one Direct Edit node."""
    model = scope.model
    plan = rel.propagate(model, moves=seeds, enabled=scope.enabled)
    if plan.conflicts:
        _refuse(ctx, "; ".join(plan.conflicts) + ". Nothing was changed.")
    predicted = model.moved(plan.moves)
    pre = rel.verify(model, predicted, enabled=scope.enabled)
    if pre.conflicts:
        _refuse(ctx, pre.refusal(ctx.command.command_id))
    by_vector: list = []
    for cid in plan.cylinders:
        vec = plan.moves[cid]
        for group in by_vector:
            if rel._same(group[0], vec, model.tol):
                group[1].append(cid)
                break
        else:
            by_vector.append((vec, [cid]))
    targets: list = []
    groups: list = []
    for vec, cids in by_vector:
        faces = _grown(model, [f for cid in cids for f in model.cylinders[cid].faces]
                       + model.flats_of(cids))
        positions = []
        for f in faces:
            reference = f"Face{f}"
            if reference not in targets:
                targets.append(reference)
            positions.append(targets.index(reference))
        groups.append((positions, tuple(vec)))
    text_groups, text_offsets = stack.encode_groups(groups)
    obj = _push(ctx, base, stack.KIND_MOVE_FEATURES, targets, 0.0, name,
                options={"groups": text_groups, "offsets": text_offsets,
                         "intent": ";".join(scope.enabled)})
    _check_result(ctx, base, obj, scope, predicted, plan)


def _resize_bolt_circle(ctx: HandlerContext, base, picked: list) -> None:
    """DIRECT.MOVE.FACE with pitch_diameter: move every hole of the picked
    hole's bolt circle radially onto the new pitch circle."""
    params = ctx.command.params
    scope = _relation_scope(ctx, base)
    if scope is None:
        _refuse(ctx, "pitch_diameter resizes a bolt circle and needs maintain_relations on")
    model = scope.model
    cyl = model.cyl(stack._face_index(picked[0]))
    pattern = model.pattern_of(cyl.id) if cyl is not None else None
    if pattern is None:
        _refuse(ctx, f"{picked[0]} of {base.Name} is not a hole or boss in a bolt circle "
                     f"(three or more equal features equally spaced on a circle); "
                     f"pick one of the holes of the bolt circle")
    new_radius = to_mm(params["pitch_diameter"]) / 2.0
    if new_radius <= model.tol.length:
        _refuse(ctx, "pitch_diameter must be positive")
    if abs(new_radius - pattern.pitch_radius) <= model.tol.length:
        _refuse(ctx, f"the bolt circle already has pitch diameter {2 * new_radius:.6g} mm")
    moves = rel.pitch_moves(model, pattern, new_radius)
    if pattern.id not in scope.enabled:
        moves = {cyl.id: moves[cyl.id]}  # released: only the picked hole moves
    _related_move(ctx, base, scope, moves, "ResizeBoltCircle")


def _neighbours(model, indices) -> set:
    """`indices` and the faces sharing an edge with them."""
    edges = set()
    for i in indices:
        g = model.geoms.get(i)
        if g is not None:
            edges |= g.edges
    return {g.index for g in model.geoms.values() if g.edges & edges} | set(indices)


def _worker_geoms(ctx: HandlerContext, base, kind, targets, distance_mm, options) -> dict | None:
    """The relation engine's faces of the base and of the result as the pull worker read them
    (`relations.geoms_rows`), for a routed planar pull read in the base's frame (`_same_frame`), else None."""
    pre = getattr(ctx, "precomputed", None)
    rows = pre.payload.get("relation_geoms") if pre is not None else None
    if (not rows or kind != stack.KIND_PULL_PLANAR or options or not _same_frame(base, pre)
            or not pre.matches_pull(base, [stack._face_index(t) for t in targets], distance_mm)):
        return None
    return {key: rel.geoms_from_rows(value) for key, value in rows.items()}


#: `_same_frame`: round-off allowed between the worker's and the base's Placement (rotation entry; mm).
_FRAME_ROTATION, _FRAME_SHIFT = 1e-12, 1e-9


def _same_frame(base, pre) -> bool:
    """The worker read the faces where the base is: at the identity, or (round 13) the worker's result carries the
    base's Placement (`stack.compute_pull_planar` computes a placed body in its frame and places the result back),
    so both sides read the same world faces.

    Round 14: the two matrices are compared within `_FRAME_ROTATION` per rotation entry and `_FRAME_SHIFT` mm per
    translation entry, because the BREP round trip leaves round-off (5.6e-17 measured on the placed pavilion). A
    rotation entry off by 1e-12 moves a point up to 1e6 mm from the origin by at most 3e-6 mm and turns an axis
    by about 3e-12, under the relation engine's `Tolerances.length` (1e-5 mm) and `direction` (1e-6), so the rows
    stand for the same world faces; a frame that really differs is far outside both and reads the faces here."""
    try:
        if base.Placement.isIdentity():
            return True
        if pre.shape is None:
            return False
        a, b = pre.shape.Placement.Matrix.A, base.Placement.Matrix.A
        return (all(abs(a[i] - b[i]) <= _FRAME_ROTATION for i in (0, 1, 2, 4, 5, 6, 8, 9, 10))
                and all(abs(a[i] - b[i]) <= _FRAME_SHIFT for i in (3, 7, 11)))
    except Exception:  # noqa: BLE001 - a stand-in without a Placement: read the faces here
        return False


def _same_pulled_face(kind, old, new, distance_mm, tol) -> bool:
    """D21: is face `new` of a pull's result the face `old` of its base moved by `distance_mm`?

    Planar: the same outward normal, and the plane lies `distance_mm` along it. Cylindrical: the same axis line,
    and the radius changed by `distance_mm`."""
    try:
        if kind == stack.KIND_PULL_PLANAR:
            n0 = stack.outward_normal(old)
            if n0.dot(stack.outward_normal(new)) < 1 - 1e-9:
                return False
            return abs((new.Surface.Position - old.Surface.Position).dot(n0) - distance_mm) <= tol
        a, b = old.Surface, new.Surface
        if type(a).__name__ != "Cylinder" or type(b).__name__ != "Cylinder":
            return False
        if abs(abs(a.Axis.dot(b.Axis)) - 1) > 1e-9 or abs(b.Radius - a.Radius - distance_mm) > tol:
            return False
        gap = b.Center - a.Center
        return (gap - a.Axis * gap.dot(a.Axis)).Length <= tol
    except Exception:  # noqa: BLE001 - a face without that geometry is not the same pull
        return False


def fold_repeat_pull(ctx: HandlerContext, base, kind, targets, distance_mm):
    """D21 (BUG-3662): a Pull of the faces the last Pull moved, with nothing in between, becomes one step.

    When `base` is a Pull node of the same kind that nothing else uses, and every picked face is one it moved,
    the node is removed and the caller pushes one Pull on the node's own base with the summed distance, so +1
    then -1 gives back the original body exactly (not a body whose rounds the first pull consumed).
    Returns (base, targets, distance_mm): unchanged when there is nothing to fold; base None when the sum is zero
    (the original is shown again and there is nothing to push)."""
    if (not stack.is_direct_edit(base) or getattr(base, "EditKind", "") != kind
            or getattr(base, "Suppressed", False) or getattr(base, "ExpressionEngine", None)):
        return base, targets, distance_mm
    lower = stack.base_object(base)
    if lower is None or any(base not in (getattr(o, "Group", None) or ()) and not o.TypeId.startswith("TechDraw::")
                            for o in base.InList):  # F-8-1: its drawings go along
        return base, targets, distance_mm  # something other than its container uses this pull
    try:
        old = stack._resolve_faces(lower.Shape, list(base.Targets))  # by index: the geometry test below decides
        new = stack._resolve_faces(base.Shape, targets)
    except stack.DirectEditError:
        return base, targets, distance_mm
    moved = float(getattr(base.Distance, "Value", base.Distance))
    tol = max(1e-6, 1e-7 * base.Shape.BoundBox.DiagonalLength)
    if not all(any(_same_pulled_face(kind, o, n, moved, tol) for o in old) for n in new):
        return base, targets, distance_mm
    total, name, again = moved + distance_mm, base.Name, list(base.Targets)
    shown = base.Label  # BUG-4222: the body's name as the user sees it (its base reads "<name> original" here)
    from ..facade.result_names import BODY_LABEL  # noqa: PLC0415

    if getattr(lower, BODY_LABEL, None):  # F-2-10: the body goes on under the name it has now, not an earlier one
        setattr(lower, BODY_LABEL, [shown, *getattr(lower, BODY_LABEL)[1:]])
    from ..facade import succession  # noqa: PLC0415

    succession.hand_back(ctx, base)  # what the pull took over goes on to the pull that replaces it
    _doc(ctx).removeObject(name)
    lower.Visibility = True
    ctx.deleted.append(EntityRef("object", name))
    if abs(total) <= tol:
        _record(ctx, lower, created=False)
        ctx.warnings.append(f"{ctx.command.command_id}: this pull takes the face back where it was, so the last "
                            f"pull was removed and {shown} is as it was.")
        return None, again, 0.0
    ctx.warnings.append(f"{ctx.command.command_id}: the face the last pull moved was pulled again, so the two "
                        f"pulls are one step of {total:g} mm on {shown}.")
    return lower, again, total


def _guarded_push(ctx: HandlerContext, base, kind, targets, distance_mm, label, options=None):
    """`_push`, then judge the result against the relations of `base` that the
    edit does not itself reshape (a planar face moved or replaced)."""
    geoms = _worker_geoms(ctx, base, kind, targets, distance_mm, options)
    scope = _relation_scope(ctx, base, geoms and geoms["base"])
    obj = _push(ctx, base, kind, targets, distance_mm, label, options)
    if scope is not None:
        faces = [stack._face_index(t) for t in targets]
        touched = _neighbours(scope.model, faces)
        if kind == stack.KIND_PULL_PLANAR:
            # BUG-532: the pull carries the rounds along its edges with the face, so
            # predict them there and judge their tangency; a round the pull did not
            # carry is reported unverified rather than refused.
            shifts = rel.planar_pull_shifts(scope.model, faces, distance_mm)
            attested = geoms is not None and getattr(ctx.precomputed, "installed", None) == obj.Name
            _check_result(ctx, base, obj, scope, scope.model.shifted(shifts), soft=touched,
                          geoms=geoms["result"] if attested else None)
        else:
            _check_result(ctx, base, obj, scope, scope.model, unverified=touched)
    return obj


def _pull_radius(ctx: HandlerContext, base, targets, distance_mm, label):
    """Change the radius of cylindrical walls, with every wall an equal-radius
    relation says must change with them."""
    scope = _relation_scope(ctx, base)
    plan = predicted = None
    if scope is not None:
        cyls = [scope.model.cyl(stack._face_index(t)) for t in targets]
        if all(c is not None and c.full for c in cyls):
            plan = rel.propagate(scope.model, radius_delta={c.id: distance_mm for c in cyls},
                                 enabled=scope.enabled)
            if plan.conflicts:
                _refuse(ctx, "; ".join(plan.conflicts) + ". Nothing was changed.")
            predicted = scope.model.moved(radius_delta=plan.radius_delta)
            pre = rel.verify(scope.model, predicted, enabled=scope.enabled)
            if pre.conflicts:
                _refuse(ctx, pre.refusal(ctx.command.command_id))
            picked = [stack._face_index(t) for t in targets]
            targets = [f"Face{f}" for cid in plan.cylinders for f in scope.model.cylinders[cid].faces]
            also = rel.apart_faces(scope.model, picked, [stack._face_index(t) for t in targets])
            if also:  # PLAN-027 SN (BUG-3669): walls elsewhere on the axis that change too are named, not silent
                ctx.warnings.append(
                    f"{ctx.command.command_id}: {', '.join(f'Face{f}' for f in also)} changed too: they share the "
                    f"picked wall's axis and radius, or a kept relation ties them to it. To change only the picked "
                    f"wall, turn off Keep relations.")
        else:
            scope = None  # a round or part-turn wall: no whole-hole relations to keep
    obj = _push(ctx, base, stack.KIND_PULL_CYLINDRICAL, targets, distance_mm, label)
    if scope is not None:
        _check_result(ctx, base, obj, scope, predicted, plan)
    return obj



# ------------------------------------------------------------------ select


def select(ctx: HandlerContext) -> None:
    """DIRECT.SELECT (7.1).

    Read-only. Returns the expanded selection and its statistics (6.1: display
    selection statistics and geometric properties) as an artifact.
    """
    base = _object(ctx, str(_require(ctx, "target")))
    shape = base.Shape
    if ctx.command.params.get("seed_edge") is not None:  # BUG-3422: documented, but was ignored
        _select_edge_chain(ctx, base, shape)
        return
    candidates = all_face_info(shape)

    seed = ctx.command.params.get("seed")
    seed_index = 1 if seed is None else int(seed)  # BUG-264 NEW-11: None is "absent"
    if not 1 <= seed_index <= len(candidates):
        raise GeometryError(
            f"DIRECT.SELECT: seed face {seed_index} does not exist; "
            f"{base.Name} has {len(candidates)} faces"
        )

    intent = SelectionIntent(str(ctx.command.params.get("intent") or "single"))
    if intent is SelectionIntent.CHAMFER_CHAIN:
        selected = chamfer_chain_faces(shape, seed_index)
    else:
        selected = stack_expand(candidates[seed_index - 1], candidates, intent)
    chosen = [c for c in candidates if c.reference in set(selected)]
    payload = {
        "target": base.Name,
        "intent": intent.value,
        "seed": f"Face{seed_index}",
        "faces": selected,
        "count": len(selected),
        "total_area_mm2": round(sum(c.area for c in chosen), 9),
        "surface_types": sorted({c.surface_type for c in chosen}),
    }
    if intent is SelectionIntent.TRANSFORM_MATCH:
        # M7 D-B033-3: the transform found, so Find Partner can name it (the payload had none: "transform -")
        from ..direct.selection import match_transform  # noqa: PLC0415
        seed_info = candidates[seed_index - 1]
        partner = next((c for c in chosen if c.reference != seed_info.reference), None)
        payload["transform"] = None if partner is None else match_transform(seed_info, partner)

    ctx.artifacts.append(OperationArtifact(kind="selection", payload=payload))


def _select_edge_chain(ctx: HandlerContext, base, shape) -> None:
    """DIRECT.SELECT ``seed_edge``: the tangent edge chain through that edge (the chain a fillet follows)."""
    from ..cad.fillet_suite import tangent_chain  # noqa: PLC0415

    raw = ctx.command.params["seed_edge"]
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise input_error(GeometryError("DIRECT.SELECT: seed_edge must be a 1-based edge number"))
    if not 1 <= raw <= len(shape.Edges):
        raise input_error(GeometryError(f"DIRECT.SELECT: seed edge {raw} does not exist; {base.Name} has "
                                        f"{len(shape.Edges)} edges"))
    chain = sorted(tangent_chain(shape, [raw]))
    ctx.artifacts.append(OperationArtifact(kind="selection", payload={
        "target": base.Name, "intent": "tangent_edges", "seed": f"Edge{raw}",
        "edges": [f"Edge{i}" for i in chain], "count": len(chain),
        "total_length_mm": round(sum(shape.Edges[i - 1].Length for i in chain), 9)}))


def select_rule(ctx: HandlerContext) -> None:
    """DIRECT.SELECT.RULE (§6.1, §12.8).

    Read-only and previewable: §12.8 requires rules to report how many entities
    they match before anything is done with them.

    The seven original parameters -- surface_type, min_area, max_area,
    min_radius, max_radius, normal_parallel_to, internal -- are a published
    Facade contract and keep working unchanged, including min_area/max_area as
    *dimensionless* Quantities carrying an mm2 magnitude. They are now one way
    of building a rule; the other is `rule=`, a serialized §12.8 predicate tree
    that can express the other fifteen predicate families and their boolean
    combinations. Given both, the result is their conjunction: the legacy
    parameters narrow the tree rather than being ignored, because silently
    dropping a parameter a caller passed is how a rule selects the wrong faces.

    Optional extras, all read-only:

        previous=[...]  the earlier match, to report what moved (§6.1 reinvoke)
        explain=True    per-term admission counts, to diagnose an empty preview
    """
    base = _object(ctx, str(_require(ctx, "target")))
    # The owner travels into the extraction rather than being patched onto the
    # entity afterwards (§6.1: one extraction, not two). `all_face_info` is
    # also what the interactive intents read, so a rule and a gesture see the
    # same parent body, the same component and the same free-edge counts.
    entities = [
        entity_from_face_info(face) for face in all_face_info(base.Shape, base)
    ]

    rule = _selection_rule(ctx)
    context = _rule_context(ctx, entities)
    match = rule.preview(entities, context)

    payload = {
        "target": base.Name,
        "rule": rule.to_dict(),
        "description": rule.describe(),
        "faces": list(match.references),
        "count": match.count,
        "evaluated": match.evaluated,
        "statistics": dict(match.statistics),
    }

    previous = ctx.command.params.get("previous")
    if previous is not None:
        # §6.1: reinvoke a saved selection after geometry changes. Reporting
        # the churn is the point -- a rule that quietly picked up three extra
        # faces after an edit has changed a boundary condition.
        payload["diff"] = match.diff([str(ref) for ref in previous]).to_dict()

    if ctx.command.params.get("explain"):
        payload["explain"] = rule.explain(entities, context)

    ctx.artifacts.append(OperationArtifact(kind="selection_rule", payload=payload))


def _selection_rule(ctx: HandlerContext) -> SelectionRuleDefinition:
    """Build the §12.8 rule this command describes."""
    legacy = SelectionRuleDefinition.from_legacy(
        surface_type=ctx.command.params.get("surface_type"),
        min_area=_maybe_mm2(ctx, "min_area"),
        max_area=_maybe_mm2(ctx, "max_area"),
        min_radius=_maybe_mm(ctx, "min_radius"),
        max_radius=_maybe_mm(ctx, "max_radius"),
        normal_parallel_to=ctx.command.params.get("normal_parallel_to"),
        internal=ctx.command.params.get("internal"),
        entity_kind=ctx.command.params.get("entity_kind", "face"),
        name=str(ctx.command.params.get("name", "")),
    )

    given = ctx.command.params.get("rule")
    if given is None:
        return legacy

    try:
        if isinstance(given, Mapping) and "predicate" in given and "entity_kind" in given:
            rule = SelectionRuleDefinition.from_dict(given)
        elif isinstance(given, Mapping):
            rule = SelectionRuleDefinition(
                predicate=predicate_from_dict(given),
                entity_kind=ctx.command.params.get("entity_kind", "face"),
                name=str(ctx.command.params.get("name", "")),
            )
        else:
            raise RuleError(
                f"rule= expects a serialized predicate or rule mapping, got "
                f"{type(given).__name__}"
            )
    except RuleError as exc:
        raise GeometryError(f"{ctx.command.command_id}: {exc}") from None

    terms = legacy.predicate.children()
    return rule.where(*terms) if terms else rule


def _rule_context(ctx: HandlerContext, entities) -> RuleContext:
    """Give the rule the document facts its relational predicates need.

    "Connected to another named region" and "adjacent to a volume" (§12.8) are
    questions about the region table, not about a face. Regions are indexed
    under their display name, their export name, and their ID, so a rule can
    refer to a region the way the user does without the handler guessing which
    of the three §12.2 names was meant.
    """
    regions: dict[str, frozenset[str]] = {}
    volumes: dict[str, frozenset[str]] = {}
    revision = ctx.revision.rev_id

    for (sem_id, rev), membership in ctx.regions.memberships.items():
        if rev != revision or sem_id not in ctx.regions.regions:
            continue
        region = ctx.regions.regions[sem_id]
        members = frozenset(
            ref.subelement for ref in membership.members if ref.subelement
        )
        if not members:
            continue
        target = volumes if sem_id.kind is IdKind.VOLUME_REGION else regions
        for key in (str(sem_id), region.display_name, region.export_name):
            if key:
                target[key] = members

    return RuleContext.from_entities(
        entities, region_members=regions, volume_members=volumes
    )


def _maybe_mm(ctx: HandlerContext, key: str) -> float | None:
    value = ctx.command.params.get(key)
    return to_mm(value) if value is not None else None


def _maybe_mm2(ctx: HandlerContext, key: str) -> float | None:
    value = ctx.command.params.get(key)
    return to_mm2(value) if value is not None else None  # BUG-264 NEW-6: area units too


# -------------------------------------------------------------------- pull


def _seed_faces(ctx: HandlerContext, base) -> list[str] | None:
    """A seed grown by intent, for the result-policy Pull paths (BUG-264
    NEW-9: they read only `faces`, so a seed was accepted and ignored)."""
    if ctx.command.params.get("faces") or ctx.command.params.get("seed") is None:
        return None
    return _targets(ctx, base)


def _check_target_body(ctx: HandlerContext) -> None:
    """BUG-1902: a target_body that names no object is refused, not ignored."""
    name = ctx.command.params.get("target_body")
    if name and _doc(ctx).getObject(str(name)) is None:
        known = ", ".join(o.Name for o in _doc(ctx).Objects[:12])
        raise GeometryError(
            f"{ctx.command.command_id}: target_body {str(name)!r} is not an object in this document, so the pull "
            f"has nothing to join into or cut from. Use the internal Name of an existing body (first objects: "
            f"{known}) or leave target_body out.")


#: A sketch area below this (mm2) is a leftover between outlines, not a profile.
MIN_PULL_AREA_MM2 = 1e-3


def _refuse_needle(ctx: HandlerContext, base) -> None:
    """BUG-5217: pulled, such a leftover is a body of no volume that shows only as a line."""
    faces = ctx.command.params.get("faces")
    if not faces or getattr(base.Shape, "Solids", None):
        return
    area = sum(base.Shape.getElement(f"Face{int(i)}").Area for i in faces)
    if area < MIN_PULL_AREA_MM2:
        raise input_error(GeometryError(
            f"{ctx.command.command_id}: the picked area is too small to pull ({area:.3g} mm2): it is a leftover "
            f"between overlapping outlines. Pick another area, or move the outlines so they no longer overlap."))


def pull_planar(ctx: HandlerContext) -> None:
    """DIRECT.PULL.PLANAR (7.2): pull a planar face to offset or extend."""
    base = _object(ctx, str(_require(ctx, "base")))
    _check_target_body(ctx)
    _refuse_needle(ctx, base)
    if (ctx.command.params.get('result_policy') or 'modify') != 'modify':  # None: absent (BUG-264)
        from .pull_result import create
        return create(ctx, _seed_faces(ctx, base))
    if not getattr(getattr(base, "Shape", None), "Solids", None):
        # A sheet has no material to modify: pulled into a body it cuts,
        # pulled out of one it joins, otherwise it becomes a new body.
        from .pull_result import create_automatic
        return create_automatic(ctx, _seed_faces(ctx, base))
    from .pull_result import create_modify, has_options
    if has_options(ctx.command.params):
        # Both sides, through all, thin wall or a picked direction are not a
        # face offset: they sweep a tool and join/cut this same body.
        return create_modify(ctx, _seed_faces(ctx, base))
    distance = to_mm(_require(ctx, "distance"))
    if abs(distance) < 1e-9:
        return  # D20 (BUG-3737/3971): a Pull by 0 changes nothing; the facade says so (`_noop_rule`)
    if distance > 0:
        from .pull_result import create_joined
        if create_joined(ctx, base, _targets(ctx, base)):
            return
    base, targets, distance = fold_repeat_pull(ctx, base, stack.KIND_PULL_PLANAR, _targets(ctx, base), distance)
    if base is not None:
        _guarded_push(ctx, base, stack.KIND_PULL_PLANAR, targets, distance, "Pull")


def pull_up_to(ctx: HandlerContext) -> None:
    """Pull coplanar source faces up to a target face, stopping ``offset`` short of it.

    A parallel planar target: the evaluated plane separation is stored as the
    node's ordinary editable ``Distance`` of a Planar Pull node, so save/reopen,
    suppression, parameter promotion, undo, and recompute use the same proven
    Direct Edit Stack path as Planar Pull rather than a second representation.
    Any other target (a tilted plane, a curved face, another body; PLAN-021
    2A.6, BUG-2339) is a `KIND_PULL_UP_TO` node that keeps the link to the
    target and recomputes against its surface; its ``Distance`` is the offset.
    """
    base = _object(ctx, str(_require(ctx, "base")))
    target = _object(ctx, str(_require(ctx, "target")))
    targets = _targets(ctx, base)
    target_index = int(_require(ctx, "target_face"))
    if not 1 <= target_index <= len(target.Shape.Faces):
        raise GeometryError(
            f"DIRECT.PULL.UP_TO: Face{target_index} does not exist on {target.Name}"
        )
    offset = _maybe_mm(ctx, "offset") or 0.0
    _check_target_body(ctx)
    if (ctx.command.params.get('result_policy') or 'modify') != 'modify':
        # a new body, a join/cut into target_body or a new component: a PullResult up to the face
        from .pull_result import create_up_to
        return create_up_to(ctx, targets, (target, f"Face{target_index}", offset))

    target_face = target.Shape.Faces[target_index - 1]
    sources = stack._resolve_faces(base.Shape, targets)
    if type(target_face.Surface).__name__ != "Plane" or any(
            type(f.Surface).__name__ == "Plane" and abs(abs(float(
                stack.outward_normal(f).dot(stack.outward_normal(target_face)))) - 1.0) > 1.0e-7
            for f in sources):
        _push(ctx, base, stack.KIND_PULL_UP_TO, targets, offset, "PullUpTo",
              options={"target_shape": target, "target_face": f"Face{target_index}"})
        return

    distances = []
    for reference, source_face in zip(
        targets, stack._resolve_faces(base.Shape, targets)
    ):
        if type(source_face.Surface).__name__ != "Plane":
            raise GeometryError(
                f"DIRECT.PULL.UP_TO: {base.Name}.{reference} is not planar"
            )
        normal = stack.outward_normal(source_face)
        target_normal = stack.outward_normal(target_face)
        if abs(abs(float(normal.dot(target_normal))) - 1.0) > 1.0e-7:
            raise GeometryError(
                f"DIRECT.PULL.UP_TO: {base.Name}.{reference} and "
                f"{target.Name}.Face{target_index} are not parallel"
            )
        gap = float((target_face.CenterOfMass - source_face.CenterOfMass).dot(normal))
        distances.append(gap - offset if gap > 0 else gap + offset)

    if not distances or abs(distances[0]) <= 1.0e-9:
        raise GeometryError("DIRECT.PULL.UP_TO: the source is already on the target plane"
                            + (" at that offset" if offset else ""))
    if any(abs(value - distances[0]) > 1.0e-7 for value in distances[1:]):
        raise GeometryError(
            "DIRECT.PULL.UP_TO: the selected source faces do not share one plane; "
            "one auditable distance cannot move all of them to the target"
        )
    if distances[0] < 0:
        stack.through_far_side(base.Shape, sources, distances[0], f"Face{target_index}", targets[0])  # BUG-3937

    obj = _push(
        ctx,
        base,
        stack.KIND_PULL_PLANAR,
        targets,
        distances[0],
        "PullUpTo",
    )
    obj.addProperty(
        "App::PropertyLink",
        "UpToTarget",
        "DirectEdit",
        "The face-bearing object used to derive this pull distance",
    )
    obj.addProperty(
        "App::PropertyString",
        "UpToFace",
        "DirectEdit",
        "The target face used to derive this pull distance",
    )
    obj.UpToTarget = target
    obj.UpToFace = f"Face{target_index}"
    # These two are provenance, not inputs: `_push` has already recomputed with
    # the distance baked into `Distance`, and `execute()` never reads them. But
    # declaring or assigning any property touches its object, so writing them
    # here leaves a correctly-computed feature marked Touched -- which FoamCAD
    # then persists, so the document reopens reporting "Touched (but must be
    # executed)" over geometry that is already right, with no modification
    # marker to explain it (LIVE-009). Purge the touch rather than recompute:
    # the shape is not stale, only the flag is.
    obj.purgeTouched()
    if ctx.artifacts and ctx.artifacts[-1].kind == "direct_edit":
        ctx.artifacts[-1].payload["up_to"] = {
            "target": target.Name,
            "face": f"Face{target_index}",
            "captured_distance_mm": round(distances[0], 9),
        }


def pull_cylindrical(ctx: HandlerContext) -> None:
    """DIRECT.PULL.CYLINDRICAL (7.2): pull a cylindrical face to change radius."""
    base = _object(ctx, str(_require(ctx, "base")))
    distance = to_mm(_require(ctx, "distance"))
    if abs(distance) < 1e-9:
        return  # D20 (BUG-3737/3971): a Pull by 0 changes nothing; the facade says so (`_noop_rule`)
    base, targets, distance = fold_repeat_pull(ctx, base, stack.KIND_PULL_CYLINDRICAL, _targets(ctx, base), distance)
    if base is not None:
        _pull_radius(ctx, base, targets, distance, "PullRadius")


def pull_sketch_region(ctx: HandlerContext) -> None:
    """DIRECT.PULL.SKETCH_REGION (7.2): pull a closed sketch region into a solid.

    This is a Pad by another name, and 7.2 says so ("Pull a closed sketch
    region to create an extrusion"). It delegates rather than reimplementing:
    two code paths producing the same geometry would eventually disagree.

    Delegating means translating, not just forwarding. Every DIRECT operation
    names the thing it acts on `base` and its dimension `distance`; CAD.PAD
    calls them `profile` and `length`. Forwarding the parameters untouched made
    this row reject `base` outright ("requires parameter 'profile'") -- the
    caller was speaking the DIRECT convention the row itself declares. Both
    names are mapped here so the delegation is invisible from outside.
    """
    _check_target_body(ctx)
    if (ctx.command.params.get('result_policy') or 'modify') != 'modify':  # None: absent (BUG-264)
        from .pull_result import create
        return create(ctx)
    params = ctx.command.params
    thin = params.get('thickness')
    pull_only = bool(params.get('through_all')) or (thin is not None and abs(to_mm(thin)) > 1e-12)
    if params.get('result_policy') == 'modify' or (params.get('result_policy') is None and pull_only):
        # BUG-2828: through_all and thickness are Pull options CAD.PAD does not read; with no policy they were
        # dropped by the delegation below, so such a request is the Pull it describes (the GUI sends modify).
        # Pull out of the body the sketch sits on is a boss, back into it a
        # pocket, elsewhere a new body -- never a free Pad beside the body
        # (TI-A-18). Callers that name no policy keep the CAD.PAD delegation.
        from .pull_result import create_automatic
        return create_automatic(ctx)
    from ..cad.handlers import pad  # noqa: PLC0415

    params = dict(ctx.command.params)
    changed = False
    if "length" not in params and "distance" in params:
        params["length"] = params.pop("distance")
        changed = True
    if "profile" not in params and "base" in params:
        # BUG-3776: moved, not copied -- CAD.PAD reads `base` as a solid to adopt, so a kept base made the sketch
        # the new Body's BaseFeature (hidden before the commit could say so) and skipped the body it sits on
        params["profile"] = params.pop("base")
        changed = True
    if changed:
        object.__setattr__(ctx.command, "params", params)
    pad(ctx)


def pull_conical(ctx: HandlerContext) -> None:
    """DIRECT.PULL.CONICAL (7.2): pull a planar face into a taper.

    `taper` is a draft angle, not a half-angle of a cone: positive narrows the
    pulled end, negative widens it, zero is a planar pull. That spelling is the
    one 7.2 describes ("Pull with an option mode") and the one a draft angle
    means everywhere else in manufacturing, so it is the one the parameter
    carries.
    """
    base = _object(ctx, str(_require(ctx, "base")))
    _push(
        ctx, base, stack.KIND_PULL_CONICAL, _targets(ctx, base),
        to_mm(_require(ctx, "distance")), "PullTaper",
        options={"taper_deg": to_deg(_require(ctx, "taper"))},
    )


def pull_revolve(ctx: HandlerContext) -> None:
    """DIRECT.PULL.REVOLVE (7.2): pull a planar face by revolving it.

    The dimension is the angle, so `distance` is neither required nor used --
    passing one would suggest the row has a length it does not have. The axis
    spelling (X / Y / Z through the origin) is CAD.REVOLVE's, deliberately:
    artifact 1 names CAD.REVOLVE as this row's fallback, and a fallback the
    caller has to re-parameterise is not much of one. `axis` may also be EdgeN,
    a straight edge of the base at any location. A negative `angle` revolves
    the other way; `symmetric` splits it about the face; `cut` removes.
    """
    base = _object(ctx, str(_require(ctx, "base")))
    axis = str(ctx.command.params.get("axis", "Z")).strip()
    params = ctx.command.params
    _push(
        ctx, base, stack.KIND_PULL_REVOLVE, _targets(ctx, base), 0.0, "PullRevolve",
        options={
            "axis": axis if axis.startswith("Edge") else axis.upper(),
            "angle_deg": to_deg(params.get("angle", Quantity(360.0, "deg"))),
            "cut": bool(params.get("cut", False)),
            "symmetric": bool(params.get("symmetric", False)),
        },
    )


def pull_sweep(ctx: HandlerContext) -> None:
    """DIRECT.PULL.SWEEP (7.2): pull a face, planar or curved (SM-62), along a path.

    The path is a document object, linked rather than copied, so editing the
    path recomputes the sweep -- which is what `parameterized=required` means
    for this row. `frenet` mirrors CAD.SWEEP's parameter of the same name.
    """
    base = _object(ctx, str(_require(ctx, "base")))
    path = _object(ctx, str(_require(ctx, "path")))
    if path.Name == base.Name:
        raise GeometryError(
            "DIRECT.PULL.SWEEP: the path and the base are the same object; the "
            "path must be a separate wire, arc or line"
        )
    _push(
        ctx, base, stack.KIND_PULL_SWEEP, _targets(ctx, base), 0.0, "PullSweep",
        options={
            "path_shape": path,
            "frenet": bool(ctx.command.params.get("frenet", False)),
            "cut": bool(ctx.command.params.get("cut", False)),
            "from_face": True,
        },
    )


# ----------------------------------------------------------------- section


def section_edit(ctx: HandlerContext) -> None:
    """DIRECT.SECTION_EDIT (5.2): remove the material on one side of a plane.

    Artifact 1 records this row's limitation as "Inherently interactive", and
    that stays true of the *interaction* -- dragging a plane through a live 3D
    view is a GUI concern and belongs to the GUI (3.5). What is committed here
    is the geometry that dragging finally commands: a parameterized,
    deterministic, replayable section, expressed as an ordinary Direct Edit
    Stack node so it is inspectable, suppressible and undoable like every other
    edit (3.9, 7.7).

    The two halves of that split matter for 3.10. The Facade owns the edit;
    the GUI owns the dragging and the preview, and now routes its Apply through
    `commands.invoke` rather than disclosing that no such command exists.
    """
    base = _object(ctx, str(_require(ctx, "base")))
    params = ctx.command.params
    if params.get("point") is not None or params.get("normal") is not None:
        _section_by_plane(ctx, base, params)
        return
    offset = params.get("offset", params.get("distance"))
    if offset is None:
        raise GeometryError(
            f"DIRECT.SECTION_EDIT requires parameter 'offset' (the plane's "
            f"position along its axis); given: {sorted(params)}"
        )
    _push(
        ctx, base, stack.KIND_SECTION_EDIT, [], to_mm(offset), "SectionEdit",
        options={
            "axis": str(params.get("axis", "Z")).upper(),
            "keep_positive": bool(params.get("keep_positive", False)),
        },
    )


def _section_by_plane(ctx: HandlerContext, base, params) -> None:
    """DIRECT.SECTION_EDIT through `point` with `normal` (PLAN-021 A2-25): any plane, not only X/Y/Z."""
    if any(params.get(key) is not None for key in ("axis", "offset", "distance")):
        raise input_error(GeometryError(
            "DIRECT.SECTION_EDIT: give the plane either as axis + offset or as point + normal, not both"))
    if params.get("point") is None or params.get("normal") is None:
        raise input_error(GeometryError("DIRECT.SECTION_EDIT: a plane by point needs both point and normal"))
    try:
        point = [to_mm(c) for c in params["point"]]
        normal = [float(getattr(c, "value", c)) for c in params["normal"]]
    except (TypeError, ValueError) as exc:
        raise input_error(GeometryError(f"DIRECT.SECTION_EDIT: point/normal: {exc}")) from exc
    length = sum(c * c for c in normal) ** 0.5
    if len(point) != 3 or len(normal) != 3 or length < 1e-12:
        raise input_error(GeometryError(
            "DIRECT.SECTION_EDIT: point must be [x, y, z] and normal a non-zero [x, y, z]"))
    unit = [c / length for c in normal]
    _push(
        ctx, base, stack.KIND_SECTION_EDIT, [], sum(p * n for p, n in zip(point, unit)), "SectionEdit",
        options={"normal": tuple(unit), "keep_positive": bool(params.get("keep_positive", False))},
    )


# -------------------------------------------------------------------- move


def move_face(ctx: HandlerContext) -> None:
    """DIRECT.MOVE.FACE (7.3): change a face's position, extending neighbours."""
    base = _object(ctx, str(_require(ctx, "base")))
    params = ctx.command.params
    angle = to_deg(params["rotation"]) if "rotation" in params else 0.0
    if params.get("feature"):
        _move_feature(ctx, base, angle)
        return
    if abs(angle) > 1e-9:
        # TI-A-24: tilt the face about an axis, then offset it along its new
        # normal by `distance` (zero by default).
        distance = params.get("distance")
        _push(
            ctx, base, stack.KIND_ROTATE_FACE, _targets(ctx, base),
            to_mm(distance) if distance is not None else 0.0, "RotateFace",
            options={"angle_deg": angle, "axis": str(params.get("axis", "X"))},
        )
        return
    direction = params.get("direction")
    direction = (0.0, 0.0, 0.0) if direction is None else move_direction(base.Shape, direction)
    if any(direction):  # BUG-3671: every face moves along one direction
        _push(ctx, base, stack.KIND_MOVE_FACE_ALONG, _targets(ctx, base), to_mm(_require(ctx, "distance")),
              "MoveFace", options={"direction": direction})
        return
    _push(
        ctx, base, stack.KIND_MOVE_FACE, _targets(ctx, base),
        to_mm(_require(ctx, "distance")), "MoveFace",
    )


def move_direction(shape, direction) -> tuple:
    """BUG-3671: DIRECT.MOVE.FACE `direction` as a world unit vector.

    X/Y/Z; [x, y, z]; EdgeN, a straight edge of the base (its direction); or FaceN, a cylindrical or conical face
    of the base (its axis: the shaft a set of shoulders moves along). 'Normal' (or [0, 0, 0]) is the plain move
    along each face's own normal and comes back as (0, 0, 0)."""
    def refuse(why):
        return input_error(GeometryError(f"DIRECT.MOVE.FACE direction {direction!r}: {why}"))

    if isinstance(direction, str):
        key = direction.strip()
        if key.upper() == "NORMAL":
            return (0.0, 0.0, 0.0)
        if key.upper() in stack.AXES:
            return stack.AXES[key.upper()]
        try:
            element = shape.getElement(key) if key[:4] in ("Edge", "Face") else None
        except Exception:  # noqa: BLE001 - a name the body does not have
            element = None
        if element is None:
            raise refuse("give X, Y, Z, Normal, [x, y, z], a straight edge (EdgeN) or a round face (FaceN) of the "
                         "base")
        if key.startswith("Edge"):
            if type(element.Curve).__name__ not in ("Line", "LineSegment"):
                raise refuse("the edge is not straight")
            vector = element.Vertexes[-1].Point - element.Vertexes[0].Point
        else:
            axis = getattr(element.Surface, "Axis", None)
            if type(element.Surface).__name__ not in ("Cylinder", "Cone") or axis is None:
                raise refuse("the face is not cylindrical or conical, so it has no axis")
            vector = axis
        values = (vector.x, vector.y, vector.z)
    else:
        try:
            values = tuple(float(getattr(c, "value", c)) for c in direction)
        except (TypeError, ValueError) as exc:
            raise refuse(str(exc)) from exc
        if len(values) != 3:
            raise refuse("a vector has three components")
    length = sum(c * c for c in values) ** 0.5
    return (0.0, 0.0, 0.0) if length < 1e-12 else tuple(c / length for c in values)


def round_neighbour_axes(shape, faces, limit=4):
    """[(FaceN, unit axis)] of the cylindrical or conical faces next to the picked ones, one per axis direction.

    The shaft steps beside a set of shoulders: their axis is the direction the shoulders move along (BUG-3671).
    """
    import Part  # noqa: PLC0415

    found, seen = [], set()
    for index in faces:
        try:
            face = shape.getElement("Face%d" % index)
        except Exception:  # noqa: BLE001 - a face the body no longer has offers no neighbour
            continue
        for edge in face.Edges:
            for other in shape.ancestorsOfType(edge, Part.Face):
                axis = getattr(other.Surface, "Axis", None)
                if type(other.Surface).__name__ not in ("Cylinder", "Cone") or axis is None:
                    continue
                number = next(n for n, f in enumerate(shape.Faces, 1) if f.isSame(other))
                unit = axis.normalize() if hasattr(axis, "normalize") else axis
                key = tuple(round(abs(c), 6) for c in (unit.x, unit.y, unit.z))
                if number in faces or key in seen:
                    continue
                seen.add(key)
                found.append(("Face%d" % number, (unit.x, unit.y, unit.z)))
                if len(found) >= limit:
                    return found
    return found


def is_feature_wall(shape, index: int) -> bool:
    """Whether Face`index` is the wall of a hole or boss, i.e. `feature_faces` is not empty (IA-A-06).

    BUG-2349: what Move Face reads when it opens. The seed is read alone (`getElement`), not from the whole
    `Faces` list (114 ms on a 2172-face body); only a cylinder that spans less than a full turn by itself (a
    round, or one half of a split bore) needs the scan for its coaxial siblings."""
    import math  # noqa: PLC0415

    from ..prep.handlers import _full_turn  # noqa: PLC0415

    seed = shape.getElement(f"Face{index}")
    if type(seed.Surface).__name__ != "Cylinder":
        return False
    u0, u1, _v0, _v1 = seed.ParameterRange
    return u1 - u0 >= 2.0 * math.pi - 1e-6 or _full_turn(shape, seed)


def feature_faces(shape, index: int) -> list[str]:
    """The faces of the hole or boss whose wall is Face`index` (IA-A-06).

    Uses the prep recogniser's own tests: the wall is a full-turn cylinder
    (a round spans less), its coaxial same-radius siblings belong with it,
    and so does any face bounded only by the feature (a boss top, a blind
    bottom). A stepped hole's second cylinder is not included.
    """
    from ..prep.handlers import _full_turn, _same_cylinder  # noqa: PLC0415

    seed = shape.Faces[index - 1]
    if type(seed.Surface).__name__ != "Cylinder" or not _full_turn(shape, seed):
        return []
    cluster = [f for f in shape.Faces
               if type(f.Surface).__name__ == "Cylinder" and _same_cylinder(seed, f)]
    grown = True
    while grown:
        grown = False
        edges = [e for f in cluster for e in f.Edges]
        for face in shape.Faces:
            if any(face.isSame(c) for c in cluster):
                continue
            if all(e.Degenerated or any(e.isSame(o) for o in edges) for e in face.Edges):
                cluster.append(face)
                grown = True
    return [f"Face{i}" for i, f in enumerate(shape.Faces, 1)
            if any(f.isSame(c) for c in cluster)]


def whole_body_wall(shape, index: int) -> bool:
    """BUG-4273: whether Face`index` is the wall of the whole body (a plain cylinder: the wall and the faces it
    bounds are every face), not of a hole or boss in it. Moving it as a feature removed every face ("Fill cannot
    remove every face") or, on a pattern copy edited through its source, named relation ids of the copy.

    BUG-4276: a bent tube (K06_sweep) is the whole body too: its leg's wall meets the next leg, a full-turn cylinder
    of the same radius, at the miter. The walls reached that way, with the faces each bounds, cover every face; a
    hole or boss wall always meets a face of the body around it, so it never reaches every face."""
    import Part  # noqa: PLC0415

    faces = feature_faces(shape, index)
    if not faces:
        return False
    covered, walls = set(faces), list(faces)
    radius = shape.Faces[index - 1].Surface.Radius
    while walls and len(covered) < len(shape.Faces):
        for edge in shape.getElement(walls.pop()).Edges:
            for other in shape.ancestorsOfType(edge, Part.Face):
                if type(other.Surface).__name__ != "Cylinder" or abs(other.Surface.Radius - radius) > 1e-6:
                    continue
                number = next(n for n, f in enumerate(shape.Faces, 1) if f.isSame(other))
                if f"Face{number}" in covered:
                    continue
                leg = feature_faces(shape, number)
                covered.update(leg)
                walls.extend(leg)
    return len(covered) == len(shape.Faces)


def whole_body_wall_text(face: str, label: str) -> str:
    """The plain refusal for ``whole_body_wall`` (the GUI says it at the pick, the facade at the commit)."""
    return (f"{face} is the wall of the whole body {label}, not of a hole or boss in it, so there is nothing "
            f"around it to move it in. Use Move Body to move {label}")


def several_solids_text(face: str, label: str, count: int) -> str:
    """BUG-4325: Move with Relations on a body of several separate solids (K11_circpat, a pattern of four bosses
    kept as one object). The relations edit works on one solid; the commit refused "requires exactly one solid
    base". Said at the pick, with the tools that do apply."""
    return (f"{face} is on {label}, which holds {count} separate solids; Move with Relations edits a hole or boss "
            f"of one solid. Use Move Body to move {label}, or Split Body to make one body per solid first")


def _move_feature(ctx: HandlerContext, base, angle: float) -> None:
    """DIRECT.MOVE.FACE with feature=true: move, rotate or copy a hole or boss.

    A plain move keeps the design intent around the hole (CR-05): its
    counterbore, its bolt circle and the relations the inference found travel
    with it, unless the caller released them. Rotation and copy move only the
    picked feature."""
    params = ctx.command.params
    picked = _targets(ctx, base)
    if params.get("pitch_diameter") is not None:
        if abs(angle) > 1e-9 or params.get("copy"):
            _refuse(ctx, "pitch_diameter cannot be combined with rotation or copy")
        return _resize_bolt_circle(ctx, base, picked)
    if whole_body_wall(base.Shape, stack._face_index(picked[0])):
        _refuse(ctx, whole_body_wall_text(picked[0], getattr(base, "Label", base.Name)))
    # BUG-264 NEW-4: the default was bare ints, which to_mm refuses (a rotate-only
    # feature move with no translation failed with a UnitError).
    given = params.get("translation")
    translation = tuple(to_mm(v) for v in given) if given else (0.0, 0.0, 0.0)
    if len(translation) != 3:
        raise GeometryError("DIRECT.MOVE.FACE: translation must be [x, y, z]")
    scope = _relation_scope(ctx, base)
    cyl = scope.model.cyl(stack._face_index(picked[0])) if scope is not None else None
    rotating, copying = abs(angle) > 1e-9, bool(params.get("copy"))
    if scope is not None and cyl is not None:
        slot_ends = scope.model.flats_of([cyl.id])
        if slot_ends and not cyl.full:
            if rotating or copying:
                _refuse(ctx, f"{picked[0]} is an end of a slot: a slot can be moved (translation) "
                             f"but not rotated or copied as a feature; use DIRECT.MOVE.FACE "
                             f"with a translation, or pick a hole or boss wall")
            return _related_move(ctx, base, scope, {cyl.id: translation}, "MoveFeature")
        if cyl.full and not rotating and not copying:
            return _related_move(ctx, base, scope, {cyl.id: translation}, "MoveFeature")
    faces = feature_faces(base.Shape, stack._face_index(picked[0]))
    if not faces:
        raise GeometryError(
            f"DIRECT.MOVE.FACE: {picked[0]} of {base.Name} is not the wall of a "
            f"hole or boss; pick the cylindrical wall"
        )
    options = {"translation": translation, "angle_deg": angle,
               "axis": str(params.get("axis", "Z")), "copy": copying}
    label = "CopyFeature" if copying else "MoveFeature"
    if scope is None or cyl is None or not cyl.full:
        return _push(ctx, base, stack.KIND_MOVE_FEATURE, faces, 0.0, label, options=options)
    # BUG-530: a rotated or copied feature keeps the design intent too. Predict where
    # its faces go (a copy leaves every original face where it is), refuse before
    # building when a kept relation could not hold, and judge the result afterwards.
    model = scope.model
    predicted = model
    if rotating and not copying:
        try:
            origin, direction = stack.feature_rotation_frame(base.Shape, faces, options["axis"])
        except stack.DirectEditError as exc:
            raise GeometryError(f"{ctx.command.command_id}: {exc}") from exc
        origin, direction = (origin.x, origin.y, origin.z), (direction.x, direction.y, direction.z)
        indices = [stack._face_index(f) for f in faces]
        predicted = model.transformed(
            indices, lambda g: g.rotated(origin, direction, angle).translated(translation))
    pre = rel.verify(model, predicted, enabled=scope.enabled)
    if pre.conflicts:
        _refuse(ctx, pre.refusal(ctx.command.command_id))
    obj = _push(ctx, base, stack.KIND_MOVE_FEATURE, faces, 0.0, label, options=options)
    actual = _check_result(ctx, base, obj, scope, predicted)
    if copying:
        known = {r.id for r in model.relations}
        added = [r.label for r in actual.relations if r.id not in known]
        ctx.artifacts.append(OperationArtifact(
            kind="direct_relations_copy",
            payload={"base": base.Name, "feature": obj.Name, "relations_on_copy": added[:20],
                     "count": len(added)}))
    return obj


def _element_point(obj, subelement: str):
    """World point a Move up-to reference names: vertex, edge/face centre, or body centre."""
    from ..cad.reference_frames import world_placement  # noqa: PLC0415

    shape = obj.Shape.copy()
    # Shape carries the object's own Placement; add any owning containers'.
    shape.transformShape((world_placement(obj) * obj.Placement.inverse()).toMatrix())
    if not subelement:
        return shape.BoundBox.Center
    try:
        element = shape.getElement(subelement)
    except Exception as exc:  # noqa: BLE001 - OCCT/Part raise several types
        raise GeometryError(f"{obj.Name} has no element {subelement!r}") from exc
    if subelement.startswith("Vertex"):
        return element.Point
    return element.CenterOfMass


#: Move "Up to": the axes the move is constrained to (the spec's enum reads this table).
UP_TO_AXES = ("Free", "X", "Y", "Z")


def _move_up_to(ctx: HandlerContext, target, picked=None) -> None:
    """Translate `target` until its pivot reaches the up-to reference. `picked`: the body that stands where `target` does."""
    FoamApp = _foamcad()
    from ..cad import assembly_operations as AO  # noqa: PLC0415
    from ..cad.drivers import set_pose  # noqa: PLC0415 - F-12-1
    from ..cad.reference_frames import world_placement  # noqa: PLC0415

    params = ctx.command.params
    reference = _object(ctx, str(params["up_to"]))
    if reference is target:
        raise GeometryError(f"{ctx.command.command_id}: up_to must be a different object")
    goal = _element_point(reference, str(params.get("up_to_sub", "") or ""))
    anchor = params.get("anchor", ())
    anchor_local = FoamApp.Vector(*(to_mm(p) for p in anchor)) if anchor else FoamApp.Vector()
    world = world_placement(target)
    delta = goal - world.multVec(anchor_local)
    axis = str(params.get("up_to_axis", "Free")).upper()
    if axis not in {a.upper() for a in UP_TO_AXES}:
        raise GeometryError(f"{ctx.command.command_id}: up_to_axis must be Free, X, Y or Z")
    if axis in ("X", "Y", "Z"):
        delta = FoamApp.Vector(*(delta[i] if "XYZ"[i] == axis else 0.0 for i in range(3)))
    parent = world * target.Placement.inverse()
    moved = FoamApp.Placement(delta, FoamApp.Rotation()) * world
    assembly, joints = AO.related(picked or target)
    broken, start = (AO.violated(assembly), AO.standing(assembly)) if joints else ([], None)
    asked = parent.inverse() * moved
    set_pose(target, asked)
    if joints:
        if picked is not None and picked is not target:
            _recompute(ctx, picked)
        AO.hold_relations(ctx, picked or target, assembly, joints, broken, start)
    _recompute(ctx, target)
    from ..cad.features import refuse_driven_placement  # noqa: PLC0415

    refuse_driven_placement(target, asked)


def _warn_coincident(ctx: HandlerContext, copy, target) -> None:
    """BUG-3567: a copy that lands exactly on its source or on an earlier copy of it is said, not left to z-fight."""
    from ..cad.features import coincident_warning, same_place  # noqa: PLC0415

    for other in _doc(ctx).Objects:
        if other is copy or (other is not target and not str(other.Label).startswith(f"{target.Label} copy")):
            continue
        if same_place(getattr(other, "Shape", None), copy.Shape):
            ctx.warnings.append(coincident_warning(ctx.command.command_id, copy.Label, other.Label))
            return


def copied_dressups(originals, copies) -> list:
    """(original, copy) fillets and chamfers of a history copied with ``copyObject(target, True)``. The copies get
    new names in no fixed order, so a copy is paired with the one original of the same type, the same edge names
    and the same type of base; a copy two originals would fit is left out (nothing is guessed)."""
    def key(obj):
        try:
            base, subs = obj.Base
            return obj.TypeId, tuple(str(s) for s in subs), base.TypeId
        except Exception:  # noqa: BLE001 - no Base to read: not followed
            return None

    kinds = ("PartDesign::Fillet", "PartDesign::Chamfer")
    olds = [(key(o), o) for o in originals if getattr(o, "TypeId", "") in kinds]
    pairs = []
    for copy in copies:
        mine = key(copy) if getattr(copy, "TypeId", "") in kinds else None
        match = [o for k, o in olds if mine is not None and k == mine]
        if len(match) == 1:
            pairs.append((match[0], copy))
    return pairs


def _follow_copied_dressups(ctx: HandlerContext, doc, target, copy) -> list:
    """BUG-4269 / BUG-4223: a copied history is rebuilt by today's code, while the original may show a result an
    older build stored. A fillet or chamfer whose edge numbers then name other edges of the copy's rebuilt base
    (broken, or built on the wrong edges) is put back on the edges it was made on, found again by geometry on the
    original's base shape (a Body's features keep their own frame, so the copy's place does not matter)."""
    from ..param import handlers as _param  # noqa: PLC0415 - lazy: param imports cad

    pairs = copied_dressups(getattr(target, "OutListRecursive", ()), getattr(copy, "OutListRecursive", ()))
    if not pairs:
        return []
    before = _param._dressup_snapshot(doc, [a for a, _ in pairs])
    snapshot = {b.Name: (b.Base[0].Name, before[a.Name][1], before[a.Name][2]) for a, b in pairs if a.Name in before}
    followed = _param._follow_dressup_edges(doc, snapshot, healthy=True)
    for name in followed:
        ctx.warnings.append(f"{name}: its edges were found again by geometry on the copy's rebuilt history "
                            f"(the original's stored result was made by an older build)")
    return followed


def _rebuilt_or_plain_copy(ctx: HandlerContext, doc, target, copy, made, error, place):
    """BUG-4223: the copied history of *target* failed to rebuild under today's code (*error*). A copied dress-up is
    first found again by geometry (BUG-4269); if the copy still does not rebuild, the objects the copy made (*made*,
    their names) are removed and the copy is a plain solid of *target*'s shape, said in a warning: a copy is never
    refused for a history only the source's stored result holds. Returns the copy kept."""
    if _follow_copied_dressups(ctx, doc, target, copy):
        try:
            _recompute(ctx, copy)
            return copy
        except GeometryError as again:
            error = again
    shape = getattr(target, "Shape", None)
    if shape is None or shape.isNull():
        raise error
    label = copy.Label
    for name in made:
        if doc.getObject(name) is not None:
            doc.removeObject(name)
    plain = doc.addObject("Part::Feature", "Copy")
    plain.Shape = shape.copy()
    plain.Label = label
    plain.Placement = place
    ctx.warnings.append(
        f"{label}: the copied history of {target.Label} did not rebuild the way its stored result was made, so "
        f"the copy is a plain solid of {target.Label}'s shape (not parametric); {target.Label} is unchanged")
    _recompute(ctx, plain)
    return plain


def _copy_placed(ctx: HandlerContext, target, original, count: int, moved=None) -> None:
    """Leave `target` at `original` and place `count` copies along its move (to `moved`, else where it was put).
    For the result of a direct edit all three are the Placement of the body that carries it (F-2-1)."""
    FoamApp = _foamcad()
    carrier = stack.carried(target)[0]
    if moved is None:
        moved = FoamApp.Placement(carrier.Placement)
        carrier.Placement = original
    step = moved * original.inverse()
    doc = _doc(ctx)
    owners = [parent for parent in target.InList
              if target in getattr(parent, "Group", ()) and hasattr(parent, "addObject")]
    pose = FoamApp.Placement(original)
    for index in range(1, count + 1):
        pose = step * pose
        if target.TypeId in ("App::Link", "Assembly::AssemblyLink", "Part::Mirroring"):
            # BUG-3682: a mirror keeps its source as a body of its own, so a copy with its history left a second
            # source on top of the first. The copy mirrors the same source, offset by its own Placement.
            copy = doc.copyObject(target, False)
        elif target.OutList:
            # A feature: copy its history too, so the copy stays parametric
            # (ISSUE-23) and keeps the original's view properties.
            copy = doc.copyObject(target, True)
        else:
            copy = doc.copyObject(target, False)
        copy.Label = next_label(doc, target.Label)
        stack.carried(copy)[0].Placement = pose
        for owner in owners:
            owner.addObject(copy)
        try:
            _recompute(ctx, copy)
        except GeometryError as error:  # BUG-4223: the copied history broke; the copy is never refused for it
            source = list(getattr(target, "OutListRecursive", ()) or ())
            made = [copy.Name] + [o.Name for o in getattr(copy, "OutListRecursive", ()) or ()
                                  if o is not target and all(o is not s for s in source)]
            copy = _rebuilt_or_plain_copy(ctx, doc, target, copy, made, error,
                                          pose * original.inverse() * target.Placement)
            for owner in owners:
                if copy not in getattr(owner, "Group", ()):
                    owner.addObject(copy)
        else:
            _follow_copied_dressups(ctx, doc, target, copy)  # BUG-4269: built, but on other edges
        _record(ctx, copy)
        _warn_coincident(ctx, copy, target)
    _recompute(ctx, target)
    ref = EntityRef("object", target.Name)
    ctx.modified[:] = [item for item in ctx.modified if item != ref]


def move_body(ctx: HandlerContext) -> None:
    """DIRECT.MOVE.BODY (7.3): translate or rotate a body.

    Placement is a live property, so this is parametric as the row declares --
    and it needs no stack node, because nothing about the shape changes.

    TI-A-24 options: ``up_to`` (object name, optional ``up_to_sub`` element and
    ``up_to_axis`` Free/X/Y/Z) then translates the anchor pivot onto that
    reference; ``copy`` leaves the original in place and places ``count``
    copies, each one further step of the same move.
    """
    from ..cad.features import assembly_place, placed_by  # noqa: PLC0415

    params = dict(ctx.command.params)
    params["target"] = params.pop("base", params.get("target"))
    object.__setattr__(ctx.command, "params", params)
    copy = params.get("copy", False)
    if not isinstance(copy, bool):
        raise GeometryError(f"{ctx.command.command_id}: copy must be true or false")
    count = params.get("count", 1)
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 1000:
        raise GeometryError(f"{ctx.command.command_id}: count must be an integer from 1 to 1000")
    target = _object(ctx, str(_require(ctx, "target")))
    if params.get("position") is None and params.get("rotation") is None and not params.get("up_to"):
        # BUG-1904: nothing to move to; committing an undo step that changes nothing hides the missing input.
        raise GeometryError(
            f"{ctx.command.command_id}: no motion was given for {target.Name}, so nothing would move. "
            "Pass position=[x, y, z], rotation=<angle> (with axis=) or up_to=<object>, "
            "or cancel if no move was intended.")
    body = _feature_body(target)
    if body is not None:
        _move_feature_body(ctx, target, body, copy, count)
        return
    picked, target = target, placed_by(ctx, target, copy)
    params = ctx.command.params
    original = _foamcad().Placement(target.Placement)
    if copy and not params.get("up_to"):
        # BUG-3876: a copy move leaves the original where it is, so the original is never moved and recomputed:
        # a body merged into another (M6 Body001 in Body's Merge) broke that body's Draft/Fillet on the way.
        from ..cad.features import place_pose  # noqa: PLC0415

        _copy_placed(ctx, picked, original, count, place_pose(target, params, lambda name: _object(ctx, name)))
        return
    placed = params.get("position") is not None or params.get("rotation") is not None
    if placed and not params.get("up_to") and not copy:
        from ..cad.features import no_change_note, pose_as_shown  # noqa: PLC0415
        if pose_as_shown(target, params, lambda name: _object(ctx, name)):
            # BUG-4232: untouched values place the part where it is (as the panel shows it, to 4 decimals). Writing
            # that Placement still touched the component (and the assembly solve) and committed an undo step; leave
            # it be and give the facade's D20 no-change note, so no undo step is added.
            ctx.no_change = no_change_note(ctx.command.command_id, picked)
            _record(ctx, picked, created=False)
            return
    if params.get("position") is not None and params.get("anchor") is None:
        note = origin_off_shape_note(target)
        if note:
            ctx.warnings.append(f"{ctx.command.command_id}: {note}")
    if placed:  # BUG-3992: up_to alone is a motion; assembly_place refuses a PLACE without position or rotation
        assembly_place(ctx)
    if params.get("up_to"):
        _move_up_to(ctx, target, picked)
        if not placed:
            _record(ctx, target, created=False)
    if picked is not target:
        _recompute(ctx, picked)
        _record(ctx, picked, created=False)
    if copy:
        _copy_placed(ctx, picked, original, count)


def origin_gap(lo, hi, point) -> float:
    """How far ``point`` lies outside the box ``lo``..``hi`` (0 inside or on it)."""
    return sum(max(a - p, 0.0, p - b) ** 2 for a, b, p in zip(lo, hi, point)) ** 0.5


def origin_off_shape_note(target) -> str:
    """BUG-3538: the warning for a position given without an anchor to a body whose local origin lies well outside
    its shape (a CAD.MIRROR copy's shape is baked in world coordinates, so its origin stays at the world origin):
    position places that origin, so the shape lands far from the point asked. Empty when the origin is in or near
    the shape."""
    shape = getattr(target, "Shape", None)
    if shape is None or shape.isNull():
        return ""
    box, base = shape.BoundBox, target.Placement.Base
    lo, hi = (box.XMin, box.YMin, box.ZMin), (box.XMax, box.YMax, box.ZMax)
    gap = origin_gap(lo, hi, (base.x, base.y, base.z))
    if gap <= max(1.0, 0.25 * box.DiagonalLength):
        return ""
    centre = target.Placement.inverse().multVec(box.Center)
    return (f"{target.Label}'s own origin lies {gap:.1f} mm outside its shape (a mirrored or derived body keeps "
            f"its geometry where its source was), so position placed that origin, not the shape. Pass "
            f"anchor=[{centre.x:.3f}, {centre.y:.3f}, {centre.z:.3f}] (its bounding-box centre in its own "
            f"coordinates) to place the shape's centre, as the Move Body panel does.")


def _feature_body(obj):
    """BUG-3679/3953: the PartDesign Body a picked feature belongs to (None for anything else, or the Body itself).

    A Body positions its features: a Pad's own Placement follows its sketch and is rewritten on recompute, so moving
    the feature committed an undo step and moved nothing. The Body is what moves.
    """
    from ..cad.partdesign import _body_of  # noqa: PLC0415

    body = _body_of(obj)
    return body if body is not None and body is not obj else None


def body_pose_for_feature(body_placement, feature_placement, feature_pose):
    """The Body Placement that puts its feature at ``feature_pose`` (the feature's own Placement as asked).

    The feature sits at ``body * feature`` in the Body's parent; ``body' * feature == body * feature_pose`` gives
    ``body' = body * feature_pose * feature^-1``.
    """
    return body_placement.multiply(feature_pose.multiply(feature_placement.inverse()))


def _move_feature_body(ctx: HandlerContext, feature, body, copy: bool, count: int) -> None:
    """DIRECT.MOVE.BODY on a feature of a PartDesign Body: the move asked of the feature, applied to its Body."""
    FoamApp = _foamcad()
    from ..cad.drivers import set_pose  # noqa: PLC0415 - F-12-1
    from ..cad.features import place_pose  # noqa: PLC0415

    params = ctx.command.params
    original = FoamApp.Placement(body.Placement)
    if params.get("position") is not None or params.get("rotation") is not None:
        # BUG-3679: the Local frame is the Body's parent, not the Body (which the move changes), so the typed
        # position is absolute, as it is for a plain Part object, and repeating it leaves the Body where it is.
        pose = place_pose(feature, params, lambda name: _object(ctx, name), frame_owner=body)
        set_pose(body, body_pose_for_feature(body.Placement, feature.Placement, pose))
        _recompute(ctx, body)
    if params.get("up_to"):
        anchor = params.get("anchor", ())
        local = FoamApp.Vector(*(to_mm(p) for p in anchor)) if anchor else FoamApp.Vector()
        point = feature.Placement.multVec(local)  # the feature's anchor in the Body's frame
        moved = dict(params, anchor=[Quantity(point.x, "mm"), Quantity(point.y, "mm"), Quantity(point.z, "mm")])
        object.__setattr__(ctx.command, "params", moved)
        _move_up_to(ctx, body)
    # D20: a move that leaves the Body where it was is not refused here; the facade's no-change rule (lane A4)
    # aborts the step and answers COMMITTED with a no_change note.
    _record(ctx, body, created=False)
    if copy:
        _copy_placed(ctx, body, original, count)


def offset_face(ctx: HandlerContext) -> None:
    """DIRECT.OFFSET.FACE (7.6)."""
    base = _object(ctx, str(_require(ctx, "base")))
    _push(
        ctx, base, stack.KIND_OFFSET_FACE, _targets(ctx, base),
        to_mm(_require(ctx, "distance")), "OffsetFace",
    )


# -------------------------------------------------------------------- fill


def fill_face_set(ctx: HandlerContext) -> None:
    """DIRECT.FILL.FACE_SET (7.4): delete faces and extend the neighbours."""
    base = _object(ctx, str(_require(ctx, "base")))
    _push(ctx, base, stack.KIND_FILL_FACE, _targets(ctx, base), 0.0, "Fill")


def fill_hole(ctx: HandlerContext) -> None:
    """DIRECT.FILL.HOLE (7.4): remove a hole and heal the solid.

    With no explicit faces, every internal cylindrical face is treated as a
    hole -- 6.1's "select openings" intent, applied as the default so the
    common case needs no face picking.
    """
    base = _object(ctx, str(_require(ctx, "base")))

    if not ctx.command.params.get("faces") and ctx.command.params.get("seed") is None:
        candidates = all_face_info(base.Shape)
        holes = [c.reference for c in candidates if c.surface_type == "Cylinder" and c.is_internal]
        if not holes:
            raise GeometryError(
                f"DIRECT.FILL.HOLE: no internal cylindrical faces found in "
                f"{base.Name}. Pass faces=[n, ...] to fill specific faces."
            )
        targets = holes
    else:
        targets = _targets(ctx, base)

    _push(ctx, base, stack.KIND_FILL_FACE, targets, 0.0, "FillHole")


#: DIRECT.FILL.ROUND intents: the seed's whole blend chain (the default, what
#: the Fill Round tool sends), or the seed face alone (the spec's enum reads this).
FILL_ROUND_INTENTS = ("tangent_chain", "single")


def _meets_smoothly(shape, index: int, tol_deg: float = 1.0) -> bool:
    """BUG-3733: whether face ``index`` meets a neighbour with no crease, judged on the B-rep (normals at
    the middle of each shared edge). The FaceInfo rule misses a torus round at the foot of a boss: the
    plate's normal runs along the torus axis and the boss's radius is not the torus's."""
    import math  # noqa: PLC0415

    import Part  # noqa: PLC0415

    face = shape.Faces[index - 1]
    for edge in face.Edges:
        if edge.isSeam(face):
            continue
        point = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)
        for other in shape.ancestorsOfType(edge, Part.Face):
            if other.isSame(face):
                continue
            try:
                one = face.normalAt(*face.Surface.parameter(point))
                two = other.normalAt(*other.Surface.parameter(point))
            except Exception:  # noqa: BLE001 - a degenerate point; try the next edge
                continue
            if one.Length and two.Length and one.getAngle(two) <= math.radians(tol_deg):
                return True
    return False


def fill_round(ctx: HandlerContext) -> None:
    """DIRECT.FILL.ROUND (7.4): remove a fillet chain.

    Artifact 1 records "chain detection incomplete on variable blends" for this
    row, and the fallback is per-face fill. Both remain true.
    """
    base = _object(ctx, str(_require(ctx, "base")))

    if not ctx.command.params.get("faces") and ctx.command.params.get("seed") is None:
        raise GeometryError(
            "DIRECT.FILL.ROUND: pass seed=n (a face of the round) or "
            "faces=[n, ...]. Automatic blend detection across a whole body is "
            "not implemented; artifact 1 declares per-face fill as the fallback."
        )

    if ctx.command.params.get("faces"):
        targets = _targets(ctx, base)
    else:
        # TI-A-04: the round is the curved blend faces tangent to the seed,
        # never the planar walls a tangent chain runs through (which reach
        # every other fillet on the part).
        shape = base.Shape
        seed_index = int(ctx.command.params["seed"])
        if not 1 <= seed_index <= len(shape.Faces):
            raise GeometryError(
                f"DIRECT.FILL.ROUND: seed face {seed_index} does not exist; "
                f"{base.Name} has {len(shape.Faces)} faces"
            )
        candidates = all_face_info(shape)
        targets = blend_chain(candidates[seed_index - 1], candidates)
        # BUG-264 NEW-9: intent was accepted and ignored.
        intent = str(ctx.command.params.get("intent") or "tangent_chain")
        if intent not in FILL_ROUND_INTENTS:
            raise input_error(GeometryError(
                f"DIRECT.FILL.ROUND: intent must be one of {list(FILL_ROUND_INTENTS)}; got {intent!r}"))
        if intent == "single" and targets:
            targets = [candidates[seed_index - 1].reference]
        if not targets:
            raise GeometryError(
                f"DIRECT.FILL.ROUND: Face{seed_index} of {base.Name} is planar, "
                f"not a round; pick a fillet face"
            )
        # A round blends two faces, so it is tangent to at least one of them. A
        # free-standing curved face (a plain cylinder's side, a sphere) is not.
        seed_info = candidates[seed_index - 1]
        if not any(tangent(seed_info, other) for other in candidates if other is not seed_info)                 and not _meets_smoothly(shape, seed_index):
            raise input_error(GeometryError(
                f"DIRECT.FILL.ROUND: Face{seed_index} of {base.Name} is not a round: "
                f"it is not tangent to any neighbouring face, so there is no blend "
                f"to remove. Pick a fillet face"))
    _push(ctx, base, stack.KIND_FILL_FACE, targets, 0.0, "FillRound")


# ------------------------------------------------------------------- stack


def suppress(ctx: HandlerContext) -> None:
    """DIRECT.STACK.SUPPRESS (7.7): skip an edit without deleting it."""
    target = _object(ctx, str(_require(ctx, "target")))
    if not stack.is_direct_edit(target):
        raise GeometryError(
            f"DIRECT.STACK.SUPPRESS: {target.Name} is not a direct edit"
        )

    from ..cad import history  # noqa: PLC0415

    wanted = bool(ctx.command.params.get("suppressed", True))
    parent = None if wanted else history.suppressed_parent(_doc(ctx), target)
    if parent:
        raise GeometryError(
            f"DIRECT.STACK.SUPPRESS: {target.Name} is suppressed because its parent {parent} is; "
            f"unsuppress {parent} instead.")
    if wanted:
        history.apply_suppressed(_doc(ctx), target, True)
    else:
        history.release_suppressed(_doc(ctx), target)  # F-12-23: also what CAD.FEATURE.SUPPRESS set
    _recompute(ctx, target)
    _record(ctx, target, created=False)
    ctx.artifacts.append(
        OperationArtifact(
            kind="stack_suppress",
            payload={"feature": target.Name, "suppressed": history.suppressed_state(target)},
        )
    )


#: DIRECT.STACK.REORDER directions (the spec's enum reads this table).
REORDER_DIRECTIONS = ("down", "up")


def stack_reorder(ctx: HandlerContext) -> None:
    """DIRECT.STACK.REORDER (7.7): move one edit past its neighbour.

    Artifact 1 gives this row four words of limitation -- "Safe only when
    independent" -- and they are the specification. Two dependent edits swapped
    produce a *different body* while the command reports that a list was
    reordered, which is precisely 3.8's silent geometry modification. So this
    handler does not reorder and hope:

      * `stack.reorder_blocker` refuses, before anything is written, when the
        moved edit's targets cannot be interpreted one rung lower (3.11: a
        stale reference reinterpreted against new state) or when the two edits
        name the same face;
      * the swap is then made and the body **measured** against what it was. If
        the fingerprint moved, the swap is undone and the command refuses,
        naming what changed.

    The verification is what makes the row honest, and its own limit is stated
    with it: matching volume, area, topology counts and bounding box proves the
    two bodies are not different in any of those respects. It is an
    observational test, not a proof of identity, and the evidence says so.

    `direction` is "down" (the default -- move `target` one place earlier) or
    "up" (move it one place later).
    """
    target = _object(ctx, str(_require(ctx, "target")))
    if not stack.is_direct_edit(target):
        raise GeometryError(
            f"DIRECT.STACK.REORDER: {target.Name} is not a direct edit"
        )

    direction = str(ctx.command.params.get("direction", "down")).lower()
    if direction not in REORDER_DIRECTIONS:
        raise GeometryError(
            f"DIRECT.STACK.REORDER: unknown direction {direction!r}; "
            f"use 'down' or 'up'"
        )
    if direction == "down":
        upper, lower = target, getattr(target, "Base", None)
        if not stack.is_direct_edit(lower):
            raise GeometryError(
                f"DIRECT.STACK.REORDER: {target.Name} is already the first edit "
                f"in its stack; there is nothing below it to move past."
            )
    elif direction == "up":
        above = [
            obj for obj in target.InList
            if stack.is_direct_edit(obj) and getattr(obj, "Base", None) is target
        ]
        if len(above) != 1:
            raise GeometryError(
                f"DIRECT.STACK.REORDER: {target.Name} has {len(above)} edit(s) "
                f"stacked on it; 'up' needs exactly one."
            )
        upper, lower = above[0], target

    blocker = stack.reorder_blocker(upper, lower)
    if blocker is not None:
        raise GeometryError(
            f"DIRECT.STACK.REORDER refused: {blocker}. Artifact 1 records this "
            f"row as safe only when the two edits are independent; reordering "
            f"dependent edits would change the geometry while reporting that "
            f"only their order moved (3.8)."
        )

    # The top of the stack is what the user sees, and the swap changes which
    # node that is -- so the comparison is between the *stack's* result before
    # and after, not between one node's shape and its own.
    before = stack.fingerprint(upper.Shape)

    doc = _doc(ctx)
    stack.swap(upper, lower)
    try:
        _recompute(ctx, lower)
    except (GeometryError, stack.DirectEditError) as exc:
        stack.swap(lower, upper)
        doc.recompute()
        raise GeometryError(
            f"DIRECT.STACK.REORDER refused: {upper.Name} and {lower.Name} could "
            f"not both be recomputed in the swapped order ({exc}). The original "
            f"order is restored."
        ) from exc

    after = stack.fingerprint(lower.Shape)
    moved = stack.fingerprint_delta(before, after)
    if moved:
        stack.swap(lower, upper)
        doc.recompute()
        restored = stack.fingerprint(upper.Shape)
        raise GeometryError(
            f"DIRECT.STACK.REORDER refused: swapping {upper.Name} past "
            f"{lower.Name} changed the body ({'; '.join(moved)}). The edits are "
            f"not independent, so the original order is restored"
            + (
                "."
                if not stack.fingerprint_delta(before, restored)
                else " -- but the restored body does NOT match the original, "
                "which is a defect: report it."
            )
        )

    # Visibility follows the stack: whatever is on top is what is shown.
    upper.Visibility = False
    lower.Visibility = True
    _record(ctx, upper, created=False)
    _record(ctx, lower, created=False)

    ctx.artifacts.append(
        OperationArtifact(
            kind="stack_reorder",
            payload={
                "moved": upper.Name,
                "past": lower.Name,
                "direction": direction,
                "now_on_top": lower.Name,
                "order": [obj.Name for obj in reversed(stack.stack_of(lower))],
                # 3.8: an operation that moves material says how much. Zero is
                # the assertion, not an omission.
                "material_before_mm3": before["volume_mm3"],
                "material_after_mm3": after["volume_mm3"],
                "material_delta_mm3": round(
                    after["volume_mm3"] - before["volume_mm3"], 9
                ),
                "verified_invariants": list(stack.FINGERPRINT_FIELDS),
                "verification_limit": (
                    "observational: equal volume, area, topology counts and "
                    "bounding box prove the bodies do not differ in those "
                    "respects, not that they are identical"
                ),
            },
        )
    )


# ------------------------------------------------------------- combine etc.


def _delegate(cad_name: str):
    """Direct Combine/Split are the Boolean tools under 7.5's naming.

    Delegating rather than reimplementing: 3.5 forbids a second implementation
    of the same logic, and that applies within FoamCAD too, not only between
    the GUI and the Facade.
    """

    def handler(ctx: HandlerContext) -> None:
        from ..cad import handlers as cad  # noqa: PLC0415

        getattr(cad, cad_name)(ctx)

    return handler


# ------------------------------------------------------- split and imprint


def _split_cutter(ctx: HandlerContext, base, tool, op: str):
    """The cutter of a split/imprint from `tool`, `tool_face` and `extend` (A2-06); a missing cutter is refused."""
    from . import cutter as cutter_mod  # noqa: PLC0415

    try:
        cutter = cutter_mod.build(tool, ctx.command.params.get("tool_face"),
                                  bool(ctx.command.params.get("extend", False)), base.Shape.BoundBox)
    except cutter_mod.CutterError as exc:
        raise input_error(GeometryError(f"{op}: {exc}")) from exc
    if cutter.new_kind and base.Shape.distToShape(cutter.shape)[0] > 1e-7:
        raise GeometryError(_missed(op, base))
    return cutter


def _missed(op: str, base) -> str:
    return f"{op}: the cutter does not pass through {base.Name}; extend it or pick another"


def _imprint_cutter(base, cutter, op: str):
    """`base` with the section edges of any cutter on it: the same solids, the same material (Split Face and Imprint,
    A2-06, PLAN-038 F-2-8). Refused when the cutter leaves no new edge."""
    import BOPTools.SplitAPI as SplitAPI  # noqa: PLC0415
    import Part  # noqa: PLC0415

    from . import cutter as cutter_mod  # noqa: PLC0415

    shape = base.Shape
    faces = list(cutter.shape.Faces)
    knife = Part.makeCompound(faces) if faces else cutter.shape  # a block cuts with its skin; a wire as it is
    marked = []
    try:
        if not shape.Solids:  # a sheet stays a sheet
            marked.append(SplitAPI.slice(shape, [knife], "Standard"))
        for solid in shape.Solids:
            if solid.distToShape(knife)[0] > 1e-7:
                marked.append(solid)
                continue
            pieces = list(SplitAPI.slice(solid, [knife], "Split").Solids)
            whole = cutter_mod.imprinted(solid, pieces)
            if whole is None and len(pieces) < 2:
                raise GeometryError(_missed(op, base))
            if whole is None:
                raise GeometryError(f"{op}: the section edges did not close into a valid solid; the previous revision "
                                    f"is preserved")
            marked.append(whole)
    except GeometryError:
        raise
    except Exception as exc:
        raise GeometryError(f"{op}: {exc}") from exc
    result = marked[0] if len(marked) == 1 else Part.makeCompound(marked)
    if len(result.Edges) <= len(shape.Edges):
        raise GeometryError(_missed(op, base))
    if abs(result.Volume - shape.Volume) > 1e-6 + 1e-9 * abs(shape.Volume):
        raise GeometryError(f"{op}: material was not preserved (volume changed from {shape.Volume:.6f} to "
                            f"{result.Volume:.6f})")
    return result


def _follow_pieces(ctx: HandlerContext, base, obj) -> None:
    """BUG-5123: the names of `base` go to the pieces of their own faces. The result has no element names, and a piece
    resembles the whole face too little, so an inlet that was split lost its name."""
    from ..cfd.handlers import _host_faces, _shared_faces  # noqa: PLC0415
    from ..semantic.region import TopologicalEntityRef  # noqa: PLC0415

    doc = _doc(ctx).Name
    if not any(member.object_name == base.Name and member.document_name in ("", doc)
               for membership in ctx.regions.memberships.values() for member in membership.members):
        return  # nothing is named on it
    whole = {j: {i} for i, j in _shared_faces(base.Shape, obj.Shape)}
    for j, face in enumerate(obj.Shape.Faces, start=1):
        for i in whole.get(j) or _host_faces(base.Shape, face):
            ctx.lineage.setdefault(str(TopologicalEntityRef(base.Name, f"Face{i}", doc)), []).append(
                str(TopologicalEntityRef(obj.Name, f"Face{j}", doc)))


def split_body(ctx: HandlerContext) -> None:
    """DIRECT.SPLIT.BODY (7.5): split a solid with a tool.

    Uses BOPTools' generic split, which returns every resulting region rather
    than picking one; each region becomes its own body (BUG-3946). 7.5 wants
    "split all bodies into regions"; choosing a region for the user would be
    guessing.

    Without a tool, a base holding several solids is separated into one body
    per solid (D-10: Pull and Move need a single solid).
    """
    import BOPTools.SplitAPI as SplitAPI  # noqa: PLC0415
    import Part  # noqa: PLC0415

    from . import cutter as cutter_mod  # noqa: PLC0415

    base = _object(ctx, str(_require(ctx, "base")))
    keep = str(ctx.command.params.get("keep", "both")).lower()
    if ctx.command.params.get("tool") is None:
        if ctx.command.params.get("tool_face") or ctx.command.params.get("extend") or keep != "both":
            raise input_error(GeometryError(
                "DIRECT.SPLIT.BODY: tool_face, extend and keep need a tool (the cutter)"))
        _separate_solids(ctx, base)
        return
    tool = _object(ctx, str(_require(ctx, "tool")))
    cutter = _split_cutter(ctx, base, tool, "DIRECT.SPLIT.BODY")

    try:
        pieces = SplitAPI.slice(base.Shape, [cutter.shape], "Split")
    except Exception as exc:
        raise GeometryError(f"DIRECT.SPLIT.BODY: {exc}") from exc

    if len(pieces.Solids) < 2:
        if cutter.new_kind:
            raise GeometryError(_missed("DIRECT.SPLIT.BODY", base))
        raise GeometryError(
            f"DIRECT.SPLIT.BODY: the tool did not divide {base.Name} "
            f"({len(pieces.Solids)} solid(s) result). The tool must pass "
            f"through the body."
        )
    if keep != "both":
        try:
            pieces = Part.Compound(cutter_mod.kept(cutter, list(pieces.Solids), keep))
        except cutter_mod.CutterError as exc:
            raise input_error(GeometryError(f"DIRECT.SPLIT.BODY: {exc}")) from exc

    # BUG-3946: one body per region, so each piece can be picked, moved or merged on its own
    doc = _doc(ctx)
    names = []
    for piece in pieces.Solids:
        obj = doc.addObject("Part::Feature", ctx.command.params.get("name", "Split"))
        obj.Shape = piece
        stand_beside(ctx, obj, base)
        _recompute(ctx, obj)
        _record(ctx, obj)
        names.append(obj.Name)
    base.Visibility = False

    ctx.artifacts.append(
        OperationArtifact(
            kind="split",
            payload={
                "base": base.Name,
                "tool": tool.Name,
                "tool_face": ctx.command.params.get("tool_face"),
                "cutter": cutter.kind,
                "keep": keep,
                "regions": len(pieces.Solids),
                "bodies": names,
                "volumes_mm3": [round(s.Volume, 9) for s in pieces.Solids],
            },
        )
    )


def _separate_solids(ctx: HandlerContext, base) -> None:
    """One Part::Feature per solid of *base*; the base is hidden, not deleted."""
    solids = list(base.Shape.Solids)
    if len(solids) < 2:
        raise GeometryError(
            f"DIRECT.SPLIT.BODY: {base.Name} holds {len(solids)} solid(s); "
            f"without a tool there is nothing to separate."
        )
    doc = _doc(ctx)
    prefix = ctx.command.params.get("name", f"{base.Label}_")
    names = []
    for index, solid in enumerate(solids, start=1):
        obj = doc.addObject("Part::Feature", f"{prefix}{index}")
        obj.Shape = solid  # carries the solid's own placement
        stand_beside(ctx, obj, base)
        _recompute(ctx, obj)
        _record(ctx, obj)
        names.append(obj.Name)
    base.Visibility = False
    ctx.artifacts.append(
        OperationArtifact(
            kind="split",
            payload={
                "base": base.Name,
                "tool": None,
                "regions": len(solids),
                "bodies": names,
                "volumes_mm3": [round(s.Volume, 9) for s in solids],
            },
        )
    )


def split_face(ctx: HandlerContext) -> None:
    """DIRECT.SPLIT.FACE (7.5).

    12.14 governs the consequence: a split face may divide a named region's
    membership. Nothing is named yet at FC4, but the operation's matrix row
    already declares semantic_impact=creates;modifies for exactly this reason.
    """
    base = _object(ctx, str(_require(ctx, "base")))
    tool = _object(ctx, str(_require(ctx, "tool")))
    cutter = _split_cutter(ctx, base, tool, "DIRECT.SPLIT.FACE")

    before = len(base.Shape.Faces)
    result = _imprint_cutter(base, cutter, "DIRECT.SPLIT.FACE")
    after = len(result.Faces)
    if after <= before:
        raise GeometryError(_missed("DIRECT.SPLIT.FACE", base))

    doc = _doc(ctx)
    obj = doc.addObject("Part::Feature", ctx.command.params.get("name", "SplitFace"))
    obj.Shape = result
    stand_beside(ctx, obj, base)
    _recompute(ctx, obj)
    _record(ctx, obj)
    base.Visibility = False
    _follow_pieces(ctx, base, obj)

    ctx.artifacts.append(
        OperationArtifact(
            kind="split_face",
            payload={"base": base.Name, "faces_before": before, "faces_after": after,
                     "tool_face": ctx.command.params.get("tool_face"), "cutter": cutter.kind},
        )
    )


def imprint(ctx: HandlerContext) -> None:
    """DIRECT.IMPRINT (7.5): imprint intersection edges onto a target.

    Imprinting adds edges without changing volume. That invariant is checked,
    because an "imprint" that removed material would be a silent Boolean.
    """
    base = _object(ctx, str(_require(ctx, "base")))
    tool = _object(ctx, str(_require(ctx, "tool")))
    cutter = _split_cutter(ctx, base, tool, "DIRECT.IMPRINT")

    volume_before = base.Shape.Volume
    edges_before = len(base.Shape.Edges)

    result = _imprint_cutter(base, cutter, "DIRECT.IMPRINT")
    volume_after = result.Volume

    doc = _doc(ctx)
    obj = doc.addObject("Part::Feature", ctx.command.params.get("name", "Imprint"))
    obj.Shape = result
    stand_beside(ctx, obj, base)
    _recompute(ctx, obj)
    _record(ctx, obj)
    base.Visibility = False  # BUG-5124: it stayed as a second body in the same place
    _follow_pieces(ctx, base, obj)

    edges_after = len(obj.Shape.Edges)

    ctx.artifacts.append(
        OperationArtifact(
            kind="imprint",
            payload={
                "base": base.Name,
                "tool": tool.Name,
                "tool_face": ctx.command.params.get("tool_face"),
                "cutter": cutter.kind,
                "edges_before": edges_before,
                "edges_after": edges_after,
                "volume_before_mm3": round(volume_before, 9),
                "volume_after_mm3": round(volume_after, 9),
            },
        )
    )


# ---------------------------------------------------------- replace face


def replace_face(ctx: HandlerContext) -> None:
    """DIRECT.REPLACE_FACE.ANALYTIC (7.6).

    Certified for analytic faces only. The NURBS case is a separate row
    (DIRECT.REPLACE_FACE.NURBS, ADR-RG7-001) with its own certified classes,
    its own handler and module (`nurbs`), reached only under its own operation
    ID: 3.10 forbids one row's certification standing in for another's.
    """
    base = _object(ctx, str(_require(ctx, "base")))
    targets = _targets(ctx, base)

    infos = {i.reference: i for i in all_face_info(base.Shape)}
    for reference in targets:
        info = infos.get(reference)
        if info is None:
            raise GeometryError(f"DIRECT.REPLACE_FACE.ANALYTIC: {reference} not found")
        if info.surface_type not in ("Plane", "Cylinder", "Cone", "Sphere", "Toroid"):
            raise GeometryError(
                f"DIRECT.REPLACE_FACE.ANALYTIC: {reference} is a "
                f"{info.surface_type}. Replacing a NURBS face is a separate "
                f"operation with its own certified classes: use "
                f"DIRECT.REPLACE_FACE.NURBS with a replacement face."
            )

    if ctx.command.params.get("target") is not None:
        # IA-A-09: the true Replace Face -- onto another face's plane.
        target_face = ctx.command.params.get("target_face")
        if target_face is None:
            raise GeometryError("DIRECT.REPLACE_FACE.ANALYTIC: target needs target_face=n")
        offset = ctx.command.params.get("offset")
        target_obj = _object(ctx, str(ctx.command.params["target"]))
        if not (to_mm(offset) if offset is not None else 0.0) and _on_target_plane(
                base.Shape, targets, target_obj.Shape, int(target_face)):
            # BUG-3965: K01 Face6 onto the coplanar K03 Face6 at offset 0 built a sliver body instead of nothing
            raise GeometryError(
                f"DIRECT.REPLACE_FACE.ANALYTIC: {', '.join(targets)} already lies on the plane of "
                f"{target_obj.Label} Face{int(target_face)}, so there is nothing to replace; give an offset, or "
                f"pick a target face on another plane.")
        _guarded_push(
            ctx, base, stack.KIND_REPLACE_FACE, targets,
            to_mm(offset) if offset is not None else 0.0, "ReplaceFace",
            options={"target_shape": _object(ctx, str(ctx.command.params["target"])),
                     "target_face": f"Face{int(target_face)}"},
        )
        return

    offset = to_mm(_require(ctx, "offset"))
    kinds = {infos[reference].surface_type for reference in targets}
    if kinds == {"Cylinder"}:
        # TI-B-009: a parallel cylinder is a radius change. The offset runs
        # along the outward normal (away from material), which for a bore
        # points at the axis -- so a positive offset shrinks a bore.
        internal = {infos[reference].is_internal for reference in targets}
        if len(internal) != 1:
            raise GeometryError(
                "DIRECT.REPLACE_FACE.ANALYTIC: the selection mixes bores and "
                "bosses; replace them separately so the offset has one meaning"
            )
        _pull_radius(ctx, base, targets, -offset if internal.pop() else offset, "ReplaceFace")
        return
    if kinds != {"Plane"}:
        raise GeometryError(
            f"DIRECT.REPLACE_FACE.ANALYTIC: offsetting {sorted(kinds)} faces is "
            f"not implemented; select planar faces, or cylindrical faces, only"
        )

    # Replacing an analytic face with a parallel plane at an offset is exactly
    # a planar pull; reusing it avoids a second implementation of the same
    # geometry (3.5).
    _guarded_push(
        ctx, base, stack.KIND_PULL_PLANAR, targets,
        offset, "ReplaceFace",
    )


def _on_target_plane(shape, references, target_shape, target_face: int, tol: float = 1e-6) -> bool:
    """Whether every face in ``references`` ('FaceN') is a plane lying on the plane of the target face."""
    try:
        goal = target_shape.Faces[target_face - 1]
        if type(goal.Surface).__name__ != "Plane":
            return False
        point, normal = goal.Surface.Position, goal.Surface.Axis
        for reference in references:
            face = shape.Faces[int(str(reference).replace("Face", "")) - 1]
            if type(face.Surface).__name__ != "Plane":
                return False
            if abs(abs(face.Surface.Axis.dot(normal)) - 1.0) > tol:
                return False
            if any(abs((v.Point - point).dot(normal)) > tol for v in face.Vertexes):
                return False
        return bool(references)
    except Exception:  # noqa: BLE001 - an unreadable face is left to the stack edit
        return False


def pull_edge_round(ctx: HandlerContext) -> None:
    """DIRECT.PULL.EDGE_ROUND (7.2): pull an edge to create a round.

    7.2 describes this as Pull with an option mode; the geometry is a fillet,
    so it delegates rather than reimplementing blends.
    """
    from ..cad import handlers as cad  # noqa: PLC0415

    params = dict(ctx.command.params)
    if "radius" not in params and "distance" in params:
        params["radius"] = params.pop("distance")
    if not params.get("edges") and (params.get("faces") or params.get("seed") is not None):
        _resize_round(ctx, params)
        return
    object.__setattr__(ctx.command, "params", params)
    cad.fillet(ctx)


def _resize_round(ctx: HandlerContext, params: dict) -> None:
    """IA-A-09: faces (or a seed) of an existing round -> give it a new radius."""
    base = _object(ctx, str(_require(ctx, "base")))
    if params.get("radius") is None:
        raise GeometryError("DIRECT.PULL.EDGE_ROUND: resizing a round needs radius=r")
    from ..prep.handlers import _blend_chains  # noqa: PLC0415 - the one blend recogniser
    from .drafted_round import drafted_round_radius  # noqa: PLC0415

    shape = base.Shape
    picks = [int(index) for index in params.get("faces") or [params["seed"]]]
    if len(picks) == 1 and 1 <= picks[0] <= len(shape.Faces) and drafted_round_radius(shape, picks[0]) is not None:
        # BUG-3630: a drafted corner round (a cone between two walls) is resized alone, its rim blend rebuilt
        _push(ctx, base, stack.KIND_RESIZE_ROUND, [f"Face{picks[0]}"], to_mm(params["radius"]), "ResizeRound")
        return
    chains = _blend_chains(shape)
    targets = []
    for index in picks:
        if not 1 <= index <= len(shape.Faces):
            raise GeometryError(
                f"DIRECT.PULL.EDGE_ROUND: face {index} does not exist; "
                f"{base.Name} has {len(shape.Faces)} faces"
            )
        chain = next((c for c in chains if index in c), None)
        if chain is None:
            raise GeometryError(
                f"DIRECT.PULL.EDGE_ROUND: Face{index} of {base.Name} is not a "
                f"round; pick a fillet face (or pass edges to add a round)"
            )
        targets += [f"Face{i}" for i in chain if f"Face{i}" not in targets]
    _push(ctx, base, stack.KIND_RESIZE_ROUND, targets, to_mm(params["radius"]), "ResizeRound")


def _thickness_ok(shape, faces, thickness_mm: float) -> bool:
    """Whether Part::Thickness's own algorithm hollows this body cleanly."""
    from ..cad.occt_threads import kernel_deadline  # noqa: PLC0415

    try:
        shape = shape.copy()  # BUG-298: a probe; the body's own shape is offset again by the stack shell
        opened = [shape.Faces[int(i) - 1] for i in faces]
        with kernel_deadline():  # BUG-5121: bounded, as CAD.SHELL's own try is
            result = shape.makeThickness(opened, -abs(thickness_mm), 1e-3, False, False, 0, 0)
    except Exception:  # noqa: BLE001 - OCCT refused; the stack shell may not
        return False
    return (result.isValid() and len(result.Solids) == 1
            and abs(result.Volume) < abs(shape.Volume) - 1e-6
            and stack.wall_fits(shape, opened, result, thickness_mm))


#: stack.column_shell's reason when one face cannot take the wall
_TIGHT_FACE = re.compile(r"\bFace\d+ \((?:each )?a [^)]*\) (?:is tighter|cannot be offset)")


def _tight_part(text: str) -> str:
    """BUG-3664: the tight-face reason from its first face on (it may name several, and say "does not help: ...")."""
    found = re.search(r"\bFace\d+(?:, Face\d+)*(?: and Face\d+)? \((?:each )?a ", text)
    return text[found.start():] if found else text.split(": ", 1)[-1]


def direct_shell(ctx: HandlerContext) -> None:
    """DIRECT.SHELL (7.6).

    Part::Thickness when OCCT's thickness handles the body; IA-A-08: on a
    filleted body it can return an invalid or untouched solid, so an inward
    shell then becomes a stack node with a sturdier offset-and-cut method.
    """
    from ..cad import features  # noqa: PLC0415

    params = ctx.command.params
    base = _object(ctx, str(_require(ctx, "base")))
    faces = [int(i) for i in params.get("faces") or ()]
    thickness = to_mm(_require(ctx, "thickness"))
    if faces and set(faces) >= set(range(1, len(base.Shape.Faces) + 1)):
        raise GeometryError("DIRECT.SHELL: removing every face leaves no wall to shell")
    features.refuse_crossing(base, "DIRECT.SHELL")  # BUG-3666 (R116): at once, before any offset is tried
    if (faces and params.get("inward", True) and not params.get("face_thickness")
            and all(1 <= i <= len(base.Shape.Faces) for i in faces)
            and not _thickness_ok(base.Shape, faces, thickness)):
        def stack_shell():
            _push(ctx, base, stack.KIND_SHELL, [f"Face{i}" for i in faces], abs(thickness), "Shell")

        put_off = False
        try:
            with stack.column_put_off():
                stack_shell()
            return
        except GeometryError as exc:
            put_off = isinstance(exc.__cause__, stack.ShellPutOffError)
            # W7-X35: the offset-and-cut needs the whole body offset, which OCCT refuses on the Porsche body
            # (ISSUE-35); CAD.SHELL's open-shell fallback hollows it. _push left no node behind.
            stacked = str(exc)
            if "separate pieces" in stacked:  # BUG-3906: a sound wall the opening cuts apart; no method joins it
                raise
        doc = _doc(ctx) if put_off else None
        before = {o.Name for o in doc.Objects} if put_off else ()
        try:
            features.shell(ctx)
        except GeometryError as exc:
            if put_off:  # BUG-5044: nothing else hollowed the body, so now the wall that takes minutes a face
                for obj in reversed([o for o in doc.Objects if o.Name not in before]):
                    doc.removeObject(obj.Name)
                try:
                    stack_shell()
                    return
                except GeometryError as last:
                    stacked = str(last)
                    if "separate pieces" in stacked:
                        raise
            # BUG-3906: the face-by-face wall names the face that cannot take the thickness; that is the reason
            lead = (f"DIRECT.SHELL: {base.Label} could not be hollowed at {abs(thickness):g} mm: "
                    f"{_tight_part(stacked)}." if _TIGHT_FACE.search(stacked) else f"{exc} The offset-and-cut shell failed too: {stacked}")
            if features.stopped_at_budget(exc) and _TIGHT_FACE.search(stacked):
                from ..cad.occt_threads import KERNEL_DEADLINE_S  # noqa: PLC0415

                # BUG-4392: the faces are the cause, and the other method ran out of time trying: say both
                lead += (f" The thickness method was stopped too: it did not finish within its "
                         f"{KERNEL_DEADLINE_S:g} s time budget.")
            raise GeometryError(lead,
                                diagnostics=[*getattr(exc, "diagnostics", ()),
                                             {"kind": "shell_failed", "object": base.Name, "tried": [stacked]}]
                                ) from exc
        return
    features.shell(ctx)


def replace_face_nurbs(ctx: HandlerContext) -> None:
    """DIRECT.REPLACE_FACE.NURBS (7.6, 6.5; SM-28, ADR-RG7-001).

    ADR-RG7-001 closed RG7 by certifying a limited class: every run computes a
    certified upper bound on the face's deviation and refuses outside the
    classes the bound covers. The row is `post_v1` with
    `automation_safety=review_required`, so agent results are flagged. The
    geometry, the bound and the refusals live in `nurbs`; this is only the
    binding, kept here so the direct-edit handler table remains the one place
    that says what this workspace can be asked to do.
    """
    from .nurbs import replace_face_nurbs as run  # noqa: PLC0415

    run(ctx)


def fill_loop_patch(ctx: HandlerContext) -> None:
    """DIRECT.FILL.LOOP_PATCH (7.4): patch a closed edge loop."""
    from ..cad import features  # noqa: PLC0415

    params = dict(ctx.command.params)
    if "boundary" not in params and "base" in params:
        params["boundary"] = params["base"]
    object.__setattr__(ctx.command, "params", params)
    features.surface_fill(ctx)


HANDLERS = {
    "DIRECT.SELECT": select,
    "DIRECT.SELECT.RULE": select_rule,
    "DIRECT.PULL.PLANAR": pull_planar,
    "DIRECT.PULL.UP_TO": pull_up_to,
    "DIRECT.PULL.CYLINDRICAL": pull_cylindrical,
    "DIRECT.PULL.SKETCH_REGION": pull_sketch_region,
    "DIRECT.PULL.CONICAL": pull_conical,
    "DIRECT.PULL.REVOLVE": pull_revolve,
    "DIRECT.PULL.SWEEP": pull_sweep,
    "DIRECT.SECTION_EDIT": section_edit,
    "DIRECT.MOVE.FACE": move_face,
    "DIRECT.MOVE.BODY": move_body,
    "DIRECT.MOVE.COMPONENT": move_body,
    "DIRECT.OFFSET.FACE": offset_face,
    "DIRECT.FILL.HOLE": fill_hole,
    "DIRECT.FILL.FACE_SET": fill_face_set,
    "DIRECT.FILL.ROUND": fill_round,
    "DIRECT.STACK.SUPPRESS": suppress,
    "DIRECT.STACK.REORDER": stack_reorder,
    "DIRECT.SPLIT.BODY": split_body,
    "DIRECT.SPLIT.FACE": split_face,
    "DIRECT.IMPRINT": imprint,
    "DIRECT.REPLACE_FACE.ANALYTIC": replace_face,
    "DIRECT.REPLACE_FACE.NURBS": replace_face_nurbs,
    "DIRECT.PULL.EDGE_ROUND": pull_edge_round,
    "DIRECT.SHELL": direct_shell,
    "DIRECT.FILL.LOOP_PATCH": fill_loop_patch,
    "DIRECT.COMBINE.MERGE": _delegate("fuse"),
    "DIRECT.COMBINE.SUBTRACT": _delegate("cut"),
    "DIRECT.COMBINE.INTERSECT": _delegate("common"),
}

#: Research-class handlers, deliberately NOT in `HANDLERS`: a research
#: prototype must not be invocable by any script or agent that can reach the
#: Facade (3.10, 27). Empty since ADR-RG7-001 promoted
#: DIRECT.REPLACE_FACE.NURBS; kept so a future research prototype has the same
#: opt-in path, via `register_research()`.
RESEARCH_HANDLERS: dict = {}


def register_research(facade) -> None:
    """Register research-class handlers on a facade. Not for production use.

    Callers are research harnesses producing gate evidence. Anything that
    treats this as ordinary registration has promoted a capability the
    governance has not.
    """
    for operation, handler in RESEARCH_HANDLERS.items():
        facade.register(operation, handler)


def register_all(facade: Facade) -> list[str]:
    from ..cad.assembly_configs import guard  # noqa: PLC0415 - F-7-5: a component is moved from its assembled place

    for operation_id, handler in guard(HANDLERS).items():
        facade.register(operation_id, handler)
    return sorted(HANDLERS)
