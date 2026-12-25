# SPDX-License-Identifier: LGPL-2.1-or-later
"""Match checks FoamCAD runs on its own pairs before a hand-off (hand-off spec part 1, F5).

One check per pair kind, on the stored geometric signatures of the two sides (type, area, centroid,
normal, radius), so it runs on a bare interpreter:

  cyclic              equal face count; every face of A, moved by the transform, lands on a face of B:
                      same type, area within 1 %, centroid within tolerance, normal parallel
                      (`validate._match_under`, the periodic gate's own matcher).
  cyclicNonConformal  total areas within 1 %; A moved by the transform lands on B: the area centroid
                      within tolerance, every A face centroid on B's plane (planar sides), normals
                      parallel. No face-count rule. The outline is judged by these signature facts; the
                      exact edge outline is not compared (no kernel here).
  slidingInterface    coincident; both sides are surfaces of revolution about the zone axis (planes
                      square to it, curved faces with a radius, the radii of A found on B); areas within
                      1 %; area centroids coincide.
  mapped /            coincident: area centroids within tolerance, areas within 1 %, and the sides on
  regionInterface     different parents (volume regions, else bodies).

Every pair also obeys the table rules (`pair_rule_failures`): both sides exist and are named, they are
two different surfaces that share no face, and a surface is a side of at most one pair.

The result is a dict stored on the pair (`InterfacePair.check`): status "passed" or "failed", the
method, the reason for a failure, the measured values, and -- added by `check_interface` -- the revision
and a fingerprint of what was checked, so `check_status` can say "stale" once the sides change. A check
never refuses anything itself: a failed pair is saved; the publish gate is the one that stops it.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import replace

from .region import SurfaceType
from .validate import (
    PAIR_AREA_TOLERANCE,
    PERIODIC_LENGTH_TOLERANCE,
    _area_centroid,
    _cross,
    _dot,
    _match_under,
    _rotate,
    _sub,
    _unit,
    periodic_transform,
)

#: Normals within this of parallel (1 - |cos|) count as parallel.
NORMAL_TOLERANCE = 1e-6
#: Normals of a surface of revolution's planes must be within this of the axis (1 - |cos|).
AXIS_TOLERANCE = 1e-4

_REVOLUTION_TYPES = {SurfaceType.PLANE, SurfaceType.CYLINDER, SurfaceType.CONE, SurfaceType.SPHERE,
                     SurfaceType.TORUS, SurfaceType.REVOLUTION}


# ---------------------------------------------------------------- transforms


def _vec(value, what: str) -> tuple:
    try:
        out = tuple(float(v) for v in value)
    except (TypeError, ValueError):
        raise ValueError(f"{what} must be three numbers; got {value!r}") from None
    if len(out) != 3 or not all(math.isfinite(v) for v in out):
        raise ValueError(f"{what} must be three finite numbers; got {list(value)!r}")
    return out


def normalise_transform(raw) -> dict | None:
    """A transform in the frozen form (unit axis, floats), or None; ValueError for a malformed one."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"a transform is a mapping with a 'type'; got {raw!r}")
    kind = raw.get("type")
    if kind == "coincident":
        return {"type": "coincident"}
    if kind == "translational":
        return {"type": "translational", "separationVector": list(_vec(raw.get("separationVector"),
                                                                       "separationVector"))}
    if kind == "rotational":
        axis = _unit(_vec(raw.get("rotationAxis"), "rotationAxis"))
        if axis is None:
            raise ValueError("rotationAxis is the zero vector")
        angle = raw.get("rotationAngleDegrees")
        if isinstance(angle, bool) or not isinstance(angle, (int, float)) or not math.isfinite(angle):
            raise ValueError(f"rotationAngleDegrees must be a finite number; got {angle!r}")
        return {"type": "rotational", "rotationCentre": list(_vec(raw.get("rotationCentre"), "rotationCentre")),
                "rotationAxis": [round(x, 12) for x in axis], "rotationAngleDegrees": float(angle)}
    raise ValueError(f"unknown transform type {kind!r}; expected coincident, translational or rotational")


