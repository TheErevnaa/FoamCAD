# SPDX-License-Identifier: LGPL-2.1-or-later
"""Complete read-model side of the FoamCAD Facade (Master Plan §15.9).

§15.9 requires clients to obtain product state without traversing arbitrary
FoamCAD internals. This module is the adapter boundary: it reads the document,
revision graph, semantic table, capability registry, operation journal, and
optional downstream services, and returns versioned plain data. GUI widgets,
command-line tools, workers, and agents therefore consume the same vocabulary
instead of each inventing one.

Ten models, one per §15.9 bullet (publication and job status share a bullet
and are separate models -- they have different lifetimes, different providers,
and a client usually wants exactly one of them):

    1  document_inventory            5  dependencies_and_stale_state   9  publication_status
    2  geometry_properties           6  validation                    10  job_status
    3  current_selection             7  capability_discovery
    4  semantic_regions              8  revision_comparison

Four rules hold for every one of them, and the tests enforce all four:

**Pure.** Nothing here mutates the document, the region table, the graph, or
the journal. `RegionTable.membership()` is *not* used anywhere in this module
despite being the obvious accessor, because it creates a membership as a side
effect of being asked -- a read model that quietly populates the table it reads
would make §15.9's "read models" a naming convention.

**Detached.** Every returned structure is plain data built here, never a live
object. A caller cannot reach product state through a query result.

**Deterministic.** Every collection is sorted by a stable key, every float is
rounded, and no wall-clock time appears. §20.5 targets byte-identical output
for repeated processing of one revision; a read model that shuffled its rows
would defeat that before the manifest ever got a chance to.

**Versioned.** Each payload carries its own `model_version` (see
`MODEL_VERSIONS`). Downstream and agent code ships on its own schedule and
needs to know what shape it is holding.

This module imports no FoamCAD and no GUI package: it reads the narrow
attributes of whatever objects the application handed it, which keeps the
Worker profile (§19.5) clean and keeps the whole read side unit-testable in a
bare interpreter.
"""

from __future__ import annotations

import threading
import time
from collections import Counter
from copy import deepcopy
from dataclasses import is_dataclass
from enum import Enum
from typing import Any, Iterable, Mapping

from ..capability.modes import ModePolicy, default_policy
from ..capability.registry import CapabilityRegistry, ReleaseClass
from ..facade.dispatch import member_frames, top_level_objects
from ..facade.result_names import hidden_base
from ..observer.dependency import CHAIN, Artifact, DependencyState
from ..revision.model import ArtifactStatus, RevisionGraph, RevisionStatus
from ..semantic.ids import SemanticId
from ..semantic.region import RegionTable
from ..semantic.validate import Severity, validate_publication
from .envelope import Provenance, QueryError, Refused, RefusalReason

#: Per-model schema versions (§15.9). Bump one when a payload's *shape*
#: changes; adding a field is a bump, renaming or removing one is a bump and a
#: note in the release record. Kept in one table so a client can fetch every
#: version it depends on with a single `catalog()` call rather than issuing
#: ten queries to find out.
MODEL_VERSIONS: dict[str, int] = {
    "document_inventory": 1,
    "geometry_properties": 1,
    "current_selection": 1,
    "semantic_regions": 1,
    "dependencies_and_stale_state": 1,
    "validation": 1,
    "capability_discovery": 1,
    "revision_comparison": 1,
    "publication_status": 1,
    "job_status": 1,
}

#: Version of `ReadModels.catalog()`, which is not one of the ten: it is how
#: a client discovers them, and it evolves on its own schedule.
CATALOG_VERSION = 1

#: External services a runtime may inject. Four models cannot be answered from
#: the document alone: the current selection lives in the GUI layer (which
#: Contract 7 forbids this package to import), and publications
#: and job state belong to services that may not exist in a given
#: profile. Injection rather than import is what keeps App/ loadable alone.
PROVIDER_NAMES = frozenset({"selection", "publications", "jobs"})

#: Decimal places for lengths, areas, and volumes. Enough to distinguish real
#: geometry, few enough that the last bits of an OCCT computation do not make
#: two runs of the same model differ (§20.5 determinism).
_PRECISION = 9

#: Depth cap for `_plain`. Provider payloads are foreign data; a cycle in one
#: must not become an unbounded recursion inside a read model.
_MAX_DEPTH = 12


def _round(value: Any) -> Any:
    """Round a float for a payload, passing anything else through."""
    if isinstance(value, float):
        return round(value, _PRECISION)
    return value


def _plain(value: Any, depth: int = 0) -> Any:
    """Reduce anything to JSON-safe plain data.

    Used at the boundary with injected providers, whose payloads are foreign:
    a provider may hand back dataclasses, enums, tuples, or FoamCAD vectors,
    and a read model that passed those through would produce a payload that
    serialises on the developer's machine and fails on the consumer's.

    `SemanticId` is stringified rather than expanded even though it is a
    dataclass. §12.2 makes the wire format (`surfreg_01J2...`) the identity;
    `{"kind": "surfreg", "ulid": "01J2..."}` is the same information in a form
    nothing downstream can parse.
    """
    if depth > _MAX_DEPTH:
        return str(value)
    if isinstance(value, SemanticId):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, bool) or value is None or isinstance(value, (int, str)):
        return value
    if isinstance(value, float):
        return _round(value)
    if is_dataclass(value) and not isinstance(value, type):
        to_dict = getattr(value, "to_dict", None)
        if callable(to_dict):
            return _plain(to_dict(), depth + 1)
        return {
            name: _plain(getattr(value, name), depth + 1)
            for name in sorted(getattr(value, "__dataclass_fields__", {}))
        }
    if isinstance(value, Mapping):
        return {
            str(k): _plain(v, depth + 1)
            for k, v in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (set, frozenset)):
        return sorted(_plain(v, depth + 1) for v in value)
    if isinstance(value, (list, tuple)):
        return [_plain(v, depth + 1) for v in value]
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            return _plain(to_dict(), depth + 1)
        except Exception:  # noqa: BLE001 - a provider's to_dict is not ours to trust
            return str(value)
    return str(value)


def _object_metadata(obj: Any) -> dict:
    """`cad.part_properties.object_metadata`, or {} when it cannot be read (BUG-2476)."""
    try:
        from ..cad.part_properties import object_metadata  # noqa: PLC0415

        return object_metadata(obj)
    except Exception:  # noqa: BLE001 - the inventory never fails on metadata it cannot read
        return {}


def _shape(obj: Any) -> Any | None:
    """An object's shape, or None when there is nothing readable there.

    Three ways a FoamCAD object has no usable shape -- the attribute is absent
    (a spreadsheet, a group), the shape is null (an unrecomputed feature), or
    the shape is empty. All three mean "do not measure this", and collapsing
    them here keeps that judgement in one place.
    """
    shape = getattr(obj, "Shape", None)
    if shape is None:
        return None
    try:
        if shape.isNull():
            return None
    except Exception:  # noqa: BLE001 - a stub or a foreign object
        return None
    return shape


def _in_model_frame(obj: Any, shape: Any) -> Any:
    """*shape* where the model shows it. A feature inside a Body or Part (a Hole, a Pad, a sketch) holds its shape in
    that container's own frame, so the inventory reported a Hole's box at 0..40 for a body sitting at y 95..135
    (BUG-3939); the container's global placement puts it back."""
    parent = getattr(obj, "getParentGeoFeatureGroup", lambda: None)()
    if shape is None or parent is None:
        return shape
    try:
        moved = shape.copy()
        moved.Placement = parent.getGlobalPlacement().multiply(shape.Placement)
    except Exception:  # noqa: BLE001 - a stub or a foreign object: as read
        return shape
    return moved
def _own_shape(obj: Any) -> Any | None:
    """`_shape`, except that a tree folder (App::DocumentObjectGroup, an IFC storey) has none of its own.

    BUG-3711: FoamCAD hands a folder a Shape that is the compound of its members, so the inventory listed an
    imported IFC storey as a second top-level solid with its element's volume and a naive total doubled.
    """
    if getattr(obj, "isDerivedFrom", lambda *_: False)("App::DocumentObjectGroup"):
        return None
    return _shape(obj)


def _bounded_box(box: Any) -> dict | None:
    """A bounding box as plain numbers, or None if it is not one."""
    try:
        values = [
            float(box.XMin), float(box.YMin), float(box.ZMin),
            float(box.XMax), float(box.YMax), float(box.ZMax),
        ]
    except Exception:  # noqa: BLE001
        return None
    if any(v != v for v in values):  # NaN: an unrecomputed or degenerate shape
        return None
    names = ("x_min", "y_min", "z_min", "x_max", "y_max", "z_max")
    payload = {name: _round(value) for name, value in zip(names, values)}
    payload["x_length"] = _round(values[3] - values[0])
    payload["y_length"] = _round(values[4] - values[1])
    payload["z_length"] = _round(values[5] - values[2])
    return payload


def _vector(value: Any) -> list | None:
    """A 3-vector as `[x, y, z]`, whether it arrived as a Vector or a tuple."""
    if value is None:
        return None
    for attrs in (("x", "y", "z"), ("X", "Y", "Z")):
        if all(hasattr(value, a) for a in attrs):
            return [_round(float(getattr(value, a))) for a in attrs]
    try:
        return [_round(float(v)) for v in tuple(value)[:3]]
    except Exception:  # noqa: BLE001
        return None


def _provider_value(provider: Any, method: str) -> Any:
    """Call an injected provider as forgivingly as is safe.

    A provider may reasonably be an object with a named method, a zero-argument
    callable, or already-materialised data -- a test fixture is usually the
    third. Accepting all three costs eight lines here and saves every caller
    from writing an adapter; refusing to guess any further is what keeps it
    honest, so anything else raises rather than being silently read as empty.
    """
    if provider is None:
        return None
    bound = getattr(provider, method, None)
    if callable(bound):
        return bound()
    if callable(provider):
        return provider()
    if isinstance(provider, (list, tuple, dict, Mapping)):
        return provider
    raise QueryError(
        f"provider for {method!r} is a {type(provider).__name__}; expected an "
        f"object with a .{method}() method, a callable, or plain data"
    )


def _ref_parts(reference: str) -> tuple[str, str, str]:
    """Split `doc#Object.SubElement` into its three parts.

    The document prefix and the subelement are both optional, so `Block`,
    `Block.Face3`, and `fc#Block.Face3` all parse. This is the format the
    region table stores (`TopologicalEntityRef.__str__`) and the format a GUI
    selection arrives in, which is why one parser serves both.
    """
    text = str(reference).strip()
    document = ""
    if "#" in text:
        document, _, text = text.partition("#")
    obj, _, subelement = text.partition(".")
    return document, obj, subelement


