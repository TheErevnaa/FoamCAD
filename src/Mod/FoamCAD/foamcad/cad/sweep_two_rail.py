# SPDX-License-Identifier: LGPL-2.1-or-later
"""D5 (R2-m20, R2-B6, BUG-923): a true two-rail sweep, ``CAD.SURFACE.SWEEP2``.

The profile's chord (its first point to its last point) rides the two rails: at each station along the
rails (matched by arc-length fraction) the profile is rotated, scaled and moved so that its chord spans
rail 1's point to rail 2's point. The profile keeps its shape and is scaled in proportion to the rail
separation; a loft through the placed profiles is the surface. The distance from sampled rail points to
the surface is measured and a surface that leaves a rail by more than ``tolerance`` is refused.

A profile must start on rail 1 and end on rail 2 (within ``tolerance``); a reversed rail is named.
The result is a FeaturePython linking the profile and both rails, so editing any of them recomputes it.
"""

from __future__ import annotations

import json

from ..facade.envelope import OperationArtifact
from .curve_ext import _single_edge
from .curves import _Proxy, _element, _proxy_view, _resolve
from .handlers import GeometryError, _doc, _foamcad, _recompute, _record, _require
from .units import UnitError, to_mm

OP = "CAD.SURFACE.SWEEP2"
DEFAULT_STATIONS = 33
MAX_STATIONS = 200
#: Rail samples checked against the surface.
CHECK_SAMPLES = 41


def _edge_of(shape, obj):
    if not shape.Edges:
        raise GeometryError(f"{obj.Name} has no edge")
    return shape.Edges[0] if len(shape.Edges) == 1 else _single_edge(shape, obj)


def _at_fraction(edge, f):
    return edge.valueAt(edge.getParameterByLength(edge.Length * f))


def _profile_wire(shape, obj):
    import Part  # noqa: PLC0415

    wires = Part.sortEdges(shape.Edges)
    if len(wires) != 1:
        raise GeometryError(f"profile {obj.Name} is {len(wires)} separate curves; it must be one connected curve")
    return Part.Wire(wires[0])


def _ends(wire):
    vertexes = wire.OrderedVertexes
    return vertexes[0].Point, vertexes[-1].Point


def _turn(FoamApp, chord, span):
    """The shortest turn taking *chord*'s direction to *span*'s.

    BUG-4256: ``Rotation(chord, span)`` gave a NaN angle for two directions parallel up to round-off (the last
    station of the w14:19 sweep in the 30 deg X + 20 deg Z frame), and the loft through that section failed with
    StdFail_NotDone. The angle is taken from atan2 of the cross and dot products instead, which is exact there."""
    import math  # noqa: PLC0415

    c, s = FoamApp.Vector(chord).normalize(), FoamApp.Vector(span).normalize()
    axis = c.cross(s)
    sin, cos = axis.Length, c.dot(s)
    if sin < 1e-12:
        if cos > 0:
            return FoamApp.Rotation()
        axis = c.cross(FoamApp.Vector(1, 0, 0) if abs(c.x) < 0.9 else FoamApp.Vector(0, 1, 0))
    return FoamApp.Rotation(axis, math.degrees(math.atan2(sin, cos)))


def sweep2(profile, rail1, rail2, stations, tolerance):
    """(shape, report): the surface of *profile* riding *rail1* and *rail2*."""
    import Part  # noqa: PLC0415

    FoamApp = _foamcad()
    p0, p1 = _ends(profile)
    chord = p1 - p0
    if chord.Length < 1e-9:
        raise GeometryError("the profile is closed (its first and last points coincide); a two-rail sweep needs "
                            "an open profile whose ends sit on the two rails")
    a0, b0 = _at_fraction(rail1, 0.0), _at_fraction(rail2, 0.0)
    near = (p0 - a0).Length, (p1 - b0).Length
    if max(near) > tolerance:
        swapped = (p0 - b0).Length, (p1 - a0).Length
        if max(swapped) <= tolerance:
            raise GeometryError("the profile starts on rail 2 and ends on rail 1; swap the rails")
        a1, b1 = _at_fraction(rail1, 1.0), _at_fraction(rail2, 1.0)
        if (p0 - a1).Length <= tolerance or (p1 - b1).Length <= tolerance:
            raise GeometryError("the profile sits at the far end of a rail; reverse the rail so that both rails "
                                "start where the profile is")
        raise GeometryError(f"the profile must start on rail 1 and end on rail 2: its ends are {near[0]:.3g} mm "
                            f"and {near[1]:.3g} mm from the rail starts (tolerance {tolerance:g} mm)")
    sections = []
    for k in range(stations):
        f = k / (stations - 1)
        a, b = _at_fraction(rail1, f), _at_fraction(rail2, f)
        span = b - a
        if span.Length < 1e-9:
            raise GeometryError(f"the rails meet at {100 * f:.0f}% of their length; the profile would collapse. "
                                "End the sweep before the rails touch")
        section = profile.copy()
        section.translate(p0 * -1.0)
        section.transformShape(FoamApp.Placement(FoamApp.Vector(), _turn(FoamApp, chord, span)).toMatrix())
        scale = FoamApp.Matrix()
        scale.scale(span.Length / chord.Length, span.Length / chord.Length, span.Length / chord.Length)
        section.transformShape(scale)
        section.translate(a)
        sections.append(section)
    try:
        surface = Part.makeLoft(sections, False, False)
    except Exception as exc:  # noqa: BLE001 - OCC refuses an inconsistent set of sections
        raise GeometryError(f"the sections could not be lofted: {exc}") from None
    worst = 0.0
    for rail in (rail1, rail2):
        for point in rail.discretize(Number=CHECK_SAMPLES):
            worst = max(worst, surface.distToShape(Part.Vertex(point))[0])
    if worst > tolerance:
        raise GeometryError(f"the surface leaves a rail by {worst:.3g} mm (tolerance {tolerance:g} mm); raise "
                            "stations, or use rails that are smoother")
    return surface, {"stations": stations, "rail_deviation_mm": round(worst, 6),
                     "scale_range": [round((_at_fraction(rail2, 0) - _at_fraction(rail1, 0)).Length / chord.Length, 4),
                                     round((_at_fraction(rail2, 1) - _at_fraction(rail1, 1)).Length / chord.Length, 4)]}


