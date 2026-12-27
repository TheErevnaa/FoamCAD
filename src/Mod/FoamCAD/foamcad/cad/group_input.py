# SPDX-License-Identifier: LGPL-2.1-or-later
"""A Symmetry / Pattern group given to a tool stands for its members (BUG-5147, 5169, 5170, 5177, 5191, 5200, 5208).

The group (``relation_group``) is a plain folder: it has no place, and its shape is that of the members that are
shown just then. A feature built on it lost its input when a member was hidden, and hiding the group left the members
in the view beside the result. So no tool works on the group itself:

- a face or edge of it is the same face or edge of the member that shows it (``members``);
- picked whole, a group with one member on screen (a pattern) is that member;
- a mirrored pair picked whole is all its members: a tool that takes one body gets one hidden body made of them
  (``bodies``), and the members are hidden with it.
"""

from __future__ import annotations

import re
from dataclasses import replace

from . import relation_group as rg

_ELEMENT = re.compile(r"^(?P<name>\w+)\.(?P<kind>Face|Edge|Vertex)(?P<number>\d+)$")
#: Combine: solids of one operand that run into each other count once.
_FUSED = frozenset({"DIRECT.COMBINE.MERGE", "DIRECT.COMBINE.SUBTRACT", "DIRECT.COMBINE.INTERSECT", "CAD.BODY.MERGE",
                    "CAD.BOOLEAN.FUSE", "CAD.BOOLEAN.CUT", "CAD.BOOLEAN.COMMON"})
_TOGETHER = _FUSED | {"DIRECT.SPLIT.BODY", "CAD.SCALE", "CAD.PATTERN.LINEAR", "CAD.PATTERN.CIRCULAR"}
#: Mirror makes its own feature of the group; Delete, folders and display mean the group.
_TAKES_GROUPS = ("CAD.MIRROR", "CAD.PATTERN.LINK_")
#: On the hidden body `_one_body` makes; a preview does not draw it.
HELPER = "FoamCADGroupBodies"


def shown_members(group) -> list:
    """The members of `group` that its shape is made of, in that order: shown, with a shape; a group in it opened."""
    out = []
    for member in group.Group:
        if not getattr(member, "Visibility", True):
            continue
        if getattr(member, "TypeId", "") == rg.GROUP_TYPE:
            out.extend(shown_members(member))
        elif getattr(member, "Shape", None) is not None and not member.Shape.isNull():
            out.append(member)
    return out


def locate(group, kind: str, number: int):
    """(member, its own number) of ``kind``N ("Face", "Edge", "Vertex") of the group's shape, or None."""
    for member in shown_members(group):
        count = len(getattr(member.Shape, {"Face": "Faces", "Edge": "Edges", "Vertex": "Vertexes"}[kind]))
        if number <= count:
            return member, number
        number -= count
    return None


def _groups(doc) -> dict:
    find = getattr(doc, "findObjects", None)
    return {o.Name: o for o in find(rg.GROUP_TYPE) if rg.relation(o)} if find is not None else {}


def _applies(command_id: str) -> bool:
    from .linked_edit import _READS_NO_SHAPE, _READS_SHAPE  # noqa: PLC0415

    return (command_id.startswith(_READS_SHAPE) and not command_id.startswith(_READS_NO_SHAPE + _TAKES_GROUPS))


def _elements(value, groups):
    """`value` with every "Group.FaceN" in it named on the member that shows the face."""
    if isinstance(value, str):
        match = _ELEMENT.match(value.strip())
        group = groups.get(match["name"]) if match else None
        found = locate(group, match["kind"], int(match["number"])) if group is not None else None
        return f"{found[0].Name}.{match['kind']}{found[1]}" if found else value
    if isinstance(value, dict):
        return {_elements(k, groups): _elements(v, groups) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_elements(v, groups) for v in value)
    return value