def from_periodic(found: dict | None) -> dict | None:
    """`validate.periodic_transform`'s result in the frozen transform form."""
    if found is None:
        return None
    if found["type"] == "translation":
        return {"type": "translational", "separationVector": list(found["vector"])}
    return {"type": "rotational", "rotationCentre": list(found["axis_point"]),
            "rotationAxis": list(found["axis_direction"]), "rotationAngleDegrees": found["angle_deg"]}


def invert(transform: dict | None) -> dict | None:
    """The transform taking side B back onto side A (for a swap)."""
    if transform is None or transform["type"] == "coincident":
        return transform
    if transform["type"] == "translational":
        return {"type": "translational", "separationVector": [-v + 0.0 for v in transform["separationVector"]]}
    return {**transform, "rotationAngleDegrees": -transform["rotationAngleDegrees"] + 0.0}


def point_map(transform: dict | None):
    if transform is None or transform["type"] == "coincident":
        return lambda p: tuple(p)
    if transform["type"] == "translational":
        v = transform["separationVector"]
        return lambda p: tuple(p[i] + v[i] for i in range(3))
    origin, axis = transform["rotationCentre"], transform["rotationAxis"]
    angle = math.radians(transform["rotationAngleDegrees"])
    return lambda p: tuple(o + r for o, r in zip(origin, _rotate(_sub(p, origin), axis, angle)))


def normal_map(transform: dict | None):
    if transform is None or transform["type"] != "rotational":
        return lambda n: tuple(n)
    axis, angle = transform["rotationAxis"], math.radians(transform["rotationAngleDegrees"])
    return lambda n: _rotate(n, axis, angle)


def zone_axis(direction) -> tuple | None:
    """A rotating zone's axis as stored (F4): unit length, its largest component positive (so +z, not -z,
    for a zone about z, whichever way the axis was picked). None for the zero vector."""
    axis = _unit(tuple(float(c) for c in direction))
    if axis is None:
        return None
    if max(axis, key=abs) < 0.0:
        axis = tuple(-c for c in axis)
    return tuple(round(c, 12) + 0.0 for c in axis)


def sector_count(transform: dict | None, tol: float = 1e-6) -> int | None:
    """F21: whole sectors in a turn (360 / angle) for a rotational transform, else None."""
    if not transform or transform["type"] != "rotational":
        return None
    angle = abs(transform["rotationAngleDegrees"])
    if angle <= 0.0:
        return None
    n = 360.0 / angle
    return int(round(n)) if abs(n - round(n)) <= tol * max(1.0, n) and round(n) >= 2 else None


def _mean_normal(sigs):
    if any(s.normal is None for s in sigs):
        return None
    return _unit(tuple(sum(s.area * s.normal[i] for s in sigs) for i in range(3)))


def infer_transform(sigs_a, sigs_b) -> dict | None:
    """The transform taking A onto B: face by face where that fits, else from the sides' totals.

    Face by face is `validate.periodic_transform`. From totals: opposite mean normals give the
    translation between the area centroids; non-parallel ones a rotation about the line both mean planes
    share (as the periodic gate builds it), turning A's centroid onto B's.
    """
    sigs_a, sigs_b = list(sigs_a), list(sigs_b)
    found = from_periodic(periodic_transform(sigs_a, sigs_b))
    if found is not None or not sigs_a or not sigs_b:
        return found
    if sum(s.area for s in sigs_a) <= 0.0 or sum(s.area for s in sigs_b) <= 0.0:
        return None
    ca, cb = _area_centroid(sigs_a), _area_centroid(sigs_b)
    na, nb = _mean_normal(sigs_a), _mean_normal(sigs_b)
    if na is None or nb is None:
        return None
    u = _cross(na, nb)
    axis = _unit(u)
    if axis is None:
        if _dot(na, nb) < 0.0:
            return {"type": "translational", "separationVector": [round(x, 9) for x in _sub(cb, ca)]}
        return None
    ha, hb = _dot(na, ca), _dot(nb, cb)
    uu = _dot(u, u)
    left, right = _cross(nb, u), _cross(u, na)
    origin = tuple((ha * left[i] + hb * right[i]) / uu for i in range(3))
    va, vb = _sub(ca, origin), _sub(cb, origin)
    va = _sub(va, tuple(axis[i] * _dot(va, axis) for i in range(3)))
    vb = _sub(vb, tuple(axis[i] * _dot(vb, axis) for i in range(3)))
    angle = math.atan2(_dot(axis, _cross(va, vb)), _dot(va, vb))
    return {"type": "rotational", "rotationCentre": [round(x, 9) for x in origin],
            "rotationAxis": [round(x, 12) for x in axis], "rotationAngleDegrees": round(math.degrees(angle), 9)}


