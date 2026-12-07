# SPDX-License-Identifier: LGPL-2.1-or-later
"""Stable reference identity and repair classification (CR-03, Q14).

A downstream consumer (a CFD region tag, a mate, a drawing dimension) refers to
a face by a key such as ``Doc#Box.Face3``. That key is an index into whatever
the object's shape is *now*; an upstream edit can renumber, split, merge or
delete faces and leave the key pointing at a different face. This module is
the resolver that notices.

Given the geometric records captured when a reference was made and the faces
that exist now, :func:`classify_references` says, for every reference:

  SAME       the face is geometrically unchanged (possibly renumbered)
  MOVED      same face, same parent object, transformed (shape unchanged)
  SPLIT      one face became several; the fragments are listed, none is picked
  MERGED     several referenced faces became one; the others are listed
  RESHAPED   one co-surface face of changed area; needs a decision
  AMBIGUOUS  more than one equally plausible new home; nothing is picked
  LOST       nothing compatible exists

Only SAME and MOVED are ``safe_to_apply``. The rest are evidence for a human
decision; the resolver never reassigns anything. This follows the rule in
``reconcile.py`` (an incorrect automatic mapping is worse than asking), but is
a separate, pure classifier that can be run against any stored signature set,
after any recompute or reimport, and by any consumer (CFD tags, mates,
dimensions).

Pure Python: signatures are plain data.
"""

from __future__ import annotations

import dataclasses
import json
import math
import re
from dataclasses import dataclass, field
from enum import Enum
from itertools import combinations
from typing import Callable

from .ids import new_reference_id
from .region import GeometricSignature, SurfaceType

AREA_REL_TOL = 1e-6
POS_TOL = 1e-6
NORMAL_DOT_TOL = 1e-9
#: Subset search for MERGED is exponential; cap the unresolved pool considered.
MERGE_POOL_CAP = 12

_CURVED_CARRIERS = frozenset({SurfaceType.CYLINDER, SurfaceType.CONE, SurfaceType.SPHERE, SurfaceType.TORUS})


class RefStatus(str, Enum):
    SAME = "same"
    MOVED = "moved"
    SPLIT = "split"
    MERGED = "merged"
    RESHAPED = "reshaped"
    AMBIGUOUS = "ambiguous"
    LOST = "lost"


@dataclass(frozen=True)
class ReferenceRecord:
    """What a reference looked like when it was made."""

    key: str
    signature: GeometricSignature | None
    owner: str = ""
    bbox: tuple[float, float, float, float, float, float] | None = None
    mapped_name: str = ""
    #: Offsets (dx, dy, dz) from this face's centroid to every look-alike face (same shape, same normal,
    #: same parent) when the reference was made.  None: not recorded (the older behaviour).  A repeated or
    #: symmetric feature cannot be told from its sibling by shape alone; the pattern is the evidence.
    peers: tuple | None = None

    def __post_init__(self) -> None:
        sig = self.signature
        if self.bbox is None and sig is not None and getattr(sig, "bbox", None) is not None:
            object.__setattr__(self, "bbox", tuple(sig.bbox))
        if not self.mapped_name and sig is not None:
            object.__setattr__(self, "mapped_name", getattr(sig, "mapped_name", "") or "")


@dataclass(frozen=True)
class IdentityCandidate:
    key: str
    score: float
    area: float
    reason: str
    centroid: tuple | None = None

    def to_dict(self) -> dict:
        out = {"key": self.key, "score": round(self.score, 6), "area": round(self.area, 9), "reason": self.reason}
        if self.centroid is not None:
            out["centroid"] = [round(float(c), 9) for c in self.centroid]
        return out


@dataclass
class Resolution:
    record: ReferenceRecord
    status: RefStatus
    confidence: float = 0.0
    candidates: list[IdentityCandidate] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    merged_with: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return self.record.key

    @property
    def safe_to_apply(self) -> bool:
        return self.status in (RefStatus.SAME, RefStatus.MOVED)

    def old_location(self) -> dict:
        """Where the reference used to be: the stored centroid and, when recorded, the bounding box."""
        sig = self.record.signature
        out: dict = {}
        if sig is not None:
            out["centroid"] = [round(float(c), 9) for c in sig.centroid]
            out["area"] = round(float(sig.area), 9)
        if self.record.bbox is not None:
            out["bbox"] = [round(float(c), 9) for c in self.record.bbox]
        return out

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "owner": self.record.owner,
            "old": self.old_location(),
            "status": self.status.value,
            "confidence": round(self.confidence, 6),
            "safe_to_apply": self.safe_to_apply,
            "candidates": [c.to_dict() for c in self.candidates],
            "merged_with": list(self.merged_with),
            "reasons": list(self.reasons),
            "mapped_name": self.record.mapped_name,
        }


# ------------------------------------------------------------ geometry helpers


def _dist(a, b) -> float:
    return math.dist(a, b)


def _dot(a, b) -> float:
    return sum(x * y for x, y in zip(a, b))


def _unit(v):
    n = math.sqrt(_dot(v, v))
    return (v[0] / n, v[1] / n, v[2] / n) if n > 0 else v


def _rel_eq(a: float, b: float, tol: float = AREA_REL_TOL) -> bool:
    return abs(a - b) <= tol * max(abs(a), abs(b), 1e-12)


def _same_normal(a: GeometricSignature, b: GeometricSignature) -> bool:
    if a.normal is None or b.normal is None:
        return a.normal is None and b.normal is None
    return _dot(_unit(a.normal), _unit(b.normal)) >= 1.0 - NORMAL_DOT_TOL


