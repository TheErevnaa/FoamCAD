# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure arithmetic behind the datum, compare and draft-analysis tools (FT-15/17/18, CF-10).

No FoamCAD import: every function here takes and returns plain numbers, so the
tolerances and classifications are unit-testable in plain CPython.
"""

from __future__ import annotations

import math

from .number_text import list_number, split_list

#: A plane fit needs points that actually span a plane (relative to their extent).
_COLLINEAR = 1e-9


# ---------------------------------------------------------------- mean plane


def _sym_eigen(m):
    """Eigenvalues and eigenvectors of a symmetric 3x3 matrix (cyclic Jacobi)."""
    a = [list(map(float, row)) for row in m]
    v = [[1.0 if i == j else 0.0 for j in range(3)] for i in range(3)]
    for _ in range(60):
        off = abs(a[0][1]) + abs(a[0][2]) + abs(a[1][2])
        if off < 1e-30:
            break
        for p, q in ((0, 1), (0, 2), (1, 2)):
            if abs(a[p][q]) < 1e-300:
                continue
            theta = (a[q][q] - a[p][p]) / (2.0 * a[p][q])
            t = (1.0 if theta >= 0 else -1.0) / (abs(theta) + math.sqrt(theta * theta + 1.0))
            c = 1.0 / math.sqrt(t * t + 1.0)
            s = t * c
            for k in range(3):
                akp, akq = a[k][p], a[k][q]
                a[k][p], a[k][q] = c * akp - s * akq, s * akp + c * akq
            for k in range(3):
                apk, aqk = a[p][k], a[q][k]
                a[p][k], a[q][k] = c * apk - s * aqk, s * apk + c * aqk
            for k in range(3):
                vkp, vkq = v[k][p], v[k][q]
                v[k][p], v[k][q] = c * vkp - s * vkq, s * vkp + c * vkq
    values = [a[i][i] for i in range(3)]
    vectors = [[v[k][i] for k in range(3)] for i in range(3)]
    return values, vectors


def fit_plane(points) -> dict:
    """Least-squares (orthogonal-distance) plane through *points*.

    Returns centroid, unit normal (sign fixed: first non-zero component
    positive, so the result is deterministic), rms and max distance of the
    points to the plane. Raises ValueError for fewer than 3 points or points
    on one line.
    """
    pts = [tuple(float(c) for c in p) for p in points]
    if len(pts) < 3:
        raise ValueError("a mean plane needs at least 3 points; got %d" % len(pts))
    n = len(pts)
    centroid = tuple(sum(p[i] for p in pts) / n for i in range(3))
    cov = [[sum((p[i] - centroid[i]) * (p[j] - centroid[j]) for p in pts) for j in range(3)]
           for i in range(3)]
    values, vectors = _sym_eigen(cov)
    order = sorted(range(3), key=lambda i: values[i])
    _low, mid, high = (values[i] for i in order)
    if high <= 0 or mid <= _COLLINEAR * high:
        raise ValueError("the points lie on one line; a plane is not defined")
    normal = vectors[order[0]]
    length = math.sqrt(sum(c * c for c in normal))
    normal = [c / length for c in normal]
    for c in normal:
        if abs(c) > 1e-9:
            if c < 0:
                normal = [-x for x in normal]
            break
    dist = [abs(sum((p[i] - centroid[i]) * normal[i] for i in range(3))) for p in pts]
    return {
        "centroid": centroid,
        "normal": tuple(normal),
        "rms": math.sqrt(sum(d * d for d in dist) / n),
        "max_deviation": max(dist),
        "points": n,
    }


# -------------------------------------------------------------- XYZ files


def parse_xyz(text: str, scale: float = 1.0) -> list:
    """[(x, y, z)] from a points file: one point per line, columns separated by
    comma, semicolon, tab or space (beside the last three a comma is the decimal
    sign, `number_text.split_list`); blank lines and `#`/`//` comments skipped;
    one non-numeric header line before the first point is allowed. Extra
    columns beyond the third are ignored. Raises ValueError naming the line.
    """
    points, header_seen = [], False
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].split("//", 1)[0].strip().lstrip("﻿")
        if not line:
            continue
        try:
            cells = split_list(line, 3)
        except ValueError as why:
            raise ValueError("line %d: %s" % (number, why)) from None
        try:
            values = [float(c) if c.strip("+-").isalpha() else list_number(c) for c in cells[:3]]  # nan: refused below
        except ValueError:
            if not points and not header_seen:
                header_seen = True
                continue
            raise ValueError("line %d: %r is not an X Y Z point" % (number, raw.strip())) from None
        if len(cells) < 3:
            raise ValueError("line %d: %r has %d column(s); need X Y Z" % (number, raw.strip(), len(cells)))
        if not all(math.isfinite(v) for v in values):
            raise ValueError("line %d: coordinates must be finite" % number)
        points.append(tuple(v * scale for v in values))
    if not points:
        raise ValueError("the file holds no X Y Z points")
    return points


# ------------------------------------------------------------ draft analysis

#: Face classes of the draft analysis, worst first, with the display colour (r, g, b).
DRAFT_CLASSES = ("undercut", "split", "insufficient", "marginal", "ok_top", "ok_bottom")
DRAFT_COLOURS = {
    "undercut": (0.90, 0.10, 0.10),       # red
    "split": (0.95, 0.55, 0.10),          # orange: the parting line crosses this face
    "insufficient": (0.95, 0.85, 0.10),   # yellow
    "marginal": (0.65, 0.85, 0.25),       # yellow-green
    "ok_top": (0.15, 0.65, 0.25),         # green: releases along +pull
    "ok_bottom": (0.20, 0.45, 0.85),      # blue: releases along -pull
}


def draft_angle_deg(normal, pull) -> float:
    """Draft angle of a surface normal against a unit pull: asin(n . pull).

    +90 faces along the pull, 0 is a wall parallel to it, -90 faces against it.
    """
    dot = sum(a * b for a, b in zip(normal, pull))
    return math.degrees(math.asin(max(-1.0, min(1.0, dot))))


def unit(vector):
    length = math.sqrt(sum(c * c for c in vector))
    if length < 1e-12:
        raise ValueError("the pull direction is a zero vector")
    return tuple(c / length for c in vector)


def classify_face(angles, min_draft, target_draft, shadowed=False) -> str:
    """Class of a face from the draft angles of its samples.

    `shadowed`: some sample facing its release direction is blocked by the part
    itself (an undercut). Otherwise: samples on both sides of the parting plane
    -> `split`; any |angle| < min_draft -> `insufficient`; any |angle| <
    target_draft -> `marginal`; else `ok_top` (releases along +pull) or
    `ok_bottom`.
    """
    if not angles:
        raise ValueError("a face needs at least one sample")
    if shadowed:
        return "undercut"
    top = [a for a in angles if a >= min_draft]
    bottom = [a for a in angles if a <= -min_draft]
    if top and bottom:
        return "split"
    if len(top) + len(bottom) < len(angles):
        return "insufficient"
    if min(abs(a) for a in angles) < target_draft:
        return "marginal"
    return "ok_top" if top else "ok_bottom"


# ------------------------------------------------- pull-direction search (BUG-962)


def pull_penalty(samples, pull, minimum, target=None) -> float:
    """Cost of a pull for face *samples* ``[(normal, weight)]``: a draft below *minimum* degrees (either side of
    the parting plane) costs ten times its relative shortfall, one below *target* (default *minimum*) its
    relative shortfall, and 0.01 x the weight share of the lighter half penalises a pull that splits the part
    evenly (a long, complicated parting line)."""
    target = max(minimum, target if target is not None else minimum)
    total = top = bottom = 0.0
    cost = 0.0
    for normal, weight in samples:
        angle = draft_angle_deg(normal, pull)
        a = abs(angle)
        if a < minimum:
            cost += 10.0 * weight * (minimum - a) / max(minimum, 1e-9)
        if a < target:
            cost += weight * (target - a) / max(target, 1e-9)
        total += weight
        if angle >= 0:
            top += weight
        else:
            bottom += weight
    return cost + 0.01 * min(top, bottom) / max(total, 1e-12)


def pull_candidates(samples, count=200):
    """Unit pull candidates: *count* points of a Fibonacci hemisphere, the X, Y, Z axes and the heaviest samples' normals."""
    golden = math.pi * (3.0 - math.sqrt(5.0))
    out = []
    for k in range(count):
        z = (k + 0.5) / count
        r = math.sqrt(max(0.0, 1.0 - z * z))
        out.append((r * math.cos(golden * k), r * math.sin(golden * k), z))
    out += [(1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)]
    for normal, _w in sorted(samples, key=lambda s: -s[1])[:6]:
        out.append(unit(normal))
    return out