# ---------------------------------------------------------------- checks


def default_tolerance(sigs) -> float:
    """The periodic gate's length tolerance: 1e-3 of the side's size (square root of its area)."""
    area = sum(s.area for s in sigs)
    return PERIODIC_LENGTH_TOLERANCE * area ** 0.5 if area > 0.0 else 0.0


def _distance(p, q) -> float:
    d = _sub(p, q)
    return _dot(d, d) ** 0.5


def _result(kind, method, tolerance, reason=None, **measured) -> dict:
    out = {"status": "failed" if reason else "passed", "kind": kind, "method": method,
           "reason": reason, "tolerance": round(tolerance, 12)}
    out.update({k: (round(v, 12) if isinstance(v, float) else v) for k, v in measured.items()})
    return out


def _areas(sigs_a, sigs_b) -> dict:
    area_a, area_b = sum(s.area for s in sigs_a), sum(s.area for s in sigs_b)
    scale = max(area_a, area_b)
    return {"areaA": area_a, "areaB": area_b,
            "areaRelError": abs(area_a - area_b) / scale if scale > 0.0 else 0.0}


def _area_reason(measured) -> str | None:
    if measured["areaRelError"] > PAIR_AREA_TOLERANCE:
        return (f"the side areas {measured['areaA']:.6g} and {measured['areaB']:.6g} are "
                f"{measured['areaRelError']:.2%} apart, beyond the {PAIR_AREA_TOLERANCE:.0%} tolerance")
    return None


def _parallel(n, m, tol=NORMAL_TOLERANCE) -> bool:
    n, m = _unit(n), _unit(m)
    return bool(n and m) and abs(abs(_dot(n, m)) - 1.0) <= tol


def _check_cyclic(sigs_a, sigs_b, transform, tolerance):
    measured = {**_areas(sigs_a, sigs_b), "faceCountA": len(sigs_a), "faceCountB": len(sigs_b)}
    if len(sigs_a) != len(sigs_b):
        return transform, (f"the sides have {len(sigs_a)} and {len(sigs_b)} faces; a conformal cyclic pair "
                           f"matches face for face"), measured
    if transform is None:
        transform = from_periodic(periodic_transform(sigs_a, sigs_b))
        if transform is None:
            return None, ("no translation or rotation maps side A's faces onto side B's (type, area, "
                          "centroid and normal, face by face)"), measured
    worst = _match_under(sigs_a, sigs_b, point_map(transform), normal_map(transform), tolerance)
    if worst is None:
        return transform, ("a face of side A, moved by the transform, lands on no face of side B of the "
                           "same type and area with its centroid within tolerance and its normal parallel"), measured
    measured["maxDeviation"] = worst
    return transform, _area_reason(measured), measured


def _plane_of(sigs):
    """(unit normal, offset) when every face is planar and parallel, else None."""
    if not sigs or any(s.surface_type is not SurfaceType.PLANE or s.normal is None for s in sigs):
        return None
    n = _unit(sigs[0].normal)
    if n is None or any(not _parallel(s.normal, n) for s in sigs):
        return None
    c = _area_centroid(sigs)
    return n, _dot(n, c)


