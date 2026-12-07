# SPDX-License-Identifier: LGPL-2.1-or-later
"""Candidate artifact lineage graph tests."""

from __future__ import annotations

import unittest

from foamcad.release.lineage import Derivation, LineageError, LineageNode, evaluate


ZERO = "0" * 64
ONE = "1" * 64
NOW = 10_000_000_000


def node(node_id, kind, **changes):
    values = dict(node_id=node_id, kind=kind, sha256=ZERO, candidate_id="rc-1", source_revision="abcdef0", producer_id="release-pipeline", created_ns=NOW)
    values.update(changes)
    return LineageNode(**values)


def derivation(derivation_id, inputs, output, **changes):
    values = dict(derivation_id=derivation_id, input_node_ids=tuple(inputs), output_node_id=output, operation="build", recipe_sha256=ZERO, toolchain_sha256=ONE)
    values.update(changes)
    return Derivation(**values)


class LineageTests(unittest.TestCase):
    def graph(self):
        nodes = (node("source", "source"), node("policy", "policy"), node("stage", "runtime-stage"), node("zip", "distribution"))
        edges = (derivation("build-stage", ("source", "policy"), "stage"), derivation("package-zip", ("stage",), "zip", operation="package"))
        return nodes, edges

    def test_complete_graph_passes(self):
        nodes, edges = self.graph()
        result = evaluate(nodes, edges, ("zip",))
        self.assertEqual(result["decision"], "pass")
        self.assertEqual(set(result["reachable_node_ids"]), {"source", "policy", "stage", "zip"})

    def test_missing_input_fails(self):
        nodes, edges = self.graph()
        broken = edges + (derivation("bad", ("absent",), "zip"),)
        self.assertTrue(any("input node is missing" in item for item in evaluate(nodes, broken, ("zip",))["failures"]))

    def test_multiple_producers_fail(self):
        nodes, edges = self.graph()
        duplicate = edges + (derivation("other-stage", ("source",), "stage"),)
        self.assertTrue(any("multiple producers" in item for item in evaluate(nodes, duplicate, ("zip",))["failures"]))

    def test_cycle_fails(self):
        nodes, edges = self.graph()
        cycle = edges + (derivation("cycle", ("zip",), "source"),)
        self.assertTrue(any("derivation cycle" in item for item in evaluate(nodes, cycle, ("zip",))["failures"]))

    def test_disconnected_node_fails(self):
        nodes, edges = self.graph()
        extra = nodes + (node("orphan", "diagnostic", external=True),)
        self.assertTrue(any("do not contribute" in item for item in evaluate(extra, edges, ("zip",))["failures"]))

    def test_internal_candidate_mismatch_fails(self):
        nodes, edges = self.graph()
        changed = tuple(node(item.node_id, item.kind, candidate_id="rc-2") if item.node_id == "stage" else item for item in nodes)
        self.assertTrue(any("one candidate" in item for item in evaluate(changed, edges, ("zip",))["failures"]))

    def test_published_node_must_exist(self):
        nodes, edges = self.graph()
        self.assertTrue(any("published node is missing" in item for item in evaluate(nodes, edges, ("missing",))["failures"]))

    def test_self_input_rejected(self):
        with self.assertRaises(LineageError):
            derivation("self", ("stage",), "stage")

    def test_duplicate_node_rejected(self):
        nodes, edges = self.graph()
        with self.assertRaises(ValueError):
            evaluate(nodes + (nodes[0],), edges, ("zip",))


if __name__ == "__main__":
    unittest.main()