def _edge_or_vertex_row(shape: Any, subelement: str) -> dict | None:
    """BUG-4107: ``EdgeN`` / ``VertexN`` of *shape* measured (curve type and length, or the point); None for any
    other subelement or an index outside the shape."""
    for prefix, attribute in (("Edge", "Edges"), ("Vertex", "Vertexes")):
        if subelement.startswith(prefix) and subelement[len(prefix):].isdigit():
            items = list(getattr(shape, attribute, None) or ())
            index = int(subelement[len(prefix):])
            if not 1 <= index <= len(items):
                return None
            item = items[index - 1]
            if prefix == "Vertex":
                return {"reference": subelement, "point_mm": [float(getattr(item, axis, 0.0)) for axis in "XYZ"]}
            return {"reference": subelement, "curve_type": type(getattr(item, "Curve", None)).__name__,
                    "length_mm": float(getattr(item, "Length", 0.0))}
    return None


class ReadModels:
    """Every §15.9 read model, over one document's product state.

    Constructed with the same collaborators the Facade holds, and deliberately
    *not* with the Facade itself. A read model that could reach `execute` would
    be one refactor away from a query with a side effect; taking the pieces
    read-only makes that impossible to write by accident.

    Every collaborator except the capability registry is optional. A Worker
    build answering capability questions has no document; an early GUI has a
    document and no publications. Absence is a normal state and is reported as
    a refusal by the dispatcher, never as a crash or an empty answer that looks
    like a real one.
    """

    def __init__(
        self,
        document: Any = None,
        graph: RevisionGraph | None = None,
        regions: RegionTable | None = None,
        capabilities: CapabilityRegistry | None = None,
        journal: Any = None,
        providers: Mapping[str, Any] | None = None,
        *,
        policy: ModePolicy | None = None,
        bound_operations: Iterable[str] | None = None,
        measurements: Any = None,
        deferred_validity: list | None = None,
    ):
        self._document = document
        # BUG-4083: when a list, the inventory leaves `is_valid_shape` to the caller: each (row name, shape) it did
        # not check is appended, and `check_deferred_validity` fills the rows in on the caller's own thread.
        self._deferred_validity = deferred_validity
        # BUG-2653: shape measurements taken elsewhere (the GUI's worker lane), asked by `measured(shape)`; None, or
        # a None answer, measures here as before. Not a provider: it changes when an answer is ready, never what it is.
        self._measurements = measurements
        self._graph = graph
        self._regions = regions if regions is not None else RegionTable()
        self._capabilities = capabilities
        self._journal = journal
        providers = dict(providers or {})
        unknown = sorted(set(providers) - PROVIDER_NAMES)
        if unknown:
            raise QueryError(
                f"unknown query provider(s) {unknown}; known providers are "
                f"{sorted(PROVIDER_NAMES)}"
            )
        self._providers = providers
        self._policy = policy or default_policy()
        self._bound = frozenset(bound_operations or ())

    # -- bindings --------------------------------------------------------

    @property
    def document(self) -> Any:
        return self._document

    @property
    def has_document(self) -> bool:
        return self._document is not None

    def has_provider(self, name: str) -> bool:
        return self._providers.get(name) is not None

    @property
    def revision(self) -> SemanticId | None:
        """The head revision, or None when no graph is bound."""
        return self._graph.head if self._graph is not None else None

    # -- internals -------------------------------------------------------

    def _provenance(self, revision: SemanticId | None = None) -> Provenance:
        """Document and revision identity for one answer (§15.9, §16.2)."""
        head = self.revision
        target = revision or head
        parent = None
        if self._graph is not None and target is not None and target in self._graph:
            parent = self._graph.get(target).parent
        return Provenance(
            document=getattr(self._document, "Name", "") or "",
            revision=str(target) if target else "",
            parent_revision=str(parent) if parent else None,
            head_revision=str(head) if head else "",
            is_head=bool(target is not None and target == head),
        )

    def _envelope(self, model: str, payload: dict, revision: SemanticId | None = None) -> dict:
        """Wrap a payload with its schema version and provenance.

        The version goes *inside* the payload as well as on the result
        envelope. A client that persists an answer keeps the payload and drops
        the frame more often than not, and a persisted payload whose version
        lived only in the frame is a payload nobody can migrate.
        """
        try:
            version = MODEL_VERSIONS[model]
        except KeyError:  # pragma: no cover - a typo in a new model
            raise QueryError(
                f"read model {model!r} has no entry in MODEL_VERSIONS; §15.9 "
                f"read models must be versioned"
            ) from None
        return {
            "model": model,
            "model_version": version,
            "provenance": self._provenance(revision).to_dict(),
            **payload,
        }

    def _require_revision(self, revision: SemanticId | None) -> SemanticId:
        """Resolve a requested revision against the graph, or refuse."""
        if self._graph is None:
            raise Refused(
                RefusalReason.NO_DOCUMENT,
                "no revision graph is bound to this query facade",
                remedy="construct the query facade from a Facade that has a graph",
            )
        if revision is None:
            return self._graph.head
        if revision not in self._graph:
            raise Refused(
                RefusalReason.NOT_FOUND,
                f"revision {revision} is not in this document's revision graph",
                remedy="list revisions with QUERY.PUBLICATION_STATUS or use the head",
            )
        return revision

    def _regions_at(self, revision: SemanticId) -> list:
        """Regions with a membership in `revision`, newest identity order.

        Reads `memberships` directly rather than calling
        `RegionTable.membership()`, which would *create* the row it was asked
        about. In a read model that is not a shortcut, it is a mutation.
        """
        out = []
        for (sem_id, rev) in sorted(self._regions.memberships, key=lambda k: (str(k[0]), str(k[1]))):
            if rev == revision and sem_id in self._regions.regions:
                out.append(self._regions.regions[sem_id])
        return out

    def _membership(self, sem_id: SemanticId, revision: SemanticId):
        """The stored membership, or None. Never creates one."""
        return self._regions.memberships.get((sem_id, revision))

    def _regions_by_reference(self, revision: SemanticId) -> dict[str, list[str]]:
        """`{"Block.Face1": [sem_id, ...]}` for one revision.

        Built once per model rather than per row: `regions_containing` is a
        full scan of the membership table, and a document inventory that called
        it for every object would be quadratic in a model FC5 imports by the
        thousand.
        """
        index: dict[str, list[str]] = {}
        for (sem_id, rev), membership in self._regions.memberships.items():
            if rev != revision or sem_id not in self._regions.regions:
                continue
            for ref in membership.members:
                # Indexed under every form the same member can be named. A
                # membership stores `fcq#Result.Face1`; a selection arrives as
                # `Result.Face1`; a client asking about the object says
                # `Result`. All three mean "does a region claim this", and an
                # index keyed on only one of them answers "no" to the other two
                # -- which is how a face silently loses its name in a panel.
                keys = {str(ref), ref.object_name}
                if ref.subelement:
                    keys.add(f"{ref.object_name}.{ref.subelement}")
                for key in keys:
                    index.setdefault(key, []).append(str(sem_id))
        return {key: sorted(set(values)) for key, values in index.items()}

    def _objects(self) -> list:
        if self._document is None:
            raise Refused(
                RefusalReason.NO_DOCUMENT,
                "no document is bound to this query facade",
                remedy="open a document, or bind one with Facade(document=...)",
            )
        from ..cad.camera_ops import STORE_OBJECT  # noqa: PLC0415
        from ..cad.material_names import STORE_OBJECT as MATERIAL_STORE  # noqa: PLC0415
        from ..revision.persistence import UNDO_RECORD_OBJECT  # noqa: PLC0415

        # The undo record (region names), the camera store (BUG-3070) and the domain-fluid store (PLAN-034 R4b)
        # are bookkeeping, not model content.
        return [
            obj for obj in getattr(self._document, "Objects", []) or []
            if getattr(obj, "Name", None) not in (UNDO_RECORD_OBJECT, STORE_OBJECT, MATERIAL_STORE)
        ]

    def _find_object(self, name: str):
        for obj in self._objects():
            if getattr(obj, "Name", None) == name or getattr(obj, "Label", None) == name:
                return obj
        return None

    def _provider(self, name: str, method: str) -> Any:
        provider = self._providers.get(name)
        if provider is None:
            raise Refused(
                RefusalReason.NO_PROVIDER,
                f"no {name!r} provider is bound to this query facade",
                remedy=(
                    f"construct the query facade with providers={{{name!r}: ...}}; "
                    f"the {name} service is outside the App layer"
                ),
            )
        return _provider_value(provider, method)

    # -- 0. catalog ------------------------------------------------------

    def catalog(self) -> dict:
        """What this facade can answer, and what each answer needs (§15.6).

        Not one of the eleven; it is how a client discovers the ten. §15.6's
        rule is that availability is discovered rather than hardcoded, and a
        read side that made its own model list a thing clients must know in
        advance would break that rule on its first line.
        """
        models = [
            {"model": name, "model_version": MODEL_VERSIONS[name]}
            for name in sorted(MODEL_VERSIONS)
        ]
        return {
            "model": "catalog",
            "model_version": CATALOG_VERSION,
            "envelope": {
                "document_bound": self.has_document,
                "graph_bound": self._graph is not None,
                "capabilities_bound": self._capabilities is not None,
                "journal_bound": self._journal is not None,
            },
            "models": models,
            "providers": {
                name: self.has_provider(name) for name in sorted(PROVIDER_NAMES)
            },
            "provenance": self._provenance().to_dict(),
        }

    # -- 1. document inventory -------------------------------------------

    def document_inventory(self) -> dict:
        """§15.9(1): everything in the document, as product state.

        The model a tree widget renders and an agent reads before proposing
        anything. Two facts here are not available by walking `doc.Objects`
        naively, and both matter:

        `is_top_level` distinguishes an object that is still itself from one
        that is a Boolean's consumed operand (see `top_level_objects`). A
        client that measured every object would double-count a cut model's
        volume and offer the user the enclosure it already subtracted.

        `regions` links geometry to the semantic layer, which is the whole
        point of §12.18: the client should never have to join those two tables
        itself, because the join it writes is the one that goes stale.
        """
        objects = self._objects()
        revision = self._require_revision(None)
        by_reference = self._regions_by_reference(revision)

        top_level = {getattr(o, "Name", "") for o in top_level_objects(self._document)}
        consumed_by: dict[str, list[str]] = {}
        for obj in objects:
            for dependency in getattr(obj, "OutList", ()) or ():
                consumed_by.setdefault(getattr(dependency, "Name", ""), []).append(
                    getattr(obj, "Name", "")
                )

        rows = []
        self._unmeasured = []  # BUG-4131: (row, shape) measured after the loop, or by the caller's thread
        for obj in objects:
            name = getattr(obj, "Name", "")
            state = list(getattr(obj, "State", []) or [])
            shape = _own_shape(obj)
            row = {
                "name": name,
                "label": getattr(obj, "Label", ""),
                "type_id": getattr(obj, "TypeId", ""),
                "is_top_level": name in top_level,
                "state": sorted(state),
                "is_valid": "Invalid" not in state and "Error" not in state,
                "is_touched": "Touched" in state,
                "depends_on": sorted(
                    getattr(d, "Name", "") for d in (getattr(obj, "OutList", ()) or ())
                ),
                "used_by": sorted(consumed_by.get(name, ())),
                "regions": by_reference.get(name, []),
                "has_shape": shape is not None,
            }
            self._summary_row = row  # BUG-4083, BUG-4131: the row a deferred measurement fills in
            try:
                framed = _in_model_frame(obj, shape)
                carry_commit_validity(obj, shape, framed)  # BUG-4288
                row.update(self._shape_summary(framed))
            finally:
                self._summary_row = None
            metadata = _object_metadata(obj)
            if metadata:  # BUG-2476: description, comment and custom properties read back
                row["metadata"] = metadata
            rows.append(row)

        rows.sort(key=lambda item: item["name"])
        by_type = Counter(row["type_id"] for row in rows)

        payload = {
            "document": {
                "name": getattr(self._document, "Name", ""),
                "label": getattr(self._document, "Label", ""),
                "file_name": getattr(self._document, "FileName", "") or "",
                "transient": not bool(getattr(self._document, "FileName", "")),
            },
            "objects": rows,
            "top_level": sorted(n for n in top_level if n),
            "counts": _inventory_counts(rows),
            "by_type": dict(sorted(by_type.items())),
        }
        unmeasured = [(row["name"], shape) for row, shape in self._unmeasured]
        self._unmeasured = []
        if self._deferred_validity is not None:  # BUG-4131: the caller measures them on its own thread
            self._deferred_validity.extend(unmeasured)
        else:
            measure_rows(payload, unmeasured, self._document)
        return self._envelope("document_inventory", payload, revision)

    @staticmethod
    def _volume(shape: Any) -> float:
        """The volume a client is shown: adaptive on freeform faces (BUG-2270), the plain read otherwise.

        BUG-1860: a shape with solids that is not itself a Solid (a compound with a loose face) reports the sum
        over its solids; its own Volume carries a spurious term per loose face. No solids: as before.
        """
        solids = list(getattr(shape, "Solids", None) or ())
        parts = solids if solids and getattr(shape, "ShapeType", "Solid") != "Solid" else [shape]
        try:
            from ..cad.volume import reported_volume  # noqa: PLC0415
        except Exception:  # noqa: BLE001 - no CAD runtime (plain CPython read-model tests)
            return sum(float(part.Volume) for part in parts)
        return sum(reported_volume(part) for part in parts)

    @staticmethod
    def _center_of_mass(shape: Any) -> list | None:
        """BUG-2327: a Part::Cut or Part::Fuse result is a Compound, which has no CenterOfMass; weight the
        solids' centres by their volume, as CAD.MEASURE does."""
        centre = getattr(shape, "CenterOfMass", None)
        if centre is not None:
            return _vector(centre)
        try:
            from ..cad.volume import solid_mass_properties  # noqa: PLC0415
            props = solid_mass_properties(shape)
        except Exception:  # noqa: BLE001 - no CAD runtime, or a shape the integration refuses
            return None
        total = sum(v for v, _c, _m in props)
        if total <= 0:
            return None
        return [_round(sum(getattr(c, a) * v for v, c, _m in props) / total) for a in "xyz"]

    def _measured(self, shape: Any, key: str) -> Any:
        """BUG-2653: the `measurements` answer for `shape` (its "summary" or "faces"), or None to measure here."""
        if shape is None or self._measurements is None:
            return None
        try:
            found = self._measurements.measured(shape)
        except Exception:  # noqa: BLE001 - a measurement that cannot be looked up is taken here
            return None
        if not isinstance(found, Mapping) or key not in found:
            return None
        return deepcopy(found[key])

    def _measured_mass(self, shape: Any, density: float) -> Any:
        """BUG-2658: the `measurements` answer for `shape`'s mass properties at `density` (kg/m3), or None."""
        asker = getattr(self._measurements, "measured_mass", None)
        if shape is None or asker is None:
            return None
        try:
            found = asker(shape, density)
        except Exception:  # noqa: BLE001 - a measurement that cannot be looked up is taken here
            return None
        return deepcopy(found) if isinstance(found, Mapping) else None

    def _shape_summary(self, shape: Any) -> dict:
        """`shape_summary` of `shape`, or the same record measured off the GUI thread (BUG-2653).

        An inventory row (`_summary_row`) is measured after every row is built, by `measure_rows` (BUG-4131): on
        a thread pool, or with `deferred_validity` by the caller on its own thread (BUG-4083)."""
        row = getattr(self, "_summary_row", None)
        measured = self._measured(shape, "summary")
        if measured is not None:
            return measured
        if row is not None and shape is not None:
            self._unmeasured.append((row, shape))
            return shape_summary(None)
        return shape_summary(shape, self._document)

    def _target_summary(self, shape: Any) -> dict:
        """The geometry model's `shape` record; with `deferred_validity` (a live session, BUG-4131) the caller measures
        it on its own thread, BRepCheck included: this is the on-request check the inventory names."""
        if shape is not None and self._deferred_validity is not None and self._measured(shape, "summary") is None:
            self._deferred_validity.append((None, shape))
            return shape_summary(None)
        return self._shape_summary(shape)

    # -- 2. geometry properties ------------------------------------------

    def geometry_properties(self, target: str, density: Any = None, *, mass: Any = None,
                            section_plane: Any = None, section_offset: Any = None) -> dict:
        """§15.9(2): measured properties of one object or subelement.

        FT-16: `mass` (kg, "2.5 kg" or a Quantity) overrides density and material, and
        `section_plane` (XY/XZ/YZ, 'Obj.FaceN' or a normal) with `section_offset` (mm) adds
        a `section` block: the cross-section's area, perimeter, centroid and second moments.

        `density` (kg/m3 as a number, or text such as "7.85 g/cm3"; else the
        object's real ShapeMaterial) adds `mass_properties` -- mass, inertia and
        principal moments, computed as CAD.MEASURE does (L5-012). It is None
        when no density is known or the object has no solid.

        `target` is `Object`, `Object.FaceN`, or `doc#Object.FaceN` -- the same
        reference format the region table stores, so a client can hand back a
        member it read from `semantic_regions` without reformatting it.

        Faces are reported through the same adapter the reconciler uses
        (`direct.handlers.all_face_info`) rather than a second reading of
        OCCT. A read model whose idea of a face's area differed from the
        reconciler's would produce a UI that disagrees with the evidence in the
        journal, and the UI is what a reviewer believes.
        """
        if not target or not str(target).strip():
            raise Refused(
                RefusalReason.BAD_REQUEST,
                "geometry_properties needs a target, e.g. 'Block' or 'Block.Face3'",
                remedy="pass target='<Object>' or '<Object>.<SubElement>'",
            )

        _, object_name, subelement = _ref_parts(target)
        obj = self._find_object(object_name)
        if obj is None:
            available = sorted(getattr(o, "Name", "") for o in self._objects())
            raise Refused(
                RefusalReason.NOT_FOUND,
                f"no object named {object_name!r} in document "
                f"{getattr(self._document, 'Name', '')!r}",
                remedy=f"one of: {', '.join(available) if available else '(document is empty)'}",
            )

        revision = self._require_revision(None)
        by_reference = self._regions_by_reference(revision)
        shape = _shape(obj)

        payload = {
            "target": str(target),
            "object": {
                "name": getattr(obj, "Name", ""),
                "label": getattr(obj, "Label", ""),
                "type_id": getattr(obj, "TypeId", ""),
                "placement": self._placement(obj),
                "state": sorted(getattr(obj, "State", []) or []),
            },
            "subelement": subelement,
            "shape": self._target_summary(shape),
            "regions": by_reference.get(
                f"{getattr(obj, 'Name', '')}.{subelement}" if subelement
                else getattr(obj, "Name", ""),
                [],
            ),
        }
        note = hidden_base(obj)
        if note is not None:  # BUG-4302: the Name still reads the base; say so and name the body the user sees
            payload["hidden_base"] = note

        point = _edge_or_vertex_row(shape, subelement)
        later = (not subelement and shape is not None and self._deferred_validity is not None
                 and self._measured(shape, "faces") is None)
        if later:  # BUG-4131: the whole object's face rows (6.9 s on a 662-face pavilion shell) on the caller's thread
            self._deferred_validity.append((FACE_ROWS, shape))
        faces = [] if later else self._face_rows(shape)
        if point is not None:
            # BUG-4107: an edge or vertex pick (the Inspect dock follows the selection) was refused as not_found
            # and echoed as a warning on every pick; it is measured: the edge or vertex, with the whole body.
            payload["edge" if subelement.startswith("Edge") else "vertex"] = point
            payload["faces"] = faces
        elif subelement:
            match = next((f for f in faces if f["reference"] == subelement), None)
            if match is None:
                raise Refused(
                    RefusalReason.NOT_FOUND,
                    f"{object_name} has no subelement {subelement!r} with readable "
                    f"geometry ({len(faces)} face(s) available)",
                    remedy="use a FaceN, EdgeN or VertexN reference within the object's counts",
                )
            payload["face"] = match
            payload["faces"] = [match]
        else:
            payload["faces"] = faces
        payload["surface_types"] = dict(
            sorted(Counter(f["surface_type"] for f in faces).items())
        )
        payload["mass_properties"] = self._mass_properties(obj, shape, density, mass)
        if section_plane is not None:
            payload["section"] = self._section(obj, shape, section_plane, section_offset)
        return self._envelope("geometry_properties", payload, revision)

    def _section(self, obj: Any, shape: Any, plane: Any, offset: Any) -> dict:
        from ..cad.measure_ext import MeasureExtError, section_properties  # noqa: PLC0415
        from ..cad.units import to_mm  # noqa: PLC0415

        def face(ref: str):
            _, name, sub = _ref_parts(ref)
            owner = self._find_object(name)
            if owner is None or not sub:
                raise MeasureExtError(f"{ref} is not a planar face reference like 'Block.Face3'")
            return _shape(owner).getElement(sub)

        try:
            return section_properties(shape, plane, to_mm(offset) if offset is not None else 0.0, face)
        except MeasureExtError as exc:
            raise Refused(RefusalReason.BAD_REQUEST, str(exc),
                          remedy="pass section_plane as XY, XZ, YZ or a planar face, with an offset that cuts the part") from None

    def _mass_properties(self, obj: Any, shape: Any, density: Any, mass: Any = None) -> dict | None:
        from ..cad.handlers import GeometryError, _mass_kg, _mass_properties, density_kg_m3  # noqa: PLC0415

        if mass is not None:
            from ..cad.measure_ext import MeasureExtError, density_for_mass  # noqa: PLC0415

            if not getattr(shape, "Solids", None):
                raise Refused(RefusalReason.BAD_REQUEST, f"{getattr(obj, 'Name', '')} has no solid to give a mass",
                              remedy="pass a solid as target")
            try:
                rho = density_for_mass(_mass_kg(mass), self._volume(shape))
            except (GeometryError, MeasureExtError) as exc:
                raise Refused(RefusalReason.BAD_REQUEST, str(exc), remedy="pass mass in kg, e.g. 2.5, or '2.5 kg'") from None
            result = _mass_properties(shape, rho)
            result["mass_override_kg"] = _mass_kg(mass)
            return result
        try:
            rho = density_kg_m3(density, obj, op="QUERY.GEOMETRY_PROPERTIES")
        except GeometryError as exc:
            raise Refused(
                RefusalReason.BAD_REQUEST,
                str(exc),
                remedy="pass density as kg/m3, e.g. 7850, or with a unit, e.g. '7.85 g/cm3'",
            ) from None
        if rho is None or not getattr(shape, "Solids", None):
            return None
        measured = self._measured_mass(shape, rho)  # BUG-2658: taken off the GUI thread when a provider has it
        return measured if measured is not None else _mass_properties(shape, rho)

    def _placement(self, obj: Any) -> dict | None:
        placement = getattr(obj, "Placement", None)
        if placement is None:
            return None
        rotation = getattr(placement, "Rotation", None)
        return {
            "position": _vector(getattr(placement, "Base", None)),
            "axis": _vector(getattr(rotation, "Axis", None)) if rotation else None,
            "angle_deg": (
                _round(float(getattr(rotation, "Angle", 0.0)) * 57.29577951308232)
                if rotation is not None and hasattr(rotation, "Angle")
                else None
            ),
        }

    def _face_rows(self, shape: Any) -> list[dict]:
        """`face_rows` of `shape`, or the same rows measured off the GUI thread (BUG-2653)."""
        measured = self._measured(shape, "faces")
        return measured if measured is not None else face_rows(shape)

    # -- 3. current selection --------------------------------------------

    def current_selection(self) -> dict:
        """§15.9(3): what the user has selected, resolved against the model.

        The provider supplies raw references; this resolves each one to the
        object it names, the region(s) that claim it, and the geometry it
        measures. That resolution is exactly the work §15.9 says a client must
        not have to do -- and the work a GUI panel and an agent would otherwise
        both write, differently.

        Selection lives in the GUI layer, which Contract 7 forbids this package
        to import, so it arrives through an injected provider. The refusal when
        none is bound is honest: a headless worker genuinely has no selection,
        and answering `[]` would say "nothing is selected", which is a
        different and false claim.
        """
        raw = self._provider("selection", "selection")
        revision = self._require_revision(None)
        by_reference = self._regions_by_reference(revision)
        known = {getattr(o, "Name", "") for o in (self._objects() if self.has_document else [])}

        entries = []
        for item in list(raw or ()):
            reference = item if isinstance(item, str) else _selection_reference(item)
            document, object_name, subelement = _ref_parts(reference)
            key = f"{object_name}.{subelement}" if subelement else object_name
            entries.append(
                {
                    "reference": reference,
                    "document": document or getattr(self._document, "Name", ""),
                    "object": object_name,
                    "subelement": subelement,
                    "kind": _subelement_kind(subelement),
                    "exists": object_name in known,
                    "regions": by_reference.get(key, []),
                }
            )

        entries.sort(key=lambda entry: (entry["object"], entry["subelement"], entry["reference"]))
        payload = {
            "entries": entries,
            "counts": {
                "entries": len(entries),
                "objects": len({e["object"] for e in entries}),
                "faces": sum(1 for e in entries if e["kind"] == "face"),
                "edges": sum(1 for e in entries if e["kind"] == "edge"),
                "vertices": sum(1 for e in entries if e["kind"] == "vertex"),
                "unresolved": sum(1 for e in entries if not e["exists"]),
                "named": sum(1 for e in entries if e["regions"]),
            },
        }
        return self._envelope("current_selection", payload, revision)

    # -- 4. semantic regions and memberships ------------------------------

    def semantic_regions(self, revision: SemanticId | None = None) -> dict:
        """§15.9(4): the regions and their membership for one revision.

        Both halves of §12.18's split, in one answer and clearly separated: the
        region is the stable engineering object, the membership is what
        implements it in *this* revision. A client that flattened them would
        rebuild the mistake §12.18 exists to prevent -- treating `Face17` as
        part of an identity rather than as a fact about one revision.

        Members are included. They are `FaceN` tokens, which §1 forbids
        *publishing*; a read model is not a publication, and a GUI that cannot
        say which faces an inlet currently owns cannot let anyone check it.
        `publication/manifest.py` holds the boundary that matters.
        """
        revision = self._require_revision(revision)
        rows = []
        for region in self._regions_at(revision):
            membership = self._membership(region.sem_id, revision)
            members = sorted(str(ref) for ref in (membership.members if membership else ()))
            signatures = membership.signatures if membership else {}
            rows.append(
                {
                    "sem_id": str(region.sem_id),
                    "kind": region.sem_id.kind.value,
                    "display_name": region.display_name,
                    "export_name": region.export_name,
                    "export_profile": region.names.profile_name,
                    "role": region.role.value,
                    "critical": region.is_critical,
                    "published": region.is_published,
                    "intent": region.intent.value,
                    "review_state": region.review_state.value,
                    "locked": region.locked,
                    "owner": region.owner,
                    "description": region.description,
                    "tags": sorted(region.tags),
                    "color": list(region.color) if region.color else None,
                    "member_count": len(members),
                    "members": members,
                    "membership_status": (
                        membership.status.value if membership else "absent"
                    ),
                    "signature_count": len(signatures),
                    "total_area_mm2": (
                        _round(membership.total_area()) if membership and signatures else None
                    ),
                }
            )

        rows.sort(key=lambda item: (item["kind"], item["display_name"], item["sem_id"]))
        payload = {
            "regions": rows,
            "counts": {
                "regions": len(rows),
                "published": sum(1 for r in rows if r["published"]),
                "critical": sum(1 for r in rows if r["critical"]),
                "locked": sum(1 for r in rows if r["locked"]),
                "empty": sum(1 for r in rows if r["member_count"] == 0),
                "members": sum(r["member_count"] for r in rows),
                "table_total": len(self._regions.regions),
            },
            "by_kind": dict(sorted(Counter(r["kind"] for r in rows).items())),
            "by_role": dict(sorted(Counter(r["role"] for r in rows).items())),
            "by_review_state": dict(
                sorted(Counter(r["review_state"] for r in rows).items())
            ),
            "by_membership_status": dict(
                sorted(Counter(r["membership_status"] for r in rows).items())
            ),
            "pending_review": sorted(
                r["sem_id"] for r in rows if r["review_state"] == "pending_review"
            ),
            "export_names": sorted(r["export_name"] for r in rows if r["published"]),
        }
        return self._envelope("semantic_regions", payload, revision)

    # -- 5. dependencies and stale state ----------------------------------

    def dependencies_and_stale_state(self) -> dict:
        """§15.9(5): what is current, what is stale, and on what evidence.

        §3.11's rule is that stale or invalid artifacts must never be silently
        treated as current, and §27 names the failure it prevents: a stale mesh
        or result reported as fresh. That rule is only keepable if a client can
        *ask*, which is what this is.

        The status of each artifact in the §3.11 chain is derived from evidence
        this facade can actually see -- touched features, membership health,
        the validation gates, the revision's own status -- and the evidence is
        returned alongside the verdict. Everything downstream of publication is
        reported STALE unless a provider says otherwise, which is §3.14's
        conservative broad invalidation: being needlessly pessimistic about a
        mesh costs a recompute, and being wrongly optimistic costs a wrong
        answer nobody investigates.
        """
        revision = self._require_revision(None)
        state = DependencyState()

        objects = self._objects() if self.has_document else []
        touched = sorted(
            getattr(o, "Name", "") for o in objects if "Touched" in (getattr(o, "State", []) or [])
        )
        invalid = sorted(
            getattr(o, "Name", "")
            for o in objects
            if {"Invalid", "Error"} & set(getattr(o, "State", []) or [])
        )

        ungoverned = bool(getattr(self._journal, "has_ungoverned_mutations", False))
        external = bool(getattr(self._journal, "has_external_mutations", False))

        regions = self._regions_at(revision)
        unhealthy = [
            r for r in regions
            if (m := self._membership(r.sem_id, revision)) is None
            or m.status.value != "current"
            or m.is_empty
        ]

        report = validate_publication(self._regions, revision, require_fluid_volume=False,
                                      frames=member_frames(self._document))
        blocking = report.blocking

        rev_status = None
        if revision in self._graph:
            rev_status = self._graph.get(revision)

        # The chain, in order, each from evidence rather than assumption.
        if not touched and not invalid and not external:
            state.mark_current(Artifact.AUTHORING_DOCUMENT)
        if not invalid and not touched:
            state.mark_current(Artifact.EVALUATED_GEOMETRY)
        if not unhealthy:
            state.mark_current(Artifact.SEMANTIC_MEMBERSHIPS)
        if not blocking and not unhealthy:
            state.mark_current(Artifact.VALIDATION_EVIDENCE)
        if rev_status is not None and rev_status.status is RevisionStatus.PUBLISHED:
            state.set(Artifact.GEOMETRY_PUBLICATION, ArtifactStatus.PUBLISHED)
        if external:
            # §3.5 class 3: an external mutation invalidates publication state
            # outright, whatever the rest of the evidence says.
            state.invalidate_from(
                Artifact.AUTHORING_DOCUMENT, status=ArtifactStatus.INVALID
            )

        ancestry = [str(r) for r in self._graph.ancestry(revision)]
        drafts = sorted(
            str(child.rev_id)
            for child in self._graph.children(revision)
            if child.status is RevisionStatus.DRAFT
        )

        payload = {
            "chain": [artifact.value for artifact in CHAIN],
            "artifacts": state.to_dict(),
            "stale": [artifact.value for artifact in state.stale_artifacts()],
            "publishable": state.is_publishable and not blocking,
            "evidence": {
                "touched_objects": touched,
                "invalid_objects": invalid,
                "unhealthy_regions": sorted(str(r.sem_id) for r in unhealthy),
                "blocking_findings": sorted({f.finding_id for f in blocking}),
                "ungoverned_mutations": ungoverned,
                "external_mutations": external,
                "revision_status": rev_status.status.value if rev_status else "",
                "validation_status": (
                    rev_status.validation_status.value if rev_status else ""
                ),
                "externally_modified": (
                    bool(rev_status.externally_modified) if rev_status else False
                ),
            },
            "revision": {
                "head": str(self._graph.head),
                "ancestry": ancestry,
                "depth": len(ancestry) - 1,
                "open_drafts": drafts,
                "revision_count": len(self._graph),
            },
        }
        return self._envelope("dependencies_and_stale_state", payload, revision)

    # -- 6. validation ----------------------------------------------------

    def validation(self, revision: SemanticId | None = None) -> dict:
        """§15.9(6): the §12.16 publication gates for one revision.

        The same `validate_publication` the Facade runs at VALIDATING and the
        Publication Service runs at Contract E.4 -- not a read-side
        reimplementation. §20.5 wants 100% detection of duplicate export names,
        empty published regions, unassigned external faces, and invalid
        critical interfaces; a query that ran a friendlier copy of the gates
        would show a user a green panel over a package that will be refused.
        """
        revision = self._require_revision(revision)
        report = validate_publication(self._regions, revision, require_fluid_volume=False,
                                      frames=member_frames(self._document))

        findings = [
            {
                "finding_id": finding.finding_id,
                "severity": finding.severity.value,
                "entity": finding.entity,
                "explanation": finding.explanation,
                "evidence": _plain(finding.evidence),
                "suggested_action": finding.suggested_action,
                "auto_repair_available": finding.auto_repair_available,
            }
            for finding in report.findings
        ]
        order = {severity.value: index for index, severity in enumerate(
            (Severity.BLOCKING, Severity.WARNING, Severity.RECOMMENDATION, Severity.INFO)
        )}
        findings.sort(
            key=lambda f: (order.get(f["severity"], 99), f["finding_id"], f["entity"])
        )

        payload = {
            "findings": findings,
            "summary": dict(sorted(report.summary().items())),
            "counts": {
                "findings": len(findings),
                "blocking": sum(1 for f in findings if f["severity"] == Severity.BLOCKING.value),
                "warnings": sum(1 for f in findings if f["severity"] == Severity.WARNING.value),
                "auto_repairable": sum(1 for f in findings if f["auto_repair_available"]),
            },
            "publishable": report.is_publishable,
            "blocking_ids": sorted(
                {f["finding_id"] for f in findings if f["severity"] == Severity.BLOCKING.value}
            ),
            # Named so a client can say which gates ran rather than implying
            # every conceivable check passed. `require_fluid_volume` is off
            # here because a query is not a publication attempt: telling a user
            # mid-authoring that they have no fluid volume yet is noise, and
            # PUB.VALIDATE_PACKAGE is where that gate belongs.
            "gates": [
                "NAME.DUPLICATE_EXPORT",
                "NAME.INVALID_EXPORT",
                "NAME.EMPTY_REGION",
                "PARTITION.OVERLAP",
                "SEMANTIC.UNRESOLVED_REVIEW",
            ],
            "gates_not_run": ["VOLUME.NO_FLUID_VOLUME", "PARTITION.UNASSIGNED_FACE"],
        }
        return self._envelope("validation", payload, revision)

    # -- 7. capability discovery ------------------------------------------

    def capability_discovery(self, release_class: str = "") -> dict:
        """§15.9(7) and §15.6: what this runtime exposes, and on what terms.

        §3.10's rule is the one this model exists to keep:

            Inherited availability must not be presented as FoamCAD
            certification.

        So every row carries its release class, its certification status, and
        the reason it is or is not available *here* -- a Worker build has no
        GUI, and a GUI-only operation is unavailable in it whatever the matrix
        says in the abstract.

        `bound_operations` is the set the Facade actually registered. The
        matrix says what should exist; the Facade says what does; the
        difference is precisely what an agent must not discover at step 41 of a
        60-step job.
        """
        if self._capabilities is None:
            raise Refused(
                RefusalReason.NO_PROVIDER,
                "no capability registry is bound to this query facade",
                remedy="construct it with capabilities=CapabilityRegistry.from_csv()",
            )

        from ..agent.discovery import discover  # noqa: PLC0415

        wanted: ReleaseClass | None = None
        if release_class:
            try:
                wanted = ReleaseClass(str(release_class))
            except ValueError:
                raise Refused(
                    RefusalReason.BAD_REQUEST,
                    f"unknown release class {release_class!r}",
                    remedy=f"one of: {', '.join(c.value for c in ReleaseClass)}",
                ) from None

        views = discover(self._capabilities, self._policy, bound=set(self._bound) or None)
        rows = [
            view.to_dict()
            for view in views
            if wanted is None or view.release_class == wanted.value
        ]
        rows.sort(key=lambda item: item["operation_id"])

        payload = {
            "capabilities": rows,
            "counts": {
                "operations": len(rows),
                "available": sum(1 for r in rows if r["available"]),
                "certified": sum(1 for r in rows if r["certified"]),
                "automation_safe": sum(1 for r in rows if r["automation_safe"]),
                "requires_review": sum(1 for r in rows if r["requires_review"]),
                "matrix_total": len(self._capabilities),
            },
            "by_release_class": dict(
                sorted(Counter(r["release_class"] for r in rows).items())
            ),
            "by_family": dict(sorted(Counter(r["family"] for r in rows).items())),
            "families": self._capabilities.families(),
            "bound_operations": sorted(self._bound),
            "unbound_v1_operations": sorted(
                c.operation_id
                for c in self._capabilities
                if c.release_class is ReleaseClass.V1
                and c.has_facade_command
                and self._bound
                and c.operation_id not in self._bound
            ),
            "gate_blockers": sorted(
                c.operation_id for c in self._capabilities.gate_blockers()
            ),
            "matrix_summary": self._capabilities.summary(),
            "profile": self._policy.profile.value,
            "mode": self._policy.mode.value,
            "filter": {"release_class": wanted.value if wanted else None},
        }
        return self._envelope("capability_discovery", payload)

    # -- 8. revision comparison -------------------------------------------

    def revision_comparison(self, left: SemanticId, right: SemanticId) -> dict:
        """§15.9(8): what changed between two revisions.

        §16.5 makes revisions a tree, so "what changed" is not a subtraction of
        two lines: the two revisions may be siblings with a common ancestor,
        and a client comparing a design point against the head needs to know
        that. Hence `common_ancestor` and the two distances.

        The region comparison is the part §12.18 makes interesting. A region
        that kept its identity and changed its faces is a *membership* change,
        not a region change, and reporting it as "region modified" would tell a
        reviewer the opposite of what happened.
        """
        left = self._require_revision(left)
        right = self._require_revision(right)
        left_rev = self._graph.get(left)
        right_rev = self._graph.get(right)

        left_ancestry = self._graph.ancestry(left)
        right_ancestry = self._graph.ancestry(right)
        common = next((r for r in left_ancestry if r in set(right_ancestry)), None)

        parameters = _diff_mappings(left_rev.parameter_values, right_rev.parameter_values)
        measurements = _diff_mappings(left_rev.measurements, right_rev.measurements)
        inventory = _diff_inventory(left_rev.body_inventory, right_rev.body_inventory)

        left_ops = [str(o) for o in left_rev.operations]
        right_ops = [str(o) for o in right_rev.operations]

        left_regions = {r.sem_id for r in self._regions_at(left)}
        right_regions = {r.sem_id for r in self._regions_at(right)}

        membership_changes = []
        for sem_id in sorted(left_regions & right_regions, key=str):
            before = self._membership(sem_id, left)
            after = self._membership(sem_id, right)
            was = sorted(str(m) for m in (before.members if before else ()))
            now = sorted(str(m) for m in (after.members if after else ()))
            if was == now:
                continue
            region = self._regions.regions[sem_id]
            membership_changes.append(
                {
                    "sem_id": str(sem_id),
                    "display_name": region.display_name,
                    "export_name": region.export_name,
                    "added": sorted(set(now) - set(was)),
                    "removed": sorted(set(was) - set(now)),
                    "member_count_before": len(was),
                    "member_count_after": len(now),
                    "status_before": before.status.value if before else "absent",
                    "status_after": after.status.value if after else "absent",
                }
            )

        payload = {
            "left": _revision_summary(left_rev),
            "right": _revision_summary(right_rev),
            "identical_revision": left == right,
            "relationship": {
                "common_ancestor": str(common) if common else None,
                "left_is_ancestor_of_right": self._graph.is_ancestor(left, of=right),
                "right_is_ancestor_of_left": self._graph.is_ancestor(right, of=left),
                "left_distance_to_ancestor": (
                    left_ancestry.index(common) if common else None
                ),
                "right_distance_to_ancestor": (
                    right_ancestry.index(common) if common else None
                ),
            },
            "parameters": parameters,
            "measurements": measurements,
            "body_inventory": inventory,
            "face_diff": _face_diff(inventory, left_rev, right_rev, left_ancestry,
                                    right_ancestry, self._document),
            "operations": {
                "added": [o for o in right_ops if o not in set(left_ops)],
                "removed": [o for o in left_ops if o not in set(right_ops)],
                "count_before": len(left_ops),
                "count_after": len(right_ops),
            },
            "regions": {
                "added": sorted((str(s) for s in right_regions - left_regions)),
                "removed": sorted((str(s) for s in left_regions - right_regions)),
                "membership_changed": membership_changes,
                "unchanged": len(left_regions & right_regions) - len(membership_changes),
            },
            "validation_status": {
                "before": left_rev.validation_status.value,
                "after": right_rev.validation_status.value,
                "changed": left_rev.validation_status is not right_rev.validation_status,
            },
        }
        payload["changed"] = bool(
            parameters["changed"]
            or parameters["added"]
            or parameters["removed"]
            or measurements["changed"]
            or measurements["added"]
            or measurements["removed"]
            or inventory["changed"]
            or inventory["added"]
            or inventory["removed"]
            or payload["operations"]["added"]
            or payload["operations"]["removed"]
            or payload["regions"]["added"]
            or payload["regions"]["removed"]
            or membership_changes
            or payload["validation_status"]["changed"]
        )
        return self._envelope("revision_comparison", payload, right)

    # -- 10. publication status -------------------------------------------

    def publication_status(self) -> dict:
        """§15.9(10): what has been published, and what could be.

        Two questions a client conflates at its peril. What *has* been
        published is history: §3.7 makes a publication an immutable downstream
        commitment, so those rows never change. What *could* be published is a
        claim about right now, and §3.11 forbids presenting a stale one as
        current -- so the readiness half carries the validation evidence it
        rests on rather than a bare boolean.

        Published revisions are read from the graph, which is authoritative:
        `Revision.bind_publication` is the only thing that can set them, and it
        refuses anything not committed, validated, and free of external
        modification.
        """
        revision = self._require_revision(None)
        published = []
        for published_revision in sorted(
            (r for r in self._graph_revisions() if r.publication is not None),
            key=lambda r: str(r.rev_id),
        ):
            published.append(
                {
                    "publication_id": str(published_revision.publication),
                    "revision": str(published_revision.rev_id),
                    "parent_revision": (
                        str(published_revision.parent)
                        if published_revision.parent
                        else None
                    ),
                    "status": published_revision.status.value,
                    "validation_status": published_revision.validation_status.value,
                    "actor": published_revision.actor,
                    "software": (
                        published_revision.software.to_dict()
                        if published_revision.software
                        else None
                    ),
                    "source_assets": [
                        a.to_dict() for a in published_revision.source_assets
                    ],
                    "is_head": published_revision.rev_id == self._graph.head,
                }
            )

        report = validate_publication(self._regions, revision, require_fluid_volume=False,
                                      frames=member_frames(self._document))
        head = self._graph.get(revision)
        regions_at_head = self._regions_at(revision)

        payload = {
            "publications": published,
            "counts": {
                "publications": len(published),
                "revisions": len(self._graph),
                "published_regions": sum(1 for r in regions_at_head if r.is_published),
            },
            "readiness": {
                "revision": str(revision),
                "revision_status": head.status.value,
                "validation_status": head.validation_status.value,
                "publishable": report.is_publishable
                and head.validation_status
                in (ArtifactStatus.PUBLISHABLE, ArtifactStatus.PUBLISHED),
                "gates_clear": report.is_publishable,
                "blocking": sorted({f.finding_id for f in report.blocking}),
                "blocking_count": len(report.blocking),
                "externally_modified": bool(head.externally_modified),
                "developer_modified": bool(head.developer_modified),
                "has_published_regions": any(r.is_published for r in regions_at_head),
            },
            "latest_publication": published[-1] if published else None,
            "provider_bound": self.has_provider("publications"),
        }

        if self.has_provider("publications"):
            entries = _plain(_provider_value(self._providers["publications"], "publications") or [])
            if isinstance(entries, Mapping):
                entries = [entries]
            payload["packages"] = sorted(
                (e for e in entries if isinstance(e, Mapping)),
                key=lambda e: str(e.get("publication_id", "")),
            )
            payload["counts"]["packages"] = len(payload["packages"])

        return self._envelope("publication_status", payload, revision)

    def _graph_revisions(self) -> list:
        """Every revision in the graph, however the graph chooses to store them.

        `RevisionGraph` exposes `get`, `children`, and `ancestry` but no
        iterator, and reaching into `_revisions` from another package would
        bind this module to a private attribute. Walking the tree from the root
        uses only the public surface and cannot miss a branch.
        """
        if self._graph is None:
            return []
        seen: list = []
        frontier = [self._graph.root]
        visited: set = set()
        while frontier:
            current = frontier.pop()
            if current in visited:
                continue
            visited.add(current)
            seen.append(self._graph.get(current))
            frontier.extend(child.rev_id for child in self._graph.children(current))
        return seen

    # -- 11. job status ----------------------------------------------------

    def job_status(self) -> dict:
        """§15.9(11): what unattended work has run, and how it ended.

        §15.7 requires a job to produce a structured log and to commit or
        discard atomically. This is how a client reads that without holding a
        `JobManager`: a supervisor polling a worker, a GUI showing a progress
        panel, and an agent checking whether its own last job landed all ask
        the same question.

        The provider supplies jobs. The journal supplies what happened
        regardless of whether anyone was watching -- §21.1 records actor,
        command, parameters, and results for every mutation, so a runtime with
        no job service still answers honestly about the work that ran.
        """
        revision = self._require_revision(None)
        jobs = []
        if self.has_provider("jobs"):
            raw = _plain(_provider_value(self._providers["jobs"], "jobs") or [])
            if isinstance(raw, Mapping):
                raw = [raw]
            for index, job in enumerate(raw):
                if not isinstance(job, Mapping):
                    continue
                jobs.append(
                    {
                        "job_id": str(job.get("job_id", job.get("id", f"job-{index}"))),
                        "ok": bool(job.get("ok", False)),
                        "atomic": bool(job.get("atomic", False)),
                        "rolled_back": bool(job.get("rolled_back", False)),
                        "cancelled": bool(job.get("cancelled", False)),
                        "started_head": str(job.get("started_head", "")),
                        "final_head": str(job.get("final_head", "")),
                        "committed": int(job.get("committed", 0) or 0),
                        "failed": int(job.get("failed", 0) or 0),
                        "bundle": str(job.get("bundle", "")),
                        "steps": [
                            s for s in (job.get("steps") or []) if isinstance(s, Mapping)
                        ],
                    }
                )
            jobs.sort(key=lambda item: item["job_id"])

        entries = list(self._journal or ())
        by_status = Counter(getattr(e, "status", "") for e in entries)
        by_actor = Counter(getattr(e, "actor", "") for e in entries)
        by_command = Counter(getattr(e, "command_id", "") for e in entries)
        recent = [
            {
                "entry_id": str(e.entry_id),
                "command_id": e.command_id,
                "actor": e.actor,
                "source": e.source,
                "status": e.status,
                "revision": str(e.revision),
                "mutation_class": e.mutation_class.value,
                "note": e.note,
            }
            for e in entries[-20:]
        ]

        payload = {
            "jobs": jobs,
            "provider_bound": self.has_provider("jobs"),
            "counts": {
                "jobs": len(jobs),
                "ok": sum(1 for j in jobs if j["ok"]),
                "rolled_back": sum(1 for j in jobs if j["rolled_back"]),
                "cancelled": sum(1 for j in jobs if j["cancelled"]),
                "journal_entries": len(entries),
            },
            "journal": {
                "by_status": dict(sorted(by_status.items())),
                "by_actor": dict(sorted(by_actor.items())),
                "by_command": dict(sorted(by_command.items())),
                "ungoverned_mutations": bool(
                    getattr(self._journal, "has_ungoverned_mutations", False)
                ),
                "external_mutations": bool(
                    getattr(self._journal, "has_external_mutations", False)
                ),
                "recent": recent,
            },
        }
        return self._envelope("job_status", payload, revision)