def _radius_agrees(a: GeometricSignature, b: GeometricSignature) -> bool:
    if (a.radius is None) != (b.radius is None):
        return False
    return a.radius is None or _rel_eq(a.radius, b.radius)


def _geom_equal(a: GeometricSignature, b: GeometricSignature) -> bool:
    """Identical in kind, size and place: the same face, whatever it is called."""
    if a.surface_type != b.surface_type or not _rel_eq(a.area, b.area) or not _radius_agrees(a, b):
        return False
    if not _same_normal(a, b):
        return False
    return _dist(a.centroid, b.centroid) <= POS_TOL * max(1.0, math.sqrt(max(a.area, 0.0)))


def _shape_equal(a: GeometricSignature, b: GeometricSignature) -> bool:
    """Same face up to a rigid motion: kind, size and edge lengths agree."""
    if a.surface_type != b.surface_type or not _rel_eq(a.area, b.area) or not _radius_agrees(a, b):
        return False
    if a.edge_lengths and b.edge_lengths:
        if len(a.edge_lengths) != len(b.edge_lengths):
            return False
        if any(not _rel_eq(x, y) for x, y in zip(sorted(a.edge_lengths), sorted(b.edge_lengths))):
            return False
    return True


def _carrier_compatible(old: GeometricSignature, new: GeometricSignature) -> bool:
    """New face lies on the same surface the old one did (for split/merge)."""
    if old.surface_type != new.surface_type:
        return False
    if old.surface_type is SurfaceType.PLANE:
        if old.normal is None or new.normal is None:
            return False
        if _dot(_unit(old.normal), _unit(new.normal)) < 1.0 - NORMAL_DOT_TOL:
            return False
        offset = abs(_dot(_unit(old.normal), tuple(c - o for c, o in zip(new.centroid, old.centroid))))
        return offset <= 1e-5 * max(1.0, math.sqrt(max(old.area, 0.0)))
    if old.surface_type in _CURVED_CARRIERS:
        return old.radius is not None and new.radius is not None and _rel_eq(old.radius, new.radius)
    return False


def _inside_bbox(point, bbox, tol: float) -> bool:
    return all(bbox[i] - tol <= point[i] <= bbox[i + 3] + tol for i in range(3))


def _near(old: ReferenceRecord, new: GeometricSignature) -> bool:
    """A fragment of ``old`` must lie within the place ``old`` occupied."""
    sig = old.signature
    if old.bbox is not None:
        return _inside_bbox(new.centroid, old.bbox, 1e-6 + 1e-9 * max(abs(c) for c in new.centroid))
    reach = max(sig.edge_lengths) if sig.edge_lengths else 2.0 * math.sqrt(max(sig.area, 0.0))
    return _dist(new.centroid, sig.centroid) <= reach


def _cand(key, sig, score, reason) -> IdentityCandidate:
    return IdentityCandidate(key=key, score=score, area=sig.area, reason=reason, centroid=tuple(sig.centroid))


def lookalike_offsets(sig: GeometricSignature, signatures) -> tuple:
    """Centroid offsets from ``sig`` to every *other* look-alike face (same shape, normal and parent)."""
    out = []
    for other in signatures:
        if other is sig or not (_shape_equal(sig, other) and _same_normal(sig, other)):
            continue
        if sig.parent_body != other.parent_body:
            continue
        off = tuple(b - a for a, b in zip(sig.centroid, other.centroid))
        if max(abs(c) for c in off) <= POS_TOL * max(1.0, math.sqrt(max(sig.area, 0.0))):
            continue  # the face itself (or an exact duplicate of it)
        out.append(off)
    return tuple(sorted(out))


def _offset_match(want, have, tol) -> bool:
    """Both offset lists describe the same pattern (order-free, within ``tol``)."""
    if len(want) != len(have):
        return False
    rest = list(have)
    for w in want:
        hit = next((h for h in rest if _dist(w, h) <= tol), None)
        if hit is None:
            return False
        rest.remove(hit)
    return True


def _pattern_holds(rec: ReferenceRecord, key: str, live: dict):
    """(ok, look-alike live keys) for a MOVED candidate: the repeat pattern around it is unchanged."""
    if rec.peers is None:
        return True, []
    new = live[key]
    mates = sorted(k for k, s in live.items() if k != key and _shape_equal(new, s) and _same_normal(new, s)
                   and s.parent_body == new.parent_body)
    have = tuple(tuple(b - a for a, b in zip(new.centroid, live[k].centroid)) for k in mates)
    tol = 1e-5 * max(1.0, math.sqrt(max(new.area, 0.0)))
    return _offset_match(rec.peers, have, tol), mates


# ------------------------------------------------------------------ classifier


