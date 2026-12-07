# SPDX-License-Identifier: LGPL-2.1-or-later
"""Formal review packet completeness and disposition tracking."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_value, identifier, sha256_text, utc_ns, unique


class ReviewError(ReleaseDataError):
    """Formal review packet or disposition is invalid."""


class Disposition(str, Enum):
    OPEN = "open"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    CHANGES_REQUIRED = "changes-required"


@dataclass(frozen=True)
class ReviewInput:
    input_id: str
    title: str
    artifact_sha256: str
    required: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "input_id", identifier(self.input_id))
        object.__setattr__(self, "artifact_sha256", sha256_text(self.artifact_sha256))
        if not self.title.strip():
            raise ReviewError("review input title is required")


@dataclass(frozen=True)
class ReviewQuestion:
    question_id: str
    prompt: str
    blocking: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "question_id", identifier(self.question_id))
        if not self.prompt.strip():
            raise ReviewError("review question prompt is required")


@dataclass(frozen=True)
class ReviewPacket:
    packet_id: str
    review_type: str
    candidate_sha256: str
    inputs: tuple[ReviewInput, ...]
    questions: tuple[ReviewQuestion, ...]
    reviewer_role: str
    created_ns: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "packet_id", identifier(self.packet_id))
        object.__setattr__(self, "candidate_sha256", sha256_text(self.candidate_sha256))
        if self.review_type not in {"security", "confidentiality", "extensions", "licensing", "architecture", "quality", "product", "release"}:
            raise ReviewError("unknown formal review type")
        unique((item.input_id for item in self.inputs), what="review inputs")
        unique((item.question_id for item in self.questions), what="review questions")
        if not self.inputs or not self.questions or not self.reviewer_role.strip() or self.created_ns <= 0:
            raise ReviewError("review packet is incomplete")

    @property
    def packet_sha256(self) -> str:
        return digest_value(asdict(self))


@dataclass(frozen=True)
class ReviewAnswer:
    question_id: str
    disposition: Disposition
    rationale: str
    evidence_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "question_id", identifier(self.question_id))
        if not self.rationale.strip():
            raise ReviewError("review answer rationale is required")
        object.__setattr__(self, "evidence_ids", unique(self.evidence_ids, what="review answer evidence"))
        if self.disposition is Disposition.ACCEPTED and not self.evidence_ids:
            raise ReviewError("accepted review answer requires evidence")


@dataclass(frozen=True)
class ReviewRecord:
    review_id: str
    packet_sha256: str
    candidate_sha256: str
    reviewer_id: str
    reviewer_role: str
    answers: tuple[ReviewAnswer, ...]
    signed_record_sha256: str
    reviewed_ns: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "review_id", identifier(self.review_id))
        for field in ("packet_sha256", "candidate_sha256", "signed_record_sha256"):
            object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))
        object.__setattr__(self, "reviewer_id", identifier(self.reviewer_id))
        unique((item.question_id for item in self.answers), what="review answers")
        if not self.reviewer_role.strip() or self.reviewed_ns <= 0:
            raise ReviewError("review identity, role, and time are required")


def evaluate(packet: ReviewPacket, record: ReviewRecord) -> dict:
    failures = []
    if record.packet_sha256 != packet.packet_sha256:
        failures.append("review packet digest mismatch")
    if record.candidate_sha256 != packet.candidate_sha256:
        failures.append("review candidate digest mismatch")
    if record.reviewer_role != packet.reviewer_role:
        failures.append("reviewer role does not satisfy packet")
    if record.reviewed_ns < packet.created_ns:
        failures.append("review predates packet")
    expected = {item.question_id: item for item in packet.questions}
    actual = {item.question_id: item for item in record.answers}
    for missing in sorted(set(expected) - set(actual)):
        failures.append(f"review question unanswered: {missing}")
    for extra in sorted(set(actual) - set(expected)):
        failures.append(f"unexpected review answer: {extra}")
    for question_id in sorted(set(expected) & set(actual)):
        question = expected[question_id]
        answer = actual[question_id]
        if question.blocking and answer.disposition is not Disposition.ACCEPTED:
            failures.append(f"blocking review question is {answer.disposition.value}: {question_id}")
    return {
        "format": "foamcad.formal-review-evaluation",
        "version": 1,
        "packet_id": packet.packet_id,
        "review_id": record.review_id,
        "review_type": packet.review_type,
        "failures": failures,
        "decision": (Decision.PASS if not failures else Decision.FAIL).value,
        "evaluated_ns": utc_ns(),
    }


def campaign(packets: Sequence[ReviewPacket], records: Sequence[ReviewRecord]) -> dict:
    unique((item.packet_id for item in packets), what="review packets")
    unique((item.review_id for item in records), what="review records")
    by_digest = {item.packet_sha256: item for item in packets}
    results = []
    failures = []
    passed_types = set()
    for record in records:
        packet = by_digest.get(record.packet_sha256)
        if packet is None:
            failures.append(f"{record.review_id}: unknown review packet")
            continue
        result = evaluate(packet, record)
        results.append(result)
        if result["decision"] == "pass":
            passed_types.add(packet.review_type)
    required = {"security", "confidentiality", "extensions", "licensing", "architecture", "quality", "product", "release"}
    for missing in sorted(required - passed_types):
        failures.append(f"formal review missing: {missing}")
    body = {
        "format": "foamcad.formal-review-campaign",
        "version": 1,
        "packets": [asdict(item) | {"packet_sha256": item.packet_sha256} for item in packets],
        "records": [asdict(item) for item in records],
        "results": results,
        "failures": failures,
        "decision": (Decision.PASS if not failures else Decision.INCOMPLETE).value,
        "created_ns": utc_ns(),
    }
    return body | {"campaign_sha256": digest_value(body)}
