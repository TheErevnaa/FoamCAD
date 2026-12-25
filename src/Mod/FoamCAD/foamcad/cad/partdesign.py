# SPDX-License-Identifier: LGPL-2.1-or-later
"""PartDesign Body path for pad, pocket, revolve and groove (ADR-IA-001, IA-A-04).

A feature built here lives in a `PartDesign::Body`, so it gets the end
conditions a stand-alone `Part::Extrusion` cannot express (through all, up to
face, two sides, symmetric) and merges with the body's earlier features through
the body's tip instead of a chained boolean.

The Body path is taken when the request asks for it -- `body=`, a non-dimension
`end_condition`, a second length, `up_to_face`, `groove=True` -- or when the
profile or base is already in a Body. CAD.PAD, CAD.POCKET and CAD.HOLE also take
it when `body` is left out, as their GUI tools do (owner decision 2026-11-20,
BUG-3023 / BUG-2836; `body_by_default`, `hole_body_by_default`); `body=False`
keeps the legacy `Part::` result. Revolve and groove keep the legacy path unless
asked.

A Part solid used as the base is adopted as the Body's `BaseFeature`. The Body
takes the solid's placement, because the adopted copy (`PartDesign::FeatureBase`)
drops it; a sketch attached to a face of that solid is re-attached to the same
face of the adopted copy.
"""

from __future__ import annotations

import re

from ..facade.envelope import EntityRef
from .containers import take_out
from .handlers import GeometryError, HandlerContext, _doc, _object, _record, _recompute
from .units import to_deg, to_mm

_DIMENSION = frozenset({"dimension", "length", "blind", "angle"})

# end_condition -> PartDesign Type, per feature kind. Pad and Revolution have
# no "ThroughAll"; Pocket and Groove have no "UpToLast". Each maps to the
# nearest equivalent the kernel offers.
_TYPES = {
    "pad": {"through_all": "UpToLast", "up_to_last": "UpToLast", "up_to_first": "UpToFirst",
            "up_to_next": "UpToFirst", "up_to_face": "UpToFace", "two_sides": "TwoLengths",
            "up_to_vertex": "UpToFace", "up_to_body": "Length"},
    "pocket": {"through_all": "ThroughAll", "up_to_last": "ThroughAll", "up_to_first": "UpToFirst",
               "up_to_next": "UpToFirst", "up_to_face": "UpToFace", "two_sides": "TwoLengths",
               "up_to_vertex": "UpToFace", "up_to_body": "Length"},
    "revolution": {"through_all": "UpToLast", "up_to_last": "UpToLast", "up_to_first": "UpToFirst",
                   "up_to_next": "UpToFirst", "up_to_face": "UpToFace", "two_sides": "TwoAngles"},
    "groove": {"through_all": "ThroughAll", "up_to_last": "ThroughAll", "up_to_first": "UpToFirst",
               "up_to_next": "UpToFirst", "up_to_face": "UpToFace", "two_sides": "TwoAngles"},
}
_SECOND = {"pad": "length2", "pocket": "depth2", "revolution": "angle2", "groove": "angle2"}


def _end_condition(params) -> str:
    return str(params.get("end_condition") or "dimension").strip().lower().replace("-", "_")


def _body_of(obj):
    """The PartDesign Body holding `obj`, or `obj` itself if it is one."""
    if obj is None or not hasattr(obj, "TypeId"):
        return None
    if obj.TypeId == "PartDesign::Body":
        return obj
    parent = obj.getParentGeoFeatureGroup()
    if parent is not None and parent.TypeId == "PartDesign::Body":
        return parent
    # A solid already adopted as a Body's BaseFeature is that Body's part.
    return next((o for o in obj.InList
                 if o.TypeId == "PartDesign::Body" and o.BaseFeature == obj), None)


def wanted(ctx: HandlerContext, *, profile=None, base=None, direction_ok: bool = False) -> bool:
    """Whether this request takes the Body path (see the module docstring).

    `direction_ok`: the caller builds a stand-alone Part feature that honours `direction` itself (CAD.PAD,
    BUG-2289), so `direction` alone does not ask for a Body.
    """
    params = ctx.command.params
    if params.get("body") or params.get("groove") or params.get("up_to_face"):
        return True
    if any(params.get(key) is not None for key in ("length2", "depth2", "angle2")):
        return True
    # FT-1: thin walls, up-to-vertex/body limits, a per-side taper, a limit offset,
    # a separate-Body result and a pocket scope only exist on the Body path.
    if params.get("profile_faces"):
        return True
    if (params.get("thin") or params.get("up_to_vertex") or params.get("up_to_body")
            or params.get("scope") or params.get("merge") is False
            or params.get("taper2") is not None or params.get("up_to_offset") is not None
            or params.get("start_offset") is not None or params.get("project_axis")
            or (params.get("direction") is not None and not direction_ok)):
        return True
    if _end_condition(params) not in _DIMENSION | {"symmetric", "mid_plane"}:
        return True
    return _body_of(profile) is not None or _body_of(base) is not None


def body_by_default(ctx: HandlerContext, profile) -> bool:
    """BUG-3023 / BUG-2836 (owner, 2026-11-20): a CAD.PAD or CAD.POCKET that leaves `body` out goes into a Body,
    as the Pad and Pocket tools send ``body=True``. ``body=False`` keeps the legacy Part result, and so does a
    profile a Body cannot take (a solid, which `check_profile` refuses on the Body path)."""
    if ctx.command.params.get("body") is not None:
        return False
    try:
        check_profile(ctx, profile)
    except GeometryError:
        return False
    return True


def stand_alone_drops(ctx: HandlerContext, kind: str) -> bool:
    """BUG-2827: whether the request asks for an option the stand-alone Part feature of `kind` ("pocket" or
    "revolution") cannot express, so it must take the Body path instead of being dropped: both sides
    (`symmetric`, end_condition symmetric / mid_plane), a Pocket's `taper`, a Revolve's `reversed`."""
    params = ctx.command.params
    if params.get("symmetric") or _end_condition(params) in ("symmetric", "mid_plane"):
        return True
    if kind == "pocket":
        taper = params.get("taper")
        return taper is not None and abs(to_deg(taper)) > 1e-12
    return bool(params.get("reversed"))


def body_for(ctx: HandlerContext, *, profile, base=None):
    """The Body the feature goes into, creating it (and adopting `base`) if needed."""
    doc = _doc(ctx)
    named = ctx.command.params.get("body")
    if isinstance(named, str):
        body = _object(ctx, named)
        if body.TypeId != "PartDesign::Body":
            raise GeometryError(f"{ctx.command.command_id}: {named} is a {body.TypeId}, not a PartDesign Body")
        return body
    for candidate in (profile, base):
        body = _body_of(candidate)
        if body is not None:
            return body
    body = _attached_body(profile) if base is None else None
    if body is not None:
        return body
    if base is None:
        base = _attached_solid(profile)
        if base is not None and base.isDerivedFrom("App::Link"):
            from .linked_edit import refuse_replaced  # noqa: PLC0415

            refuse_replaced(ctx, base)  # F-24-8: the face of a component; its part does not get the feature

    # BUG-2487: the Body goes where its solid (else its sketch) sits -- into that App::Part, as a stock
    # PartDesign Body made in an active Part does -- so the feature stays in the user's container.
    held = base if base is not None else profile
    outer = held.getParentGeoFeatureGroup() if held is not None else None
    if outer is not None and not outer.isDerivedFrom("App::Part"):
        raise GeometryError(
            f"{ctx.command.command_id}: {held.Label} is inside {outer.Label} ({outer.TypeId}); a new Body can "
            f"only be made at the top level or in a Part, so move {held.Label} out of {outer.Label} first"
        )
    body = doc.addObject("PartDesign::Body", "Body")
    if outer is not None:
        outer.addObject(body)
        ctx.modified.append(EntityRef("object", outer.Name))
    if base is not None:
        body.BaseFeature = base
        # The adopted copy drops the solid's placement; the Body carries it.
        body.Placement = base.Placement
        base.Visibility = False
        # BUG-3839: the Body now stands for the adopted solid, so an assembly link to the solid in another file
        # follows it to the Body (linked_edit.current_body) instead of keeping the shape without the new feature.
        from ..facade.result_names import _remember  # noqa: PLC0415

        _remember(base, base.Label, [body.Name])
        ctx.modified.append(EntityRef("object", base.Name))
    doc.recompute()
    return body


def body_frame(profile, base=None):
    """BUG-2480: the world Placement of the Body `body_for` would build in, creating nothing: the Body holding
    `profile` or `base`, else a new Body in the container of the solid it adopts (carrying that solid's placement)
    or of the profile (BUG-2487: an App::Part), else the origin."""
    from .handlers import _foamcad  # noqa: PLC0415

    for candidate in (profile, base):
        body = _body_of(candidate)
        if body is not None:
            return body.getGlobalPlacement()
    body = _attached_body(profile) if base is None else None
    if body is not None:
        return body.getGlobalPlacement()
    adopted = base if base is not None else _attached_solid(profile)
    held = adopted if adopted is not None else profile
    outer = container_frame(held) if held is not None else _foamcad().Placement()
    return outer.multiply(adopted.Placement) if adopted is not None else outer


def container_frame(obj):
    """BUG-2487 item 3: the world Placement of the frame `obj.Shape` is in -- the placements of the containers
    above `obj` (a Body, an App::Part), without its own. The identity for a top-level object."""
    if not hasattr(obj, "getGlobalPlacement"):
        # BUG-3686/3687: an assembly component (an App::Link) is no GeoFeature. Its shape (with its own
        # placement) is in the frame of the group holding it.
        import FoamApp  # noqa: PLC0415

        parent = obj.getParentGeoFeatureGroup()
        return parent.getGlobalPlacement() if parent is not None else FoamApp.Placement()
    own = getattr(obj, "Placement", None)
    placement = obj.getGlobalPlacement()
    return placement.multiply(own.inverse()) if own is not None else placement


def shared_frame(objects):
    """BUG-2487 item 3: the frame a facade op reads its point and direction parameters in, for an op on `objects`
    (it reads them against their Shapes): their one `container_frame`; the identity for none (a new top-level
    result, as a Helix); None when they sit in different frames (the op has no single frame)."""
    import FoamApp  # noqa: PLC0415

    frames = [container_frame(obj) for obj in objects]
    if not frames:
        return FoamApp.Placement()
    first = frames[0]
    return first if all(frame.isSame(first, 1e-9) for frame in frames[1:]) else None


def into_body_frame(profile, base, point, direction=None):
    """BUG-2485: a world point and direction (x, y, z tuples, either None) in the `body_frame` coordinates
    CAD.REVOLVE's `axis_base` and direction are read in: what a view pick fills the Revolve form with."""
    return into_frame(body_frame(profile, base), point, direction)