def _check_non_conformal(sigs_a, sigs_b, transform, tolerance):
    measured = _areas(sigs_a, sigs_b)
    if transform is None:
        transform = infer_transform(sigs_a, sigs_b)
        if transform is None:
            return None, "no translation or rotation takes side A's outline onto side B's", measured
    reason = _area_reason(measured)
    if reason:
        return transform, reason, measured
    pm, nm = point_map(transform), normal_map(transform)
    offset = _distance(pm(_area_centroid(sigs_a)), _area_centroid(sigs_b))
    worst = offset
    plane = _plane_of(sigs_b)
    if plane is not None:
        n, h = plane
        for s in sigs_a:
            worst = max(worst, abs(_dot(n, pm(s.centroid)) - h))
            if s.normal is not None and not _parallel(nm(s.normal), n):
                measured["maxDeviation"] = worst
                return transform, "side A's faces, moved by the transform, are not parallel to side B's plane", measured
    measured["maxDeviation"] = worst
    if worst > tolerance:
        return transform, (f"side A, moved by the transform, is {worst:.6g} from side B (tolerance "
                           f"{tolerance:.6g})"), measured
    return transform, None, measured


def _check_sliding(sigs_a, sigs_b, transform, tolerance, zone_axis):
    measured = _areas(sigs_a, sigs_b)
    if transform is not None and transform["type"] != "coincident":
        return transform, "a sliding interface's sides are coincident; its transform must be coincident", measured
    transform = {"type": "coincident"}
    if zone_axis is None:
        return transform, "the rotating zone has no axis; set it on the zone before the pair can be checked", measured
    axis = _unit(zone_axis)
    radii = {"A": [], "B": []}
    for label, sigs in (("A", sigs_a), ("B", sigs_b)):
        for s in sigs:
            if s.surface_type not in _REVOLUTION_TYPES:
                return transform, (f"side {label} has a {s.surface_type.value} face, which is not a surface "
                                   f"of revolution about the zone axis"), measured
            if s.surface_type is SurfaceType.PLANE:
                if s.normal is None or abs(abs(_dot(_unit(s.normal), axis)) - 1.0) > AXIS_TOLERANCE:
                    return transform, (f"side {label} has a plane that is not square to the zone axis, so it "
                                       f"is not a surface of revolution about that axis"), measured
            elif s.radius is None:
                return transform, f"side {label} has a curved face with no recorded radius", measured
            else:
                radii[label].append(s.radius)
    for r in radii["A"]:
        if not any(abs(r - q) <= tolerance for q in radii["B"]):
            return transform, f"side A has radius {r:.6g}, which side B does not (tolerance {tolerance:.6g})", measured
    if radii["A"]:
        measured["radiusA"], measured["radiusB"] = max(radii["A"]), max(radii["B"])
    reason = _area_reason(measured)
    if reason:
        return transform, reason, measured
    measured["maxDeviation"] = _distance(_area_centroid(sigs_a), _area_centroid(sigs_b))
    if measured["maxDeviation"] > tolerance:
        return transform, (f"the sides do not coincide: their centres are {measured['maxDeviation']:.6g} apart "
                           f"(tolerance {tolerance:.6g})"), measured
    return transform, None, measured


def _parents(sigs):
    return {s.parent_body for s in sigs if s.parent_body}


def _check_coincident(sigs_a, sigs_b, transform, tolerance, parents):
    measured = _areas(sigs_a, sigs_b)
    if transform is not None and transform["type"] != "coincident":
        return transform, "a mapped or region-interface pair is coincident; its transform must be coincident", measured
    transform = {"type": "coincident"}
    parent_a, parent_b = parents
    if parent_a is not None and parent_b is not None:
        measured["parentsVerified"] = True
        if parent_a == parent_b:
            return transform, f"both sides belong to the same volume ({parent_a}); an interface joins two", measured
    else:
        bodies_a, bodies_b = _parents(sigs_a), _parents(sigs_b)
        measured["parentsVerified"] = bool(bodies_a and bodies_b)
        if bodies_a and bodies_a == bodies_b and len(bodies_a) == 1:
            return transform, (f"both sides are faces of {next(iter(bodies_a))}; an interface joins two "
                               f"bodies"), measured
    reason = _area_reason(measured)
    if reason:
        return transform, reason, measured
    measured["maxDeviation"] = _distance(_area_centroid(sigs_a), _area_centroid(sigs_b))
    if measured["maxDeviation"] > tolerance:
        return transform, (f"the sides do not overlap: their centres are {measured['maxDeviation']:.6g} apart "
                           f"(tolerance {tolerance:.6g})"), measured
    return transform, None, measured


