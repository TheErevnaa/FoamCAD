# SPDX-License-Identifier: LGPL-2.1-or-later
"""Naming validation gates (Master Plan 12.16).

These gates are what stand between a user and a silently wrong simulation.
Master Plan 20.5 makes several of them non-negotiable release criteria:

    100% detection of duplicate export names
    100% detection of empty published regions
    100% detection of unassigned required external boundary faces
    100% publication blocking for missing or invalid critical interface sides

"100% detection" is why every check here is exhaustive rather than sampled, and
why `BLOCKING` findings have no override flag. 12.16 permits collecting leftover
faces into `default_wall`, but only as "an explicit reviewed action rather than
an invisible fallback" -- so that lives in a Facade command the user must call,
never in this module.
"""

from __future__ import annotations

import dataclasses
import math

from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum

from .ids import IdKind, SemanticId
from .names import PROFILES, validate_export_name
from .region import (
    THIN_SURFACE_INTERPRETATIONS,
    RegionTable,
    SemanticRegion,
    SemanticRole,
    TopologicalEntityRef,
)

#: Export name 12.16 reserves for the deliberate leftover sweep. 12.16 permits
#: it -- "the user may deliberately collect remaining eligible faces into a
#: `default_wall` region" -- but only "as an explicit reviewed action rather
#: than an invisible fallback", which is a publication gate, not a nicety.
DEFAULT_WALL_EXPORT_NAME = "default_wall"

#: Review states that count as "an explicit reviewed action" for the
#: `default_wall` sweep. ACCEPTED_AUTOMATIC is deliberately absent: a leftover
#: bucket a machine approved is the invisible fallback 12.16 forbids.
_REVIEWED_STATES: frozenset[str] = frozenset({"reviewed_ok", "locked"})

#: Relative area tolerance for 12.16's "geometrically plausible" pair check.
#: Two sides of a periodic or coupled pair describe the same physical
#: interface, so their areas agree to meshing precision or the pairing is
#: wrong. 1% is loose enough for tessellation and faceting differences and
#: tight enough that a mispaired face -- the failure this catches -- shows up.
PAIR_AREA_TOLERANCE = 0.01


class Severity(str, Enum):
    """Master Plan 13.4 finding classification."""

    INFO = "information"
    RECOMMENDATION = "recommendation"
    WARNING = "warning"
    BLOCKING = "blocking_error"


@dataclass(frozen=True)
class Finding:
    """One validation result (13.4).

    13.4 requires: stable finding ID, affected entity, explanation, evidence,
    suggested action, and whether automatic repair is available.
    """

    finding_id: str
    severity: Severity
    entity: str
    explanation: str
    evidence: dict = field(default_factory=dict)
    suggested_action: str = ""
    auto_repair_available: bool = False

    def __str__(self) -> str:
        return f"[{self.severity.value}] {self.finding_id}: {self.explanation}"


@dataclass
class ValidationReport:
    """The result of running the gates for one revision."""

    revision: SemanticId
    findings: list[Finding] = field(default_factory=list)

    @property
    def blocking(self) -> list[Finding]:
        return [f for f in self.findings if f.severity is Severity.BLOCKING]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity is Severity.WARNING]

    @property
    def is_publishable(self) -> bool:
        """Contract E.4: publication requires zero blocking findings."""
        return not self.blocking

    def summary(self) -> dict[str, int]:
        counts: dict[str, int] = defaultdict(int)
        for finding in self.findings:
            counts[finding.severity.value] += 1
        return dict(counts)


def _members(
    table: RegionTable, sem_id: SemanticId, revision: SemanticId
) -> list[TopologicalEntityRef]:
    """Members of one region in one revision, WITHOUT creating a row.

    `RegionTable.membership` is a get-or-create. Validation must never create:
    every gate here iterates the published set, and materialising an empty
    membership row for a region that had none would change what a later gate
    (or a later caller) sees. Read-only questions read.
    """
    membership = table.memberships.get((sem_id, revision))
    return list(membership.members) if membership else []


def _total_area(
    table: RegionTable, sem_id: SemanticId, revision: SemanticId
) -> float | None:
    """Summed signature area for one region, or None when there is no evidence.

    None is not zero. A region whose members carry no stored signature cannot
    have its area compared with anything, and 12.16 gates that depend on area
    must say they could not look rather than compare against a fabricated 0.0.
    """
    membership = table.memberships.get((sem_id, revision))
    if membership is None or not membership.signatures:
        return None
    return sum(s.area for s in membership.signatures.values())


def _observed_parent(
    table: RegionTable, sem_id: SemanticId, revision: SemanticId
) -> SemanticId | None:
    """The parent volume the stored signatures agree on, or None.

    None means "no evidence, or the members disagree" -- either way the parent
    gate has nothing solid to test and says so rather than passing.
    """
    membership = table.memberships.get((sem_id, revision))
    if membership is None:
        return None
    parents = {s.parent_volume for s in membership.signatures.values() if s.parent_volume}
    return next(iter(parents)) if len(parents) == 1 else None


def check_export_names_unique(table: RegionTable, revision: SemanticId) -> list[Finding]:
    """12.16: all published regions have unique export names.

    20.5 target: 100% detection of duplicate export names.
    """
    by_name: dict[str, list[str]] = defaultdict(list)
    for region in table.published_regions(revision):
        by_name[region.export_name].append(str(region.sem_id))

    findings = []
    for name, ids in sorted(by_name.items()):
        if len(ids) > 1:
            findings.append(
                Finding(
                    finding_id="NAME.DUPLICATE_EXPORT",
                    severity=Severity.BLOCKING,
                    entity=name,
                    explanation=(
                        f"export name {name!r} is used by {len(ids)} published regions; "
                        f"downstream patch names must be unique"
                    ),
                    evidence={"export_name": name, "regions": sorted(ids)},
                    suggested_action="Rename all but one, or merge the regions",
                    auto_repair_available=True,
                )
            )
    return findings


