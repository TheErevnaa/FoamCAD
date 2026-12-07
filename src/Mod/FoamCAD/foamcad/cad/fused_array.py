# SPDX-License-Identifier: LGPL-2.1-or-later
"""Draft's array with FoamCAD's fuse of the copies (BUG-2506).

Draft fuses the copies of a fused array in one ``multiFuse``. OCCT fails that when every copy passes through the
pattern axis on a flat face (a spoke whose end face holds the axis): it raised "Bnd_Box is void" and the pattern
could not be built. ``FusedArray`` lets Draft place the copies and fuses them with ``pattern_ext.fuse_copies``.
"""

from __future__ import annotations

from draftobjects.array import Array

from .pattern_ext import fuse_copies


class _Unfused:
    """`obj` as Draft's buildShape sees it: Fuse reads false, and the compound it assigns is fused here instead."""

    def __init__(self, obj):
        object.__setattr__(self, "_obj", obj)

    def __getattr__(self, name):
        return False if name == "Fuse" else getattr(self._obj, name)

    def __setattr__(self, name, value):
        # BUG-3941: a surface's copies stay a compound; there is no solid to fuse
        if name == "Shape" and len(value.childShapes()) > 1 and value.Solids:
            value = fuse_copies(value.childShapes())
        setattr(self._obj, name, value)


class FusedArray(Array):
    def buildShape(self, obj, pl, pls):
        if not getattr(obj, "Fuse", False):
            return super().buildShape(obj, pl, pls)
        return super().buildShape(_Unfused(obj), pl, pls)
