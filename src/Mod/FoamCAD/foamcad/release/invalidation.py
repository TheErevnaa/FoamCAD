# SPDX-License-Identifier: LGPL-2.1-or-later
"""Evidence dependency graph and automatic stale-input invalidation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Iterable, Mapping, Sequence

from .model import ReleaseDataError, digest_value, identifier, sha256_text, unique, utc_ns


class InvalidationError(ReleaseDataError):
    """Evidence dependency graph is cyclic, incomplete, or ambiguous."""


@dataclass(frozen=True)
class EvidenceNode:
    node_id: str
    content_sha256: str
    dependencies: tuple[str, ...] = ()
    dependency_digests: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "node_id", identifier(self.node_id))
        object.__setattr__(self, "content_sha256", sha256_text(self.content_sha256))
        object.__setattr__(self, "dependencies", unique(self.dependencies, what="node dependencies"))
        captured = dict(self.dependency_digests)
        if set(captured) != set(self.dependencies):
            raise InvalidationError("dependency digest keys must exactly match dependencies")
        for value in captured.values():
            sha256_text(value, field_name="dependency digest")

    def to_dict(self) -> dict:
        return {
            "node_id": self.node_id, "content_sha256": self.content_sha256,
            "dependencies": list(self.dependencies),
            "dependency_digests": dict(self.dependency_digests),
        }


@dataclass(frozen=True)
class Invalidation:
    node_id: str
    reasons: tuple[str, ...]
    direct: bool

    def to_dict(self) -> dict:
        return asdict(self)


def _validate_graph(nodes: Mapping[str, EvidenceNode]) -> None:
    for node in nodes.values():
        missing = set(node.dependencies) - set(nodes)
        if missing:
            raise InvalidationError(f"{node.node_id} depends on missing nodes: {sorted(missing)}")
    visiting, visited = set(), set()
    def visit(node_id):
        if node_id in visiting:
            raise InvalidationError(f"dependency cycle reaches {node_id}")
        if node_id in visited:
            return
        visiting.add(node_id)
        for dependency in nodes[node_id].dependencies:
            visit(dependency)
        visiting.remove(node_id)
        visited.add(node_id)
    for node_id in nodes:
        visit(node_id)


def evaluate(nodes: Sequence[EvidenceNode]) -> tuple[Invalidation, ...]:
    unique((item.node_id for item in nodes), what="evidence nodes")
    by_id = {item.node_id: item for item in nodes}
    _validate_graph(by_id)
    invalid: dict[str, Invalidation] = {}
    changed = True
    while changed:
        changed = False
        for node in nodes:
            reasons = []
            captured = dict(node.dependency_digests)
            for dependency in node.dependencies:
                if captured[dependency] != by_id[dependency].content_sha256:
                    reasons.append(f"{dependency}: content changed")
                if dependency in invalid:
                    reasons.append(f"{dependency}: dependency is stale")
            if reasons and node.node_id not in invalid:
                invalid[node.node_id] = Invalidation(
                    node.node_id, tuple(sorted(set(reasons))),
                    any("content changed" in item for item in reasons),
                )
                changed = True
    return tuple(invalid[item] for item in sorted(invalid))


def snapshot(nodes: Sequence[EvidenceNode]) -> dict:
    invalid = evaluate(nodes)
    body = {
        "format": "foamcad.evidence-invalidation", "version": 1,
        "nodes": [item.to_dict() for item in sorted(nodes, key=lambda item: item.node_id)],
        "invalidations": [item.to_dict() for item in invalid],
        "created_ns": utc_ns(),
    }
    return body | {"graph_sha256": digest_value(body["nodes"]), "valid": not invalid}