def _shape_type(shape: Any, solids: int) -> str:
    """BUG-3608: a boolean, fillet or Pull result is a compound around one solid; it is that solid."""
    kind = str(getattr(shape, "ShapeType", "") or "")
    if kind == "Compound" and solids == 1:
        try:
            # BUG-4125: counted, not listed (4.4 s over the pavilion's rows); BUG-4131: by `getElement`, whose solid
            # has no element map to build (60 ms with the GIL held for one from `Solids`)
            element = getattr(shape, "getElement", None)
            solid = element("Solid1") if callable(element) else shape.Solids[0]
            if all(_element_count(solid, k) == _element_count(shape, k) for k in ("Face", "Edge")):
                return "Solid"
        except Exception:  # noqa: BLE001 - a foreign or broken shape
            pass
    return kind


#: BUG-3667: (document, shape, volume, centre, box) of the shapes the inventory measured slowly, newest first. The adaptive
#: integration of the drone's 82 objects took 71 s in every inventory although nothing had changed. The very same
#: shape (TShape, orientation, placement) keeps its numbers; a closed document's entries are dropped.
MASS_LIMIT = 64
MASS_MIN_S = 0.05
_MASSES: list[tuple] = []


def _gil_free(call: Any) -> Any:
    """`cad.volume.gil_free`: a GIL-releasing Part call, the measuring pool's Python turn passed on (BUG-4131)."""
    try:
        from ..cad.volume import gil_free  # noqa: PLC0415
    except Exception:  # noqa: BLE001 - no CAD runtime (plain CPython read-model tests)
        return call()
    return gil_free(call)


