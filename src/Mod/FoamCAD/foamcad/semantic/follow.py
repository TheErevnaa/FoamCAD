# SPDX-License-Identifier: LGPL-2.1-or-later
"""Names after an edit no command told of (F-11-27): are they still in place, and was a body only moved?"""

from __future__ import annotations

import math

from .reconcile import POSITION_TOL_MM, _exactly_equal, _signature_kind


def in_place(memberships, after) -> bool:
    """Whether every named face is still where it was and every named body still there."""
    bodies = {reference.rsplit(".", 1)[0] for reference in after}
    for membership in memberships:
        for member in membership.members:
            key = str(member)
            if not member.subelement:
                if key not in bodies:
                    return False
                continue
            old = membership.signatures.get(key)
            if old is None or key not in after or not _exactly_equal(old, after[key]):
                return False
    return True


def moved_as_one(memberships, after) -> dict:
    """`{member: [member]}` for the named faces of a body without element names that was moved: all have their kinds,
    sizes and distances from each other, somewhere else."""
    held: dict = {}  # {"doc#Object": {member: signature}}
    for membership in memberships:
        for key, signature in membership.signatures.items():
            held.setdefault(key.rsplit(".", 1)[0], {})[key] = signature
    found = {}
    for faces in held.values():
        pairs = [(old, after.get(key)) for key, old in faces.items()]
        if any(now is None or now.origins or not _signature_kind(old, now) for old, now in pairs):
            continue
        (first, first_now), rest = pairs[0], pairs[1:]
        if all(abs(math.dist(first.centroid, old.centroid) - math.dist(first_now.centroid, now.centroid))
               <= POSITION_TOL_MM for old, now in rest):
            found.update({key: [key] for key in faces})
    return found
