# SPDX-License-Identifier: LGPL-2.1-or-later
"""Internal volume extraction (Master Plan §11.2, FC6, RG4).

The engine behind `CFD.EXTRACT_INTERNAL`: given the walls of a duct or a
casting, find the fluid inside.

**Read this before trusting it.** The operation is RG4-gated, and RG4's
question is not "can you extract a cavity" but *"which assembly and leak
classes can be handled automatically?"* That is a question about limits, and
the answer is bounded. See `Test/rg4_extraction_check.py`, which measures this
module against the corpus, and ADR-RG4-001, which records what it may claim.

The method, and why it is this one:

  * **An enclosed cavity is an inner shell.** A solid with a void has more than
    one shell -- an outer skin, and one inner skin per void -- and `Part.Solid`
    of an inner shell *is* the fluid, exactly. Not approximately: the corpus's
    sealed cases come back at 1e-12 of their closed-form volume. There is no
    seeding, no flood fill, no tolerance to tune, because the kernel already
    knows the topology and we are only asking it.

  * **An open duct has no inner shell**, because its bore reaches the outside.
    So it is not a cavity until its openings are capped, and finding openings
    automatically is the part RG4 exists to be honest about. This module does
    not guess them: caps are supplied. That is §21.5's pre-declared fallback --
    "guided workflow: user picks openings and seed points manually. Slower,
    still complete."

  * **A leak is a gap between solids**, and it is located by measuring, not
    inferred from a failure. "This model leaks" is not an answer; on a real
    casting it means opening the part and hunting.

What it cannot do is as important, and is enforced rather than documented: an
extraction that finds no cavity says so and stops. It never returns "the
bounding box minus the walls" or any other plausible solid, because a wrong
fluid domain meshes and solves and reports, and nothing downstream can tell.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from ..cad.inside import contains
from ..cad.safe_solid import solid_from_shell
from ..cad.volume import report_volume
from .broadphase import box_of, candidate_pairs

#: Gaps at or below this are contact, not a leak.
#:
#: A CAD assembly that was modelled as touching still exports faces that sit
#: nanometres apart. This is the "these are the same surface" bar, well below
#: any feature a mesh resolves and well above OCCT's noise.
CONTACT_TOL_MM = 1e-6

#: Gaps above CONTACT_TOL_MM and at or below this are reported as leaks.
#:
#: Above it, two solids are separate parts rather than a badly-sealed joint --
#: reporting a 500 mm clearance as a leak would bury the 0.1 mm one that
#: matters. There is nothing universal about the number: it is the largest gap
#: still plausibly meant to be a seal, and it is a parameter for exactly that
#: reason.
LEAK_MAX_GAP_MM = 10.0

#: How far a cap plug is grown past the opening it seals.
#:
#: A plug the exact size of the opening meets the wall along a circle and
#: nothing else -- a one-dimensional contact, which fuses into two solids that
#: merely touch, and the bore stays open. It has to overlap the material
#: *around* the opening. Doubling is arbitrary in size and safe in kind: the
#: plug sits entirely outside the opening plane, so no matter how large it is,
#: it cannot take a millimetre off the cavity it is sealing.
CAP_OVERSIZE = 2.0

#: Cells in the seed flood's grid (IB-01).
#:
#: The *answer* -- does the seed's fluid reach the outside -- comes from an
#: exact boolean, not from the grid. The grid only separates the seed's side
#: from the far field so the gap between them can be found on the exact
#: geometry and a path drawn through it; a gap far below the cell size is
#: still found. So this bounds cost (one point classification per cell), not
#: which leaks are detected.
SEED_GRID_CELLS = 16000


class ExtractionError(RuntimeError):
    """The fluid could not be extracted."""


@dataclass
class Cavity:
    """One enclosed fluid volume."""

    volume_mm3: float
    centroid: tuple
    shape: object = field(default=None, repr=False)

    def to_dict(self) -> dict:
        return {
            "volume_mm3": round(self.volume_mm3, 6),
            "centroid": [round(c, 6) for c in self.centroid],
        }


@dataclass
class Leak:
    """A gap where the assembly should have been sealed -- and where it is.

    `location` is a point *on* the gap, not the gap. That distinction is real
    and was found by measuring: two half-blocks separated by 0.1 mm across
    their whole 100x100 mating face have no unique closest point, and OCCT
    returns an arbitrary one -- a corner, as it happens. A planar joint gap is
    located by its *plane*, its width, and the pair it lies between; asking for
    a unique point is asking for something that does not exist.

    So all three are reported. An engineer chasing this needs "the joint
    between these two parts, at this plane, this wide" -- which is actionable.
    A single coordinate implies a pinpoint the geometry cannot support.
    """

    location: tuple | None
    gap_mm: float | None
    between: tuple = ()
    #: "joint_gap" (pairwise near-miss) or "seed_path" (the seed's fluid
    #: reaches the far field; `path` then runs seed -> gap -> outside).
    kind: str = "joint_gap"
    path: tuple = ()
    #: Proposed-but-unaccepted openings this leak runs through (CF-4): dicts
    #: with the opening's id, centre and loop outline, for the GUI to highlight.
    openings: tuple = ()
    #: The wall face closest to `location` (CR-12): `{object, face, distance_mm}`,
    #: so a person can select the face a leak is at. None when no point was found.
    nearest_face: dict | None = None

    def to_dict(self) -> dict:
        data = {
            "location": None if self.location is None
            else [round(c, 6) for c in self.location],
            "gap_mm": None if self.gap_mm is None else round(self.gap_mm, 9),
            "between": list(self.between),
            "kind": self.kind,
        }
        if self.path:
            data["path"] = [[round(c, 6) for c in point] for point in self.path]
        if self.openings:
            data["openings"] = [dict(o) for o in self.openings]
        if self.nearest_face:
            data["nearest_face"] = dict(self.nearest_face)
        return data


@dataclass
class Extraction:
    """What the extractor found, and how."""

    cavities: list = field(default_factory=list)
    leaks: list = field(default_factory=list)
    method: str = "none"
    caps_applied: int = 0
    notes: list = field(default_factory=list)
    #: Every connected fluid volume found, with its volume and whether it holds
    #: the seed (CF-4); `cavities` is the subset that was extracted.
    components: list = field(default_factory=list)
    #: Which components touch or nearly touch (shared interface / thin wall).
    adjacency: list = field(default_factory=list)
    #: Accepted caps and where each id lands on the extracted fluid (CF-4).
    ports: list = field(default_factory=list)
    #: (id, cap face) of each accepted cap built on a surface wall, so the handler can
    #: keep it as a document object (BUG-461). Not part of `to_dict`.
    accepted_caps: list = field(default_factory=list, repr=False)

    @property
    def ok(self) -> bool:
        return bool(self.cavities) and not self.leaks

    def to_dict(self) -> dict:
        return {
            "method": self.method,
            "caps_applied": self.caps_applied,
            "cavities": [c.to_dict() for c in self.cavities],
            "leaks": [leak.to_dict() for leak in self.leaks],
            "notes": list(self.notes),
            **({"components": list(self.components)} if self.components else {}),
            **({"adjacency": list(self.adjacency)} if self.adjacency else {}),
            **({"ports": list(self.ports)} if self.ports else {}),
        }


def _part():
    try:
        import Part  # noqa: PLC0415

        return Part
    except ImportError as exc:  # pragma: no cover
        raise ExtractionError(
            "internal extraction requires a FoamCAD runtime"
        ) from exc


def _vector(xyz):
    import FoamApp  # noqa: PLC0415

    return FoamApp.Vector(*xyz)


def find_leaks(
    shapes,
    *,
    contact_tol: float = CONTACT_TOL_MM,
    max_gap: float = LEAK_MAX_GAP_MM,
) -> list[Leak]:
    """Gaps between solids that should have been joints -- located.

    RG4 criterion 1 is "leaks detected *and located*, not merely reported as
    failure". So this returns the point, not a boolean: on a real assembly the
    difference is between a fix and an afternoon.

    These are *near-miss joints*, not proof of a leak: one contact anywhere on
    a joint makes the pair's distance 0 and hides a gap elsewhere on it
    (IB-01). Whether the fluid actually reaches the outside is `seed_leak`'s
    question.

    Pairs are pre-filtered on bounding boxes grown by `max_gap` (IB-04), which
    can only drop pairs that are further apart than `max_gap` anyway, so the
    result is the exhaustive loop's, in the same order.
    """
    _part()
    leaks: list[Leak] = []
    boxes = [box_of(shape) for shape in shapes]
    for i, j in candidate_pairs(boxes, max_gap):
        first, second = shapes[i], shapes[j]
        try:
            distance, points, _ = first.distToShape(second)
        except Exception:  # noqa: BLE001 - unmeasurable pair
            continue
        if distance <= contact_tol or distance > max_gap:
            continue
        near = points[0]
        midpoint = (
            (near[0].x + near[1].x) / 2.0,
            (near[0].y + near[1].y) / 2.0,
            (near[0].z + near[1].z) / 2.0,
        )
        leaks.append(Leak(location=midpoint, gap_mm=distance, between=(i, j)))
    return leaks


def enclosed_cavities(shape) -> list[Cavity]:
    """Every void inside a solid, as a solid.

    A solid's inner shells are its voids. The outer shell is the one whose
    bounding box is largest -- it contains the others by definition, and
    comparing diagonals is cheaper than a containment test and cannot disagree
    with one for shells of the same solid.
    """
    cavities: list[Cavity] = []
    for solid in shape.Solids:
        shells = list(solid.Shells)
        if len(shells) < 2:
            continue
        shells.sort(key=lambda sh: sh.BoundBox.DiagonalLength)
        for shell in shells[:-1]:  # everything but the outer skin
            try:
                void = solid_from_shell(shell)
            except Exception as exc:  # noqa: BLE001
                raise ExtractionError(
                    f"an inner shell could not be closed into a solid: {exc}. "
                    f"The void is there; the kernel will not hand it over."
                ) from None
            centre = void.CenterOfMass
            cavities.append(
                Cavity(
                    volume_mm3=void.Volume,
                    centroid=(centre.x, centre.y, centre.z),
                    shape=void,
                )
            )
    cavities.sort(key=lambda c: (-c.volume_mm3, c.centroid))
    return cavities


def build_cap(spec) -> object:
    """A plug that seals one opening.

    `spec` is `{centre, normal, radius}` -- the opening the user picked. The
    plug is grown by CAP_OVERSIZE and sits on the far side of the opening
    plane, along the outward normal, so it can overlap the wall without
    touching the fluid.
    """
    Part = _part()
    radius = float(spec["radius"]) * CAP_OVERSIZE
    if radius <= 0.0:
        raise ExtractionError(f"a cap needs a positive radius, got {spec['radius']}")
    thickness = max(radius * 0.1, 1.0)
    return Part.makeCylinder(
        radius, thickness, _vector(spec["centre"]), _vector(spec["normal"])
    )



def outward_caps(shapes, caps) -> tuple[list, list[int]]:
    """`caps` with every direction pointing out of the solid walls, and the numbers (from 1) of those turned (F-11-10).

    A cap whose normal points inward puts its plug into the bore: the plug cuts into the wall there and takes its
    thickness off the fluid. It is turned when its plug cuts into the walls and the one of the other side does not.
    """
    def cuts(spec):
        plug = build_cap(spec)
        return sum(plug.common(shape).Volume for shape in shapes if plug.BoundBox.intersect(shape.BoundBox)) \
            > 1e-6 * plug.Volume

    found, turned = [], []
    for number, spec in enumerate(caps, start=1):
        other = {**spec, "normal": tuple(-c for c in _vector(spec["normal"]))}
        if cuts(spec) and not cuts(other):
            spec = other
            turned.append(number)
        found.append(spec)
    return found, turned


def _cap_skins(skins, caps):
    """Close surface (skin) walls with the picked caps: (closed solids, caps left over) (BUG-2915).

    A skin has no material for a disc plug to fuse with (that boolean died as "Null shape"), so a cap on a
    skin closes it the way an accepted free-loop cap does: every open loop of the skin that lies in a cap's
    plane, inside its reach, gets a face, and the skin plus those faces must close. The closed body is the
    fluid itself, as for `enclosures`. Raises `ExtractionError` naming what stays open.
    """
    from ..prep.repair_extra import caps_clash  # noqa: PLC0415

    Part = _part()
    used = set()
    solids = []
    for number, skin in enumerate(skins, start=1):
        sewn = skin.copy()
        try:
            sewn.sewShape(1e-3)
        except Exception:  # noqa: BLE001 - cap the shape as given
            sewn = skin.copy()
        faces, filled = list(sewn.Faces), []
        free = []
        for shell in (sewn.Shells or [Part.Shell(faces)]):
            free.extend(shell.getFreeEdges().Edges)
        loops = [Part.Wire(cluster) for cluster in Part.sortEdges(free)] if free else []
        open_loops = []
        for wire in loops:
            points = [v.Point for v in wire.Vertexes]
            hit = None
            for index, spec in enumerate(caps):
                centre, normal = _vector(spec["centre"]), _vector(spec["normal"])
                if normal.Length == 0.0:
                    raise ExtractionError(f"cap {index + 1} has a zero normal")
                normal = normal.normalize()
                reach = float(spec["radius"]) * CAP_OVERSIZE
                tol = 1e-3 * max(1.0, float(spec["radius"]))
                if all(abs((q - centre).dot(normal)) <= tol and (q - centre).Length <= reach for q in points):
                    hit = index
                    break
            if hit is None or not wire.isClosed():
                open_loops.append(wire)
                continue
            try:
                filled.append(Part.Face(wire))
            except Exception as exc:  # noqa: BLE001 - a loop the kernel cannot fill
                raise ExtractionError(
                    f"surface wall {number}: the open loop under cap {hit + 1} cannot be filled ({exc})") from None
            used.add(hit)
        if open_loops:
            where = ", ".join(
                "({:.6g}, {:.6g}, {:.6g})".format(*(w.CenterOfMass if hasattr(w, "CenterOfMass")
                                                    else w.BoundBox.Center)) for w in open_loops[:4])
            raise ExtractionError(
                f"surface wall {number} is still open after the caps: {len(open_loops)} open loop(s) are not "
                f"covered by a cap (centred near {where}). Give a cap for each opening (its centre on the "
                f"opening's plane, its radius reaching the loop), or use CFD.DETECT_OPENINGS and caps_accepted.")
        shell = Part.Shell(faces + filled)
        shell.sewShape(1e-3)
        if not shell.isClosed():
            raise ExtractionError(f"surface wall {number} does not close with its caps; run PREP.ANALYZE")
        solids.append(solid_from_shell(shell))
        if caps_clash(solids[-1], filled, 1e-3):
            raise ExtractionError(f"surface wall {number}: the caps would cut through each other or the walls, so no "
                                  f"fluid was made. Cap the openings one by one.")
    left = [spec for index, spec in enumerate(caps) if index not in used]
    return solids, left


def opening_plug(face):
    """A plug that seals a picked planar opening face of a solid duct.

    The picked face is the duct's end (an annulus); its inner wires are the
    openings. The plug is the face's full outline extruded outward, so it
    covers the end face coincidentally and closes the bore without entering
    it. Returns (plug, opening faces) -- the latter are the fluid's caps.
    """
    Part = _part()
    if type(face.Surface).__name__ != "Plane":
        raise ExtractionError("an opening must be picked on a planar face")
    outer = face.OuterWire
    openings = [Part.Face(wire) for wire in face.Wires if not wire.isSame(outer)]
    if not openings:
        raise ExtractionError(
            "the picked face has no inner loop, so it bounds no opening; pick "
            "the end face that surrounds the opening"
        )
    u0, u1, v0, v1 = face.ParameterRange
    normal = face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
    thickness = max(face.BoundBox.DiagonalLength * 0.1, 1.0)
    plug = Part.Face(face.OuterWire).extrude(normal * thickness)
    return plug, openings


@dataclass
class SeedProbe:
    """What `seed_leak` found: the seed's fluid is sealed, or it leaks."""

    sealed: bool
    component: object = field(default=None, repr=False)
    leak: Leak | None = None
    resolution_mm: float = 0.0
    #: Every enclosed fluid solid of the walls, the seed's included.
    components: list = field(default_factory=list, repr=False)


