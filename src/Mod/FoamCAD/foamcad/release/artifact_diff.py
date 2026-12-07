# SPDX-License-Identifier: LGPL-2.1-or-later
"""Classify differences between independently produced runtime manifests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_value, relative_path, utc_ns


class ArtifactDiffError(ReleaseDataError):
    """A runtime manifest cannot be compared safely."""


@dataclass(frozen=True)
class DifferencePolicy:
    ignored_paths: tuple[str, ...] = ()
    allowed_changed_paths: tuple[str, ...] = ()
    require_same_profile: bool = True
    require_same_revision: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "ignored_paths", tuple(relative_path(item) for item in self.ignored_paths))
        object.__setattr__(self, "allowed_changed_paths", tuple(relative_path(item) for item in self.allowed_changed_paths))
        overlap = set(self.ignored_paths) & set(self.allowed_changed_paths)
        if overlap:
            raise ArtifactDiffError(f"diff paths cannot be ignored and allowed: {sorted(overlap)}")


def _entries(manifest: Mapping) -> dict[str, Mapping]:
    result = {}
    for raw in manifest.get("entries", []):
        try:
            path = relative_path(raw["path"])
            digest = raw["sha256"]
            size = raw["size"]
        except (KeyError, TypeError, ReleaseDataError) as exc:
            raise ArtifactDiffError(f"invalid runtime manifest entry: {exc}") from exc
        key = path.casefold()
        if key in result:
            raise ArtifactDiffError(f"case-folded duplicate runtime entry: {path}")
        result[key] = {"path": path, "sha256": digest, "size": size}
    return result


def compare(left: Mapping, right: Mapping, policy: DifferencePolicy = DifferencePolicy()) -> dict:
    left_entries = _entries(left)
    right_entries = _entries(right)
    ignored = {item.casefold() for item in policy.ignored_paths}
    allowed = {item.casefold() for item in policy.allowed_changed_paths}
    differences = []
    failures = []
    if policy.require_same_profile and left.get("profile") != right.get("profile"):
        failures.append("build profiles differ")
    if policy.require_same_revision and left.get("source_revision") != right.get("source_revision"):
        failures.append("source revisions differ")
    for key in sorted(set(left_entries) | set(right_entries)):
        if key in ignored:
            continue
        before = left_entries.get(key)
        after = right_entries.get(key)
        if before == after:
            continue
        kind = "added" if before is None else "removed" if after is None else "changed"
        path = (before or after)["path"]
        accepted = key in allowed and kind == "changed"
        differences.append({"path": path, "kind": kind, "left": before, "right": after, "accepted": accepted})
        if not accepted:
            failures.append(f"unapproved {kind} artifact: {path}")
    body = {"format": "foamcad.artifact-diff", "version": 1, "left_manifest_sha256": left.get("manifest_sha256", ""), "right_manifest_sha256": right.get("manifest_sha256", ""), "policy": {"ignored_paths": list(policy.ignored_paths), "allowed_changed_paths": list(policy.allowed_changed_paths), "require_same_profile": policy.require_same_profile, "require_same_revision": policy.require_same_revision}, "differences": differences, "failures": failures, "decision": (Decision.PASS if not failures else Decision.FAIL).value, "created_ns": utc_ns()}
    return body | {"comparison_sha256": digest_value(body)}