def classify_references(records, live: dict) -> list[Resolution]:
    """Classify every record against ``live`` ({key: GeometricSignature}).

    Order of the result matches ``records``. Deterministic: candidates are
    sorted by key.
    """
    records = list(records)
    out: list[Resolution | None] = [None] * len(records)
    claimed: dict[str, int] = {}  # live key -> record index that SAME/MOVED-owns it
    rotated_only: dict[int, list[str]] = {}

    # 1. exact geometry (SAME)
    for i, rec in enumerate(records):
        sig = rec.signature
        if sig is None:
            out[i] = Resolution(rec, RefStatus.LOST, 0.0, [], ["no stored geometric signature: nothing to compare against"])
            continue
        exact = sorted(k for k, s in live.items() if _geom_equal(sig, s))
        if not exact:
            continue
        if rec.key in exact:
            pick, conf, why = rec.key, 1.0, "geometry unchanged"
        elif len(exact) == 1:
            pick, conf, why = exact[0], 0.99, "geometry unchanged, element renumbered or re-parented"
        else:
            out[i] = Resolution(rec, RefStatus.AMBIGUOUS, 0.5, [_cand(k, live[k], 0.5, "identical geometry") for k in exact],
                                ["several live faces are geometrically identical to the stored one"])
            continue
        out[i] = Resolution(rec, RefStatus.SAME, conf, [_cand(pick, live[pick], conf, why)], [why])
        claimed[pick] = i

    # 2. rigid motion (MOVED) / ambiguity
    for i, rec in enumerate(records):
        if out[i] is not None:
            continue
        sig = rec.signature
        same_shape = sorted(k for k, s in live.items() if k not in claimed and _shape_equal(sig, s))
        if not same_shape:
            continue
        translated = [k for k in same_shape if _same_normal(sig, live[k])]
        if not translated:
            # Only differently-oriented look-alikes: that is not evidence of
            # motion (the opposite wall of a box matches this way). Keep them as
            # last-resort candidates, behind split/merge detection.
            rotated_only[i] = same_shape
            continue
        pool = translated
        parent = sig.parent_body
        same_parent = [k for k in pool if parent and live[k].parent_body == parent]
        if rec.peers is not None and same_parent:
            # A repeated or symmetric feature: the instance is the one whose surrounding pattern is unchanged.
            fits = [k for k in same_parent if _pattern_holds(rec, k, live)[0]]
            if len(fits) == 1:
                k = fits[0]
                why = "same face of a repeated feature, translated: the repeat pattern around it is unchanged"
                out[i] = Resolution(rec, RefStatus.MOVED, 0.9, [_cand(k, live[k], 0.9, why)], [why])
                claimed[k] = i
            else:
                reason = ("a repeated or symmetric feature: no same-shaped face has the repeat pattern that was "
                          "referenced, so it may be a sibling, not the same face" if not fits else
                          "several faces of a repeated feature fit the referenced pattern")
                out[i] = Resolution(rec, RefStatus.AMBIGUOUS, 0.4,
                                    [_cand(k, live[k], 0.4, reason) for k in sorted(fits or same_parent)], [reason])
        elif len(same_parent) == 1:
            k = same_parent[0]
            conf = 0.95
            why = "same face on the same object, translated"
            out[i] = Resolution(rec, RefStatus.MOVED, conf, [_cand(k, live[k], conf, why)], [why])
            claimed[k] = i
        else:
            narrowed = same_parent or pool
            reason = ("several same-shaped faces on the same object" if same_parent
                      else "same-shaped face on a different object: possible relocation, not confirmed")
            out[i] = Resolution(rec, RefStatus.AMBIGUOUS, 0.5,
                                [_cand(k, live[k], 0.5, reason) for k in narrowed], [reason])

    # 3. fragments (SPLIT / RESHAPED)
    for i, rec in enumerate(records):
        if out[i] is not None:
            continue
        sig = rec.signature
        frags = sorted(
            k for k, s in live.items()
            if k not in claimed and _carrier_compatible(sig, s) and s.area < sig.area * (1.0 - AREA_REL_TOL) and _near(rec, s)
        )
        if not frags:
            continue
        total = sum(live[k].area for k in frags)
        cands = [_cand(k, live[k], live[k].area / sig.area, "fragment on the same surface") for k in frags]
        if total > sig.area * (1.0 + AREA_REL_TOL):
            out[i] = Resolution(rec, RefStatus.AMBIGUOUS, 0.4, cands,
                                ["candidate faces on the same surface exceed the old area; cannot be fragments of it"])
        elif len(frags) >= 2:
            out[i] = Resolution(rec, RefStatus.SPLIT, 0.9, cands,
                                [f"face split into {len(frags)} fragments covering {total / sig.area:.1%} of the old area"])
        else:
            out[i] = Resolution(rec, RefStatus.RESHAPED, 0.6, cands,
                                [f"single face remains on the same surface with {live[frags[0]].area / sig.area:.1%} of the old area"])

    # 4. merged faces
    if sum(1 for r in out if r is None) >= 2:
        for key, new in sorted(live.items()):
            if key in claimed:
                continue
            pool = [i for i, r in enumerate(out) if r is None and _carrier_compatible(records[i].signature, new)
                    and records[i].signature.area < new.area * (1.0 + AREA_REL_TOL)]
            pool = sorted(pool, key=lambda i: _dist(records[i].signature.centroid, new.centroid))[:MERGE_POOL_CAP]
            found = _merge_subsets(records, pool, new)
            if len(found) == 1:
                subset = found[0]
                keys = sorted(records[i].key for i in subset)
                for i in subset:
                    out[i] = Resolution(records[i], RefStatus.MERGED, 0.9, [_cand(key, new, 0.9, "merged face")],
                                        [f"{len(subset)} referenced faces were merged into one"], merged_with=keys)
            elif len(found) > 1:
                for subset in found:
                    for i in subset:
                        if out[i] is None:
                            out[i] = Resolution(records[i], RefStatus.AMBIGUOUS, 0.4, [_cand(key, new, 0.4, "possible merge")],
                                                ["several different groups of references could have merged into this face"])

    for i, rec in enumerate(records):
        if out[i] is None and i in rotated_only:
            out[i] = Resolution(rec, RefStatus.AMBIGUOUS, 0.3,
                                [_cand(k, live[k], 0.3, "same shape, different orientation: rotated, or a different face")
                                 for k in rotated_only[i]],
                                ["only differently oriented look-alikes exist; not enough to call it moved"])
        if out[i] is None:
            out[i] = Resolution(rec, RefStatus.LOST, 0.0, [], ["no live face is compatible with the stored geometry"])
    return out