def _tight_box(shape: Any) -> dict | None:
    """BUG-3754, BUG-3823: the real extent. `Shape.BoundBox` reads the display mesh when there is one and the spline
    control polygon when there is none, so one shape had two boxes (z -180..202 and, after a reopen, -1170..1255).
    The kernel's box alone: CAD.MEASURE's further cut to the trimmed faces took 30 s over the drone's 79 shapes."""
    try:
        tight = _bounded_box(_gil_free(lambda: shape.optimalBoundingBox(False, False)))
    except Exception:  # noqa: BLE001 - a build without it
        tight = None
    return tight or _bounded_box(getattr(shape, "BoundBox", None))


def _volume_centre_box(shape: Any, document: Any = None) -> tuple:
    """`(volume_mm3, center_of_mass, bounding_box)` of a shape with solids; a compound is integrated once."""
    from ..cad.shape_memo import _alive, _equal  # noqa: PLC0415

    with _CACHE_LOCK:  # BUG-4131: `measure_rows` measures on a pool
        _MASSES[:] = [entry for entry in _MASSES if _alive(entry[0])]
        entries = list(_MASSES)
    for _doc, known, volume, centre, box, *_spent in entries:  # lane AT's entries have no cost
        if _equal(known, shape):
            return volume, deepcopy(centre), deepcopy(box)
    started = time.perf_counter()
    volume = centre = None
    if getattr(shape, "CenterOfMass", None) is None:    # a compound: volume and centre by the same integration
        try:
            from ..cad.volume import solid_mass_properties  # noqa: PLC0415
            props = solid_mass_properties(shape)
            total = sum(v for v, _c, _m in props)
            if total > 0:
                volume = _round(total)
                centre = [_round(sum(getattr(c, a) * v for v, c, _m in props) / total) for a in "xyz"]
        except Exception:  # noqa: BLE001 - no CAD runtime, or a shape the integration refuses
            pass
    if volume is None:
        volume, centre = _round(ReadModels._volume(shape)), ReadModels._center_of_mass(shape)
    box = _tight_box(shape)
    cost = time.perf_counter() - started
    if document is not None and cost >= MASS_MIN_S:
        _keep(_MASSES, (document, shape, volume, centre, box, cost))
    return volume, deepcopy(centre), deepcopy(box)