def seed_leak(
    shapes,
    seed,
    *,
    outside=None,
    contact_tol: float = CONTACT_TOL_MM,
    max_gap: float = LEAK_MAX_GAP_MM,
    cells: int = SEED_GRID_CELLS,
) -> SeedProbe:
    """Does the fluid around `seed` reach `outside`, and if so through where?

    IB-01. `find_leaks` asks "are two solids nearly touching", which a single
    contact anywhere on the joint answers "no" -- and a hole through one solid
    is never a pair at all. This asks the question that matters instead:

      1. **Is it sealed?** Exactly, by boolean: the fluid is a box around the
         walls minus the walls, and the seed's fluid is the solid of that
         which contains the seed. It leaks iff that same solid also contains
         the far-field point (`outside`, default: a corner of the box).
      2. **Where?** A coarse grid is flooded twice through the seed's fluid --
         from the seed and from the far field. Where the grid cannot see the
         passage (a 0.1 mm joint, a 1 mm pinhole), the two floods stay apart,
         and the leak is on the wall faces of the fluid that touch both: the
         narrowest fluid-filled gap between two such faces, measured on the
         exact geometry, or a curved passage face (a bore) whose axis lies in
         the fluid. A passage wider than a cell joins the floods directly;
         the leak is then reported where the path leaves the walls' envelope,
         with no width (the grid only bounds it from below).

    Raises ExtractionError when the seed is not in fluid: a seed inside a wall
    or outside the model asks a question with no answer.
    """
    import math  # noqa: PLC0415

    import FoamApp  # noqa: PLC0415

    Part = _part()
    V = FoamApp.Vector
    shapes = list(shapes)
    if not shapes:
        raise ExtractionError("no walls were given to seal the seed in")
    box = shapes[0].BoundBox
    for shape in shapes[1:]:
        box = box.united(shape.BoundBox)
    margin = max(box.DiagonalLength * 0.05, 1.0)
    lo = [box.XMin - margin, box.YMin - margin, box.ZMin - margin]
    hi = [box.XMax + margin, box.YMax + margin, box.ZMax + margin]
    if outside is not None:
        outside = tuple(float(c) for c in outside)
        lo = [min(a, c - margin) for a, c in zip(lo, outside)]
        hi = [max(b, c + margin) for b, c in zip(hi, outside)]
    seed = tuple(float(c) for c in seed)
    if not all(a < c < b for a, c, b in zip(lo, seed, hi)):
        raise ExtractionError(
            f"the seed {list(seed)} lies outside the model; it must be a point "
            f"in the fluid the walls should enclose"
        )
    far = outside if outside is not None else tuple(a + margin / 2.0 for a in lo)
    size = [b - a for a, b in zip(lo, hi)]

    fluid = Part.makeBox(*size, V(*lo)).cut(shapes)
    component = next(
        (s for s in fluid.Solids if contains(s, V(*seed), 0.0, False)), None
    )
    if component is None:
        raise ExtractionError(
            f"the seed {list(seed)} is inside a wall, not in the fluid; pick a "
            f"point in the space the walls should enclose"
        )
    if outside is not None and not any(
        contains(s, V(*far), 0.0, False) for s in fluid.Solids
    ):
        raise ExtractionError(
            f"the outside point {list(far)} is inside a wall, not in the fluid"
        )
    if not contains(component, V(*far), 0.0, False):
        enclosed = [s for s in fluid.Solids if not contains(s, V(*far), 0.0, False)]
        return SeedProbe(sealed=True, component=component, components=enclosed)

    # --- It leaks. Find where, on a grid sized by `cells`. ---
    h = (size[0] * size[1] * size[2] / max(int(cells), 1)) ** (1.0 / 3.0)
    n = [max(1, math.ceil(s / h)) for s in size]
    step = [s / k for s, k in zip(size, n)]
    reach = 1.5 * max(step)
    wet_cache: dict = {}

    def centre(c):
        return tuple(lo[a] + (c[a] + 0.5) * step[a] for a in range(3))

    def cell(p):
        return tuple(
            min(n[a] - 1, max(0, int((p[a] - lo[a]) / step[a]))) for a in range(3)
        )

    wall_boxes = [box_of(s) for s in shapes]

    def wet(c):
        # Fluid at grid resolution: in no wall. Cheaper than asking the
        # boolean's fluid solid, and flooding from the seed keeps it to the
        # seed's own component.
        if c not in wet_cache:
            p = centre(c)
            wet_cache[c] = not any(
                b[0] <= p[0] <= b[3] and b[1] <= p[1] <= b[4] and b[2] <= p[2] <= b[5]
                and s.isInside(V(*p), 0.0, True)  # isInside-ok: a coarse screen over a whole grid of cells
                for s, b in zip(shapes, wall_boxes)
            )
        return wet_cache[c]

    def flood(start):
        parent = {start: None}
        queue = deque([start])
        while queue:
            c = queue.popleft()
            for a in range(3):
                for d in (-1, 1):
                    nb = c[:a] + (c[a] + d,) + c[a + 1 :]
                    if 0 <= nb[a] < n[a] and nb not in parent and wet(nb):
                        parent[nb] = c
                        queue.append(nb)
        return parent

    def trace(parent, c):
        chain = []
        while c is not None:
            chain.append(centre(c))
            c = parent[c]
        return chain

    inner = flood(cell(seed))
    target = cell(far)

    if target in inner:
        route = list(reversed(trace(inner, target)))
        mouth = route[-1]

        def in_envelope(point):
            return (
                box.XMin <= point[0] <= box.XMax
                and box.YMin <= point[1] <= box.YMax
                and box.ZMin <= point[2] <= box.ZMax
            )

        last_inside = None
        for point in reversed(route):
            if in_envelope(point):
                last_inside = point
                break
            mouth = point
        if last_inside is not None and not in_envelope(mouth):
            # BUG-552: the route is cell centres, so `mouth` can lie up to one grid
            # step beyond the envelope. Bisect the last step to where it leaves it.
            inside, outside = last_inside, mouth
            for _ in range(48):
                middle = tuple((a + b) / 2.0 for a, b in zip(inside, outside))
                if in_envelope(middle):
                    inside = middle
                else:
                    outside = middle
            mouth = inside
        leak = Leak(
            location=mouth,
            gap_mm=None,
            kind="seed_path",
            path=_polyline([seed] + route + [far]),
        )
        return SeedProbe(sealed=False, component=component, leak=leak, resolution_mm=h)

    outer = flood(target)
    inner_pts = [centre(c) for c in inner]
    outer_pts = [centre(c) for c in outer]

    def closest(face, points):
        """(distance, point on `face`) to the nearest of `points`, or None."""
        b = box_of(face)
        close = [
            p for p in points
            if all(b[a] - reach <= p[a] <= b[a + 3] + reach for a in range(3))
        ]
        if not close:
            return None
        probe = Part.Compound([Part.Vertex(V(*p)) for p in close])
        distance, points_, _ = face.distToShape(probe)
        return distance, points_[0][0]

    def face_near(face, points):
        found = closest(face, points)
        return found is not None and found[0] <= reach

    def on_domain(face):
        b = box_of(face)
        return any(
            abs(b[a] - edge[a]) < 1e-6 and abs(b[a + 3] - edge[a]) < 1e-6
            for edge in (lo, hi)
            for a in range(3)
        )

    passage = [
        f for f in component.Faces
        if not on_domain(f) and face_near(f, inner_pts) and face_near(f, outer_pts)
    ]

    best = None
    for i, j in candidate_pairs([box_of(f) for f in passage], max_gap):
        try:
            distance, points, _ = passage[i].distToShape(passage[j])
        except Exception:  # noqa: BLE001 - unmeasurable pair
            continue
        if not contact_tol < distance <= max_gap:
            continue
        # Report the gap at its mouth -- where it opens to the far side --
        # not at whichever closest-point pair the kernel picked: parallel
        # joint faces are equally close everywhere.
        a = closest(passage[i], outer_pts)[1]
        b = passage[j].distToShape(Part.Vertex(a))[1][0][0]
        mid = ((a.x + b.x) / 2.0, (a.y + b.y) / 2.0, (a.z + b.z) / 2.0)
        if not contains(component, V(*mid), 1e-7, True):
            continue  # the faces are two sides of a wall, not of a gap
        if best is None or distance < best[0]:
            best = (distance, mid, (passage[i], passage[j]))
    if best is None:
        # A passage through one solid: a bore's face surrounds fluid, so its
        # centroid lies on the bore's axis, in the fluid. It is reported at
        # its mouth: the end circle nearest the far side.
        for face in passage:
            radius = getattr(face.Surface, "Radius", None)
            if radius is None or not contains(component, face.CenterOfMass, 1e-7, False):
                continue
            ends = [e.Curve.Center for e in face.Edges if hasattr(e.Curve, "Center")]
            if not ends:
                continue
            mouth = min(
                ends, key=lambda c: min(_dist2((c.x, c.y, c.z), p) for p in outer_pts)
            )
            if best is None or 2.0 * radius < best[0]:
                best = (2.0 * radius, (mouth.x, mouth.y, mouth.z), (face,))

    if best is None:
        leak = Leak(location=None, gap_mm=None, kind="seed_path", path=(seed, far))
        return SeedProbe(sealed=False, component=component, leak=leak, resolution_mm=h)

    gap, location, faces = best
    boxes = [box_of(s) for s in shapes]
    owners = {_owner(shapes, boxes, f) for f in faces} - {None}
    near_in = min(inner, key=lambda c: _dist2(centre(c), location))
    near_out = min(outer, key=lambda c: _dist2(centre(c), location))
    route = (
        [seed]
        + list(reversed(trace(inner, near_in)))
        + [location]
        + trace(outer, near_out)
        + [far]
    )
    leak = Leak(
        location=location,
        gap_mm=gap,
        between=tuple(sorted(owners)),
        kind="seed_path",
        path=_polyline(route),
    )
    return SeedProbe(sealed=False, component=component, leak=leak, resolution_mm=h)


