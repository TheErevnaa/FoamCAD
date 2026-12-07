# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4102: the region surfaces Draw derives from a sketch (``Sketch_Surface``), once a feature consumes the sketch.

No FoamApp or Part import, so the feature handlers that call it load in plain CPython as well."""

from __future__ import annotations


def _same_object(left, right):
    """The same document object, across independently created Python wrappers."""
    return (left is not None and right is not None and getattr(left, "Name", None) == getattr(right, "Name", None)
            and getattr(getattr(left, "Document", None), "Name", None)
            == getattr(getattr(right, "Document", None), "Name", None))


def hide_region_surfaces(sketch) -> list:
    """BUG-4102: hide the shown region surfaces derived from `sketch` (Draw's pull targets, not imprints) once a
    feature consumes it. Left shown, the flat face sat inside the solid: its outline was drawn over the faces as a
    line, and wherever a hole opened the solid the grey face showed through (BUG-4103). Returns the names hidden."""
    hidden = []
    for user in getattr(sketch, "InList", None) or ():
        if (_same_object(getattr(user, "SourceSketch", None), sketch) and getattr(user, "Base", None) is None
                and getattr(user, "Visibility", False)):
            user.Visibility = False
            hidden.append(user.Name)
    return hidden


def consumed_region_surfaces(document) -> list:
    """BUG-4102: the shown region surfaces whose sketch a feature already consumes (a model saved before the
    consuming feature hid them): their sketch has a user that is neither one of its derived objects nor the Body or
    Part it sits in."""
    found = []
    for obj in getattr(document, "Objects", None) or ():
        sketch = getattr(obj, "SourceSketch", None)
        if sketch is None or getattr(obj, "Base", None) is not None or not getattr(obj, "Visibility", False):
            continue
        if any(getattr(user, "SourceSketch", None) is None and getattr(user, "MergedSource", None) is None
               and getattr(user, "TypeId", "") not in ("PartDesign::Body", "App::Part")
               for user in getattr(sketch, "InList", None) or ()):
            found.append(obj)
    return found
