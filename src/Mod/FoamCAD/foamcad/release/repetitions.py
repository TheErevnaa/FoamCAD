# SPDX-License-Identifier: LGPL-2.1-or-later
"""Full-corpus repetition identity and nondeterminism comparison."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_value, identifier, revision_text, sha256_text, utc_ns, unique


class RepetitionError(ReleaseDataError):
    """Corpus repetition record is incomplete or incomparable."""


@dataclass(frozen=True)
class CheckObservation:
    check_id: str
    decision: Decision
    assertions_passed: int
    assertions_failed: int
    contract_sha256: str
    artifact_sha256: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "check_id", identifier(self.check_id))
        for field in ("contract_sha256", "artifact_sha256"):
            object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))
        if self.assertions_passed < 0 or self.assertions_failed < 0:
            raise RepetitionError("assertion counts cannot be negative")


@dataclass(frozen=True)
class CorpusRepetition:
    repetition_id: str
    candidate_id: str
    source_revision: str
    source_clean: bool
    host_id: str
    root_id: str
    corpus_sha256: str
    checks: tuple[CheckObservation, ...]
    started_ns: int
    ended_ns: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "repetition_id", identifier(self.repetition_id))
        object.__setattr__(self, "candidate_id", identifier(self.candidate_id))
        object.__setattr__(self, "source_revision", revision_text(self.source_revision))
        for field in ("host_id", "root_id"):
            object.__setattr__(self, field, identifier(getattr(self, field)))
        object.__setattr__(self, "corpus_sha256", sha256_text(self.corpus_sha256))
        unique((item.check_id for item in self.checks), what="repetition checks")
        if not self.checks or self.started_ns <= 0 or self.ended_ns < self.started_ns:
            raise RepetitionError("repetition checks and time range are required")

    @property
    def contract_root_sha256(self) -> str:
        return digest_value([(item.check_id, item.contract_sha256) for item in self.checks])


def evaluate(repetitions: Sequence[CorpusRepetition], *, minimum: int = 3) -> dict:
    unique((item.repetition_id for item in repetitions), what="corpus repetitions")
    failures = []
    nondeterminism = []
    if len(repetitions) < minimum:
        failures.append(f"needs {minimum} repetitions, has {len(repetitions)}")
    if repetitions:
        reference = repetitions[0]
        expected_checks = [item.check_id for item in reference.checks]
        reference_contracts = {item.check_id: item.contract_sha256 for item in reference.checks}
        reference_artifacts = {item.check_id: item.artifact_sha256 for item in reference.checks}
        for item in repetitions:
            if item.candidate_id != reference.candidate_id:
                failures.append(f"{item.repetition_id}: candidate differs")
            if item.source_revision != reference.source_revision:
                failures.append(f"{item.repetition_id}: source revision differs")
            if item.corpus_sha256 != reference.corpus_sha256:
                failures.append(f"{item.repetition_id}: corpus digest differs")
            if not item.source_clean:
                failures.append(f"{item.repetition_id}: source was dirty")
            if [check.check_id for check in item.checks] != expected_checks:
                failures.append(f"{item.repetition_id}: check sequence differs")
            for check in item.checks:
                if check.decision is not Decision.PASS or check.assertions_failed:
                    failures.append(f"{item.repetition_id}/{check.check_id}: check failed")
                if reference_contracts.get(check.check_id) != check.contract_sha256:
                    nondeterminism.append(f"{item.repetition_id}/{check.check_id}: contract differs")
                if reference_artifacts.get(check.check_id) != check.artifact_sha256:
                    nondeterminism.append(f"{item.repetition_id}/{check.check_id}: artifact differs")
    if nondeterminism:
        failures.append("corpus repetitions are nondeterministic")
    candidate_id = repetitions[0].candidate_id if repetitions else "unknown"
    source_revision = repetitions[0].source_revision if repetitions else "unknown"
    body = {
        "format": "foamcad.corpus-repetitions",
        "version": 1,
        "candidate_id": candidate_id,
        "source_revision": source_revision,
        "minimum_repetitions": minimum,
        "repetitions": [asdict(item) | {"contract_root_sha256": item.contract_root_sha256} for item in repetitions],
        "nondeterminism": nondeterminism,
        "failures": failures,
        "decision": (Decision.PASS if repetitions and not failures else Decision.INCOMPLETE).value,
        "created_ns": utc_ns(),
    }
    return body | {"campaign_sha256": digest_value(body)}
