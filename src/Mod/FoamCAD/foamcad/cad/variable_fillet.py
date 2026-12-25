"""SM-61: a fillet whose radius runs through stations along each edge.

`Part::Fillet` stores one ``(edge, r1, r2)`` triple per edge, a linear radius
from start to end. OCCT's blend takes any number of ``(parameter, radius)``
stations per edge (``BRepFilletAPI_MakeFillet::Add(UandR, E)``), which the
FoamCAD core patch exposes as ``Shape.makeFillet([(edge, [(u, r), ...]), ...])``.
`VariableFillet` keeps the stations as fractions of each edge's length, so they
mean the same thing on any edge, and converts them to edge parameters when it
builds.
"""

from __future__ import annotations

from .face_links import listed, unrecorded


def laws(shape, edges, stations):
    """``[(edge, [(parameter, radius), ...]), ...]`` for `shape`'s 1-based
    `edges`, with `stations` ``[(fraction of length, radius mm), ...]`` from
    the edge's first vertex to its last."""
    out = []
    for index in edges:
        edge = shape.Edges[index - 1]
        out.append((edge, [(edge.getParameterByLength(at * edge.Length), radius)
                           for at, radius in stations]))
    return out


class VariableFillet:
    """Base's edges `Edges` blended through `StationAt` / `StationRadius`."""

    @staticmethod
    def setup(obj, base, edges, stations):
        group = "Fillet"
        obj.addProperty("App::PropertyLink", "Base", group, "The solid to blend")
        obj.addProperty("App::PropertyIntegerList", "Edges", group, "1-based edges of Base")
        obj.addProperty("App::PropertyFloatList", "StationAt", group,
                        "Station positions, as fractions of each edge's length from its first vertex")
        obj.addProperty("App::PropertyFloatList", "StationRadius", group, "Radius at each station, mm")
        obj.Base, obj.Edges = base, [int(i) for i in edges]
        obj.StationAt = [float(at) for at, _ in stations]
        obj.StationRadius = [float(r) for _, r in stations]
        obj.Proxy = VariableFillet()

    def execute(self, obj):
        if len(obj.StationAt) != len(obj.StationRadius) or len(obj.StationAt) < 2:
            raise ValueError("StationAt and StationRadius need the same length, at least 2")
        listed(obj, obj.Base, "Edges", "Edge")
        shape = obj.Base.Shape
        where = ", ".join(f"Edge{i}" for i in obj.Edges)
        try:
            result = shape.makeFillet(laws(shape, obj.Edges, list(zip(obj.StationAt, obj.StationRadius))))
        except Exception as exc:  # noqa: BLE001 - OCCT reports a refused blend by raising
            raise ValueError(f"OCCT could not blend {where} of {obj.Base.Name} with radii "
                             f"{min(obj.StationRadius):g} to {max(obj.StationRadius):g} mm: {exc}") from exc
        if result.isNull() or len(result.Solids) != 1 or not result.isValid() or not result.Volume > 0.0:
            raise ValueError(f"the variable blend of {where} of {obj.Base.Name} is not one valid solid "
                             f"({len(result.Solids)} solid(s), valid={result.isValid()})")
        obj.Shape = result

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        if unrecorded(obj, "Edges", obj.Base):
            listed(obj, obj.Base, "Edges", "Edge")

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass
