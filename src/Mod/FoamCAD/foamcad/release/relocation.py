# SPDX-License-Identifier: LGPL-2.1-or-later
"""Moved-path and non-ASCII runtime relocation qualification."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_value, sha256_text, utc_ns, unique


class RelocationError(ReleaseDataError):
    """A runtime relocation probe is invalid or internally inconsistent."""


@dataclass(frozen=True)
class RelocationCase:
    case_id: str
    path_class: str
    destination_path_sha256: str
    contains_spaces: bool
    contains_non_ascii: bool
    path_length: int
    read_only_parent: bool
    network_location: bool

    def __post_init__(self) -> None:
        if not self.case_id.strip() or self.path_class not in {"short-local", "spaced-local", "unicode-local", "long-local", "read-only-parent", "network"}:
            raise RelocationError("relocation case identity or path class is invalid")
        object.__setattr__(self, "destination_path_sha256", sha256_text(self.destination_path_sha256, field_name="destination path sha256"))
        if self.path_length < 3 or self.path_length > 32767:
            raise RelocationError("relocation path length is outside Windows limits")


@dataclass(frozen=True)
class RelocationObservation:
    observation_id: str
    case_id: str
    candidate_id: str
    source_manifest_sha256: str
    copied_manifest_sha256: str
    gui_exit_code: int
    headless_exit_code: int
    document_roundtrip_sha256: str
    plugin_discovery_sha256: str
    absolute_source_path_leaks: tuple[str, ...]
    writes_outside_allowed_roots: tuple[str, ...]
    started_ns: int
    ended_ns: int

    def __post_init__(self) -> None:
        if not all(item.strip() for item in (self.observation_id, self.case_id, self.candidate_id)):
            raise RelocationError("relocation observation, case, and candidate are required")
        for field in ("source_manifest_sha256", "copied_manifest_sha256", "document_roundtrip_sha256", "plugin_discovery_sha256"):
            object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))
        if self.started_ns < 1 or self.ended_ns < self.started_ns:
            raise RelocationError("relocation timestamps are invalid")


def evaluate(case: RelocationCase, observation: RelocationObservation, *, gui_required: bool = True) -> dict:
    if case.case_id != observation.case_id:
        raise RelocationError("relocation case and observation differ")
    failures = []
    if observation.source_manifest_sha256 != observation.copied_manifest_sha256:
        failures.append("runtime manifest changed during relocation")
    if gui_required and observation.gui_exit_code != 0:
        failures.append(f"relocated GUI exited with {observation.gui_exit_code}")
    if observation.headless_exit_code != 0:
        failures.append(f"relocated headless runtime exited with {observation.headless_exit_code}")
    if observation.absolute_source_path_leaks:
        failures.append("relocated runtime retained absolute source paths")
    if observation.writes_outside_allowed_roots:
        failures.append("relocated runtime wrote outside allowed roots")
    return {"case": asdict(case), "observation": asdict(observation), "failures": failures, "decision": (Decision.PASS if not failures else Decision.FAIL).value}


def campaign(cases: Sequence[RelocationCase], observations: Sequence[RelocationObservation], *, required_classes: Sequence[str] = ("short-local", "spaced-local", "unicode-local", "long-local"), gui_required: bool = True) -> dict:
    unique((item.case_id for item in cases), what="relocation cases")
    unique((item.observation_id for item in observations), what="relocation observations")
    by_id = {item.case_id: item for item in cases}
    results = []
    failures = []
    for observation in observations:
        case = by_id.get(observation.case_id)
        if case is None:
            failures.append(f"observation references unknown case: {observation.case_id}")
            continue
        result = evaluate(case, observation, gui_required=gui_required)
        results.append(result)
        failures.extend(f"{case.case_id}: {item}" for item in result["failures"])
    observed_classes = {result["case"]["path_class"] for result in results}
    missing = sorted(set(required_classes) - observed_classes)
    failures.extend(f"required path class not observed: {item}" for item in missing)
    candidate_ids = {item.candidate_id for item in observations}
    if len(candidate_ids) > 1:
        failures.append("relocation observations cover different candidates")
    body = {"format": "foamcad.relocation-campaign", "version": 1, "required_classes": list(required_classes), "results": results, "failures": failures, "decision": (Decision.PASS if observations and not failures else Decision.FAIL).value, "created_ns": utc_ns()}
    return body | {"campaign_sha256": digest_value(body)}