def _tilt(pull, step_deg):
    """The 8 directions *step_deg* away from *pull* (around it)."""
    helper = (1.0, 0.0, 0.0) if abs(pull[0]) < 0.9 else (0.0, 1.0, 0.0)
    e1 = unit((pull[1] * helper[2] - pull[2] * helper[1], pull[2] * helper[0] - pull[0] * helper[2],
               pull[0] * helper[1] - pull[1] * helper[0]))
    e2 = (pull[1] * e1[2] - pull[2] * e1[1], pull[2] * e1[0] - pull[0] * e1[2], pull[0] * e1[1] - pull[1] * e1[0])
    s, c = math.sin(math.radians(step_deg)), math.cos(math.radians(step_deg))
    out = []
    for k in range(8):
        t = math.pi / 4 * k
        d = tuple(math.cos(t) * e1[i] + math.sin(t) * e2[i] for i in range(3))
        out.append(tuple(c * pull[i] + s * d[i] for i in range(3)))
    return out


def best_pull(samples, minimum, target=None, count=200) -> dict:
    """The pull direction with the least ``pull_penalty`` over *samples* (any direction, not only X, Y, Z): the best
    of ``pull_candidates``, then refined by steps of 8, 4, 2, 1 and 0.5 degrees. {"pull", "penalty"}."""
    best = min(pull_candidates(samples, count), key=lambda p: pull_penalty(samples, p, minimum, target))
    score = pull_penalty(samples, best, minimum, target)
    for step in (8.0, 4.0, 2.0, 1.0, 0.5):
        improved = True
        while improved:
            improved = False
            for trial in _tilt(best, step):
                trial_score = pull_penalty(samples, trial, minimum, target)
                if trial_score < score - 1e-12:
                    best, score, improved = trial, trial_score, True
    return {"pull": tuple(best), "penalty": score}