def into_frame(frame, point, direction=None):
    """A world point and direction (x, y, z tuples, either None) in the coordinates of `frame` (a world
    Placement): `frame` inverted applied to the point, its rotation inverted to the direction."""
    import FoamApp  # noqa: PLC0415

    inverse = frame.inverse()
    local = inverse.multVec(FoamApp.Vector(*point)) if point is not None else None
    turned = inverse.Rotation.multVec(FoamApp.Vector(*direction)) if direction is not None else None
    return (tuple(float(c) for c in local) if local is not None else None,
            tuple(float(c) for c in turned) if turned is not None else None)


#: BUG-2491: the frame an op on several targets reads its point and direction numbers in -- each target's
#: Shape frame (`container_frame`, the default every recorded workflow was written in), or the world.
FRAMES = ("target", "world")


def frame_option(params, op: str) -> bool:
    """BUG-2491: whether `params` asks for ``frame="world"``; an absent key is "target"."""
    value = params.get("frame", "target")
    text = str(value).strip().lower() if isinstance(value, str) else None
    if text not in FRAMES:
        raise GeometryError(f"{op}: frame must be one of {', '.join(FRAMES)}; got {value!r}")
    return text == "world"


def _moved(placement, shape):
    out = shape.copy()
    if not placement.isIdentity():
        out.transformShape(placement.toMatrix(), True)
    return out


def to_world(obj, shape):
    """BUG-2491: a copy of `shape`, given in `obj`'s Shape frame (`container_frame`), in world coordinates.

    An op with ``frame="world"`` takes every target's shape here, so one set of world numbers means the same
    place for each target and their pieces combine in one frame (each op builds one result from all of them)."""
    return _moved(container_frame(obj), shape)


def world_shape(obj):
    """`obj.Shape` where the model shows it: with the placements of the containers above `obj` (a Body, an App::Part,
    an assembly). The Shape itself, not a copy, when they move nothing: treat it as read only."""
    if not hasattr(obj, "getParentGeoFeatureGroup"):
        return obj.Shape    # no document object (a snapshot of one): it stands in nothing
    import FoamApp  # noqa: PLC0415

    shape, frame = obj.Shape, container_frame(obj)
    if shape.isNull() or frame.isSame(FoamApp.Placement(), 1e-9):
        return shape
    return to_world(obj, shape)


def from_world(obj, shape):
    """BUG-2491: a copy of the world `shape` in the frame `obj.Shape` is in (the containers above `obj`): what a
    ``frame="world"`` result sets as its Shape, so it shows where it was built wherever the result is held."""
    return _moved(container_frame(obj).inverse(), shape)


def member_frames(document):
    """The frames of the pair checks (`semantic.pair_checks.side_signatures`, `validate_publication`): object name
    -> None when no container moves it, else (point, direction), the two maps of its signatures into the world.

    `document_signatures` describes a face in the frame of its object; two sides in two Parts compare in the
    world only. None without a document (nothing says where a body stands).

    `.live(key)` is the signature that the face "Document#Object.FaceN" has now, None when there is no such face."""
    if not hasattr(document, "getObject"):
        return None
    known: dict = {}
    faces: list = []

    def live(key):
        if not faces:
            from ..facade.dispatch import document_signatures  # noqa: PLC0415 - it imports this module

            faces.append(document_signatures(document) or {})
        return faces[0].get(f"{document.Name}#{key.split('#', 1)[-1]}")

    def frame(name):
        if name not in known:
            obj = document.getObject(name)
            if not hasattr(obj, "getParentGeoFeatureGroup"):
                return None
            import FoamApp  # noqa: PLC0415

            placement = container_frame(obj)
            known[name] = None if placement.isSame(FoamApp.Placement(), 1e-9) else (
                lambda p: tuple(placement.multVec(FoamApp.Vector(*p))),
                lambda d: tuple(placement.Rotation.multVec(FoamApp.Vector(*d))))
        return known[name]

    frame.live = live
    return frame


def result_from_world(obj, shape):
    """`from_world` for the result a feature builds of its inputs: when `obj` left the part its inputs are in
    (`containers.move_to`), in the coordinates of that part, which the Placement of `obj` takes to where it stands."""
    frame = container_frame(obj)
    if hasattr(obj, "InputsShift"):
        frame = frame.multiply(obj.InputsShift)
    return _moved(frame.inverse(), shape)


def stand_beside(ctx: HandlerContext, obj, base) -> None:
    """F-21-1: a plain shape made out of `base.Shape` (a split body's piece) links nothing, so `join_container`
    cannot tell where it belongs: it goes beside `base`, a feature's beside its Body, where the Body stands."""
    outer = base.getParentGeoFeatureGroup()
    if outer is not None and outer.isDerivedFrom("PartDesign::Body"):
        obj.Placement = outer.Placement.multiply(obj.Placement)
        outer = outer.getParentGeoFeatureGroup()
    if outer is not None:
        outer.Group = outer.Group + [obj]  # not addObject: see join_container
        ctx.modified.append(EntityRef("object", outer.Name))


def join_container(ctx: HandlerContext, obj) -> None:
    """BUG-2487: a new top-level result built only from objects in one App::Part goes into that Part.

    A Part feature's shape is in its inputs' frame (the Part's local one), so outside the Part it sits
    displaced by the Part's placement and its links leave their scope. Inside it, it is where the sketch is.
    Results with any top-level or Body-held input are left where they are."""
    if (obj.getParentGeoFeatureGroup() is not None or obj.isDerivedFrom("App::Part")
            or not obj.isDerivedFrom("App::GeoFeature")):
        return
    # PLAN-037: a result built from linked copies alone goes where they stand (their assembly), as above
    inputs = ([o for o in obj.OutList if o.isDerivedFrom("App::GeoFeature")]
              or [o for o in obj.OutList if o.isDerivedFrom("App::Link")])
    parents = {o.getParentGeoFeatureGroup() for o in inputs}
    if len(parents) != 1:
        return
    (outer,) = parents
    if outer is None or not outer.isDerivedFrom("App::Part"):
        return
    # BUG-2491: not `outer.addObject`: a GeoFeatureGroup adds every object linked to obj's inputs as well (its
    # coordinate-system link closure), so an earlier result on targets in Asm AND at the top level -- and its
    # top-level targets -- would be pulled into the Part and jump by the Part's placement.
    outer.Group = outer.Group + [obj]
    ctx.modified.append(EntityRef("object", outer.Name))


def _containers(obj) -> list:
    """The App::Parts, assemblies and Bodies above `obj`, the nearest one first."""
    found = []
    while (obj := obj.getParentGeoFeatureGroup()) is not None:
        found.append(obj)
    return found


def _seen_from(obj, home, sub: str = ""):
    """`obj` (its `sub`) as a binder in `home` must name it: from the outermost container that does not hold `home` as
    well, down to it. Named directly, the places of the containers between are left out."""
    around = [home, *_containers(home)] if home is not None else []
    if obj.isDerivedFrom("App::DatumElement"):  # an axis or plane of an origin is named through the origin
        origin = [o for o in obj.InList if obj in getattr(o, "OriginFeatures", ())]
    else:
        origin = []
    path = [obj, *origin, *(c for c in _containers(obj) if c not in around)]
    top = path.pop()
    return top, ("".join(o.Name + "." for o in reversed(path)) + sub,)


def bind_operand(ctx: HandlerContext, obj, home):
    """F-21-1: `obj` itself when `home` holds it, else a hidden SubShapeBinder in `home` (the container the result goes
    to: an App::Part, a Body, an assembly, or None for the top level) that shows `obj` where the model shows it and
    follows both containers. The caller links the returned object instead of `obj`.

    A feature reads a linked shape in its own container's frame, so an input held in another container would be used
    where that one's local numbers put it. The binder's faces, edges and vertices have the numbers of `obj`'s. It is
    an aid of the feature, no body of the model: `BoundInput` names what it shows (`hasattr` tells a binder)."""
    from .bound_inputs import all_stand_ins, mark, stand_in_class  # noqa: PLC0415

    if obj is home or obj.getParentGeoFeatureGroup() is home:
        return obj
    doc = _doc(ctx)
    own = stand_in_class(obj)
    kind = own.KIND if own else "PartDesign::SubShapeBinder"
    for binder in all_stand_ins(doc):
        if binder.BoundInput is obj and binder.getParentGeoFeatureGroup() is home and binder.TypeId == kind:
            return binder
    support = top, _names = _seen_from(obj, home)
    if home is not None and (top is home or home in top.OutListRecursive):
        raise GeometryError(
            f"{ctx.command.command_id}: {top.Label} already uses a body of {home.Label}, so {home.Label} cannot use "
            f"{obj.Label} from {top.Label} as well; move {obj.Label} into {home.Label} first, then run the command again")
    binder = doc.addObject("PartDesign::SubShapeBinder", obj.Name + "Here")
    mark(binder, obj)
    binder.MakeFace = binder.Fuse = binder.Refine = False  # as `obj` is: the same faces and edges, the same numbers
    if home is not None:
        home.Group = home.Group + [binder]  # not addObject: see join_container
    binder.Support = [support]
    binder.recompute()
    return own.make(binder, obj, home) if own else binder


def stand_in_body(ctx: HandlerContext, obj, sources) -> None:
    """BUG-4987: a result built outside a Body from curves held in it stands where the Body shows them.

    The curves' shapes are in the Body's frame, so the result takes the Body's Placement and its container.
    `sync_merge_frames` carries it when the Body moves. The link is hidden: a feature of the Body may use the
    result (a pad up to the surface), and a real link back to the Body would close a loop."""
    parents = {o.getParentGeoFeatureGroup() for o in sources}
    body = parents.pop() if len(parents) == 1 else None
    if body is None or body.TypeId != "PartDesign::Body":
        return
    obj.addProperty("App::PropertyLinkHidden", "BodyFrame", "FoamCAD", "Body the curves belong to")
    obj.addProperty("App::PropertyPlacement", "BodyPlacement", "FoamCAD", "Where that Body stood when last followed")
    obj.setEditorMode("BodyPlacement", 2)
    obj.BodyFrame, obj.BodyPlacement, obj.Placement = body, body.Placement, body.Placement
    outer = body.getParentGeoFeatureGroup()
    if outer is not None:
        outer.Group = outer.Group + [obj]  # not addObject: see join_container
        ctx.modified.append(EntityRef("object", outer.Name))


