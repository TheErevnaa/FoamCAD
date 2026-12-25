# SPDX-License-Identifier: LGPL-2.1-or-later
"""Semantic regions: the five-part identity model of Master Plan 12.18.

The central idea, from 12.18:

    A semantic region shall be a stable engineering object independent of the
    raw subelements that implement it in one revision.

and its downstream consequence:

    Downstream products shall reference the semantic region ID together with
    the published revision ID, not a raw `FaceN` token.

That is why membership is a separate object keyed by revision, rather than a
list of faces hanging off the region. When a Boolean turns Face17 into Face22
and Face23, the region does not change at all -- only its membership for the
new revision does. `Face17` is a fact about one revision, never an identity.

The five parts (12.18):

    1. SemanticRegion         stable engineering object
    2. RevisionMembership     entities belonging to it, for ONE revision
    3. TopologicalEntityRef   current FoamCAD handle -- deliberately unstable
    4. GeometricSignature     matching evidence
    5. MappingEvidence        why we believe a mapping (see reconcile.py)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .ids import IdKind, SemanticId
from .names import NameTriple


class SemanticRole(str, Enum):
    """Engineering meaning of a region (Master Plan 12.1).

    FoamCAD suggests a geometric role; the solver owns the physical boundary
    condition (2.3). `INLET` here means "this face is where flow enters",
    not "this is a fixedValue velocity inlet at 3 m/s".
    """

    # 12.1(4) simulation boundary entities
    WALL = "wall"
    INLET = "inlet"
    OUTLET = "outlet"
    SYMMETRY = "symmetry"
    FARFIELD = "farfield"
    GROUND = "ground"
    INTERFACE_SIDE = "interface_side"
    PERIODIC_SIDE = "periodic_side"
    BAFFLE = "baffle"
    THIN_WALL = "thin_wall"
    POROUS_JUMP = "porous_jump"
    FAN_DISK = "fan_disk"
    EXTERNAL_BOUNDARY = "external_boundary"

    # 12.1(5) volume entities
    FLUID_VOLUME = "fluid_volume"
    SOLID_VOLUME = "solid_volume"
    ROTATING_VOLUME = "rotating_volume"
    STATIONARY_VOLUME = "stationary_volume"
    POROUS_VOLUME = "porous_volume"
    REFINEMENT_VOLUME = "refinement_volume"
    ENCLOSURE = "enclosure"
    OVERSET_VOLUME = "overset_volume"
    AUXILIARY_VOLUME = "auxiliary_volume"
    EXCLUSION_VOLUME = "exclusion_volume"

    # Non-published
    ANALYSIS_GROUP = "analysis_group"
    UNCLASSIFIED = "unclassified"


#: Roles whose misassignment silently corrupts a simulation (12.15).
#: These use stricter remap invariants and can never be auto-accepted on an
#: ambiguous match. 12.15: "The primary safety objective is zero incorrect
#: automatic remaps within the certified corpus, not maximum automation."
CRITICAL_ROLES: frozenset[SemanticRole] = frozenset(
    {
        SemanticRole.INLET,
        SemanticRole.OUTLET,
        SemanticRole.PERIODIC_SIDE,
        SemanticRole.INTERFACE_SIDE,
        SemanticRole.BAFFLE,
        SemanticRole.FAN_DISK,
        SemanticRole.POROUS_JUMP,
    }
)


#: Roles that describe a surface with no volume behind it (12.16). A mesher
#: cannot infer what one of these means: the same zero-thickness sheet can
#: become a pair of coincident wall patches, a single internal wall, a
#: pressure-jump condition, or a cell zone the mesher must thicken. 12.16
#: therefore requires "an explicit downstream interpretation" -- a default here
#: would be a guess about physics, which is exactly what 20.4 forbids.
THIN_SURFACE_ROLES: frozenset[SemanticRole] = frozenset(
    {
        SemanticRole.BAFFLE,
        SemanticRole.THIN_WALL,
        SemanticRole.POROUS_JUMP,
        SemanticRole.FAN_DISK,
    }
)

#: The interpretations a thin surface may declare. Deliberately a closed set:
#: free text would satisfy the gate while telling a downstream product nothing.
#: These are the treatments a mesher can actually act on.
THIN_SURFACE_INTERPRETATIONS: frozenset[str] = frozenset(
    {
        "baffle_pair",  # two coincident patches, flow sees both sides
        "internal_wall",  # one internal wall patch
        "porous_jump",  # pressure-drop condition across the surface
        "fan",  # fan/pressure-rise condition across the surface
        "interface",  # a conformal or non-conformal coupling surface
        "thickened_solid",  # the mesher inflates it into a solid zone
    }
)


class ReviewState(str, Enum):
    """12.15 review status."""

    UNREVIEWED = "unreviewed"
    ACCEPTED_AUTOMATIC = "accepted_automatic"
    PENDING_REVIEW = "pending_review"
    REVIEWED_OK = "reviewed_ok"
    INVALIDATED = "invalidated"
    LOCKED = "locked"


class RegionStatus(str, Enum):
    """Membership health for one revision (12.14)."""

    CURRENT = "current"
    PARTIALLY_UNMAPPED = "partially_unmapped"
    UNMAPPED = "unmapped"
    STALE = "stale"


class PublishIntent(str, Enum):
    """Object lifecycle and publication intent (16.4).

    Keeps caps, cutting bodies, enclosure tools, and section planes out of
    FoamMesh. Default is authoring_geometry: publication is opt-in, never a
    side effect of existing.
    """

    AUTHORING_GEOMETRY = "authoring_geometry"
    CONSTRUCTION_ONLY = "construction_only"
    INTERMEDIATE_TOOL = "intermediate_tool"
    PUBLISH_EXACT_GEOMETRY = "publish_exact_geometry"
    PUBLISH_AS_SURFACE = "publish_as_surface"
    FLUID_VOLUME = "fluid_volume"
    PUBLISH_AS_INTERFACE = "publish_as_interface"
    PUBLISH_AS_MESH_INTENT = "publish_as_mesh_intent"
    EXCLUDED = "excluded"
    SUPPRESSED = "suppressed"

    @classmethod
    def _missing_(cls, value):
        # D2 (fix round 6): documents saved before the rename store the old string.
        if value == "publish_as_volume":
            return cls.FLUID_VOLUME
        return None


PUBLISHED_INTENTS: frozenset[PublishIntent] = frozenset(
    {
        PublishIntent.PUBLISH_EXACT_GEOMETRY,
        PublishIntent.PUBLISH_AS_SURFACE,
        PublishIntent.FLUID_VOLUME,
        PublishIntent.PUBLISH_AS_INTERFACE,
        PublishIntent.PUBLISH_AS_MESH_INTENT,
    }
)


class SurfaceType(str, Enum):
    """Analytic classification used in signatures and selection rules (12.8)."""

    PLANE = "plane"
    CYLINDER = "cylinder"
    CONE = "cone"
    SPHERE = "sphere"
    TORUS = "torus"
    BSPLINE = "bspline"
    BEZIER = "bezier"
    REVOLUTION = "revolution"
    EXTRUSION = "extrusion"
    OTHER = "other"


@dataclass(frozen=True)
class TopologicalEntityRef:
    """Part 3: a handle into one revision's FoamCAD document.

    This type is deliberately NOT an identity. `subelement` is exactly the
    unstable `Face17` token that Master Plan 1 warns against publishing. It is
    legal inside a RevisionMembership and illegal in any published manifest;
    `manifest.py` enforces that boundary.
    """

    object_name: str  # FoamCAD internal Name, e.g. "Cut001" -- not Label
    subelement: str  # "Face17", "Edge3", "" for whole object
    # Not part of identity. A document's Name is its file stem when opened, so
    # the same bytes reopened as a copy or after Save As carry another name;
    # keying members by it left every region unresolved in the copy (TD-L3-001).
    # A region table belongs to one document -- see RegionTable.bind_document.
    document_name: str = field(default="", compare=False)

    def __str__(self) -> str:
        base = f"{self.document_name}#" if self.document_name else ""
        return f"{base}{self.object_name}.{self.subelement}" if self.subelement else f"{base}{self.object_name}"


@dataclass(frozen=True)
class GeometricSignature:
    """Part 4: matching evidence for reconciliation (12.13).

    Note this sits at rung 6 of the 12.13 ladder, below history, stack lineage,
    parent lineage, imported labels, and exact equivalence. Geometric
    resemblance is the weakest evidence that still counts, and 12.15 forbids
    accepting on similarity score alone.
    """

    surface_type: SurfaceType
    area: float
    centroid: tuple[float, float, float]
    normal: tuple[float, float, float] | None = None
    radius: float | None = None
    loop_count: int = 1
    edge_count: int = 0
    edge_lengths: tuple[float, ...] = ()
    parent_body: str = ""
    parent_volume: SemanticId | None = None
    neighbor_hashes: tuple[str, ...] = ()
    #: CR-03 identity evidence captured when a reference is made: the face's
    #: bounding box (xmin, ymin, zmin, xmax, ymax, zmax) and FoamCAD's mapped
    #: element name. Evidence for identity.classify_references only; excluded
    #: from equality so reconciliation comparisons are unchanged.
    bbox: tuple[float, ...] | None = field(default=None, compare=False)
    mapped_name: str = field(default="", compare=False)
    #: BUG-1601: centroid offsets to every look-alike face when the reference was made (see
    #: identity.lookalike_offsets); () = it was unique, None = not recorded. Evidence only.
    peers: tuple | None = field(default=None, compare=False)
    #: F-11-28: what the face comes from (cad.face_origins), and whether it was the only face of its body that does.
    origins: tuple[str, ...] = field(default=(), compare=False)
    alone: bool = field(default=False, compare=False)

    def is_analytic(self) -> bool:
        return self.surface_type in {
            SurfaceType.PLANE,
            SurfaceType.CYLINDER,
            SurfaceType.CONE,
            SurfaceType.SPHERE,
            SurfaceType.TORUS,
        }


def signature_hash(sig: GeometricSignature) -> str:
    """Identify a face by its content, for adjacency bookkeeping.

    Deliberately *not* OCCT's `hashCode()`. That number identifies a face
    within one in-memory shape and changes between sessions, so it cannot be
    stored and compared against a later revision -- which is precisely why
    `neighbor_hashes` is a tuple of these strings rather than kernel handles.

    This says "which face is this" *inside one revision*, and nothing more. It
    is not evidence and never appears on the 12.13 ladder: two revisions of a
    moved face hash differently, and two faces of a symmetric part hash the
    same. Adjacency uses it only to ask which neighbour is which, and resolves
    identity across revisions through the mapping instead (rung 8).
    """
    radius = "-" if sig.radius is None else f"{sig.radius:.6f}"
    return (
        f"{sig.surface_type.value}|{sig.area:.6f}|"
        f"{sig.centroid[0]:.6f},{sig.centroid[1]:.6f},{sig.centroid[2]:.6f}|{radius}"
    )


@dataclass(frozen=True)
class InterfacePair:
    """The two sides of an interface, recorded on the interface region (12.6).

    12.16 requires publication to verify that "all interfaces have two valid
    sides" and that "interface sides belong to the expected parent volumes".
    Neither can be re-evaluated at publish time from an operation artifact: an
    artifact is a fact about one command, and 12.16's gates run on the *model*.
    So the pairing lives here, on the region, and travels with it.

    12.17 lists "interface relationship" among the fields FoamCAD publishes;
    `manifest.py` reads this to fill it.

    `parent_a` / `parent_b` are the parent volumes each side was believed to
    bound *at pairing time*. Recording them is what makes the parent gate
    checkable later: without a stated expectation there is nothing for a
    published revision to disagree with, and the gate would pass vacuously.
    """

    side_a: SemanticId
    side_b: SemanticId
    parent_a: SemanticId | None = None
    parent_b: SemanticId | None = None
    kind: str = "interface"  # legacy "interface", "periodic", "coupled"; or a FoamMesh kind (foammesh_defaults.PAIR_KINDS)
    #: FoamMesh hand-off (F3). All optional; None reads as "not recorded". Lengths are model units (mm),
    #: angles degrees. `transform` maps side A onto side B: {"type": "coincident"},
    #: {"type": "translational", "separationVector": [x, y, z]} or {"type": "rotational",
    #: "rotationCentre": [..], "rotationAxis": [..], "rotationAngleDegrees": a}.
    transform: dict | None = field(default=None, hash=False)
    match_tolerance: float | None = None
    #: The last F5 check (`pair_checks.check_pair`): {"status", "revision", "method", "reason", ...}.
    check: dict | None = field(default=None, hash=False)
    #: The rotating volume region a slidingInterface belongs to.
    zone: SemanticId | None = None
    #: F21: whole sectors in a full turn, for a rotational periodic pair (360 / angle).
    sector_count: int | None = None

    def __post_init__(self) -> None:
        for label, value in (("side_a", self.side_a), ("side_b", self.side_b)):
            if value.kind not in (IdKind.SURFACE_REGION, IdKind.VOLUME_REGION):
                raise ValueError(
                    f"InterfacePair.{label} must name a region, got "
                    f"{value.kind.value!r}"
                )

    @property
    def sides(self) -> tuple[SemanticId, SemanticId]:
        return (self.side_a, self.side_b)

    def to_dict(self) -> dict:
        out = {
            "side_a": str(self.side_a),
            "side_b": str(self.side_b),
            "parent_a": str(self.parent_a) if self.parent_a else None,
            "parent_b": str(self.parent_b) if self.parent_b else None,
            "kind": self.kind,
        }
        # Written only when set, so a pair without them encodes byte for byte as before.
        if self.transform is not None:
            out["transform"] = self.transform
        if self.match_tolerance is not None:
            out["match_tolerance"] = self.match_tolerance
        if self.check is not None:
            out["check"] = self.check
        if self.zone is not None:
            out["zone"] = str(self.zone)
        if self.sector_count is not None:
            out["sector_count"] = self.sector_count
        return out


@dataclass
class SemanticRegion:
    """Part 1: the stable engineering object (12.18).

    Contains no geometry. It survives every edit that does not destroy its
    engineering meaning, which is precisely what makes 17.4's non-1:1 mesh
    mapping possible: identity travels by sem_id, never by name or face number.
    """

    sem_id: SemanticId
    names: NameTriple
    role: SemanticRole = SemanticRole.UNCLASSIFIED
    intent: PublishIntent = PublishIntent.AUTHORING_GEOMETRY
    review_state: ReviewState = ReviewState.UNREVIEWED
    owner: str = ""
    description: str = ""
    tags: frozenset[str] = frozenset()
    color: tuple[float, float, float] | None = None
    locked: bool = False
    #: 12.6/12.16: set on regions of kind `interface`. An interface region's
    #: "members" are its two sides, not a set of faces, which is why this is
    #: the only place the pairing can honestly live.
    pair: InterfacePair | None = None
    #: 12.16: the declared downstream treatment of a zero-thickness surface.
    #: A baffle, thin wall, porous jump or fan disk means nothing to a mesher
    #: until someone says which of the several things it could be it is, so
    #: 12.16 demands an *explicit* interpretation rather than a default.
    downstream_interpretation: str = ""
    #: BUG-2296: a rule-based membership. When set, the region means "every face
    #: of these objects that no other region claims" (a body's wall group). After
    #: an edit the reconciler re-derives it from the rule and accepts it without
    #: review when the face partition is unchanged in size, instead of sending a
    #: wall group to review for every thickness change.
    remainder_of: tuple[str, ...] = ()
    #: FoamMesh hand-off (F2): a surface's OpenFOAM patch type override, one of
    #: `foammesh_defaults.PATCH_TYPES`; None means the role default (`foammesh_defaults.patch_type_for`).
    mesh_patch_type: str | None = None
    #: F4, volume regions: "fluid" or "solid" (None: derived from the role, `foammesh_defaults.region_type_for`);
    #: a point proven inside the solid, at least one tolerance from its walls; a rotating region's centre
    #: and unit axis. Model units (mm).
    region_type: str | None = None
    inside_point: tuple[float, float, float] | None = None
    origin: tuple[float, float, float] | None = None
    axis: tuple[float, float, float] | None = None
    #: F15: the person's picks a measurement cannot recover ({"rotor_bodies": [...], "axis_source": "..."}).
    cad: dict | None = None

    def __post_init__(self) -> None:
        expected = {
            IdKind.SURFACE_REGION,
            IdKind.VOLUME_REGION,
            IdKind.INTERFACE,
        }
        if self.sem_id.kind not in expected:
            raise ValueError(
                f"SemanticRegion requires an ID of kind {sorted(k.value for k in expected)}, "
                f"got {self.sem_id.kind.value!r}"
            )

    @property
    def is_critical(self) -> bool:
        """12.15: critical regions use stricter remap invariants."""
        return self.role in CRITICAL_ROLES

    @property
    def side_a(self) -> SemanticId | None:
        """The first side of the interface this region pairs, if any."""
        return self.pair.side_a if self.pair else None

    @property
    def side_b(self) -> SemanticId | None:
        """The second side of the interface this region pairs, if any."""
        return self.pair.side_b if self.pair else None

    @property
    def is_interface(self) -> bool:
        return self.sem_id.kind is IdKind.INTERFACE

    @property
    def needs_downstream_interpretation(self) -> bool:
        """12.16: thin surfaces and baffles need an explicit interpretation."""
        return self.role in THIN_SURFACE_ROLES

    @property
    def is_published(self) -> bool:
        return self.intent in PUBLISHED_INTENTS

    @property
    def display_name(self) -> str:
        return self.names.display_name

    @property
    def export_name(self) -> str:
        return self.names.export_name

    def rename_display(self, new_name: str) -> None:
        """12.2: must not change sem_id. Structurally guaranteed -- sem_id is
        frozen and this method has no access to rebind it."""
        self._assert_unlocked("rename display name")
        self.names.rename_display(new_name)

    def rename_export(self, new_name: str, *, existing=()) -> None:
        self._assert_unlocked("rename export name")
        self.names.rename_export(new_name, existing=existing)

    def classify(self, role: SemanticRole) -> None:
        self._assert_unlocked("change role")
        self.role = role

    def lock(self, owner: str = "") -> None:
        """12.4: lock a reviewed definition."""
        self.locked = True
        self.review_state = ReviewState.LOCKED
        if owner:
            self.owner = owner

    def unlock(self) -> None:
        self.locked = False
        self.review_state = ReviewState.REVIEWED_OK

    def _assert_unlocked(self, action: str) -> None:
        if self.locked:
            raise PermissionError(
                f"region {self.sem_id} ({self.display_name!r}) is locked; "
                f"cannot {action}. Unlock it explicitly first."
            )


@dataclass
class RevisionMembership:
    """Part 2: which entities implement a region in ONE revision (12.18).

    Membership changes freely; the region does not. A 1->N face split updates
    this object and leaves the SemanticRegion untouched, which is the whole
    point of 12.14.
    """

    sem_id: SemanticId
    revision: SemanticId
    members: list[TopologicalEntityRef] = field(default_factory=list)
    status: RegionStatus = RegionStatus.CURRENT
    signatures: dict[str, GeometricSignature] = field(default_factory=dict)
    #: F-11-28: the faces the region named that are not in the model now. They are no members; a face that comes back
    #: becomes one again, and with the last of them the region's review state of before.
    lost: list[GeometricSignature] = field(default_factory=list)
    review_before: ReviewState | None = None

    def __post_init__(self) -> None:
        if self.revision.kind is not IdKind.REVISION:
            raise ValueError(
                f"revision must be an ID of kind 'rev', got {self.revision.kind.value!r}"
            )

    @property
    def is_empty(self) -> bool:
        """12.16: empty published regions block publication."""
        return not self.members

    @property
    def member_count(self) -> int:
        return len(self.members)

    def add(self, ref: TopologicalEntityRef, signature: GeometricSignature | None = None) -> None:
        if ref not in self.members:
            self.members.append(ref)
        if signature is not None:
            self.signatures[str(ref)] = signature

    def remove(self, ref: TopologicalEntityRef) -> None:
        if ref in self.members:
            self.members.remove(ref)
        self.signatures.pop(str(ref), None)

    def take(self, other: RevisionMembership) -> None:
        """What `other`, the same region in another revision, holds."""
        self.status, self.lost, self.review_before = other.status, list(other.lost), other.review_before
        for ref in other.members:
            self.add(ref, other.signatures.get(str(ref)))

    def forget_lost(self) -> None:
        """A person decided what the region names now."""
        self.lost, self.review_before = [], None

    def total_area(self) -> float:
        return sum(s.area for s in self.signatures.values())


#: ISSUE-26: the colour a region is given when it is added to a table without
#: one, in the order regions are added. Stored on the region (and saved with
#: it), so Color by Region shows the same colour every session.
REGION_PALETTE = (
    (0.12, 0.47, 0.71),
    (0.17, 0.63, 0.17),
    (0.58, 0.40, 0.74),
    (0.09, 0.75, 0.81),
    (0.74, 0.74, 0.13),
    (0.89, 0.47, 0.76),
    (0.55, 0.34, 0.29),
    (0.50, 0.50, 0.50),
)


def palette_color(index: int) -> tuple[float, float, float]:
    return REGION_PALETTE[index % len(REGION_PALETTE)]


@dataclass
class RegionTable:
    """All regions and their per-revision memberships for a document.

    Regions and memberships are stored separately, matching 12.18's model: one
    region has many memberships over time, and asking "what is inlet_main?"
    (region) is a different question from "which faces are inlet_main in
    revision 7?" (membership).
    """

    regions: dict[SemanticId, SemanticRegion] = field(default_factory=dict)
    memberships: dict[tuple[SemanticId, SemanticId], RevisionMembership] = field(
        default_factory=dict
    )

    def add_region(self, region: SemanticRegion) -> None:
        if region.sem_id in self.regions:
            raise ValueError(f"region {region.sem_id} already exists")
        if region.color is None:
            # Also colours a region read from a document saved before regions
            # had colours; the colour is saved with the document next time.
            region.color = palette_color(len(self.regions))
        self.regions[region.sem_id] = region

    def get_region(self, sem_id: SemanticId) -> SemanticRegion:
        try:
            return self.regions[sem_id]
        except KeyError:
            raise KeyError(f"no region with ID {sem_id}") from None

    def has_membership(self, sem_id: SemanticId, revision: SemanticId) -> bool:
        """Whether a membership row exists, without creating one.

        `membership()` is get-or-create, so asking it "does this revision have
        members?" answers the question by making the answer yes. Reconciliation
        needs the honest form: a region deliberately emptied by a handler and a
        region whose revision was never seeded both look empty, and only the
        presence of the row tells them apart.
        """
        return (sem_id, revision) in self.memberships

    def membership(self, sem_id: SemanticId, revision: SemanticId) -> RevisionMembership:
        """Get or create the membership of a region for one revision."""
        key = (sem_id, revision)
        if key not in self.memberships:
            if sem_id not in self.regions:
                raise KeyError(f"no region with ID {sem_id}")
            self.memberships[key] = RevisionMembership(sem_id=sem_id, revision=revision)
        return self.memberships[key]

    def regions_for_revision(self, revision: SemanticId) -> list[SemanticRegion]:
        return [
            self.regions[sem_id]
            for (sem_id, rev) in self.memberships
            if rev == revision and sem_id in self.regions
        ]

    def published_regions(self, revision: SemanticId) -> list[SemanticRegion]:
        """Every region the user has said to publish (16.4).

        Deliberately NOT filtered through `regions_for_revision`. That filter
        asks "does this region have a membership row in `revision`?", and a
        region created with `members=[]` has none -- so it was invisible to
        every gate in `validate.py`, including the one 12.16 wrote precisely
        for it. `SEM.VALIDATE` returned `publishable: True` with an empty
        published patch sitting in the table, which is the shape of failure
        20.5 rates at "100% detection of empty published regions".

        The same hole opens a second way: `Facade._carry_membership` skips
        empty memberships, so a region emptied in one revision has no row in
        the next and vanishes from the published set again.

        Publication intent is a fact about the *region* (12.18), not about one
        revision's membership. A published region with nothing in it for this
        revision is not absent -- it is empty, and 12.16 blocks on it. Asking
        this question of intent is what makes `check_no_empty_regions` able to
        fire at all.

        Insertion order, not sorted: region IDs are minted per session, so
        sorting by ID would reorder findings between runs and break 20.5's
        byte-identical determinism target. Callers that need a stable public
        order sort by export name (see `manifest.build_manifest`).
        """
        return [r for r in self.regions.values() if r.is_published]

    def find_by_export_name(self, export_name: str) -> SemanticRegion | None:
        for region in self.regions.values():
            if region.export_name == export_name:
                return region
        return None

    def export_names(self, *, exclude: SemanticId | None = None) -> set[str]:
        """The namespace used for uniqueness checks (12.3)."""
        return {
            r.export_name for sid, r in self.regions.items() if sid != exclude
        }

    def bind_document(self, document_name: str) -> bool:
        """Rewrite every stored reference onto `document_name`.

        A table is read from the document it belongs to, but its references
        were written under the name that document had when it was saved --
        "Unnamed", or the stem of the file it was copied from. The members and
        the signature keys (`doc#Obj.FaceN`) are what every gate compares
        against live geometry, so a stale name made every face unassigned and
        every member missing (TD-L3-001). Returns whether anything changed.
        """
        if not isinstance(document_name, str) or not document_name:
            return False
        changed = False
        for membership in self.memberships.values():
            members = [
                ref
                if ref.document_name == document_name
                else TopologicalEntityRef(ref.object_name, ref.subelement, document_name)
                for ref in membership.members
            ]
            if any(a.document_name != b.document_name for a, b in zip(members, membership.members)):
                membership.members = members
                changed = True
            signatures = {}
            for key, signature in membership.signatures.items():
                rebound = f"{document_name}#{key.split('#', 1)[-1]}"
                changed = changed or rebound != key
                signatures[rebound] = signature
            membership.signatures = signatures
        return changed

    def regions_containing(
        self, ref: TopologicalEntityRef, revision: SemanticId
    ) -> list[SemanticRegion]:
        """12.4: show all names applied to the selected face.

        Returns several regions when analysis groups overlap, which 12.9
        permits. Overlap only becomes an error in a published boundary
        partition -- see validate.py.
        """
        out = []
        for (sem_id, rev), membership in self.memberships.items():
            if rev == revision and ref in membership.members:
                if sem_id in self.regions:
                    out.append(self.regions[sem_id])
        return out
