# SPDX-License-Identifier: LGPL-2.1-or-later
"""Truthful certified-scope claims and generated release limitations."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

from .model import ReleaseDataError, digest_value, unique


class LimitationError(ReleaseDataError):
    """A scope claim or limitation is ambiguous or unsafe to publish."""


@dataclass(frozen=True)
class ScopeClaim:
    capability_id: str
    public_name: str
    status: str
    profile: str
    limit_text: str
    evidence_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.capability_id.strip() or not self.public_name.strip():
            raise LimitationError("scope capability identity and public name are required")
        if self.status not in {"certified", "inherited", "preview", "research", "deferred", "unsupported"}:
            raise LimitationError(f"invalid scope status: {self.status}")
        if self.profile not in {"standard", "full", "worker", "all"}:
            raise LimitationError(f"invalid scope profile: {self.profile}")
        if self.status in {"preview", "research", "deferred", "unsupported"} and not self.limit_text.strip():
            raise LimitationError("non-certified scope requires explicit limitation text")
        if self.status == "certified" and not self.evidence_ids:
            raise LimitationError("certified scope requires evidence identifiers")
        unique(self.evidence_ids, what=f"{self.capability_id} evidence ids")


def catalog(claims: Sequence[ScopeClaim], *, candidate_id: str, source_revision: str) -> dict:
    unique((item.capability_id for item in claims), what="scope capabilities")
    failures = []
    for claim in claims:
        if claim.status == "certified" and claim.limit_text.strip().casefold() in {"", "none", "n/a"}:
            continue
        if claim.status == "inherited" and not claim.limit_text.strip():
            failures.append(f"{claim.capability_id}: inherited scope lacks provenance or boundary text")
    body = {"format": "foamcad.scope-catalog", "version": 1, "candidate_id": candidate_id, "source_revision": source_revision, "claims": [asdict(item) for item in sorted(claims, key=lambda item: item.capability_id)], "failures": failures}
    return body | {"catalog_sha256": digest_value(body)}


def render_markdown(scope_catalog: dict) -> str:
    if scope_catalog.get("format") != "foamcad.scope-catalog" or scope_catalog.get("version") != 1:
        raise LimitationError("unsupported scope catalog")
    lines = [
        "# Certified Scope and Known Limitations", "",
        f"Candidate: `{scope_catalog.get('candidate_id', '')}`  ",
        f"Source revision: `{scope_catalog.get('source_revision', '')}`", "",
        "This document is generated from the reviewed capability scope catalog.", "",
    ]
    groups = ("certified", "inherited", "preview", "research", "deferred", "unsupported")
    for status in groups:
        claims = [item for item in scope_catalog.get("claims", []) if item.get("status") == status]
        if not claims:
            continue
        lines.extend([f"## {status.title()}", ""])
        for item in claims:
            line = f"- **{item['public_name']}** (`{item['capability_id']}`, {item['profile']})"
            if item.get("limit_text"):
                line += f": {item['limit_text'].strip()}"
            lines.append(line)
        lines.append("")
    lines.extend(["## Interpretation", "", "Only items under Certified are release-certified for the stated profile. Inherited capabilities retain their upstream or external qualification boundary. Preview, research, deferred, and unsupported items are not Hardened-V1 commitments.", ""])
    return "\n".join(lines)