_METHOD = {"cyclic": "faceByFace", "cyclicNonConformal": "outlineArea",
           "slidingInterface": "coaxialRevolution", "mapped": "coincident", "regionInterface": "coincident"}


def check_pair(kind, sigs_a, sigs_b, *, transform=None, tolerance=None, zone_axis=None,
               parents=(None, None)) -> tuple[dict, dict | None]:
    """F5 for one pair: (result, transform). The transform is the one given, or the one the check found.

    `kind` may be legacy (read as `foammesh_defaults.LEGACY_KIND`). `tolerance` defaults to the periodic
    gate's 1e-3 of side A's size. `zone_axis`: the rotating zone's axis (slidingInterface).
    `parents`: the parent volumes recorded on the pair (mapped / regionInterface).
    """
    from .foammesh_defaults import canonical_kind  # noqa: PLC0415 - foammesh_defaults imports region only

    kind = canonical_kind(kind)
    sigs_a, sigs_b = list(sigs_a), list(sigs_b)
    tol = float(tolerance) if tolerance is not None else default_tolerance(sigs_a)
    for label, sigs in (("A", sigs_a), ("B", sigs_b)):
        if not sigs:
            return _result(kind, _METHOD[kind], tol, f"side {label} carries no geometric signature in this "
                           f"revision, so nothing could be compared"), transform
    if kind == "cyclic":
        transform, reason, measured = _check_cyclic(sigs_a, sigs_b, transform, tol)
    elif kind == "cyclicNonConformal":
        transform, reason, measured = _check_non_conformal(sigs_a, sigs_b, transform, tol)
    elif kind == "slidingInterface":
        transform, reason, measured = _check_sliding(sigs_a, sigs_b, transform, tol, zone_axis)
    else:
        transform, reason, measured = _check_coincident(sigs_a, sigs_b, transform, tol, parents)
    return _result(kind, _METHOD[kind], tol, reason, **measured), transform


# ---------------------------------------------------------------- the table rules


def _interfaces(table):
    return [r for r in table.regions.values() if r.is_interface and r.pair is not None]


def pair_rule_failures(table, revision) -> dict:
    """{interface sem_id: [reasons]} for every pair that breaks a table rule (F5, "every pair")."""
    failures: dict = {}
    count: dict = {}
    for region in _interfaces(table):
        for side in set(region.pair.sides):
            count[side] = count.get(side, 0) + 1
    for region in _interfaces(table):
        pair, reasons = region.pair, []
        for label, side_id in (("A", pair.side_a), ("B", pair.side_b)):
            side = table.regions.get(side_id)
            if side is None:
                reasons.append(f"side {label} ({side_id}) is not in the model")
            elif not side.export_name:
                reasons.append(f"side {label} has no export name")
            elif count.get(side_id, 0) > 1:
                reasons.append(f"side {label} ({side.display_name!r}) is a side of more than one pair")
        if pair.side_a == pair.side_b:
            reasons.append("both sides are the same surface")
        elif pair.side_a in table.regions and pair.side_b in table.regions:
            a = table.memberships.get((pair.side_a, revision))
            b = table.memberships.get((pair.side_b, revision))
            if a and b and set(a.members) & set(b.members):
                reasons.append("the sides share a face; a face is one side of one pair")
        if pair.kind == "slidingInterface":
            zone = table.regions.get(pair.zone) if pair.zone else None
            if zone is None or zone.sem_id.kind.value != "volreg":
                reasons.append("a sliding interface names no rotating volume (zone)")
        if reasons:
            failures[region.sem_id] = reasons
    return failures