def _merge_subsets(records, pool, new) -> list[tuple]:
    found = []
    for size in range(2, len(pool) + 1):
        for subset in combinations(pool, size):
            total = sum(records[i].signature.area for i in subset)
            if not _rel_eq(total, new.area):
                continue
            cen = tuple(sum(records[i].signature.area * records[i].signature.centroid[a] for i in subset) / total
                        for a in range(3))
            if _dist(cen, new.centroid) <= 1e-5 * max(1.0, math.sqrt(new.area)):
                found.append(subset)
    return found


# ------------------------------------------------------------ edge references


@dataclass(frozen=True)
class EdgeSig:
    """What a dimension remembers about the model edge it measures (plain data).

    ``p0``/``p1`` are a line's end points and ``center`` a circle's centre; without them a split or a
    merge cannot be told from a different edge, and only SAME / LOST can be decided.
    """

    geom: str
    mid: tuple
    length: float
    radius: float | None = None
    p0: tuple | None = None
    p1: tuple | None = None
    center: tuple | None = None
    #: How many other live edges lay on this line and touched one of its ends when the edge was remembered
    #: (None: not recorded).  An edge that had none cannot have been *merged* into a longer one: a longer
    #: collinear edge is the same edge stretched (BUG-710).
    collinear_neighbours: int | None = None
    #: Offsets from this edge's midpoint to every look-alike edge (same kind, length and direction) when it
    #: was remembered; None: not recorded.  See ``ReferenceRecord.peers``.
    peers: tuple | None = None


@dataclass
class EdgeResolution:
    status: RefStatus
    confidence: float = 0.0
    candidates: list[IdentityCandidate] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    @property
    def safe_to_apply(self) -> bool:
        return self.status in (RefStatus.SAME, RefStatus.MOVED)

    def to_dict(self) -> dict:
        return {"status": self.status.value, "confidence": round(self.confidence, 6),
                "candidates": [c.to_dict() for c in self.candidates], "reasons": list(self.reasons)}


def _edge_tol(sig: EdgeSig) -> float:
    return POS_TOL * max(1.0, sig.length)


def _edge_same(old: EdgeSig, new: EdgeSig) -> bool:
    tol = _edge_tol(old)
    if old.geom != new.geom or abs(old.length - new.length) > tol or _dist(old.mid, new.mid) > tol:
        return False
    if (old.radius is None) != (new.radius is None):
        return False
    return old.radius is None or abs(old.radius - new.radius) <= tol


def _line_interval(old: EdgeSig, new: EdgeSig):
    """(t0, t1) of ``new`` along the old line from p0, or None when it is not on that line."""
    if old.p0 is None or old.p1 is None or new.p0 is None or new.p1 is None or old.geom != "Line" or new.geom != "Line":
        return None
    axis = tuple(b - a for a, b in zip(old.p0, old.p1))
    length = math.sqrt(_dot(axis, axis))
    if length <= 0.0:
        return None
    axis = tuple(c / length for c in axis)
    tol = 1e-5 * max(1.0, length)
    ts = []
    for q in (new.p0, new.p1):
        rel = tuple(c - o for c, o in zip(q, old.p0))
        t = _dot(rel, axis)
        off = math.sqrt(max(_dot(rel, rel) - t * t, 0.0))
        if off > tol:
            return None
        ts.append(t)
    return min(ts), max(ts)


def _arc_on_circle(old: EdgeSig, new: EdgeSig) -> bool:
    if not (old.geom.startswith("Circle") and new.geom == old.geom):
        return False
    if old.center is None or new.center is None or old.radius is None or new.radius is None:
        return False
    tol = _edge_tol(old)
    return abs(old.radius - new.radius) <= tol and _dist(old.center, new.center) <= tol


def _edge_lookalike(a: EdgeSig, b: EdgeSig) -> bool:
    if a.geom != b.geom or abs(a.length - b.length) > _edge_tol(a):
        return False
    if a.geom == "Line":
        if a.p0 is None or a.p1 is None or b.p0 is None or b.p1 is None:
            return False
        da = _unit(tuple(y - x for x, y in zip(a.p0, a.p1)))
        db = _unit(tuple(y - x for x, y in zip(b.p0, b.p1)))
        return abs(_dot(da, db)) >= 1.0 - NORMAL_DOT_TOL
    return a.radius is not None and b.radius is not None and abs(a.radius - b.radius) <= _edge_tol(a)


def edge_lookalike_offsets(sig: EdgeSig, signatures) -> tuple:
    """Midpoint offsets from ``sig`` to every other look-alike edge."""
    out = []
    for other in signatures:
        if other is sig or not _edge_lookalike(sig, other):
            continue
        off = tuple(b - a for a, b in zip(sig.mid, other.mid))
        if max(abs(c) for c in off) <= _edge_tol(sig):
            continue
        out.append(off)
    return tuple(sorted(out))