def _keep(memo: list, entry: tuple) -> None:
    """Add *entry* (its last item: what it cost, s) to *memo*; over `MASS_LIMIT` the cheapest one goes (BUG-4131:
    newest-first eviction dropped the pavilion's 5 s shapes for the 0.05 s ones measured after them)."""
    with _CACHE_LOCK:
        memo.insert(0, entry)
        while len(memo) > MASS_LIMIT:
            memo.remove(min(memo, key=_cost))


def _cost(entry: tuple) -> float:
    cost = entry[-1]
    return float(cost) if isinstance(cost, (int, float)) else 0.0


#: BUG-4131: (document, shape, area) of the shapes whose area took `MASS_MIN_S` or more, as `_MASSES` (2.4 s for one
#: pavilion shape; the volume, centre and box were already kept).
_AREAS: list[tuple] = []


def _area(shape: Any, document: Any = None) -> float:
    from ..cad.shape_memo import _alive, _equal  # noqa: PLC0415

    with _CACHE_LOCK:
        _AREAS[:] = [entry for entry in _AREAS if _alive(entry[0])]
        entries = list(_AREAS)
    for _doc, known, area, _spent in entries:
        if _equal(known, shape):
            return area
    started = time.perf_counter()
    area = _round(float(_gil_free(lambda: shape.Area)))
    cost = time.perf_counter() - started
    if document is not None and cost >= MASS_MIN_S:
        _keep(_AREAS, (document, shape, area, cost))
    return area


