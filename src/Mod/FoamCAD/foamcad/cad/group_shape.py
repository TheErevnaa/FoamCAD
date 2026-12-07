# SPDX-License-Identifier: LGPL-2.1-or-later
"""The bodies of an App::Part as one shape (a structured STEP import's top-level group)."""
from __future__ import annotations


def group_shape(group):
    """The bodies of *group* (nested App::Part groups included) as one compound, in its frame.

    Hidden bodies count: an imported STEP's bodies stay visible only while a link needs them.
    Returns None when the group holds no body.
    """
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    pieces = []

    def walk(parent, frame):
        for child in getattr(parent, "Group", ()):
            if child.isDerivedFrom("App::Part"):
                walk(child, frame.multiply(child.Placement))
            elif child.isDerivedFrom("Part::Feature") and not child.Shape.isNull():
                piece = child.Shape.copy()
                piece.Placement = frame.multiply(piece.Placement)
                pieces.append(piece)

    walk(group, FoamApp.Placement())
    return Part.makeCompound(pieces) if pieces else None