def placed(sig, frame):
    """`sig` moved by `frame`, a (point, direction) pair of maps into the world; None leaves it as it is."""
    if frame is None:
        return sig
    point, direction = frame
    return replace(sig, centroid=point(sig.centroid), bbox=None,
                   normal=None if sig.normal is None else direction(sig.normal))


def side_signatures(table, side_id, revision, frames=None) -> list:
    """The signatures of a side's faces, in the world. They are stored in the frame of each face's body; `frames`
    (`cad.partdesign.member_frames`) gives the frame by object name, None when every body stands in the world.

    F-11-11: `frames.live` gives the face as it is now; an Undo or a formula moves it without a command that stores it."""
    membership = table.memberships.get((side_id, revision))
    if not membership:
        return []
    if frames is None:
        return list(membership.signatures.values())
    live = getattr(frames, "live", {}.get)
    return [placed(live(str(key)) or sig, frames(str(key).split("#", 1)[-1].rsplit(".", 1)[0]))
            for key, sig in membership.signatures.items()]


def fingerprint(table, region, revision, frames=None) -> str:
    """What a check depends on: the sides' signatures, the kind, transform, tolerance and zone axis."""
    pair = region.pair
    sides = []
    for side_id in pair.sides:
        sides.append(sorted((s.surface_type.value, round(s.area, 6), [round(c, 6) for c in s.centroid])
                            for s in side_signatures(table, side_id, revision, frames)))
    zone = table.regions.get(pair.zone) if pair.zone else None
    blob = json.dumps({"sides": sides, "kind": pair.kind, "transform": pair.transform,
                       "tolerance": pair.match_tolerance,
                       "axis": list(zone.axis) if zone is not None and zone.axis else None}, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def check_interface(table, region, revision, rule_failures=None, frames=None) -> tuple[dict, dict | None]:
    """F5 for one interface region of `table`: (check to store on the pair, transform to store)."""
    pair = region.pair
    zone = table.regions.get(pair.zone) if pair.zone else None
    result, transform = check_pair(
        pair.kind, side_signatures(table, pair.side_a, revision, frames),
        side_signatures(table, pair.side_b, revision, frames),
        transform=pair.transform, tolerance=pair.match_tolerance,
        zone_axis=zone.axis if zone is not None else None, parents=(pair.parent_a, pair.parent_b))
    rules = (rule_failures if rule_failures is not None else pair_rule_failures(table, revision)).get(region.sem_id)
    if rules:
        result["status"] = "failed"
        result["reason"] = "; ".join(rules + ([result["reason"]] if result["reason"] else []))
    result["revision"] = str(revision)
    return result, transform


def check_status(table, region, revision, frames=None) -> str | None:
    """The pair's check state now: "passed", "failed", "stale" (the sides or settings changed), or None."""
    pair = region.pair
    if pair is None or not pair.check:
        return None
    if pair.check.get("fingerprint") != fingerprint(table, region, revision, frames):
        return "stale"
    return pair.check.get("status")


def refresh_check(table, region, revision, rule_failures=None, frames=None) -> dict:
    """Run F5 on an interface region and store the result on its pair, with the transform it found and,
    for a rotational periodic pair, its sector count (F21). Returns the stored check."""
    import dataclasses  # noqa: PLC0415

    from .foammesh_defaults import canonical_kind  # noqa: PLC0415

    result, transform = check_interface(table, region, revision, rule_failures, frames)
    pair = region.pair
    if transform is not None:
        pair = dataclasses.replace(pair, transform=transform)
    if canonical_kind(pair.kind) in ("cyclic", "cyclicNonConformal"):
        pair = dataclasses.replace(pair, sector_count=sector_count(pair.transform) or pair.sector_count)
    region.pair = pair
    result["fingerprint"] = fingerprint(table, region, revision, frames)
    region.pair = dataclasses.replace(pair, check=result)
    return result
