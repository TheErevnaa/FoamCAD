# SPDX-License-Identifier: LGPL-2.1-or-later
"""Design-intent relations of a dumb solid, and edits that keep them (CR-05).

An imported STEP flange carries no feature tree, yet it still *has* intent: the
counterbore is coaxial with its bore, the six bolt holes sit on one circle at
equal spacing with one radius, the circle is concentric with the bore. A direct
edit that moves one face and leaves the rest is geometrically valid and
silently destroys that intent.

This module infers the relations from the faces alone, plans which further
faces an edit must move to keep them, and checks the edited result against
them. Three layers, each usable on its own:

  * `Model`        -- geometry (`FaceGeom` records) -> cylinders, bolt-circle
                      patterns and `Relation`s. Pure: no kernel calls, so the
                      unit tests run on plain CPython.
  * `propagate`    -- which cylinders must move with the ones the user picked.
  * `verify`       -- evaluate the relations on a predicted or an actual
                      result and classify each as kept / broken / lost.

`geoms_of_shape` is the only function that touches the kernel; it is the
adapter that fills `FaceGeom` from a Part shape.

Beyond plain cylinders it relates countersink cones to their bore (coaxial),
slots (two half-turn ends and the two flats between them, moved as one) and,
opt-in, pairs of mirrored planar walls. Relation kinds and the tolerances they
use are in `Tolerances`. Nothing here
loosens a tolerance to make a relation hold: a relation that is off by more
than `Tolerances.length` is simply not inferred, and one that was inferred and
is off afterwards is reported broken.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field

KIND_COAXIAL = "coaxial"
KIND_CONCENTRIC = "concentric"
KIND_BOLT_CIRCLE = "bolt_circle"
KIND_EQUAL_RADIUS = "equal_radius"
KIND_SYMMETRIC = "symmetric"
KIND_TANGENT = "tangent"
KIND_SLOT = "slot"
KINDS = (KIND_COAXIAL, KIND_CONCENTRIC, KIND_BOLT_CIRCLE, KIND_EQUAL_RADIUS,
         KIND_SYMMETRIC, KIND_TANGENT, KIND_SLOT)

KEPT = "kept"
BROKEN = "broken"
LOST = "lost"
UNVERIFIED = "unverified"

#: A shape with more faces than this is not analysed: a mesh-like import has
#: no intent to recover, and reading the faces costs ~0.15 s per thousand.
#: The caller is told, not left to assume there were no relations. The
#: inference itself is near linear (grid lookups, BUG-534: 60k faces 1.3 s on
#: plain CPython; it was 3000 because the scans were quadratic, 6k faces 6.7 s).
MAX_FACES = 20000
#: Holes of one radius considered for one pattern search.
MAX_PATTERN_CANDIDATES = 60
#: Planar-pair symmetry is looked for only on shapes with at most this many
#: planar faces, and at most this many pairs are listed (BUG-531).
MAX_PLANAR_FACES = 600
MAX_PLANAR_PAIRS = 50
#: A slot end is a half turn of cylinder.
_HALF_TURN = math.pi


@dataclass(frozen=True)
class Tolerances:
    """How close counts as equal. Lengths in mm.

    `length` is an order above the 1e-6 mm resolution STEP writers use and well
    below any feature a person draws; `direction` bounds the sine of the angle
    between two axes. `locate` only finds the face an edit produced; the
    relation itself is then judged with `length`.
    """

    length: float = 1e-5
    direction: float = 1e-6
    locate: float = 1e-3


DEFAULT_TOLERANCES = Tolerances()

Vec = tuple


# ------------------------------------------------------------------ vectors


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a, k):
    return (a[0] * k, a[1] * k, a[2] * k)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _len(a):
    return math.sqrt(_dot(a, a))


def _unit(a):
    n = _len(a)
    return (a[0] / n, a[1] / n, a[2] / n) if n > 0.0 else a


def _canonical(axis):
    """Unit axis with a fixed sign, so parallel axes compare equal."""
    axis = _unit(axis)
    for c in axis:
        if abs(c) > 1e-9:
            return axis if c > 0 else _mul(axis, -1.0)
    return axis


def _perp(v, axis):
    """The part of `v` across the unit `axis`."""
    return _sub(v, _mul(axis, _dot(v, axis)))


def _on_plane(p, axis):
    """Where the line through `p` along unit `axis` meets the origin plane."""
    return _perp(p, axis)


def _parallel(a, b, tol: Tolerances) -> bool:
    return _len(_cross(a, b)) <= tol.direction


def _line_distance(p, q, axis) -> float:
    return _len(_perp(_sub(p, q), axis))


def _fmt(x: float) -> str:
    return f"{x:.6g}"


class _Grid:
    """Records found by grid cell instead of by a scan of every record (BUG-534).

    A record is filed under the one cell its `key` falls in; `near` returns the
    ids filed in every cell within `slack` of a key, lowest id first, so a
    caller that took "the first record that matches" still takes the same one.
    The exact test stays with the caller: the grid only narrows the candidates.

    `slack` is the widest one `near` will be asked for. A cell is at least twice as
    wide, so a lookup visits at most two cells per axis however far the part is from
    the origin (BUG-5235: a wall 500 m out asked for about 400 cells on each of six axes).
    """

    def __init__(self, cell: float, slack: float = 0.0):
        self.cell = max(cell, 2.0 * slack)
        self.cells: dict = {}

    def add(self, rid, key) -> None:
        self.cells.setdefault(tuple(math.floor(v / self.cell) for v in key), []).append(rid)

    def near(self, key, slack: float) -> list:
        ranges = [range(math.floor((v - slack) / self.cell), math.floor((v + slack) / self.cell) + 1)
                  for v in key]
        found = []
        for cell in itertools.product(*ranges):
            found.extend(self.cells.get(cell, ()))
        return sorted(found)


def _line_key(axis, point_on_plane) -> tuple:
    """Grid key of an axis line: its direction up to sign, and where it meets the origin plane."""
    return (abs(axis[0]), abs(axis[1]), abs(axis[2])) + tuple(point_on_plane)


def _line_slack(point_on_plane, tol: "Tolerances") -> float:
    # Two axes `tol.direction` apart meet the origin plane up to that much times the distance apart.
    return 10.0 * tol.length + 4.0 * tol.direction * (_len(point_on_plane) + 1.0) + 10.0 * tol.direction


# --------------------------------------------------------------- the records


@dataclass(frozen=True)
class FaceGeom:
    """What the relation engine knows about one face (1-based `index`).

    `point`/`direction`: for a plane a point on it and the outward unit normal;
    for a cylinder a point on its axis and the canonical unit axis. `span` is
    the cylinder's extent along the axis measured from `point`. `turn` is the
    angle of the cylinder the face covers (2 pi for a whole wall). A cone has
    its apex as `point`, its axis as `direction`, its half angle (radians) as
    `radius`, and `span` along the axis from the apex (BUG-531).
    """

    index: int
    kind: str  # "plane" | "cylinder" | "cone" | "other"
    point: Vec = (0.0, 0.0, 0.0)
    direction: Vec = (0.0, 0.0, 1.0)
    radius: float = 0.0
    internal: bool = False
    turn: float = 0.0
    span: tuple = (0.0, 0.0)
    edges: frozenset = frozenset()

    def translated(self, v) -> "FaceGeom":
        if self.kind == "other":
            return self
        return FaceGeom(self.index, self.kind, _add(self.point, v), self.direction, self.radius,
                        self.internal, self.turn, self.span, self.edges)

    def rotated(self, origin, axis, angle_deg: float) -> "FaceGeom":
        """The face turned `angle_deg` about the line through `origin` along `axis`."""
        if self.kind == "other":
            return self
        k = _unit(axis)
        a = math.radians(angle_deg)
        c, sn = math.cos(a), math.sin(a)

        def turn(v):
            return _add(_add(_mul(v, c), _mul(_cross(k, v), sn)), _mul(k, _dot(k, v) * (1.0 - c)))

        return FaceGeom(self.index, self.kind, _add(origin, turn(_sub(self.point, origin))),
                        turn(self.direction), self.radius, self.internal, self.turn, self.span,
                        self.edges)

    def with_radius(self, radius: float) -> "FaceGeom":
        return FaceGeom(self.index, self.kind, self.point, self.direction, radius,
                        self.internal, self.turn, self.span, self.edges)


@dataclass(frozen=True)
class Cyl:
    """A whole cylindrical wall: every face lying on one cylinder, e.g. both
    halves of a bore a CAD system split at the seam. `id` is its lowest face
    index; `point` is where its axis meets the origin plane, so the axial
    coordinate `lo`..`hi` is absolute along `axis`."""

    id: int
    faces: tuple
    point: Vec
    axis: Vec
    radius: float
    internal: bool
    lo: float
    hi: float
    full: bool
    cone: bool = False  # a countersink or chamfer cone: `radius` is then its half angle (rad)

    def at(self, t: float):
        return _add(self.point, _mul(self.axis, t))

    @property
    def mid(self):
        return self.at((self.lo + self.hi) / 2.0)

    @property
    def kind_word(self) -> str:
        if self.cone:
            return "countersink" if self.internal else "cone"
        return "bore" if self.internal else "boss"

    def describe(self) -> str:
        if self.cone:
            return f"Face{self.id} (cone {_fmt(math.degrees(self.radius))} deg)"
        return f"Face{self.id} (r {_fmt(self.radius)})"


@dataclass(frozen=True)
class Pattern:
    """Whole-wall cylinders of one radius equally spaced on one circle."""

    id: str
    members: tuple  # Cyl ids, ordered by angle
    centre: Vec  # on the pattern axis, in the origin plane
    axis: Vec
    pitch_radius: float
    count: int
    radius: float
    internal: bool

    @property
    def pitch_diameter(self) -> float:
        return 2.0 * self.pitch_radius


@dataclass(frozen=True)
class Relation:
    """One inferred relation. `members` are Cyl ids (tangent: face indices);
    `faces` is every face of the model involved, for highlighting."""

    id: str
    kind: str
    members: tuple
    faces: tuple
    label: str
    data: dict = field(default_factory=dict, compare=False, hash=False)


@dataclass(frozen=True)
class Outcome:
    relation: Relation
    status: str
    reason: str = ""
    maintained: bool = True

    def as_dict(self) -> dict:
        return {"id": self.relation.id, "kind": self.relation.kind, "label": self.relation.label,
                "status": self.status, "reason": self.reason, "maintained": self.maintained,
                "faces": [f"Face{i}" for i in self.relation.faces]}


# ----------------------------------------------------------------- the model


class Model:
    """Cylinders, patterns and relations of one set of `FaceGeom`s."""

    def __init__(self, geoms, tol: Tolerances = DEFAULT_TOLERANCES, planes=(), infer=True):
        self.tol = tol
        self.geoms = {g.index: g for g in geoms}
        self.skipped = ""
        if len(self.geoms) > MAX_FACES:
            self.skipped = (f"the shape has {len(self.geoms)} faces; relations are inferred "
                            f"for up to {MAX_FACES}")
            self.cylinders, self.patterns, self.relations = {}, {}, []
            self.cyl_of_face = {}
            return
        self.cylinders = _cylinders(self.geoms.values(), tol)
        self.cyl_of_face = {f: c.id for c in self.cylinders.values() for f in c.faces}
        self.patterns = {p.id: p for p in _patterns(self.cylinders, tol)} if infer else {}
        self.relations = self._infer(planes) if infer else []

    # -- queries
    def cyl(self, face_index: int):
        """The whole-wall cylinder a face belongs to, or None."""
        cid = self.cyl_of_face.get(face_index)
        return self.cylinders.get(cid) if cid is not None else None

    def pattern_of(self, cyl_id: int):
        for p in self.patterns.values():
            if cyl_id in p.members:
                return p
        return None

    def relation(self, rid: str):
        return next((r for r in self.relations if r.id == rid), None)

    def involving(self, face_indices) -> list:
        wanted = set(face_indices)
        return [r for r in self.relations if wanted & set(r.faces)]

    def flats_of(self, cyl_ids) -> list:
        """Faces that travel with the slot ends among `cyl_ids` (the flats between them)."""
        wanted = set(cyl_ids)
        return sorted({f for r in self.relations if r.kind == KIND_SLOT and wanted & set(r.members)
                       for f in r.data["flats"]})

    def _turn_of(self, cyl: Cyl) -> float:
        return sum(self.geoms[f].turn for f in cyl.faces)

    # -- inference
    def _infer(self, planes) -> list:
        tol = self.tol
        out: list = []
        full = [c for c in self.cylinders.values() if c.full]
        plain = [c for c in full if not c.cone]
        # coaxial: whole walls of one kind (all bores, or all bosses) on one axis line;
        # concentric: two such groups, or a group and a bolt circle, sharing an axis line.
        lines: list = []
        grid = _Grid(0.01, max((_line_slack(c.point, tol) for c in full), default=0.0))
        for c in sorted(full, key=lambda c: c.id):
            key = _line_key(c.axis, c.point)
            for k in grid.near(key, _line_slack(c.point, tol)):
                ln = lines[k]
                if _parallel(ln["axis"], c.axis, tol) and                         _line_distance(ln["point"], c.point, ln["axis"]) <= tol.length:
                    ln["cyls"].append(c)
                    break
            else:
                grid.add(len(lines), key)
                lines.append({"axis": c.axis, "point": c.point, "cyls": [c]})
        sides_of: dict = {}
        for ln in lines:
            sides = []
            for internal in (True, False):
                g = [c for c in ln["cyls"] if c.internal == internal]
                if not g:
                    continue
                ids = tuple(c.id for c in g)
                if len(g) >= 2:
                    out.append(Relation(
                        f"coaxial:{','.join(map(str, ids))}", KIND_COAXIAL, ids, self._faces(ids),
                        "Coaxial: " + ", ".join(c.describe() for c in g)))
                sides.append((False, ids, internal))
            sides_of[id(ln)] = sides
        for p in self.patterns.values():
            out.append(Relation(
                p.id, KIND_BOLT_CIRCLE, p.members, self._faces(p.members),
                f"Bolt circle: {p.count} x {'hole' if p.internal else 'boss'} r {_fmt(p.radius)} "
                f"equally spaced on pitch diameter {_fmt(p.pitch_diameter)}",
                {"pattern": p.id}))
            out.append(Relation(
                f"equal_radius:{','.join(map(str, p.members))}", KIND_EQUAL_RADIUS, p.members,
                self._faces(p.members), f"Equal radius: {p.count} x r {_fmt(p.radius)}",
                {"pattern": p.id}))
        for ln in lines:
            sides = list(sides_of[id(ln)])
            for p in self.patterns.values():
                if _parallel(ln["axis"], p.axis, tol) and                         _line_distance(ln["point"], p.centre, p.axis) <= tol.length:
                    sides.append((True, p.members, p.internal))
            for (pa, ia, fa), (pb, ib, fb) in itertools.combinations(sides, 2):
                if not pa and not pb and fa == fb:
                    continue  # two walls of one kind: that is the coaxial relation
                ids = tuple(ia) + tuple(ib)
                mixed = fa != fb
                word = lambda is_p, i, f: (  # noqa: E731
                    "bolt circle" if is_p else ("bore " if f else "outer wall ") + ", ".join(f"Face{x}" for x in i))
                out.append(Relation(
                    f"concentric:{','.join(map(str, ia))}|{','.join(map(str, ib))}", KIND_CONCENTRIC,
                    ids, self._faces(ids),
                    f"Concentric: {word(pa, ia, fa)} with {word(pb, ib, fb)}",
                    {"a": (pa, tuple(ia)), "b": (pb, tuple(ib)), "mixed": mixed}))
        # symmetric pairs about the supplied planes (cylinders only; see KNOWN_ISSUES)
        in_pattern = {m: p.id for p in self.patterns.values() for m in p.members}
        seen = set()
        by_mid = _Grid(0.01)
        plain_of = {c.id: c for c in plain}
        for c in plain:
            by_mid.add(c.id, c.mid)
        for plane_point, plane_normal in planes:
            n = _unit(plane_normal)
            for a in sorted(plain, key=lambda c: c.id):
                pa = a.mid
                reflected = _sub(pa, _mul(n, 2.0 * _dot(_sub(pa, plane_point), n)))
                for b in (plain_of[i] for i in by_mid.near(reflected, 10.0 * tol.length) if i > a.id):
                    if (a.id, b.id) in seen:
                        continue
                    if in_pattern.get(a.id) is not None and in_pattern.get(a.id) == in_pattern.get(b.id):
                        continue
                    if not _mirrored(a, b, plane_point, n, tol):
                        continue
                    if _parallel(a.axis, b.axis, tol) and _line_distance(a.point, b.point, a.axis) <= tol.length:
                        continue  # BUG-4541: two walls on one axis (a shaft's two journals) are coaxial, not a mirror pair
                    seen.add((a.id, b.id))
                    out.append(Relation(
                        f"symmetric:{a.id},{b.id}", KIND_SYMMETRIC, (a.id, b.id), self._faces((a.id, b.id)),
                        f"Symmetric: Face{a.id} and Face{b.id} (r {_fmt(a.radius)})",
                        {"plane": (plane_point, n)}))
        out.extend(self._slots())
        out.extend(self._planar_symmetry(planes))
        # tangent: a plane or cylinder face meeting a cylinder face edge to edge, tangentially
        by_edge: dict = {}
        for g in self.geoms.values():
            if g.kind in ("plane", "cylinder"):
                for e in g.edges:
                    by_edge.setdefault(e, []).append(g.index)
        pairs = set()
        for faces in by_edge.values():
            for i, j in itertools.combinations(sorted(set(faces)), 2):
                pairs.add((i, j))
        for i, j in sorted(pairs):
            if _tangent(self.geoms[i], self.geoms[j], tol):
                out.append(Relation(f"tangent:{i},{j}", KIND_TANGENT, (i, j), (i, j),
                                    f"Tangent: Face{i} and Face{j}"))
        return out

    def _slots(self) -> list:
        """Slots: two half-turn ends of one radius joined by two tangent flats."""
        tol = self.tol
        ends = sorted((c for c in self.cylinders.values()
                       if not c.cone and not c.full and abs(self._turn_of(c) - _HALF_TURN) <= 1e-3),
                      key=lambda c: c.id)
        if len(ends) < 2 or len(ends) > 200:
            return []
        planes = [g for g in self.geoms.values() if g.kind == "plane"]
        out = []
        for a, b in itertools.combinations(ends, 2):
            if a.internal != b.internal or abs(a.radius - b.radius) > tol.length \
                    or not _parallel(a.axis, b.axis, tol) \
                    or abs(a.lo - b.lo) > tol.length or abs(a.hi - b.hi) > tol.length:
                continue
            d = _perp(_sub(b.point, a.point), a.axis)
            length = _len(d)
            if length <= 10.0 * tol.length:
                continue
            along = _unit(d)
            edges_a = set().union(*(self.geoms[f].edges for f in a.faces))
            edges_b = set().union(*(self.geoms[f].edges for f in b.faces))
            flats = []
            for g in planes:
                if abs(_dot(g.direction, a.axis)) > tol.direction \
                        or abs(_dot(g.direction, along)) > tol.direction:
                    continue
                if not (g.edges & edges_a and g.edges & edges_b):
                    continue
                if all(any(_tangent(g, self.geoms[f], tol) for f in end.faces) for end in (a, b)):
                    flats.append(g)
            if len(flats) != 2 or _dot(flats[0].direction, flats[1].direction) > -1.0 + 1e-6:
                continue
            ids = (a.id, b.id)
            idx = tuple(sorted(g.index for g in flats))
            out.append(Relation(
                f"slot:{a.id},{b.id}", KIND_SLOT, ids, self._faces(ids + idx),
                f"Slot: Face{a.id} and Face{b.id} (r {_fmt(a.radius)}, ends {_fmt(length)} apart)",
                {"flats": idx, "length": length}))
        return out

    def _planar_symmetry(self, planes) -> list:
        """Mirrored planar walls about the supplied planes: listed, never on by default."""
        tol = self.tol
        flat = sorted((g for g in self.geoms.values() if g.kind == "plane"), key=lambda g: g.index)
        if len(flat) < 2 or len(flat) > MAX_PLANAR_FACES:
            return []
        buckets: dict = {}
        for g in flat:
            buckets.setdefault(_plane_key(g.direction, g.point), []).append(g)
        out, seen = [], set()
        for plane_point, plane_normal in planes:
            n = _unit(plane_normal)
            for a in flat:
                reflected_n = _sub(a.direction, _mul(n, 2.0 * _dot(a.direction, n)))
                reflected_p = _sub(a.point, _mul(n, 2.0 * _dot(_sub(a.point, plane_point), n)))
                for b in buckets.get(_plane_key(reflected_n, reflected_p), ()):
                    if b.index <= a.index or (a.index, b.index) in seen:
                        continue
                    if not _mirrored_planes(a, b, plane_point, n, tol):
                        continue
                    seen.add((a.index, b.index))
                    out.append(Relation(
                        f"symmetric:{a.index},{b.index}", KIND_SYMMETRIC, (a.index, b.index),
                        (a.index, b.index), f"Symmetric planes: Face{a.index} and Face{b.index}",
                        {"plane": (plane_point, n), "planar": True, "opt_in": True}))
        return out[:MAX_PLANAR_PAIRS]

    def _faces(self, ids) -> tuple:
        faces: list = []
        for i in ids:
            c = self.cylinders.get(i)
            faces.extend(c.faces if c is not None else (i,))
        return tuple(sorted(set(faces)))

    # -- predicted state
    def moved(self, moves=None, radius_delta=None) -> "Model":
        """The same faces after translating Cyls by `moves` {cyl id: vector} and
        growing them by `radius_delta` {cyl id: mm}. Face indices are unchanged."""
        flats = {}
        for r in self.relations:  # the flats of a slot travel when both ends do
            if r.kind == KIND_SLOT and moves and all(m in moves for m in r.members) \
                    and _same(moves[r.members[0]], moves[r.members[1]], self.tol):
                flats.update({f: moves[r.members[0]] for f in r.data["flats"]})
        geoms = []
        for g in self.geoms.values():
            cid = self.cyl_of_face.get(g.index)
            if cid is not None:
                if moves and cid in moves:
                    g = g.translated(moves[cid])
                if radius_delta and cid in radius_delta:
                    g = g.with_radius(g.radius + radius_delta[cid])
            elif g.index in flats:
                g = g.translated(flats[g.index])
            geoms.append(g)
        return Model(geoms, self.tol, infer=False)

    def shifted(self, face_moves) -> "Model":
        """The same faces after translating individual faces {face index: vector}."""
        return Model([g.translated(face_moves[g.index]) if g.index in face_moves else g
                      for g in self.geoms.values()], self.tol, infer=False)

    def transformed(self, indices, fn) -> "Model":
        """The same faces after `fn(FaceGeom) -> FaceGeom` applied to faces `indices`."""
        keep = set(indices)
        return Model([fn(g) if g.index in keep else g for g in self.geoms.values()],
                     self.tol, infer=False)

    # -- evaluation of one relation on this model's geometry
    def holds(self, rel: Relation, geoms=None) -> tuple:
        """(True, '') or (False, why) for `rel` evaluated on this model.

        Cylinder members are looked up by face (`rel.faces`), so the relation
        survives the cylinders being moved or resized. `geoms` overrides the
        tangent partners (used when the model is a located actual result)."""
        tol = self.tol
        if rel.kind == KIND_TANGENT:
            return self._tangent_holds(rel)
        if rel.kind == KIND_SYMMETRIC and rel.data.get("planar"):
            a, b = (self.geoms.get(i) for i in rel.members)
            if a is None or b is None:
                return False, "a face of the relation no longer exists"
            plane_point, n = rel.data["plane"]
            if not _mirrored_planes(a, b, plane_point, n, tol):
                return False, "the walls are no longer mirror images about the plane"
            return True, ""
        cyls = []
        for cid in rel.members:
            c = self.cyl(cid) if cid in self.geoms else None
            cyls.append(c)
        if any(c is None for c in cyls):
            return False, "a face of the relation no longer exists"
        if rel.kind == KIND_COAXIAL:
            return _all_coaxial(cyls, tol)
        if rel.kind == KIND_EQUAL_RADIUS:
            r0 = cyls[0].radius
            for c in cyls[1:]:
                if abs(c.radius - r0) > tol.length:
                    return False, f"radii differ: {_fmt(r0)} and {_fmt(c.radius)} mm"
            return True, ""
        if rel.kind == KIND_BOLT_CIRCLE:
            fit = _fit_pattern(cyls, tol)
            if fit is None:
                return False, "the holes no longer lie equally spaced on one circle"
            return True, ""
        if rel.kind == KIND_CONCENTRIC:
            lines = []
            for is_pattern, ids in (rel.data["a"], rel.data["b"]):
                walls = [self.cyl(i) for i in ids]
                if any(c is None for c in walls):
                    return False, "a face of the relation no longer exists"
                if is_pattern:
                    fit = _fit_pattern(walls, tol)
                    if fit is None:
                        return False, "the bolt circle is no longer a circle"
                    lines.append((fit[0], fit[2]))
                else:
                    ok, why = _all_coaxial(walls, tol)
                    if not ok:
                        return False, why
                    lines.append((walls[0].point, walls[0].axis))
            (p0, d0), (p1, d1) = lines
            if not _parallel(d0, d1, tol):
                return False, "the axes are no longer parallel"
            off = _line_distance(p0, p1, d0)
            if off > tol.length:
                return False, f"the axes are {_fmt(off)} mm apart"
            return True, ""
        if rel.kind == KIND_SLOT:
            return self._slot_holds(rel, cyls)
        if rel.kind == KIND_SYMMETRIC:
            plane_point, n = rel.data["plane"]
            a, b = cyls
            if not _mirrored(a, b, plane_point, n, tol):
                return False, "the pair is no longer a mirror image about the plane"
            return True, ""
        return False, f"unknown relation kind {rel.kind}"

    def _slot_holds(self, rel, ends) -> tuple:
        tol = self.tol
        a, b = ends
        if abs(a.radius - b.radius) > tol.length:
            return False, f"the slot ends differ in radius: {_fmt(a.radius)} and {_fmt(b.radius)} mm"
        if not _parallel(a.axis, b.axis, tol):
            return False, "the slot ends are no longer parallel"
        length = _len(_perp(_sub(b.point, a.point), a.axis))
        if abs(length - rel.data["length"]) > tol.length:
            return False, (f"the slot ends are {_fmt(length)} mm apart, not "
                           f"{_fmt(rel.data['length'])} mm")
        for f in rel.data["flats"]:
            flat = self.geoms.get(f)
            if flat is None:
                return False, "a flat of the slot no longer exists"
            for end in (a, b):
                if not any(_tangent(flat, self.geoms[x], tol) for x in end.faces if x in self.geoms):
                    return False, f"Face{f} is no longer tangent to a slot end"
        return True, ""

    def _tangent_holds(self, rel) -> tuple:
        i, j = rel.members
        a, b = self.geoms.get(i), self.geoms.get(j)
        if a is None or b is None:
            return False, "a face of the relation no longer exists"
        if _tangent(a, b, self.tol):
            return True, ""
        return False, "the faces are no longer tangent"


# ------------------------------------------------------- geometry predicates


def _tangent(a: FaceGeom, b: FaceGeom, tol: Tolerances) -> bool:
    if a.kind == "cylinder" and b.kind == "plane":
        a, b = b, a
    if a.kind == "plane" and b.kind == "cylinder":
        if abs(_dot(a.direction, b.direction)) > tol.direction:
            return False  # axis not parallel to the plane
        offset = abs(_dot(_sub(b.point, a.point), a.direction))
        return abs(offset - b.radius) <= tol.length
    if a.kind == "cylinder" and b.kind == "cylinder":
        if not _parallel(a.direction, b.direction, tol):
            return False
        d = _line_distance(a.point, b.point, a.direction)
        return abs(d - (a.radius + b.radius)) <= tol.length or abs(d - abs(a.radius - b.radius)) <= tol.length \
            if d > tol.length else False
    return False


def _mirrored(a: Cyl, b: Cyl, plane_point, n, tol: Tolerances) -> bool:
    if a.internal != b.internal or abs(a.radius - b.radius) > tol.length:
        return False
    if abs((a.hi - a.lo) - (b.hi - b.lo)) > tol.length:
        return False
    pa = a.mid
    reflected = _sub(pa, _mul(n, 2.0 * _dot(_sub(pa, plane_point), n)))
    if _len(_sub(reflected, b.mid)) > tol.length:
        return False
    if _len(_sub(pa, b.mid)) <= tol.length:
        return False  # the same cylinder, or one lying in the plane
    ra = _sub(a.axis, _mul(n, 2.0 * _dot(a.axis, n)))
    return _parallel(ra, b.axis, tol)


def _plane_key(direction, point):
    """Bucket of a plane for the mirror-pair lookup (rounded; the exact test follows)."""
    return (round(direction[0], 3) + 0.0, round(direction[1], 3) + 0.0, round(direction[2], 3) + 0.0,
            round(_dot(point, direction), 3) + 0.0)


def _mirrored_planes(a: FaceGeom, b: FaceGeom, plane_point, n, tol: Tolerances) -> bool:
    if a.kind != "plane" or b.kind != "plane" or a.index == b.index:
        return False
    if _len(_cross(a.direction, b.direction)) <= tol.direction and _dot(a.direction, b.direction) > 0 \
            and abs(_dot(_sub(a.point, b.point), b.direction)) <= tol.length:
        return False  # one plane seen twice
    reflected_n = _sub(a.direction, _mul(n, 2.0 * _dot(a.direction, n)))
    if _len(_sub(reflected_n, b.direction)) > tol.direction:
        return False
    reflected_p = _sub(a.point, _mul(n, 2.0 * _dot(_sub(a.point, plane_point), n)))
    return abs(_dot(_sub(reflected_p, b.point), b.direction)) <= tol.length


def _all_coaxial(cyls, tol: Tolerances) -> tuple:
    ref = cyls[0]
    for c in cyls[1:]:
        if not _parallel(ref.axis, c.axis, tol):
            return False, f"the axes of Face{ref.id} and Face{c.id} are no longer parallel"
        off = _line_distance(ref.point, c.point, ref.axis)
        if off > tol.length:
            return False, f"Face{c.id} is {_fmt(off)} mm off the axis of Face{ref.id}"
    return True, ""


def _basis(axis):
    helper = (1.0, 0.0, 0.0) if abs(axis[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = _unit(_cross(axis, helper))
    return u, _cross(axis, u)


def _fit_pattern(cyls, tol: Tolerances):
    """(centre, pitch radius, axis) when `cyls` are parallel, equal-radius and
    equally spaced on one circle, else None. The centre is in the origin plane."""
    if len(cyls) < 3:
        return None
    axis = cyls[0].axis
    for c in cyls:
        if not _parallel(axis, c.axis, tol) or c.internal != cyls[0].internal or \
                abs(c.radius - cyls[0].radius) > tol.length:
            return None
    u, v = _basis(axis)
    pts = []
    for c in cyls:
        p = _on_plane(c.point, axis)
        pts.append((_dot(p, u), _dot(p, v)))
    circle = None
    for i, j, k in itertools.combinations(range(len(pts)), 3):
        circle = _circle(pts[i], pts[j], pts[k])
        if circle is not None:
            break
    if circle is None:
        return None
    cx, cy, rho = circle
    if rho <= tol.length:
        return None
    angles = []
    for x, y in pts:
        if abs(math.hypot(x - cx, y - cy) - rho) > tol.length:
            return None
        angles.append(math.atan2(y - cy, x - cx))
    angles.sort()
    n = len(angles)
    gaps = [(angles[(i + 1) % n] - angles[i]) % (2.0 * math.pi) for i in range(n)]
    if any(abs(g - 2.0 * math.pi / n) * rho > 2.0 * tol.length for g in gaps):
        return None
    return _add(_mul(u, cx), _mul(v, cy)), rho, axis


def _circle(p, q, r):
    ax, ay = p
    bx, by = q
    cx, cy = r
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return None
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay)
          + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx)
          + (cx * cx + cy * cy) * (bx - ax)) / d
    return ux, uy, math.hypot(ax - ux, ay - uy)


# ------------------------------------------------------- building the groups


def _cylinders(geoms, tol: Tolerances) -> dict:
    groups: list = []
    walls = sorted((g for g in geoms if g.kind in ("cylinder", "cone")), key=lambda g: g.index)
    grid = _Grid(0.01, max((_line_slack(_on_plane(g.point, _canonical(g.direction)), tol) for g in walls),
                           default=0.0))
    for g in walls:
        cone = g.kind == "cone"
        axis = _canonical(g.direction)
        flip = _dot(axis, g.direction) < 0.0
        base = _dot(g.point, axis)
        span = (-g.span[1], -g.span[0]) if flip else g.span
        lo, hi = base + span[0], base + span[1]
        foot = _on_plane(g.point, axis)
        key = _line_key(axis, foot)
        for grp in (groups[k] for k in grid.near(key, _line_slack(foot, tol))):
            if grp["cone"] == cone and grp["internal"] == g.internal and \
                    abs(grp["radius"] - g.radius) <= tol.length and \
                    _parallel(grp["axis"], axis, tol) and \
                    _line_distance(grp["point"], g.point, axis) <= tol.length and \
                    (not cone or abs(grp["apex"] - base) <= tol.length):
                grp["parts"].append((g.index, lo, hi, g.turn))
                break
        else:
            grid.add(len(groups), key)
            groups.append({"parts": [(g.index, lo, hi, g.turn)], "point": foot, "axis": axis,
                           "radius": g.radius, "internal": g.internal, "cone": cone, "apex": base})
    out = {}
    for grp in groups:
        for parts in _contiguous(grp["parts"], tol.length):
            faces = tuple(sorted(p[0] for p in parts))
            out[faces[0]] = Cyl(faces[0], faces, grp["point"], grp["axis"], grp["radius"], grp["internal"],
                                min(p[1] for p in parts), max(p[2] for p in parts),
                                sum(p[3] for p in parts) >= 2.0 * math.pi - 1e-6, grp["cone"])
    return out


def _contiguous(parts, slack: float) -> list:
    """BUG-4541: the faces of one cylinder split into walls that meet along the axis. Both halves of a seam-split
    bore are one wall; the two d20 journals of a stepped shaft, with the d30 step between them, are two, so a
    Pull of one leaves the other alone. `parts` are (face, lo, hi, turn)."""
    runs: list = []
    for part in sorted(parts, key=lambda p: (p[1], p[2])):
        if runs and part[1] <= max(p[2] for p in runs[-1]) + slack:
            runs[-1].append(part)
        else:
            runs.append([part])
    return runs


def _patterns(cyls: dict, tol: Tolerances) -> list:
    classes: list = []
    grid = _Grid(0.001)
    for c in sorted((c for c in cyls.values() if c.full and not c.cone), key=lambda c: c.id):
        key = (1.0 if c.internal else 0.0, c.radius, abs(c.axis[0]), abs(c.axis[1]), abs(c.axis[2]))
        for k in (classes[i] for i in grid.near(key, 10.0 * max(tol.length, tol.direction))):
            r = k[0]
            if r.internal == c.internal and abs(r.radius - c.radius) <= tol.length and \
                    _parallel(r.axis, c.axis, tol):
                k.append(c)
                break
        else:
            grid.add(len(classes), key)
            classes.append([c])
    found: list = []
    for k in classes:
        if len(k) < 3 or len(k) > MAX_PATTERN_CANDIDATES:
            continue
        candidates: dict = {}
        for trio in itertools.combinations(k, 3):
            u, v = _basis(k[0].axis)
            pts = []
            for c in trio:
                p = _on_plane(c.point, k[0].axis)
                pts.append((_dot(p, u), _dot(p, v)))
            circle = _circle(*pts)
            if circle is None:
                continue
            cx, cy, rho = circle
            members = []
            for c in k:
                p = _on_plane(c.point, k[0].axis)
                if abs(math.hypot(_dot(p, u) - cx, _dot(p, v) - cy) - rho) <= tol.length:
                    members.append(c)
            if len(members) < 3:
                continue
            key = frozenset(m.id for m in members)
            if key not in candidates and _fit_pattern(members, tol) is not None:
                candidates[key] = members
        used: set = set()
        for key, members in sorted(candidates.items(), key=lambda kv: (-len(kv[0]), sorted(kv[0]))):
            if key & used:
                continue
            used |= key
            centre, rho, axis = _fit_pattern(members, tol)
            u, v = _basis(axis)
            ordered = sorted(members, key=lambda c: math.atan2(
                _dot(_on_plane(c.point, axis), v) - _dot(centre, v),
                _dot(_on_plane(c.point, axis), u) - _dot(centre, u)))
            ids = tuple(c.id for c in ordered)
            found.append(Pattern(f"bolt_circle:{','.join(map(str, ids))}", ids, centre, axis, rho,
                                 len(ids), members[0].radius, members[0].internal))
    return found


# ----------------------------------------------------------------- planning


@dataclass
class Plan:
    """Which cylinders move, by how much, and why each one is in the set."""

    moves: dict = field(default_factory=dict)  # Cyl id -> translation (mm)
    radius_delta: dict = field(default_factory=dict)  # Cyl id -> mm
    followed: dict = field(default_factory=dict)  # Cyl id -> relation id that pulled it in
    conflicts: list = field(default_factory=list)

    @property
    def cylinders(self) -> list:
        return sorted(set(self.moves) | set(self.radius_delta))


def _same(a, b, tol: Tolerances) -> bool:
    return _len(_sub(a, b)) <= tol.length


def _axial(g: FaceGeom, axis) -> tuple:
    """(lo, hi) of a cylinder or cone face along `axis`, as `_cylinders` measures it."""
    flip = _dot(axis, g.direction) < 0.0
    base = _dot(g.point, axis)
    span = (-g.span[1], -g.span[0]) if flip else g.span
    return base + span[0], base + span[1]


def apart_faces(model: Model, picked, faces) -> list:
    """The `faces` (indices) an edit of `picked` changes that do not touch the picked walls along the axis:
    the other d20 end of a stepped shaft, not the second half of a seam-split wall (PLAN-027 SN, BUG-3669).
    Faces on another axis (a relation partner) count as apart."""
    geoms = [model.geoms.get(i) for i in picked]
    if not geoms or any(g is None or g.kind not in ("cylinder", "cone") for g in geoms):
        return []
    axis = _canonical(geoms[0].direction)
    reach = [_axial(g, axis) for g in geoms]
    rest = [i for i in faces if i not in set(picked)]
    grown = True
    while grown:
        grown = False
        for i in list(rest):
            g = model.geoms.get(i)
            if g is None or g.kind not in ("cylinder", "cone") or not _parallel(g.direction, axis, model.tol) \
                    or _line_distance(g.point, geoms[0].point, axis) > model.tol.length:
                continue
            lo, hi = _axial(g, axis)
            if any(lo <= b + model.tol.length and a <= hi + model.tol.length for a, b in reach):
                reach.append((lo, hi))
                rest.remove(i)
                grown = True
    return sorted(rest)


def default_enabled(model: Model) -> list:
    """Ids of the relations kept unless the user unticks them.

    A relation joining a bore (or a bolt circle of bores) to an outer wall is
    left out: moving the hole cannot move the part's outline, so the edit would
    always be refused. It stays in the checklist, unticked and labelled, and
    the user can still tick it to have the edit refused on its account. An
    opt-in relation (mirrored planar walls) is likewise listed but off until
    ticked: most edits of a wall mean to move it."""
    return [r.id for r in model.relations if not r.data.get("mixed") and not r.data.get("opt_in")]


def propagate(model: Model, moves=None, radius_delta=None, enabled=None) -> Plan:
    """Close the picked edit over the maintained relations.

    `moves` {Cyl id: translation} and `radius_delta` {Cyl id: mm} are the
    user's picks. A maintained relation that the picks would leave half-moved
    pulls in the rest of its members: a coaxial or concentric group follows a
    sideways move, a bolt circle translates as a unit, a mirrored partner moves
    by the mirrored vector, equal radii grow together. Two relations that ask
    the same cylinder for different motion are a conflict, never resolved by
    picking one, and so is a relation that would need an outer wall to follow
    a hole.
    """
    tol = model.tol
    plan = Plan(moves=dict(moves or {}), radius_delta=dict(radius_delta or {}))
    keep = None if enabled is None else set(enabled)
    picked = list(plan.moves) + list(plan.radius_delta)
    kind_flag = model.cylinders[picked[0]].internal if picked else True

    def assign(rel, m, want):
        c = model.cylinders[m]
        have = plan.moves.get(m)
        if have is None:
            if c.internal != kind_flag:
                plan.conflicts.append(
                    f"{rel.label}: Face{m} is an {'inner' if c.internal else 'outer'} wall and "
                    f"cannot follow a {'hole' if kind_flag else 'boss'}")
                return False
            plan.moves[m] = want
            plan.followed.setdefault(m, rel.id)
            return True
        if not _same(have, want, tol) and rel.kind != KIND_BOLT_CIRCLE:
            plan.conflicts.append(
                f"{rel.label}: Face{m} would move by {_vec(have)} and also by {_vec(want)}")
        return False

    for _ in range(len(model.cylinders) + 2):
        changed = False
        for rel in model.relations:
            if keep is not None and rel.id not in keep:
                continue
            if rel.kind == KIND_EQUAL_RADIUS:
                sized = [m for m in rel.members if m in plan.radius_delta]
                if sized:
                    delta = plan.radius_delta[sized[0]]
                    for m in rel.members:
                        have = plan.radius_delta.get(m)
                        if have is None:
                            plan.radius_delta[m] = delta
                            plan.followed.setdefault(m, rel.id)
                            changed = True
                        elif abs(have - delta) > tol.length:
                            plan.conflicts.append(
                                f"{rel.label}: Face{m} would change by {_fmt(have)} mm but "
                                f"Face{sized[0]} by {_fmt(delta)} mm")
                continue
            if rel.kind == KIND_CONCENTRIC:
                sides = (rel.data["a"], rel.data["b"])
                lead_vec, lead_side = None, None
                for n, (is_pattern, ids) in enumerate(sides):
                    moved = [plan.moves[i] for i in ids if i in plan.moves]
                    if is_pattern:
                        # a bolt circle's centre moves only when the whole circle slides
                        if len(moved) == len(ids) and all(_same(v, moved[0], tol) for v in moved):
                            lead_vec, lead_side = moved[0], n
                    elif moved:
                        lead_vec, lead_side = moved[0], n
                    if lead_vec is not None:
                        break
                if lead_vec is None:
                    continue
                axis = model.cylinders[rel.members[0]].axis
                if _len(_perp(lead_vec, axis)) <= tol.length:
                    continue  # a slide along the axis keeps the axis
                for m in sides[1 - lead_side][1]:
                    changed |= assign(rel, m, lead_vec)
                continue
            if rel.kind == KIND_COAXIAL:
                moving = [m for m in rel.members if m in plan.moves]
                if not moving:
                    continue
                vec = plan.moves[moving[0]]
                if _len(_perp(vec, model.cylinders[rel.members[0]].axis)) <= tol.length:
                    continue
                for m in rel.members:
                    changed |= assign(rel, m, vec)
                continue
            if rel.kind == KIND_BOLT_CIRCLE:
                moving = [m for m in rel.members if m in plan.moves]
                if not moving or len(moving) == len(rel.members):
                    continue
                for m in rel.members:
                    changed |= assign(rel, m, plan.moves[moving[0]])
                continue
            if rel.kind == KIND_SLOT:
                moving = [m for m in rel.members if m in plan.moves]
                if not moving:
                    continue
                for m in rel.members:  # the two ends slide together; the flats follow in `moved`
                    changed |= assign(rel, m, plan.moves[moving[0]])
                continue
            if rel.kind == KIND_SYMMETRIC and rel.data.get("planar"):
                continue  # walls are checked, not moved
            if rel.kind == KIND_SYMMETRIC:
                n = rel.data["plane"][1]
                # PLAN-027 BUG-3661: a radius change of one side is mirrored onto its partner (was a refusal)
                sized = [m for m in rel.members if m in plan.radius_delta]
                if sized:
                    delta = plan.radius_delta[sized[0]]
                    for m in rel.members:
                        have = plan.radius_delta.get(m)
                        if have is None:
                            plan.radius_delta[m] = delta
                            plan.followed.setdefault(m, rel.id)
                            changed = True
                        elif abs(have - delta) > tol.length:
                            plan.conflicts.append(
                                f"{rel.label}: Face{m} would change by {_fmt(have)} mm but "
                                f"Face{sized[0]} by {_fmt(delta)} mm")
                for m, other in (rel.members, rel.members[::-1]):
                    if m in plan.moves and other not in plan.moves:
                        v = plan.moves[m]
                        changed |= assign(rel, other, _sub(v, _mul(n, 2.0 * _dot(v, n))))
                        break
                else:
                    if all(m in plan.moves for m in rel.members):
                        a, b = rel.members
                        v = plan.moves[a]
                        want = _sub(v, _mul(n, 2.0 * _dot(v, n)))
                        if not _same(plan.moves[b], want, tol):
                            plan.conflicts.append(
                                f"{rel.label}: Face{b} would move by {_vec(plan.moves[b])}, "
                                f"not the mirrored {_vec(want)}")
        if not changed:
            break
    plan.conflicts = list(dict.fromkeys(plan.conflicts))
    return plan


def _vec(v) -> str:
    return "(" + ", ".join(_fmt(x) for x in v) + ") mm"


def pitch_moves(model: Model, pattern: Pattern, new_pitch_radius: float) -> dict:
    """Radial translation of every member of `pattern` onto a new pitch radius."""
    if new_pitch_radius <= model.tol.length:
        raise ValueError(f"the pitch radius would be {_fmt(new_pitch_radius)} mm")
    moves = {}
    for m in pattern.members:
        c = model.cylinders[m]
        radial = _sub(_on_plane(c.point, pattern.axis), pattern.centre)
        radial = _perp(radial, pattern.axis)
        moves[m] = _mul(_unit(radial), new_pitch_radius - pattern.pitch_radius)
    return moves


def plan_edit(model: Model, mode: str, cyl_id: int, enabled=None, vector=(0.0, 0.0, 0.0),
              pitch_diameter: float = 0.0, radius_delta: float = 0.0) -> Plan:
    """The propagation the options dock previews for one picked hole/boss wall.

    `mode`: "move" (translate by `vector`), "resize" (put the picked hole's bolt
    circle on `pitch_diameter`) or "radius" (change the wall radius by
    `radius_delta`). It mirrors what the Move/Pull handlers do, so the faces the
    dock highlights are the faces the commit moves.
    """
    if mode == "move":
        return propagate(model, moves={cyl_id: tuple(vector)}, enabled=enabled)
    if mode == "resize":
        pattern = model.pattern_of(cyl_id)
        if pattern is None:
            raise ValueError("the picked wall is not a hole or boss of a bolt circle")
        moves = pitch_moves(model, pattern, pitch_diameter / 2.0)
        if enabled is not None and pattern.id not in enabled:
            moves = {cyl_id: moves[cyl_id]}
        return propagate(model, moves=moves, enabled=enabled)
    if mode == "radius":
        return propagate(model, radius_delta={cyl_id: radius_delta}, enabled=enabled)
    raise ValueError(f"unknown edit mode {mode!r}")


# ------------------------------------------------------------ verification


@dataclass
class Report:
    outcomes: list = field(default_factory=list)
    plan: Plan | None = None
    skipped: str = ""

    @property
    def kept(self) -> list:
        return [o for o in self.outcomes if o.status == KEPT]

    @property
    def broken(self) -> list:
        return [o for o in self.outcomes if o.status in (BROKEN, LOST)]

    @property
    def conflicts(self) -> list:
        """Maintained relations the result does not keep: the edit is refused."""
        return [o for o in self.broken if o.maintained]

    @property
    def overridden(self) -> list:
        return [o for o in self.broken if not o.maintained]

    def refusal(self, operation: str) -> str:
        parts = [f"{o.relation.label} -- {o.status}: {o.reason}" for o in self.conflicts]
        ids = ", ".join(o.relation.id for o in self.conflicts)
        # PLAN-027 PR/RW (BUG-3639/3736): the way on in the panel's words; the script route stays in an aside
        # that the panel wording drops (foamcad.facade.messages)
        return (f"{operation} would break protected relation(s): " + "; ".join(parts) +
                f". Nothing was changed. To make this edit anyway, turn off Keep relations in the tool's "
                f"options and apply again (relations= without {ids}, or set maintain_relations=false).")

    def as_payload(self) -> dict:
        moved = []
        if self.plan is not None:
            moved = [{"face": f"Face{c}", "via": self.plan.followed.get(c, "picked")}
                     for c in self.plan.cylinders]
        return {
            "kept": [o.as_dict() for o in self.kept],
            "broken": [o.as_dict() for o in self.overridden],
            "conflicts": [o.as_dict() for o in self.conflicts],
            "unverified": [o.as_dict() for o in self.outcomes if o.status == UNVERIFIED],
            "moved": moved,
            "skipped": self.skipped,
        }

    def summary(self) -> str:
        bits = [f"{len(self.kept)} relation(s) kept"]
        if self.overridden:
            bits.append(f"{len(self.overridden)} broken by override: "
                        + "; ".join(o.relation.label for o in self.overridden))
        unverified = [o for o in self.outcomes if o.status == UNVERIFIED]
        if unverified:
            bits.append(f"{len(unverified)} not verifiable for this edit")
        return "; ".join(bits)


def planar_pull_shifts(model: Model, picked, distance_mm: float) -> dict:
    """{face index: vector} a planar pull of `picked` plane faces by `distance_mm`
    moves: the planes along their outward normals, and the round (cylinder) faces
    tangent to them, which the pull carries along (BUG-532)."""
    shifts: dict = {}
    for i in picked:
        g = model.geoms.get(i)
        if g is not None and g.kind == "plane":
            shifts[i] = _mul(g.direction, distance_mm)
    lead = dict(shifts)
    grown = True
    while grown:
        grown = False
        for r in model.relations:
            if r.kind != KIND_TANGENT:
                continue
            for a, b in (r.members, r.members[::-1]):
                ga, gb = model.geoms.get(a), model.geoms.get(b)
                if a in lead and gb is not None and gb.kind == "cylinder" and b not in shifts \
                        and (ga.kind == "plane" or abs(ga.radius - gb.radius) <= model.tol.length):
                    shifts[b] = lead[a]
                    lead[b] = lead[a]
                    grown = True
    return shifts


def verify(before: Model, predicted: Model, actual: Model | None = None, enabled=None,
           unverified_faces=(), soft_faces=(), consumed=None) -> Report:
    """Judge every relation of `before` on the result.

    `predicted` is `before.moved(...)`. With no `actual`, the relations are
    evaluated on the prediction -- the planning check. With one (the model of
    the kernel's result) each cylinder of the prediction is first located in the
    result by geometry, and the relation is judged on what the kernel built.
    Relations touching `unverified_faces` (faces the edit reshapes in ways this
    module does not predict) are reported UNVERIFIED rather than guessed. A
    tangent relation touching `soft_faces` is predicted, but when the result no
    longer has the predicted faces it is reported UNVERIFIED, not LOST. An
    opt-in relation that is not in `enabled` is not evaluated. `consumed` (face index -> bool), when given,
    says whether a face of the body before no longer bounds the result (buried in added material or cut away).
    A relation whose faces are missing for that reason is judged on what is left of them on the same surface
    (BUG-3792: growing M8's tube wall covers part of a branch bore's r10 saddle end, two smaller r10 faces
    remain); when nothing is left the feature is gone and the relation is LOST (BUG-4014: Q05's flange top
    pulled -17 cuts the r15 counterbore away).
    """
    keep = None if enabled is None else set(enabled)
    skip = set(unverified_faces)
    soft = set(soft_faces)
    report = Report(skipped=before.skipped)
    for rel in before.relations:
        maintained = keep is None or rel.id in keep
        if rel.data.get("opt_in") and not maintained:
            continue
        if skip & set(rel.faces) and rel.kind == KIND_TANGENT:
            report.outcomes.append(Outcome(rel, UNVERIFIED, "the edit reshapes a face of this pair",
                                           maintained))
            continue
        if actual is None:
            ok, why = predicted.holds(rel)
            report.outcomes.append(Outcome(rel, KEPT if ok else BROKEN, why, maintained))
            continue
        mapped = _locate(before, predicted, actual, rel)
        if mapped is None:
            if soft & set(rel.faces) and rel.kind == KIND_TANGENT:
                report.outcomes.append(Outcome(
                    rel, UNVERIFIED, "the pull did not carry this round with the face", maintained))
                continue
            gone = [f for f in rel.faces if consumed is not None and consumed(f)]
            names = ", ".join(f"Face{f}" for f in gone)
            remnant = _locate(before, predicted, actual, rel, remnant=True) if gone else None
            if remnant is not None:
                ok, why = actual.holds(remnant)
                report.outcomes.append(Outcome(
                    rel, KEPT if ok else BROKEN,
                    f"judged on what the edit leaves of {names}" + (f": {why}" if why else ""), maintained))
                continue
            if gone:
                bare = [f for f in gone if f not in predicted.geoms
                        or not _find_faces(predicted.geoms[f], actual, actual.tol.locate)]
                names = ", ".join(f"Face{f}" for f in bare or gone)
            report.outcomes.append(Outcome(
                rel, LOST, f"the edit removes {names} entirely" if gone else "its faces were not found in the result",
                maintained))
            continue
        ok, why = actual.holds(mapped)
        report.outcomes.append(Outcome(rel, KEPT if ok else BROKEN, why, maintained))
    return report


def _locate(before: Model, predicted: Model, actual: Model, rel: Relation, remnant=False):
    """`rel` rewritten onto the faces of `actual` that sit where `predicted`
    says its faces should be, or None when one is missing. With `remnant` a
    whole wall may be found as a part of one (what an edit left of it)."""
    loc = actual.tol.locate
    new_members = []
    if rel.kind == KIND_TANGENT:
        # Tangency is judged on whichever located pair is tangent.
        cand_i = _find_faces(predicted.geoms[rel.members[0]], actual, loc)
        cand_j = _find_faces(predicted.geoms[rel.members[1]], actual, loc)
        for i in cand_i:
            for j in cand_j:
                if i != j and _tangent(actual.geoms[i], actual.geoms[j], actual.tol):
                    return Relation(rel.id, rel.kind, (i, j), (i, j), rel.label)
        if cand_i and cand_j:
            return Relation(rel.id, rel.kind, (cand_i[0], cand_j[0]), (cand_i[0], cand_j[0]), rel.label)
        return None
    if rel.kind == KIND_SYMMETRIC and rel.data.get("planar"):
        found = [_find_faces(predicted.geoms[m], actual, loc) for m in rel.members if m in predicted.geoms]
        if len(found) != 2 or not all(found):
            return None
        return Relation(rel.id, rel.kind, (found[0][0], found[1][0]), (found[0][0], found[1][0]),
                        rel.label, rel.data)
    for cid in rel.members:
        pc = predicted.cylinders.get(cid)
        if pc is None:
            return None
        found = _find_cyl(pc, actual, loc, remnant)
        if found is None:
            return None
        new_members.append(found.id)
    data = dict(rel.data)
    if rel.kind == KIND_SLOT:
        flats = []
        for f in rel.data["flats"]:
            hit = _find_faces(predicted.geoms[f], actual, loc) if f in predicted.geoms else []
            if not hit:
                return None
            flats.append(hit[0])
        data["flats"] = tuple(flats)
    if rel.kind == KIND_CONCENTRIC:
        mapping = dict(zip(rel.members, new_members))
        for key in ("a", "b"):
            is_pattern, ids = rel.data[key]
            data[key] = (is_pattern, tuple(mapping[i] for i in ids))
    return Relation(rel.id, rel.kind, tuple(new_members), tuple(new_members), rel.label, data)


def _find_cyl(pc: Cyl, actual: Model, loc: float, remnant=False):
    best, best_d = None, None
    for c in actual.cylinders.values():
        if c.internal != pc.internal or abs(c.radius - pc.radius) > loc or c.cone != pc.cone \
                or (c.full != pc.full and not (remnant and pc.full)):
            continue
        if not _parallel(c.axis, pc.axis, Tolerances(direction=loc)):
            continue
        d = _line_distance(c.point, pc.point, pc.axis)
        if d <= loc and (best is None or d < best_d):
            best, best_d = c, d
    return best


def _find_faces(pg: FaceGeom, actual: Model, loc: float) -> list:
    out = []
    for g in actual.geoms.values():
        if g.kind != pg.kind:
            continue
        if g.kind == "plane":
            if _dot(g.direction, pg.direction) > 1.0 - loc * loc and \
                    abs(_dot(_sub(g.point, pg.point), pg.direction)) <= loc:
                out.append(g.index)
        elif g.kind == "cylinder":
            if g.internal == pg.internal and abs(g.radius - pg.radius) <= loc and \
                    _len(_cross(g.direction, pg.direction)) <= loc and \
                    _line_distance(g.point, pg.point, pg.direction) <= loc:
                out.append(g.index)
    return out


# ----------------------------------------------------------- shape adapter


def geoms_of_shape(shape) -> list:
    """`FaceGeom`s for the faces of a Part shape (the only kernel contact)."""
    from . import stack  # noqa: PLC0415

    out = []
    for index, face in enumerate(shape.Faces, start=1):
        surface = face.Surface
        name = type(surface).__name__
        edges = frozenset(e.hashCode() for e in face.Edges)
        if name == "Plane":
            try:
                n = stack.outward_normal(face)
            except Exception:  # noqa: BLE001 - a degenerate face has no normal
                out.append(FaceGeom(index, "other"))
                continue
            p = surface.Position
            out.append(FaceGeom(index, "plane", (p.x, p.y, p.z), _unit((n.x, n.y, n.z)), edges=edges))
        elif name == "Cylinder":
            a, c = surface.Axis, surface.Center
            u0, u1, v0, v1 = face.ParameterRange
            internal = stack._is_internal(face)
            out.append(FaceGeom(index, "cylinder", (c.x, c.y, c.z), _unit((a.x, a.y, a.z)),
                                float(surface.Radius), bool(internal), float(u1 - u0),
                                (float(v0), float(v1)), edges))
        elif name == "Cone":
            a, apex = surface.Axis, surface.Apex
            u0, u1, _v0, _v1 = face.ParameterRange
            offsets = [(v.Point - apex).dot(a) for v in face.Vertexes]
            span = (float(min(offsets)), float(max(offsets))) if offsets else (0.0, 0.0)
            internal = stack._is_internal(face)
            out.append(FaceGeom(index, "cone", (apex.x, apex.y, apex.z), _unit((a.x, a.y, a.z)),
                                abs(float(surface.SemiAngle)), bool(internal), float(u1 - u0),
                                span, edges))
        else:
            out.append(FaceGeom(index, "other", edges=edges))
    return out


def symmetry_planes(shape) -> list:
    """Candidate mirror planes: the three bounding-box mid-planes."""
    box = shape.BoundBox
    mid = (box.Center.x, box.Center.y, box.Center.z)
    return [(mid, (1.0, 0.0, 0.0)), (mid, (0.0, 1.0, 0.0)), (mid, (0.0, 0.0, 1.0))]


def geoms_rows(shape) -> list:
    """`geoms_of_shape` as plain rows another process rebuilds with `geoms_from_rows`, edges numbered by their place
    in ``shape.Edges`` (a hashCode holds in one process only; edges are only compared within one model). A pull
    worker sends them so the commit does not walk every face again (0.3 s per model on the pavilion)."""
    numbers = {}
    for i, edge in enumerate(shape.Edges):
        numbers.setdefault(edge.hashCode(), i)
    return [[g.index, g.kind, list(g.point), list(g.direction), g.radius, g.internal, g.turn, list(g.span),
             sorted(numbers[h] for h in g.edges)] for g in geoms_of_shape(shape)]


def geoms_from_rows(rows) -> list:
    return [FaceGeom(int(r[0]), str(r[1]), tuple(r[2]), tuple(r[3]), float(r[4]), bool(r[5]), float(r[6]),
                     tuple(r[7]), frozenset(r[8])) for r in rows]


def model_of_shape(shape, tol: Tolerances = DEFAULT_TOLERANCES, geoms=None) -> Model:
    """`geoms`: the faces as a worker read them from this very shape (`geoms_from_rows`), else read here."""
    return Model(geoms_of_shape(shape) if geoms is None else geoms, tol, planes=symmetry_planes(shape))