def shape_summary(shape: Any, document: Any = None, *, validity: bool = True) -> dict:
    """Measurements shared by the inventory and the geometry model.

    One implementation, because two would eventually disagree about
    whether `volume_mm3` is rounded -- and a client comparing an
    inventory row with a properties answer would see a model that
    contradicts itself.

    ``validity=False`` leaves `is_valid_shape` None for the caller to fill with `shape_validity` (BUG-4083).
    """
    if shape is None:
        return {
            "shape_type": "",
            "solid_count": 0,
            "shell_count": 0,
            "face_count": 0,
            "edge_count": 0,
            "vertex_count": 0,
            "volume_mm3": None,
            "area_mm2": None,
            "bounding_box": None,
            "center_of_mass": None,
            "is_closed": None,
            "is_valid_shape": None,
        }

    def count(name: str) -> int:  # BUG-4131: counted, not listed (`Edges` held the GIL 150 ms on the pavilion)
        return _element_count(shape, "Vertex" if name == "Vertexes" else name[:-1])

    solids = count("Solids")
    volume, centre, box = (_volume_centre_box(shape, document) if solids
                           else (None, _vector(getattr(shape, "CenterOfMass", None)), _tight_box(shape)))
    summary = {
        "shape_type": _shape_type(shape, solids),
        "solid_count": solids,
        "shell_count": count("Shells"),
        "face_count": count("Faces"),
        "edge_count": count("Edges"),
        "vertex_count": count("Vertexes"),
        "volume_mm3": volume,
        "area_mm2": None,
        "bounding_box": box,
        "center_of_mass": centre,
        "is_closed": None,
        "is_valid_shape": None,
    }
    try:
        summary["area_mm2"] = _area(shape, document)
    except Exception:  # noqa: BLE001
        pass
    probe = getattr(shape, "isClosed", None)
    if callable(probe):
        try:
            summary["is_closed"] = bool(probe())
        except Exception:  # noqa: BLE001 - an open compound raises here
            summary["is_closed"] = None
    if validity:
        summary["is_valid_shape"] = shape_validity(shape)
    return summary


