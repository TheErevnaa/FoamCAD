# SPDX-License-Identifier: LGPL-2.1-or-later
"""Design-point results and the study provenance chain (§18.5, §17.3, Gate H).

§18.5 ends "a report generator reports results", and a report is only worth reading if
every number in it can be traced back to the exact geometry it describes. That
chain is: report -> study result -> design point -> publication -> manifest
semantics hash -> revision -> parameter values. This module carries it.

**The honesty field is not decoration.** `StudyResult.downstream` records which
consumers answered, and every consumer record must declare `is_test_double`.
A record that does not is refused -- `collect` raises rather than defaulting,
because a default of `False` would let a double's answer be filed as a real
product's, and a default of `True` would eventually mislabel a real one. The
serialised result then carries `downstream_evidence_class`, which is
`"double-backed"` whenever any consumer was a double. At the time of writing
every consumer in this repository is a double and there is no code path that
produces `"real"` from anything shipped here; that is a statement about the
world, not about this module's ambition.

Pure. No clock: a result that embedded a timestamp could not be compared
byte-for-byte across two runs of the same schedule, and §20.5 wants exactly
that comparison to be possible.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class ResultError(RuntimeError):
    """A result could not be recorded as claimed."""


class PointStatus(str, Enum):
    """What became of one design point (§18.5).

    The vocabulary follows §18.5's own flow. `REFUSED` and `BLOCKED` are
    deliberately separate: a refused point never ran (the space screened it),
    a blocked point ran and was stopped. Collapsing them would hide whether a
    study was mis-specified or the geometry misbehaved.
    """

    #: Screened out before execution (§14.5 arithmetic).
    REFUSED = "refused"
    #: Ran, and was stopped before publication (§18.5 "reject ambiguous or
    #: invalid point"; FC8 criterion 2).
    BLOCKED = "blocked"
    #: Ran and validated, but the study did not ask for a publication.
    VALIDATED = "validated"
    #: Ran, validated, and produced a geometry package (§18.5 "publish valid
    #: geometry revision").
    PUBLISHED = "published"
    #: The executor itself failed -- not the geometry's verdict.
    ERROR = "error"


#: Statuses under which a point produced geometry a downstream product may
#: legitimately consume. Everything else must never reach the mesher (FC8
#: exit criterion 3).
DOWNSTREAM_ELIGIBLE: frozenset = frozenset({PointStatus.PUBLISHED})


@dataclass
class PointResult:
    """One design point's outcome, with everything needed to defend it later."""

    point_id: str
    index: int
    values: dict = field(default_factory=dict)
    status: PointStatus = PointStatus.ERROR

    #: Why a BLOCKED or REFUSED point did not proceed. Plural: a point that
    #: broke four rules is reported once with four reasons.
    reasons: tuple = ()
    #: Blocking rule IDs, stable across releases so a study can aggregate.
    codes: tuple = ()

    revision_id: str = ""
    parent_revision_before: str = ""
    parent_revision_after: str = ""
    publication_id: str = ""
    package_dir: str = ""
    manifest_semantics_hash: str = ""

    isolation: str = ""
    rolled_back: bool = False
    steps: tuple = ()
    warnings: tuple = ()
    critical_regions: dict = field(default_factory=dict)
    measurements: dict = field(default_factory=dict)

    @property
    def parent_untouched(self) -> bool:
        """§3.12: did the parent revision survive this point unchanged?

        The property the single-writer rule is *for*. Reported, never
        assumed: a runner that asserted this instead of measuring it would
        pass on the day the isolation broke.
        """
        return self.parent_revision_before == self.parent_revision_after

    @property
    def eligible_for_downstream(self) -> bool:
        return self.status in DOWNSTREAM_ELIGIBLE

    def to_dict(self) -> dict:
        return {
            "point_id": self.point_id,
            "index": self.index,
            "values": dict(self.values),
            "status": self.status.value,
            "reasons": list(self.reasons),
            "codes": list(self.codes),
            "revision_id": self.revision_id,
            "parent_revision_before": self.parent_revision_before,
            "parent_revision_after": self.parent_revision_after,
            "parent_untouched": self.parent_untouched,
            "publication_id": self.publication_id,
            "package_dir": self.package_dir,
            "manifest_semantics_hash": self.manifest_semantics_hash,
            "isolation": self.isolation,
            "rolled_back": self.rolled_back,
            "eligible_for_downstream": self.eligible_for_downstream,
            "steps": [dict(s) for s in self.steps],
            "warnings": list(self.warnings),
            "critical_regions": dict(self.critical_regions),
            "measurements": dict(self.measurements),
        }