def _attached_solid(profile):
    """The solid a profile is sketched on, if it is a single Part solid."""
    support = list(getattr(profile, "AttachmentSupport", None) or [])
    if getattr(profile, "MapMode", "Deactivated") == "Deactivated" or len(support) != 1:
        return None
    obj = support[0][0]
    shape = getattr(obj, "Shape", None)
    if obj.TypeId.startswith("PartDesign::") or shape is None or not shape.Solids:
        return None
    return obj


def _attached_body(profile):
    """BUG-3616: the one PartDesign Body a profile is sketched on (a face of the Body or of one of its features)."""
    support = list(getattr(profile, "AttachmentSupport", None) or []) if profile is not None else []
    if getattr(profile, "MapMode", "Deactivated") == "Deactivated" or not support:
        return None
    bodies = [_body_of(obj) for obj, _subs in support]
    return bodies[0] if all(body is bodies[0] for body in bodies) else None


def adopt_profile(ctx: HandlerContext, body, profile) -> None:
    """Move `profile` into `body`, keeping it where it is in space."""
    if _body_of(profile) is body:
        return
    if _body_of(profile) is not None:
        raise GeometryError(
            f"{ctx.command.command_id}: {profile.Name} belongs to another Body; "
            f"a feature can only use a profile from its own Body"
        )
    support = list(getattr(profile, "AttachmentSupport", None) or [])
    attached = support and getattr(profile, "MapMode", "Deactivated") != "Deactivated"
    base = body.BaseFeature
    feature_base = next((o for o in body.Group if o.TypeId == "PartDesign::FeatureBase"), None)
    # BUG-2487: the sketch's placement relative to the Body, from the placements in their shared container
    # (exact, as before for top-level ones) or, across containers, from the world ones.
    same = profile.getParentGeoFeatureGroup() == body.getParentGeoFeatureGroup()
    relative = (body.Placement if same else body.getGlobalPlacement()).inverse().multiply(
        profile.Placement if same else profile.getGlobalPlacement())
    follows = False
    if attached and base is not None and feature_base is not None and all(o == base for o, _ in support):
        # Sketched on the adopted solid: the same faces exist on its copy.
        profile.AttachmentSupport = [(feature_base, subs) for _, subs in support]
    elif attached and body.Tip is not None and all(o is body or _body_of(o) is body for o, _ in support):
        # BUG-3616: sketched on this Body's own face; inside the Body it follows the same face of the tip (the Body
        # itself would make a loop: its shape is the feature the sketch drives)
        profile.AttachmentSupport = [(body.Tip if o is body else o, subs) for o, subs in support]
        follows = True
    elif attached:
        profile.MapMode = "Deactivated"
        profile.AttachmentSupport = []
        profile.Placement = relative
        ctx.warnings.append(
            f"{profile.Name} was attached outside {body.Name}; it is now fixed in place "
            f"inside the Body and no longer follows {support[0][0].Name}"
        )
    else:
        profile.Placement = relative
    outer = profile.getParentGeoFeatureGroup()
    if outer is not None:
        # BUG-2487: an object is in one GeoFeatureGroup only; the sketch leaves its App::Part for the Body
        # (which body_for put in that Part), its world placement already kept above.
        take_out(outer, profile)
    body.addObject(profile)
    if follows:
        # the face of the tip is in the Body's frame and may place the sketch's origin elsewhere on the face: the
        # offset keeps the sketch, and what is drawn on it, where it was
        from .handlers import _foamcad  # noqa: PLC0415

        profile.AttachmentOffset = _foamcad().Placement()
        profile.positionBySupport()
        profile.AttachmentOffset = profile.Placement.inverse().multiply(relative)
        profile.positionBySupport()
    ctx.modified.append(EntityRef("object", profile.Name))


def _enum(feature, prop: str, wanted: str) -> str:
    # The kernel spells some values with a marker prefix ("?TwoLengths").
    for value in feature.getEnumerationsOfProperty(prop):
        if value == wanted or value.endswith(wanted):
            return value
    raise GeometryError(f"{feature.TypeId} has no {prop} {wanted!r}")


def _link_sub(ctx: HandlerContext, ref, what: str, prefix: str):
    """Resolve "Obj.FaceN" / "Obj.EdgeN" (or a pair) into a LinkSub value."""
    if isinstance(ref, (list, tuple)) and len(ref) == 2:
        name, sub = str(ref[0]), str(ref[1])
    else:
        name, _, sub = str(ref).partition(".")
    obj = _object(ctx, name)
    if not sub.startswith(prefix) or not sub[len(prefix):].isdigit():
        raise GeometryError(f"{ctx.command.command_id}: {what} must be 'Object.{prefix}N', got {ref!r}")
    items = getattr(obj.Shape, prefix + "s")
    if not 1 <= int(sub[len(prefix):]) <= len(items):
        raise GeometryError(f"{ctx.command.command_id}: {obj.Name} has no {sub} ({len(items)} {prefix.lower()}s)")
    return obj, sub


def _side_taper(ctx, feature, end: str, params) -> None:
    """`taper2`: the second side's draft of a two-sided Pad/Pocket (FT-1)."""
    if params.get("taper2") is None:
        return
    if end != "two_sides" or "TaperAngle2" not in feature.PropertiesList:
        raise GeometryError(
            f"{ctx.command.command_id}: taper2 is the second side's draft; use end_condition='two_sides' "
            f"(or set taper for a single draft)"
        )
    feature.TaperAngle2 = to_deg(params["taper2"])


def apply_end_condition(ctx: HandlerContext, feature, kind: str, size_key: str, *,
                        limit=None, second_key: str | None = None,
                        reversed_override: bool | None = None) -> None:
    """Set Type, sizes, Midplane, Reversed and UpToFace from the request.

    `limit` is the resolved target of `up_to_vertex` / `up_to_body`
    (`solid_edit`): ("plane", datum) or ("length", mm).
    """
    params = ctx.command.params
    angular = kind in ("revolution", "groove")
    convert = to_deg if angular else to_mm
    first, second = ("Angle", "Angle2") if angular else ("Length", "Length2")
    second_key = second_key or _SECOND[kind]
    end = _end_condition(params)
    offset = params.get("up_to_offset")

    # Pad and Pocket (upstream 1.1) spell two sides / symmetric as SideType;
    # their "?TwoLengths" Type and Midplane are deprecated.
    sides = "SideType" in feature.PropertiesList
    symmetric = end in ("symmetric", "mid_plane") or bool(params.get("symmetric", False))
    if end in _DIMENSION or end in ("symmetric", "mid_plane") or (sides and end == "two_sides"):
        feature.Type = _enum(feature, "Type", "Angle" if angular else "Length")
    elif end in ("up_to_vertex", "up_to_body"):
        if limit is None:
            raise GeometryError(f"{ctx.command.command_id}: {end} could not be resolved")
        if limit[0] == "plane":
            feature.Type = _enum(feature, "Type", "UpToFace")
            feature.UpToFace = (limit[1], [""])
            if offset is not None:
                feature.Offset = to_mm(offset)
        else:
            length = limit[1] + (to_mm(offset) if offset is not None else 0.0)
            if length <= 0:
                raise GeometryError(f"{ctx.command.command_id}: up_to_offset {to_mm(offset):g} mm cancels the "
                                    f"whole {limit[1]:g} mm to the body")
            feature.Type = _enum(feature, "Type", "Length")
            feature.Length = length
        offset = None
    elif end in _TYPES[kind]:
        feature.Type = _enum(feature, "Type", _TYPES[kind][end])
    else:
        raise GeometryError(
            f"{ctx.command.command_id}: unknown end_condition {end!r}; supported: "
            f"dimension, through_all, up_to_first, up_to_last, up_to_face, up_to_vertex, up_to_body, "
            f"symmetric, two_sides"
        )
    if end not in ("up_to_vertex", "up_to_body") and params.get(size_key) is not None:
        setattr(feature, first, convert(params[size_key]))
    if end == "two_sides":
        if params.get(second_key) is None:
            raise GeometryError(f"{ctx.command.command_id}: two_sides needs {second_key}=")
        setattr(feature, second, convert(params[second_key]))
    if end == "up_to_face":
        if not params.get("up_to_face"):
            raise GeometryError(f"{ctx.command.command_id}: up_to_face needs up_to_face='Object.FaceN'")
        feature.UpToFace = into_body(ctx, _body_of(feature),
                                     _link_sub(ctx, params["up_to_face"], "up_to_face", "Face"))
    if offset is not None:
        if end not in ("up_to_face", "up_to_first", "up_to_next"):
            raise GeometryError(
                f"{ctx.command.command_id}: up_to_offset moves an up-to limit; use end_condition "
                f"up_to_face, up_to_vertex or up_to_body"
            )
        feature.Offset = to_mm(offset)
    _side_taper(ctx, feature, end, params)
    if sides and kind == "pad" and symmetric and end in ("through_all", "up_to_last"):
        # FT-1 (D4): Through All both ways runs to the last face on each side. A Symmetric pad
        # mirrors one length, which stops short when the profile is not centred in the body.
        feature.SideType = "Two sides"
        feature.Type2 = _enum(feature, "Type2", "UpToLast")
    elif sides:
        feature.SideType = "Two sides" if end == "two_sides" else "Symmetric" if symmetric else "One side"
    else:
        feature.Midplane = symmetric
    flip = reversed_override if reversed_override is not None else params.get("reversed")
    if flip is not None:
        feature.Reversed = bool(flip)


#: A revolve's sketch axes (the spec's enum reads this table).
SKETCH_AXES = ("V_Axis", "H_Axis", "auto")


def construction_lines(sketch) -> list:
    """Indices (among construction lines, the sketch's AxisN numbering) of a sketch's construction lines."""
    count = 0
    found = []
    if not hasattr(sketch, "getConstruction"):
        return found
    for index in range(sketch.GeometryCount):
        if sketch.getConstruction(index) and type(sketch.Geometry[index]).__name__ == "LineSegment":
            found.append(count)
            count += 1
    return found


def sketch_axis_words(profile, reference) -> str:
    """BUG-3778/3979: the sketch line a revolve's ``(object, [sub])`` axis *reference* names, in words, when the
    line is the profile sketch's own (auto, V_Axis, H_Axis, AxisN); "" for any other axis (the Body's X/Y/Z, a
    picked edge, a direction), which the user named."""
    try:
        obj, subs = reference
    except (TypeError, ValueError):
        return ""
    if obj is not profile or not subs:
        return ""
    sub = str(subs[0])
    label = getattr(profile, "Label", "") or getattr(profile, "Name", "the sketch")
    if sub == "V_Axis":
        return f"the vertical axis of {label} (V_Axis)"
    if sub == "H_Axis":
        return f"the horizontal axis of {label} (H_Axis)"
    if re.fullmatch(r"Axis\d+", sub):
        nth = int(sub[4:]) + 1
        return f"construction line {nth} of {label} ({sub})"
    return ""