def _dist2(p, q) -> float:
    return sum((a - b) ** 2 for a, b in zip(p, q))


def _owner(shapes, boxes, face, tol: float = 1e-3):
    """The wall a fluid face came from: the one most of its vertices lie on."""
    votes: dict = {}
    for vertex in face.Vertexes:
        p = vertex.Point
        for index, b in enumerate(boxes):
            if not (
                b[0] - tol <= p.x <= b[3] + tol
                and b[1] - tol <= p.y <= b[4] + tol
                and b[2] - tol <= p.z <= b[5] + tol
            ):
                continue
            if shapes[index].distToShape(vertex)[0] <= tol:
                votes[index] = votes.get(index, 0) + 1
    return max(sorted(votes), key=votes.get) if votes else None


def _polyline(points) -> tuple:
    """Drop repeated and collinear interior points from a grid path."""
    kept: list = []
    for point in points:
        point = tuple(point)
        if kept and _dist2(kept[-1], point) < 1e-18:
            continue
        if len(kept) >= 2:
            a, b = kept[-2], kept[-1]
            u = [b[k] - a[k] for k in range(3)]
            v = [point[k] - b[k] for k in range(3)]
            cross = (
                u[1] * v[2] - u[2] * v[1],
                u[2] * v[0] - u[0] * v[2],
                u[0] * v[1] - u[1] * v[0],
            )
            if sum(u[k] * v[k] for k in range(3)) > 0.0 and sum(
                c * c for c in cross
            ) < 1e-18:
                kept[-1] = point
                continue
        kept.append(point)
    return tuple(kept)