def check_export_names_valid(table: RegionTable, revision: SemanticId) -> list[Finding]:
    """12.16: no invalid characters, no forbidden exporter-specific names."""
    findings = []
    for region in table.published_regions(revision):
        profile = PROFILES[region.names.profile_name]
        for violation in validate_export_name(region.export_name, profile):
            if violation.code == "duplicate":
                continue  # owned by check_export_names_unique
            findings.append(
                Finding(
                    finding_id=f"NAME.{violation.code.upper()}",
                    severity=Severity.BLOCKING,
                    entity=str(region.sem_id),
                    explanation=violation.message,
                    evidence={
                        "export_name": region.export_name,
                        "profile": profile.name,
                        "display_name": region.display_name,
                    },
                    suggested_action=(
                        f"Rename to {violation.suggestion!r}"
                        if violation.suggestion
                        else "Choose a valid export name"
                    ),
                    auto_repair_available=violation.suggestion is not None,
                )
            )
    return findings


def check_no_empty_regions(table: RegionTable, revision: SemanticId) -> list[Finding]:
    """12.16: no empty regions.

    20.5 target: 100% detection of empty published regions.

    This gate could not fire before FC10. `published_regions` filtered by
    membership rows, so a region created with `members=[]` -- and a region
    whose membership was emptied and therefore not carried into the child
    revision -- was invisible to the very check written for it, and
    `SEM.VALIDATE` returned `publishable: True` over an empty published patch.
    A gate that cannot fire is worse than an absent one: it reads as a pass.
    See `RegionTable.published_regions`.

    Interface regions are exempt *by kind*, not waved through: an interface's
    members are its two sides, not a face set, so it is legitimately empty
    here. Its emptiness is checked by `check_interfaces_have_two_sides`, which
    blocks on a pairing with a missing or empty side. `membership` is read
    without creating a row, because materialising one here would hide the very
    absence the gate is looking for from anything that ran afterwards.
    """
    findings = []
    for region in table.published_regions(revision):
        if region.is_interface:
            continue
        membership = table.memberships.get((region.sem_id, revision))
        if membership is None or membership.is_empty:
            findings.append(
                Finding(
                    finding_id="NAME.EMPTY_REGION",
                    severity=Severity.BLOCKING,
                    entity=str(region.sem_id),
                    explanation=(
                        f"published region {region.display_name!r} "
                        f"({region.export_name}) has no member entities"
                    ),
                    evidence={
                        "sem_id": str(region.sem_id),
                        "export_name": region.export_name,
                        "role": region.role.value,
                    },
                    suggested_action="Assign geometry, or exclude the region from publication",
                    auto_repair_available=False,
                )
            )
    return findings


def check_partition_no_overlap(
    table: RegionTable, revision: SemanticId
) -> list[Finding]:
    """12.9: a boundary face belongs to exactly one exported patch per region.

    Overlap among analysis groups is legal and deliberately not checked here --
    12.9 exists precisely so reusable selections cannot corrupt solver boundary
    definitions. Only the published partition is exclusive.
    """
    owners: dict[TopologicalEntityRef, list[str]] = defaultdict(list)
    for region in table.published_regions(revision):
        if region.sem_id.kind.value != "surfreg":
            continue
        for ref in _members(table, region.sem_id, revision):
            owners[ref].append(region.export_name)

    findings = []
    for ref, names in sorted(owners.items(), key=lambda kv: str(kv[0])):
        if len(names) > 1:
            findings.append(
                Finding(
                    finding_id="PARTITION.OVERLAP",
                    severity=Severity.BLOCKING,
                    entity=str(ref),
                    explanation=(
                        f"face is claimed by {len(names)} published boundary patches "
                        f"({', '.join(sorted(names))}); the published partition must be exclusive"
                    ),
                    evidence={"entity": str(ref), "patches": sorted(names)},
                    suggested_action="Remove the face from all but one published patch",
                    auto_repair_available=False,
                )
            )
    return findings


def check_no_unassigned_external_faces(
    table: RegionTable,
    revision: SemanticId,
    *,
    required_external_faces: set[TopologicalEntityRef],
) -> list[Finding]:
    """12.16: no unassigned required external boundary faces.

    20.5 target: 100% detection. `required_external_faces` comes from the
    geometry adapter, which knows which faces bound the fluid domain.

    12.16 allows sweeping leftovers into `default_wall`, but only as an
    explicit reviewed action -- so an unassigned face is reported here, never
    quietly absorbed.
    """
    assigned: set[TopologicalEntityRef] = set()
    for region in table.published_regions(revision):
        if region.sem_id.kind.value != "surfreg":
            continue
        assigned.update(_members(table, region.sem_id, revision))

    unassigned = sorted(required_external_faces - assigned, key=str)
    if not unassigned:
        return []

    return [
        Finding(
            finding_id="PARTITION.UNASSIGNED_FACE",
            severity=Severity.BLOCKING,
            entity=str(ref),
            explanation=(
                f"external boundary face {ref} belongs to no published patch; "
                f"every required external face must be assigned"
            ),
            evidence={"entity": str(ref)},
            suggested_action=(
                "Assign to a named surface, or explicitly collect into default_wall"
            ),
            auto_repair_available=False,
        )
        for ref in unassigned
    ]


def check_no_missing_members(
    table: RegionTable,
    revision: SemanticId,
    *,
    known_entities: set[TopologicalEntityRef],
) -> list[Finding]:
    """12.16: no missing member entities.

    A published region that names `Cut001.Face12` when the document holds no
    such face publishes a patch over nothing. This normally arrives through
    reconciliation -- a member that could not be remapped -- but it also
    arrives by reload against changed geometry, which is when nobody is
    looking.

    `known_entities` comes from the geometry adapter and is the same face set
    the partition gates use. A caller that cannot enumerate geometry must not
    call this: an empty `known_entities` would report every member missing,
    and 12.16's answer to "I could not look" is to say so (see
    `validate_publication`), never to invent a verdict in either direction.

    A whole-object member -- what a volume region holds -- is present when the
    document holds any face of that object. A volume names a solid, and the
    adapter enumerates faces.
    """
    if not known_entities:
        return []

    known_objects = {ref.object_name for ref in known_entities}
    findings = []
    for region in sorted(
        table.published_regions(revision), key=lambda r: r.export_name
    ):
        if region.is_interface:
            continue
        for ref in _members(table, region.sem_id, revision):
            present = (
                ref.object_name in known_objects
                if not ref.subelement
                else ref in known_entities
            )
            if present:
                continue
            findings.append(
                Finding(
                    finding_id="MEMBER.MISSING",
                    severity=Severity.BLOCKING,
                    entity=str(region.sem_id),
                    explanation=(
                        f"published region {region.display_name!r} "
                        f"({region.export_name}) names {ref}, which is not in "
                        f"the current revision's geometry; the package would "
                        f"describe a patch over nothing"
                    ),
                    evidence={
                        "sem_id": str(region.sem_id),
                        "export_name": region.export_name,
                        "missing_member": str(ref),
                    },
                    suggested_action=(
                        "Remap the region (SEM.REMAP) or reassign its geometry "
                        "(SEM.SURFACE.ADD_MEMBER)"
                    ),
                    auto_repair_available=False,
                )
            )
    return findings


