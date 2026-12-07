# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 2A worker attest (plain CPython): the commit of a worker-computed planar pull reuses the worker's
material numbers instead of measuring the 2000-face body again on the GUI thread; the guard is unchanged.

The host takes the worker's (before, after) only when the node holds the attested shape and the worker read the
base from binary BREP; otherwise it measures as before. A wrong body is refused the same either way.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: FoamApp, and Part (imported lazily by the code under test), are in sys.modules only while this
# module imports and runs: a module-level setdefault left them there for every test discover runs, and
# test_feature_history / test_edge_refind took the empty Part.
_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "Part": types.ModuleType("Part")})
with _STUBS:
    from foamcad.direct import stack  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


JAMB_BEFORE = 886897128595.0
JAMB_AREA = 212939.0
JAMB_AFTER = JAMB_BEFORE + 90704327.0  # the measured door-jamb commit (dV 90704327 mm3)


class _Shape:
    def __init__(self, faces, tag):
        self.Faces = [types.SimpleNamespace(Area=1.0)] * faces
        self.tag = tag

    def isNull(self):
        return False

    def isSame(self, other):
        return getattr(other, "tag", None) == self.tag

    def isPartner(self, other):
        return getattr(other, "tag", None) == self.tag

    def isValid(self):
        raise AssertionError("an attested node is not validated again")

    @property
    def Volume(self):
        raise AssertionError("the host measured a volume the worker attested")


def _pre(after, base_format="binary", shape_tag="result"):
    return types.SimpleNamespace(
        shape=_Shape(2162, shape_tag), installed=None,
        payload={"valid": True, "material": {"before": JAMB_BEFORE, "after": after, "base_format": base_format}},
        matches_pull=lambda base, faces, distance: True, signature_fields=dict)


class AttestedMaterialTest(unittest.TestCase):
    def setUp(self):
        from foamcad.direct import handlers
        self.handlers = handlers

    def test_binary_base_gives_the_worker_numbers(self):
        self.assertEqual(self.handlers._attested_material(_pre(JAMB_AFTER)), (JAMB_BEFORE, JAMB_AFTER))

    def test_text_base_or_no_numbers_leaves_the_host_measuring(self):
        self.assertIsNone(self.handlers._attested_material(_pre(JAMB_AFTER, base_format="text")))
        self.assertIsNone(self.handlers._attested_material(types.SimpleNamespace(payload={"valid": True})))
        self.assertIsNone(self.handlers._attested_material(None))
        broken = _pre(JAMB_AFTER)
        broken.payload["material"]["after"] = None
        self.assertIsNone(self.handlers._attested_material(broken))

    def test_seeded_volume_is_not_measured_again(self):
        shape = _Shape(10, "seeded")
        stack.seed_volume(shape, -125.0)
        self.assertEqual(stack.material_volume(_Shape(10, "seeded")), 125.0)


class AttestedCommitTest(unittest.TestCase):
    """`_push` on the worker route: one comparison, on the worker's numbers, with the same refusal."""

    def setUp(self):
        stack._VOLUMES.clear()

    def push(self, pre, node_faces=2162):
        from foamcad.direct import handlers

        base = types.SimpleNamespace(Name="Body", Visibility=True, Shape=_Shape(2172, "base"))
        node = types.SimpleNamespace(Name="Pull", Shape=_Shape(node_faces, "result"))
        doc = mock.Mock()
        ctx = types.SimpleNamespace(command=types.SimpleNamespace(command_id="DIRECT.PULL.PLANAR", params={}),
                                    precomputed=pre, artifacts=[], modified=[], warnings=[])
        face = types.SimpleNamespace(Area=JAMB_AREA)
        with mock.patch.object(handlers, "_doc", return_value=doc), \
                mock.patch.object(handlers, "_recompute"), \
                mock.patch.object(handlers, "_record") as record, \
                mock.patch.object(handlers, "warn_shaped_neighbours"), \
                mock.patch.object(stack, "_resolve_faces", return_value=[face]), \
                mock.patch.object(stack, "check_reach"), \
                mock.patch.object(stack, "seed_prechecked"), \
                mock.patch.object(stack, "precheck") as precheck, \
                mock.patch.object(stack, "stack_of", return_value=[node]), \
                mock.patch.object(stack, "create", return_value=node):
            handlers._push(ctx, base, stack.KIND_PULL_PLANAR, ["Face1647"], 437.2, "Pull")
        precheck.assert_not_called()  # the worker route
        record.assert_called_once()
        return ctx, doc, base, node

    def test_the_worker_numbers_commit_without_a_host_measurement(self):
        ctx, doc, base, node = self.push(_pre(JAMB_AFTER))
        payload = ctx.artifacts[0].payload
        self.assertEqual(payload["material_before_mm3"], round(JAMB_BEFORE, 9))
        self.assertEqual(payload["material_after_mm3"], round(JAMB_AFTER, 9))
        doc.removeObject.assert_not_called()
        self.assertFalse(base.Visibility)
        self.assertEqual(stack.material_volume(node.Shape), JAMB_AFTER)  # later readers reuse it

    def test_a_wrong_attested_body_is_refused_the_same(self):
        from foamcad.cad.handlers import GeometryError

        with self.assertRaises(GeometryError) as caught:
            self.push(_pre(JAMB_AREA * 437.2), node_faces=6)  # the door jamb's slab-only body
        self.assertIn("DIRECT.PULL.PLANAR: the kernel returned a wrong body", str(caught.exception))

    def test_a_text_staged_base_is_measured_on_the_host(self):
        with self.assertRaises(AssertionError) as caught:
            self.push(_pre(JAMB_AFTER, base_format="text"))
        self.assertIn("the host measured a volume", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
