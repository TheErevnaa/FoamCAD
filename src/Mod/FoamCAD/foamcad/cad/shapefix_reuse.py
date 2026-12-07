# SPDX-License-Identifier: LGPL-2.1-or-later
"""``Part.ShapeFix.FixSmallFace`` per call (BUG-670).

History: FoamCAD's wrapper built its C++ object with a raw ``new`` that nothing freed, so FoamCAD reused one
fixer. A reused fixer keeps its ``ShapeBuild_ReShape`` context across ``init`` calls and every heal that removes
a small face added its replacements to it (~465 live heap blocks per heal on a chipped box, ~1,770 per Q19
repetition on the airliner). The Part wrapper is now handle-owned (``ShapeFix_FixSmallFacePyImp.cpp`` PyInit
calls ``setHandle``), so a fresh fixer per call is freed with its context when the Python object goes away.
"""

from __future__ import annotations


def fix_small_faces(shape, precision: float, max_tolerance: float):
    """``FixSmallFace`` of *shape* at the given precision/ceiling; the fixed shape."""
    import Part  # noqa: PLC0415

    fixer = Part.ShapeFix.FixSmallFace()
    fixer.init(shape)
    fixer.Precision = precision
    fixer.MaxTolerance = max_tolerance
    fixer.perform()
    return fixer.shape()
