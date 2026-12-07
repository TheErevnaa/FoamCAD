# SPDX-License-Identifier: LGPL-2.1-or-later
"""Exact coordinate-frame and anchor math for native component placement."""


def world_placement(obj):
    """Resolve a component pose through its unique assembly ownership chain."""
    if getattr(obj, "TypeId", "") not in ("App::Link", "Assembly::AssemblyLink"):
        getter = getattr(obj, "getGlobalPlacement", None)
        if callable(getter):
            return getter()
    pose = obj.Placement
    seen = {id(obj)}
    current = obj
    while True:
        owners = [parent for parent in getattr(current, "InList", ())
                  if getattr(parent, "TypeId", "") == "Assembly::AssemblyObject"
                  and current in getattr(parent, "Group", ())]
        if not owners:
            return pose
        if len(owners) != 1 or id(owners[0]) in seen:
            raise ValueError("ambiguous or cyclic assembly ancestry")
        current = owners[0]
        seen.add(id(current))
        pose = current.Placement * pose


#: The frames a Move / Place is measured in (the spec's enum reads this table).
FRAMES = ("Local", "World", "Reference")


def frame_placement(target, frame, reference=None, placement_type=None, vector_type=None,
                    rotation_type=None):
    """Return the selected frame in world coordinates."""
    if frame == "Local":
        return world_placement(target) * target.Placement.inverse()
    if frame == "World":
        return placement_type(vector_type(), rotation_type())
    if frame == "Reference":
        if reference is None or reference is target:
            raise ValueError("Reference frame requires a different existing object")
        if getattr(reference, "Document", None) is not getattr(target, "Document", None):
            raise ValueError("Reference frame must belong to the active document")
        return world_placement(reference)
    raise ValueError(f"frame must be {', '.join(FRAMES[:-1])}, or {FRAMES[-1]}")


def anchor_in_frame(world_pose, frame_pose, anchor_local):
    """Coordinates of a target-local anchor in a selected frame."""
    return frame_pose.inverse().multVec(world_pose.multVec(anchor_local))


def placed_at_anchor(target, frame_pose, coordinates, anchor_local,
                     angle=None, axis=None, relative=False, placement_type=None,
                     rotation_type=None):
    """Return local Placement with the chosen anchor at exact frame XYZ.

    A relative turn uses an axis of the selected frame and rotates around the
    anchor, leaving its requested world position fixed.
    """
    parent = world_placement(target) * target.Placement.inverse()
    current = world_placement(target)
    world_anchor = frame_pose.multVec(coordinates)
    world_rotation = current.Rotation
    if angle is not None:
        if relative:
            delta = rotation_type(frame_pose.Rotation.multVec(axis), angle)
            world_rotation = delta * world_rotation
        else:
            world_rotation = frame_pose.Rotation * rotation_type(axis, angle)
    world_base = world_anchor - world_rotation.multVec(anchor_local)
    return parent.inverse() * placement_type(world_base, world_rotation)
