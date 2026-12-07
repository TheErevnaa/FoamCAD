# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2328: `ParameterRegistry.parameters_stamp` (PERF/2328-counter-api.md) moves on every write the parameter
list's encoding can see, is unique across registries, survives a copy until the first write, and leaves
`_freeze` equal to `deepcopy`."""

from __future__ import annotations

import copy
import pickle
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.facade.dispatch import _freeze  # noqa: E402
from foamcad.param.registry import Binding, BindingKind, Parameter, ParameterRegistry, new_parameter_id  # noqa: E402
from foamcad.semantic import NameTriple  # noqa: E402


def _param(name, value=0.0):
    return Parameter(param_id=new_parameter_id(), names=NameTriple(display_name=name, export_name=name),
                     dimension="length", unit="mm", value=value,
                     extra_bindings=(Binding(BindingKind.PROPERTY, "Box", "Length"),))


class TestParametersStamp(unittest.TestCase):
    def setUp(self):
        self.registry = ParameterRegistry()
        self.p = _param("a", 1.0)
        self.registry.add(self.p)

    def moves(self, write):
        before = self.registry.parameters_stamp
        self.assertEqual(before, self.registry.parameters_stamp, "a read alone must not move the stamp")
        write()
        self.assertNotEqual(before, self.registry.parameters_stamp)

    def test_every_write_the_spec_lists_moves_it(self):
        p, registry = self.p, self.registry
        self.moves(lambda: setattr(p, "value", 2.0))
        self.moves(lambda: setattr(p.names, "export_name", "b"))
        self.moves(lambda: setattr(p.binding, "target", "Height"))
        self.moves(lambda: setattr(p.extra_bindings[0], "object_name", "Cyl"))
        q = _param("c")
        self.moves(lambda: registry.add(q))
        self.moves(lambda: registry.parameters.pop(q.param_id))
        self.moves(lambda: registry.parameters.__setitem__(q.param_id, q))
        self.moves(lambda: registry.parameters.__delitem__(q.param_id))
        self.moves(lambda: registry.parameters.update({q.param_id: q}))
        self.moves(lambda: registry.parameters.clear())
        self.moves(lambda: setattr(registry, "parameters", {p.param_id: p}))

    def test_a_new_dict_is_still_stamped(self):
        self.registry.parameters = {}
        self.moves(lambda: self.registry.parameters.__setitem__(self.p.param_id, self.p))

    def test_unique_across_registries_and_kept_by_a_copy(self):
        other = ParameterRegistry()
        self.assertNotEqual(self.registry.parameters_stamp, other.parameters_stamp)
        twin = copy.deepcopy(self.registry)
        self.assertEqual(twin.parameters_stamp, self.registry.parameters_stamp)
        self.assertEqual(twin.parameters, self.registry.parameters)
        twin.parameters[self.p.param_id].value = 9.0
        self.assertNotEqual(twin.parameters_stamp, self.registry.parameters_stamp)

    def test_copy_and_pickle_keep_the_stamped_dict_and_write_nothing(self):
        before = self.registry.parameters_stamp
        for twin in (copy.deepcopy(self.registry), pickle.loads(pickle.dumps(self.registry)),
                     ParameterRegistry.from_dict(self.registry.to_dict())):
            self.assertIs(type(twin.parameters), type(self.registry.parameters))
            self.assertEqual(twin.to_dict(), self.registry.to_dict())
        stamp = self.registry.parameters_stamp
        self.assertEqual(copy.deepcopy(self.registry).parameters_stamp, stamp)
        self.assertEqual(self.registry.parameters_stamp, stamp)
        self.assertNotEqual(before, ParameterRegistry.from_dict(self.registry.to_dict()).parameters_stamp)

    def test_freeze_reuses_the_parameters_copy_only_while_nothing_was_written(self):
        state = {"registry": self.registry}
        first = _freeze(state)
        self.assertEqual(first, copy.deepcopy(state))
        second = _freeze(state)
        self.assertIs(second["registry"].parameters, first["registry"].parameters)
        self.assertIsNot(second["registry"].parameters, self.registry.parameters)
        self.p.binding.target = "Width"
        third = _freeze(state)
        self.assertIsNot(third["registry"].parameters, second["registry"].parameters)
        self.assertEqual(third, copy.deepcopy(state))
        self.assertEqual(second["registry"].parameters[self.p.param_id].binding.target, "")
        self.assertIs(type(third["registry"].parameters), type(self.registry.parameters))


if __name__ == "__main__":
    unittest.main()
