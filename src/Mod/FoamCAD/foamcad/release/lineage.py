# SPDX-License-Identifier: LGPL-2.1-or-later
"""Candidate artifact derivation graph and provenance completeness checks."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_value, sha256_text, utc_ns, unique


class LineageError(ReleaseDataError):
    """Artifact lineage is ambiguous, cyclic, or disconnected."""


@dataclass(frozen=True)
class LineageNode:
    node_id: str
    kind: str
    sha256: str
    candidate_id: str
    source_revision: str
    producer_id: str
    created_ns: int
    external: bool = False

    def __post_init__(self) -> None:
        if not all(item.strip() for item in (self.node_id, self.kind, self.candidate_id, self.source_revision, self.producer_id)):
            raise LineageError("lineage node identity, kind, candidate, revision, and producer are required")
        object.__setattr__(self, "sha256", sha256_text(self.sha256, field_name="lineage node sha256"))
        if self.created_ns < 1:
            raise LineageError("lineage node creation time must be positive")


@dataclass(frozen=True)
class Derivation:
    derivation_id: str
    input_node_ids: tuple[str, ...]
    output_node_id: str
    operation: str
    recipe_sha256: str
    toolchain_sha256: str

    def __post_init__(self) -> None:
        if not self.derivation_id.strip() or not self.output_node_id.strip() or not self.operation.strip() or not self.input_node_ids:
            raise LineageError("derivation identity, inputs, output, and operation are required")
        unique(self.input_node_ids, what=f"{self.derivation_id} input nodes")
        if self.output_node_id in self.input_node_ids:
            raise LineageError("derivation output cannot be its own input")
        object.__setattr__(self, "recipe_sha256", sha256_text(self.recipe_sha256, field_name="derivation recipe sha256"))
        object.__setattr__(self, "toolchain_sha256", sha256_text(self.toolchain_sha256, field_name="derivation toolchain sha256"))


def _cycle(nodes: set[str], derivations: Sequence[Derivation]) -> tuple[str, ...]:
    adjacency = {node: [] for node in nodes}
    for item in derivations:
        for input_id in item.input_node_ids:
            adjacency.setdefault(input_id, []).append(item.output_node_id)
    visiting = set()
    visited = set()
    path = []

    def walk(node: str):
        if node in visiting:
            start = path.index(node)
            return tuple(path[start:] + [node])
        if node in visited:
            return ()
        visiting.add(node)
        path.append(node)
        for next_node in adjacency.get(node, ()):
            found = walk(next_node)
            if found:
                return found
        path.pop()
        visiting.remove(node)
        visited.add(node)
        return ()

    for node in sorted(nodes):
        found = walk(node)
        if found:
            return found
    return ()


def evaluate(nodes: Sequence[LineageNode], derivations: Sequence[Derivation], published_node_ids: Sequence[str]) -> dict:
    unique((item.node_id for item in nodes), what="lineage nodes")
    unique((item.derivation_id for item in derivations), what="derivations")
    unique(published_node_ids, what="published lineage nodes")
    by_id = {item.node_id: item for item in nodes}
    failures = []
    outputs = {}
    for item in derivations:
        if item.output_node_id not in by_id:
            failures.append(f"{item.derivation_id}: output node is missing")
        if item.output_node_id in outputs:
            failures.append(f"node has multiple producers: {item.output_node_id}")
        outputs[item.output_node_id] = item.derivation_id
        for input_id in item.input_node_ids:
            if input_id not in by_id:
                failures.append(f"{item.derivation_id}: input node is missing: {input_id}")
    for node in nodes:
        if not node.external and node.node_id not in outputs and node.kind not in {"source", "policy", "toolchain"}:
            failures.append(f"internal artifact has no derivation: {node.node_id}")
    for node_id in published_node_ids:
        if node_id not in by_id:
            failures.append(f"published node is missing: {node_id}")
    cycle = _cycle(set(by_id), derivations)
    if cycle:
        failures.append("derivation cycle: " + " -> ".join(cycle))
    candidates = {item.candidate_id for item in nodes if not item.external}
    revisions = {item.source_revision for item in nodes if not item.external}
    if len(candidates) != 1:
        failures.append("internal lineage nodes do not bind one candidate")
    if len(revisions) != 1:
        failures.append("internal lineage nodes do not bind one source revision")
    reachable = set(published_node_ids)
    changed = True
    while changed:
        changed = False
        for item in derivations:
            if item.output_node_id in reachable:
                before = len(reachable)
                reachable.update(item.input_node_ids)
                changed |= len(reachable) != before
    disconnected = sorted(set(by_id) - reachable)
    if disconnected:
        failures.append(f"nodes do not contribute to a published artifact: {disconnected}")
    body = {"format": "foamcad.artifact-lineage", "version": 1, "nodes": [asdict(item) for item in nodes], "derivations": [asdict(item) for item in derivations], "published_node_ids": list(published_node_ids), "reachable_node_ids": sorted(reachable), "failures": failures, "decision": (Decision.PASS if nodes and published_node_ids and not failures else Decision.FAIL).value, "created_ns": utc_ns()}
    return body | {"lineage_sha256": digest_value(body)}
