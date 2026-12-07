# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3883 (D16): the element a pick names, also when it names it through an assembly component.

"Hinge.Shaft.Edge1" is an edge of the part a component links to; the link has no own Shape, so it is read through
the link path. Kept apart from the handlers so the GUI can ask without doing geometry itself (Test/test_layering).
"""

from __future__ import annotations


def picked_element(obj, sub: str):
    """The shape of `sub` ("Edge5", or a path through a component such as "Shaft.Edge1") on `obj`."""
    if "." in sub or not hasattr(obj, "Shape"):
        import Part  # noqa: PLC0415

        return Part.getShape(obj, sub, needSubElement=True)
    return obj.Shape.getElement(sub)