def members(doc, command) -> tuple:
    """(`command` with every face, edge and single-member group named on the member, the members that stand for a
    whole group). Reads only."""
    command_id = command.command_id
    groups = _groups(doc) if _applies(command_id) else {}
    if not groups:
        return command, frozenset()
    from ..facade.footprint import renamed  # noqa: PLC0415
    from ..facade.params import REFERENCES  # noqa: PLC0415
    from . import linked_edit as le  # noqa: PLC0415

    params = _elements(dict(command.params), groups)
    listed = {}
    for key, form in (REFERENCES.get(command_id) or {}).items():
        if isinstance(form, tuple) and form[0] == "index":
            listed.setdefault(form[1], []).append(key)
    listed["base"] = le._index_keys(command_id)
    for owner, keys in listed.items():
        group = groups.get(params.get(owner)) if isinstance(params.get(owner), str) else None
        if group is not None:
            params = _on_member(doc, command_id, params, group, owner, [k for k in keys if params.get(k) is not None])
    whole = set()

    def swap(key, name):
        shown = shown_members(groups[name]) if name in groups and key != "name" else []
        if len(shown) != 1:
            return name
        whole.add(shown[0].Name)
        return shown[0].Name

    params = renamed(command_id, params, swap, doc.Name)
    return (replace(command, params=params) if params != command.params else command), frozenset(whole)


def _on_member(doc, command_id, params, group, owner, keys) -> dict:
    """`params` with `group` (parameter `owner`) and its element numbers `keys` named on the member that shows them."""
    from . import linked_edit as le  # noqa: PLC0415
    from .handlers import GeometryError  # noqa: PLC0415

    shown = shown_members(group)
    if len(shown) == 1:
        return dict(params, **{owner: shown[0].Name})  # the same numbers
    if not shown:
        return params
    if not keys:
        edited = owner == "base" and command_id not in _TOGETHER and (le.is_edit(command_id) or command_id == le.MOVE_BODY)
        return dict(params, base=(rg.group_source(group) or shown[0]).Name) if edited else params
    picks = {}
    for key in keys:
        kind = "Edge" if "edge" in key else "Face"
        for number in le._indices(params[key]) or ():
            found = locate(group, kind, number)
            if found is None:
                raise GeometryError(f"{command_id}: {group.Label} has no {kind}{number}")
            picks.setdefault(found[0].Name, {}).setdefault(key, []).append(found[1])
    others = {k: v for k, v in params.items() if k not in keys}
    rows = [dict(others, **{owner: name},
                 **{key: le._as_given(params[key], numbers) for key, numbers in found.items()})
            for name, found in picks.items()]
    if not rows or any(isinstance(params.get(k), (list, tuple, dict)) for k in ("face_thickness", "steps")):
        raise GeometryError(f"{command_id}: pick the faces on one body of {group.Label}")
    if len(rows) == 1:
        return rows[0]
    if owner == "base":
        joined, taken = le.join_members(doc, command_id, rows[0], [(i, command_id, row) for i, row in enumerate(rows[1:])])
        if len(taken) == len(rows) - 1:
            return joined
    raise GeometryError(f"{command_id}: the picks are on {' and '.join(doc.getObject(n).Label for n in picks)} of "
                        f"{group.Label}; pick them on one body")


def bodies(ctx) -> None:
    """What is left of the groups `ctx`'s command names whole: several bodies on screen, given to a tool that takes
    bodies."""
    doc, command_id = ctx.document, ctx.command.command_id
    groups = _groups(doc) if command_id in _TOGETHER else {}
    if not groups:
        return
    params = dict(ctx.command.params)
    from ..facade.footprint import renamed  # noqa: PLC0415

    made = {}

    def swap(_key, name):
        if name in groups and len(shown_members(groups[name])) > 1:
            if name not in made:
                made[name] = _one_body(ctx, groups[name]).Name
            return made[name]
        return name

    params = renamed(command_id, params, swap, doc.Name)
    if made:
        ctx.command = replace(ctx.command, params=params)


def _one_body(ctx, group):
    """A hidden body made of the members of `group`, which it hides."""
    from ..facade.envelope import EntityRef  # noqa: PLC0415
    from .handlers import _recompute  # noqa: PLC0415

    parts = shown_members(group)
    fused = ctx.command.command_id in _FUSED
    obj = ctx.document.addObject("Part::MultiFuse" if fused else "Part::Compound", f"{group.Name}Bodies")
    setattr(obj, "Shapes" if fused else "Links", parts)
    obj.Label = f"{group.Label} bodies"
    obj.addProperty("App::PropertyBool", HELPER, "FoamCAD", "Made of the members of a relation group for a tool", 4)
    _recompute(ctx, obj)
    ctx.created.append(EntityRef("object", obj.Name))
    for part in (*parts, obj):
        part.Visibility = False
    ctx.modified.extend(EntityRef("object", part.Name) for part in parts)
    return obj