def revolve_axis(ctx: HandlerContext, body, profile):
    """X/Y/Z (the Body's origin axes), V_Axis/H_Axis (the sketch's), AxisN (its Nth construction
    line), "auto" (its first construction line, else V_Axis), or "Obj.EdgeN".

    BUG-2480: a direction [x, y, z], or X/Y/Z with an `axis_base` point, is a datum line `<name>Axis` in the Body
    through that point (in the Body's coordinates, like its origin axes); its Placement carries the point.
    BUG-2485: an edge of an object outside the Body is bound into it (`<name>AxisBinder`), so the axis is that
    edge where it is in the world.
    """
    raw = ctx.command.params.get("axis") or "Z"
    if isinstance(raw, (list, tuple)) or ctx.command.params.get("axis_base") is not None:
        from .handlers import _foamcad, revolve_axis_base, revolve_direction  # noqa: PLC0415

        FoamApp = _foamcad()
        direction = revolve_direction(raw)
        point = revolve_axis_base(ctx.command.params.get("axis_base")) or FoamApp.Vector()
        line = _doc(ctx).addObject("PartDesign::Line", str(ctx.command.params.get("name") or "Revolution") + "Axis")
        body.addObject(line)
        line.MapMode = "Deactivated"
        line.Placement = FoamApp.Placement(point, FoamApp.Rotation(FoamApp.Vector(0, 0, 1), direction))
        line.Visibility = False
        _mark_axis_helper(line)
        return line, [""]
    axis = str(raw)  # an explicit None is the default axis
    if axis.upper() in ("X", "Y", "Z"):
        role = axis.upper() + "_Axis"
        for feature in body.Origin.OriginFeatures:
            if getattr(feature, "Role", feature.Label) == role:
                return feature, [""]
        raise GeometryError(f"{body.Name} has no {role} origin axis")
    if axis.lower() == "auto":
        # FT-2 (D4): the profile's own centreline -- its first construction line -- else its V_Axis.
        lines = construction_lines(profile)
        return profile, [f"Axis{lines[0]}" if lines else "V_Axis"]
    if axis in SKETCH_AXES:
        return profile, [axis]
    if re.fullmatch(r"Axis\d+", axis):
        count = len(construction_lines(profile))
        if int(axis[4:]) >= count:
            raise GeometryError(
                f"{ctx.command.command_id}: {profile.Name} has {count} construction line(s); "
                f"{axis} does not exist (Axis0 is the first one drawn)")
        return profile, [axis]
    obj, sub = _link_sub(ctx, axis, "axis", "Edge")
    if obj is not body and _body_of(obj) is not body:
        # BUG-2485: PartDesign reads an edge from outside the Body in the Body's coordinates (and warns that the
        # link goes out of the allowed scope), so a moved or turned Body revolved about the wrong line. A hidden
        # sub-shape binder in the Body carries the edge into the Body's frame and follows it when it moves.
        return _axis_binder(_doc(ctx), body, str(ctx.command.params.get("name") or "Revolution"), obj, sub)
    return obj, [sub]


def into_body(ctx: HandlerContext, body, link):
    """F-21-1: `link` (object, subs) for a feature of `body`. PartDesign reads an object outside the Body in the
    Body's own coordinates; where the two differ, its stand-in in the Body is linked."""
    from .bound_inputs import part_of  # noqa: PLC0415

    obj, subs = link
    obj = getattr(obj, "BoundInput", None) or obj
    if obj is body or _body_of(obj) is body or not hasattr(obj, "Shape"):
        return obj, subs
    if part_of(obj) is part_of(body) and container_frame(obj).isSame(body.getGlobalPlacement(), 1e-9):
        return obj, subs
    return bind_operand(ctx, obj, body), subs


def _axis_binder(doc, body, name: str, obj, sub: str):
    """BUG-2485: the hidden `<name>AxisBinder` in `body` carrying `obj.sub` (an edge outside it) into its frame."""
    obj = getattr(obj, "BoundInput", None) or obj
    binder = doc.addObject("PartDesign::SubShapeBinder", name + "AxisBinder")
    body.addObject(binder)
    binder.Support = [_seen_from(obj, body, sub)]
    binder.Visibility = False
    _mark_axis_helper(binder)
    return binder, ["Edge1"]


def _mark_axis_helper(helper) -> None:
    """BUG-2487: tag a helper made for a revolve's axis alone. Its name follows the requested feature name, which
    the document may suffix (Revolution001), so the name alone cannot tie it to its feature."""
    helper.addProperty("App::PropertyBool", "FoamCADAxisHelper", "FoamCAD", "made for a revolve axis alone")
    helper.FoamCADAxisHelper = True
    helper.setPropertyStatus("FoamCADAxisHelper", "Hidden")


def axis_helpers(feature) -> list:
    """BUG-2487: the hidden objects a revolve or groove made for its axis alone -- its `<name>Axis` datum line
    (BUG-2480) or `<name>AxisBinder` (BUG-2485) -- when nothing else but the feature and its Body uses them."""
    if getattr(feature, "TypeId", "") not in ("PartDesign::Revolution", "PartDesign::Groove"):
        return []
    link = getattr(feature, "ReferenceAxis", None)
    helper = link[0] if link else None
    if (helper is None or helper.TypeId not in ("PartDesign::Line", "PartDesign::SubShapeBinder")
            or helper.Visibility
            or not (getattr(helper, "FoamCADAxisHelper", False) or helper.Name.startswith(feature.Name + "Axis"))):
        return []
    body = _body_of(feature)
    if any(user is not feature and user is not body for user in helper.InList):
        return []
    return [helper]


def retarget_axis(doc, feature, target, subs) -> str:
    """BUG-2487: point a Body revolve's or groove's ReferenceAxis at `target.subs` (CAD.FEATURE.EDIT re-pick).

    An edge outside the Body goes through the feature's axis binder (retargeted, or made); one inside it is
    linked directly. A helper the feature no longer uses is removed, so a re-pick never leaves two."""
    body = _body_of(feature)
    old = axis_helpers(feature)
    sub = str((list(subs) or [""])[0])
    if target is not body and _body_of(target) is not body and target.TypeId != "App::Line":
        binder = next((h for h in old if h.TypeId == "PartDesign::SubShapeBinder"), None)
        if binder is not None:
            binder.Support = [_seen_from(target, body, sub)]
            link = (binder, ["Edge1"])
        else:
            link = _axis_binder(doc, body, feature.Name, target, sub)
    else:
        link = (target, [sub])
    feature.ReferenceAxis = link
    for helper in old:
        if helper is not link[0]:
            body.removeObject(helper)
            doc.removeObject(helper.Name)
    return link[0].Name


def closed_loop_edges(profile):
    """BUG-3889: for a sketch whose shape holds closed loops and also open edges, the "EdgeN" names of the
    closed loops' edges and the count of the open ones; None for any other profile (nothing to leave out)."""
    if not str(getattr(profile, "TypeId", "")).startswith("Sketcher::"):
        return None
    shape = profile.Shape
    closed = [wire for wire in shape.Wires if wire.isClosed()]
    opened = [wire for wire in shape.Wires if not wire.isClosed()]
    if not closed or not opened:
        return None
    edges = shape.Edges
    names = [f"Edge{index + 1}" for wire in closed for edge in wire.Edges
             for index, candidate in enumerate(edges) if candidate.isSame(edge)]
    return names, sum(len(wire.Edges) for wire in opened)


def add_feature(ctx: HandlerContext, body, type_id: str, label: str, profile, kind: str, size_key: str,
                *, tool: bool = False):
    """Create, configure and recompute one PartDesign profile feature.

    `tool=True` builds a scoped pocket's cutter as a Pad (second size `depth2`, direction opposite
    the Pad's); `solid_edit.cut_scope` then subtracts it from the target Bodies.
    """
    from . import solid_edit  # noqa: PLC0415

    doc = _doc(ctx)
    params = ctx.command.params
    before = body.Shape.Volume if body.Shape.Solids else 0.0
    end = _end_condition(params)
    user_flip = bool(params.get("reversed", False))
    probe = "pocket" if tool else kind
    limit = None
    offset_mm = to_mm(params["start_offset"]) if params.get("start_offset") is not None else 0.0
    if params.get("thin") or abs(offset_mm) > 1e-12:
        # FT-1: a thin wall and/or a start-from offset is a derived profile; the limits below measure from it.
        profile = solid_edit.derived_profile(ctx, body, profile, params.get("name", label), probe, user_flip)
    direction = _custom_direction(ctx, profile, kind, end)
    if end == "up_to_vertex":
        if not params.get("up_to_vertex"):
            raise GeometryError(f"{ctx.command.command_id}: up_to_vertex needs up_to_vertex='Object.VertexN'")
        plane, length = solid_edit.vertex_limit(ctx, body, profile, probe, user_flip,
                                                params["up_to_vertex"], params.get("name", label))
        limit = ("plane", plane) if plane is not None else ("length", length)
    elif end == "up_to_body":
        if not params.get("up_to_body"):
            raise GeometryError(f"{ctx.command.command_id}: up_to_body needs up_to_body='Body name'")
        limit = ("length", solid_edit.body_limit(ctx, profile, probe, user_flip, params["up_to_body"]))
    feature = doc.addObject(type_id, params.get("name", label))
    body.addObject(feature)
    feature.Profile = profile
    loops = closed_loop_edges(profile)
    if loops is not None:
        # BUG-3889: open edges beside closed loops (a stray line, defining external geometry) made PartDesign refuse
        # the whole sketch ("Wire is not closed"); the feature takes the closed loops, as the region tools do
        feature.Profile = (profile, loops[0])
        ctx.warnings.append(f"{ctx.command.command_id}: {profile.Label} has {loops[1]} open edge(s) beside its "
                            f"closed loops; they are left out of {feature.Name}")
    apply_end_condition(ctx, feature, kind, size_key, limit=limit,
                        second_key="depth2" if tool else None,
                        reversed_override=(not user_flip) if tool else None)
    if end == "up_to_body" and not tool:
        solid_edit.tag_body_limit(feature, profile, _object(ctx, str(params["up_to_body"])),
                                  to_mm(params["up_to_offset"]) if params.get("up_to_offset") is not None else 0.0,
                                  probe, user_flip)
    if direction is not None:
        feature.UseCustomVector = True
        feature.Direction = body.getGlobalPlacement().Rotation.inverted().multVec(direction)
        feature.AlongSketchNormal = False
    if kind in ("revolution", "groove"):
        feature.ReferenceAxis = revolve_axis(ctx, body, profile)
        if ctx.command.params.get("project_axis"):  # PLAN-029 P29-175: the axis is projected onto the profile plane
            if "ProjectAxis" not in feature.PropertiesList:
                raise GeometryError(f"{ctx.command.command_id}: project_axis needs a build with the ProjectAxis "
                                    f"property of {type_id}")
            feature.ProjectAxis = True
        words = sketch_axis_words(profile, feature.ReferenceAxis)
        if words:  # BUG-3778/3979: an axis the tool chose (auto, or the sketch's own) is said, not left implied
            ctx.warnings.append(f"{ctx.command.command_id}: revolved about {words}")
    elif params.get("taper") is not None and "TaperAngle" in feature.PropertiesList:
        feature.TaperAngle = to_deg(params["taper"])
    _recompute(ctx, feature)

    after = body.Shape.Volume if body.Shape.Solids else 0.0
    adds = kind in ("pad", "revolution")
    if not body.Shape.Solids or (after <= before + 1e-9 if adds else after >= before - 1e-9):
        raise GeometryError(
            f"{ctx.command.command_id}: {feature.Name} {'added' if adds else 'removed'} no "
            f"material in {body.Name}. Check the profile is closed and, for a cut, that it "
            f"overlaps the body in the chosen direction."
        )
    if getattr(profile, "Visibility", False):
        # BUG-3283: the feature consumes its profile; hide it, as the stock PartDesign tools do
        from .handlers import hidden_sketch_note  # noqa: PLC0415

        note = hidden_sketch_note(profile)  # BUG-3776: and say where it went
        if note:
            ctx.warnings.append(note)
        profile.Visibility = False
        ctx.modified.append(EntityRef("object", profile.Name))
    from .region_surfaces import hide_region_surfaces  # noqa: PLC0415

    # BUG-4102: its region surface (Sketch_Surface) too, or it is drawn inside the solid
    ctx.modified.extend(EntityRef("object", name) for name in hide_region_surfaces(profile))
    _record(ctx, feature)
    return feature