def _interface_regions(
    table: RegionTable, revision: SemanticId
) -> list[SemanticRegion]:
    return sorted(
        (r for r in table.published_regions(revision) if r.is_interface),
        key=lambda r: r.export_name,
    )


def check_interfaces_have_two_sides(
    table: RegionTable, revision: SemanticId
) -> list[Finding]:
    """12.16: all interfaces have two valid sides.

    20.5 target: 100% publication blocking for missing or invalid critical
    interface sides.

    Until FC10 this gate could not run at all. `SEM.INTERFACE.CREATE` checked
    both sides and then recorded the pairing only in its `interface_pair`
    artifact -- a fact about one command. The region stored no reference to
    its sides, so at publish time there was nothing to re-evaluate: the gate
    was absent, not merely silent, and 12.17's "interface relationship" was
    empty in every package. `SemanticRegion.pair` is where the pairing now
    lives, and this is what reads it.

    "Valid" is checked here, not assumed from the fact that the pairing was
    once accepted. Geometry moves between the pairing and the publication;
    that gap is the whole reason 12.16 re-runs its gates at publish time.
    """
    findings = []
    for region in _interface_regions(table, revision):
        pair = region.pair
        entity = str(region.sem_id)
        base = {
            "sem_id": entity,
            "export_name": region.export_name,
            "display_name": region.display_name,
        }

        if pair is None:
            findings.append(
                Finding(
                    finding_id="INTERFACE.NO_SIDES",
                    severity=Severity.BLOCKING,
                    entity=entity,
                    explanation=(
                        f"interface {region.display_name!r} records no sides; "
                        f"12.16 requires every published interface to have two "
                        f"valid sides, and an interface that pairs nothing "
                        f"couples nothing"
                    ),
                    evidence=base,
                    suggested_action=(
                        "Re-create the pairing with SEM.INTERFACE.CREATE"
                    ),
                    auto_repair_available=False,
                )
            )
            continue

        if pair.side_a == pair.side_b:
            findings.append(
                Finding(
                    finding_id="INTERFACE.SAME_SIDE",
                    severity=Severity.BLOCKING,
                    entity=entity,
                    explanation=(
                        f"interface {region.display_name!r} names {pair.side_a} "
                        f"as both sides; a face that is its own partner is not "
                        f"a pair"
                    ),
                    evidence={**base, "side": str(pair.side_a)},
                    suggested_action="Pair two distinct regions",
                    auto_repair_available=False,
                )
            )
            continue

        members: dict[SemanticId, list[TopologicalEntityRef]] = {}
        broken = False
        for label, side_id in (("side_a", pair.side_a), ("side_b", pair.side_b)):
            side = table.regions.get(side_id)
            if side is None:
                broken = True
                findings.append(
                    Finding(
                        finding_id="INTERFACE.MISSING_SIDE",
                        severity=Severity.BLOCKING,
                        entity=entity,
                        explanation=(
                            f"interface {region.display_name!r} names {side_id} "
                            f"as {label}, but no such region exists; the "
                            f"pairing refers to something that was deleted"
                        ),
                        evidence={**base, "side": label, "side_id": str(side_id)},
                        suggested_action="Re-pair the interface against a live region",
                        auto_repair_available=False,
                    )
                )
                continue

            if side.role not in (
                SemanticRole.INTERFACE_SIDE,
                SemanticRole.PERIODIC_SIDE,
            ):
                # Deliberately NOT blocking. The documented workflow is to
                # name two surfaces and then pair them, so the sides normally
                # still carry the role they were named with (a wall, say) at
                # the moment the pair is made. Blocking here would mean
                # SEM.INTERFACE.CREATE could never succeed on ordinary named
                # geometry, which is not a gate -- it is an outage.
                #
                # The observation is still worth making: a downstream consumer
                # reading a coupling whose sides claim to be plain walls may
                # treat them as external boundaries, so this warns and names
                # the role it found.
                findings.append(
                    Finding(
                        finding_id="INTERFACE.SIDE_ROLE",
                        severity=Severity.WARNING,
                        entity=entity,
                        explanation=(
                            f"interface {region.display_name!r} pairs "
                            f"{side.display_name!r} as {label}, but that region "
                            f"is classified {side.role.value!r} rather than "
                            f"interface_side or periodic_side; downstream may "
                            f"read it as an external boundary"
                        ),
                        evidence={
                            **base,
                            "side": label,
                            "side_id": str(side_id),
                            "role": side.role.value,
                        },
                        suggested_action=(
                            "Reclassify the region as interface_side or "
                            "periodic_side, or pair a different one"
                        ),
                        auto_repair_available=False,
                    )
                )

            side_members = _members(table, side_id, revision)
            members[side_id] = side_members
            if not side_members:
                broken = True
                findings.append(
                    Finding(
                        finding_id="INTERFACE.EMPTY_SIDE",
                        severity=Severity.BLOCKING,
                        entity=entity,
                        explanation=(
                            f"interface {region.display_name!r}: {label} "
                            f"({side.display_name!r}) has no faces in this "
                            f"revision; an empty interface side pairs nothing"
                        ),
                        evidence={**base, "side": label, "side_id": str(side_id)},
                        suggested_action=(
                            "Reassign the side's geometry, or remove the interface"
                        ),
                        auto_repair_available=False,
                    )
                )

        if broken or len(members) != 2:
            continue

        shared = sorted(
            str(ref)
            for ref in set(members[pair.side_a]) & set(members[pair.side_b])
        )
        if shared:
            findings.append(
                Finding(
                    finding_id="INTERFACE.SHARED_FACE",
                    severity=Severity.BLOCKING,
                    entity=entity,
                    explanation=(
                        f"interface {region.display_name!r}: the two sides share "
                        f"{len(shared)} face(s); a face cannot be both sides of "
                        f"an interface"
                    ),
                    evidence={**base, "shared_count": len(shared)},
                    suggested_action="Remove the shared face(s) from one side",
                    auto_repair_available=False,
                )
            )
    return findings