@dataclass
class StudyResult:
    """Every point's outcome plus the provenance a report has to cite."""

    study_id: str = "study"
    space: dict = field(default_factory=dict)
    schedule: dict = field(default_factory=dict)
    points: list = field(default_factory=list)
    #: Consumer records, each declaring `is_test_double` (see the module
    #: docstring -- this is the field that keeps a double's evidence labelled).
    downstream: list = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.points)

    def __iter__(self):
        return iter(self.points)

    def by_status(self, status: PointStatus) -> list:
        return [p for p in self.points if p.status is status]

    @property
    def published(self) -> list:
        return self.by_status(PointStatus.PUBLISHED)

    @property
    def blocked(self) -> list:
        return self.by_status(PointStatus.BLOCKED)

    @property
    def all_parents_untouched(self) -> bool:
        return all(p.parent_untouched for p in self.points)

    @property
    def double_backed(self) -> bool:
        """True when any recorded consumer was a test double.

        Defaults to True when nothing answered at all, because "no downstream
        evidence" must never serialise as "real downstream evidence".
        """
        if not self.downstream:
            return True
        return any(bool(c.get("is_test_double")) for c in self.downstream)

    def record_consumer(self, record: dict) -> None:
        """Attach one downstream consumer's answer.

        Refuses a record that does not say what it is. There is no safe
        default: `False` would file a double's output as a product's, and
        `True` would eventually mislabel a real integration. The only correct
        behaviour is to make the caller state it.
        """
        if not isinstance(record, dict):
            raise ResultError(
                f"a consumer record is an object, got {type(record).__name__}"
            )
        if "is_test_double" not in record:
            raise ResultError(
                "a downstream consumer record must declare 'is_test_double'. "
                "There is no default: an unlabelled record would let a test "
                "double's answer be read later as real-product evidence, "
                "which is the one thing this field exists to prevent."
            )
        if not record.get("consumer"):
            raise ResultError(
                "a downstream consumer record must name its consumer"
            )
        self.downstream.append(dict(record))

    def counts(self) -> dict:
        counts = {status.value: 0 for status in PointStatus}
        for point in self.points:
            counts[point.status.value] += 1
        return counts

    def to_dict(self) -> dict:
        return {
            "contract": "foamcad-study-result",
            "schema_version": "0.1.0",
            "study_id": self.study_id,
            # Same defect provenance_chain had: these are DesignSpace and
            # Schedule objects, not mappings, so dict() raised TypeError and
            # a study could never serialise itself.
            "space": _as_payload(self.space),
            "schedule": _as_payload(self.schedule),
            "points": [p.to_dict() for p in self.points],
            "counts": self.counts(),
            "all_parents_untouched": self.all_parents_untouched,
            "downstream": [dict(c) for c in self.downstream],
            # The honesty fields. See the module docstring.
            "downstream_evidence_class": (
                "double-backed" if self.double_backed else "real"
            ),
            "real_downstream_integration": not self.double_backed,
            "evidence_note": (
                "Downstream consumers (mesher, solver, study driver, "
                "report generator) are not part of this repository. Any consumer "
                "recorded here is a labelled test double and this artifact is "
                "NOT evidence of real downstream integration."
                if self.double_backed
                else ""
            ),
        }


def _as_payload(value) -> dict:
    """Serialise a contract object, accepting one already in dict form."""
    if hasattr(value, "to_dict"):
        return value.to_dict()
    return dict(value or {})


def _contract_of(space) -> dict:
    """The parameter half of the chain, from a DesignSpace or its dict form.

    Accepts either because `StudyResult` may be rebuilt from a serialized
    record, where `space` is already a plain mapping.
    """
    payload = space.to_dict() if hasattr(space, "to_dict") else dict(space or {})
    provenance = payload.get("provenance") or {}
    return {
        "revision": provenance.get("revision", ""),
        "document": provenance.get("document", ""),
        "parameters": [
            variable.get("export_name", "")
            for variable in payload.get("variables", ())
        ],
    }


def provenance_chain(point: PointResult, study: StudyResult) -> dict:
    """The chain a report cites, assembled in one place (§17.3, Gate H).

    Every link is a value some artifact on disk also carries, so a reader can
    verify the chain rather than trust it: the package manifest carries the
    publication ID and the semantics hash, the revision graph carries the
    revision, and the study contract carries the parameter identities.
    """
    return {
        "study_id": study.study_id,
        "point_id": point.point_id,
        "design_values": dict(point.values),
        "revision_id": point.revision_id,
        "publication_id": point.publication_id,
        "manifest_semantics_hash": point.manifest_semantics_hash,
        "package_dir": point.package_dir,
        # `space` is a DesignSpace, not the dict its to_dict() produces. This
        # read it as a mapping, so provenance_chain raised TypeError on every
        # real study -- the one function a report has to call to cite anything.
        "parameter_contract": _contract_of(study.space),
        "downstream_evidence_class": (
            "double-backed" if study.double_backed else "real"
        ),
    }