def blend(ctx: HandlerContext, base, type_id: str, indices: list, size_mm: float, size2_mm: float) -> bool:
    """A constant fillet or equal / two-distance chamfer of a Body's edges as a PartDesign feature (FT-7).

    `base` is a Body, or a feature inside one. Returns False when `base` is not in a Body (the caller
    builds the Part feature instead). The new feature goes on the Body's tip, so later edits of the
    Body's earlier features flow through it; `base` must be that tip.
    """
    body = _body_of(base)
    if body is None:
        return False
    where = ctx.command.command_id
    params = ctx.command.params
    tip = body.Tip
    if tip is None or base not in (body, tip):
        raise GeometryError(
            f"{where}: {base.Name} is inside {body.Name} but is not its tip "
            f"({tip.Name if tip else 'empty'}); pick the edges on the Body, so edge numbers refer to its "
            f"current shape")
    doc = _doc(ctx)
    known = {o.Name for o in doc.Objects}
    before = body.Shape.Volume
    fillet = type_id == "PartDesign::Fillet"
    obj = doc.addObject(type_id, params.get("name", "Fillet" if fillet else "Chamfer"))
    body.addObject(obj)
    obj.Base = (tip, [f"Edge{i}" for i in indices])
    if fillet:
        obj.Radius = size_mm
    else:
        two = abs(size2_mm - size_mm) > 1e-12
        obj.ChamferType = "Two distances" if two else "Equal distance"
        obj.Size = size_mm
        if two:
            obj.Size2 = size2_mm
    try:
        _recompute(ctx, obj)
    except GeometryError as exc:
        raise GeometryError(f"{exc} Try a smaller {'radius' if fillet else 'distance'}, or select fewer edges.") from exc
    if abs(body.Shape.Volume - before) <= max(1e-9, before * 1e-12):
        raise GeometryError(f"{where}: {obj.Name} changed no material in {body.Name}")
    _record(ctx, obj)
    if body.Name in known:
        ctx.modified.append(EntityRef("object", body.Name))
    return True


def _custom_direction(ctx: HandlerContext, profile, kind: str, end: str):
    """The global direction a pad or pocket runs along when `direction` is given, else None (FT-1)."""
    params = ctx.command.params
    if params.get("direction") is None:
        return None
    where = ctx.command.command_id
    if kind in ("revolution", "groove"):
        raise GeometryError(f"{where}: direction belongs to Pad and Pocket; a revolve turns about axis")
    if end in ("up_to_vertex", "up_to_body"):
        raise GeometryError(
            f"{where}: direction cannot combine with end_condition {end!r}, which measures along the "
            "profile normal; use dimension, symmetric, two_sides, through_all or up_to_face"
        )
    from ..direct.pull_result import resolve_direction  # noqa: PLC0415

    try:
        vec = resolve_direction(_doc(ctx), params["direction"])
    except ValueError as exc:
        raise GeometryError(f"{where}: {exc}") from exc
    if vec is None:
        return None  # 'normal': the profile's own normal
    from . import solid_edit  # noqa: PLC0415

    normal = solid_edit.profile_normal(profile)  # BUG-2306: a polyline's plane is in its points
    if abs(vec.dot(normal)) < 1e-6:
        raise GeometryError(
            f"{where}: direction lies in the profile's plane, so the feature would have no thickness; "
            "pick a direction that leaves the plane"
        )
    return vec


def _new_body(ctx: HandlerContext, name: str = "Body"):
    body = _doc(ctx).addObject("PartDesign::Body", name)
    _doc(ctx).recompute()
    return body


def check_profile(ctx: HandlerContext, profile) -> None:
    """A Body feature's profile must be a sketch (or a 2D object / shape binder): say so, name the way out (BUG-276)."""
    if (profile.isDerivedFrom("Part::Part2DObject") or profile.TypeId in
            ("PartDesign::ShapeBinder", "PartDesign::SubShapeBinder")):
        return
    where = ctx.command.command_id
    solid = bool(getattr(getattr(profile, "Shape", None), "Solids", None))
    if not solid and getattr(getattr(profile, "Shape", None), "Faces", None):
        return  # a face/region object (CAD.SKETCH.REGION.SYNC, DIRECT.PULL.SKETCH_REGION) is a 2D profile
    way = ("To work on a face of that solid, draw a sketch on the face (CAD.SKETCH.CREATE with support= and "
           "support_face=) and pass the sketch as profile=; to push or pull the face itself use DIRECT.PULL.PLANAR."
           if solid else "Pass a sketch as profile= (CAD.SKETCH.CREATE).")
    raise GeometryError(
        f"{where}: profile {profile.Name!r} is a {profile.TypeId}, not a sketch, so it cannot go into a "
        f"PartDesign Body. {way}"
    )


def region_source(ctx: HandlerContext, profile):
    """The object whose Faces `profile_faces` names: a region surface, or a sketch's derived one (FT-1).

    A sketch's regions are the faces of its derived surface (CAD.SKETCH.REGION.SYNC, made after Draw),
    numbered the way the canvas picks them: pick `<Sketch>_Surface.FaceN` and pad that face.
    """
    if not profile.TypeId.startswith("Sketcher::"):
        return profile
    for candidate in _doc(ctx).Objects:
        if getattr(candidate, "SourceSketch", None) is not None and candidate.SourceSketch.Name == profile.Name                 and getattr(getattr(candidate, "Shape", None), "Faces", None):
            return candidate
    from .sketch_surface import auto_process_sketch  # noqa: PLC0415

    outcome = auto_process_sketch(_doc(ctx), profile.Name)
    if outcome is None or outcome["kind"] != "surface":
        raise GeometryError(f"{ctx.command.command_id}: {profile.Name} has no closed regions to pick from; "
                            f"close its loops (or finish the sketch) first")
    _record(ctx, outcome["object"])
    return outcome["object"]


def region_profile(ctx: HandlerContext, body, profile):
    """A Body-local shape binder on the picked region faces of `profile` (a region surface or sketch)."""
    picks = ctx.command.params["profile_faces"]
    if isinstance(picks, (str, int)):
        picks = [picks]
    source = region_source(ctx, profile)
    count = len(source.Shape.Faces)
    names = []
    for pick in picks:
        text = str(pick)
        index = int(text[4:] if text.startswith("Face") else text) if text.replace("Face", "").isdigit() else 0
        if not 1 <= index <= count:
            raise GeometryError(f"{ctx.command.command_id}: {source.Name} has {count} region(s); "
                                f"profile_faces {pick!r} is not one (1-based)")
        if source.Shape.Faces[index - 1].Area <= 1e-9:
            raise GeometryError(f"{ctx.command.command_id}: region {index} of {source.Name} has no area; "
                                f"pick a bounded region")
        names.append(f"Face{index}")
    binder = body.newObject("PartDesign::SubShapeBinder", f"{source.Name}Regions")
    binder.Support = [(source, tuple(names))]
    binder.Visibility = False
    ctx.modified.append(EntityRef("object", source.Name))
    _record(ctx, binder)
    return binder


def _body_profile(profile) -> bool:
    return (profile.isDerivedFrom("Part::Part2DObject")
            or profile.TypeId in ("PartDesign::ShapeBinder", "PartDesign::SubShapeBinder"))


def boundary_sketch(profile):
    """BUG-3799: the one sketch a planar surface (its ``Boundary`` links) was filled from, when the surface uses
    the whole sketch; None otherwise."""
    links = list(getattr(profile, "Boundary", None) or [])
    owners = {obj.Name: obj for obj, _subs in links}
    if len(owners) != 1:
        return None
    sketch = next(iter(owners.values()))
    if not sketch.isDerivedFrom("Part::Part2DObject"):
        return None
    subs = {sub for _obj, names in links for sub in ([names] if isinstance(names, str) else names) if sub}
    return sketch if not subs or len(subs) == len(sketch.Shape.Edges) else None


