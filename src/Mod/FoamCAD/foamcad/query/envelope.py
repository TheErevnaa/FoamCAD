# SPDX-License-Identifier: LGPL-2.1-or-later
"""Query and result envelopes for the read side (Architecture Contract A.6).

Master Plan §15.9:

    Clients must not need to traverse arbitrary FoamCAD internals to build
    their UI or agent context.

The command side has `Command`/`CommandResult` (`facade/envelope.py`); this is
the same idea for reads, and the symmetry is deliberate. A GUI panel, a CLI
report, and an agent's context builder should differ in what they *render*, not
in how they ask.

Three things a read envelope must do that a naive `def query(name)` does not:

1. **Say who is asking.** §15.5 holds automation to a stricter standard than a
   human, and that is as true of reads as of writes: an agent may legitimately
   be denied a query whose answer it would act on unattended. So `Actor` and
   `Source` are fields here exactly as they are on `Command`.
2. **Refuse legibly.** A query that cannot be answered must say *why* in a form
   a caller can branch on -- "no document is bound" and "you may not ask this"
   are different situations with different fixes, and a bare `None` or a raised
   `KeyError` collapses them. Hence `RefusalReason`.
3. **Version its answer.** §15.9 read models are consumed by mesher-side and
   agent code that ships on its own schedule. A payload with no schema version
   is a payload nobody can safely evolve, so `model_version` is mandatory and
   lives inside the payload rather than beside it.

Nothing here imports FoamCAD, and nothing here mutates: a query envelope that
could mutate would make §15.9's "read models" a naming convention rather than a
guarantee.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping

from ..facade.envelope import Actor, Source
from ..semantic.ids import SemanticId

#: Schema version of the *envelope* -- the `model`/`model_version`/`provenance`
#: frame every read model shares. Individual models version themselves
#: independently (see `read_models.MODEL_VERSIONS`), so one model can evolve
#: without renumbering the other ten.
ENVELOPE_VERSION = 1


class QueryError(RuntimeError):
    """A read model could not be produced.

    Distinct from a refusal. A refusal is an answer -- "you may not ask that",
    "nothing is bound" -- and travels back inside a `QueryResult`. A QueryError
    means the read itself broke, which the dispatcher converts into a FAILED
    result so that a client's error path is the same shape as its success path.
    """


class Refused(QueryError):
    """A read model declined to answer, with a reason the caller can act on.

    Raised inside a read model when the *subject* is the problem -- an object
    that is not in the document, a revision that is in no graph, a parameter
    that is missing. Preconditions that are properties of the *binding* (no
    document, no provider) are declared on the query spec and refused by the
    dispatcher before a model runs, so a model never has to check them.

    An exception rather than a return value because a read model composes: a
    helper three calls deep that cannot resolve a reference must be able to
    stop the whole answer, and threading a sentinel back through every caller
    is how half of them come to forget.
    """

    def __init__(self, reason: "RefusalReason", message: str, remedy: str = ""):
        self.refusal = Refusal(reason=reason, message=message, remedy=remedy)
        super().__init__(message)


class QueryStatus(str, Enum):
    """Terminal outcome of one query.

    Deliberately flat, unlike `LifecycleState`. §15.2's lifecycle exists
    because a mutation passes through states in which it can be cancelled,
    rolled back, or sent to review; a read has none of those, and inventing
    them here would be ceremony that implies guarantees reads do not make.
    """

    ANSWERED = "ANSWERED"
    REFUSED = "REFUSED"
    FAILED = "FAILED"

    @property
    def is_answer(self) -> bool:
        return self is QueryStatus.ANSWERED


class RefusalReason(str, Enum):
    """Why a query was refused (§15.9, §15.6).

    Each value is a distinct thing the caller can *do something about*, which
    is the test for whether a reason deserves to exist. "The document is not
    bound" is fixed by binding a document; "you may not ask this" is fixed by
    asking as a different actor or not at all; they must not share a code.
    """

    #: No such query. The catalog is the authority (§15.6: discover, do not
    #: hardcode).
    UNKNOWN_QUERY = "unknown_query"
    #: The actor may not ask this query (§15.5).
    NOT_PERMITTED = "not_permitted"
    #: The query needs a document and none is bound. Common and benign: a
    #: Worker profile answering capability questions has no document at all.
    NO_DOCUMENT = "no_document"
    #: The query needs an external service (selection, publications,
    #: downstream, jobs) that this runtime has not provided.
    NO_PROVIDER = "no_provider"
    #: A required parameter is missing or malformed.
    BAD_REQUEST = "bad_request"
    #: The subject exists in no revision, region table, or document.
    NOT_FOUND = "not_found"


@dataclass(frozen=True)
class Provenance:
    """Document and revision identity for one read model (§15.9, §16.2).

    §15.9's read models are the context an agent reasons over and the evidence
    a reviewer reads. Both are worthless undated: "twelve regions are valid"
    means nothing without *which revision of which document*, and a client that
    caches an answer needs the identity to know when to drop it.

    Deliberately carries no wall-clock timestamp. §20.5 targets byte-identical
    output for repeated processing of the same revision, and a `generated_at`
    field would break that for every model at once while adding nothing a
    revision ID does not already say.
    """

    document: str = ""
    revision: str = ""
    parent_revision: str | None = None
    head_revision: str = ""
    #: True when `revision` is the graph head. A client rendering a historical
    #: revision must be able to tell without comparing strings it may have
    #: truncated for display.
    is_head: bool = True

    def to_dict(self) -> dict:
        return {
            "document": self.document,
            "revision": self.revision,
            "parent_revision": self.parent_revision,
            "head_revision": self.head_revision,
            "is_head": self.is_head,
        }


@dataclass(frozen=True)
class Refusal:
    """A refused query, as data (§15.9).

    `remedy` is not decoration. §27 names "capability is visible but
    uncertified" as a live risk, and the read-side version of that risk is a
    client that receives a refusal, cannot tell whether it is permanent, and
    either retries forever or hides the feature. Saying what would make the
    query answerable removes the guesswork.
    """

    reason: RefusalReason
    message: str
    remedy: str = ""

    def to_dict(self) -> dict:
        return {
            "reason": self.reason.value,
            "message": self.message,
            "remedy": self.remedy,
        }


@dataclass(frozen=True)
class Query:
    """A request to read product state (Contract A.6).

    Frozen, like `Command`, and for the same reason: a request that mutates
    itself between permission check and execution cannot be reasoned about.

    There is no `expected_revision`. Optimistic concurrency is a property of
    writes; a read that failed because the head moved would be a read that
    fails constantly and tells the caller nothing. `as_of` instead names the
    revision to read, defaulting to the head, and the answer's provenance
    always states which revision was actually used.
    """

    query_id: str
    actor: Actor
    source: Source
    params: Mapping[str, Any] = field(default_factory=dict)
    as_of: SemanticId | None = None
    request_id: str = ""

    def to_dict(self) -> dict:
        return {
            "query_id": self.query_id,
            "actor": self.actor.value,
            "source": self.source.value,
            "params": {k: _scalar(v) for k, v in sorted(self.params.items())},
            "as_of": str(self.as_of) if self.as_of else None,
            "request_id": self.request_id,
        }


@dataclass(frozen=True)
class QueryResult:
    """The outcome of one query (Contract A.6).

    `payload` is a plain dict, always -- never a live object from the document
    or the region table. §15.9 read models exist so a client can build its UI
    from product state; handing back the product state itself would let a
    careless client mutate the model through its own read model, which is the
    one failure this package must make impossible.
    """

    status: QueryStatus
    query_id: str
    model: str = ""
    model_version: int = 0
    payload: dict = field(default_factory=dict)
    provenance: Provenance | None = None
    refusal: Refusal | None = None
    warnings: list[str] = field(default_factory=list)
    message: str = ""

    @property
    def answered(self) -> bool:
        return self.status is QueryStatus.ANSWERED

    @property
    def refused(self) -> bool:
        return self.status is QueryStatus.REFUSED

    @property
    def failed(self) -> bool:
        return self.status is QueryStatus.FAILED

    def to_dict(self) -> dict:
        return {
            "envelope_version": ENVELOPE_VERSION,
            "status": self.status.value,
            "query_id": self.query_id,
            "model": self.model,
            "model_version": self.model_version,
            "payload": self.payload,
            "provenance": self.provenance.to_dict() if self.provenance else None,
            "refusal": self.refusal.to_dict() if self.refusal else None,
            "warnings": list(self.warnings),
            "message": self.message,
        }


def _scalar(value: Any) -> Any:
    """Reduce a query parameter to something JSON can hold.

    Query parameters are identifiers, names, and flags -- not dimensioned
    values -- so unlike `Command.params` there is no `Quantity` to unwrap and
    no bare-float rule to enforce. §A.3's unit discipline guards geometry;
    asking which faces belong to `surfreg_...` creates none.
    """
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_scalar(v) for v in value]
    if isinstance(value, Mapping):
        return {str(k): _scalar(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    return str(value)
