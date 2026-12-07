# SPDX-License-Identifier: LGPL-2.1-or-later
"""The proxy of a linear or circular link array whose direction or axis is an edge (BUG-4037, PLAN-029 D3).

Draft's array stores a direction as a vector (``IntervalX``, ``Axis``/``Center``), so an array made along an edge
kept the edge's old direction when the edge was later turned or moved. ``EdgeArray`` keeps the edge as a link
(``AxisEdge``, ``Axis2Edge``; the array then depends on it and recomputes with it) and re-reads it before Draft
places the instances: a linear direction keeps its spacing (the interval's length), a circular axis takes the
edge's line, the axis of a circular edge or the axis of a cylindrical or conical face.

Persisted like ``fused_array.FusedArray``: a file names this class, so it reopens in FoamCAD only.
"""

from __future__ import annotations

import FoamApp
from draftobjects.array import Array

_TOL = 1e-9


def _element(link):
    """(object, sub-element) of a PropertyLinkSub value, or None."""
    if not link:
        return None
    obj, subs = link[0], list(link[1] or ())
    return (obj, subs[0]) if obj is not None and subs else None


def edge_line(link):
    """(unit direction, point) of the linked element in world coordinates, or None when it gives no line."""
    found = _element(link)
    if found is None:
        return None
    obj, sub = found
    element = obj.Shape.getElement(sub)
    if sub.startswith("Face"):
        surface = element.Surface
        if type(surface).__name__ in ("Cylinder", "Cone"):
            return FoamApp.Vector(surface.Axis).normalize(), FoamApp.Vector(surface.Center)
        return None
    curve = element.Curve.TypeId
    if curve == "Part::GeomLine":
        start, end = element.Vertexes[0].Point, element.Vertexes[-1].Point
        return (end - start).normalize(), FoamApp.Vector(start)
    if curve == "Part::GeomCircle":
        return FoamApp.Vector(element.Curve.Axis).normalize(), FoamApp.Vector(element.Curve.Center)
    return None


def _set_if_changed(obj, prop, value):
    if (getattr(obj, prop) - value).Length > _TOL:
        setattr(obj, prop, value)


class EdgeArray(Array):
    """Draft's link array, with ``AxisEdge`` / ``Axis2Edge`` re-read on every recompute."""

    def attach(self, obj):
        super().attach(obj)
        self.add_edge_properties(obj)

    @staticmethod
    def add_edge_properties(obj):
        for name, tip in (("AxisEdge", "Edge or face whose line is the direction (linear) or axis (circular); "
                                       "followed on recompute"),
                          ("Axis2Edge", "Straight edge whose direction is the second direction of a grid")):
            if name not in obj.PropertiesList:
                obj.addProperty("App::PropertyLinkSub", name, "FoamCAD", tip)

    def onDocumentRestored(self, obj):
        super().onDocumentRestored(obj)
        self.add_edge_properties(obj)

    def follow_edges(self, obj):
        """Write the linked edges' current lines into the Draft vectors (no-op when none is linked)."""
        if obj.ArrayType == "ortho":
            for link, prop in ((getattr(obj, "AxisEdge", None), "IntervalX"),
                               (getattr(obj, "Axis2Edge", None), "IntervalY")):
                line = edge_line(link)
                if line is not None:
                    length = getattr(obj, prop).Length
                    _set_if_changed(obj, prop, line[0] * length)
        elif obj.ArrayType == "polar":
            line = edge_line(getattr(obj, "AxisEdge", None))
            if line is not None:
                _set_if_changed(obj, "Axis", line[0])
                _set_if_changed(obj, "Center", line[1])

    def execute(self, obj):
        self.follow_edges(obj)
        return super().execute(obj)
