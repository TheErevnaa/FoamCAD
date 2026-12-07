# SPDX-License-Identifier: LGPL-2.1-or-later
"""Runtime package manifest generation (Architecture Contract E).

Master Plan 17.1 defines the package layout; 17.3 defines the manifest fields.
This module owns the boundary where FoamCAD's internal model becomes an
immutable downstream artifact.

The rule this module exists to enforce is 12.18:

    Downstream products shall reference the semantic region ID together with
    the published revision ID, not a raw `FaceN` token.

`assert_no_topological_tokens` makes that mechanical. Master Plan 1 names the
failure mode directly -- publishing names that depend "on unstable raw face
numbers such as `Face17`" -- so a leak is a product bug, and the check runs on
every publication rather than living in a review checklist.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from ..semantic.foammesh_defaults import canonical_kind, relation_kind
from ..semantic.ids import SemanticId
from ..semantic.region import (
    RegionTable,
    SemanticRegion,
    SemanticRole,
)

SCHEMA_VERSION = "0.1.0"
PACKAGE_VERSION = "0.1.0"

#: Tokens that identify a subelement within one revision's shape. Legal inside
#: a RevisionMembership, never in a published manifest.
_TOPOLOGICAL_TOKEN = re.compile(r"\b(Face|Edge|Vertex|Wire|Shell|Solid)\d+\b")


class ManifestViolation(RuntimeError):
    """A manifest broke a Contract E invariant. Never caught internally --
    publishing a corrupt package is worse than failing loudly."""


def assert_no_topological_tokens(payload: Any, *, path: str = "$") -> None:
    """Walk a manifest and reject unstable topological tokens (12.18).

    Recurses through dicts, lists, and strings. Raises ManifestViolation with
    the JSON path of the offender so the leak is findable rather than merely
    reported.
    """
    if isinstance(payload, dict):
        for key, value in payload.items():
            assert_no_topological_tokens(key, path=f"{path}.{key}")
            assert_no_topological_tokens(value, path=f"{path}.{key}")
    elif isinstance(payload, (list, tuple)):
        for index, value in enumerate(payload):
            assert_no_topological_tokens(value, path=f"{path}[{index}]")
    elif isinstance(payload, str):
        match = _TOPOLOGICAL_TOKEN.search(payload)
        if match:
            raise ManifestViolation(
                f"topological token {match.group(0)!r} found at {path} in a published "
                f"manifest. Master Plan 12.18 requires downstream products to reference "
                f"the semantic region ID and publication ID, never a raw FaceN token. "
                f"Publish the region's sem_id instead."
            )


@dataclass
class SoftwareVersions:
    """17.3: FoamCAD, core (the embedded CAD core), OCCT, exporter, tessellator versions."""

    foamcad: str
    core: str
    occt: str
    exporter: str = "foamcad-step"
    tessellator: str = "foamcad-mesh"

    def to_dict(self) -> dict[str, str]:
        return {
            "foamcad": self.foamcad,
            "core": self.core,
            "occt": self.occt,
            "exporter": self.exporter,
            "tessellator": self.tessellator,
        }


@dataclass
class UnitsAndFrame:
    """17.3: units, coordinate system, handedness, transform conventions.

    Explicit because a silent unit mismatch is one of the few errors that
    produces a plausible-looking wrong answer all the way to a report.
    """

    length_unit: str = "mm"
    angle_unit: str = "deg"
    coordinate_system: str = "global"
    handedness: str = "right"
    up_axis: str = "Z"

    def to_dict(self) -> dict[str, str]:
        return {
            "length_unit": self.length_unit,
            "angle_unit": self.angle_unit,
            "coordinate_system": self.coordinate_system,
            "handedness": self.handedness,
            "up_axis": self.up_axis,
        }


@dataclass
class SurfaceEntry:
    """One published surface region in semantics/surfaces.json (17.3)."""

    sem_id: str
    display_name: str
    export_name: str
    role: str
    intent: str
    member_count: int
    area: float
    parent_volume: str | None
    mapping_confidence: float | None
    review_state: str
    is_critical: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "sem_id": self.sem_id,
            "display_name": self.display_name,
            "export_name": self.export_name,
            "role": self.role,
            "intent": self.intent,
            "member_count": self.member_count,
            "area": self.area,
            "parent_volume": self.parent_volume,
            "mapping_confidence": self.mapping_confidence,
            "review_state": self.review_state,
            "is_critical": self.is_critical,
        }


@dataclass
class VolumeEntry:
    """One published volume region in semantics/volumes.json (17.3).

    `volume` is the enclosed volume of the region's solids, in the manifest's
    length unit cubed -- the quantity a mesher reconciles its cell zones
    against. It is `None`, never 0.0, when the geometry was not available to
    measure: a zero is a *claim* about the model, and a claim of "this fluid
    domain has no volume" would be reconciled against a real mesh and reported
    as a total mismatch. `None` says the package did not measure it, which is
    the true statement.
    """

    sem_id: str
    display_name: str
    export_name: str
    classification: str
    intent: str
    volume: float | None
    body_count: int
    mesh_zone_intent: str | None
    review_state: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "sem_id": self.sem_id,
            "display_name": self.display_name,
            "export_name": self.export_name,
            "classification": self.classification,
            "intent": self.intent,
            "volume": self.volume,
            "body_count": self.body_count,
            "mesh_zone_intent": self.mesh_zone_intent,
            "review_state": self.review_state,
        }


@dataclass
class RuntimeManifest:
    """package-manifest.json (17.3).

    Built through `build_manifest`, which applies the Contract E gate. Do not
    construct and write one directly -- that bypasses the token check.
    """

    schema_version: str
    package_version: str
    project_id: str
    document_name: str
    revision_id: str
    parent_revision_id: str | None
    publication_id: str
    units: UnitsAndFrame
    software: SoftwareVersions
    surfaces: list[SurfaceEntry] = field(default_factory=list)
    volumes: list[VolumeEntry] = field(default_factory=list)
    interfaces: list[dict[str, Any]] = field(default_factory=list)
    parameters: dict[str, Any] = field(default_factory=dict)
    validation: dict[str, Any] = field(default_factory=dict)
    provenance: dict[str, Any] = field(default_factory=dict)
    content_hashes: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "package_version": self.package_version,
            "project_id": self.project_id,
            "document_name": self.document_name,
            "revision_id": self.revision_id,
            "parent_revision_id": self.parent_revision_id,
            "publication_id": self.publication_id,
            "units": self.units.to_dict(),
            "software": self.software.to_dict(),
            "semantics": {
                "surfaces": [s.to_dict() for s in self.surfaces],
                "volumes": [v.to_dict() for v in self.volumes],
                "interfaces": self.interfaces,
            },
            "parameters": self.parameters,
            "validation": self.validation,
            "provenance": self.provenance,
            "content_hashes": self.content_hashes,
        }

    def to_json(self, *, indent: int = 2) -> str:
        """Serialize deterministically.

        sort_keys is required by the 20.5 determinism target: repeated
        processing of the same revision must produce byte-identical manifests,
        which is only checkable if key order is stable.
        """
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True)

    def content_hash(self) -> str:
        """Stable hash of the semantic payload, for 17.3 content verification."""
        return hashlib.sha256(self.to_json(indent=None).encode("utf-8")).hexdigest()


def _region_volume(
    membership, body_volumes: Mapping[str, float] | None
) -> float | None:
    """Sum the measured volumes of the solids implementing a volume region.

    Was, until this was found to publish 0.0 for every volume region in the
    product's history: `sum(s.area for s in membership.signatures.values())`.
    A volume region's members are whole solids, not faces, so they carry no
    face signature at all -- the sum was over an empty dict, and a 240000 mm^3
    box published `"volume": 0`. The value was not merely inaccurate; it was
    computed from a quantity of the wrong dimension.

    Each solid is counted once, by member reference, so a region that lists the
    same body twice does not double it.
    """
    if not body_volumes:
        return None

    total = 0.0
    seen: set[str] = set()
    for ref in membership.members:
        key = str(ref)
        if key in seen:
            continue
        seen.add(key)
        measured = body_volumes.get(key)
        if measured is None:
            measured = body_volumes.get(ref.object_name)
        if measured is None:
            # One unmeasured body makes the sum a partial volume, and a
            # partial volume reconciled against a full mesh reads as a
            # mismatch in the mesh. Say "not measured" instead.
            return None
        total += float(measured)
    return round(total, 9) if seen else None


def _interface_entry(region) -> dict[str, Any]:
    """One pair in semantics.interfaces (hand-off spec part 1, F3; the shape of its `pairs` example).

    `kind` is FoamCAD's intent (a legacy kind written as the kind it meant); `relationKind` is FoamMesh's
    word for it, so neither side translates. Lengths are model units (mm, as `units` says).
    """
    pair = region.pair
    return {
        "id": str(region.sem_id),
        "name": region.export_name,
        "kind": canonical_kind(pair.kind),
        "relationKind": relation_kind(pair.kind),
        "sideA": str(pair.side_a),
        "sideB": str(pair.side_b),
        "regionA": str(pair.parent_a) if pair.parent_a else None,
        "regionB": str(pair.parent_b) if pair.parent_b else None,
        "zone": str(pair.zone) if pair.zone else None,
        "transform": pair.transform,
        "matchTolerance": pair.match_tolerance,
        "check": pair.check,
        "sectorCount": pair.sector_count,
    }


def build_manifest(
    *,
    table: RegionTable,
    revision: SemanticId,
    publication: SemanticId,
    project_id: str,
    document_name: str,
    software: SoftwareVersions,
    parent_revision: SemanticId | None = None,
    units: UnitsAndFrame | None = None,
    validation: dict[str, Any] | None = None,
    provenance: dict[str, Any] | None = None,
    body_volumes: Mapping[str, float] | None = None,
) -> RuntimeManifest:
    """Build a runtime manifest from the region table for one revision.

    Only regions whose publish intent is a publish state are included (16.4),
    so construction geometry, caps, and Boolean tools cannot reach the mesher by
    accident.

    The Contract E token gate runs before returning: a manifest that would leak
    a FaceN never gets as far as a caller.

    `body_volumes` supplies the measured volume of each solid a volume region
    is made of, keyed by `str(TopologicalEntityRef)` or by the bare
    `object_name`. This module stays pure Python -- it may not import FoamApp
    (Contract 7) -- so the measurement is taken by the adapter that owns a
    kernel (`foamcad/publish/handlers.py`) and passed in. A volume region whose
    solids are not all in the mapping publishes `volume: null`; see
    `VolumeEntry` for why that is not 0.0.
    """
    surfaces: list[SurfaceEntry] = []
    volumes: list[VolumeEntry] = []
    interfaces: list[dict[str, Any]] = []

    for region in sorted(
        table.published_regions(revision), key=lambda r: r.export_name
    ):
        membership = table.membership(region.sem_id, revision)

        if region.sem_id.kind.value == "surfreg":
            parent = membership.signatures.values()
            parent_volume = next(
                (str(s.parent_volume) for s in parent if s.parent_volume), None
            )
            surfaces.append(
                SurfaceEntry(
                    sem_id=str(region.sem_id),
                    display_name=region.display_name,
                    export_name=region.export_name,
                    role=region.role.value,
                    intent=region.intent.value,
                    member_count=membership.member_count,
                    area=round(membership.total_area(), 9),
                    parent_volume=parent_volume,
                    mapping_confidence=None,
                    review_state=region.review_state.value,
                    is_critical=region.is_critical,
                )
            )
        elif region.sem_id.kind.value == "volreg":
            volumes.append(
                VolumeEntry(
                    sem_id=str(region.sem_id),
                    display_name=region.display_name,
                    export_name=region.export_name,
                    classification=region.role.value,
                    intent=region.intent.value,
                    volume=_region_volume(membership, body_volumes),
                    body_count=membership.member_count,
                    mesh_zone_intent=None,
                    review_state=region.review_state.value,
                )
            )
        elif region.sem_id.kind.value == "interface" and region.pair is not None:
            interfaces.append(_interface_entry(region))

    manifest = RuntimeManifest(
        schema_version=SCHEMA_VERSION,
        package_version=PACKAGE_VERSION,
        project_id=project_id,
        document_name=document_name,
        revision_id=str(revision),
        parent_revision_id=str(parent_revision) if parent_revision else None,
        publication_id=str(publication),
        units=units or UnitsAndFrame(),
        software=software,
        surfaces=surfaces,
        volumes=volumes,
        interfaces=interfaces,
        validation=validation or {},
        provenance=provenance or {},
    )

    payload = manifest.to_dict()
    assert_no_topological_tokens(payload)
    manifest.content_hashes["semantics"] = manifest.content_hash()
    return manifest