def classify_edge_reference(old: EdgeSig, live: dict) -> EdgeResolution:
    """Classify one remembered edge against ``live`` ({name: EdgeSig}) -- the edge twin of ``classify_references``.

    SAME       an edge with the identical geometry exists (possibly renumbered)
    SPLIT      the edge became two or more shorter pieces on the same curve (all listed, none picked)
    MERGED     the edge is now part of one longer collinear edge
    RESHAPED   one shorter piece of the old edge remains
    MOVED      exactly one edge of the same kind, length and direction exists elsewhere
    AMBIGUOUS  several such edges exist; nothing is picked
    LOST       nothing compatible exists

    Only SAME and MOVED are ``safe_to_apply``; the rest are evidence for a person.
    """
    tol = _edge_tol(old)

    def cand(name, score, reason):
        return IdentityCandidate(key=name, score=score, area=live[name].length, reason=reason)

    exact = sorted(n for n, s in live.items() if _edge_same(old, s))
    if len(exact) == 1:
        return EdgeResolution(RefStatus.SAME, 1.0, [cand(exact[0], 1.0, "geometry unchanged")], ["geometry unchanged"])
    if len(exact) > 1:
        return EdgeResolution(RefStatus.AMBIGUOUS, 0.5, [cand(n, 0.5, "identical geometry") for n in exact],
                              ["several live edges are geometrically identical to the stored one"])

    pieces, containers = [], []
    for name, new in sorted(live.items()):
        if old.geom == "Line":
            span = _line_interval(old, new)
            if span is None:
                continue
            t0, t1 = span
            if t0 >= -tol and t1 <= old.length + tol and new.length < old.length - tol:
                pieces.append(name)
            elif t0 <= tol and t1 >= old.length - tol and new.length > old.length + tol:
                containers.append(name)
        elif _arc_on_circle(old, new) and new.length < old.length - tol:
            pieces.append(name)
    if len(pieces) >= 2:
        covered = sum(live[n].length for n in pieces)
        if covered <= old.length + tol:
            return EdgeResolution(
                RefStatus.SPLIT, 0.9, [cand(n, live[n].length / old.length, "piece of the old edge") for n in pieces],
                ["the edge was split into %d pieces covering %.1f%% of its length" % (len(pieces), 100.0 * covered / old.length)])
        return EdgeResolution(RefStatus.AMBIGUOUS, 0.4, [cand(n, 0.4, "overlapping piece") for n in pieces],
                              ["the pieces overlap on the same curve; they cannot all be parts of the old edge"])
    alone = old.geom == "Line" and old.collinear_neighbours == 0
    if alone and len(containers) == 1 and not pieces:  # BUG-710: stretched along its own line
        return EdgeResolution(RefStatus.MOVED, 0.9, [cand(containers[0], 0.9, "same edge, lengthened")],
                              ["the edge was lengthened along its own line (it had no collinear neighbour to merge with)"])
    if alone and len(pieces) == 1 and not containers:  # shortened along its own line
        return EdgeResolution(RefStatus.MOVED, 0.9, [cand(pieces[0], 0.9, "same edge, shortened")],
                              ["the edge was shortened along its own line (it had no collinear neighbour to split into)"])
    if len(containers) == 1:
        return EdgeResolution(RefStatus.MERGED, 0.85, [cand(containers[0], 0.85, "longer edge that now contains it")],
                              ["the edge is now part of one longer edge"])
    if len(containers) > 1:
        return EdgeResolution(RefStatus.AMBIGUOUS, 0.4, [cand(n, 0.4, "longer edge that contains it") for n in containers],
                              ["several longer edges contain the old edge"])
    if len(pieces) == 1:
        return EdgeResolution(RefStatus.RESHAPED, 0.6, [cand(pieces[0], 0.6, "the remaining piece")],
                              ["one shorter piece of the old edge remains"])

    moved = []
    for name, new in sorted(live.items()):
        if new.geom != old.geom or abs(new.length - old.length) > tol:
            continue
        if old.geom == "Line":
            if old.p0 is None or old.p1 is None or new.p0 is None or new.p1 is None:
                continue
            a = _unit(tuple(b - c for b, c in zip(old.p1, old.p0)))
            b = _unit(tuple(y - x for x, y in zip(new.p0, new.p1)))
            if abs(_dot(a, b)) < 1.0 - NORMAL_DOT_TOL:
                continue
        elif old.radius is None or new.radius is None or abs(old.radius - new.radius) > tol:
            continue
        moved.append(name)
    if moved and old.peers is not None:
        # A repeated or symmetric edge (the four sides of a box): the one whose surrounding pattern is unchanged.
        fits = []
        for name in moved:
            only = live[name]
            mates = sorted(n for n, o in live.items() if n != name and _edge_lookalike(only, o))
            have = tuple(tuple(b - a for a, b in zip(only.mid, live[n].mid)) for n in mates)
            if _offset_match(old.peers, have, tol):
                fits.append(name)
        if len(fits) == 1:
            return EdgeResolution(RefStatus.MOVED, 0.9, [cand(fits[0], 0.9, "same edge of a repeated feature, translated")],
                                  ["the only edge whose repeat pattern is unchanged"])
        names = sorted(fits or moved)
        return EdgeResolution(RefStatus.AMBIGUOUS, 0.4, [cand(n, 0.4, "repeated or symmetric edge") for n in names],
                              ["a repeated or symmetric edge: %s, so it may be a sibling" %
                               ("several edges fit the remembered pattern" if fits else
                                "no look-alike has the remembered repeat pattern")])
    if len(moved) == 1:
        return EdgeResolution(RefStatus.MOVED, 0.9, [cand(moved[0], 0.9, "same edge, translated")],
                              ["the only edge of the same kind, length and direction"])
    if moved:
        return EdgeResolution(RefStatus.AMBIGUOUS, 0.5, [cand(n, 0.5, "same kind, length and direction") for n in moved],
                              ["%d edges look like the old one; nothing is picked" % len(moved)])
    return EdgeResolution(RefStatus.LOST, 0.0, [], ["no live edge is compatible with the remembered one"])