def check_interface_side_parents(
    table: RegionTable, revision: SemanticId
) -> list[Finding]:
    """12.16: interface sides belong to the expected parent volumes.

    The expectation is what `SEM.INTERFACE.CREATE` recorded on the pair. Where
    the current revision's signatures name a different parent volume, the
    interface now couples two volumes nobody agreed to couple -- a conjugate
    heat-transfer pair silently re-pointed at the wrong solid is exactly the
    "plausible-looking wrong answer" 12.16 exists to stop.

    Where the pairing recorded no expectation, or the current signatures carry
    no `parent_volume`, this gate reports that it could not be evaluated
    (WARNING) rather than passing. 12.16 gates are not permitted to succeed by
    having nothing to compare.
    """
    findings = []
    for region in _interface_regions(table, revision):
        pair = region.pair
        if pair is None:
            continue  # check_interfaces_have_two_sides owns this
        for label, side_id, expected in (
            ("side_a", pair.side_a, pair.parent_a),
            ("side_b", pair.side_b, pair.parent_b),
        ):
            side = table.regions.get(side_id)
            if side is None:
                continue  # already blocking as INTERFACE.MISSING_SIDE
            observed = _observed_parent(table, side_id, revision)
            base = {
                "sem_id": str(region.sem_id),
                "export_name": region.export_name,
                "side": label,
                "side_id": str(side_id),
                "expected_parent": str(expected) if expected else None,
                "observed_parent": str(observed) if observed else None,
            }
            if expected is None or observed is None:
                findings.append(
                    Finding(
                        finding_id="INTERFACE.PARENT_UNVERIFIED",
                        severity=Severity.WARNING,
                        entity=str(region.sem_id),
                        explanation=(
                            f"interface {region.display_name!r}: the parent "
                            f"volume of {label} ({side.display_name!r}) could "
                            f"not be verified -- "
                            + (
                                "the pairing recorded no expected parent"
                                if expected is None
                                else "this revision's signatures name no parent volume"
                            )
                            + ". 12.16's parent gate was NOT evaluated for this "
                            "side; this is an unchecked gate, not a pass"
                        ),
                        evidence=base,
                        suggested_action=(
                            "Re-pair the interface against classified volume "
                            "regions so the parent relationship is recorded"
                        ),
                        auto_repair_available=False,
                    )
                )
            elif expected != observed:
                findings.append(
                    Finding(
                        finding_id="INTERFACE.WRONG_PARENT",
                        severity=Severity.BLOCKING,
                        entity=str(region.sem_id),
                        explanation=(
                            f"interface {region.display_name!r}: {label} "
                            f"({side.display_name!r}) was paired as bounding "
                            f"{expected}, but this revision's geometry places "
                            f"it in {observed}. The interface now couples two "
                            f"volumes nobody chose"
                        ),
                        evidence=base,
                        suggested_action=(
                            "Review the interface; re-pair it, or reassign the "
                            "side's geometry"
                        ),
                        auto_repair_available=False,
                    )
                )
    return findings


#: Length tolerance of the periodic transform check (IB-08), relative to the
#: side's size (square root of its area): a face centroid that lands further
#: than this from its partner under the transform is not its partner.
PERIODIC_LENGTH_TOLERANCE = 1e-3


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a):
    norm = _dot(a, a) ** 0.5
    return tuple(x / norm for x in a) if norm > 1e-12 else None


def _rotate(v, axis, angle):
    """Rodrigues: `v` rotated by `angle` about the unit `axis` through the origin."""
    c, s = math.cos(angle), math.sin(angle)
    k_dot = _dot(axis, v)
    k_cross = _cross(axis, v)
    return tuple(v[i] * c + k_cross[i] * s + axis[i] * k_dot * (1 - c) for i in range(3))


def _area_centroid(sigs):
    total = sum(s.area for s in sigs)
    return tuple(sum(s.area * s.centroid[i] for s in sigs) / total for i in range(3))


def _match_under(sigs_a, sigs_b, point_map, normal_map, tolerance):
    """Largest centroid deviation if every A face maps onto a distinct B face.

    Each A face must land on a B face of the same surface type and area
    (within PAIR_AREA_TOLERANCE), its centroid within `tolerance`, and its
    normal parallel to the partner's (either sense: the two sides of a
    periodic pair face opposite ways). None when any face finds no partner.
    """
    if len(sigs_a) != len(sigs_b):
        return None
    free = list(sigs_b)
    worst = 0.0
    for a in sigs_a:
        target = point_map(a.centroid)
        best = None
        for b in free:
            if b.surface_type != a.surface_type:
                continue
            if abs(a.area - b.area) > PAIR_AREA_TOLERANCE * max(a.area, b.area):
                continue
            if a.normal is not None and b.normal is not None:
                n = _unit(normal_map(a.normal))
                m = _unit(b.normal)
                if n and m and abs(abs(_dot(n, m)) - 1.0) > 1e-6:
                    continue
            d = _dot(_sub(target, b.centroid), _sub(target, b.centroid)) ** 0.5
            if d <= tolerance and (best is None or d < best[0]):
                best = (d, b)
        if best is None:
            return None
        free.remove(best[1])
        worst = max(worst, best[0])
    return worst


