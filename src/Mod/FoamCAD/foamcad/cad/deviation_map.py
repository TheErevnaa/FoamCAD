# SPDX-License-Identifier: LGPL-2.1-or-later
"""Deviation colour map data (PLAN-021 A4-07). Nothing here writes; it reads a CAD.SURFACE.DEVIATION report.

The report's ``colour_map`` holds equal bands from 0 to ``scale_top_mm`` (twice the tolerance when one is
given, else the largest distance) and the target samples ``[face, x, y, z, distance]``. Each band takes the
curvature map's blue-to-red ramp at its middle, so with a tolerance the tolerance sits in green, under it is
blue and over it runs yellow to red. A vertex of the display mesh takes the band of the nearest sample on
its own face.

Honesty (BUG-2423, lane 2A): a capped reading is a lower bound ("sparse") and nothing sampled is "not
measured" (None), never 0.0.
"""

from __future__ import annotations

from .curvature_map import NO_VALUE, colour


def _top(report) -> float:
    top = ((report.get("colour_map") or {}).get("scale_top_mm")) or 0.0
    return float(top) if top > 0 else 1.0


def _edges(report):
    bands = ((report.get("colour_map") or {}).get("bands") or {}).get("target_to_reference") or []
    return [(row["from_mm"], row["to_mm"], row["count"]) for row in bands]


def band_colours(count: int) -> list:
    """RGB of each of *count* bands: the ramp at the band's middle."""
    return [colour((i + 0.5) / count, 0.0, 1.0) for i in range(count)]


def band_of(distance, report) -> int | None:
    """Index of the band *distance* falls in (the last band is open), None for no value."""
    if distance is None:
        return None
    edges = _edges(report)
    count = len(edges) or 1
    return min(count - 1, max(0, int(float(distance) / (_top(report) / count))))


def evidence(report) -> str:
    """'measured', 'sparse' (a capped lower bound) or 'not measured'."""
    capped = bool((report.get("coverage") or {}).get("capped"))
    if report.get("max_mm") is None or report.get("evidence") == "not_measured":
        return "not measured"
    return "sparse" if capped else "measured"


def legend(report) -> dict:
    """The legend: min / max / tolerance, each band's range, colour and count, and the evidence word."""
    direction = (report.get("directions") or {}).get("target_to_reference") \
        or next(iter((report.get("directions") or {}).values()), {})
    edges = _edges(report)
    colours = band_colours(len(edges)) if edges else []
    tolerance = report.get("tolerance_mm")
    return {
        "evidence": evidence(report),
        "min_mm": direction.get("min") if direction else None,
        "max_mm": report.get("max_mm"),
        "tolerance_mm": tolerance,
        "status": report.get("status"),
        "scale_top_mm": (report.get("colour_map") or {}).get("scale_top_mm"),
        "bands": [{"from_mm": low, "to_mm": high, "count": n, "rgb": rgb,
                   "within_tolerance": None if tolerance is None else (high is not None and high <= tolerance)}
                  for (low, high, n), rgb in zip(edges, colours)],
        "on_target": bool((report.get("colour_map") or {}).get("samples")),
        "sample_stride": (report.get("colour_map") or {}).get("sample_stride", 1),
    }


def _mm(value) -> str:
    return "—" if value is None else "%.4g mm" % value


def legend_text(info: dict) -> str:
    """The legend as one or two lines for the panel."""
    if info["evidence"] == "not measured":
        return "Deviation: not measured (no point was sampled); no map is drawn."
    word = "max ≥ %s (sparse: a capped, lower-bound reading)" % _mm(info["max_mm"]) \
        if info["evidence"] == "sparse" else "max %s" % _mm(info["max_mm"])
    text = "Deviation: min %s, %s" % (_mm(info["min_mm"]), word)
    if info["tolerance_mm"] is not None:
        text += ", tolerance %s (%s)" % (_mm(info["tolerance_mm"]), info["status"] or "?")
        text += "\nColours: blue under, green at the tolerance, yellow to red over; red from %s." % _mm(
            info["scale_top_mm"])
    else:
        text += "\nColours: blue 0, green %s, red %s and over." % (
            _mm((info["scale_top_mm"] or 0.0) / 2.0), _mm(info["scale_top_mm"]))
    if not info["on_target"]:
        text += "\nNo map on the target: a point-list reference is measured from the points only."
    elif info["sample_stride"] > 1:
        text += "\nMap from every %d-th sample." % info["sample_stride"]
    return text


def vertex_colours(report, face_vertices: dict, face_offset: int = 0) -> dict:
    """{face index (1-based, of the shown object): [RGB per vertex]} from the nearest sample on that face.

    *face_vertices* is {face: [(x, y, z), ...]} in the report's coordinates; *face_offset* maps the report's
    target face 1 to the shown object's face ``1 + face_offset`` (a single picked face). A face with no
    sample gets the no-value grey.
    """
    import numpy as np  # noqa: PLC0415

    samples = (report.get("colour_map") or {}).get("samples") or []
    by_face = {}
    for face, x, y, z, d in samples:
        by_face.setdefault(int(face) + face_offset, []).append((x, y, z, d))
    count = len(_edges(report)) or 1
    colours = band_colours(count)
    out = {}
    for face, points in face_vertices.items():
        mine = by_face.get(face)
        if not mine or not points:
            out[face] = [NO_VALUE] * len(points)
            continue
        where = np.array([row[:3] for row in mine], dtype=float)
        values = [row[3] for row in mine]
        rows = []
        for p in np.asarray(points, dtype=float):
            nearest = int(((where - p) ** 2).sum(axis=1).argmin())
            band = band_of(values[nearest], report)
            rows.append(NO_VALUE if band is None else colours[band])
        out[face] = rows
    return out