def describe_components(solids, *, seed=None, contact_tol=CONTACT_TOL_MM, max_gap=LEAK_MAX_GAP_MM):
    """Connected fluid volumes as report rows, and which of them touch (CF-4 / CR-12).

    Each row is a connected component: its id (`C1`... largest first), volume,
    centroid and whether it holds `seed`. Adjacency is measured on the exact
    solids, so a 0.2 mm wall between two volumes is reported as 0.2 mm and
    contact (a shared interface) is told from a wall.
    """
    from .volume_review import adjacency  # noqa: PLC0415

    V = _vector
    rows = []
    if seed is None:
        seeds = []
    elif seed and isinstance(seed[0], (int, float)):
        seeds = [tuple(float(c) for c in seed)]
    else:
        seeds = [tuple(float(c) for c in s) for s in seed]
    for solid in solids:
        centre = solid.CenterOfMass
        rows.append({
            "volume_mm3": round(abs(report_volume(solid)), 6),
            "centroid": [round(c, 6) for c in (centre.x, centre.y, centre.z)],
            "contains_seed": any(contains(solid, V(s), 0.0, False) for s in seeds),
            "_solid": solid,
        })
    order = sorted(range(len(rows)), key=lambda i: (-rows[i]["volume_mm3"], rows[i]["centroid"]))
    rows = [rows[i] for i in order]
    gaps = {}
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            try:
                gaps[(i, j)] = rows[i]["_solid"].distToShape(rows[j]["_solid"])[0]
            except Exception:  # noqa: BLE001 - an unmeasurable pair is simply not listed
                continue
    for n, row in enumerate(rows, start=1):
        row["id"] = f"C{n}"
        del row["_solid"]
    links = adjacency(gaps, contact_tol=contact_tol, max_gap=max_gap)
    for link in links:
        link["a"], link["b"] = rows[link["a"]]["id"], rows[link["b"]]["id"]
    return rows, links