def periodic_transform(sigs_a, sigs_b) -> dict | None:
    """The rigid transform taking side A of a periodic pair onto side B (IB-08).

    Tries a translation (the difference of the area-weighted centroids), then
    a rotation: the axis runs along n_A x n_B (the summed planar normals of
    each side) through the line both sides' mean planes share, and the angle
    turns A's centroid onto B's. Every face is then checked individually --
    type, area, centroid and normal -- so two sides whose totals agree but
    whose faces do not are refused. Returns the transform with its largest
    centroid deviation, or None when neither fits. A 180-degree rotation leaves
    the normals parallel, so there is no axis from their cross product: it
    runs through the centroids' midpoint, either across their offset in the
    face plane (a half-annulus sector) or along the normal.
    """
    sigs_a, sigs_b = list(sigs_a), list(sigs_b)
    if not sigs_a or len(sigs_a) != len(sigs_b):
        return None
    area = sum(s.area for s in sigs_a)
    if area <= 0.0:
        return None
    tolerance = PERIODIC_LENGTH_TOLERANCE * area ** 0.5
    ca, cb = _area_centroid(sigs_a), _area_centroid(sigs_b)

    shift = _sub(cb, ca)

    def mean_normal(sigs):
        if any(s.normal is None for s in sigs):
            return None
        return _unit(tuple(sum(s.area * s.normal[i] for s in sigs) for i in range(3)))

    def rotation(origin, axis, angle):
        worst = _match_under(
            sigs_a,
            sigs_b,
            lambda p: tuple(o + r for o, r in zip(origin, _rotate(_sub(p, origin), axis, angle))),
            lambda n: _rotate(n, axis, angle),
            tolerance,
        )
        if worst is None:
            return None
        return {
            "type": "rotation",
            "axis_point": [round(x, 9) for x in origin],
            "axis_direction": [round(x, 9) for x in axis],
            "angle_deg": round(math.degrees(angle), 9),
            "max_deviation": round(worst, 9),
        }

    na, nb = mean_normal(sigs_a), mean_normal(sigs_b)
    middle = tuple((a + b) / 2.0 for a, b in zip(ca, cb))
    if na and nb and _dot(na, nb) > 0.0 and abs(_dot(na, shift)) <= tolerance:
        # BUG-4817: two sides in one plane facing the same way are a half turn apart (the far sides of a translation
        # face opposite ways); with one face a side the translation below would fit as well.
        axis = _unit(_cross(na, shift))
        found = axis and rotation(middle, axis, math.pi)
        if found:
            return found
    worst = _match_under(
        sigs_a, sigs_b, lambda p: tuple(p[i] + shift[i] for i in range(3)), lambda n: n, tolerance
    )
    if worst is not None:
        return {
            "type": "translation",
            "vector": [round(x, 9) for x in shift],
            "max_deviation": round(worst, 9),
        }
    if na is None or nb is None:
        return None
    u = _cross(na, nb)
    axis = _unit(u)
    if axis is None:
        for half_turn in (_unit(_cross(na, shift)), na):
            found = half_turn and rotation(middle, half_turn, math.pi)
            if found:
                return found
        return None
    # A point on both mean planes (n . x = h): p = (h_a (n_b x u) + h_b (u x n_a)) / |u|^2.
    ha, hb = _dot(na, ca), _dot(nb, cb)
    uu = _dot(u, u)
    left, right = _cross(nb, u), _cross(u, na)
    origin = tuple((ha * left[i] + hb * right[i]) / uu for i in range(3))
    va, vb = _sub(ca, origin), _sub(cb, origin)
    va = _sub(va, tuple(axis[i] * _dot(va, axis) for i in range(3)))
    vb = _sub(vb, tuple(axis[i] * _dot(vb, axis) for i in range(3)))
    angle = math.atan2(_dot(axis, _cross(va, vb)), _dot(va, vb))
    return rotation(origin, axis, angle)


def check_pairs_geometrically_plausible(
    table: RegionTable, revision: SemanticId, frames=None
) -> list[Finding]:
    """12.16: periodic and coupled pairs are geometrically plausible.

    The two sides of a periodic or coupled pair describe one physical
    interface seen from two volumes, so their areas agree. A mismatch means
    the pairing picked up the wrong face -- which meshes perfectly and gives a
    wrong answer, the failure mode 20.4 rates above an outright refusal.

    Area is the honest test available from the stored signatures. Where either
    side carries no signature, the gate reports that it could not be evaluated
    rather than comparing against a fabricated zero.
    """
    findings = []
    for region in _interface_regions(table, revision):
        pair = region.pair
        if pair is None:
            continue
        if pair.side_a not in table.regions or pair.side_b not in table.regions:
            continue  # already blocking as INTERFACE.MISSING_SIDE
        area_a = _total_area(table, pair.side_a, revision)
        area_b = _total_area(table, pair.side_b, revision)
        base = {
            "sem_id": str(region.sem_id),
            "export_name": region.export_name,
            "kind": pair.kind,
            "area_a": area_a,
            "area_b": area_b,
        }

        if area_a is None or area_b is None:
            findings.append(
                Finding(
                    finding_id="INTERFACE.PLAUSIBILITY_UNVERIFIED",
                    severity=Severity.WARNING,
                    entity=str(region.sem_id),
                    explanation=(
                        f"interface {region.display_name!r}: at least one side "
                        f"carries no geometric signature, so 12.16's "
                        f"plausibility gate was NOT evaluated. This is an "
                        f"unchecked gate, not a pass"
                    ),
                    evidence=base,
                    suggested_action=(
                        "Reassign the sides through a command that captures "
                        "signatures (SEM.SURFACE.ADD_MEMBER)"
                    ),
                    auto_repair_available=False,
                )
            )
            continue

        scale = max(area_a, area_b)
        if scale <= 0.0:
            findings.append(
                Finding(
                    finding_id="INTERFACE.DEGENERATE_PAIR",
                    severity=Severity.BLOCKING,
                    entity=str(region.sem_id),
                    explanation=(
                        f"interface {region.display_name!r} pairs two sides of "
                        f"zero area; there is no surface to couple"
                    ),
                    evidence=base,
                    suggested_action="Re-pair the interface against real faces",
                    auto_repair_available=False,
                )
            )
            continue

        mismatch = abs(area_a - area_b) / scale
        if mismatch > PAIR_AREA_TOLERANCE:
            findings.append(
                Finding(
                    finding_id="INTERFACE.AREA_MISMATCH",
                    severity=Severity.BLOCKING,
                    entity=str(region.sem_id),
                    explanation=(
                        f"interface {region.display_name!r} ({pair.kind}) pairs "
                        f"sides of area {area_a:.6g} and {area_b:.6g} -- "
                        f"{mismatch:.1%} apart, beyond the "
                        f"{PAIR_AREA_TOLERANCE:.0%} tolerance. Two sides of one "
                        f"interface describe the same surface; these do not"
                    ),
                    evidence={**base, "relative_mismatch": round(mismatch, 9)},
                    suggested_action=(
                        "Check that the pairing names the intended faces on both "
                        "sides"
                    ),
                    auto_repair_available=False,
                )
            )
            continue

        # IB-08: a periodic pair is two faces one rigid transform apart. Equal
        # areas are necessary, not sufficient -- a mispicked face of the same
        # size passes them -- so the transform is found and every face checked
        # against it.
        if pair.kind in ("periodic", "cyclic"):  # "cyclic": the FoamMesh name of a conformal periodic pair
            from .pair_checks import side_signatures  # noqa: PLC0415 - it imports this module

            transform = periodic_transform(side_signatures(table, pair.side_a, revision, frames),
                                           side_signatures(table, pair.side_b, revision, frames))
            if transform is None:
                findings.append(
                    Finding(
                        finding_id="INTERFACE.PERIODIC_NO_TRANSFORM",
                        severity=Severity.BLOCKING,
                        entity=str(region.sem_id),
                        explanation=(
                            f"periodic interface {region.display_name!r}: no "
                            f"translation or rotation maps side A's faces onto "
                            f"side B's (type, area, centroid and normal, face by "
                            f"face). The solver needs that transform; these "
                            f"sides do not have one"
                        ),
                        evidence=base,
                        suggested_action=(
                            "Pair faces that are true periodic images of each "
                            "other, split the same way on both sides"
                        ),
                        auto_repair_available=False,
                    )
                )
            else:
                findings.append(
                    Finding(
                        finding_id="INTERFACE.PERIODIC_TRANSFORM",
                        severity=Severity.INFO,
                        entity=str(region.sem_id),
                        explanation=(
                            f"periodic interface {region.display_name!r}: side B "
                            f"is side A under a {transform['type']}"
                        ),
                        evidence={**base, "transform": transform},
                        auto_repair_available=False,
                    )
                )
    return findings