# ------------------------------------------------------------ live extras


def face_extras(shape, subelement: str):
    """(bbox, mapped_name) for ``subelement`` of ``shape``; (None, "") if unavailable.

    ``mapped_name`` is FoamCAD's toponaming element name when the build exposes
    one that differs from the plain index name; it is evidence, never identity.
    """
    if shape is None:
        return None, ""
    bbox = None
    mapped = ""
    try:
        bb = shape.getElement(subelement).BoundBox
        bbox = (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)
    except Exception:  # noqa: BLE001 - extras are optional evidence
        pass
    try:
        name = shape.getElementMappedName(subelement)
        if isinstance(name, str) and name and name != subelement:
            mapped = name
    except Exception:  # noqa: BLE001
        pass
    return bbox, mapped


# ====================================================================================================
# Durable references (PLAN-015 N9-15, checkpoint C3-identity)
#
# A mate, a drawing dimension and a CFD region that name the same face must get the same answer when the
# model changes, and none of them may keep an element index ("Face3") as its identity.  A DurableRef is
# what they keep instead: what the element *was* (kind, owner object, geometry, repeat pattern), as plain
# serialisable data.  ``resolve_*`` answers, per reference, exactly one of
#
#     RESOLVED   one live element; ``target`` is its current name (transient: never store it)
#     AMBIGUOUS  several plausible homes, or a split / merge / reshape; ``candidates`` lists them, nothing is
#                picked, and the dependent must block its use until a person decides (``rebind``)
#     LOST       nothing compatible exists
#
# Consumers call ``outcome.require_target()``: it raises BlockedReference unless the outcome is RESOLVED, so
# an unresolved reference cannot be used by accident.  ``ReferenceRegistry`` holds the references of a
# document, resolves each distinct reference once for all its consumers (so they cannot disagree), and
# delivers an ``IdentityChange`` event per consumer whose answer changed.
# ====================================================================================================

_ELEMENT_INDEX = re.compile(r"\b(?:Face|Edge|Vertex)\d+\b")


class Outcome(str, Enum):
    RESOLVED = "resolved"
    AMBIGUOUS = "ambiguous"
    LOST = "lost"


def outcome_of(status: RefStatus) -> Outcome:
    if status in (RefStatus.SAME, RefStatus.MOVED):
        return Outcome.RESOLVED
    if status is RefStatus.LOST:
        return Outcome.LOST
    return Outcome.AMBIGUOUS


class BlockedReference(Exception):
    """A dependent used a reference that does not resolve to exactly one element."""

    def __init__(self, outcome: "ReferenceOutcome") -> None:
        self.outcome = outcome
        names = ", ".join(c.key for c in outcome.candidates) or "none"
        super().__init__("reference %s is %s (%s); candidates: %s. Nothing was re-attached; choose the element again."
                         % (outcome.ref_id, outcome.outcome.value, "; ".join(outcome.reasons), names))


@dataclass(frozen=True)
class ReferenceOutcome:
    ref_id: str
    outcome: Outcome
    change: RefStatus
    target: str | None = None
    confidence: float = 0.0
    candidates: tuple = ()
    reasons: tuple = ()
    merged_with: tuple = ()

    @property
    def usable(self) -> bool:
        return self.outcome is Outcome.RESOLVED and self.target is not None

    def require_target(self) -> str:
        if not self.usable:
            raise BlockedReference(self)
        return self.target

    def to_dict(self) -> dict:
        return {"ref_id": self.ref_id, "outcome": self.outcome.value, "change": self.change.value,
                "target": self.target, "confidence": round(self.confidence, 6),
                "candidates": [c.to_dict() for c in self.candidates], "reasons": list(self.reasons),
                "merged_with": list(self.merged_with), "blocking": not self.usable}


def _sig_to_dict(sig: GeometricSignature) -> dict:
    return {"surface_type": sig.surface_type.value, "area": sig.area, "centroid": list(sig.centroid),
            "normal": None if sig.normal is None else list(sig.normal), "radius": sig.radius,
            "loop_count": sig.loop_count, "edge_count": sig.edge_count, "edge_lengths": list(sig.edge_lengths),
            "parent_body": sig.parent_body, "neighbor_hashes": list(sig.neighbor_hashes)}


def _sig_from_dict(d: dict, bbox, mapped_name) -> GeometricSignature:
    return GeometricSignature(
        SurfaceType(d["surface_type"]), float(d["area"]), tuple(d["centroid"]),
        None if d["normal"] is None else tuple(d["normal"]), d["radius"], int(d["loop_count"]),
        int(d["edge_count"]), tuple(d["edge_lengths"]), d["parent_body"], None, tuple(d.get("neighbor_hashes", ())),
        bbox=bbox, mapped_name=mapped_name)


def _edge_to_dict(e: EdgeSig) -> dict:
    return {"geom": e.geom, "mid": list(e.mid), "length": e.length, "radius": e.radius,
            "p0": None if e.p0 is None else list(e.p0), "p1": None if e.p1 is None else list(e.p1),
            "center": None if e.center is None else list(e.center), "collinear_neighbours": e.collinear_neighbours}


def _edge_from_dict(d: dict, peers) -> EdgeSig:
    t = lambda v: None if v is None else tuple(v)  # noqa: E731
    return EdgeSig(d["geom"], tuple(d["mid"]), float(d["length"]), d["radius"], t(d["p0"]), t(d["p1"]),
                   t(d["center"]), d["collinear_neighbours"], peers)