def build(ctx: HandlerContext, *, type_id: str, label: str, kind: str, size_key: str, profile, base=None) -> None:
    """The whole Body path for one request: body, profile, feature, receipts."""
    params = ctx.command.params
    profile = getattr(profile, "BoundInput", None) or profile  # the Body takes the sketch itself in, from any part
    if params.get("profile_faces"):
        if kind != "pad":
            raise GeometryError(f"{ctx.command.command_id}: profile_faces (selected sketch regions) is a Pad option")
        profile = region_source(ctx, profile)
    elif getattr(profile, "SourceSketch", None) is not None:
        # BUG-3585: a sketch's derived region surface (Sketch_Surface, picked in the view) stands for its sketch;
        # the surface itself cannot go into a Body ("Body: object is not allowed")
        profile = profile.SourceSketch
    elif boundary_sketch(profile) is not None:
        # BUG-3799 / BUG-3806: a planar surface filled from a whole sketch (CAD.SURFACE.PLANAR) stands for that
        # sketch the same way
        ctx.warnings.append(f"{profile.Name} is a surface filled from {boundary_sketch(profile).Name}; the Body "
                            f"feature is built from that sketch")
        profile = boundary_sketch(profile)
    check_profile(ctx, profile)
    if not params.get("profile_faces") and not _body_profile(profile):
        # BUG-3806: any other face object cannot go into a Body ("Body: object is not allowed")
        raise GeometryError(
            f"{ctx.command.command_id}: {profile.Name} is a surface ({profile.TypeId}), not a sketch, so it cannot "
            f"go into a PartDesign Body. Pass the sketch it was made from as profile=, or body=False for a Part "
            f"feature of the face.")
    known = {o.Name for o in _doc(ctx).Objects}
    if kind == "pocket" and params.get("scope"):
        _build_scoped_pocket(ctx, profile=profile, scope=params["scope"])
        return
    if kind == "pad" and params.get("merge") is False:
        # FT-1 merge-result off: the pad is its own Body and leaves the base alone.
        if isinstance(params.get("body"), str):
            raise GeometryError(f"{ctx.command.command_id}: merge=False makes a new Body; do not pass body=")
        if _body_of(profile) is not None:
            raise GeometryError(
                f"{ctx.command.command_id}: {profile.Name} already belongs to {_body_of(profile).Name}, so "
                "a pad of it merges into that Body. Use a sketch outside any Body, or leave merge on."
            )
        body = _new_body(ctx)
    else:
        body = body_for(ctx, profile=profile, base=base)
    if params.get("profile_faces"):
        profile = region_profile(ctx, body, profile)
    else:
        adopt_profile(ctx, body, profile)
    if kind in ("pocket", "groove") and not body.Shape.Solids:
        raise GeometryError(f"{ctx.command.command_id}: {body.Name} has no solid to cut; pass base=")
    end = _end_condition(params)
    if kind == "pad" and end in ("through_all", "up_to_last", "up_to_first", "up_to_next") and not body.Shape.Solids:
        # BUG-3802: PartDesign says "No faces found in this direction"
        raise GeometryError(
            f"{ctx.command.command_id}: the end {end.replace('_', ' ').title()} needs a body to reach, and this Pad "
            f"starts a new one. Use Dimension, Up To Face or Up To Body, or draw the sketch on a face of the body it "
            f"should end at.")
    before = body.Shape.copy()
    add_feature(ctx, body, type_id, label, profile, kind, size_key)
    from ..direct.handlers import warn_enclosed_void  # noqa: PLC0415 - BUG-3597: a pocket sealed inside the material

    warn_enclosed_void(ctx, before, body.Shape)
    if body.Name in known:
        ctx.modified.append(EntityRef("object", body.Name))
    else:
        _record(ctx, body)


def _build_scoped_pocket(ctx: HandlerContext, *, profile, scope) -> None:
    """A pocket cut from the listed Bodies (or all): one tool Body, one Boolean Cut per target."""
    from . import solid_edit  # noqa: PLC0415

    params = ctx.command.params
    end = _end_condition(params)
    if end not in _DIMENSION | {"symmetric", "mid_plane", "two_sides", "through_all", "up_to_last"}:
        raise GeometryError(
            f"{ctx.command.command_id}: a scoped pocket cuts a tool of fixed size: use end_condition "
            f"dimension, symmetric, two_sides or through_all, not {end!r}"
        )
    if _body_of(profile) is not None:
        raise GeometryError(
            f"{ctx.command.command_id}: scope cuts several Bodies, but {profile.Name} already belongs to "
            f"{_body_of(profile).Name}. Use a sketch outside any Body, or drop scope."
        )
    targets = solid_edit.scope_targets(ctx, scope)
    tool_params = {k: v for k, v in params.items() if k not in ("scope", "base")}
    if end in ("through_all", "up_to_last"):
        tool_params["end_condition"] = "symmetric" if params.get("symmetric") else "dimension"
        from ..facade import Quantity  # noqa: PLC0415

        tool_params["depth"] = Quantity(float(solid_edit.through_length(targets, profile)), "mm")
    tool = _new_body(ctx, "PocketTool")
    adopt_profile(ctx, tool, profile)
    saved = dict(params)
    try:
        params.clear()
        params.update(tool_params)
        add_feature(ctx, tool, "PartDesign::Pad", "PocketToolPad", profile, "pad", "depth", tool=True)
    finally:
        params.clear()
        params.update(saved)
    _record(ctx, tool)
    solid_edit.cut_scope(ctx, tool, targets, saved.get("name", "Pocket"))


# ---------------------------------------------------------- standard holes


# `standard=` -> PartDesign::Hole ThreadType (IA-A-14).
_THREAD_TYPES = {
    "iso": "ISOMetricProfile", "iso_metric": "ISOMetricProfile",
    "iso_fine": "ISOMetricFineProfile", "iso_metric_fine": "ISOMetricFineProfile",
    "unc": "UNC", "unf": "UNF", "unef": "UNEF", "npt": "NPT", "bsp": "BSP", "bsw": "BSW", "bsf": "BSF",
}
_CUT_TYPES = {"simple": "None", "tapped": "None", "counterbore": "Counterbore",
              "countersink": "Countersink"}


def hole_wanted(params) -> bool:
    """A standard size, a screw cut type, a modelled thread or `body=` build a PartDesign Hole; so does a request
    that leaves `body` out and a PartDesign Hole can build (`hole_body_by_default`)."""
    return (any(params.get(key) for key in ("size", "standard", "modelled_thread", "cut_type", "body"))
            or hole_body_by_default(params))


def hole_body_by_default(params) -> bool:
    """BUG-3023 / BUG-2836 (owner, 2026-11-20): a CAD.HOLE without `body` goes into a Body when a PartDesign Hole
    can build it, the rule the Hole tool applies to its default-on "In PartDesign Body" box: a picked face, a
    simple / counterbore / countersink hole, or a tapped one with its ``thread`` (OD-A2: the Body box covers
    Tapped, and the Tapped panel always sends the thread), through all or blind, one centre, no stepped stages.
    Everything else (``body=False``, several centres, a series, up-to and offset ends, slots, pipe taps, a
    tapped hole with no thread, the legacy axis placement) keeps the Part hole; a standard ``size`` asks for the
    PartDesign Hole by itself."""
    if params.get("body") is not None or not params.get("face"):
        return False
    if (params.get("positions") or params.get("series") or params.get("up_to") is not None
            or params.get("from_edges")):  # BUG-4218: a centre measured from edges is the Part hole's
        return False
    kind = str(params.get("hole_type") or ("tapped" if params.get("threaded") else "simple")).lower()
    if kind not in _CUT_TYPES or (kind == "tapped" and not params.get("thread")):  # the PartDesign Hole sizes
        return False                                                                 # a tap from its thread
    from .hole import default_end_condition  # noqa: PLC0415

    end = default_end_condition(params)
    return end in ("through_all", "blind")


def _hole_enum(feature, prop: str, value, what: str) -> str:
    choices = feature.getEnumerationsOfProperty(prop)
    text = str(value).strip().lower()
    for choice in choices:
        if choice.lower() == text:
            return choice
    # A bare "M8" is the first (coarse) entry of that nominal size.
    for choice in choices:
        if choice.lower().startswith(text + "x"):
            return choice
    raise GeometryError(f"CAD.HOLE: unknown {what} {value!r}; supported: {', '.join(choices)}")


def record_cosmetic_thread(ctx: HandlerContext, feature, designation: str, point) -> bool:
    """BUG-3293: a cosmetic tapped PartDesign Hole records its thread as the Part tapped hole does: a
    ``CosmeticThreads`` entry on the Hole and a ``thread_report`` artifact (`thread_feature.record_hole_thread`).
    `point` is the hole centre on the drilled face, Body-local like the Hole's shape. A modelled thread or an
    unthreaded hole records nothing. False when nothing was recorded."""
    if not designation or not feature.Threaded or feature.ModelThread:
        return False
    from .thread_feature import record_hole_thread  # noqa: PLC0415

    diameter = float(getattr(feature.Diameter, "Value", feature.Diameter))
    if record_hole_thread(ctx, feature, designation, diameter, near=point):
        return True
    ctx.warnings.append(f"CAD.HOLE: no round hole face of diameter {diameter:g} mm was found to "
                        f"carry the cosmetic {designation} thread for drawings")
    return False


def hole_removed_volume(feature, before: float, after: float) -> float:
    """BUG-4291: the material a PartDesign Hole removed, measured as its cutting tool inside the shape it cuts
    (``BaseFeature.Shape`` common ``AddSubShape``, both Body-local). The difference of the two body volumes is
    not usable on a large, finely filleted body: OCCT's volume of such a solid is off by more than a small
    hole (the Pusher_Drone airframe reads 2721 mm3 MORE after a 32 mm3 hole). Falls back to that difference
    when the tool or its base cannot be measured. ``AddSubShape`` is stored in the feature's own frame, so it is
    placed by the feature's Placement first (a Hole on a revolve sketched on XZ measured 0 mm3 unplaced)."""
    try:
        tool = feature.AddSubShape.copy()
        tool.Placement = feature.Placement.multiply(tool.Placement)
        return float(feature.BaseFeature.Shape.common(tool).Volume)
    except Exception:  # noqa: BLE001 - no tool shape to measure: compare the body volumes
        return before - after


def refuse_hole_split(label: str, before: int, after: int) -> None:
    """BUG-4284: a hole that leaves more solids than the body had cut it into pieces; refuse it like Pull does
    (direct/stack `_finish`) instead of committing a body that silently became several."""
    if after > before:
        raise GeometryError(f"CAD.HOLE: the hole would cut {label} into {after} separate solids (it had {before}); "
                            f"not applied. Make the hole smaller or move it; to cut the body into pieces on "
                            f"purpose use Split Body")


