# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-11-28: what the faces of a body come from, for the names of regions.

The element name of a face, read by `face_follow`, without what only modified the face: it stays the same when a feature
below is suppressed, comes back or gets another size. A face without such a name has no origins; its number is none.
"""

from __future__ import annotations

import re

from .face_follow import ancestors, misnamed, name_of

#: Their faces come in the same order whatever the sizes (param.lineage); there a number says which face it is.
_FIXED = ("Part::Box", "Part::Cylinder")
#: The end of a Draft is the drafted face, tilted; its name says that it was made from that face.
_TILTED = re.compile(r";:G\d*;DFT;[^;]*")


def face_origins(obj, shape, references) -> list:
    """For each of `references` ("Face3"): (its origins, whether no other face of the body has one of them).

    "^" marks an origin that counts only when no face has it without the mark: the end of a Pull is the pulled face,
    unless that face is still there. A face that a feature closed anew (Fill) has a name without a source: no origins."""
    nothing = [((), False)] * len(references)
    if not hasattr(shape, "getElementMappedName"):
        return nothing  # a build without element names, or a test double
    if shape.ElementMapSize:
        if misnamed(shape):
            return nothing
    elif getattr(obj.getLinkedObject() if hasattr(obj, "getLinkedObject") else obj, "TypeId", "") not in _FIXED:
        return nothing
    found = []
    for reference in references:
        named = not shape.ElementMapSize or shape.getElementMappedName(reference) not in ("", None, reference)
        name = name_of(shape, reference) if named else ""
        own = {o for o in ancestors(name, False) if not o.endswith(";")} if name else set()
        moved = {_TILTED.sub("", o) for o in ancestors(name)} if own else set()
        found.append((*sorted(own), *sorted("^" + o for o in moved - own)))
    faces: dict = {}
    for origins in found:
        for origin in origins:
            faces[origin] = faces.get(origin, 0) + 1
    return [(origins, bool(origins) and all(faces[o] == 1 for o in origins)) for origins in found]
