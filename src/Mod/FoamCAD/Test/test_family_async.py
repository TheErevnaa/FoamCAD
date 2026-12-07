# SPDX-License-Identifier: LGPL-2.1-or-later
"""P3-L4: the `then` helper the param / naming panels use, and the region-table mirror text (plain CPython)."""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from Gui.family_async import call  # noqa: E402
from foamcad.param.registry import REGISTRY_ATTRIBUTE, ParameterRegistry, registry_of  # noqa: E402
from foamcad.revision.persistence import head_state, restore_head_state  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.semantic.ids import SemanticId  # noqa: E402


class CallHelper(unittest.TestCase):
    def test_without_then_it_is_plain_invoke(self):
        seen = []

        def invoke(command_id, **params):
            seen.append((command_id, params))
            return "result"

        self.assertEqual(call(invoke, "PARAM.SET", None, parameter="a"), "result")
        self.assertEqual(seen, [("PARAM.SET", {"parameter": "a"})])

    def test_invoke_without_then_runs_synchronously_and_calls_back(self):
        # The state today (and a test's fake `invoke`): no `then` keyword, so the helper calls back itself.
        order = []

        def invoke(command_id, **params):
            order.append("invoke")
            return "result"

        returned = call(invoke, "PARAM.SET", lambda r: order.append(("then", r)), parameter="a")
        self.assertEqual(returned, "result")
        self.assertEqual(order, ["invoke", ("then", "result")])

    def test_invoke_with_then_receives_the_callback(self):
        # Once L0's invoke takes `then=`, the helper hands it over and does not call back itself.
        got = {}

        def invoke(command_id, *, then=None, **params):
            got.update(command_id=command_id, then=then, params=params)
            return "receipt"

        callback = lambda r: None  # noqa: E731
        self.assertEqual(call(invoke, "PARAM.SET", callback, parameter="a"), "receipt")
        self.assertIs(got["then"], callback)
        self.assertEqual(got["params"], {"parameter": "a"})

    def test_a_parameter_called_mode_is_not_swallowed(self):
        got = {}

        def invoke(command_id, mode=None, **params):
            got.update(mode=mode, params=params)

        call(invoke, "CAD.LAYOUT.CONSUME", lambda r: None, mode="live", interface="x")
        self.assertEqual(got["mode"], "live")


class RegionTableMirror(unittest.TestCase):
    """`head_state` is what a StateDelta carries: the region names plus the parked parameter registry."""

    def _table(self):
        table = RegionTable()
        registry = ParameterRegistry()
        setattr(table, REGISTRY_ATTRIBUTE, registry)
        return table, registry

    def test_empty_registry_and_no_registry_serialise_alike(self):
        # A worker whose registry became empty must not look "changed" to the master (regions_changed compares text).
        head = SemanticId.parse("rev_01M6VBQB65WH5KRHKZ6AW20NJK")
        plain = RegionTable()
        parked, _ = self._table()
        self.assertEqual(head_state(plain, head), head_state(parked, head))

    def test_restore_is_a_fixed_point_and_drops_a_stale_registry(self):
        head = SemanticId.parse("rev_01M6VBQB65WH5KRHKZ6AW20NJK")
        table, registry = self._table()
        from foamcad.param.registry import Parameter  # noqa: PLC0415
        from foamcad.semantic.ids import IdKind  # noqa: PLC0415
        from foamcad.semantic.names import NameTriple  # noqa: PLC0415

        registry.add(Parameter(param_id=SemanticId.new(IdKind.PARAMETER), names=NameTriple.from_display("Length"),
                               value=10.0, default=10.0, unit="mm", dimension="length"))
        text = head_state(table, head)
        self.assertIn("parameters", json.loads(text)["table"])
        probe = RegionTable()
        restore_head_state(probe, text, head)
        self.assertEqual(head_state(probe, head), text)
        self.assertEqual(registry_of(probe).to_dict(), registry.to_dict())
        # Restoring a state without a registry removes a stale one from the table (the worker dropped it).
        restore_head_state(probe, head_state(RegionTable(), head), head)
        self.assertIsNone(registry_of(probe))


if __name__ == "__main__":
    unittest.main()