def hole(ctx: HandlerContext, base, face_name: str) -> None:
    """CAD.HOLE as a PartDesign Hole in a Body (IA-A-14).

    ISO metric / UNC sizes, clearance fit, counterbore or countersink (plain,
    or to a screw standard with `cut_type=`), cosmetic or modelled thread. The
    hole centre is a circle in a sketch on the drilled face, at `position` or
    the face centre.
    """
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    from .hole import OFF_FACE_MM, face_frame  # noqa: PLC0415

    params = ctx.command.params
    doc = _doc(ctx)
    size = params.get("size") or params.get("thread")
    hole_type = str(params.get("hole_type") or ("tapped" if params.get("threaded") else "simple")).lower()
    if hole_type not in _CUT_TYPES:
        raise GeometryError(f"CAD.HOLE: unknown hole type {hole_type!r}; "
                            f"supported: simple, counterbore, countersink, tapped")
    from .hole import default_end_condition  # noqa: PLC0415

    end = default_end_condition(params)
    if end not in ("through_all", "blind"):
        raise GeometryError(f"CAD.HOLE: a PartDesign hole is through_all or blind, not {end!r}")
    if params.get("positions") or params.get("series"):
        raise GeometryError("CAD.HOLE: several centres / stepped stages need the Part hole; "
                            "leave size, cut_type, modelled_thread and body off")
    if not size and params.get("diameter") is None:
        raise GeometryError("CAD.HOLE: pass size= (e.g. 'M8') or diameter=")

    known = {o.Name for o in doc.Objects}
    body = body_for(ctx, profile=None, base=base)
    feature_base = next((o for o in body.Group if o.TypeId == "PartDesign::FeatureBase"), None)
    if base is body.BaseFeature and feature_base is not None:
        support = feature_base
    elif base is body:
        support = body.Tip
    else:
        support = base
    try:
        face = Part.getShape(support, str(face_name), needSubElement=True)
    except Exception as exc:
        raise GeometryError(f"CAD.HOLE: {base.Name} has no face {face_name!r}") from exc
    if face.isNull() or face.ShapeType != "Face":
        raise GeometryError(f"CAD.HOLE: {face_name!r} is not a face of {base.Name}")
    # Features inside a Body hold Body-local shapes. BUG-2487 item 3: `position` is in the frame of base's Shape,
    # as the Part hole (`features._hole_face_tool`) reads it -- the world for a top-level base
    position = params.get("position")
    to_body = body.getGlobalPlacement().inverse().multiply(container_frame(base))
    picked = (to_body.multVec(FoamApp.Vector(*(to_mm(p) for p in position))) if position is not None else None)
    try:
        point, _direction = face_frame(face, picked, OFF_FACE_MM)  # BUG-4216
    except ValueError as exc:
        raise GeometryError(f"CAD.HOLE: {exc}") from exc

    before = body.Shape.Volume if body.Shape.Solids else 0.0
    before_solids = len(body.Shape.Solids)
    sketch = doc.addObject("Sketcher::SketchObject", "HoleSketch")
    body.addObject(sketch)
    sketch.AttachmentSupport = [(support, (str(face_name),))]
    sketch.MapMode = "FlatFace"
    if params.get("start_offset") is not None and to_mm(params["start_offset"]):
        # PLAN-029 P29-172 (upstream f394f1b669): the Hole starts start_offset into the material (- above the
        # face); the hole sketch moves along the face normal, so the hole follows the face as it did
        sketch.AttachmentOffset = FoamApp.Placement(FoamApp.Vector(0, 0, -to_mm(params["start_offset"])),
                                                    FoamApp.Rotation())
    doc.recompute()
    centre = sketch.Placement.inverse().multVec(point)
    radius = to_mm(params["diameter"]) / 2.0 if params.get("diameter") is not None else 1.0
    sketch.addGeometry(Part.Circle(FoamApp.Vector(centre.x, centre.y, 0),
                                   FoamApp.Vector(0, 0, 1), radius), False)
    sketch.Visibility = False

    feature = doc.addObject("PartDesign::Hole", params.get("name", "Hole"))
    body.addObject(feature)
    feature.Profile = sketch
    if size:
        standard = params.get("standard")
        if standard:
            thread_type = _THREAD_TYPES.get(str(standard).lower(), str(standard))
        else:
            thread_type = "ISOMetricProfile" if str(size).upper().startswith("M") else "UNC"
        feature.ThreadType = _hole_enum(feature, "ThreadType", thread_type, "standard")
        try:
            feature.ThreadSize = _hole_enum(feature, "ThreadSize", size, "size")
        except GeometryError:
            if feature.ThreadType != "ISOMetricProfile":
                raise
            feature.ThreadType = "ISOMetricFineProfile"  # "M8x1" is a fine pitch
            feature.ThreadSize = _hole_enum(feature, "ThreadSize", size, "size")
        feature.Threaded = hole_type == "tapped" or bool(params.get("threaded") or params.get("modelled_thread"))
        feature.ModelThread = bool(params.get("modelled_thread", False))
        if not feature.Threaded and params.get("fit"):
            feature.ThreadFit = _hole_enum(feature, "ThreadFit", params["fit"], "fit")
        if params.get("diameter") is not None:
            ctx.warnings.append(f"CAD.HOLE: the {size} size sets the diameter; diameter= was ignored")
    else:
        if hole_type == "tapped" or params.get("modelled_thread"):
            raise GeometryError("CAD.HOLE: a tapped hole needs size= (e.g. 'M8')")
        # BUG-2836: a new Hole's ThreadType is already "None" but its fit list is still the metric one ("Medium")
        # until ThreadType changes; a restored or transferred copy re-reads it ("-"). Setting it gives the hole
        # the state it reloads with, so the GUI commit (a transferred copy) and an MCP call read the same.
        feature.ThreadType = "None"
        feature.Diameter = to_mm(params["diameter"])
    feature.HoleCutType = _hole_enum(feature, "HoleCutType",
                                     params.get("cut_type") or _CUT_TYPES[hole_type], "cut type")
    cut_diameter = params.get("cbore_diameter") if hole_type == "counterbore" else params.get("csink_diameter")
    if cut_diameter is not None:
        feature.HoleCutDiameter = to_mm(cut_diameter)
    if params.get("cbore_depth") is not None:
        feature.HoleCutDepth = to_mm(params["cbore_depth"])
    if params.get("csink_angle") is not None:
        feature.HoleCutCountersinkAngle = to_deg(params["csink_angle"])
    if end == "through_all":
        feature.DepthType = "ThroughAll"
    else:
        if params.get("depth") is None:
            raise GeometryError("CAD.HOLE: a blind hole needs depth=")
        feature.DepthType = "Dimension"
        feature.Depth = to_mm(params["depth"])
        if params.get("tip_angle") is not None:
            tip = to_deg(params["tip_angle"])
            feature.DrillPoint = "Angled" if tip else "Flat"  # BUG-4818: 0 deg, a flat bottom, made an invalid shape
            if tip:
                feature.DrillPointAngle = tip
    _recompute(ctx, feature)
    if not body.Shape.Solids or hole_removed_volume(feature, before, body.Shape.Volume) <= 1e-7:
        # BUG-4291: a Body this call made around a Part body is not the user's; name what they picked
        target = body.Name if body.Name in known else base.Label
        raise GeometryError(f"CAD.HOLE: {feature.Name} removed no material from {target}; "
                            f"pick a face of the solid")
    refuse_hole_split(body.Label, before_solids, len(body.Shape.Solids))
    if feature.Threaded and not feature.ModelThread:
        ctx.warnings.append(f"CAD.HOLE: the {feature.ThreadSize} thread is cosmetic; "
                            f"pass modelled_thread=True to cut it")
    record_cosmetic_thread(ctx, feature, str(size or ""), point)
    _record(ctx, sketch)
    _record(ctx, feature)
    if body.Name in known:
        ctx.modified.append(EntityRef("object", body.Name))
    else:
        _record(ctx, body)


# ------------------------------------------------------------------ datums


# kind -> (inside a Body, outside one, attacher)  (IA-A-10)
_DATUMS = {
    "plane": ("PartDesign::Plane", "Part::DatumPlane", "Attacher::AttachEnginePlane"),
    "axis": ("PartDesign::Line", "Part::DatumLine", "Attacher::AttachEngineLine"),
    "point": ("PartDesign::Point", "Part::DatumPoint", "Attacher::AttachEnginePoint"),
    "lcs": ("PartDesign::CoordinateSystem", "Part::LocalCoordinateSystem", "Attacher::AttachEngine3D"),
}
_DIRECTIONS = {"X": (1, 0, 0), "Y": (0, 1, 0), "Z": (0, 0, 1)}
_PLANE_NORMALS = {"XY": (0, 0, 1), "XZ": (0, -1, 0), "YZ": (1, 0, 0)}


def _reference(ctx: HandlerContext, ref):
    """"Obj" or "Obj.FaceN" / "Obj.EdgeN" / "Obj.VertexN" -> (obj, sub)."""
    name, _, sub = str(ref).partition(".")
    obj = _object(ctx, name)
    if sub:
        try:
            element = obj.Shape.getElement(sub)
        except Exception:
            element = None
        if element is None or element.isNull():
            raise GeometryError(f"{ctx.command.command_id}: {obj.Name} has no {sub}")
    return obj, sub