def ranked_pulls(samples, minimum, target=None, count=200, how_many=4, separation_deg=15.0) -> list:
    """The *how_many* best pulls that are at least *separation_deg* apart (a pull and its opposite count as one):
    ``best_pull`` first, then the best remaining ``pull_candidates``. Each is {"pull", "penalty"}."""
    chosen = [best_pull(samples, minimum, target, count)]
    limit = math.cos(math.radians(separation_deg))
    pool = sorted(pull_candidates(samples, count), key=lambda p: pull_penalty(samples, p, minimum, target))
    for cand in pool:
        if len(chosen) >= how_many:
            break
        if all(abs(sum(a * b for a, b in zip(cand, c["pull"]))) < limit for c in chosen):
            chosen.append({"pull": tuple(cand), "penalty": pull_penalty(samples, cand, minimum, target)})
    return chosen


# -------------------------------------------------------- inventory / diffs


def diff_inventories(old: dict, new: dict, tolerance: float = 1e-6) -> dict:
    """Bodies added, removed and changed between two revision body inventories.

    An entry is the dict `geometry_signature` writes (placement, bbox, volume).
    `changed` maps a body to the list of things that differ: "placement",
    "bbox", "volume", "type" or "label" -- numeric ones beyond `tolerance`.
    """
    added = sorted(k for k in new if k not in old)
    removed = sorted(k for k in old if k not in new)
    changed = {}
    for name in sorted(k for k in new if k in old):
        a, b = old[name] or {}, new[name] or {}
        reasons = []
        if a.get("type_id") != b.get("type_id"):
            reasons.append("type")
        for key in ("placement", "bbox"):
            if key in a and key in b and (len(a[key]) != len(b[key])
                                          or any(abs(x - y) > tolerance for x, y in zip(a[key], b[key]))):
                reasons.append(key)
        if "volume" in a and "volume" in b:
            if abs(a["volume"] - b["volume"]) > tolerance:
                reasons.append("volume")
        elif ("volume" in a) != ("volume" in b):
            reasons.append("volume")
        if a.get("label") != b.get("label"):
            reasons.append("label")
        if reasons:
            changed[name] = reasons
    return {"added": added, "removed": removed, "changed": changed}