#: BUG-4125, BUG-4131: BRepCheck of a shape with more faces is given on request (QUERY.GEOMETRY_PROPERTIES), not by
#: the inventory: the pavilion's 13 such shapes took 239 s of it (up to 31 s each, already parallel inside OCCT).
#: Its answer is kept (`known_validity`), so the next inventory reports it.
VALIDITY_ON_REQUEST_FACES = 500
VALIDITY_LIMIT = 64
_VALIDITY: list[tuple] = []
_CACHE_LOCK = threading.Lock()


def _element_count(shape: Any, kind: str) -> int:
    """How many distinct *kind* ("Face", "Edge", ...) the shape has, without building the list of them."""
    counter = getattr(shape, "countElement", None)
    plural = "Vertexes" if kind == "Vertex" else kind + "s"
    try:
        return int(counter(kind)) if callable(counter) else len(getattr(shape, plural, ()) or ())
    except Exception:  # noqa: BLE001 - a foreign or broken shape
        return 0


def _face_count(shape: Any) -> int:
    return _element_count(shape, "Face")


def known_validity(shape: Any) -> bool | None:
    """The `shape_validity` answer already found for this very shape, or None."""
    from ..cad.shape_memo import _equal  # noqa: PLC0415

    with _CACHE_LOCK:
        entries = list(_VALIDITY)
    return next((value for known, value in entries if _equal(known, shape)), None)


def carry_commit_validity(obj: Any, shape: Any, framed: Any) -> None:
    """BUG-4288: keep *framed* (the inventory row's shape of *obj*) as valid when the commit that made *obj* has
    already validated it: *shape* (its own shape), or for a PartDesign Body its Tip's shape, passed `isValid` in
    this process (`direct.stack.known_valid`, filled by `cad.handlers._checked_valid` or a worker's attest).
    A Pull or Hole result past `VALIDITY_ON_REQUEST_FACES` faces was otherwise listed as unchecked (None) right
    after its commit, and read as invalid. Only past that face count: below it the inventory checks the row."""
    if shape is None or framed is None or _face_count(shape) <= VALIDITY_ON_REQUEST_FACES:
        return
    sources = [shape]
    derived = getattr(obj, "isDerivedFrom", None)
    try:
        if callable(derived) and derived("PartDesign::Body") and getattr(obj, "Tip", None) is not None:
            sources.append(obj.Tip.Shape)
        from ..direct import stack  # noqa: PLC0415

        if not any(stack.known_valid(source) for source in sources):
            return
    except Exception:  # noqa: BLE001 - no kernel runtime, or a stand-in: nothing is carried
        return
    with _CACHE_LOCK:
        _VALIDITY.insert(0, (framed, True))
        del _VALIDITY[VALIDITY_LIMIT:]


def _inventory_counts(rows: list) -> dict:
    return {
        "objects": len(rows),
        "top_level": sum(1 for r in rows if r["is_top_level"]),
        "with_shape": sum(1 for r in rows if r["has_shape"]),
        "solids": sum(int(r.get("solid_count") or 0) for r in rows),
        "faces": sum(int(r.get("face_count") or 0) for r in rows),
        "touched": sum(1 for r in rows if r["is_touched"]),
        "invalid": sum(1 for r in rows if not r["is_valid"]),
        "named": sum(1 for r in rows if r["regions"]),
    }


#: BUG-4131: the measuring pool's ceiling. The pavilion's first inventory took 17 s with 4 workers and with 8, but
#: with 8 the window waited up to 63 ms at a time with no Python thread holding the GIL (OCCT's parallel
#: integrations contending with it); with 4 it stayed within 56 ms.
MEASURE_WORKERS_MAX = 4


def _measure_workers() -> int:
    try:
        from ..compute.budget import core_budget  # noqa: PLC0415

        return max(1, min(MEASURE_WORKERS_MAX, int(core_budget())))
    except Exception:  # noqa: BLE001 - no budget readable: one thread, as before
        return 1


#: BUG-4131: the `deferred_validity` entry name of QUERY.GEOMETRY_PROPERTIES' face rows (`measure_rows` fills them).
FACE_ROWS = "<faces>"


QUICK_SWITCH_S = 0.001
_SWITCH_LOCK = threading.Lock()
_SWITCH_USERS = [0, None]  # [measuring calls running, the interval they replaced]


class _quick_switch:
    """BUG-4131: while an inventory is measured off the owner thread, ask the interpreter to hand the GIL on every
    1 ms instead of 5. In the GUI a session thread running Python at the default interval kept the window waiting
    239-438 ms per handoff; at 1 ms the longest heartbeat gap was 28 ms (p27_au_rows_gui_check baselines). The
    interval is process-wide, so it is counted: the last measuring call to end puts the old one back."""

    def __enter__(self):
        import sys  # noqa: PLC0415

        with _SWITCH_LOCK:
            if _SWITCH_USERS[0] == 0:
                _SWITCH_USERS[1] = sys.getswitchinterval()
                sys.setswitchinterval(min(QUICK_SWITCH_S, _SWITCH_USERS[1]))
            _SWITCH_USERS[0] += 1
        return self

    def __exit__(self, *_exc):
        import sys  # noqa: PLC0415

        with _SWITCH_LOCK:
            _SWITCH_USERS[0] -= 1
            if _SWITCH_USERS[0] == 0:
                sys.setswitchinterval(_SWITCH_USERS[1])
        return False


#: BUG-4131: time a measuring thread may run (waits aside) before the owner thread gets a turn (`_paced`).
PACE_S = 0.01

#: calls that wait with the GIL released (a lock, a sleep): the window ran meanwhile, so they need no turn
_WAITS = frozenset({"acquire", "sleep", "wait", "join"})

#: modules that run holding a lock another thread (the owner among them) may take: an executor's submit holds the
#: process-wide `_global_shutdown_lock`, an import holds the module's import lock. A turn taken inside them waited
#: on its own thread (the unit suite hung in `pool.map` -> `_tick` -> the owner dispatcher's `submit`)
_HOLDS_LOCKS = ("threading", "queue", "concurrent.", "importlib", "_frozen_importlib", "logging")


class _paced:
    """BUG-4131: on this thread, call *pace* (a no-op run on the owner thread, which waits for it) after every
    `PACE_S` of running, waits (`_WAITS`) aside. The quick handoff (`_quick_switch`) alone did not keep the
    window within its budget: the window takes the GIL many times per event and waited for each take, behind
    `smooth_edge_hashes`' thousands of 1-5 ms B-spline projections (470-527 ms heartbeat gaps) and the tight
    topology loops of `free_edge_hashes` (50-75 ms). The turn lets the owner's queue run in one go. Without
    *pace* (headless) it does nothing."""

    def __init__(self, pace):
        self.pace = pace

    def __enter__(self):
        import sys  # noqa: PLC0415

        if self.pace is not None:
            self.last, self.spent = time.perf_counter(), 0.0
            self.entry = sys._getframe(1)  # the `with` block: frames above it are the paced code
            self.before = sys.getprofile()
            sys.setprofile(self._tick)
        return self

    def _tick(self, _frame, event, arg):
        now = time.perf_counter()
        if not (event in ("c_return", "c_exception") and getattr(arg, "__name__", None) in _WAITS):
            self.spent += now - self.last
        self.last = now
        if self.spent > PACE_S and not self._holding(_frame):
            import sys  # noqa: PLC0415

            sys.setprofile(None)  # the turn itself is not paced
            try:
                self.pace()
            finally:
                self.last, self.spent = time.perf_counter(), 0.0
                sys.setprofile(self._tick)

    def _holding(self, frame):
        """Whether *frame*, or a caller up to the paced block, runs in a module that may hold a lock
        (`_HOLDS_LOCKS`): the turn waits for the next tick outside them."""
        while frame is not None and frame is not self.entry:
            if str(frame.f_globals.get("__name__", "")).startswith(_HOLDS_LOCKS):
                return True
            frame = frame.f_back
        return False

    def __exit__(self, *_exc):
        import sys  # noqa: PLC0415

        if self.pace is not None:
            sys.setprofile(self.before)
        return False


def measure_rows(payload: Any, entries: Iterable, document: Any = None, pace: Any = None) -> int:
    """`_measure_rows` with the quick GIL handoff (`_quick_switch`) for as long as it runs, and an owner turn after
    every `PACE_S` of running (`_paced`) on each thread that measures."""
    with _quick_switch(), _paced(pace):
        return _measure_rows(payload, entries, document, pace)