def check_pair_checks_current(table: RegionTable, revision: SemanticId, frames=None) -> list[Finding]:
    """F-11-11: a pair that passed its check and whose faces moved since is not a checked pair."""
    from .pair_checks import check_status  # noqa: PLC0415 - it imports this module

    return [
        Finding(
            finding_id="INTERFACE.PAIR_CHECK_STALE",
            severity=Severity.BLOCKING,
            entity=str(region.sem_id),
            explanation=(f"interface {region.display_name!r} changed since it was checked: a side has other faces, "
                         "another size or another place"),
            evidence={"sem_id": str(region.sem_id), "export_name": region.export_name},
            suggested_action="Check the pair again (SEM.INTERFACE.CHECK)",
            auto_repair_available=False,
        )
        for region in _interface_regions(table, revision)
        if check_status(table, region, revision, frames) == "stale"
    ]


def check_thin_surfaces_interpreted(
    table: RegionTable, revision: SemanticId
) -> list[Finding]:
    """12.16: thin surfaces and baffles have an explicit downstream interpretation.

    A zero-thickness sheet is the one published surface whose meaning a mesher
    cannot infer. The same baffle can become a pair of coincident wall patches,
    a single internal wall, a pressure-jump condition, a fan, or a zone the
    mesher thickens into a solid -- and every one of those meshes. 12.16
    therefore requires the interpretation to be stated, and states it must be
    *explicit*: a default chosen here would be FoamCAD asserting physics
    nobody told it (20.4).

    Blocking rather than advisory because these roles are in `CRITICAL_ROLES`:
    an unstated baffle publishes as something, and whatever that something
    turns out to be, nobody chose it.
    """
    findings = []
    for region in sorted(
        table.published_regions(revision), key=lambda r: r.export_name
    ):
        if not region.needs_downstream_interpretation:
            continue
        declared = (region.downstream_interpretation or "").strip()
        base = {
            "sem_id": str(region.sem_id),
            "export_name": region.export_name,
            "role": region.role.value,
            "declared": declared,
            "permitted": sorted(THIN_SURFACE_INTERPRETATIONS),
        }
        if not declared:
            findings.append(
                Finding(
                    finding_id="THIN.NO_INTERPRETATION",
                    severity=Severity.BLOCKING,
                    entity=str(region.sem_id),
                    explanation=(
                        f"{region.role.value} {region.display_name!r} declares no "
                        f"downstream interpretation. A zero-thickness surface can "
                        f"become several different things downstream and every "
                        f"one of them meshes; 12.16 requires the choice to be "
                        f"stated, not defaulted"
                    ),
                    evidence=base,
                    suggested_action=(
                        "Declare one of "
                        + ", ".join(sorted(THIN_SURFACE_INTERPRETATIONS))
                    ),
                    auto_repair_available=False,
                )
            )
        elif declared not in THIN_SURFACE_INTERPRETATIONS:
            findings.append(
                Finding(
                    finding_id="THIN.UNKNOWN_INTERPRETATION",
                    severity=Severity.BLOCKING,
                    entity=str(region.sem_id),
                    explanation=(
                        f"{region.role.value} {region.display_name!r} declares "
                        f"downstream interpretation {declared!r}, which no "
                        f"downstream product can act on. Free text satisfies a "
                        f"gate while telling a mesher nothing"
                    ),
                    evidence=base,
                    suggested_action=(
                        "Use one of "
                        + ", ".join(sorted(THIN_SURFACE_INTERPRETATIONS))
                    ),
                    auto_repair_available=False,
                )
            )
    return findings


def check_default_wall_is_reviewed(
    table: RegionTable, revision: SemanticId
) -> list[Finding]:
    """12.16: `default_wall` is an explicit reviewed action, never a fallback.

    12.16 permits sweeping leftover eligible faces into a `default_wall`
    region, "but this must be an explicit reviewed action rather than an
    invisible fallback". The first half of that is structural -- no code path
    in this module ever creates one -- and the second half is this gate: a
    `default_wall` that reaches publication carrying an unreviewed or
    machine-accepted state is indistinguishable from the fallback 12.16
    forbids, so it blocks until a human signs for it.
    """
    findings = []
    for region in sorted(
        table.published_regions(revision), key=lambda r: str(r.sem_id)
    ):
        if region.export_name != DEFAULT_WALL_EXPORT_NAME:
            continue
        if region.review_state.value in _REVIEWED_STATES:
            continue
        findings.append(
            Finding(
                finding_id="PARTITION.UNREVIEWED_DEFAULT_WALL",
                severity=Severity.BLOCKING,
                entity=str(region.sem_id),
                explanation=(
                    f"{region.display_name!r} publishes as {DEFAULT_WALL_EXPORT_NAME!r} "
                    f"while {region.review_state.value}. 12.16 permits collecting "
                    f"leftover faces into default_wall only as an explicit "
                    f"reviewed action; an unreviewed one is the invisible "
                    f"fallback it forbids"
                ),
                evidence={
                    "sem_id": str(region.sem_id),
                    "export_name": region.export_name,
                    "review_state": region.review_state.value,
                    "member_count": len(_members(table, region.sem_id, revision)),
                },
                suggested_action=(
                    "Review the collected faces and lock the region "
                    "(SEM.REVIEW.RESOLVE), or name them deliberately"
                ),
                auto_repair_available=False,
            )
        )
    return findings


