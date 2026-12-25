# SPDX-License-Identifier: LGPL-2.1-or-later
"""The review a repair reports before it is applied (III.4(3), 3.8).

A geometry-changing prep operation, run as a preview (DRY_RUN) or for real,
attaches one `prep_review` artifact: what changed, how far, how much material,
and what is still wrong. The numbers are the repair's own measurements, the
same ones its tolerance check used, so the review cannot disagree with the
verdict.

A *finding* here is one connected piece of changed material (a plug that filled
a bore, a sliver ledge that was shaved off), measured against the other side's
surface. That is the unit a person reviews: "this 1.2 mm bore was filled, the
wall moved 0.6 mm, 4.5 mm3 of material". A repair that moved no material
(orientation, same-domain merge) reports one `topology_only` finding.

The kernel is imported lazily so the schema and the summary helpers run on a
bare interpreter.
"""

from __future__ import annotations

SCHEMA = "foamcad.prep-review.v1"

#: At most this many changed pieces are itemised; the rest are summed.
MAX_FINDINGS = 24

#: Blocking and warning diagnostics that a repair leaves behind are "unresolved".
_UNRESOLVED = ("blocking_error", "warning")


def _round(value: float) -> float:
    return round(float(value), 9)


def _sample_points(piece) -> list:
    points = [v.Point for v in piece.Vertexes]
    for face in piece.Faces:
        try:
            deflection = max(face.BoundBox.DiagonalLength * 0.1, 1e-3)
            mesh = list(face.tessellate(deflection)[0])
            points += mesh[:: max(1, len(mesh) // 48)]
        except Exception:  # noqa: BLE001 - vertices alone still bound it
            pass
        try:  # a planar cap tessellates to its boundary; its interior is where the wall moved
            u0, u1, v0, v1 = face.ParameterRange
            for i in range(1, 6):
                for j in range(1, 6):
                    u, v = u0 + (u1 - u0) * i / 6.0, v0 + (v1 - v0) * j / 6.0
                    if face.isPartOfDomain(u, v):
                        points.append(face.valueAt(u, v))
        except Exception:  # noqa: BLE001
            pass
    return points


def points_on(shape, box) -> list:
    """Points that lie on the faces of `shape` that reach into `box`: their vertices, points along their edges
    and a grid on each (`farthest`)."""
    points = []
    for face in shape.Faces:
        if not face.BoundBox.intersect(box):
            continue
        points += [v.Point for v in face.Vertexes]
        for edge in face.Edges:
            try:
                points += edge.discretize(Number=9)
            except Exception:  # noqa: BLE001 - a degenerated edge has no curve
                continue
        try:
            u0, u1, v0, v1 = face.ParameterRange
            for i in range(1, 8):
                for j in range(1, 8):
                    u, v = u0 + (u1 - u0) * i / 8.0, v0 + (v1 - v0) * j / 8.0
                    if face.isPartOfDomain(u, v):
                        points.append(face.valueAt(u, v))
        except Exception:  # noqa: BLE001 - fewer points only mean more exact measurements
            continue
    return points


def farthest(points, reference, on_reference) -> float:
    """The largest distance from *points* to *reference*: the same number as measuring every point, in less time.

    BUG-4914: each exact distance walks the whole body (4 ms on a plate with 81 holes), and the Defeature of
    54 of them measured 39 420 points: 158 of its 166 s. A point is never farther from the reference
    than from any one point on it (`on_reference`), so the points are measured from the largest such bound down
    and the rest are left out once their bound is no more than the distance already found.
    """
    import Part  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    from .wrap_kernel import _nearest  # noqa: PLC0415

    if not points:
        return 0.0
    if on_reference:
        bounds = _nearest(np.array([tuple(p) for p in points]), np.array([tuple(p) for p in on_reference]))
    else:
        bounds = np.full(len(points), np.inf)
    worst = 0.0
    for k in np.argsort(-bounds):
        if bounds[k] <= worst:
            break
        try:
            worst = max(worst, reference.distToShape(Part.Vertex(points[k]))[0])
        except Exception:  # noqa: BLE001
            continue
    return worst


def change_regions(before, after) -> list[dict] | None:
    """The connected pieces of material a repair added or removed.

    None when the kernel could not difference the two shapes (the caller then
    reports the whole-shape figures only, which is honest about the gap).
    """
    import Part  # noqa: PLC0415

    try:
        added = list(after.cut(before).Solids)
        removed = list(before.cut(after).Solids)
    except Exception:  # noqa: BLE001 - overlapping or non-manifold input
        return None
    pieces = []
    for kind, solids, reference_shape in (
        ("material_added", added, before), ("material_removed", removed, after),
    ):
        if not solids:
            continue
        reference = Part.makeCompound(list(reference_shape.Faces))
        on_reference = points_on(reference, Part.makeCompound(solids).BoundBox)
        for piece in solids:
            try:
                volume = abs(float(piece.Volume))
            except Exception:  # noqa: BLE001
                continue
            if volume <= 1e-12:
                continue
            worst = farthest(_sample_points(piece), reference, on_reference)
            centre = piece.CenterOfMass
            pieces.append({
                "kind": kind,
                "deviation_mm": _round(worst),
                "volume_change_mm3": _round(volume if kind == "material_added" else -volume),
                "centre": [round(float(centre.x), 6), round(float(centre.y), 6), round(float(centre.z), 6)],
            })
    return pieces


def summarize(pieces: list[dict] | None, topology_changed: bool) -> list[dict]:
    """Number the pieces, itemise the worst, and fold the rest into one row."""
    if pieces is None:
        return []
    ordered = sorted(pieces, key=lambda p: (-p["deviation_mm"], -abs(p["volume_change_mm3"])))
    shown = ordered[:MAX_FINDINGS]
    findings = [dict(p, id="F%d" % n) for n, p in enumerate(shown, start=1)]
    rest = ordered[MAX_FINDINGS:]
    if rest:
        findings.append({
            "id": "F%d" % (len(findings) + 1),
            "kind": "more",
            "count": len(rest),
            "deviation_mm": max(p["deviation_mm"] for p in rest),
            "volume_change_mm3": _round(sum(p["volume_change_mm3"] for p in rest)),
        })
    if not findings and topology_changed:
        findings.append({"id": "F1", "kind": "topology_only", "deviation_mm": 0.0,
                         "volume_change_mm3": 0.0})
    return findings


def unresolved(shape, entity: str, *, interference: bool = True) -> list[dict]:
    """The blocking and warning diagnostics still present in `shape`."""
    from . import diagnose  # noqa: PLC0415

    try:
        solids = len(shape.Solids)
        found = diagnose.analyze(shape, entity, interference=interference and 1 < solids <= 60)
    except Exception as exc:  # noqa: BLE001 - a check that cannot run is itself unresolved
        return [{"id": "REVIEW.CHECK_FAILED", "severity": "warning",
                 "explanation": "the post-repair check could not run: %s" % exc}]
    out = []
    for finding in found.findings:
        if finding.severity.value in _UNRESOLVED:
            out.append({
                "id": finding.finding_id,
                "severity": finding.severity.value,
                "explanation": finding.explanation,
            })
    return out


def material_moved(findings, deviation_mm, v_before, v_after) -> list:
    """D-B049-3: a "topology only" finding is wrong when the volume changed (booleans can miss a sliver) or the
    wall moved (a thin wedge within the result's tolerance): it becomes one finding with the measured deviation and
    the whole-body volume change (pure)."""
    if [f.get("kind") for f in findings] != ["topology_only"]:
        return findings
    change = None if v_before is None or v_after is None else v_after - v_before
    by_volume = change is not None and abs(change) > 1e-9 * max(1.0, abs(v_before)) + 1e-7
    if not by_volume and (deviation_mm or 0.0) <= 1e-7:
        return findings
    kind = ("material_added" if change > 0 else "material_removed") if by_volume else "material_changed"
    return [{"id": "F1", "kind": kind, "deviation_mm": _round(deviation_mm or 0.0),
             "volume_change_mm3": _round(change or 0.0)}]


def build(*, operation: str, target: str, before, after, deviation_mm: float,
          budget_mm: float | None, topology_changed: bool,
          findings: list[dict] | None = None, notes: list[str] | None = None) -> dict:
    """The review payload for one repair, before its verdict is known."""
    if findings is None:
        findings = summarize(change_regions(before, after), topology_changed)
    try:
        # Sum the solids: a loose face in a compound adds a spurious term to Volume.
        from ..cad.volume import report_volume  # noqa: PLC0415 - BUG-257: OffsetSurface solids

        v_before = sum(abs(report_volume(x)) for x in before.Solids) if before.Solids else None
        v_after = sum(abs(report_volume(x)) for x in after.Solids) if after.Solids else None
    except Exception:  # noqa: BLE001
        v_before = v_after = None
    change = None if v_before is None or v_after is None else _round(v_after - v_before)
    findings = material_moved(findings, deviation_mm, v_before, v_after)
    return {
        "schema": SCHEMA,
        "operation": operation,
        "target": target,
        "max_deviation_mm": _round(deviation_mm),
        "budget_mm": budget_mm,
        "volume_before_mm3": None if v_before is None else _round(v_before),
        "volume_after_mm3": None if v_after is None else _round(v_after),
        "volume_change_mm3": change,
        "findings": findings,
        "unresolved": unresolved(after, target),
        "notes": list(notes or []),
        "original_retained": target,
        "verdict": "pending",
        "result": None,
        "committed": False,
    }
