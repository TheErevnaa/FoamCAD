# SPDX-License-Identifier: LGPL-2.1-or-later
"""D5 (R2-B4, R2-C2): curvature combs for the live readouts of Blend Curve and Match.

``edge_comb`` is the Style Spline comb (teeth pointing away from the centre of curvature) of an edge;
``seam_comb`` is that comb on the edge of a face that lies on a seam (the edge nearest the reference).
Both return the ``CAD.CURVE.STYLE`` comb dict (``samples`` with point, tip and curvature, ``scale``,
``max_curvature``) so one canvas drawing serves all three tools.
"""

from __future__ import annotations

from .curves import _t, norm
from .style_spline import auto_comb_scale, comb_tips, curvature_vector

COMB_TEETH = 40


def edge_comb(edge, samples: int = COMB_TEETH, comb_scale=None) -> dict:
    u0, u1 = edge.FirstParameter, edge.LastParameter
    points, kvecs, fractions = [], [], []
    for i in range(int(samples)):
        u = u0 + (u1 - u0) * i / (samples - 1)
        points.append(_t(edge.valueAt(u)))
        kvecs.append(curvature_vector(_t(edge.derivative1At(u)), _t(edge.derivative2At(u))))
        fractions.append(i / (samples - 1))
    kappas = [norm(k) for k in kvecs]
    used = comb_scale if comb_scale is not None else auto_comb_scale(kappas, edge.Length)
    tips = comb_tips(points, kvecs, used)
    return {"scale": used, "auto_scale": comb_scale is None, "max_curvature": max(kappas),
            "samples": [{"t": round(t, 9), "point": [round(c, 9) for c in p], "tip": [round(c, 9) for c in tip],
                         "curvature": round(k, 12)} for t, p, tip, k in zip(fractions, points, tips, kappas)]}


def seam_comb(face, reference_faces, samples: int = COMB_TEETH):
    """The comb of the edge of *face* nearest *reference_faces*, or None when the face has no usable edge."""
    import Part  # noqa: PLC0415

    ref = Part.Compound(list(reference_faces))
    best, gap = None, None
    for edge in face.Edges:
        if getattr(edge, "Degenerated", False) or edge.Length < 1e-9:
            continue
        mid = edge.valueAt(edge.FirstParameter + 0.5 * (edge.LastParameter - edge.FirstParameter))
        d = ref.distToShape(Part.Vertex(mid))[0]
        if gap is None or d < gap:
            best, gap = edge, d
    if best is None:
        return None
    comb = edge_comb(best, samples)
    comb["seam_gap_mm"] = round(gap, 9)
    return comb