def check_required_volumes_named(
    table: RegionTable, revision: SemanticId
) -> list[Finding]:
    """12.16: all required fluid and solid volumes are named."""
    volumes = [
        r
        for r in table.published_regions(revision)
        if r.sem_id.kind.value == "volreg"
    ]
    # The halves of a porous or rotating zone split are fluid too (BUG-171):
    # CFD.POROUS_REGION reclassifies the surrounding fluid stationary_volume.
    fluid = (SemanticRole.FLUID_VOLUME, SemanticRole.STATIONARY_VOLUME,
             SemanticRole.ROTATING_VOLUME, SemanticRole.POROUS_VOLUME)
    if any(v.role in fluid for v in volumes):
        return []

    return [
        Finding(
            finding_id="VOLUME.NO_FLUID_VOLUME",
            severity=Severity.BLOCKING,
            entity=str(revision),
            explanation=(
                "no published volume region is classified as a fluid volume; "
                "a CFD package requires at least one"
            ),
            evidence={"published_volume_count": len(volumes)},
            suggested_action="Classify the flow domain as a fluid volume",
            auto_repair_available=False,
        )
    ]


def check_critical_regions_reviewed(
    table: RegionTable, revision: SemanticId
) -> list[Finding]:
    """12.15 / 12.16: no unresolved low-confidence mappings may publish.

    Hardened in FC7, as the FC0 version of this docstring promised, because the
    review queue (WP-E4) now exists: SEM.REVIEW.RESOLVE is the operation that
    clears these states, so blocking on them no longer blocks forever.

    Two grades:

    * ``pending_review`` or ``invalidated`` -- reconciliation was not confident,
      or a reviewer rejected the mapping. 12.16 lists "no unresolved
      low-confidence mappings" among the publication gates, so this BLOCKS for
      every published region, critical or not. The region publishing anyway
      while the reconciler printed "publication is blocked until resolved" was
      the recorded FC8 gap: a warning that is reassuring and wrong.
    * critical and ``unreviewed`` -- the region was never remapped at all (it
      was deliberately created and untouched since), so there is no unresolved
      mapping to block on. 12.15 still wants critical definitions reviewed,
      so this stays a WARNING.
    """
    findings = []
    # The blocking branch walks the whole table rather than
    # published_regions(revision): review state is a fact about the *region*,
    # not about one revision's membership. A rejected mapping empties its
    # membership, and an empty membership is not carried to child revisions --
    # so a membership-scoped walk would let the rejected region simply vanish
    # from the published set and publication proceed around it. Found by
    # test_reject_clears_members_and_blocks_as_empty.
    published = [r for r in table.regions.values() if r.is_published]
    for region in sorted(published, key=lambda r: str(r.sem_id)):
        if region.review_state.value in ("pending_review", "invalidated"):
            findings.append(
                Finding(
                    finding_id="SEMANTIC.UNRESOLVED_REVIEW",
                    severity=Severity.BLOCKING,
                    entity=str(region.sem_id),
                    explanation=(
                        f"region {region.display_name!r} ({region.role.value}) has an "
                        f"unresolved mapping ({region.review_state.value}); 12.16 "
                        f"blocks publication until a reviewer resolves it"
                    ),
                    evidence={
                        "sem_id": str(region.sem_id),
                        "role": region.role.value,
                        "review_state": region.review_state.value,
                        "critical": region.is_critical,
                    },
                    suggested_action=(
                        "Resolve with SEM.REVIEW.RESOLVE (accept the mapping, or "
                        "reject it and reassign the geometry)"
                    ),
                    auto_repair_available=False,
                )
            )
        elif region.is_critical and region.review_state.value == "unreviewed":
            findings.append(
                Finding(
                    finding_id="SEMANTIC.CRITICAL_UNREVIEWED",
                    severity=Severity.WARNING,
                    entity=str(region.sem_id),
                    explanation=(
                        f"critical region {region.display_name!r} ({region.role.value}) "
                        f"has not been reviewed"
                    ),
                    evidence={
                        "sem_id": str(region.sem_id),
                        "role": region.role.value,
                        "review_state": region.review_state.value,
                    },
                    suggested_action="Review and lock the region definition",
                    auto_repair_available=False,
                )
            )
    return findings


