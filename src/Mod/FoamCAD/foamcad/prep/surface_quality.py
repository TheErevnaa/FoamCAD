# SPDX-License-Identifier: LGPL-2.1-or-later
"""Surface-quality analysis for CFD geometry prep (IA-A-12). Read-only.

Three questions a CFD engineer asks of imported surfaces before naming them:

  * **curvature** -- where is the surface tight? Principal curvatures sampled
    on a UV grid of each face; the smallest radius is where the surface needs
    the finest resolution, and a spike there often marks a bad patch.
  * **draft** -- how does each face sit against a pull direction? The angle
    between the face and that direction, sampled on the same grid, sorted
    into positive, negative and insufficient (steeper than the minimum
    either way, or straddling it).
  * **deviation** -- how far is this shape from a reference? Distance from
    sampled surface points to the reference: the same point-to-surface metric
    as the Inspection workbench, computed without adding an Inspection feature
    to the document, because an analysis must not change the model.

Nothing here writes: every function takes shapes and returns plain dicts.
"""

from __future__ import annotations

import math

#: UV samples per face side when the caller does not say.
DEFAULT_SAMPLES = 8
#: Minimum draft, in degrees, when the caller does not say.
DEFAULT_MIN_DRAFT_DEG = 1.0
KINDS = ("curvature", "draft", "deviation")


def _grid(face, samples: int):
    """(u, v, point) at cell centres of the face's UV box, inside its trim."""
    u0, u1, v0, v1 = face.ParameterRange
    cells = [(u0 + (u1 - u0) * (i + 0.5) / samples, v0 + (v1 - v0) * (j + 0.5) / samples)
             for i in range(samples) for j in range(samples)]
    try:
        # BUG-2558: one classifier for the whole grid (build 8); per cell it is rebuilt each time, 0.3-0.6 s on a
        # face with hundreds of wires
        inside = face.isPartOfDomain(cells)
    except TypeError:  # a build without the sequence form
        inside = [face.isPartOfDomain(u, v) for u, v in cells]
    for (u, v), keep in zip(cells, inside):
        if keep:
            yield u, v, face.valueAt(u, v)


def _xyz(point) -> list[float]:
    return [round(point.x, 6), round(point.y, 6), round(point.z, 6)]


def curvature(shape, samples: int = DEFAULT_SAMPLES) -> dict:
    """Principal curvatures (1/mm) per face, and the tightest radius overall."""
    faces = []
    tightest = None
    for index, face in enumerate(shape.Faces, start=1):
        worst, where, count = 0.0, None, 0
        for u, v, point in _grid(face, samples):
            try:
                k1, k2 = face.curvatureAt(u, v)
            except Exception:  # noqa: BLE001 - a singular point (a pole) has none
                continue
            count += 1
            k = max(abs(k1), abs(k2))
            if where is None or k > worst:
                worst, where = k, point
        radius = round(1.0 / worst, 6) if worst > 1e-12 else None
        faces.append({
            "face": f"Face{index}",
            "samples": count,
            "max_curvature": round(worst, 9),
            "min_radius_mm": radius,
            "at": _xyz(where) if where is not None else None,
        })
        if radius is not None and (tightest is None or radius < tightest["min_radius_mm"]):
            tightest = faces[-1]
    return {
        "samples_per_side": samples,
        "faces": faces,
        "min_radius_mm": tightest["min_radius_mm"] if tightest else None,
        "tightest_face": tightest["face"] if tightest else None,
    }


def draft(shape, pull, min_draft_deg: float = DEFAULT_MIN_DRAFT_DEG,
          samples: int = DEFAULT_SAMPLES) -> dict:
    """Draft angle (degrees) of each face against `pull`, classified.

    The angle is 90 degrees minus the angle between the outward normal and
    the pull: +90 faces along the pull, 0 is parallel to it (a vertical
    wall), -90 faces against it. A face is `positive` when every sample is
    at least `min_draft_deg`, `negative` when every sample is at most minus
    that, and `insufficient` otherwise.
    """
    x, y, z = (float(c) for c in pull)
    length = math.sqrt(x * x + y * y + z * z)
    if length < 1e-12:
        raise ValueError("the pull direction is a zero vector")
    x, y, z = x / length, y / length, z / length
    faces = []
    groups: dict[str, list[str]] = {"positive": [], "negative": [], "insufficient": []}
    for index, face in enumerate(shape.Faces, start=1):
        angles = []
        for u, v, _ in _grid(face, samples):
            n = face.normalAt(u, v)
            dot = max(-1.0, min(1.0, n.x * x + n.y * y + n.z * z))
            angles.append(math.degrees(math.asin(dot)))
        if not angles:
            continue
        low, high = min(angles), max(angles)
        if low >= min_draft_deg:
            kind = "positive"
        elif high <= -min_draft_deg:
            kind = "negative"
        else:
            kind = "insufficient"
        reference = f"Face{index}"
        groups[kind].append(reference)
        faces.append({"face": reference, "min_deg": round(low, 6),
                      "max_deg": round(high, 6), "class": kind})
    return {
        "pull": [round(x, 9), round(y, 9), round(z, 9)],
        "min_draft_deg": min_draft_deg,
        "samples_per_side": samples,
        "faces": faces,
        **groups,
    }


def deviation(shape, reference, samples: int = DEFAULT_SAMPLES) -> dict:
    """Distance (mm) from points sampled on `shape` to `reference`'s surface."""
    import Part  # noqa: PLC0415

    skin = Part.Compound(reference.Faces) if reference.Faces else reference
    distances = []
    worst, where = -1.0, None
    faces = []
    for index, face in enumerate(shape.Faces, start=1):
        face_worst = 0.0
        for _, _, point in _grid(face, samples):
            d = skin.distToShape(Part.Vertex(point))[0]
            distances.append(d)
            face_worst = max(face_worst, d)
            if d > worst:
                worst, where = d, point
        faces.append({"face": f"Face{index}", "max_mm": round(face_worst, 9)})
    if not distances:
        raise ValueError("no surface points could be sampled on the shape")
    return {
        "samples": len(distances),
        "samples_per_side": samples,
        "max_mm": round(worst, 9),
        "mean_mm": round(sum(distances) / len(distances), 9),
        "rms_mm": round(math.sqrt(sum(d * d for d in distances) / len(distances)), 9),
        "at": _xyz(where),
        "faces": faces,
    }
