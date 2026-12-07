# SPDX-License-Identifier: LGPL-2.1-or-later
"""Synthetic assembly generators for the §20.7 performance classes (RG6).

The corpus shall define small, medium, large, and very-large model classes
(§20.7), and RG6's evidence is measurements against them. Real large
assemblies are gigabytes of third-party CAD this corpus cannot ship; these
generators produce deterministic synthetic ones instead -- the same rule as
every other authored corpus class (artifact 5 §4), applied to scale rather
than to defects.

What a class contains is chosen to exercise the known hot paths, not to look
pretty: many distinct top-level solids (the `document_signatures` walk is
per-face across all of them), a mix of boxes and cylinders (planar and
cylindrical signatures), and congruent repeated parts (the reconciler's
uniqueness rule at scale). Every dimension is an integer; regeneration is
byte-stable.

**The class sizes are provisional and deliberately NOT thresholds.** §20.7
says quantitative thresholds are established from evidence and then frozen;
freezing them is RG6's eventual decision, and this module refuses to be it.
The sizes below only need to be far enough apart to expose scaling behaviour.

Import from a FoamCAD runtime:  from generate import CLASSES, build
"""

from __future__ import annotations

#: Provisional class sizes, in part count. NOT release thresholds (§20.7's
#: freeze happens at RG6's decision, from the measurements, not here).
CLASSES: dict[str, int] = {
    "small": 10,
    "medium": 100,
    "large": 1000,
    "very_large": 5000,
}


def build(doc, class_name: str) -> int:
    """Populate `doc` with the named class. Returns the part count.

    A grid of alternating boxes and cylinders, spaced so nothing touches:
    booleans are not the thing under measurement, face walks are. Repeated
    congruent parts are the point, not an accident -- a thousand identical
    brackets is what a real assembly looks like to the reconciler.
    """
    import Part  # noqa: PLC0415
    import FoamApp  # noqa: PLC0415

    try:
        count = CLASSES[class_name]
    except KeyError:
        raise ValueError(
            f"unknown class {class_name!r}; expected one of {sorted(CLASSES)}"
        ) from None

    columns = max(1, int(count ** 0.5))
    for index in range(count):
        row, col = divmod(index, columns)
        position = FoamApp.Vector(col * 30.0, row * 30.0, 0.0)
        if index % 2 == 0:
            shape = Part.makeBox(20.0, 15.0, 10.0, position)
        else:
            shape = Part.makeCylinder(
                8.0, 12.0, position + FoamApp.Vector(10.0, 7.0, 0.0)
            )
        obj = doc.addObject("Part::Feature", f"Part{index:05d}")
        obj.Shape = shape

    doc.recompute()
    return count
