# SPDX-License-Identifier: LGPL-2.1-or-later
"""One way to take an object out of a part (App::Part, assembly) and to put it into another (F-21-3).

App::Part's own removeObject and addObject take everything that is linked with the object along (its inputs, what is
made of it, their other inputs, ...) and convert no Placement: each of them jumped by the position of the part. Here
exactly the object moves, and it and all others keep their place in the model.
"""

from __future__ import annotations

from .bound_inputs import _LINKS, _NOT_SHAPES, drop_unused, all_stand_ins


def part_above(obj):
    """The part (or Body) that holds `obj`; None at the top level."""
    return getattr(obj, "getParentGeoFeatureGroup", lambda: None)()


def take_out(holder, obj) -> None:
    """Take exactly `obj` out of `holder`, its Placement as it is; all others stay."""
    if getattr(holder, "isDerivedFrom", lambda _kind: False)("App::Part"):
        holder.Group = [o for o in holder.Group if o is not obj]
    else:  # a folder, a storey, a joint group: takes nothing else along
        holder.removeObject(obj)


def put_in(holder, obj) -> None:
    """Put exactly `obj` into the part `holder`, its Placement as it is; all others stay."""
    if obj not in holder.Group:
        holder.Group = holder.Group + [obj]


def _links(obj, but=frozenset()) -> dict:
    """{property: value} of the links of `obj` that count as its inputs."""
    found = {name: getattr(obj, name) for name in getattr(obj, "PropertiesList", ())
             if name not in but and obj.getTypeIdOfProperty(name) in _LINKS}
    if hasattr(obj, "InContainerFrame"):  # a Pull result stands in the part these are in
        found.update(Source=obj.Source, TargetBody=obj.TargetBody)
        if hasattr(obj, "MoreBodies"):
            found.update(MoreBodies=obj.MoreBodies)
    return found


def _targets(value) -> list:
    """The objects in the value of a link property."""
    items = value if isinstance(value, list) else [value]
    return [o for o in (i[0] if isinstance(i, tuple) else i for i in items) if o is not None]


def _swapped(value, old, new):
    if isinstance(value, list):
        return [_swapped(v, old, new) for v in value]
    if isinstance(value, tuple):
        return (new if value[0] is old else value[0], *value[1:])
    return new if value is old else value


def _relink(user, old, new) -> None:
    """`user` reads `new` wherever it read `old`."""
    place = user.Placement if _attached(user) else None
    for name, value in _links(user, _NOT_SHAPES - {"AttachmentSupport"}).items():
        if old in _targets(value):
            setattr(user, name, _swapped(value, old, new))
    if place is not None:
        _keep_place(user, place)


def _keep_place(obj, place) -> None:
    """The axes and the origin on a face are chosen by the part and by how the face is stored: `obj` stays turned and
    placed on it as it was at `place`."""
    obj.recompute()
    obj.AttachmentOffset = obj.AttachmentOffset * obj.Placement.inverse() * place


def _users(obj, but=frozenset()) -> list:
    """The bodies and curves linked to `obj` (no part, folder or drawing)."""
    return [o for o in dict.fromkeys(obj.InList)
            if o.isDerivedFrom("App::GeoFeature") and not o.hasExtension("App::GroupExtension")
            and any(obj in _targets(value) for value in _links(o, but).values())]


def placed(obj, placement):
    """`placement` for a feature that takes the Placement its input has at every rebuild: with the way back to where it
    stood when it left the part its input is in (`move_to`)."""
    return obj.InputsShift.multiply(placement) if hasattr(obj, "InputsShift") else placement


def _points(obj) -> list:
    """Where the model shows `obj`: the corners of its shape, their middle first; none when it is due to be rebuilt."""
    from .partdesign import world_shape  # noqa: PLC0415

    if getattr(obj, "Shape", None) is None or "Touched" in obj.State:
        return []
    corners = [v.Point for v in world_shape(obj).Vertexes]
    return [sum(corners[1:], corners[0]) / len(corners), *corners] if corners else []


def _as_before(points, now) -> bool:
    """Whether what stood at `points` stands there `now`; a rebuild may put the corners in another order."""
    return (len(points) == len(now) and points[0].distanceToPoint(now[0]) < 1e-3
            and all(min(p.distanceToPoint(q) for q in now[1:]) < 1e-3 for p in points[1:5]))