def datum(ctx: HandlerContext, kind: str, params=None):
    """A datum plane, axis, point or coordinate system (IA-A-10).

    Attached to `reference` (one or more "Obj", "Obj.SubN") with `mode` or the best
    fitting attachment mode, otherwise placed at `position` (an axis along
    `axis`, a plane on `plane`). Inside a Body -- `body=`, or references in
    one -- it is a PartDesign datum; elsewhere a Part datum. `offset` shifts it
    along its normal / direction, `rotation` turns it about it (a plane: about
    local `axis`, default Z). A plane's `mode` is one of `datum_ops.PLANE_MODES`
    or a raw FoamCAD MapMode; `flip` reverses it and `size` sets a PartDesign
    plane's Length and Width. A Part::DatumPlane is drawn centred over its
    references: a square of `size`, or without `size` fitted to them
    (`datum_ops.set_plane_display`).
    `params` replaces the command's when the caller has rewritten them.
    """
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    from . import datum_ops  # noqa: PLC0415

    params = ctx.command.params if params is None else params
    doc = _doc(ctx)
    inside, outside, engine = _DATUMS[kind]
    refs = params.get("reference")
    refs = [] if refs is None else [refs] if isinstance(refs, str) else list(refs)
    refs = [_reference(ctx, ref) for ref in refs]

    body = None
    if params.get("body") or any(_body_of(obj) is not None for obj, _ in refs):
        body = body_for(ctx, profile=None, base=refs[0][0] if refs else None)
        feature_base = next((o for o in body.Group if o.TypeId == "PartDesign::FeatureBase"), None)
        mapped = []
        for obj, sub in refs:
            if obj is body.BaseFeature and feature_base is not None:
                obj = feature_base
            elif _body_of(obj) is not body:
                raise GeometryError(f"{ctx.command.command_id}: {obj.Name} is outside {body.Name}; "
                                    f"a PartDesign datum can only reference its own Body")
            mapped.append((obj, sub))
        refs = mapped

    local = datum_ops.local_placement(params, plane=kind == "plane")
    flip = bool(params.get("flip", False))
    size = None
    if kind == "plane" and params.get("size") is not None:
        size = to_mm(params["size"])
        if size <= 0:
            raise GeometryError(f"{ctx.command.command_id}: display size must be positive")
    obj = doc.addObject(inside if body else outside, params.get("name", "Datum" + kind.capitalize()))
    if body is not None:
        body.addObject(obj)
    if size is not None and hasattr(obj, "ResizeMode"):
        obj.ResizeMode = "Manual"
        obj.Length = size
        obj.Width = size
    if refs:
        plan = None
        if kind == "plane":
            plan = datum_ops.plan_plane(ctx, refs, params)
            support, mode, parameter = plan.refs, plan.mode, plan.parameter
        else:
            support, parameter, mode = refs, None, params.get("mode")
            if not mode:
                attacher = Part.AttachEngine(engine)
                attacher.References = refs
                mode = attacher.suggestModes().get("bestFitMode")
            if not mode or mode == "Deactivated":
                raise GeometryError(f"{ctx.command.command_id}: cannot attach a datum {kind} to "
                                    f"{', '.join(f'{o.Name}.{s}' for o, s in refs)}")
        obj.AttachmentSupport = support
        obj.MapMode = str(mode)
        if parameter is not None:
            obj.MapPathParameter = parameter
        if plan is not None and plan.compute is not None:
            # No Attacher mode for this: attach to the first plane, store the pose as the offset.
            obj.AttachmentOffset = FoamApp.Placement()
            _recompute(ctx, obj)
            base = datum_ops.datum_frame(obj)
            turn = datum_ops.flip_placement() if flip else FoamApp.Placement()
            obj.AttachmentOffset = base.inverse().multiply(plan.compute(base)).multiply(turn).multiply(local)
        else:
            obj.MapReversed = flip
            obj.AttachmentOffset = local
    else:
        position = params.get("position")
        origin = FoamApp.Vector(*(to_mm(p) for p in position)) if position is not None else FoamApp.Vector()
        if kind == "plane":
            key, table = str(params.get("plane", "XY")).upper(), _PLANE_NORMALS
        else:
            key, table = str(params.get("axis", "Z")).upper(), _DIRECTIONS
        if key not in table:
            raise GeometryError(f"{ctx.command.command_id}: {'plane' if kind == 'plane' else 'axis'} "
                                f"must be one of {', '.join(table)}, got {key!r}")
        rotation = FoamApp.Rotation(FoamApp.Vector(0, 0, 1), FoamApp.Vector(*table[key]))
        obj.MapMode = "Deactivated"
        turn = datum_ops.flip_placement() if flip else FoamApp.Placement()
        obj.Placement = FoamApp.Placement(origin, rotation).multiply(turn).multiply(local)
    _recompute(ctx, obj)
    # inside CAD.BATCH the recompute above is deferred, so an attached plane has no placement to measure in yet
    if kind == "plane" and body is None and not (refs and getattr(ctx, "deferred", None) is not None):
        from .datum_analysis import _points_of_shape  # noqa: PLC0415

        points = []
        for ref, sub in refs:
            shape = getattr(ref, "Shape", None)
            if shape is not None and not shape.isNull():
                element = shape.getElement(sub) if sub else shape
                points += _points_of_shape(element, max(element.BoundBox.DiagonalLength, 1.0) * 0.01)
        datum_ops.set_plane_display(obj, points, size)
    _record(ctx, obj)
    if body is not None:
        ctx.modified.append(EntityRef("object", body.Name))
    return obj


# -------------------------------------------------------------- body merge


_MERGE_TYPES = {"fuse": "Fuse", "cut": "Cut", "common": "Common"}


def sync_merge_frames(doc) -> list:
    """Carry merged tool Bodies along with a base Body that moved; returns the tools moved.

    A merge link holds the inverse of the base Body's Placement at the time
    it was set, so `Body.Placement * LinkPlacement` is how far the Body has
    moved since. Moving each tool Body by that much and resetting the link to
    the Body's current inverse leaves every tool's image in the Boolean where
    it was: the merged Body moves as one, and the hidden tool Bodies stay
    where their part of the result is, so a later tool edit or tool move
    lands in the right place. Idempotent; a Body that has not moved is left
    alone. A surface standing in a Body's frame (`stand_in_body`) is carried
    the same way.
    """
    moved = []
    from .handlers import objects_of_types  # noqa: PLC0415

    for feature in objects_of_types(doc, ("PartDesign::Boolean",)):  # BUG-2328: found in C++, not by a scan
        body = _body_of(feature)
        if body is None:
            continue
        for link in feature.Group:
            tool = getattr(link, "LinkedObject", None)
            if (link.TypeId != "App::Link" or not link.LinkTransform
                    or getattr(tool, "TypeId", "") != "PartDesign::Body"):
                continue
            delta = body.Placement.multiply(link.LinkPlacement)
            if delta.Base.Length <= 1e-9 and abs(delta.Rotation.Angle) <= 1e-12:
                continue
            tool.Placement = delta.multiply(tool.Placement)
            link.LinkPlacement = body.Placement.inverse()
            moved.append(tool)
    for obj in objects_of_types(doc, ("Part::FeaturePython",)):
        body = getattr(obj, "BodyFrame", None)
        if body is None:
            continue
        delta = body.Placement.multiply(obj.BodyPlacement.inverse())
        if delta.Base.Length <= 1e-9 and abs(delta.Rotation.Angle) <= 1e-12:
            continue
        obj.Placement = delta.multiply(obj.Placement)
        obj.BodyPlacement = body.Placement
        moved.append(obj)
    return moved


def merge(ctx: HandlerContext) -> None:
    """CAD.BODY.MERGE (IA-A-04): a PartDesign Boolean of other Bodies into `base`'s Body.

    `tools` (or `tool`) are Bodies, Body features or top-level Part solids; a
    Part solid is first adopted into a Body of its own. `type` is fuse
    (default), cut or common. The tool Bodies stay in the tree, hidden and
    editable, and the Boolean follows their edits. Moving the base Body
    afterwards moves the merged result as one; `sync_merge_frames` carries
    the tool Bodies along on the next facade recompute, and at once for a
    move made outside the facade (`merge_observer`).
    """
    params = ctx.command.params
    doc = _doc(ctx)
    kind = str(params.get("type", "fuse")).lower()
    if kind not in _MERGE_TYPES:
        raise GeometryError(f"CAD.BODY.MERGE: unknown type {kind!r}; supported: fuse, cut, common")
    if not params.get("base"):
        raise GeometryError("CAD.BODY.MERGE: pass base= (the Body that receives the result)")
    base = _object(ctx, str(params["base"]))
    names = params.get("tools") or ([params["tool"]] if params.get("tool") else [])
    if isinstance(names, str):
        names = [names]  # BUG-264 NEW-2: one bare name, not its characters
    if not names:
        raise GeometryError("CAD.BODY.MERGE: pass tools=[...] (the Bodies to merge in)")
    for obj in (base, *(_object(ctx, str(name)) for name in names)):
        # F-16-3: a Body takes only a shape feature as its base; an assembly was adopted and gave an empty Body
        if obj.TypeId.startswith("Assembly::"):
            raise GeometryError(f"CAD.BODY.MERGE: {obj.Name} is an assembly; merge its parts one by one")
        if _body_of(obj) is None and not obj.isDerivedFrom("Part::Feature"):
            raise GeometryError(f"CAD.BODY.MERGE: {obj.Name} is not a solid")
    known = {o.Name for o in doc.Objects}
    body = body_for(ctx, profile=None, base=base)
    if not body.Shape.Solids:
        raise GeometryError(f"CAD.BODY.MERGE: {body.Name} has no solid")
    tools = []
    home = body.getParentGeoFeatureGroup()
    for name in names:
        obj = _object(ctx, str(name))
        tool = _body_of(obj)
        if tool is None and not getattr(getattr(obj, "Shape", None), "Solids", None):
            raise GeometryError(f"CAD.BODY.MERGE: {obj.Name} is not a solid")
        if tool is None or tool.getParentGeoFeatureGroup() is not home:
            # F-21-1: a tool Body goes beside the base Body; a solid or Body of another part is bound into its part
            source = tool or obj
            held = bind_operand(ctx, source, home)
            tool = doc.addObject("PartDesign::Body", "Body")
            if home is not None:
                home.Group = home.Group + [tool]  # not addObject: see join_container
            tool.BaseFeature = held
            tool.Placement = held.Placement
            if held is not source:
                tool.Label = held.Label
            obj = source
            obj.Visibility = False
            doc.recompute()
            if not tool.Shape.Solids:
                raise GeometryError(f"CAD.BODY.MERGE: {obj.Name} is not a solid")
            _record(ctx, tool)
            ctx.modified.append(EntityRef("object", obj.Name))
        if tool is body:
            raise GeometryError(f"CAD.BODY.MERGE: {obj.Name} is already part of {body.Name}")
        if tool not in tools:
            tools.append(tool)
    before = body.Shape.Volume
    feature = doc.addObject("PartDesign::Boolean", params.get("name", "Merge"))
    body.addObject(feature)
    feature.Type = _MERGE_TYPES[kind]
    # PartDesign::Boolean (upstream 1.1) fuses the tools' global shapes into
    # the Body-local base shape, so a Body away from the origin merges its
    # tools at the wrong place. Each tool goes in through a link that maps it
    # into this Body's frame. The frame is a plain value, not an expression on
    # the base Body's Placement: that would close a dependency cycle (Body ->
    # Boolean -> link -> Body) that FoamCAD recomputes in name order.
    # `sync_merge_frames` keeps it current when the base Body moves. Tool
    # edits and tool moves still follow.
    links = []
    for tool in tools:
        link = doc.addObject("App::Link", f"{tool.Name}Link")
        link.LinkedObject = tool
        link.LinkTransform = True
        link.LinkPlacement = body.Placement.inverse()
        link.Visibility = False
        links.append(link)
        ctx.created.append(EntityRef("object", link.Name))
    feature.addObjects(links)
    _recompute(ctx, feature)
    if not body.Shape.Solids:
        raise GeometryError(f"CAD.BODY.MERGE: the {kind} left {body.Name} with no solid")
    if kind != "fuse" and abs(body.Shape.Volume - before) <= max(1e-7, before * 1e-9):
        raise GeometryError(f"CAD.BODY.MERGE: the {kind} changed nothing; the Bodies do not overlap")
    for tool in tools:
        tool.Visibility = False
        ctx.modified.append(EntityRef("object", tool.Name))
    _record(ctx, feature)
    if body.Name in known:
        ctx.modified.append(EntityRef("object", body.Name))
    else:
        _record(ctx, body)