def _peers_from(v):
    return None if v is None else tuple(tuple(p) for p in v)


@dataclass(frozen=True)
class DurableRef:
    """What a dependent keeps instead of ``Doc#Obj.FaceN``: plain, serialisable, no element index."""

    ref_id: str
    kind: str                       # "face" | "edge"
    owner: str = ""                 # the object's own name/label (an object, never an element)
    face: GeometricSignature | None = None
    edge: EdgeSig | None = None
    bbox: tuple | None = None
    mapped_name: str = ""
    #: look-alike offsets when the reference was made (see ReferenceRecord.peers); () = it was unique
    peers: tuple | None = None

    @classmethod
    def capture_face(cls, owner: str, signature: GeometricSignature, all_signatures, *, bbox=None, mapped_name="",
                     ref_id: str | None = None) -> "DurableRef":
        """Remember a face.  ``all_signatures``: every live face signature (the repeat pattern is recorded)."""
        return cls(ref_id or str(new_reference_id()), "face", owner, signature, None,
                   bbox if bbox is not None else getattr(signature, "bbox", None),
                   mapped_name or getattr(signature, "mapped_name", "") or "",
                   lookalike_offsets(signature, list(all_signatures)))

    @classmethod
    def capture_edge(cls, owner: str, signature: EdgeSig, all_signatures, *, ref_id: str | None = None) -> "DurableRef":
        peers = edge_lookalike_offsets(signature, list(all_signatures))
        return cls(ref_id or str(new_reference_id()), "edge", owner, None, dataclasses.replace(signature, peers=peers),
                   None, "", peers)

    def record(self) -> ReferenceRecord:
        return ReferenceRecord(key=self.ref_id, signature=self.face, owner=self.owner, bbox=self.bbox,
                               mapped_name=self.mapped_name, peers=self.peers)

    def to_dict(self) -> dict:
        d = {"ref_id": self.ref_id, "kind": self.kind, "owner": self.owner,
             "mapped_name": "" if _ELEMENT_INDEX.search(self.mapped_name) else self.mapped_name,
             "peers": None if self.peers is None else [list(p) for p in self.peers]}
        if self.face is not None:
            d["face"] = _sig_to_dict(self.face)
            d["bbox"] = None if self.bbox is None else list(self.bbox)
        if self.edge is not None:
            d["edge"] = _edge_to_dict(self.edge)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "DurableRef":
        peers = _peers_from(d.get("peers"))
        bbox = None if d.get("bbox") is None else tuple(d["bbox"])
        face = _sig_from_dict(d["face"], bbox, d.get("mapped_name", "")) if d.get("face") else None
        edge = _edge_from_dict(d["edge"], peers) if d.get("edge") else None
        return cls(d["ref_id"], d["kind"], d.get("owner", ""), face, edge, bbox, d.get("mapped_name", ""), peers)


def assert_no_element_index(payload) -> None:
    """Raise ValueError if serialised reference data holds an element index such as ``Face3``."""
    text = payload if isinstance(payload, str) else json.dumps(payload, sort_keys=True)
    hit = _ELEMENT_INDEX.search(text)
    if hit:
        raise ValueError("a durable reference must not carry an element index: found %r" % hit.group(0))


def _outcome(ref_id: str, status: RefStatus, confidence, candidates, reasons, merged_with=()) -> ReferenceOutcome:
    out = outcome_of(status)
    target = candidates[0].key if out is Outcome.RESOLVED and candidates else None
    return ReferenceOutcome(ref_id, out, status, target, confidence, tuple(candidates), tuple(reasons), tuple(merged_with))


def resolve_faces(refs, live: dict) -> list[ReferenceOutcome]:
    """Resolve face references against ``live`` ({current element name: GeometricSignature}).

    Two references that would resolve to the same live element are both demoted to AMBIGUOUS unless they are
    the same reference: a shared target is a collision, not a confirmation.
    """
    refs = list(refs)
    res = classify_references([r.record() for r in refs], live)
    outs = [_outcome(r.ref_id, x.status, x.confidence, x.candidates, x.reasons, x.merged_with) for r, x in zip(refs, res)]
    owners: dict[str, list[int]] = {}
    for i, o in enumerate(outs):
        if o.usable:
            owners.setdefault(o.target, []).append(i)
    for target, idx in owners.items():
        if len(idx) > 1:
            for i in idx:
                o = outs[i]
                outs[i] = ReferenceOutcome(o.ref_id, Outcome.AMBIGUOUS, o.change, None, 0.4, o.candidates,
                                           o.reasons + ("%d different references resolve to the same element" % len(idx),))
    return outs


def resolve_edge(ref: DurableRef, live: dict) -> ReferenceOutcome:
    """Resolve an edge reference against ``live`` ({current edge name: EdgeSig})."""
    r = classify_edge_reference(ref.edge, live)
    return _outcome(ref.ref_id, r.status, r.confidence, r.candidates, r.reasons)


@dataclass(frozen=True)
class IdentityChange:
    """The change-event a dependent consumes: one per (reference, consumer) whose answer changed."""

    ref_id: str
    domain: str
    consumer: str
    previous: str            # "unknown" | Outcome value
    outcome: ReferenceOutcome

    @property
    def blocking(self) -> bool:
        return not self.outcome.usable

    def to_dict(self) -> dict:
        return {"ref_id": self.ref_id, "domain": self.domain, "consumer": self.consumer, "previous": self.previous,
                "blocking": self.blocking, **self.outcome.to_dict()}