def move_to(ctx, obj, home) -> None:
    """Move exactly `obj` out of the part that holds it into `home` (a part, or None: the top level).

    - What `obj` is made of stays in the old part. The shape of `obj` is still made of the numbers it has there, and
      the Placement of `obj` makes up for the difference; `InputsFrom` keeps the part those numbers belong to.
      What it is attached to is shown by a stand-in in `home`: an attached object follows a face of its own part.
    - What is made of `obj` stays in its part and reads a stand-in there, with the same faces and numbers.

    An object that would not stand where it did after this (it places itself) is refused."""
    import FoamApp  # noqa: PLC0415

    from ..direct.stack import place_only  # noqa: PLC0415
    from .handlers import GeometryError  # noqa: PLC0415
    from .partdesign import bind_operand  # noqa: PLC0415

    holder = part_above(obj)
    if holder is home:
        return
    users = _users(obj, _NOT_SHAPES - {"AttachmentSupport"})
    building = next((u for u in users if hasattr(u, "IfcType")), None)
    if building is not None:  # a wall reads its base, a window its wall: neither can read a stand-in
        raise GeometryError(f"{ctx.command.command_id}: {obj.Label} is used by {building.Label}, so it cannot go to "
                            f"another part; move {building.Label} first")
    stood = {o: points for o in (obj, *users) if (points := _points(o))}
    old = holder.getGlobalPlacement() if holder is not None else None
    if holder is not None:
        take_out(holder, obj)
    if home is not None:
        put_in(home, obj)
    way = old if old is not None else FoamApp.Placement()
    if home is not None:
        way = home.getGlobalPlacement().inverse() * way
    if hasattr(obj, "Placement"):
        place_only(obj, way * obj.Placement)
    if _attached(obj):
        support = [(o, subs) for o, subs in obj.AttachmentSupport]
        if all(hasattr(o, "Shape") for o, _subs in support):
            place = obj.Placement
            obj.AttachmentSupport = [(bind_operand(ctx, getattr(o, "BoundInput", o), home), subs)
                                     for o, subs in support]
            _keep_place(obj, place)
            for o, _subs in support:
                if hasattr(o, "BoundInput"):
                    drop_unused(obj.Document, o)
        else:  # a plane or axis of the old part
            obj.MapMode = "Deactivated"
            ctx.warnings.append(f"{ctx.command.command_id}: {obj.Label} was attached to {support[0][0].Label}; it is "
                                "now fixed in place and no longer follows it")
    if hasattr(obj, "InputsFrom"):
        if obj.InputsFrom is home:
            obj.removeProperty("InputsFrom")
            obj.removeProperty("InputsShift")
        else:
            obj.InputsShift = way * obj.InputsShift
    elif any(hasattr(o, "Shape") for value in _links(obj, _NOT_SHAPES).values() for o in _targets(value)):
        obj.addProperty("App::PropertyLinkHidden", "InputsFrom", "FoamCAD",
                        "The part whose coordinates the inputs of this object are in")
        obj.addProperty("App::PropertyPlacement", "InputsShift", "FoamCAD",
                        "From the coordinates of that part to those of the part this object is in")
        obj.setPropertyStatus("InputsFrom", "Hidden")
        obj.setPropertyStatus("InputsShift", "Hidden")
        obj.InputsFrom, obj.InputsShift = holder, way
    for user in users:
        _relink(user, obj, bind_operand(ctx, obj, holder))
    for binder in [b for b in all_stand_ins(obj.Document) if b.BoundInput is obj
                   and b.getParentGeoFeatureGroup() is home]:  # what reads it there can read it directly again
        for user in _users(binder):
            _relink(user, binder, obj)
        drop_unused(obj.Document, binder)
    follow(obj.Document)
    obj.touch()
    obj.Document.recompute()
    for other, points in stood.items():
        if (now := _points(other)) and not _as_before(points, now):
            raise GeometryError(f"{ctx.command.command_id}: {obj.Label} cannot go to another part: {other.Label} would "
                                "not stay where it is; move the bodies it is made of with it into one part first")


def _attached(obj) -> bool:
    return bool(getattr(obj, "AttachmentSupport", None)) and getattr(obj, "MapMode", "Deactivated") != "Deactivated"


def inputs_home(obj):
    """The part whose coordinates `obj` reads its inputs in: its own, or the one it left (`move_to`)."""
    return obj.InputsFrom if hasattr(obj, "InputsFrom") else obj.getParentGeoFeatureGroup()


def dragged(doc, before, names) -> dict:
    """What a native tree drag of `names` between parts asks for: {target: [names]} as CAD.GROUP.ASSIGN with
    ``across_parts`` takes it.

    `before` is {part name: [member names]} of the parts whose members changed. Empty when `names` went to no other
    part, into a Body, or out of an assembly (its joints go with the part there)."""
    plan: dict = {}
    for name in names:
        obj = doc.getObject(name)
        if obj is None:
            continue
        now = obj.getParentGeoFeatureGroup()
        was = next((part for part, members in before.items() if name in members), None)
        if was == (now.Name if now is not None else None) or was is None and now.Name not in before:
            continue
        if (now is not None and not now.isDerivedFrom("App::Part")
                or was is not None and doc.getObject(was).isDerivedFrom("Assembly::AssemblyObject")):
            return {}
        folder = obj.getParentGroup()
        in_folder = folder is not None and folder.TypeId == "App::DocumentObjectGroup"
        plan.setdefault(folder.Name if in_folder else now.Name if now is not None else "/", []).append(name)
    return plan


def follow(doc) -> None:
    """After objects changed their part: every stand-in names its input by the way that leads to it now."""
    from .partdesign import _seen_from  # noqa: PLC0415

    for binder in all_stand_ins(doc) if hasattr(doc, "findObjects") else ():
        if binder.isDerivedFrom("PartDesign::SubShapeBinder"):
            top, subs = _seen_from(binder.BoundInput, binder.getParentGeoFeatureGroup())
            if [(o, tuple(s)) for o, s in binder.Support] != [(top, tuple(subs))]:
                binder.Support = [(top, subs)]


def linked_group(objects) -> list:
    """`objects` and everything at the top level that is linked with them: their history and what is made of them."""
    found, todo = [], list(objects)
    while todo:
        obj = todo.pop(0)
        if obj in found:
            continue
        found.append(obj)
        inputs = [o for value in _links(obj).values() for o in _targets(value)]
        todo += [o for o in inputs + _users(obj) if o.getParentGeoFeatureGroup() is None
                 and not o.hasExtension("App::GroupExtension")
                 and not any(map(o.isDerivedFrom, ("App::DatumElement", "App::Origin")))]
    return found
