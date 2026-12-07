# SPDX-License-Identifier: LGPL-2.1-or-later
"""Executable clean-install tutorial definitions and rehearsal evaluation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_value, identifier, sha256_text, utc_ns, unique


class TutorialError(ReleaseDataError):
    """Tutorial definition or rehearsal evidence is invalid."""


@dataclass(frozen=True)
class TutorialStep:
    step_id: str
    instruction: str
    expected: str
    assertion_ids: tuple[str, ...]
    destructive: bool = False
    recovery: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "step_id", identifier(self.step_id))
        if not self.instruction.strip() or not self.expected.strip():
            raise TutorialError("tutorial instruction and expected outcome are required")
        object.__setattr__(self, "assertion_ids", unique(self.assertion_ids, what="tutorial assertions"))
        if not self.assertion_ids:
            raise TutorialError("tutorial step requires machine-verifiable assertions")
        if self.destructive and not self.recovery.strip():
            raise TutorialError("destructive tutorial step requires recovery instructions")


@dataclass(frozen=True)
class Tutorial:
    tutorial_id: str
    title: str
    audience: str
    prerequisites: tuple[str, ...]
    steps: tuple[TutorialStep, ...]
    clean_install_required: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "tutorial_id", identifier(self.tutorial_id))
        if not self.title.strip() or not self.audience.strip():
            raise TutorialError("tutorial title and audience are required")
        unique((item.step_id for item in self.steps), what="tutorial steps")
        if not self.steps:
            raise TutorialError("tutorial requires steps")

    @property
    def tutorial_sha256(self) -> str:
        return digest_value(asdict(self))


@dataclass(frozen=True)
class TutorialAssertion:
    assertion_id: str
    passed: bool
    detail: str
    evidence_sha256: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "assertion_id", identifier(self.assertion_id))
        object.__setattr__(self, "evidence_sha256", sha256_text(self.evidence_sha256))
        if not self.detail.strip():
            raise TutorialError("tutorial assertion detail is required")


@dataclass(frozen=True)
class TutorialRehearsal:
    rehearsal_id: str
    tutorial_sha256: str
    candidate_id: str
    environment_id: str
    clean_install: bool
    operator_id: str
    assertions: tuple[TutorialAssertion, ...]
    started_ns: int
    ended_ns: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "rehearsal_id", identifier(self.rehearsal_id))
        object.__setattr__(self, "tutorial_sha256", sha256_text(self.tutorial_sha256))
        for field in ("candidate_id", "environment_id", "operator_id"):
            object.__setattr__(self, field, identifier(getattr(self, field)))
        unique((item.assertion_id for item in self.assertions), what="tutorial rehearsal assertions")
        if self.started_ns <= 0 or self.ended_ns < self.started_ns:
            raise TutorialError("tutorial rehearsal time range is invalid")


def evaluate(tutorial: Tutorial, rehearsal: TutorialRehearsal) -> dict:
    failures = []
    if rehearsal.tutorial_sha256 != tutorial.tutorial_sha256:
        failures.append("tutorial digest mismatch")
    if tutorial.clean_install_required and not rehearsal.clean_install:
        failures.append("tutorial was not rehearsed from a clean installation")
    expected = {assertion for step in tutorial.steps for assertion in step.assertion_ids}
    actual = {item.assertion_id for item in rehearsal.assertions}
    for missing in sorted(expected - actual):
        failures.append(f"tutorial assertion missing: {missing}")
    for extra in sorted(actual - expected):
        failures.append(f"unexpected tutorial assertion: {extra}")
    for assertion in rehearsal.assertions:
        if not assertion.passed:
            failures.append(f"tutorial assertion failed: {assertion.assertion_id}")
    return {
        "tutorial_id": tutorial.tutorial_id,
        "rehearsal_id": rehearsal.rehearsal_id,
        "failures": failures,
        "decision": (Decision.PASS if not failures else Decision.FAIL).value,
    }


def campaign(tutorials: Sequence[Tutorial], rehearsals: Sequence[TutorialRehearsal]) -> dict:
    unique((item.tutorial_id for item in tutorials), what="tutorials")
    unique((item.rehearsal_id for item in rehearsals), what="tutorial rehearsals")
    by_digest = {item.tutorial_sha256: item for item in tutorials}
    results = []
    failures = []
    covered = set()
    for rehearsal in rehearsals:
        tutorial = by_digest.get(rehearsal.tutorial_sha256)
        if tutorial is None:
            failures.append(f"{rehearsal.rehearsal_id}: unknown tutorial digest")
            continue
        result = evaluate(tutorial, rehearsal)
        results.append(result)
        if result["decision"] == "pass":
            covered.add(tutorial.tutorial_id)
    for missing in sorted({item.tutorial_id for item in tutorials} - covered):
        failures.append(f"tutorial lacks passing rehearsal: {missing}")
    body = {
        "format": "foamcad.tutorial-campaign",
        "version": 1,
        "tutorials": [asdict(item) | {"tutorial_sha256": item.tutorial_sha256} for item in tutorials],
        "rehearsals": [asdict(item) for item in rehearsals],
        "results": results,
        "failures": failures,
        "decision": (Decision.PASS if tutorials and not failures else Decision.INCOMPLETE).value,
        "created_ns": utc_ns(),
    }
    return body | {"campaign_sha256": digest_value(body)}


def default_tutorials() -> tuple[Tutorial, ...]:
    return (
        Tutorial("TUT.INSTALL", "Install and launch FoamCAD", "new user", ("signed installer",), (
            TutorialStep("install.verify", "Verify installer signature and start installation.", "Signature and timestamp are valid.", ("signature.valid",)),
            TutorialStep("install.choose", "Choose a non-default installation directory.", "Installer respects the selected directory.", ("path.selected",)),
            TutorialStep("install.launch", "Launch FoamCAD from the installed shortcut.", "Curated workspace opens without build-tree dependencies.", ("launch.success", "workspace.curated")),
        )),
        Tutorial("TUT.MODEL", "Create and save a certified model", "CAD user", ("clean install",), (
            TutorialStep("model.create", "Create a certified primitive and feature.", "Model recomputes without errors.", ("model.valid",)),
            TutorialStep("model.name", "Assign semantic surface and volume names.", "Required regions are valid and unique.", ("names.valid",)),
            TutorialStep("model.save", "Save, close, and reopen the document.", "Semantic identities and geometry persist.", ("save.persisted",)),
        )),
        Tutorial("TUT.RECOVERY", "Recover an interrupted document", "support operator", ("autosave enabled",), (
            TutorialStep("recovery.interrupt", "Terminate the application after a new autosave generation.", "Original document remains unchanged.", ("original.unchanged",), True, "Restart FoamCAD and use recovery discovery."),
            TutorialStep("recovery.discover", "Restart and inspect recovery candidates.", "The newest valid candidate is classified recoverable.", ("candidate.recoverable",)),
            TutorialStep("recovery.restore", "Restore to a new path and validate the document.", "Restored document opens and passes structural checks.", ("restore.valid", "backup.preserved")),
        )),
    )