def _measure_rows(payload: Any, entries: Iterable, document: Any = None, pace: Any = None) -> int:
    """BUG-4131: fill `shape_summary` into the inventory rows named by *entries* ((row name, shape)).

    The shapes are measured on a pool of the core budget's size, the largest first: area, volume and the box are
    integrated without the GIL (Part bindings), so the pool runs them side by side. Only one worker runs Python
    at a time (``turn``, passed on around those calls by `cad.volume.gil_free`): eight workers wanting the GIL
    kept the window waiting up to 0.5 s, one keeps it within a turn. A shape over `VALIDITY_ON_REQUEST_FACES` faces gets its BRepCheck verdict only if it is
    already known; the others are named in ``payload["on_request"]``. Returns the rows filled."""
    if not isinstance(payload, Mapping):
        return 0
    rows = payload.get("objects")
    by_name = {row.get("name"): row for row in rows if isinstance(row, dict)} if isinstance(rows, list) else {}
    if isinstance(payload.get("shape"), dict):
        by_name[None] = payload["shape"]  # QUERY.GEOMETRY_PROPERTIES: its one shape, validity included
    entries = [tuple(entry) for entry in entries]  # (name, shape) or lane AT's (name, shape, document)
    filled = 0
    for name, shape, *_rest in entries:
        if name == FACE_ROWS and isinstance(payload.get("faces"), list):  # a refused answer has none
            payload["faces"] = face_rows(shape)
            payload["surface_types"] = dict(sorted(Counter(f["surface_type"] for f in payload["faces"]).items()))
            filled += 1
    work = [(by_name[name], shape, _face_count(shape)) for name, shape, *_rest in entries if name in by_name]
    if not work:
        return filled
    work.sort(key=lambda item: -item[2])
    target = by_name.get(None)

    turn = threading.Lock()  # one worker runs Python (and BRepCheck, parallel inside OCCT) at a time

    def measure(item):
        row, shape, faces = item
        heavy = faces > VALIDITY_ON_REQUEST_FACES and row is not target
        try:
            from ..cad import volume as _volume  # noqa: PLC0415
        except Exception:  # noqa: BLE001 - no CAD runtime: no GIL-free calls to interleave
            _volume = None
        with turn, _paced(pace):
            if _volume is not None:
                _volume._TURN.lock = turn
            try:
                summary = shape_summary(shape, document, validity=not heavy)
                if heavy:
                    summary["is_valid_shape"] = known_validity(shape)
            finally:
                if _volume is not None:
                    _volume._TURN.lock = None
        return row, summary, heavy

    workers = min(len(work), _measure_workers())
    if workers > 1:
        from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415

        with ThreadPoolExecutor(workers, thread_name_prefix="foamcad-measure") as pool:
            results = list(pool.map(measure, work))
    else:
        results = [measure(item) for item in work]
    on_request = []
    for row, summary, heavy in results:
        row.update(summary)
        if heavy and summary["is_valid_shape"] is None:
            on_request.append(row["name"])
    if isinstance(rows, list) and "counts" in payload:  # an inventory's totals, from the measured rows
        payload["counts"] = _inventory_counts(rows)
    if on_request:
        payload["on_request"] = {
            "fields": ["is_valid_shape"],
            "objects": sorted(on_request),
            "reason": f"the validity check (BRepCheck) of a shape over {VALIDITY_ON_REQUEST_FACES} faces takes up "
                      "to half a minute each; the other measurements are given",
            "remedy": "QUERY.GEOMETRY_PROPERTIES with target=<object> checks one; the inventory reports it after",
        }
    return filled + len(results)


def shape_validity(shape: Any) -> bool | None:
    """`TopoShape.isValid` (BRepCheck) as the inventory reports it: None when the shape cannot say."""
    probe = getattr(shape, "isValid", None)
    if not callable(probe):
        return None
    try:
        valid = bool(probe())
    except Exception:  # noqa: BLE001 - an open compound raises here
        return None
    if _face_count(shape) > VALIDITY_ON_REQUEST_FACES:  # BUG-4131: kept for the next inventory
        with _CACHE_LOCK:
            _VALIDITY.insert(0, (shape, valid))
            del _VALIDITY[VALIDITY_LIMIT:]
    return valid


def check_deferred_validity(answer: Any, deferred: Iterable, document: Any = None, pace: Any = None) -> int:
    """BUG-4083, BUG-4131: measure the inventory rows `ReadModels(deferred_validity=...)` left open (`measure_rows`).

    The live GUI answers a query on its own thread, and measuring the 30 MB pavilion there held the window for
    13 s (BRepCheck before BUG-4083: minutes). An agent's session thread calls this after the owner thread has
    built the rows: the measurements release the GIL, so the window keeps running. *answer* is the envelope dict
    (`QueryResult.to_dict`) or its payload; a refused answer has no rows and is left as it is. Returns the rows
    filled. *pace* gives the owner thread a turn (`_paced`).
    """
    payload = answer.get("payload", answer) if isinstance(answer, Mapping) else None
    return measure_rows(payload, deferred, document, pace)


def face_rows(shape: Any) -> list[dict]:
    """Per-face properties, or [] when the geometry adapter is unavailable.

    The adapter import is lazy and its failure is not an error: outside a
    FoamCAD runtime there are no faces to describe, and a query that raised
    there would make the whole read side untestable in CPython -- which is
    where most of it is tested.
    """
    if shape is None:
        return []
    try:
        from ..direct.handlers import all_face_info  # noqa: PLC0415
    except Exception:  # noqa: BLE001 - no runtime, no face detail
        return []
    try:
        infos = all_face_info(shape)
    except Exception:  # noqa: BLE001 - a shape we cannot read is not a failure
        return []

    rows = []
    for info in infos:
        rows.append(
            {
                "reference": info.reference,
                "surface_type": info.surface_type,
                "area_mm2": _round(float(info.area)),
                "centroid": [_round(float(c)) for c in info.centroid],
                "normal": (
                    [_round(float(n)) for n in info.normal] if info.normal else None
                ),
                "radius": _round(float(info.radius)) if info.radius is not None else None,
                "axis": [_round(float(a)) for a in info.axis] if info.axis else None,
                "is_internal": bool(info.is_internal),
                "edge_count": len(info.edge_hashes),
            }
        )
    rows.sort(key=lambda row: (len(row["reference"]), row["reference"]))
    return rows


def _revision_summary(revision) -> dict:
    """One revision's §16.2 record, flattened for a comparison payload."""
    return {
        "rev_id": str(revision.rev_id),
        "parent": str(revision.parent) if revision.parent else None,
        "status": revision.status.value,
        "validation_status": revision.validation_status.value,
        "actor": revision.actor,
        "operation_count": len(revision.operations),
        "parameter_count": len(revision.parameter_values),
        "publication": str(revision.publication) if revision.publication else None,
        "externally_modified": bool(revision.externally_modified),
        "developer_modified": bool(revision.developer_modified),
        "software": revision.software.to_dict() if revision.software else None,
    }


def _diff_mappings(before: Mapping, after: Mapping) -> dict:
    """Added / removed / changed, with both values for anything that moved.

    Both values, not just the new one: a client showing a revision diff has to
    render "length 100 -> 150", and a payload carrying only the new value
    forces it back to the graph for the old one -- which is the traversal
    §15.9 exists to remove.
    """
    before = dict(before or {})
    after = dict(after or {})
    changed = []
    for key in sorted(set(before) & set(after), key=str):
        if before[key] != after[key]:
            changed.append(
                {"name": str(key), "before": _plain(before[key]), "after": _plain(after[key])}
            )
    return {
        "added": {str(k): _plain(after[k]) for k in sorted(set(after) - set(before), key=str)},
        "removed": {str(k): _plain(before[k]) for k in sorted(set(before) - set(after), key=str)},
        "changed": changed,
    }


#: Geometry signature keys `cad.handlers._record` adds to an inventory entry.
#: A revision stored before they existed lacks them; comparing it must not
#: report every body as changed merely because one side carries them.
_INVENTORY_SIGNATURE = ("placement", "bbox", "volume")
#: BUG-963: bodies with more faces than this keep the per-body colour (one boolean per face).
FACE_DIFF_MAX_FACES = 400


def _face_diff(inventory, left_rev, right_rev, left_ancestry, right_ancestry, document=None) -> dict:
    """Per-face status of each changed body at the right revision against the left one (BUG-963).

    Uses the shape snapshots the facade keeps per revision (`revision.model.remember_shapes`).
    An added body that is a feature of a body the left revision had (a Pull, Fillet ... whose
    input it links to) is diffed against that input, named in `against`. A body without both
    snapshots (made outside the facade, or older than the bounded store) is left out and keeps
    the per-body diff. Statuses: unchanged, changed (partly overlaps the old surface) or added
    (new surface).
    """
    try:
        from ..cad.datum_analysis import _face_statuses  # noqa: PLC0415 - needs FoamCAD
        from ..revision.model import recall_shape  # noqa: PLC0415
    except Exception:  # noqa: BLE001 - headless without FoamCAD: no face diff
        return {}
    pairs = [(row["name"], row["name"]) for row in inventory["changed"]]
    for name in inventory["added"]:
        obj = document.getObject(name) if document is not None else None
        base = next((d.Name for d in getattr(obj, "OutList", ()) if d.Name in left_rev.body_inventory), None)
        if base is not None:
            pairs.append((name, base))
    out = {}
    for name, base in pairs:
        before = recall_shape(left_ancestry, base, left_rev.body_inventory.get(base), document)
        after = recall_shape(right_ancestry, name, right_rev.body_inventory.get(name), document)
        if before is None or after is None:
            continue
        try:
            if not after.Faces or max(len(after.Faces), len(before.Faces)) > FACE_DIFF_MAX_FACES:
                continue
            rows = _face_statuses(after, before, 1e-4, 2, "added")
        except Exception:  # noqa: BLE001 - OCC failure on one body: it keeps the body colour
            continue
        statuses = [r["status"] for r in rows]
        out[name] = {"against": base, "faces": statuses, "face_count": len(statuses),
                     "counts": {k: statuses.count(k) for k in ("unchanged", "changed", "added")}}
    return out


def _diff_inventory(before: Mapping, after: Mapping) -> dict:
    """`_diff_mappings` for the body inventory: a placement or shape change is a
    body change (TD-L4-003), and each changed row names the fields that moved.
    """
    before = dict(before or {})
    after = dict(after or {})
    result = _diff_mappings(before, after)
    changed = []
    for row in result["changed"]:
        was, now = before[row["name"]], after[row["name"]]
        if isinstance(was, Mapping) and isinstance(now, Mapping):
            skip = {k for k in _INVENTORY_SIGNATURE if (k in was) != (k in now)}
            fields = sorted(
                k for k in set(was) | set(now)
                if k not in skip and was.get(k) != now.get(k)
            )
            if not fields:
                continue
            row = {**row, "fields": fields}
        changed.append(row)
    result["changed"] = changed
    return result


def _selection_reference(item: Any) -> str:
    """Normalise one provider selection entry to `doc#Object.Sub`.

    FoamCAD's own selection API hands back objects with `DocumentName`,
    `ObjectName`, and `SubElementNames`; a test fixture hands back a string or
    a dict. All three describe the same thing and all three are accepted --
    the alternative is a GUI-shaped adapter in every caller.
    """
    if isinstance(item, Mapping):
        document = str(item.get("document", item.get("DocumentName", "")) or "")
        obj = str(item.get("object", item.get("ObjectName", "")) or "")
        sub = str(item.get("subelement", item.get("SubElementName", "")) or "")
    else:
        document = str(getattr(item, "DocumentName", "") or "")
        obj = str(getattr(item, "ObjectName", "") or "")
        subs = getattr(item, "SubElementNames", None)
        sub = str(subs[0]) if subs else str(getattr(item, "SubElementName", "") or "")
    base = f"{document}#" if document else ""
    return f"{base}{obj}.{sub}" if sub else f"{base}{obj}"


def _subelement_kind(subelement: str) -> str:
    for prefix, kind in (("Face", "face"), ("Edge", "edge"), ("Vertex", "vertex")):
        if subelement.startswith(prefix):
            return kind
    return "object" if not subelement else "other"