class TwoRailSweepFeature(_Proxy):
    """FeaturePython: Profile, Rail1, Rail2 links, Stations, Tolerance, Report."""

    @staticmethod
    def setup(obj, profile, rail1, rail2, stations, tolerance):
        g = "TwoRailSweep"
        obj.addProperty("App::PropertyLinkSub", "Profile", g, "Profile curve (starts on rail 1, ends on rail 2)")
        obj.addProperty("App::PropertyLinkSub", "Rail1", g, "First rail")
        obj.addProperty("App::PropertyLinkSub", "Rail2", g, "Second rail")
        obj.addProperty("App::PropertyInteger", "Stations", g, "Placed profiles")
        obj.addProperty("App::PropertyFloat", "Tolerance", g, "Rail deviation limit (mm)")
        obj.addProperty("App::PropertyString", "Report", g, "Measured result (JSON, read-only)")
        obj.Profile, obj.Rail1, obj.Rail2 = profile, rail1, rail2
        obj.Stations, obj.Tolerance = stations, tolerance
        obj.setEditorMode("Report", 1)
        TwoRailSweepFeature(obj)

    def execute(self, obj):
        if obj.Profile is None or obj.Rail1 is None or obj.Rail2 is None:
            return
        pobj, psubs = obj.Profile
        r1, s1 = obj.Rail1
        r2, s2 = obj.Rail2
        profile = _profile_wire(_element(pobj, psubs[0] if psubs and psubs[0] else ""), pobj)
        e1 = _edge_of(_element(r1, s1[0] if s1 and s1[0] else ""), r1)
        e2 = _edge_of(_element(r2, s2[0] if s2 and s2[0] else ""), r2)
        shape, report = sweep2(profile, e1, e2, int(obj.Stations), float(obj.Tolerance))
        obj.Shape = shape
        obj.Report = json.dumps(report, sort_keys=True)


def surface_sweep2(ctx) -> None:
    """CAD.SURFACE.SWEEP2 (R2-m20, R2-B6, BUG-923)."""
    params = ctx.command.params
    pobj, psub = _resolve(ctx, _require(ctx, "profile"), ("Edge",))
    r1, s1 = _resolve(ctx, _require(ctx, "rail1"), ("Edge",))
    r2, s2 = _resolve(ctx, _require(ctx, "rail2"), ("Edge",))
    if r1 is r2 and s1 == s2:
        raise GeometryError("rail1 and rail2 must be two different curves")
    if pobj in (r1, r2):
        raise GeometryError("the profile cannot be one of the rails")
    stations = int(params.get("stations", DEFAULT_STATIONS))
    if not 3 <= stations <= MAX_STATIONS:
        raise GeometryError(f"stations must be 3..{MAX_STATIONS}; got {stations}")
    try:
        tolerance = to_mm(params["tolerance"]) if params.get("tolerance") is not None else 0.05
    except UnitError as exc:
        raise GeometryError(f"tolerance: {exc}") from None
    if tolerance <= 0:
        raise GeometryError("tolerance must be above zero")
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "TwoRailSweep"))
    TwoRailSweepFeature.setup(obj, (pobj, [psub] if psub else []), (r1, [s1] if s1 else []),
                              (r2, [s2] if s2 else []), stations, tolerance)
    _proxy_view(obj)
    _recompute(ctx, obj)
    _record(ctx, obj)
    report = json.loads(obj.Report or "{}")
    report["object"] = obj.Name
    ctx.artifacts.append(OperationArtifact(kind="surface_sweep2", payload=report))


SWEEP2_HANDLERS = {OP: surface_sweep2}
