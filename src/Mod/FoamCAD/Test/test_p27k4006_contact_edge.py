# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane K4006, BUG-4006: a boolean's contact line shared by three faces is merged before commit.

FoamScan's chair leg less its caster stem (the leg's seam at world Y, the D47 frame) was valid in the session
but its STEP file read back with "Intersecting wires": the stem, tangent to the leg's end, left its contact line
on three faces. The seam-turned boolean now merges the same-domain faces across such an edge
(`_merge_at_nonmanifold_edges`); the geometry was probed headless and is pinned by bug2671_fuse_tangent_check.
These pin the decisions on plain doubles.
"""
import unittest
from types import SimpleNamespace

from _module_stubs import patch_modules
from foamcad.cad import handlers


class _Edge:
    def __init__(self, faces):
        self.faces = faces

    def isSame(self, other):
        return self is other


class _Shape:
    def __init__(self, edges, volume=100.0, valid=True, solids=1):
        self.Edges, self.Volume, self.valid, self.Solids = edges, volume, valid, [object()] * solids

    def ancestorsOfType(self, edge, _kind):
        return [object()] * edge.faces

    def copy(self):
        return self

    def isNull(self):
        return False

    def isValid(self):
        return self.valid


def _part(merged, kept):
    class Unify:
        def __init__(self, *_args):
            pass

        def allowInternalEdges(self, flag):
            kept.append(("internal", flag))

        def keepShapes(self, edges):
            kept.append(edges)

        def build(self):
            pass

        def shape(self):
            return merged
    return SimpleNamespace(Face=object, ShapeUpgrade=SimpleNamespace(UnifySameDomain=Unify))


class TestMergeAtNonManifoldEdges(unittest.TestCase):
    def _run(self, shape, merged):
        kept = []
        with patch_modules({"Part": _part(merged, kept)}):
            return handlers._merge_at_nonmanifold_edges(shape), kept

    def test_a_manifold_result_is_left_alone(self):
        shape = _Shape([_Edge(2), _Edge(2), _Edge(1)])
        got, kept = self._run(shape, _Shape([]))
        self.assertIs(got, shape)
        self.assertEqual(kept, [])

    def test_only_the_shared_edge_is_opened(self):
        contact = _Edge(3)
        others = [_Edge(2), _Edge(2)]
        shape = _Shape([others[0], contact, others[1]])
        merged = _Shape([], volume=100.0 + 1e-6)
        got, kept = self._run(shape, merged)
        self.assertIs(got, merged)
        self.assertIn(("internal", True), kept)
        self.assertEqual(kept[-1], others)

    def test_a_merge_that_changes_the_body_is_not_used(self):
        shape = _Shape([_Edge(3)])
        for merged in (_Shape([], volume=99.0), _Shape([], valid=False), _Shape([], solids=2)):
            self.assertIs(self._run(shape, merged)[0], shape)

    def test_the_seam_turned_boolean_is_merged(self):
        source = open(handlers.__file__, encoding="utf-8").read()
        body = source[source.index("def _seam_turned_shape("):source.index("def _seam_turned_result(")]
        self.assertIn("candidate = _merge_at_nonmanifold_edges(", body)


if __name__ == "__main__":
    unittest.main()
