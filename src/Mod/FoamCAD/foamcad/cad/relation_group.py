# SPDX-License-Identifier: LGPL-2.1-or-later
"""ADR-DM-001: the Symmetry / Pattern group node of a mirror or pattern (PLAN-027 C, BUG-3625).

Mirror and Pattern put the source body and every copy in one tree group (an ``App::DocumentObjectGroup``, so it
moves nothing: it is not a geometry group). The group is marked with ``FoamCADRelation`` ("mirror" or
"pattern"). A body inside the group is linked to the others; a body moved out of it is independent.

A copy knows its source through its own link: ``Source`` on a Part::Mirroring, ``Base`` on a pattern.
"""

from __future__ import annotations

from .containers import part_above, put_in

RELATION_PROPERTY = "FoamCADRelation"
GROUP_LABELS = {"mirror": "Symmetry", "pattern": "Pattern"}
GROUP_TYPE = "App::DocumentObjectGroup"


def relation(group) -> str:
    """"mirror" / "pattern" for a relation group, else ""."""
    return str(getattr(group, RELATION_PROPERTY, "") or "") if group is not None else ""


def group_of(obj):
    """The relation group that holds `obj` directly, or None."""
    for parent in getattr(obj, "InList", ()) or ():
        if relation(parent) and obj in list(getattr(parent, "Group", ()) or ()):
            return parent
    return None


def together(obj, source) -> bool:
    """Whether `obj` stands beside `source` as copies of it. A pattern of picked faces is the body itself, changed."""
    group = group_of(obj)
    return group is not None and source in group.Group and not (hasattr(obj, "Spec") and getattr(obj, "Faces", None))


def copy_link(copy) -> str:
    """The property through which `copy` follows its source ("Source" for a mirror, "Base" for a pattern)."""
    if getattr(copy, "TypeId", "") == "Part::Mirroring":
        return "Source"
    return "Base" if _is_object(getattr(copy, "Base", None)) else ""


def source_of(copy):
    """The body `copy` is made from, or None when `copy` is not a mirror or pattern copy."""
    name = copy_link(copy)
    found = getattr(copy, name, None) if name else None
    return found if _is_object(found) else None


def _is_object(value) -> bool:
    return value is not None and hasattr(value, "Name") and hasattr(value, "TypeId")


def make_group(doc, kind: str, source, copies):
    """Put `source` and `copies` in a new relation group, where `source` sat in the tree. Returns the group.

    A source already in a relation group (a mirror of a mirrored body) keeps that group: the copies join it.
    """
    existing = group_of(source)
    if existing is not None:
        _take_out(copies)
        existing.Group = list(existing.Group) + [c for c in copies if c not in existing.Group]
        return existing
    group = doc.addObject(GROUP_TYPE, GROUP_LABELS[kind])
    group.addProperty("App::PropertyString", RELATION_PROPERTY, "FoamCAD",
                      "ADR-DM-001: the members of this group are linked; a body moved out of it is independent")
    setattr(group, RELATION_PROPERTY, kind)
    parent = _parent(source)
    _take_out(copies)
    if parent is not None:
        parent.Group = [group if o is source else o for o in parent.Group]
    group.Group = [source] + [c for c in copies if c is not source]
    return group


def _parent(obj):
    getter = getattr(obj, "getParentGroup", None)
    try:
        return getter() if getter is not None else None
    except Exception:  # noqa: BLE001 - a deleted parent holds nothing
        return None


def _take_out(objs) -> None:
    for obj in objs:
        parent = _parent(obj)
        if parent is not None:
            parent.Group = [o for o in parent.Group if o is not obj]


# ------------------------------------------------------------------ ADR-DM-001 point 3: moved out is independent


def group_source(group, members=None):
    """The member the group's copies are made from: the one whose own source is not in the group."""
    members = list(group.Group) if members is None else members
    for member in members:
        if source_of(member) not in members:
            return member
    return None


def _snapshot(doc, source, name: str):
    """A hidden, fixed copy of `source`'s shape: what a detached copy is made from from now on."""
    frozen = doc.addObject("Part::Feature", name)
    frozen.Shape = source.Shape.copy()
    frozen.Label = f"{source.Label} (fixed)"
    frozen.Visibility = False
    home = part_above(source)
    if home is not None:  # F-21-3: its shape has the numbers of that part
        put_in(home, frozen)
    return frozen


def detach(doc, member, group, members_before) -> list:
    """`member` has left `group`: it no longer follows the group, the rest stay linked. Returns changed objects.

    A copy that leaves is made from a fixed copy of the source's shape. When the source leaves, the copies left
    behind are made from one fixed copy of it, which stays in the group as their hidden source. A group with one
    member left dissolves into a plain body in the group's place.
    """
    changed = []
    source = group_source(group, members_before)
    remaining = [m for m in group.Group if m is not member]
    if member is source:
        copies = [m for m in remaining if source_of(m) is source]
        if copies:
            frozen = _snapshot(doc, source, f"{source.Name}Fixed")
            for copy in copies:
                setattr(copy, copy_link(copy), frozen)
                changed.append(copy)
            if len(copies) > 1:
                group.Group = [frozen] + remaining
            changed.append(frozen)
    elif source is not None and source_of(member) is source:
        setattr(member, copy_link(member), _snapshot(doc, source, f"{member.Name}Source"))
        changed.append(member)
    if len(group.Group) <= 1:
        changed.extend(dissolve(doc, group))
    return changed


def dissolve(doc, group) -> list:
    """Replace `group` by its members in its parent and delete it."""
    members = list(group.Group)
    parent = _parent(group)
    group.Group = []
    if parent is not None:
        parent.Group = [x for o in parent.Group for x in (members if o is group else [o])]
    doc.removeObject(group.Name)
    return members


def detach_moved(doc, before: dict) -> list:
    """After a regroup: every object that `before` ({name: (object, group, members)}) had in a relation group
    and that is no longer in it is detached."""
    changed, gone = [], set()
    for obj, group, members in before.values():
        if group is None or id(group) in gone or group_of(obj) is group:
            continue
        name = group.Name
        changed.extend(detach(doc, obj, group, members))
        if doc.getObject(name) is None:  # BUG-3993: dissolved and deleted; a deleted object cannot be read
            gone.add(id(group))  # dissolved: the other members it held are plain bodies now
    return changed


def moved_out(doc, before: dict) -> dict:
    """BUG-3625 (R508): where the members a native tree drag took out of relation groups went.

    `before` is {group name: [member names]} as the groups were before the drag. Returns {target: [names]} for
    every member no longer in its group, as CAD.GROUP.ASSIGN takes it: the name of the folder it sits in now, "/"
    at the top level, or None when it went anywhere else (into a body or a part), which no regroup can replay.
    """
    plan: dict = {}
    for group_name, members in before.items():
        group = doc.getObject(group_name)
        now = {o.Name for o in getattr(group, "Group", ()) or ()} if group is not None else set()
        for name in members:
            obj = doc.getObject(name)
            if obj is None or name in now:
                continue
            parent = _parent(obj)
            if parent is None:
                target = "/"
            elif getattr(parent, "TypeId", "") == GROUP_TYPE:
                target = parent.Name  # an internal name addresses one folder exactly
            else:
                target = None
            names = plan.setdefault(target, [])
            if name not in names:
                names.append(name)
    return plan