class ReferenceRegistry:
    """The durable references of one document and the dependents that use them (pure Python).

    ``bind(ref_id, domain, consumer)`` records that e.g. mate "Mate3" (domain "mate") uses a reference.  Several
    consumers of the same face share one reference and so always receive the same answer.  ``reconcile(live_faces,
    live_edges)`` resolves everything once and notifies the subscribers of every consumer whose answer changed.
    """

    def __init__(self) -> None:
        self._refs: dict[str, DurableRef] = {}
        self._bindings: list[tuple[str, str, str]] = []
        self._last: dict[str, ReferenceOutcome] = {}
        self._subs: list[tuple[str | None, Callable[[IdentityChange], None]]] = []

    # -- structure
    def add(self, ref: DurableRef) -> str:
        self._refs[ref.ref_id] = ref
        return ref.ref_id

    def bind(self, ref_id: str, domain: str, consumer: str) -> None:
        if ref_id not in self._refs:
            raise KeyError("unknown reference %s" % ref_id)
        row = (ref_id, domain, consumer)
        if row not in self._bindings:
            self._bindings.append(row)

    def unbind(self, domain: str, consumer: str) -> None:
        self._bindings = [b for b in self._bindings if (b[1], b[2]) != (domain, consumer)]

    def get(self, ref_id: str) -> DurableRef:
        return self._refs[ref_id]

    def consumers(self, ref_id: str) -> list[tuple[str, str]]:
        return [(d, c) for r, d, c in self._bindings if r == ref_id]

    def subscribe(self, callback: Callable[[IdentityChange], None], domain: str | None = None) -> None:
        self._subs.append((domain, callback))

    # -- resolution
    def resolve_all(self, live_faces: dict | None = None, live_edges: dict | None = None) -> dict[str, ReferenceOutcome]:
        faces = [r for r in self._refs.values() if r.kind == "face"]
        out = {o.ref_id: o for o in resolve_faces(faces, live_faces or {})}
        for r in self._refs.values():
            if r.kind == "edge":
                out[r.ref_id] = resolve_edge(r, live_edges or {})
        return out

    def reconcile(self, live_faces: dict | None = None, live_edges: dict | None = None) -> list[IdentityChange]:
        now = self.resolve_all(live_faces, live_edges)
        events: list[IdentityChange] = []
        for ref_id, domain, consumer in self._bindings:
            cur, prev = now[ref_id], self._last.get(ref_id)
            if prev is None and cur.change is RefStatus.SAME:
                continue  # first look and nothing changed: nothing to tell anyone
            if prev is not None and (prev.outcome, prev.target, prev.change, [c.key for c in prev.candidates]) == \
                    (cur.outcome, cur.target, cur.change, [c.key for c in cur.candidates]):
                continue
            events.append(IdentityChange(ref_id, domain, consumer, prev.outcome.value if prev else "unknown", cur))
        self._last = now
        for ev in events:
            for dom, cb in self._subs:
                if dom is None or dom == ev.domain:
                    cb(ev)
        return events

    def outcome(self, ref_id: str) -> ReferenceOutcome:
        if ref_id not in self._last:
            raise LookupError("reference %s has not been reconciled yet; call reconcile() first" % ref_id)
        return self._last[ref_id]

    def target(self, ref_id: str) -> str:
        """The current element name, or BlockedReference (with the candidates) when it is not exactly one."""
        return self.outcome(ref_id).require_target()

    def blocked(self, domain: str | None = None) -> list[tuple[str, str, ReferenceOutcome]]:
        return [(d, c, self._last[r]) for r, d, c in self._bindings
                if (domain is None or d == domain) and r in self._last and not self._last[r].usable]

    # -- the person's decision
    def rebind(self, ref_id: str, chosen: str, live_faces: dict | None = None, live_edges: dict | None = None) -> DurableRef:
        """Re-attach a blocked reference to the element ``chosen`` (must be one of its current candidates)."""
        cur = self.outcome(ref_id)
        if chosen not in [c.key for c in cur.candidates]:
            raise ValueError("%s is not a candidate of %s (candidates: %s)"
                             % (chosen, ref_id, ", ".join(c.key for c in cur.candidates) or "none"))
        old = self._refs[ref_id]
        if old.kind == "face":
            faces = live_faces or {}
            new = DurableRef.capture_face(old.owner, faces[chosen], list(faces.values()), ref_id=ref_id)
        else:
            edges = live_edges or {}
            new = DurableRef.capture_edge(old.owner, edges[chosen], list(edges.values()), ref_id=ref_id)
        self._refs[ref_id] = new
        return new

    # -- persistence (no outcomes' targets, no element names)
    def to_dict(self) -> dict:
        d = {"version": 1, "refs": [r.to_dict() for r in self._refs.values()],
             "bindings": [list(b) for b in self._bindings],
             "last": {k: {"outcome": v.outcome.value, "change": v.change.value} for k, v in self._last.items()}}
        assert_no_element_index(d)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "ReferenceRegistry":
        reg = cls()
        for r in d.get("refs", []):
            reg.add(DurableRef.from_dict(r))
        for ref_id, domain, consumer in d.get("bindings", []):
            reg.bind(ref_id, domain, consumer)
        # the previously settled state travels, so a change announced before saving is not announced twice
        for k, v in d.get("last", {}).items():
            reg._last[k] = ReferenceOutcome(k, Outcome(v["outcome"]), RefStatus(v["change"]))
        return reg

    def dumps(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True)

    @classmethod
    def loads(cls, text: str) -> "ReferenceRegistry":
        return cls.from_dict(json.loads(text))