def extract(
    shapes,
    *,
    caps=(),
    plugs=(),
    enclosures=(),
    contact_tol: float = CONTACT_TOL_MM,
    max_gap: float = LEAK_MAX_GAP_MM,
    seed=None,
    outside=None,
    seeds=(),
) -> Extraction:
    """§11.2: find the fluid inside these walls.

    Returns what was found. Raises only when the kernel refuses; an assembly
    that leaks, or a duct whose openings were not supplied, is a *result* --
    the caller needs to know which, and an exception loses that.

    `plugs` are prebuilt sealing solids for picked openings of a closed solid
    duct (`opening_plug`). `enclosures` are closed surface walls (a capped
    duct skin): the volume they bound is the fluid itself, so each closed
    solid among them is a cavity as-is.

    `seed` (a point in the fluid, mm) switches leak detection from pairwise
    near-misses to `seed_leak` (IB-01): a leak is then the seed's fluid
    reaching `outside` (default: the far field), located and with a path, and
    a sealed seed's fluid *is* the cavity -- the one the seed is in. Near-miss
    joints of a sealed assembly are reported as notes, not leaks.
    """
    Part = _part()
    shapes = list(shapes)
    enclosed = [solid for shape in enclosures for solid in shape.Solids]
    skins = [s for s in shapes if not s.Solids]
    if caps and skins:
        # BUG-2915: caps on surface walls close the skin (the fluid is the closed body), not a disc fused
        # with a skin.
        if len(skins) != len(shapes):
            raise ExtractionError(
                f"caps were given for {len(skins)} surface wall(s) next to {len(shapes) - len(skins)} solid "
                f"wall(s); extract the surface walls on their own, or make them solid first")
        capped, caps = _cap_skins(skins, list(caps))
        if caps:
            raise ExtractionError(
                f"{len(caps)} cap(s) cover no open loop of the surface walls (first at "
                f"{list(_vector(caps[0]['centre']))}); put each cap's centre on an opening's plane")
        enclosed.extend(capped)
        shapes = []
    if not shapes and not enclosed:
        raise ExtractionError("no geometry was given to extract from")

    result = Extraction()
    if not shapes:
        wanted = [tuple(float(c) for c in p) for p in ([seed] if seed is not None else []) + list(seeds)]
        for solid in enclosed:
            if not solid.isClosed():
                continue
            if wanted and not any(contains(solid, _vector(p), 1e-7, True) for p in wanted):
                # a seed picks the closed bodies it is in; a body with no seed in it is not the fluid asked for
                result.notes.append("a closed surface body holds no seed point and is left out")
                continue
            centre = solid.CenterOfMass
            result.cavities.append(Cavity(
                volume_mm3=abs(report_volume(solid)),
                centroid=(centre.x, centre.y, centre.z),
                shape=solid,
            ))
        result.cavities.sort(key=lambda c: (-c.volume_mm3, c.centroid))
        result.method = "surface_enclosure" if result.cavities else "none"
        if result.cavities:
            result.components, result.adjacency = describe_components(
                [c.shape for c in result.cavities], contact_tol=contact_tol, max_gap=max_gap)
        if not result.cavities:
            result.notes.append("the capped surface walls are not closed")
        return result

    all_seeds: list = []
    for point in ([seed] if seed is not None else []) + list(seeds):
        point = tuple(float(c) for c in point)
        if point not in all_seeds:
            all_seeds.append(point)
    if all_seeds:
        # BUG-780: a seed leak test floods the space the walls enclose, so it needs closed solid
        # walls; a surface-only wall used to die inside the boolean as "Null shape".
        skins = [s for s in shapes if not s.Solids]
        if skins and not plugs and not caps:
            raise ExtractionError(
                f"the seed test needs closed solid walls, but {len(skins)} wall(s) are surfaces or "
                f"open shells. Cap the openings first (CFD.DETECT_OPENINGS, then accept them with "
                f"caps_accepted; or PREP.CAP_OPENING), or extract without a seed.")
        sealing = shapes + [build_cap(spec) for spec in caps] + list(plugs)
        result.caps_applied = len(caps) + len(plugs)
        probes = [
            seed_leak(sealing, point, outside=outside, contact_tol=contact_tol, max_gap=max_gap)
            for point in all_seeds
        ]
        leaking = [(point, probe) for point, probe in zip(all_seeds, probes) if not probe.sealed]
        if leaking:
            result.leaks = [probe.leak for _, probe in leaking]
            result.method = "seed_leak_detection"
            for point, probe in leaking:
                prefix = "" if len(all_seeds) == 1 else f"seed {list(point)}: "
                result.notes.append(
                    prefix + "the fluid around the seed reaches the outside, so it has no "
                    "inside. "
                    + (
                        f"The passage is {probe.leak.gap_mm:.6g} mm wide."
                        if probe.leak.gap_mm is not None
                        else "The passage was not measured: "
                        + (
                            f"it is wider than the {probe.resolution_mm:.3g} mm "
                            f"grid, located where the path leaves the walls."
                            if probe.leak.location is not None
                            else "no gap between the two sides could be isolated."
                        )
                    )
                )
            return result
        kept = []
        for probe in probes:
            if not any(probe.component.isSame(k) or (
                    abs(probe.component.Volume - k.Volume) < 1e-9 * max(k.Volume, 1.0)
                    and probe.component.CenterOfMass.distanceToPoint(k.CenterOfMass) < 1e-6)
                    for k in kept):
                kept.append(probe.component)
        if len(kept) < len(all_seeds):
            result.notes.append(
                f"{len(all_seeds)} seeds fall in {len(kept)} connected fluid volume(s); "
                f"seeds in the same volume keep it once")
        for solid in kept:
            centre = solid.CenterOfMass
            result.cavities.append(Cavity(
                volume_mm3=abs(report_volume(solid)),
                centroid=(centre.x, centre.y, centre.z),
                shape=solid,
            ))
        result.cavities.sort(key=lambda c: (-c.volume_mm3, c.centroid))
        result.method = "seed_component"
        everything = probes[0].components or kept
        result.components, result.adjacency = describe_components(
            everything, seed=all_seeds, contact_tol=contact_tol, max_gap=max_gap)
        near = find_leaks(shapes, contact_tol=contact_tol, max_gap=max_gap)
        if near:
            result.notes.append(
                f"sealed at the seed; {len(near)} near-miss joint(s) between "
                f"solids do not reach it"
            )
        return result

    # 1. Is the assembly closed? A gap is a leak, and a leak means there is no
    #    enclosed fluid to find -- so this comes first, and stops.
    if len(shapes) > 1:
        result.leaks = find_leaks(shapes, contact_tol=contact_tol, max_gap=max_gap)
        if result.leaks:
            result.method = "leak_detection"
            result.notes.append(
                f"{len(result.leaks)} gap(s) between {len(shapes)} solids, "
                f"above the {contact_tol} mm contact tolerance. The assembly is "
                f"not closed, so it has no inside."
            )
            return result

    wall = shapes[0]
    for other in shapes[1:]:
        wall = wall.fuse(other)
    if len(shapes) > 1:
        wall = wall.removeSplitter()

    # 2. Cap the openings the user picked (§21.5's guided workflow).
    for spec in caps:
        wall = wall.fuse(build_cap(spec))
    for plug in plugs:
        wall = wall.fuse(plug)
    if caps or plugs:
        wall = wall.removeSplitter()
        result.caps_applied = len(caps) + len(plugs)

    # 3. The cavity is what the walls enclose.
    result.cavities = enclosed_cavities(wall)
    result.method = "capped_shell" if caps or plugs else "enclosed_shell"
    if result.cavities:
        result.components, result.adjacency = describe_components(
            [c.shape for c in result.cavities], contact_tol=contact_tol, max_gap=max_gap)

    if not result.cavities:
        result.method = "none"
        result.notes.append(
            "no enclosed cavity. Either the walls do not enclose anything, or "
            "they have an opening that was not capped -- a duct's bore reaches "
            "the outside until its openings are sealed. This is not an "
            "extraction that found an empty volume; it is one that found "
            "nothing, and it will not guess."
        )
        result.notes.append(
            "pass seed=<a point in the fluid> to find and locate the leak"
        )
    return result
