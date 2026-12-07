# SPDX-License-Identifier: LGPL-2.1-or-later
"""Find the pairs a model can prove (hand-off spec part 1, F11), on stored face signatures only.

Candidates are faces (a reference, its body and its `GeometricSignature`). Per surface type, faces whose
areas agree within 1 % are tried two by two:

  coincident     two faces of different bodies whose centroids meet within tolerance, normals parallel;
  translational  the centroid difference, when the outward normals are opposite and B faces away
                 along the move (two faces facing each other across a gap are a near miss);
  rotational     the rotation `validate.periodic_transform` builds for the two faces, when it turns A's
                 outward normal onto B's opposite and B faces away along the turn (the two sides of a
                 sector face away from each other),
                 and, when an axis is given, about that axis.

Face pairs that share one transform (and one pair of bodies) are grouped into one proposal whose sides
are face sets. Each proposal is then proven by the F5 check of its kind (`pair_checks.check_pair`) and
kept only when that check passes:

  periodic  `cyclic` when the face-by-face match passes, else `cyclicNonConformal` when the outline and
            area match; a rotation whose 360 / angle is not whole is kept with a warning (not blocked);
  coincident `mapped` between bodies of different region type, `regionInterface` otherwise.

Pure: no kernel. The caller supplies the candidates (the unpaired, unclassified boundary faces).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from . import pair_checks
from .validate import PAIR_AREA_TOLERANCE, _cross, _dot, _sub, _unit, periodic_transform

#: Digits kept when transforms are compared for grouping (mm and degrees).
_KEY_DIGITS = 4


@dataclass(frozen=True)
class Candidate:
    """One face the search may pair: its reference ("Obj.FaceN"), its body, and its signature."""

    ref: str
    body: str
    sig: object


def _close_area(a, b) -> bool:
    return abs(a.area - b.area) <= PAIR_AREA_TOLERANCE * max(a.area, b.area)


def _unit_or_none(v):
    return _unit(v) if v is not None else None


def _canonical_axis(axis):
    """The axis with its first non-zero component positive, and whether it was flipped."""
    for c in axis:
        if abs(c) > 1e-12:
            return (tuple(axis), False) if c > 0 else (tuple(-x + 0.0 for x in axis), True)
    return tuple(axis), False


def _key(transform) -> tuple:
    r = lambda v: tuple(round(x, _KEY_DIGITS) + 0.0 for x in v)  # noqa: E731
    if transform["type"] == "coincident":
        return ("coincident",)
    if transform["type"] == "translational":
        return ("translational", r(transform["separationVector"]))
    axis = transform["rotationAxis"]
    centre = transform["rotationCentre"]
    foot = tuple(centre[i] - axis[i] * _dot(centre, axis) for i in range(3))  # the axis point nearest 0
    return ("rotational", r(axis), r(foot), round(transform["rotationAngleDegrees"], _KEY_DIGITS))


def _orient(a, b, transform):
    """(a, b, transform) put in one direction, so B->A and A->B face pairs group together."""
    if transform["type"] == "translational":
        v = transform["separationVector"]
        _, flipped = _canonical_axis(v)
        if flipped:
            return b, a, pair_checks.invert(transform)
        return a, b, transform
    if transform["type"] == "rotational":
        axis, flipped = _canonical_axis(transform["rotationAxis"])
        angle = transform["rotationAngleDegrees"] * (-1.0 if flipped else 1.0)
        out = {**transform, "rotationAxis": list(axis), "rotationAngleDegrees": angle}
        if angle < 0.0:
            return b, a, pair_checks.invert(out)
        return a, b, out
    return (a, b, transform) if (a.body, a.ref) <= (b.body, b.ref) else (b, a, transform)


def face_transform(a, b, axis=None):
    """The transform taking face `a` onto face `b`, or None (the three rules in the module text)."""
    sa, sb = a.sig, b.sig
    tol = pair_checks.default_tolerance([sa])
    na, nb = _unit_or_none(sa.normal), _unit_or_none(sb.normal)
    gap = _sub(sb.centroid, sa.centroid)
    if a.body != b.body and _dot(gap, gap) ** 0.5 <= tol:
        if na is None or nb is None or abs(abs(_dot(na, nb)) - 1.0) <= 1e-6:
            return {"type": "coincident"}
        return None
    if na is None or nb is None:
        return None
    found = pair_checks.from_periodic(periodic_transform([sa], [sb]))
    if found is None:
        return None
    if found["type"] == "translational":
        # Opposite normals, and B facing away along the move: two faces facing each other across a gap
        # are a near miss, not the two ends of a periodic domain.
        if _dot(na, nb) > -1.0 + 1e-6 or _dot(found["separationVector"], nb) <= 0.0:
            return None
        return found
    moved = pair_checks.normal_map(found)(na)
    if _dot(_unit(moved), nb) > -1.0 + 1e-6:
        return None
    sense = 1.0 if found["rotationAngleDegrees"] >= 0.0 else -1.0
    travel = _cross(found["rotationAxis"], _sub(sb.centroid, found["rotationCentre"]))
    if sense * _dot(travel, nb) <= 0.0:
        return None
    if axis is not None:
        point, direction = axis
        d = _unit(direction)
        if d is None or abs(abs(_dot(d, found["rotationAxis"])) - 1.0) > 1e-6:
            return None
        off = _sub(found["rotationCentre"], point)
        off = _sub(off, tuple(d[i] * _dot(off, d) for i in range(3)))
        if _dot(off, off) ** 0.5 > tol:
            return None
    return found


def _proposal_id(kind, refs_a, refs_b) -> str:
    blob = "|".join([kind, ",".join(sorted(refs_a)), ",".join(sorted(refs_b))])
    return "prop_" + hashlib.sha1(blob.encode("utf-8")).hexdigest()[:12]


def _prove(group, transform, body_types):
    """The proposal for one group of face pairs, or None when F5 refuses it."""
    side_a = sorted({p[0] for p in group}, key=lambda c: c.ref)
    side_b = sorted({p[1] for p in group}, key=lambda c: c.ref)
    sigs_a, sigs_b = [c.sig for c in side_a], [c.sig for c in side_b]
    body_a, body_b = side_a[0].body, side_b[0].body
    tol = pair_checks.default_tolerance(sigs_a)
    warnings = []
    if transform["type"] == "coincident":
        type_a, type_b = body_types.get(body_a, "fluid"), body_types.get(body_b, "fluid")
        kind = "mapped" if type_a != type_b else "regionInterface"
        check, transform = pair_checks.check_pair(kind, sigs_a, sigs_b, transform=transform, tolerance=tol)
    else:
        kind = "cyclic"
        check, found = pair_checks.check_pair(kind, sigs_a, sigs_b, transform=transform, tolerance=tol)
        if check["status"] != "passed":
            kind = "cyclicNonConformal"
            check, found = pair_checks.check_pair(kind, sigs_a, sigs_b, transform=transform, tolerance=tol)
        transform = found
        if transform["type"] == "rotational" and pair_checks.sector_count(transform) is None:
            warnings.append(f"360 / {abs(transform['rotationAngleDegrees']):.6g} deg is not a whole number "
                            f"of sectors")
    if check["status"] != "passed":
        return None
    refs_a, refs_b = [c.ref for c in side_a], [c.ref for c in side_b]
    return {
        "id": _proposal_id(kind, refs_a, refs_b),
        "kind": kind,
        "sideA": refs_a,
        "sideB": refs_b,
        "bodyA": body_a,
        "bodyB": body_b,
        "transform": transform,
        "matchTolerance": tol,
        "sectorCount": pair_checks.sector_count(transform),
        "check": check,
        "warnings": warnings,
    }


def find_pairs(candidates, *, axis=None, body_types=None) -> list[dict]:
    """F11: every pair the candidates prove, as proposals (see the module text), in a stable order.

    `axis`: (point, direction) to limit rotations to that axis. `body_types`: {body: "fluid"|"solid"}
    (missing bodies read as fluid). A face is a side of at most one proposal; larger groups win.
    """
    body_types = dict(body_types or {})
    faces = sorted(candidates, key=lambda c: (c.body, c.ref))
    by_type: dict = {}
    for face in faces:
        if face.sig.area > 0.0:
            by_type.setdefault(face.sig.surface_type, []).append(face)
    groups: dict = {}
    for group in by_type.values():
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                if not _close_area(a.sig, b.sig):
                    continue
                transform = face_transform(a, b, axis)
                if transform is None:
                    continue
                a2, b2, transform = _orient(a, b, transform)
                key = (a2.body, b2.body, _key(transform))
                entry = groups.setdefault(key, {"transform": transform, "pairs": []})
                entry["pairs"].append((a2, b2))
    used: set = set()
    proposals = []
    for key in sorted(groups, key=lambda k: (-len(groups[k]["pairs"]), repr(k))):
        entry = groups[key]
        pairs = [p for p in entry["pairs"] if p[0].ref not in used and p[1].ref not in used]
        # one face, one partner: keep the first pairing of each face
        seen: set = set()
        clean = []
        for a, b in pairs:
            if a.ref in seen or b.ref in seen:
                continue
            seen.update((a.ref, b.ref))
            clean.append((a, b))
        if not clean:
            continue
        proposal = _prove(clean, entry["transform"], body_types)
        if proposal is None:
            continue
        used.update(proposal["sideA"] + proposal["sideB"])
        proposals.append(proposal)
    return sorted(proposals, key=lambda p: p["id"])