#: The fourteen gates of 12.16, in the order the Master Plan lists them, each
#: against the finding IDs that carry it. Published so a check, a panel, or an
#: audit can ask which gate a finding belongs to -- and so the ones that need
#: geometry are visibly marked rather than quietly skipped.
GATES: tuple[tuple[str, str, tuple[str, ...], bool], ...] = (
    ("volumes_named", "All required fluid and solid volumes are named",
     ("VOLUME.NO_FLUID_VOLUME",), False),
    ("surface_export_names_unique",
     "All published surface regions have unique export names",
     ("NAME.DUPLICATE_EXPORT",), False),
    ("volume_export_names_unique",
     "All published volume regions have unique export names",
     ("NAME.DUPLICATE_EXPORT",), False),
    ("valid_characters", "No invalid characters",
     ("NAME.INVALID", "NAME.EMPTY", "NAME.TOO_LONG", "NAME.LEADING_DIGIT"), False),
    ("no_forbidden_names", "No forbidden exporter-specific names",
     ("NAME.RESERVED",), False),
    ("no_empty_regions", "No empty regions", ("NAME.EMPTY_REGION",), False),
    ("no_missing_members", "No missing member entities", ("MEMBER.MISSING",), True),
    ("reviews_resolved", "No unresolved low-confidence mappings",
     ("SEMANTIC.UNRESOLVED_REVIEW",), False),
    ("no_overlap", "No overlapping exclusive boundary patches",
     ("PARTITION.OVERLAP",), False),
    ("no_unassigned_faces", "No unassigned required external boundary faces",
     ("PARTITION.UNASSIGNED_FACE", "PARTITION.UNREVIEWED_DEFAULT_WALL"), True),
    ("interfaces_two_sides", "All interfaces have two valid sides",
     ("INTERFACE.NO_SIDES", "INTERFACE.MISSING_SIDE", "INTERFACE.SAME_SIDE",
      "INTERFACE.EMPTY_SIDE", "INTERFACE.SHARED_FACE", "INTERFACE.SIDE_ROLE"),
     False),
    ("interface_parents", "Interface sides belong to the expected parent volumes",
     ("INTERFACE.WRONG_PARENT", "INTERFACE.PARENT_UNVERIFIED"), False),
    ("pairs_plausible", "Periodic and coupled pairs are geometrically plausible",
     ("INTERFACE.AREA_MISMATCH", "INTERFACE.DEGENERATE_PAIR",
      "INTERFACE.PLAUSIBILITY_UNVERIFIED", "INTERFACE.PAIR_CHECK_STALE"), False),
    ("thin_surfaces_interpreted",
     "Thin surfaces and baffles have an explicit downstream interpretation",
     ("THIN.NO_INTERPRETATION", "THIN.UNKNOWN_INTERPRETATION"), False),
)


#: Gates that ask whether the naming work is FINISHED, as opposed to whether
#: what exists is CORRECT. 12.16 is a publication gate list, so these are
#: exactly right at publish time and exactly wrong during authoring: a region
#: is created before its faces are added, and an interface is paired after its
#: sides are named. Blocking on them mid-edit would make the ordinary workflow
#: impossible -- SEM.SURFACE.CREATE could never succeed, because a region with
#: no members yet is "empty".
#:
#: Correctness gates (duplicate export names, invalid names, an overlapping
#: partition) are NOT in this set. Those are wrong the moment they happen and
#: stay blocking everywhere.
_COMPLETENESS_FINDINGS: frozenset[str] = frozenset(
    {
        "NAME.EMPTY_REGION",
        "INTERFACE.NO_SIDES",
        "INTERFACE.MISSING_SIDE",
        "INTERFACE.EMPTY_SIDE",
        "PARTITION.UNASSIGNED_FACE",
        "MEMBER.MISSING",
        "VOLUME.REQUIRED_MISSING",
        # 12.16 requires a baffle or thin wall to carry an EXPLICIT downstream
        # interpretation before publication. Declaring it is a step after
        # defining the surface, so blocking at authoring time would make
        # CFD.BAFFLE_DEFINE unable to complete its own creation. Note that
        # THIN.BAD_INTERPRETATION -- a declared value that is not a permitted
        # one -- is deliberately NOT relaxed: that is wrong, not unfinished.
        "THIN.NO_INTERPRETATION",
    }
)
# Deliberately NOT here: SEMANTIC.UNRESOLVED_REVIEW. An unresolved mapping is
# not unfinished work, it is a region whose identity the reconciler could not
# establish -- 12.15's "incorrect automatic mapping is more dangerous than
# asking". Downgrading it during authoring would let a command that invalidated
# a region report COMMITTED, which is the silent falsehood this whole subsystem
# exists to prevent.


def validate_publication(
    table: RegionTable,
    revision: SemanticId,
    *,
    required_external_faces: set[TopologicalEntityRef] | None = None,
    require_fluid_volume: bool = True,
    stage: str = "publication",
    frames=None,
) -> ValidationReport:
    """Run every 12.16 gate for one revision.

    Contract E.4: the Publication Service refuses unless this report is
    publishable.

    `required_external_faces` is the geometry adapter's face set. It carries
    two gates -- the unassigned-face gate and the missing-member gate -- and
    when it is absent both are skipped. That skip is not a pass: callers that
    could not read geometry must say so (`SEM.VALIDATE` warns;
    `PUB.PUBLISH_PACKAGE` refuses outright), because a partition check that
    examined nothing reads exactly like one that found nothing wrong.

    `stage` selects how completeness is treated. At "publication" every 12.16
    gate blocks, which is the contract. At "authoring" -- what the Facade runs
    after each command -- the completeness gates in `_COMPLETENESS_FINDINGS`
    are reported as warnings instead, because work in progress is not the same
    thing as work that is wrong. Nothing is hidden: the findings are still in
    the report, so a caller that cares can read them, and publication re-runs
    the same gates for real.

    `frames` (`cad.partdesign.member_frames`) says where the bodies of the
    two sides of a periodic pair stand; see `pair_checks.side_signatures`.
    """
    report = ValidationReport(revision=revision)
    report.findings.extend(check_export_names_unique(table, revision))
    report.findings.extend(check_export_names_valid(table, revision))
    report.findings.extend(check_no_empty_regions(table, revision))
    report.findings.extend(check_partition_no_overlap(table, revision))
    report.findings.extend(check_critical_regions_reviewed(table, revision))
    report.findings.extend(check_interfaces_have_two_sides(table, revision))
    report.findings.extend(check_interface_side_parents(table, revision))
    report.findings.extend(check_pairs_geometrically_plausible(table, revision, frames))
    report.findings.extend(check_thin_surfaces_interpreted(table, revision))
    report.findings.extend(check_default_wall_is_reviewed(table, revision))

    if stage != "authoring":
        report.findings.extend(check_pair_checks_current(table, revision, frames))

    if require_fluid_volume:
        report.findings.extend(check_required_volumes_named(table, revision))

    if required_external_faces:
        report.findings.extend(
            check_no_unassigned_external_faces(
                table, revision, required_external_faces=required_external_faces
            )
        )
        report.findings.extend(
            check_no_missing_members(
                table, revision, known_entities=required_external_faces
            )
        )

    if stage == "authoring":
        report.findings = [
            dataclasses.replace(finding, severity=Severity.WARNING)
            if (
                finding.severity is Severity.BLOCKING
                and finding.finding_id in _COMPLETENESS_FINDINGS
            )
            else finding
            for finding in report.findings
        ]

    return report
